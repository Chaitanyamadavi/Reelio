import { expect, it } from "vitest"
import { transcriptCues } from "@/lib/clipping"

it("preserves integer microseconds when importing timed SRT and WebVTT cues", () => {
  expect(transcriptCues("sample.srt", "1\r\n00:00:01,250 --> 00:00:03,415\r\nA <i>complete</i> idea.\r\n")).toEqual([
    { text: "A complete idea.", start_us: 1_250_000, end_us: 3_415_000 },
  ])
  expect(transcriptCues("sample.vtt", "WEBVTT\n\n00:45.011 --> 00:48.099 align:start\nAnother cue.")).toEqual([
    { text: "Another cue.", start_us: 45_011_000, end_us: 48_099_000 },
  ])
})

it("rejects an untimed transcript", () => {
  expect(() => transcriptCues("sample.srt", "A paragraph without timing.")).toThrow("no timed cues")
})
