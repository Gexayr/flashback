# Flashback — notes for agents

Real-time AI visuals for stand-up (see README.md). Owner writes Russian in Latin transliteration — reply in
Russian, short. Commits: **no `Co-Authored-By: Claude` trailer**. Repo `git@github.com:Gexayr/flashback.git`, `main`.

- Sister project: `Gexayr/voice-translator` (local voice translation). Ideas taken from it: energy VAD
  (`web/public/pcm-worklet.js`), simple control panel, latency bench.
- Gemini via AI Studio key (free tier). The AI Studio live model `gemini-3.1-flash-live-preview` is
  audio-native: TEXT modality is rejected, so we request AUDIO, discard it, and use tool calls + input transcription.
- Owner's free AI Studio key (checked 2026-12-02): Live API → 404 for every model, all image models → 429 quota 0.
  Hence `LIVE_MODE=auto` → phrase mode (`phrases.py`, gemini-3.5-flash-lite, JSON transcript+scene) and image
  placeholders on "limit: 0". Measured: scene ≈1.5–1.8 s after the phrase ends. MOCK works without a key.
- Test speech: Piper voices hy_AM-gor-medium / ru_RU-dmitri-medium → WAV → `bench.py --app /data/x.wav`.
- Image providers switchable on the control page (`settings.image_provider`): gemini / cloudflare (FLUX.2 klein 4B,
  multipart `input_image_0..3` < 512px, base64 `image` in response) / local (`local-gen/` on another PC with a GPU,
  this PC has no GPU — tested only on CPU with a tiny model) / placeholder. Any failure → placeholder + error shown.
- Cloudflare creds in the local `.env` were copied from `/var/www/epic-bot/.env` (same owner; that bot uses
  flux-1-schnell, so both share the 10k neurons/day). Measured 2026-12-02: flux-2-klein-4b 6–10 s/image,
  flux-1-schnell 2–7 s (no reference photos). Full app with the Armenian test story: scene ≈1.3–1.8 s, image ≈9 s.
- Don't `pkill -f <name>`: it kills your own shell. Kill by PID (`ss -ltnp` for the port).
- Run: `docker compose up -d --build` → http://localhost:8080/control and /stage.
