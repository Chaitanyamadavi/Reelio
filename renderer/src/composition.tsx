import type { CSSProperties } from "react"
import { Graphic } from "./graphic"
import { AbsoluteFill, Composition, Img, registerRoot, staticFile, useCurrentFrame } from "remotion"
import {
  activeElements, frameTime, revealInset, transitionFrame, vector,
  type Manifest, type Transition,
} from "./motion"

function CutTransition({ item, time }: { item: Transition; time: number }) {
  const frame = transitionFrame(item, time)
  if (!frame) return null
  const { before, progress, image } = frame
  if (item.kind === "fade_through_colour") return <AbsoluteFill style={{ background: item.colour, opacity: 2 * progress }} />
  const direction = before ? item.direction : ({ left: "right", right: "left", up: "down", down: "up" } as const)[item.direction]
  const [x, y] = vector(direction)
  const style: CSSProperties = { width: "100%", height: "100%", position: "absolute", objectFit: "fill" }
  if (item.kind === "slide") style.transform = "translate(" + x * 100 * (1 - progress) + "%," + y * 100 * (1 - progress) + "%)"
  else if (item.kind === "wipe") style.clipPath = "inset(" + revealInset(direction, 100 * (1 - progress)) + ")"
  else if (item.kind === "scale") {
    style.transform = "scale(" + (.7 + .6 * progress) + ")"
    style.opacity = progress
  } else style.opacity = progress
  return <Img src={staticFile(image)} style={style} />
}

function Scene({ manifest }: { manifest: Manifest }) {
  const time = frameTime(useCurrentFrame(), manifest.numerator, manifest.denominator)
  return <AbsoluteFill style={{ overflow: "hidden" }}>
    {manifest.transitions.map((item) => <CutTransition key={item.cut_us} item={item} time={time} />)}
    {activeElements(manifest.elements, time).map((element) => <Graphic key={element.id} element={element} time={time} fontSize={element.properties.font_size * manifest.height / 720} renderImage={(assetId) => {
      const image = assetId && manifest.images[assetId]
      if (!image) throw new Error("An imported motion image is missing.")
      return <Img src={staticFile(image)} style={{ height: "100%", width: "100%", objectFit: "contain" }} />
    }}/>)}
  </AbsoluteFill>
}

const empty: Manifest = {
  version: 1, width: 640, height: 360, frames: 1, numerator: 30, denominator: 1,
  elements: [], transitions: [], images: {}, windows: [],
}
function Root() {
  return <Composition id="ReelioMotion" component={Scene} width={640} height={360} fps={30}
    durationInFrames={1} defaultProps={{ manifest: empty }}
    calculateMetadata={({ props }) => ({
      width: props.manifest.width, height: props.manifest.height,
      fps: Math.max(1, Math.round(props.manifest.numerator / props.manifest.denominator)),
      durationInFrames: props.manifest.frames,
    })} />
}
registerRoot(Root)
