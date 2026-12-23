import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { request, type Project } from "@/lib/projects"

const labels = {
  summary: "Summarize text", text: "Generate text", reasoning: "Structured reasoning", vision: "Understand image",
  video: "Understand video samples", embedding: "Embed text", transcription: "Transcribe speech",
  speech: "Synthesize speech", image_generation: "Generate image", video_generation: "Generate video",
}
type Capability = keyof typeof labels
const providers = {
  numpy: "Local extractive summary", whisper: "Local Whisper", flite: "FFmpeg Flite", ollama: "Local Ollama",
  comfyui: "Local ComfyUI", comfy_api:"ComfyUI HTTPS video API", codex: "Codex CLI", claude: "Claude Code", ollama_api: "Ollama HTTPS API",
}
type Provider = keyof typeof providers
type Profile = {
  id: string; provider: Provider; model: string; capabilities: Capability[]; enabled: boolean
  origin: string; port: number | null; cpu: number; ram_mib: number; gpu_mib: number
  usd_per_scene?: number | null
  input_per_million: number | null; output_per_million: number | null
}
type Settings = { profiles: Profile[]; fallback: boolean; cache: boolean }
type Config = {
  version: number; settings: Settings; support: Record<Provider, Capability[]>
  origins: string[]; credentials: string[]; encrypted_storage: boolean
}
type Usage = {
  timestamp: number; profile: string; status: string; capability: Capability; latency_ms: number
  input_tokens: number | null; output_tokens: number | null; cost_usd: number | null
}
type Plan = { digest: string; external: boolean; routes: Profile[]; disclosure: string }
const field = "w-full min-w-0 rounded-lg border bg-background p-2"
const panel = "grid gap-3 rounded-xl border bg-card p-3"
const errorMessage = (e: unknown) => e instanceof Error ? e.message : "Could not load models."
const remote = (p: Profile) => ["codex", "claude", "ollama_api","comfy_api"].includes(p.provider)

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch("/api/models" + path, { cache: "no-store", ...init })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(typeof body.detail === "string" ? body.detail : body.detail?.[0]?.msg ?? "Model settings could not be updated.")
  }
  return res.json()
}

