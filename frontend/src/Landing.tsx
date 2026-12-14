import { useState } from "react"
import { Clapperboard, Film, Layers3, Play, Scissors, Sparkles, Terminal } from "lucide-react"
import { recipes, type Style } from "@/lib/skills"
import { Button } from "@/components/ui/button"
import { example } from "./landing-examples"

function SkillVideo({ title, src, poster }: { title: string; src: string; poster: string }) {
  const [playing, setPlaying] = useState(false)
  if (playing) return <video className="skill-video" controls playsInline muted autoPlay
    aria-label={title + " rendered example"} src={src} poster={poster} onEnded={() => setPlaying(false)} />

  return <button type="button" className="skill-video-start" aria-label={"Play " + title + " example"} onClick={() => setPlaying(true)}>
    {poster ? <img src={poster} alt="" loading="lazy" /> : <video src={src + "#t=0.1"} muted playsInline preload="metadata" aria-hidden="true" />}
    <span><Play size={17} fill="currentColor" /></span>
  </button>
}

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
  const demo = example("reelio-demo")
  return <>
    <header className="site-header">
      <a href="#" aria-label="Reelio home"><Brand /></a>
      <nav aria-label="Main navigation"><a href="#skills">Skills</a>{demo && <a href="#demo">Demo</a>}<a href="#connect">AI setup</a></nav>
      <Button onClick={openEditor} className="site-nav-button">Open Editor</Button>
    </header>
    <main className="site-content">
      <section className="hero">
        <p className="hero-kicker"><Sparkles size={15} /> AI video editing on your computer</p>
        <h1>Your footage. Your vision.<br/><em>AI does the editing.</em></h1>
        <p className="hero-copy">Turn raw footage into polished videos with intelligent cuts, premium typography and motion graphics, powered by your AI agent and rendered on your computer.</p>
        <div className="hero-actions">
          <Button onClick={() => startEdit("custom")} size="lg">Start an edit</Button>
          <Button asChild size="lg" variant="outline"><a href="#connect"><Terminal size={16}/>Connect AI Agent</a></Button>
        </div>
      </section>
      {demo && <section id="demo" className="demo">
        <div className="demo-title"><span><Film size={16}/> Reelio in action</span><span>Rendered in Reelio</span></div>
        <div className="demo-stage"><video controls playsInline preload="none" poster={demo.poster} src={demo.src} aria-label="Reelio motion, transition and caption demo" /></div>
        <div className="demo-caption"><span>Source clips</span><Scissors size={15}/><span>Cuts, titles and motion</span><Layers3 size={15}/><span>Editable timeline</span></div>
      </section>}
      <section id="skills" className="marketing-section">
        <div className="section-heading"><h2>Start with a skill.</h2><p>See how each style changes the footage, then make it your own.</p></div>
        <div className="skill-showcase">{recipes.map(({ id, title, description }) => {
          const video = example(id)
          const before = example(id + "-before")
          return <article key={id}>
            {video && <SkillVideo title={title} {...video} />}
            <div className="skill-description">
              <h3>{title}</h3><p>{description}</p>
              {before && <details className="skill-before"><summary>Watch original footage</summary>
                <video controls playsInline preload="none" src={before.src} aria-label={title + " original footage"} />
              </details>}
              <Button variant="outline" type="button" onClick={() => startEdit(id)} aria-label={`Use this style: ${title}`}>Use this style</Button>
            </div>
          </article>
        })}</div>
      </section>
      <section id="connect" className="marketing-section connect-section">
        <div className="section-heading"><h2>Connect your AI agent.</h2><p>Use the Codex or Claude Code account you already signed in with. Choose what the agent can use for each edit, then approve what it makes.</p></div>
        <Button type="button" onClick={() => startEdit("custom")}>Start with your agent</Button>
      </section>
    </main>
    <footer className="site-footer"><Brand/><a href="#connect">AI agent setup</a></footer>
  </>
}
