import {
  clippingRequest, clippingRoot, clippingSend, uploadLongRecording,
  type Analysis, type Batch, type Candidate, type Candidates, type Short, type Variant,
} from "@/lib/clipping"
import {
  request, loadProject, loadTimeline, ProjectRequestError, cancelExport, createProject, exportStatus, exportVideoUrl,
  type ExportStatus, type MediaAsset,
} from "@/lib/projects"

import { byId, type treatment } from "./shortTemplates"
import type { SpeechRun } from "@/ShortCaptions"

export type RankingMode = "dialogue" | "auto" | "voice_reactions" | "visual_first"
export type Source = { project?: string; file?: File; asset?: MediaAsset }
export type Draft = { candidate: Candidate; short: Short }
export type Treatment = ReturnType<typeof treatment>
export type Pool = {treatment: Treatment; path: string; revision: number; alternatives: Candidate[]}
type Highlights = Candidates & { alternatives?: Candidate[]; target: number; reason: string | null }
export type Progress = (stage: string, percent?: number) => void
type Production = { items: { candidate_id: string; short: Short | null; error: string | null }[] }

export function describe(error: unknown) {
  if (error instanceof TypeError) return "Cannot reach Reelio. Check the local server and retry."
  return error instanceof Error ? error.message : "Reelio could not finish this step. Try again."
}

// Retry only explicit local worker contention. A failed network request may have started a job.
export async function queueLocal<T>(start:()=>Promise<T>, signal:AbortSignal, report:Progress): Promise<T> {
  for (;;) {
    signal.throwIfAborted()
    try {
      return await start()
    } catch (error) {
      if (!(error instanceof ProjectRequestError && error.status === 409 && /processing media|already running/.test(error.message))) throw error
      report("Waiting for render slot…")
      await new Promise(resolve=>setTimeout(resolve,450))
    }
  }
}

// Wait for job creation even if cancelled in flight, so we can stop the actual worker.
export async function follow<T extends Analysis | ExportStatus | Batch["items"][number]>(
  job: T, signal: AbortSignal, report: (job: T) => void, read: () => Promise<T>, cancel: () => Promise<unknown>,
) {
  let cancelling = false
  while (job.status === "running" || job.status === "queued") {
    report(job)
    if (!signal.aborted) {
      await new Promise<void>(resolve => {
        const wake = () => {
          clearTimeout(timer)
          signal.removeEventListener("abort", wake)
          resolve()
        }
        const timer = setTimeout(wake, 600)
        signal.addEventListener("abort", wake)
      })
    } else if (cancelling) {
      await new Promise(resolve => setTimeout(resolve, 200))
    }
    if (signal.aborted && !cancelling) {
      await cancel()
      cancelling = true
    }
    job = await read()
  }
  if (job.status !== "succeeded") {
    signal.throwIfAborted()
    throw new Error(job.error || `Job ${job.status}. Try again to resume.`)
  }
  return job
}

export async function previewShort(
  project: string, short: Pick<Short, "project_id" | "revision">, format: Variant, signal: AbortSignal, progress: Progress, regenerate=false, before=false,
) {
  const id = short.project_id
  signal.throwIfAborted()
  const job = await clippingSend<ExportStatus>(project, `/shorts/${id}/preview`, { revision: short.revision, mode:"eco",format:before?"vertical":format,before:before||undefined, regenerate:regenerate||undefined })
  await follow(job, signal, current => progress(current.stage || "Rendering", current.progress),
    () => exportStatus(id, job.id, AbortSignal.timeout(15000)), () => cancelExport(id, job.id))
  return exportVideoUrl(id, job.id)
}

