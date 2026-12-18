import { expect, it } from "vitest"
import { defaultStyle } from "./typography"
import { direct, localDirection } from "./draft"

const cue = {
  text: "Never SURRENDER!",
  start_us: 5e6,
  end_us: 7e6,
  id: "one",
  asset_id: "source",
  style: defaultStyle,
}
it("scopes the agent's style and emphasis to existing cues without mutating the saved draft", () => {
  const input = "make the captions bold cyan, highlight SURRENDER in green, and punch in on the reaction"
  const change = direct([cue], localDirection(input, 6.5, [cue]))
  expect(change.styles.one).toMatchObject({
    font_weight: "bold",
    colour: "#00FFFF",
    accents: [{ index: 1, colour: "#00FF66", animation: "pop" }],
  })
  expect(change.punch?.offset_us).toBe(6500000)
  expect(cue.style.colour).toBe("#FFFFFF")
})
it("does not invent a word from a missing transcript", () => {
  expect(() => direct([], { emphasis: "never" })).toThrow(/No matching caption/)
})
