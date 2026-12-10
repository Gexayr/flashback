"""Text to speech, one voice per character. Cached by content hash: re-running never pays twice."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import wave
from pathlib import Path

import httpx

from app import config

log = logging.getLogger("video.tts")

OPENAI_TTS_MODEL = os.environ.get("OPENAI_TTS_MODEL", "gpt-4o-mini-tts")
GEMINI_TTS_MODEL = os.environ.get("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
VOICES = {
    "openai": ["ash", "coral", "onyx", "nova", "echo", "shimmer", "sage", "ballad", "fable", "alloy", "verse"],
    "gemini": ["Puck", "Kore", "Charon", "Aoede", "Fenrir", "Leda", "Orus", "Zephyr", "Enceladus", "Despina"],
}
LANGS = {"hy": "Eastern Armenian", "ru": "Russian", "en": "English"}


def default_provider() -> str:
    return "openai" if config.OPENAI_API_KEY else "gemini"


def instructions(lang: str, manner: str) -> str:
    return (f"Speak {LANGS.get(lang, lang)} with native pronunciation. This is a lively discussion between "
            f"several people; sound natural and conversational, not like a narrator. {manner}".strip())


def key(provider: str, voice: str, manner: str, text: str, lang: str) -> str:
    model = OPENAI_TTS_MODEL if provider == "openai" else GEMINI_TTS_MODEL
    return hashlib.sha1(f"{provider}|{model}|{voice}|{manner}|{lang}|{text}".encode()).hexdigest()[:16]


async def _openai(c: httpx.AsyncClient, voice: str, manner: str, text: str, lang: str) -> bytes:
    r = await c.post("https://api.openai.com/v1/audio/speech",
                     headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}"},
                     json={"model": OPENAI_TTS_MODEL, "voice": voice, "input": text, "response_format": "wav",
                           "instructions": instructions(lang, manner)})
    if r.status_code != 200:
        raise RuntimeError(f"OpenAI TTS {r.status_code}: {r.text[:300]}")
    return r.content


async def _gemini(c: httpx.AsyncClient, voice: str, manner: str, text: str, lang: str) -> bytes:
    body = {"contents": [{"parts": [{"text": f"{instructions(lang, manner)}\nSay exactly this:\n{text}"}]}],
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
    r = await c.post(f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_TTS_MODEL}:generateContent",
                     headers={"x-goog-api-key": config.API_KEY}, json=body)
    if r.status_code != 200:
        raise RuntimeError(f"Gemini TTS {r.status_code}: {r.text[:300]}")
    pcm = base64.b64decode(r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
    return pcm_to_wav(pcm, 24000)


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    import io
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


async def speak_all(jobs: list[tuple[Path, str, str, str, str]], provider: str) -> int:
    """jobs: (out_path, voice, manner, text, lang). Skips existing files. Returns how many failed."""
    todo = [j for j in jobs if not j[0].exists()]
    log.info("speech: %d pieces, %d cached, %d to make (%s)", len(jobs), len(jobs) - len(todo), len(todo), provider)
    sem = asyncio.Semaphore(6 if provider == "openai" else 2)
    fn = _openai if provider == "openai" else _gemini
    done = failed = 0

    async def one(c, job):
        nonlocal done, failed
        path, voice, manner, text, lang = job
        async with sem:
            for attempt in range(5):
                try:
                    data = await fn(c, voice, manner, text, lang)
                    tmp = path.with_suffix(".tmp")
                    tmp.write_bytes(data)
                    tmp.replace(path)
                    break
                except Exception as e:  # noqa: BLE001
                    wait = 5 * 2 ** attempt
                    log.warning("speech failed (%s), retry in %ds: %s", voice, wait, str(e)[:200])
                    await asyncio.sleep(wait)
            else:
                failed += 1
            done += 1
            if done % 20 == 0 or done == len(todo):
                log.info("speech %d/%d", done, len(todo))

    async with httpx.AsyncClient(timeout=180) as c:
        await asyncio.gather(*(one(c, j) for j in todo))
    return failed
