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

it("blocks an outdated preview approval and identifies a previous export after a manual edit", async () => {
  const project = { id: "edit", assets: [] } as unknown as Project
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/agents")) return Response.json({ codex: "ready", claude: "missing" })
    if (url.endsWith("/automation")) return Response.json({ status: "ready", session: "s1", review: { plan_id: "plan" } })
    return Response.json({
      session_id: "s1", plan_id: "plan", status: "approval",
      receipts: [{stage_id: "export", status: "waiting"}],
      renders: [
        {id: "old", preview: false, revision: 1, status: "succeeded"},
        {id: "draft", preview: true, revision: 2, status: "succeeded"},
      ],
    })
  }))
  const props = { project, onEdited: vi.fn(), onPreview: vi.fn() }
  const view = render(<AgentEdit {...props} revision={2} />)
  await screen.findByRole("button", {name: "Approve and export"})
  expect(props.onPreview).toHaveBeenCalledWith(expect.stringContaining("/draft/content"), 2)
  view.rerender(<AgentEdit {...props} revision={3} />)
  expect(screen.queryByRole("button", {name: "Approve and export"})).toBeNull()
  expect(screen.getByText(/timeline changed after this preview/i)).toBeTruthy()
  expect(screen.getByRole("link", {name: "Download earlier export (revision 1)"})).toBeTruthy()
})

it("keeps the download but removes the unusable refinement form after finalization", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/agents")) return Response.json({ codex: "ready", claude: "missing" })
    if (url.endsWith("/automation")) return Response.json({ status: "ready", session: "s1" })
    return Response.json({
      session_id: "s1", status: "finalized", receipts: [],
      renders: [{id: "export", preview: false, revision: 1, status: "succeeded"}],
    })
  }))
  render(<AgentEdit project={{ id: "finished", assets: [] } as unknown as Project} revision={1} onEdited={vi.fn()} onPreview={vi.fn()} />)
  await screen.findByText(/session is finalized/i)
  expect(screen.getByRole("link", {name: "Download finished video"})).toBeTruthy()
  expect(screen.queryByRole("button", {name: "Send refinement"})).toBeNull()
})
