"""Show state, WebSocket fan-out and the flashback log with per-stage timings."""
from __future__ import annotations

import asyncio
import itertools
import time
from dataclasses import asdict, dataclass, field

from fastapi import WebSocket


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class Flashback:
    id: int
    scene: str
    caption: str = ""
    source: str = "live"          # live | manual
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
                      cooldown: float = 0) -> Flashback | None:
        """Register a scene. Returns None when the cooldown rejects it."""
        t = time.monotonic()
        if not force and t - self._last_call < cooldown:
            return None
        self._last_call = t
        fb = Flashback(id=next(self._ids), scene=scene.strip(), caption=caption.strip(), source=source)
        if source == "live" and self.last_speech_ms and fb.t_call - self.last_speech_ms < 15000:
            fb.t_speech = self.last_speech_ms
        self.log = (self.log + [fb])[-60:]
        return fb

    def get(self, fb_id: int) -> Flashback | None:
        return next((f for f in self.log if f.id == fb_id), None)


hub = Hub()