function SettingsEditor({ onSave }: { onSave: () => void }) {
  const [config, setConfig] = useState<Config>()
  const [history, setHistory] = useState<Usage[]>([])
  const [next, setNext] = useState<Provider>("ollama")
  const [notice, setNotice] = useState("")
  const [busy, setBusy] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState("")
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    void Promise.all([api<Config>("", { signal }), api<Usage[]>("/usage", { signal })])
      .then(([data, rows]) => { if (!signal.aborted) { setConfig(data); setHistory(rows) } })
      .catch(e => { if (!signal.aborted) setError(errorMessage(e)) })
    return () => controller.abort()
  }, [])
  if (!config) return <p role="status">{error || "Loading models…"}</p>
  const { settings, version, support } = config
  const { profiles } = settings
  function update(changes: Partial<Settings>) {
    setConfig(old => old && ({ ...old, settings: { ...old.settings, ...changes } }))
    setDirty(true)
    setNotice("")
  }
  function edit(index: number, changes: Partial<Profile>) {
    update({ profiles: profiles.map((p, i) => i === index ? { ...p, ...changes } : p) })
  }
  function add() {
    const defaults = { codex: "default", claude: "default", flite: "slt", whisper: "tiny", numpy: "lsa", ollama: "", ollama_api: "", comfyui: "",comfy_api:"" }
    let i = 1
    while (profiles.some(p => p.id === next + "-" + i)) i++
    update({ profiles: [...profiles, {
      id: next + "-" + i, provider: next, model: defaults[next], enabled: true, origin: next === "ollama_api" ? "https://ollama.com" : next==="comfy_api" ? config?.origins.find(o=>o!=="https://ollama.com")??"" : "",
      port: null, cpu: 1, ram_mib: 256, gpu_mib: 0, input_per_million: null, output_per_million: null,
      capabilities: [support[next][0]],
    }] })
  }
  async function save(id?: string, secret?: string) {
    setBusy(true)
    setError("")
    setNotice("")
    try {
      const path = id ? "/" + encodeURIComponent(id) + "/credential" : ""
      const result = await api<Config>(path + "?version=" + version, {
        method: "PUT", headers: { "Content-Type": id ? "text/plain" : "application/json" },
        body: id ? secret : JSON.stringify(settings),
      })
      setConfig(result)
      setDirty(false)
      setNotice("Saved. Review pending model requests again.")
      onSave()
    } catch (e) { setError(errorMessage(e)) }
    finally { setBusy(false) }
  }
  return <fieldset className="grid min-w-0 gap-3" disabled={busy}>
    <p>Applies to all projects. The first enabled match runs first. Existing agent edits keep their selected client.</p>
    <p>Use trusted offline services for local profiles. Configure capabilities that the installed model supports.</p>
    <label><input type="checkbox" checked={settings.fallback} onChange={e => update({ fallback: e.target.checked })} /> Try later matches after an error or resource limit</label>
    <label><input type="checkbox" checked={settings.cache} onChange={e => update({ cache: e.target.checked })} /> Reuse cached results within each project</label>
    {profiles.map((p, i) => <details key={p.id} className="rounded-lg border p-2">
      <summary className="cursor-pointer break-words">{i + 1}. {p.id} · {providers[p.provider]} · {p.enabled ? "Enabled" : "Off"}</summary>
      <div className="mt-3 grid gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <label className="mr-auto"><input type="checkbox" checked={p.enabled} onChange={e => edit(i, { enabled: e.target.checked })} /> Enabled</label>
          <Button size="sm" variant="outline" disabled={!i} onClick={() => update({ profiles: [p, ...profiles.filter(item => item !== p)] })}>Prefer first</Button>
          <Button size="sm" variant="ghost" onClick={() => update({ profiles: profiles.filter(item => item !== p) })}>Remove</Button>
        </div>
        {["codex", "claude", "numpy"].includes(p.provider) ? <p>{remote(p) ? "Uses the signed-in client and its default model." : "Extracts representative sentences with latent semantic analysis."}</p> :
          <label>{["comfyui","comfy_api"].includes(p.provider) ? "Installed graph name" : "Model or voice"}<input className={field} value={p.model} onChange={e => edit(i, { model: e.target.value })} /></label>}
        {["ollama", "comfyui"].includes(p.provider) && <label>Loopback port<input className={field} type="number" placeholder={p.provider === "ollama" ? "11434" : "8188"} value={p.port ?? ""} onChange={e => edit(i, { port: Number(e.target.value) || null })} /></label>}
        {(p.provider === "ollama_api" || p.provider==="comfy_api") && <>
          {p.provider==="comfy_api" && <p>For the generation studio. Configure a trusted bearer-authenticated ComfyUI server in REELIO_MODEL_API_ORIGINS.</p>}
          <label>Trusted API origin<select className={field} value={p.origin} onChange={e => edit(i, { origin: e.target.value })}>{config.origins.filter(o=>p.provider!=="comfy_api"||o!=="https://ollama.com").map(o => <option key={o}>{o}</option>)}</select></label>
          <p>Changing the origin or model removes its saved key.</p>
          {!config.encrypted_storage ? <p>Set REELIO_GATEWAY_KEY on the server to enable encrypted credentials.</p> :
            <form className="grid gap-2" onSubmit={e => { e.preventDefault(); const form = e.currentTarget; void save(p.id, String(new FormData(form).get("secret"))); form.reset() }}>
              <input aria-label="API key" required type="password" name="secret" className={field} autoComplete="off" placeholder={config.credentials.includes(p.id) ? "Replace stored key" : "API key"} />
              <Button disabled={dirty}>{dirty ? "Save settings before adding a key" : "Store encrypted key"}</Button>
              {config.credentials.includes(p.id) && <Button type="button" variant="outline" disabled={dirty} onClick={() => save(p.id, "")}>Remove key</Button>}
            </form>}
        </>}
        <div className="grid gap-1 sm:grid-cols-2">{support[p.provider].map(c =>
          <label key={c}><input type={p.provider === "comfyui" ? "radio" : "checkbox"} name={p.id} checked={p.capabilities.includes(c)} onChange={e => edit(i, { capabilities: p.provider === "comfyui" ? [c] : e.target.checked ? [...p.capabilities, c] : p.capabilities.filter(v => v !== c) })} /> {labels[c]}</label>)}</div>
        <div className="grid grid-cols-2 gap-2">
          {p.provider==="comfy_api"?<label>Estimated USD per scene<input type="number" required className={field} min="0" step="any" value={p.usd_per_scene??""} onChange={e=>edit(i,{usd_per_scene:e.target.value===""?null:Number(e.target.value)})}/></label>:remote(p) ? (["input_per_million", "output_per_million"] as const).map(k => <label key={k}>{k.startsWith("in") ? "Input" : "Output"} USD / 1M tokens<input type="number" min="0" step="any" className={field} placeholder="Unknown" value={p[k] ?? ""} onChange={e => edit(i, { [k]: e.target.value === "" ? null : Number(e.target.value) })} /></label>) :
            (["cpu", "ram_mib", "gpu_mib"] as const).map(k => <label key={k}>{{ cpu: "CPUs", ram_mib: "RAM (MiB)", gpu_mib: "GPU (MiB)" }[k]}<input type="number" className={field} value={p[k]} onChange={e => edit(i, { [k]: Number(e.target.value) })} /></label>)}
        </div>
      </div>
    </details>)}
    <div className="flex gap-2">
      <select className={field} aria-label="Provider" value={next} onChange={e => setNext(e.target.value as Provider)}>{Object.entries(providers).map(([v, name]) => <option key={v} value={v}>{name}</option>)}</select>
      <Button variant="outline" disabled={profiles.length >= 32} onClick={add}>Add</Button>
    </div>
    <Button disabled={!dirty} onClick={() => save()}>Save model settings</Button>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    <details><summary className="cursor-pointer">Recent model usage</summary>
      <p>Costs use reported amounts or configured token rates. A dash means unavailable.</p>
      {history.map((row, i) => <p className="border-b py-2" key={i}>{new Date(row.timestamp * 1000).toLocaleString()} · {row.profile} · {labels[row.capability]} · {row.status} · {row.latency_ms} ms · {row.input_tokens ?? "—"} in / {row.output_tokens ?? "—"} out · {row.cost_usd == null ? "—" : "$" + row.cost_usd.toFixed(6)}</p>)}
      {!history.length && <p>No requests yet.</p>}
    </details>
  </fieldset>
}

