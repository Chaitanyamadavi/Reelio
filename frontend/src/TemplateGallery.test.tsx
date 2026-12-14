import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import TemplateGallery from "./TemplateGallery"
import type { Style } from "@/lib/clipping"

const base: Style = {
  name: "Clean Podcast", target_duration_us: 30_000_000, captions: "podcast", caption_y: 79,
  cut: "edges", camera: "center", camera_intensity: .1, normalize: true, denoise: false,
  grade: null, motion_intensity: .15, opening: false, closing: false, behind_subject: false,
  background_blur: false, transitions: false, sound_effects: false,
}
const styles = [
  { id: "clean-podcast", style: base },
  { id: "recap-montage", style: { ...base, name: "Recap Montage", cut: "shots", captions: null, target_duration_us: 20_000_000 } },
  { id: "custom-uuid", style: { ...base, name: "Saved custom" } },
]
afterEach(() => { cleanup(); vi.restoreAllMocks() })

it("combines treatment search with duration and preserves the selection across filters", () => {
  const choose = vi.fn()
  render(<TemplateGallery styles={styles} selected="clean-podcast" onSelect={choose} />)
  fireEvent.click(screen.getByText("Short-form templates"))
  expect(screen.getByText("2 of 2 templates")).toBeTruthy()
  expect(screen.queryByText("Saved custom")).toBeNull()
  fireEvent.change(screen.getByLabelText("Find a template"), {target: {value: "  No  SHOT "}})
  expect(screen.queryByText("Clean Podcast")).toBeNull()
  expect(screen.getByText("Recap Montage")).toBeTruthy()
  fireEvent.change(screen.getByLabelText("Suggested duration"), {target: {value: "15"}})
  expect(screen.getByText("No matching templates")).toBeTruthy()
  fireEvent.click(screen.getByText("Clear filters"))
  expect(screen.getByRole("button", {name: "Use Clean Podcast"}).getAttribute("aria-pressed")).toBe("true")
  expect(choose).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole("button", {name: "Use Recap Montage"}))
  expect(choose).toHaveBeenCalledWith("recap-montage")
})

it("pauses the active example on switching, filtering and closing", () => {
  const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {})
  render(<TemplateGallery styles={styles} selected="clean-podcast" onSelect={vi.fn()} />)
  const summary = screen.getByText("Short-form templates")
  fireEvent.click(summary)
  const first = screen.getByLabelText("Clean Podcast rendered example")
  const second = screen.getByLabelText("Recap Montage rendered example")
  expect(first.getAttribute("preload")).toBe("none")
  expect(first.getAttribute("poster")).toContain("clean-podcast")
  fireEvent.play(first)
  fireEvent.play(second)
  expect(pause.mock.contexts[0]).toBe(first)
  fireEvent.change(screen.getByLabelText("Find a template"), {target: {value: "podcast"}})
  expect(pause.mock.contexts[1]).toBe(second)
  fireEvent.play(first)
  fireEvent.click(summary)
  fireEvent(summary.closest("details")!, new Event("toggle"))
  expect(pause.mock.contexts[2]).toBe(first)
})
