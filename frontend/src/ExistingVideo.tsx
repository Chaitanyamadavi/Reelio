import { useState, useRef, useEffect } from "react"
import { Film } from "lucide-react"
import { Button } from "@/components/ui/button"
import { listProjects, loadProject, type Project, type ProjectSummary } from "@/lib/projects"
import { describe, type Source } from "@/lib/shorts"

export function ExistingVideo({ choose }: { choose: (source: Source) => void }) {
  const [projects, setProjects] = useState<ProjectSummary[]>()
  const [project, setProject] = useState<Project>()
  const [error, setError] = useState("")
  const request = useRef<AbortController | null>(null)
  useEffect(() => () => request.current?.abort(), [])

  async function load(id?: string) {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setError("")
    setProject(undefined)
    try {
      if (id) setProject(await loadProject(id, controller.signal))
      else setProjects(await listProjects(controller.signal))
    } catch (error) {
      if (!controller.signal.aborted) setError(describe(error))
    }
  }

  const videos = project?.assets.filter((asset) => asset.kind === "video")
  return (
    <details
      className="existing-video"
      onToggle={(e) => {
        if (e.currentTarget.open) void load()
      }}
    >
      <summary>Use a video from a project</summary>
      {error && <p role="alert">{error}</p>}
      {projects?.length === 0 && <p>Import a video above to start your first project.</p>}
      {!!projects?.length && (
        <select aria-label="Source project" value={project?.id ?? ""} onChange={(e) => void load(e.target.value)}>
          <option value="">Select a project</option>
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      )}
      {project &&
        videos?.map((asset) => (
          <Button key={asset.id} variant="outline" onClick={() => choose({ project: project.id, asset })}>
            <Film size={15} />
            <span className="truncate">{asset.filename}</span>
          </Button>
        ))}
      {videos?.length === 0 && <p>This project has no videos.</p>}
    </details>
  )
}
