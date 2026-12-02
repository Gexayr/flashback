/** Microphone (or the mixer's USB interface) -> 16 kHz PCM16 chunks via the pcm-gate worklet. */
export type MicStats = { level: number; voiced: boolean; sending: boolean };

export class Mic {
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;

  constructor(private onChunk: (buf: ArrayBuffer) => void, private onStats: (s: MicStats) => void) {}

  async start(deviceId: string, noiseSuppression: boolean, gate: boolean) {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        deviceId: deviceId ? { exact: deviceId } : undefined,
        channelCount: 1,
        echoCancellation: false,
        autoGainControl: false,
        noiseSuppression,
      },
    });
    this.ctx = new AudioContext({ sampleRate: 16000 }); // the browser resamples for us
    await this.ctx.audioWorklet.addModule("/pcm-worklet.js");
    this.node = new AudioWorkletNode(this.ctx, "pcm-gate");
    this.node.port.postMessage({ gate });
    this.node.port.onmessage = (e) => {
      const { level, voiced, sending, chunks } = e.data;
      for (const c of chunks as ArrayBuffer[]) this.onChunk(c);
      this.onStats({ level, voiced, sending });
    };
    this.ctx.createMediaStreamSource(this.stream).connect(this.node);
  }

  setGate(gate: boolean) { this.node?.port.postMessage({ gate }); }

  stop() {
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    this.ctx?.close();
    this.ctx = this.stream = this.node = null;
  }
}

export async function listMics(): Promise<MediaDeviceInfo[]> {
  const all = await navigator.mediaDevices.enumerateDevices();
  return all.filter((d) => d.kind === "audioinput");
}
