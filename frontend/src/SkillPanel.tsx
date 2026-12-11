import { useEffect, useRef, useState } from "react"
import { Sparkles } from "lucide-react"
import { AgentSetup } from "@/Landing"
import { brandDefaults } from "@/lib/scene"
import { recipes } from "@/lib/skills"
import { Button } from "@/components/ui/button"
import { request, type Project, type TimelineState } from "@/lib/projects"
import { getTranscription, type TranscriptionJob } from "@/lib/typography"

type SkillResponse = { revision: number; message: string; transcription: TranscriptionJob | null }

export default function SkillPanel({ project, state, onEdited }: {
  project: Project; state: TimelineState | null; onEdited: () => void
}) {
  const [compose, setCompose] = useState(false)
  const [enhanceCamera, setEnhanceCamera] = useState(false)
  const [enhanceVisual, setEnhanceVisual] = useState(false)
  const [enhanceAudio, setEnhanceAudio] = useState(false)
  const [music, setMusic] = useState("")
  const [skillId, setSkillId] = useState<(typeof recipes)[number]["id"]>("clean-cut")
  const [brief, setBrief] = useState("")
  const [briefMessage, setBriefMessage] = useState("")
  const [title, setTitle] = useState("")
  const [accent, setAccent] = useState("#8875f5")
  const [image, setImage] = useState("")
  const [asset, setAsset] = useState("")
  const [allowDownload, setAllowDownload] = useState(false)
  const [running, setRunning] = useState(false)
  const [status, setStatus] = useState("")
  const [recentAgent, setRecentAgent] = useState(false)
  const [error, setError] = useState("")
  const operation = useRef<AbortController | null>(null)
  useEffect(() => () => operation.current?.abort(), [])

  useEffect(() => {
    const controller = new AbortController()
    let timer: number
    async function checkAgent() {
      try {
        const response = await fetch("/api/agent", { signal: controller.signal, cache: "no-store" })
        if (!response.ok) throw new Error()
        const status: { recent_activity: boolean } = await response.json()
        if (!controller.signal.aborted) setRecentAgent(status.recent_activity)
      } catch {
        if (!controller.signal.aborted) setRecentAgent(false)
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(() => void checkAgent(), 10_000)
      }
    }
    timer = window.setTimeout(() => void checkAgent(), 2500)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [])

  const skill = recipes.find(({ id }) => id === skillId)!
  const Icon = skill.icon
  const clips = state?.timeline.tracks[0]?.clips ?? []
  const videos = project.assets.filter(({ id, kind }) => kind === "video" && clips.some(({ asset_id }) => asset_id === id))
  const images = project.assets.filter(({ kind }) => kind === "image")
  const needsTranscript = skillId === "caption-studio" || skillId === "podcast-polish"
  const needsSingleClip = skillId === "clean-cut" || skillId === "podcast-polish"
  const needsTitle = skillId === "cinematic-intro" || skillId === "product-showcase"
  const sceneMode = needsTitle && (compose || !videos.length)
  const canEnhanceAudio = !sceneMode && skillId !== "custom" && skillId !== "caption-studio"
  const canAddMusic = canEnhanceAudio && skillId !== "clean-cut"
  const products = sceneMode ? project.assets.filter((asset) => asset.kind !== "audio") : images
  const productSelected = products.some(({ id }) => id === image)

  async function run() {
    if (!state || operation.current) return
    const controller = new AbortController()
    operation.current = controller
    setRunning(true)
    setError("")
    setStatus(needsTranscript ? "Starting local transcription…" : skillId === "clean-cut" ? "Analyzing source audio…" : "Applying motion preset…")
    const path = `/${project.id}/skills/${skillId}`
    const audio = canEnhanceAudio && (enhanceAudio || (canAddMusic && music))
      ? { music_asset_id: canAddMusic && music ? music : undefined, sound_effects: enhanceAudio } : undefined
    const scene = sceneMode ? { title, assets: productSelected ? [image] : [],
      brand: { ...(state.timeline.brand ?? brandDefaults), accent } } : undefined
    const body = { revision: state.revision, title, accent, asset_id: asset || undefined, image_id: productSelected ? image : undefined,
      allow_download: allowDownload, audio, scene, camera: !sceneMode && enhanceCamera ? {} : undefined,
      visual: !sceneMode && enhanceVisual ? {} : undefined }
    function apply(transcript_id?: string) {
      return request<SkillResponse>(path, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body, transcript_id }), signal: controller.signal,
      })
    }
    try {
      let result = await apply()
      let job = result.transcription
      if (job) {
        while (job.status === "queued" || job.status === "running") {
          setStatus(job.stage?.replaceAll("_", " ") || "Transcription queued…")
          await new Promise((resolve) => window.setTimeout(resolve, 650))
          job = await getTranscription(project.id, job.id, controller.signal)
        }
        if (!job.transcript_id) throw new Error(job.error || "The transcription did not produce a transcript.")
        setStatus(skillId === "podcast-polish" ? "Analyzing pauses and applying captions and graphics…" : "Applying styled captions…")
        result = await apply(job.transcript_id)
      }
      setStatus(result.message)
      onEdited()
    } catch (error) {
      if (!controller.signal.aborted) {
        setError(error instanceof Error ? error.message : "Could not apply the skill.")
        setStatus("")
      }
    } finally {
      operation.current = null
      if (!controller.signal.aborted) setRunning(false)
    }
  }

  async function copyBrief() {
    if (!brief.trim()) return
    const text = `Use Reelio MCP to edit "${project.name}" (project ID ${project.id}). Read the current timeline and its revision first.

${brief.trim()}`
    try {
      await navigator.clipboard.writeText(text)
      setBriefMessage("Brief copied. Paste it into Claude Code or Codex.")
    } catch {
      setBriefMessage(`Copy this brief and paste it into Claude Code or Codex:

${text}`)
    }
  }

  return <section className="director-content">
    <h2 className="flex items-center gap-2 text-sm font-semibold"><Sparkles size={16} className="text-[#b9afff]" /> Direct your edit</h2>
    {recentAgent && <p role="status">Recent MCP activity detected.</p>}
    <p>Apply a skill to the timeline or brief your agent in Claude Code or Codex.</p>
    <label>Editing skill<select value={skillId} disabled={running} onChange={(event) => {
      setSkillId(event.target.value as typeof skillId); setStatus(""); setError("")
    }}>{recipes.map(({ id, title }) => <option key={id} value={id}>{title}</option>)}</select></label>
    <div className={`director-preview skill-${skill.color}`}><Icon size={19}/><strong>{skill.title}</strong></div>
    <p>{skill.description}</p>
    {skillId === "custom" ? <>
      <label>Agent brief<textarea rows={4} value={brief} placeholder="Remove long pauses and add captions."
        onChange={(event) => { setBrief(event.target.value); setBriefMessage("") }} /></label>
      <Button variant="secondary" onClick={() => void copyBrief()} disabled={!brief.trim()}>Copy agent brief</Button>
      {briefMessage && <p role="status" className="whitespace-pre-wrap break-words">{briefMessage}</p>}
      <AgentSetup />
    </> : <>
      {needsTranscript && <>
        <label>Video source<select value={asset} onChange={(event) => setAsset(event.target.value)} disabled={running}>
          <option value="">First timeline video</option>
          {videos.map(({ id, filename }) => <option key={id} value={id}>{filename}</option>)}
        </select></label>
        <label className="inline-option"><input type="checkbox" checked={allowDownload} disabled={running} onChange={(event) => setAllowDownload(event.target.checked)} /> Allow first-time Tiny model download (~76 MB)</label>
      </>}
      {(needsTitle || skillId === "podcast-polish") && <>
        <label>{needsTitle ? "Title" : "Opening title (optional)"}<input value={title} maxLength={280} disabled={running} onChange={(event) => setTitle(event.target.value)} /></label>
        <label>Accent<input type="color" value={accent} disabled={running} onChange={(event) => setAccent(event.target.value)} /></label>
      </>}
      {needsTitle && !!videos.length && <label className="inline-option"><input type="checkbox" checked={compose} disabled={running}
        onChange={(event) => setCompose(event.target.checked)} /> Create an editable scene</label>}
      {skillId === "product-showcase" && <label>{sceneMode ? "Product screen or capture" : "Product image"}<select value={image} disabled={running} onChange={(event) => setImage(event.target.value)}>
        <option value="">Select a project asset</option>
        {products.map(({ id, filename }) => <option key={id} value={id}>{filename}</option>)}
      </select></label>}
      {canEnhanceAudio && <details>
        <summary className="text-sm">Audio options</summary>
        <label className="inline-option"><input type="checkbox" checked={enhanceAudio} disabled={running}
          onChange={(event) => setEnhanceAudio(event.target.checked)} /> {skillId === "clean-cut" ? "Smooth dialogue cuts" : skillId === "podcast-polish" ? "Apply dialogue enhancement" : "Place synchronized sound effects"}</label>
        {canAddMusic && <label>Background music<select value={music} disabled={running} onChange={(event) => setMusic(event.target.value)}>
          <option value="">Keep current music</option>
          {project.assets.filter((asset) => asset.kind === "audio" && asset.duration_us).map((asset) =>
            <option key={asset.id} value={asset.id}>{asset.filename}</option>)}
        </select></label>}
      </details>}
      {!sceneMode && <><label className="inline-option"><input type="checkbox" checked={enhanceCamera} disabled={running}
        onChange={(event) => setEnhanceCamera(event.target.checked)} /> {skillId === "clean-cut" || skillId === "caption-studio" ? "Keep camera framing stable" : "Add camera movement"}</label>
      <label className="inline-option"><input type="checkbox" checked={enhanceVisual} disabled={running}
        onChange={(event) => setEnhanceVisual(event.target.checked)} /> {skillId === "clean-cut" ? "Auto colour correct" : "Apply visual treatment"}</label></>}
      <Button onClick={() => void run()} disabled={(!videos.length && !sceneMode) || running || (needsSingleClip && clips.length !== 1) || (needsTitle && !title.trim()) || (skillId === "product-showcase" && !productSelected)}>{running ? "Applying skill…" : "Apply skill"}</Button>
      {!videos.length && !sceneMode && <p>Add a video to the primary timeline to use this skill.</p>}
      {videos.length > 0 && needsSingleClip && clips.length !== 1 && <p>Choose this skill on a timeline with one video clip.</p>}
      {status && <p role="status">{status}</p>}
      {error && <p role="alert" className="text-destructive">{error}</p>}
      <details><summary className="text-sm">Connect AI agent</summary><AgentSetup /></details>
    </>}
  </section>
}
