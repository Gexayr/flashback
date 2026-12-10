"""Shots -> one English scene description each (Gemini, batched) -> one picture each (painter of choice)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path

from app import config, imagegen, mock
from app.prompts import STYLES

log = logging.getLogger("video.director")

SCENE_MODEL = os.environ.get("VIDEO_SCENE_MODEL", os.environ.get("PHRASE_MODEL", "gemini-3.5-flash-lite"))
BATCH = 12
MAX_PEOPLE = {"openai": 3, "cloudflare": 4, "gemini": 4}  # photos per picture

DIRECTOR = """You are the art director of an illustrated video. The video is a discussion between these characters:
{cast}
{setting}
The discussion is split into numbered fragments; each fragment will be shown as ONE still illustration while its
audio plays. For every fragment write `scene`: one vivid English sentence, 20-40 words, describing a picture for it.
- Show what the fragment is about: either the speakers themselves arguing/reacting in the setting, or a visual of the
  story, example or idea they are talking about (with the characters in it), whichever is funnier and clearer.
- When a character appears in the picture, write their name EXACTLY as listed above, in the same alphabet (do not
  transliterate or translate: "Арам" stays "Арам"), so the illustrator draws the right face. Usually include the
  one who speaks. At most 3 named characters per picture.
- Concrete and visual: who, doing what, where, facial expressions, one funny detail. No quotes, no text in the image.
- Vary the composition from one fragment to the next (close-up, wide shot, different places).
Return JSON: [{{"id": <fragment id>, "scene": "..."}}] for every fragment, same ids.
"""


def _client():
    return imagegen.client()


async def describe(shots: list[dict], cast: dict, setting: str, cache: dict) -> None:
    """Fills shot["scene"]; cache maps hash(shot text) -> scene, saved by the caller."""
    from google.genai import types
    todo = [s for s in shots if s["key"] not in cache]
    log.info("scenes: %d shots, %d to describe", len(shots), len(todo))
    cast_txt = "\n".join(f"- {n}" + (f": {c['looks']}" if c.get("looks") else "") for n, c in cast.items())
    sys = DIRECTOR.format(cast=cast_txt, setting=f"Setting: {setting}\n" if setting else "")
    schema = {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "id": {"type": "INTEGER"}, "scene": {"type": "STRING"}}, "required": ["id", "scene"]}}
    prev = ""
    for b in range(0, len(todo), BATCH):
        batch = todo[b:b + BATCH]
        body = "\n\n".join(f"#{s['n']}\n" + "\n".join(f"{sp}: {t[:700]}" for sp, t in s["lines"]) for s in batch)
        if prev:
            body = f"(Picture of the previous fragment, for continuity: {prev})\n\n" + body
        for attempt in range(5):
            try:
                r = await _client().aio.models.generate_content(
                    model=SCENE_MODEL, contents=body,
                    config=types.GenerateContentConfig(system_instruction=sys, temperature=0.8,
                                                       response_mime_type="application/json",
                                                       response_schema=schema))
                got = {int(x["id"]): x["scene"].strip() for x in json.loads(r.text or "[]") if x.get("scene")}
                break
            except Exception as e:  # noqa: BLE001
                log.warning("scene batch failed, retry: %s", str(e)[:200])
                await asyncio.sleep(5 * 2 ** attempt)
        else:
            got = {}
        for s in batch:
            if s["n"] in got:
                cache[s["key"]] = got[s["n"]]
                prev = got[s["n"]]
        log.info("scenes %d/%d", min(b + BATCH, len(todo)), len(todo))
    for s in shots:
        # no scene (model failed): the speakers talking, still a usable picture
        s["scene"] = cache.get(s["key"]) or f"{' and '.join(dict.fromkeys(sp for sp, _ in s['lines']))} talking"


def style_text(style: str) -> str:
    return STYLES.get(style, style or STYLES["comic"])


def people(scene: str, cast: dict, limit: int) -> list[str]:
    return [n for n in cast if imagegen._mentions(scene, n)][:limit]


def prompt(scene: str, names: list[str], cast: dict, style: str, numbered: str) -> str:
    """numbered: how the model refers to photos ("Photo" for gpt-image/Gemini, "image" 0-based for FLUX.2)."""
    first = 0 if numbered == "image" else 1
    ref = [f"{numbered} {i + first}: {n}." for i, n in enumerate(n for n in names if cast[n].get("photos"))]
    looks = [f"{n}: {cast[n]['looks']}." for n in names if cast[n].get("looks")]
    txt = f"Art style: {style_text(style)}. Not a photograph, not photorealistic.\n"
    if ref:
        txt += ("The attached photos are ONLY face references — " + " ".join(ref) +
                " Redraw every pictured person in the art style, each face recognisable, never merge two people. ")
    if looks:
        txt += " ".join(looks)
    return (f"{txt}\nScene: {scene}\nWide 16:9 composition, characters large and clearly visible. "
            f"No text, letters, captions or speech bubbles.")


def photos(names: list[str], cast: dict, root: Path) -> list[Path]:
    return [root / c["photos"][0] for n in names if (c := cast[n]).get("photos")]


def image_key(painter: str, style: str, scene: str, files: list[Path]) -> str:
    sig = "|".join(f"{p.name}:{p.stat().st_mtime_ns}" for p in files)
    return hashlib.sha1(f"{painter}|{style}|{scene}|{sig}".encode()).hexdigest()[:16]


async def paint(painter: str, scene: str, cast: dict, style: str, root: Path) -> bytes:
    names = people(scene, cast, MAX_PEOPLE.get(painter, 0))
    if painter == "openai":
        return await imagegen.openai_request(prompt(scene, names, cast, style, "Photo"),
                                             imagegen._ref_jpegs([(str(p), "") for p in photos(names, cast, root)], 384),
                                             "1280x720")
    if painter == "cloudflare":
        return await imagegen.cloudflare_request(prompt(scene, names, cast, style, "image"),
                                                 imagegen._ref_jpegs([(str(p), "") for p in photos(names, cast, root)], 496),
                                                 1024, 576)
    if painter == "gemini":
        from google.genai import types
        parts = [types.Part.from_bytes(data=p.read_bytes(), mime_type="image/jpeg") for p in photos(names, cast, root)]
        return await imagegen.gemini_request(prompt(scene, names, cast, style, "Photo"), parts, "16:9")
    return await mock.image(scene, style)


async def paint_all(shots: list[dict], cast: dict, style: str, painter: str, root: Path, img_dir: Path) -> int:
    """Sets shot["image"] (path). Failed pictures get a placeholder that is not cached, so a re-run retries them."""
    for s in shots:
        files = photos(people(s["scene"], cast, MAX_PEOPLE.get(painter, 0)), cast, root)
        s["image"] = img_dir / f"{image_key(painter, style, s['scene'], files)}.jpg"
    todo = [s for s in shots if not s["image"].exists()]
    log.info("pictures: %d shots, %d to paint (%s)", len(shots), len(todo), painter)
    sem = asyncio.Semaphore(3 if painter == "openai" else 2)
    done = failed = 0

    async def one(s):
        nonlocal done, failed
        async with sem:
            for attempt in range(4):
                try:
                    data = await paint(painter, s["scene"], cast, style, root)
                    s["image"].write_bytes(data)
                    break
                except Exception as e:  # noqa: BLE001
                    log.warning("picture failed, retry: %s", str(e)[:200])
                    await asyncio.sleep(5 * 2 ** attempt)
            else:
                failed += 1
                s["image"] = img_dir / f"failed-{s['n']}.jpg"
                s["image"].write_bytes(await mock.image(s["scene"], style))
            done += 1
            if done % 10 == 0 or done == len(todo):
                log.info("pictures %d/%d", done, len(todo))

    await asyncio.gather(*(one(s) for s in todo))
    return failed
