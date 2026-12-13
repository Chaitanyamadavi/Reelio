import { TitleCard } from "./title"
import type { CSSProperties, ReactNode } from "react"
import { clamp, evaluate, type MotionElement } from "./motion"

export function Graphic({ element, time, fontSize, renderImage }: {
  element: MotionElement; time: number; fontSize: number | string;
  renderImage: (assetId: string | null) => ReactNode;
}) {
  const state = evaluate(element, time)
  const props = element.properties
  const progress = clamp((time - element.start_us) / (element.end_us - element.start_us))
  const position: CSSProperties = {
    position: "absolute", left: state.x + "%", top: state.y + "%", width: state.width + "%", height: state.height + "%",
    transform: "translate(" + -state.anchor_x + "%," + -state.anchor_y + "%) rotate(" + state.rotation + "deg) scale(" + state.scale + ")",
    transformOrigin: state.anchor_x + "% " + state.anchor_y + "%",
    opacity: state.opacity, clipPath: state.mask, color: props.colour,
    fontFamily: props.font_family + ", sans-serif", fontSize,
    fontWeight: props.font_weight === "bold" ? 700 : 400, overflow: "hidden", boxSizing: "border-box",
    overflowWrap: "anywhere", whiteSpace: "pre-line", lineHeight: "normal",
  }
  const card: CSSProperties = {
    width: "100%", height: "100%", boxSizing: "border-box", background: props.background,
    display: "flex", flexDirection: "column", justifyContent: "center", gap: "0.2em", padding: "0.35em 0.65em",
  }
  const text = <><span>{props.text}</span>{props.subtitle && <small style={{ opacity: .85, fontWeight: 400 }}>{props.subtitle}</small>}</>
  let content
  switch (element.kind) {
    case "rectangle":
    case "circle":
      content = <svg width="100%" height="100%" viewBox="0 0 100 100" preserveAspectRatio="none">
        {element.kind === "rectangle" ? <rect width="100" height="100" rx="5" fill={props.background} /> :
          <ellipse cx="50" cy="50" rx="50" ry="50" fill={props.background} />}
      </svg>
      break
    case "image_overlay": {
      content = renderImage(props.image_asset_id)
      break
    }
    case "lower_third":
      content = <div style={{ ...card, borderLeft: "0.18em solid " + props.accent }}>{text}</div>
      break
    case "callout":
      content = <div style={{ ...card, border: "0.08em solid " + props.accent, borderRadius: ".25em" }}>{text}</div>
      break
    case "title_card":
      content = <TitleCard background={props.background} accent={props.accent}
        typography={JSON.stringify([props.text, props.subtitle, props.font_family, props.font_weight, fontSize, state.width, state.height])}>
        {text}
      </TitleCard>
      break
    case "counter":
      content = <div style={{ ...card, textAlign: "center" }}>
        <span style={{ color: props.accent }}>{Math.round(props.from_value + (props.to_value - props.from_value) * progress)}</span>
        {props.text && <small>{props.text}</small>}
      </div>
      break
    case "progress_bar":
      content = <div style={{ ...card, padding: 0, justifyContent: "end" }}>
        {props.text && <small style={{ padding: "0 .35em" }}>{props.text}</small>}
        <svg width="100%" height={props.text ? "40%" : "100%"} viewBox="0 0 100 10" preserveAspectRatio="none">
          <rect width={props.progress * progress} height="10" fill={props.accent} />
        </svg>
      </div>
      break
    case "bar_chart": {
      const maximum = Math.max(1, ...props.bars.map(({ value }) => value))
      const width = 100 / props.bars.length
      content = <div style={card}>
        {props.text && <small>{props.text}</small>}
        <svg width="100%" height="84%" viewBox="0 0 100 60" preserveAspectRatio="none">
          {props.bars.map((bar, index) => {
            const height = 47 * bar.value / maximum * progress
            return <g key={index}>
              <rect x={index * width + 1} y={49 - height} width={Math.max(1, width - 2)} height={height} fill={props.accent} />
              <text x={(index + .5) * width} y="57" textAnchor="middle" fontSize={Math.min(5, width / 3)} fill={props.colour}>{bar.label}</text>
            </g>
          })}
        </svg>
      </div>
      break
    }
    case "browser_window":
      content = <div style={{ ...card, padding: 0, borderRadius: ".25em", overflow: "hidden" }}>
        <svg width="100%" height="15%" viewBox="0 0 100 10" preserveAspectRatio="none" style={{ background: props.accent }}>
          {[4, 8, 12].map((x) => <circle key={x} cx={x} cy="5" r="1.2" fill={props.background} />)}
        </svg>
        <div style={{ ...card, textAlign: "center" }}>{text}</div>
      </div>
      break
    default:
      content = <div style={{ ...card, background: "transparent", padding: 0, textAlign: "center" }}>{text}</div>
  }
  return <div style={position}>{content}</div>
}
