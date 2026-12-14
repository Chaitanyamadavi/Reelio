#!/usr/bin/env node
import { createHash } from "node:crypto"
import { lstat, mkdtemp, open, readFile, readdir, rm, unlink, writeFile } from "node:fs/promises"
import { createInterface } from "node:readline/promises"
import { dirname, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"
import { active, atomic, executable, file, installed, installationId, json, locked, paths, run, uuid } from "./common.mjs"
import { backendEnv, bundledUpgrade, compareVersions, inspect, install, npmOptions, npmPath, pythonPath, supportedNode, verifyPackage } from "./runtime.mjs"
import { backendHealthy, browser, service, start, stop } from "./supervisor.mjs"
import { mcp } from "./mcp.mjs"

const source = dirname(fileURLToPath(import.meta.url))
const help = `Reelio runs locally in your browser.

reelio [--no-browser]                    Set up and open the homepage
reelio --editor | --project UUID         Resume in the editor or open a project
reelio setup [--approve-downloads]       Install locked runtime dependencies
reelio setup --repair [--offline]       Rebuild the runtime in a new installation
reelio doctor                            Check local requirements
reelio start [--port 0] [--approve-downloads]  Start the loopback service and apply a newer bundled runtime
reelio stop [--force]                    Stop managed services
reelio status                            Show startup and health status
reelio logs                              Print the tail of the local backend log
reelio version                           Show launcher and installed component versions
reelio mcp setup codex|claude --project-id UUID [--yes]
reelio mcp status [codex|claude]
reelio mcp remove codex|claude [--yes]
reelio update [--check-registry]         Show installed version and optionally query npm
reelio update --from FILE --sha512 HEX --yes [--approve-downloads|--offline]
reelio update --rollback --yes          Select the previously installed compatible runtime
reelio cache clean --yes                Clear setup download caches
reelio uninstall --yes                  Remove installed runtimes and keep user data
reelio help

Global options: --home PATH, --json
Setup options: --python PATH, --uv PATH, --ffmpeg PATH, --ffprobe PATH, --chrome PATH
               --extended (capture, speech, camera, masks)
               --renderer --accept-remotion (Remotion)
               --motion-cache-mib N, --mask-cache-mib N
MCP options:   --workspace PATH (Claude project scope), repeatable --project-id UUID,
               repeatable --media-root PATH (enables scoped direct tools), --director-only
`

const setupFlags = ["approve-downloads", "offline", "repair", "extended", "renderer", "accept-remotion",
  "python", "uv", "ffmpeg", "ffprobe", "chrome", "motion-cache-mib", "mask-cache-mib"]
const commandFlags = {
  launch: [...setupFlags, "no-browser", "port", "editor", "project"], setup: setupFlags,
  doctor: ["python", "uv", "ffmpeg", "ffprobe", "chrome"],
  start: ["port", "approve-downloads", "offline"], stop: ["force"], status: [], logs: [], version: [],
  mcp: ["yes", "workspace", "project-id", "media-root", "director-only"],
  update: ["yes", "from", "sha512", "rollback", "check-registry", ...setupFlags],
  cache: ["yes"], uninstall: ["yes"], help: [],
}
const switches = new Set(["json", "approve-downloads", "offline", "repair", "extended", "renderer", "accept-remotion",
  "no-browser", "editor", "force", "yes", "director-only", "rollback", "check-registry"])
const integers = new Map([["port", [0, 65535]], ["motion-cache-mib", [0, 4096]], ["mask-cache-mib", [0, 4096]]])
const camel = flag => flag.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase()).replace(/CacheMib$/, "Cache")