export function Models({ onSave }: { onSave: () => void }) {
  const [open, setOpen] = useState(false)
  return <details className={panel} onToggle={e => { if (e.target === e.currentTarget) setOpen(e.currentTarget.open) }}>
    <summary className="cursor-pointer font-semibold">Models and usage</summary>
    {open && <SettingsEditor onSave={onSave} />}
  </details>
}

export function ModelForm({ project, submit, busy }: { project: Project; submit: (form: FormData) => void; busy: boolean }) {
  const [cap, setCap] = useState<Capability>("summary")
  const media = ["vision", "video", "transcription"].includes(cap)
  const assets = project.assets.filter(a => cap === "transcription" ? a.has_audio : a.kind === (cap === "vision" ? "image" : "video"))
  return <details className={panel}>
    <summary className="cursor-pointer font-semibold">New model workflow</summary>
    <form className="mt-3 grid gap-3" onSubmit={e => { e.preventDefault(); submit(new FormData(e.currentTarget)) }}>
      <label>Capability<select className={field} name="capability" value={cap} onChange={e => setCap(e.target.value as Capability)}>
        {Object.entries(labels).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
      </select></label>
      {media && <label>Project media<select className={field} name="asset_id" required>{assets.map(a => <option key={a.id} value={a.id}>{a.filename}</option>)}</select></label>}
      {cap === "reasoning" && <label>Output contract<select className={field} name="contract">{["brief", "direction", "caption", "storyboard"].map(v => <option key={v}>{v}</option>)}</select></label>}
      {cap !== "transcription" && <label>Input text<textarea className={field} required maxLength={16000} name="prompt" /></label>}
      {media && !assets.length && <p>Import compatible media before using this capability.</p>}
      <Button disabled={busy || (media && !assets.length)}>Review model workflow</Button>
    </form>
  </details>
}

export function Consent({ path, disabled, approve }: { path: string; disabled: boolean; approve: (body: object) => void }) {
  const [plan, setPlan] = useState<Plan>()
  const [consent, setConsent] = useState(false)
  const [error, setError] = useState("")
  useEffect(() => {
    const c = new AbortController()
    void request<Plan>(path + "/destinations", { signal: c.signal }).then(v => { if (!c.signal.aborted) setPlan(v) })
      .catch(e => { if (!c.signal.aborted) setError(errorMessage(e)) })
    return () => c.abort()
  }, [path])
  if (!plan) return <p>{error || "Checking destinations…"}</p>
  if (!plan.routes.length) return <p>Enable this capability under Models and usage.</p>
  return <div className={panel}>
    <strong>{plan.external ? "External transmission requested" : "Local processing"}</strong>
    <p>{plan.disclosure}</p>
    {plan.routes.map((p, i) => <p className="break-words" key={p.id}>{i ? "Fallback" : "First choice"} · {p.id} · {providers[p.provider]} · {p.model} {p.origin}</p>)}
    {plan.external && <label><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} /> I authorize sending this input to the listed external destinations for this task, including fallback and retries.</label>}
    <Button disabled={disabled || (plan.external && !consent)} onClick={() => approve({ digest: plan.digest, allow_external: consent })}>Approve model request</Button>
  </div>
}
