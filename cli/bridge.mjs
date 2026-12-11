import { lstat, readFile } from "node:fs/promises"
import { dirname, join } from "node:path"
import { fileURLToPath, pathToFileURL } from "node:url"

// This stable path lives outside npm and npx caches. It follows the selected
// installation, so MCP configuration survives upgrades and package reinstalls.
const home = dirname(fileURLToPath(import.meta.url))
try {
  const { id } = JSON.parse(await readFile(join(home, "state/current.json"), "utf8"))
  if (!/^\d+\.\d+\.\d+(?:-[a-z0-9]+(?:[.-][a-z0-9]+)*)?_[a-f0-9]{32}$/.test(id) ||
      !(await lstat(join(home, "apps", id))).isDirectory()) throw new Error("Invalid Reelio installation.")
  const { stdio } = await import(pathToFileURL(join(home, "apps", id, "cli/mcp.mjs")).href)
  await stdio(home, process.argv.slice(2))
} catch (error) {
  console.error(`Reelio MCP: ${error.message}`)
  process.exitCode = 1
}
