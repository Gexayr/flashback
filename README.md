# Flashback — real-time AI visuals for stand-up

The comedian tells a story → Gemini Live hears the scene (Armenian slang first, also ru/en) →
Nano Banana draws the comedian in a comic style from reference photos → the image appears on the stage
screen with a Ken Burns animation. A clicker/pedal turns Flashback mode ON/OFF; OFF fades to black.

Spec: [docs/Real_Time_AI_Visual_Flashback_MVP_Combined.pdf](docs/Real_Time_AI_Visual_Flashback_MVP_Combined.pdf).

## Run

```bash
cp .env.example .env        # put GEMINI_API_KEY (https://aistudio.google.com/apikey)
docker compose up -d --build
```

- **Control** (operator / comedian laptop): http://localhost:8080/control
- **Stage** (projector / LED screen): http://localhost:8080/stage — double-click or `F` for fullscreen,
  `?caption=1` shows captions.

Without `GEMINI_API_KEY` (or with `MOCK=1`) the app runs in **mock mode**: placeholder images, the whole
flow works, scenes come from the "Manual scene" box.

## Show flow

1. **Pre-show setup** (Control): upload 3–5 photos of the comedian, name, looks, language, style.
2. Plug the USB interface from the mixer; in Control pick it as the microphone → **Start mic**.
3. Clicker (`PageDown` / `→` / `Space` / `B` by default) toggles **Flashback**; `PageUp` / `←` / `Esc` = OFF + black.
   The clicker can be plugged into the control laptop or the stage computer. "last key pressed" in the
   setup shows what your clicker sends — add it to the key lists.
   `ArrowUp` / `[` = previous image, `ArrowDown` / `]` = next image; click any image in the flashback list to show it again.
4. While ON, speech (silence is gated in the browser) goes to Gemini Live; when the model calls
   `show_flashback(scene, caption)` the image is generated and pushed to the stage.
   Crowd work / laughter / applause are ignored by the prompt; a cooldown limits how often images change.
5. The flashback list shows every scene with timings: *detect* (last speech → scene), *image*, *total*
   (speech → shown on stage).

The microphone needs a secure context: open Control as `http://localhost:8080` on the machine running Docker,
or put the app behind HTTPS. The Stage can be opened from any machine on the network (`http://<ip>:8080/stage`).

## Image generator (switch on the control page)

| provider | what | cost | face from photos |
|---|---|---|---|
| **Gemini** | Nano Banana (`IMAGE_MODEL`) | needs billing on the key (~$0.04/image) | best |
| **Cloudflare** | Workers AI FLUX.2 [klein] 4B, up to 4 reference photos | free 10 000 neurons/day (~100 images of 1024px) | good |
| **Local GPU** | `local-gen/` service on a machine with an NVIDIA GPU (SDXL-Turbo + IP-Adapter face) | free, no limits | weaker |
| **Placeholder** | text card with the scene | free | – |

If the chosen provider fails (not configured, quota, network), a placeholder with the scene is shown and the
error is visible in the flashback list — the show never stops.

**Cloudflare setup:** sign up at dash.cloudflare.com (free) → copy **Account ID** (right side of the account home)
→ *My Profile → API Tokens → Create Token → "Workers AI"* template → put `CF_ACCOUNT_ID` and `CF_API_TOKEN` into
`.env` → `docker compose up -d`.

**Local GPU setup:** see [local-gen/README.md](local-gen/README.md), then `LOCAL_IMAGE_URL=http://<gpu-machine>:7860`.

## Free key vs paid key

| | free AI Studio key | key with billing |
|---|---|---|
| Scene detection | **phrase mode**: VAD cuts phrases, each phrase → `gemini-3.5-flash-lite` (≈1.5–2 s after the phrase) | **Live API** (streaming, faster) |
| Images (Gemini) | quota 0 → placeholder (use Cloudflare / Local GPU instead) | Nano Banana with the comedian's photos |

`LIVE_MODE=auto` picks this by itself: every mic start tries Live first and falls back to phrases if the key
is refused. Images are tried on every flashback, so they start working as soon as billing is enabled — no restart.

## How it is built

```
browser (Control)                       backend (FastAPI, Docker)                     Google
 mic → AudioWorklet 16 kHz PCM16  ──ws──▶ live.py  ── Live API (audio) ─────────▶ gemini-3.1-flash-live-preview
   energy VAD gate                         ◀── tool call show_flashback ───────────
 keys / toggle / manual scene    ──ws──▶ hub.py (state, cooldown, timings)
                                          imagegen.py ── generate_content ─────▶ gemini-2.5-flash-image
browser (Stage)                  ◀──ws── {image url} / {clear}                     (+ reference photos)
 crossfade + Ken Burns, "shown" ack ──▶
```

| Path | What |
|---|---|
| `backend/app/main.py` | REST (`/api/state`, settings, refs, toggle, clear, scene), WebSockets `/ws/control`, `/ws/stage`, serves the SPA |
| `backend/app/live.py` | Gemini Live session: open while a mic streams, reconnect with resumption handle, tool calls; falls back to phrase mode |
| `backend/app/phrases.py` | Phrase mode: `Segmenter` VAD (from voice-translator) + one JSON request per phrase |
| `backend/app/imagegen.py` | Image providers (gemini / cloudflare / local / placeholder) with reference photos, latest-wins, max 2 in flight |
| `backend/app/prompts.py` | System instruction for scene extraction, style presets, image prompt |
| `backend/app/hub.py` | Show state, sockets, flashback log with timings |
| `backend/app/mock.py` | Placeholder images |
| `backend/bench.py` | Latency bench: WAV → Live → image, or `--scene` for image only |
| `web/src/pages/Control.tsx`, `Stage.tsx` | The two pages |
| `local-gen/` | Separate image service for a GPU machine (diffusers, SDXL-Turbo + IP-Adapter) |
| `web/public/pcm-worklet.js` | PCM16 conversion + VAD gate (port of voice-translator's `Segmenter`) |

Data (settings, reference photos, generated images) lives in `./data` (volume `/data`).

## Bench

```bash
cp story.wav data/
docker compose exec app python bench.py /data/story.wav    # times from the end of the audio
docker compose exec app python bench.py --scene "The comedian rides a donkey through Yerevan traffic"
docker compose exec app python bench.py --app /data/story.wav  # whole app, as if the control page streamed it
```

## Latency

Target is ≤2.5 s from the phrase to the screen. Gemini Live gives the scene about 0.5–1 s after the phrase ends;
the image model is the slow part (several seconds for Nano Banana). Measure with the bench / the timings column,
then tune: `IMAGE_MODEL` (an `imagen-*` fast model is faster but doesn't use the photos), shorter style text,
`LIVE_SILENCE_MS`.

## Dev without Docker

```bash
cd backend && python -m venv .venv && .venv/bin/pip install -r requirements.txt
DATA_DIR=../data .venv/bin/uvicorn app.main:app --port 8080 --reload
cd web && npm install && npm run dev     # http://localhost:5173/control, proxies to :8080
```
