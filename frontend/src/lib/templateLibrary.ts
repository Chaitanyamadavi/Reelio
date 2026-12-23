import { useEffect, useState } from "react"
import { asTemplate, type SavedTemplate } from "./shortTemplates"

export const libraryRoot = "/api/clipping/library"
export const previewUrl = (entry: Pick<SavedTemplate, "id" | "version">) =>
  libraryRoot + "/" + entry.id + "/" + entry.version + "/preview"

export async function libraryRequest<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(libraryRoot + path, { cache: "no-store", ...options })
  const data = await response.json()
  if (!response.ok) {
    const detail = data.detail
    throw new Error(
      Array.isArray(detail)
        ? detail.map((e) => e.loc.slice(1).join(".") + " " + e.msg).join(" · ")
        : (detail ?? "Template operation failed."),
    )
  }
  return data
}
export function postTemplate<T>(path: string, body: unknown) {
  return libraryRequest<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
}
export function useLibrary(enabled = true) {
  const [entries, setEntries] = useState<SavedTemplate[]>([])
  const [error, fail] = useState("")
  useEffect(() => {
    if (!enabled) return
    let controller: AbortController
    function refresh() {
      controller?.abort()
      controller = new AbortController()
      const signal = controller.signal
      libraryRequest<SavedTemplate[]>("", { signal })
        .then((items) => {
          if (!signal.aborted && Array.isArray(items)) {
            setEntries(items)
            fail("")
          }
        })
        .catch((e) => {
          if (!signal.aborted) fail(e.message)
        })
    }
    refresh()
    window.addEventListener("reelio-template-saved", refresh)
    window.addEventListener("focus", refresh)
    return () => {
      controller.abort()
      window.removeEventListener("reelio-template-saved", refresh)
      window.removeEventListener("focus", refresh)
    }
  }, [enabled])
  return { entries, templates: entries.map(asTemplate), error }
}