export function parse(argv) {
  const options = { projects: [], roots: [] }
  const positionals = []
  const flags = new Set()
  for (let index = 0; index < argv.length; index++) {
    const arg = argv[index]
    if (arg === "-h" || arg === "--help") return { command: "help", positionals: [], options }
    if (arg === "-v" || arg === "--version") { positionals.push("version"); continue }
    if (!arg.startsWith("--")) { positionals.push(arg); continue }
    const flag = arg.slice(2)
    if (switches.has(flag)) {
      options[camel(flag)] = true
    } else {
      const item = argv[++index]
      if (!item || item.startsWith("--")) throw new Error(`Missing value for --${flag}.`)
      if (flag === "project-id") options.projects.push(item)
      else if (flag === "media-root") options.roots.push(item)
      else if (integers.has(flag)) {
        const [min, max] = integers.get(flag)
        const value = Number(item)
        if (!/^\d+$/.test(item) || value < min || value > max) throw new Error(`--${flag} must be an integer from ${min} to ${max}.`)
        options[camel(flag)] = value
      } else {
        options[camel(flag)] = item
      }
    }
    if (flags.has(flag) && !["project-id", "media-root"].includes(flag)) throw new Error(`Duplicate --${flag}.`)
    flags.add(flag)
  }
  const command = positionals.shift() ?? "launch"
  if (!Object.hasOwn(commandFlags, command)) throw new Error(`Unknown command: ${command}`)
  const invalid = [...flags].find(flag => !["home", "json", ...commandFlags[command]].includes(flag))
  if (invalid) throw new Error(`--${invalid} is not valid for ${command}.`)
  const [verb, client] = positionals
  if (command === "mcp") {
    if (!["status", "setup", "remove"].includes(verb) || positionals.length > 2 ||
        (!client && verb !== "status") || (client && !["codex", "claude"].includes(client))) {
      throw new Error("Use mcp setup|remove codex|claude, or mcp status [codex|claude].")
    }
  } else if (command === "cache" ? verb !== "clean" || positionals.length !== 1 : positionals.length) {
    throw new Error(`Unexpected arguments for ${command}.`)
  }
  if (options.project !== undefined && (!uuid.test(options.project) || options.editor)) {
    throw new Error("Use --project with one project UUID, or use --editor.")
  }
  const updateModes = [options.from, options.rollback, options.checkRegistry].filter(Boolean).length
  if (updateModes > 1 || Boolean(options.from) !== Boolean(options.sha512) ||
      options.approveDownloads && options.offline) throw new Error("Choose a single update or dependency acquisition mode.")
  return { command, positionals, options }
}

export async function approve(question, provided) {
  if (provided) return true
  if (!process.stdin.isTTY || !process.stderr.isTTY) return false
  const input = createInterface({ input: process.stdin, output: process.stderr })
  try { return /^(?:y|yes)$/i.test((await input.question(question + " [y/N] ")).trim()) }
  finally { input.close() }
}

function show(value, options) {
  if (options.json || typeof value !== "string") console.log(JSON.stringify(value, null, 2))
  else console.log(value)
}

async function mustStop(p) {
  if (await service(p)) throw new Error("Stop Reelio before changing the installed application.")
}

async function setup(p, options, folder = source, name) {
  return install(p, folder, options, name, approve)
}

async function upgradeForLaunch(p, options, current) {
  if (await service(p)) return current
  try {
    const version = await bundledUpgrade(p, source, current)
    if (!version) return current
    console.error(`Upgrading the runtime from Reelio ${current.version} to ${version}.`)
    return await setup(p, { offline: !options.approveDownloads, approveDownloads: options.approveDownloads }, source, current.name)
  } catch (error) {
    console.error(`Automatic upgrade failed. Continuing with Reelio ${current.version}: ${error.message}`)
    if (!options.approveDownloads && !options.offline) {
      console.error("If the upgrade needs uncached dependencies, restart with --approve-downloads.")
    }
    return current
  }
}

