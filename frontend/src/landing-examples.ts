import clean_podcast from "./assets/clean-podcast.mp4"
import clean_podcast_poster from "./assets/clean-podcast.webp"
import dynamic_podcast from "./assets/dynamic-podcast.mp4"
import dynamic_podcast_poster from "./assets/dynamic-podcast.webp"
import gaming_highlights from "./assets/gaming-highlights.mp4"
import gaming_highlights_poster from "./assets/gaming-highlights.webp"
import educational_short from "./assets/educational-short.mp4"
import educational_short_poster from "./assets/educational-short.webp"
import interview_highlights from "./assets/interview-highlights.mp4"
import interview_highlights_poster from "./assets/interview-highlights.webp"
import cinematic_story from "./assets/cinematic-story.mp4"
import cinematic_story_poster from "./assets/cinematic-story.webp"
import minimal_talking_head from "./assets/minimal-talking-head.mp4"
import minimal_talking_head_poster from "./assets/minimal-talking-head.webp"
import product_highlights from "./assets/product-highlights.mp4"
import product_highlights_poster from "./assets/product-highlights.webp"
import kinetic_caption_reel from "./assets/kinetic-caption-reel.mp4"
import kinetic_caption_reel_poster from "./assets/kinetic-caption-reel.webp"
import creator_process_reel from "./assets/creator-process-reel.mp4"
import creator_process_reel_poster from "./assets/creator-process-reel.webp"
import rapid_product_reel from "./assets/rapid-product-reel.mp4"
import rapid_product_reel_poster from "./assets/rapid-product-reel.webp"
import micro_story_reel from "./assets/micro-story-reel.mp4"
import micro_story_reel_poster from "./assets/micro-story-reel.webp"
import recap_montage from "./assets/recap-montage.mp4"
import recap_montage_poster from "./assets/recap-montage.webp"

// Only explicitly approved clips belong here. Import their local URLs individually.
// These original renders are documented in assets/NOTICE.md.
export type GalleryMedia = {
  kind: "reference" | "render"
  src: string
  poster?: string
  credit: string
}

const media: Partial<Record<string, GalleryMedia>> = {
  "clean-podcast": { kind:"render", credit:"Reelio · Fold Lamp", src:clean_podcast, poster:clean_podcast_poster },
  "dynamic-podcast": { kind:"render", credit:"Reelio · Fold Lamp", src:dynamic_podcast, poster:dynamic_podcast_poster },
  "gaming-highlights": { kind:"render", credit:"Reelio · Fold Lamp", src:gaming_highlights, poster:gaming_highlights_poster },
  "educational-short": { kind:"render", credit:"Reelio · Fold Lamp", src:educational_short, poster:educational_short_poster },
  "interview-highlights": { kind:"render", credit:"Reelio · Fold Lamp", src:interview_highlights, poster:interview_highlights_poster },
  "cinematic-story": { kind:"render", credit:"Reelio · Fold Lamp", src:cinematic_story, poster:cinematic_story_poster },
  "minimal-talking-head": { kind:"render", credit:"Reelio · Fold Lamp", src:minimal_talking_head, poster:minimal_talking_head_poster },
  "product-highlights": { kind:"render", credit:"Reelio · Fold Lamp", src:product_highlights, poster:product_highlights_poster },
  "kinetic-caption-reel": { kind:"render", credit:"Reelio · Fold Lamp", src:kinetic_caption_reel, poster:kinetic_caption_reel_poster },
  "creator-process-reel": { kind:"render", credit:"Reelio · Fold Lamp", src:creator_process_reel, poster:creator_process_reel_poster },
  "rapid-product-reel": { kind:"render", credit:"Reelio · Fold Lamp", src:rapid_product_reel, poster:rapid_product_reel_poster },
  "micro-story-reel": { kind:"render", credit:"Reelio · Fold Lamp", src:micro_story_reel, poster:micro_story_reel_poster },
  "recap-montage": { kind:"render", credit:"Reelio · Fold Lamp", src:recap_montage, poster:recap_montage_poster },
}

export function example(id: string) {
  return media[id]
}
