# Flashback local generator (GPU machine)

Small HTTP service that draws Flashback images on your own NVIDIA GPU: free, no limits.
SDXL-Turbo (4 steps) + IP-Adapter *plus-face*: the comedian's face from the reference photos is carried
into the picture (weaker likeness than Nano Banana / FLUX.2, but fast and free).

## Run (Docker, Linux/Windows with NVIDIA GPU)

Needs the NVIDIA driver and [nvidia-container-toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html)
(on Windows: Docker Desktop with WSL2 GPU support).

```bash
cd local-gen
docker compose up -d --build        # first start downloads ~8 GB of models into ./models
curl http://localhost:7860/health
```

Then on the Flashback machine put the GPU machine's address into `.env`:

```
LOCAL_IMAGE_URL=http://192.168.1.50:7860
```

restart Flashback (`docker compose up -d`) and choose **Local GPU** in "Image generator" on the control page.

## Run without Docker

```bash
python -m venv .venv
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu124
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn server:app --host 0.0.0.0 --port 7860
```

## Settings (env)

| var | default | |
|---|---|---|
| `MODEL_ID` | `stabilityai/sdxl-turbo` | any diffusers text-to-image model |
| `IP_ADAPTER` | `h94/IP-Adapter:sdxl_models:ip-adapter-plus-face_sdxl_vit-h.safetensors` | `none` = no face from photos |
| `IP_SCALE` | `0.6` | higher = more like the photos, less like the scene |
| `STEPS` | `4` | turbo: 1–4 |
| `GUIDANCE` | `0` | turbo: 0; normal SDXL: 5–7 (with `STEPS=25+`) |
| `MAX_SIDE` | `1024` | lower (768) = faster |
| `CPU_OFFLOAD` | `0` | `1` for GPUs with less than 8 GB VRAM (slower) |

VRAM: SDXL-Turbo fp16 + IP-Adapter ≈ 8–9 GB. With 6 GB use `CPU_OFFLOAD=1` and `MAX_SIDE=768`.
Expected speed: RTX 3060 12 GB ≈ 1–1.5 s per 1024×576 image; RTX 4090 ≈ 0.3 s.

API: `POST /generate` (multipart: `prompt`, `width`, `height`, optional `seed`, `ref_0..ref_3` images) → JPEG.
