import { useEffect, useEffectEvent, useRef, useState } from "react"
import {CanvasBar} from "@/CanvasBar"
import {centered,type Canvas} from "@/lib/canvas"
import { ArrowLeft, ArrowUpFromLine, Check, Shuffle } from "lucide-react"
import { Button } from "@/components/ui/button"
import { importAsset, type MediaAsset } from "@/lib/projects"
import { clippingSend, transcriptCues, uploadLongRecording } from "@/lib/clipping"
import { describe, prepareSource, type RankingMode, type Source, type Treatment } from "@/lib/shorts"
import { TemplateVideo } from "@/ReadyTemplates"
import { LookOptions } from "@/ProductionControls"
import { useLibrary } from "./lib/templateLibrary"
import { libraryRecipe,templateKey, byId, initialLook, incomplete, groups, type Look, type Starter, categories, treatment, type Branding, type ShortOptions, type Template } from "@/lib/shortTemplates"
import ShortCategories from "@/ShortCategories"
import { ExistingVideo } from "@/ExistingVideo"

const presetKey = "reelio:shorts:branding"
const defaults = { channel: "My Channel", handle: "", headline: "" }
function loadBrand(): Branding {
  try {
    return JSON.parse(localStorage.getItem(presetKey) ?? "null") ?? defaults
  } catch {
    return defaults
  }
}

function thumbnail(project: string, asset: MediaAsset, at: number) {
  return `/api/projects/${project}/assets/${asset.id}/thumbnail?at_us=${at}`
}

type Ready = { project: string; asset: MediaAsset }
async function attachSubtitles({ project, asset }: Ready, subs: File, signal: AbortSignal) {
  if (subs.size > 16 * 1024 * 1024) throw new Error("Choose a transcript up to 16 MiB.")
  await clippingSend(
    project,
    "/inputs/transcript",
    { asset_id: asset.id, cues: transcriptCues(subs.name, await subs.text()) },
    "PUT",
    signal,
  )
}

type Props = {
  starter?:Starter
  start: (source: Ready, mode: RankingMode, target: number, style: Treatment) => void
  category?: string
  choose: (category: string) => void
}

