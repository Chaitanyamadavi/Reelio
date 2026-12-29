import { modes } from "@/lib/generation"
import { useEffect, useRef, useState } from "react"
import { Button } from "@/components/ui/button"
import {
  assetUrl,
  createProject,
  importAsset,
  exportVideoUrl,
  exportStatus,
  startExport,
  cancelExport,
  loadTimeline,
  type MediaAsset,
} from "@/lib/projects"
import { type Storyboard, scenePost, previewScene } from "@/lib/scene"
import { directorRequest } from "@/lib/director"
import { type Shot, storyboard, localBoard, illustratedFrame, templates } from "@/lib/create"
import { describe, follow, queueLocal } from "@/lib/shorts"
import DirectorChoice from "@/DirectorChoice"

export default function CreateVideo({ back }: { back: () => void }) {
  const [brief, write] = useState("")
  const [shots, set] = useState<Shot[]>([])
  const [aspect, size] = useState<Storyboard["aspect_ratio"]>("16:9")
  const [motion, available] = useState(false)
  const [assets, store] = useState<MediaAsset[]>([])
  const [reference, character] = useState("")
  const [approved, approve] = useState(false)
  const [busy, status] = useState("")
  const [error, fail] = useState("")
  const [project, save] = useState("")
  const [source, credit] = useState("")
  const [built, commit] = useState<{ revision: number; scene_ids: string[] }>()
  const [dirty, change] = useState(true)
  const [video, show] = useState<{ url: string; final: boolean; label: string }>()
  const [retry, target] = useState<number>()
  const [instruction, revise] = useState("")
  const active = useRef<AbortController | null>(null)
  const result = useRef<HTMLDivElement>(null)
  const visuals = assets.filter((a) => a.kind !== "audio" && a.id !== reference)
  const audio = assets.filter((a) => a.kind === "audio")
  const objective = brief.trim() || "Introduce the imported media"
  useEffect(() => {
    fetch("/api/scenes/capabilities")
      .then((r) => r.json())
      .then((r) => available(!!r.remotion))
      .catch(() => {})
    return () => active.current?.abort()
  }, [])
  useEffect(() => {
    if (video) result.current?.scrollIntoView({ block: "center" })
  }, [video])
  function invalidate() {
    change(true)
    show(undefined)
  }
  function patch(i: number, edits: Partial<Shot>) {
    invalidate()
    set((list) => list.map((s, j) => (i === j ? { ...s, ...edits } : s)))
  }
  async function run(label: string, work: (signal: AbortSignal) => Promise<void>) {
    if (active.current) return
    const c = new AbortController()
    active.current = c
    status(label)
    fail("")
    try {
      await work(c.signal)
    } catch (e) {
      fail(c.signal.aborted ? "Cancelled." : describe(e))
    } finally {
      status("")
      active.current = null
    }
  }
  async function localProject() {
    if (project) return project
    const p = await createProject(objective.replace(/\s+/g, " ").slice(0, 90), {
      resolution: { width: 1280, height: 720 },
    })
    save(p.id)
    return p.id
  }
  function upload(file: File | Promise<File>, index?: number) {
    void run("Preparing local asset…", async (signal) => {
      const asset = await importAsset(await localProject(), await file, signal)
      store((a) => [...a, asset])
      if (index === -1) {
        character(asset.id)
        approve(false)
      } else if (index != null)
        patch(index, { media: asset.id, approved: false, tool: "Remotion", template: "product-reveal" })
    })
  }
  const payload =
    retry == null
      ? objective
      : JSON.stringify({
          brief: objective,
          scene: retry + 1,
          current_text: shots[retry].text,
          instruction: instruction || "Propose a fresh variation of this scene only.",
        })
  function plan(provider?: string) {
    void run("Planning scenes…", async () => {
      if (!brief.trim() && !assets.length) throw new Error("Enter a brief or add a local asset.")
      const next = provider
        ? (
            await directorRequest<{ scenes: Shot[] }>(
              "/director/suggest",
              "POST",
              { task: "storyboard", provider, context: payload },
              true,
            )
          ).scenes
        : localBoard(objective, visuals, motion)
      if (retry != null) {
        const old = shots[retry]
        const variation = provider
          ? next[0]
          : {
              ...old,
              text: instruction.trim() || old.text,
              template: templates[(templates.indexOf(old.template) + 1) % templates.length],
              movement: old.movement === "gentle" ? ("dynamic" as const) : ("gentle" as const),
            }
        patch(retry, { ...variation, tool: old.media ? "Remotion" : motion ? variation.tool : "FFmpeg" })
        target(undefined)
        revise("")
      } else {
        set(
          next.map((s, i) => ({
            ...s,
            media: visuals[i]?.id,
            tool: visuals[i] ? "Remotion" : motion ? s.tool : "FFmpeg",
          })),
        )
        invalidate()
      }
      credit(provider ?? "Local rules")
    })
  }
  async function assemble(signal: AbortSignal) {
    if (!dirty && built) return { id: project, ...built }
    const board = storyboard(objective, shots, aspect)
    if (!motion && shots.some((s) => s.tool === "Remotion"))
      throw new Error(
        "Layered media requires the optional Remotion renderer. Use the repository build or install the renderer.",
      )
    const id = await localProject()
    const revision = built?.revision ?? (await loadTimeline(id, signal)).revision
    const receipt = await scenePost<{ revision: number; scene_ids: string[] }>(id, "/edits", {
      revision,
      edit: { operation: "assemble", storyboard: board },
    })
    commit(receipt)
    change(false)
    return { id, ...receipt }
  }
  function render(final: boolean, index?: number) {
    void run("Assembling editable scenes…", async (signal) => {
      show(undefined)
      const { id, revision, scene_ids } = await assemble(signal)
      signal.throwIfAborted()
      const job = await queueLocal(
        () =>
          final
            ? startExport(id, revision, "eco")
            : previewScene(id, revision, "eco", index == null ? undefined : scene_ids[index]),
        signal,
        status,
      )
      await follow(
        job,
        signal,
        (j) => status((j.stage || "Rendering") + " · " + (j.progress ?? 0) + "%"),
        () => exportStatus(id, job.id, AbortSignal.timeout(15000)),
        () => cancelExport(id, job.id),
      )
      show({
        url: exportVideoUrl(id, job.id),
        final,
        label: final ? "Final MP4" : index == null ? "Video preview" : "Scene " + (index + 1) + " preview",
      })
    })
  }
  return (
    <section className="create-video" aria-label="Create Video">
      <Button variant="ghost" disabled={!!busy} onClick={back}>
        ← Generate Shorts
      </Button>
      <h1>Create Video</h1>
      <section className="generation-menu" aria-label="Generation workflows">
        <div className="shorts-actions"><h2>Generation studio</h2><a href="#battle">Anime &amp; Cinematic Battle Studio ↗</a><a href="#generate">History and models ↗</a></div>
        <p>Start with local motion graphics, an installed AI model or a finished take.</p>
        <div>{Object.entries(modes).map(([key,[title,description]])=><a key={key} href={"#generate/new/"+key}>
          <strong>{title} ↗</strong><small>{description}</small>
        </a>)}</div>
      </section>
      <h2 className="text-xl font-semibold mb-3">Storyboard and scene graphics</h2>
      <div className="studio">
        <fieldset disabled={!!busy}>
          <label>
            Creative brief
            <textarea
              rows={3}
              placeholder="Make a six-second, two-scene video about sunrise"
              maxLength={1600}
              value={brief}
              onChange={(e) => {
                write(e.target.value)
                invalidate()
              }}
            />
          </label>
          <div className="control-grid">
            <label>
              Local media · optional
              <input
                type="file"
                accept="video/*,image/*,audio/*"
                onChange={(e) => {
                  const f = e.target.files?.[0]
                  if (f) upload(f)
                  e.target.value = ""
                }}
              />
            </label>
            <label>
              Canvas
              <select
                value={aspect}
                onChange={(e) => {
                  size(e.target.value as typeof aspect)
                  invalidate()
                }}
              >
                <option>16:9</option>
                <option>9:16</option>
                <option>1:1</option>
              </select>
            </label>
          </div>
          {assets.length > 0 && <small>{assets.map((a) => a.filename).join(" · ")}</small>}
          {retry != null && (
            <>
              <label>
                Revise scene {retry + 1}
                <input
                  value={instruction}
                  placeholder="New text locally, or direction for your connected agent"
                  onChange={(e) => revise(e.target.value)}
                />
              </label>
              <Button variant="ghost" onClick={() => target(undefined)}>
                Cancel revision
              </Button>
            </>
          )}
          <DirectorChoice
            payload={payload}
            busy={!!busy}
            local={() => plan()}
            send={plan}
            label={retry != null ? "Retry scene" : shots.length ? "Replan storyboard" : "Plan storyboard"}
          />
          <p>
            Local rules work offline. Connected directors propose text and timing. Scene graphics use{" "}
            {motion ? "Remotion and FFmpeg" : "FFmpeg titles · Remotion unavailable"}.
          </p>
          <details>
            <summary>Character reference & keyframes · offline illustration</summary>
            <p>
              These frames are simple illustrations generated on this computer. No provider uploads or fees.
              Approve a reference before using it in a shot.
            </p>
            <div className="control-grid">
              <label>
                Import character
                <input
                  type="file"
                  accept="image/*"
                  onChange={(e) => {
                    const file = e.target.files?.[0]
                    if (file) upload(file, -1)
                  }}
                />
              </label>
              <Button variant="outline" onClick={() => upload(illustratedFrame(objective, -1), -1)}>
                Draw silhouette
              </Button>
            </div>
            {reference && (
              <>
                <img className="character" src={assetUrl(project, reference)} alt="Character reference" />
                <label>
                  <input type="checkbox" checked={approved} onChange={(e) => approve(e.target.checked)} />{" "}
                  Approve character
                </label>
              </>
            )}
          </details>
        </fieldset>
        {!!shots.length && (
          <>
            <div className="shorts-actions">
              <h2>Storyboard</h2>
              <small>
                {source} · {shots.length} scenes · {+shots.reduce((n, s) => n + s.seconds, 0).toFixed(2)} s
              </small>
            </div>
            {shots.map((s, i) => {
              const asset = assets.find((a) => a.id === s.media)
              return (
                <fieldset className="story-shot" key={i} disabled={!!busy}>
                  <div className="shorts-actions">
                    <h3>Scene {i + 1}</h3>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        target(i)
                        revise("")
                        window.scrollTo({ top: 0, behavior: "smooth" })
                      }}
                    >
                      Revise scene
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => render(false, i)}>
                      Animate shot
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={shots.length === 1}
                      onClick={() => {
                        target(undefined)
                        invalidate()
                        set(shots.filter((_, j) => j !== i))
                      }}
                    >
                      Remove
                    </Button>
                  </div>
                  <div className="control-grid">
                    <label>
                      On-screen text
                      <input
                        value={s.text}
                        maxLength={120}
                        onChange={(e) => patch(i, { text: e.target.value })}
                      />
                    </label>
                    <label>
                      Duration (s)
                      <input
                        type="number"
                        min={1}
                        max={30}
                        step=".1"
                        value={s.seconds}
                        onChange={(e) => patch(i, { seconds: +e.target.value })}
                      />
                    </label>
                  </div>
                  <label>
                    Visual direction
                    <input value={s.visual} onChange={(e) => patch(i, { visual: e.target.value })} />
                  </label>
                  {/3d|orbit|simulation|mesh/i.test(s.visual) && (
                    <p>
                      For simulated movement or detailed geometry, render this shot in Blender. Three.js suits
                      interactive camera work. Import the rendered clip below.
                    </p>
                  )}
                  <div className="control-grid">
                    <label>
                      Composition
                      <select value={s.template} onChange={(e) => patch(i, { template: e.target.value })}>
                        {templates.map((t) => (
                          <option key={t} value={t}>
                            {t.replaceAll("-", " ")}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Movement
                      <select
                        value={s.movement}
                        onChange={(e) => patch(i, { movement: e.target.value as Shot["movement"] })}
                      >
                        <option>still</option>
                        <option>gentle</option>
                        <option>dynamic</option>
                      </select>
                    </label>
                    <label>
                      Tool
                      <select
                        aria-label="Tool"
                        value={s.tool}
                        onChange={(e) => patch(i, { tool: e.target.value as Shot["tool"] })}
                      >
                        <option disabled={!!s.media}>FFmpeg</option>
                        <option disabled={!motion}>Remotion</option>
                      </select>
                    </label>
                    <label>
                      Audio direction
                      <input value={s.audio} onChange={(e) => patch(i, { audio: e.target.value })} />
                    </label>
                    <label>
                      Soundtrack
                      <select value={s.sound ?? ""} onChange={(e) => patch(i, { sound: e.target.value })}>
                        <option value="">Silent · notes only</option>
                        {audio.map((a) => (
                          <option key={a.id} value={a.id}>
                            {a.filename}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Shot media
                      <select
                        value={s.media ?? ""}
                        onChange={(e) =>
                          patch(i, {
                            media: e.target.value,
                            approved: false,
                            tool: e.target.value ? "Remotion" : s.tool,
                          })
                        }
                      >
                        <option value="">Title only</option>
                        {visuals.map((a) => (
                          <option key={a.id} value={a.id}>
                            {a.filename}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Replace shot or keyframe
                      <input
                        type="file"
                        accept="image/*,video/*"
                        onChange={(e) => {
                          const f = e.target.files?.[0]
                          if (f) upload(f, i)
                          e.target.value = ""
                        }}
                      />
                    </label>
                    <Button
                      variant="outline"
                      disabled={!motion || (!!reference && !approved)}
                      onClick={() =>
                        upload(
                          illustratedFrame(s.visual, i, reference ? assetUrl(project, reference) : undefined),
                          i,
                        )
                      }
                    >
                      Illustrate landscape
                    </Button>
                  </div>
                  {asset && (
                    <div className="shorts-actions">
                      {asset.kind === "video" ? (
                        <video controls src={assetUrl(project, asset.id)} />
                      ) : (
                        <img alt={"Keyframe " + (i + 1)} src={assetUrl(project, asset.id)} />
                      )}
                      <label>
                        <input
                          type="checkbox"
                          checked={!!s.approved}
                          onChange={(e) => patch(i, { approved: e.target.checked })}
                        />
                        Approve shot {i + 1}
                      </label>
                    </div>
                  )}
                </fieldset>
              )
            })}
            <div className="shorts-actions">
              <Button
                disabled={!!busy || shots.length >= 12}
                variant="outline"
                onClick={() => {
                  invalidate()
                  set([
                    ...shots,
                    { ...shots[shots.length - 1], text: "New scene", media: undefined, approved: false },
                  ])
                }}
              >
                Add scene
              </Button>
              <Button disabled={!!busy} onClick={() => render(false)}>
                Assemble & preview
              </Button>
              {built && (
                <Button variant="outline" asChild>
                  <a href={"#editor/" + project + "/manual"} target="_blank" rel="noopener">
                    Open editable timeline
                  </a>
                </Button>
              )}
              <Button disabled={dirty || !!busy} onClick={() => render(true)}>
                Export MP4
              </Button>
            </div>
          </>
        )}
        {error && <p role="alert">{error}</p>}
        {busy && (
          <p role="status">
            {busy}{" "}
            <Button
              variant="outline"
              disabled={busy === "Planning scenes…"}
              onClick={() => active.current?.abort()}
            >
              Cancel
            </Button>
          </p>
        )}
        {video && (
          <div ref={result} className="story-output">
            <h2>{video.label}</h2>
            <video controls src={video.url} />
            {video.final && (
              <a download="Reelio.mp4" href={video.url}>
                Download MP4
              </a>
            )}
          </div>
        )}
      </div>
    </section>
  )
}
