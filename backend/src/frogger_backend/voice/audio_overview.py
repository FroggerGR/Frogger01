"""Grounded two-host Audio Overview (podcast) builder for Frogger 1 (Workstream H)."""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import os
import re
import shutil
import sys
import time
import uuid
import wave
from collections.abc import Callable
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from frogger_backend.core.config import resolve_default_data_dir
from frogger_backend.core.logging import get_logger

logger = get_logger("frogger.audio_overview")

_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*$", re.IGNORECASE | re.DOTALL)
_FENCE_START_RE = re.compile(r"^\s*```(?:json)?\s*", re.IGNORECASE)
_FENCE_END_RE = re.compile(r"\s*```\s*$")
_TTS_CLEAN_RE = re.compile(r"[`*_#>]")

DEFAULT_HOST_A_VOICE = "af_heart"
DEFAULT_HOST_B_VOICE = "am_michael"
DEFAULT_SAMPLE_RATE = 24000
MIN_PAUSE_MS = 180
MAX_PAUSE_MS = 320


def resolve_ffmpeg_exe() -> str | None:
    """Resolve ffmpeg via PATH first, then imageio-ffmpeg if installed."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        imageio_ffmpeg = importlib.import_module("imageio_ffmpeg")
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return str(exe)
    except Exception:
        pass
    return None


def strip_thinking_and_fences(raw: str) -> str:
    """Remove accidental <think> blocks and markdown code fences from LLM output."""
    text = (raw or "").strip()
    text = _THINK_TAG_RE.sub("", text)
    text = _UNCLOSED_THINK_RE.sub("", text)
    text = text.strip()
    text = _FENCE_START_RE.sub("", text)
    text = _FENCE_END_RE.sub("", text)
    return text.strip()


def clean_and_parse_script(raw: str) -> list[dict[str, str]]:
    """Parse a two-host JSON script (`[{"speaker": "A"|"B", "text": "...", "citation": "[1]"}]`)."""
    cleaned = strip_thinking_and_fences(raw)
    if not cleaned:
        return []

    parsed: Any = None
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("[")
        end = cleaned.rfind("]")
        if start != -1 and end > start:
            snippet = cleaned[start : end + 1]
            try:
                parsed = json.loads(snippet)
            except json.JSONDecodeError:
                parsed = None

    turns: list[dict[str, str]] = []
    if isinstance(parsed, dict) and isinstance(parsed.get("turns"), list):
        parsed = parsed["turns"]

    if isinstance(parsed, list):
        for idx, item in enumerate(parsed):
            if not isinstance(item, dict):
                continue
            raw_text = str(item.get("text") or item.get("line") or item.get("content") or "").strip()
            text = _TTS_CLEAN_RE.sub("", raw_text).strip()
            if not text:
                continue
            raw_spk = str(item.get("speaker") or item.get("host") or "").strip().upper()
            if raw_spk in ("A", "HOST A", "HOST_A", "ALEX"):
                speaker = "A"
            elif raw_spk in ("B", "HOST B", "HOST_B", "SAM"):
                speaker = "B"
            else:
                speaker = "A" if idx % 2 == 0 else "B"
            citation = str(item.get("citation") or item.get("citations") or "").strip()
            turns.append({"speaker": speaker, "text": text, "citation": citation})
        if turns:
            return turns

    # Plain-text fallback for non-JSON responses like "A: ...\nB: ..."
    line_re = re.compile(r"^(?:Host\s+)?([AB])\s*:\s*(.+)$", re.IGNORECASE)
    for idx, line in enumerate(cleaned.splitlines()):
        s = line.strip()
        if not s:
            continue
        m = line_re.match(s)
        if m:
            speaker = m.group(1).upper()
            body = _TTS_CLEAN_RE.sub("", m.group(2)).strip()
        else:
            speaker = "A" if idx % 2 == 0 else "B"
            body = _TTS_CLEAN_RE.sub("", s).strip()
        if body:
            cite_m = re.search(r"(\[\d+\](?:\[\d+\])*)", body)
            turns.append(
                {
                    "speaker": speaker,
                    "text": body,
                    "citation": cite_m.group(1) if cite_m else "",
                }
            )
    return turns


def _build_extractive_fallback_script(
    source_text: str,
    target_minutes: float = 2.0,
) -> list[dict[str, str]]:
    """Build a grounded two-host script directly from source sentences if local LLM is offline."""
    blocks = re.split(r"\n(?=\[\d+\])", source_text.strip())
    turns: list[dict[str, str]] = []
    max_turns = max(4, min(16, int(round(target_minutes * 5))))

    for block in blocks:
        b = block.strip()
        if not b:
            continue
        cite_m = re.match(r"^(\[\d+\])\s*(.*)$", b, re.DOTALL)
        citation = cite_m.group(1) if cite_m else "[1]"
        body = cite_m.group(2) if cite_m else b
        sentences = [
            _TTS_CLEAN_RE.sub("", s).strip()
            for s in re.split(r"(?<=[.!?])\s+", body)
            if len(s.strip()) > 12
        ]
        if not sentences:
            sentences = [_TTS_CLEAN_RE.sub("", body[:240]).strip()]
        for sent in sentences:
            if not sent:
                continue
            idx = len(turns)
            speaker = "A" if idx % 2 == 0 else "B"
            if idx == 0:
                line = f"Welcome to today's Frogger audio overview. Let's look at the key points: {sent}"
            elif speaker == "B":
                line = f"That stands out. Adding to that, {sent}"
            else:
                line = f"Right, and another important detail is that {sent}"
            turns.append({"speaker": speaker, "text": line[:420], "citation": citation})
            if len(turns) >= max_turns:
                return turns

    if not turns:
        turns.append(
            {
                "speaker": "A",
                "text": "Here is a brief audio overview of the provided material.",
                "citation": "[1]",
            }
        )
    return turns


def _read_wav_mono_pcm16(wav_path: Path, target_rate: int | None = None) -> tuple[np.ndarray, int]:
    """Load a WAV file as mono int16 numpy array, resampling if target_rate differs."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        rate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if sampwidth == 2:
        samples: np.ndarray = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    elif sampwidth == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) * 256.0
    elif sampwidth == 4:
        samples = (np.frombuffer(raw, dtype=np.int32).astype(np.float32)) / 65536.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth}")

    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)

    out_rate = target_rate or rate
    if out_rate != rate and len(samples) > 1:
        new_len = max(1, int(round(len(samples) * (out_rate / float(rate)))))
        x_old = np.linspace(0.0, 1.0, num=len(samples), endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
        samples = np.interp(x_new, x_old, samples).astype(np.float32)
        rate = out_rate

    pcm16 = np.clip(np.round(samples), -32768, 32767).astype(np.int16)
    return pcm16, rate


def _write_wav_mono_pcm16(wav_path: Path, samples: np.ndarray, sample_rate: int) -> None:
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    pcm16 = np.clip(samples, -32768, 32767).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())


