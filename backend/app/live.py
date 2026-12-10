"""Gemini Live session: streams the comedian's audio, receives `show_flashback` tool calls.

The current AI Studio live model is audio-native (it only answers with AUDIO), so the spoken reply
is discarded: we only use tool calls and the input transcription.
"""
from __future__ import annotations

import asyncio
import logging
import os

from . import config, imagegen
from .hub import hub, now_ms, public_error
from .phrases import PHRASE_MODEL, PhraseEngine
from .prompts import cast, system_instruction

log = logging.getLogger("live")

MODALITY = os.environ.get("LIVE_MODALITY", "AUDIO")  # TEXT for half-cascade models that support it
SILENCE_MS = int(os.environ.get("LIVE_SILENCE_MS", "500"))
AUDIO_MIME = "audio/pcm;rate=16000"


MODE = os.environ.get("LIVE_MODE", "auto")  # auto: Live if the key has it, else phrases | live | phrase


def show_flashback_tool():
    from google.genai import types
    return types.Tool(function_declarations=[types.FunctionDeclaration(
        name="show_flashback",
        description="Show an illustration of the scene the comedian is describing right now on the big screen.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={
            "scene": types.Schema(type=types.Type.STRING,
                                  description="One vivid English sentence describing the visual scene."),
            "age": types.Schema(type=types.Type.INTEGER,
                                description="Comedian's age in this scene (e.g. 10th grade -> 16); 0 if present."),
            "caption": types.Schema(type=types.Type.STRING,
                                    description="Optional 2-5 word punchy title in the comedian's language."),
        }, required=["scene"]),
    )])


def _connect_config(handle: str | None):
    from google.genai import types
    s = config.Settings.load()
    tool = show_flashback_tool()
    return types.LiveConnectConfig(
        response_modalities=[MODALITY],
        system_instruction=system_instruction(s, cast(s, imagegen.list_refs())),
        tools=[tool],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                silence_duration_ms=SILENCE_MS,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH)),
        session_resumption=types.SessionResumptionConfig(handle=handle),
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
    )


def _live_refused(e: Exception) -> bool:
    """The key has no Live API (free tier / region): the websocket handshake is rejected."""
    msg = str(e)
    return any(f"HTTP {c}" in msg for c in (403, 404)) or "not found" in msg.lower()


class LiveRunner:
    """One Live session while at least one control page streams audio."""

    def __init__(self) -> None:
        self.audio: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=250)  # ~10 s of 40 ms chunks
        self.task: asyncio.Task | None = None
        self.clients = 0
        self.handle: str | None = None
        self.connected = False
        self.phrase_mode = MODE == "phrase"  # switched on in auto mode when Live is refused
        self.phrases = PhraseEngine()

    # ---- lifecycle -----------------------------------------------------
    async def acquire(self) -> None:
        self.clients += 1
        if self.task is None:
            self.task = asyncio.create_task(self._run())

    async def release(self) -> None:
        self.clients = max(0, self.clients - 1)
        if self.clients == 0:
            await self.stop()

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self.task, self.connected = None, False
        self.phrase_mode = MODE == "phrase"  # next mic start tries Live again (e.g. after billing was enabled)
        await self._status("idle")

    async def restart(self) -> None:
        """Settings changed (language, name): new system instruction -> fresh session."""
        if self.task:
            self.handle = None
            await self.stop()
            if self.clients:
                self.task = asyncio.create_task(self._run())

    # ---- audio in ------------------------------------------------------
    def push(self, chunk: bytes) -> None:
        if self.phrase_mode:
            if hub.on and self.task:
                self.phrases.push(chunk)
            return
        if not (hub.on and self.connected):
            return
        if self.audio.full():
            try:
                self.audio.get_nowait()  # drop the oldest: stay real time
            except asyncio.QueueEmpty:
                pass
        self.audio.put_nowait(chunk)

    def end_of_stream(self) -> None:
        """Flashback OFF: tell the model the audio stream paused."""
        if self.phrase_mode:
            self.phrases.end_of_stream()
            return
        if self.connected and not self.audio.full():
            self.audio.put_nowait(None)

    # ---- internals -----------------------------------------------------
    async def _status(self, status: str, error: str = "") -> None:
        hub.live_status, hub.live_error = status, error and public_error(error)
        await hub.push_state()

    async def _run(self) -> None:
        if config.MOCK:
            await self._status("mock")
            await asyncio.Event().wait()  # nothing to connect to; scenes come from the text box
        if self.phrase_mode:
            return await self._phrase_mode()
        backoff = 1.0
        while True:
            try:
                await self._status("connecting")
                await self._session()
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.exception("live session failed")
                self.connected = False
                if MODE == "auto" and _live_refused(e):
                    log.warning("Live API not available for this key -> phrase mode (%s)", PHRASE_MODEL)
                    self.phrase_mode = True
                    return await self._phrase_mode()
                if "handle" in str(e).lower():
                    self.handle = None
                await self._status("error", str(e)[:300])
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 15)

    async def _phrase_mode(self) -> None:
        self.phrases.reset()
        await self._status("phrases")
        await asyncio.Event().wait()  # phrases are processed from push(); stays until stop()

    async def _session(self) -> None:
        from google.genai import types
        cl = imagegen.client()
        async with cl.aio.live.connect(model=config.LIVE_MODEL, config=_connect_config(self.handle)) as session:
            while not self.audio.empty():
                self.audio.get_nowait()
            self.connected = True
            await self._status("live")
            sender = asyncio.create_task(self._send_loop(session, types))
            try:
                await self._recv_loop(session, types)
            finally:
                self.connected = False
                sender.cancel()
        log.info("live session closed, reconnecting")

    async def _send_loop(self, session, types) -> None:
        while True:
            chunk = await self.audio.get()
            if chunk is None:
                await session.send_realtime_input(audio_stream_end=True)
            else:
                await session.send_realtime_input(audio=types.Blob(data=chunk, mime_type=AUDIO_MIME))

    async def _recv_loop(self, session, types) -> None:
        while True:
            got = False
            async for msg in session.receive():
                got = True
                if msg.session_resumption_update and msg.session_resumption_update.new_handle:
                    self.handle = msg.session_resumption_update.new_handle
                if msg.go_away:
                    log.info("go_away, time left %s", msg.go_away.time_left)
                    return  # reconnect with the resumption handle
                sc = msg.server_content
                if sc and sc.input_transcription and sc.input_transcription.text:
                    hub.last_speech_ms = now_ms()
                    await hub.to_control({"type": "transcript", "text": sc.input_transcription.text})
                if msg.tool_call and msg.tool_call.function_calls:
                    await self._on_tool_calls(session, types, msg.tool_call.function_calls)
            if not got:
                return  # socket closed by the server

    async def _on_tool_calls(self, session, types, calls) -> None:
        responses = []
        s = config.Settings.load()
        for fc in calls:
            result = "ignored"
            if fc.name == "show_flashback":
                args = fc.args or {}
                scene = str(args.get("scene", "")).strip()
                if not hub.on:
                    result = "skipped: flashback mode is off"
                elif not scene:
                    result = "skipped: empty scene"
                else:
                    try:
                        age = int(args.get("age") or 0)
                    except (TypeError, ValueError):
                        age = 0
                    fb = hub.new_flashback(scene, str(args.get("caption", "")), "live", cooldown=s.cooldown,
                                           age=age)
                    if fb is None:
                        result = "skipped: too soon after the previous flashback"
                    else:
                        imagegen.spawn(fb)
                        result = "shown on screen"
            responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response={"result": result}))
        await session.send_tool_response(function_responses=responses)


runner = LiveRunner()
