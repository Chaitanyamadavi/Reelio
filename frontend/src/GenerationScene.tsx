import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import {
  api,
  blank,
  dollars,
  modes,
  problem,
  type Quote,
  type Shot,
  type Mode,
  type Model,
  type Run,
} from "@/lib/generation"
import { assetUrl, type MediaAsset } from "@/lib/projects"

export type MediaProps = {
  assets: MediaAsset[]
  project: string
  upload: (file: File, choose: (id: string) => void) => void
}

export function VisualInput({
  label,
  assets,
  project,
  upload,
  value,
  choose,
  kind,
  empty = "Choose media",
}: MediaProps & {
  label: string
  value: string | null
  choose: (id: string | null) => void
  kind?: "image" | "video"
  empty?: string
}) {
  const selected = assets.find((a) => a.id === value)
  return (
    <div className="gen-asset">
      <label>
        {label}
        <select value={value ?? ""} onChange={(e) => choose(e.target.value || null)}>
          <option value="">{empty}</option>
          {assets
            .filter((a) => (kind ? a.kind === kind : a.kind !== "audio"))
            .map((a) => (
              <option value={a.id} key={a.id}>
                {a.filename}
              </option>
            ))}
        </select>
      </label>
      <input
        aria-label={"Import " + label}
        type="file"
        accept={kind ? kind + "/*" : "image/*,video/*"}
        onChange={(e) => {
          const file = e.target.files?.[0]
          e.target.value = ""
          if (file) upload(file, choose)
        }}
      />
      {selected?.kind === "image" && <img src={assetUrl(project, selected.id)} alt={label} />}
      {selected?.kind === "video" && (
        <video
          src={assetUrl(project, selected.id)}
          controls
          preload="metadata"
          aria-label={label + " preview"}
        />
      )}
    </div>
  )
}

export function SceneFields({
  shot,
  models,
  patch,
  media,
}: {
  shot: Shot
  models: Model[]
  patch: (change: Partial<Shot>) => void
  media: MediaProps
}) {
  const mode = shot.workflow,
    manual = shot.engine === "manual",
    local = shot.engine === "motion"
  const model = models.find((p) => p.id === shot.profile)
  const input = mode === "image" || mode === "screenshot" ? "image" : mode === "stylize" ? "video" : undefined
  const needsSource =
    mode === "replace" || (model ? !!model.source : !["text", "background", "intro", "outro"].includes(mode))
  const chosen = media.assets.find((a) => a.id === (manual ? shot.take_id : shot.source_id))
  const direction = !!model || (local && ["image", "screenshot", "promo", "product"].includes(mode))
  return (
    <>
      <div className="control-grid">
        <label>
          Workflow
          <select
            value={mode}
            onChange={(e) =>
              patch({ ...blank(e.target.value as Mode), prompt: shot.prompt, seconds: shot.seconds })
            }
          >
            {Object.entries(modes).map(([id, [title]]) => (
              <option key={id} value={id}>
                {title}
              </option>
            ))}
          </select>
        </label>
        <label>
          Generation method
          <select
            value={shot.profile ? "model/" + shot.profile : shot.engine}
            onChange={(e) => {
              const p = models.find((m) => "model/" + m.id === e.target.value)
              patch({
                engine: p?.engine ?? (e.target.value as Shot["engine"]),
                profile: p?.id ?? null,
                source_id: null,
                take_id: null,
                background_id: null,
                offset_ms: 0,
              })
            }}
          >
            <option value="motion">Local motion graphics</option>
            <option value="manual">Manual · import a take</option>
            {models.map((p) => (
              <option
                key={p.id}
                disabled={
                  !!p.problem ||
                  (input
                    ? input !== p.source
                    : ["text", "background", "replace"].includes(mode) && !!p.source)
                }
                value={"model/" + p.id}
              >
                {p.id} · {p.engine === "comfy_api" ? "Remote" : "Local AI"} · {p.source ?? "text"}
                {p.problem ? " · setup needed" : ""}
              </option>
            ))}
            {shot.profile && !model && (
              <option value={"model/" + shot.profile}>{shot.profile} · unavailable</option>
            )}
          </select>
        </label>
        <label>
          Seconds
          <input
            type="number"
            min="1"
            max="30"
            value={shot.seconds}
            onChange={(e) => patch({ seconds: +e.target.value })}
          />
        </label>
      </div>
      <p>
        {modes[mode][1]}{" "}
        {model
          ? model.destination +
            " · " +
            model.model +
            " · " +
            dollars(model.usd) +
            (model.reference ? " · Shared image required" : " · No reference input")
          : manual
            ? "The supplied clip will be fitted to this scene. Generate it outside Reelio if needed."
            : "Rendered locally with FFmpeg. No AI or upload."}
      </p>
      <label>
        {manual
          ? "Production notes"
          : !local
            ? "Generation prompt"
            : ["text", "intro", "outro", "promo", "product"].includes(mode)
              ? "On-screen text"
              : "Scene direction"}
        <textarea
          rows={2}
          value={shot.prompt}
          maxLength={1200}
          placeholder={manual ? "Describe the supplied take" : "Describe this scene"}
          onChange={(e) => patch({ prompt: e.target.value })}
        />
      </label>
      {local && ["image", "stylize", "screenshot", "replace", "background"].includes(mode) && (
        <small>
          Direction is saved as a note. Use the controls below for the visual treatment. Background colors
          also use the shared palette and direction.
        </small>
      )}
      {manual ? (
        <VisualInput
          {...media}
          label="Finished take"
          value={shot.take_id}
          choose={(take_id) => patch({ take_id, offset_ms: 0 })}
          kind="video"
        />
      ) : (
        needsSource && (
          <VisualInput
            {...media}
            label={mode === "replace" ? "Keyed foreground" : "Scene source"}
            value={shot.source_id}
            choose={(source_id) => patch({ source_id, offset_ms: 0 })}
            kind={input ?? model?.source ?? undefined}
          />
        )
      )}
      {!manual && mode === "replace" && (
        <>
          {local && (
            <VisualInput
              {...media}
              label="Replacement background"
              value={shot.background_id}
              choose={(background_id) => patch({ background_id })}
              empty="Generate from palette"
            />
          )}
          <label>
            Key color
            <input
              type="color"
              value={shot.key_colour}
              onChange={(e) => patch({ key_colour: e.target.value })}
            />
          </label>
          <small>Use a solid screen behind your subject. The foreground stays local.</small>
        </>
      )}
      <div className="control-grid">
        {chosen?.kind === "video" && (
          <label>
            Source start (s)
            <input
              type="number"
              min="0"
              step=".001"
              value={shot.offset_ms / 1000}
              onChange={(e) => patch({ offset_ms: Math.round(+e.target.value * 1000) })}
            />
          </label>
        )}
        {direction && (
          <label>
            Camera movement
            <select value={shot.movement} onChange={(e) => patch({ movement: e.target.value })}>
              <option value="push">Push in</option>
              <option value="pull">Pull out</option>
              <option value="pan">Pan across</option>
              <option value="still">Still</option>
            </select>
          </label>
        )}
        {((mode === "stylize" && !manual) || model) && (
          <label>
            Visual style
            <select value={shot.style} onChange={(e) => patch({ style: e.target.value })}>
              <option value="cinema">Cinematic</option>
              <option value="vivid">Vivid</option>
              <option value="mono">Monochrome</option>
              <option value="ink">Ink edges</option>
            </select>
          </label>
        )}
      </div>
    </>
  )
}

