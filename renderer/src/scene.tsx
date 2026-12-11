import type { CSSProperties, ReactNode } from "react"
import { Graphic } from "./graphic"
import { clamp, ease, interpolate, type Manifest, type MotionElement, type Transform } from "./motion"

export type Brand = {
  primary: string; secondary: string; accent: string; background: string; text: string
  logo_asset_id?: string | null
  font_family: string; radius: number; shadow: "none" | "soft" | "strong"
}

export type Layer = {
  id: string; name: string; group: string | null
  kind: "text" | "image" | "video" | "shape" | "gradient" | "motion" | "device" | "browser" | "audio"
  transform: Transform
  keyframes: MotionElement["keyframes"]
  start_us: number
  end_us: number | null
  clip: { top: number; right: number; bottom: number; left: number } | null
  asset_id: string | null
  source_start_us: number; source_end_us: number | null
  fit: "contain" | "cover" | "fill"
  text: string
  text_style: MotionElement["properties"] | null
  font_size?: number | null
  motion: MotionElement | null
  colour: string | null
  brand_colour?: "primary" | "secondary" | "accent" | null
  gradient_to: string | null
  radius: number | null
  shape: "rectangle" | "ellipse"
  device: "browser" | "laptop" | "phone" | "tablet" | "window"
  perspective: number
  border: string | null
  shadow: Brand["shadow"] | null
}

export type Scene = {
  id: string; name: string
  start_us: number; duration_us: number; content_offset_us: number; content_duration_us: number | null
  width: number; height: number
  brand: Brand | null
  background: { colour: string | null; gradient_to: string | null; brand_gradient?: "primary" | "secondary" | "accent" | null; angle: number; transparent: boolean }
  layers: Layer[]
  transition: { kind: "crossfade" | "fade" | "slide" | "wipe"; duration_us: number } | null
}

export type SceneManifest = {
  scenes?: Scene[]
  brand?: Brand | null
  videos?: Record<string, { filename: string; duration_us: number }>
}

type RenderMedia = (assetId: string, layer: Layer, scene: Scene, local: number, style: CSSProperties) => ReactNode

function Fill({ style, children }: {style?: CSSProperties; children?: ReactNode}) {
  return <div style={{position: "absolute", inset: 0, ...style}}>{children}</div>
}

const shadows = {none: undefined, soft: "0 .6em 1.5em #0007", strong: "0 1em 2.5em #000b"}
const devices = {
  browser: { size: 1, aspectRatio: undefined, header: true, base: false },
  laptop: { size: .88, aspectRatio: 16 / 10, header: false, base: true },
  phone: { size: 1, aspectRatio: 9 / 19, header: false, base: false },
  tablet: { size: 1, aspectRatio: 4 / 3, header: false, base: false },
  window: { size: .96, aspectRatio: undefined, header: true, base: false },
}

