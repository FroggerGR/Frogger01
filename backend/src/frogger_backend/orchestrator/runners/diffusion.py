import asyncio
import shutil
import uuid
from pathlib import Path
from typing import Any

from frogger_backend.orchestrator.runners.base import InferenceRunner
from frogger_backend.schemas.media import ImageGenRequest, MediaArtifact, VideoGenRequest


def _detect_a720_cpu_range() -> str | None:
    """Auto-detect Cortex-A720 (MIDR PartNum 0xd81) logical CPU IDs on CIX Sky1."""
    cpu_root = Path("/sys/devices/system/cpu")
    if not cpu_root.exists():
        return None
    cpus: list[int] = []
    for cpu_dir in cpu_root.glob("cpu[0-9]*"):
        suffix = cpu_dir.name[3:]
        if not suffix.isdigit():
            continue
        midr_file = cpu_dir / "regs" / "identification" / "midr_el1"
        if not midr_file.exists():
            continue
        try:
            midr = int(midr_file.read_text(encoding="utf-8").strip(), 0)
            if ((midr >> 4) & 0xFFF) == 0xD81:
                cpus.append(int(suffix))
        except Exception:
            continue
    if not cpus:
        return None
    return ",".join(str(c) for c in sorted(cpus))


class DiffusionRunner(InferenceRunner):
    """Handles FLUX.2 [klein] 4B image gen and Wan 2.2 A14B video worker runs via sd-cli."""

    def __init__(
        self,
        sd_binary: Path,
        flux_model: Path,
        flux_vae: Path,
        flux_t5: Path,
        wan_model: Path,
        wan_vae: Path,
        out_dir: Path,
        threads: int = 8,
    ) -> None:
        self.sd_binary = sd_binary
        self.flux_model = flux_model
        self.flux_vae = flux_vae
        self.flux_t5 = flux_t5
        self.wan_model = wan_model
        self.wan_vae = wan_vae
        self.out_dir = out_dir
        self.threads = threads
        self._active_job: asyncio.subprocess.Process | None = None
        self._a720_cpus: str | None = _detect_a720_cpu_range()

    def _with_a720_affinity(self, cmd: list[str]) -> list[str]:
        if self._a720_cpus and shutil.which("taskset"):
            return ["taskset", "-c", self._a720_cpus, *cmd]
        return cmd

    async def start(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)

    async def stop(self) -> None:
        if self._active_job and self._active_job.returncode is None:
            self._active_job.terminate()
            try:
                await asyncio.wait_for(self._active_job.wait(), timeout=5.0)
            except TimeoutError:
                self._active_job.kill()
                await self._active_job.wait()
        self._active_job = None

    async def health(self) -> dict[str, Any]:
        busy = self._active_job is not None and self._active_job.returncode is None
        return {
            "runner": "diffusion",
            "busy": busy,
            "flux_ready": self.flux_model.exists(),
            "wan_ready": self.wan_model.exists(),
        }

    async def _run_cli(self, cmd: list[str]) -> None:
        exec_cmd = self._with_a720_affinity(cmd)
        self._active_job = await asyncio.create_subprocess_exec(
            *exec_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await self._active_job.communicate()
        rc = self._active_job.returncode
        self._active_job = None
        if rc != 0:
            raise RuntimeError(f"sd-cli failed (exit {rc}): {stderr.decode(errors='replace').strip()}")

    async def generate_image(
        self, prompt: str, width: int = 1024, height: int = 1024, steps: int = 4, seed: int | None = None
    ) -> MediaArtifact:
        req = ImageGenRequest(prompt=prompt, width=width, height=height, steps=steps, seed=seed)
        output_file = self.out_dir / f"img-{uuid.uuid4().hex[:8]}.png"
        output_file.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(self.sd_binary),
            "--diffusion-model", str(self.flux_model),
            "--vae", str(self.flux_vae),
            "--t5xxl", str(self.flux_t5),
            "-p", req.prompt,
            "-W", str(req.width),
            "-H", str(req.height),
            "--steps", str(req.steps),
            "--cfg-scale", "1.0",
            "--sampling-method", "euler",
            "--diffusion-fa",
            "--vae-conv-direct",
            "--vae-tiling",
            "-t", str(self.threads),
            "-o", str(output_file),
        ]
        if req.seed is not None:
            cmd.extend(["-s", str(req.seed)])
        await self._run_cli(cmd)
        return MediaArtifact(file_path=output_file, media_type="image/png")

    async def generate_video(
        self, prompt: str, duration_sec: int = 5, input_image_path: Path | None = None
    ) -> MediaArtifact:
        """Alias for generate_video_isolated used by DeferredTaskDaemon storyboards."""
        return await self.generate_video_isolated(
            prompt=prompt,
            duration_seconds=duration_sec,
            input_image_path=input_image_path,
        )

    async def generate_video_isolated(
        self, prompt: str, duration_seconds: int = 5, input_image_path: Path | None = None
    ) -> MediaArtifact:
        req = VideoGenRequest(
            prompt=prompt, duration_seconds=duration_seconds, input_image_path=input_image_path
        )
        output_file = self.out_dir / f"vid-{uuid.uuid4().hex[:8]}.mp4"
        output_file.parent.mkdir(parents=True, exist_ok=True)
        frames = max(17, req.duration_seconds * 16 + 1)
        cmd = [
            str(self.sd_binary),
            "-M", "vid_gen",
            "--diffusion-model", str(self.wan_model),
            "--vae", str(self.wan_vae),
            "-p", req.prompt,
            "-W", str(req.width),
            "-H", str(req.height),
            "--video-frames", str(frames),
            "--steps", "20",
            "--cfg-scale", "5.0",
            "--diffusion-fa",
            "--vae-conv-direct",
            "--vae-tiling",
            "--clip-on-cpu",
            "-t", str(self.threads),
            "-o", str(output_file),
        ]
        if req.input_image_path:
            cmd.extend(["-i", str(req.input_image_path)])
        await self._run_cli(cmd)
        return MediaArtifact(file_path=output_file, media_type="video/mp4")