export function SceneApproval({
  path,
  assets,
  approved,
}: {
  path: string
  assets: MediaAsset[]
  approved: (r: Run) => void
}) {
  const [quote, set] = useState<Quote>()
  const [version, reload] = useState(0)
  const [cost, pay] = useState(false),
    [media, share] = useState(false),
    [busy, lock] = useState(false),
    [error, fail] = useState("")
  useEffect(() => {
    const controller = new AbortController()
    api<Quote>(path + "/quote", undefined, controller.signal)
      .then(set)
      .catch((e) => {
        if (!controller.signal.aborted) fail(problem(e))
      })
    return () => controller.abort()
  }, [path, version])
  async function send() {
    if (!quote) return
    lock(true)
    try {
      approved(
        await api<Run>(path + "/approve", {
          digest: quote.digest,
          allow_external: true,
          allow_cost: cost,
          allow_media: media,
        }),
      )
    } catch (e) {
      fail(problem(e))
      pay(false)
      share(false)
    } finally {
      lock(false)
    }
  }
  return (
    <fieldset disabled={busy} className="gen-consent">
      {error && (
        <>
          <p role="alert">{error}</p>
          <Button
            variant="outline"
            onClick={() => {
              fail("")
              set(undefined)
              reload(version + 1)
            }}
          >
            Refresh review
          </Button>
        </>
      )}
      {quote && (
        <>
          <strong>
            {quote.destination} · {quote.model}
          </strong>
          <p className="whitespace-pre-wrap break-words">{quote.prompt}</p>
          <small>Seed {quote.seed}</small>
          <p>{quote.disclosure}</p>
          {!!quote.uploads.length && (
            <label>
              <input type="checkbox" checked={media} onChange={(e) => share(e.target.checked)} />
              Allow this upload of{" "}
              {quote.uploads.map((id) => assets.find((a) => a.id === id)?.filename ?? id).join(", ")}
            </label>
          )}
          <label>
            <input type="checkbox" checked={cost} onChange={(e) => pay(e.target.checked)} />I authorize one
            external request and its charges. Estimate {dollars(quote.estimated_usd)}. Actual billing can
            differ.
          </label>
          <Button disabled={!!error || !cost || (!media && !!quote.uploads.length)} onClick={send}>
            Send this scene
          </Button>
        </>
      )}
    </fieldset>
  )
}
