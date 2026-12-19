import { createHash, randomUUID } from "node:crypto"
import { cp, lstat, mkdir, readFile, readdir, realpath, rm, statfs, writeFile } from "node:fs/promises"
import { arch, freemem, platform, totalmem } from "node:os"
import { dirname, isAbsolute, join, sep } from "node:path"
import { active, atomic, cleanEnv, directory, executable, file, installationId, json, packageName, run, windows } from "./common.mjs"

const mib = 1024 ** 2
const registry = "https://registry.npmjs.org/"

export function compareVersions(left, right) {
  const parts = version => {
    if (!installationId.test(`${version}_${"0".repeat(32)}`)) throw new Error("Invalid Reelio version.")
    const [release, ...suffix] = version.split("-")
    return [...release.split("."), ...(suffix.length ? suffix.join("-").split(".") : [])]
  }
  const a = parts(left)
  const b = parts(right)
  for (let index = 0; index < Math.max(a.length, b.length); index++) {
    const x = a[index]
    const y = b[index]
    if (x === y) continue
    if (x === undefined) return index === 3 ? 1 : -1
    if (y === undefined) return index === 3 ? -1 : 1
    const numericX = /^\d+$/.test(x)
    const numericY = /^\d+$/.test(y)
    if (numericX && numericY) {
      if (BigInt(x) === BigInt(y)) continue
      return BigInt(x) > BigInt(y) ? 1 : -1
    }
    if (numericX !== numericY) return numericX ? -1 : 1
    return x > y ? 1 : -1
  }
  return 0
}

// The launcher comes from the operator's existing npm installation. Registry
// metadata alone cannot authorize selecting a new application runtime.
export async function bundledUpgrade(p, source, current) {
  const manifest = await lstat(join(source, "manifest.json")).catch(error => {
    if (error.code !== "ENOENT") throw error
  })
  if (!manifest) return null
  const { name, version } = JSON.parse(await readFile(join(source, "package.json"), "utf8"))
  if (name !== current.name || compareVersions(version, current.version) <= 0) return null
  const { automaticUpgradeAfter } = await json(join(p.state, "current.json"))
  if (automaticUpgradeAfter && compareVersions(version, automaticUpgradeAfter) <= 0) return null
  return version
}

