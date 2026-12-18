import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import ShortPlayer from "@/ShortPlayer"

vi.mock("@/lib/shorts", () => ({
  previewShort: async (_project: string, _short: unknown, format: string) => "/" + format + ".mp4",
}))

afterEach(cleanup)

it("keeps the audible clock in charge of drift, pause, and the last frame", async () => {
  render(<ShortPlayer project="source" duration={16} aspect={16 / 9} disabled={false}
    short={{ project_id: "draft", candidate_id: "pick", revision: 1, name: "Test" }}
    save={vi.fn()} thumbnail={vi.fn()} />)
  const master = await screen.findByLabelText<HTMLVideoElement>("vertical preview")
  const follower = await screen.findByLabelText<HTMLVideoElement>("horizontal preview")
  for (const player of [master, follower]) {
    Object.defineProperties(player, {
      readyState: { value: 4 },
      paused: { value: false, writable: true },
      pause: { value: vi.fn(() => Object.defineProperty(player, "paused", { value: true })) },
    })
  }
  master.currentTime = 8
  follower.currentTime = 8.04
  fireEvent.timeUpdate(master)
  expect(follower.playbackRate).toBeLessThan(1)
  expect(master.playbackRate).toBe(1)
  follower.currentTime = 7.5
  fireEvent.timeUpdate(master)
  expect(follower.currentTime).toBe(8)
  expect(follower.playbackRate).toBe(1)

  master.currentTime = 15.98
  follower.currentTime = 16
  fireEvent.ended(follower)
  expect(master.pause).not.toHaveBeenCalled()
  master.currentTime = 16
  fireEvent.ended(master)
  expect(follower.pause).toHaveBeenCalledOnce()
  expect(master.pause).toHaveBeenCalledOnce()
  expect(follower.currentTime).toBe(master.currentTime)
})
