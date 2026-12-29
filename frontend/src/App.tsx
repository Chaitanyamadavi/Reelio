import { lazy, Suspense, useEffect, useState } from "react"
import Landing from "@/Landing"
import { NewEdit } from "@/AgentEdit"
import type { Style } from "@/lib/skills"
import { Button } from "@/components/ui/button"

const BattleStudio = lazy(() => import("@/BattleStudio"))
const GenerationStudio = lazy(() => import("@/GenerationStudio"))
const Projects = lazy(() => import("@/Projects"))

const statusLabels = {
  checking: "Checking connection…",
  online: "Connected",
  offline: "Backend unavailable",
}

const statusColors = {
  checking: "bg-muted-foreground",
  online: "bg-[#34D399]",
  offline: "bg-destructive",
}

type HealthStatus = keyof typeof statusLabels

function battleRoute() {
  return window.location.hash.match(/^#battle(?:\/([0-9a-f-]{36}))?$/i)
}

function studioRoute() {
  return window.location.hash.match(/^#generate(?:\/(new|[0-9a-f-]{36})(?:\/([a-z0-9-]+))?)?$/i)
}

function editorRoute() {
  return window.location.hash.match(/^#editor(?:\/([0-9a-f-]{36})(\/manual)?)?$/i)
}

export default function App() {
  const [route, setRoute] = useState(editorRoute)
  const [battle, setBattle] = useState(battleRoute)
  const [studio, setStudio] = useState(studioRoute)
  const [style, setStyle] = useState<Style | null>(null)
  const editor = !!route

  useEffect(() => {
    const navigate = () => { setRoute(editorRoute()); setStudio(studioRoute()); setBattle(battleRoute()) }
    window.addEventListener("hashchange", navigate)
    return () => window.removeEventListener("hashchange", navigate)
  }, [])

  const [status, setStatus] = useState<HealthStatus>("checking")
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(5000)])
    async function checkHealth() {
      try {
        const response = await fetch("/api/health", { cache: "no-store", signal })
        const health: unknown = response.ok ? await response.json() : null
        const healthy = typeof health === "object" && health !== null && "status" in health && health.status === "ok"
        if (!controller.signal.aborted) setStatus(healthy ? "online" : "offline")
      } catch {
        if (!controller.signal.aborted) setStatus("offline")
      }
    }
    void checkHealth()
    return () => controller.abort()
  }, [attempt])

  const connection = (
    <div className="connection">
      <span role="status" className="flex items-center gap-2">
        <span aria-hidden="true" className={`size-2 rounded-full ${statusColors[status]}`} />
        {statusLabels[status]}
      </span>
      {editor && status === "online" && <details className="connection-details">
        <summary aria-label="Local connection details">Details</summary>
        <a href="/api/diagnostics?download=true">Download diagnostics</a>
      </details>}
      {status === "offline" && <Button type="button" size="sm" variant="outline" onClick={() => {
        setStatus("checking")
        setAttempt((previous) => previous + 1)
      }}>Check again</Button>}
    </div>
  )

  function openEditor(project?: string) {
    setStyle(null)
    window.location.hash = project ? `editor/${project}` : "editor"
    setRoute(editorRoute())
  }

  if (battle) return <Suspense fallback={<p role="status">Opening Battle Studio…</p>}>
    <BattleStudio key={battle[0]} id={battle[1]} />
  </Suspense>

  if (studio) return <Suspense fallback={<p role="status">Opening generation studio…</p>}>
    <GenerationStudio key={studio[0]} initialProject={studio[1]} target={studio[2]} />
  </Suspense>

  if (editor) return <Suspense fallback={<p className="editor-loading" role="status">Opening editor…</p>}>
    <Projects key={route?.[1]} connection={connection} initialProject={route?.[1]} automation={!route?.[2]} home={() => {
      window.location.hash = ""
      setRoute(null)
    }} />
  </Suspense>

  return <>
    <Landing openEditor={() => openEditor()} startEdit={setStyle} />
    {style && <NewEdit key={style} style={style} open={openEditor} close={() => setStyle(null)} />}
    <div className="landing-connection">{connection}</div>
  </>
}
