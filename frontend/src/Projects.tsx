import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react"
import { AudioLines, FileVideo, ImageIcon, Upload, PanelTop } from "lucide-react"
import { Brand } from "@/Landing"
import ClippingWorkspace from "@/ClippingWorkspace"
import { uploadLongRecording } from "@/lib/clipping"
import TimelineEditor from "@/TimelineEditor"
import WorkflowInspector from "@/WorkflowInspector"
import { Button } from "@/components/ui/button"
import {
  createProject,
  importAsset,
  assetUrl,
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

function MediaMetadata({ asset, projectId }: { asset: MediaAsset; projectId: string }) {
  const [thumbnailError, setThumbnailError] = useState(false)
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
    <li className="media-item">
      <div className="media-thumb">
        {asset.kind === "image" ? <img src={assetUrl(projectId, asset.id)} alt="" loading="lazy" /> :
          asset.kind === "video" ? (thumbnailError ? <FileVideo size={22} aria-hidden="true" /> :
            <img src={assetUrl(projectId, asset.id).replace(/content$/, "thumbnail")} alt="" loading="lazy" onError={() => setThumbnailError(true)} />) :
          <AudioLines size={22} />}
      </div>
      <h4 className="break-all text-sm font-medium">{asset.filename}</h4>
      <details><summary className="text-xs text-muted-foreground">Media details</summary><dl className="mt-2 grid grid-cols-2 gap-2 text-xs">
        {details.map(([label, value]) => (
          <div key={label}>
            <dt className="text-muted-foreground">{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl></details>
    </li>
  )
}

export default function Projects({ connection, home, initialProject, automation }: {
  connection?: ReactNode; home?: () => void; initialProject?: string; automation?: boolean
}) {
  const [clipping, setClipping] = useState(false)
  const [search, setSearch] = useState("")
  const [kind, setKind] = useState("all")
  const [uploadLabel, setUploadLabel] = useState("")
  const [dragOver, setDragOver] = useState(false)
  const upload = useRef<AbortController | null>(null)
  useEffect(() => () => upload.current?.abort(), [])
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [project, setProject] = useState<Project | null>(null)
  const [name, setName] = useState("")
  const [loading, setLoading] = useState(true)
  const projectId = project?.id
  function showProject(next: Project | null) {
    setClipping(false)
    setSearch("")
    setKind("all")
    setUploadLabel("")
    setProject(next)
    if (home) window.history.replaceState(null, "", next ? `#editor/${next.id}` : "#editor")
  }
  const [listError, setListError] = useState("")
  const [listAttempt, setListAttempt] = useState(0)
  const [busy, setBusy] = useState<"create" | "open" | "import" | null>(initialProject ? "open" : null)
  const [error, setError] = useState("")
  const fileInput = useRef<HTMLInputElement>(null)
  const audioInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const controller = new AbortController()

    let timer: number

    async function fetchProjects(initial = false) {
      try {
        if (!initial && document.hidden) return
        const fresh = await listProjects(controller.signal)
        if (!controller.signal.aborted) {
          setProjects(fresh)
          setListError("")
        }
      } catch (error) {
        if (initial && !controller.signal.aborted) setListError(describeError(error))
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false)
          timer = window.setTimeout(() => void fetchProjects(), 10000)
        }
      }
    }

    void fetchProjects(true)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [listAttempt])

  useEffect(() => {
    if (!initialProject) return
    const controller = new AbortController()
    void loadProject(initialProject, controller.signal).then(value => {
      if (!controller.signal.aborted) setProject(value)
    }).catch(error => { if (!controller.signal.aborted) setError(describeError(error)) })
      .finally(() => { if (!controller.signal.aborted) setBusy(null) })
    return () => controller.abort()
  }, [initialProject])

  useEffect(() => {
    if (!projectId) return
    const id = projectId
    const controller = new AbortController()
    let timer: number

    async function refreshProject() {
      try {
        if (document.hidden) return
        const fresh = await loadProject(id, controller.signal)
        if (!controller.signal.aborted) {
          setProject((current) => {
            if (current?.id !== id || (fresh.assets.length <= current.assets.length && fresh.updated_at <= current.updated_at)) return current
            return fresh
          })
        }
      } catch {
        // Keep the current project visible during a temporary connection failure.
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(() => void refreshProject(), 6000)
      }
    }

    timer = window.setTimeout(() => void refreshProject(), 6000)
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
      showProject(created)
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
      showProject(null)
      return
    }
    setBusy("open")
    try {
      showProject(await loadProject(id))
    } catch (error) {
      setError(describeError(error))
    } finally {
      setBusy(null)
    }
  }


  async function handleImport(files: File[]) {
    if (!files.length || busy || upload.current) return
    const controller = new AbortController()
    upload.current = controller
    setBusy("import")
    setError("")
    const errors: string[] = []
    try {
      const target = project ?? await createProject(files[0].name.replace(/\.[^.]+$/, "").trim().slice(0, 100) || "Untitled project")
      setProjects((previous) => [target, ...previous.filter(({ id }) => id !== target.id)])
      if (!project) showProject(target)
      let initialize = !project
      for (const [index, file] of files.entries()) {
        if (controller.signal.aborted) break
        setUploadLabel(`Importing ${index + 1} of ${files.length} · ${file.name}`)
        try {
          const asset = file.size >= 64 * 1024 * 1024
            ? await uploadLongRecording(target.id, file, controller.signal, initialize,
                (progress) => setUploadLabel(`Importing ${file.name} · ${Math.floor(progress * 100)}%`))
            : await importAsset(target.id, file, controller.signal, initialize)
          if (initialize && asset.kind === "video" && asset.duration_us !== null) {
            initialize = false
            try {
              const fresh = await loadProject(target.id, controller.signal)
              setProject((current) => current?.id === fresh.id ? fresh : current)
            } catch (error) {
              if (!controller.signal.aborted) errors.push(describeError(error))
            }
          }
          setProject((current) => {
            if (current?.id !== target.id || current.assets.some(({ id }) => id === asset.id)) return current
            return { ...current, assets: [...current.assets, asset] }
          })
        } catch (error) {
          if (!controller.signal.aborted) errors.push(describeError(error))
        }
      }
      if (controller.signal.aborted) setUploadLabel("Import paused. Choose the same large file to resume.")
    } catch (error) {
      errors.push(describeError(error))
    } finally {
      setError(errors.join(" "))
      if (!controller.signal.aborted) setUploadLabel("")
      upload.current = null
      setBusy(null)
      if (fileInput.current) fileInput.current.value = ""
      if (audioInput.current) audioInput.current.value = ""
    }
  }

  async function chooseFiles() {
    const picker = (window as Window & {
      showOpenFilePicker?: (options: { multiple: boolean }) => Promise<{ getFile: () => Promise<File> }[]>
    }).showOpenFilePicker
    if (picker) {
      try {
        const handles = await picker.call(window, { multiple: true })
        await handleImport(await Promise.all(handles.map((handle) => handle.getFile())))
        return
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") return
      }
    }
    fileInput.current?.click()
  }

  const visibleAssets = project?.assets.filter(asset => (kind === "all" || kind === asset.kind) &&
    asset.filename.toLowerCase().includes(search.trim().toLowerCase())) ?? []
  const library = <div className="library">
    <h2>Media library</h2>
    <div className={`drop-media ${dragOver ? "is-dragging" : ""}`}
      onDragOver={(event) => { if (event.dataTransfer.types.includes("Files")) { event.preventDefault(); setDragOver(true) } }}
      onDragLeave={() => setDragOver(false)}
      onDrop={(event) => { event.preventDefault(); setDragOver(false); void handleImport(Array.from(event.dataTransfer.files)) }}>
      <Upload size={20} aria-hidden="true" />
      <Button type="button" disabled={busy !== null} onClick={() => void chooseFiles()}>{busy === "import" ? "Importing…" : "Import media"}</Button>
      <small>or drop video, audio and images</small>
      <input ref={fileInput} aria-label="Media file" type="file" multiple className="sr-only" tabIndex={-1}
        accept="video/*,audio/*,image/*,.mkv,.m4v,.tiff"
        disabled={busy !== null} onChange={(event) => void handleImport(Array.from(event.currentTarget.files ?? []))} />
    </div>
    {uploadLabel && <p role="status" className="text-xs break-all">{uploadLabel}</p>}
    {busy === "import" && <Button variant="outline" size="sm" onClick={() => upload.current?.abort()}>Cancel import</Button>}
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    {!!project?.assets.length && <div className="library-filters">
      <input aria-label="Search media" placeholder="Search media" className={inputClass} value={search} onChange={(event) => setSearch(event.target.value)} />
      <select aria-label="Filter media" value={kind} onChange={(event) => setKind(event.target.value)} className={inputClass}>
        <option value="all">All</option><option value="video">Video</option><option value="audio">Audio</option><option value="image">Image</option>
      </select>
    </div>}
    {!project?.assets.length ? <p className="text-xs text-muted-foreground">No media imported yet.</p> :
      !visibleAssets.length ? <p role="status" className="text-sm">No matching media.</p> :
      <ul className="space-y-2">{visibleAssets
        .map((asset) => <MediaMetadata key={asset.id} asset={asset} projectId={project.id} />)}</ul>}
  </div>

  return <main className="editor" aria-busy={busy !== null}>
    <header className="editor-header">
      <button type="button" onClick={home} className="editor-brand" aria-label="Reelio home"><Brand /></button>
      <div className="project-switcher">
        <h1 title={project?.name}>{project?.name || "Untitled project"}</h1>
        <select aria-label="Open project" value={project?.id ?? ""} disabled={loading || busy !== null}
          onChange={(event) => void handleOpen(event.target.value)} className={inputClass}>
          <option value="">{loading ? "Loading projects…" : "Select a project"}</option>
          {project && !projects.some(item => item.id === project.id) && <option value={project.id}>{project.name}</option>}
          {projects.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
        </select>
      </div>
      <Button asChild size="sm" variant="outline">
        <a href="#template-builder" target="_blank" rel="noopener">Build a template</a>
      </Button>
      <Button asChild size="sm" variant="outline">
        <a href={project ? "#battle/"+project.id : "#battle"} target="_blank" rel="noopener">Battle Studio</a>
      </Button>
      <Button asChild size="sm" variant="outline">
        <a href={project ? "#generate/"+project.id : "#generate"} target="_blank" rel="noopener">Generate video</a>
      </Button>
      {project && <Button type="button" size="sm" variant="secondary" onClick={() => setClipping((previous) => !previous)}>
        {clipping ? "Back to editor" : "Intelligent clipping"}
      </Button>}
      {project && <WorkflowInspector key={project.id} project={project} />}
      <div id="editor-actions" />
      {connection}
    </header>
    {(listError || busy === "open") && <div className="editor-notice">
      {listError ? <><span role="alert">{listError}</span><Button variant="secondary" onClick={() => setListAttempt((previous) => previous + 1)}>Reload projects</Button></> : "Opening project…"}
    </div>}
    {project ? (clipping ? <ClippingWorkspace key={project.id} project={project} library={library}
      openProject={(id) => {setClipping(false); void handleOpen(id)}} /> : <TimelineEditor key={project.id} project={project} library={library} automation={automation} importAudio={<>
      <Button type="button" variant="outline" size="sm" disabled={busy !== null} onClick={() => audioInput.current?.click()}>Import audio or music</Button>
      <input ref={audioInput} aria-label="Audio files" type="file" multiple className="sr-only" tabIndex={-1}
        accept="audio/*,.flac,.ogg,.wav,.mp3,.m4a,.opus" disabled={busy !== null}
        onChange={(event) => void handleImport(Array.from(event.currentTarget.files ?? []))} />
    </>} />) : <div className="editor-empty">
      <aside className="editor-library">{library}
        <details className="new-project"><summary>Start with an empty canvas</summary>
          <form onSubmit={handleCreate} className="grid gap-2">
            <label htmlFor="project-name">Project name</label>
            <input id="project-name" value={name} onChange={(event) => setName(event.target.value)} maxLength={120} className={inputClass} required />
            <Button disabled={busy !== null || !name.trim()}>{busy === "create" ? "Creating…" : "Create project"}</Button>
          </form>
        </details>
      </aside>
      <section className="editor-empty-stage"><PanelTop size={32}/><h2>Start a video</h2><p>Import footage or create a project and add a scene.</p>
        <div className="flex flex-wrap justify-center gap-5"><span><FileVideo size={16}/>Video</span><span><AudioLines size={16}/>Audio</span><span><ImageIcon size={16}/>Images</span></div>
      </section>
    </div>}
  </main>
}
