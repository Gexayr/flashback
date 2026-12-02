// Runs in an AudioContext created at 16 kHz: converts float audio to PCM16 in 40 ms chunks
// and gates silence with an energy VAD (adaptive noise floor, ported from voice-translator's Segmenter).
const CHUNK = 640; // 40 ms at 16 kHz
const HANGOVER = 25; // keep sending ~1 s after the last voiced chunk
const PREROLL = 5; // and ~200 ms before speech starts

class PcmGate extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buf = new Float32Array(CHUNK);
    this.n = 0;
    this.floor = 0.003;
    this.voicedRun = 0;
    this.open = 0; // chunks left to send
    this.pre = [];
    this.gate = true;
    this.port.onmessage = (e) => { if ("gate" in e.data) this.gate = e.data.gate; };
  }

  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      this.buf[this.n++] = ch[i];
      if (this.n === CHUNK) { this.flush(); this.n = 0; }
    }
    return true;
  }

  flush() {
    let sum = 0;
    for (let i = 0; i < CHUNK; i++) sum += this.buf[i] * this.buf[i];
    const rms = Math.sqrt(sum / CHUNK) + 1e-9;
    const voiced = rms > Math.max(this.floor * 3, 0.008);
    if (this.open === 0) this.floor = 0.95 * this.floor + 0.05 * Math.min(rms, 0.05);
    this.voicedRun = voiced ? this.voicedRun + 1 : 0;

    const pcm = new Int16Array(CHUNK);
    for (let i = 0; i < CHUNK; i++) {
      const s = Math.max(-1, Math.min(1, this.buf[i]));
      pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }

    let send = [];
    if (!this.gate) {
      send = [pcm];
    } else if (this.voicedRun >= 2) {
      if (this.open === 0) send = this.pre.splice(0);
      this.open = HANGOVER;
      send.push(pcm);
    } else if (this.open > 0) {
      this.open--;
      send = [pcm];
    } else {
      this.pre.push(pcm);
      if (this.pre.length > PREROLL) this.pre.shift();
    }
    this.port.postMessage({ level: rms, voiced, sending: send.length > 0, chunks: send.map((p) => p.buffer) },
      send.map((p) => p.buffer));
  }
}

registerProcessor("pcm-gate", PcmGate);
