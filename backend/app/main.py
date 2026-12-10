"""FastAPI app: REST for setup, WebSockets for control (audio + keys) and stage (display)."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, imagegen
from .hub import hub, now_ms
from .live import runner
from .prompts import STYLES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("app")

app = FastAPI(title="Flashback")
WEB = Path(os.environ.get("WEB_DIR", Path(__file__).resolve().parents[2] / "web" / "dist"))


# ---- show actions ----------------------------------------------------------
async def set_on(on: bool) -> None:
    if not on and hub.on:
        runner.end_of_stream()
    await hub.set_on(on)


async def handle_key(key: str) -> None:
    s = config.Settings.load()
    if key in s.keys_toggle:
        await set_on(not hub.on)
    elif key in s.keys_clear:
        await set_on(False)
    elif key in s.keys_prev:
        await hub.step(-1)
    elif key in s.keys_next:
        await hub.step(1)


async def manual_scene(scene: str, caption: str = "", age: int = 0) -> int:
    if not scene.strip():
        raise HTTPException(400, "empty scene")
    if not hub.on:
        await set_on(True)
    fb = hub.new_flashback(scene, caption, "manual", force=True, age=age)
    imagegen.spawn(fb)
    return fb.id


# ---- REST ------------------------------------------------------------------
class SettingsIn(BaseModel):
    style: str | None = None
    custom_style: str | None = None
    language: str | None = None
    comedian_name: str | None = None
    comedian_notes: str | None = None
    ref_names: dict[str, str] | None = None
    cooldown: float | None = None
    aspect_ratio: str | None = None
    image_provider: str | None = None
    keys_toggle: list[str] | None = None
    keys_clear: list[str] | None = None
    keys_prev: list[str] | None = None
    keys_next: list[str] | None = None


class SceneIn(BaseModel):
    scene: str
    caption: str = ""
    age: int = 0  # comedian's age in the scene, 0 = now


class ToggleIn(BaseModel):
    on: bool | None = None


@app.get("/api/state")
async def get_state():
    return {
        "settings": config.Settings.load().to_dict(),
        "styles": list(STYLES),
        "refs": imagegen.list_refs(),
        "mock": config.MOCK,
        "models": {"live": config.LIVE_MODEL, "image": config.IMAGE_MODEL, "cloudflare": config.CF_IMAGE_MODEL,
                   "openai": config.OPENAI_IMAGE_MODEL,
                   "local": config.LOCAL_IMAGE_URL},
        "providers": config.provider_ready(),
        "state": hub.state(),
        "log": [f.view() for f in hub.log],
    }


@app.put("/api/settings")
async def put_settings(body: SettingsIn):
    s = config.Settings.load()
    before = (s.language, s.comedian_name, s.ref_names)
    if body.image_provider is not None and body.image_provider not in config.PROVIDERS:
        raise HTTPException(400, f"unknown image provider {body.image_provider}")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(s, k, v)
    s.save()
    if (s.language, s.comedian_name, s.ref_names) != before:  # Live keeps its system instruction
        await runner.restart()
    return s.to_dict()


@app.post("/api/refs")
async def upload_refs(files: list[UploadFile]):
    names = []
    for f in files:
        try:
            names.append(imagegen.save_ref(await f.read()))
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"{f.filename}: not an image ({e})") from e
    return {"refs": imagegen.list_refs(), "added": names}


@app.delete("/api/refs/{name}")
async def delete_ref(name: str):
    p = config.REFS / Path(name).name
    if p.exists():
        p.unlink()
    s = config.Settings.load()
    if s.ref_names.pop(p.name, None) is not None:
        s.save()
    return {"refs": imagegen.list_refs(), "settings": s.to_dict()}


@app.post("/api/toggle")
async def toggle(body: ToggleIn):
    await set_on(not hub.on if body.on is None else body.on)
    return hub.state()


@app.post("/api/clear")
async def clear():
    await hub.clear()
    return hub.state()


@app.post("/api/show/{fb_id}")
async def show(fb_id: int):
    fb = hub.get(fb_id)
    if not fb or not fb.url:
        raise HTTPException(404, "no image for this flashback")
    await hub.show(fb)
    return hub.state()


@app.delete("/api/flashbacks/{fb_id}")
async def delete_flashback(fb_id: int):
    fb = await hub.remove(fb_id)
    if not fb:
        raise HTTPException(404, "no such flashback")
    if fb.url:
        (config.IMAGES / fb.url.rsplit("/", 1)[-1]).unlink(missing_ok=True)
    return hub.state()


@app.post("/api/step/{delta}")
async def step(delta: int):
    await hub.step(1 if delta > 0 else -1)
    return hub.state()


@app.post("/api/scene")
async def scene(body: SceneIn):
    return {"id": await manual_scene(body.scene, body.caption, body.age)}


# ---- WebSockets ------------------------------------------------------------
@app.websocket("/ws/stage")
async def ws_stage(ws: WebSocket):
    await ws.accept()
    hub.stage.add(ws)
    await hub.push_state()
    if hub.current and hub.current.url:
        await ws.send_json({"type": "image", "id": hub.current.id, "url": hub.current.url,
                            "caption": hub.current.caption, "instant": True})
    try:
        while True:
            msg = await ws.receive_json()
            if msg.get("type") == "shown":
                fb = hub.get(int(msg.get("id", 0)))
                if fb and not fb.t_shown:
                    fb.t_shown, fb.status = now_ms(), "shown"
                    await hub.push_flashback(fb)
            elif msg.get("type") == "key":
                await handle_key(str(msg.get("key", "")))
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass
    finally:
        hub.stage.discard(ws)
        await hub.push_state()


@app.websocket("/ws/control")
async def ws_control(ws: WebSocket):
    """Binary frames = PCM16 16 kHz mono audio; text frames = JSON commands."""
    await ws.accept()
    hub.control.add(ws)
    mic = False
    await ws.send_json(hub.state())
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes"):
                if mic:
                    runner.push(msg["bytes"])
                continue
            data = json.loads(msg.get("text") or "{}")
            kind = data.get("type")
            if kind == "mic":
                if data.get("on") and not mic:
                    mic = True
                    await runner.acquire()
                elif not data.get("on") and mic:
                    mic = False
                    await runner.release()
            elif kind == "key":
                await handle_key(str(data.get("key", "")))
            elif kind == "show":
                fb = hub.get(int(data.get("id", 0)))
                if fb and fb.url:
                    await hub.show(fb)
            elif kind == "step":
                await hub.step(1 if int(data.get("delta", 1)) > 0 else -1)
            elif kind == "toggle":
                await set_on(not hub.on if data.get("on") is None else bool(data["on"]))
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass
    finally:
        hub.control.discard(ws)
        if mic:
            await runner.release()


# ---- static ------------------------------------------------------------------
app.mount("/media/images", StaticFiles(directory=config.IMAGES), name="images")
app.mount("/media/refs", StaticFiles(directory=config.REFS), name="refs")

if WEB.is_dir():
    app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")

    @app.get("/{path:path}")
    async def spa(path: str):
        f = WEB / path
        if path and f.is_file() and WEB in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(WEB / "index.html")
