import { useState } from "react"
import { Button } from "@/components/ui/button"
import { TemplateSelect, LookOptions } from "@/ProductionControls"
import { byId, initialLook, incomplete, type Look } from "@/lib/shortTemplates"
import { clippingSend, type Layout } from "@/lib/clipping"
import type { MediaAsset, Project, TimelineState } from "@/lib/projects"
import type { Background } from "@/lib/background"

export function TemplatePanel({
  project,
  asset,
  assets,
  template,
  background,
  canvasActive,
  width = 720,
  layout,
  recipe,
  disabled,
  quick = false,
  label,
  apply,
  close,
}: {
  project: string
  asset: MediaAsset
  assets?: MediaAsset[]
  template?: string
  background?: Background | null
  layout?: Layout
  recipe?: Look["recipe"] | null
  canvasActive?: boolean
  width?: 720 | 1080
  disabled: boolean
  quick?: boolean
  label: string
  apply: (look: Look) => void
  close?: () => void
}) {
  const [look, change] = useState<Look>(() => ({
    // Layout controls own the current background, including custom blur and crop.
    ...initialLook(byId[template ?? ""] ?? byId["classic-blur"], asset, width),
    recipe: recipe ? { ...recipe, background: "template" } : undefined,
    ...(template
      ? {
          crop: (layout?.framing === "fill" || recipe?.background === "crop") && !background,
          background: background ?? undefined,
          showcase: layout?.showcase ?? undefined,
          facecam_id: layout?.facecam_id ?? undefined,
        }
      : {}),
  }))
  const composition = byId[look.template_id!].composition
  return (
    <fieldset disabled={disabled} className="template-panel">
      {quick ? (
        <h3>Quick Customize</h3>
      ) : (
        <TemplateSelect
          id={look.template_id!}
          origin={look.recipe?.origin}
          choose={(t) => {
            const next = initialLook(t, asset, look.width!)
            change({ ...next, recipe: next.recipe ?? (look.recipe?.origin ? undefined : look.recipe) })
          }}
        />
      )}
      <LookOptions
        canvasActive={canvasActive}
        key={look.template_id}
        project={project}
        asset={asset}
        assets={assets}
        look={look}
        change={change}
        quick={quick}
      />
      <div className="shorts-actions">
        <Button
          size="sm"
          disabled={incomplete(look)}
          onClick={() =>
            apply(
              quick && !composition
                ? {
                    width: look.width,
                    crop: look.crop,
                    background: look.background,
                    clear_background: !look.background,
                  }
                : look,
            )
          }
        >
          {label}
        </Button>
        {close && (
          <Button size="sm" variant="outline" onClick={close}>
            Close
          </Button>
        )}
      </div>
    </fieldset>
  )
}

export function EditorTemplates({
  project,
  state,
  disabled,
  save,
  update,
  error,
}: {
  project: Project
  state: TimelineState
  disabled: boolean
  save: (v: boolean) => void
  update: (v: TimelineState) => void
  error: (v: string) => void
}) {
  const [expanded, expand] = useState(false)
  const t = state.timeline
  const asset = project.assets.find((a) => a.id === t.tracks[0]?.clips[0]?.asset_id)
  if (!asset || asset.kind !== "video") return null
  async function apply(look: Look) {
    save(true)
    error("")
    try {
      const next = await clippingSend<TimelineState>(
        project.id,
        "/template",
        { revision: state.revision, look },
        "PUT",
      )
      update(next)
    } catch (e) {
      error(e instanceof Error ? e.message : "Could not apply the template.")
    } finally {
      save(false)
    }
  }
  return (
    <details className="editor-templates" onToggle={(e) => expand(e.currentTarget.open)}>
      <summary>Production templates</summary>
      {expanded && (
        <TemplatePanel
          key={state.revision}
          canvasActive={!!t.canvas}
          project={project.id}
          asset={asset}
          assets={project.assets}
          recipe={t.production?.recipe}
          template={t.production?.key}
          width={t.background?.width ?? t.production?.width ?? 1080}
          layout={t.production?.layout}
          background={t.background}
          disabled={disabled}
          label="Apply template"
          apply={apply}
        />
      )}
    </details>
  )
}