async function update(p, options) {
  const current = await active(p)
  const marker = join(p.state, "current.json")
  if (!options.from && !options.rollback) {
    const result = { installed: current?.version ?? null, name: current?.name ?? null }
    if (options.checkRegistry) {
      if (!current) throw new Error("Install Reelio before checking the configured npm package.")
      const npm = await npmPath()
      if (!npm) throw new Error("npm is required.")
      const resultNpm = run(process.execPath, [npm, "view", current.name, "version", "--json", ...await npmOptions(p)], { cwd: p.config })
      if (resultNpm.status !== 0) throw new Error("The configured package could not be verified on the public npm registry.")
      result.registryVersion = JSON.parse(resultNpm.stdout)
      result.registryVersionIsInformational = true
    }
    show(result, options)
    return
  }
  if (!current) throw new Error("Install Reelio before updating it.")
  await mustStop(p)
  if (options.rollback) {
    const { previous } = await json(marker)
    if (!previous) throw new Error("No previous installation is available.")
    const runtime = await installed(p, previous)
    if (!await approve(`Select Reelio ${runtime.version} again?`, options.yes)) throw new Error("Repeat with --yes to approve rollback.")
    const check = run(pythonPath(runtime), ["serve.py", "check", p.projects], {
      cwd: join(runtime.root, "app/backend"), env: backendEnv(p, runtime), timeout: 60_000,
    })
    if (check.status !== 0) throw new Error("The previous runtime cannot read the current project schema.")
    const launcher = JSON.parse(await readFile(join(source, "package.json"), "utf8"))
    const automaticUpgradeAfter = launcher.name === current.name && compareVersions(launcher.version, current.version) > 0
      ? launcher.version : current.version
    await atomic(marker, JSON.stringify({ id: runtime.id, previous: current.id, automaticUpgradeAfter }))
    show({ version: runtime.version }, options)
    return
  }

  if (!/^[0-9a-f]{128}$/i.test(options.sha512)) throw new Error("Provide the trusted tarball's SHA-512 as 128 hexadecimal digits.")
  const path = resolve(options.from)
  const info = await lstat(path)
  if (!info.isFile() || info.size > 64 * 1024 ** 2) throw new Error("Use a regular local Reelio tarball of at most 64 MiB.")
  const content = await readFile(path)
  if (createHash("sha512").update(content).digest("hex") !== options.sha512.toLowerCase()) {
    throw new Error("Update tarball SHA-512 does not match.")
  }
  if (!await approve(`Install the verified package from ${path}?`, options.yes)) throw new Error("Repeat with --yes to approve the update.")
  const npm = await npmPath()
  if (!npm) throw new Error("npm is required.")
  const stage = await mkdtemp(join(p.state, "update-"))
  try {
    const tgz = join(stage, "reelio.tgz")
    await writeFile(tgz, content, { mode: 0o600, flag: "wx" })
    const extract = run(process.execPath, [npm, "install", tgz, "--offline", "--no-package-lock", "--prefix", stage, ...await npmOptions(p)],
      { cwd: stage, timeout: 60_000 })
    if (extract.status !== 0) throw new Error(`Could not stage the update: ${extract.stderr.trim()}`)
    const staged = join(stage, "node_modules", current.name)
    const metadata = await verifyPackage(staged)
    if (metadata.name !== current.name) throw new Error("Update package name must match the installed package.")
    const runtime = await setup(p, options, staged, current.name)
    show({ version: runtime.version, previous: current.version }, options)
  } finally { await rm(stage, { recursive: true, force: true }) }
}

async function log(p) {
  const path = join(p.logs, "backend.log")
  if (!await file(path)) throw new Error("No backend log yet.")
  const handle = await open(path, "r")
  try {
    const { size } = await handle.stat()
    const length = Math.min(size, 64 * 1024)
    const buffer = Buffer.alloc(length)
    const result = await handle.read(buffer, 0, length, size - length)
    process.stdout.write(buffer.subarray(0, result.bytesRead))
  } finally { await handle.close() }
}

