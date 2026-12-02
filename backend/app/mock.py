"""MOCK mode: placeholder images so the whole show flow works without an API key."""
from __future__ import annotations

import asyncio
import io
import random
import textwrap

from PIL import Image, ImageDraw, ImageFont

PALETTES = [((255, 94, 58), (255, 214, 0)), ((58, 123, 213), (0, 210, 255)),
            ((142, 45, 226), (74, 0, 224)), ((17, 153, 142), (56, 239, 125)),
            ((252, 70, 107), (63, 94, 251))]


def _render(scene: str, style: str) -> bytes:
    w, h = 1280, 720
    a, b = random.choice(PALETTES)
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(a[i] * (1 - t) + b[i] * t) for i in range(3)))
    for _ in range(14):  # comic "burst" dots
        r = random.randint(20, 90)
        x, y = random.randint(0, w), random.randint(0, h)
        d.ellipse((x - r, y - r, x + r, y + r), outline=(255, 255, 255), width=4)
    font = ImageFont.load_default(size=44)
    small = ImageFont.load_default(size=26)
    lines = textwrap.wrap(scene, 42)[:6]
    y = h // 2 - len(lines) * 28
    for line in lines:
        d.text((w // 2, y), line, font=font, fill="white", anchor="mm", stroke_width=3, stroke_fill="black")
        y += 56
    d.text((24, h - 24), f"MOCK · {style}", font=small, fill="white", anchor="ls", stroke_width=2, stroke_fill="black")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


async def image(scene: str, style: str) -> bytes:
    await asyncio.sleep(random.uniform(0.8, 1.6))  # pretend the model works
    return await asyncio.to_thread(_render, scene, style)
