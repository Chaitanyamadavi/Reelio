const examples = import.meta.glob<string>("@/assets/*.{mp4,webp}", { eager: true, query: "?url", import: "default" })

export function example(name: string) {
  const src = examples[`/src/assets/${name}.mp4`]
  return src ? { src, poster: examples[`/src/assets/${name === "reelio-demo" ? "demo-poster" : name}.webp`] } : undefined
}
