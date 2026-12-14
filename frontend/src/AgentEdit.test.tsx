import { afterEach, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import AgentEdit from "@/AgentEdit"
import type { Project } from "@/lib/projects"

afterEach(() => { cleanup(); vi.unstubAllGlobals(); localStorage.clear() })

function proposal(planId: string, preserve = false) {
  const project = { id: "demo", assets: [{ id: "asset", filename: "Studio take.mp4" }] } as Project
  const review = { plan_id: "new", aspect: "9:16", title: "A new light", captions: true, cuts: preserve ? [] : [
    { asset_id: "asset", source_start_us: 2_000_000, source_end_us: 3_500_000 },
    { asset_id: "asset", source_start_us: 150_000, source_end_us: 900_000 },
  ] }
  const fetch = vi.fn(async (url: string) => {
    if (url.endsWith("/agents")) return Response.json({ codex: "ready", claude: "missing" })
    if (url.endsWith("/automation")) return Response.json({ status: "ready", session: "s1", review, summary: "Proposed version" })
    return Response.json({
      status: "approval", plan_id: planId, session_id: "s1", renders: [],
      receipts: [{stage_id: "edit", status: "waiting"}, {stage_id: "export", status: "waiting"}],
    })
  })
  vi.stubGlobal("fetch", fetch)
  render(<AgentEdit project={project} onEdited={vi.fn()} onPreview={vi.fn()} />)
  return fetch
}

it("shows ordered local source ranges for the pending edit without approving it", async () => {
  const fetch = proposal("new")
  fireEvent.click(await screen.findByText("2 shots · 2.25 s of footage"))
  expect(screen.getByText("Opening title “A new light”")).toBeTruthy()
  expect(screen.getAllByRole("listitem").map(row => row.textContent)).toEqual([
    "Studio take.mp42–3.5 s", "Studio take.mp40.15–0.9 s",
  ])
  expect(screen.getByRole("button", {name: "Approve edit"})).toBeTruthy()
  expect(fetch.mock.calls.some(([url]) => url.endsWith("/grant"))).toBe(false)
})

it("withholds an outdated approval when the job has a newer plan", async () => {
  const fetch = proposal("older")
  await vi.waitFor(() => expect(fetch.mock.calls.some(([url]) => url.endsWith("/status"))).toBe(true))
  expect(screen.queryByText("Approve edit")).toBeNull()
  expect(screen.queryByText("Proposed version")).toBeNull()
})

it("makes preservation of existing cuts explicit", async () => {
  proposal("new", true)
  expect(await screen.findByText("Keep existing cuts")).toBeTruthy()
  expect(screen.queryByRole("list")).toBeNull()
})
