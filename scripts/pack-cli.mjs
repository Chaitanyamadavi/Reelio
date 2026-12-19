import { createHash } from "node:crypto"
import { chmod, cp, mkdtemp, mkdir, readFile, readdir, rm, writeFile } from "node:fs/promises"
import { tmpdir } from "node:os"
import { dirname, join, relative, resolve } from "node:path"
import { spawnSync } from "node:child_process"
import { fileURLToPath } from "node:url"

const root = fileURLToPath(new URL("../", import.meta.url))
const output = resolve(process.argv[2] ?? join(root, "artifacts/cli-distribution"))
const stage = await mkdtemp(join(tmpdir(), "reelio-pack-"))
const metadata = JSON.parse(await readFile(join(root, "cli/package.json"), "utf8"))
metadata.name = process.env.REELIO_PACKAGE_NAME ?? metadata.name
metadata.version = process.env.REELIO_PACKAGE_VERSION ?? metadata.version
if (!/^(?:@[a-z0-9][a-z0-9._-]*\/)?[a-z0-9][a-z0-9._-]*$/.test(metadata.name) ||
    !/^\d+\.\d+\.\d+(?:-[a-z0-9]+(?:[.-][a-z0-9]+)*)?$/.test(metadata.version)) {
  throw new Error("Invalid npm package name or version.")
}

function npm(args, cwd, env = process.env) {
  const result = spawnSync(process.execPath, [process.env.npm_execpath, ...args], { cwd, env, stdio: "inherit" })
  if (result.status !== 0) throw new Error(`npm ${args[0]} failed`)
}

async function copy(from, to, filter) {
  await mkdir(dirname(join(stage, to)), { recursive: true })
  await cp(join(root, from), join(stage, to), { recursive: true, filter })
}

async function hashes(directory) {
  const files = (await readdir(directory, { recursive: true, withFileTypes: true }))
    .filter(entry => entry.isFile()).map(entry => join(entry.parentPath, entry.name)).sort()
  return Object.fromEntries(await Promise.all(files.map(async file => [
    relative(stage, file).replaceAll("\\", "/"),
    createHash("sha256").update(await readFile(file)).digest("hex"),
  ])))
}

try {
  npm(["run", "build", "--workspace", "@reelio/frontend", "--", "--emptyOutDir", "--outDir", join(stage, "payload/web")],
    root, { ...process.env, VITE_REELIO_PACKAGED: "1" })
  for (const file of await readdir(join(root, "cli"))) {
    if (file.endsWith(".mjs") && !file.endsWith(".test.mjs")) await copy(`cli/${file}`, file)
  }
  for (const name of ["api", "capture", "clipping", "core", "director", "mcp", "render", "transcribe", "workflow", "gateway", "intelligence"]) {
    await copy(`backend/reelio_${name}`, `payload/backend/reelio_${name}`, file =>
      !/(?:^|[/\\])(?:__pycache__|demo\.py|\w+_demo\.py)$/.test(file))
  }
  for (const file of [
    "backend/pyproject.toml", "backend/uv.lock", "package.json", "package-lock.json",
    "frontend/package.json", "renderer/package.json", "renderer/render.mjs", "renderer/src",
  ]) await copy(file, `payload/${file}`, path => !path.endsWith(".test.tsx") && !path.endsWith(".test.ts"))
  await copy("cli/serve.py", "payload/backend/serve.py")
  await copy("docs/install.md", "README.md")
  await copy("LICENSE", "LICENSE")

  // Collect the upstream notices for libraries bundled by Vite, including fonts.
  const packages = [
    "react", "react-dom", "scheduler", "@radix-ui/react-slot", "@radix-ui/react-compose-refs",
    "class-variance-authority", "clsx", "lucide-react", "tailwind-merge",
    "tailwindcss", "@fontsource-variable/geist",
  ]
  const notices = []
  for (const name of packages) {
    const locations = [join(root, "frontend/node_modules", name), join(root, "node_modules", name)]
    let found = false
    for (const location of locations) {
      const entries = await readdir(location).catch(error => {
        if (error.code !== "ENOENT") throw error
        return []
      })
      for (const file of entries.filter(name => /^(?:licen[cs]e|notice|ofl)(?:\.|$)/i.test(name))) {
        notices.push(`${name} / ${file}\n\n${await readFile(join(location, file), "utf8")}`)
        found = true
      }
      if (found) break
    }
    if (!found) throw new Error(`Missing notice for ${name}`)
  }
  notices.push(await readFile(join(root, "frontend/src/assets/NOTICE.md"), "utf8"))
  await writeFile(join(stage, "NOTICE"), notices.join("\n\n" + "-".repeat(60) + "\n\n"))
  await writeFile(join(stage, "package.json"), JSON.stringify(metadata, null, 2))
  for (const entry of await readdir(stage, { recursive: true, withFileTypes: true })) {
    if (entry.isSymbolicLink()) throw new Error(`Unexpected release symlink: ${entry.name}`)
    const path = join(entry.parentPath, entry.name)
    await chmod(path, entry.isDirectory() || path === join(stage, "bin.mjs") ? 0o755 : 0o644)
  }
  const files = await hashes(stage)
  await writeFile(join(stage, "manifest.json"), JSON.stringify({ schema: 1, files }, null, 2))
  await mkdir(output, { recursive: true })
  npm(["pack", "--ignore-scripts", "--json", "--pack-destination", output, "--cache", join(stage, ".pack-cache")], stage)
} finally {
  await rm(stage, { recursive: true, force: true })
}
