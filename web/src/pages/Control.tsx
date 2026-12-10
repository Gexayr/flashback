import { useEffect, useRef, useState } from "react";
import { Mic, MicStats, listMics } from "../audio/mic";
import { Flashback, Settings, ShowState, Snapshot, api } from "../lib/api";
import { LiveSocket, keyName } from "../lib/ws";

const LANGS = { hy: "Հայերեն (Armenian)", ru: "Русский", en: "English" };
const LIVE_LABEL: Record<string, string> = {
  idle: "mic off", connecting: "connecting…", live: "listening (live)", phrases: "listening",
  error: "error", mock: "mock mode",
};

export default function Control() {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [state, setState] = useState<ShowState | null>(null);
  const [log, setLog] = useState<Flashback[]>([]);
  const [transcript, setTranscript] = useState("");
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState("");
  const sock = useRef<LiveSocket | null>(null);

  useEffect(() => {
    api.state().then((s) => { setSnap(s); setState(s.state); setLog(s.log); }).catch((e) => setError(String(e)));
    const s = new LiveSocket("/ws/control", (msg) => {
      if (msg.type === "state") setState(msg);
      else if (msg.type === "transcript") setTranscript((t) => (t + msg.text).slice(-1200));
      else if (msg.type === "flashback") {
        setLog((l) => {
          const i = l.findIndex((f) => f.id === msg.fb.id);
          return i < 0 ? [...l, msg.fb].slice(-60) : l.map((f) => (f.id === msg.fb.id ? msg.fb : f));
        });
      }
      else if (msg.type === "removed") setLog((l) => l.filter((f) => f.id !== msg.id));
    }, setConnected);
    sock.current = s;

    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName)) return;
      const k = keyName(e);
      s.send({ type: "key", key: k });
      if (k === "Space" || k.startsWith("Page") || k.startsWith("Arrow")) e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); s.close(); };
  }, []);

  if (!snap || !state) return <div className="page"><p>{error || "loading…"}</p></div>;
  const on = state.on;

  return (
    <div className="page">
      <header>
        <h1>Flashback</h1>
        <span className={`pill ${connected ? "ok" : "bad"}`}>{connected ? "server" : "offline"}</span>
        <span className={`pill ${state.live === "live" || state.live === "phrases" ? "ok" : state.live === "error" ? "bad" : ""}`}
          title={state.live_error}>{LIVE_LABEL[state.live] ?? state.live}</span>
        <span className={`pill ${state.stage_screens ? "ok" : "bad"}`}>screens: {state.stage_screens}</span>
        {snap.mock && <span className="pill warn" title="no API key or MOCK=1">MOCK</span>}
        <a className="btn ghost" href="/stage" target="_blank">open stage ↗</a>
      </header>
      {state.live_error && <div className="error">Speech: {state.live_error}</div>}

      <div className="grid">
        <section className="col">
          <button className={`big ${on ? "on" : ""}`} onClick={() => sock.current?.send({ type: "toggle" })}>
            {on ? "FLASHBACK ON" : "FLASHBACK OFF"}
            <small>clicker: {snap.settings.keys_toggle.join(" / ")}</small>
          </button>
          <ProviderPanel snap={snap} onSettings={(settings) => setSnap({ ...snap, settings })} />
          <MicPanel sock={sock} on={on} />
          <ManualScene />
          <div className="card">
            <h2>Transcript</h2>
            <div className="transcript">{transcript || <span className="muted">speech appears here while the mic is on</span>}</div>
          </div>
        </section>

        <section className="col">
          <div className="card">
            <div className="log-head">
              <h2>Flashbacks</h2>
              <div className="step">
                <button className="btn ghost" title={`previous image · ${snap.settings.keys_prev.join(" / ")}`}
                  onClick={() => sock.current?.send({ type: "step", delta: -1 })}>◀ prev</button>
                <button className="btn ghost" title={`next image · ${snap.settings.keys_next.join(" / ")}`}
                  onClick={() => sock.current?.send({ type: "step", delta: 1 })}>next ▶</button>
              </div>
            </div>
            <p className="muted small">Click an image to put it on the stage again.</p>
            <FlashbackLog log={log} current={state.current?.id}
              onShow={(id) => sock.current?.send({ type: "show", id })}
              onRemove={(id) => api.remove(id).catch((e) => setError(String(e)))} />
          </div>
        </section>

        <section className="col">
          <Setup snap={snap} onRefs={(refs) => setSnap({ ...snap, refs })}
            onSettings={(settings) => setSnap({ ...snap, settings })} />
        </section>
      </div>
    </div>
  );
}

