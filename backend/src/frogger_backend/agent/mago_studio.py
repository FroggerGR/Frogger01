"""Frogger 1 Mago Studio — Low-VRAM ComfyUI Long-Form Movie & TV Series Engine.

AGPL-3.0 Derivative Attribution:
    This module is a custom Frogger 1 fork/derivative of MagoStudio
    (`MagoStudio/MagoStudio`, licensed under AGPL-3.0), adapted to run on top of
    ComfyUI for multi-episode long-form AI movies & TV series, with hardware-aware
    low-VRAM optimizations (GGUF Q3/Q4, WanVideoBlockSwap, DisTorch Virtual VRAM,
    TeaCache, Lightx2v step distillation, Tiled VAE decode, inter-shot `/free`
    VRAM purge) and an offline CPU Storyboard/Animatic fallback renderer.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import inspect
import json
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from frogger_backend.core.config import resolve_default_data_dir
from frogger_backend.core.events import EventBus
from frogger_backend.core.logging import get_logger
from frogger_backend.core.system_advisor import detect_host_hardware
from frogger_backend.voice.audio_overview import resolve_ffmpeg_exe

logger = get_logger("frogger.mago_studio")

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*$", re.IGNORECASE | re.DOTALL)
_FENCE_START_RE = re.compile(r"^\s*```(?:json)?\s*", re.IGNORECASE)
_FENCE_END_RE = re.compile(r"\s*```\s*$")

DEFAULT_COMFY_URL = "http://127.0.0.1:8188"
DEFAULT_NEGATIVE_PROMPT = "blurry, low quality, distorted anatomy, watermark, text artifact, flicker"

CAMERA_MOTIONS: tuple[str, ...] = (
    "wide_establishing",
    "slow_push_in",
    "tracking_left",
    "tracking_right",
    "dolly_out",
    "crane_tilt_up",
)


# ---------------------------------------------------------------------------
# 1. Low-VRAM Optimization Profiles & Hardware Detection
# ---------------------------------------------------------------------------


@dataclass
class LowVramProfile:
    """Hardware-tuned ComfyUI & Mago low-VRAM optimization profile."""

    name: str
    label: str
    gguf_quant: str
    blocks_to_swap: int
    virtual_vram_gb: float
    teacache_thresh: float
    lightx2v_steps: int
    cfg: float
    tiled_vae_size: int
    tiled_vae_overlap: int
    offload_txt_emb: bool
    offload_img_emb: bool
    inter_shot_purge: bool
    resolution: str
    cli_flags: list[str] = field(default_factory=list)
    upscale_resolution: str = ""
    notes: str = ""

    def width_height(self) -> tuple[int, int]:
        """Parse WIDTHxHEIGHT string into an integer tuple."""
        parts = self.resolution.lower().split("x")
        if len(parts) == 2:
            try:
                return max(64, int(parts[0])), max(64, int(parts[1]))
            except ValueError:
                pass
        return 832, 480

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary copy of this profile."""
        data = asdict(self)
        data["cli_flags"] = list(self.cli_flags)
        w, h = self.width_height()
        data["width"] = w
        data["height"] = h
        data["cli_command"] = "python main.py " + " ".join(self.cli_flags)
        return data


LOW_VRAM_PROFILES: dict[str, LowVramProfile] = {
    "ultra_low_4gb": LowVramProfile(
        name="ultra_low_4gb",
        label="Ultra-Low VRAM (4 GB)",
        gguf_quant="Q3_K_S",
        blocks_to_swap=32,
        virtual_vram_gb=6.0,
        teacache_thresh=0.42,
        lightx2v_steps=4,
        cfg=1.0,
        tiled_vae_size=256,
        tiled_vae_overlap=64,
        offload_txt_emb=True,
        offload_img_emb=True,
        inter_shot_purge=True,
        resolution="640x360",
        cli_flags=["--novram", "--cpu-vae", "--async-offload", "--cache-lru", "1"],
        notes="Aggressive Q3_K_S + 32-block swap + CPU VAE for 4 GB GPUs.",
    ),
    "low_8gb": LowVramProfile(
        name="low_8gb",
        label="Low VRAM (8 GB)",
        gguf_quant="Q4_K_M",
        blocks_to_swap=20,
        virtual_vram_gb=4.0,
        teacache_thresh=0.40,
        lightx2v_steps=6,
        cfg=1.0,
        tiled_vae_size=384,
        tiled_vae_overlap=64,
        offload_txt_emb=True,
        offload_img_emb=False,
        inter_shot_purge=True,
        resolution="832x480",
        cli_flags=[
            "--lowvram",
            "--reserve-vram",
            "1.0",
            "--use-pytorch-cross-attention",
            "--async-offload",
            "--cache-lru",
            "2",
        ],
        notes="Balanced Q4_K_M + 20-block swap + DisTorch 4 GB virtual VRAM.",
    ),
    "mid_12gb": LowVramProfile(
        name="mid_12gb",
        label="Mid VRAM (12 GB)",
        gguf_quant="Q4_K_M",
        blocks_to_swap=10,
        virtual_vram_gb=2.0,
        teacache_thresh=0.35,
        lightx2v_steps=8,
        cfg=1.0,
        tiled_vae_size=512,
        tiled_vae_overlap=64,
        offload_txt_emb=False,
        offload_img_emb=False,
        inter_shot_purge=True,
        resolution="1280x720",
        cli_flags=["--lowvram", "--use-sage-attention", "--cache-lru", "3"],
        notes="Supports Q4_K_M/Q8_0 720p synthesis with 10-block swap & SageAttention.",
    ),
    "spark_high": LowVramProfile(
        name="spark_high",
        label="Spark / High VRAM (24+ GB)",
        gguf_quant="BF16",
        blocks_to_swap=0,
        virtual_vram_gb=0.0,
        teacache_thresh=0.30,
        lightx2v_steps=20,
        cfg=3.5,
        tiled_vae_size=1024,
        tiled_vae_overlap=128,
        offload_txt_emb=False,
        offload_img_emb=False,
        inter_shot_purge=False,
        resolution="1920x1080",
        cli_flags=["--highvram", "--use-sage-attention", "--bf16-unet"],
        notes="Full BF16/FP8 1080p pipeline with zero block swapping.",
    ),
    "cpu_story_lite": LowVramProfile(
        name="cpu_story_lite",
        label="CPU Storyboard / Animatic Lite (0 GB VRAM)",
        gguf_quant="CPU_ANIMATIC",
        blocks_to_swap=0,
        virtual_vram_gb=0.0,
        teacache_thresh=0.0,
        lightx2v_steps=1,
        cfg=1.0,
        tiled_vae_size=0,
        tiled_vae_overlap=0,
        offload_txt_emb=False,
        offload_img_emb=False,
        inter_shot_purge=False,
        resolution="480x270",
        upscale_resolution="1280x720",
        cli_flags=["--cpu"],
        notes="Zero-VRAM offline PIL + numpy + ffmpeg storyboard/animatic renderer (480x270 -> 1280x720).",
    ),
}


def get_low_vram_profile(name: str) -> LowVramProfile:
    """Return a copy of a named LowVramProfile, falling back to `low_8gb`."""
    key = (name or "").strip().lower()
    base = LOW_VRAM_PROFILES.get(key) or LOW_VRAM_PROFILES["low_8gb"]
    return copy.deepcopy(base)


def detect_low_vram_profile(
    vram_gb: float | None = None,
    ram_gb: float | None = None,
) -> LowVramProfile:
    """Select the safest LowVramProfile for the host's VRAM/RAM budget."""
    detected_vram = vram_gb
    detected_ram = ram_gb
    if detected_vram is None or detected_ram is None:
        try:
            hw = detect_host_hardware()
            if detected_vram is None:
                detected_vram = float(hw.get("vram_gb") or 0.0)
            if detected_ram is None:
                detected_ram = float(hw.get("ram_total_gb") or 8.0)
        except Exception:
            if detected_vram is None:
                detected_vram = 0.0
            if detected_ram is None:
                detected_ram = 8.0

    vram = max(0.0, float(detected_vram))
    ram = max(0.0, float(detected_ram))

    if vram <= 0.5:
        return get_low_vram_profile("cpu_story_lite")
    if vram <= 4.5:
        profile = get_low_vram_profile("ultra_low_4gb")
        if ram < 12.0:
            profile.virtual_vram_gb = 3.0
        return profile
    if vram <= 9.0:
        profile = get_low_vram_profile("low_8gb")
        if ram < 16.0:
            profile.virtual_vram_gb = 2.0
        return profile
    if vram <= 16.0:
        return get_low_vram_profile("mid_12gb")
    return get_low_vram_profile("spark_high")


# ---------------------------------------------------------------------------
# 2. Forkable ComfyUI Workflow Presets & Compiler
# ---------------------------------------------------------------------------


