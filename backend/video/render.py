"""Audio timeline + Ken Burns segments (ffmpeg) + subtitles -> one mp4.

One continuous audio track (exact sample math), video segments cut on the same timeline (frame counts from
rounded cumulative times, so no drift over hours), then concatenated without re-encoding."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import random
import subprocess
import textwrap
import wave
from pathlib import Path

log = logging.getLogger("video.render")

RATE = 24000
FPS = 25
W, H = 1280, 720
GAP_TURN = 0.45   # silence when the speaker changes
GAP_SAME = 0.15   # between two pieces of one long speech
LEAD = 0.5        # silence at the very start


def decode(path: Path) -> bytes:
    """Any audio file -> 24 kHz mono s16le PCM."""
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", str(RATE), "-"],
                          check=True, capture_output=True).stdout


def silence(sec: float) -> bytes:
    return b"\0\0" * int(sec * RATE)


def build_audio(shots: list[dict], out: Path) -> float:
    """Concatenates all pieces; sets shot start/end and piece start/end (seconds). Returns total length."""
    pcm = bytearray(silence(LEAD))
    prev = None
    for s in shots:
        s["start"] = len(pcm) / 2 / RATE if prev is not None else 0.0
        for p in s["pieces"]:
            if prev is not None:
                pcm += silence(GAP_TURN if p["first"] or p["speaker"] != prev else GAP_SAME)
            p["start"] = len(pcm) / 2 / RATE
            pcm += decode(p["audio"])
            p["end"] = len(pcm) / 2 / RATE
            prev = p["speaker"]
    pcm += silence(1.0)
    for a, b in zip(shots, shots[1:]):
        a["end"] = b["start"]
    shots[-1]["end"] = len(pcm) / 2 / RATE
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(pcm))
    return shots[-1]["end"]


def cues(shots: list[dict], width: int = 60, lines: int = 2) -> list[tuple[float, float, str]]:
    """Subtitle cues: each piece split into 1-2 line cues, time shared by text length."""
    out = []
    for s in shots:
        for p in s["pieces"]:
            parts = textwrap.wrap(p["text"], width)
            groups = [parts[i:i + lines] for i in range(0, len(parts), lines)]
            total = sum(len(" ".join(g)) for g in groups) or 1
            t = p["start"]
            for k, g in enumerate(groups):
                d = (p["end"] - p["start"]) * len(" ".join(g)) / total
                text = "\n".join(g)
                out.append((t, t + d, f"{p['speaker']}: {text}" if k == 0 else text))
                t += d
    return out


def ts(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def srt(cs: list[tuple[float, float, str]], offset: float = 0.0) -> str:
    return "".join(f"{i}\n{ts(a - offset)} --> {ts(b - offset)}\n{t}\n\n" for i, (a, b, t) in enumerate(cs, 1))


def kenburns(seed: int, frames: int) -> str:
    """Slow zoom in or out with a drift, picked per shot."""
    rnd = random.Random(seed)
    k = rnd.uniform(0.08, 0.16)
    z = f"1+{k:.3f}*on/{frames}" if rnd.random() < 0.6 else f"{1 + k:.3f}-{k:.3f}*on/{frames}"
    x0, x1, y0, y1 = (rnd.uniform(0.2, 0.8) for _ in range(4))
    x = f"(iw-iw/zoom)*({x0:.2f}+({x1 - x0:.2f})*on/{frames})"
    y = f"(ih-ih/zoom)*({y0:.2f}+({y1 - y0:.2f})*on/{frames})"
    return f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps={FPS}"


async def segment(s: dict, frames: int, seg_dir: Path, sub: str) -> Path:
    key = hashlib.sha1(f"{s['image'].name}|{frames}|{s['n']}|{sub}|{W}x{H}".encode()).hexdigest()[:16]
    out = seg_dir / f"{key}.mp4"
    if out.exists():
        return out
    dur = frames / FPS
    fade = min(0.35, dur / 4)
    vf = (f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},setsar=1,"
          f"{kenburns(s['n'], frames)},fade=t=in:st=0:d={fade:.2f},fade=t=out:st={dur - fade:.2f}:d={fade:.2f}")
    if sub:
        (seg_dir / f"{key}.srt").write_text(sub)
        vf += (f",subtitles={key}.srt:force_style='FontName=DejaVu Sans,FontSize=15,Outline=1.5,Shadow=0,"
               f"MarginV=28,BorderStyle=1'")
    tmp = seg_dir / f"{key}.tmp.mp4"
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-v", "error", "-y", "-i", str(s["image"]), "-vf", vf, "-frames:v", str(frames),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-threads", "2", "-an", tmp.name, cwd=seg_dir, stderr=asyncio.subprocess.PIPE)
    _, err = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg segment {s['n']}: {err.decode()[-500:]}")
    tmp.replace(out)
    (seg_dir / f"{key}.srt").unlink(missing_ok=True)
    return out


async def render(shots: list[dict], out_dir: Path, burn: bool) -> Path:
    seg_dir = out_dir / "seg"
    seg_dir.mkdir(exist_ok=True)
    audio = out_dir / "audio.wav"
    total = build_audio(shots, audio)
    cs = cues(shots)
    (out_dir / "video.srt").write_text(srt(cs))
    log.info("audio %.1f min, %d pictures, rendering…", total / 60, len(shots))
    sem = asyncio.Semaphore(max(1, (os.cpu_count() or 2) // 2))
    done = 0

    async def one(s):
        nonlocal done
        f0, f1 = round(s["start"] * FPS), round(s["end"] * FPS)
        sub = srt([(max(a, s["start"]), min(b, s["end"]), t) for a, b, t in cs
                   if a < s["end"] and b > s["start"]], s["start"]) if burn else ""
        async with sem:
            p = await segment(s, max(1, f1 - f0), seg_dir, sub)
        done += 1
        if done % 20 == 0 or done == len(shots):
            log.info("segments %d/%d", done, len(shots))
        return p

    segs = await asyncio.gather(*(one(s) for s in shots))
    lst = out_dir / "segments.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in segs))
    out = out_dir / "video.mp4"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(audio)]
    if burn:
        cmd += ["-map", "0:v", "-map", "1:a"]
    else:
        cmd += ["-i", str(out_dir / "video.srt"), "-map", "0:v", "-map", "1:a", "-map", "2:s", "-c:s", "mov_text"]
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out)]
    await asyncio.to_thread(subprocess.run, cmd, check=True)
    return out
