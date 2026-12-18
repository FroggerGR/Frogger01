"""Budget-aware internal debate & self-critique engine for Frogger 1 Think Hard mode.

Executes structured deliberation stages:
``Propose (Architect)`` -> ``Critique (Red-Team Critic)`` -> optional
``NPU Verifier Score`` -> ``Synthesize (Consensus Judge)``, enforcing explicit
round, token, wall-time, and SoC thermal budgets with graceful early synthesis.
"""

from __future__ import annotations

import inspect
import json
import logging
import re
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Awaitable, Callable

logger = logging.getLogger("frogger.debate_engine")

LlmCallFn = Callable[[str, str, int, bool], Awaitable[Any]]

_CONFIDENCE_RE = re.compile(
    r"(?:confidence|score)\s*[:=]\s*(0(?:\.\d+)?|1(?:\.0+)?|\d{1,3}%)",
    re.IGNORECASE,
)


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, len(text) // 4)


def _extract_llm_response(raw: Any) -> tuple[str, int]:
    """Normalize an injected LLM callback response into ``(text, tokens_used)``."""
    if isinstance(raw, str):
        return raw.strip(), _estimate_tokens(raw)
    if isinstance(raw, dict):
        text = str(raw.get("content") or raw.get("text") or raw.get("response") or "").strip()
        toks = raw.get("tokens_used")
        if isinstance(toks, (int, float)) and toks > 0:
            return text, int(toks)
        usage = raw.get("usage")
        if isinstance(usage, dict):
            total = usage.get("total_tokens") or usage.get("completion_tokens")
            if isinstance(total, (int, float)) and total > 0:
                return text, int(total)
        return text, _estimate_tokens(text)
    text = str(raw or "").strip()
    return text, _estimate_tokens(text)


def _parse_confidence_hint(text: str, default: float = 0.72) -> float:
    """Extract an optional numeric confidence marker from critic/judge prose."""
    match = _CONFIDENCE_RE.search(text or "")
    if not match:
        return default
    raw = match.group(1).strip()
    try:
        if raw.endswith("%"):
            val = float(raw[:-1]) / 100.0
        else:
            val = float(raw)
        return max(0.05, min(0.99, val))
    except Exception:
        return default


async def _maybe_await(val: Any) -> Any:
    if inspect.isawaitable(val):
        return await val
    return val


@dataclass
class DebateBudget:
    """Explicit compute, latency, and thermal bounds for Think Hard deliberation."""

    max_rounds: int = 2
    max_total_tokens: int = 2400
    max_wall_sec: float = 90.0
    thermal_ceiling_c: float = 84.0
    early_exit_confidence: float = 0.88

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_rounds": self.max_rounds,
            "max_total_tokens": self.max_total_tokens,
            "max_wall_sec": self.max_wall_sec,
            "thermal_ceiling_c": self.thermal_ceiling_c,
            "early_exit_confidence": self.early_exit_confidence,
        }


@dataclass
class DebateStageResult:
    stage: str
    role: str
    content: str
    tokens_used: int
    elapsed_sec: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "role": self.role,
            "content": self.content,
            "tokens_used": self.tokens_used,
            "elapsed_sec": round(self.elapsed_sec, 3),
        }


@dataclass
class DebateRound:
    round_index: int
    proposal: DebateStageResult
    critique: DebateStageResult | None = None
    verifier_score: dict[str, Any] | None = None
    confidence: float = 0.0
    tokens_used: int = 0
    elapsed_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "round_index": self.round_index,
            "proposal": self.proposal.to_dict(),
            "critique": self.critique.to_dict() if self.critique is not None else None,
            "verifier_score": dict(self.verifier_score) if isinstance(self.verifier_score, dict) else self.verifier_score,
            "confidence": round(self.confidence, 4),
            "tokens_used": self.tokens_used,
            "elapsed_sec": round(self.elapsed_sec, 3),
        }