WORKFLOW_PRESETS: dict[str, dict[str, Any]] = {
    "wan22_lowvram_series": {
        "_meta": {
            "id": "wan22_lowvram_series",
            "name": "Wan 2.2 Low-VRAM Series Engine",
            "description": (
                "Long-form series shot pipeline combining UnetLoaderGGUF, DisTorchVirtualVRAM, "
                "WanVideoBlockSwap, TeaCache, Lightx2v step-distill LoRA, Tiled VAE decode, "
                "VHS_VideoCombine, and optional LoadImage last-frame continuity."
            ),
            "supports_continuity": True,
            "engine": "comfyui",
        },
        "1": {
            "class_type": "UnetLoaderGGUF",
            "inputs": {
                "unet_name": "wan2.2_t2v_14B_Q4_K_M.gguf",
                "quant": "Q4_K_M",
            },
        },
        "2": {
            "class_type": "DisTorchVirtualVRAM",
            "inputs": {
                "model": ["1", 0],
                "virtual_vram_gb": 4.0,
                "device": "cpu",
            },
        },
        "3": {
            "class_type": "WanVideoBlockSwap",
            "inputs": {
                "model": ["2", 0],
                "blocks_to_swap": 20,
                "offload_txt_emb": True,
                "offload_img_emb": False,
                "use_non_blocking": True,
            },
        },
        "4": {
            "class_type": "TeaCache",
            "inputs": {
                "model": ["3", 0],
                "model_type": "wan2.1_t2v_14B",
                "rel_l1_thresh": 0.40,
                "max_skip_steps": 3,
                "start_percent": 0.1,
                "end_percent": 0.9,
            },
        },
        "5": {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": ["4", 0],
                "lora_name": "wan22_lightx2v_4step_distill.safetensors",
                "strength_model": 1.0,
            },
        },
        "6": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                "type": "wan",
            },
        },
        "7": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "text": "",
                "clip": ["6", 0],
            },
        },
        "8": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "text": DEFAULT_NEGATIVE_PROMPT,
                "clip": ["6", 0],
            },
        },
        "9": {
            "class_type": "EmptyHunyuanLatentVideo",
            "inputs": {
                "width": 832,
                "height": 480,
                "length": 49,
                "batch_size": 1,
            },
        },
        "10": {
            "class_type": "LoadImage",
            "inputs": {
                "image": "",
                "upload": "image",
            },
        },
        "11": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["5", 0],
                "positive": ["7", 0],
                "negative": ["8", 0],
                "latent_image": ["9", 0],
                "seed": 42,
                "steps": 6,
                "cfg": 1.0,
                "sampler_name": "uni_pc",
                "scheduler": "simple",
                "denoise": 1.0,
            },
        },
        "12": {
            "class_type": "VAELoader",
            "inputs": {
                "vae_name": "wan_2.1_vae.safetensors",
            },
        },
        "13": {
            "class_type": "VAEDecodeTiled",
            "inputs": {
                "samples": ["11", 0],
                "vae": ["12", 0],
                "tile_size": 384,
                "overlap": 64,
                "temporal_size": 64,
                "temporal_overlap": 8,
            },
        },
        "14": {
            "class_type": "VHS_VideoCombine",
            "inputs": {
                "images": ["13", 0],
                "frame_rate": 24,
                "loop_count": 0,
                "filename_prefix": "frogger_mago_wan22",
                "format": "video/h264-mp4",
                "save_output": True,
            },
        },
    },
    "ltx25_heretic_av": {
        "_meta": {
            "id": "ltx25_heretic_av",
            "name": "LTX-2.5 Heretic Audio+Video",
            "description": (
                "Synchronized LTX-2.5 audio+video synthesis with TeaCache acceleration "
                "and Tiled VAE decoding for dialogue & atmospheric series beats."
            ),
            "supports_continuity": True,
            "engine": "comfyui",
        },
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {
                "ckpt_name": "ltx-2.5-heretic-fp8.safetensors",
            },
        },
        "2": {
            "class_type": "TeaCache",
            "inputs": {
                "model": ["1", 0],
                "model_type": "ltxv",
                "rel_l1_thresh": 0.35,
                "max_skip_steps": 3,
                "start_percent": 0.1,
                "end_percent": 0.9,
            },
        },
        "3": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "text": "",
                "clip": ["1", 1],
            },
        },
        "4": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "text": DEFAULT_NEGATIVE_PROMPT,
                "clip": ["1", 1],
            },
        },
        "5": {
            "class_type": "EmptyLTXVLatentVideo",
            "inputs": {
                "width": 832,
                "height": 480,
                "length": 49,
                "batch_size": 1,
            },
        },
        "6": {
            "class_type": "EmptyLTXVAudioLatent",
            "inputs": {
                "frames_number": 49,
                "frame_rate": 24,
                "batch_size": 1,
            },
        },
        "7": {
            "class_type": "LTXVAudioVideoConditioning",
            "inputs": {
                "positive": ["3", 0],
                "negative": ["4", 0],
                "video_latent": ["5", 0],
                "audio_latent": ["6", 0],
            },
        },
        "8": {
            "class_type": "LoadImage",
            "inputs": {
                "image": "",
                "upload": "image",
            },
        },
        "9": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["2", 0],
                "positive": ["7", 0],
                "negative": ["7", 1],
                "latent_image": ["7", 2],
                "seed": 42,
                "steps": 8,
                "cfg": 1.0,
                "sampler_name": "euler",
                "scheduler": "normal",
                "denoise": 1.0,
            },
        },
        "10": {
            "class_type": "VAEDecodeTiled",
            "inputs": {
                "samples": ["9", 0],
                "vae": ["1", 2],
                "tile_size": 384,
                "overlap": 64,
                "temporal_size": 64,
                "temporal_overlap": 8,
            },
        },
        "11": {
            "class_type": "LTXVAudioVAEDecode",
            "inputs": {
                "samples": ["9", 0],
                "audio_vae": ["1", 2],
            },
        },
        "12": {
            "class_type": "VHS_VideoCombine",
            "inputs": {
                "images": ["10", 0],
                "audio": ["11", 0],
                "frame_rate": 24,
                "loop_count": 0,
                "filename_prefix": "frogger_mago_ltx25",
                "format": "video/h264-mp4",
                "save_output": True,
            },
        },
    },
    "mago_transform_restyle": {
        "_meta": {
            "id": "mago_transform_restyle",
            "name": "Mago Frame-Range V2V Restyle / Relight",
            "description": (
                "Targeted frame-range video-to-video restyle, relighting, and masked "
                "re-synthesis using low-VRAM GGUF + BlockSwap + Tiled VAE."
            ),
            "supports_continuity": True,
            "engine": "comfyui",
        },
        "1": {
            "class_type": "VHS_LoadVideo",
            "inputs": {
                "video": "",
                "force_rate": 24,
                "frame_load_cap": 48,
                "skip_first_frames": 0,
            },
        },
        "2": {
            "class_type": "UnetLoaderGGUF",
            "inputs": {
                "unet_name": "wan2.2_t2v_14B_Q4_K_M.gguf",
                "quant": "Q4_K_M",
            },
        },
        "3": {
            "class_type": "DisTorchVirtualVRAM",
            "inputs": {
                "model": ["2", 0],
                "virtual_vram_gb": 4.0,
                "device": "cpu",
            },
        },
        "4": {
            "class_type": "WanVideoBlockSwap",
            "inputs": {
                "model": ["3", 0],
                "blocks_to_swap": 20,
                "offload_txt_emb": True,
                "offload_img_emb": False,
            },
        },
        "5": {
            "class_type": "TeaCache",
            "inputs": {
                "model": ["4", 0],
                "model_type": "wan2.1_t2v_14B",
                "rel_l1_thresh": 0.40,
            },
        },
        "6": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                "type": "wan",
            },
        },
        "7": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "text": "",
                "clip": ["6", 0],
            },
        },
        "8": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "text": DEFAULT_NEGATIVE_PROMPT,
                "clip": ["6", 0],
            },
        },
        "9": {
            "class_type": "VAELoader",
            "inputs": {
                "vae_name": "wan_2.1_vae.safetensors",
            },
        },
        "10": {
            "class_type": "VAEEncodeTiled",
            "inputs": {
                "pixels": ["1", 0],
                "vae": ["9", 0],
                "tile_size": 384,
                "overlap": 64,
            },
        },
        "11": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["5", 0],
                "positive": ["7", 0],
                "negative": ["8", 0],
                "latent_image": ["10", 0],
                "seed": 42,
                "steps": 6,
                "cfg": 1.0,
                "sampler_name": "uni_pc",
                "scheduler": "simple",
                "denoise": 0.65,
            },
        },
        "12": {
            "class_type": "VAEDecodeTiled",
            "inputs": {
                "samples": ["11", 0],
                "vae": ["9", 0],
                "tile_size": 384,
                "overlap": 64,
                "temporal_size": 64,
                "temporal_overlap": 8,
            },
        },
        "13": {
            "class_type": "VHS_VideoCombine",
            "inputs": {
                "images": ["12", 0],
                "frame_rate": 24,
                "loop_count": 0,
                "filename_prefix": "frogger_mago_restyle",
                "format": "video/h264-mp4",
                "save_output": True,
            },
        },
    },
    "cpu_story_lite": {
        "_meta": {
            "id": "cpu_story_lite",
            "name": "CPU Storyboard / Animatic Lite",
            "description": (
                "Zero-VRAM offline storyboard & animatic motion renderer using PIL, "
                "numpy, and ffmpeg (480x270 preview -> 1280x720 master cut)."
            ),
            "supports_continuity": True,
            "engine": "cpu_story_lite",
        },
        "1": {
            "class_type": "CpuStoryboardPlanner",
            "inputs": {
                "prompt": "",
                "negative_prompt": DEFAULT_NEGATIVE_PROMPT,
                "camera_motion": "slow_push_in",
                "style_palette": "cinematic_noir",
            },
        },
        "2": {
            "class_type": "CpuKineticPanZoomRenderer",
            "inputs": {
                "plan": ["1", 0],
                "width": 480,
                "height": 270,
                "fps": 12,
                "duration_sec": 2.0,
                "seed": 42,
                "prev_frame_path": "",
                "continuity_blend_frames": 5,
            },
        },
        "3": {
            "class_type": "CpuFFmpegVideoMuxer",
            "inputs": {
                "frames": ["2", 0],
                "fps": 12,
                "upscale_width": 1280,
                "upscale_height": 720,
                "format": "video/h264-mp4",
            },
        },
    },
}


def _extract_profile_overrides(opt_overrides: dict[str, Any] | None) -> dict[str, Any]:
    """Merge an optional named `vram_profile` / `profile` with explicit override keys."""
    if not opt_overrides:
        return {}
    merged: dict[str, Any] = {}
    profile_name = opt_overrides.get("vram_profile") or opt_overrides.get("profile")
    if isinstance(profile_name, str) and profile_name.strip():
        clean_prof = profile_name.strip().lower()
        prof = detect_low_vram_profile() if clean_prof == "auto" else get_low_vram_profile(clean_prof)
        merged.update(prof.to_dict())
    for k, v in opt_overrides.items():
        if v is not None:
            merged[k] = v
    return merged


