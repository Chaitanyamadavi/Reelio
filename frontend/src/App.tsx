import { useEffect, useState } from "react"
import Projects from "@/Projects"
import Landing from "@/Landing"
import { Button } from "@/components/ui/button"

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

export default function App() {
  const [editor, setEditor] = useState(() => window.location.hash === "#editor")

  useEffect(() => {
    const navigate = () => setEditor(window.location.hash === "#editor")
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
      {editor && status === "online" && <a className="text-xs underline underline-offset-4" href="/api/diagnostics?download=true">
        Download diagnostics
      </a>}
      {status === "offline" && <Button type="button" size="sm" variant="outline" onClick={() => {
        setStatus("checking")
        setAttempt((previous) => previous + 1)
      }}>Check again</Button>}
    </div>
  )

  if (editor) return <Projects connection={connection} home={() => {
    window.location.hash = ""
    setEditor(false)
  }} />

  return <>
    <Landing openEditor={() => {
      window.location.hash = "editor"
      setEditor(true)
    }} />
    <div className="landing-connection">{connection}</div>
  </>
}
