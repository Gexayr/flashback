"""Image generation with reference photos. Providers (switch on the control page):
gemini (Nano Banana), openai (gpt-image), cloudflare (Workers AI FLUX.2 klein), local (local-gen/ service on a GPU machine),
placeholder. If the chosen provider fails, a placeholder with the scene text keeps the show going.

Latest wins: a finished image is shown only if no newer flashback has been shown meanwhile
and the screen wasn't cleared (epoch) since the scene was detected.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
import time
import uuid
from pathlib import Path

from PIL import Image

from . import config, mock
from .hub import Flashback, hub, now_ms
from .prompts import image_prompt, openai_prompt, ref_name, ref_prompt, short_prompt, with_age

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


def _mentions(scene: str, name: str) -> bool:
    """Is this character in the scene? Any word of the name with 3+ letters counts ("Aram" for "uncle Aram")."""
    words = [w for w in re.split(r"[^\w]+", name.lower()) if len(w) >= 3] or [name.lower()]
    return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", scene.lower()) for w in words)


def refs_for_scene(s: config.Settings, scene: str, limit: int, main_max: int = 2) -> list[tuple[str, str]]:
    """(file, name) of the photos to send: the comedian's (up to main_max) first, then one photo of each other
    character the scene mentions, so mom and the friend don't end up in every picture, merged. name "" = comedian."""
    files = list_refs()
    main = [(f, "") for f in files if not ref_name(s, f)]
    others, seen = [], set()
    for f in files:
        n = ref_name(s, f)
        if n and n.lower() not in seen and _mentions(scene, n):
            seen.add(n.lower())
            others.append((f, n))
    keep_main = max(1, min(main_max, limit - len(others))) if main else 0
    chosen = (main[:keep_main] + others)[:limit]
    log.info("photos for the scene: %s", ", ".join(n or "comedian" for _, n in chosen) or "none")
    return chosen


def _ref_parts(refs: list[tuple[str, str]]):
    from google.genai import types
    return [types.Part.from_bytes(data=(config.REFS / f).read_bytes(), mime_type="image/jpeg") for f, _ in refs]


def _ref_jpegs(refs: list[tuple[str, str]], max_side: int) -> list[bytes]:
    out = []
    for n, _ in refs:
        img = Image.open(config.REFS / n)  # absolute paths pass through: REFS / "/x/y.jpg" == "/x/y.jpg"
        img.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=90)
        out.append(buf.getvalue())
    return out


def _size(aspect: str, width: int) -> tuple[int, int]:
    a, b = (int(x) for x in aspect.split(":"))
    h = round(width * b / a / 64) * 64  # multiples of 64 suit diffusion models
    return width, max(256, h)


# ---- providers -----------------------------------------------------------
async def _gemini_image(s: config.Settings, scene: str) -> bytes:
    from google.genai import types
    model, aspect = config.IMAGE_MODEL, s.aspect_ratio
    refs = refs_for_scene(s, scene, 5, 3)
    prompt = image_prompt(s, scene, refs)
    if model.startswith("imagen"):
        # Imagen can't take reference photos; it relies on the text description only.
        r = await client().aio.models.generate_images(
            model=model, prompt=prompt,
            config=types.GenerateImagesConfig(number_of_images=1, aspect_ratio=aspect))
        return r.generated_images[0].image.image_bytes
    return await gemini_request(prompt, _ref_parts(refs), aspect)


async def gemini_request(prompt: str, parts: list, aspect: str) -> bytes:
    """Nano Banana: reference photos (genai Parts) + prompt -> image bytes."""
    from google.genai import types
    r = await client().aio.models.generate_content(
        model=config.IMAGE_MODEL, contents=[*parts, prompt],
        config=types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(aspect_ratio=aspect)))
    for cand in r.candidates or []:
        for part in (cand.content.parts if cand.content else None) or []:
            if part.inline_data and part.inline_data.data:
                return part.inline_data.data
    reason = r.candidates[0].finish_reason if r.candidates else r.prompt_feedback
    raise RuntimeError(f"no image in response ({reason})")


async def _cloudflare_image(s: config.Settings, scene: str) -> bytes:
    import httpx
    if not (config.CF_ACCOUNT_ID and config.CF_API_TOKEN):
        raise RuntimeError("Cloudflare not configured: set CF_ACCOUNT_ID and CF_API_TOKEN in .env")
    url = (f"https://api.cloudflare.com/client/v4/accounts/{config.CF_ACCOUNT_ID}"
           f"/ai/run/{config.CF_IMAGE_MODEL}")
    auth = {"Authorization": f"Bearer {config.CF_API_TOKEN}"}
    if "flux-2" not in config.CF_IMAGE_MODEL:
        # older models (flux-1-schnell, sdxl…): JSON in, text only — no reference photos
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(url, headers=auth, json={"prompt": ref_prompt(s, scene, []), "steps": 4})
        return _cf_result(r)
    chosen = refs_for_scene(s, scene, 4, 2)
    refs = _ref_jpegs(chosen, 496)  # FLUX.2 on Workers AI: up to 4 inputs, each < 512x512
    return await cloudflare_request(ref_prompt(s, scene, chosen), refs, *_size(s.aspect_ratio, config.CF_IMAGE_WIDTH))


