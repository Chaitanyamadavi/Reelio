import type { Timeline } from "./projects"
import type { Accent, Animation, TextStyle } from "./typography"
export type Cue = NonNullable<Timeline["text"]>[number]
export type Punch = { offset_us: number; zoom: number; attack_ms: number }
export type Change = { styles: Record<string, TextStyle>; punch?: Punch; addition?: Cue }
export type Direction = {
  colour?: string | null
  bold?: boolean | null
  emphasis?: string | null
  emphasis_colour?: string | null
  animation?: Animation | null
  punch_seconds?: number | null
}
export const colors: Record<string, string> = {
  white: "#FFFFFF",
  cyan: "#00FFFF",
  green: "#00FF66",
  yellow: "#FFDF38",
  pink: "#FF57AC",
  red: "#FF384B",
  blue: "#3399FF",
  orange: "#FF9736",
  black: "#000000",
}
export const animations: Animation[] = ["none", "fade", "pop", "slide", "reveal"]
export function tokens(cue: Cue) {
  return cue.words?.length ? cue.words.map((w) => w.text) : cue.text.trim().split(/\s+/)
}
export const normalize = (text: string) => text.toLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "")
export function localDirection(input: string, peak: number, cues: Cue[]): Direction {
  const words = input.match(/(?:highlight|emphasize|accent)\s+["“']?([\p{L}\p{N}'-]+)/iu)
  const split = words?.index ?? input.length
  function color(s: string) {
    const value = s
      .toLowerCase()
      .match(/#[a-f0-9]{6}|\b(?:white|cyan|green|yellow|pink|red|blue|orange|black)\b/)?.[0]
    return value && (colors[value] ?? value)
  }
  const suggestion = cues.flatMap(tokens).sort((a, b) => b.length - a.length)[0]
  const time = input.match(/(?:at|around)\s+(\d+(?:\.\d+)?)\s*s/i)
  return {
    colour: color(input.slice(0, split)),
    bold: /\bbold\b/i.test(input) ? true : undefined,
    emphasis: /suggest|choose|pick|key words/i.test(input) ? suggestion : words?.[1],
    emphasis_colour: color(input.slice(split)),
    animation: animations.find((a) => new RegExp("\\b" + a + "\\b", "i").test(input)),
    punch_seconds: /punch|zoom|push.in/i.test(input) ? (time ? Number(time[1]) : peak) : undefined,
  }
}
export function direct(cues: Cue[], direction: Direction): Change {
  const styles: Change["styles"] = {}
  let matched = false
  const { colour, bold, emphasis, animation, punch_seconds } = direction
  for (const cue of cues) {
    const style = { ...cue.style }
    if (colour) style.colour = colour
    if (bold != null) style.font_weight = bold ? "bold" : "normal"
    if (animation && !emphasis) style.animation = animation
    if (emphasis) {
      tokens(cue).forEach((word, index) => {
        if (!normalize(word) || normalize(word) !== normalize(emphasis)) return
        matched = true
        const accent: Accent = {
          index,
          colour: direction.emphasis_colour || style.accent,
          scale: 132,
          glow: 3,
          animation: animation ?? "pop",
          duration_ms: 180,
        }
        style.accents = [...(style.accents ?? []).filter((a) => a.index !== index), accent]
      })
    }
    if (JSON.stringify(style) !== JSON.stringify(cue.style)) styles[cue.id] = style
  }
  if (emphasis && !matched)
    throw new Error("No matching caption for “" + emphasis + "”. Add or correct a cue first.")
  const punch =
    punch_seconds != null
      ? { offset_us: Math.round(punch_seconds * 1e6), attack_ms: 120, zoom: 1.32 }
      : undefined
  if (!punch && !Object.keys(styles).length)
    throw new Error(
      "Try a new caption color, word emphasis or punch-in. Add a timed cue first if captions are missing.",
    )
  return { styles, punch }
}
