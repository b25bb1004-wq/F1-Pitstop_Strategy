import HeroScene from "../three/HeroScene";
import type { Data } from "../data";
import "../landing.css";

const NAV = [
  { id: "wall", label: "Pit Wall" },
  { id: "whatif", label: "What If" },
  { id: "lab", label: "Tyre Lab" },
  { id: "proof", label: "Proof" },
];

const VIEWS = [
  { id: "whatif", title: "What If", text: "Ask in plain English. The race reruns with your change." },
  { id: "lab", title: "Tyre Lab", text: "How each compound wears, by circuit and temperature." },
  { id: "proof", title: "Proof", text: "Every number from the held-out 2025 season." },
];

export default function Landing({ data, go }: { data: Data; go: (v: string) => void }) {
  // Metrics are loaded as untyped JSON, so guard every read and show a dash when missing.
  const test = data.metrics?.prerace?.test;
  const pr = test?.prerace_structural;
  const n = test?.n_eval_laps;
  const r2 = typeof pr?.r2 === "number" ? pr.r2.toFixed(3) : "–";
  const mae = typeof pr?.mae === "number" ? `${pr.mae.toFixed(2)} s` : "–";
  const laps = typeof n === "number" ? n.toLocaleString("en-US") : "–";

  return (
    <>
      <section className="hero">
        <div className="hero-word" aria-hidden="true">PITWALL</div>
        <div className="hero-word hero-word-fill" aria-hidden="true">PITWALL</div>

        <HeroScene />

        <div className="hero-shafts" aria-hidden="true">
          <span /><span /><span />
        </div>

        <header className="hero-top">
          <a className="logo hero-logo" href="#home" aria-label="Pitwall home">
            <span className="slash" aria-hidden="true"><i /><i /></span>Pitwall
          </a>
          <nav className="glass hero-pill" aria-label="Views">
            {NAV.map((v) => (
              <button key={v.id} onClick={() => go(v.id)}>{v.label}</button>
            ))}
          </nav>
          <button className="hero-cta" onClick={() => go("wall")}>Make the call →</button>
        </header>

        <div className="glass hero-card left">
          <p className="hero-kicker">Strategy model · 2021-2025</p>
          <h1 className="hero-h1">Box or stay out?</h1>
          <p>A real model trained on every lap from 2021 to 2025 calls your pit stop and shows how sure it is.</p>
          <div className="hero-actions">
            <button className="btn-red" onClick={() => go("wall")}>Make the call</button>
            <button className="btn-ghost" onClick={() => go("whatif")}>Ask a what-if</button>
          </div>
        </div>

        <div className="glass hero-card right">
          <p className="hero-kicker">Tested once on 2025</p>
          <div className="hero-stats">
            <div className="hero-stat"><strong>{r2}</strong><span>R² lap times</span></div>
            <div className="hero-stat"><strong>{mae}</strong><span>Mean error</span></div>
            <div className="hero-stat"><strong>{laps}</strong><span>Laps tested</span></div>
          </div>
          <button className="text-link" onClick={() => go("proof")}>See the proof →</button>
        </div>

        <div className="glass scroll-cue" aria-hidden="true"><span /></div>
      </section>

      <section className="landing-views">
        <div className="blob blob-red" aria-hidden="true" />
        <div className="blob blob-blue" aria-hidden="true" />
        <h2>One model, three ways in</h2>
        <div className="view-grid">
          {VIEWS.map((v, i) => (
            <button key={v.id} className="glass view-card" onClick={() => go(v.id)}>
              <span className="idx">{String(i + 1).padStart(2, "0")}/03</span>
              <div>
                <h3>{v.title}</h3>
                <p>{v.text}</p>
              </div>
              <span className="open">Open →</span>
            </button>
          ))}
        </div>
      </section>
    </>
  );
}
