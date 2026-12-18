import { useEffect, useRef, useState } from "react"
import { Button } from "@/components/ui/button"
import { clippingSend, type Short } from "@/lib/clipping"
import {
  exportVideoUrl,
  exportStatus,
  cancelExport,
  loadTimeline,
  type ExportStatus,
  type Timeline,
} from "@/lib/projects"
import { directorRequest, type Session } from "@/lib/director"
import { describe, follow, queueLocal } from "@/lib/shorts"
import { direct, localDirection, tokens, type Change, type Direction } from "@/lib/draft"
import DirectorChoice from "@/DirectorChoice"
import CaptionControls from "@/CaptionControls"

export type DraftScope = {
  project: string
  short: Short
  apply: (body: object) => Promise<boolean>
  close: () => void
  manual: boolean
}
export default function DraftDirector({ project, short, apply, close, manual }: DraftScope) {
  const id = short.project_id
  const [timeline, setTimeline] = useState<Timeline>()
  const [error, fail] = useState("")
  const [instruction, write] = useState("")
  const [busy, status] = useState("")
  const [proposal, show] = useState<{ change: Change; job: string }>()
  const [ready, loaded] = useState(false)
  const active = useRef<AbortController | null>(null)
  const session = useRef<Session | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    loadTimeline(id, controller.signal)
      .then((state) => {
        if (state.revision !== short.revision)
          throw new Error("This draft changed. Reopen the latest timeline.")
        setTimeline(state.timeline)
      })
      .catch((e) => {
        if (!controller.signal.aborted) fail(describe(e))
      })
    return () => {
      controller.abort()
      active.current?.abort()
    }
  }, [id, short.revision])
  const clip = timeline?.tracks[0]?.clips[0]
  if (!timeline || !clip)
    return (
      <div>
        <p>{error || "Opening draft timeline…"}</p>
        <Button onClick={close}>Back to review</Button>
      </div>
    )
  const start = clip.source_start_us,
    duration = (clip.source_end_us - start) / 1e6
  const peak = Math.max(
    0.1,
    Math.min(duration - 0.2, ((short.moment_us ?? start + duration * 5e5) - start) / 1e6),
  )
  const cues =
    timeline.text?.filter(
      (c) => c.asset_id === clip.asset_id && c.start_us < clip.source_end_us && c.end_us > start,
    ) ?? []
  const payload = JSON.stringify(
    {
      instruction,
      template: short.template,
      duration,
      peak,
      captions: cues.map((c) => ({ at: (c.start_us - start) / 1e6, text: c.text })),
    },
    null,
    2,
  )
  async function propose(change?: Change, provider?: string) {
    if (active.current) return
    const controller = new AbortController()
    const { signal } = controller
    active.current = controller
    fail("")
    show(undefined)
    loaded(false)
    try {
      status("Preparing proposal…")
      if (!change) {
        if (!instruction.trim()) throw new Error("Describe the changes you want first.")
        const direction = provider
          ? await directorRequest<Direction>(
              "/director/suggest",
              "POST",
              { task: "short", provider, context: payload },
              true,
            )
          : localDirection(instruction, peak, cues)
        change = direct(cues, direction)
        signal.throwIfAborted()
        const brief = {
          objective: instruction,
          sources: [clip!.asset_id],
          duration_us: Math.round(duration * 1e6),
          format: { aspect: "9:16" },
          captions: cues[0]?.style,
          tone: short.template,
        }
        const root = "/projects/" + id + "/director/sessions"
        session.current = session.current
          ? await directorRequest<Session>(root + "/" + session.current.id + "/brief", "PUT", {
              brief,
              revision: session.current.revision,
            })
          : await directorRequest<Session>(root, "POST", brief)
      }
      const job = await queueLocal(
        () =>
          clippingSend<ExportStatus>(project, "/shorts/" + id + "/proposal", {
            revision: short.revision,
            treatment: change,
          }),
        signal,
        status,
      )
      await follow(
        job,
        signal,
        (j) => status("Rendering proposal · " + (j.progress ?? 0) + "%"),
        () => exportStatus(id, job.id, AbortSignal.timeout(15000)),
        () => cancelExport(id, job.id),
      )
      show({ job: job.id, change })
    } catch (e) {
      if (!signal.aborted) fail(describe(e))
    } finally {
      status("")
      active.current = null
    }
  }
  const punch = proposal?.change.punch
  return (
    <section className="draft-director studio" aria-label="AI Director">
      <div className="shorts-actions">
        <h2>{manual ? "Captions & motion" : "AI Director"}</h2>
        <Button variant="outline" onClick={close}>
          Back to review
        </Button>
      </div>
      <p>
        {short.template} · {duration.toFixed(2)} s · Revision {short.revision} · This draft only
      </p>
      <details>
        <summary>Source & framing</summary>
        <pre>
          {JSON.stringify(
            {
              project,
              draft: id,
              revision: short.revision,
              source: clip.asset_id,
              start_us: start,
              end_us: clip.source_end_us,
              layouts: short.layouts,
              camera: timeline.camera,
            },
            null,
            2,
          )}
        </pre>
      </details>
      {!manual && (
        <>
          <label>
            Editing instructions
            <textarea
              rows={3}
              disabled={!!busy}
              value={instruction}
              maxLength={2000}
              onChange={(e) => {
                write(e.target.value)
                show(undefined)
              }}
              placeholder="Make captions bold cyan, highlight SURRENDER in green, and punch in on the reaction."
            />
          </label>
          <DirectorChoice
            payload={payload}
            busy={!!busy}
            local={() => propose()}
            send={(provider) => propose(undefined, provider)}
            label="Propose edit"
          />
          <small>
            Local rules support caption colors, bold, word highlights, animations and timed punch-ins. Try
            “suggest emphasis” for a word choice.
          </small>
        </>
      )}
      {busy && (
        <p role="status">
          {busy}{" "}
          <Button variant="outline" onClick={() => active.current?.abort()}>
            Cancel
          </Button>
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {proposal && (
        <div className="proposal">
          <video
            aria-label="Proposal preview"
            controls
            playsInline
            onCanPlay={() => loaded(true)}
            onError={() => {
              loaded(false)
              fail("Proposal playback failed. Retry before applying.")
            }}
            src={exportVideoUrl(id, proposal.job)}
          />
          <div>
            <h3>Proposed changes</h3>
            <p>
              {Object.keys(proposal.change.styles).length} styled cues{" "}
              {proposal.change.addition && " · New timed caption"}
            </p>
            {punch && (
              <p>
                Punch in at {punch.offset_us / 1e6} s · {punch.zoom}×
              </p>
            )}
            {cues.map((c) => {
              const s = proposal.change.styles[c.id]
              return (
                s && (
                  <p key={c.id}>
                    {c.text} · {s.colour} · {s.font_weight}{" "}
                    {s.accents?.map((a) => (
                      <b key={a.index}>
                        {" "}
                        · {tokens(c)[a.index]} {a.colour ?? s.accent} {a.animation}
                      </b>
                    ))}
                  </p>
                )
              )
            })}
            <Button
              disabled={!ready || !!busy}
              onClick={async () => {
                status("Applying…")
                try {
                  if (await apply({ preview_id: proposal.job, treatment: proposal.change })) close()
                } finally {
                  status("")
                }
              }}
            >
              Apply edit
            </Button>
            <Button variant="ghost" onClick={() => show(undefined)}>
              Discard
            </Button>
          </div>
        </div>
      )}
      <details open={manual}>
        <summary>Caption & camera timeline · {cues.length} cues</summary>
        <CaptionControls
          key={proposal?.job ?? "new"}
          cues={cues}
          clip={clip}
          peak={peak}
          draft={proposal?.change}
          busy={!!busy}
          preview={propose}
        />
      </details>
    </section>
  )
}
