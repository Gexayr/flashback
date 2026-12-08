"""Show state, WebSocket fan-out and the flashback log with per-stage timings."""
from __future__ import annotations

import asyncio
import itertools
import time
from dataclasses import asdict, dataclass, field

from fastapi import WebSocket


def now_ms() -> int:
    return int(time.time() * 1000)


def public_error(e: object) -> str:
    """Short error for the control page without vendor/model names (details go to the server log)."""
    m = str(e)
    if "503" in m or "UNAVAILABLE" in m or "overloaded" in m.lower():
        return "speech service busy, retrying on the next phrase"
    if "429" in m or "RESOURCE_EXHAUSTED" in m:
        return "speech service quota exceeded"
    if "timeout" in m.lower():
        return "speech service timeout"
    return "speech recognition failed (see server log)"


@dataclass
class Flashback:
    id: int
    scene: str
    caption: str = ""
    source: str = "live"          # live | manual
    age: int = 0                  # comedian's age in the scene ("in 10th grade" -> 16); 0 = as now
    status: str = "drawing"       # drawing | ready | shown | dropped | error
    url: str = ""
    error: str = ""
    t_speech: int = 0             # last transcribed speech before the call (approx. phrase end)
    t_call: int = field(default_factory=now_ms)
    t_image: int = 0
    t_shown: int = 0

    def view(self) -> dict:
        d = asdict(self)
        base = self.t_speech or self.t_call
        d["lat"] = {
            "detect": self.t_call - self.t_speech if self.t_speech else None,
            "image": self.t_image - self.t_call if self.t_image else None,
            "total": self.t_shown - base if self.t_shown else None,
        }
        return d


class Hub:
    def __init__(self) -> None:
        self.stage: set[WebSocket] = set()
        self.control: set[WebSocket] = set()
        self.on = False                  # Flashback mode
        self.epoch = 0                   # bumps on OFF/clear: in-flight images of older epochs are dropped
        self.current: Flashback | None = None  # what the stage shows now
        self.log: list[Flashback] = []
        self.live_status = "idle"
        self.live_error = ""
        self.last_speech_ms = 0
        self._ids = itertools.count(1)
        self._last_call = 0.0

    # ---- sockets -------------------------------------------------------
    async def _send(self, sockets: set[WebSocket], msg: dict) -> None:
        dead = []
        for ws in list(sockets):
            try:
                await ws.send_json(msg)
            except Exception:  # noqa: BLE001 - closed socket
                dead.append(ws)
        for ws in dead:
            sockets.discard(ws)

    async def to_stage(self, msg: dict) -> None:
        await self._send(self.stage, msg)

    async def to_control(self, msg: dict) -> None:
        await self._send(self.control, msg)

    async def to_all(self, msg: dict) -> None:
        await asyncio.gather(self.to_stage(msg), self.to_control(msg))

    def state(self) -> dict:
        return {"type": "state", "on": self.on, "live": self.live_status, "live_error": self.live_error,
                "stage_screens": len(self.stage),
                "current": self.current.view() if self.current else None}

    async def push_state(self) -> None:
        await self.to_all(self.state())

    async def push_flashback(self, fb: Flashback) -> None:
        if fb not in self.log:        # deleted by the operator: don't resurrect it on the control page
            return
        await self.to_control({"type": "flashback", "fb": fb.view()})

    # ---- show control --------------------------------------------------
    async def set_on(self, on: bool) -> None:
        if self.on == on:
            return
        self.on = on
        if not on:
            await self.clear()
        await self.push_state()

    async def clear(self) -> None:
        self.epoch += 1
        self.current = None
        for fb in self.log:
            if fb.status == "drawing":
                fb.status = "dropped"
                await self.push_flashback(fb)
        await self.to_stage({"type": "clear"})
        await self.push_state()

    def new_flashback(self, scene: str, caption: str, source: str, force: bool = False,
                      cooldown: float = 0, age: int = 0) -> Flashback | None:
        """Register a scene. Returns None when the cooldown rejects it."""
        t = time.monotonic()
        if not force and t - self._last_call < cooldown:
            return None
        self._last_call = t
        fb = Flashback(id=next(self._ids), scene=scene.strip(), caption=caption.strip(), source=source,
                      age=age if 0 < age < 100 else 0)
        if source == "live" and self.last_speech_ms and fb.t_call - self.last_speech_ms < 15000:
            fb.t_speech = self.last_speech_ms
        self.log = (self.log + [fb])[-60:]
        return fb

    def showable(self) -> list[Flashback]:
        """Flashbacks that have an image (in log order), for replay / prev / next."""
        return [f for f in self.log if f.url and f.status in ("ready", "shown", "dropped")]

    async def show(self, fb: Flashback) -> None:
        """Put an already generated image on the stage (operator's choice beats images still drawing)."""
        self.epoch += 1               # in-flight images must not replace what the operator picked
        if not self.on:
            self.on = True
        self.current = fb
        if fb.status == "dropped":
            fb.status = "ready"
        await self.to_stage({"type": "image", "id": fb.id, "url": fb.url, "caption": fb.caption})
        await self.push_flashback(fb)
        await self.push_state()

    async def step(self, delta: int) -> None:
        """Previous (-1) / next (+1) generated image; from a black screen both start at the latest."""
        items = self.showable()
        if not items:
            return
        ids = [f.id for f in items]
        if self.current is None or self.current.id not in ids:
            target = items[-1]
        else:
            i = ids.index(self.current.id) + delta
            if i < 0 or i >= len(items):
                return
            target = items[i]
        await self.show(target)

    async def remove(self, fb_id: int) -> Flashback | None:
        """Delete a card from the log; if it is on the stage, the stage goes black."""
        fb = self.get(fb_id)
        if not fb:
            return None
        self.log.remove(fb)
        await self.to_control({"type": "removed", "id": fb_id})
        if self.current is fb:
            self.current = None
            await self.to_stage({"type": "clear"})
            await self.push_state()
        return fb

    def get(self, fb_id: int) -> Flashback | None:
        return next((f for f in self.log if f.id == fb_id), None)


hub = Hub()
