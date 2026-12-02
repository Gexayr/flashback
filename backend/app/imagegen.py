"""Image generation: Nano Banana (Gemini image models) or Imagen, with reference photos.

Latest wins: a finished image is shown only if no newer flashback has been shown meanwhile
and the screen wasn't cleared (epoch) since the scene was detected.
"""
from __future__ import annotations

import asyncio
import io
import logging
import time
import uuid
from pathlib import Path

from PIL import Image

from . import config, mock
from .hub import Flashback, hub, now_ms
from .prompts import image_prompt

log = logging.getLogger("imagegen")

MAX_IN_FLIGHT = 2
_sem = asyncio.Semaphore(MAX_IN_FLIGHT)
_client = None


def client():
    global _client
    if _client is None:
        from google import genai
        _client = genai.Client(api_key=config.API_KEY)
    return _client


# ---- reference photos ----------------------------------------------------
def save_ref(data: bytes) -> str:
    img = Image.open(io.BytesIO(data))
    img = img.convert("RGB")
    img.thumbnail((768, 768))
    name = f"{uuid.uuid4().hex[:10]}.jpg"
    img.save(config.REFS / name, "JPEG", quality=88)
    return name


def list_refs() -> list[str]:
    return sorted(p.name for p in config.REFS.glob("*.jpg"))


def _ref_parts():
    from google.genai import types
    return [types.Part.from_bytes(data=(config.REFS / n).read_bytes(), mime_type="image/jpeg")
            for n in list_refs()[:5]]


# ---- generation ----------------------------------------------------------
async def _gemini_image(prompt: str, aspect: str) -> bytes:
    from google.genai import types
    model = config.IMAGE_MODEL
    if model.startswith("imagen"):
        # Imagen can't take reference photos; it relies on the text description only.
        r = await client().aio.models.generate_images(
            model=model, prompt=prompt,
            config=types.GenerateImagesConfig(number_of_images=1, aspect_ratio=aspect))
        return r.generated_images[0].image.image_bytes
    r = await client().aio.models.generate_content(
        model=model, contents=[*_ref_parts(), prompt],
        config=types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(aspect_ratio=aspect)))
    for cand in r.candidates or []:
        for part in (cand.content.parts if cand.content else None) or []:
            if part.inline_data and part.inline_data.data:
                return part.inline_data.data
    reason = r.candidates[0].finish_reason if r.candidates else r.prompt_feedback
    raise RuntimeError(f"no image in response ({reason})")


def _no_free_quota(e: Exception) -> bool:
    msg = str(e)
    return "RESOURCE_EXHAUSTED" in msg and ("limit: 0" in msg or "free_tier" in msg.lower())


async def draw(fb: Flashback) -> None:
    """Generate the image for a flashback and push it to the stage."""
    s = config.Settings.load()
    epoch = hub.epoch
    await hub.push_flashback(fb)
    async with _sem:
        if epoch != hub.epoch:
            fb.status = "dropped"
            await hub.push_flashback(fb)
            return
        t0 = time.monotonic()
        try:
            if config.MOCK:
                data = await mock.image(fb.scene, s.style)
            else:
                try:
                    data = await _gemini_image(image_prompt(s, fb.scene, len(list_refs())), s.aspect_ratio)
                except Exception as e:  # noqa: BLE001
                    if not _no_free_quota(e):
                        raise
                    # free key: image models have quota 0 -> keep the show going with a placeholder
                    fb.error = "image model needs billing on the API key — placeholder shown"
                    data = await mock.image(fb.scene, s.style)
        except Exception as e:  # noqa: BLE001 - shown to the operator
            log.exception("image failed")
            fb.status, fb.error = "error", str(e)[:400]
            await hub.push_flashback(fb)
            return
        log.info("image %d in %.2fs", fb.id, time.monotonic() - t0)
    fb.t_image = now_ms()
    ext = "jpg" if data[:3] == b"\xff\xd8\xff" else "png"
    name = f"{fb.id:05d}-{uuid.uuid4().hex[:6]}.{ext}"
    Path(config.IMAGES / name).write_bytes(data)
    fb.url = f"/media/images/{name}"
    newer_shown = hub.current is not None and hub.current.id > fb.id
    if epoch != hub.epoch or newer_shown or not hub.on:
        fb.status = "dropped"
        await hub.push_flashback(fb)
        return
    fb.status = "ready"
    hub.current = fb
    await hub.to_stage({"type": "image", "id": fb.id, "url": fb.url, "caption": fb.caption})
    await hub.push_flashback(fb)


_tasks: set[asyncio.Task] = set()


def spawn(fb: Flashback) -> None:
    t = asyncio.get_running_loop().create_task(draw(fb))
    _tasks.add(t)  # keep a reference until done
    t.add_done_callback(_tasks.discard)