async def cloudflare_request(prompt: str, refs: list[bytes], w: int, h: int) -> bytes:
    """FLUX.2 on Workers AI: prompt + photos (JPEG bytes, each < 512x512, max 4) -> image bytes."""
    import httpx
    url = (f"https://api.cloudflare.com/client/v4/accounts/{config.CF_ACCOUNT_ID}"
           f"/ai/run/{config.CF_IMAGE_MODEL}")
    auth = {"Authorization": f"Bearer {config.CF_API_TOKEN}"}
    files = [(f"input_image_{i}", (f"ref{i}.jpg", b, "image/jpeg")) for i, b in enumerate(refs)]
    data = {"prompt": prompt, "width": str(w), "height": str(h)}
    async with httpx.AsyncClient(timeout=60) as c:
        # multipart even with no reference photos: this model accepts only form data
        r = await c.post(url, headers=auth, data=data, files=files or [("_", ("", b"", "text/plain"))])
    return _cf_result(r)


def _cf_result(r) -> bytes:
    import base64
    if r.headers.get("content-type", "").startswith("image/"):
        return r.content
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200 or body.get("success") is False:
        raise RuntimeError(f"Cloudflare {r.status_code}: {body.get('errors') or r.text[:300]}")
    img = (body.get("result") or body).get("image")
    if not img:
        raise RuntimeError(f"Cloudflare: no image in response {str(body)[:200]}")
    return base64.b64decode(img)


async def _openai_image(s: config.Settings, scene: str, age: int) -> bytes:
    """gpt-image: with reference photos -> /images/edits (photos as input images), else /images/generations."""
    if not config.OPENAI_API_KEY:
        raise RuntimeError("OpenAI not configured: set OPENAI_API_KEY in .env")
    a, b = (int(x) for x in s.aspect_ratio.split(":"))
    # smallest sizes the model accepts (min pixel budget); 1280x720: ~446 output tokens vs 664 at 1536x1024
    size = "1280x720" if a > b else "720x1280" if a < b else "1024x1024"
    # input tokens grow with photo size and count: 384px ~430 tokens each, 768px ~770
    chosen = refs_for_scene(s, scene, 3, 2)
    return await openai_request(openai_prompt(s, scene, age, chosen), _ref_jpegs(chosen, 384), size)


async def openai_request(prompt: str, refs: list[bytes], size: str) -> bytes:
    """gpt-image: prompt + photos (JPEG bytes) -> image bytes. With photos -> /images/edits."""
    import base64

    import httpx
    params = {"model": config.OPENAI_IMAGE_MODEL, "prompt": prompt, "size": size,
              "quality": config.OPENAI_IMAGE_QUALITY, "output_format": "jpeg", "n": "1"}
    auth = {"Authorization": f"Bearer {config.OPENAI_API_KEY}"}
    async with httpx.AsyncClient(timeout=120) as c:
        if refs:
            files = [("image[]", (f"ref{i}.jpg", b, "image/jpeg")) for i, b in enumerate(refs)]
            r = await c.post("https://api.openai.com/v1/images/edits", headers=auth, data=params, files=files)
        else:
            r = await c.post("https://api.openai.com/v1/images/generations", headers=auth,
                             json={**params, "n": 1})
    if r.status_code != 200:
        try:
            msg = r.json()["error"]["message"]
        except Exception:  # noqa: BLE001
            msg = r.text
        raise RuntimeError(f"OpenAI {r.status_code}: {msg[:300]}")
    return base64.b64decode(r.json()["data"][0]["b64_json"])


async def _local_image(s: config.Settings, scene: str) -> bytes:
    import httpx
    if not config.LOCAL_IMAGE_URL:
        raise RuntimeError("local generator not configured: set LOCAL_IMAGE_URL in .env")
    # IP-Adapter takes one face: only the comedian's photos
    refs = _ref_jpegs([r for r in refs_for_scene(s, scene, 4, 4) if not r[1]], 512)
    w, h = _size(s.aspect_ratio, 1024)
    files = [(f"ref_{i}", (f"ref{i}.jpg", b, "image/jpeg")) for i, b in enumerate(refs)]
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.post(f"{config.LOCAL_IMAGE_URL}/generate",
                         data={"prompt": short_prompt(s, scene), "width": str(w), "height": str(h)},
                         files=files or None)
    if r.status_code != 200:
        raise RuntimeError(f"local generator {r.status_code}: {r.text[:300]}")
    return r.content


async def generate(s: config.Settings, scene: str, age: int = 0) -> bytes:
    p = s.image_provider
    if p == "openai":
        return await _openai_image(s, scene, age)
    scene = with_age(scene, age)
    if config.MOCK and p == "gemini" or p == "placeholder":
        return await mock.image(scene, s.style)
    if p == "cloudflare":
        return await _cloudflare_image(s, scene)
    if p == "local":
        return await _local_image(s, scene)
    return await _gemini_image(s, scene)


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
            try:
                data = await generate(s, fb.scene, fb.age)
            except Exception as e:  # noqa: BLE001
                # keep the show going: placeholder with the scene, error visible on the control page
                log.warning("%s image failed: %s", s.image_provider, str(e)[:300])
                # details stay in the server log; the control page shows only the painter name
                painter = config.PAINTERS.get(s.image_provider, s.image_provider)
                why = ("no paid quota" if _no_free_quota(e) else "flagged by the content filter"
                       if "flagged" in str(e) or "safety" in str(e).lower() else "failed")
                fb.error = f"{painter}: {why} — placeholder shown"
                data = await mock.image(fb.scene, s.style)
        except Exception as e:  # noqa: BLE001 - shown to the operator
            log.exception("image failed")
            fb.status, fb.error = "error", str(e)[:400]
            await hub.push_flashback(fb)
            return
        log.info("image %d (%s) in %.2fs", fb.id, s.image_provider, time.monotonic() - t0)
    fb.t_image = now_ms()
    if fb not in hub.log:             # deleted while drawing
        return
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
