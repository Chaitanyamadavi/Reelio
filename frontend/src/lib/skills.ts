import { Film, Layers3, MonitorPlay, Scissors, Type, WandSparkles } from "lucide-react"

export const recipes = [
  { id: "clean-cut", title: "Clean Cut", description: "Find and remove long pauses from the source audio.", icon: Scissors, color: "violet", sample: "Keep the good parts." },
  { id: "caption-studio", title: "Caption Studio", description: "Turn speech into timed, styled captions.", icon: Type, color: "peach", sample: "Word for word." },
  { id: "podcast-polish", title: "Podcast Polish", description: "Combine clean cuts, captions and an opening graphic.", icon: Layers3, color: "blue", sample: "Ready for the mic." },
  { id: "cinematic-intro", title: "Cinematic Intro", description: "Open with an animated title and your own accent color.", icon: Film, color: "mint", sample: "First impressions." },
  { id: "product-showcase", title: "Product Showcase", description: "Pair an imported still with a feature callout.", icon: MonitorPlay, color: "lavender", sample: "In the spotlight." },
  { id: "custom", title: "Custom AI Edit", description: "Brief Claude Code or Codex and review the edit in Reelio.", icon: WandSparkles, color: "ink", sample: "Your direction." },
] as const