async function main(argv) {
  const { command, positionals, options } = parse(argv)
  if (command === "help") { process.stdout.write(help); return }
  if (!supportedNode(process.version)) throw new Error("Use Node 22.13+, 24.x, or 26+.")
  const p = await paths(options.home)
  if (command === "version" || command === "doctor" || command === "status") {
    const runtime = await active(p)
    if (command === "version") {
      const { name, version } = JSON.parse(await readFile(join(source, "package.json"), "utf8"))
      let components
      if (runtime) {
        const cwd = join(runtime.root, "app/backend")
        const python = run(pythonPath(runtime), ["-c", `import json, importlib.metadata as m; print(json.dumps({d.metadata["Name"]: d.version for d in m.distributions()}))`], { cwd, env: backendEnv(p, runtime) })
        const lock = JSON.parse(await readFile(join(runtime.root, "app/package-lock.json"), "utf8"))
        components = { ...runtime.versions, pythonPackages: python.status === 0 ? JSON.parse(python.stdout) : null,
          remotion: runtime.renderer ? lock.packages["node_modules/remotion"].version : null }
      }
      show({ name, launcher: version, installed: runtime?.version ?? null, components }, options)
    } else if (command === "doctor") {
      const report = await inspect(p, options, runtime?.tools)
      const [codex, claude] = await Promise.all([executable(["codex"]), executable(["claude"])])
      show({ ...report, agentClients: { codex: Boolean(codex), claude: Boolean(claude) },
        installed: runtime?.version ?? null, home: p.root }, options)
      if (report.problems.length) process.exitCode = 1
    } else {
      const running = await service(p)
      const ready = running?.state === "ready" && await backendHealthy(running.port, running.instance)
      const { instance, ...details } = running ?? {}
      show({ ...details, state: ready ? "ready" : running?.state === "ready" ? "unhealthy" : running?.state ?? "stopped",
        url: ready ? `http://127.0.0.1:${running.port}/#editor` : null, installed: runtime?.version ?? null, home: p.root }, options)
    }
    return
  }
  if (command === "logs") { await log(p); return }
  if (command === "mcp" && positionals[0] === "status") { await mcp(p, positionals[0], positionals[1], options); return }

  await locked(p, async () => {
    if (command === "mcp") { await mcp(p, ...positionals, options); return }
    if (command === "update") { await update(p, options); return }
    if (command === "stop") {
      const stopped = await stop(p, options)
      show(stopped ? "Reelio stopped." : "Reelio is already stopped.", options)
      return
    }
    if (command === "uninstall" || command === "cache") {
      await mustStop(p)
      if (!await approve(command === "uninstall" ? "Remove installed Reelio runtimes?" : "Clear Reelio's setup download caches?", options.yes)) {
        throw new Error("Repeat with --yes to confirm.")
      }
      if (command === "uninstall") {
        for (const entry of await readdir(p.apps, { withFileTypes: true })) {
          if (entry.isDirectory() && installationId.test(entry.name)) await rm(join(p.apps, entry.name), { recursive: true })
        }
        for (const path of [join(p.state, "current.json"), join(p.root, "mcp-bridge.mjs")]) {
          if (await file(path)) await unlink(path)
        }
      } else {
        for (const name of ["uv", "npm"]) {
          const path = join(p.cache, name)
          const info = await lstat(path).catch(error => { if (error.code !== "ENOENT") throw error })
          if (info?.isDirectory()) await rm(path, { recursive: true })
        }
      }
      show(command === "uninstall" ? "Runtimes removed. Projects, exports, models and settings are still available."
        : "Setup download caches cleared.", options)
      return
    }
    let runtime = await active(p)
    if (command === "launch" && runtime && setupFlags.some(flag =>
      !["approve-downloads", "offline"].includes(flag) && options[camel(flag)] !== undefined)) {
      throw new Error("Use reelio setup to change or repair an existing installation.")
    }
    if (command === "setup" || command === "launch" && !runtime) {
      await mustStop(p)
      runtime = await setup(p, options)
      if (command === "setup") { show({ installed: runtime.version, home: p.root }, options); return }
    } else if (runtime && (command === "launch" || command === "start")) {
      runtime = await upgradeForLaunch(p, options, runtime)
    }
    if (!runtime) throw new Error("Run reelio setup first.")
    const running = await start(p, runtime, options.port)
    const route = options.project ? `#editor/${options.project.toLowerCase()}` : options.editor || command === "start" ? "#editor" : ""
    show(`http://127.0.0.1:${running.port}/${route}`, options)
    if (command === "launch" && !options.noBrowser) await browser(running.port, route)
  })
}

if (process.argv[1] && /(?:^|[/\\])(?:bin\.mjs|reelio)$/.test(process.argv[1])) {
  main(process.argv.slice(2)).catch(error => {
    console.error(`Reelio: ${error.message}`)
    process.exitCode = 1
  })
}