class AudioOverviewBuilder:
    """Generates grounded two-host audio overviews with citation-aware timeline manifests."""

    def __init__(
        self,
        llama_url: str,
        tts_synth_fn: Callable[..., Any] | None = None,
        out_dir: Path | str | None = None,
        *,
        llm_router: Callable[..., tuple[str, dict[str, str], str, bool]] | None = None,
        llm_http: httpx.AsyncClient | None = None,
        model_lease: Any = None,
        throughput_gate: Any = None,
        kokoro_dir: Path | None = None,
        piper_bin: Path | None = None,
        piper_voice: Path | None = None,
        phonon_dir: Path | None = None,
    ) -> None:
        self._llama_url = llama_url.rstrip("/")
        self._tts_synth_fn = tts_synth_fn
        if out_dir is not None:
            self.out_dir = Path(out_dir)
        else:
            env_data = os.environ.get("FROGGER_DATA_DIR", "").strip()
            base_data = Path(env_data) if env_data else resolve_default_data_dir()
            self.out_dir = base_data / "media" / "audio_overviews"

        self._llm_router = llm_router
        self._owns_http = llm_http is None
        self._http = llm_http or httpx.AsyncClient(timeout=120.0)
        self._model_lease = model_lease
        self._throughput_gate = throughput_gate

        env_models = os.environ.get("FROGGER_MODELS_DIR", "").strip()
        models_dir = Path(env_models) if env_models else (resolve_default_data_dir() / "models")
        self._phonon_dir = phonon_dir or (models_dir / "npu" / "phonon")
        self._kokoro_dir = kokoro_dir or (models_dir / "npu" / "kokoro")
        self._piper_bin = piper_bin or Path(shutil.which("piper") or "piper")
        self._piper_voice = piper_voice or (self._kokoro_dir / "en_US-lessac-medium.onnx")
        self._kokoro: Any = None

    async def shutdown(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    def tts_capabilities(self) -> dict[str, Any]:
        """Report local TTS and ffmpeg availability without raising."""
        phonon_ready = self._phonon_available()
        kokoro_ready = self._kokoro_available()
        piper_ready = self._piper_available()
        ffmpeg_exe = resolve_ffmpeg_exe()
        return {
            "custom_tts_fn": self._tts_synth_fn is not None,
            "phonon_31m": phonon_ready,
            "kokoro_82m": kokoro_ready,
            "piper": piper_ready,
            "os_native_tts": self._os_native_tts_available(),
            "ffmpeg_available": ffmpeg_exe is not None,
            "ffmpeg_path": ffmpeg_exe,
        }

    @staticmethod
    def _os_native_tts_available() -> bool:
        if os.name == "nt":
            return bool(shutil.which("powershell") or shutil.which("powershell.exe"))
        if sys.platform == "darwin":
            return bool(shutil.which("say"))
        return bool(shutil.which("espeak-ng") or shutil.which("espeak"))

    def _phonon_available(self) -> bool:
        try:
            import importlib.util

            has_pkg = (
                importlib.util.find_spec("phonon") is not None
                or importlib.util.find_spec("phonon_tts") is not None
            )
        except Exception:
            has_pkg = False
        has_model = self._phonon_dir.is_dir() and any(self._phonon_dir.glob("*.onnx"))
        return bool(has_pkg and has_model)

    def _kokoro_available(self) -> bool:
        kokoro_onnx = self._kokoro_dir / "kokoro-v1_0.onnx"
        voices_bin = self._kokoro_dir / "voices-v1_0.bin"
        if not (kokoro_onnx.is_file() and voices_bin.is_file()):
            return False
        try:
            import importlib.util

            return importlib.util.find_spec("kokoro_onnx") is not None
        except Exception:
            return False

    def _piper_available(self) -> bool:
        bin_exists = self._piper_bin.is_file() or bool(shutil.which(str(self._piper_bin)))
        return bool(bin_exists and self._piper_voice.is_file())

    def _ensure_kokoro(self) -> Any:
        if self._kokoro is None and self._kokoro_available():
            from kokoro_onnx import Kokoro

            self._kokoro = Kokoro(
                str(self._kokoro_dir / "kokoro-v1_0.onnx"),
                str(self._kokoro_dir / "voices-v1_0.bin"),
            )
        return self._kokoro

    async def _call_custom_tts(self, text: str, voice: str, out_wav: Path) -> Path:
        assert self._tts_synth_fn is not None
        sig = inspect.signature(self._tts_synth_fn)
        params = list(sig.parameters.values())
        positional_count = sum(
            1
            for p in params
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        )
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)

        if has_varargs or positional_count >= 3 or "out_path" in sig.parameters:
            result = self._tts_synth_fn(text, voice, out_wav)
        elif positional_count == 2:
            second_name = params[1].name
            if second_name == "out_id":
                result = self._tts_synth_fn(text, out_wav.stem)
            else:
                result = self._tts_synth_fn(text, voice)
        else:
            result = self._tts_synth_fn(text)

        if inspect.isawaitable(result):
            result = await result

        if isinstance(result, (bytes, bytearray)):
            raw = bytes(result)
            if raw.startswith(b"RIFF"):
                out_wav.write_bytes(raw)
            else:
                pcm = np.frombuffer(raw, dtype=np.int16)
                _write_wav_mono_pcm16(out_wav, pcm, DEFAULT_SAMPLE_RATE)
            return out_wav

        if isinstance(result, (Path, str)):
            res_path = Path(result)
            if res_path.resolve() != out_wav.resolve() and res_path.is_file():
                shutil.copyfile(res_path, out_wav)
            if out_wav.is_file():
                return out_wav
            raise FileNotFoundError(f"TTS synthesizer returned missing path: {res_path}")

        if out_wav.is_file():
            return out_wav
        raise RuntimeError("Custom tts_synth_fn did not produce a WAV file or bytes.")

    async def _synthesize_turn(self, text: str, voice: str, out_wav: Path) -> Path:
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        if self._tts_synth_fn is not None:
            return await self._call_custom_tts(text, voice, out_wav)

        # 1. Phonon 31M (if Python package + ONNX weights present)
        if self._phonon_available():
            try:
                loop = asyncio.get_running_loop()

                def _run_phonon() -> None:
                    try:
                        phonon_mod = importlib.import_module("phonon_tts")
                    except ImportError:
                        phonon_mod = importlib.import_module("phonon")
                    synth = getattr(phonon_mod, "synthesize_to_wav", None) or getattr(phonon_mod, "synthesize", None)
                    if not callable(synth):
                        raise RuntimeError("Phonon module has no synthesize entrypoint")
                    out = synth(text, voice=voice, model_dir=str(self._phonon_dir), out_path=str(out_wav))
                    if isinstance(out, (bytes, bytearray)) and not out_wav.is_file():
                        out_wav.write_bytes(bytes(out))

                await loop.run_in_executor(None, _run_phonon)
                if out_wav.is_file() and out_wav.stat().st_size > 44:
                    return out_wav
            except Exception as exc:
                logger.debug("Phonon 31M synthesis failed, falling back to Kokoro-82M: %s", exc)

        # 2. Kokoro-82M ONNX
        kokoro = self._ensure_kokoro()
        if kokoro is not None:
            loop = asyncio.get_running_loop()

            def _run_kokoro() -> None:
                try:
                    samples, sr = kokoro.create(text, voice=voice, speed=1.0, lang="en-us")
                except Exception:
                    samples, sr = kokoro.create(text, voice=DEFAULT_HOST_A_VOICE, speed=1.0, lang="en-us")
                pcm16 = np.clip(np.asarray(samples, dtype=np.float32) * 32767.0, -32768, 32767).astype(np.int16)
                _write_wav_mono_pcm16(out_wav, pcm16, int(sr or DEFAULT_SAMPLE_RATE))

            await loop.run_in_executor(None, _run_kokoro)
            return out_wav

        # 3. Piper CLI fallback
        if self._piper_available():
            piper_exe = str(self._piper_bin)
            resolved = shutil.which(piper_exe) or piper_exe
            proc = await asyncio.create_subprocess_exec(
                resolved,
                "--model",
                str(self._piper_voice),
                "--output_file",
                str(out_wav),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await proc.communicate(input=text.encode("utf-8"))
            if proc.returncode == 0 and out_wav.is_file():
                return out_wav
            raise RuntimeError(f"Piper TTS failed: {stderr.decode(errors='replace')}")

        # 4. Zero-dependency OS native TTS fallback (Windows SAPI, macOS say, Linux espeak)
        if self._os_native_tts_available():
            clean_text = _TTS_CLEAN_RE.sub(" ", str(text or "")).strip() or "Overview note."
            want_male = str(voice or "").lower().startswith(("am_", "bm_", "male"))
            if os.name == "nt":
                ps_exe = shutil.which("powershell") or shutil.which("powershell.exe") or "powershell"
                ps_script = (
                    "Add-Type -AssemblyName System.Speech; "
                    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    "$g = if ($env:FROGGER_TTS_GENDER -eq 'male') { 'Male' } else { 'Female' }; "
                    "try { $s.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::$g) } catch {}; "
                    "$s.Rate = if ($env:FROGGER_TTS_GENDER -eq 'male') { 0 } else { 1 }; "
                    "$s.SetOutputToWaveFile($env:FROGGER_TTS_OUT); "
                    "$s.Speak($env:FROGGER_TTS_TEXT); "
                    "$s.Dispose()"
                )
                env = {
                    **os.environ,
                    "FROGGER_TTS_OUT": str(out_wav),
                    "FROGGER_TTS_TEXT": clean_text,
                    "FROGGER_TTS_GENDER": "male" if want_male else "female",
                }
                proc = await asyncio.create_subprocess_exec(
                    ps_exe,
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    ps_script,
                    env=env,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, stderr = await proc.communicate()
                if proc.returncode == 0 and out_wav.is_file() and out_wav.stat().st_size > 44:
                    return out_wav
                logger.warning("Windows SAPI TTS failed: %s", stderr.decode(errors="replace")[:240])
            elif sys.platform == "darwin" and shutil.which("say"):
                proc = await asyncio.create_subprocess_exec(
                    "say",
                    "-o",
                    str(out_wav),
                    f"--data-format=LEI16@{DEFAULT_SAMPLE_RATE}",
                    clean_text,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await proc.communicate()
                if proc.returncode == 0 and out_wav.is_file() and out_wav.stat().st_size > 44:
                    return out_wav
            else:
                espeak_bin = shutil.which("espeak-ng") or shutil.which("espeak")
                if espeak_bin:
                    voice_arg = "en+m3" if want_male else "en+f3"
                    proc = await asyncio.create_subprocess_exec(
                        espeak_bin,
                        "-v",
                        voice_arg,
                        "-w",
                        str(out_wav),
                        clean_text,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    await proc.communicate()
                    if proc.returncode == 0 and out_wav.is_file() and out_wav.stat().st_size > 44:
                        return out_wav

        raise RuntimeError(
            "No local TTS backend available (Phonon 31M, Kokoro-82M, Piper, or OS speech engine)."
        )

    async def generate_script(
        self,
        source_text: str,
        *,
        target_minutes: float = 2.0,
        model_id: str = "",
        use_cloud: bool = False,
    ) -> tuple[list[dict[str, str]], str]:
        """Generate a grounded two-host JSON script via llama-server with clean extractive fallback."""
        clamped_min = max(0.5, min(15.0, float(target_minutes or 2.0)))
        target_turns = max(4, min(28, int(round(clamped_min * 6))))
        trimmed_source = (source_text or "").strip()[:18000]

        sys_prompt = (
            "You are producing a grounded two-host audio overview podcast script between Host A and Host B. "
            "Every factual claim MUST come strictly from the provided numbered sources and include a matching "
            "\"citation\" tag like \"[1]\" or \"[1][2]\". Keep each turn conversational, concise (1-3 spoken sentences), "
            "and free of markdown formatting. "
            f"Target roughly {target_turns} alternating turns (~{clamped_min:.1f} minutes). "
            "Output ONLY a valid JSON array of objects with exact keys: "
            "[{\"speaker\": \"A\"|\"B\", \"text\": \"...\", \"citation\": \"[1]\"}]."
        )
        user_prompt = f"[Sources]\n{trimmed_source}\n\nGenerate the JSON script array now."

        default_model = model_id.strip() or "qwen4-35b-a3b"
        if self._llm_router is not None:
            llm_url, llm_headers, llm_model, is_cloud = self._llm_router(
                use_cloud=use_cloud,
                default_model=default_model,
            )
        else:
            llm_url = f"{self._llama_url}/v1/chat/completions"
            llm_headers = {}
            llm_model = default_model
            is_cloud = False

        payload: dict[str, Any] = {
            "model": llm_model,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.45,
            "max_tokens": min(2400, max(512, target_turns * 95)),
            "stream": False,
        }
        if not is_cloud:
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        gate_acquired = False
        try:
            async with AsyncExitStack() as stack:
                llm_slot_fn = getattr(self._model_lease, "llm_slot", None) if not is_cloud else None
                if callable(llm_slot_fn):
                    await stack.enter_async_context(llm_slot_fn())
                if self._throughput_gate is not None:
                    await self._throughput_gate.acquire(is_cloud=is_cloud, priority=20)
                    gate_acquired = True
                resp = await self._http.post(llm_url, headers=llm_headers, json=payload, timeout=120.0)
                resp.raise_for_status()
                data = resp.json()
            choices = data.get("choices") or []
            raw_content = str(choices[0].get("message", {}).get("content") or "") if choices else ""
            turns = clean_and_parse_script(raw_content)
            if turns:
                return turns, "llm"
        except Exception as exc:
            logger.debug("Audio overview LLM script generation falling back to extractive mode: %s", exc)
        finally:
            if gate_acquired and self._throughput_gate is not None:
                await self._throughput_gate.release(is_cloud=is_cloud)

        return _build_extractive_fallback_script(trimmed_source, target_minutes=clamped_min), "extractive_fallback"

    async def build(
        self,
        source_text: str,
        *,
        title: str = "Audio Overview",
        sources: list[dict[str, Any]] | None = None,
        host_a_voice: str = DEFAULT_HOST_A_VOICE,
        host_b_voice: str = DEFAULT_HOST_B_VOICE,
        target_minutes: float = 2.0,
        model_id: str = "",
        use_cloud: bool = False,
        overview_id: str | None = None,
    ) -> dict[str, Any]:
        """Generate script, synthesize turns with pause gaps, encode MP3/WAV, and write manifest.json."""
        clean_source = (source_text or "").strip()
        if not clean_source:
            raise ValueError("source_text must be non-empty")

        oid = overview_id or f"ov-{uuid.uuid4().hex[:10]}"
        overview_dir = self.out_dir / oid
        turns_dir = overview_dir / "_turns"
        overview_dir.mkdir(parents=True, exist_ok=True)
        turns_dir.mkdir(parents=True, exist_ok=True)

        script_turns, script_mode = await self.generate_script(
            clean_source,
            target_minutes=target_minutes,
            model_id=model_id,
            use_cloud=use_cloud,
        )
        if not script_turns:
            raise RuntimeError("Failed to generate any spoken turns for audio overview.")

        pcm_segments: list[np.ndarray] = []
        timeline: list[dict[str, Any]] = []
        target_rate: int | None = None
        cursor_frames = 0

        try:
            for idx, turn in enumerate(script_turns):
                speaker = turn["speaker"]
                voice = host_a_voice if speaker == "A" else host_b_voice
                turn_wav = turns_dir / f"turn_{idx:04d}.wav"
                await self._synthesize_turn(turn["text"], voice, turn_wav)
                samples, rate = _read_wav_mono_pcm16(turn_wav, target_rate=target_rate)
                if target_rate is None:
                    target_rate = rate

                start_sec = round(cursor_frames / float(target_rate), 3)
                cursor_frames += len(samples)
                end_sec = round(cursor_frames / float(target_rate), 3)
                pcm_segments.append(samples)

                timeline.append(
                    {
                        "index": idx,
                        "speaker": speaker,
                        "voice": voice,
                        "text": turn["text"],
                        "citation": turn.get("citation", ""),
                        "start_sec": start_sec,
                        "end_sec": end_sec,
                    }
                )

                if idx < len(script_turns) - 1:
                    next_speaker = script_turns[idx + 1]["speaker"]
                    pause_ms = 280 if next_speaker != speaker else 200
                    pause_ms = max(MIN_PAUSE_MS, min(MAX_PAUSE_MS, pause_ms))
                    pause_frames = int(round(target_rate * (pause_ms / 1000.0)))
                    if pause_frames > 0:
                        pcm_segments.append(np.zeros(pause_frames, dtype=np.int16))
                        cursor_frames += pause_frames
        finally:
            shutil.rmtree(turns_dir, ignore_errors=True)

        final_rate = target_rate or DEFAULT_SAMPLE_RATE
        combined = np.concatenate(pcm_segments) if pcm_segments else np.zeros(0, dtype=np.int16)
        wav_out = overview_dir / "overview.wav"
        _write_wav_mono_pcm16(wav_out, combined, final_rate)

        audio_file = "overview.wav"
        audio_format = "wav"
        ffmpeg_exe = resolve_ffmpeg_exe()
        ffmpeg_used = False
        if ffmpeg_exe is not None:
            mp3_out = overview_dir / "overview.mp3"
            proc = await asyncio.create_subprocess_exec(
                ffmpeg_exe,
                "-y",
                "-i",
                str(wav_out),
                "-codec:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(mp3_out),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await proc.communicate()
            if proc.returncode == 0 and mp3_out.is_file() and mp3_out.stat().st_size > 0:
                audio_file = "overview.mp3"
                audio_format = "mp3"
                ffmpeg_used = True
                try:
                    wav_out.unlink(missing_ok=True)
                except OSError:
                    pass
            else:
                logger.warning(
                    "ffmpeg MP3 conversion failed (code=%s), keeping WAV fallback: %s",
                    proc.returncode,
                    stderr.decode(errors="replace")[:240],
                )

        duration_sec = round(cursor_frames / float(final_rate), 3)
        manifest: dict[str, Any] = {
            "overview_id": oid,
            "title": title.strip() or "Audio Overview",
            "created_at": time.time(),
            "duration_sec": duration_sec,
            "sample_rate": final_rate,
            "audio_file": audio_file,
            "audio_format": audio_format,
            "audio_url": f"/api/v1/audio-overview/{oid}/audio",
            "ffmpeg_used": ffmpeg_used,
            "script_mode": script_mode,
            "host_a_voice": host_a_voice,
            "host_b_voice": host_b_voice,
            "sources": sources or [],
            "turns": timeline,
        }
        manifest_path = overview_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return manifest

    async def generate(self, source_text: str, **kwargs: Any) -> dict[str, Any]:
        """Alias for build()."""
        return await self.build(source_text, **kwargs)
