import { useEffect, useState, type FormEvent, type ReactNode } from "react"
import ExportPanel from "@/ExportPanel"
import { Button } from "@/components/ui/button"
import { assetUrl, request, type Project, type RenderMode, type TimelineState } from "@/lib/projects"
import { editAudio, roles, type AudioClip, type AudioTrack, type Ducking, type Enhancement, type Sound } from "@/lib/audio"
import { seconds, timestamp } from "@/lib/time"

const field = "min-w-0 rounded-md border bg-background px-2 py-1.5 text-sm"
const emptyEnhancement = { normalize: false, compress: false, denoise: false }
const defaultDucking = { threshold_db: -28, intensity: 6, attack_ms: 20, release_ms: 250 }

function settings(form: FormData): Enhancement {
  return { normalize: form.has("normalize"), compress: form.has("compress"), denoise: form.has("denoise"), speech_focus: form.has("speechFocus") }
}

function checkboxes(value: Enhancement) {
  return <>
    <label><input type="checkbox" name="normalize" defaultChecked={value.normalize} /> Normalize loudness</label>
    <label><input type="checkbox" name="compress" defaultChecked={value.compress} /> Compress dynamics</label>
    <label><input type="checkbox" name="denoise" defaultChecked={value.denoise} /> Reduce background noise</label>
    <label><input type="checkbox" name="speechFocus" defaultChecked={value.speech_focus} /> Filter low rumble and high hiss</label>
  </>
}

function NumberField({ name, label, value, step = "any", min, max }: {
  name: string; label: string; value?: number; step?: string; min?: number; max?: number
}) {
  return <label className="audio-field">{label}<input type="number" className={field} name={name}
    min={min} max={max} step={step} defaultValue={value} required={name !== "loop"} /></label>
}

function Waveform({ bins }: { bins: number[] }) {
  return <div className="audio-wave" role="img" aria-label="Source peak amplitude waveform">
    {bins.map((value, index) => <i key={index} style={{ height: Math.max(3, value / 255 * 100) + "%" }} />)}
  </div>
}

function ClipAudioForm({ clip, form, apply }: {
  clip: AudioClip; form: (build: (fields: FormData) => object) => (event: FormEvent<HTMLFormElement>) => void
  apply: (edit: object) => void
}) {
  function parseKeyframes(value: FormDataEntryValue | null) {
    return String(value ?? "").split("\n").filter((row) => row.trim()).map((row) => {
      const [offset, gain, extra] = row.trim().split(",")
      if (!offset || !gain?.trim() || extra !== undefined || !Number.isFinite(Number(gain))) {
        throw new Error("Enter one gain keyframe per line as seconds, dB.")
      }
      const form = new FormData()
      form.set("time", offset.trim())
      return { offset_us: timestamp(form, "time"), gain_db: Number(gain) }
    })
  }
  return <>
    <form className="audio-form" onSubmit={form((fields) => ({
      operation: "edit_clip", clip_id: clip.id, start_us: timestamp(fields, "start"),
      source_start_us: timestamp(fields, "source_start"), source_end_us: timestamp(fields, "source_end"),
      ...(String(fields.get("loop") ?? "") !== (clip.duration_us === null ? "" : String(clip.duration_us / 1e6)) ? { loop_duration_us: fields.get("loop") ? timestamp(fields, "loop") : null } : {}),
      fade_in_us: timestamp(fields, "fade_in"), fade_out_us: timestamp(fields, "fade_out"),
      gain_db: Number(fields.get("gain")), mute: fields.has("mute"),
      enhancement: settings(fields), keyframes: parseKeyframes(fields.get("keyframes")),
    }))}>
      <NumberField name="start" label="Timeline start (s)" value={clip.timeline_start_us / 1e6} min={0} />
      <div className="audio-fields">
        <NumberField name="source_start" label="Source in (s)" value={clip.source_start_us / 1e6} min={0} />
        <NumberField name="source_end" label="Source out (s)" value={clip.source_end_us / 1e6} min={0} />
        <NumberField name="fade_in" label="Fade in (s)" value={clip.fade_in_us / 1e6} min={0} />
        <NumberField name="fade_out" label="Fade out (s)" value={clip.fade_out_us / 1e6} min={0} />
      </div>
      <NumberField name="loop" label="Loop to duration (s, optional)" value={clip.duration_us === null ? undefined : clip.duration_us / 1e6} min={0.001} />
      <NumberField name="gain" label="Clip gain (dB)" value={clip.gain_db} min={-60} max={18} />
      <label><input name="mute" type="checkbox" defaultChecked={clip.mute} /> Mute clip</label>
      <details><summary>Enhancement and automation</summary>
        <div className="audio-form">{checkboxes(clip.enhancement)}
          <label className="audio-field">Gain keyframes (seconds, dB)
            <textarea name="keyframes" className={field} rows={3} defaultValue={clip.keyframes.map((point) =>
              `${seconds(point.offset_us)}, ${point.gain_db}`).join("\n")} />
          </label>
        </div>
      </details>
      <Button size="sm">Save clip</Button>
    </form>
    <form className="audio-form" onSubmit={form((fields) => ({
      operation: "split_clip", clip_id: clip.id, at_us: timestamp(fields, "at"),
    }))}>
      <NumberField name="at" label="Split at (timeline seconds)" min={0} />
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="secondary">Split audio</Button>
        <Button size="sm" type="button" variant="ghost" onClick={() => apply({ operation: "delete_clip", clip_id: clip.id })}>Delete clip</Button>
      </div>
    </form>
  </>
}