@dataclass
class DebateReport:
    topic: str
    rounds: list[DebateRound] = field(default_factory=list)
    consensus: str = ""
    confidence: float = 0.0
    verifier_score: dict[str, Any] | None = None
    tokens_used: int = 0
    elapsed_sec: float = 0.0
    stopped_reason: str = "completed"

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "rounds": [r.to_dict() for r in self.rounds],
            "consensus": self.consensus,
            "confidence": round(self.confidence, 4),
            "verifier_score": dict(self.verifier_score) if isinstance(self.verifier_score, dict) else self.verifier_score,
            "tokens_used": self.tokens_used,
            "elapsed_sec": round(self.elapsed_sec, 3),
            "stopped_reason": self.stopped_reason,
        }


class ThinkHardDebateEngine:
    """Budget-aware Propose -> Critique -> Verify -> Synthesize debate engine."""

    _ARCHITECT_SYSTEM = (
        "You are the Architect in Frog's Think Hard deliberation engine. "
        "Propose a clear, grounded, step-by-step solution with concrete trade-offs and assumptions. "
        "Be direct and concise."
    )

    _CRITIC_SYSTEM = (
        "You are the Red-Team Critic in Frog's Think Hard deliberation engine. "
        "Stress-test the Architect's proposal for blind spots, edge cases, factual gaps, or failure modes. "
        "End your critique with a line 'Confidence: 0.XX' estimating how solid the proposal is after your review."
    )

    _JUDGE_SYSTEM = (
        "You are the Consensus Judge in Frog's Think Hard deliberation engine. "
        "Synthesize the Architect's proposals, the Red-Team critiques, and any verifier signals into one "
        "decisive, actionable final answer. Resolve every valid objection directly."
    )

    def __init__(
        self,
        llm_call_fn: LlmCallFn,
        *,
        npu_verifier: Any = None,
        thermal_temp_fn: Callable[[], float | None | Awaitable[float | None]] | None = None,
        default_budget: DebateBudget | None = None,
        event_cb: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.llm_call_fn = llm_call_fn
        self.npu_verifier = npu_verifier
        self.thermal_temp_fn = thermal_temp_fn
        self.default_budget = default_budget or DebateBudget()
        self.event_cb = event_cb

    async def _emit(self, payload: dict[str, Any]) -> None:
        if self.event_cb is not None:
            try:
                await self.event_cb(payload)
            except Exception:
                pass

    async def _check_thermal_exceeded(self, ceiling_c: float) -> tuple[bool, float | None]:
        if self.thermal_temp_fn is None:
            return False, None
        try:
            temp = await _maybe_await(self.thermal_temp_fn())
            if isinstance(temp, (int, float)) and temp >= ceiling_c:
                return True, float(temp)
            return False, float(temp) if isinstance(temp, (int, float)) else None
        except Exception as exc:
            logger.debug("thermal_temp_fn error: %s", exc)
            return False, None

    async def _score_with_verifier(
        self,
        topic: str,
        proposal_text: str,
        risk_tier: str,
    ) -> dict[str, Any] | None:
        if self.npu_verifier is None:
            return None
        try:
            if hasattr(self.npu_verifier, "score_agent_decision"):
                res = await self.npu_verifier.score_agent_decision(
                    objective=topic,
                    proposed_action=proposal_text[:1500],
                    tool_name="debate_proposal",
                    risk_tier=risk_tier,
                )
            elif callable(self.npu_verifier):
                res = await _maybe_await(self.npu_verifier(topic, proposal_text[:1500], "debate_proposal", risk_tier))
            else:
                return None

            if hasattr(res, "to_dict") and callable(res.to_dict):
                return res.to_dict()
            if isinstance(res, dict):
                return dict(res)
            return {"raw": str(res)}
        except Exception as exc:
            logger.debug("NPU verifier skipped during debate: %s", exc)
            return None

    async def _invoke_stage(
        self,
        stage: str,
        role: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        enable_thinking: bool,
    ) -> DebateStageResult:
        t0 = time.perf_counter()
        raw = await self.llm_call_fn(system_prompt, user_prompt, max(64, int(max_tokens)), enable_thinking)
        text, tokens = _extract_llm_response(raw)
        elapsed = time.perf_counter() - t0
        result = DebateStageResult(
            stage=stage,
            role=role,
            content=text,
            tokens_used=tokens,
            elapsed_sec=elapsed,
        )
        await self._emit({"type": "debate_stage", **result.to_dict()})
        return result

    async def run_debate(
        self,
        topic: str,
        context: str = "",
        budget: DebateBudget | None = None,
        enable_thinking: bool = True,
        risk_tier: str = "L1",
    ) -> DebateReport:
        """Execute a budgeted Think Hard debate and return a strongly typed ``DebateReport``."""
        active_budget = budget or self.default_budget
        max_rounds = max(1, int(active_budget.max_rounds))
        max_tokens = max(256, int(active_budget.max_total_tokens))
        max_wall = max(5.0, float(active_budget.max_wall_sec))
        synth_reserve = min(512, max(160, max_tokens // 4))

        t_start = time.perf_counter()
        tokens_used = 0
        rounds: list[DebateRound] = []
        latest_verifier: dict[str, Any] | None = None
        latest_confidence = 0.0
        stopped_reason = "completed"

        prior_critique = ""
        prior_proposal = ""

        for round_idx in range(1, max_rounds + 1):
            # Pre-round thermal & budget checks (always allow round 1 proposal if possible)
            hot, temp_c = await self._check_thermal_exceeded(active_budget.thermal_ceiling_c)
            if hot:
                stopped_reason = f"thermal_ceiling_reached ({temp_c:.1f}C)"
                break
            if round_idx > 1:
                if (time.perf_counter() - t_start) >= max_wall * 0.80:
                    stopped_reason = "wall_time_budget_exhausted"
                    break
                if (max_tokens - tokens_used) <= synth_reserve + 128:
                    stopped_reason = "token_budget_exhausted"
                    break

            r_start = time.perf_counter()
            remaining_for_round = max(128, max_tokens - tokens_used - synth_reserve)
            propose_cap = max(128, min(550, remaining_for_round // 2))

            # Stage 1: Propose (Architect)
            if round_idx == 1:
                prop_prompt = f"Topic:\n{topic}" + (f"\n\nContext:\n{context}" if context else "")
            else:
                prop_prompt = (
                    f"Topic:\n{topic}\n\n"
                    f"Your prior proposal:\n{prior_proposal}\n\n"
                    f"Red-Team critique to address:\n{prior_critique}\n\n"
                    "Revise and strengthen the proposal to resolve the valid objections."
                )

            proposal = await self._invoke_stage(
                stage="propose",
                role="Architect",
                system_prompt=self._ARCHITECT_SYSTEM,
                user_prompt=prop_prompt,
                max_tokens=propose_cap,
                enable_thinking=enable_thinking,
            )
            tokens_used += proposal.tokens_used
            prior_proposal = proposal.content

            # Check budget & thermal before Critique
            critique: DebateStageResult | None = None
            hot, temp_c = await self._check_thermal_exceeded(active_budget.thermal_ceiling_c)
            if hot:
                stopped_reason = f"thermal_ceiling_reached ({temp_c:.1f}C)"
            elif (time.perf_counter() - t_start) >= max_wall * 0.85:
                stopped_reason = "wall_time_budget_exhausted"
            elif (max_tokens - tokens_used) <= synth_reserve + 64:
                stopped_reason = "token_budget_exhausted"
            else:
                # Stage 2: Critique (Red-Team Critic)
                critique_cap = max(128, min(450, max_tokens - tokens_used - synth_reserve))
                crit_prompt = (
                    f"Topic:\n{topic}\n\n"
                    f"Architect Proposal (Round {round_idx}):\n{proposal.content}\n\n"
                    "Identify concrete weaknesses, missing constraints, or risks."
                )
                critique = await self._invoke_stage(
                    stage="critique",
                    role="Red-Team Critic",
                    system_prompt=self._CRITIC_SYSTEM,
                    user_prompt=crit_prompt,
                    max_tokens=critique_cap,
                    enable_thinking=enable_thinking,
                )
                tokens_used += critique.tokens_used
                prior_critique = critique.content

            # Stage 3: Optional NPU Verifier Score
            verifier = await self._score_with_verifier(topic, proposal.content, risk_tier=risk_tier)
            if verifier is not None:
                latest_verifier = verifier

            # Compute round confidence from critic hint + optional NPU verifier
            critic_conf = _parse_confidence_hint(critique.content, default=0.72) if critique else 0.68
            if isinstance(verifier, dict) and isinstance(verifier.get("confidence"), (int, float)):
                v_conf = float(verifier["confidence"])
                v_approved = bool(verifier.get("approved", True))
                round_conf = (0.65 * critic_conf + 0.35 * v_conf) if v_approved else min(critic_conf, 0.45)
            else:
                round_conf = critic_conf

            latest_confidence = round_conf
            round_tokens = proposal.tokens_used + (critique.tokens_used if critique else 0)
            round_obj = DebateRound(
                round_index=round_idx,
                proposal=proposal,
                critique=critique,
                verifier_score=verifier,
                confidence=round_conf,
                tokens_used=round_tokens,
                elapsed_sec=time.perf_counter() - r_start,
            )
            rounds.append(round_obj)

            if stopped_reason != "completed":
                break
            if round_conf >= active_budget.early_exit_confidence:
                stopped_reason = "early_exit_confidence"
                break

        # Stage 4: Synthesize (Consensus Judge)
        transcript_parts: list[str] = [f"Topic:\n{topic}"]
        if context:
            transcript_parts.append(f"Context:\n{context}")
        for r in rounds:
            transcript_parts.append(f"--- Round {r.round_index} Architect Proposal ---\n{r.proposal.content}")
            if r.critique is not None:
                transcript_parts.append(f"--- Round {r.round_index} Red-Team Critique ---\n{r.critique.content}")
            if r.verifier_score is not None:
                transcript_parts.append(f"--- Round {r.round_index} Verifier ---\n{r.verifier_score}")

        synth_cap = max(160, min(650, max(synth_reserve, max_tokens - tokens_used)))
        if rounds:
            synthesis = await self._invoke_stage(
                stage="synthesize",
                role="Consensus Judge",
                system_prompt=self._JUDGE_SYSTEM,
                user_prompt="\n\n".join(transcript_parts) + "\n\nProvide the final synthesized consensus.",
                max_tokens=synth_cap,
                enable_thinking=False,
            )
            tokens_used += synthesis.tokens_used
            consensus_text = synthesis.content
        else:
            # Immediate thermal abort before round 1: still produce a safe single-pass answer if feasible
            consensus_text = (
                f"Deliberation halted early ({stopped_reason}) before completing debate rounds for: {topic}"
            )

        elapsed_total = time.perf_counter() - t_start
        return DebateReport(
            topic=topic,
            rounds=rounds,
            consensus=consensus_text,
            confidence=latest_confidence,
            verifier_score=latest_verifier,
            tokens_used=tokens_used,
            elapsed_sec=elapsed_total,
            stopped_reason=stopped_reason,
        )


__all__ = [
    "DebateBudget",
    "DebateReport",
    "DebateRound",
    "DebateStageResult",
    "LlmCallFn",
    "ReasoningEffort",
    "ThinkHardDebateEngine",
    "resolve_effort_routing",
    "review_worktree_diff_with_confidence",
]


class ReasoningEffort(StrEnum):
    """User-facing reasoning effort dial controlling model routing and deliberation depth."""

    LOW = "low"
    BALANCED = "balanced"
    HIGH = "high"
    DEEP_THINK = "deep_think"

    @classmethod
    def from_str(
        cls,
        value: str | "ReasoningEffort" | None,
        default: "ReasoningEffort | None" = None,
    ) -> "ReasoningEffort":
        fallback = default if default is not None else cls.BALANCED
        if isinstance(value, cls):
            return value
        if not value or not isinstance(value, str):
            return fallback
        norm = value.strip().lower().replace("-", "_").replace(" ", "_")
        for member in cls:
            if member.value == norm:
                return member
        return fallback


def resolve_effort_routing(
    effort: str | ReasoningEffort | None,
    active_model: str,
    fast_model: str | None = None,
) -> dict[str, Any]:
    """Resolve model selection, thinking budget, and parallel debate branches from ReasoningEffort."""
    resolved = ReasoningEffort.from_str(effort, default=ReasoningEffort.BALANCED)
    fast = (fast_model or "").strip() or active_model

    if resolved == ReasoningEffort.LOW:
        return {
            "effort": resolved.value,
            "model": fast,
            "enable_thinking": False,
            "parallel_branches": 1,
            "max_think_tokens": 0,
            "debate_synthesize": False,
            "temperature": 0.2,
        }
    if resolved == ReasoningEffort.BALANCED:
        return {
            "effort": resolved.value,
            "model": active_model,
            "enable_thinking": True,
            "parallel_branches": 1,
            "max_think_tokens": 1024,
            "debate_synthesize": False,
            "temperature": 0.4,
        }
    if resolved == ReasoningEffort.HIGH:
        return {
            "effort": resolved.value,
            "model": active_model,
            "enable_thinking": True,
            "parallel_branches": 2,
            "max_think_tokens": 2048,
            "debate_synthesize": True,
            "temperature": 0.6,
        }
    return {
        "effort": resolved.value,
        "model": active_model,
        "enable_thinking": True,
        "parallel_branches": 3,
        "max_think_tokens": 4096,
        "debate_synthesize": True,
        "temperature": 0.7,
    }


_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)


def _parse_json_payload(raw: Any) -> tuple[Any, bool]:
    """Best-effort JSON extraction tolerating code fences and surrounding prose."""
    if isinstance(raw, (dict, list)):
        return raw, True
    text = str(raw or "").strip()
    if not text:
        return None, False

    candidates: list[str] = [text]
    for m in _FENCE_RE.finditer(text):
        inner = m.group(1).strip()
        if inner:
            candidates.append(inner)

    obj_start, obj_end = text.find("{"), text.rfind("}")
    arr_start, arr_end = text.find("["), text.rfind("]")
    spans: list[tuple[int, int]] = []
    if obj_start != -1 and obj_end > obj_start:
        spans.append((obj_start, obj_end + 1))
    if arr_start != -1 and arr_end > arr_start:
        spans.append((arr_start, arr_end + 1))
    spans.sort(key=lambda s: s[0])
    for s, e in spans:
        candidates.append(text[s:e])

    for cand in candidates:
        try:
            return json.loads(cand), True
        except Exception:
            continue
    return None, False


def _normalize_confidence(raw_val: Any, default: int = 50) -> int:
    if isinstance(raw_val, bool):
        return 100 if raw_val else 0
    if isinstance(raw_val, int):
        return max(0, min(100, raw_val))
    if isinstance(raw_val, float):
        if 0.0 < raw_val < 1.0:
            return max(0, min(100, round(raw_val * 100.0)))
        return max(0, min(100, round(raw_val)))
    if isinstance(raw_val, str):
        cleaned = raw_val.strip().rstrip("%").strip()
        try:
            num = float(cleaned)
            if 0.0 < num < 1.0 and "%" not in raw_val:
                return max(0, min(100, round(num * 100.0)))
            return max(0, min(100, round(num)))
        except ValueError:
            return default
    return default


async def _invoke_json_review_call(
    llm_json_call: Callable[..., Any],
    system_prompt: str,
    user_prompt: str,
) -> Any:
    try:
        sig = inspect.signature(llm_json_call)
        pos_params = [
            p
            for p in sig.parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
        if len(pos_params) == 1 and not has_var_pos:
            return await _maybe_await(llm_json_call(f"{system_prompt}\n\n{user_prompt}"))
    except (TypeError, ValueError):
        pass
    return await _maybe_await(llm_json_call(system_prompt, user_prompt))


_REVIEW_PASSES: tuple[tuple[str, str], ...] = (
    (
        "correctness",
        (
            "You are Pass 1 (Correctness Reviewer) inspecting a git diff. "
            "Identify real bugs, broken invariants, off-by-one errors, unhandled edge cases, or contract mismatches. "
            "Respond ONLY with JSON: {\"findings\": [{\"severity\": \"high|medium|low\", \"confidence\": 0-100, "
            "\"file\": \"...\", \"line\": \"...\", \"title\": \"...\", \"description\": \"...\", \"suggestion\": \"...\"}]}."
        ),
    ),
    (
        "security_performance",
        (
            "You are Pass 2 (Security & Performance Reviewer) inspecting a git diff. "
            "Identify injection flaws, path traversal, auth bypass, leaked secrets, blocking I/O on async paths, or resource leaks. "
            "Respond ONLY with JSON: {\"findings\": [{\"severity\": \"critical|high|medium|low\", \"confidence\": 0-100, "
            "\"file\": \"...\", \"line\": \"...\", \"title\": \"...\", \"description\": \"...\", \"suggestion\": \"...\"}]}."
        ),
    ),
)


async def review_worktree_diff_with_confidence(
    diff_text: str,
    llm_json_call: Callable[..., Any],
    min_confidence: int = 65,
) -> dict[str, Any]:
    """Run a 2-pass diff review (Correctness + Security/Performance) and filter findings below ``min_confidence``."""
    threshold = max(0, min(100, int(min_confidence)))
    cleaned_diff = (diff_text or "").strip()
    if not cleaned_diff:
        return {
            "findings": [],
            "total_raw_findings": 0,
            "filtered_out": 0,
            "min_confidence": threshold,
            "passes": [],
            "summary": "Empty diff; no issues found.",
        }

    kept_findings: list[dict[str, Any]] = []
    pass_summaries: list[dict[str, Any]] = []
    total_raw = 0
    filtered_out = 0

    user_prompt = f"Review the following unified git diff:\n\n```diff\n{cleaned_diff[:24000]}\n```"

    for pass_name, sys_prompt in _REVIEW_PASSES:
        raw_resp = await _invoke_json_review_call(llm_json_call, sys_prompt, user_prompt)
        parsed, parse_ok = _parse_json_payload(raw_resp)

        raw_items: list[Any] = []
        if isinstance(parsed, list):
            raw_items = parsed
        elif isinstance(parsed, dict):
            for key in ("findings", "issues", "results"):
                val = parsed.get(key)
                if isinstance(val, list):
                    raw_items = val
                    break
            else:
                if "title" in parsed or "description" in parsed:
                    raw_items = [parsed]

        pass_raw = 0
        pass_kept = 0
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            pass_raw += 1
            total_raw += 1
            conf = _normalize_confidence(item.get("confidence"), default=50)
            if conf < threshold:
                filtered_out += 1
                continue
            pass_kept += 1
            kept_findings.append(
                {
                    "pass": pass_name,
                    "severity": str(item.get("severity") or "medium").strip().lower(),
                    "confidence": conf,
                    "file": str(item.get("file") or ""),
                    "line": item.get("line"),
                    "title": str(
                        item.get("title") or item.get("summary") or item.get("issue") or "Finding"
                    ).strip(),
                    "description": str(item.get("description") or item.get("detail") or "").strip(),
                    "suggestion": str(item.get("suggestion") or item.get("fix") or "").strip(),
                }
            )

        pass_summaries.append(
            {
                "name": pass_name,
                "raw_count": pass_raw,
                "kept_count": pass_kept,
                "parse_ok": parse_ok,
            }
        )

    kept_findings.sort(key=lambda f: int(f.get("confidence", 0)), reverse=True)
    return {
        "findings": kept_findings,
        "total_raw_findings": total_raw,
        "filtered_out": filtered_out,
        "min_confidence": threshold,
        "passes": pass_summaries,
    }
