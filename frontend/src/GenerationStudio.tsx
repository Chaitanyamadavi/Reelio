import { useCallback, useEffect, useState } from "react"
import { Models } from "@/Models"
import { Button } from "@/components/ui/button"
import { SceneApproval, SceneFields, VisualInput } from "@/GenerationScene"
import {
  api,
  blank,
  dollars,
  modes,
  problem,
  storyboard,
  type Continuity,
  type History,
  type Mode,
  type Model,
  type Run,
  type Shot,
} from "@/lib/generation"
import {
  assetUrl,
  createProject,
  importAsset,
  listProjects,
  loadProject,
  loadTimeline,
  startExport,
  exportStatus,
  exportVideoUrl,
  cancelExport,
  type ExportStatus,
  type Project,
  type ProjectSummary,
  type TimelineState,
} from "@/lib/projects"

const canvases = {
  "16:9": { width: 1280, height: 720 },
  "9:16": { width: 720, height: 1280 },
  "1:1": { width: 960, height: 960 },
}
const initial: Continuity = { direction: "", accent: "#6554df", seed: 42, reference_id: null }
const running = (status?: string) => !!status && ["running", "cancelling", "pausing"].includes(status)
const pending = (status?: string) => !!status && !["cancelled", "succeeded", "failed"].includes(status)
const root = (id: string) => "projects/" + id

