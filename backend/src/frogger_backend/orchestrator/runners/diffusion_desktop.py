"""Cross-platform image and 5-second video runner backed by stable-diffusion.cpp."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional


@dataclass
class VideoGenRequest:
    prompt: str
    output_path: Path
    model_path: Path
    vae_path: Optional[Path] = None
    t5_path: Optional[Path] = None
    width: int = 832
    height: int = 480
    frames: int = 81  # ~5 seconds at 16 fps
    steps: int = 25
    seed: int = -1
    low_vram_12gb: bool = True  # Tuned for RX 6700 XT 12GB + 32GB RAM


class StableDiffusionCppRunner:
    """Wraps bundled sd-cli / sd-server for Vulkan, Metal, CUDA, and CPU."""

    def __init__(self, sd_cli_bin: Path, backend: str = "auto") -> None:
        self.sd_cli_bin = sd_cli_bin
        self.backend = backend

    def build_video_cmd(self, req: VideoGenRequest) -> List[str]:
        cmd = [
            str(self.sd_cli_bin),
            "-M", "vid_gen",
            "--diffusion-model", str(req.model_path),
            "-p", req.prompt,
            "-W", str(req.width),
            "-H", str(req.height),
            "--video-frames", str(req.frames),
            "--steps", str(req.steps),
            "-s", str(req.seed),
            "-o", str(req.output_path),
            "--backend", self.backend,
            "--attn-type", "off,diffusion=flash",
        ]
        if req.vae_path:
            cmd.extend(["--vae", str(req.vae_path)])
        if req.t5_path:
            cmd.extend(["--t5xxl", str(req.t5_path)])
        if req.low_vram_12gb:
            # Keeps 12GB VRAM cards (e.g. RX 6700 XT) from OOMing on Wan 2.1/2.2
            cmd.extend([
                "--offload-to-cpu",
                "--vae-tiling",
                "--params-backend", "te=cpu,vae=cpu",
            ])
        return cmd

    def generate_video(self, req: VideoGenRequest, timeout_s: int = 3600) -> Path:
        req.output_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = self.build_video_cmd(req)
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"sd-cli video generation failed (code {result.returncode}): "
                f"{result.stderr.strip()}"
            )
        return req.output_path
