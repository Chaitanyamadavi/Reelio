import { useState } from "react"
import { Clapperboard, Film, Layers3, Play, Scissors, Sparkles, Terminal } from "lucide-react"
import { recipes } from "@/lib/skills"
import { Button } from "@/components/ui/button"
import demo from "@/assets/reelio-demo.mp4"
import poster from "@/assets/demo-poster.webp"
import cinematicVideo from "@/assets/cinematic-intro.mp4"
import cinematicPoster from "@/assets/cinematic-intro.webp"
import productVideo from "@/assets/product-showcase.mp4"
import productPoster from "@/assets/product-showcase.webp"

const skillVideos = {
  "cinematic-intro": { src: cinematicVideo, poster: cinematicPoster },
  "product-showcase": { src: productVideo, poster: productPoster },
}

function SkillVideo({ title, src, poster }: { title: string; src: string; poster: string }) {
  const [playing, setPlaying] = useState(false)
  if (playing) return <video className="skill-video" controls playsInline muted autoPlay
    aria-label={title + " rendered example"} src={src} poster={poster} onEnded={() => setPlaying(false)} />

  return <button type="button" className="skill-video-start" aria-label={"Play " + title + " example"} onClick={() => setPlaying(true)}>
    <img src={poster} alt="" loading="lazy" />
    <span><Play size={17} fill="currentColor" /></span>
  </button>
}

export function Brand() {
  return <span className="brand"><span className="brand-mark"><Clapperboard size={17} aria-hidden="true" /></span>Reelio</span>
}

export function AgentSetup() {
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

export default function Landing({ openEditor }: { openEditor: () => void }) {
  return <>
    <header className="site-header">
      <a href="#" aria-label="Reelio home"><Brand /></a>
      <nav aria-label="Main navigation"><a href="#skills">Skills</a><a href="#demo">Demo</a><a href="#connect">AI setup</a></nav>
      <Button onClick={openEditor} className="site-nav-button">Open Editor</Button>
    </header>
    <main className="site-content">
      <section className="hero">
        <p className="hero-kicker"><Sparkles size={15} /> AI video editing on your computer</p>
        <h1>Your footage. Your vision.<br/><em>AI does the editing.</em></h1>
        <p className="hero-copy">Turn raw footage into polished videos with intelligent cuts, premium typography and motion graphics, powered by your AI agent and rendered on your computer.</p>
        <div className="hero-actions">
          <Button onClick={openEditor} size="lg">Open Editor</Button>
          <Button asChild size="lg" variant="outline"><a href="#connect"><Terminal size={16}/>Connect AI Agent</a></Button>
        </div>
      </section>
      <section id="demo" className="demo">
        <div className="demo-title"><span><Film size={16}/> Reelio in action</span><span>Rendered in Reelio</span></div>
        <div className="demo-stage"><video controls playsInline preload="none" poster={poster} src={demo} aria-label="Reelio motion, transition and caption demo" /></div>
        <div className="demo-caption"><span>Source clips</span><Scissors size={15}/><span>Cuts, titles and motion</span><Layers3 size={15}/><span>Editable timeline</span></div>
      </section>
      <section id="skills" className="marketing-section">
        <div className="section-heading"><h2>Start with a skill.</h2><p>Apply a focused editing recipe, then refine its cuts and layers on the timeline.</p></div>
        <div className="skill-showcase">{recipes.map(({ id, title, description, color, icon: Icon, sample }) => <article key={id}>
          {id in skillVideos ? <SkillVideo title={title} {...skillVideos[id as keyof typeof skillVideos]} /> :
            <div className={`skill-art skill-${color}`}><Icon size={26} strokeWidth={1.5}/><strong>{sample}</strong></div>}
          <h3>{title}</h3><p>{description}</p>
        </article>)}</div>
      </section>
      <section id="connect" className="marketing-section connect-section">
        <div className="section-heading"><h2>Connect your AI agent.</h2><p>Claude Code or Codex can direct the edit over MCP. Reelio reads the footage and renders the video locally. Open the same project in the editor to take over at any point.</p></div>
        <AgentSetup />
      </section>
    </main>
    <footer className="site-footer"><Brand/><a href="#connect">AI agent setup</a></footer>
  </>
}
