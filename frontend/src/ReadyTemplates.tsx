import { useEffect, useRef, useState } from "react"
import { ArrowUpRight } from "lucide-react"
import { categories, groups, type Starter, type Template } from "@/lib/shortTemplates"

const media = import.meta.glob<string>(
  ["./assets/*.mp4", "./assets/backgrounds/*.mp4", "./assets/templates/*.mp4"],
  {
    eager: true,
    query: "?url",
    import: "default",
  },
)
const examples = Object.fromEntries(
  Object.entries(media).map(([file, url]) => [file.split("/").pop()!.slice(0, -4), url]),
)

export function TemplateVideo({ id }: { id: string }) {
  const video = useRef<HTMLVideoElement>(null)
  useEffect(() => {
    const clip = video.current
    if (!clip || typeof IntersectionObserver === "undefined") return
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) void clip.play().catch(() => {})
      else clip.pause()
    })
    observer.observe(clip)
    return () => observer.disconnect()
  }, [id])
  return <video ref={video} src={examples[id]} muted loop playsInline preload="metadata" aria-hidden="true" />
}

export default function ReadyTemplates({ start }: { start: (item: Starter) => void }) {
  const input = useRef<HTMLInputElement>(null)
  const chosen = useRef<Template>(categories.Backgrounds[0])
  const [group, setGroup] = useState("Backgrounds")
  return (
    <section id="templates" className="marketing-section">
      <div className="section-heading">
        <h2>Ready-to-Go Templates</h2>
        <p>Choose a video, then process the whole recording or find highlights. Preview and download here.</p>
      </div>
      <input
        hidden
        type="file"
        ref={input}
        accept="video/*,.mkv,.m4v"
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ""
          if (file) start({ template: chosen.current, file })
        }}
      />
      <div className="shorts-actions mb-5">
        {groups.map((g) => (
          <button key={g} className="template-group" aria-pressed={g === group} onClick={() => setGroup(g)}>
            {g}
          </button>
        ))}
      </div>
      <div className="ready-templates">
        {categories[group].map((item) => (
          <button
            key={item.id}
            aria-label={`Use ${item.name} template`}
            onClick={() => {
              chosen.current = item
              input.current?.click()
            }}
          >
            <TemplateVideo id={item.id} />
            <span>
              {item.name} <ArrowUpRight size={17} />
            </span>
          </button>
        ))}
      </div>
    </section>
  )
}
