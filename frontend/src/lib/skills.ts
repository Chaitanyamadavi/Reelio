import { Film, Layers3, MonitorPlay, Scissors, Type, WandSparkles } from "lucide-react"

export const recipes = [
  { id: "clean-cut", icon: Scissors, color: "violet", title: "Clean Cut", description: "A focused sequence with purposeful cuts, kept close to the original footage." },
  { id: "caption-studio", icon: Type, color: "peach", title: "Caption Studio", description: "Readable, timed captions with emphasis that follows the spoken words." },
  { id: "podcast-polish", icon: Layers3, color: "blue", title: "Podcast Polish", description: "A stronger opening, clear dialogue and subtle reframing for a conversation clip." },
  { id: "cinematic-intro", icon: Film, color: "mint", title: "Cinematic Intro", description: "A deliberate opening, expressive color and a title that sets the tone." },
  { id: "product-showcase", icon: MonitorPlay, color: "lavender", title: "Product Showcase", description: "A crisp feature reveal with clean color, a concise callout and a sound accent." },
  { id: "custom", icon: WandSparkles, color: "ink", title: "Custom AI Edit", description: "Describe an outcome and let your agent choose the pacing, framing and look." },
] as const

export type Style = typeof recipes[number]["id"]