function AudioLibrary({ project, sounds, tracks, time, form }: {
  project: Project; sounds: Sound[]; tracks: AudioTrack[]; time: number
  form: (build: (fields: FormData) => object) => (event: FormEvent<HTMLFormElement>) => void
}) {
  const [selection, setSelection] = useState("")
  const assets = project.assets.filter(({ has_audio, duration_us }) => has_audio && duration_us)
  return <form className="audio-form" onSubmit={form((fields) => {
    const [kind, source] = selection.split(":")
    return {
      operation: "add_clip", asset_id: kind === "asset" ? source : undefined,
      sound: kind === "sound" ? source : undefined, role: kind === "sound" ? "effects" : fields.get("role"),
      track_id: fields.get("track") || undefined,
      start_us: timestamp(fields, "start"), gain_db: kind === "sound" ? -13 : fields.get("role") === "music" ? -12 : 0,
    }
  })}>
    <label className="audio-field">Audio library<select className={field} value={selection} onChange={(event) => setSelection(event.target.value)} required>
      <option value="">Choose audio</option>
      <optgroup label="Imported media">{assets.map((asset) => <option key={asset.id} value={`asset:${asset.id}`}>{asset.filename}</option>)}</optgroup>
      <optgroup label="Built-in effects">{sounds.map((sound) => <option key={sound.id} value={`sound:${sound.id}`}>{sound.id}</option>)}</optgroup>
    </select></label>
    {selection && <audio key={selection} controls preload="none" className="w-full" aria-label="Audition selected audio"
      src={selection.startsWith("sound:") ? `/api/audio/sounds/${selection.slice(6)}` : assetUrl(project.id, selection.slice(6))} />}
    <div className="audio-fields">
      <label className="audio-field">Destination<select className={field} name="track">
        <option value="">New track</option>
        {tracks.map((track) => <option key={track.id} value={track.id}>{track.name}</option>)}
      </select></label>
      <label className="audio-field">New track role<select className={field} name="role">{roles.map(([role, label]) =>
        <option key={role} value={role}>{label}</option>)}</select></label>
    </div>
    <NumberField key={Math.floor(time / 1e6)} name="start" label="Place at (s)" value={Math.round(time / 1000) / 1000} min={0} />
    <Button size="sm" disabled={!selection}>Place audio</Button>
  </form>
}