export default function GenerationStudio({
  initialProject,
  target,
}: {
  initialProject?: string
  target?: string
}) {
  const first = initialProject === "new" && target && Object.hasOwn(modes, target) ? (target as Mode) : "text"
  const [project, setProject] = useState<Project>()
  const [projects, list] = useState<ProjectSummary[]>([])
  const [history, log] = useState<History[]>([])
  const [models, providers] = useState<Model[]>([])
  const [name, rename] = useState("My production")
  const [aspect, canvas] = useState<keyof typeof canvases>("16:9")
  const [continuity, connect] = useState<Continuity>(initial)
  const [shots, edit] = useState<Shot[]>([blank(first)])
  const [brief, plan] = useState("")
  const [run, record] = useState<Run>()
  const [timeline, revision] = useState<TimelineState>()
  const [previous, replace] = useState<string>()
  const [output, exported] = useState<ExportStatus>()
  const [error, fail] = useState("")
  const [busy, lock] = useState("")
  const projectId = project?.id
  const loadModels = useCallback(() => {
    api<Model[]>("generation/models")
      .then(providers)
      .catch((e) => fail(problem(e)))
  }, [])
  const refresh = useCallback(async (id: string, signal?: AbortSignal) => {
    const [current, old, state] = await Promise.all([
      loadProject(id, signal),
      api<History[]>(root(id) + "/generation", undefined, signal),
      loadTimeline(id, signal ?? new AbortController().signal),
    ])
    if (!signal?.aborted) {
      setProject(current)
      log(old)
      revision(state)
    }
  }, [])
  const open = useCallback(
    async (id: string, runId?: string, signal?: AbortSignal) => {
      const current = runId ? await api<Run>(root(id) + "/workflows/" + runId, undefined, signal) : undefined
      if (current?.workflow.tasks.some((t) => !t.action.shot))
        throw new Error("Choose a generation workflow.")
      if (current?.workflow.tasks.some(t=>"battle" in t.action.shot)) {
        if(!signal?.aborted) window.location.hash="battle/"+id
        return
      }
      if (id) await refresh(id, signal)
      else {
        window.history.replaceState(null, "", "#generate")
        setProject(undefined)
        log([])
        revision(undefined)
      }
      if (signal?.aborted) return
      record(current)
      replace(current?.workflow.tasks.find((t) => t.action.regenerated_from)?.action.regenerated_from)
      rename(current?.workflow.name ?? "My production")
      connect(current?.workflow.tasks[0].action.continuity ?? initial)
      edit(current?.workflow.tasks.map((t) => t.action.shot) ?? [blank(first)])
      exported(undefined)
      plan("")
    },
    [first, refresh],
  )

  useEffect(() => {
    const c = new AbortController()
    window.scrollTo?.(0, 0)
    loadModels()
    listProjects(c.signal)
      .then(async (items) => {
        if (c.signal.aborted) return
        list(items)
        if (initialProject && initialProject !== "new") await open(initialProject, target, c.signal)
      })
      .catch((e) => {
        if (!c.signal.aborted) fail(problem(e))
      })
    return () => c.abort()
  }, [initialProject, target, open, loadModels])

  const runId = run?.id
  const status = run?.status
  useEffect(() => {
    if (projectId && runId) {
      window.history.replaceState(null, "", "#generate/" + projectId + "/" + runId)
    } else if (projectId) {
      window.history.replaceState(null, "", "#generate/" + projectId)
    }
  }, [projectId, runId])
  useEffect(() => {
    if (!projectId || !runId) return
    const c = new AbortController()
    let timer: number
    async function check() {
      try {
        const live = await api<Run>(root(projectId!) + "/workflows/" + runId, undefined, c.signal)
        if (c.signal.aborted) return
        record(live)
        if (running(live.status)) timer = window.setTimeout(check, 850)
        else await refresh(projectId!, c.signal)
      } catch (e) {
        if (!c.signal.aborted) {
          fail(problem(e))
          timer = window.setTimeout(check, 3500)
        }
      }
    }
    timer = window.setTimeout(check, running(status) ? 400 : 0)
    return () => {
      c.abort()
      window.clearTimeout(timer)
    }
  }, [projectId, runId, status, refresh])

  const rendering = output?.status === "running" || output?.status === "queued"
  useEffect(() => {
    if (!rendering || !output || !projectId) return
    const c = new AbortController()
    const timer = window.setTimeout(
      () =>
        exportStatus(projectId, output.id, c.signal)
          .then(exported)
          .catch((e) => {
            if (!c.signal.aborted) {
              fail(problem(e))
              exported(undefined)
            }
          }),
      800,
    )
    return () => {
      c.abort()
      window.clearTimeout(timer)
    }
  }, [projectId, output, rendering])

  async function work(label: string, fn: () => Promise<void>) {
    if (busy) return
    lock(label)
    fail("")
    try {
      await fn()
    } catch (e) {
      fail(problem(e))
    } finally {
      lock("")
    }
  }
  async function ensure() {
    if (project) return project
    const next = await createProject(name.trim() || "My production", {
      resolution: canvases[aspect],
      frame_rate: { numerator: 24, denominator: 1 },
    })
    setProject(next)
    list((old) => [next, ...old])
    return next
  }
  function upload(file: File, choose: (id: string) => void) {
    void work("Importing visual", async () => {
      const current = await ensure()
      const asset = await importAsset(current.id, file)
      await refresh(current.id)
      choose(asset.id)
    })
  }
  function patch(i: number, changes: Partial<Shot>) {
    edit((old) => old.map((s, index) => (index === i ? { ...s, ...changes } : s)))
  }
  const media = { project: projectId ?? "", assets: project?.assets ?? [], upload }
  const estimate = (s: Shot) => models.find((p) => p.id === s.profile)?.usd ?? 0
  const sum = shots.reduce((total, s) => total + estimate(s), 0)
  const frozen = !!busy || pending(status) || rendering
  const ready = run?.status === "succeeded"
  const assembled =
    ready &&
    run.workflow.tasks.every((t) =>
      timeline?.timeline.tracks.some((track) =>
        track.clips.some((c) => c.asset_id === run.tasks[t.id].artifact?.asset_id),
      ),
    )
  const progress =
    run && Object.values(run.tasks).reduce((n, t) => n + t.progress, 0) / run.workflow.tasks.length

  function submit(i?: number) {
    void work("Checking storyboard", async () => {
      if (
        shots.some((s) => !s.prompt.trim() || !Number.isInteger(s.seconds) || s.seconds < 1 || s.seconds > 30)
      )
        throw new Error("Give each scene a prompt and a duration of 1 to 30 whole seconds.")
      const current = await ensure()
      const state = await loadTimeline(current.id, new AbortController().signal)
      const scenes = shots.map((s, index) => (index === i ? { ...s, variant: s.variant + 1 } : s))
      const next = await api<Run>(root(current.id) + "/generation", {
        name,
        request_id: crypto.randomUUID(),
        revision: state.revision,
        continuity,
        scenes,
        ...(i != null && run ? { previous: run.id, regenerate: [i] } : {}),
      })
      replace(i != null && assembled ? run?.id : undefined)
      edit(next.workflow.tasks.map((t) => t.action.shot))
      connect(next.workflow.tasks[0].action.continuity)
      record(next)
      revision(state)
      exported(undefined)
    })
  }
  function control(command: string) {
    void work("Updating generation", async () =>
      record(await api<Run>(root(projectId!) + "/workflows/" + runId + "/control/" + command, {})),
    )
  }
  function assemble(swap = false) {
    void work("Applying scene edits", async () => {
      const current = await api<TimelineState>(root(projectId!) + "/generation/" + runId + "/assemble", {
        revision: timeline!.revision,
        replace_run: swap ? previous : null,
      })
      revision(current)
      if (!current.timeline.tracks.length)
        throw new Error("This edit was undone. Redo in the editor to restore it.")
      exported(undefined)
    })
  }
  return (
    <main className="site-content">
      <section className="create-video generation">
        <div className="shorts-actions">
          <a href="#">← Reelio home</a>
          {projectId && (
            <a target="_blank" rel="noopener" href={"#editor/" + projectId + "/manual"}>
              Open project in editor ↗
            </a>
          )}
        </div>
        <h1>Generation studio</h1>
        <div className="studio">
          <fieldset disabled={!!busy || rendering}>
            <div className="control-grid">
              <label>
                Project
                <select
                  value={projectId ?? ""}
                  onChange={(e) => {
                    const id = e.target.value
                    void work("Opening project", () => open(id))
                  }}
                >
                  <option value="">New project</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
              {!project && (
                <label>
                  Canvas
                  <select value={aspect} onChange={(e) => canvas(e.target.value as typeof aspect)}>
                    {Object.keys(canvases).map((a) => (
                      <option key={a}>{a}</option>
                    ))}
                  </select>
                </label>
              )}
              {project && (
                <label>
                  Generation history
                  <select
                    value={runId ?? ""}
                    onChange={(e) => {
                      const id = e.target.value
                      void work("Opening generation", () => open(project.id, id))
                    }}
                  >
                    <option value="">New storyboard</option>
                    {run && !history.some((h) => h.id === run.id) && (
                      <option value={run.id}>
                        {run.workflow.name} · {status}
                      </option>
                    )}
                    {history.map((h) => (
                      <option key={h.id} value={h.id}>
                        {h.name} · {h.status} · {new Date(h.updated_at * 1000).toLocaleString()}
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </div>
          </fieldset>
          <Models onSave={loadModels} />
          {models.map((p) => (
            <small key={p.id}>
              {p.id} · {p.model} · {p.source ?? "text"} to video {p.reference ? "with reference" : ""} ·{" "}
              {dollars(p.usd)} per scene {p.problem}
            </small>
          ))}
          {!models.length && (
            <p>
              Motion graphics and manual production are ready offline. Configure a ComfyUI video graph in
              Models and usage for AI generation.
            </p>
          )}
          {run && (
            <section className="gen-status">
              {status === "failed" && (
                <p>Retry uses the saved settings. Generate a new version to use your changes.</p>
              )}
              <div className="shorts-actions">
                <strong>
                  {run.workflow.name} · {status} · {Math.round(progress ?? 0)}%
                </strong>
                {["running", "approval"].includes(run.status) && (
                  <Button size="sm" variant="outline" disabled={!!busy} onClick={() => control("pause")}>
                    Pause
                  </Button>
                )}
                {["paused", "failed", "interrupted"].includes(run.status) && (
                  <Button size="sm" disabled={!!busy} onClick={() => control("resume")}>
                    {status === "failed" ? "Retry failed scenes" : "Resume"}
                  </Button>
                )}
                {pending(status) && status !== "cancelling" && (
                  <Button size="sm" variant="outline" disabled={!!busy} onClick={() => control("cancel")}>
                    Cancel generation
                  </Button>
                )}
              </div>
              <progress className="w-full accent-primary" value={progress} max="100" />
              {ready && timeline && projectId && (
                <div className="shorts-actions">
                  {!assembled ? (
                    <>
                      {previous && (
                        <Button disabled={!!busy} onClick={() => assemble(true)}>
                          Replace regenerated scenes
                        </Button>
                      )}
                      <Button
                        variant={previous ? "outline" : "default"}
                        disabled={!!busy}
                        onClick={() => assemble()}
                      >
                        {timeline.timeline.tracks.length ? "Append storyboard" : "Add to timeline"}
                      </Button>
                    </>
                  ) : (
                    <>
                      <Button asChild variant="outline">
                        <a href={"#editor/" + projectId + "/manual"}>Edit timeline</a>
                      </Button>
                      {!rendering ? (
                        <Button
                          disabled={!!busy}
                          onClick={() =>
                            work("Starting export", async () =>
                              exported(await startExport(projectId, timeline.revision, "eco")),
                            )
                          }
                        >
                          Export timeline
                        </Button>
                      ) : (
                        <Button
                          disabled={!!busy}
                          variant="outline"
                          onClick={() =>
                            work("Cancelling export", async () =>
                              exported(await cancelExport(projectId, output!.id)),
                            )
                          }
                        >
                          Cancel export · {output.progress}%
                        </Button>
                      )}
                    </>
                  )}
                </div>
              )}
              {output?.status === "failed" && <p role="alert">{output.error}</p>}
              {output?.status === "succeeded" && projectId && (
                <>
                  <video
                    controls
                    className="gen-player"
                    aria-label="Finished video"
                    src={exportVideoUrl(projectId, output.id)}
                  />
                  <a download href={exportVideoUrl(projectId, output.id)}>
                    Download MP4
                  </a>
                </>
              )}
            </section>
          )}
          <fieldset disabled={frozen}>
            <label>
              Production name
              <input maxLength={60} value={name} onChange={(e) => rename(e.target.value)} />
            </label>
            <details open={!run}>
              <summary>Scene continuity and visual reference</summary>
              <label>
                Shared direction
                <textarea
                  value={continuity.direction}
                  maxLength={800}
                  onChange={(e) => connect({ ...continuity, direction: e.target.value })}
                />
              </label>
              <div className="control-grid">
                <label>
                  Accent
                  <input
                    type="color"
                    value={continuity.accent}
                    onChange={(e) => connect({ ...continuity, accent: e.target.value })}
                  />
                </label>
                <label>
                  Seed
                  <input
                    type="number"
                    min={0}
                    max={2147483647}
                    value={continuity.seed}
                    onChange={(e) => connect({ ...continuity, seed: +e.target.value })}
                  />
                </label>
              </div>
              <VisualInput
                {...media}
                label="Shared image"
                value={continuity.reference_id}
                choose={(reference_id) => connect({ ...continuity, reference_id })}
                kind="image"
                empty="No shared image"
              />
              <small>
                Motion graphics show this image as a corner mark. AI graphs must have a reference input.
                Manual takes remain unchanged. Changing shared settings requires regenerating the board.
              </small>
            </details>
            <details>
              <summary>Plan a longer production</summary>
              <label>
                Brief
                <textarea
                  value={brief}
                  maxLength={1600}
                  placeholder="A 15 second, three scene introduction to our product"
                  onChange={(e) => plan(e.target.value)}
                />
              </label>
              <p>
                Local planning uses the first scene’s method and source. Replaces this draft with up to 12
                scenes.
              </p>
              <Button
                variant="secondary"
                disabled={!brief.trim()}
                onClick={() => {
                  edit(storyboard(brief, shots[0], media.assets))
                  record(undefined)
                  replace(undefined)
                  exported(undefined)
                }}
              >
                Plan scenes
              </Button>
            </details>
          </fieldset>
          <div className="shorts-actions">
            <h2>Storyboard</h2>
            <span>
              {shots.length} {shots.length === 1 ? "scene" : "scenes"} ·{" "}
              {shots.reduce((n, s) => n + s.seconds, 0)} s · Estimated {dollars(sum)}
            </span>
          </div>
          {shots.map((s, i) => {
            const task = run?.workflow.tasks[i],
              state = task && run?.tasks[task.id],
              result = state?.artifact
            return (
              <article key={i} className="story-shot gen-shot">
                <fieldset disabled={frozen}>
                  <div className="shorts-actions">
                    <h3>Scene {i + 1}</h3>
                    {!run && (
                      <>
                        <Button
                          size="sm"
                          disabled={!i}
                          variant="ghost"
                          onClick={() => {
                            const copy = shots.slice()
                            copy.splice(i - 1, 0, ...copy.splice(i, 1))
                            edit(copy)
                          }}
                        >
                          Move earlier
                        </Button>
                        <Button
                          size="sm"
                          disabled={shots.length === 1}
                          variant="ghost"
                          onClick={() => edit(shots.filter((_, idx) => i !== idx))}
                        >
                          Remove
                        </Button>
                      </>
                    )}
                  </div>
                  <SceneFields shot={s} patch={(v) => patch(i, v)} models={models} media={media} />
                </fieldset>
                {state && (
                  <small>
                    {state.status} · {state.progress}% · Attempts {state.attempts} · {state.message}
                  </small>
                )}
                {state?.status === "approval" &&
                  run &&
                  task &&
                  projectId &&
                  ["approval", "running"].includes(run.status) && (
                    <SceneApproval
                      key={run.id + task.id + state.attempts}
                      path={root(projectId) + "/generation/" + run.id + "/" + task.id}
                      assets={media.assets}
                      approved={record}
                    />
                  )}
                {result && projectId && (
                  <div className="gen-take">
                    <video
                      aria-label={"Scene " + (i + 1) + " result"}
                      src={assetUrl(projectId, result.asset_id)}
                      controls
                      preload="metadata"
                    />
                    <div>
                      <p>
                        Saved take · {result.model} ·{" "}
                        {result.reused ? "Reused" : dollars(result.estimated_usd) + " estimated"}
                      </p>
                      {ready && (
                        <Button size="sm" variant="outline" disabled={frozen} onClick={() => submit(i)}>
                          Regenerate scene {i + 1} · {dollars(estimate(s))}
                        </Button>
                      )}
                    </div>
                  </div>
                )}
              </article>
            )
          })}
          <div className="shorts-actions">
            {run ? (
              <Button
                variant="outline"
                disabled={frozen}
                onClick={() => {
                  record(undefined)
                  replace(undefined)
                  exported(undefined)
                }}
              >
                Copy to new storyboard
              </Button>
            ) : (
              <Button
                variant="outline"
                disabled={frozen || shots.length >= 30}
                onClick={() =>
                  edit([...shots, { ...shots[shots.length - 1], prompt: "", variant: shots.length }])
                }
              >
                Add scene
              </Button>
            )}
            <Button disabled={frozen || !name.trim()} onClick={() => submit()}>
              {run ? "Generate new version" : "Generate storyboard"} · {dollars(sum)}
            </Button>
          </div>
          <p>
            Charges use the configured rate per scene. External scenes wait for your approval. Inspect saved
            takes before applying the storyboard.
          </p>
          {!!busy && <p role="status">{busy}…</p>}
          {error && <p role="alert">{error}</p>}
        </div>
      </section>
    </main>
  )
}
