"""Phrase mode: used when the Live API isn't available for the key (free tier).

Audio is cut into phrases by an energy VAD (Segmenter, from voice-translator), each phrase goes as a WAV
to a regular Gemini model with the `show_flashback` tool plus the story so far as context.
Slower than Live by ~0.5-1 s, but works on the free tier.

If ASR_MODEL is set (default gpt-transcribe when OPENAI_API_KEY exists) the phrase is first transcribed by
OpenAI — on Armenian it is far better (word error rate 4% vs 20% for flash-lite, 0.7 s) — and Gemini gets
only the text to pick the scene.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import wave

import numpy as np

from . import config, imagegen
from .hub import hub, now_ms, public_error
from .prompts import cast, system_instruction

log = logging.getLogger("phrases")

PHRASE_MODEL = os.environ.get("PHRASE_MODEL", "gemini-3.5-flash-lite")
PAUSE = float(os.environ.get("PHRASE_PAUSE", "0.6"))     # silence that ends a phrase, s
ASR_MODEL = os.environ.get("ASR_MODEL", "gpt-transcribe" if config.OPENAI_API_KEY else "").strip()
MAX_LEN = float(os.environ.get("PHRASE_MAX_LEN", "8"))   # force a cut, s
MIN_LEN = 0.8                                            # shorter phrases are ignored (coughs, "ok")
SR, FRAME = 16000, 320                                   # 20 ms frames


class Segmenter:
    """Energy VAD with an adaptive noise floor (same as voice-translator/translator/audio.py).

    feed() takes 20 ms float frames, returns a finished phrase when the speaker pauses for `pause`
    seconds or talks for `max_len` seconds non-stop.
    """

    def __init__(self, pause: float, max_len: float, min_len: float):
        self.pause_frames = max(1, int(pause * SR / FRAME))
        self.max_frames = int(max_len * SR / FRAME)
        self.min_frames = int(min_len * SR / FRAME)
        self.preroll = 10
        self.floor = 0.003
        self.buf: list[np.ndarray] = []
        self.history: list[np.ndarray] = []
        self.speaking = False
        self.voiced_run = 0
        self.silent_run = 0

    def feed(self, frame: np.ndarray):
        rms = float(np.sqrt(np.mean(frame * frame)) + 1e-9)
        is_voice = rms > max(self.floor * 3.0, 0.008)
        if not self.speaking:
            self.floor = 0.95 * self.floor + 0.05 * min(rms, 0.05)
            self.history = (self.history + [frame])[-self.preroll:]
            self.voiced_run = self.voiced_run + 1 if is_voice else 0
            if self.voiced_run >= 3:
                self.speaking, self.buf, self.silent_run = True, list(self.history), 0
            return None
        self.buf.append(frame)
        self.silent_run = 0 if is_voice else self.silent_run + 1
        if self.silent_run >= self.pause_frames or len(self.buf) >= self.max_frames:
            seg = self.buf[:len(self.buf) - self.silent_run + 3] if self.silent_run else self.buf
            self.speaking, self.buf, self.history, self.voiced_run = False, [], [], 0
            if len(seg) - self.preroll >= self.min_frames:
                return np.concatenate(seg)
        return None

    def flush(self):
        """Stream paused (Flashback OFF): close the phrase being spoken."""
        if self.speaking and len(self.buf) - self.preroll >= self.min_frames:
            seg = np.concatenate(self.buf)
        else:
            seg = None
        self.speaking, self.buf, self.history, self.voiced_run = False, [], [], 0
        return seg


def to_wav(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


PHRASE_RULES = """
In this mode you receive the comedian's speech one phrase (audio clip) at a time, plus the transcript of the
previous phrases, and you answer with JSON instead of calling a function:
- "transcript": verbatim transcript of the clip in its original language ("" for laughter/applause/noise).
- "scene": if this clip (together with the story so far) describes a concrete visual moment (a place, an action,
  a character, an absurd image), the scene you would pass to show_flashback: one vivid English sentence,
  the comedian as the main character. Otherwise "". Greetings, crowd work, filler -> "".