def _align_to_16(value: int, minimum: int = 64) -> int:
    return max(minimum, (int(value) // 16) * 16)


def compile_comfy_workflow(
    base_workflow: dict[str, Any],
    shot: dict[str, Any],
    opt_overrides: dict[str, Any] | None = None,
    prev_frame_path: str | Path | None = None,
) -> dict[str, Any]:
    """Compile a forkable ComfyUI API workflow (or CPU animatic manifest) for a shot.

    Never mutates `base_workflow`. Injects seed, positive/negative prompts,
    low-VRAM optimization parameters (`blocks_to_swap`, `virtual_vram_gb`,
    `teacache_thresh`, `steps`/`lightx2v_steps`, `tiled_vae_size`), resolution,
    frame count, and optional `prev_frame_path` continuity input.
    """
    compiled: dict[str, Any] = copy.deepcopy(base_workflow)
    opts = _extract_profile_overrides(opt_overrides)

    prompt_text = str(shot.get("prompt") or "").strip()
    neg_text = str(shot.get("negative_prompt") or DEFAULT_NEGATIVE_PROMPT).strip()
    seed = int(opts.get("seed", shot.get("seed", 42)))
    fps = max(1, int(opts.get("fps", shot.get("fps", 24))))
    duration_sec = max(0.5, float(opts.get("duration_sec", shot.get("duration_sec", 2.0))))
    frame_count = max(5, int(round(duration_sec * fps)) + 1)
    # Wan/LTX latent frame count prefers 4k+1
    if frame_count % 4 != 1:
        frame_count = ((frame_count // 4) * 4) + 1

    width = opts.get("width")
    height = opts.get("height")
    if (width is None or height is None) and isinstance(opts.get("resolution"), str):
        parts = str(opts["resolution"]).lower().split("x")
        if len(parts) == 2:
            try:
                width = int(parts[0])
                height = int(parts[1])
            except ValueError:
                pass

    steps = opts.get("steps", opts.get("lightx2v_steps"))
    cfg = opts.get("cfg")
    blocks_to_swap = opts.get("blocks_to_swap")
    virtual_vram_gb = opts.get("virtual_vram_gb")
    teacache_thresh = opts.get("teacache_thresh")
    tile_size = opts.get("tiled_vae_size", opts.get("tile_size"))
    tile_overlap = opts.get("tiled_vae_overlap", opts.get("overlap"))
    offload_txt_emb = opts.get("offload_txt_emb")
    offload_img_emb = opts.get("offload_img_emb")
    gguf_quant = opts.get("gguf_quant")
    prev_str = str(prev_frame_path) if prev_frame_path else ""

    clip_encode_ids: list[str] = []
    load_image_id: str | None = None
    for node_id, node in compiled.items():
        if node_id.startswith("_") or not isinstance(node, dict):
            continue
        cls_name = node.get("class_type")
        if cls_name == "CLIPTextEncode":
            clip_encode_ids.append(node_id)
        elif cls_name == "LoadImage" and load_image_id is None:
            load_image_id = node_id

    for node_id, node in compiled.items():
        if node_id.startswith("_") or not isinstance(node, dict):
            continue
        cls = str(node.get("class_type") or "")
        inputs = node.setdefault("inputs", {})
        if not isinstance(inputs, dict):
            continue

        if cls == "UnetLoaderGGUF" and gguf_quant:
            q_str = str(gguf_quant)
            inputs["quant"] = q_str
            cur_name = str(inputs.get("unet_name") or "wan2.2_t2v_14B_Q4_K_M.gguf")
            replaced = re.sub(r"Q\d_[A-Z0-9_]+", q_str, cur_name)
            inputs["unet_name"] = replaced

        elif cls == "DisTorchVirtualVRAM" and virtual_vram_gb is not None:
            inputs["virtual_vram_gb"] = float(virtual_vram_gb)

        elif cls == "WanVideoBlockSwap":
            if blocks_to_swap is not None:
                inputs["blocks_to_swap"] = max(0, int(blocks_to_swap))
            if offload_txt_emb is not None:
                inputs["offload_txt_emb"] = bool(offload_txt_emb)
            if offload_img_emb is not None:
                inputs["offload_img_emb"] = bool(offload_img_emb)

        elif cls == "TeaCache" and teacache_thresh is not None:
            inputs["rel_l1_thresh"] = float(teacache_thresh)

        elif cls == "CLIPTextEncode":
            if clip_encode_ids and node_id == clip_encode_ids[0]:
                inputs["text"] = prompt_text
            elif len(clip_encode_ids) > 1 and node_id == clip_encode_ids[1]:
                inputs["text"] = neg_text

        elif cls in ("EmptyHunyuanLatentVideo", "EmptyLTXVLatentVideo"):
            if width is not None and height is not None:
                inputs["width"] = _align_to_16(int(width), 64)
                inputs["height"] = _align_to_16(int(height), 64)
            inputs["length"] = frame_count

        elif cls == "EmptyLTXVAudioLatent":
            inputs["frames_number"] = frame_count
            inputs["frame_rate"] = fps

        elif cls == "LoadImage":
            if prev_str:
                inputs["image"] = prev_str

        elif cls == "KSampler":
            inputs["seed"] = seed
            if steps is not None:
                inputs["steps"] = max(1, int(steps))
            if cfg is not None:
                inputs["cfg"] = float(cfg)
            if opts.get("denoise") is not None:
                inputs["denoise"] = float(opts["denoise"])
            if prev_str and load_image_id is not None:
                inputs["continuity_reference_image"] = [load_image_id, 0]

        elif cls in ("VAEDecodeTiled", "VAEEncodeTiled"):
            if tile_size is not None and int(tile_size) > 0:
                inputs["tile_size"] = int(tile_size)
            if tile_overlap is not None and int(tile_overlap) >= 0:
                inputs["overlap"] = int(tile_overlap)

        elif cls == "VHS_LoadVideo":
            if opts.get("source_video_path"):
                inputs["video"] = str(opts["source_video_path"])
            if opts.get("start_frame") is not None:
                inputs["skip_first_frames"] = max(0, int(opts["start_frame"]))
            if opts.get("frame_load_cap") is not None:
                inputs["frame_load_cap"] = max(1, int(opts["frame_load_cap"]))

        elif cls == "VHS_VideoCombine":
            inputs["frame_rate"] = fps
            shot_tag = str(shot.get("id") or "shot")
            inputs["filename_prefix"] = f"frogger_mago_{shot_tag}"

        elif cls == "CpuStoryboardPlanner":
            inputs["prompt"] = prompt_text
            inputs["negative_prompt"] = neg_text
            inputs["camera_motion"] = str(shot.get("camera_motion") or "slow_push_in")
            if opts.get("style_palette"):
                inputs["style_palette"] = str(opts["style_palette"])

        elif cls == "CpuKineticPanZoomRenderer":
            if width is not None and height is not None:
                inputs["width"] = max(160, int(width))
                inputs["height"] = max(90, int(height))
            inputs["fps"] = int(opts.get("cpu_fps", min(fps, 15)))
            inputs["duration_sec"] = duration_sec
            inputs["seed"] = seed
            inputs["prev_frame_path"] = prev_str

        elif cls == "CpuFFmpegVideoMuxer":
            inputs["fps"] = int(opts.get("cpu_fps", min(fps, 15)))

    compiled["_compile_info"] = {
        "shot_id": str(shot.get("id") or ""),
        "seed": seed,
        "prev_frame_path": prev_str,
        "inter_shot_purge": bool(opts.get("inter_shot_purge", True)),
        "cli_flags": list(opts.get("cli_flags") or []),
    }
    return compiled


# ---------------------------------------------------------------------------
# 3. Persistent SQLite Store (Projects, Characters, Episodes, Shots)
# ---------------------------------------------------------------------------


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class MagoProjectStore:
    """Thread-safe WAL-mode SQLite store for Mago Studio long-form projects."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        data_dir: Path | str | None = None,
    ) -> None:
        if db_path is not None:
            resolved = Path(db_path)
            if resolved.is_dir():
                resolved = resolved / "mago_studio" / "mago.db"
        elif data_dir is not None:
            resolved = Path(data_dir) / "mago_studio" / "mago.db"
        else:
            resolved = resolve_default_data_dir() / "mago_studio" / "mago.db"

        self.db_path = resolved
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._lock = threading.RLock()
        self._conns: list[sqlite3.Connection] = []
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        for pragma in (
            "PRAGMA journal_mode=WAL",
            "PRAGMA synchronous=NORMAL",
            "PRAGMA foreign_keys=ON",
            "PRAGMA busy_timeout=5000",
        ):
            try:
                conn.execute(pragma)
            except Exception:
                pass
        self._local.conn = conn
        with self._lock:
            self._conns.append(conn)
        return conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._get_conn()
            try:
                yield conn
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise

    def _init_db(self) -> None:
        with self._tx() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS mago_projects (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    format_kind TEXT NOT NULL DEFAULT 'series',
                    premise TEXT NOT NULL DEFAULT '',
                    visual_style TEXT NOT NULL DEFAULT 'cinematic noir',
                    aspect_ratio TEXT NOT NULL DEFAULT '16:9',
                    fps INTEGER NOT NULL DEFAULT 24,
                    vram_profile TEXT NOT NULL DEFAULT 'auto',
                    workflow_preset TEXT NOT NULL DEFAULT 'wan22_lowvram_series',
                    comfy_url TEXT NOT NULL DEFAULT 'http://127.0.0.1:8188',
                    workflow_overrides_json TEXT NOT NULL DEFAULT '{}',
                    forked_workflows_json TEXT NOT NULL DEFAULT '{}',
                    master_cut_path TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'draft',
                    dirty INTEGER NOT NULL DEFAULT 1,
                    saved_at REAL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS mago_characters (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES mago_projects(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'lead',
                    appearance TEXT NOT NULL DEFAULT '',
                    voice_id TEXT NOT NULL DEFAULT '',
                    seed INTEGER NOT NULL DEFAULT 101,
                    reference_image TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS mago_episodes (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES mago_projects(id) ON DELETE CASCADE,
                    episode_number INTEGER NOT NULL DEFAULT 1,
                    title TEXT NOT NULL,
                    synopsis TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS mago_shots (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES mago_projects(id) ON DELETE CASCADE,
                    episode_id TEXT REFERENCES mago_episodes(id) ON DELETE CASCADE,
                    scene_number INTEGER NOT NULL DEFAULT 1,
                    shot_number INTEGER NOT NULL DEFAULT 1,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    title TEXT NOT NULL DEFAULT '',
                    prompt TEXT NOT NULL,
                    negative_prompt TEXT NOT NULL DEFAULT '',
                    dialogue TEXT NOT NULL DEFAULT '',
                    camera_motion TEXT NOT NULL DEFAULT 'slow_push_in',
                    duration_sec REAL NOT NULL DEFAULT 2.0,
                    seed INTEGER NOT NULL DEFAULT 42,
                    character_ids_json TEXT NOT NULL DEFAULT '[]',
                    workflow_preset TEXT NOT NULL DEFAULT '',
                    continuity_from_shot_id TEXT NOT NULL DEFAULT '',
                    last_frame_path TEXT NOT NULL DEFAULT '',
                    output_clip_path TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_mago_chars_proj ON mago_characters(project_id);
                CREATE INDEX IF NOT EXISTS idx_mago_eps_proj ON mago_episodes(project_id, episode_number);
                CREATE INDEX IF NOT EXISTS idx_mago_shots_proj ON mago_shots(project_id, sort_order);
                """
            )

    def close(self) -> None:
        """Close all thread-local SQLite connections cleanly."""
        with self._lock:
            for conn in self._conns:
                try:
                    conn.close()
                except Exception:
                    pass
            self._conns.clear()
            if hasattr(self._local, "conn"):
                self._local.conn = None

    @staticmethod
    def _row_to_project(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "format_kind": row["format_kind"],
            "premise": row["premise"],
            "visual_style": row["visual_style"],
            "aspect_ratio": row["aspect_ratio"],
            "fps": int(row["fps"]),
            "vram_profile": row["vram_profile"],
            "workflow_preset": row["workflow_preset"],
            "comfy_url": row["comfy_url"],
            "workflow_overrides": json.loads(row["workflow_overrides_json"] or "{}"),
            "forked_workflows": json.loads(row["forked_workflows_json"] or "{}"),
            "master_cut_path": row["master_cut_path"],
            "status": row["status"],
            "dirty": bool(row["dirty"]),
            "saved_at": row["saved_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_character(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "name": row["name"],
            "role": row["role"],
            "appearance": row["appearance"],
            "voice_id": row["voice_id"],
            "seed": int(row["seed"]),
            "reference_image": row["reference_image"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_episode(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "episode_number": int(row["episode_number"]),
            "title": row["title"],
            "synopsis": row["synopsis"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_shot(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "episode_id": row["episode_id"],
            "scene_number": int(row["scene_number"]),
            "shot_number": int(row["shot_number"]),
            "sort_order": int(row["sort_order"]),
            "title": row["title"],
            "prompt": row["prompt"],
            "negative_prompt": row["negative_prompt"],
            "dialogue": row["dialogue"],
            "camera_motion": row["camera_motion"],
            "duration_sec": float(row["duration_sec"]),
            "seed": int(row["seed"]),
            "character_ids": json.loads(row["character_ids_json"] or "[]"),
            "workflow_preset": row["workflow_preset"],
            "continuity_from_shot_id": row["continuity_from_shot_id"],
            "last_frame_path": row["last_frame_path"],
            "output_clip_path": row["output_clip_path"],
            "status": row["status"],
            "metadata": json.loads(row["metadata_json"] or "{}"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _mark_dirty_tx(self, conn: sqlite3.Connection, project_id: str, now: float) -> None:
        conn.execute(
            "UPDATE mago_projects SET dirty = 1, updated_at = ? WHERE id = ?",
            (now, project_id),
        )

    def create_project(
        self,
        *,
        title: str,
        format_kind: str = "series",
        premise: str = "",
        visual_style: str = "cinematic noir",
        aspect_ratio: str = "16:9",
        fps: int = 24,
        vram_profile: str = "auto",
        workflow_preset: str = "wan22_lowvram_series",
        comfy_url: str = DEFAULT_COMFY_URL,
        workflow_overrides: dict[str, Any] | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a new Mago Studio project (starts dirty=True until explicit save)."""
        pid = (project_id or "").strip() or _new_id("proj")
        if not _SAFE_ID_RE.match(pid):
            raise ValueError(f"Invalid project_id: {pid!r}")
        now = time.time()
        overrides_json = json.dumps(workflow_overrides or {})
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO mago_projects (
                    id, title, format_kind, premise, visual_style, aspect_ratio, fps,
                    vram_profile, workflow_preset, comfy_url, workflow_overrides_json,
                    forked_workflows_json, master_cut_path, status, dirty, saved_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', '', 'draft', 1, NULL, ?, ?)
                """,
                (
                    pid,
                    title.strip() or "Untitled Series",
                    format_kind.strip() or "series",
                    premise.strip(),
                    visual_style.strip() or "cinematic noir",
                    aspect_ratio.strip() or "16:9",
                    max(1, int(fps)),
                    vram_profile.strip() or "auto",
                    workflow_preset.strip() or "wan22_lowvram_series",
                    (comfy_url or DEFAULT_COMFY_URL).strip().rstrip("/"),
                    overrides_json,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM mago_projects WHERE id = ?", (pid,)).fetchone()
            assert row is not None
            return self._row_to_project(row)

    def list_projects(self) -> list[dict[str, Any]]:
        """List all Mago projects ordered by most recently updated."""
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM mago_projects ORDER BY updated_at DESC"
            ).fetchall()
            projects = [self._row_to_project(r) for r in rows]
            for proj in projects:
                pid = proj["id"]
                proj["character_count"] = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM mago_characters WHERE project_id = ?", (pid,)
                    ).fetchone()[0]
                )
                proj["episode_count"] = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM mago_episodes WHERE project_id = ?", (pid,)
                    ).fetchone()[0]
                )
                proj["shot_count"] = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM mago_shots WHERE project_id = ?", (pid,)
                    ).fetchone()[0]
                )
            return projects

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        """Fetch a single project row by ID."""
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM mago_projects WHERE id = ?", (project_id,)).fetchone()
            return self._row_to_project(row) if row is not None else None

    def get_project_bundle(self, project_id: str) -> dict[str, Any] | None:
        """Fetch a project along with its characters, episodes, and ordered shots."""
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM mago_projects WHERE id = ?", (project_id,)).fetchone()
            if row is None:
                return None
            proj = self._row_to_project(row)
            chars = conn.execute(
                "SELECT * FROM mago_characters WHERE project_id = ? ORDER BY created_at ASC",
                (project_id,),
            ).fetchall()
            eps = conn.execute(
                "SELECT * FROM mago_episodes WHERE project_id = ? ORDER BY episode_number ASC, created_at ASC",
                (project_id,),
            ).fetchall()
            shots = conn.execute(
                "SELECT * FROM mago_shots WHERE project_id = ? ORDER BY sort_order ASC, scene_number ASC, shot_number ASC",
                (project_id,),
            ).fetchall()
            proj["characters"] = [self._row_to_character(c) for c in chars]
            proj["episodes"] = [self._row_to_episode(e) for e in eps]
            proj["shots"] = [self._row_to_shot(s) for s in shots]
            return proj

    def update_project(self, project_id: str, **fields: Any) -> dict[str, Any] | None:
        """Update editable project fields and set `dirty=1`."""
        allowed = {
            "title",
            "format_kind",
            "premise",
            "visual_style",
            "aspect_ratio",
            "fps",
            "vram_profile",
            "workflow_preset",
            "comfy_url",
            "master_cut_path",
            "status",
        }
        now = time.time()
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if v is None:
                continue
            if k in allowed:
                updates[k] = v.strip().rstrip("/") if k == "comfy_url" and isinstance(v, str) else v
            elif k == "workflow_overrides":
                updates["workflow_overrides_json"] = json.dumps(v)
            elif k == "forked_workflows":
                updates["forked_workflows_json"] = json.dumps(v)

        if not updates:
            return self.get_project(project_id)

        updates["dirty"] = 1
        updates["updated_at"] = now
        assignments = ", ".join(f"{col} = ?" for col in updates)
        params = list(updates.values()) + [project_id]

        with self._tx() as conn:
            cur = conn.execute(f"UPDATE mago_projects SET {assignments} WHERE id = ?", params)
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM mago_projects WHERE id = ?", (project_id,)).fetchone()
            return self._row_to_project(row) if row is not None else None

    def mark_saved(self, project_id: str) -> dict[str, Any] | None:
        """Explicitly commit a studio save: clears `dirty=0` and records `saved_at`."""
        now = time.time()
        with self._tx() as conn:
            cur = conn.execute(
                "UPDATE mago_projects SET dirty = 0, saved_at = ?, updated_at = ? WHERE id = ?",
                (now, now, project_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM mago_projects WHERE id = ?", (project_id,)).fetchone()
            return self._row_to_project(row) if row is not None else None

    def delete_project(self, project_id: str) -> bool:
        """Delete a project and cascade-remove all characters, episodes, and shots."""
        with self._tx() as conn:
            conn.execute("DELETE FROM mago_shots WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM mago_episodes WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM mago_characters WHERE project_id = ?", (project_id,))
            cur = conn.execute("DELETE FROM mago_projects WHERE id = ?", (project_id,))
            return cur.rowcount > 0

    def fork_workflow(
        self,
        project_id: str,
        fork_name: str,
        workflow_json: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Save a customized ComfyUI workflow fork onto the project and mark dirty."""
        clean_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", (fork_name or "").strip()) or "custom_fork"
        now = time.time()
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM mago_projects WHERE id = ?", (project_id,)).fetchone()
            if row is None:
                return None
            forked = json.loads(row["forked_workflows_json"] or "{}")
            forked[clean_name] = copy.deepcopy(workflow_json)
            conn.execute(
                """
                UPDATE mago_projects
                SET forked_workflows_json = ?, dirty = 1, updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(forked), now, project_id),
            )
            return {"fork_name": clean_name, "workflow": forked[clean_name]}

    def add_character(
        self,
        project_id: str,
        *,
        name: str,
        role: str = "lead",
        appearance: str = "",
        voice_id: str = "",
        seed: int = 101,
        reference_image: str = "",
        char_id: str | None = None,
    ) -> dict[str, Any]:
        """Add a persistent cast character to a project and mark the project dirty."""
        cid = (char_id or "").strip() or _new_id("char")
        now = time.time()
        with self._tx() as conn:
            if conn.execute("SELECT 1 FROM mago_projects WHERE id = ?", (project_id,)).fetchone() is None:
                raise KeyError(f"Project not found: {project_id}")
            conn.execute(
                """
                INSERT INTO mago_characters (
                    id, project_id, name, role, appearance, voice_id, seed, reference_image,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    project_id,
                    name.strip() or "Character",
                    role.strip() or "lead",
                    appearance.strip(),
                    voice_id.strip(),
                    int(seed),
                    reference_image.strip(),
                    now,
                    now,
                ),
            )
            self._mark_dirty_tx(conn, project_id, now)
            row = conn.execute("SELECT * FROM mago_characters WHERE id = ?", (cid,)).fetchone()
            assert row is not None
            return self._row_to_character(row)

    def add_episode(
        self,
        project_id: str,
        *,
        episode_number: int,
        title: str,
        synopsis: str = "",
        episode_id: str | None = None,
    ) -> dict[str, Any]:
        """Add an episode to a project and mark the project dirty."""
        eid = (episode_id or "").strip() or _new_id("ep")
        now = time.time()
        with self._tx() as conn:
            if conn.execute("SELECT 1 FROM mago_projects WHERE id = ?", (project_id,)).fetchone() is None:
                raise KeyError(f"Project not found: {project_id}")
            conn.execute(
                """
                INSERT INTO mago_episodes (
                    id, project_id, episode_number, title, synopsis, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (eid, project_id, int(episode_number), title.strip() or f"Episode {episode_number}", synopsis.strip(), now, now),
            )
            self._mark_dirty_tx(conn, project_id, now)
            row = conn.execute("SELECT * FROM mago_episodes WHERE id = ?", (eid,)).fetchone()
            assert row is not None
            return self._row_to_episode(row)

    def add_shot(
        self,
        project_id: str,
        *,
        prompt: str,
        episode_id: str | None = None,
        scene_number: int = 1,
        shot_number: int | None = None,
        sort_order: int | None = None,
        title: str = "",
        negative_prompt: str = DEFAULT_NEGATIVE_PROMPT,
        dialogue: str = "",
        camera_motion: str = "slow_push_in",
        duration_sec: float = 2.0,
        seed: int = 42,
        character_ids: list[str] | None = None,
        workflow_preset: str = "",
        continuity_from_shot_id: str = "",
        metadata: dict[str, Any] | None = None,
        shot_id: str | None = None,
    ) -> dict[str, Any]:
        """Add a storyboard/render shot to a project and mark the project dirty."""
        sid = (shot_id or "").strip() or _new_id("shot")
        now = time.time()
        with self._tx() as conn:
            if conn.execute("SELECT 1 FROM mago_projects WHERE id = ?", (project_id,)).fetchone() is None:
                raise KeyError(f"Project not found: {project_id}")
            if shot_number is None or sort_order is None:
                max_row = conn.execute(
                    "SELECT COALESCE(MAX(shot_number), 0) AS max_sn, COALESCE(MAX(sort_order), -1) AS max_so FROM mago_shots WHERE project_id = ?",
                    (project_id,),
                ).fetchone()
                if shot_number is None:
                    shot_number = int(max_row["max_sn"]) + 1
                if sort_order is None:
                    sort_order = int(max_row["max_so"]) + 1

            conn.execute(
                """
                INSERT INTO mago_shots (
                    id, project_id, episode_id, scene_number, shot_number, sort_order,
                    title, prompt, negative_prompt, dialogue, camera_motion, duration_sec,
                    seed, character_ids_json, workflow_preset, continuity_from_shot_id,
                    last_frame_path, output_clip_path, status, metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', 'pending', ?, ?, ?)
                """,
                (
                    sid,
                    project_id,
                    episode_id,
                    int(scene_number),
                    int(shot_number),
                    int(sort_order),
                    title.strip() or f"Shot {shot_number}",
                    prompt.strip(),
                    negative_prompt.strip() or DEFAULT_NEGATIVE_PROMPT,
                    dialogue.strip(),
                    camera_motion.strip() or "slow_push_in",
                    max(0.5, float(duration_sec)),
                    int(seed),
                    json.dumps(character_ids or []),
                    workflow_preset.strip(),
                    continuity_from_shot_id.strip(),
                    json.dumps(metadata or {}),
                    now,
                    now,
                ),
            )
            self._mark_dirty_tx(conn, project_id, now)
            row = conn.execute("SELECT * FROM mago_shots WHERE id = ?", (sid,)).fetchone()
            assert row is not None
            return self._row_to_shot(row)

    def get_shot(self, project_id: str, shot_id: str) -> dict[str, Any] | None:
        """Fetch a single shot within a project."""
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM mago_shots WHERE id = ? AND project_id = ?",
                (shot_id, project_id),
            ).fetchone()
            return self._row_to_shot(row) if row is not None else None

    def update_shot(self, project_id: str, shot_id: str, **fields: Any) -> dict[str, Any] | None:
        """Update shot fields (outputs, continuity paths, prompts) and mark project dirty."""
        allowed = {
            "title",
            "prompt",
            "negative_prompt",
            "dialogue",
            "camera_motion",
            "duration_sec",
            "seed",
            "workflow_preset",
            "continuity_from_shot_id",
            "last_frame_path",
            "output_clip_path",
            "status",
        }
        now = time.time()
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if v is None:
                continue
            if k in allowed:
                updates[k] = v
            elif k == "character_ids":
                updates["character_ids_json"] = json.dumps(v)
            elif k == "metadata":
                updates["metadata_json"] = json.dumps(v)
        if not updates:
            return self.get_shot(project_id, shot_id)
        updates["updated_at"] = now
        assignments = ", ".join(f"{col} = ?" for col in updates)
        params = list(updates.values()) + [shot_id, project_id]
        with self._tx() as conn:
            cur = conn.execute(
                f"UPDATE mago_shots SET {assignments} WHERE id = ? AND project_id = ?",
                params,
            )
            if cur.rowcount == 0:
                return None
            self._mark_dirty_tx(conn, project_id, now)
            row = conn.execute(
                "SELECT * FROM mago_shots WHERE id = ? AND project_id = ?",
                (shot_id, project_id),
            ).fetchone()
            return self._row_to_shot(row) if row is not None else None

    def clear_breakdown(self, project_id: str) -> None:
        """Remove existing characters, episodes, and shots for a project before re-generating."""
        now = time.time()
        with self._tx() as conn:
            conn.execute("DELETE FROM mago_shots WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM mago_episodes WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM mago_characters WHERE project_id = ?", (project_id,))
            self._mark_dirty_tx(conn, project_id, now)


# ---------------------------------------------------------------------------
# 4. CPU Storyboard / Animatic Fallback Renderer (Zero-VRAM Offline)
# ---------------------------------------------------------------------------


def _style_palette_for_prompt(visual_style: str, prompt: str) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    """Derive a deterministic 3-tone RGB cinema palette from visual style & shot prompt."""
    seed_bytes = hashlib.sha256(f"{visual_style}|{prompt}".encode("utf-8")).digest()
    style_low = (visual_style or "").lower()
    if "cyber" in style_low or "neon" in style_low:
        base_sky = (16, 22, 46)
        horizon = (52, 24, 78)
        accent = (40, 210, 220)
    elif "anime" in style_low or "ghibli" in style_low or "warm" in style_low:
        base_sky = (46, 98, 152)
        horizon = (224, 156, 98)
        accent = (244, 214, 130)
    elif "documentary" in style_low or "realistic" in style_low:
        base_sky = (34, 48, 62)
        horizon = (118, 128, 136)
        accent = (212, 180, 132)
    else:
        # Cinematic noir / dramatic default with hash shift
        base_sky = (14 + (seed_bytes[0] % 28), 18 + (seed_bytes[1] % 28), 32 + (seed_bytes[2] % 40))
        horizon = (54 + (seed_bytes[3] % 60), 42 + (seed_bytes[4] % 48), 64 + (seed_bytes[5] % 56))
        accent = (160 + (seed_bytes[6] % 80), 110 + (seed_bytes[7] % 80), 72 + (seed_bytes[8] % 90))
    return base_sky, horizon, accent


class CpuStoryRender:
    """Zero-VRAM offline storyboard & animatic renderer using PIL + numpy + ffmpeg."""

    def render_shot(
        self,
        shot: dict[str, Any],
        output_dir: Path,
        *,
        visual_style: str = "cinematic noir",
        width: int = 480,
        height: int = 270,
        fps: int = 12,
        prev_frame_path: Path | None = None,
    ) -> tuple[Path, Path]:
        """Render a kinetic storyboard clip + extract `last_frame.png`."""
        output_dir.mkdir(parents=True, exist_ok=True)
        shot_id = str(shot.get("id") or "shot")
        duration = max(0.8, min(12.0, float(shot.get("duration_sec") or 2.0)))
        total_frames = max(6, int(round(duration * fps)))
        w = max(160, (int(width) // 2) * 2)
        h = max(90, (int(height) // 2) * 2)
        seed = int(shot.get("seed") or 42)
        rng = np.random.default_rng(seed)

        prompt = str(shot.get("prompt") or shot.get("title") or "Cinematic shot")
        motion = str(shot.get("camera_motion") or "slow_push_in")
        sky_rgb, hor_rgb, acc_rgb = _style_palette_for_prompt(visual_style, prompt)

        # Build an oversized canvas (1.28x) to perform smooth camera pan/zoom
        cw, ch = int(w * 1.28), int(h * 1.28)
        yy = np.linspace(0.0, 1.0, ch, dtype=np.float32)[:, None]
        xx = np.linspace(0.0, 1.0, cw, dtype=np.float32)[None, :]
        base = np.zeros((ch, cw, 3), dtype=np.float32)
        for ch_idx in range(3):
            grad = sky_rgb[ch_idx] * (1.0 - yy) + hor_rgb[ch_idx] * yy
            # Radial key-light bloom near rule-of-thirds focal point
            fx = 0.35 + ((seed % 30) / 100.0)
            fy = 0.42
            dist = np.sqrt((xx - fx) ** 2 + (yy - fy) ** 2)
            glow = np.exp(-dist * 4.2) * acc_rgb[ch_idx] * 0.65
            base[:, :, ch_idx] = np.clip(grad + glow, 0.0, 255.0)

        canvas_img = Image.fromarray(base.astype(np.uint8), mode="RGB")
        draw = ImageDraw.Draw(canvas_img)
        # Architectural/horizon silhouettes & rule-of-thirds staging geometry
        horizon_y = int(ch * 0.64)
        sil_col = (
            max(8, sky_rgb[0] // 2),
            max(8, sky_rgb[1] // 2),
            max(10, sky_rgb[2] // 2),
        )
        draw.rectangle([0, horizon_y, cw, ch], fill=sil_col)
        for idx in range(5):
            bx = int(((idx * 0.21) + ((seed % 17) * 0.01)) * cw) % cw
            bw = int(cw * (0.06 + (idx % 3) * 0.03))
            bh = int(ch * (0.14 + ((seed + idx * 7) % 18) * 0.012))
            draw.rectangle([bx, horizon_y - bh, bx + bw, horizon_y], fill=sil_col)
        # Focal subject silhouette / rim-lit figure
        subj_x = int(cw * (0.48 + ((seed % 9) - 4) * 0.02))
        subj_y = horizon_y - int(ch * 0.12)
        rim_col = (min(255, acc_rgb[0]), min(255, acc_rgb[1]), min(255, acc_rgb[2]))
        draw.ellipse([subj_x - 16, subj_y - 36, subj_x + 16, subj_y - 4], fill=sil_col, outline=rim_col, width=2)
        draw.rounded_rectangle([subj_x - 22, subj_y - 4, subj_x + 22, horizon_y + 6], radius=8, fill=sil_col, outline=rim_col, width=1)

        prev_arr: np.ndarray | None = None
        if prev_frame_path and prev_frame_path.is_file():
            try:
                prev_img = Image.open(prev_frame_path).convert("RGB").resize((w, h), Image.Resampling.BILINEAR)
                prev_arr = np.asarray(prev_img, dtype=np.float32)
            except Exception:
                prev_arr = None

        font = ImageFont.load_default()
        bar_h = max(14, int(h * 0.08))
        frames: list[np.ndarray] = []

        for f_idx in range(total_frames):
            t = f_idx / max(1, total_frames - 1)
            if motion == "slow_push_in":
                zoom = 1.0 + 0.18 * t
                cx, cy = 0.5, 0.48
            elif motion == "dolly_out":
                zoom = 1.18 - 0.18 * t
                cx, cy = 0.5, 0.5
            elif motion == "tracking_left":
                zoom = 1.08
                cx, cy = 0.58 - 0.16 * t, 0.5
            elif motion == "tracking_right":
                zoom = 1.08
                cx, cy = 0.42 + 0.16 * t, 0.5
            elif motion == "crane_tilt_up":
                zoom = 1.08
                cx, cy = 0.5, 0.58 - 0.14 * t
            else:
                zoom = 1.02 + 0.05 * t
                cx, cy = 0.46 + 0.08 * t, 0.5

            crop_w = max(64, int(cw / zoom))
            crop_h = max(48, int(ch / zoom))
            x0 = max(0, min(cw - crop_w, int(cx * cw - crop_w / 2)))
            y0 = max(0, min(ch - crop_h, int(cy * ch - crop_h / 2)))
            cropped = canvas_img.crop((x0, y0, x0 + crop_w, y0 + crop_h)).resize((w, h), Image.Resampling.BILINEAR)

            arr = np.asarray(cropped, dtype=np.float32)
            # Subtle film grain
            grain = rng.normal(0.0, 2.5, size=(h, w, 1)).astype(np.float32)
            arr = np.clip(arr + grain, 0.0, 255.0)

            # Continuity crossfade from previous shot's last frame
            if prev_arr is not None and f_idx < 5:
                alpha = (f_idx + 1) / 5.0
                arr = (prev_arr * (1.0 - alpha)) + (arr * alpha)

            frame_img = Image.fromarray(arr.astype(np.uint8), mode="RGB")
            f_draw = ImageDraw.Draw(frame_img)
            # Letterbox bars
            f_draw.rectangle([0, 0, w, bar_h], fill=(8, 8, 12))
            f_draw.rectangle([0, h - bar_h, w, h], fill=(8, 8, 12))
            header = f"SC{shot.get('scene_number', 1)} SH{shot.get('shot_number', 1)} | {motion}"
            f_draw.text((8, max(2, (bar_h - 10) // 2)), header[:48], fill=(205, 214, 224), font=font)
            caption = (prompt[:62] + "...") if len(prompt) > 65 else prompt
            f_draw.text((8, h - bar_h + max(2, (bar_h - 10) // 2)), caption, fill=(226, 232, 240), font=font)
            frames.append(np.asarray(frame_img, dtype=np.uint8))

        last_frame_path = output_dir / f"{shot_id}_last_frame.png"
        Image.fromarray(frames[-1], mode="RGB").save(last_frame_path)

        ffmpeg_exe = resolve_ffmpeg_exe()
        if ffmpeg_exe:
            clip_path = output_dir / f"{shot_id}.mp4"
            self._encode_frames_ffmpeg(ffmpeg_exe, frames, clip_path, w, h, fps)
        else:
            clip_path = output_dir / f"{shot_id}.gif"
            pil_frames = [Image.fromarray(fr, mode="RGB") for fr in frames]
            pil_frames[0].save(
                clip_path,
                save_all=True,
                append_images=pil_frames[1:],
                duration=max(40, int(1000 / fps)),
                loop=0,
            )

        return clip_path, last_frame_path

    @staticmethod
    def _encode_frames_ffmpeg(
        ffmpeg_exe: str,
        frames: list[np.ndarray],
        out_path: Path,
        width: int,
        height: int,
        fps: int,
    ) -> None:
        raw_bytes = b"".join(fr.tobytes() for fr in frames)
        for codec in ("libx264", "mpeg4"):
            cmd = [
                ffmpeg_exe,
                "-y",
                "-f",
                "rawvideo",
                "-vcodec",
                "rawvideo",
                "-s",
                f"{width}x{height}",
                "-pix_fmt",
                "rgb24",
                "-r",
                str(fps),
                "-i",
                "-",
                "-c:v",
                codec,
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(out_path),
            ]
            proc = subprocess.run(
                cmd,
                input=raw_bytes,
                capture_output=True,
                timeout=60,
                check=False,
            )
            if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
                return
        raise RuntimeError(f"ffmpeg failed to encode {out_path.name}")


# ---------------------------------------------------------------------------
# 5. Mago Studio Service (ComfyUI Bridge, Director Swarm, Render & Transform)
# ---------------------------------------------------------------------------


def _strip_json_fences(raw: str) -> str:
    text = (raw or "").strip()
    text = _THINK_TAG_RE.sub("", text)
    text = _UNCLOSED_THINK_RE.sub("", text).strip()
    text = _FENCE_START_RE.sub("", text)
    text = _FENCE_END_RE.sub("", text)
    return text.strip()


def _parse_json_object(raw: str) -> dict[str, Any] | None:
    cleaned = _strip_json_fences(raw)
    if not cleaned:
        return None
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1])
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                return None
    return None


class MagoStudioService:
    """Orchestrates ComfyUI rendering, low-VRAM purging, Director Swarm & CPU Storyboard fallback."""

    def __init__(
        self,
        store: MagoProjectStore,
        *,
        data_dir: Path | str | None = None,
        event_bus: EventBus | None = None,
        default_comfy_url: str = DEFAULT_COMFY_URL,
    ) -> None:
        self.store = store
        self.data_dir = Path(data_dir) if data_dir is not None else store.db_path.parent.parent
        self.media_root = self.data_dir / "mago_studio" / "media"
        self.media_root.mkdir(parents=True, exist_ok=True)
        self.event_bus = event_bus
        self.default_comfy_url = default_comfy_url.rstrip("/")
        self.cpu_renderer = CpuStoryRender()

    def project_media_dir(self, project_id: str) -> Path:
        """Return the validated media directory for a project."""
        if not _SAFE_ID_RE.match(project_id or ""):
            raise ValueError(f"Invalid project_id: {project_id!r}")
        pdir = (self.media_root / project_id).resolve()
        if not pdir.is_relative_to(self.media_root.resolve()):
            raise ValueError("Invalid project media path")
        pdir.mkdir(parents=True, exist_ok=True)
        return pdir

    async def _emit(self, payload: dict[str, Any]) -> None:
        if self.event_bus is not None:
            try:
                await self.event_bus.publish("mago_progress", payload)
            except Exception:
                pass

    async def probe_comfyui(self, comfy_url: str | None = None) -> dict[str, Any]:
        """Probe ComfyUI `/system_stats` with a strict 2s timeout."""
        url = (comfy_url or self.default_comfy_url).strip().rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get(f"{url}/system_stats")
                if resp.status_code != 200:
                    return {
                        "connected": False,
                        "comfy_url": url,
                        "vram_gb": 0.0,
                        "device_name": "",
                        "error": f"HTTP {resp.status_code}",
                    }
                data = resp.json() if resp.content else {}
                devices = data.get("devices") if isinstance(data, dict) else []
                vram_gb = 0.0
                device_name = ""
                if isinstance(devices, list) and devices:
                    d0 = devices[0] if isinstance(devices[0], dict) else {}
                    vram_bytes = float(d0.get("vram_total") or 0.0)
                    vram_gb = round(vram_bytes / (1024**3), 2) if vram_bytes > 0 else 0.0
                    device_name = str(d0.get("name") or "")
                return {
                    "connected": True,
                    "comfy_url": url,
                    "vram_gb": vram_gb,
                    "device_name": device_name,
                    "error": "",
                }
        except Exception as exc:
            return {
                "connected": False,
                "comfy_url": url,
                "vram_gb": 0.0,
                "device_name": "",
                "error": str(exc),
            }

    async def _free_comfy_vram(self, comfy_url: str) -> bool:
        """Issue ComfyUI `/free` VRAM purge between shots to prevent OOM fragmentation."""
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.post(
                    f"{comfy_url.rstrip('/')}/free",
                    json={"unload_models": True, "free_memory": True},
                )
                return resp.status_code in (200, 204)
        except Exception:
            return False

    async def director_swarm_breakdown(
        self,
        project_id: str,
        *,
        premise: str = "",
        format_kind: str | None = None,
        episode_count: int = 1,
        scenes_per_episode: int = 2,
        shots_per_scene: int = 2,
        llm_call: Callable[[str], str | Awaitable[str]] | None = None,
        replace_existing: bool = True,
    ) -> dict[str, Any]:
        """Break a premise into cast characters, episodes, scenes, and continuity-chained shots."""
        project = self.store.get_project(project_id)
        if project is None:
            raise KeyError(f"Project not found: {project_id}")

        ep_count = max(1, min(12, int(episode_count)))
        sc_count = max(1, min(8, int(scenes_per_episode)))
        sh_count = max(1, min(8, int(shots_per_scene)))
        eff_premise = (premise or project.get("premise") or project.get("title") or "A cinematic journey").strip()
        eff_format = (format_kind or project.get("format_kind") or "series").strip()
        visual_style = str(project.get("visual_style") or "cinematic noir")

        self.store.update_project(project_id, premise=eff_premise, format_kind=eff_format)
        await self._emit(
            {
                "project_id": project_id,
                "stage": "director_swarm",
                "status": "planning",
                "message": "Director Swarm breaking down cast, episodes & continuity shots...",
            }
        )

        parsed_plan: dict[str, Any] | None = None
        used_fallback = True
        if llm_call is not None:
            swarm_prompt = (
                "Return strict JSON only with keys `characters` (list of {name, role, appearance, voice_id}) "
                "and `episodes` (list of {episode_number, title, synopsis, scenes: [{scene_number, shots: "
                "[{title, prompt, dialogue, camera_motion, duration_sec}]}]}). "
                f"Format: {eff_format}. Visual style: {visual_style}. "
                f"Episodes: {ep_count}, Scenes/ep: {sc_count}, Shots/scene: {sh_count}. "
                f"Premise: {eff_premise}"
            )
            try:
                raw_out = llm_call(swarm_prompt)
                if inspect.isawaitable(raw_out):
                    raw_out = await raw_out
                parsed_plan = _parse_json_object(str(raw_out))
                if parsed_plan and isinstance(parsed_plan.get("episodes"), list) and parsed_plan["episodes"]:
                    used_fallback = False
            except Exception as exc:
                logger.warning("mago_director_llm_fallback", error=str(exc))
                parsed_plan = None

        if parsed_plan is None or used_fallback:
            parsed_plan = self._build_deterministic_breakdown(
                premise=eff_premise,
                format_kind=eff_format,
                visual_style=visual_style,
                episode_count=ep_count,
                scenes_per_episode=sc_count,
                shots_per_scene=sh_count,
            )

        if replace_existing:
            self.store.clear_breakdown(project_id)

        created_chars: list[dict[str, Any]] = []
        raw_chars = parsed_plan.get("characters") or []
        for idx, ch in enumerate(raw_chars[:8]):
            if not isinstance(ch, dict):
                continue
            created_chars.append(
                self.store.add_character(
                    project_id,
                    name=str(ch.get("name") or f"Character {idx + 1}"),
                    role=str(ch.get("role") or ("lead" if idx == 0 else "supporting")),
                    appearance=str(ch.get("appearance") or f"{visual_style} wardrobe, consistent facial features"),
                    voice_id=str(ch.get("voice_id") or ("af_heart" if idx % 2 == 0 else "am_michael")),
                    seed=101 + idx * 37,
                )
            )

        char_ids = [c["id"] for c in created_chars]
        created_episodes: list[dict[str, Any]] = []
        created_shots: list[dict[str, Any]] = []
        prev_shot_id = ""
        sort_idx = 0

        for ep_idx, ep_raw in enumerate(parsed_plan.get("episodes") or [], start=1):
            if not isinstance(ep_raw, dict):
                continue
            ep_row = self.store.add_episode(
                project_id,
                episode_number=int(ep_raw.get("episode_number") or ep_idx),
                title=str(ep_raw.get("title") or f"Episode {ep_idx}"),
                synopsis=str(ep_raw.get("synopsis") or eff_premise),
            )
            created_episodes.append(ep_row)

            scenes = ep_raw.get("scenes") or []
            for sc_idx, sc_raw in enumerate(scenes, start=1):
                if not isinstance(sc_raw, dict):
                    continue
                scene_num = int(sc_raw.get("scene_number") or sc_idx)
                for sh_idx, sh_raw in enumerate(sc_raw.get("shots") or [], start=1):
                    if not isinstance(sh_raw, dict):
                        continue
                    motion = str(sh_raw.get("camera_motion") or CAMERA_MOTIONS[sort_idx % len(CAMERA_MOTIONS)])
                    shot_row = self.store.add_shot(
                        project_id,
                        episode_id=ep_row["id"],
                        scene_number=scene_num,
                        shot_number=sh_idx,
                        sort_order=sort_idx,
                        title=str(sh_raw.get("title") or f"Ep{ep_idx} Sc{scene_num} Sh{sh_idx}"),
                        prompt=str(sh_raw.get("prompt") or f"{visual_style}, {eff_premise}"),
                        dialogue=str(sh_raw.get("dialogue") or ""),
                        camera_motion=motion,
                        duration_sec=float(sh_raw.get("duration_sec") or 2.0),
                        seed=42 + sort_idx * 17,
                        character_ids=char_ids[:2],
                        continuity_from_shot_id=prev_shot_id,
                    )
                    created_shots.append(shot_row)
                    prev_shot_id = shot_row["id"]
                    sort_idx += 1

        await self._emit(
            {
                "project_id": project_id,
                "stage": "director_swarm",
                "status": "completed",
                "characters": len(created_chars),
                "episodes": len(created_episodes),
                "shots": len(created_shots),
                "fallback": used_fallback,
            }
        )
        bundle = self.store.get_project_bundle(project_id)
        assert bundle is not None
        return {
            "project": bundle,
            "used_fallback": used_fallback,
            "characters_created": len(created_chars),
            "episodes_created": len(created_episodes),
            "shots_created": len(created_shots),
        }

    @staticmethod
    def _build_deterministic_breakdown(
        *,
        premise: str,
        format_kind: str,
        visual_style: str,
        episode_count: int,
        scenes_per_episode: int,
        shots_per_scene: int,
    ) -> dict[str, Any]:
        """Deterministic multi-scene cinema breakdown when LLM is offline or malformed."""
        characters = [
            {
                "name": "Elena Vance",
                "role": "lead",
                "appearance": f"{visual_style}, weathered trench coat, sharp eyes, silver watch",
                "voice_id": "af_heart",
            },
            {
                "name": "Marcus Thorne",
                "role": "deuteragonist",
                "appearance": f"{visual_style}, dark utility jacket, brass lantern, scarred brow",
                "voice_id": "am_michael",
            },
        ]
        beats = [
            ("Establishing Arrival", "wide_establishing", "Atmosphere settles over the setting as the protagonists arrive."),
            ("Closer Investigation", "slow_push_in", "Tension rises as a hidden clue catches the key light."),
            ("Kinetic Pursuit", "tracking_left", "Rapid movement cuts across shadows with urgent momentum."),
            ("Turning Point", "dolly_out", "A quiet revelation reframes the entire mission."),
        ]

        episodes: list[dict[str, Any]] = []
        beat_idx = 0
        for ep_num in range(1, episode_count + 1):
            scenes: list[dict[str, Any]] = []
            for sc_num in range(1, scenes_per_episode + 1):
                shots: list[dict[str, Any]] = []
                for sh_num in range(1, shots_per_scene + 1):
                    label, motion, desc = beats[beat_idx % len(beats)]
                    beat_idx += 1
                    lead_name = characters[(beat_idx) % len(characters)]["name"]
                    shots.append(
                        {
                            "title": f"{label} ({sc_num}.{sh_num})",
                            "prompt": (
                                f"{visual_style} film frame, {premise}. "
                                f"Focus on {lead_name}: {desc} "
                                f"24fps anamorphic lens, consistent lighting and continuity."
                            ),
                            "dialogue": f"{lead_name}: Stay sharp—this changes everything in scene {sc_num}."
                            if sh_num % 2 == 1
                            else "",
                            "camera_motion": motion,
                            "duration_sec": 1.5,
                        }
                    )
                scenes.append({"scene_number": sc_num, "shots": shots})
            episodes.append(
                {
                    "episode_number": ep_num,
                    "title": f"{'Act' if format_kind == 'movie' else 'Episode'} {ep_num}",
                    "synopsis": f"Part {ep_num} of '{premise[:80]}'.",
                    "scenes": scenes,
                }
            )
        return {"characters": characters, "episodes": episodes}

    def _resolve_profile_and_workflow(
        self,
        project: dict[str, Any],
        opt_overrides: dict[str, Any] | None = None,
    ) -> tuple[LowVramProfile, dict[str, Any], dict[str, Any]]:
        profile_key = str((opt_overrides or {}).get("vram_profile") or project.get("vram_profile") or "auto")
        if profile_key == "auto":
            profile = detect_low_vram_profile()
        else:
            profile = get_low_vram_profile(profile_key)

        merged_opts = {
            **profile.to_dict(),
            **(project.get("workflow_overrides") or {}),
            **(opt_overrides or {}),
        }
        preset_key = str(merged_opts.get("workflow_preset") or project.get("workflow_preset") or "wan22_lowvram_series")
        forked = project.get("forked_workflows") or {}
        if preset_key in forked and isinstance(forked[preset_key], dict):
            base_wf = forked[preset_key]
        else:
            base_wf = WORKFLOW_PRESETS.get(preset_key) or WORKFLOW_PRESETS["wan22_lowvram_series"]
        return profile, base_wf, merged_opts

    async def render_project(
        self,
        project_id: str,
        *,
        render_mode: str = "auto",
        opt_overrides: dict[str, Any] | None = None,
        shot_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Render project shots via ComfyUI (with inter-shot `/free` purge) or CPU Storyboard fallback."""
        bundle = self.store.get_project_bundle(project_id)
        if bundle is None:
            raise KeyError(f"Project not found: {project_id}")

        shots = list(bundle.get("shots") or [])
        if shot_ids:
            wanted = set(shot_ids)
            shots = [s for s in shots if s["id"] in wanted]
        if not shots:
            raise ValueError("Project has no shots to render. Add shots or run Director Swarm first.")

        mode = (render_mode or "auto").strip().lower()
        comfy_url = str(bundle.get("comfy_url") or self.default_comfy_url).rstrip("/")
        use_comfy = False
        if mode in ("auto", "comfyui"):
            probe = await self.probe_comfyui(comfy_url)
            use_comfy = bool(probe.get("connected"))
            if mode == "comfyui" and not use_comfy:
                raise RuntimeError(f"ComfyUI unreachable at {comfy_url}: {probe.get('error')}")

        profile, base_wf, merged_opts = self._resolve_profile_and_workflow(bundle, opt_overrides)
        out_dir = self.project_media_dir(project_id)
        engine = "comfyui" if use_comfy else "cpu_story_lite"
        if not use_comfy:
            cpu_prof = get_low_vram_profile("cpu_story_lite")
            if "width" not in (opt_overrides or {}) and "resolution" not in (opt_overrides or {}):
                cw, ch = cpu_prof.width_height()
                merged_opts["width"] = cw
                merged_opts["height"] = ch

        rendered_shots: list[dict[str, Any]] = []
        clip_paths: list[Path] = []
        purge_count = 0
        prev_frame_by_shot: dict[str, Path] = {}
        last_rendered_frame: Path | None = None

        self.store.update_project(project_id, status="rendering")

        for idx, shot in enumerate(shots):
            sid = shot["id"]
            cont_id = str(shot.get("continuity_from_shot_id") or "")
            prev_frame: Path | None = None
            if cont_id and cont_id in prev_frame_by_shot:
                prev_frame = prev_frame_by_shot[cont_id]
            elif cont_id:
                cont_shot = self.store.get_shot(project_id, cont_id)
                if cont_shot and cont_shot.get("last_frame_path"):
                    cand = Path(str(cont_shot["last_frame_path"]))
                    if cand.is_file():
                        prev_frame = cand
            elif idx > 0 and last_rendered_frame is not None:
                prev_frame = last_rendered_frame

            await self._emit(
                {
                    "project_id": project_id,
                    "shot_id": sid,
                    "stage": "render_shot",
                    "engine": engine,
                    "index": idx + 1,
                    "total": len(shots),
                    "progress": round((idx / len(shots)) * 100.0, 1),
                }
            )

            if use_comfy:
                compiled_wf = compile_comfy_workflow(
                    base_wf,
                    shot,
                    merged_opts,
                    prev_frame_path=prev_frame,
                )
                clip_path, last_frame_path = await self._execute_comfy_shot(
                    comfy_url=comfy_url,
                    compiled_wf=compiled_wf,
                    shot_id=sid,
                    out_dir=out_dir,
                    prev_frame_path=prev_frame,
                )
                if merged_opts.get("inter_shot_purge", profile.inter_shot_purge):
                    if await self._free_comfy_vram(comfy_url):
                        purge_count += 1
            else:
                w = int(merged_opts.get("width") or 480)
                h = int(merged_opts.get("height") or 270)
                cpu_fps = int(merged_opts.get("cpu_fps") or min(int(bundle.get("fps") or 12), 15))
                clip_path, last_frame_path = await asyncio.to_thread(
                    self.cpu_renderer.render_shot,
                    shot,
                    out_dir,
                    visual_style=str(bundle.get("visual_style") or "cinematic noir"),
                    width=w,
                    height=h,
                    fps=cpu_fps,
                    prev_frame_path=prev_frame,
                )

            prev_frame_by_shot[sid] = last_frame_path
            last_rendered_frame = last_frame_path
            clip_paths.append(clip_path)

            updated_shot = self.store.update_shot(
                project_id,
                sid,
                last_frame_path=str(last_frame_path),
                output_clip_path=str(clip_path),
                status="rendered",
            )
            rendered_shots.append(
                {
                    "shot_id": sid,
                    "clip_path": str(clip_path),
                    "clip_filename": clip_path.name,
                    "clip_url": f"/api/v1/mago/media/{project_id}/{clip_path.name}",
                    "last_frame_path": str(last_frame_path),
                    "last_frame_url": f"/api/v1/mago/media/{project_id}/{last_frame_path.name}",
                    "continuity_used": str(prev_frame) if prev_frame else "",
                    "shot": updated_shot,
                }
            )

        master_cut_path = await asyncio.to_thread(
            self._concat_master_cut,
            clip_paths,
            out_dir,
        )
        self.store.update_project(
            project_id,
            master_cut_path=str(master_cut_path) if master_cut_path else "",
            status="rendered",
        )

        master_url = (
            f"/api/v1/mago/media/{project_id}/{master_cut_path.name}"
            if master_cut_path and master_cut_path.is_file()
            else ""
        )
        await self._emit(
            {
                "project_id": project_id,
                "stage": "render_complete",
                "engine": engine,
                "progress": 100.0,
                "master_cut_url": master_url,
                "clip_count": len(rendered_shots),
            }
        )
        return {
            "project_id": project_id,
            "engine": engine,
            "profile": profile.name,
            "rendered_shots": rendered_shots,
            "clip_count": len(rendered_shots),
            "inter_shot_purges": purge_count,
            "master_cut_path": str(master_cut_path) if master_cut_path else "",
            "master_cut_url": master_url,
        }

    async def _execute_comfy_shot(
        self,
        *,
        comfy_url: str,
        compiled_wf: dict[str, Any],
        shot_id: str,
        out_dir: Path,
        prev_frame_path: Path | None = None,
    ) -> tuple[Path, Path]:
        """Submit a compiled ComfyUI API graph, poll `/history/{prompt_id}`, and download output."""
        api_graph = {k: v for k, v in compiled_wf.items() if not k.startswith("_")}
        async with httpx.AsyncClient(timeout=15.0) as client:
            if prev_frame_path and prev_frame_path.is_file():
                try:
                    with prev_frame_path.open("rb") as fh:
                        up_resp = await client.post(
                            f"{comfy_url}/upload/image",
                            files={"image": (prev_frame_path.name, fh, "image/png")},
                            data={"overwrite": "true"},
                        )
                    if up_resp.status_code == 200:
                        up_name = up_resp.json().get("name")
                        if up_name:
                            for node in api_graph.values():
                                if isinstance(node, dict) and node.get("class_type") == "LoadImage":
                                    node.setdefault("inputs", {})["image"] = up_name
                                    break
                except Exception:
                    pass

            prompt_resp = await client.post(
                f"{comfy_url}/prompt",
                json={"prompt": api_graph, "client_id": f"frogger_mago_{shot_id}"},
            )
            prompt_resp.raise_for_status()
            prompt_id = str(prompt_resp.json().get("prompt_id") or "")
            if not prompt_id:
                raise RuntimeError("ComfyUI /prompt did not return a prompt_id")

            # Poll /history/{prompt_id}
            history_entry: dict[str, Any] | None = None
            deadline = time.monotonic() + 300.0
            while time.monotonic() < deadline:
                h_resp = await client.get(f"{comfy_url}/history/{prompt_id}")
                if h_resp.status_code == 200:
                    payload = h_resp.json()
                    if isinstance(payload, dict) and prompt_id in payload:
                        history_entry = payload[prompt_id]
                        break
                await asyncio.sleep(0.5)

            if not history_entry:
                raise TimeoutError(f"ComfyUI render timed out for prompt_id={prompt_id}")

            outputs = history_entry.get("outputs") or {}
            media_meta: dict[str, Any] | None = None
            for node_out in outputs.values():
                if not isinstance(node_out, dict):
                    continue
                for key in ("gifs", "videos", "images"):
                    items = node_out.get(key)
                    if isinstance(items, list) and items:
                        media_meta = items[0]
                        break
                if media_meta:
                    break

            if not media_meta:
                raise RuntimeError(f"ComfyUI completed prompt_id={prompt_id} without media outputs")

            fname = str(media_meta.get("filename") or f"{shot_id}.mp4")
            subfolder = str(media_meta.get("subfolder") or "")
            ftype = str(media_meta.get("type") or "output")
            ext = Path(fname).suffix or ".mp4"
            clip_path = out_dir / f"{shot_id}{ext}"

            dl = await client.get(
                f"{comfy_url}/view",
                params={"filename": fname, "subfolder": subfolder, "type": ftype},
            )
            dl.raise_for_status()
            clip_path.write_bytes(dl.content)

        last_frame_path = out_dir / f"{shot_id}_last_frame.png"
        self._extract_last_frame(clip_path, last_frame_path)
        return clip_path, last_frame_path

    @staticmethod
    def _extract_last_frame(clip_path: Path, out_png: Path) -> None:
        """Extract the final frame of a clip for cross-shot continuity."""
        ffmpeg_exe = resolve_ffmpeg_exe()
        if ffmpeg_exe and clip_path.suffix.lower() in (".mp4", ".mov", ".webm", ".avi"):
            proc = subprocess.run(
                [
                    ffmpeg_exe,
                    "-y",
                    "-sseof",
                    "-0.2",
                    "-i",
                    str(clip_path),
                    "-update",
                    "1",
                    "-q:v",
                    "2",
                    str(out_png),
                ],
                capture_output=True,
                timeout=20,
                check=False,
            )
            if proc.returncode == 0 and out_png.is_file():
                return
        # Fallback placeholder/copy if ffmpeg absent or image output
        if clip_path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            Image.open(clip_path).convert("RGB").save(out_png)
        else:
            Image.new("RGB", (480, 270), color=(18, 22, 30)).save(out_png)

    @staticmethod
    def _concat_master_cut(clip_paths: list[Path], out_dir: Path) -> Path | None:
        """Concatenate rendered shots into `master_cut.mp4` using ffmpeg."""
        if not clip_paths:
            return None
        ffmpeg_exe = resolve_ffmpeg_exe()
        mp4_clips = [p for p in clip_paths if p.is_file() and p.suffix.lower() == ".mp4"]
        if not ffmpeg_exe or not mp4_clips:
            return clip_paths[0] if clip_paths[0].is_file() else None

        master_path = out_dir / "master_cut.mp4"
        if len(mp4_clips) == 1:
            shutil.copyfile(mp4_clips[0], master_path)
            return master_path

        concat_txt = out_dir / "concat_list.txt"
        lines = [f"file '{p.resolve().as_posix()}'" for p in mp4_clips]
        concat_txt.write_text("\n".join(lines), encoding="utf-8")

        proc = subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_txt),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(master_path),
            ],
            capture_output=True,
            timeout=60,
            check=False,
        )
        if proc.returncode == 0 and master_path.is_file() and master_path.stat().st_size > 0:
            return master_path

        # Re-encode fallback if clip parameters differ
        proc2 = subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_txt),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(master_path),
            ],
            capture_output=True,
            timeout=60,
            check=False,
        )
        if proc2.returncode == 0 and master_path.is_file():
            return master_path
        return mp4_clips[0]

    async def transform_clip(
        self,
        project_id: str,
        shot_id: str,
        *,
        prompt: str,
        start_frame: int = 0,
        end_frame: int = 48,
        strength: float = 0.65,
        mode: str = "restyle",
    ) -> dict[str, Any]:
        """Run frame-range Video-to-Video restyle/relight on a rendered shot clip."""
        project = self.store.get_project(project_id)
        if project is None:
            raise KeyError(f"Project not found: {project_id}")
        shot = self.store.get_shot(project_id, shot_id)
        if shot is None:
            raise KeyError(f"Shot not found: {shot_id}")

        src_path = Path(str(shot.get("output_clip_path") or ""))
        if not src_path.is_file():
            raise FileNotFoundError(f"Shot '{shot_id}' must be rendered before transforming.")

        out_dir = self.project_media_dir(project_id)
        comfy_url = str(project.get("comfy_url") or self.default_comfy_url).rstrip("/")
        probe = await self.probe_comfyui(comfy_url) if mode != "cpu_fallback" else {"connected": False}

        s_frame = max(0, int(start_frame))
        e_frame = max(s_frame + 1, int(end_frame))
        clamped_strength = max(0.05, min(1.0, float(strength)))

        if probe.get("connected"):
            prof = (
                detect_low_vram_profile()
                if project.get("vram_profile") == "auto"
                else get_low_vram_profile(str(project.get("vram_profile") or "low_8gb"))
            )
            compiled = compile_comfy_workflow(
                WORKFLOW_PRESETS["mago_transform_restyle"],
                {**shot, "prompt": prompt},
                {
                    **prof.to_dict(),
                    "source_video_path": str(src_path),
                    "start_frame": s_frame,
                    "frame_load_cap": max(1, e_frame - s_frame),
                    "denoise": clamped_strength,
                },
            )
            out_clip, last_frame = await self._execute_comfy_shot(
                comfy_url=comfy_url,
                compiled_wf=compiled,
                shot_id=f"{shot_id}_xfm",
                out_dir=out_dir,
            )
            if prof.inter_shot_purge:
                await self._free_comfy_vram(comfy_url)
            engine = "comfyui"
        else:
            out_clip = out_dir / f"{shot_id}_xfm_{int(time.time())}.mp4"
            last_frame = out_dir / f"{shot_id}_xfm_last_frame.png"
            await asyncio.to_thread(
                self._cpu_ffmpeg_transform,
                src_path,
                out_clip,
                prompt=prompt,
                start_frame=s_frame,
                end_frame=e_frame,
                strength=clamped_strength,
                mode=mode,
            )
            self._extract_last_frame(out_clip, last_frame)
            engine = "cpu_ffmpeg_restyle"

        self.store.update_shot(
            project_id,
            shot_id,
            output_clip_path=str(out_clip),
            last_frame_path=str(last_frame),
            status="transformed",
        )
        await self._emit(
            {
                "project_id": project_id,
                "shot_id": shot_id,
                "stage": "transform_complete",
                "engine": engine,
                "clip_url": f"/api/v1/mago/media/{project_id}/{out_clip.name}",
            }
        )
        return {
            "project_id": project_id,
            "shot_id": shot_id,
            "engine": engine,
            "mode": mode,
            "start_frame": s_frame,
            "end_frame": e_frame,
            "strength": clamped_strength,
            "output_clip_path": str(out_clip),
            "clip_filename": out_clip.name,
            "clip_url": f"/api/v1/mago/media/{project_id}/{out_clip.name}",
            "last_frame_url": f"/api/v1/mago/media/{project_id}/{last_frame.name}",
        }

    @staticmethod
    def _cpu_ffmpeg_transform(
        src_path: Path,
        out_path: Path,
        *,
        prompt: str,
        start_frame: int,
        end_frame: int,
        strength: float,
        mode: str,
    ) -> None:
        """Apply real frame-range relight/restyle filters with ffmpeg."""
        ffmpeg_exe = resolve_ffmpeg_exe()
        if not ffmpeg_exe:
            shutil.copyfile(src_path, out_path)
            return

        low = f"{prompt} {mode}".lower()
        contrast = 1.0 + (0.35 * strength)
        saturation = 1.4 if ("neon" in low or "cyber" in low or "vivid" in low) else (0.55 if "noir" in low else 1.15)
        brightness = 0.08 * strength if "relight" in low or "bright" in low else -0.04 * strength
        enable_expr = f"between(n\\,{start_frame}\\,{end_frame})"
        vf = (
            f"eq=contrast={contrast:.2f}:brightness={brightness:.2f}:saturation={saturation:.2f}:enable='{enable_expr}',"
            f"vignette=angle=PI/4:enable='{enable_expr}'"
        )

        for codec in ("libx264", "mpeg4"):
            proc = subprocess.run(
                [
                    ffmpeg_exe,
                    "-y",
                    "-i",
                    str(src_path),
                    "-vf",
                    vf,
                    "-c:v",
                    codec,
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(out_path),
                ],
                capture_output=True,
                timeout=60,
                check=False,
            )
            if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
                return
        shutil.copyfile(src_path, out_path)
