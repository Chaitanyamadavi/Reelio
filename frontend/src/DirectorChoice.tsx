import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"

type Client = "codex" | "claude"
export default function DirectorChoice({
  payload,
  busy,
  local,
  send,
  label,
}: {
  payload: string
  busy: boolean
  local: () => void
  send: (provider: Client) => void
  label: string
}) {
  const [client, choose] = useState<Client | "local">("local")
  const [status, check] = useState<Record<string, string>>({})
  useEffect(() => {
    if (client === "local") return
    const controller = new AbortController()
    fetch("/api/editor/agents", { signal: controller.signal })
      .then((r) => r.json())
      .then(check)
      .catch(() => {})
    return () => controller.abort()
  }, [client])
  return (
    <div className="director-choice">
      <label>
        Director
        <select
          aria-label="Director"
          disabled={busy}
          value={client}
          onChange={(e) => choose(e.target.value as typeof client)}
        >
          <option value="local">Local rules · offline</option>
          <option value="codex">Codex</option>
          <option value="claude">Claude Code</option>
        </select>
      </label>
      {client === "local" ? (
        <Button disabled={busy} onClick={local}>
          {label}
        </Button>
      ) : (
        <>
          <p>
            {status[client] ?? "Checking client…"} · Uses your signed-in plan. Quota and overage charges
            depend on your account. Exact cost unavailable.
          </p>
          <p>
            Only the text below and a response schema go to {client}. No files, frames or audio. Review before
            sending.
          </p>
          <pre>{payload}</pre>
          <Button
            disabled={busy || status[client] !== "ready" || payload.length > 16000}
            onClick={() => send(client)}
          >
            Approve and send once
          </Button>
          {payload.length > 16000 && <p>Shorten your input to 16,000 characters.</p>}
        </>
      )}
    </div>
  )
}
