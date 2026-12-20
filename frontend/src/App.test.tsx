import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import App from "@/App"

vi.mock("@/Projects", () => ({ default: () => null }))

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it("checks the local API and shows when it is connected", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json({ status: "ok" }))
  vi.stubGlobal("fetch", fetch)

  render(<App />)

  expect(screen.getByRole("status").textContent).toBe("Checking connection…")
  await screen.findByText("Connected")
  expect(fetch).toHaveBeenCalledWith("/api/health", expect.objectContaining({ cache: "no-store" }))
})

it("offers a retry when the API is unavailable", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ status: "ok" }))
  vi.stubGlobal("fetch", fetch)

  render(<App />)

  await screen.findByText("Backend unavailable")
  fireEvent.click(screen.getByRole("button", { name: "Check again" }))
  await screen.findByText("Connected")
  expect(fetch).toHaveBeenCalledTimes(2)
})

it("requires a valid health response even on HTTP 200", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ status: "unknown" })))

  render(<App />)

  await screen.findByText("Backend unavailable")
})

it("shows five video templates alongside the six agent styles", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ status: "ok" })))
  const { container } = render(<App />)
  await screen.findByText("Connected")
  expect(screen.getAllByRole("button", { name: /Use this style/ })).toHaveLength(6)
  expect(container.querySelector("#skills video")).toBeNull()
  expect(container.querySelectorAll("#templates video[src][loop]")).toHaveLength(5)
  expect(screen.queryByRole("link", { name: "Demo" })).toBeNull()
})
