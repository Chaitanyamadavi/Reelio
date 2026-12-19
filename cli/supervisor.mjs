import { spawn } from "node:child_process"
import { createHash, randomBytes, timingSafeEqual } from "node:crypto"
import { open, rename, unlink } from "node:fs/promises"
import { createServer } from "node:http"
import { join } from "node:path"
import { createInterface } from "node:readline"
import { setTimeout as delay } from "node:timers/promises"
import { active, atomic, cleanEnv, executable, file, json, paths, windows } from "./common.mjs"
import { backendEnv, pythonPath } from "./runtime.mjs"

// Keep gateway secrets out of the installer, MCP bridge and browser launcher.
export function gatewayEnv(env = process.env) {
  return Object.fromEntries(["REELIO_GATEWAY_KEY", "REELIO_MODEL_API_ORIGINS", "REELIO_COMFY_DIR", "REELIO_CLIP_DIR"]
    .filter(key => env[key]).map(key => [key, env[key]]))
}

const stateFile = p => join(p.state, "service.json")
const logFile = p => join(p.logs, "backend.log")
const controlPort = p => 28000 + createHash("sha256").update(windows ? p.root.toLowerCase() : p.root).digest().readUInt32LE(0) % 4000
const validPort = port => Number.isInteger(port) && port > 0 && port <= 65535
const origin = port => `http://127.0.0.1:${port}`
const secret = () => randomBytes(32).toString("hex")

async function request(port, path, options = {}) {
  if (!validPort(port)) throw new Error("Invalid loopback port.")
  return fetch(origin(port) + path, { redirect: "error", signal: AbortSignal.timeout(1500), ...options })
}

export async function service(p, stop = false, force = false) {
  const record = await json(stateFile(p))
  if (!record || !/^[a-f0-9]{64}$/.test(record.token)) return null
  let response
  try {
    response = await request(controlPort(p), stop ? "/stop" : "/status", {
      method: stop ? "POST" : "GET",
      headers: { authorization: `Bearer ${record.token}`, "x-reelio-force": String(force) },
    })
  } catch { return null }
  if (response.status === 409 && stop) throw new Error("A media job is active or backend status is unavailable. Wait, or use stop --force.")
  if (!response.ok || response.headers.get("x-reelio-control") !== record.instance) return null
  const status = await response.json()
  return { ...status, port: validPort(status.port) ? status.port : null }
}

export async function backendHealthy(port, instance) {
  try {
    const response = await request(port, "/api/health")
    return response.ok && response.headers.get("x-reelio-instance") === instance &&
      (await response.json()).status === "ok"
  } catch { return false }
}

export async function start(p, runtime, port = 0) {
  const running = await service(p)
  if (running) {
    if (running.state !== "ready") throw new Error(`Reelio is ${running.state}. Retry shortly.`)
    if (!await backendHealthy(running.port, running.instance)) throw new Error("The managed backend is unhealthy. Inspect reelio logs.")
    if (port && port !== running.port) throw new Error(`Reelio is already listening on port ${running.port}.`)
    return running
  }

  const logs = logFile(p)
  if ((await file(logs))?.size > 2 * 1024 * 1024) {
    await file(logs + ".previous")
    await rename(logs, logs + ".previous")
  }
  const log = await open(logs, "a", 0o600)
  let launchError
  const child = spawn(process.execPath, [join(runtime.root, "cli/supervisor.mjs"), p.root, String(port)],
    { detached: true, windowsHide: true, stdio: ["ignore", log.fd, log.fd], env: { ...cleanEnv(), ...gatewayEnv() } })
  child.on("error", error => { launchError = error })
  child.unref()
  await log.close()

  const deadline = Date.now() + 25_000
  while (Date.now() < deadline && child.exitCode === null && child.signalCode === null && !launchError) {
    const status = await service(p)
    if (status?.state === "ready") {
      if (port && status.port !== port) throw new Error(`Reelio is already listening on port ${status.port}.`)
      return status
    }
    await delay(100)
  }
  // Only signal the supervisor just spawned by this invocation. EOF then
  // tells the exact Python child to shut itself down.
  if (child.exitCode === null && child.signalCode === null) child.kill()
  throw new Error(`Reelio startup failed${launchError ? `: ${launchError.message}` : ""}. Run reelio logs for port and startup diagnostics.`)
}

export async function stop(p, options) {
  const accepted = await service(p, true, options.force)
  if (!accepted) {
    if (await service(p)) throw new Error("The Reelio supervisor could not confirm shutdown.")
    return false
  }
  const deadline = Date.now() + 37_000
  while (Date.now() < deadline) {
    if (!await service(p)) return true
    await delay(150)
  }
  throw new Error("Reelio is still shutting down. Inspect reelio logs.")
}

