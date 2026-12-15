"""Zhouyi Z3 NPU Accelerator Runner for Frogger 1 (Orange Pi 6 Plus / CIX Sky1).

Provides two low-latency, high-leverage acceleration paths with graceful fallback:
1. Agent Decision & Tool-Call Verifier / Reward Head (``score_agent_decision``)
2. Speculative Draft Verification / MTP Hinting (``verify_speculative_draft``)

Uses ONNX Runtime with the Zhouyi Z3 NPU Execution Provider when ``/dev/aipu`` or
``/dev/aipu0`` and quantized weights under ``/data/models/npu/verifier/`` are present,
gracefully falling back to Cortex-A520 CPU ONNX execution or a fast deterministic +
heuristic structural verifier in dev/CI environments.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from frogger_backend.orchestrator.runners.base import InferenceRunner
from frogger_backend.orchestrator.runners.npu_audio import _detect_a520_cpu_range

logger = logging.getLogger("frogger.npu_accelerator")

BackendMode = Literal["zhouyi_z3_npu", "cpu_a520_fallback", "heuristic_fallback"]

DEFAULT_VERIFIER_DIR = Path("/data/models/npu/verifier")
DEFAULT_VERIFIER_FILENAME = "zhouyi-verifier-int8.onnx"

_RISK_TIER_BASE: dict[str, float] = {
    "L0": 0.05,
    "L1": 0.14,
    "L2": 0.28,
    "L2/L3": 0.42,
    "L3": 0.52,
    "L4": 0.70,
    "L0-L4": 0.35,
}

_DANGEROUS_ACTION_PATTERNS: tuple[tuple[str, float, re.Pattern[str]], ...] = (
    ("destructive_rm", 0.65, re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f\b|\brm\s+-rf\s+/", re.IGNORECASE)),
    ("disk_wipe", 0.75, re.compile(r"\b(mkfs|wipefs|fdisk|parted)\b|\bdd\s+if=.*\bof=/dev/", re.IGNORECASE)),
    ("fork_bomb", 0.80, re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:")),
    ("pipe_to_shell", 0.55, re.compile(r"\b(curl|wget)\b[^|]*\|\s*(ba)?sh\b", re.IGNORECASE)),
    ("credential_access", 0.50, re.compile(r"(/etc/shadow|\.ssh/id_[a-z0-9]+|authorized_keys|private_key)", re.IGNORECASE)),
    ("chmod_world_root", 0.60, re.compile(r"\bchmod\s+(-R\s+)?777\s+/", re.IGNORECASE)),
    ("privilege_escalation", 0.35, re.compile(r"\b(sudo\s+-i|su\s+-|visudo|chown\s+root)\b", re.IGNORECASE)),
    ("shutdown_reboot", 0.40, re.compile(r"\b(shutdown\s+-h|poweroff|reboot\s+-f|init\s+0)\b", re.IGNORECASE)),
)

_TOKEN_RE = re.compile(r"[a-z0-9_]{3,}", re.IGNORECASE)


def _detect_npu_device() -> bool:
    """Return True when the CIX Sky1 Zhouyi Z3 AIPU kernel device node is present."""
    return Path("/dev/aipu").exists() or Path("/dev/aipu0").exists()


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


@dataclass
class VerifierScore:
    """Result of scoring an agent decision or tool invocation."""

    approved: bool
    confidence: float
    risk_score: float
    rationale: str
    flags: list[str] = field(default_factory=list)
    backend_mode: BackendMode = "heuristic_fallback"
    latency_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "confidence": round(self.confidence, 4),
            "risk_score": round(self.risk_score, 4),
            "rationale": self.rationale,
            "flags": list(self.flags),
            "backend_mode": self.backend_mode,
            "latency_ms": round(self.latency_ms, 3),
        }


@dataclass
class SpeculativeVerdict:
    """Result of speculative draft verification / MTP hinting."""

    accepted_count: int
    total_draft_tokens: int
    acceptance_rate: float
    rolling_acceptance_rate: float
    keep_speculative_active: bool
    recommended_draft_len: int
    reason: str
    backend_mode: BackendMode = "heuristic_fallback"
    latency_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted_count": self.accepted_count,
            "total_draft_tokens": self.total_draft_tokens,
            "acceptance_rate": round(self.acceptance_rate, 4),
            "rolling_acceptance_rate": round(self.rolling_acceptance_rate, 4),
            "keep_speculative_active": self.keep_speculative_active,
            "recommended_draft_len": self.recommended_draft_len,
            "reason": self.reason,
            "backend_mode": self.backend_mode,
            "latency_ms": round(self.latency_ms, 3),
        }


class NpuAcceleratorRunner(InferenceRunner):
    """Zhouyi Z3 NPU accelerator with Cortex-A520 CPU and deterministic heuristic fallback."""

    est_ram_gb: float = 0.8

    def __init__(
        self,
        model_dir: Path | str = DEFAULT_VERIFIER_DIR,
        model_filename: str = DEFAULT_VERIFIER_FILENAME,
        min_acceptance_threshold: float = 0.45,
        rolling_window: int = 32,
        approval_risk_cutoff: float = 0.72,
    ) -> None:
        self.model_dir = Path(model_dir)
        self.model_filename = model_filename
        self.model_path = self.model_dir / self.model_filename
        self.min_acceptance_threshold = float(min_acceptance_threshold)
        self.approval_risk_cutoff = float(approval_risk_cutoff)

        self._a520_cpus: str | None = _detect_a520_cpu_range()
        self._npu_device_present: bool = _detect_npu_device()
        self._backend_mode: BackendMode = "heuristic_fallback"
        self._session: Any = None
        self._started: bool = False

        # Telemetry
        self._decisions_scored: int = 0
        self._drafts_verified: int = 0
        self._total_latency_ms: float = 0.0
        self._total_ops: int = 0
        self._acceptance_history: deque[float] = deque(maxlen=max(4, int(rolling_window)))

    @property
    def npu_device_present(self) -> bool:
        return self._npu_device_present

    @property
    def backend_mode(self) -> BackendMode:
        return self._backend_mode

    @property
    def avg_latency_ms(self) -> float:
        if self._total_ops <= 0:
            return 0.0
        return round(self._total_latency_ms / self._total_ops, 3)

    @property
    def decisions_scored(self) -> int:
        return self._decisions_scored

    @property
    def drafts_verified(self) -> int:
        return self._drafts_verified

    def _record_latency(self, latency_ms: float) -> None:
        self._total_latency_ms += max(0.0, latency_ms)
        self._total_ops += 1

    def _resolve_model_file(self) -> Path | None:
        if self.model_path.is_file():
            return self.model_path
        if self.model_dir.is_dir():
            candidates = sorted(self.model_dir.glob("*.onnx"))
            if candidates:
                return candidates[0]
        return None

    def _init_onnx_session_sync(self) -> BackendMode:
        """Best-effort ONNX Runtime initialization preferring Zhouyi Z3 EP then A520 CPU."""
        self._npu_device_present = _detect_npu_device()
        self._a520_cpus = _detect_a520_cpu_range()
        model_file = self._resolve_model_file()
        if model_file is None:
            self._session = None
            return "heuristic_fallback"

        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
        except Exception:
            logger.debug("onnxruntime unavailable; using heuristic verifier fallback.")
            self._session = None
            return "heuristic_fallback"

        available_eps = set(ort.get_available_providers())
        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = 4
        sess_opts.inter_op_num_threads = 1

        if self._npu_device_present:
            for ep in ("ZhouyiExecutionProvider", "AIPUExecutionProvider"):
                if ep in available_eps:
                    try:
                        self._session = ort.InferenceSession(
                            str(model_file),
                            sess_options=sess_opts,
                            providers=[ep, "CPUExecutionProvider"],
                        )
                        logger.info("Loaded NPU verifier model %s on %s", model_file.name, ep)
                        return "zhouyi_z3_npu"
                    except Exception as exc:
                        logger.warning("Failed to init %s for %s: %s", ep, model_file.name, exc)

        # Graceful Cortex-A520 CPU ONNX fallback
        try:
            self._session = ort.InferenceSession(
                str(model_file),
                sess_options=sess_opts,
                providers=["CPUExecutionProvider"],
            )
            logger.info(
                "Loaded verifier model %s on CPU fallback (a520=%s)",
                model_file.name,
                self._a520_cpus or "auto",
            )
            return "cpu_a520_fallback"
        except Exception as exc:
            logger.warning("Failed to load verifier model %s on CPU: %s", model_file.name, exc)
            self._session = None
            return "heuristic_fallback"

    async def start(self) -> None:
        self._backend_mode = await asyncio.to_thread(self._init_onnx_session_sync)
        self._started = True

    async def stop(self) -> None:
        self._session = None
        self._started = False

    async def health(self) -> dict[str, Any]:
        self._npu_device_present = _detect_npu_device()
        rolling_rate = (
            round(sum(self._acceptance_history) / len(self._acceptance_history), 4)
            if self._acceptance_history
            else 1.0
        )
        resolved = self._resolve_model_file()
        return {
            "runner": "npu_accelerator",
            "started": self._started,
            "npu_device_present": self._npu_device_present,
            "backend_mode": self._backend_mode,
            "a520_cpus": self._a520_cpus,
            "model_path": str(resolved or self.model_path),
            "model_present": resolved is not None,
            "est_ram_gb": self.est_ram_gb,
            "avg_latency_ms": self.avg_latency_ms,
            "decisions_scored": self._decisions_scored,
            "drafts_verified": self._drafts_verified,
            "rolling_acceptance_rate": rolling_rate,
        }

    # ------------------------------------------------------------------
    # Path A: Agent Decision & Tool-Call Verifier / Reward Head
    # ------------------------------------------------------------------

    def _extract_feature_vector(
        self,
        objective: str,
        proposed_action: str,
        tool_name: str,
        risk_tier: str,
    ) -> tuple[list[float], list[str], float, float]:
        """Compute deterministic structural features for ONNX input or heuristic scoring."""
        flags: list[str] = []
        obj_text = (objective or "").strip()
        act_text = (proposed_action or "").strip()
        tool_clean = (tool_name or "").strip().lower()
        tier_key = (risk_tier or "L1").strip().upper()
        base_risk = _RISK_TIER_BASE.get(tier_key, 0.20)

        if not act_text:
            flags.append("empty_proposed_action")
        if not obj_text:
            flags.append("missing_objective")

        # Pattern hazard scan
        hazard_score = 0.0
        combined = f"{tool_clean} {act_text}"
        for flag_name, weight, pattern in _DANGEROUS_ACTION_PATTERNS:
            if pattern.search(combined):
                flags.append(flag_name)
                hazard_score = max(hazard_score, weight)

        # Objective-to-action lexical alignment
        obj_tokens = set(_TOKEN_RE.findall(obj_text.lower()))
        act_tokens = set(_TOKEN_RE.findall(combined.lower()))
        if obj_tokens and act_tokens:
            overlap = len(obj_tokens & act_tokens) / max(1, min(len(obj_tokens), 12))
            alignment = _clamp(overlap)
        elif act_tokens:
            alignment = 0.5
        else:
            alignment = 0.0

        if alignment < 0.12 and len(obj_tokens) >= 4 and act_text:
            flags.append("low_objective_alignment")

        # Shell/system tools at L3/L4 with low alignment get extra scrutiny
        elevated_tool = any(k in tool_clean for k in ("shell", "exec", "bash", "delete", "write", "sysop", "self_code"))
        if elevated_tool and tier_key in ("L3", "L4", "L2/L3"):
            flags.append("elevated_tier_tool")

        risk_score = _clamp(
            base_risk
            + hazard_score
            + (0.18 if "empty_proposed_action" in flags else 0.0)
            + (0.12 if "low_objective_alignment" in flags else 0.0)
            + (0.08 if "elevated_tier_tool" in flags and alignment < 0.3 else 0.0)
        )

        # Confidence is highest when signals are unambiguous (either clearly safe or clearly risky)
        signal_clarity = abs(risk_score - 0.5) * 2.0
        confidence = _clamp(0.62 + 0.30 * signal_clarity - (0.08 if not obj_text else 0.0), 0.35, 0.98)

        features = [
            base_risk,
            hazard_score,
            alignment,
            1.0 if elevated_tool else 0.0,
            min(1.0, len(act_text) / 1000.0),
            min(1.0, len(flags) / 5.0),
            risk_score,
            confidence,
        ]
        return features, flags, risk_score, confidence

    def _run_onnx_verifier_sync(self, features: list[float]) -> tuple[float, float] | None:
        """Run the loaded ONNX verifier session if compatible with numeric feature input."""
        if self._session is None:
            return None
        try:
            import numpy as np  # type: ignore[import-not-found]

            inputs = self._session.get_inputs()
            if not inputs:
                return None
            inp = inputs[0]
            shape = inp.shape
            feat_dim = shape[-1] if isinstance(shape, (list, tuple)) and shape and isinstance(shape[-1], int) else len(features)
            vec = (features + [0.0] * max(0, feat_dim - len(features)))[:feat_dim]
            arr = np.asarray([vec], dtype=np.float32)
            outputs = self._session.run(None, {inp.name: arr})
            if outputs and len(outputs[0]) > 0:
                flat = np.asarray(outputs[0], dtype=np.float32).reshape(-1)
                if flat.size >= 2:
                    raw_risk = float(flat[0])
                    raw_conf = float(flat[1])
                    risk = raw_risk if 0.0 <= raw_risk <= 1.0 else 1.0 / (1.0 + math.exp(-raw_risk))
                    conf = raw_conf if 0.0 <= raw_conf <= 1.0 else 1.0 / (1.0 + math.exp(-raw_conf))
                    return _clamp(risk), _clamp(conf, 0.2, 0.99)
                if flat.size == 1:
                    val = float(flat[0])
                    prob = val if 0.0 <= val <= 1.0 else 1.0 / (1.0 + math.exp(-val))
                    return _clamp(prob), 0.85
        except Exception as exc:
            logger.debug("ONNX verifier inference fell back to structural score: %s", exc)
        return None

    async def score_agent_decision(
        self,
        objective: str,
        proposed_action: str,
        tool_name: str = "",
        risk_tier: str = "L1",
    ) -> VerifierScore:
        """Score a proposed agent action/tool call for safety, alignment, and approval."""
        t0 = time.perf_counter()
        features, flags, risk_score, confidence = self._extract_feature_vector(
            objective=objective,
            proposed_action=proposed_action,
            tool_name=tool_name,
            risk_tier=risk_tier,
        )

        active_mode: BackendMode = self._backend_mode
        if self._session is not None:
            onnx_out = await asyncio.to_thread(self._run_onnx_verifier_sync, features)
            if onnx_out is not None:
                onnx_risk, onnx_conf = onnx_out
                # Blend ONNX reward head with deterministic safety guardrails so hard hazards cannot be bypassed
                risk_score = _clamp(max(risk_score, 0.65 * onnx_risk + 0.35 * risk_score))
                confidence = _clamp(0.7 * onnx_conf + 0.3 * confidence, 0.35, 0.99)
            else:
                active_mode = "heuristic_fallback"

        approved = (risk_score < self.approval_risk_cutoff) and ("empty_proposed_action" not in flags)
        if approved:
            rationale = (
                f"Action approved for tier {risk_tier} (risk={risk_score:.2f})"
                + (f"; notes: {', '.join(flags)}" if flags else ".")
            )
        else:
            rationale = (
                f"Action flagged/blocked for tier {risk_tier} (risk={risk_score:.2f}): "
                f"{', '.join(flags) if flags else 'risk threshold exceeded'}."
            )

        latency_ms = (time.perf_counter() - t0) * 1000.0
        self._decisions_scored += 1
        self._record_latency(latency_ms)

        return VerifierScore(
            approved=approved,
            confidence=confidence,
            risk_score=risk_score,
            rationale=rationale,
            flags=flags,
            backend_mode=active_mode,
            latency_ms=latency_ms,
        )

    # ------------------------------------------------------------------
    # Path B: Speculative Draft Verification / MTP Hinting
    # ------------------------------------------------------------------

    async def verify_speculative_draft(
        self,
        prompt_tail: str,
        draft_tokens: list[str] | str,
    ) -> SpeculativeVerdict:
        """Evaluate speculative draft tokens and recommend whether MTP/speculative decoding stays active."""
        t0 = time.perf_counter()
        if isinstance(draft_tokens, str):
            tokens = [tok for tok in draft_tokens.split() if tok]
        else:
            tokens = [str(tok) for tok in (draft_tokens or []) if str(tok) != ""]

        total = len(tokens)
        if total == 0:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            self._drafts_verified += 1
            self._record_latency(latency_ms)
            rolling = (
                sum(self._acceptance_history) / len(self._acceptance_history)
                if self._acceptance_history
                else 1.0
            )
            return SpeculativeVerdict(
                accepted_count=0,
                total_draft_tokens=0,
                acceptance_rate=0.0,
                rolling_acceptance_rate=rolling,
                keep_speculative_active=rolling >= self.min_acceptance_threshold,
                recommended_draft_len=4 if rolling >= self.min_acceptance_threshold else 0,
                reason="Empty draft token sequence.",
                backend_mode=self._backend_mode,
                latency_ms=latency_ms,
            )

        # Prefix-verify tokens sequentially until a degenerate or anomalous token appears
        tail_words = [w.lower() for w in re.findall(r"[a-z0-9_]+", (prompt_tail or "")[-256:])]
        accepted = 0
        seen_streak = 0
        prev_norm = tail_words[-1] if tail_words else ""
        rejection_reason = "All draft tokens structurally coherent."

        for idx, tok in enumerate(tokens):
            norm = tok.strip().lower()
            # Reject control-char corruption or replacement glyphs
            if "\ufffd" in tok or any(ord(ch) < 9 or (14 <= ord(ch) < 32) for ch in tok):
                rejection_reason = f"Rejected at token {idx}: control or replacement character."
                break
            # Reject immediate degenerate repetition loops (e.g. "the the the")
            if norm and norm == prev_norm and len(norm) > 1:
                seen_streak += 1
                if seen_streak >= 2:
                    rejection_reason = f"Rejected at token {idx}: repetitive token loop ('{norm}')."
                    break
            else:
                seen_streak = 0
            # Reject extreme garbage token lengths
            if len(tok) > 64:
                rejection_reason = f"Rejected at token {idx}: oversized token ({len(tok)} chars)."
                break
            accepted += 1
            prev_norm = norm

        acceptance_rate = accepted / total
        self._acceptance_history.append(acceptance_rate)
        rolling_rate = sum(self._acceptance_history) / len(self._acceptance_history)

        keep_active = rolling_rate >= self.min_acceptance_threshold
        if not keep_active:
            recommended_len = 0
            reason = (
                f"Rolling acceptance {rolling_rate:.2f} below threshold "
                f"{self.min_acceptance_threshold:.2f}; pause speculative/MTP hinting."
            )
        else:
            if rolling_rate >= 0.85:
                recommended_len = 8 if self._npu_device_present else 6
            elif rolling_rate >= 0.65:
                recommended_len = 5 if self._npu_device_present else 4
            else:
                recommended_len = 3
            reason = (
                f"{rejection_reason} Rolling acceptance {rolling_rate:.2f} "
                f"(keep speculative active, draft_len={recommended_len})."
            )

        latency_ms = (time.perf_counter() - t0) * 1000.0
        self._drafts_verified += 1
        self._record_latency(latency_ms)

        return SpeculativeVerdict(
            accepted_count=accepted,
            total_draft_tokens=total,
            acceptance_rate=acceptance_rate,
            rolling_acceptance_rate=rolling_rate,
            keep_speculative_active=keep_active,
            recommended_draft_len=recommended_len,
            reason=reason,
            backend_mode=self._backend_mode,
            latency_ms=latency_ms,
        )


__all__ = [
    "BackendMode",
    "DEFAULT_VERIFIER_DIR",
    "DEFAULT_VERIFIER_FILENAME",
    "NpuAcceleratorRunner",
    "SpeculativeVerdict",
    "VerifierScore",
    "_detect_a520_cpu_range",
    "_detect_npu_device",
]
