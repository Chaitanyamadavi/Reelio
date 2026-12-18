import { useState } from "react"
import { Button } from "@/components/ui/button"
import { clippingRoot, clippingSend, type Short } from "@/lib/clipping"
import { describe } from "@/lib/shorts"

type Props = {
  project: string; short: Short; disabled: boolean; save: (body:object) => Promise<boolean>
  outputs: {format:string; batch:string}[]; uploading: (busy:boolean) => void
}

export default function ShortMetadata({project, short, save, disabled, outputs, uploading}: Props) {
  const [message, setMessage] = useState("")
  const [title, setTitle] = useState(short.title ?? "")
  const [description, setDescription] = useState(short.description ?? "")
  const dirty = title !== short.title || description !== short.description
  const path = (batch:string) => `/shorts/${short.project_id}/exports/${batch}`

  async function upload(batch:string, format:string) {
    if (!window.confirm(`Send the ${format} MP4, title and description to YouTube as a private video?\n\n${title}\n\nThe thumbnail stays local.`)) return
    uploading(true)
    setMessage("Uploading privately…")
    try {
      const result = await clippingSend<{id:string}>(project, path(batch) + "/youtube", {
        revision:short.revision, title, description, confirm_private_upload:true,
      })
      setMessage(`Uploaded privately · YouTube video ID ${result.id}`)
    } catch (error) {
      setMessage(describe(error))
    } finally {
      uploading(false)
    }
  }

  return <section className="short-metadata">
    <strong>Prepare for YouTube</strong>
    <small>Saved on this computer. Private upload requires a separate confirmation.</small>
    <form className="short-edit" onSubmit={async e => {
      e.preventDefault()
      if (await save({title,description})) {
        setTitle(title.trim())
        setDescription(description.trim())
        setMessage("Saved locally")
      }
    }}>
      <label>Title<input required maxLength={100} value={title} onChange={e=>setTitle(e.target.value)}/></label>
      <label>Description<textarea rows={3} maxLength={500} value={description} onChange={e=>setDescription(e.target.value)}/></label>
      <Button size="sm" disabled={disabled || !dirty || !title.trim()}>Save metadata</Button>
    </form>
    <small>{outputs.length ? "Only the chosen MP4 and saved metadata are uploaded. Download thumbnails separately." :
      "Export a format to download its thumbnail or upload privately. Nothing is sent automatically."}</small>
    {outputs.map(({format,batch}) => {
      const frame = `/api/projects${clippingRoot(project)}${path(batch)}/frame?at=${short.thumbnail_us}`
      return <div className="shorts-actions" key={batch}>
        {short.thumbnail_us != null && <a href={frame} download={`thumbnail-${format}.jpg`}>
          <img src={frame} alt={`Download ${format} thumbnail`} width={96}/>
        </a>}
        <Button size="sm" variant="outline" disabled={disabled || dirty || !title.trim()} onClick={()=>upload(batch, format)}>Upload {format} privately</Button>
      </div>
    })}
    {message && <p role="status">{message}</p>}
  </section>
}
