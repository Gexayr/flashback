"""Environment config + show settings persisted in /data/settings.json."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

DATA = Path(os.environ.get("DATA_DIR", "/data"))
REFS = DATA / "refs"
IMAGES = DATA / "images"
SETTINGS_FILE = DATA / "settings.json"
for d in (REFS, IMAGES):
    d.mkdir(parents=True, exist_ok=True)

API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
LIVE_MODEL = os.environ.get("LIVE_MODEL", "gemini-3.1-flash-live-preview")
IMAGE_MODEL = os.environ.get("IMAGE_MODEL", "gemini-2.5-flash-image")
# MOCK=1, or no API key at all -> fake scene extraction and placeholder images
MOCK = os.environ.get("MOCK", "0") == "1" or not API_KEY


@dataclass
class Settings:
    style: str = "comic"          # key of prompts.STYLES or "custom"
    custom_style: str = ""
    language: str = "hy"          # hy | ru | en (main language of the set)
    comedian_name: str = "the comedian"
    comedian_notes: str = ""      # e.g. "bald, beard, glasses" — helps consistency
    cooldown: float = 4.0         # min seconds between two flashbacks
    aspect_ratio: str = "16:9"
    keys_toggle: list[str] = field(default_factory=lambda: ["PageDown", "ArrowRight", "Space", "b", "B"])
    keys_clear: list[str] = field(default_factory=lambda: ["PageUp", "ArrowLeft", "Escape"])

    @classmethod
    def load(cls) -> "Settings":
        try:
            raw = json.loads(SETTINGS_FILE.read_text())
            known = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
            return cls(**known)
        except (OSError, ValueError, TypeError):
            return cls()

    def save(self) -> None:
        SETTINGS_FILE.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2))

    def to_dict(self) -> dict:
        return asdict(self)