export default function AudioEditor({ project, state, time, selectedClipId, selectedTrackId, selectedVideoId, mode, importAudio, onEdited }: {
  project: Project; state: TimelineState; time: number; selectedClipId?: string; selectedTrackId?: string; selectedVideoId?: string
  mode: RenderMode; importAudio?: ReactNode; onEdited: (state: TimelineState) => void
}) {
  const [sounds, setSounds] = useState<Sound[]>([])
  const [waveform, setWaveform] = useState<{ id: string; bins: number[] } | null>(null)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState("")
  const [error, setError] = useState("")
  const mix = state.timeline.audio
  const tracks = mix?.tracks ?? []
  const track = tracks.find(({ id }) => id === selectedTrackId)
  const clip = track?.clips.find(({ id }) => id === selectedClipId)
  const music = tracks.filter(({ role }) => role === "music")
  const ducking = mix?.ducking
  const video = state.timeline.tracks.flatMap((track) => track.clips).find(({ id }) => id === selectedVideoId)

  useEffect(() => {
    const controller = new AbortController()
    void fetch("/api/audio/sounds", { signal: controller.signal }).then((response) => {
      if (!response.ok) throw new Error("Could not load sound effects.")
      return response.json() as Promise<Sound[]>
    }).then(setSounds).catch((error: Error) => {
      if (!controller.signal.aborted) setError(error.message)
    })
    return () => controller.abort()
  }, [])

  async function apply(edit: object) {
    if (busy) return
    setBusy(true)
    setError("")
    setStatus("")
    try { onEdited(await editAudio(project.id, state.revision, edit)) }
    catch (error) { setError(error instanceof Error ? error.message : "Audio edit failed.") }
    finally { setBusy(false) }
  }

  function form(build: (fields: FormData) => object) {
    return (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault()
      try { void apply(build(new FormData(event.currentTarget))) }
      catch (error) { setError(error instanceof Error ? error.message : "Check the audio settings.") }
    }
  }

  async function analyze(id: string) {
    setBusy(true)
    setError("")
    setStatus("Analyzing the source waveform…")
    try {
      const data = await request<{ waveform: number[] }>(`/${project.id}/audio/analysis/${id}?kind=waveform`)
      setWaveform({ id, bins: data.waveform })
    } catch (error) {
      setError(error instanceof Error ? error.message : "Could not analyze the waveform.")
    } finally { setBusy(false); setStatus("") }
  }

  return <div className="audio-form">
    {importAudio}
    {status && <p role="status">{status}</p>}
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    <fieldset disabled={busy} className="audio-form">
      <AudioLibrary project={project} sounds={sounds} tracks={tracks} time={time} form={form} />
      {video && project.assets.some(({ id, has_audio }) => id === video.asset_id && has_audio) &&
        !mix?.detached.includes(video.id) && <Button size="sm" variant="secondary"
          onClick={() => void apply({ operation: "extract", video_clip_id: video.id })}>Detach selected video audio</Button>}
      {video && mix?.detached.includes(video.id) && <Button size="sm" variant="outline"
        onClick={() => void apply({ operation: "restore_source", video_clip_id: video.id })}>Restore source audio</Button>}
      {video && project.assets.some(({ id, has_audio }) => id === video.asset_id && has_audio) && <>
        <Button size="sm" variant="ghost" onClick={() => void analyze(video.asset_id)}>Load source waveform</Button>
        {waveform?.id === video.asset_id && <Waveform bins={waveform.bins} />}
      </>}
      <Button size="sm" variant="secondary"
        disabled={!state.timeline.motion?.length && !state.timeline.transitions?.length && !state.timeline.scenes?.some(
          (scene) => scene.start_us > 0 && scene.layers.some((layer) => layer.kind === "text" || layer.kind === "motion"),
        )}
        onClick={() => void apply({ operation: "sound_design", include_scenes: true })}>Sync effects to edits</Button>
      {track && <form key={track.id + state.revision} className="audio-form" onSubmit={form((fields) => ({
        operation: "track_settings", track_id: track.id,
        gain_db: Number(fields.get("gain")), mute: fields.has("mute"), solo: fields.has("solo"),
      }))}>
        <h3 className="font-medium">{track.name}</h3>
        <NumberField name="gain" label="Track gain (dB)" value={track.gain_db} min={-60} max={18} />
        <label><input type="checkbox" name="mute" defaultChecked={track.mute} /> Mute track</label>
        <label><input type="checkbox" name="solo" defaultChecked={track.solo} /> Solo track</label>
        <Button size="sm" variant="secondary">Save track</Button>
      </form>}
      {clip && <>
        {clip.asset_id && <Button size="sm" variant="outline" onClick={() => void analyze(clip.asset_id!)}>Load source waveform</Button>}
        {waveform && waveform.id === clip.asset_id && <Waveform bins={waveform.bins} />}
        <ClipAudioForm key={clip.id + state.revision} clip={clip} form={form} apply={(edit) => void apply(edit)} />
      </>}
      <details>
        <summary>Source audio and dialogue presets</summary>
        <form key={state.revision} className="audio-form" onSubmit={form((fields) => ({
          operation: "source_settings", gain_db: Number(fields.get("gain")), mute: fields.has("mute"),
          solo: fields.has("solo"), enhancement: settings(fields),
        }))}>
          <NumberField name="gain" label="Source gain (dB)" value={mix?.source_gain_db ?? 0} min={-60} max={18} />
          <label><input type="checkbox" name="mute" defaultChecked={mix?.source_mute} /> Mute source</label>
          <label><input type="checkbox" name="solo" defaultChecked={mix?.source_solo} /> Solo source</label>
          {checkboxes(mix?.source_enhancement ?? emptyEnhancement)}
          <Button size="sm" variant="secondary">Save source settings</Button>
          <Button size="sm" type="button" variant="outline" onClick={() => void apply({
            operation: "source_settings", gain_db: mix?.source_gain_db ?? 0, mute: mix?.source_mute ?? false,
            solo: mix?.source_solo ?? false, enhancement: { normalize: true, compress: true, denoise: true, speech_focus: true },
          })}>Apply dialogue preset</Button>
        </form>
      </details>
      {music.length > 0 && <details>
        <summary>Music ducking {ducking ? "· On" : ""}</summary>
        <Button size="sm" variant="secondary" onClick={() => void apply({
          operation: "ducking", configuration: ducking ? null : { music_track_id: music[0].id },
        })}>{ducking ? "Disable auto-duck" : "Auto-duck under source dialogue"}</Button>
        <form key={state.revision} className="audio-form" onSubmit={form((fields) => {
          const configuration: Ducking = {
            music_track_id: String(fields.get("music")), dialogue_track_id: String(fields.get("dialogue")) || null,
            threshold_db: Number(fields.get("threshold")), intensity: Number(fields.get("intensity")),
            attack_ms: Number(fields.get("attack")), release_ms: Number(fields.get("release")),
          }
          return { operation: "ducking", configuration }
        })}>
          <label className="audio-field">Music track<select name="music" className={field} defaultValue={ducking?.music_track_id}>
            {music.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
          <label className="audio-field">Dialogue key<select name="dialogue" className={field} defaultValue={ducking?.dialogue_track_id ?? ""}>
            <option value="">Video source audio</option>
            {tracks.filter(({ role }) => role === "dialogue" || role === "voiceover").map((item) =>
              <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
          <div className="audio-fields">
            <NumberField name="threshold" label="Threshold (dB)" value={ducking?.threshold_db ?? defaultDucking.threshold_db} min={-60} max={-6} />
            <NumberField name="intensity" label="Ratio" value={ducking?.intensity ?? defaultDucking.intensity} min={1} max={20} />
            <NumberField name="attack" label="Attack (ms)" value={ducking?.attack_ms ?? defaultDucking.attack_ms} step="1" min={1} max={2000} />
            <NumberField name="release" label="Release (ms)" value={ducking?.release_ms ?? defaultDucking.release_ms} step="1" min={1} max={9000} />
          </div>
          <Button size="sm" variant="secondary">Save ducking</Button>
        </form>
      </details>}
    </fieldset>
    <ExportPanel projectId={project.id} revision={state.revision} enabled={!!(tracks.some(({ clips }) => clips.length) || state.timeline.tracks[0]?.clips.length)}
      mode={mode} preview audioPreview label="Preview mix" />
  </div>
}