export default function ShortSetup({ start, category, choose,starter }: Props) {
  const input = useRef<HTMLInputElement>(null)
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => active.current?.abort(), [])
  const [dragging, drag] = useState(false)
  const [source, setSource] = useState<Ready>()
  const library=useLibrary(!!source)
  const [progress, report] = useState("")
  const [error, fail] = useState("")
  const [partial, resume] = useState<Source>()
  const [mode, setMode] = useState<RankingMode>(category === "Podcast" ? "dialogue" : "visual_first")
  const [target, setTarget] = useState(10)
  const [camera, setCamera] = useState("auto")
  const [minSeconds, setMin] = useState(15)
  const [maxSeconds, setMax] = useState(60)
  const [pacing, setPacing] = useState<ShortOptions["pacing"]>("off")
  const [captions, setCaptions] = useState<ShortOptions["captions"]>("saved")
  const [skipRejected, setSkip] = useState(true)
  const [whole,setWhole]=useState(starter && "whole" in starter ? starter.whole : !!starter)
  const [group,setGroup]=useState(category)
  const [canvas,setCanvas]=useState<Canvas>()
  const [look,change]=useState<Look>({})
  const [template, pick]=useState<Template>(starter?.template??categories[category??""]?.[0]??byId["classic-blur"])
  function select(t:Template,asset=source?.asset){
    pick(t)
    if(asset){
      const next=initialLook(t,asset,look.width??(starter && "width" in starter ? starter.width??720 : starter?1080:720))
      change({...next,recipe:next.recipe??(asset.id===source?.asset?.id&&!look.recipe?.origin ? look.recipe:undefined)})
    }
  }
  const startImport=useEffectEvent(()=>{if(starter)load(starter)})
  useEffect(()=>{
    if(!starter)return
    const timer=setTimeout(startImport,0)
    return ()=>clearTimeout(timer)
  },[starter])
  const [brand, update] = useState<Branding>(loadBrand)
  const [saved, save] = useState(false)
  const [still, setStill] = useState(0)
  // Debounce source seeks so a slider gesture does not launch a decoder for every pixel.
  const [sample, setSample] = useState(still)
  useEffect(() => {
    const timer = setTimeout(() => setSample(still), 180)
    return () => clearTimeout(timer)
  }, [still])
  const [dim, setDim] = useState(0.48)
  const [size, resize] = useState(0.94)
  const [art, setArt] = useState<{ file: File; url: string }>()
  const [face, setFace] = useState<MediaAsset>()
  const [subs, setSubs] = useState<File>()
  const [two, setTwo] = useState(false)
  useEffect(
    () => () => {
      if (art) URL.revokeObjectURL(art.url)
    },
    [art],
  )
  async function run(label: string, work: (signal: AbortSignal) => Promise<void>) {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    fail("")
    report(label)
    try {
      await work(controller.signal)
    } catch (error) {
      fail(controller.signal.aborted ? "Cancelled." : describe(error))
    } finally {
      active.current = null
      report("")
    }
  }

  function load(next: Source) {
    void run("Opening video", async (signal) => {
      const video = await prepareSource(
        next,
        signal,
        (stage, p) => report(stage + (p != null ? ` · ${p}%` : "")),
        resume,
      )
      const r=video.asset.resolution
      const horizontal=r && r.width>r.height
      select(starter?.template??(horizontal?byId["classic-blur"]:template),video.asset)
      if (r || starter) setCamera("")
      if (video.asset.duration_us && video.asset.duration_us<15e6) setWhole(true)
      setSource(video)
      resume(undefined)
      const at = Math.floor((video.asset.duration_us ?? 0) * 0.35)
      setStill(at)
      setSample(at)
      if(starter && "file" in starter && starter.auto && starter.template.saved){
        if (starter.subtitles) await attachSubtitles(video, starter.subtitles, signal)
        signal.throwIfAborted()
        start(video,"auto",1,treatment(starter.template,"",undefined,undefined,{
          canvas,whole:true,recipe:libraryRecipe(starter.template.saved),width:720,window:{min_seconds:15,max_seconds:60},
          pacing:"off",captions:"saved",skipRejected:true,
        }))
      }
    })
  }

  function files(list: FileList | null) {
    const file = list?.[0]
    if (
      !file ||
      list?.length !== 1 ||
      !file.size ||
      !(file.type.startsWith("video/") || /\.(mp4|m4v|mov|mkv|webm)$/i.test(file.name))
    ) {
      fail("Choose one non-empty video file, such as MP4, MOV or WebM.")
      return
    }
    load({ file })
  }

  if (!category) return <ShortCategories choose={choose} />
  const collection = group==="My templates"?library.templates:categories[group!]??[]
  const options = template.id==="classic-blur" && !collection.includes(template)
    ? [template,...collection] : collection
  const showcase = template.composition === "showcase"
  const duration = source?.asset.duration_us ?? 0
  const compatible = (t: Template) =>
    (t.composition !== "showcase" || !!brand.channel.trim()) &&
    (t.composition !== "facecam" || !!face) &&
    (t.composition !== "split" || two)
  const choices = options.filter(compatible)
  const notice = (
    <>
      {progress && (
        <p role="status">
          {progress}{" "}
          <Button size="sm" variant="outline" onClick={() => active.current?.abort()}>
            Cancel
          </Button>
        </p>
      )}
      {error && <p role="alert">{error}</p>}
    </>
  )

  function generate({ project, asset }: Ready) {
    void run("Preparing template", async (signal) => {
      if (subs) await attachSubtitles({ project, asset }, subs, signal)
      const { channel, handle, headline, avatar } = brand
      let avatar_id
      if (showcase && avatar) {
        const bytes = Uint8Array.from(atob(avatar.split(",")[1]), (c) => c.charCodeAt(0))
        avatar_id = (await importAsset(project, new File([bytes], "avatar.png"), signal)).id
      }
      const show = showcase
        ? {
            channel: channel.trim(),
            handle: handle.trim(),
            headline: headline.trim(),
            avatar_id,
            dim,
            window: size,
            still_us: still,
            artwork_id: art ? (await importAsset(project, art.file, signal)).id : undefined,
          }
        : undefined
      signal.throwIfAborted()
      start(
        { project, asset },
        mode,
        target,
        treatment(
          template,
          template.composition || look.background || look.crop ? "" : camera,
          show,
          template.composition === "facecam" ? face?.id : undefined,
          {whole,recipe:look.recipe && !look.recipe.origin && !template.composition && !look.background && !look.crop
            ? {...look.recipe,tracking:"template"} : look.recipe,canvas,crop:look.crop,width:look.width,background:look.background,hook:look.hook,window:{min_seconds:minSeconds, max_seconds:maxSeconds}, pacing, captions, skipRejected},
        ),
      )
    })
  }

  function avatarFile(file: File) {
    void run("Preparing avatar", async () => {
      const image = await createImageBitmap(file)
      const canvas = document.createElement("canvas")
      canvas.width = canvas.height = 192
      const size = Math.min(image.width, image.height)
      canvas
        .getContext("2d")!
        .drawImage(image, (image.width - size) / 2, (image.height - size) / 2, size, size, 0, 0, 192, 192)
      image.close()
      update({ ...brand, avatar: canvas.toDataURL() })
      save(false)
    })
  }

  return (
    <section className="short-setup">
      <Button variant="ghost" disabled={!!progress} onClick={() => choose("")}>
        <ArrowLeft />
        All categories
      </Button>
      <h1>{starter?template.name:category+" Shorts"}</h1>
      <CanvasBar value={canvas??{aspect:"9:16",edge:look.width??720,framing:centered}} original={source?.asset.resolution??{width:1920,height:1080}} change={edit=>setCanvas(edit.canvas)} disabled={!!progress}/>
      {!source ? (
        <>
          <div
            className="shorts-drop"
            data-dragging={dragging}
            onDragOver={(e) => {
              e.preventDefault()
              drag(true)
            }}
            onDragLeave={() => drag(false)}
            onDrop={(e) => {
              e.preventDefault()
              drag(false)
              files(e.dataTransfer.files)
            }}
          >
            <input
              ref={input}
              type="file"
              hidden
              aria-label="Local video"
              accept="video/*,.mkv,.mov,.webm,.mp4"
              onChange={(e) => {
                files(e.target.files)
                e.target.value = ""
              }}
            />
            <Button size="lg" disabled={!!progress} onClick={() => input.current?.click()}>
              <ArrowUpFromLine />
              Upload a video
            </Button>
            <p>{dragging ? "Drop to import" : "Or drop a video here"}</p>
            <small>At least 15 seconds · Processed locally</small>
            {!progress && partial?.file && (
              <p>
                <Button variant="outline" onClick={() => load(partial)}>
                  Resume import
                </Button>
              </p>
            )}
          </div>
          {notice}
          {!progress && <ExistingVideo choose={load} />}
        </>
      ) : (
        <>
          <div className="source-info">
            <strong>{source.asset.filename}</strong>
            <span>
              {Math.floor(duration / 60e6)}:{String(Math.floor(duration / 1e6) % 60).padStart(2, "0")}
            </span>
            <Button
              variant="outline"
              disabled={!!progress}
              onClick={() => {
                setSource(undefined)
                setFace(undefined)
                setArt(undefined)
                setSubs(undefined)
                select(options[0])
                fail("")
                setTwo(false)
              }}
            >
              Change video
            </Button>
          </div>
          <label className="workflow-mode">Clipping mode
            <select value={whole?"whole":"highlights"} onChange={e=>setWhole(e.target.value==="whole")}>
              <option value="whole">Entire video · skip highlight detection</option>
              <option value="highlights">Generate Shorts · find highlights</option>
            </select>
          </label>
          {!whole && duration < 15e6 ? (
            <p role="alert">Generate Shorts needs at least 15 seconds of video. Choose a longer recording.</p>
          ) : (
            <fieldset disabled={!!progress} className="setup-fields">
              {!whole && <>
              <div className="setup-row">
                <label>
                  Target Shorts{" "}
                  <select value={target} onChange={(e) => setTarget(+e.target.value)}>
                    {Array.from({ length: 15 }, (_, i) => (
                      <option key={i}>{i + 1}</option>
                    ))}
                  </select>
                </label>
                <fieldset className="shorts-mode">
                  <legend className="sr-only">Highlight ranking</legend>
                  {(
                    [
                      ["auto", "Auto"],
                      ["visual_first", "Visual-first"],
                      ["dialogue", "Complete thoughts"],
                      ["voice_reactions", "Voice reactions"],
                    ] as const
                  ).map(([key, name]) => (
                    <label key={key}>
                      <input name="ranking" type="radio" checked={mode === key} onChange={() => setMode(key)} />
                      {name}
                    </label>
                  ))}
                </fieldset>
              </div>
              <div className="setup-row">
                <label>Minimum (s) <select value={minSeconds} onChange={e => { setMin(+e.target.value); setMax(Math.max(maxSeconds, +e.target.value)) }}>
                  {Array.from({length:46}, (_, i) => <option key={i}>{15+i}</option>)}
                </select></label>
                <label>Maximum (s) <select value={maxSeconds} onChange={e => setMax(+e.target.value)}>
                  {Array.from({length:61-minSeconds}, (_, i) => <option key={i}>{minSeconds+i}</option>)}
                </select></label>
                <label>Cut pacing <select value={pacing} onChange={e => setPacing(e.target.value as ShortOptions["pacing"])}>
                  <option value="off">Natural · keep pauses</option>
                  <option value="balanced">Balanced · shorten long pauses</option>
                  <option value="brisk">Brisk · tighter cuts and zooms</option>
                </select></label>
              </div>
              {minSeconds * 1e6 > duration && <p role="alert">Choose a minimum within the video duration.</p>}
              <label><input type="checkbox" checked={skipRejected} onChange={e => setSkip(e.target.checked)}/> Skip previously rejected moments</label>
              </>}
              {(group === "eSports" || template.composition==="facecam") && (
                <label>
                  Facecam · same start and full duration{" "}
                  <input
                    type="file"
                    accept="video/*"
                    onChange={(e) => {
                      const file = e.target.files?.[0]
                      setFace(undefined)
                      if (template.composition === "facecam") select(options[0])
                      if (file)
                        void run("Importing facecam", async (signal) => {
                          const cam = await uploadLongRecording(source.project, file, signal, false, (p) =>
                            report("Importing facecam · " + Math.round(100 * p) + "%"),
                          )
                          if (cam.kind !== "video" || (cam.duration_us ?? 0) < duration)
                            throw new Error("Facecam must cover the whole source video.")
                          setFace(cam)
                        })
                    }}
                  />
                </label>
              )}
              {(group === "Podcast" || template.composition==="split") && (
                <label>
                  <input
                    type="checkbox"
                    checked={two}
                    onChange={(e) => {
                      setTwo(e.target.checked)
                      if (!e.target.checked && template.composition === "split") select(options[0])
                    }}
                  />{" "}
                  My video shows two speakers side by side
                </label>
              )}
              <div className="setup-row">
                <h2>Pick a template</h2>
                <label>Collection <select value={group} onChange={e=>setGroup(e.target.value)}>
                  {!!library.templates.length && <option>My templates</option>}
                  {groups.map(g=><option key={g}>{g}</option>)}
                </select></label>
                <Button
                  variant="outline"
                  disabled={!choices.length} onClick={() => select(choices[Math.floor(Math.random() * choices.length)])}
                >
                  <Shuffle />
                  Pick for me
                </Button>
              </div>
              <div className="template-grid">
                {options.map(t => (
                  <button
                    type="button"
                    key={templateKey(t)}
                    aria-label={t.name}
                    aria-pressed={templateKey(t)===templateKey(template)}
                    disabled={!compatible(t) && t.composition !== "showcase"}
                    onClick={() => select(t)}
                  >
                    <span className="template-sample"><TemplateVideo id={t.id} saved={t.saved}/></span>
                    <strong>
                      {t.name} {templateKey(t)===templateKey(template) && <Check size={16} />}
                    </strong>
                    <small>{t.needs}</small>
                  </button>
                ))}
              </div>
              <LookOptions canvasActive={!!canvas} project={source.project} asset={source.asset} look={look} change={change} setup/>
              {showcase && (
                <div className="show-options">
                  <div>
                    <img
                      className="art-preview"
                      alt="Backdrop"
                      src={art ? art.url : thumbnail(source.project, source.asset, sample)}
                    />
                    <label>
                      Source still · {(still / 1e6).toFixed(1)} s
                      <input
                        type="range"
                        min="0"
                        max={duration - 250000}
                        step="100000"
                        disabled={!!art}
                        value={still}
                        onChange={(e) => setStill(+e.target.value)}
                      />
                    </label>
                    <label hidden={!!art}>
                      Or local artwork
                      <input
                        key={art?.url}
                        type="file"
                        accept="image/jpeg,image/png,image/webp"
                        onChange={(e) => {
                          const file = e.target.files?.[0]
                          if (file) setArt({ file, url: URL.createObjectURL(file) })
                        }}
                      />
                    </label>
                    {art && (
                      <Button variant="outline" onClick={() => setArt(undefined)}>
                        Use source still
                      </Button>
                    )}
                    <label>
                      Dimming · {Math.round(dim * 100)}%
                      <input
                        type="range"
                        min="0"
                        max="1"
                        step=".01"
                        value={dim}
                        onChange={(e) => setDim(+e.target.value)}
                      />
                    </label>
                    <label>
                      Window size · {Math.round(size * 100)}%
                      <input
                        type="range"
                        min=".5"
                        max="1"
                        step=".01"
                        value={size}
                        onChange={(e) => resize(+e.target.value)}
                      />
                    </label>
                  </div>
                  <div>
                    {(["channel", "handle", "headline"] as const).map((key, i) => (
                      <label key={key}>
                        {["Channel name", "@handle (optional)", "Headline (optional)"][i]}
                        <input
                          type="text"
                          value={brand[key]}
                          maxLength={[32, 26, 52][i]}
                          onChange={(e) => {
                            update({ ...brand, [key]: e.target.value })
                            save(false)
                          }}
                        />
                      </label>
                    ))}
                    <label>
                      Avatar (optional)
                      <input
                        type="file"
                        accept="image/*"
                        onChange={(e) => {
                          const file = e.target.files?.[0]
                          if (file) avatarFile(file)
                        }}
                      />
                    </label>
                    {brand.avatar && (
                      <Button
                        variant="ghost"
                        onClick={() => {
                          update({ ...brand, avatar: undefined })
                          save(false)
                        }}
                      >
                        <img width="28" alt="" src={brand.avatar} />
                        Remove avatar
                      </Button>
                    )}
                    <Button
                      variant="outline"
                      disabled={!brand.channel.trim()}
                      onClick={() => {
                        try {
                          localStorage.setItem(presetKey, JSON.stringify(brand))
                          save(true)
                        } catch {
                          fail("Could not save branding on this device.")
                        }
                      }}
                    >
                      {saved ? "Preset saved on this device" : "Save branding preset"}
                    </Button>
                  </div>
                </div>
              )}
              {!template.composition && !look.background && !look.crop && (
                <label>
                  Vertical camera{" "}
                  <select value={camera} onChange={(e) => setCamera(e.target.value)}>
                    <option value="auto">Auto · speaker or action</option>
                    <option value="">Template default</option>
                    <option value="action">Follow action by shot</option>
                    <option value="face">Track speaker · OpenCV</option>
                    <option value="center">Center</option>
                    <option value="fit">Fit</option>
                  </select>
                </label>
              )}
              <label>Captions <select value={captions} onChange={e => setCaptions(e.target.value as ShortOptions["captions"])}>
                <option value="saved">Use saved subtitles or transcribe individual shorts later</option>
                <option value="off">Start without captions</option>

              </select></label>
              <details>
                <summary>Add subtitles for ranking and captions</summary>
                <label>
                  Timed transcript{" "}
                  <input type="file" accept=".srt,.vtt,.json" onChange={(e) => setSubs(e.target.files?.[0])} />
                </label>
              </details>
              <div className="setup-row">
                <strong>
                  {template.name} · {whole?"Entire video":`up to ${target} shorts`}
                </strong>
                <Button
                  size="lg"
                  disabled={(!whole && minSeconds * 1e6 > duration) || incomplete({...look,facecam_id:face?.id}) || !compatible(template) || (showcase && !brand.channel.trim())}
                  onClick={() => generate(source)}
                >
                  {whole?"Create video":"Generate Shorts"}
                </Button>
              </div>
            </fieldset>
          )}
          {notice}
        </>
      )}
    </section>
  )
}