export async function browser(port, route = "") {
  if (!validPort(port)) throw new Error("Invalid editor port.")
  const url = origin(port) + "/" + route
  const command = await executable(windows ? ["rundll32"] : process.platform === "darwin" ? ["/usr/bin/open"] : ["xdg-open"])
  if (!command) throw new Error(`Open ${url} in your browser.`)
  const child = spawn(command, windows ? ["url.dll,FileProtocolHandler", url] : [url],
    { detached: true, stdio: "ignore", env: cleanEnv(), windowsHide: true })
  await new Promise((resolve, reject) => {
    child.once("spawn", resolve)
    child.once("error", reject)
  })
  child.unref()
}

async function supervise(p, port) {
  const token = secret()
  const instance = secret()
  let state = "starting"
  let publicPort
  let child
  let finished = false
  let timeout
  const runtime = await active(p)
  if (!runtime) throw new Error("No Reelio installation selected.")

  function shutdown() {
    if (state === "stopping") return
    state = "stopping"
    if (!child) return
    child.stdin.end("\n")
    timeout = setTimeout(() => {
      console.error("Reelio did not exit after graceful shutdown. Terminating its backend.")
      child.kill("SIGTERM")
      timeout = setTimeout(() => child.kill("SIGKILL"), 5000)
    }, 30_000)
  }

  const control = createServer(async (req, res) => {
    const supplied = Buffer.from(req.headers.authorization ?? "")
    const expected = Buffer.from(`Bearer ${token}`)
    if (req.headers.host !== `127.0.0.1:${controlPort(p)}` || req.headers.origin ||
        supplied.length !== expected.length || !timingSafeEqual(supplied, expected)) {
      res.writeHead(403).end()
      return
    }
    const isStop = req.method === "POST" && req.url === "/stop"
    if (!(isStop || req.method === "GET" && req.url === "/status")) {
      res.writeHead(404).end()
      return
    }
    if (isStop && state === "ready" && req.headers["x-reelio-force"] !== "true") {
      try {
        const report = await request(publicPort, "/api/diagnostics")
        if (!report.ok || (await report.json()).media_worker_busy !== false) throw new Error()
      } catch {
        res.writeHead(409).end()
        return
      }
    }
    if (isStop) shutdown()
    res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store", "x-reelio-control": instance })
    res.end(JSON.stringify({ state, port: publicPort, instance, id: runtime.id, version: runtime.version,
      supervisorPid: process.pid, backendPid: child?.pid }))
  })
  control.requestTimeout = 5000
  control.headersTimeout = 5000
  await new Promise((resolve, reject) => {
    control.once("error", reject)
    control.listen(controlPort(p), "127.0.0.1", resolve)
  })
  try {
    await atomic(stateFile(p), JSON.stringify({ token, instance }))
    const cwd = join(runtime.root, "app/backend")
    child = spawn(pythonPath(runtime), ["serve.py", "serve", String(port)], {
      cwd, env: { ...backendEnv(p, runtime), ...gatewayEnv(), REELIO_INSTANCE_ID: instance },
      stdio: ["pipe", "pipe", "inherit"], windowsHide: true,
    })
    child.stdin.on("error", () => {})
    const exited = new Promise(resolve => {
      child.once("error", error => { console.error(error.message); finished = true; resolve(1) })
      child.once("exit", code => { finished = true; resolve(code ?? 1) })
    })
    process.once("SIGTERM", shutdown)
    process.once("SIGINT", shutdown)
    const output = createInterface({ input: child.stdout })
    output.on("line", line => {
      if (!publicPort) {
        try {
          const reported = JSON.parse(line).port
          if (validPort(reported)) publicPort = reported
        } catch { /* regular backend output */ }
      }
      if (line.startsWith("{\"port\":")) return
      console.log(line)
    })

    const deadline = Date.now() + 20_000
    while (!finished && state === "starting" && Date.now() < deadline) {
      if (publicPort && await backendHealthy(publicPort, instance) && state === "starting") {
        state = "ready"
        console.log(`Reelio ${runtime.version} ready at ${origin(publicPort)}`)
        break
      }
      await delay(100)
    }
    if (state === "starting" && !finished) shutdown()
    const code = await exited
    if (code !== 0) console.error(`Backend exited with status ${code}.`)
  } finally {
    clearTimeout(timeout)
    await unlink(stateFile(p)).catch(error => { if (error.code !== "ENOENT") throw error })
    control.closeAllConnections()
    control.close()
  }
}

if (process.argv[1]?.endsWith("supervisor.mjs")) {
  supervise(await paths(process.argv[2]), Number(process.argv[3])).catch(error => {
    console.error(error.message)
    process.exitCode = 1
  })
}
