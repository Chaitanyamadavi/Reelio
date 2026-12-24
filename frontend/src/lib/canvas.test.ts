import { expect, it } from "vitest"
import { centered, dimensions, manualRect, ratioChange, ratios, showcaseWindow, type Canvas } from "./canvas"

it("keeps every preset on the encoder grid and preserves the frame", () => {
  const value: Canvas = { aspect: "9:16", edge: 1080, framing: centered }
  const source = { width: 1920, height: 1080 }
  for (const r of ratios) {
    const next = ratioChange(value, r)
    expect(next.framing).toEqual(centered)
    const { width, height } = dimensions(next, source)
    expect((width % 2) + (height % 2)).toBe(0)
    if (r === "original") expect({ width, height }).toEqual(source)
    else if (r !== "custom") {
      const [w, h] = r.split(":").map(Number)
      expect(width * h).toBe(height * w)
    }
  }
  expect(dimensions({ ...value, edge: 720 }, source)).toEqual({ width: 720, height: 1280 })
  expect(dimensions({ ...value, aspect: "4:5" }, source)).toEqual({ width: 1080, height: 1350 })
})
it("matches the renderer's manual registration bars at 320 square", () => {
  const size = { width: 320, height: 320 }
  expect(
    manualRect({ mode: "manual", x: 0.25, y: 0.125, scale: 0.5 }, { width: 320, height: 180 }, size),
  ).toEqual({ width: 160, height: 90, x: 160, y: 156 })
})

it("constrains showcase windows and reserves heading space on landscape deliveries", () => {
  const source = { width: 1920, height: 1080 }
  expect(showcaseWindow({ width: 720, height: 1280 }, source, true, 0.9)).toEqual({ width: 648, height: 364 })
  expect(showcaseWindow({ width: 1280, height: 720 }, source, false, 1)).toEqual({ width: 948, height: 532 })
})
