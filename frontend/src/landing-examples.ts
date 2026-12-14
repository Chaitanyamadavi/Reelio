// Only explicitly approved clips belong here. Import their local URLs individually.
// Historical fixtures in assets/ are never discovered or shipped automatically.
export type GalleryMedia = {
  kind: "reference" | "render"
  src: string
  poster?: string
  credit: string
}

const media: Partial<Record<string, GalleryMedia>> = {}

export function example(id: string) {
  return media[id]
}
