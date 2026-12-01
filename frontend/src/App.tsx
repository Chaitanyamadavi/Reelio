import { useEffect, useState } from "react"
import Projects from "@/Projects"
import { Button } from "@/components/ui/button"

const statusLabels = {
  checking: "Checking connection…",
  online: "Connected",
  offline: "Backend unavailable",
}

const statusColors = {
  checking: "bg-muted-foreground",
  online: "bg-primary",
  offline: "bg-destructive",
}

type HealthStatus = keyof typeof statusLabels

export default function App() {
  const [status, setStatus] = useState<HealthStatus>("checking")
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(5000)])

    async function checkHealth() {
      try {
        const response = await fetch("/api/health", { cache: "no-store", signal })
        const health: unknown = response.ok ? await response.json() : null
        const healthy =
          typeof health === "object" && health !== null && "status" in health && health.status === "ok"

        if (!controller.signal.aborted) {
          setStatus(healthy ? "online" : "offline")
        }
      } catch {
        if (!controller.signal.aborted) {
          setStatus("offline")
        }
      }
    }

    void checkHealth()
    return () => controller.abort()
  }, [attempt])

  return (
    <main className="mx-auto flex min-h-svh w-full max-w-4xl flex-col px-6 py-12">
      <h1 className="text-5xl font-semibold tracking-tight">Reelio</h1>
      <section
        aria-labelledby="backend-heading"
        className="mt-8 flex flex-wrap items-center justify-between gap-5 rounded-xl border bg-card p-5 text-card-foreground sm:p-6"
      >
        <div>
          <h2 id="backend-heading" className="text-sm font-medium">
            Local backend
          </h2>
          <p role="status" className="mt-2 flex items-center gap-2 text-sm text-muted-foreground">
            <span aria-hidden="true" className={`size-2 rounded-full ${statusColors[status]}`} />
            {statusLabels[status]}
          </p>
        </div>
        <Button
          type="button"
          variant="secondary"
          disabled={status === "checking"}
          onClick={() => {
            setStatus("checking")
            setAttempt((previous) => previous + 1)
          }}
        >
          Check again
        </Button>
      </section>
      <Projects />
    </main>
  )
}