- "age": the comedian's age in this scene, as for show_flashback (e.g. "in 10th grade" -> 16), 0 if present/unknown.
- "caption": 2-5 word punchy title in the comedian's language, or "".
"""

async def transcribe(audio: np.ndarray, language: str, context: str) -> str:
    """OpenAI speech-to-text for one phrase; the last sentences go as a prompt (names, slang, spelling)."""
    import httpx
    data = {"model": ASR_MODEL, "language": language}
    if context:
        data["prompt"] = context[-400:]
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post("https://api.openai.com/v1/audio/transcriptions",
                         headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}"},
                         data=data, files={"file": ("phrase.wav", to_wav(audio), "audio/wav")})
    if r.status_code != 200:
        raise RuntimeError(f"transcription {r.status_code}: {r.text[:200]}")
    return str(r.json().get("text", "")).strip()


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


PHRASE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "transcript": {"type": "STRING"},
        "scene": {"type": "STRING"},
        "age": {"type": "INTEGER"},
        "caption": {"type": "STRING"},
    },
    "required": ["transcript", "scene", "age", "caption"],
    "propertyOrdering": ["transcript", "scene", "age", "caption"],
}


class PhraseEngine:
    """Same role as the Live session, built from VAD + one generate_content call per phrase."""

    def __init__(self) -> None:
        self.seg = Segmenter(PAUSE, MAX_LEN, MIN_LEN)
        self.pending = b""
        self.context: list[str] = []
        self.inflight = 0
        self._tasks: set[asyncio.Task] = set()

    def reset(self) -> None:
        self.seg = Segmenter(PAUSE, MAX_LEN, MIN_LEN)
        self.pending = b""
        self.context = []

    def push(self, chunk: bytes) -> None:
        data = self.pending + chunk
        n = len(data) // (FRAME * 2) * FRAME * 2
        self.pending = data[n:]
        if not n:
            return
        frames = np.frombuffer(data[:n], dtype=np.int16).astype(np.float32) / 32768.0
        for i in range(0, len(frames), FRAME):
            phrase = self.seg.feed(frames[i:i + FRAME])
            if phrase is not None:
                self._spawn(phrase)

    def end_of_stream(self) -> None:
        phrase = self.seg.flush()
        if phrase is not None:
            self._spawn(phrase)

    def _spawn(self, audio: np.ndarray) -> None:
        if self.inflight >= 3:  # model is slower than speech: drop instead of building a backlog
            log.warning("dropping phrase, %d in flight", self.inflight)
            return
        t = asyncio.get_running_loop().create_task(self._process(audio, now_ms()))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def _process(self, audio: np.ndarray, t_end: int) -> None:
        from google.genai import types
        self.inflight += 1
        heard = ""
        try:
            s = config.Settings.load()
            story = " ".join(self.context[-8:]) or "(start of the story)"
            if ASR_MODEL:
                heard = await transcribe(audio, s.language, " ".join(self.context[-3:]))
                if not heard:
                    return
                clip = [f"Story so far: {story}\n\nNew phrase (already transcribed, copy it to transcript): {heard}"]
            else:
                clip = [f"Story so far: {story}\n\nNew clip:",
                        types.Part.from_bytes(data=to_wav(audio), mime_type="audio/wav")]
            r = await imagegen.client().aio.models.generate_content(
                model=PHRASE_MODEL,
                contents=clip,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction(s, cast(s, imagegen.list_refs())) + PHRASE_RULES,
                    response_mime_type="application/json",
                    response_schema=PHRASE_SCHEMA,
                    temperature=0.4,
                ))
        except Exception as e:  # noqa: BLE001
            log.warning("phrase failed: %s", e)
            hub.live_error = public_error(e)
            await hub.push_state()
            return
        finally:
            self.inflight -= 1
        if hub.live_error:
            hub.live_error = ""
            await hub.push_state()

        try:
            out = json.loads(r.text or "{}")
        except ValueError:
            log.warning("bad JSON from model: %r", (r.text or "")[:200])
            return
        text = heard or str(out.get("transcript", "")).strip()
        scene = str(out.get("scene", "")).strip()
        log.info("phrase %.1fs -> %.2fs | %s | scene: %s", len(audio) / SR, (now_ms() - t_end) / 1000, text, scene)
        if text:
            self.context = (self.context + [text])[-12:]
            await hub.to_control({"type": "transcript", "text": text + "\n"})
        if scene and hub.on:
            fb = hub.new_flashback(scene, str(out.get("caption", "")), "phrase", cooldown=s.cooldown,
                                   age=_int(out.get("age")))
            if fb:
                fb.t_speech = t_end
                imagegen.spawn(fb)