export async function exportShorts(
  project: string, selection: {short: Short; name: string}[], format: "original" | Variant,
  signal: AbortSignal, progress: Progress, complete: (short:Short, output:{batch:string;url:string}) => void,
) {
  signal.throwIfAborted()
  let batch = await clippingSend<Batch>(project, "/batches", {
    mode: "eco", items: selection.map(({short, name}) => ({project_id:short.project_id, revision:short.revision, format, name})),
  })
  const path = `/batches/${batch.id}`
  const finished = new Set<string>()
  for (;;) {
    for (const [i, item] of batch.items.entries()) {
      const short = selection[i].short
      if (item.status === "succeeded" && !finished.has(short.project_id)) {
        finished.add(short.project_id)
        complete(short, {batch:batch.id, url:`/api/projects${clippingRoot(project)}${path}/${short.project_id}/video`})
      }
    }
    const active = batch.items.find(i => i.status === "running" || i.status === "queued")
    if (!active) {
      const failed = batch.items.find(i => i.status !== "succeeded")
      if (failed) throw new Error(failed.error || `Export ${failed.status}`)
      return
    }
    progress(`${format} · ${finished.size} of ${selection.length} complete · ${active.stage || "Queued"}`, active.progress)
    if (signal.aborted) {
      await clippingSend(project, path + "/cancel", {})
      signal.throwIfAborted()
    }
    await new Promise(resolve => setTimeout(resolve, 500))
    batch = await clippingRequest<Batch>(project, path, {signal:AbortSignal.timeout(15000)})
  }
}

export async function prepareSource(source:Source, signal:AbortSignal, progress:Progress, save:(source:Source)=>void) {
  // Keep the same import and project on retry, including after a partial file copy.
  let { project, asset } = source
  if (!asset && source.file) {
    const file = source.file
    progress("Preparing local project")
    project ??= (await createProject(file.name.slice(0, 100) + " · Shorts")).id
    save({ project, file })
    signal.throwIfAborted()
    asset = await uploadLongRecording(project, file, signal, false,
      fraction => progress("Importing video", Math.round(fraction * 100)))
    save({ project, asset })
  }
  if (!project || !asset || asset.kind !== "video") throw new Error("Choose a local video file.")
  signal.throwIfAborted()
  return {project,asset}
}

