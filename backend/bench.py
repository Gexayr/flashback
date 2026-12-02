"""Latency bench without a mic or browser: WAV -> Gemini Live -> tool call -> image.

    docker compose exec app python bench.py /data/story.wav           # live + image
    docker compose exec app python bench.py --scene "The comedian ..."  # image only

The WAV is streamed in real time (like a microphone). Times are measured from the end of the audio.
Any WAV works: it is converted to 16 kHz mono here.
"""
from __future__ import annotations

import argparse
import asyncio
import time
import wave

from app import config, imagegen, live
from app.prompts import image_prompt

CHUNK_MS = 40


def load_pcm16k(path: str) -> bytes:
    import audioop as ao  # deprecated but present in python 3.12
    with wave.open(path, "rb") as w:
        data, ch, width, rate = w.readframes(w.getnframes()), w.getnchannels(), w.getsampwidth(), w.getframerate()
    if ch > 1:
        data = ao.tomono(data, width, 0.5, 0.5)
    if width != 2:
        data = ao.lin2lin(data, width, 2)
    if rate != 16000:
        data, _ = ao.ratecv(data, 2, 1, rate, 16000, None)
    return data


async def image_once(scene: str) -> None:
    s = config.Settings.load()
    t = time.perf_counter()
    data = await imagegen._gemini_image(image_prompt(s, scene, len(imagegen.list_refs())), s.aspect_ratio)
    print(f"image: {time.perf_counter() - t:.2f}s, {len(data) // 1024} KB, refs={len(imagegen.list_refs())}")


async def live_once(path: str, draw: bool) -> None:
    from google.genai import types
    pcm = load_pcm16k(path)
    step = 16000 * 2 * CHUNK_MS // 1000
    print(f"audio {len(pcm) / 32000:.1f}s, model {config.LIVE_MODEL}")
    async with imagegen.client().aio.live.connect(model=config.LIVE_MODEL, config=live._connect_config(None)) as ses:
        t_conn = time.perf_counter()
        end = {"t": None}

        async def send():
            for i in range(0, len(pcm), step):
                await ses.send_realtime_input(audio=types.Blob(data=pcm[i:i + step], mime_type=live.AUDIO_MIME))
                await asyncio.sleep(CHUNK_MS / 1000)
            await ses.send_realtime_input(audio=types.Blob(data=b"\0" * 32000, mime_type=live.AUDIO_MIME))
            end["t"] = time.perf_counter()
            await ses.send_realtime_input(audio_stream_end=True)

        sender = asyncio.create_task(send())
        rel = lambda: f"{time.perf_counter() - (end['t'] or t_conn):+.2f}s" + ("" if end["t"] else " (from start)")
        deadline = time.perf_counter() + len(pcm) / 32000 + 20
        try:
            while time.perf_counter() < deadline:
                async for msg in ses.receive():
                    sc = msg.server_content
                    if sc and sc.input_transcription and sc.input_transcription.text:
                        print(f"[{rel()}] heard: {sc.input_transcription.text}")
                    if msg.tool_call:
                        for fc in msg.tool_call.function_calls or []:
                            print(f"[{rel()}] TOOL {fc.name}: {fc.args}")
                            if draw and fc.args and fc.args.get("scene"):
                                await image_once(fc.args["scene"])
                        await ses.send_tool_response(function_responses=[
                            types.FunctionResponse(id=fc.id, name=fc.name, response={"result": "shown on screen"})
                            for fc in msg.tool_call.function_calls or []])
                if sender.done() and time.perf_counter() - end["t"] > 8:
                    break
        finally:
            sender.cancel()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("wav", nargs="?")
    ap.add_argument("--scene", help="only time the image model with this scene")
    ap.add_argument("--no-image", action="store_true", help="don't draw the detected scenes")
    a = ap.parse_args()
    if config.MOCK:
        raise SystemExit("set GEMINI_API_KEY (bench needs the real API)")
    if a.scene:
        asyncio.run(image_once(a.scene))
    elif a.wav:
        asyncio.run(live_once(a.wav, not a.no_image))
    else:
        ap.error("give a WAV file or --scene")


if __name__ == "__main__":
    main()
