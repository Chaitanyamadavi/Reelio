import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import App from "@/App"

vi.mock("@/Projects", () => ({ default: () => null }))

function mockHealth(status: string, offlineOnce = false) {
  const fetch = vi.fn(async (url: string) => {
    if (url === "/api/clipping/library") return Response.json([])
    if (url !== "/api/health") throw new Error("Unexpected request " + url)
    if (offlineOnce) {
      offlineOnce = false
      return new Response(null, { status: 503 })
    }
    return Response.json({ status })
  })
  vi.stubGlobal("fetch", fetch)
  return fetch
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it("checks the local API and shows when it is connected", async () => {
  const fetch = mockHealth("ok")

  render(<App />)

  expect(screen.getByRole("status").textContent).toBe("Checking connection…")
  await screen.findByText("Connected")
  expect(fetch).toHaveBeenCalledWith("/api/health", expect.objectContaining({ cache: "no-store" }))
})

it("offers a retry when the API is unavailable", async () => {
  const fetch = mockHealth("ok", true)

  render(<App />)

  await screen.findByText("Backend unavailable")
  fireEvent.click(screen.getByRole("button", { name: "Check again" }))
  await screen.findByText("Connected")
  expect(fetch.mock.calls.filter(([path]) => path === "/api/health")).toHaveLength(2)
})

it("requires a valid health response even on HTTP 200", async () => {
  mockHealth("unknown")

  render(<App />)

  await screen.findByText("Backend unavailable")
})

it("shows five video templates alongside the six agent styles", async () => {
  mockHealth("ok")
  const { container } = render(<App />)
  await screen.findByText("Connected")
  expect(screen.getAllByRole("button", { name: /Use this style/ })).toHaveLength(6)
  expect(container.querySelector("#skills video")).toBeNull()
  expect(container.querySelectorAll("#templates video[src][loop]")).toHaveLength(5)
  expect(screen.queryByRole("link", { name: "Demo" })).toBeNull()
})

it("opens the reference upload directly and lets the user reopen it from the header", async () => {
  mockHealth("ok")
  window.history.replaceState(null, "", "#template-builder")
  try {
    render(<App />)
    const link = screen.getByRole("link", { name: "Build a template" })
    expect(link.getAttribute("href")).toBe("#template-builder")
    expect(screen.getByLabelText("Reference video")).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "Close builder" }))
    expect(screen.queryByLabelText("Reference video")).toBeNull()
    fireEvent.click(link)
    expect(await screen.findByLabelText("Reference video")).toBeTruthy()
  } finally {
    window.history.replaceState(null, "", "/")
  }
})

it("keeps template navigation available during Shorts setup without replacing the upload", async () => {
  mockHealth("ok")
  render(<App />)
  await screen.findByText("Connected")
  const link = screen.getByRole("link", { name: "Build a template" })
  expect(link.getAttribute("target")).toBeNull()
  fireEvent.click(screen.getByRole("button", { name: "Movie Shorts" }))
  expect(screen.getByLabelText("Local video")).toBeTruthy()
  expect(link.getAttribute("target")).toBe("_blank")
  expect(screen.getByRole("link", { name: "Templates" }).getAttribute("target")).toBe("_blank")
})
