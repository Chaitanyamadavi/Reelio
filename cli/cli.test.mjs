import assert from "node:assert/strict"
import { mkdtemp, readFile, rm, symlink, writeFile } from "node:fs/promises"
import { createServer } from "node:http"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { test } from "node:test"
import { parse } from "./bin.mjs"
import { active, atomic, cleanEnv, executable, locked, paths, run, windows } from "./common.mjs"
import { mcp, scope } from "./mcp.mjs"
import { bundledUpgrade, compareVersions, supportedNode, verifyPackage } from "./runtime.mjs"
import { backendHealthy, gatewayEnv } from "./supervisor.mjs"

const project = "abcd1234-1234-4321-1111-abcd1234abcd"

async function home(t) {
  const root = await mkdtemp(join(tmpdir(), "Reelio CLI 演示 "))
  t.after(() => rm(root, { recursive: true, force: true }))
  return paths(root)
}

test("default launch, repeated scopes, numbers and command-specific flags", () => {
  assert.equal(parse([]).command, "launch")
  const parsed = parse(["--home", "/test/a b", "mcp", "setup", "claude", "--project-id", project,
    "--project-id", project, "--yes"])
  assert.deepEqual(parsed.positionals, ["setup", "claude"])
  assert.equal(parsed.options.home, "/test/a b")
  assert.equal(parsed.options.projects.length, 2)
  assert.equal(parse(["start", "--port", "0"]).options.port, 0)
  assert.equal(parse(["start", "--approve-downloads"]).options.approveDownloads, true)
  assert.equal(parse(["--offline"]).options.offline, true)
  assert.equal(parse(["--editor"]).options.editor, true)
  assert.equal(parse(["--project", project]).options.project, project)
  assert.throws(() => parse(["--project", "invalid"]), /project UUID/)
  assert.throws(() => parse(["--editor", "--project", project]), /project UUID/)
  assert.equal(parse(["setup", "--motion-cache-mib", "0"]).options.motionCache, 0)
  for (const args of [["start", "--port", "65536"], ["stop", "--port", "8"], ["--port", "foo"],
    ["mcp", "setup"], ["setup", "--offline", "--approve-downloads"], ["update", "--from", "/test/a"],
    ["update", "--rollback", "--check-registry"], ["status", "--home", "/a", "--home", "/b"],
    ["start", "--approve-downloads", "--offline"]]) {
    assert.throws(() => parse(args))
  }
})

test("bundled releases use numeric version order and respect the rollback threshold", async t => {
  for (const [older, newer] of [["0.9.0", "0.10.0"], ["1.0.0-rc.2", "1.0.0-rc.11"],
    ["1.0.0-rc.11", "1.0.0"], ["1.0.0", "1.0.1-alpha-1"], ["1.0.1-1", "1.0.1-alpha"]]) {
    assert.equal(compareVersions(older, newer), -1)
    assert.equal(compareVersions(newer, older), 1)
    assert.equal(compareVersions(newer, newer), 0)
  }
  assert.throws(() => compareVersions("invalid", "1.0.0"), /Invalid Reelio version/)

  const p = await home(t)
  const current = { id: "unused", name: "@local/reelio", version: "0.9.0" }
  const pointer = join(p.state, "current.json")
  const writeLauncher = (name, version) => writeFile(join(p.config, "package.json"), JSON.stringify({ name, version }))
  await atomic(pointer, JSON.stringify({ id: current.id }))
  await writeLauncher(current.name, "0.10.0")
  assert.equal(await bundledUpgrade(p, p.config, current), null)

  await writeFile(join(p.config, "manifest.json"), "{}")
  assert.equal(await bundledUpgrade(p, p.config, current), "0.10.0")
  await writeLauncher("reelio", "0.10.0")
  assert.equal(await bundledUpgrade(p, p.config, current), null)
  await writeLauncher(current.name, "0.9.0")
  assert.equal(await bundledUpgrade(p, p.config, current), null)

  await atomic(pointer, JSON.stringify({ id: current.id, automaticUpgradeAfter: "0.10.0" }))
  await writeLauncher(current.name, "0.10.0")
  assert.equal(await bundledUpgrade(p, p.config, current), null)
  await writeLauncher(current.name, "0.11.0")
  assert.equal(await bundledUpgrade(p, p.config, current), "0.11.0")
})

test("runtime detection permits stable engine ranges and rejects relative executables", async () => {
  for (const version of ["v22.13.0", "v22.99.0", "24.0.0", "v26.1.0"]) assert(supportedNode(version))
  for (const version of ["22.12.0", "23.1.0", "25.0.0", "v20.99.0"]) assert(!supportedNode(version))
  await assert.rejects(executable([], "./ffmpeg"), /absolute/)
  assert.equal(await executable(["reelio-impossible-test-executable"]), null)
  assert(await executable([], process.execPath))
})

