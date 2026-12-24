import { useEffect, useRef, useState, type ReactNode } from "react"
import { CanvasBar } from "@/CanvasBar"
import ProgramPreview from "@/ProgramPreview"
import { Button } from "@/components/ui/button"
import { shortCanvas, type Canvas, type Size } from "@/lib/canvas"
import type { Short } from "@/lib/clipping"
import { loadProject, loadTimeline, type Project } from "@/lib/projects"

export default function ShortCanvas({
  short,
  children,
  original,
  disabled,
  save,
  all,
  duration,
  pending,
}: {
  short: Short
  children: ReactNode
  original: Size
  disabled: boolean
  save: (c: Canvas, all: boolean) => Promise<void>
  all: boolean
  pending: (active: boolean) => void
  duration: number
}) {
  const [live, show] = useState(false)
  const [project, load] = useState<Project>()
  const [draft, edit] = useState<Canvas>()
  const [error, fail] = useState("")
  const [time, seek] = useState(0)
  const [playing, play] = useState(false)
  const timer = useRef<number>(0)
  const container = useRef<HTMLDivElement>(null)
  const canvas = draft ?? shortCanvas(short)
  const saveRef = useRef(save)
  useEffect(() => {
    saveRef.current = save
  }, [save])
  const id = short.project_id
  const localSave = useRef<number | undefined>(undefined)
  const loaded = useRef(false)
  const smart = short.canvas?.framing.mode === "smart"
  useEffect(() => {
    if (!live) {
      loaded.current = false
      return
    }
    const c = new AbortController()
    if (loaded.current && localSave.current === short.revision) {
      if (smart)
        loadTimeline(id, c.signal)
          .then(({ timeline }) => {
            if (!c.signal.aborted) load((p) => p && { ...p, timeline })
          })
          .catch((e) => {
            if (!c.signal.aborted) fail(e.message)
          })
      return () => c.abort()
    }
    loadProject(id, c.signal)
      .then((p) => {
        if (!c.signal.aborted) {
          loaded.current = true
          load(p)
        }
      })
      .catch((e) => {
        if (!c.signal.aborted) fail(e.message)
      })
    return () => c.abort()
  }, [live, id, smart, short.revision])
  useEffect(
    () => () => {
      clearTimeout(timer.current)
      pending(false)
    },
    [pending],
  )
  function startLive() {
    const node = container.current?.querySelector<HTMLVideoElement>('video[aria-label="vertical preview"]')
    if (node) {
      seek(Math.round(node.currentTime * 1e6))
      play(!node.paused)
    }
    show(true)
  }
  function change(c: Canvas) {
    if (!live) startLive()
    edit(c)
    pending(true)
    clearTimeout(timer.current)
    timer.current = window.setTimeout(async () => {
      try {
        pending(false)
        localSave.current = short.revision + 1
        await saveRef.current(c, false)
      } finally {
        edit(undefined)
      }
    }, 300)
  }
  const toolbar = (
    <CanvasBar
      value={canvas}
      original={original}
      disabled={disabled}
      change={(v) => {
        if (v.canvas) change(v.canvas)
      }}
    />
  )
  return (
    <div ref={container}>
      <div className="shorts-actions">
        <Button
          size="sm"
          variant="outline"
          disabled={!!draft || disabled}
          onClick={() => {
            if (live) {
              play(false)
              show(false)
            } else startLive()
          }}
        >
          {live ? "Rendered comparison" : "Live framing"}
        </Button>
        {all && (
          <Button
            size="sm"
            disabled={disabled || !!draft}
            variant="outline"
            onClick={() => {
              localSave.current = short.revision + 1
              void save(canvas, true)
            }}
          >
            Apply ratio to all
          </Button>
        )}
        {draft && <small>Saving framing…</small>}
      </div>
      {error && <p role="alert">{error}</p>}
      {live && project ? (
        <div className="short-live">
          <ProgramPreview
            project={project}
            timeline={{ ...project.timeline, canvas }}
            clips={project.timeline.tracks[0]?.clips ?? []}
            time={time}
            span={Math.round(duration * 1e6)}
            playing={playing}
            setPlaying={play}
            setTime={seek}
            revision={short.revision}
            mode="eco"
            canvasDisabled={disabled}
            changeCanvas={(e) => {
              if (e.canvas) change(e.canvas)
            }}
            projectOnly
          />
        </div>
      ) : (
        <>
          {toolbar}
          {live ? <p>Opening timeline…</p> : children}
        </>
      )}
    </div>
  )
}
