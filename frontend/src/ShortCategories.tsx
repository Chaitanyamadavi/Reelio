import { ArrowUpRight } from "lucide-react"
import { categories } from "@/lib/shortTemplates"

// Scalable, self-contained poster art for the four local workflows.
function Poster({ name }: { name: string }) {
  const [sky, light, ink] = (
    {
      Anime: ["#fb7796", "#ffdfb2", "#472455"],
      Podcast: ["#7052da", "#deaaff", "#301a68"],
      Movie: ["#ee7736", "#ffe598", "#482139"],
      eSports: ["#007eaa", "#69ffdc", "#10295f"],
    } as Record<string, string[]>
  )[name]
  return (
    <svg viewBox="0 0 240 240" aria-hidden>
      <defs>
        <linearGradient id={name} x2=".25" y2="1">
          <stop stopColor={sky} />
          <stop offset=".7" stopColor={light} />
        </linearGradient>
        <linearGradient id={name + "shine"} x2=".6" y2="1">
          <stop stopColor="white" />
          <stop offset="1" stopColor={light} />
        </linearGradient>
      </defs>
      <rect width="240" height="240" fill={`url(#${name})`} />
      <circle cx="120" cy="100" r="81" fill="none" stroke="white" opacity=".3" />
      <circle cx="120" cy="100" r="68" fill="white" opacity=".16" />
      <g fill={ink}>
        {name === "Anime" ? (
          <>
            <circle cx="120" cy="97" r="53" fill="#fff2ce" />
            <path d="M0 100L48 75L107 121L178 73L240 110V240H0Z" opacity=".27" />
            <path d="M0 102L45 130L86 144L120 156L192 121L240 105V240H0Z" opacity=".5" />
            <path d="M0 142L92 170H148L240 137V240H0Z" />
            <path d="M79 65L68 173H84L91 65M149 65L156 173H172L161 65M46 50Q120 67 194 50L186 65Q120 77 54 65M57 83H183V91H57M116 64H124V88" />
            <path
              d="M60 68Q120 77 180 68M80 93L74 165M152 93L158 165"
              fill="none"
              stroke="#eb515f"
              strokeWidth="4"
            />
            <path d="M40 240L112 164H128L200 240Z" fill={light} />
            {[0, 1, 2, 3, 4].map((i) => (
              <path
                key={i}
                d={`M0 ${i * 3 + 15}Q${32 + i * 8} ${30 - i * 6} ${48 + i * 11} 0`}
                stroke={ink}
                fill="none"
                strokeWidth="3"
              />
            ))}
            {Array.from({ length: 26 }, (_, i) => (
              <ellipse
                key={i}
                cx={(i * 69) % 240}
                cy={(i * 47) % 151}
                rx="4"
                ry="1.9"
                transform={`rotate(-25 ${(i * 69) % 240} ${(i * 47) % 151})`}
                fill="#fff1f3"
              />
            ))}
          </>
        ) : (
          <>
            {Array.from({ length: 14 }, (_, i) => (
              <circle key={i} cx={(i * 71) % 240} cy={(i * 37) % 170} r={(i % 3) + 1} fill="white" opacity=".6" />
            ))}
            {name === "Podcast" && (
              <>
                {Array.from({ length: 30 }, (_, i) => (
                  <rect
                    key={i}
                    x={i * 8 + 2}
                    y={98 - ((i * 13) % 31)}
                    height={5 + 2 * ((i * 13) % 31)}
                    width="4"
                    rx="2"
                    fill="white"
                    opacity=".62"
                  />
                ))}
                <g transform="rotate(12 120 105)">
                  <path
                    d="M120 146V183M75 93V105A45 45 0 0 0 165 105V93"
                    stroke={ink}
                    strokeWidth="10"
                    fill="none"
                    strokeLinecap="round"
                  />
                  <rect
                    x="86"
                    y="30"
                    width="68"
                    height="107"
                    rx="34"
                    stroke={ink}
                    strokeWidth="6"
                    fill="url(#Podcastshine)"
                  />
                  {[0, 1, 2, 3].map((i) => (
                    <path
                      key={i}
                      d={`M88 ${61 + i * 12}h18m28 0h18`}
                      stroke={ink}
                      strokeWidth="6"
                      strokeLinecap="round"
                    />
                  ))}
                  <circle cx="120" cy="115" r="6" fill={sky} />
                </g>
                <rect x="79" y="176" width="68" height="26" rx="13" />
              </>
            )}
            {name === "Movie" && (
              <g transform="rotate(-10 120 100)">
                <rect x="46" y="79" width="148" height="93" rx="10" />
                <path d="M46 80H194V102H46Z" />
                <g transform="rotate(-15 47 81)">
                  <rect x="46" y="55" width="148" height="22" rx="3" />
                  {[0, 1, 2, 3].map((i) => (
                    <path key={i} d={`M${55 + i * 34} 55h16l13 22h-16z`} fill="url(#Movieshine)" />
                  ))}
                </g>
                {[0, 1, 2, 3].map((i) => (
                  <path key={i} d={`M${68 + i * 34} 80h16l-13 21h-16z`} fill="url(#Movieshine)" />
                ))}
                <path d="M49 104H191" stroke={sky} strokeWidth="3" />
                <path d="M110 118L140 135L110 152Z" fill={light} />
              </g>
            )}
            {name === "eSports" && (
              <g transform="rotate(-13 120 105)">
                <path d="M120 73C154 38 104 20 155 -8" fill="none" stroke={ink} strokeWidth="6" />
                <path
                  d="M85 65H155Q185 64 196 113C218 188 182 183 152 142H88C58 183 22 188 44 113Q55 64 85 65"
                  stroke={ink}
                  strokeWidth="8"
                  fill="url(#eSportsshine)"
                />
                <path d="M62 103h38M81 84v38" stroke={ink} strokeWidth="12" strokeLinejoin="round" />
                <circle cx="149" cy="109" r="9" />
                <circle cx="172" cy="96" r="9" fill={sky} />
                <path d="M110 126h19" stroke={ink} strokeWidth="5" strokeLinecap="round" />
              </g>
            )}
            <path
              d="M38 30L41 40L50 43L41 46L38 56L35 46L26 43L35 40ZM207 114L210 124L219 127L210 130L207 140L204 130L195 127L204 124Z"
              fill="white"
            />
          </>
        )}
      </g>
    </svg>
  )
}

export default function ShortCategories({ choose }: { choose: (name: string) => void }) {
  return (
    <section className="category-home">
      <h1>Make shorts out of…</h1>
      <div className="category-grid">
        {Object.keys(categories).filter(name=>["Anime","Podcast","Movie","eSports"].includes(name)).map((name) => (
          <button key={name} onClick={() => choose(name)}>
            <Poster name={name} />
            <span>
              {name} Shorts <ArrowUpRight aria-hidden />
            </span>
          </button>
        ))}
      </div>
      <p>Edited locally on this computer. No account required.</p>
    </section>
  )
}
