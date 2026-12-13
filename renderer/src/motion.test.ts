import { describe, expect, it } from "vitest"
import { activeElements, ease, evaluate, frameTime, interpolate, irisMask, transitionFrame, type MotionElement, type Transition } from "./motion"

const item: MotionElement = {
  id: "a", kind: "animated_text", start_us: 100_000, end_us: 1_100_000, layer: 0,
  transform: { x: 20, y: 50, width: 20, height: 20, anchor_x: 50, anchor_y: 50, scale: 1, rotation: 0, opacity: 1 },
  properties: {
    text: "test", subtitle: "", colour: "#FFFFFF", background: "#000000", accent: "#FF00FF",
    font_family: "DejaVu Sans", font_size: 50, font_weight: "bold", image_asset_id: null, from_value: 0,
    to_value: 100, progress: 100, bars: [],
  },
  keyframes: [], animations: [],
}

describe("exact timeline sampling", () => {
  it("maps fractional-rate frames to integer microseconds without cumulative drift", () => {
    expect([0, 1, 2, 30000].map((frame) => frameTime(frame, 30000, 1001))).toEqual([0, 33367, 66733, 1_001_000_000])
  })

  it("interpolates one property between anchors and holds the last keyframe", () => {
    const animated: MotionElement = { ...item, keyframes: [
      { property: "x", offset_us: 800_000, value: 80, easing: "ease_in" },
    ] }
    expect(evaluate(animated, 100_000).x).toBe(20)
    expect(evaluate(animated, 500_000).x).toBe(35)
    expect(evaluate(animated, 1_000_000).x).toBe(80)
    expect(evaluate(animated, 500_000).y).toBe(50)
    expect(ease(.25, "linear")).toBe(.25)
    expect(ease(.25, "ease_out")).toBe(.4375)
    expect(ease(.25, "ease_in_out")).toBe(.125)
  })

  it("samples primitive timing and position deterministically", () => {
    const animated: MotionElement = { ...item, animations: [
      { kind: "slide", delay_us: 0, duration_us: 200_000, direction: "left", easing: "linear", edge: "start", amount: 20 },
      { kind: "fade_out", delay_us: 0, duration_us: 200_000, direction: "left", easing: "linear", edge: "end", amount: 0 },
    ] }
    expect(evaluate(animated, 200_000).x).toBe(10)
    expect(evaluate(animated, 300_000).x).toBe(20)
    expect(evaluate(animated, 1_000_000).opacity).toBe(.5)
    for (const kind of ["scale", "rotation", "bounce", "spring", "reveal", "pop_in", "mask_reveal"] as const) {
      const test: MotionElement = { ...item, animations: [{ ...animated.animations[0], kind }] }
      expect(evaluate(test, 225_000)).toEqual(evaluate(test, 225_000))
      expect(evaluate(test, 300_000).scale).toBe(1)
    }
  })

  it("orders layers and uses half-open element ranges", () => {
    const elements = [{ ...item, id: "c", layer: 2 }, { ...item, id: "b" }, item]
    expect(activeElements(elements, 99_999)).toEqual([])
    expect(activeElements(elements, 100_000).map((entry) => entry.id)).toEqual(["a", "b", "c"])
    expect(activeElements(elements, 1_100_000)).toEqual([])
  })

  it("switches which edge image is used at the cut without extending the transition", () => {
    const transition: Transition = {
      kind: "crossfade", direction: "left", colour: "#000000", start_us: 800_000, cut_us: 1_000_000,
      end_us: 1_200_000, incoming: "incoming.png", outgoing: "outgoing.png",
    }
    expect(transitionFrame(transition, 799_999)).toBeNull()
    expect(transitionFrame(transition, 900_000)).toEqual({ before: true, image: "incoming.png", progress: .25 })
    expect(transitionFrame(transition, 1_000_000)).toEqual({ before: false, image: "outgoing.png", progress: .5 })
    expect(transitionFrame(transition, 1_200_000)).toBeNull()
  })
})

it("uses the layer-local content clock across a split and holds the last keyframe", () => {
  const layer = {
    transform: item.transform,
    keyframes: [{ property: "x", offset_us: 800_000, value: 80, easing: "ease_in" }] as MotionElement["keyframes"],
  }
  const rightContentOffset = 400_000
  expect(interpolate(layer, "x", rightContentOffset)).toBe(35)
  expect(interpolate(layer, "x", rightContentOffset + 700_000)).toBe(80)
})

it("opens an iris with opposite masks on the two sides of the cut", () => {
  expect(irisMask(true, 0)).toContain("#000 0%, transparent 0%")
  expect(irisMask(true, .5)).toContain("#000 50%, transparent 50%")
  expect(irisMask(false, .5)).toContain("transparent 50%, #000 50%")
  expect(irisMask(false, 0)).toContain("transparent 100%, #000 100%")
})