export async function generateShorts(
  source: Source, mode: RankingMode, signal: AbortSignal, progress: Progress,
  show: (drafts: Draft[], summary: string, pool: Pool) => void, save: (source: Source) => void, target: number, treatment:Treatment,
) {
  const {project,asset} = await prepareSource(source,signal,progress,save)
  const recipe=treatment.options.recipe
  let cautions=""
  if(recipe?.origin){
    const check=await clippingSend<{compatible:boolean;warnings:string[];errors:string[]}>(project,"/library/validate/"+asset.id,
      {name:recipe.origin.name,recipe:{...recipe,origin:undefined,music_id:undefined}},"POST",signal)
    if(!check.compatible)throw new Error(check.errors.join(" "))
    cautions=check.warnings.join(" ")
  }
  if (treatment.options.whole) {
    progress("Applying template to the entire video")
    const { revision } = await loadTimeline(project,signal)
    const result=await clippingSend<Production>(project,"/whole",{
      asset_id:asset.id, plan: productionPlan(treatment, revision, []),
    },"POST",signal)
    const item=result.items[0]
    if (!item?.short) throw new Error(item?.error || "Unable to create video.")
    const candidate:Candidate={id:item.candidate_id,asset_id:asset.id,start_us:0,end_us:asset.duration_us!,
      excerpt:"",components:{},score:0,explanations:["Entire source video"],origin:"custom",selected:true}
    show([withShort(candidate,item.short)],cautions,{path:"/whole",revision,alternatives:[],treatment})
    return
  }
  if (asset.duration_us != null && asset.duration_us < 15_000_000) {
    throw new Error(`0 of ${target} drafts. Generate Shorts needs at least 15 seconds of video.`)
  }
  progress("Checking saved analysis")
  const faces = !!treatment.options.recipe || ["face","auto"].includes(treatment.style.camera)
  const job = await queueLocal(()=>clippingSend<Analysis>(project, "/highlights/analysis", {asset_id:asset.id, faces, full_transcription:treatment.options.captions === "full"}),signal,progress)
  const path = `/analyses/${job.id}`
  const analysis = await follow(job, signal,
    current => progress(`${current.stage} · ${current.completed_chunks} of ${current.total_chunks} sections complete`, current.progress),
    () => clippingRequest<Analysis>(project, path, { signal: AbortSignal.timeout(15000) }),
    () => clippingSend(project, path + "/cancel", {}))

  signal.throwIfAborted()
  progress(mode === "voice_reactions" ? "Ranking voice reactions" : "Ranking distinct moments")
  const ranked = await clippingSend<Highlights>(project, path + "/highlights",
    { revision: analysis.candidate_revision, mode, target, window:treatment.options.window, skip_rejected:treatment.options.skipRejected }, "POST", signal)
  if (!ranked.items.length && mode === "voice_reactions") {
    throw new Error(`0 of ${target} drafts. No clear changes in vocal delivery fit this duration. Try Auto.`)
  }
  if (!ranked.items.length) throw new Error(`0 of ${target} drafts. ${ranked.reason || "No sustained activity or clear dialogue supported a distinct 15-second cut."}`)
  const pool = {treatment, path, revision:ranked.revision, alternatives:ranked.alternatives ?? []}
  const drafts: Draft[] = []
  const failures: string[] = []
  const warning = [cautions,analysis.speech_unavailable ? "Local transcription stopped. Remaining sections use picture and audio evidence." : "", faces && analysis.sampled_faces === false ? "Speaker tracking unavailable. Using motion or center framing. Install the OpenCV camera extra to enable tracking." : ""].filter(Boolean).join(" ")
  // Small groups let the first pair render while more timelines are built.
  const create = async (items: Candidate[]) => {
    signal.throwIfAborted()
    progress(`Building editable timelines · ${drafts.length} of ${target} ready`)
    const result = await buildDrafts(project, pool, items, signal).catch(error => {
      signal.throwIfAborted()
      throw new Error(`${drafts.length} of ${target} drafts ready. Draft creation stopped. ${describe(error)}`)
    })
    drafts.push(...result.drafts)
    failures.push(...result.failures)
    show([...drafts], warning, pool)
  }
  for (let i = 0; i < ranked.items.length; i += 3) {
    await create(ranked.items.slice(i, i + 3))
  }
  if (failures.length) {
    for (const alternate of pool.alternatives) {
      if (drafts.length >= target) break
      if (drafts.some(({candidate:c}) => c.start_us < alternate.end_us && alternate.start_us < c.end_us ||
        !!c.excerpt && c.excerpt === alternate.excerpt)) continue
      pool.alternatives = pool.alternatives.filter(c => c !== alternate)
      await create([alternate])
    }
  }
  const summary = drafts.length < target && ranked.reason
    ? `${drafts.length} of ${target} drafts ready. Found ${ranked.items.length} of ${target} distinct moments. ${ranked.reason}` : ""
  show([...drafts], [summary, warning].filter(Boolean).join(" "), pool)
  if (failures.length) {
    const details = [...new Set(failures)].join(" ")
    throw new Error(`${drafts.length} of ${target} drafts ready. Draft creation failed for ${failures.length} ${failures.length === 1 ? "candidate" : "candidates"}. ${details}`)
  }
}

export function withShort(candidate: Candidate, short: Short): Draft {
  return {short, candidate: {...candidate, start_us:short.start_us ?? candidate.start_us, end_us:short.end_us ?? candidate.end_us}}
}

function productionPlan(treatment:Treatment,revision:number,candidate_ids:string[]) {
  return {revision,candidate_ids,canvas:treatment.options.canvas,recipe:treatment.options.recipe,crop:treatment.options.crop,template_id:treatment.template_id,style:treatment.style,
    background:treatment.background,hook:treatment.hook,showcase:treatment.showcase,
    facecam_id:treatment.facecam_id,split_screen:treatment.split_screen,output:{width:treatment.options.width ?? 720,fps:30}}
}

export async function buildDrafts(project:string, pool:Pool, items:Candidate[], signal?:AbortSignal) {
  const result = await clippingSend<Production>(project, pool.path + "/shorts",
    productionPlan(pool.treatment, pool.revision,items.map(item => item.id)), "POST", signal)
  const drafts: Draft[] = []
  const failures: string[] = []
  for (const candidate of items) {
    const item = result.items.find(c => c.candidate_id === candidate.id)
    if (item?.short) drafts.push(withShort(candidate, item.short))
    else failures.push(item?.error || "Unable to build a draft. Check the recording in the editor.")
  }
  return {drafts, failures}
}

