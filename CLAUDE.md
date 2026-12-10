# Flashback — project guide for agents

Read this first. It is the shared context from earlier sessions with the owner.

## What this is

Real-time AI visuals for **live stand-up comedy**. The comedian tells a story (Armenian slang first, also
Russian/English) → AI picks out a visual "flashback" scene → an illustration of the comedian (comic style,
face from reference photos) appears on the stage screen with a Ken Burns animation. A clicker/pedal toggles
"Flashback mode" ON/OFF; OFF fades the screen to black. Spec: `docs/Real_Time_AI_Visual_Flashback_MVP_Combined.pdf`
(target ≤2.5 s phrase→screen, static images only, ignore laughter/applause/crowd work).

Repo: `git@github.com:Gexayr/flashback.git`, branch `main`. Local path `/var/www/flashback`.
Sister project (ideas reused, not merged): `Gexayr/voice-translator` (local voice-to-voice translation).

## Working with the owner

- Writes Russian in Latin transliteration ("sdelay", "poprobuy"). **Reply in Russian**, plainly, short, with exact
  clicks/commands.
- Prefers that the agent does things itself (build, run, test, commit, push).
- **Commits: no `Co-Authored-By: Claude` trailer.** Push to `main` when asked ("push").
- Likes a clean, simple UI. Measure before claiming latency; report real numbers.
- Secrets: `.env` is git-ignored. Never print keys/tokens in chat or logs; mask them.

## How it works

```
Control page (browser, laptop with the mixer's USB audio)        backend: FastAPI in Docker (:8080)
  mic → AudioWorklet 16 kHz PCM16 + energy VAD gate  ──ws /ws/control──▶ live.py
  clicker keys / toggle / manual scene / setup                           ├─ Live API session (if the key has it)
                                                                         └─ else phrases.py: VAD phrases → gemini-3.5-flash-lite JSON
                                                                         hub.py: show state, cooldown, timings
                                                                         imagegen.py: provider → image → /data/images
Stage page (projector, fullscreen) ◀──ws /ws/stage── {image url}/{clear}; sends "shown" ack (latency)
```

