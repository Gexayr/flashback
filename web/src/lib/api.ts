export type Lat = { detect: number | null; image: number | null; total: number | null };
export type Flashback = {
  id: number; scene: string; caption: string; source: string; status: string; age: number;
  url: string; error: string; lat: Lat;
};
export type Settings = {
  style: string; custom_style: string; language: string; comedian_name: string; comedian_notes: string;
  ref_names: Record<string, string>;
  cooldown: number; aspect_ratio: string; image_provider: string; keys_toggle: string[]; keys_clear: string[];
  keys_prev: string[]; keys_next: string[];
};
export type ShowState = {
  type: "state"; on: boolean; live: string; live_error: string; stage_screens: number;
  current: Flashback | null;
};
export type Snapshot = {
  settings: Settings; styles: string[]; refs: string[]; mock: boolean;
  models: { live: string; image: string; cloudflare: string; openai: string; local: string };
  providers: Record<string, boolean>; state: ShowState; log: Flashback[];
};

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers = { "Content-Type": "application/json" };
  }
  const r = await fetch(url, init);
  if (!r.ok) throw new Error((await r.json().catch(() => null))?.detail ?? r.statusText);
  return r.json();
}

export const api = {
  state: () => req<Snapshot>("GET", "/api/state"),
  saveSettings: (s: Partial<Settings>) => req<Settings>("PUT", "/api/settings", s),
  uploadRefs: (files: FileList) => {
    const fd = new FormData();
    Array.from(files).forEach((f) => fd.append("files", f));
    return req<{ refs: string[] }>("POST", "/api/refs", fd);
  },
  deleteRef: (name: string) => req<{ refs: string[]; settings: Settings }>("DELETE", `/api/refs/${encodeURIComponent(name)}`),
  toggle: (on?: boolean) => req<ShowState>("POST", "/api/toggle", { on }),
  clear: () => req<ShowState>("POST", "/api/clear"),
  show: (id: number) => req<ShowState>("POST", `/api/show/${id}`),
  remove: (id: number) => req<ShowState>("DELETE", `/api/flashbacks/${id}`),
  step: (delta: number) => req<ShowState>("POST", `/api/step/${delta}`),
  scene: (scene: string, caption = "") => req<{ id: number }>("POST", "/api/scene", { scene, caption }),
};
