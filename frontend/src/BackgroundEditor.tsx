import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { modes, presets, type Background, type Preset } from "@/lib/background"
import { backgroundPresets } from "@/lib/visual"
import type { MediaAsset } from "@/lib/projects"

type Props = {
  canvas?: boolean
  compact?: boolean
  value?: Background
  assets: MediaAsset[]
  disabled: boolean
  change: (value: Background | null) => void
}
type Slider = Exclude<keyof Background,"still_us" | "mode" | "width" | "asset_id" | "color" | "color_end" | "border_color">

export default function BackgroundEditor({canvas,compact,value,assets,disabled,change}: Props) {
  const [catalog, setCatalog] = useState<Record<Preset,Background>>()
  const [error, fail] = useState("")
  const [wanted, want] = useState<"image" | "video">()
  useEffect(() => {
    if (compact) return
    const controller = new AbortController()
    backgroundPresets(controller.signal).then(setCatalog).catch(e => {
      if (!controller.signal.aborted) fail(e.message)
    })
    return () => controller.abort()
  }, [compact])

  function patch(changes: Partial<Background>) {
    if (value) change({...value,...changes})
  }
  function slider(field: Slider, title: string, min=0, max=100, factor=100) {
    if (!value) return
    const number = Math.round(value[field] * factor)
    return <label className="bg-slider">{title}<span>{factor === 1000 ? number / 10 : number}{factor > 1 ? "%" : ""}</span>
      <input type="range" aria-label={title} min={min} max={max} value={number}
        onChange={e => patch({[field]:+e.target.value/factor})}/>
    </label>
  }

  function switchMode(mode: Background["mode"]) {
    want(undefined)
    if (mode==="still") {
      const source=assets.find(a=>a.kind==="video")
      if (source) patch({mode,asset_id:source.id,still_us:0,blur:0})
      return
    }
    const media = mode === "image" || mode === "video"
    const asset = media && (assets.findLast(item => item.kind === mode))
    if (media && !asset) return want(mode)
    patch({mode, asset_id:asset ? asset.id : null, blur:mode === "blur" && !value?.blur ? 55 : value?.blur})
  }
  const mode = wanted ?? value?.mode
  const colors = mode === "solid" || mode === "gradient"
  return <fieldset className="portrait-panel" disabled={disabled}>
    {!compact && <>
    <h2>Background</h2>
    <p>Use Fit to see the background. Set the aspect ratio and resolution above the preview.</p>
    {error && <p role="alert">{error}</p>}
    <div className="flex flex-wrap gap-1.5">
      <Button size="sm" variant="outline" disabled={!catalog} onClick={()=>{want(undefined);change({...catalog!["classic-blur"],mode:"solid",color:"#000000",width:value?.width??1080})}}>Black</Button>
      {Object.entries(presets).map(([id,label]) => <Button key={id} size="sm" variant="outline" disabled={!catalog}
        onClick={() => {want(undefined); change({...catalog![id as Preset],width:value?.width ?? 1080})}}>{label}</Button>)}
    </div>
    </>}
    {value && <>
      {!compact && <>
      {!canvas&&<label>Export resolution<select value={value.width} onChange={e => patch({width:+e.target.value as 720 | 1080})}>
        <option value="720">720 × 1280</option><option value="1080">1080 × 1920</option>
      </select></label>}
      <label>Background type<select value={mode} onChange={e => switchMode(e.target.value as Background["mode"])}>
        {Object.entries(modes).map(([id,label]) => <option key={id} value={id}>{label}</option>)}
      </select></label>
      {(mode === "video" || mode === "image") && <label>Background media
        <select value={wanted ? "" : value.asset_id ?? ""} onChange={e => {want(undefined);patch({mode,asset_id:e.target.value})}}>
          <option disabled value="">Choose from Media library</option>
          {assets.filter(a => a.kind === mode).map(a => <option key={a.id} value={a.id}>{a.filename}</option>)}
        </select>
        <small>Use Import media in the library to add a {mode}. {mode === "video" && "Plays muted and loops on the timeline clock."}</small>
      </label>}
      </>}
      {mode==="still" && <label>Standstill frame (seconds)<input type="number" min={0} max={Math.max(0,((assets.find(a=>a.id===value.asset_id)?.duration_us ?? 1)-1)/1e6)} step={.1} value={(value.still_us??0)/1e6} onChange={e=>patch({still_us:Math.round(+e.target.value*1e6)})}/></label>}
      {!wanted && <>
        {colors ? <div className="flex gap-4">
          <label>Color<input type="color" value={value.color} onChange={e=>patch({color:e.target.value})}/></label>
          {mode === "gradient" && <label>End color<input type="color" value={value.color_end} onChange={e=>patch({color_end:e.target.value})}/></label>}
        </div> : <>
          {mode !== "fill" && slider("blur","Gaussian blur",0,100,1)}
          {slider("zoom","Background zoom",100,300)}
          <div className="bg-pair">{slider("x","Background X")}{slider("y","Background Y")}</div>
        </>}
        {slider("opacity","Opacity")}
        <div className="bg-pair">{slider("brightness","Brightness",0,200)}{slider("saturation","Saturation",0,200)}</div>
      </>}
      <h3>Foreground</h3>
      {slider("scale","Foreground scale",25,100)}
      <div className="bg-pair">{slider("foreground_x","Foreground X")}{slider("foreground_y","Foreground Y")}</div>
      <small>Reduce the scale to leave room to reposition a full-width or full-height picture.</small>
      {slider("contrast","Contrast",50,150)}
      {slider("radius","Corner radius",0,200,1000)}
      {slider("border","Border width",0,35,1000)}
      {value.border>0 && <label>Border color<input type="color" value={value.border_color} onChange={e=>patch({border_color:e.target.value})}/></label>}
      {slider("shadow","Shadow")}
      {!compact && <Button size="sm" variant="outline" onClick={() => {want(undefined);change(null)}}>Remove background</Button>}
    </>}
  </fieldset>
}