const PROVIDERS: { id: string; label: string; hint: (s: Snapshot) => string }[] = [
  // painter names instead of vendor names: the audience / guests shouldn't see which APIs are used
  { id: "openai", label: "Picasso", hint: () => "best quality · ~5 s · paid" },
  // hidden for now (owner, 2026-12-08), code kept:
  // { id: "gemini", label: "Da Vinci", hint: () => "high quality · paid" },
  { id: "cloudflare", label: "Van Gogh", hint: () => "free · daily limit · ~6–10 s" },
  // { id: "local", label: "Rembrandt", hint: () => "own GPU computer" },
  // { id: "placeholder", label: "Malevich", hint: () => "text card, no drawing" },  (still used on errors)
];

function ProviderPanel({ snap, onSettings }: { snap: Snapshot; onSettings: (s: Settings) => void }) {
  const cur = snap.settings.image_provider;
  const [err, setErr] = useState("");
  const pick = async (id: string) => {
    setErr("");
    try { onSettings(await api.saveSettings({ image_provider: id })); } catch (e) { setErr(String(e)); }
  };
  const info = PROVIDERS.find((p) => p.id === cur);
  return (
    <div className="card">
      <h2>Image generator</h2>
      <div className="seg">
        {PROVIDERS.map((p) => (
          <button key={p.id} className={p.id === cur ? "active" : ""} onClick={() => pick(p.id)}
            title={snap.providers[p.id] ? "" : "not configured in .env"}>
            {p.label}{!snap.providers[p.id] && <span className="dot" />}
          </button>
        ))}
      </div>
      <div className="muted small">
        {info?.hint(snap)}
        {!snap.providers[cur] && <span className="warn-text"> · not configured in .env, placeholder will be shown</span>}
      </div>
      {err && <div className="error">{err}</div>}
    </div>
  );
}

function MicPanel({ sock, on }: { sock: React.RefObject<LiveSocket | null>; on: boolean }) {
  const [mics, setMics] = useState<MediaDeviceInfo[]>([]);
  const [device, setDevice] = useState(localStorage.getItem("mic") ?? "");
  const [ns, setNs] = useState(localStorage.getItem("ns") !== "0");
  const [running, setRunning] = useState(false);
  const [stats, setStats] = useState<MicStats>({ level: 0, voiced: false, sending: false });
  const [err, setErr] = useState("");
  const mic = useRef<Mic | null>(null);
  const onRef = useRef(on);
  onRef.current = on;

  useEffect(() => { listMics().then(setMics).catch(() => {}); return () => mic.current?.stop(); }, []);

  const start = async () => {
    setErr("");
    if (!window.isSecureContext) {
      setErr("Microphone needs https or http://localhost — open the control page on the machine with the mic.");
      return;
    }
    const m = new Mic(
      (buf) => { if (onRef.current) sock.current?.sendBinary(buf); },
      (s) => setStats(s),
    );
    try {
      await m.start(device, ns, true);
    } catch (e) {
      setErr(String(e));
      return;
    }
    mic.current = m;
    setRunning(true);
    sock.current?.send({ type: "mic", on: true });
    setMics(await listMics()); // labels are visible only after permission
  };
  const stop = () => {
    mic.current?.stop();
    mic.current = null;
    setRunning(false);
    sock.current?.send({ type: "mic", on: false });
  };

  const pct = Math.min(100, Math.sqrt(stats.level) * 220);
  return (
    <div className="card">
      <h2>Audio input</h2>
      <div className="row">
        <select value={device} disabled={running}
          onChange={(e) => { setDevice(e.target.value); localStorage.setItem("mic", e.target.value); }}>
          <option value="">default microphone</option>
          {mics.map((m) => <option key={m.deviceId} value={m.deviceId}>{m.label || m.deviceId.slice(0, 8)}</option>)}
        </select>
        {running ? <button onClick={stop}>Stop mic</button> : <button className="primary" onClick={start}>Start mic</button>}
      </div>
      <label className="check">
        <input type="checkbox" checked={ns} disabled={running}
          onChange={(e) => { setNs(e.target.checked); localStorage.setItem("ns", e.target.checked ? "1" : "0"); }} />
        browser noise suppression
      </label>
      <div className="meter"><div style={{ width: `${running ? pct : 0}%` }} className={stats.voiced ? "voiced" : ""} /></div>
      <div className="muted small">
        {!running ? "mic is off" : !on ? "listening, not sending (Flashback OFF)"
          : stats.sending ? "● sending speech" : "silence — not sending"}
      </div>
      {err && <div className="error">{err}</div>}
    </div>
  );
}

