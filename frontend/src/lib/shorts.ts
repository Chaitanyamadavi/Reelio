import {
  clippingRequest, clippingSend, uploadLongRecording,
  type Analysis, type Candidate, type Candidates, type Short,
} from "@/lib/clipping"
import {
  cancelExport, createProject, exportStatus, exportVideoUrl, startExport,
  type ExportStatus, type MediaAsset,
} from "@/lib/projects"

export type RankingMode = "auto" | "voice_reactions"
export type Source = { project?: string; file?: File; asset?: MediaAsset }
export type Draft = { candidate: Candidate; short: Short; preview?: string; error?: string }
export type Progress = (stage: string, percent?: number) => void
type Production = { items: { candidate_id: string; short: Short | null; error: string | null }[] }

export function describe(error: unknown) {
  if (error instanceof TypeError) return "Cannot reach Reelio. Check the local server and retry."
  return error instanceof Error ? error.message : "Reelio could not finish this step. Try again."
}

// Wait for job creation even if cancelled in flight, so we can stop the actual worker.
async function follow<T extends Analysis | ExportStatus>(
  job: T, signal: AbortSignal, report: (job: T) => void, read: () => Promise<T>, cancel: () => Promise<unknown>,
) {
  let cancelling = false
  while (job.status === "running" || job.status === "queued") {
    if (signal.aborted && !cancelling) {
      await cancel()
      cancelling = true
    }
    report(job)
    await new Promise(resolve => setTimeout(resolve, cancelling ? 200 : 600))
    job = await read()
  }
  signal.throwIfAborted()
  if (job.status !== "succeeded") throw new Error(job.error || `Job ${job.status}. Try again to resume.`)
  return job
}

export async function renderShort(
  project: string, short: Short, preview: boolean, signal: AbortSignal, progress: Progress,
) {
  const id = short.project_id
  signal.throwIfAborted()
  const job = preview
    ? await clippingSend<ExportStatus>(project, `/shorts/${id}/preview`, { revision: short.revision, mode: "eco" })
    : await startExport(id, short.revision, "eco")
  await follow(job, signal, current => progress(current.stage || "Rendering", current.progress),
    () => exportStatus(id, job.id, AbortSignal.timeout(15000)), () => cancelExport(id, job.id))
  return exportVideoUrl(id, job.id)
}

export async function generateShorts(
  source: Source, mode: RankingMode, signal: AbortSignal, progress: Progress, show: (drafts: Draft[]) => void, save: (source: Source) => void,
) {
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
  progress("Checking saved analysis")
  const job = await clippingSend<Analysis>(project, "/highlights/analysis", { asset_id: asset.id })
  const path = `/analyses/${job.id}`
  const analysis = await follow(job, signal,
    current => progress(`${current.stage} · ${current.completed_chunks} of ${current.total_chunks} sections complete`, current.progress),
    () => clippingRequest<Analysis>(project, path, { signal: AbortSignal.timeout(15000) }),
    () => clippingSend(project, path + "/cancel", {}))

  progress(mode === "voice_reactions" ? "Ranking voice reactions" : "Ranking distinct moments")
  const ranked = await clippingSend<Candidates>(project, path + "/highlights",
    { revision: analysis.candidate_revision, mode }, "POST", signal)
  if (!ranked.items.length && mode === "voice_reactions") {
    throw new Error("No clear changes in vocal delivery found. Try Auto to include dialogue and picture highlights.")
  }
  if (!ranked.items.length) throw new Error("No sustained activity or clear dialogue found. Try another video or select a range in the editor.")
  progress("Building vertical timelines")
  const result = await clippingSend<Production>(project, path + "/shorts", {
    revision: ranked.revision, candidate_ids: ranked.items.map(item => item.id),
    style: { name: "Shorts", cut: "off", captions: "minimal", camera: "center", camera_intensity: 0, motion_intensity: 0 },
    output: { width: 720, fps: 30 },
  }, "POST", signal)
  const drafts: Draft[] = []
  const failures: string[] = []
  for (const item of result.items) {
    const candidate = ranked.items.find(c => c.id === item.candidate_id)
    if (item.short && candidate) drafts.push({ short: item.short, candidate })
    else failures.push(item.error || "Unable to build a draft. Check the recording in the editor.")
  }
  show([...drafts])
  for (const [index, draft] of drafts.entries()) {
    const label = `Preview ${index + 1} of ${drafts.length}`
    progress(label)
    try {
      const preview = await renderShort(project, draft.short, true, signal,
        (stage, percent) => progress(`${label} · ${stage}`, percent))
      drafts[index] = { ...draft, preview }
    } catch (error) {
      signal.throwIfAborted()
      drafts[index] = { ...draft, error: describe(error) }
    }
    show([...drafts])
  }
  if (failures.length) throw new Error(failures.join(" "))
}
