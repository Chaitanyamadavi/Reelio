import { useEffect, useRef, useState } from "react"
import ReferenceBuilder from "./ReferenceBuilder"
import { useLibrary, previewUrl } from "./lib/templateLibrary"
import { ArrowUpRight } from "lucide-react"
import {
  categories,
  groups,
  templateKey,
  type SavedTemplate,
  type Starter,
  type Template,
} from "@/lib/shortTemplates"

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

export function TemplateVideo({ id, saved }: { id: string; saved?: Pick<SavedTemplate, "id" | "version"> }) {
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
  }, [id, saved?.id, saved?.version])
  return (
    <video
      ref={video}
      src={saved ? previewUrl(saved) : examples[id]}
      muted
      loop
      playsInline
      preload="metadata"
      aria-hidden="true"
    />
  )
}

export default function ReadyTemplates({ start }: { start: (item: Starter) => void }) {
  const { templates, entries, error } = useLibrary()
  const [builder, open] = useState(() => window.location.hash === "#template-builder")
  const builderStart = useRef<HTMLDivElement>(null)
  const gallery = useRef<HTMLElement>(null)
  useEffect(() => {
    // During a direct visit the browser may try to scroll before React mounts.
    function navigate() {
      if (window.location.hash === "#template-builder") {
        open(true)
      } else if (window.location.hash === "#templates") {
        gallery.current?.scrollIntoView?.()
      }
    }
    navigate()
    window.addEventListener("hashchange", navigate)
    return () => window.removeEventListener("hashchange", navigate)
  }, [])
  useEffect(() => {
    if (builder) builderStart.current?.scrollIntoView?.()
  }, [builder])

  function closeBuilder() {
    open(false)
    if (window.location.hash === "#template-builder") {
      window.history.replaceState(null, "", "#templates")
    }
  }
  const input = useRef<HTMLInputElement>(null)
  const chosen = useRef<Template>(categories.Backgrounds[0])
  const [group, setGroup] = useState("Backgrounds")
  return (
    <section ref={gallery} id="templates" className="marketing-section">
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
      <div id="template-builder" ref={builderStart} className="shorts-actions mb-5">
        <button
          className="template-group"
          aria-expanded={builder}
          onClick={() => (builder ? closeBuilder() : open(true))}
        >
          {builder ? "Close builder" : "Build a template"}
        </button>
      </div>
      {builder && (
        <ReferenceBuilder
          entries={entries}
          start={(item) => {
            closeBuilder()
            start(item)
          }}
          saved={() => setGroup("My templates")}
          libraryError={error}
        />
      )}
      <div className="shorts-actions mb-5">
        {!!templates.length && (
          <button
            className="template-group"
            aria-pressed={group === "My templates"}
            onClick={() => setGroup("My templates")}
          >
            My templates
          </button>
        )}
        {groups.map((g) => (
          <button key={g} className="template-group" aria-pressed={g === group} onClick={() => setGroup(g)}>
            {g}
          </button>
        ))}
      </div>
      <div className="ready-templates">
        {(group === "My templates" ? templates : categories[group]).map((item) => (
          <button
            key={templateKey(item)}
            aria-label={`Use ${item.name} template`}
            onClick={() => {
              chosen.current = item
              input.current?.click()
            }}
          >
            <TemplateVideo id={item.id} saved={item.saved} />
            <span>
              {item.name} <ArrowUpRight size={17} />
            </span>
          </button>
        ))}
      </div>
    </section>
  )
}
