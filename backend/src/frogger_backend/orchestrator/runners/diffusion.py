import asyncio
import shutil
import uuid
from pathlib import Path
from typing import Any

from frogger_backend.orchestrator.runners.base import InferenceRunner
from frogger_backend.schemas.media import ImageGenRequest, MediaArtifact, VideoGenRequest

SUPPORTED_AUDIO_MODELS: dict[str, dict[str, Any]] = {
    "ace-step-1.5": {
        "kind": "music",
        "cli_candidates": ("ace-step-cli", "acestep", "ace_step"),
        "weight_subdirs": ("ace-step-1.5",),
        "max_duration_sec": 240.0,
        "install_hint": "Install ACE-Step 1.5 CLI/weights under models/audio/ace-step-1.5.",
    },
    "ace-step-v1-3.5b": {
        "kind": "music",
        "cli_candidates": ("ace-step-cli", "acestep", "ace_step"),
        "weight_subdirs": ("ace-step-v1-3.5b",),
        "max_duration_sec": 240.0,
        "install_hint": "Install ACE-Step v1 3.5B CLI/weights under models/audio/ace-step-v1-3.5b.",
    },
    "stable-audio-open-small": {
        "kind": "sfx",
        "cli_candidates": ("stable-audio-cli", "stable-audio", "stable_audio"),
        "weight_subdirs": ("stable-audio-open-small",),
        "max_duration_sec": 47.0,
        "install_hint": "Install Stable Audio Open Small CLI/weights under models/audio/stable-audio-open-small.",
    },
}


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
        model_lease: Any = None,
        audio_models_dir: Path | None = None,
    ) -> None:
        self.sd_binary = sd_binary
        self.flux_model = flux_model
        self.flux_vae = flux_vae
        self.flux_t5 = flux_t5
        self.wan_model = wan_model
        self.wan_vae = wan_vae
        self.out_dir = out_dir
        self.threads = threads
        self.model_lease = model_lease
        self.audio_models_dir = audio_models_dir or (flux_model.parent.parent / "audio")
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

    def _resolve_audio_backend(self, model_id: str) -> tuple[str | None, Path | None]:
        spec = SUPPORTED_AUDIO_MODELS[model_id]
        cli_bin: str | None = None
        for cand in spec["cli_candidates"]:
            found = shutil.which(cand)
            if found:
                cli_bin = found
                break

        weights_path: Path | None = None
        for sub in spec["weight_subdirs"]:
            for cand_dir in (self.audio_models_dir / sub, self.out_dir.parent / "models" / "audio" / sub):
                if cand_dir.exists():
                    weights_path = cand_dir
                    break
            if weights_path is not None:
                break
        return cli_bin, weights_path

    async def health(self) -> dict[str, Any]:
        busy = self._active_job is not None and self._active_job.returncode is None
        audio_status: dict[str, dict[str, Any]] = {}
        for mid, spec in SUPPORTED_AUDIO_MODELS.items():
            cli_bin, weights_path = self._resolve_audio_backend(mid)
            audio_status[mid] = {
                "kind": spec["kind"],
                "available": bool(cli_bin and weights_path),
                "cli_found": bool(cli_bin),
                "weights_found": bool(weights_path),
            }
        return {
            "runner": "diffusion",
            "busy": busy,
            "flux_ready": self.flux_model.exists(),
            "wan_ready": self.wan_model.exists(),
            "audio_models": audio_status,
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

    async def generate_audio(
        self,
        prompt: str,
        model_id: str,
        duration_sec: float = 10.0,
        seed: int | None = None,
    ) -> dict[str, Any]:
        """Generate local music or SFX via ACE-Step / Stable Audio Open Small with graceful fallback."""
        norm_id = str(model_id or "").strip().lower()
        if norm_id not in SUPPORTED_AUDIO_MODELS:
            return {
                "status": "unsupported_model",
                "available": False,
                "model_id": model_id,
                "supported_models": sorted(SUPPORTED_AUDIO_MODELS.keys()),
                "error": f"Unsupported audio model '{model_id}'.",
            }

        spec = SUPPORTED_AUDIO_MODELS[norm_id]
        clamped_duration = max(1.0, min(float(duration_sec), float(spec["max_duration_sec"])))
        cli_bin, weights_path = self._resolve_audio_backend(norm_id)

        missing: list[str] = []
        if not cli_bin:
            missing.append("cli")
        if weights_path is None:
            missing.append("weights")

        if missing:
            return {
                "status": "unavailable",
                "available": False,
                "model_id": norm_id,
                "kind": spec["kind"],
                "prompt": prompt,
                "duration_sec": clamped_duration,
                "seed": seed,
                "missing": missing,
                "install_hint": spec["install_hint"],
                "file_path": None,
            }

        assert cli_bin is not None and weights_path is not None
        audio_dir = self.out_dir / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        output_file = audio_dir / f"aud-{uuid.uuid4().hex[:8]}.wav"

        cmd = [
            cli_bin,
            "--model-dir",
            str(weights_path),
            "--prompt",
            prompt,
            "--duration",
            f"{clamped_duration:.2f}",
            "--output",
            str(output_file),
        ]
        if seed is not None:
            cmd.extend(["--seed", str(seed)])

        lease_acquired = False
        if self.model_lease is not None and hasattr(self.model_lease, "acquire"):
            try:
                await self.model_lease.acquire("image", holder=f"audio:{norm_id}")
                lease_acquired = True
            except Exception:
                lease_acquired = False

        try:
            await self._run_cli(cmd)
        except Exception as exc:
            return {
                "status": "error",
                "available": True,
                "model_id": norm_id,
                "kind": spec["kind"],
                "error": str(exc),
                "file_path": None,
            }
        finally:
            if lease_acquired and self.model_lease is not None and hasattr(self.model_lease, "release"):
                try:
                    await self.model_lease.release("image")
                except Exception:
                    pass

        return {
            "status": "completed",
            "available": True,
            "model_id": norm_id,
            "kind": spec["kind"],
            "prompt": prompt,
            "duration_sec": clamped_duration,
            "seed": seed,
            "file_path": str(output_file),
            "media_type": "audio/wav",
        }
