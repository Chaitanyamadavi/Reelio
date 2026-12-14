import { useRef, useState } from "react"
import { Button } from "@/components/ui/button"
import type { StyleEntry } from "@/lib/clipping"
import { example } from "./landing-examples"

const pacing: Record<string, string> = {
  edges: "Trim ends", pauses: "Trim pauses", shots: "Shot changes", off: "Continuous", fillers: "Trim fillers",
}

type Props = {
  styles: StyleEntry[]
  selected: string
  onSelect: (id: string) => void
}

export default function TemplateGallery({ styles, selected, onSelect }: Props) {
  const [query, setQuery] = useState("")
  const [limit, setLimit] = useState("")
  const player = useRef<HTMLVideoElement | null>(null)
  // Project-saved styles have UUIDs and remain available in the style selector.
  const templates = styles.filter(({ id }) => !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(id)).map(({ id, style }) => {
    const video = example(id)
    const captions = style.captions ? style.captions.replaceAll("_", " ") + " captions" : "No captions"
    const description = [pacing[style.cut], captions].join(" · ")
    return { id, video, description, name: style.name, seconds: style.target_duration_us / 1_000_000 }
  })
  if (!templates.length) return null

  const words = query.toLowerCase().trim().split(/\s+/)
  const visible = templates.filter(({ name, description, seconds }) => {
    const text = (name + " " + description).toLowerCase()
    return (!limit || seconds <= Number(limit)) && words.every(word => text.includes(word))
  })

  function stopPreview() {
    player.current?.pause()
    player.current = null
  }

  return <details className="clipping-card" onToggle={event => {
    if (!event.currentTarget.open) stopPreview()
  }}>
    <summary>Short-form templates</summary>
    <div className="clipping-row">
      <label className="grid gap-1 text-xs">Find a template
        <input className="rounded-md border px-2 py-1.5 text-sm" type="search"
          placeholder="Podcast, karaoke, shot changes…" value={query}
          onChange={event => { stopPreview(); setQuery(event.target.value) }} />
      </label>
      <label className="grid gap-1 text-xs">Suggested duration
        <select className="rounded-md border bg-background px-2 py-1.5 text-sm" value={limit}
          onChange={event => { stopPreview(); setLimit(event.target.value) }}>
          <option value="">Any duration</option>
          {[15, 30, 45].map(value => <option key={value} value={value}>Up to {value} s</option>)}
        </select>
      </label>
    </div>
    <div className="clipping-card-heading">
      <p aria-live="polite">{visible.length ? `${visible.length} of ${templates.length} templates` : "No matching templates"}</p>
      {(query || limit) && <Button type="button" size="sm" variant="ghost"
        onClick={() => { stopPreview(); setQuery(""); setLimit("") }}>Clear filters</Button>}
    </div>
    <div className="short-form-examples">
      {visible.map(({ id, name, seconds, description, video }) => <article key={id} className={selected === id ? "is-selected" : undefined}>
        <h3>{name}</h3>
        {video && <figure>
          <figcaption>{video.kind === "reference" ? "Reference video" : "Rendered in Reelio"} · {video.credit}</figcaption>
          <video src={video.src} poster={video.poster} controls playsInline preload="none"
          aria-label={name + (video.kind === "reference" ? " reference video" : " Reelio render")} onPlay={event => {
            if (player.current !== event.currentTarget) stopPreview()
            player.current = event.currentTarget
          }} />
        </figure>}
        <p>{seconds} s target · {description}</p>
        <Button type="button" size="sm" variant={selected === id ? "default" : "outline"} aria-pressed={selected === id}
          onClick={() => { stopPreview(); onSelect(id) }} aria-label={"Use " + name}>
          {selected === id ? "Selected" : "Use template"}
        </Button>
      </article>)}
    </div>
  </details>
}
