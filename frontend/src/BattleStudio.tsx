import { useEffect, useState } from "react"
import { Swords, Clapperboard, ArrowLeft, Download } from "lucide-react"
import { SceneApproval } from "@/GenerationScene"
import { api, problem, type History, type Model, type Run } from "@/lib/generation"
import {
  assetUrl,
  createProject,
  listProjects,
  loadProject,
  loadTimeline,
  importAsset,
  startExport,
  exportStatus,
  cancelExport,
  exportVideoUrl,
  latestExport,
  type ProjectSummary,
  type MediaAsset,
  type ExportStatus,
  type TimelineState,
} from "@/lib/projects"
import "./battle.css"

type Fighter = {
  name: string
  description: string
  costume: string
  silhouette: string
  color: string
  reference_id: string | null
}
type Direction = {
  left: Fighter
  right: Fighter
  environment: string
  world: string
  style: string
  lighting: string
  brief: string
  aspect: string
  reference_id: string | null
}
type Beat = {
  action: string
  lead: string
  camera: string
  effect: string
  seconds: number
  prompt: string
  variant: number
  engine: string
  profile: string | null
  source_id: string | null
}
type Board = {
  direction: Direction
  story: string
  scenes: Beat[]
  template: string
  music_id: string | null
  impact_id: string | null
}
type Art = { frames: string[]; sheets: string[] }
type Review = { index: number; issues: string[]; motion: number; origin: string }
type State = TimelineState & { timeline: { battle?: Board } }
const sides = ["left", "right"] as const
const cast: Fighter[] = [
  {
    name: "Kiva",
    description: "An adult archivist from the cloud terraces",
    costume: "Gold crest and black glass armor",
    silhouette: "crest",
    color: "#FFCE56",
    reference_id: null,
  },
  {
    name: "Orin",
    description: "A veteran scout of the northern watch",
    costume: "Indigo armor with a violet mantle",
    silhouette: "mantle",
    color: "#BA92FF",
    reference_id: null,
  },
  {
    name: "Nemi",
    description: "An adult pathfinder from the river guard",
    costume: "Jade sash and a windswept green scarf",
    silhouette: "scarf",
    color: "#75FFAC",
    reference_id: null,
  },
]
function choice(label: string, value: string, options: readonly string[], set: (v: string) => void) {
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => set(e.target.value)}>
        {options.map((v) => (
          <option key={v}>{v}</option>
        ))}
      </select>
    </label>
  )
}
function field(label: string, value: string, set: (v: string) => void, max = 120) {
  return (
    <label>
      {label}
      <input value={value} maxLength={max} onChange={(e) => set(e.target.value)} />
    </label>
  )
}
function Lobby() {
  const [projects, list] = useState<ProjectSummary[]>([])
  const [name, title] = useState("Beacon at dusk")
  const [error, fail] = useState("")
  const [busy, lock] = useState(false)
  useEffect(() => {
    const c = new AbortController()
    listProjects(c.signal)
      .then(list)
      .catch((e) => {
        if (!c.signal.aborted) fail(problem(e))
      })
    return () => c.abort()
  }, [])
  return (
    <section className="duel-lobby">
      <div>
        <small>REELIO / ACTION PRODUCTION</small>
        <h1>
          Anime &amp; Cinematic
          <br />
          Battle Studio
        </h1>
        <p>
          Stage an original duel, direct your shots and cut to a score. Animate locally or choose a configured
          video model for individual scenes.
        </p>
      </div>
      <form
        onSubmit={async (e) => {
          e.preventDefault()
          lock(true)
          try {
            const p = await createProject(name, { frame_rate: { numerator: 24, denominator: 1 } })
            window.location.hash = "battle/" + p.id
          } catch (e) {
            fail(problem(e))
            lock(false)
          }
        }}
      >
        {field("Project name", name, title, 60)}
        <button className="ignite" disabled={busy || !name.trim()}>
          <Swords size={17} />
          Create battle
        </button>
        <label>
          Open a project
          <select
            value=""
            onChange={(e) => {
              if (e.target.value) window.location.hash = "battle/" + e.target.value
            }}
          >
            <option value="">Choose a project…</option>
            {projects.map((p) => (
              <option value={p.id} key={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <p>Assembly needs an empty timeline or an unchanged Battle Studio cut.</p>
        {error && <p role="alert">{error}</p>}
      </form>
    </section>
  )
}

export default function BattleStudio({ id }: { id?: string }) {
  return (
    <main className="duel">
      <div className="duel-wrap">
        <header>
          <a href="#">
            <ArrowLeft size={16} />
            Reelio
          </a>
          <a href="#battle">
            <Swords size={18} />
            Battle Studio
          </a>
          {id && (
            <a href={"#editor/" + id + "/manual"} target="_blank" rel="noopener">
              Open in Editor ↗
            </a>
          )}
        </header>
        {id ? <Production id={id} /> : <Lobby />}
      </div>
    </main>
  )
}

function Production({ id }: { id: string }) {
  const root = "projects/" + id,
    path = root + "/battle"
  const [board, set] = useState<Board>()
  const [name, title] = useState("")
  const [assets, media] = useState<MediaAsset[]>([])
  const [revision, rev] = useState(0)
  const [saved, persist] = useState<Board>()
  const [presets, library] = useState<Fighter[]>([])
  const [art, paint] = useState<Art & { board: Board }>()
  const [models, profiles] = useState<Model[]>([])
  const [run, record] = useState<Run>()
  const [review, report] = useState<Review[]>([])
  const [selected, select] = useState<number[]>([])
  const [output, result] = useState<ExportStatus>()
  const [error, fail] = useState("")
  const [busy, lock] = useState("")
  const active =
    run && ["running", "cancelling", "pausing", "approval", "paused", "interrupted"].includes(run.status)
  const exporting = output?.status === "running" || output?.status === "queued"
  const frozen = !!busy || active || exporting
  const runPath = root + "/workflows/" + run?.id
  useEffect(() => {
    const c = new AbortController(),
      signal = c.signal
    async function load() {
      const [p, state, initial, available, history] = await Promise.all([
        loadProject(id, signal),
        loadTimeline(id, signal) as Promise<State>,
        api<Board>(path + "/plan", {}, signal),
        api<Model[]>("generation/models", undefined, signal),
        api<History[]>(root + "/generation", undefined, signal),
      ])
      const last = state.timeline.battle && history.find((h) => h.name === "Battle Studio")
      const live = last ? await api<Run>(root + "/workflows/" + last.id, undefined, signal) : undefined
      if (signal.aborted) return
      const draft = state.timeline.battle
      library([initial.direction.left, initial.direction.right, ...cast])
      title(p.name)
      media(p.assets)
      rev(state.revision)
      set(draft ?? initial)
      persist(draft)
      profiles(available)
      if (live?.workflow.tasks.every((t) => "battle" in t.action.shot)) record(live)
      if (draft && state.timeline.tracks.length)
        latestExport(id, signal)
          .then((o) => {
            if (o?.revision === state.revision) result(o)
          })
          .catch(() => {})
    }
    load().catch((e) => {
      if (!signal.aborted) fail(problem(e))
    })
    return () => c.abort()
  }, [id, root, path])
  useEffect(() => {
    if (!board) return
    const c = new AbortController()
    const timer = setTimeout(() => {
      api<Art>(path + "/frames", board, c.signal)
        .then((data) => paint({ ...data, board }))
        .catch((e) => {
          if (!c.signal.aborted) fail(problem(e))
        })
    }, 300)
    return () => {
      clearTimeout(timer)
      c.abort()
    }
  }, [path, board])
  useEffect(() => {
    if (!run || !["running", "pausing", "cancelling"].includes(run.status)) return
    const c = new AbortController()
    const timer = setTimeout(() => {
      api<Run>(runPath, undefined, c.signal)
        .then(record)
        .catch((e) => {
          if (!c.signal.aborted) fail(problem(e))
        })
    }, 650)
    return () => {
      clearTimeout(timer)
      c.abort()
    }
  }, [run, runPath])
  useEffect(() => {
    if (!run || run.status !== "succeeded") return
    const c = new AbortController()
    api<Review[]>(path + "/" + run.id + "/review", undefined, c.signal)
      .then((checks) => {
        report(checks)
        select((old) =>
          Array.from(new Set([...old, ...checks.filter((r) => r.issues.length).map((r) => r.index)])),
        )
      })
      .catch((e) => {
        if (!c.signal.aborted) fail(problem(e))
      })
    return () => c.abort()
  }, [path, run])
  useEffect(() => {
    if (!output || !exporting) return
    const c = new AbortController()
    const timer = setTimeout(() => {
      exportStatus(id, output.id, c.signal)
        .then(result)
        .catch((e) => {
          if (!c.signal.aborted) fail(problem(e))
        })
    }, 800)
    return () => {
      clearTimeout(timer)
      c.abort()
    }
  }, [exporting, output, id])
  function work(label: string, fn: () => Promise<void>) {
    if (busy) return
    lock(label)
    fail("")
    fn()
      .catch((e) => fail(problem(e)))
      .finally(() => lock(""))
  }
  if (!board) return <p role="status">{error || "Opening the stage…"}</p>
  const current = board,
    d = board.direction
  function change(next: Partial<Board>) {
    set({ ...current, ...next })
    result(undefined)
  }
  function direction(next: Partial<Direction>) {
    change({ direction: { ...d, ...next } })
  }
  function scene(index: number, patch: Partial<Beat>) {
    change({ scenes: current.scenes.map((b, i) => (i === index ? { ...b, ...patch } : b)) })
    if (run) select((old) => Array.from(new Set([...old, index])))
  }
  async function save(next = current) {
    const state = await api<State>(path + "/save", { revision, board: next })
    rev(state.revision)
    persist(next)
    set(next)
    return state.revision
  }
  function generate(indices?: number[]) {
    work("Submitting shots", async () => {
      const next = indices
        ? {
            ...current,
            scenes: current.scenes.map((b, i) =>
              indices.includes(i) ? { ...b, variant: b.variant + 1 } : b,
            ),
          }
        : current
      const version = await save(next)
      const live = await api<Run>(path + "/generate", {
        revision: version,
        request_id: crypto.randomUUID(),
        ...(indices ? { previous: run?.id, regenerate: indices } : {}),
      })
      report([])
      record(live)
      select([])
      result(undefined)
    })
  }
  function control(command: string) {
    work(command, async () => record(await api<Run>(runPath + "/control/" + command, {})))
  }
  function attach(label: string, value: string | null, kind: string, choose: (v: string | null) => void) {
    return (
      <div className="duel-attach">
        <label>
          {label}
          <select value={value ?? ""} onChange={(e) => choose(e.target.value || null)}>
            <option value="">None</option>
            {assets
              .filter((a) => (kind === "audio" ? a.has_audio : a.kind === kind))
              .map((a) => (
                <option key={a.id} value={a.id}>
                  {a.filename}
                </option>
              ))}
          </select>
        </label>
        <label className="duel-file">
          Import
          <input
            aria-label={"Import " + label}
            type="file"
            accept={kind + "/*"}
            onChange={(e) => {
              const file = e.target.files?.[0]
              e.target.value = ""
              if (file)
                work("Importing " + file.name, async () => {
                  const asset = await importAsset(id, file)
                  media((old) => [...old, asset])
                  choose(asset.id)
                })
            }}
          />
        </label>
        {value && kind === "image" && <img alt={label} src={assetUrl(id, value)} />}
      </div>
    )
  }
  const finished = run?.status === "succeeded"
  const missing = board.scenes.map((_, i) => i).filter((i) => !run?.tasks["scene" + (i + 1)]?.artifact)
  const retakes = Array.from(new Set([...selected, ...missing]))
  return (
    <>
      <div className="duel-title">
        <div>
          <small>ANIME &amp; CINEMATIC / REVISION {revision}</small>
          <h1>{name}</h1>
        </div>
        <span>
          {board.scenes.length} shots · {board.scenes.reduce((s, b) => s + b.seconds, 0)}s · {d.aspect}
        </span>
      </div>
      <div className="duel-bar">
        <strong role="status">
          {busy ||
            (active
              ? run?.status
              : exporting
                ? "Exporting " + (output?.progress ?? 0) + "%"
                : saved === board
                  ? "Saved"
                  : "Unsaved changes")}
        </strong>
        <button
          disabled={frozen || saved === board}
          onClick={() =>
            work("Saving", async () => {
              await save()
            })
          }
        >
          Save board
        </button>
        <button disabled={frozen} className="ignite" onClick={() => generate()}>
          <Clapperboard size={16} />
          Generate all shots
        </button>
        {run && !active && (
          <button disabled={frozen || !retakes.length} onClick={() => generate(retakes)}>
            Regenerate selected ({retakes.length})
          </button>
        )}
        {run && ["interrupted", "paused", "failed"].includes(run.status) && (
          <button onClick={() => control("resume")}>Resume</button>
        )}
        {active && <button onClick={() => control("cancel")}>Cancel generation</button>}
        {finished && (
          <button
            className="ignite"
            disabled={frozen || !review.length}
            onClick={() =>
              work("Assembling", async () => {
                const version = await save()
                const state = await api<State>(path + "/" + run.id + "/assemble", { revision: version })
                rev(state.revision)
                result(await startExport(id, state.revision, "eco"))
              })
            }
          >
            Assemble &amp; export
          </button>
        )}
        {exporting && output && (
          <button onClick={() => work("Cancelling", async () => result(await cancelExport(id, output.id)))}>
            Cancel export
          </button>
        )}
        {(error || output?.error) && <p role="alert">{error || output?.error}</p>}
      </div>
      {output?.status === "succeeded" && (
        <section className="duel-output">
          <video controls src={exportVideoUrl(id, output.id)} />
          <a download="battle.mp4" href={exportVideoUrl(id, output.id)}>
            <Download size={17} />
            Download MP4
          </a>
        </section>
      )}
      <fieldset disabled={frozen}>
        <div className="duel-grid">
          <section className="duel-panel">
            <small>01 / DIRECTION</small>
            <h2>Set the stage</h2>
            {art && <img className="duel-cover" src={art.frames[0]} alt="Procedural establishing frame" />}
            {field("Story premise", d.brief, (brief) => direction({ brief }))}
            <div className="duel-row">
              {choice("Style", d.style, ["anime", "cinematic"], (style) => direction({ style }))}
              {choice("Canvas", d.aspect, ["16:9", "9:16", "21:9"], (aspect) => direction({ aspect }))}
            </div>
            <div className="duel-row">
              {choice("Location", d.world, ["citadel", "peaks", "ruins"], (world) => direction({ world }))}
              {choice("Lighting", d.lighting, ["eclipse", "sunset", "storm"], (lighting) =>
                direction({ lighting }),
              )}
            </div>
            {field("Environment details", d.environment, (environment) => direction({ environment }))}
          </section>
          {sides.map((side, i) => {
            const f = d[side]
            const patch = (values: Partial<Fighter>) => direction({ [side]: { ...f, ...values } })
            return (
              <section className="duel-panel" key={side}>
                <small style={{ color: f.color }}>02 / {side.toUpperCase()} FIGHTER</small>
                <h2>{f.name}</h2>
                {art && (
                  <a href={art.sheets[i]} download={f.name + ".jpg"}>
                    <img src={art.sheets[i]} alt={side + " character reference sheet"} />
                    Download pose sheet ↓
                  </a>
                )}
                <label>
                  Character
                  <select
                    value=""
                    onChange={(e) => {
                      if (e.target.value) patch(presets[+e.target.value])
                    }}
                  >
                    <option value="">Choose a fighter…</option>
                    {presets.map((p, i) => (
                      <option value={i} key={p.name}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </label>
                {field("Name", f.name, (name) => patch({ name }), 32)}
                {field("Description", f.description, (description) => patch({ description }))}
                {field("Costume", f.costume, (costume) => patch({ costume }))}
                <div className="duel-row">
                  {choice("Silhouette", f.silhouette, ["scarf", "mantle", "crest"], (silhouette) =>
                    patch({ silhouette }),
                  )}
                  <label>
                    Accent
                    <input
                      type="color"
                      value={f.color}
                      onChange={(e) => patch({ color: e.target.value.toUpperCase() })}
                    />
                  </label>
                </div>
                {attach(side + " costume reference", f.reference_id, "image", (reference_id) =>
                  patch({ reference_id }),
                )}
              </section>
            )
          })}
        </div>
        <section className="duel-panel">
          <small>03 / CHOREOGRAPHY</small>
          <div className="duel-title">
            <h2>Storyboard</h2>
            <button
              onClick={() =>
                work("Planning", async () => {
                  const planned = await api<Board>(path + "/plan", d)
                  change({ ...planned, impact_id: board.impact_id, music_id: board.music_id })
                  select([])
                  report([])
                })
              }
            >
              Replan story &amp; replace shots
            </button>
          </div>
          <p>{board.story}</p>
          <p>
            The local planner uses names, setting and cues like “leap” and “fracture”. Replan after changing
            the premise. Pose sheets and board frames are procedural. Local animation follows rig, color,
            action and camera settings. Descriptions and shot prompts guide AI models.
          </p>
          <div className="duel-row">
            {choice(
              "Template grade",
              board.template,
              ["anime-kinetic", "cinematic-scene", "action-highlight", "reveal"],
              (template) => change({ template }),
            )}
            {attach("Music", board.music_id, "audio", (music_id) => change({ music_id }))}
            {attach("Impact sound", board.impact_id, "audio", (impact_id) => change({ impact_id }))}
          </div>
          <p>
            Cuts snap to nearby beats or audio attacks. Impact sound plays at contact. AI models receive the
            premise, cast descriptions and direction. Images are sent only when selected as model inputs or
            shared references. Remote shots wait for approval.
          </p>
          {attach("Shared AI reference", d.reference_id, "image", (reference_id) =>
            direction({ reference_id }),
          )}
          <div className="duel-row">
            {sides.map(
              (side) =>
                d[side].reference_id && (
                  <button key={side} onClick={() => direction({ reference_id: d[side].reference_id })}>
                    Use {d[side].name} costume as AI reference
                  </button>
                ),
            )}
          </div>
          {!models.length && (
            <p>
              No video models configured. Add a ComfyUI or compatible API graph in Models and usage for AI
              footage.{" "}
              <a href="#generate" target="_blank" rel="noopener">
                Generation studio ↗
              </a>
            </p>
          )}
        </section>
      </fieldset>
      {run && (
        <p>
          Last run · {run.status} ·{" "}
          {review.length
            ? "Six frames sampled per shot for motion, contrast and costume colors. Inspect identity, choreography and continuity by eye."
            : "Review appears after generation."}{" "}
          {saved !== board && "Takes below show the previous settings."}
        </p>
      )}
      <div className="duel-grid">
        {board.scenes.map((b, i) => {
          const task = "scene" + (i + 1),
            state = run?.tasks[task],
            take = state?.artifact,
            check = review[i],
            model = models.find((m) => m.id === b.profile)
          const edit = (patch: Partial<Beat>) => scene(i, patch)
          return (
            <section className="duel-panel" key={i}>
              <small>
                SHOT {String(i + 1).padStart(2, "0")} / {b.action.toUpperCase()}
              </small>
              {take ? (
                <>
                  <video controls preload="metadata" src={assetUrl(id, take.asset_id)} />
                  {art?.frames[i] && (
                    <details>
                      <summary>Current procedural board</summary>
                      <img className="duel-cover" src={art.frames[i]} alt={"Updated shot " + (i + 1)} />
                    </details>
                  )}
                  <strong>
                    {run?.workflow.tasks[i]?.action.shot.engine === "motion"
                      ? "Procedural animation"
                      : "AI video"}{" "}
                    · {take.model} {take.reused && "· reused"}
                  </strong>
                </>
              ) : (
                art?.frames[i] && (
                  <img className="duel-cover" src={art.frames[i]} alt={"Procedural shot " + (i + 1)} />
                )
              )}
              {state && (
                <p>
                  {state.status} · {state.progress}% {state.message}
                </p>
              )}
              {check && (
                <p className={check.issues.length ? "duel-warning" : ""}>
                  Motion Δ {check.motion} · {check.issues.join(" · ") || "Sample checks passed"}
                </p>
              )}
              {run && state?.status === "approval" && (
                <SceneApproval
                  key={run.id}
                  path={root + "/generation/" + run.id + "/" + task}
                  assets={assets}
                  approved={record}
                />
              )}
              <fieldset disabled={frozen}>
                {run && (
                  <label className="duel-check">
                    <input
                      type="checkbox"
                      checked={selected.includes(i) || missing.includes(i)}
                      disabled={missing.includes(i)}
                      onChange={(e) =>
                        select(e.target.checked ? [...selected, i] : selected.filter((n) => n !== i))
                      }
                    />
                    Retake shot {i + 1}
                  </label>
                )}
                <div className="duel-row">
                  {choice(
                    "Action",
                    b.action,
                    ["watch", "rush", "vault", "clash", "blast", "rupture", "truce"],
                    (action) => edit({ action }),
                  )}
                  {choice("Lead", b.lead, sides, (lead) => edit({ lead }))}
                  {choice("Seconds", String(b.seconds), ["1", "2", "3", "4", "5", "6", "7", "8"], (seconds) =>
                    edit({ seconds: +seconds }),
                  )}
                </div>
                <div className="duel-row">
                  {choice("Camera", b.camera, ["push", "pull", "pan", "still"], (camera) => edit({ camera }))}
                  {choice("Effect", b.effect, ["none", "sparks", "energy", "debris"], (effect) =>
                    edit({ effect }),
                  )}
                </div>
                <label>
                  Shot prompt
                  <textarea
                    rows={3}
                    maxLength={300}
                    value={b.prompt}
                    onChange={(e) => edit({ prompt: e.target.value })}
                  />
                </label>
                <label>
                  Video engine
                  <select
                    value={b.profile ?? ""}
                    onChange={(e) => {
                      const m = models.find((m) => m.id === e.target.value)
                      edit({ engine: m?.engine ?? "motion", profile: m?.id ?? null, source_id: null })
                    }}
                  >
                    <option value="">Local · procedural rig</option>
                    {b.profile && !model && (
                      <option value={b.profile} disabled>
                        Unavailable · {b.profile}
                      </option>
                    )}
                    {models.map((m) => (
                      <option value={m.id} key={m.id} disabled={!!m.problem}>
                        {m.engine === "comfyui" ? "Local AI" : "Remote AI"} · {m.model} {m.problem}
                      </option>
                    ))}
                  </select>
                </label>
                {model && (
                  <p>
                    {model.destination} · ${model.usd} per shot ·{" "}
                    {model.reference ? "Needs shared AI reference" : "Leave shared AI reference empty"}
                  </p>
                )}
                {model?.source === "image" && art?.frames[i] && (
                  <button
                    disabled={art.board !== board}
                    onClick={() =>
                      work("Importing storyboard frame", async () => {
                        const response = await fetch(art.frames[i])
                        const file = new File([await response.blob()], "battle-shot-" + (i + 1) + ".jpg", {
                          type: "image/jpeg",
                        })
                        const asset = await importAsset(id, file)
                        media((old) => [...old, asset])
                        edit({ source_id: asset.id })
                      })
                    }
                  >
                    Use storyboard as model input
                  </button>
                )}
                {model?.source &&
                  attach("Model " + model.source, b.source_id, model.source, (source_id) =>
                    edit({ source_id }),
                  )}
              </fieldset>
            </section>
          )
        })}
      </div>
    </>
  )
}
