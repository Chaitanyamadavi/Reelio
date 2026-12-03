import { useEffect, useRef, useState, type FormEvent } from "react"
import TimelineEditor from "@/TimelineEditor"
import { Button } from "@/components/ui/button"
import {
  createProject,
  importAsset,
  listProjects,
  loadProject,
  type MediaAsset,
  type Project,
  type ProjectSummary,
} from "@/lib/projects"

const inputClass = "min-h-9 min-w-0 rounded-md border bg-background px-3 py-1.5 text-sm disabled:opacity-50"

function describeError(error: unknown) {
  return error instanceof Error ? error.message : "The request could not be completed."
}

function MediaMetadata({ asset }: { asset: MediaAsset }) {
  const { resolution, frame_rate: rate } = asset
  const details = [
    ["Type", asset.kind],
    ["Duration", asset.duration_us === null ? "—" : `${asset.duration_us / 1_000_000} s`],
    ["Resolution", resolution ? `${resolution.width} × ${resolution.height}` : "—"],
    ["Frame rate", rate ? `${rate.numerator}${rate.denominator === 1 ? "" : `/${rate.denominator}`} fps` : "—"],
    ["Visual codec", asset.video_codec ?? "—"],
    ["Audio", asset.has_audio ? (asset.audio_codec ?? "Present") : "None"],
  ]

  return (
    <li className="rounded-lg border bg-background p-4">
      <h4 className="break-all text-sm font-medium">{asset.filename}</h4>
      <dl className="mt-3 grid grid-cols-2 gap-3 text-sm sm:grid-cols-3">
        {details.map(([label, value]) => (
          <div key={label}>
            <dt className="text-muted-foreground">{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </li>
  )
}

export default function Projects() {
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [project, setProject] = useState<Project | null>(null)
  const [name, setName] = useState("")
  const [loading, setLoading] = useState(true)
  const [listError, setListError] = useState("")
  const [listAttempt, setListAttempt] = useState(0)
  const [busy, setBusy] = useState<"create" | "open" | "import" | null>(null)
  const [error, setError] = useState("")
  const fileInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const controller = new AbortController()

    let timer: number

    async function fetchProjects(initial = false) {
      try {
        const fresh = await listProjects(controller.signal)
        if (!controller.signal.aborted) {
          const known = new Set(fresh.map(({ id }) => id))
          setProjects((previous) => [...fresh, ...previous.filter(({ id }) => !known.has(id))])
          setListError("")
        }
      } catch (error) {
        if (initial && !controller.signal.aborted) setListError(describeError(error))
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false)
          timer = window.setTimeout(() => void fetchProjects(), 2000)
        }
      }
    }

    void fetchProjects(true)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [listAttempt])

  const projectId = project?.id

  useEffect(() => {
    if (!projectId) return
    const id = projectId
    const controller = new AbortController()
    let timer: number

    async function refreshProject() {
      try {
        const fresh = await loadProject(id, controller.signal)
        if (!controller.signal.aborted) {
          setProject((current) => {
            if (current?.id !== id || fresh.assets.length <= current.assets.length) return current
            return fresh
          })
        }
      } catch {
        // Keep the current project visible during a temporary connection failure.
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(() => void refreshProject(), 2000)
      }
    }

    timer = window.setTimeout(() => void refreshProject(), 2000)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [projectId])

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!name.trim() || busy) return
    setBusy("create")
    setError("")
    try {
      const created = await createProject(name.trim())
      setProjects((previous) => [created, ...previous.filter(({ id }) => id !== created.id)])
      setProject(created)
      setName("")
    } catch (error) {
      setError(describeError(error))
    } finally {
      setBusy(null)
    }
  }

  async function handleOpen(id: string) {
    setError("")
    if (!id) {
      setProject(null)
      return
    }
    setBusy("open")
    try {
      setProject(await loadProject(id))
    } catch (error) {
      setError(describeError(error))
    } finally {
      setBusy(null)
    }
  }

  async function handleImport(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!project || busy) return
    const form = event.currentTarget
    const file = fileInput.current?.files?.[0]
    if (!file) return
    setBusy("import")
    setError("")
    try {
      const asset = await importAsset(project.id, file)
      setProject((current) => {
        if (current?.id !== project.id || current.assets.some(({ id }) => id === asset.id)) return current
        return { ...current, assets: [...current.assets, asset] }
      })
      form.reset()
    } catch (error) {
      setError(describeError(error))
    } finally {
      setBusy(null)
    }
  }

  return (
    <section aria-labelledby="projects-heading" className="mt-8 space-y-5">
      <h2 id="projects-heading" className="text-2xl font-semibold">Projects</h2>
      <div className="grid gap-4 rounded-xl border bg-card p-5 sm:grid-cols-2">
        <div className="grid content-start gap-2">
          <label className="text-sm font-medium" htmlFor="project-select">Open project</label>
          <select
            id="project-select"
            value={project?.id ?? ""}
            disabled={loading || busy !== null}
            onChange={(event) => void handleOpen(event.target.value)}
            className={inputClass}
          >
            <option value="">{loading ? "Loading projects…" : "Select a project"}</option>
            {projects.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
          </select>
          {listError && (
            <div className="space-y-2">
              <p role="alert" className="text-sm text-destructive">{listError}</p>
              <Button variant="secondary" type="button" disabled={busy !== null} onClick={() => {
                setLoading(true)
                setListError("")
                setListAttempt((previous) => previous + 1)
              }}>
                Reload projects
              </Button>
            </div>
          )}
        </div>
        <form onSubmit={handleCreate} className="grid content-start gap-2">
          <label className="text-sm font-medium" htmlFor="project-name">Project name</label>
          <div className="flex flex-wrap gap-2">
            <input
              id="project-name"
              required
              maxLength={120}
              value={name}
              disabled={busy === "create"}
              onChange={(event) => setName(event.target.value)}
              className={`${inputClass} flex-1`}
            />
            <Button disabled={loading || busy !== null || !name.trim()}>
              {busy === "create" ? "Creating…" : "Create project"}
            </Button>
          </div>
        </form>
      </div>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {project && (
        <section aria-labelledby="project-heading" className="space-y-4 rounded-xl border bg-card p-5">
          <h3 id="project-heading" className="break-words text-xl font-semibold">{project.name}</h3>
          <h4 className="font-semibold">Media library</h4>
          <form key={project.id} onSubmit={handleImport} className="space-y-2">
            <label className="block text-sm font-medium" htmlFor="media-file">Media file</label>
            <div className="flex flex-wrap items-center gap-2">
              <input
                id="media-file"
                ref={fileInput}
                type="file"
                accept=".mp4,.m4v,.mov,.webm,.mkv,.wav,.mp3,.m4a,.flac,.ogg,.opus,.jpg,.jpeg,.png,.webp,.bmp,.tif,.tiff"
                className={`${inputClass} max-w-full`}
                required
                disabled={busy !== null}
              />
              <Button disabled={busy !== null}>
                {busy === "import" ? "Importing…" : "Import media"}
              </Button>
            </div>
          </form>
          {project.assets.length === 0 ? (
            <p className="text-sm text-muted-foreground">No media imported yet.</p>
          ) : (
            <ul className="grid gap-3">
              {project.assets.map((asset) => <MediaMetadata key={asset.id} asset={asset} />)}
            </ul>
          )}
          <TimelineEditor key={project.id} project={project} />
        </section>
      )}
    </section>
  )
}
