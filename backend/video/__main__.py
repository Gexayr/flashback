"""Illustrated discussion video from a script.

    python -m video /data/video/<name> [--limit 30] [--painter openai|cloudflare|gemini|placeholder] [--burn]

Project folder:
    script.txt     "Name: text" lines (hy / ru / en, mixed is fine); lines without "Name:" continue the speaker
    photos/        optional face photos, file name starts with the character's name: Aram.jpg, Aram 2.jpg
    project.json   created on the first run: style, setting, painter, seconds per picture, and per character
                   voice / manner / looks / photos. Edit it and re-run; voices stay fixed once assigned.
Everything generated is cached by content in out/, so a re-run (after a failure or an edit) pays only for what changed.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import sys
import time
from pathlib import Path

from app import config

from . import director, render, script, tts

log = logging.getLogger("video")

DEFAULTS = {
    "style": "comic",          # comic | caricature | cartoon | sketch | any text
    "setting": "",             # e.g. "a late-night TV talk show studio with a round table"
    "painter": "",             # openai (Picasso) | cloudflare (Van Gogh) | gemini (Da Vinci) | placeholder
    "tts": "",                 # openai | gemini
    "seconds_per_picture": 20,
    "cast": {},
}


def load_project(root: Path, names: list[str]) -> dict:
    f = root / "project.json"
    prj = {**DEFAULTS, **(json.loads(f.read_text()) if f.exists() else {})}
    prj["painter"] = prj["painter"] or ("openai" if config.OPENAI_API_KEY else "cloudflare")
    prj["tts"] = prj["tts"] or tts.default_provider()
    voices = tts.VOICES[prj["tts"]]
    cast = prj["cast"]
    used = {c.get("voice") for c in cast.values()}
    for n in names:
        if n not in cast:
            cast[n] = {"voice": "", "manner": "", "looks": "", "photos": []}
        c = cast[n]
        if not c.get("voice") or c["voice"] not in voices:
            c["voice"] = next((v for v in voices if v not in used), voices[len(used) % len(voices)])
            used.add(c["voice"])
        if not c.get("photos"):
            c["photos"] = sorted(str(p.relative_to(root)) for p in (root / "photos").glob("*")
                                 if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
                                 and p.stem.lower().startswith(n.lower()))
    f.write_text(json.dumps(prj, ensure_ascii=False, indent=2))
    return prj


def make_shots(pieces: list[dict], seconds: float) -> list[dict]:
    """Groups consecutive pieces until a shot has about `seconds` of speech."""
    shots, cur, dur = [], [], 0.0
    for p in pieces:
        cur.append(p)
        dur += p["dur"]
        if dur >= seconds:
            shots.append(cur)
            cur, dur = [], 0.0
    if cur:
        if shots and dur < seconds / 3:
            shots[-1] += cur
        else:
            shots.append(cur)
    out = []
    for n, ps in enumerate(shots, 1):
        lines = [(p["speaker"], p["text"]) for p in ps]
        key = hashlib.sha1(json.dumps(lines, ensure_ascii=False).encode()).hexdigest()[:16]
        out.append({"n": n, "pieces": ps, "lines": lines, "key": key})
    return out


def wav_seconds(path: Path) -> float:
    return len(render.decode(path)) / 2 / render.RATE


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project", type=Path)
    ap.add_argument("--limit", type=int, default=0, help="only the first N speeches (a cheap test)")
    ap.add_argument("--painter", help="override project.json painter")
    ap.add_argument("--burn", action="store_true", help="burn subtitles into the picture (default: subtitle track)")
    ap.add_argument("--no-video", action="store_true", help="stop after speech, scenes and pictures")
    a = ap.parse_args()
    root = a.project.resolve()
    out = root / "out"
    for d in ("audio", "img"):
        (out / d).mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    raw = (root / "script.txt").read_text(encoding="utf-8")
    known = list(json.loads((root / "project.json").read_text()).get("cast", {})) \
        if (root / "project.json").exists() else []
    utt = script.parse(raw, known)
    if a.limit:
        utt = utt[:a.limit]
    names = list(dict.fromkeys(sp for sp, _ in utt))
    prj = load_project(root, names)
    if a.painter:
        prj["painter"] = a.painter
    cast = {n: prj["cast"][n] for n in names}
    log.info("%d speeches, %d characters: %s", len(utt), len(names),
             ", ".join(f"{n} ({c['voice']}, {len(c['photos'])} photo)" for n, c in cast.items()))

    # 1. speech
    pieces, jobs = [], []
    for ch in script.chunks(utt):
        c = cast[ch.speaker]
        path = out / "audio" / f"{tts.key(prj['tts'], c['voice'], c.get('manner', ''), ch.text, ch.lang)}.wav"
        pieces.append({"speaker": ch.speaker, "text": ch.text, "first": ch.first, "audio": path})
        jobs.append((path, c["voice"], c.get("manner", ""), ch.text, ch.lang))
    failed = await tts.speak_all(jobs, prj["tts"])
    if failed:
        sys.exit(f"{failed} speech pieces failed; run again to retry them")
    durs_file = out / "durations.json"
    durs = json.loads(durs_file.read_text()) if durs_file.exists() else {}
    for p in pieces:
        if p["audio"].name not in durs:
            durs[p["audio"].name] = wav_seconds(p["audio"])
        p["dur"] = durs[p["audio"].name]
    durs_file.write_text(json.dumps(durs))

    # 2. scenes
    shots = make_shots(pieces, float(prj["seconds_per_picture"]))
    scenes_file = out / "scenes.json"
    scenes = json.loads(scenes_file.read_text()) if scenes_file.exists() else {}
    await director.describe(shots, cast, prj.get("setting", ""), scenes)
    scenes_file.write_text(json.dumps(scenes, ensure_ascii=False, indent=1))

    # 3. pictures
    failed = await director.paint_all(shots, cast, prj["style"], prj["painter"], root, out / "img")
    (out / "shots.json").write_text(json.dumps(
        [{"n": s["n"], "scene": s["scene"], "image": s["image"].name, "lines": s["lines"]} for s in shots],
        ensure_ascii=False, indent=1))
    if failed:
        log.warning("%d pictures failed: placeholders used; run again to retry them", failed)
    if a.no_video:
        return

    # 4. video
    video = await render.render(shots, out, a.burn)
    log.info("done in %.0f s: %s", time.time() - t0, video)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(main())
