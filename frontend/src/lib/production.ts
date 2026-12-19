export const roles = {
  planning: "Production planning", media: "Media analysis", story: "Story and screenplay",
  editing: "Video editing", audio: "Audio design", visual: "Visual composition",
  quality: "Quality evaluation", publishing: "Publishing preparation",
}
export type Role = keyof typeof roles
