import { Button } from "@/components/ui/button"
import type { Short } from "@/lib/clipping"
import { formatTimestamp } from "@/lib/time"

const second = 1_000_000

export default function ShortDuration({
  short,
  start,
  end,
  sourceLength,
  disabled,
  step,
}: {
  short: Short
  start: number
  end: number
  sourceLength?: number | null
  disabled: boolean
  step: (edge: "start" | "end", seconds: 1 | -1) => void
}) {
  const footage = short.footage_us ?? short.duration_us ?? end - start
  const minimum = short.minimum_us ?? 0
  const canTrim = footage - second >= Math.max(1, minimum)
  const limit = minimum ? `Keep at least ${minimum / second} s of footage` : "Keep some footage in the short"
  return (
    <div className="short-duration" role="group" aria-label="Adjust short duration">
      {(["start", "end"] as const).map((edge) => {
        const first = edge === "start"
        const canAdd = first ? start >= second : sourceLength != null && sourceLength - end >= second
        const add = `Add 1 second to the ${edge}`
        const trim = `Remove 1 second from the ${edge}`
        return (
          <div key={edge} className="duration-edge">
            <span>
              {first ? "Start" : "End"} <time>{formatTimestamp(first ? start : end)}</time>
            </span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={disabled || !canTrim}
              aria-label={trim}
              title={canTrim ? trim : limit}
              onClick={() => step(edge, -1)}
            >
              −1s
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={disabled || !canAdd}
              aria-label={add}
              title={canAdd ? add : `No full second available at the ${edge}`}
              onClick={() => step(edge, 1)}
            >
              +1s
            </Button>
          </div>
        )
      })}
      {!canTrim && <small>{limit}</small>}
    </div>
  )
}
