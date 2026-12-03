import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { exportStatus, exportVideoUrl, ProjectRequestError, startExport, type ExportStatus } from "@/lib/projects"

const labels = {
  queued: "Export queued…",
  running: "Exporting…",
  succeeded: "Export ready.",
  failed: "Export failed.",
}

export default function ExportPanel({
  projectId, revision, enabled,
}: { projectId: string; revision: number; enabled: boolean }) {
  const [job, setJob] = useState<ExportStatus | null>(null)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState("")
  const active = job?.status === "queued" || job?.status === "running"

  useEffect(() => {
    if (!active || !job) return
    const controller = new AbortController()
    const jobId = job.id
    let timer: number

    async function poll() {
      try {
        const next = await exportStatus(projectId, jobId, controller.signal)
        if (!controller.signal.aborted) {
          setError("")
          setJob(next)
        }
      } catch (error) {
        if (controller.signal.aborted) return
        if (error instanceof ProjectRequestError && error.status === 404) {
          setJob(null)
          setError("This export job is no longer available.")
        } else {
          setError("Could not check export status. Retrying…")
          timer = window.setTimeout(() => void poll(), 1500)
        }
      }
    }

    timer = window.setTimeout(() => void poll(), 500)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [active, job, projectId])

  async function handleExport() {
    setError("")
    setStarting(true)
    try {
      setJob(await startExport(projectId, revision))
    } catch (error) {
      setError(error instanceof Error ? error.message : "The export could not start.")
    } finally {
      setStarting(false)
    }
  }

  return (
    <section aria-labelledby="export-heading" className="space-y-3 border-t pt-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h4 id="export-heading" className="text-sm font-semibold">Export</h4>
        <Button type="button" disabled={!enabled || starting || active} onClick={() => void handleExport()}>
          {starting || active ? "Exporting…" : "Export MP4"}
        </Button>
      </div>
      {job && (
        <p role="status" className="text-sm text-muted-foreground">
          {labels[job.status]} {job.revision !== revision && `Timeline revision ${job.revision}.`}
        </p>
      )}
      {(error || job?.error) && <p role="alert" className="text-sm text-destructive">{error || job?.error}</p>}
      {job?.status === "succeeded" && (
        <video
          aria-label="Exported video"
          className="w-full max-h-96 rounded-lg bg-black"
          controls playsInline preload="metadata"
          src={exportVideoUrl(projectId, job.id)}
        />
      )}
    </section>
  )
}
