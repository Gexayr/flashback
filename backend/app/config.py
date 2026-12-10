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

# Image providers besides Gemini (switchable on the control page)
CF_ACCOUNT_ID = os.environ.get("CF_ACCOUNT_ID", "").strip()
CF_API_TOKEN = os.environ.get("CF_API_TOKEN", "").strip()
CF_IMAGE_MODEL = os.environ.get("CF_IMAGE_MODEL", "@cf/black-forest-labs/flux-2-klein-4b")
CF_IMAGE_WIDTH = int(os.environ.get("CF_IMAGE_WIDTH", "1024"))  # cost ~ number of 512px tiles
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
OPENAI_IMAGE_MODEL = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-2.6-flare")
OPENAI_IMAGE_QUALITY = os.environ.get("OPENAI_IMAGE_QUALITY", "low")  # low | medium | high
LOCAL_IMAGE_URL = os.environ.get("LOCAL_IMAGE_URL", "").strip().rstrip("/")  # e.g. http://192.168.1.50:7860

PAINTERS = {"openai": "Picasso", "gemini": "Da Vinci", "cloudflare": "Van Gogh", "local": "Rembrandt",
            "placeholder": "Malevich"}
PROVIDERS = ("gemini", "openai", "cloudflare", "local", "placeholder")


def provider_ready() -> dict[str, bool]:
    return {
        "gemini": bool(API_KEY) and os.environ.get("MOCK", "0") != "1",
        "openai": bool(OPENAI_API_KEY),
        "cloudflare": bool(CF_ACCOUNT_ID and CF_API_TOKEN),
        "local": bool(LOCAL_IMAGE_URL),
        "placeholder": True,
    }


@dataclass
class Settings:
    style: str = "comic"          # key of prompts.STYLES or "custom"
    custom_style: str = ""
    language: str = "hy"          # hy | ru | en (main language of the set)
    comedian_name: str = "the comedian"
    comedian_notes: str = ""      # e.g. "bald, beard, glasses" — helps consistency
    # who is on each reference photo, by file name; empty / missing = the comedian. Same name on several
    # photos = one person from several angles. Other names = other characters of the stories (mom, a friend…)
    ref_names: dict[str, str] = field(default_factory=dict)
    cooldown: float = 4.0         # min seconds between two flashbacks
    aspect_ratio: str = "16:9"
    image_provider: str = "gemini"  # gemini | openai | cloudflare | local | placeholder
    keys_toggle: list[str] = field(default_factory=lambda: ["PageDown", "ArrowRight", "Space", "b", "B"])
    keys_clear: list[str] = field(default_factory=lambda: ["PageUp", "ArrowLeft", "Escape"])
    keys_prev: list[str] = field(default_factory=lambda: ["ArrowUp", "["])
    keys_next: list[str] = field(default_factory=lambda: ["ArrowDown", "]"])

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
