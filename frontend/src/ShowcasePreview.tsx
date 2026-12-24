import type { Showcase } from "@/lib/shortTemplates"
import { assetUrl } from "@/lib/projects"
import type { Size } from "@/lib/canvas"

// Mirror reelio_render.shorts.header on the outer delivery canvas.
export default function ShowcasePreview({
  show,
  project,
  source,
  canvas,
  inner,
  time,
  span,
}: {
  show: Showcase
  project: string
  source: string
  canvas: Size
  inner: Size
  time: number
  span: number
}) {
  const { width, height } = canvas
  const src = show.artwork_id
    ? assetUrl(project, show.artwork_id)
    : `/api/projects/${project}/assets/${source}/thumbnail?at_us=${show.still_us}`
  const progress = time / Math.max(1, span)
  const unit = Math.min(width, height)
  const top = (height - inner.height) / 2
  const avatar = show.avatar_id ? Math.round(unit * 0.063) : 0
  const lines = (
    [
      [show.channel, 0.052],
      [show.handle, 0.032],
      [show.headline, 0.039],
    ] as const
  )
    .filter(([text]) => text)
    .map(([text, k]) => ({ text, size: Math.min(unit * k, (width * 0.86 - avatar) / text.length) }))
  const total = lines.reduce((n, line) => n + 1.15 * line.size, 0)
  const factor = Math.min(1, (top * 0.7) / total)
  const y = top - unit * 0.028 - total * factor
  return (
    <>
      <img
        src={src}
        alt=""
        style={{
          objectFit: "cover",
          filter: `brightness(${1 - show.dim})`,
          transform: `scale(${1.035 + 0.065 * progress})`,
          transformOrigin: `${100 * progress}% center`,
        }}
      />
      <div
        style={{
          position: "absolute",
          left: "7%",
          top: (y / height) * 100 + "%",
          opacity: Math.min(1, time / 300000),
          color: "white",
          fontFamily: "DejaVu Sans, sans-serif",
          fontWeight: "bold",
          lineHeight: 1.15,
          whiteSpace: "nowrap",
        }}
      >
        {show.avatar_id && (
          <img
            src={assetUrl(project, show.avatar_id)}
            alt=""
            style={{
              position: "absolute",
              width: (avatar / width) * 100 + "cqw",
              aspectRatio: 1,
              objectFit: "cover",
            }}
          />
        )}
        {lines.map(({ text, size }, i) => (
          <div
            key={i}
            style={{
              marginLeft: (avatar * 122) / width + "cqw",
              fontSize: (size * factor * 100) / width + "cqw",
              transform: `translateY(${((unit * 2.4) / width) * Math.max(0, 1 - time / 320000)}cqw)`,
            }}
          >
            {text}
          </div>
        ))}
      </div>
    </>
  )
}
