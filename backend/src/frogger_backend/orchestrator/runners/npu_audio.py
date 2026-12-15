import asyncio
import os
import shutil
from pathlib import Path
from typing import Any

from frogger_backend.orchestrator.runners.base import InferenceRunner


def _detect_a520_cpu_range() -> str | None:
    """Auto-detect Cortex-A520 (MIDR PartNum 0xd80) logical CPU IDs on CIX Sky1."""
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
            if ((midr >> 4) & 0xFFF) == 0xD80:
                cpus.append(int(suffix))
        except Exception:
            continue
    if not cpus:
        return None
    return ",".join(str(c) for c in sorted(cpus))


class NpuAudioRunner(InferenceRunner):
    """Runs Whisper/Moonshine STT and Piper TTS fallback on CIX Sky1 NPU / ARM64 cores."""

    def __init__(
        self,
        whisper_bin: Path,
        whisper_model: Path,
        piper_bin: Path,
        piper_voice: Path,
        out_dir: Path,
    ) -> None:
        self.whisper_bin = whisper_bin
        self.whisper_model = whisper_model
        self.piper_bin = piper_bin
        self.piper_voice = piper_voice
        self.out_dir = out_dir
        self._a520_cpus: str | None = _detect_a520_cpu_range()

    def _with_a520_affinity(self, cmd: list[str]) -> list[str]:
        if self._a520_cpus and shutil.which("taskset"):
            return ["taskset", "-c", self._a520_cpus, *cmd]
        return cmd

    async def start(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)

    async def stop(self) -> None:
        pass

    async def health(self) -> dict[str, Any]:
        return {
            "runner": "npu_audio",
            "npu_device": Path("/dev/aipu").exists() or Path("/dev/aipu0").exists(),
            "stt_ready": self.whisper_model.exists(),
            "tts_ready": self.piper_voice.exists(),
        }

    async def transcribe(self, audio_path: Path) -> str:
        cmd = self._with_a520_affinity([
            str(self.whisper_bin),
            "-m", str(self.whisper_model),
            "-f", str(audio_path),
            "-t", "4",
            "--no-timestamps",
            "-nt",
        ])
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"STT failed: {stderr.decode(errors='replace')}")
        return stdout.decode(errors="replace").strip()

    async def synthesize_speech(self, text: str, out_id: str) -> str:
        out_wav = self.out_dir / f"{out_id}.wav"
        env = os.environ.copy()
        env["OMP_NUM_THREADS"] = "4"
        env["ORT_NUM_THREADS"] = "4"
        cmd = self._with_a520_affinity([
            str(self.piper_bin),
            "--model", str(self.piper_voice),
            "--output_file", str(out_wav),
        ])
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        _, stderr = await proc.communicate(input=text.encode("utf-8"))
        if proc.returncode != 0:
            raise RuntimeError(f"TTS failed: {stderr.decode(errors='replace')}")
        return str(out_wav)
