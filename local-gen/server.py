"""Local image generator for Flashback: runs on a machine with an NVIDIA GPU.

    POST /generate  multipart: prompt, width, height, [seed], [ref_0..ref_3 images]  ->  image/jpeg
    GET  /health    model info

Default: SDXL-Turbo (4 steps) + IP-Adapter "plus-face" so the comedian's face from the reference
photos is carried into the picture. Everything is configurable with env vars (see README.md).
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import os
import threading
import time

import torch
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import Response
from PIL import Image

log = logging.getLogger("local-gen")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

MODEL_ID = os.environ.get("MODEL_ID", "stabilityai/sdxl-turbo")
# "repo:subfolder:weight_name" or "none"
IP_ADAPTER = os.environ.get("IP_ADAPTER", "h94/IP-Adapter:sdxl_models:ip-adapter-plus-face_sdxl_vit-h.safetensors")
IP_ENCODER = os.environ.get("IP_ENCODER", "h94/IP-Adapter:models/image_encoder")  # ViT-H for *_vit-h adapters
IP_SCALE = float(os.environ.get("IP_SCALE", "0.6"))  # how strongly the face is followed
STEPS = int(os.environ.get("STEPS", "4"))
GUIDANCE = float(os.environ.get("GUIDANCE", "0.0"))  # turbo models: 0
MAX_SIDE = int(os.environ.get("MAX_SIDE", "1024"))
DEVICE = os.environ.get("DEVICE", "cuda" if torch.cuda.is_available() else "cpu")
DTYPE = torch.float16 if DEVICE == "cuda" else torch.float32
CPU_OFFLOAD = os.environ.get("CPU_OFFLOAD", "0") == "1"  # for GPUs with < 8 GB VRAM (slower)
NEGATIVE = os.environ.get("NEGATIVE", "text, letters, watermark, deformed face, extra fingers, blurry")

app = FastAPI(title="Flashback local generator")
_lock = threading.Lock()  # one generation at a time on the GPU
pipe = None
has_ip = False
_embeds_cache: dict[str, object] = {}


def load() -> None:
    global pipe, has_ip
    from diffusers import AutoPipelineForText2Image
    t = time.time()
    kw = {"torch_dtype": DTYPE}
    if DEVICE == "cuda":
        kw["variant"] = os.environ.get("VARIANT", "fp16") or None
    if IP_ADAPTER != "none":
        from transformers import CLIPVisionModelWithProjection
        repo, sub = IP_ENCODER.split(":", 1)
        kw["image_encoder"] = CLIPVisionModelWithProjection.from_pretrained(repo, subfolder=sub, torch_dtype=DTYPE)
    try:
        p = AutoPipelineForText2Image.from_pretrained(MODEL_ID, **kw)
    except (OSError, ValueError):
        kw.pop("variant", None)  # model without an fp16 variant
        p = AutoPipelineForText2Image.from_pretrained(MODEL_ID, **kw)
    if IP_ADAPTER != "none":
        repo, sub, weight = IP_ADAPTER.split(":")
        p.load_ip_adapter(repo, subfolder=sub, weight_name=weight)
        p.set_ip_adapter_scale(IP_SCALE)
        has_ip = True
    if CPU_OFFLOAD and DEVICE == "cuda":
        p.enable_model_cpu_offload()
    else:
        p.to(DEVICE)
    p.set_progress_bar_config(disable=True)
    pipe = p
    log.info("loaded %s (ip-adapter: %s) on %s in %.1fs", MODEL_ID, has_ip, DEVICE, time.time() - t)


@app.on_event("startup")
def _startup() -> None:
    load()


@app.get("/health")
def health():
    return {"model": MODEL_ID, "ip_adapter": IP_ADAPTER if has_ip else None, "device": DEVICE,
            "gpu": torch.cuda.get_device_name(0) if DEVICE == "cuda" else None, "steps": STEPS}


def _ip_embeds(refs: list[Image.Image], key: str):
    """Reference photo embeddings are computed once per photo set (saves ~0.2 s per image)."""
    if key not in _embeds_cache:
        _embeds_cache.clear()
        _embeds_cache[key] = pipe.prepare_ip_adapter_image_embeds(
            ip_adapter_image=[refs], ip_adapter_image_embeds=None, device=DEVICE,
            num_images_per_prompt=1, do_classifier_free_guidance=GUIDANCE > 1)
    return _embeds_cache[key]


@app.post("/generate")
async def generate(request: Request, prompt: str = Form(...), width: int = Form(1024), height: int = Form(576),
                   seed: int | None = Form(None)):
    form = await request.form()
    raw = [await form[k].read() for k in sorted(form) if k.startswith("ref_") and hasattr(form[k], "read")]
    refs = [Image.open(io.BytesIO(b)).convert("RGB") for b in raw if b]
    scale = min(1.0, MAX_SIDE / max(width, height))
    w, h = (int(width * scale) // 64 * 64, int(height * scale) // 64 * 64)
    if w < 256 or h < 256:
        raise HTTPException(400, "image too small")
    gen = torch.Generator(device="cpu").manual_seed(seed if seed is not None else int(time.time()))
    kw = dict(prompt=prompt, negative_prompt=NEGATIVE if GUIDANCE > 1 else None, width=w, height=h,
              num_inference_steps=STEPS, guidance_scale=GUIDANCE, generator=gen)
    t = time.time()
    image = await asyncio.to_thread(_run, kw, refs, raw)  # keep the server responsive while the GPU works
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=90)
    log.info("%dx%d, %d refs, %.2fs: %s", w, h, len(refs), time.time() - t, prompt[:80])
    return Response(buf.getvalue(), media_type="image/jpeg")


def _run(kw: dict, refs: list[Image.Image], raw: list[bytes]) -> Image.Image:
    with _lock:
        if has_ip:
            if refs:
                key = hashlib.sha1(b"".join(raw)).hexdigest()
                kw["ip_adapter_image_embeds"] = _ip_embeds(refs, key)
                pipe.set_ip_adapter_scale(IP_SCALE)
            else:
                # no photos: neutral image, adapter switched off
                kw["ip_adapter_image"] = [Image.new("RGB", (224, 224))]
                pipe.set_ip_adapter_scale(0.0)
        return pipe(**kw).images[0]
