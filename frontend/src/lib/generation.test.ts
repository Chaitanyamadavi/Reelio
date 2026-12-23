import { expect, it } from "vitest"
import { blank, modes, storyboard } from "./generation"

it("starts every creation workflow offline and without inherited media", () => {
  for (const mode of Object.keys(modes) as Array<keyof typeof modes>) {
    expect(blank(mode)).toMatchObject({
      workflow: mode,
      engine: "motion",
      profile: null,
      take_id: null,
      source_id: null,
      background_id: null,
    })
  }
})

it("distributes whole seconds across a board and advances the source window", () => {
  const first = { ...blank("promo"), source_id: "screen", offset_ms: 500 }
  const board = storyboard("10 seconds, three scenes about a watch", first, [
    {
      id: "screen",
      filename: "screen.mp4",
      kind: "video",
      duration_us: 11000000,
      resolution: null,
      frame_rate: null,
      video_codec: null,
      audio_codec: null,
      has_audio: false,
    },
  ])
  expect(board.map((s) => s.seconds)).toEqual([3, 4, 3])
  expect(board.map((s) => s.offset_ms)).toEqual([500, 3500, 7500])
  expect(board.map((s) => s.movement)).toEqual(["push", "pull", "push"])
  expect(board.every((s) => s.source_id === "screen")).toBe(true)
  expect(first.prompt).toBe("")
})
