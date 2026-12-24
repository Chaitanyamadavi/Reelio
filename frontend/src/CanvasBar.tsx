import { useRef, useState, type PointerEvent } from "react"
import { Focus, Scan, Undo2 } from "lucide-react"
import {
  centered,
  dimensions,
  labels,
  modes,
  ratioChange,
  ratios,
  type Canvas,
  type Change,
  type Frame,
  type Ratio,
  type Size,
} from "@/lib/canvas"
import type { Clip } from "@/lib/projects"

export function AspectIcon({ size }: { size: Size }) {
  const k = 18 / Math.max(size.width, size.height)
  return <i aria-hidden style={{ width: size.width * k, height: size.height * k }} />
}

export function CanvasBar({
  value,
  original,
  change,
  clip,
  scope = false,
  onScope,
  guides,
  toggle,
  disabled,
}: {
  value: Canvas
  original: Size
  change: (change: Change) => void
  clip?: Clip
  scope?: boolean
  onScope?: (value: boolean) => void
  guides?: boolean
  toggle?: () => void
  disabled?: boolean
}) {
  const [open, show] = useState(false)
  const [custom, set] = useState<Size>()
  const frame = (scope && clip?.framing) || value.framing
  const size = dimensions(value, original)
  const invalid =
    custom &&
    (!Number.isInteger(custom.width / 2) ||
      !Number.isInteger(custom.height / 2) ||
      Math.min(custom.width, custom.height) < 16 ||
      Math.max(custom.width, custom.height) > 3840 ||
      custom.width * custom.height > 8294400)
  function update(framing: Frame) {
    change(scope && clip ? { clip_id: clip.id, framing } : { canvas: { ...value, framing } })
  }
  function choose(aspect: Ratio) {
    if (aspect === "custom") {
      set(size)
      show(true)
      return
    }
    set(undefined)
    show(false)
    change({ canvas: ratioChange(value, aspect) })
  }
  return (
    <fieldset
      disabled={disabled}
      className="canvas-bar"
      aria-label="Canvas settings"
      onKeyDown={(e) => {
        if (e.key === "Escape") show(false)
      }}
    >
      <div className="aspect-list" role="group" aria-label="Aspect ratio">
        {ratios.map((key) => (
          <button
            type="button"
            title={labels[key]}
            key={key}
            aria-pressed={value.aspect === key}
            onClick={() => choose(key)}
          >
            <AspectIcon size={key === "custom" ? size : dimensions(ratioChange(value, key), original)} />
            {key === "original" || key === "custom" ? labels[key] : key}
          </button>
        ))}
      </div>
      {scope && clip && <small>Clip</small>}
      {!scope && clip?.framing && (
        <button
          type="button"
          title="This clip overrides project framing"
          onClick={() => {
            onScope?.(true)
            show(true)
          }}
        >
          Clip override
        </button>
      )}
      <select
        aria-label="Video fitting mode"
        value={frame.mode}
        onChange={(e) => {
          const mode = e.target.value as Frame["mode"]
          update({ ...frame, mode })
          show(mode === "manual")
          set(undefined)
        }}
      >
        {Object.entries(modes).map(([key, name]) => (
          <option key={key} value={key}>
            {name}
          </option>
        ))}
      </select>
      <button
        type="button"
        aria-expanded={open}
        aria-label="Canvas controls"
        title="Resolution and framing"
        onClick={() => {
          show(!open)
          set(undefined)
        }}
      >
        <Focus size={15} />
        {size.width} × {size.height}
      </button>
      {toggle && (
        <button
          type="button"
          aria-label="Safe-area guides"
          title="Social safe areas"
          aria-pressed={guides}
          onClick={toggle}
        >
          <Scan size={15} />
        </button>
      )}
      {open && (
        <div className="canvas-controls">
          <div>
            <strong>Canvas controls</strong>
            <button
              type="button"
              onClick={() => {
                set(undefined)
                show(false)
              }}
            >
              Done
            </button>
          </div>
          {custom || value.aspect === "custom" ? (
            <>
              <div>
                {(["width", "height"] as const).map((field) => (
                  <label key={field}>
                    {field === "width" ? "Width" : "Height"}
                    <input
                      type="number"
                      step={2}
                      min={16}
                      max={3840}
                      value={(custom ?? size)[field] || ""}
                      onChange={(e) => set({ ...(custom ?? size), [field]: +e.target.value })}
                    />
                  </label>
                ))}
              </div>
              {invalid && <small>Use even sides from 16 to 3840 and at most 8,294,400 pixels.</small>}
              <button
                type="button"
                disabled={!custom || !!invalid}
                onClick={() => {
                  if (custom) {
                    change({ canvas: { aspect: "custom", ...custom, framing: value.framing } })
                    show(false)
                    set(undefined)
                  }
                }}
              >
                Apply custom size
              </button>
            </>
          ) : (
            <label>
              Resolution
              <select
                aria-label="Canvas resolution"
                value={value.edge ?? (value.aspect === "original" ? "" : 1080)}
                onChange={(e) =>
                  change({
                    canvas: {
                      ...value,
                      edge: e.target.value ? (Number(e.target.value) as 720 | 1080) : null,
                    },
                  })
                }
              >
                {value.aspect === "original" && <option value="">Native · up to 4K</option>}
                {([720, 1080] as const).map((edge) => {
                  const s = dimensions({ ...value, edge }, original)
                  return (
                    <option key={edge} value={edge}>
                      {s.width} × {s.height}
                    </option>
                  )
                })}
              </select>
            </label>
          )}
          {clip && onScope && (
            <label>
              <input type="checkbox" checked={scope} onChange={(e) => onScope(e.target.checked)} /> Frame
              current clip only
            </label>
          )}
          {(["scale", "x", "y"] as const).map((field) => (
            <label key={field}>
              {field === "scale" ? "Scale" : "Position " + field.toUpperCase()} ·{" "}
              {Math.round(frame[field] * 100)}%
              <input
                type="range"
                aria-label={"Canvas " + field}
                min={field === "scale" ? 10 : -100}
                max={field === "scale" ? 500 : 100}
                value={Math.round(frame[field] * 100)}
                onChange={(e) => update({ ...frame, mode: "manual", [field]: Number(e.target.value) / 100 })}
              />
            </label>
          ))}
          <div>
            <button type="button" onClick={() => update({ ...frame, mode: "manual", x: 0, y: 0 })}>
              Center
            </button>
            <button
              type="button"
              onClick={() => (scope && clip ? change({ reset: true, clip_id: clip.id }) : update(centered))}
            >
              <Undo2 size={13} /> Reset framing
            </button>
          </div>
          <small>
            Manual mode supports dragging and wheel zoom. Smart Crop follows faces or motion and falls back to
            center. Split templates keep both panes.
          </small>
        </div>
      )}
    </fieldset>
  )
}

export function DragSurface({ frame, change }: { frame: Frame; change: (f: Frame) => void }) {
  const start = useRef<{ x: number; y: number; frame: Frame } | null>(null)
  const clamp = (v: number) => Math.max(-1, Math.min(1, v))
  function move(e: PointerEvent<HTMLDivElement>) {
    const initial = start.current
    if (!initial) return
    const r = e.currentTarget.getBoundingClientRect()
    change({
      ...initial.frame,
      x: clamp(initial.frame.x + (e.clientX - initial.x) / r.width),
      y: clamp(initial.frame.y + (e.clientY - initial.y) / r.height),
    })
  }
  return (
    <div
      className="canvas-drag"
      aria-label="Drag video"
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId)
        start.current = { x: e.clientX, y: e.clientY, frame }
      }}
      onPointerMove={move}
      onLostPointerCapture={() => {
        start.current = null
      }}
      onWheel={(e) => {
        e.stopPropagation()
        change({ ...frame, scale: Math.max(0.1, Math.min(5, frame.scale * Math.exp(-e.deltaY * 0.001))) })
      }}
    />
  )
}