// A click on Generate Captions authorizes local recognition for the selected
// cuts. Reuse existing timed dialogue first, including imported subtitles.
export async function captionDraft(parent:string, draft:Draft, signal:AbortSignal, progress:Progress) {
  const {short,candidate}=draft
  const {project_id:id,revision}=short
  const root=`/shorts/${id}`
  try {
    return await clippingSend<Short>(parent,root+"/saved-captions",{revision},"PUT",signal)
  } catch(error) {
    if(!(error instanceof ProjectRequestError && error.status===404)) throw error
  }
  const post=<T,>(path:string,body?:object)=>request<T>(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})
  const ids:string[]=[]
  for(let start=candidate.start_us;start<candidate.end_us;start+=120_000_000){
    signal.throwIfAborted()
    const path=`/${id}/workflows`
    let job=await post<SpeechRun>(path+"/media",{
      request_id:crypto.randomUUID(), revision, asset_id:candidate.asset_id,
      action:{kind:"clip_speech",model:"tiny",start_us:start,end_us:Math.min(candidate.end_us,start+120_000_000)},
    })
    const run=path+"/"+job.id
    while (["approval","running","cancelling"].includes(job.status)) {
      if(signal.aborted) {
        await post(run+"/control/cancel")
        signal.throwIfAborted()
      }
      if(job.status==="approval") {
        job=await post<SpeechRun>(run+"/tasks/analysis/approve")
      } else {
        progress(job.tasks.analysis.message||"Transcribing selected audio")
        await new Promise(resolve=>setTimeout(resolve,500))
        job=await request<SpeechRun>(run,{signal:AbortSignal.timeout(15000)})
      }
    }
    if(job.status!=="succeeded") throw new Error(job.tasks.analysis.message||"Local transcription stopped.")
    ids.push(job.id)
  }
  signal.throwIfAborted()
  return clippingSend<Short>(parent,root+"/captions",{revision,run_id:ids[0],additional_runs:ids.slice(1),preset:byId[short.template_id??""]?.style.captions??"podcast"},"PUT",signal)
}

// The tab stores references and settings only. The local project store owns
// every timeline, caption and revision, including edits from another tab.
const lastResults = "reelio:production:v1"
type Bookmark = {
  project:string; asset:string; children:string[]; mode:RankingMode; target:number; treatment:Treatment
}

export function rememberResults(value: Bookmark) {
  try { sessionStorage.setItem(lastResults, JSON.stringify(value)) }
  catch { /* Private browsing can disable session storage. */ }
}

export function recentResults(): Bookmark | undefined {
  try {
    const value = JSON.parse(sessionStorage.getItem(lastResults) ?? "null")
    if (value?.children?.length && value.children.length<=40 && byId[value.treatment.template_id]
      && [value.project,value.asset,...value.children].every(id=>/^[a-f0-9-]{36}$/i.test(id))) return value
  } catch { /* An invalid bookmark does not block new imports. */ }
}

export async function reopenResults(saved:Bookmark, signal:AbortSignal) {
  const project=await loadProject(saved.project,signal)
  const asset=project.assets.find(a=>a.id===saved.asset)
  if(!asset)throw new Error("The original recording is unavailable.")
  const drafts=await Promise.all(saved.children.map(async id=>{
    const short=await clippingRequest<Short>(project.id,`/shorts/${id}`,{signal})
    const fallback:Candidate={id:short.candidate_id,asset_id:asset.id,start_us:0,end_us:asset.duration_us!,
      excerpt:"",components:{},score:0,explanations:[saved.treatment.options.whole?"Entire source video":"Saved cut"],origin:"custom",selected:true}
    let candidate=fallback
    if(short.analysis_id){
      try{
        candidate=await clippingRequest<Candidate>(project.id,`/analyses/${short.analysis_id}/candidates/${short.candidate_id}`,{signal})
      }catch(e){
        // A later ranking can replace the candidate pool without changing the saved edit.
        if(!(e instanceof ProjectRequestError && e.status===404)) throw e
      }
    }
    return withShort(candidate,short)
  }))
  return {source:{project:project.id,asset},drafts}
}