function SceneLayer({ layer, scene, brand, time, unit, renderMedia }: {
  layer: Layer; scene: Scene; brand: Brand; time: number; unit: number; renderMedia: RenderMedia
}) {
  const extent = scene.content_duration_us ?? scene.duration_us
  if (layer.kind === "audio" || time < layer.start_us || time >= (layer.end_us ?? extent)) return null
  const local = time - layer.start_us
  const { anchor_x, anchor_y, width, height } = layer.transform
  const x = interpolate(layer, "x", local)
  const y = interpolate(layer, "y", local)
  const scale = interpolate(layer, "scale", local)
  const rotation = interpolate(layer, "rotation", local)
  const opacity = interpolate(layer, "opacity", local)
  const radius = (layer.radius ?? brand.radius) * unit
  const clip = layer.clip
  const position: CSSProperties = {
    position: "absolute", left: x + "%", top: y + "%", width: width + "%", height: height + "%",
    transform: 'translate(' + -anchor_x + '%,' + -anchor_y + '%) rotate(' + rotation + 'deg) scale(' + scale + ')',
    transformOrigin: anchor_x + "% " + anchor_y + "%", opacity,
    clipPath: clip ? 'inset(' + [clip.top, clip.right, clip.bottom, clip.left].map((edge) => edge * 100 + "%").join(" ") + ')' : undefined,
  }
  const mediaStyle: CSSProperties = { width: "100%", height: "100%", objectFit: layer.fit, display: "block" }
  const media = layer.asset_id && renderMedia(layer.asset_id, layer, scene, local, mediaStyle)
  let content
  switch (layer.kind) {
    case "text": {
      const style = layer.text_style
      content = <div style={{
        display: "grid", placeItems: "center", height: "100%", textAlign: "center", whiteSpace: "pre-wrap",
        overflowWrap: "anywhere", overflow: "hidden", lineHeight: 1.15, color: style?.colour ?? brand.text,
        font: (style?.font_weight === "normal" ? "400 " : "700 ") + (layer.font_size ?? style?.font_size ?? 46) * unit + "px " + (style?.font_family ?? brand.font_family) + ", sans-serif",
      }}>{layer.text}</div>
      break
    }
    case "shape":
    case "gradient":
      content = <Fill style={{
        background: layer.kind === "gradient" ? 'linear-gradient(135deg,' + (layer.colour ?? brand[layer.brand_colour ?? "primary"]) + ',' + (layer.gradient_to ?? brand.accent) + ')' : layer.colour ?? brand[layer.brand_colour ?? "primary"],
        borderRadius: layer.shape === "ellipse" ? "50%" : radius,
      }} />
      break
    case "motion":
      if (layer.motion && local >= layer.motion.start_us && local < layer.motion.end_us) {
        content = <Graphic element={layer.motion} time={local} fontSize={layer.motion.properties.font_size * unit}
          renderImage={(id) => id && renderMedia(id, layer, scene, local, mediaStyle)} />
      }
      break
    case "device": {
      const device = devices[layer.device]
      const layerRatio = scene.width * width / (scene.height * height)
      const aspect = device.aspectRatio ?? layerRatio
      const screenWidth = 100 * device.size * Math.min(1, aspect / layerRatio)
      const screenHeight = 100 * device.size * Math.min(1, layerRatio / aspect)
      const frameColour = layer.colour ?? brand.secondary
      const slim = layer.device === "phone" || layer.device === "tablet" || layer.device === "laptop"
      const bezel = (slim ? 9 : 3) * unit
      content = <Fill style={{display: "flex", alignItems: "center", justifyContent: "center",
        perspective: 1000 * unit, fontSize: 24 * unit}}>
        <div style={{
          position: "relative", display: "flex", justifyContent: "center",
          width: screenWidth + "%", height: screenHeight + "%", minWidth: 0, minHeight: 0,
          transform: 'rotateY(' + layer.perspective + 'deg)', borderRadius: radius,
          boxShadow: shadows[layer.shadow ?? brand.shadow],
        }}>
          <div style={{width: "100%", height: "100%", borderRadius: radius, overflow: "hidden",
            border: bezel + "px solid " + (layer.border ?? frameColour), background: frameColour,
            display: "flex", flexDirection: "column", boxSizing: "border-box"}}>
            {device.header && <div style={{height: 22 * unit, flexShrink: 0, display: "flex", alignItems: "center", gap: 5 * unit, paddingLeft: 10 * unit}}>
              {[0, 1, 2].map((dot) => <span key={dot} style={{width: 6 * unit, height: 6 * unit, borderRadius: "50%", background: brand.accent, opacity: 1 - dot * .22}} />)}
            </div>}
            <div style={{minHeight: 0, flex: 1, background: brand.background}}>{media}</div>
          </div>
          {device.base && <div style={{position: "absolute", top: "98%", width: "114%", height: "7%", background: frameColour, borderRadius: '0 0 ' + radius + 'px ' + radius + 'px'}} />}
        </div>
      </Fill>
      break
    }
    default:
      content = media
  }
  return <div style={position}>{content}</div>
}

function SceneFrame({ scene, manifest, time, style, renderMedia }: {scene: Scene; manifest: Manifest; time: number; style?: CSSProperties; renderMedia: RenderMedia}) {
  const brand = scene.brand ?? manifest.brand
  if (!brand) return null
  const scale = Math.min(manifest.width / scene.width, manifest.height / scene.height)
  const width = scene.width * scale
  const height = scene.height * scale
  const { transparent, colour, gradient_to, brand_gradient, angle } = scene.background
  const solid = colour ?? brand.background
  const gradient = gradient_to ?? (brand_gradient && brand[brand_gradient])
  const background = transparent ? undefined : gradient ? 'linear-gradient(' + angle + 'deg,' + solid + ',' + gradient + ')' : solid
  return <Fill style={{ background: transparent ? undefined : solid, ...style }}>
    <div style={{ position: "absolute", width, height, left: (manifest.width - width) / 2,
      top: (manifest.height - height) / 2, background, overflow: "hidden" }}>
      {scene.layers.map((layer) => <SceneLayer key={layer.id} layer={layer} scene={scene}
        brand={brand} time={scene.content_offset_us + time} unit={height / 720} renderMedia={renderMedia} />)}
    </div>
  </Fill>
}

export function SceneComposition({ manifest, time, renderMedia }: {manifest: Manifest; time: number; renderMedia: RenderMedia}) {
  const scenes = manifest.scenes ?? []
  const index = scenes.findIndex((scene) => scene.start_us <= time && time < scene.start_us + scene.duration_us)
  if (index < 0) return null
  const scene = scenes[index]
  const local = time - scene.start_us
  const transition = scene.transition
  if (!transition || local >= transition.duration_us) return <SceneFrame scene={scene} manifest={manifest} time={local} renderMedia={renderMedia} />
  const outgoing = scenes[index - 1]
  const progress = ease(clamp(local / transition.duration_us), "ease_in_out")
  const style: CSSProperties = {}
  if (transition.kind === "wipe") style.clipPath = 'inset(0 ' + (1 - progress) * 100 + '% 0 0)'
  else if (transition.kind === "slide") style.transform = 'translateX(' + (1 - progress) * 100 + '%)'
  else style.opacity = progress
  return <>
    {transition.kind !== "fade" && outgoing && outgoing.start_us + outgoing.duration_us === scene.start_us &&
      <SceneFrame scene={outgoing} manifest={manifest} time={outgoing.duration_us - 1} renderMedia={renderMedia} />}
    <SceneFrame scene={scene} manifest={manifest} time={local} style={style} renderMedia={renderMedia} />
  </>
}
