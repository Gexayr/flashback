import { useEffect, useRef, useState } from "react";
import { LiveSocket, keyName } from "../lib/ws";

type Layer = { key: number; url: string; caption: string; kb: React.CSSProperties; visible: boolean };

function kenBurns(): React.CSSProperties {
  // random start/end pan; zoom direction alternates in/out
  const r = () => `${(Math.random() * 6 - 3).toFixed(2)}%`;
  const zoomIn = Math.random() < 0.7;
  return {
    ["--s0" as any]: zoomIn ? 1.02 : 1.16,
    ["--s1" as any]: zoomIn ? 1.16 : 1.02,
    ["--x0" as any]: r(), ["--y0" as any]: r(),
    ["--x1" as any]: r(), ["--y1" as any]: r(),
  };
}

const showCaption = new URLSearchParams(location.search).get("caption") === "1";

export default function Stage() {
  const [layers, setLayers] = useState<Layer[]>([]);
  const [connected, setConnected] = useState(false);
  const [hint, setHint] = useState(true);
  const sock = useRef<LiveSocket | null>(null);
  const seq = useRef(0);

  useEffect(() => {
    const s = new LiveSocket("/ws/stage", (msg) => {
      if (msg.type === "image") {
        const img = new Image();
        img.onload = () => {
          const key = ++seq.current;
          setLayers((ls) => [
            ...ls.slice(-1).map((l) => ({ ...l, visible: false })),
            { key, url: msg.url, caption: msg.caption, kb: kenBurns(), visible: true },
          ]);
          if (!msg.instant) s.send({ type: "shown", id: msg.id });
        };
        img.src = msg.url;
      } else if (msg.type === "clear") {
        setLayers((ls) => ls.map((l) => ({ ...l, visible: false })));
      }
    }, setConnected);
    sock.current = s;

    const onKey = (e: KeyboardEvent) => {
      if (e.key === "f" || e.key === "F") return toggleFullscreen();
      s.send({ type: "key", key: keyName(e) });
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    const t = setTimeout(() => setHint(false), 6000);
    return () => { window.removeEventListener("keydown", onKey); clearTimeout(t); s.close(); };
  }, []);

  // drop fully faded-out layers
  useEffect(() => {
    if (layers.length > 2 || layers.some((l) => !l.visible)) {
      const t = setTimeout(() => setLayers((ls) => ls.filter((l) => l.visible).slice(-2)), 1500);
      return () => clearTimeout(t);
    }
  }, [layers]);

  return (
    <div className="stage" onDoubleClick={toggleFullscreen}>
      {layers.map((l) => (
        <div key={l.key} className={`layer ${l.visible ? "in" : "out"}`}>
          <img src={l.url} className="kb" style={l.kb} alt="" />
          {showCaption && l.caption && <div className="caption">{l.caption}</div>}
        </div>
      ))}
      {!connected && <div className="stage-offline">reconnecting…</div>}
      {hint && <div className="stage-hint">double-click or F — fullscreen</div>}
    </div>
  );
}

function toggleFullscreen() {
  if (document.fullscreenElement) document.exitFullscreen();
  else document.documentElement.requestFullscreen().catch(() => {});
}