test("npm discovery resolves an npm CLI symlink on hosts using executable shims", { skip: windows }, async t => {
  const p = await home(t)
  const script = join(p.config, "npm-entry.mjs")
  const link = join(p.config, "npm-cli.js")
  await writeFile(script, "", { mode: 0o600 })
  await symlink(script, link)
  const result = run(process.execPath, ["--input-type=module", "-e",
    'import { npmPath } from "./cli/runtime.mjs"; console.log(await npmPath())'],
  { env: { ...cleanEnv(), PATH: "", npm_execpath: link } })
  assert.equal(result.status, 0, result.stderr)
  assert.equal(result.stdout.trim(), script)
})

test("installation state requires a ready generation and preserves existing projects", async t => {
  const p = await home(t)
  assert.equal(await active(p), null)
  const media = join(p.projects, "important.txt")
  await writeFile(media, "unchanged")
  const pointer = join(p.state, "current.json")
  await atomic(pointer, JSON.stringify({ id: "../../projects" }))
  await assert.rejects(active(p), /Invalid installation ID/)
  assert.equal(await readFile(media, "utf8"), "unchanged")
})

test("package verification refuses an unbuilt package and symlinked manifest", { skip: windows }, async t => {
  const p = await home(t)
  await assert.rejects(verifyPackage(p.config), /invalid package file/)
  const outside = join(p.projects, "manifest.json")
  await writeFile(outside, "{}")
  await symlink(outside, join(p.config, "manifest.json"))
  await assert.rejects(verifyPackage(p.config), /invalid package file/)
  await symlink(outside, join(p.state, "current.json"))
  await assert.rejects(active(p), /Unexpected file type/)
  assert.equal(await readFile(outside, "utf8"), "{}")
})

test("MCP scope defaults to Director-only and rejects missing authorization", async t => {
  const p = await home(t)
  assert.deepEqual(await scope([project.toUpperCase(), project], [], false),
    ["--project-id", project, "--director-only"])
  await assert.rejects(scope([], [p.projects], false), /authorized/)
  await assert.rejects(scope([project], [p.projects], true), /disables imports/)
  assert.deepEqual(await scope([project], [p.projects], false),
    ["--project-id", project, "--media-root", p.projects])
})

test("Claude config protects other entries and refuses unapproved writes", async t => {
  const p = await home(t)
  const existingPath = join(p.config, ".mcp.json")
  const unrelated = { custom: true, mcpServers: { unrelated: { type: "stdio", command: "unrelated" },
    reelio: { type: "stdio", command: process.execPath, args: [join(p.root, "mcp-bridge.mjs"), "--project-id", project] } } }
  const existing = JSON.stringify(unrelated)
  await writeFile(existingPath, existing, { mode: 0o600 })
  await assert.rejects(mcp(p, "remove", "claude", { workspace: p.config }), /--yes/)
  assert.equal(await readFile(existingPath, "utf8"), existing)
  await mcp(p, "remove", "claude", { workspace: p.config, yes: true })
  delete unrelated.mcpServers.reelio
  assert.deepEqual(JSON.parse(await readFile(existingPath, "utf8")), unrelated)
})

test("kernel lease excludes concurrent operations", { skip: process.env.REELIO_SKIP_LOOPBACK_TESTS === "1" }, async t => {
  const p = await home(t)
  await locked(p, async () => {
    await assert.rejects(locked(p, () => assert.fail("acquired twice")), /operation port/)
  })
  await locked(p, () => Promise.resolve())
})

test("readiness requires the correct instance, even if an unrelated server serves health", { skip: process.env.REELIO_SKIP_LOOPBACK_TESTS === "1" }, async t => {
  const server = createServer((req, res) => {
    res.setHeader("x-reelio-instance", "correct")
    res.end(JSON.stringify({ status: "ok" }))
  })
  t.after(() => server.close())
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve))
  const port = server.address().port
  assert.equal(await backendHealthy(port, "different"), false)
  assert.equal(await backendHealthy(port, "correct"), true)
})

test("only the service receives model gateway configuration", () => {
  const settings = { REELIO_GATEWAY_KEY: "test-only", REELIO_MODEL_API_ORIGINS: "https://model.example", REELIO_COMFY_DIR: "/graphs", REELIO_CLIP_DIR: "/models/clip" }
  assert.deepEqual(gatewayEnv({ ...settings, UNRELATED_SECRET: "discard" }), settings)
  assert.equal(cleanEnv().REELIO_GATEWAY_KEY, undefined)
})
