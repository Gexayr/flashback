/** WebSocket that reconnects by itself. */
export class LiveSocket {
  private ws: WebSocket | null = null;
  private closed = false;
  private retry = 500;

  constructor(
    private path: string,
    private onMessage: (msg: any) => void,
    private onStatus: (open: boolean) => void = () => {},
  ) {
    this.connect();
  }

  private connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}${this.path}`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => { this.retry = 500; this.onStatus(true); };
    ws.onmessage = (e) => { if (typeof e.data === "string") this.onMessage(JSON.parse(e.data)); };
    ws.onclose = () => {
      this.onStatus(false);
      if (!this.closed) setTimeout(() => this.connect(), (this.retry = Math.min(this.retry * 2, 5000)));
    };
    this.ws = ws;
  }

  get open() { return this.ws?.readyState === WebSocket.OPEN; }

  send(msg: object) { if (this.open) this.ws!.send(JSON.stringify(msg)); }

  sendBinary(buf: ArrayBuffer) {
    // drop audio if the socket is backed up rather than build latency
    if (this.open && this.ws!.bufferedAmount < 64000) this.ws!.send(buf);
  }

  close() { this.closed = true; this.ws?.close(); }
}

/** Clicker/pedal key name as the backend expects it. */
export function keyName(e: KeyboardEvent): string {
  return e.code === "Space" ? "Space" : e.key;
}
