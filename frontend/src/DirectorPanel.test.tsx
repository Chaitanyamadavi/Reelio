import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import DirectorPanel from "@/DirectorPanel"
import type { Brief, Plan, Session, Status } from "@/lib/director"
import type { Project } from "@/lib/projects"

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it("builds and dry-runs a brief, then explicitly approves execution", async () => {
  const project: Project = {
    id: "fixture", name: "Demo", created_at: "", updated_at: "", assets: [], timeline: { tracks: [] },
    settings: { resolution: { width: 1920, height: 1080 }, frame_rate: { numerator: 30, denominator: 1 } },
  }
  const plan: Plan = { id: "plan", brief: {} as Brief, target_revision: 0, stages: [
    { id: "first", title: "Build a scene", approval: true, expected: "", action: { kind: "edit" } },
  ] }
  const receipt = { stage_id: "first", status: "waiting", approved: false, detail: "", revision: null, shorts: [], batch_id: null }
  let status: Status = { revision: 0, session_id: "demo", version: 0, status: "draft", plan_id: null, detail: "", receipts: [], renders: [] }
  let saved: Session | null = null
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined
    if (url.endsWith("/agent")) return Response.json({ recent_activity: true })
    if (url.endsWith("/skills")) return Response.json([{ id: "talking-head", name: "Talking-Head Enhancement", description: "Local cut and captions" }])
    if (url.endsWith("/profiles")) return Response.json([])
    if (url.endsWith("/sessions") && body) {
      expect(body.objective).toEqual("Create a product intro")
      saved = { id: "demo", revision: 0, brief: body, finalized: false, versions: [], renders: [], feedback: [] }
      return Response.json(saved)
    }
    if (url.endsWith("/sessions")) return Response.json([])
    if (url.endsWith("/status")) return Response.json(status)
    if (url.endsWith("/draft")) return Response.json({ ...plan, brief: body.brief })
    if (url.endsWith("/dry-run")) return Response.json({ valid: true, duration_us: 20_000_000, edit_count: 1, stage_count: 1, findings: [], compatibility: null })
    if (url.endsWith("/plan")) {
      status = { ...status, version: 1, revision: 1, plan_id: "plan", receipts: [receipt] }
      saved = { ...saved!, revision: 1, versions: [{ plan, status: "draft" }] }
      return Response.json(saved)
    }
    if (url.endsWith("/execute")) {
      status = { ...status, status: "approval", detail: "Build a scene" }
      return Response.json(status)
    }
    if (url.endsWith("/grant")) {
      expect(new Headers(options?.headers).get("X-Reelio-Director-Consent")).toEqual("user-approved")
      return Response.json({ token: "user-approved-stage-token" })
    }
    if (url.endsWith("/approve")) {
      expect(body.token).toEqual("user-approved-stage-token")
      status = { ...status, receipts: [{ ...receipt, approved: true }] }
      return Response.json(status)
    }
    if (url.endsWith("/resume")) {
      status = { ...status, status: "succeeded", detail: "All stages completed" }
      return Response.json(status)
    }
    return Response.json(saved)
  })
  vi.stubGlobal("fetch", fetch)
  render(<DirectorPanel project={project} mode="eco" onEdited={() => {}}><p>Individual skills</p></DirectorPanel>)
  fireEvent.click(screen.getByText("Creative brief and media"))
  fireEvent.change(screen.getByLabelText("Objective"), { target: { value: "Create a product intro" } })
  fireEvent.click(screen.getByRole("button", { name: "Create session" }))
  fireEvent.click(await screen.findByText("Workflow and plan"))
  fireEvent.click(screen.getByRole("button", { name: "Build local draft" }))
  expect(await screen.findByText("Dry run passed")).toBeTruthy()
  fireEvent.click(screen.getByRole("button", { name: "Save plan" }))
  fireEvent.click(await screen.findByRole("button", { name: "Execute plan" }))
  expect(await screen.findByText("User approval requested")).toBeTruthy()
  fireEvent.click(screen.getByRole("button", { name: "Approve stage and continue" }))
  expect(await screen.findByText(/All stages completed/)).toBeTruthy()
})
