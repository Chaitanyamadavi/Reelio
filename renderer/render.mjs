import { link, mkdir, readFile, rename, writeFile } from "node:fs/promises"
import { join, resolve } from "node:path"
import { fileURLToPath } from "node:url"
import { execFile } from "node:child_process"
import { promisify } from "node:util"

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
  const scenes = manifest.scenes ?? []
  const videos = Object.values(manifest.videos ?? {})
  if (!Array.isArray(scenes) || scenes.length > 60 ||
      scenes.some((scene) => !Array.isArray(scene.layers) || scene.layers.length > 32) ||
      !videos.every((video) => /^scene-[0-9a-f]{32}\.mp4$/.test(video.filename))) {
    throw new Error("Invalid scene assets or complexity.")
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

function staticArtwork(manifest) {
  const scene = manifest.scenes?.[0]
  return manifest.scenes?.length === 1 && manifest.windows.length === 1 &&
    !manifest.elements.length && !manifest.transitions.length && !Object.keys(manifest.videos ?? {}).length &&
    !scene.transition && scene.layers.every((layer) =>
      !layer.start_us && layer.end_us == null && !layer.keyframes.length && !layer.motion &&
      ["text", "shape", "gradient", "image", "device", "browser", "audio"].includes(layer.kind)
    )
}

async function renderLayer(layer, serveUrl, browser, total, completed) {
  const { renderFrames, selectComposition } = await import("@remotion/renderer")
  const { manifest, folder, frameCount } = layer
  const inputProps = { manifest }
  const composition = await selectComposition({ serveUrl, id: "ReelioMotion", inputProps, puppeteerInstance: browser, logLevel: "error" })
  const frames = []
  const still = staticArtwork(manifest)
  const windowForFrame = new Map()
  for (const [index, window] of manifest.windows.entries()) {
    await mkdir(join(folder, "motion-frames-" + index))
    for (let frame = window.start; frame < window.end; frame++) {
      if (!still || frame === window.start) {
        frames.push(frame)
        windowForFrame.set(frame, index)
      }
    }
  }
  let progress = Promise.resolve()
  await renderFrames({
    serveUrl, inputProps, composition, frames, concurrency, puppeteerInstance: browser,
    logLevel: "error", outputDir: null, imageFormat: "png", muted: true,
    timeoutInMilliseconds: 30_000, offthreadVideoThreads: 1, offthreadVideoCacheSizeInBytes: 32 * 1024 * 1024,
    onStart: () => {},
    onFrameUpdate: (count) => {
      if (count % 8 === 0 || count === frameCount) {
        progress = progress.then(() => status({ stage: "frames", progress: (completed + count) / total }))
      }
    },
    onFrameBuffer: async (buffer, frame) => {
      const index = windowForFrame.get(frame)
      if (index === undefined) throw new Error("Renderer returned an unrequested frame.")
      const local = frame - manifest.windows[index].start
      await writeFile(join(folder, "motion-frames-" + index, "frame-" + String(local).padStart(6, "0") + ".png"), buffer, { flag: "wx" })
    },
  })
  await progress
  if (still) {
    const folderName = join(folder, "motion-frames-0")
    const first = join(folderName, "frame-000000.png")
    for (let frame = 1; frame < frameCount; frame++) {
      await link(first, join(folderName, "frame-" + String(frame).padStart(6, "0") + ".png"))
    }
    await status({ stage: "frames", progress: (completed + frameCount) / total })
  }
}

const entry = fileURLToPath(import.meta.url)
const bundleDir = join(work, "motion-bundle")

async function buildBundle() {
  const { bundle } = await import("@remotion/bundler")
  await bundle({
    entryPoint: fileURLToPath(new URL("./src/composition.tsx", import.meta.url)),
    publicDir: join(work, "motion-assets"), outDir: bundleDir,
    enableCaching: false, askAIEnabled: false, interactivityEnabled: false,
    webpackOverride: (config) => ({ ...config, parallelism: Math.min(config.parallelism ?? 100, concurrency * 4) }),
  })
}

if (process.argv[5] === "bundle") {
  await buildBundle()
  process.exit(0)
}

let browser
let stage = "bundle"
try {
  if (!process.argv[2] || !browserExecutable || !Number.isInteger(concurrency) || concurrency < 1 || concurrency > 4) {
    throw new Error("Invalid renderer launch configuration.")
  }
  const folders = process.argv[5] === "depth" ? [work, join(work, "behind")] : [work]
  const layers = await Promise.all(folders.map(async (folder) => {
    const manifest = JSON.parse(await readFile(join(folder, "motion.json"), "utf8"))
    return { folder, manifest, frameCount: verify(manifest) }
  }))
  const total = layers.reduce((sum, layer) => sum + layer.frameCount, 0)
  const pixels = layers.reduce((sum, layer) => sum + layer.frameCount * layer.manifest.width * layer.manifest.height, 0)
  if (total > 6000 || pixels > 8_000_000_000) throw new Error("Combined depth layers exceed the frame budget.")
  await status({ stage: "bundling", progress: 0 })
  // Let webpack exit before opening Chromium so their working sets do not overlap.
  await promisify(execFile)(process.execPath, ["--max-old-space-size=384", entry, work, browserExecutable, String(concurrency), "bundle"])
  const { openBrowser } = await import("@remotion/renderer")
  const serveUrl = bundleDir
  stage = "browser"
  browser = await openBrowser("chrome", {
    browserExecutable, logLevel: "error", chromeMode: "chrome-for-testing",
    chromiumOptions: {
      disableWebSecurity: false, enableMultiProcessOnLinux: true,
      flags: { "disable-gpu": true, "renderer-process-limit": String(concurrency + 1) },
    },
  })
  stage = "frames"
  let completed = 0
  for (const layer of layers) {
    await renderLayer(layer, serveUrl, browser, total, completed)
    completed += layer.frameCount
  }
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
