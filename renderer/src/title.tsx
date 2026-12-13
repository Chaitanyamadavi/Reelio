import { useLayoutEffect, useRef, type ReactNode } from "react"

// Measure the natural block, including its padding, before Chromium captures the
// frame. Percentages keep the editor's responsive units and the export in sync.
export function fitTitle(box: HTMLElement, text: HTMLElement) {
  if (!box.clientWidth || !box.clientHeight) return
  function fits(percent: number) {
    text.style.fontSize = percent + "%"
    return text.scrollWidth <= box.clientWidth && text.scrollHeight <= box.clientHeight
  }
  text.style.overflowWrap = "normal"
  if (fits(100)) return
  // Keep words intact unless even a single token needs most of the card.
  if (!fits(50)) text.style.overflowWrap = "anywhere"
  let low = 1
  let high = 100
  while (low + 1 < high) {
    const mid = Math.floor((low + high) / 2)
    if (fits(mid)) low = mid
    else high = mid
  }
  text.style.fontSize = low + "%"
}

export function TitleCard({ children, background, accent, typography }: {
  children: ReactNode; background: string; accent: string; typography: string
}) {
  const box = useRef<HTMLDivElement>(null)
  const text = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const outer = box.current!
    const inner = text.current!
    const fit = () => fitTitle(outer, inner)
    fit()
    if (typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(fit)
    observer.observe(outer)
    return () => observer.disconnect()
  }, [typography])

  return <div ref={box} style={{
    width: "100%", height: "100%", display: "flex", alignItems: "center", background,
    boxSizing: "border-box", borderBottom: "0.12em solid " + accent, textAlign: "center",
  }}>
    <div ref={text} style={{
      width: "100%", minWidth: 0, boxSizing: "border-box", display: "flex",
      flexDirection: "column", gap: ".2em", padding: ".35em .65em",
    }}>{children}</div>
  </div>
}
