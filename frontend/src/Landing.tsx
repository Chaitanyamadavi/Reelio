import {useState} from "react"
import CreateVideo from "@/CreateVideo"
import { ArrowRight, Clapperboard } from "lucide-react"
import GenerateShorts from "@/GenerateShorts"
import { recipes, type Style } from "@/lib/skills"
import { Button } from "@/components/ui/button"

export function Brand() {
  return <span className="brand"><span className="brand-mark"><Clapperboard size={17} aria-hidden="true" /></span>Reelio</span>
}

export function AgentSetup() {
  if (import.meta.env.VITE_REELIO_PACKAGED === "1") return <div className="agent-setup">
    <p>External agents are optional. Run <code>reelio mcp setup codex</code> or <code>reelio mcp setup claude</code> in a terminal to review the setup and choose which projects to share.</p>
  </div>

  const args = '["run", "--directory", "/absolute/path/to/Reelio/backend", "--locked", "python", "-m", "reelio_mcp", "--media-root", "/absolute/path/to/media-inbox"]'
  return <div className="agent-setup">
    <p>Start Reelio with <code>npm run dev</code>. Install the local MCP server in Claude Code or Codex, using the full path to your Reelio checkout and the media folder you want to share.</p>
    <details>
      <summary>Claude Code setup</summary>
      <pre>{'claude mcp add --scope local --transport stdio reelio -- uv run --directory /absolute/path/to/Reelio/backend --locked python -m reelio_mcp --media-root /absolute/path/to/media-inbox'}</pre>
    </details>
    <details>
      <summary>Codex setup</summary>
      <p>Add this to <code>~/.codex/config.toml</code>.</p>
      <pre>{'[mcp_servers.reelio]\ncommand = "uv"\nargs = ' + args}</pre>
    </details>
    <p>Open <code>/mcp</code> in your agent to check the connection. You can ask it to list Reelio projects, apply a skill and export the resulting timeline.</p>
  </div>
}

export default function Landing({ openEditor, startEdit }: { openEditor: () => void; startEdit: (style: Style) => void }) {
  const [creating,create]=useState(false)
  const [galleryVisible, setGalleryVisible] = useState(true)
  // Keep an in-progress edit or upload open when the gallery isn't on screen.
  const galleryTarget = creating || !galleryVisible ? "_blank" : undefined
  return <>
    <header className="site-header">
      <a href="#" aria-label="Reelio home"><Brand /></a>
      <nav aria-label="Main navigation"><a href="#templates" target={galleryTarget} rel="noopener">Templates</a><a href="#battle" target={galleryTarget} rel="noopener">Battle Studio</a><a href="#connect">Agent editing</a></nav>
      <div className="home-actions">
      <Button asChild><a href="#template-builder" target={galleryTarget} rel="noopener">Build a template</a></Button>
      <Button variant="outline" onClick={() => {create(true);window.scrollTo(0,0)}}>Create Video</Button>
      <Button onClick={openEditor} className="site-nav-button">Open Editor</Button></div>
    </header>
    <main className="site-content">
      <div hidden={creating}><GenerateShorts gallery visible={!creating} onGalleryChange={setGalleryVisible}/></div>
      {creating&&<CreateVideo back={()=>create(false)}/>}
      <section id="skills" className="marketing-section">
        <div className="section-heading"><h2>Agent templates</h2><p>Start an optional agent-assisted edit with Codex or Claude Code.</p></div>
        <div className="skill-showcase">{recipes.map(({ id, title, description, icon: Icon, color }) =>
          <article key={id} className="skill-description">
            <span className={`skill-icon skill-${color}`}><Icon size={20} aria-hidden="true" /></span>
            <h3>{title}</h3><p>{description}</p>
            <Button variant="outline" type="button" onClick={() => startEdit(id)} aria-label={`Use this style: ${title}`}>Use this style <ArrowRight size={15}/></Button>
          </article>
        )}</div>
      </section>
      <section id="connect" className="marketing-section connect-section">
        <div className="section-heading"><h2>Connect your AI agent.</h2><p>Install and sign in to Codex or Claude Code on this computer. Start an edit to check the connection and choose which project details to share.</p></div>
        <Button type="button" onClick={() => startEdit("custom")}>Start with your agent</Button>
      </section>
    </main>
    <footer className="site-footer"><Brand/><a href="#connect">AI agent setup</a></footer>
  </>
}