export const supportedNode = version => {
  const [major, minor] = version.replace(/^v/, "").split(".").map(Number)
  return major === 22 && minor >= 13 || major === 24 || major >= 26
}
const chromium = windows
  ? ["chrome", "msedge", ...[process.env.PROGRAMFILES, process.env["PROGRAMFILES(X86)"], process.env.LOCALAPPDATA]
    .filter(Boolean).flatMap(root => [join(root, "Google/Chrome/Application/chrome.exe"), join(root, "Microsoft/Edge/Application/msedge.exe")])]
  : ["chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome-headless-shell",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium"]

export async function npmPath() {
  const candidates = [
    process.env.npm_execpath,
    join(dirname(process.execPath), "node_modules/npm/bin/npm-cli.js"),
    join(dirname(process.execPath), "../lib/node_modules/npm/bin/npm-cli.js"),
    "/usr/share/nodejs/npm/bin/npm-cli.js",
  ]
  const npm = await executable(["npm"])
  if (npm?.endsWith("npm-cli.js")) return npm
  for (const path of candidates.filter(Boolean)) {
    if (!isAbsolute(path) || !path.endsWith("npm-cli.js")) continue
    const resolved = await realpath(path).catch(() => null)
    if (resolved && (await lstat(resolved).catch(() => null))?.isFile()) return resolved
  }
  return null
}

async function binaries(options, saved) {
  const tools = {}
  for (const [name, candidates] of Object.entries({
    uv: ["uv"], ffmpeg: ["ffmpeg"], ffprobe: ["ffprobe"], chrome: chromium,
    python: [windows ? "python" : "python3.12", "python3"],
  })) tools[name] = await executable(candidates, options[name] ?? saved?.[name])
  if ((!tools.python || !/^Python 3\.12\./.test(run(tools.python, ["-I", "--version"]).stdout ?? "")) &&
      !options.python && !saved?.python && tools.uv) {
    const found = run(tools.uv, ["python", "find", "3.12", "--no-project", "--no-config", "--no-python-downloads"])
    if (found.status === 0) tools.python = await executable([], found.stdout.trim())
  }
  tools.npm = await npmPath()
  return tools
}

export async function inspect(p, options = {}, saved) {
  const tools = await binaries(options, saved)
  const disk = await statfs(p.root)
  const spaceMiB = Math.floor(disk.bavail * disk.bsize / mib)
  const call = (tool, args) => run(tools[tool], args.slice())
  const version = (tool, args, pattern) => {
    const result = call(tool, args)
    return result.status === 0 ? (result.stdout + result.stderr).match(pattern)?.[0] ?? null : null
  }
  const versions = {
    node: process.version,
    python: version("python", ["-I", "--version"], /Python 3\.12\.\d+/),
    uv: version("uv", ["--version"], /uv \d+\.\d+\.\d+/),
    ffmpeg: version("ffmpeg", ["-version"], /ffmpeg version \S+/),
    ffprobe: version("ffprobe", ["-version"], /ffprobe version \S+/),
    chrome: version("chrome", ["--version"], /(?:Chromium|Chrome(?: for Testing)?|Microsoft Edge) [\d.]+/),
  }
  // Chrome on Windows is a GUI executable and may not print --version.
  if (!versions.chrome && windows && tools.chrome) {
    const powershell = await executable(["powershell"])
    const result = run(powershell, ["-NoProfile", "-NonInteractive", "-Command",
      "(Get-Item -LiteralPath $env:REELIO_CHROME_FILE).VersionInfo.ProductVersion"],
    { env: { ...cleanEnv(), REELIO_CHROME_FILE: tools.chrome } })
    if (result.status === 0 && /^\d+(?:\.\d+){2,3}$/.test(result.stdout.trim())) versions.chrome = result.stdout.trim()
  }
  const ffmpeg = call("ffmpeg", ["-hide_banner", "-encoders"]).stdout ?? ""
  const filters = call("ffmpeg", ["-hide_banner", "-filters"]).stdout ?? ""
  const protocols = call("ffmpeg", ["-hide_banner", "-protocols"]).stdout ?? ""
  const capabilities = {
    h264: /\blibx264\b/.test(ffmpeg), aac: /\baac\b/.test(ffmpeg), subtitles: /\bsubtitles\b/.test(filters),
    secureFd: /^\s+fd\s*$/m.test(protocols),
    nvenc: /\bh264_nvenc\b/.test(ffmpeg) && call("ffmpeg", ["-v", "error", "-f", "lavfi", "-i",
      "color=s=128x128:d=0.1", "-frames:v", "1", "-c:v", "h264_nvenc", "-f", "null", "-"]).status === 0,
  }
  const problems = []
  if (!["linux", "darwin", "win32"].includes(platform()) || !["x64", "arm64"].includes(arch())) problems.push("OS or CPU architecture is unsupported.")
  if (!supportedNode(process.version)) problems.push("Use Node 22.13+, 24.x, or 26+.")
  if (!versions.python) problems.push("Install CPython 3.12 or pass --python with an absolute executable path.")
  if (!versions.uv) problems.push("Install uv from Astral and add it to PATH.")
  if (!tools.npm) problems.push("Install npm alongside Node.js.")
  if (!versions.ffprobe || !capabilities.h264 || !capabilities.aac || !capabilities.subtitles || !capabilities.secureFd) {
    problems.push("Install FFprobe and FFmpeg with libx264, AAC, libass/subtitles and the fd protocol.")
  }
  if (!versions.chrome) problems.push("Install Chrome or Chromium; use --chrome with the executable path if necessary.")
  const warnings = []
  if (totalmem() < 4 * 1024 ** 3) warnings.push("Less than 4 GiB RAM. Large jobs may be refused by the media resource guard.")
  if (platform() !== "linux") warnings.push("This platform is designed for local use but has not been verified.")
  return { tools, versions, capabilities, platform: platform(), arch: arch(), spaceMiB,
    totalMiB: Math.floor(totalmem() / mib), availableMiB: Math.floor(freemem() / mib), problems, warnings }
}

async function sha256(path) {
  return createHash("sha256").update(await readFile(path)).digest("hex")
}

export async function verifyPackage(source) {
  async function packagedJson(name) {
    const path = join(source, name)
    const info = await lstat(path).catch(error => {
      if (error.code !== "ENOENT") throw error
    })
    if (!info?.isFile() || info.size > 4 * mib) throw new Error(`Missing or invalid package file: ${name}`)
    return JSON.parse(await readFile(path, "utf8"))
  }
  const manifest = await packagedJson("manifest.json")
  if (manifest?.schema !== 1 || !manifest.files || !Object.keys(manifest.files).length) {
    throw new Error("This is not a built Reelio npm package. Run npm run pack:cli.")
  }
  const required = new Set(["package.json", "bin.mjs", "bridge.mjs", "supervisor.mjs", "payload/web/index.html",
    "payload/backend/serve.py", "payload/backend/uv.lock", "payload/backend/pyproject.toml", "payload/package-lock.json"])
  const entries = await readdir(source, { recursive: true, withFileTypes: true })
  let count = 0
  for (const entry of entries) {
    const relative = join(entry.parentPath, entry.name).slice(source.length + 1).split(sep).join("/")
    if (entry.isDirectory()) {
      if (!relative.startsWith("payload/") && relative !== "payload") throw new Error(`Unexpected package directory: ${relative}`)
      continue
    }
    if (!entry.isFile()) throw new Error(`Unexpected package entry: ${relative}`)
    if (relative === "manifest.json") continue
    const expected = Object.hasOwn(manifest.files, relative) && manifest.files[relative]
    if (!expected || !/^[0-9a-f]{64}$/.test(expected) || await sha256(join(source, relative)) !== expected) {
      throw new Error(`Package integrity check failed: ${relative}`)
    }
    required.delete(relative)
    count++
  }
  if (required.size || count !== Object.keys(manifest.files).length) throw new Error("Package manifest does not match its files.")
  const metadata = await packagedJson("package.json")
  if (!packageName.test(metadata.name ?? "") || !installationId.test(`${metadata.version}_${"0".repeat(32)}`) || metadata.bin?.reelio !== "./bin.mjs" ||
      Object.keys(metadata.dependencies ?? {}).length || Object.keys(metadata.scripts ?? {}).length) {
    throw new Error("Unexpected Reelio package metadata.")
  }
  const lock = await packagedJson("payload/package-lock.json")
  for (const [name, item] of Object.entries(lock.packages)) {
    if (item.link && ["frontend", "renderer"].includes(item.resolved)) continue
    if (["", "frontend", "renderer"].includes(name) ||
        (item.inBundle && item.dev && name.startsWith("node_modules/@tailwindcss/oxide-wasm32-wasi/node_modules/"))) continue
    if (!item.resolved?.startsWith(registry) || !/^sha512-[A-Za-z0-9+/]+=*$/.test(item.integrity ?? "")) {
      throw new Error(`Unapproved npm dependency source or integrity: ${name}`)
    }
  }
  const pythonLock = await readFile(join(source, "payload/backend/uv.lock"), "utf8")
  const sources = pythonLock.match(/^source = .+$/gm) ?? []
  if (!sources.length || sources.some(line => !['source = { virtual = "." }', 'source = { registry = "https://pypi.org/simple" }'].includes(line)) ||
      [...pythonLock.matchAll(/url = "([^"]+)"/g)].some(match => !match[1].startsWith("https://files.pythonhosted.org/"))) {
    throw new Error("Unapproved Python dependency source.")
  }
  return { ...metadata, digest: await sha256(join(source, "manifest.json")) }
}

export function pythonPath(runtime) {
  return join(runtime.root, "venv", windows ? "Scripts/python.exe" : "bin/python")
}

export function backendEnv(p, runtime) {
  return {
    ...cleanEnv(),
    PYTHONPATH: join(runtime.root, "app/backend"),
    PYTHONDONTWRITEBYTECODE: "1",
    PYTHONNOUSERSITE: "1",
    REELIO_PROJECTS_DIR: p.projects,
    REELIO_FRONTEND_DIR: join(runtime.root, "app/web"),
    REELIO_WHISPER_CACHE: join(p.models, "whisper"),
    REELIO_SEGMENTATION_MODEL: join(p.models, "selfie_segmenter_landscape.tflite"),
    REELIO_FFMPEG: runtime.tools.ffmpeg,
    REELIO_FFPROBE: runtime.tools.ffprobe,
    REELIO_CHROME: runtime.tools.chrome,
    REELIO_NODE: process.execPath,
    REELIO_MOTION_CACHE_MIB: String(runtime.motionCache),
    REELIO_MASK_CACHE_MIB: String(runtime.maskCache),
  }
}

export async function npmOptions(p) {
  const cache = join(p.cache, "npm")
  await directory(cache, true)
  const config = ["empty-npmrc", "empty-global-npmrc"].map(name => join(p.config, name))
  for (const path of config) {
    const info = await file(path)
    if (!info) await writeFile(path, "", { flag: "wx", mode: 0o600 })
    else if (info.size) throw new Error(`Expected an empty npm configuration at ${path}.`)
  }
  return ["--ignore-scripts", "--no-audit", "--no-fund", "--no-update-notifier", "--registry", registry,
    "--cache", cache, "--userconfig", config[0], "--globalconfig", config[1]]
}

export async function install(p, source, options, expectedName, approve) {
  const metadata = await verifyPackage(source)
  if (expectedName && metadata.name !== expectedName) throw new Error("Update uses a different npm package name.")
  const previous = await active(p)
  const preferences = join(p.config, "install.json")
  const saved = previous ?? await json(preferences)
  const dependencies = await inspect(p, options, saved?.tools)
  if (dependencies.problems.length) throw new Error(dependencies.problems.join("\n"))
  const sameTools = JSON.stringify(previous?.tools) === JSON.stringify(dependencies.tools)
  const motionCache = options.motionCache ?? saved?.motionCache ?? 512
  const maskCache = options.maskCache ?? saved?.maskCache ?? 256
  const extended = options.extended || saved?.extended || false
  const renderer = options.renderer || saved?.renderer || false
  if (!options.repair && previous?.digest === metadata.digest && sameTools &&
      previous.extended === extended && previous.renderer === renderer &&
      previous.motionCache === motionCache && previous.maskCache === maskCache) return previous

  if (dependencies.spaceMiB < (extended || renderer ? 1600 : 600)) throw new Error("Insufficient free disk space for setup.")
  console.error(`Setup will install locked packages in ${p.apps} and cache downloads in ${p.cache}.`)
  console.error(`Approximate downloads: 15 MiB core Python wheels${extended ? ", up to 400 MiB optional Python wheels" : ""}${renderer ? ", up to 250 MiB Remotion/npm artifacts" : ""}. No model weights or browsers included.`)
  if (renderer) console.error("Remotion is subject to its own usage and automation terms. Review https://www.remotion.dev/docs/license.")
  if (renderer && options.renderer && !options.acceptRemotion) throw new Error("Review Remotion's terms, then pass --accept-remotion if you are authorized to use it.")
  if (!options.offline && !await approve("Download the locked runtime dependencies?", options.approveDownloads)) {
    throw new Error("Review setup and rerun with --approve-downloads, or use --offline with a populated Reelio cache.")
  }

  await directory(join(p.cache, "uv"), true)
  const id = `${metadata.version}_${randomUUID().replaceAll("-", "")}`
  const root = join(p.apps, id)
  // An uncommitted generation has no ready marker and can be discarded safely
  // after an interrupted setup. A selected installation is never replaced in place.
  for (const entry of await readdir(p.apps, { withFileTypes: true })) {
    if (entry.isDirectory() && installationId.test(entry.name) && !await file(join(p.apps, entry.name, "ready.json")) &&
        Date.now() - (await lstat(join(p.apps, entry.name))).mtimeMs > 86_400_000) {
      await rm(join(p.apps, entry.name), { recursive: true })
    }
  }
  await mkdir(root, { mode: 0o700 })
  const runtime = {
    id, root, version: metadata.version, name: metadata.name, digest: metadata.digest,
    tools: dependencies.tools, versions: dependencies.versions, extended, renderer, motionCache, maskCache,
  }
  try {
    await cp(join(source, "payload"), join(root, "app"), { recursive: true })
    await mkdir(join(root, "cli"), { mode: 0o700 })
    for (const name of ["bin.mjs", "common.mjs", "runtime.mjs", "supervisor.mjs", "mcp.mjs", "bridge.mjs", "package.json"]) {
      await cp(join(source, name), join(root, "cli", name))
    }
    const uvArgs = ["sync", "--locked", "--no-dev", "--no-install-project", "--no-python-downloads", "--no-config",
      "--no-build", "--link-mode", "copy", "--python", dependencies.tools.python]
    if (extended) uvArgs.push("--extra", "capture", "--extra", "transcription", "--extra", "camera", "--extra", "visual", "--extra", "intelligence")
    if (options.offline) uvArgs.push("--offline")
    const sync = run(dependencies.tools.uv, uvArgs, {
      cwd: join(root, "app/backend"),
      env: { ...cleanEnv(), UV_PROJECT_ENVIRONMENT: join(root, "venv"), UV_CACHE_DIR: join(p.cache, "uv") },
      timeout: 900_000, stdio: "inherit",
    })
    if (sync.status !== 0) throw new Error("Locked Python setup failed. Retry setup to repair the installation.")
    if (renderer) {
      const install = run(process.execPath, [dependencies.tools.npm, "ci", "--omit=dev", "--workspace", "@reelio/renderer",
        ...await npmOptions(p), ...(options.offline ? ["--offline"] : [])],
      { cwd: join(root, "app"), timeout: 900_000, stdio: "inherit" })
      if (install.status !== 0) throw new Error("Locked Remotion setup failed.")
      const check = run(process.execPath, ["--input-type=module", "-e", 'await import("@remotion/bundler"); await import("@remotion/renderer")'],
        { cwd: join(root, "app/renderer") })
      if (check.status !== 0) throw new Error(`Remotion import verification failed: ${check.stderr}`)
    }
    const python = pythonPath(runtime)
    const cwd = join(root, "app/backend")
    const imports = "import reelio_api.main, reelio_mcp" +
      (extended ? ", playwright, faster_whisper, cv2, ai_edge_litert" : "")
    const check = run(python, ["-c", imports], { cwd, env: backendEnv(p, runtime), timeout: 30_000 })
    if (check.status !== 0) throw new Error(`Python runtime verification failed: ${check.stderr}`)
    const schema = run(python, ["serve.py", "check", p.projects], { cwd, env: backendEnv(p, runtime), timeout: 60_000 })
    if (schema.status !== 0) throw new Error(`Installation cannot read the current project schema: ${schema.stderr.trim()}`)
    await atomic(join(root, "ready.json"), JSON.stringify(runtime))
    await atomic(join(p.root, "mcp-bridge.mjs"), await readFile(join(source, "bridge.mjs")))
    await atomic(preferences, JSON.stringify({ tools: runtime.tools, motionCache, maskCache, extended, renderer }))
    await atomic(join(p.state, "current.json"), JSON.stringify({ id, previous: previous?.id }))
    return runtime
  } catch (error) {
    if ((await active(p))?.id !== id) await rm(root, { recursive: true, force: true })
    throw error
  }
}
