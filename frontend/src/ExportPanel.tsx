import { useEffect, useId, useState } from "react"
import { Button } from "@/components/ui/button"
import { cancelExport, latestExport, exportStatus, exportVideoUrl, ProjectRequestError, startExport, startMotionPreview, startAudioPreview, type ExportStatus, type RenderMode } from "@/lib/projects"

const labels = {
  queued: "Export queued…",
  running: "Exporting…",
  succeeded: "Export ready.",
  failed: "Export failed.",
  cancelled: "Export cancelled.",
}

export default function ExportPanel({
  projectId, revision, enabled, visible = true, preview = false, mode, label, audioPreview = false, startPreview = startMotionPreview,
}: { projectId: string; revision: number; enabled: boolean; visible?: boolean; preview?: boolean; mode?: RenderMode; label?: string; audioPreview?: boolean; startPreview?: typeof startMotionPreview }) {
  const [job, setJob] = useState<ExportStatus | null>(null)
  const [cancelling, setCancelling] = useState(false)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState("")
  const kind = preview ? "preview" : "export"
  const active = job?.status === "queued" || job?.status === "running"

  useEffect(() => {
    if (!visible || preview || !mode) return
    const controller = new AbortController()
    void latestExport(projectId, controller.signal).then((current) => {
      if (!controller.signal.aborted) setJob((job) => job ?? current)
    }).catch(() => {})
    return () => controller.abort()
  }, [projectId, preview, mode, visible])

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
      setJob(await (audioPreview ? startAudioPreview : preview ? startPreview : startExport)(projectId, revision, mode))
    } catch (error) {
      setError(error instanceof Error ? error.message : "The export could not start.")
    } finally {
      setStarting(false)
    }
  }

  async function cancel() {
    if (!job) return
    setCancelling(true)
    try {
      const next = await cancelExport(projectId, job.id)
      setJob((current) => current?.id !== next.id || current.status === "cancelled" ? current : next)
    } catch (error) {
      setError(error instanceof Error ? error.message : "Could not cancel the export.")
    } finally {
      setCancelling(false)
    }
  }

  const heading = useId()

  return (
    <section aria-labelledby={heading} className="space-y-3 border-t pt-4" aria-busy={starting || active}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h4 id={heading} className="text-sm font-semibold">{label ?? (preview ? "Timeline preview" : "Final video")}</h4>
        <Button type="button" variant={preview ? "outline" : "default"} disabled={!enabled || starting || active} onClick={() => void handleExport()}>
          {starting || active ? (preview ? "Rendering preview…" : "Exporting…") : (label ?? (preview ? "Render preview" : "Export MP4"))}
        </Button>
      </div>
      {mode && preview && !audioPreview && <p className="text-xs text-muted-foreground">Up to {({ eco: 640, balanced: 1280, performance: 1920 })[mode]} px on the longest edge.</p>}
      {active && <Button size="sm" variant="outline" type="button" disabled={cancelling || job?.stage === "Cancelling export"} onClick={() => void cancel()}>{cancelling ? "Cancelling…" : `Cancel ${kind}`}</Button>}
      {job && (
        <p role="status" className="text-sm text-muted-foreground">
          {job.stage && job.status === "running" ? job.stage + " · " + (job.progress ?? 0) + "%" : preview ? labels[job.status].replace("Export", "Preview") : labels[job.status]}
          {job.revision !== revision && ` Earlier version (revision ${job.revision}). Current timeline is revision ${revision}.`}
        </p>
      )}
      {(error || job?.error) && <p role="alert" className="text-sm text-destructive">{error || job?.error}</p>}
      {visible && job?.status === "succeeded" && (
        <>
        {audioPreview ? <audio controls preload="metadata" className="w-full" aria-label="Mixed audio preview"
          src={exportVideoUrl(projectId, job.id)} /> : <video
          aria-label={label ? label + " video" : preview ? "Motion preview video" : "Exported video"}
          className="w-full max-h-56 rounded-lg bg-black"
          controls playsInline preload="metadata" onError={() => setError("Playback failed. Download the file to check it in a local player.")}
          src={exportVideoUrl(projectId, job.id)}
        />}
        <Button asChild variant="secondary" size="sm"><a href={exportVideoUrl(projectId, job.id)} download={preview ? "reelio-preview.mp4" : "reelio-export.mp4"}>Download {job.revision !== revision ? `revision ${job.revision}` : preview ? "preview" : "MP4"}</a></Button>
        </>
      )}
    </section>
  )
}