| File | What |
|---|---|
| `backend/app/main.py` | REST `/api/state`, `/api/settings`, `/api/refs`, `/api/toggle`, `/api/clear`, `/api/scene`; WebSockets; serves the built SPA |
| `backend/app/live.py` | `LiveRunner`: one session while a control page streams the mic. `LIVE_MODE=auto` tries Live on every mic start, falls back to phrase mode on HTTP 403/404. Tool `show_flashback(scene, caption)` |
| `backend/app/phrases.py` | Phrase mode: `Segmenter` (energy VAD, ported from voice-translator) + one `generate_content` per phrase with JSON schema `{transcript, scene, age, caption}` and the story so far as context |
| `backend/app/imagegen.py` | Image providers: `gemini` (Nano Banana), `openai` (gpt-image), `cloudflare` (Workers AI FLUX.2 klein / flux-1-schnell), `local` (`local-gen/`), `placeholder`. Latest wins, max 2 in flight. **Any failure → placeholder + error shown**, the show never stops |
| `backend/app/prompts.py` | System instruction (scene extraction rules), style presets, `with_age` (comedian's age in the scene: "10th grade" → 16, prefixed to the scene), image prompts per provider (`image_prompt`, `ref_prompt`, `short_prompt` for 77-token CLIP) |
| Characters | Each reference photo has a name (`Settings.ref_names`, input under the photo; empty = the comedian). Other names = recurring characters (Mom, a friend). The scene model gets the cast and writes the exact name (`prompts.cast_rules`); `imagegen.refs_for_scene` sends the comedian's photos + one photo of each character the scene mentions, prompts say which photo is who (`roster`). Idea from /root/autopilot (`visual.ts` refsForScene) |
| `backend/app/hub.py` | Show state (ON/OFF, epoch for dropping stale images), sockets, flashback log with timings (detect / image / total); `show(fb)` replays a generated image, `step(±1)` prev/next (clicker keys `keys_prev` / `keys_next`, click in the control log); `remove(id)` = × on a card (deletes the image file, blacks the stage if it was showing) |
| `backend/app/config.py` | Env + `Settings` persisted in `/data/settings.json` (style, language, name, looks, cooldown, aspect, image_provider, clicker keys) |
| `backend/app/mock.py` | Placeholder image (gradient + scene text) |
| `backend/bench.py` | `--scene "..."` image only; `WAV` Live only; `--app WAV` streams a WAV through the running app like the control page |
| `web/src/pages/Control.tsx` | Control page: big ON/OFF, image generator switch, mic panel, manual scene, transcript, flashback log, pre-show setup (photos, name, looks, language, style, cooldown, keys) |
| `web/src/pages/Stage.tsx` | Black fullscreen, crossfade + random Ken Burns, keys forwarded to the server |
| `web/public/pcm-worklet.js` | PCM16 conversion + VAD gate (sends speech + 1 s hangover + 200 ms preroll) |
| `local-gen/` | Separate image service for a **different PC with an NVIDIA GPU**: diffusers SDXL-Turbo + IP-Adapter plus-face, own Docker/compose, `POST /generate` |

Data (settings, reference photos, generated images) lives in `./data` (= `/data` in the container, files owned by root).

## Run / test

```bash
docker compose up -d --build          # http://localhost:8080/control and /stage
docker compose logs -f
docker compose exec app python bench.py --app /data/story-hy.wav     # full pipeline from a WAV
docker compose exec app python bench.py --scene "The comedian ..."   # one image (Gemini)
```

- No mic/comedian needed: generate test speech with Piper (voices `hy_AM-gor-medium`, `ru_RU-dmitri-medium`
  from `rhasspy/piper-voices`), `docker cp x.wav flashback-app-1:/data/`, run `bench.py --app`.
- UI check: Claude in Chrome on `localhost:8080/control` + `/stage` (manual scene → image on stage; PageUp → black).
- Frontend only: `cd web && npm run build` (type check + build).
- Mic needs a secure context: control page must be `http://localhost` on the Docker machine or HTTPS.

## Keys and accounts (state on 2026-12-02)

- `GEMINI_API_KEY`: owner's **free** AI Studio key. Live API → 404 for every model; all image models → 429
  "limit: 0". So scenes go through **phrase mode** (works, free) and Gemini images need billing (Prepay, min $5,
  ~$0.04/image). After billing, Live and Nano Banana should start working with no code change (auto mode).
- Cloudflare (`CF_ACCOUNT_ID`, `CF_API_TOKEN`): copied from `/var/www/epic-bot/.env` (same owner; token template
  "Workers AI"). Free 10k neurons/day **shared with epic-bot** (which uses flux-1-schnell).
  Current provider on the control page: OpenAI (since 2026-12-07).
- `OPENAI_API_KEY`: the key the owner pasted in chat (had no credits at first, works since 2026-12-07 — topped up).
  A second working key is in the owner's n8n (container `n8n-n8n-1`, credential "OpenAi account"; export with
  `n8n export:credentials --all --decrypted`). Balance can't be read with a secret key (needs browser session / admin key).
  Provider `openai`: `gpt-image-2.6-flare`, quality low, 1280x720 (smallest allowed for 16:9) → ~5–7 s, ~$0.017/image with 1 photo; photos (384px, max 2) go to `/images/edits`; own prompt `openai_prompt` (style first, explicit age).
- `LOCAL_IMAGE_URL`: empty until the GPU PC runs `local-gen/`.
- The Oracle server (`ssh root@129.159.7.29`) has no image-generation project — already checked.

## Measured numbers

- Speech recognition (2026-12-08, synthetic Armenian, word error rate): `gpt-transcribe` 4% 0.7 s, gpt-4o-transcribe 10%,
  gpt-4o-mini-transcribe 17%, gemini-2.5-flash 18%, gemini-3.5-flash-lite 20% 2.8 s; gemini-3.5/3.8-flash 503/timeouts.
  So phrase mode now = `ASR_MODEL` (OpenAI) transcribes → Gemini gets text only → scene ≈1.2–1.7 s after the phrase.
- Phrase mode (before ASR_MODEL): scene ≈1.3–1.8 s after the phrase ends (includes 0.6 s VAD pause). Armenian transcription is decent
  (synthetic test voice sometimes misheard).
- Cloudflare flux-2-klein-4b: 6–10 s per image (varies a lot); flux-1-schnell 2–7 s but no reference photos.
- So phrase→screen today ≈10–11 s with Cloudflare. The 2.5 s target needs Live API + a fast generator (local GPU
  expected ~1–1.5 s on RTX 3060; Nano Banana several seconds).
