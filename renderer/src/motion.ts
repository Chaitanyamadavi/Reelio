import type { SceneManifest } from "./scene"

export type Easing = "linear" | "ease_in" | "ease_out" | "ease_in_out"
export type Direction = "left" | "right" | "up" | "down"
type Property = "x" | "y" | "scale" | "rotation" | "opacity"
export type Transform = Record<Property, number> & {
  width: number; height: number; anchor_x: number; anchor_y: number
}
export type MotionElement = {
  id: string
  kind: "animated_text" | "lower_third" | "title_card" | "rectangle" | "circle" | "callout" |
    "counter" | "progress_bar" | "bar_chart" | "image_overlay" | "browser_window"
  start_us: number; end_us: number; layer: number; transform: Transform
  properties: {
    text: string; subtitle: string; colour: string; background: string; accent: string
    font_family: string; font_size: number; font_weight: string; image_asset_id: string | null
    from_value: number; to_value: number; progress: number; bars: { label: string; value: number }[]
  }
  keyframes: { property: Property; offset_us: number; value: number; easing: Easing }[]
  animations: {
    kind: "fade_in" | "fade_out" | "slide" | "scale" | "rotation" | "bounce" | "spring" |
      "reveal" | "pop_in" | "mask_reveal"
    edge: "start" | "end"; duration_us: number; delay_us: number
    easing: Easing; direction: Direction; amount: number
  }[]
}

export type Transition = {
  kind: "crossfade" | "slide" | "wipe" | "fade_through_colour" | "scale" | "iris"
  direction: Direction; colour: string
  start_us: number; cut_us: number; end_us: number
  outgoing: string; incoming: string
}

export type Manifest = SceneManifest & {
  version: 1; width: number; height: number; frames: number
  numerator: number; denominator: number
  elements: MotionElement[]; transitions: Transition[]
  images: Record<string, string>
  windows: { start: number; end: number }[]
}

const properties: Property[] = ["x", "y", "scale", "rotation", "opacity"]
export const clamp = (value: number) => Math.min(1, Math.max(0, value))

export function frameTime(frame: number, numerator: number, denominator: number) {
  const scaled = BigInt(frame) * 1_000_000n * BigInt(denominator)
  const divisor = BigInt(numerator)
  return Number((2n * scaled + divisor) / (2n * divisor))
}

export function ease(t: number, easing: Easing) {
  switch (easing) {
    case "ease_in": return t * t
    case "ease_out": return 1 - (1 - t) ** 2
    case "ease_in_out": return t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2
    default: return t
  }
}

export function interpolate(element: Pick<MotionElement, "transform" | "keyframes">, property: Property, time: number) {
  let previous = { offset_us: 0, value: element.transform[property] }
  const keys = element.keyframes.filter((key) => key.property === property).sort((a, b) => a.offset_us - b.offset_us)
  for (const key of keys) {
    if (key.offset_us > time) {
      const progress = ease((time - previous.offset_us) / (key.offset_us - previous.offset_us), key.easing)
      return previous.value + (key.value - previous.value) * progress
    }
    previous = key
  }
  return previous.value
}

function bounce(t: number) {
  if (t < 1 / 2.75) return 7.5625 * t * t
  if (t < 2 / 2.75) return 7.5625 * (t - 1.5 / 2.75) ** 2 + 0.75
  if (t < 2.5 / 2.75) return 7.5625 * (t - 2.25 / 2.75) ** 2 + 0.9375
  return 7.5625 * (t - 2.625 / 2.75) ** 2 + 0.984375
}

export const vector = (direction: Direction) => ({
  left: [-1, 0], right: [1, 0], up: [0, -1], down: [0, 1],
}[direction])

export function revealInset(direction: Direction, percent: number) {
  return ({
    left: "0 " + percent + "% 0 0",
    right: "0 0 0 " + percent + "%",
    up: "0 0 " + percent + "% 0",
    down: percent + "% 0 0 0",
  })[direction]
}

export function evaluate(element: MotionElement, atUs: number) {
  const local = atUs - element.start_us
  const duration = element.end_us - element.start_us
  const transform = { ...element.transform, mask: undefined as string | undefined }
  for (const property of properties) transform[property] = interpolate(element, property, local)

  for (const animation of element.animations) {
    const starts = animation.edge === "start" ? animation.delay_us : duration - animation.delay_us - animation.duration_us
    const raw = clamp((local - starts) / animation.duration_us)
    const forward = ease(raw, animation.easing)
    const appearance = animation.edge === "start" ? forward : 1 - forward
    const distance = (1 - appearance) * animation.amount
    const [x, y] = vector(animation.direction)
    switch (animation.kind) {
      case "fade_in": transform.opacity *= forward; break
      case "fade_out": transform.opacity *= 1 - forward; break
      case "slide": transform.x += x * distance; transform.y += y * distance; break
      case "scale": transform.scale *= Math.max(.01, 1 - distance / 100); break
      case "rotation": transform.rotation += distance; break
      case "bounce": transform.y -= (1 - bounce(appearance)) * animation.amount; break
      case "spring": {
        const spring = appearance === 1 ? 1 : 1 - Math.exp(-7 * appearance) * Math.cos(13 * appearance)
        transform.scale *= Math.max(.01, 1 + (spring - 1) * animation.amount / 100)
        break
      }
      case "reveal": transform.mask = "inset(" + revealInset(animation.direction, 100 * (1 - appearance)) + ")"; break
      case "mask_reveal": transform.mask = "circle(" + (71 * appearance) + "% at center)"; break
      case "pop_in": {
        const t = appearance - 1
        transform.scale *= Math.max(.01, .7 + .3 * (1 + 2.7 * t ** 3 + 1.7 * t * t))
        transform.opacity *= appearance
        break
      }
    }
  }
  return transform
}

export function activeElements(elements: MotionElement[], time: number) {
  return elements.filter((item) => item.start_us <= time && time < item.end_us)
    .sort((a, b) => a.layer - b.layer || (a.id < b.id ? -1 : a.id === b.id ? 0 : 1))
}

export function transitionFrame(transition: Transition, time: number) {
  if (time < transition.start_us || time >= transition.end_us) return null
  const before = time < transition.cut_us
  const progress = before
    ? .5 * (time - transition.start_us) / (transition.cut_us - transition.start_us)
    : .5 * (transition.end_us - time) / (transition.end_us - transition.cut_us)
  return { before, progress, image: before ? transition.incoming : transition.outgoing }
}

export function irisMask(before: boolean, progress: number) {
  const radius = 100 * (before ? progress : 1 - progress)
  const inside = before ? "#000" : "transparent"
  const outside = before ? "transparent" : "#000"
  return `radial-gradient(circle farthest-corner, ${inside} ${radius}%, ${outside} ${radius}%)`
}
