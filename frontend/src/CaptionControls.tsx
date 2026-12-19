import { useState } from "react"
import { Button } from "@/components/ui/button"
import { defaultStyle, type Accent, type Animation, type TextStyle } from "@/lib/typography"
import type { Clip } from "@/lib/projects"
import { animations, colors, tokens, type Change, type Cue } from "@/lib/draft"

function Color({ label, value, change }: { label: string; value: string; change: (value: string) => void }) {
  return (
    <label>
      {label}
      <input aria-label={label} type="color" value={value} onChange={(e) => change(e.target.value)} />
      <span className="swatches">
        {Object.entries(colors).map(([name, hex]) => (
          <button
            key={name}
            aria-label={label + " " + name}
            type="button"
            style={{ background: hex }}
            onClick={() => change(hex)}
          />
        ))}
      </span>
    </label>
  )
}
export default function CaptionControls({
  cues,
  clip,
  peak,
  draft,
  busy,
  preview,
}: {
  cues: Cue[]
  clip: Clip
  peak: number
  draft?: Change
  busy: boolean
  preview: (c: Change) => void
}) {
  const [scope, select] = useState<string[]>([])
  const [word, choose] = useState(-1)
  const [styles, set] = useState<Change["styles"]>(draft?.styles ?? {})
  const [add, include] = useState(!cues.length || !!draft?.addition)
  const [extra, update] = useState<Cue>(
    () =>
      draft?.addition ?? {
        id: crypto.randomUUID(),
        asset_id: clip.asset_id,
        start_us: clip.source_start_us,
        end_us: clip.source_start_us + 2e6,
        text: "",
        style: { ...defaultStyle, font_weight: "bold", y: 72 },
      },
  )
  const [motion, enable] = useState(!!draft?.punch)
  const [punch, move] = useState(
    draft?.punch ?? { offset_us: Math.round(peak * 1e6), attack_ms: 120, zoom: 1.32 },
  )
  const cue = cues.find((c) => scope.includes(c.id)) ?? cues[0] ?? extra
  const style = styles[cue.id] ?? cue.style
  const accent: Accent = style.accents?.find((a) => a.index === word) ?? {
    index: word,
    animation: "pop",
    glow: 0,
    scale: 125,
    duration_ms: 180,
  }
  function patch(value: Partial<TextStyle>) {
    if (!cues.length) {
      update({ ...extra, style: { ...extra.style, ...value } })
      return
    }
    const copy = { ...styles }
    for (const c of cues)
      if (!scope.length || scope.includes(c.id)) copy[c.id] = { ...(copy[c.id] ?? c.style), ...value }
    set(copy)
  }
  function customize(value?: Partial<Accent>) {
    const others = style.accents?.filter((a) => a.index !== word) ?? []
    patch({ accents: value ? [...others, { ...accent, ...value }] : others })
  }
  const effect = word < 0 ? style : accent
  return (
    <fieldset disabled={busy}>
      <div className="cue-strip">
        {cues.map((c) => (
          <label key={c.id}>
            <input
              type="checkbox"
              checked={scope.includes(c.id)}
              onChange={(e) => {
                select(e.target.checked ? [...scope, c.id] : scope.filter((id) => id !== c.id))
                choose(-1)
              }}
            />
            {((c.start_us - clip.source_start_us) / 1e6).toFixed(2)} s · {c.text}
            {(styles[c.id] ?? c.style).accents?.map((a) => (
              <small key={a.index}>
                {" "}
                ✦ {tokens(c)[a.index]} · {a.animation}
              </small>
            ))}
          </label>
        ))}
      </div>
      <p>
        {scope.length ? scope.length + " selected" : "Whole short"} ·{" "}
        {cue.words?.length ? "Word timings" : "Phrase timing"}
      </p>
      {scope.length === 1 && (
        <label>
          Style target
          <select value={word} onChange={(e) => choose(+e.target.value)}>
            <option value="-1">Phrase</option>
            {tokens(cue).map((text, i) => (
              <option key={i} value={i}>
                {text}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="control-grid">
        {word < 0 ? (
          <>
            <label>
              Font
              <select value={style.font_family} onChange={(e) => patch({ font_family: e.target.value })}>
                {[
                  ...new Set([
                    style.font_family,
                    "DejaVu Sans",
                    "DejaVu Serif",
                    "Liberation Sans",
                    "DejaVu Sans Mono",
                  ]),
                ].map((f) => (
                  <option key={f}>{f}</option>
                ))}
              </select>
            </label>
            <label>
              Weight
              <select
                value={style.font_weight}
                onChange={(e) => patch({ font_weight: e.target.value as TextStyle["font_weight"] })}
              >
                <option value="normal">Regular</option>
                <option value="bold">Bold</option>
              </select>
            </label>
            {(["font_size", "outline", "shadow"] as const).map((k) => (
              <label key={k}>
                {k === "font_size" ? "Size" : k}
                <input
                  type="number"
                  min={k === "font_size" ? 8 : 0}
                  max={k === "font_size" ? 180 : 12}
                  value={style[k]}
                  onChange={(e) => patch({ [k]: +e.target.value })}
                />
              </label>
            ))}
            <Color label="Text color" value={style.colour} change={(colour) => patch({ colour })} />
            <Color label="Emphasis color" value={style.accent} change={(accent) => patch({ accent })} />
          </>
        ) : (
          <>
            <Color
              label="Word color"
              value={accent.colour ?? style.accent}
              change={(colour) => customize({ colour })}
            />
            <label>
              Word size %
              <input
                type="number"
                value={accent.scale}
                min="60"
                max="180"
                onChange={(e) => customize({ scale: +e.target.value })}
              />
            </label>
            <Button variant="outline" onClick={() => customize()}>
              Reset word
            </Button>
          </>
        )}
        <label>
          Glow
          <input
            type="number"
            min="0"
            max="12"
            value={effect.glow ?? 0}
            onChange={(e) => (word < 0 ? patch : customize)({ glow: +e.target.value })}
          />
        </label>
        <label>
          Animation
          <select
            value={effect.animation ?? "none"}
            onChange={(e) => (word < 0 ? patch : customize)({ animation: e.target.value as Animation })}
          >
            {animations.map((a) => (
              <option key={a} value={a}>
                {a[0].toUpperCase() + a.slice(1)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Timing (ms)
          <input
            type="number"
            min="40"
            max="2000"
            value={effect.duration_ms ?? 200}
            onChange={(e) => (word < 0 ? patch : customize)({ duration_ms: +e.target.value })}
          />
        </label>
      </div>
      <label>
        <input type="checkbox" checked={add} onChange={(e) => include(e.target.checked)} /> Add timed caption
      </label>
      {add && (
        <div className="control-grid">
          <label>
            Caption text
            <input value={extra.text} onChange={(e) => update({ ...extra, text: e.target.value })} />
          </label>
          {(["start_us", "end_us"] as const).map((k) => (
            <label key={k}>
              {k === "start_us" ? "In" : "Out"} (s)
              <input
                type="number"
                step=".01"
                value={(extra[k] - clip.source_start_us) / 1e6}
                onChange={(e) =>
                  update({ ...extra, [k]: clip.source_start_us + Math.round(+e.target.value * 1e6) })
                }
              />
            </label>
          ))}
        </div>
      )}
      <label>
        <input type="checkbox" checked={motion} onChange={(e) => enable(e.target.checked)} /> Punch in on
        reaction
      </label>
      {motion && (
        <div className="control-grid">
          {(["offset_us", "zoom", "attack_ms"] as const).map((key, i) => (
            <label key={key}>
              {["Peak (s)", "Zoom ×", "Attack (ms) · 0 for cut"][i]}
              <input
                type="number"
                step={i === 2 ? 1 : 0.01}
                value={punch[key] / (i === 0 ? 1e6 : 1)}
                onChange={(e) =>
                  move({ ...punch, [key]: i === 0 ? Math.round(+e.target.value * 1e6) : +e.target.value })
                }
              />
            </label>
          ))}
        </div>
      )}
      <Button
        onClick={() =>
          preview({
            styles,
            punch: motion ? punch : undefined,
            addition: add && extra.text.trim() ? extra : undefined,
          })
        }
      >
        Preview changes
      </Button>
    </fieldset>
  )
}