- local-gen verified only on CPU with `hf-internal-testing/tiny-stable-diffusion-xl-pipe` (path works; quality and
  speed unknown until the GPU PC).

## Decisions and history

- Docker, one app container (multi-stage: node builds `web/`, python serves it). Audio captured **in the browser**
  (Docker can't see PipeWire/USB). React + Vite, not Next.js.
- AI Studio Live model is audio-native (TEXT modality rejected): request AUDIO, discard it, use tool calls + input
  transcription. Phrase mode uses JSON schema output — function calling there didn't fire with flash-lite.
- Owner asked about using the AI Studio **playground** for free images: declined — automating the website breaks
  Google ToS (account ban risk) and is slow/fragile. Use Cloudflare / local GPU / paid key instead.
- Image generator is switchable on the control page (owner's request). Shown as painter names, no vendor names anywhere
  in the UI or its error texts (friend's request: guests shouldn't see which APIs are used): Picasso = OpenAI,
  Da Vinci = Gemini, Van Gogh = Cloudflare, Rembrandt = local GPU, Malevich = placeholder; only Picasso and Van Gogh are shown (others commented out in Control.tsx) (`config.PAINTERS`,
  `hub.public_error`).

## Gotchas

- On this server the app is published on port **3060** (`PORT` in `.env`), not 8080; compose is `docker-compose` (v1 binary).
- PixVerse (checked 2026-12-09, idea from /root/autopilot which uses the `pixverse` CLI): free plan = 30 credits/day,
  gemini-3.1-flash-lite 12 s / 6 credits, qwen-image 16 s / 5 credits (~5 images/day) → owner decided NOT to add it.
  A login for Flashback is in `data/pixverse/acc1` (dev@ account, ~30 days). autopilot's acc1-3 logins are expired.
- Free image APIs (checked 2026-12-07): Gemini image models 429 on the free key, Imagen not listed; fal.ai has no free credits (owner asked to remove it); Alibaba Model Studio: one-off ~10–50 images (Singapore region). Cloudflare stays the free option.
- Don't `pkill -f <name>` / `pgrep -f` with a script name — it matches and kills your own shell. Kill by PID
  (`ss -ltnp | grep :7860`).
- Files in `data/` are created by the container as root: delete them via `docker compose exec app rm ...`.
- `asyncio.create_task` results must be kept referenced (see `_tasks` sets) or tasks get garbage-collected.
- local-gen: GPU work runs in `asyncio.to_thread`, otherwise `/health` hangs during generation.
- Cloudflare FLUX.2 accepts only multipart (even without photos), photos `input_image_0..3` < 512×512; response
  `{"success":true,"result":{"image":"<base64>"}}`.

## Branch `video`: illustrated discussion video from a script

`backend/video/` (CLI, no UI yet): `docker-compose build && docker-compose run --rm --no-deps app python -m video /data/video/<name>`
(`run` does not restart the live app). Folder: `script.txt` ("Name: text", hy/ru/en mixed), `photos/<Name>*.jpg`,
`project.json` (created on first run: style, setting, painter, tts, seconds_per_picture, cast voice/manner/looks/photos).
Pipeline: parse → chunks ≤600 chars → TTS per chunk (fixed voice per character; OpenAI gpt-4o-mini-tts, or Gemini TTS
which works on the free key but ~70 s per phrase) → shots of ~20 s → Gemini writes a scene per shot (batched) →
picture per shot via `imagegen.openai_request/cloudflare_request/gemini_request` → one wav + Ken Burns segments
(ffmpeg zoompan) concatenated + subtitles (track, or `--burn`). Everything cached by content hash in `out/`; `--limit N`
for a cheap test. A speaker prefix counts only if it appears twice or is in project.json cast ("Note:" stays text).
Target script ~25k words ≈ 3 h audio ≈ 500 pictures. 2026-12-10: this machine's .env has no OPENAI_API_KEY.

## Not done yet / next steps

- Upload real photos of the comedian and check likeness (FLUX.2 vs local GPU vs Nano Banana).
- Run `local-gen/` on the GPU PC, measure, set `LOCAL_IMAGE_URL`.
- Latency: show the caption instantly while the image renders; smaller images; pre-warming.
- WebXR / VR headset view (spec mentions it as future).
- If Live API becomes available: verify tool calls on real audio (never tested — only phrase mode was).
