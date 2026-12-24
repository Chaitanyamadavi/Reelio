import { useRef, useState } from "react"
import { Button } from "@/components/ui/button"
import { dimensions, labels, ratioChange, ratios, type Canvas, type Ratio, type Size } from "@/lib/canvas"
import { cancelExport, exportStatus, exportVideoUrl, startExport } from "@/lib/projects"

export default function CanvasExports({
  project,
  revision,
  canvas,
  original,
  disabled,
}: {
  project: string
  revision: number
  canvas: Canvas
  original: Size
  disabled: boolean
}) {
  const [choices, select] = useState<Ratio[]>([])
  const [files, save] = useState<Record<string, string>>({})
  const [status, report] = useState("")
  const [error, fail] = useState("")
  const stop = useRef(false)
  const queue = choices.map((aspect) => (aspect === canvas.aspect ? canvas : ratioChange(canvas, aspect)))
  async function run() {
    stop.current = false
    fail("")
    try {
      for (const output of queue) {
        if (stop.current) break
        const { width, height } = dimensions(output, original)
        const label = width + " × " + height
        report("Starting " + label)
        let job = await startExport(project, revision, "eco", output)
        while (job.status === "running" || job.status === "queued") {
          if (stop.current) {
            await cancelExport(project, job.id)
            return
          }
          report(label + " · " + job.progress + "%")
          await new Promise((resolve) => setTimeout(resolve, 600))
          job = await exportStatus(project, job.id, AbortSignal.timeout(15000))
        }
        if (job.status !== "succeeded") throw Error(job.error ?? "Export cancelled")
        const url = exportVideoUrl(project, job.id)
        save((old) => ({ ...old, [label]: url }))
      }
    } catch (e) {
      fail(e instanceof Error ? e.message : "Export failed")
    } finally {
      report("")
    }
  }
  return (
    <details className="ratio-exports">
      <summary>Export multiple aspect ratios</summary>
      <p>Render one at a time from this revision. The saved canvas stays unchanged.</p>
      <fieldset disabled={disabled || !!status}>
        {ratios
          .filter((r) => r !== "custom" || canvas.aspect === "custom")
          .map((r) => (
            <label key={r}>
              <input
                type="checkbox"
                checked={choices.includes(r)}
                onChange={() =>
                  select((old) => (old.includes(r) ? old.filter((item) => item !== r) : [...old, r]))
                }
              />
              {r === "original" || r === "custom" ? labels[r] : r}
            </label>
          ))}
      </fieldset>
      {status ? (
        <Button size="sm" variant="outline" onClick={() => (stop.current = true)}>
          Cancel · {status}
        </Button>
      ) : (
        <Button size="sm" disabled={!choices.length || disabled} onClick={run}>
          Export versions ({choices.length})
        </Button>
      )}
      {error && <p role="alert">{error}</p>}
      {Object.entries(files).map(([size, url]) => (
        <a key={url} href={url} download={"Reelio-" + size.replace(" × ", "x") + ".mp4"}>
          Download {size}
        </a>
      ))}
    </details>
  )
}
