import { spawn } from "node:child_process"
import { randomUUID } from "node:crypto"
import { readFile, realpath, stat } from "node:fs/promises"
import { homedir } from "node:os"
import { isAbsolute, join, resolve } from "node:path"
import { active, atomic, cleanEnv, executable, file, json, paths, run, uuid } from "./common.mjs"
import { backendEnv, pythonPath } from "./runtime.mjs"
import { backendHealthy, service } from "./supervisor.mjs"

const object = value => value && typeof value === "object" && !Array.isArray(value)

export async function scope(projects, roots, directorOnly) {
  if (!projects.length || projects.length > 16 || !projects.every(id => uuid.test(id))) {
    throw new Error("Provide one to sixteen authorized --project-id UUIDs.")
  }
  if (directorOnly && roots.length) throw new Error("Director-only mode already disables imports.")
  const args = []
  for (const id of new Set(projects.map(id => id.toLowerCase()))) args.push("--project-id", id)
  for (const root of new Set(roots)) {
    const path = await realpath(resolve(root))
    if (!(await stat(path)).isDirectory()) throw new Error("Media roots must be directories.")
    args.push("--media-root", path)
  }
  if (directorOnly || !roots.length) args.push("--director-only")
  return args
}

export async function stdio(home, args) {
  // Bridge arguments are configured locally and still validated by argparse in
  // the server. API origins come only from this installation's live supervisor.
  const projects = []
  const roots = []
  let directorOnly = false
  for (let index = 0; index < args.length; index++) {
    const flag = args[index]
    if (flag === "--director-only") directorOnly = true
    else if (flag === "--project-id" && args[index + 1]) projects.push(args[++index])
    else if (flag === "--media-root" && args[index + 1]) roots.push(args[++index])
    else throw new Error(`Invalid MCP argument: ${flag}`)
  }
  const scoped = await scope(projects, roots, directorOnly)
  const p = await paths(home)
  const runtime = await active(p)
  const running = await service(p)
  if (!runtime || running?.state !== "ready" || running.id !== runtime.id ||
      !await backendHealthy(running.port, running.instance)) throw new Error("Start this Reelio installation first.")
  const command = spawn(pythonPath(runtime), ["-m", "reelio_mcp", "--api-url",
    `http://127.0.0.1:${running.port}`, ...scoped], {
    cwd: join(runtime.root, "app/backend"), env: backendEnv(p, runtime), stdio: "inherit", windowsHide: true,
  })
  const terminate = () => command.kill()
  process.once("SIGTERM", terminate)
  process.once("SIGINT", terminate)
  process.exitCode = await new Promise((resolve, reject) => {
    command.once("error", reject)
    command.once("exit", code => resolve(code ?? 1))
  })
  process.removeListener("SIGTERM", terminate)
  process.removeListener("SIGINT", terminate)
}

async function backup(path) {
  if (await file(path)) {
    const destination = `${path}.reelio-${randomUUID()}.bak`
    await atomic(destination, await readFile(path))
    console.error(`Configuration backup saved at ${destination}`)
  }
}

async function claude(p, verb, options, entry) {
  const root = await realpath(resolve(options.workspace ?? process.cwd()))
  const path = join(root, ".mcp.json")
  const data = await json(path) ?? {}
  if (!object(data) || (data.mcpServers !== undefined && !object(data.mcpServers))) throw new Error("Invalid Claude Code project configuration.")
  const servers = data.mcpServers ?? {}
  const existing = Object.hasOwn(servers, "reelio") ? servers.reelio : undefined
  if (verb === "status") {
    console.log(JSON.stringify({ client: "claude", path, configured: existing !== undefined }))
    return
  }
  const owned = existing?.args?.[0] === join(p.root, "mcp-bridge.mjs") &&
    existing.command === process.execPath && existing.type === "stdio" && Object.keys(existing).every(key => ["type", "command", "args"].includes(key))
  if (existing !== undefined && !owned) throw new Error("An existing Claude Code server named reelio uses another configuration.")
  if (verb === "remove" && !existing) return
  const change = verb === "setup" ? { reelio: entry } : { remove: "reelio" }
  console.log(JSON.stringify({ client: "claude", path, ...change }, null, 2))
  if (!options.yes) throw new Error("Review the change and repeat with --yes.")
  const updated = { ...servers }
  if (verb === "setup") updated.reelio = entry
  else delete updated.reelio
  await backup(path)
  await atomic(path, JSON.stringify({ ...data, mcpServers: updated }, null, 2) + "\n")
}

async function codex(p, verb, options, entry) {
  const command = await executable(["codex"])
  if (!command) throw new Error("Codex CLI was not found on PATH.")
  const home = resolve(process.env.CODEX_HOME ?? join(homedir(), ".codex"))
  const env = { ...cleanEnv(), CODEX_HOME: home }
  const path = join(home, "config.toml")
  const cwd = p.config // Configuration discovery cannot pick up checkout-local MCP entries.
  const invoke = args => {
    const result = run(command, ["mcp", ...args], { cwd, env })
    if (result.status !== 0) throw new Error(result.stderr.trim() || "Codex MCP command failed.")
    return result.stdout
  }
  await file(path)
  const servers = JSON.parse(invoke(["list", "--json"]))
  if (!Array.isArray(servers)) throw new Error("Unrecognized Codex MCP configuration output.")
  const existing = servers.find(server => server.name === "reelio")
  if (verb === "status") {
    console.log(JSON.stringify({ client: "codex", path, configured: Boolean(existing) }))
    return
  }
  const owned = existing?.transport?.type === "stdio" &&
    existing.transport.command === process.execPath &&
    existing.transport.args?.[0] === join(p.root, "mcp-bridge.mjs") &&
    !Object.keys(existing.transport.env ?? {}).length && !existing.transport.env_vars?.length &&
    !existing.transport.cwd
  if (existing && !owned) throw new Error("An existing Codex server named reelio uses another configuration.")
  if (verb === "remove" && !existing) return
  const change = verb === "setup" ? { reelio: entry } : { remove: "reelio" }
  console.log(JSON.stringify({ client: "codex", path, ...change }, null, 2))
  if (!options.yes) throw new Error("Review the change and repeat with --yes.")
  await backup(path)
  if (verb === "setup") process.stdout.write(invoke(["add", "reelio", "--", entry.command, ...entry.args]))
  else process.stdout.write(invoke(["remove", "reelio"]))
}

export async function mcp(p, verb, client, options) {
  let entry
  if (verb === "setup") {
    if (!await active(p) || !await file(join(p.root, "mcp-bridge.mjs"))) throw new Error("Complete Reelio setup first.")
    const scoped = await scope(options.projects, options.roots, options.directorOnly)
    if (!isAbsolute(process.execPath)) throw new Error("Node executable must use an absolute path.")
    entry = { type: "stdio", command: process.execPath, args: [join(p.root, "mcp-bridge.mjs"), ...scoped] }
  }
  if (!client || client === "codex") {
    if (!client && !await executable(["codex"])) console.log(JSON.stringify({ client: "codex", available: false }))
    else await codex(p, verb, options, entry)
  }
  if (!client || client === "claude") await claude(p, verb, options, entry)
}
