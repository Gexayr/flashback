"""Script parsing: "Name: text" lines -> utterances -> chunks short enough for one TTS request."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

SPEAKER = re.compile(r"^\s*[*_]*([^\s:*_][^:\n]{0,39}?)[*_]*\s*[:：]\s*(.*)$")
STAGE = re.compile(r"\[[^\]]*\]|\([^)]*\)")  # [laughs], (pause): not spoken, not subtitled
MAX_CHARS = 600  # per TTS request; Armenian is token-heavy, OpenAI TTS takes ~2000 tokens


@dataclass
class Chunk:
    speaker: str
    text: str
    lang: str        # hy | ru | en
    first: bool      # first chunk of an utterance (a new turn in the dialogue)


def lang_of(text: str) -> str:
    hy = sum("԰" <= c <= "֏" for c in text)
    ru = sum("Ѐ" <= c <= "ӿ" for c in text)
    if hy >= max(ru, 3):
        return "hy"
    return "ru" if ru >= 3 else "en"


def parse(raw: str, known: list[str] | None = None) -> list[tuple[str, str]]:
    """(speaker, text) per utterance. A "Word: ..." prefix counts as a speaker only if it is a known cast name or
    appears as a speaker at least twice, so "Note: ..." inside a speech stays text. Other lines continue the
    previous speaker."""
    lines = raw.replace("\r\n", "\n").split("\n")
    heads = Counter(m.group(1).strip() for ln in lines if (m := SPEAKER.match(ln)))
    names = {n.lower(): n for n in (known or [])}
    for n, c in heads.items():
        if c >= 2 and n.lower() not in names:
            names[n.lower()] = n
    out: list[list[str]] = []
    for ln in lines:
        m = SPEAKER.match(ln)
        if m and m.group(1).strip().lower() in names:
            out.append([names[m.group(1).strip().lower()], m.group(2)])
        elif ln.strip() and out:
            out[-1][1] += "\n" + ln
    res = []
    for sp, text in out:
        text = re.sub(r"\s+([,.!?:;։])", r"\1", re.sub(r"\s+", " ", STAGE.sub(" ", text))).strip()
        if re.search(r"\w", text):
            res.append((sp, text))
    return res


def split(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Split at sentence ends (also Armenian "։" and "՞" marks), then at commas, never mid-word."""
    if len(text) <= limit:
        return [text]
    parts = re.split(r"(?<=[.!?։…])\s+", text)
    out, cur = [], ""
    for p in parts:
        while len(p) > limit:  # a monster sentence: cut at the last comma / space before the limit
            cut = max(p.rfind(", ", 0, limit), p.rfind(" ", 0, limit))
            cut = cut + 1 if cut > limit // 3 else limit
            if cur:
                out.append(cur)
                cur = ""
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        if cur and len(cur) + 1 + len(p) > limit:
            out.append(cur)
            cur = p
        else:
            cur = f"{cur} {p}".strip()
    if cur:
        out.append(cur)
    return out


def chunks(utterances: list[tuple[str, str]]) -> list[Chunk]:
    out = []
    for sp, text in utterances:
        for i, t in enumerate(split(text)):
            out.append(Chunk(sp, t, lang_of(t), i == 0))
    return out
