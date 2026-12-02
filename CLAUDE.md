# Flashback — notes for agents

Real-time AI visuals for stand-up (see README.md). Owner writes Russian in Latin transliteration — reply in
Russian, short. Commits: **no `Co-Authored-By: Claude` trailer**. Repo `git@github.com:Gexayr/flashback.git`, `main`.

- Sister project: `Gexayr/voice-translator` (local voice translation). Ideas taken from it: energy VAD
  (`web/public/pcm-worklet.js`), simple control panel, latency bench.
- Gemini via AI Studio key (free tier). The AI Studio live model `gemini-3.1-flash-live-preview` is
  audio-native: TEXT modality is rejected, so we request AUDIO, discard it, and use tool calls + input transcription.
- Free key may not allow image models — then the image step errors (shown in the flashback list); MOCK works without a key.
- Run: `docker compose up -d --build` → http://localhost:8080/control and /stage.