function ManualScene() {
  const [scene, setScene] = useState("");
  const [caption, setCaption] = useState("");
  const [err, setErr] = useState("");
  const send = async () => {
    setErr("");
    try { await api.scene(scene, caption); setScene(""); setCaption(""); } catch (e) { setErr(String(e)); }
  };
  return (
    <div className="card">
      <h2>Manual scene</h2>
      <textarea rows={2} placeholder="The comedian stuck in a marshrutka with 40 grandmas and a goat…"
        value={scene} onChange={(e) => setScene(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
      <div className="row">
        <input placeholder="caption (optional)" value={caption} onChange={(e) => setCaption(e.target.value)} />
        <button className="primary" disabled={!scene.trim()} onClick={send}>Show</button>
        <button onClick={() => api.clear()}>Clear screen</button>
      </div>
      {err && <div className="error">{err}</div>}
    </div>
  );
}

function ms(v: number | null) { return v == null ? "–" : `${(v / 1000).toFixed(1)}s`; }

function FlashbackLog({ log, current, onShow, onRemove }: {
  log: Flashback[]; current?: number; onShow: (id: number) => void; onRemove: (id: number) => void;
}) {
  if (!log.length) return <p className="muted">No flashbacks yet. Turn Flashback ON and tell a story, or type a scene.</p>;
  return (
    <ul className="log">
      {[...log].reverse().map((f) => (
        <li key={f.id} className={`${f.id === current ? "current" : ""} ${f.url ? "pickable" : ""}`}
          onClick={f.url ? () => onShow(f.id) : undefined} title={f.url ? "show on stage" : undefined}>
          {f.url ? <img src={f.url} alt="" /> : <div className="thumb">{f.status === "drawing" ? "…" : "×"}</div>}
          <div>
            <div className="scene">{f.caption && <b>{f.caption} · </b>}{f.scene}</div>
            <div className="muted small">
              #{f.id} {f.source}{f.age > 0 && <b> · age {f.age}</b>} · <span className={`st ${f.status}`}>{f.status}</span>
              {" · "}detect {ms(f.lat.detect)} · image {ms(f.lat.image)} · <b>total {ms(f.lat.total)}</b>
            </div>
            {f.error && <div className="error small">{f.error}</div>}
          </div>
          <button className="del" title="delete"
            onClick={(e) => { e.stopPropagation(); onRemove(f.id); }}>×</button>
        </li>
      ))}
    </ul>
  );
}

function Setup({ snap, onRefs, onSettings }: {
  snap: Snapshot; onRefs: (r: string[]) => void; onSettings: (s: Settings) => void;
}) {
  const [s, setS] = useState<Settings>(snap.settings);
  const [saved, setSaved] = useState(true);
  const [err, setErr] = useState("");
  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => { setS({ ...s, [k]: v }); setSaved(false); };
  const save = async () => {
    setErr("");
    try { onSettings(await api.saveSettings(s)); setSaved(true); } catch (e) { setErr(String(e)); }
  };
  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    try { onRefs((await api.uploadRefs(files)).refs); } catch (e) { setErr(String(e)); }
  };

  return (
    <div className="card">
      <h2>Pre-show setup</h2>
      <label>Photos: the comedian (2–3) and other characters of the stories (mom, friends…), face clearly visible</label>
      <div className="muted small">Write who is on each photo: empty = the comedian. Same name on several photos = one person.
        A character's photo is used only when the story mentions them.</div>
      <div className="refs">
        {snap.refs.map((r) => (
          <div key={r} className="ref-card">
            <div className="ref">
              <img src={`/media/refs/${r}`} alt="" />
              <button title="remove" onClick={async () => {
                const res = await api.deleteRef(r);
                onRefs(res.refs);
                const names = { ...s.ref_names }; delete names[r]; setS({ ...s, ref_names: names });
              }}>×</button>
            </div>
            <input className="ref-name" maxLength={40} placeholder={s.comedian_name || "comedian"}
              value={s.ref_names?.[r] ?? ""}
              onChange={(e) => set("ref_names", { ...s.ref_names, [r]: e.target.value })} />
          </div>
        ))}
        <label className="ref add">+<input type="file" accept="image/*" multiple hidden
          onChange={(e) => { upload(e.target.files); e.target.value = ""; }} /></label>
      </div>

      <label>Comedian name</label>
      <input value={s.comedian_name} onChange={(e) => set("comedian_name", e.target.value)} />
      <label>Looks (helps keep the face consistent)</label>
      <input placeholder="e.g. bald, thick black beard, round glasses" value={s.comedian_notes}
        onChange={(e) => set("comedian_notes", e.target.value)} />

      <label>Speech language</label>
      <select value={s.language} onChange={(e) => set("language", e.target.value)}>
        {Object.entries(LANGS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
      </select>

      <label>Visual style</label>
      <select value={s.style} onChange={(e) => set("style", e.target.value)}>
        {snap.styles.map((st) => <option key={st} value={st}>{st}</option>)}
        <option value="custom">custom…</option>
      </select>
      {s.style === "custom" && (
        <textarea rows={3} placeholder="describe the style" value={s.custom_style}
          onChange={(e) => set("custom_style", e.target.value)} />
      )}

      <div className="row">
        <div>
          <label>Min seconds between flashbacks</label>
          <input type="number" min={0} step={0.5} value={s.cooldown}
            onChange={(e) => set("cooldown", Number(e.target.value))} />
        </div>
        <div>
          <label>Aspect</label>
          <select value={s.aspect_ratio} onChange={(e) => set("aspect_ratio", e.target.value)}>
            {["16:9", "4:3", "1:1", "9:16"].map((a) => <option key={a}>{a}</option>)}
          </select>
        </div>
      </div>

      <label>Clicker keys: toggle Flashback</label>
      <input value={s.keys_toggle.join(", ")}
        onChange={(e) => set("keys_toggle", e.target.value.split(",").map((k) => k.trim()).filter(Boolean))} />
      <label>Clicker keys: OFF + black screen</label>
      <input value={s.keys_clear.join(", ")}
        onChange={(e) => set("keys_clear", e.target.value.split(",").map((k) => k.trim()).filter(Boolean))} />
      <label>Clicker keys: previous image</label>
      <input value={s.keys_prev.join(", ")}
        onChange={(e) => set("keys_prev", e.target.value.split(",").map((k) => k.trim()).filter(Boolean))} />
      <label>Clicker keys: next image</label>
      <input value={s.keys_next.join(", ")}
        onChange={(e) => set("keys_next", e.target.value.split(",").map((k) => k.trim()).filter(Boolean))} />
      <KeyProbe />

      <div className="row">
        <button className="primary" disabled={saved} onClick={save}>{saved ? "Saved" : "Save"}</button>
      </div>
      {err && <div className="error">{err}</div>}
    </div>
  );
}

/** Shows the name of the last key pressed, to find out what a clicker sends. */
function KeyProbe() {
  const [k, setK] = useState("");
  useEffect(() => {
    const f = (e: KeyboardEvent) => setK(keyName(e));
    window.addEventListener("keydown", f);
    return () => window.removeEventListener("keydown", f);
  }, []);
  return <div className="muted small">last key pressed: <b>{k || "—"}</b></div>;
}
