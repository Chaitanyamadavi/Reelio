import { mkdir, readFile, rename, writeFile } from "node:fs/promises"
import { join, resolve } from "node:path"
import { fileURLToPath } from "node:url"
import { bundle } from "@remotion/bundler"
import { openBrowser, renderFrames, selectComposition } from "@remotion/renderer"

const work = resolve(process.argv[2] ?? "")
const browserExecutable = process.argv[3]
const concurrency = Number(process.argv[4])
const statusPath = join(work, "motion-status.json")

async function status(value) {
  await writeFile(statusPath + ".tmp", JSON.stringify(value))
  await rename(statusPath + ".tmp", statusPath)
}

const safeImage = (name) => typeof name === "string" && /^(?:asset|edge)-[0-9a-f]{32}(?:-last)?\.png$/.test(name)

/** @param {import("./src/motion").Manifest} manifest */
function verify(manifest) {
  const { version, width, height, frames, numerator, denominator, elements, transitions, images, windows } = manifest
  if (version !== 1 || ![width, height, frames, numerator, denominator].every((v) => Number.isSafeInteger(v) && v > 0)) {
    throw new Error("Invalid renderer manifest dimensions, timing, or version.")
  }
  if (width > 3840 || height > 3840 || !Array.isArray(elements) || elements.length > 64 ||
      !Array.isArray(transitions) || transitions.length > 20 || !Array.isArray(windows) || windows.length > 32 ||
      !Object.values(images).every(safeImage) ||
      !transitions.every((item) => safeImage(item.outgoing) && safeImage(item.incoming))) {
    throw new Error("Invalid renderer manifest assets or complexity.")
  }
  let position = 0
  let frameCount = 0
  for (const window of windows) {
    if (![window.start, window.end].every(Number.isSafeInteger) || window.start < position ||
        window.end <= window.start || window.end > frames) {
      throw new Error("Invalid transparent frame range.")
    }
    frameCount += window.end - window.start
    position = window.end
  }
  if (frameCount === 0 || frameCount > 6000 || frameCount * width * height > 8_000_000_000) {
    throw new Error("Transparent rendering exceeds the configured frame budget.")
  }
  return frameCount
}

let browser
let stage = "bundle"
try {
  if (!process.argv[2] || !browserExecutable || !Number.isInteger(concurrency) || concurrency < 1 || concurrency > 4) {
    throw new Error("Invalid renderer launch configuration.")
  }
  const manifest = JSON.parse(await readFile(join(work, "motion.json"), "utf8"))
  const frameCount = verify(manifest)
  await status({ stage: "bundling", progress: 0 })
  const serveUrl = await bundle({
    entryPoint: fileURLToPath(new URL("./src/composition.tsx", import.meta.url)),
    publicDir: join(work, "motion-assets"), outDir: join(work, "motion-bundle"),
    enableCaching: false, askAIEnabled: false, interactivityEnabled: false,
    // Limit simultaneous module builds on the same machine that is editing footage.
    webpackOverride: (config) => ({ ...config, parallelism: Math.min(config.parallelism ?? 100, concurrency * 4) }),
  })
  stage = "browser"
  browser = await openBrowser("chrome", {
    browserExecutable, logLevel: "error", chromeMode: "chrome-for-testing",
    chromiumOptions: { disableWebSecurity: false, enableMultiProcessOnLinux: true, flags: { "disable-gpu": true } },
  })
  const inputProps = { manifest }
  const composition = await selectComposition({ serveUrl, id: "ReelioMotion", inputProps, puppeteerInstance: browser, logLevel: "error" })
  const frames = []
  const windowForFrame = new Map()
  for (const [index, window] of manifest.windows.entries()) {
    await mkdir(join(work, "motion-frames-" + index))
    for (let frame = window.start; frame < window.end; frame++) {
      frames.push(frame)
      windowForFrame.set(frame, index)
    }
  }
  stage = "frames"
  let progress = Promise.resolve()
  await renderFrames({
    serveUrl, inputProps, composition, frames, concurrency, puppeteerInstance: browser,
    logLevel: "error", outputDir: null, imageFormat: "png", muted: true,
    timeoutInMilliseconds: 30_000,
    onStart: () => {},
    onFrameUpdate: (count) => {
      if (count % 8 === 0 || count === frameCount) {
        progress = progress.then(() => status({ stage: "frames", progress: count / frameCount }))
      }
    },
    onFrameBuffer: async (buffer, frame) => {
      const index = windowForFrame.get(frame)
      if (index === undefined) throw new Error("Renderer returned an unrequested frame.")
      const local = frame - manifest.windows[index].start
      await writeFile(join(work, "motion-frames-" + index, "frame-" + String(local).padStart(6, "0") + ".png"), buffer, { flag: "wx" })
    },
  })
  await progress
  await status({ stage: "complete", progress: 1 })
} catch (error) {
  console.error(error instanceof Error ? error.stack : String(error))
  await status({ stage: "failed", code: stage }).catch(() => {})
  process.exitCode = 1
} finally {
  await browser?.close({ silent: true })
  // A failed SDK launch may leave browser streams open in this one-shot worker.
  if (!browser && process.exitCode) process.exit(process.exitCode)
}
