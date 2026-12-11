import { spawnSync } from "node:child_process"
import { createHash, randomUUID } from "node:crypto"
import { access, constants, lstat, mkdir, readFile, realpath, rename, unlink, writeFile } from "node:fs/promises"
import { createServer } from "node:net"
import { homedir } from "node:os"
import { delimiter, dirname, isAbsolute, join, resolve } from "node:path"

export const windows = process.platform === "win32"
export const installationId = /^\d+\.\d+\.\d+(?:-[a-z0-9]+(?:[.-][a-z0-9]+)*)?_[a-f0-9]{32}$/
export const packageName = /^(?:@[a-z0-9][a-z0-9._-]*\/)?[a-z0-9][a-z0-9._-]*$/
export const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i

export async function paths(override) {
  const base = process.env.REELIO_HOME || (windows
    ? join(process.env.LOCALAPPDATA ?? join(homedir(), "AppData", "Local"), "Reelio")
    : process.platform === "darwin" ? join(homedir(), "Library", "Application Support", "Reelio")
      : join(process.env.XDG_DATA_HOME || join(homedir(), ".local", "share"), "reelio"))
  const requested = resolve(override ?? base)
  await directory(requested)
  const root = await realpath(requested)
  const result = { root }
  for (const child of ["apps", "cache", "config", "logs", "models", "projects", "state"]) {
    result[child] = join(root, child)
    await directory(result[child], true)
  }
  return result
}

export async function directory(path, privateMode = false) {
  await mkdir(path, { recursive: true, mode: 0o700 })
  const info = await lstat(path)
  if (!info.isDirectory() || (!windows && (info.uid !== process.getuid() || (info.mode & (privateMode ? 0o077 : 0o022))))) {
    throw new Error(`Use a real directory owned by your user and writable only by you: ${path}`)
  }
}

export async function file(path) {
  const info = await lstat(path).catch(error => {
    if (error.code !== "ENOENT") throw error
  })
  if (info && (!info.isFile() || info.nlink !== 1 ||
    (!windows && (info.uid !== process.getuid() || (info.mode & 0o022))))) {
    throw new Error(`Unexpected file type or permissions: ${path}`)
  }
  return info
}

export async function json(path) {
  const info = await file(path)
  if (!info) return null
  if (info.size > 4 * 1024 * 1024) throw new Error(`Configuration file is too large: ${path}`)
  return JSON.parse(await readFile(path, "utf8"))
}

export async function atomic(path, data) {
  const temp = join(dirname(path), `.reelio-${randomUUID()}.tmp`)
  await writeFile(temp, data, { flag: "wx", mode: 0o600 })
  try {
    await file(path)
    await rename(temp, path)
  } finally {
    await unlink(temp).catch(error => { if (error.code !== "ENOENT") throw error })
  }
}

export async function locked(p, task) {
  // A kernel-owned lease releases on process exit, including interrupted setup.
  // Collisions with another local application fail closed and do not disturb it.
  const digest = createHash("sha256").update(windows ? p.root.toLowerCase() : p.root).digest()
  const port = 16000 + digest.readUInt32LE(0) % 12000
  const server = createServer(socket => socket.destroy())
  await new Promise((resolve, reject) => {
    server.once("error", error => reject(error.code === "EADDRINUSE"
      ? new Error(`Another CLI operation or local service holds operation port ${port}. Retry shortly.`) : error))
    server.listen(port, "127.0.0.1", resolve)
  })
  try { return await task() } finally { await new Promise(resolve => server.close(resolve)) }
}

export async function executable(names, explicit) {
  if (explicit && !isAbsolute(explicit)) throw new Error(`Use an absolute executable path: ${explicit}`)
  const candidates = explicit ? [explicit] : names.flatMap(name => isAbsolute(name) ? [name] :
    (process.env.PATH ?? "").split(delimiter).filter(path => isAbsolute(path)).map(path =>
      join(path, windows && !name.endsWith(".exe") ? `${name}.exe` : name)))
  for (const path of candidates) {
    try {
      const resolved = await realpath(path)
      if (windows && !resolved.toLowerCase().endsWith(".exe")) continue
      await access(resolved, constants.X_OK)
      if ((await lstat(resolved)).isFile()) return resolved
    } catch (error) {
      if (!["ENOENT", "EACCES", "ENOTDIR"].includes(error.code)) throw error
    }
  }
  return null
}

export function cleanEnv() {
  const keep = /^(?:path|home|userprofile|systemroot|systemdrive|windir|comspec|pathext|appdata|localappdata|programfiles(?:\(x86\))?|tmpdir|tmp|temp|lang|lc_[a-z_]+|xdg_[a-z_]+|display|wayland_display|xauthority|dbus_session_bus_address|codex_home|claude_config_dir|https?_proxy|no_proxy|ssl_cert_file|ssl_cert_dir|cuda_visible_devices|nvidia_visible_devices)$/i
  return Object.fromEntries(Object.entries(process.env).filter(([key]) => keep.test(key)))
}

export function run(command, args, options = {}) {
  if (!command) return { status: 1, stdout: "", stderr: "Executable unavailable" }
  return spawnSync(command, args, {
    env: cleanEnv(), encoding: "utf8", timeout: 10_000, maxBuffer: 4 * 1024 * 1024, ...options,
  })
}

export async function active(p) {
  const record = await json(join(p.state, "current.json"))
  if (!record) return null
  return installed(p, record.id)
}

export async function installed(p, id) {
  if (typeof id !== "string" || !installationId.test(id)) throw new Error("Invalid installation ID.")
  const root = join(p.apps, id)
  const info = await lstat(root)
  if (!info.isDirectory()) throw new Error("Invalid installation directory.")
  const ready = await json(join(root, "ready.json"))
  if (!ready || ready.id !== id || !id.startsWith(`${ready.version}_`) || !packageName.test(ready.name ?? "")) throw new Error("Runtime setup is incomplete.")
  return { ...ready, root }
}
