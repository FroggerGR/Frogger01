"""Canonical tool types, capability tiers, and parsing helpers for Frogger 1.

Shared across ``app.py``, ``swarm.py``, ``tool_registry.py``, and ``call_session.py``
to keep tool execution metadata, risk tiers, argument parsing, fallback tool-call
extraction, and LLM result serialization consistent across every caller surface.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Literal


class ExecutionMode(str, Enum):
    INLINE_AUTO = "inline_auto"
    BACKGROUND_OR_HANDOFF = "background_or_handoff"
    APPROVAL_GATED = "approval_gated"


class CapabilityTier(str, Enum):
    """Unified capability and risk tiers across Frogger tools and agents."""

    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L2_L3 = "L2/L3"
    L3 = "L3"
    L4 = "L4"
    L0_L4 = "L0-L4"

    @classmethod
    def from_str(cls, value: str | "CapabilityTier" | None, default: "CapabilityTier | None" = None) -> "CapabilityTier":
        """Parse a tier string (case-insensitive, tolerant of underscore/slash variants)."""
        fallback = default if default is not None else cls.L1
        if isinstance(value, cls):
            return value
        if not value or not isinstance(value, str):
            return fallback
        cleaned = value.strip().upper().replace(" ", "")
        mapping: dict[str, CapabilityTier] = {
            "L0": cls.L0,
            "L1": cls.L1,
            "L2": cls.L2,
            "L2/L3": cls.L2_L3,
            "L2_L3": cls.L2_L3,
            "L3": cls.L3,
            "L4": cls.L4,
            "L0-L4": cls.L0_L4,
            "L0_L4": cls.L0_L4,
        }
        return mapping.get(cleaned, fallback)


CallerSurface = Literal["chat", "voice", "swarm", "workflow"]


TIER_TIMEOUTS: dict[str, float] = {
    CapabilityTier.L0.value: 30.0,
    CapabilityTier.L1.value: 180.0,
    CapabilityTier.L2.value: 240.0,
    CapabilityTier.L2_L3.value: 360.0,
    CapabilityTier.L3.value: 360.0,
    CapabilityTier.L0_L4.value: 360.0,
    CapabilityTier.L4.value: 360.0,
}

# Backwards-compatible alias for tool_registry.py internals
_TIER_TIMEOUTS: dict[str, float] = TIER_TIMEOUTS


def timeout_for_tier(tier: CapabilityTier | str | None, default: float = 180.0) -> float:
    """Return the default execution timeout (in seconds) for a capability tier."""
    if tier is None:
        return default
    key = tier.value if isinstance(tier, CapabilityTier) else str(tier).strip()
    if key in TIER_TIMEOUTS:
        return TIER_TIMEOUTS[key]
    parsed = CapabilityTier.from_str(key, default=CapabilityTier.L1)
    return TIER_TIMEOUTS.get(parsed.value, default)


@dataclass
class ParsedToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str = ""
    source: str = "openai_native"
    parse_error: str | None = None


@dataclass
class ToolContext:
    surface: CallerSurface
    conv_id: str = ""
    project_id: str = ""
    agent_id: str = ""
    parent_id: str = ""
    depth: int = 0
    use_cloud: bool = False
    emit: Callable[[dict[str, Any]], Awaitable[None]] | None = None


@dataclass
class FeatureHandoff:
    tab: str
    subtab: str | None = None
    label: str = ""
    auto_switch: bool = False
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tab": self.tab,
            "subtab": self.subtab,
            "label": self.label,
            "auto_switch": self.auto_switch,
            "params": dict(self.params),
        }


@dataclass
class ToolResult:
    call_id: str
    tool: str
    status: str  # "completed" | "started" | "awaiting_approval" | "rejected" | "gated" | "error"
    summary: str
    llm_content: str
    data: dict[str, Any] = field(default_factory=dict)
    card_type: str = "generic"
    handoff: FeatureHandoff | None = None
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    duration_ms: int = 0

    def to_event_dict(self) -> dict[str, Any]:
        return {
            "type": "tool_result",
            "call_id": self.call_id,
            "tool": self.tool,
            "card_type": self.card_type,
            "status": self.status,
            "summary": self.summary,
            "duration_ms": self.duration_ms,
            "data": self.data,
            "handoff": self.handoff.to_dict() if self.handoff is not None else None,
        }


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters_schema: dict[str, Any] | Callable[[], dict[str, Any]]
    execution_mode: ExecutionMode
    risk_tier: CapabilityTier | str
    handler: Callable[[dict[str, Any], ToolContext], Awaitable[ToolResult]]
    allowed_surfaces: tuple[str, ...] = ("chat", "voice", "swarm", "workflow")
    core: bool = False
    core_surfaces: tuple[str, ...] | None = None
    voice_non_blocking: bool = False
    tags: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Parsing, Fallback Tool-Call Extraction & Result Serialization Helpers
# ---------------------------------------------------------------------------

_LEADING_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n?", re.DOTALL)
_TRAILING_FENCE_RE = re.compile(r"\n?\s*```\s*$", re.DOTALL)

_FALLBACK_TOOL_RE = re.compile(
    r"(?:<frogger_tool>(?P<xml_body>.*?)</frogger_tool>)"
    r"|(?:```frogger_tool\s*\n?(?P<fence_body>.*?)```)",
    re.IGNORECASE | re.DOTALL,
)


def safe_parse_tool_args(raw: Any) -> tuple[dict[str, Any], str | None]:
    """Safely parse tool arguments from dict or JSON string (stripping markdown fences).

    Never raises an exception; returns ``(parsed_dict, None)`` on success or
    ``({}, error_message)`` on failure.
    """
    if raw is None:
        return {}, None
    if isinstance(raw, dict):
        return dict(raw), None
    if not isinstance(raw, str):
        return {}, f"Unsupported tool arguments type: {type(raw).__name__}"

    cleaned = raw.strip()
    if not cleaned:
        return {}, None

    # Strip surrounding or trailing markdown fences
    if cleaned.startswith("```"):
        cleaned = _LEADING_FENCE_RE.sub("", cleaned, count=1).strip()
    if cleaned.endswith("```"):
        cleaned = _TRAILING_FENCE_RE.sub("", cleaned, count=1).strip()

    if not cleaned:
        return {}, None

    try:
        parsed = json.loads(cleaned)
    except Exception as exc:
        # Attempt recovery by slicing outermost JSON object if trailing text exists
        first_brace = cleaned.find("{")
        last_brace = cleaned.rfind("}")
        if first_brace != -1 and last_brace > first_brace:
            candidate = cleaned[first_brace : last_brace + 1]
            try:
                recovered = json.loads(candidate)
                if isinstance(recovered, dict):
                    return recovered, None
            except Exception:
                pass
        return {}, f"Invalid JSON arguments: {exc}"

    if isinstance(parsed, dict):
        return parsed, None
    # Handle double-encoded JSON string
    if isinstance(parsed, str):
        try:
            inner = json.loads(parsed)
            if isinstance(inner, dict):
                return inner, None
        except Exception:
            pass
    return {}, f"Expected JSON object for tool arguments, got {type(parsed).__name__}"


def extract_fallback_tool_calls(text: str) -> tuple[str, list[ParsedToolCall]]:
    """Extract ``<frogger_tool>{...}</frogger_tool>`` and fenced ```` ```frogger_tool ````
    blocks from model output, returning ``(cleaned_text, parsed_calls)``.
    """
    if not text:
        return "", []

    calls: list[ParsedToolCall] = []

    def _collect(match: re.Match[str]) -> str:
        xml_body = match.group("xml_body")
        fence_body = match.group("fence_body")
        if xml_body is not None:
            raw_body = xml_body.strip()
            source = "fallback_xml"
        else:
            raw_body = (fence_body or "").strip()
            source = "fallback_fence"

        payload, err = safe_parse_tool_args(raw_body)
        call_id = str(payload.get("call_id") or f"call-{uuid.uuid4().hex[:8]}")

        if err:
            calls.append(
                ParsedToolCall(
                    call_id=call_id,
                    name="",
                    arguments={},
                    raw_arguments=raw_body,
                    source=source,
                    parse_error=err,
                )
            )
            return ""

        name = str(payload.get("name") or payload.get("tool") or "").strip()
        raw_args = payload.get("arguments")
        if raw_args is None:
            raw_args = payload.get("args", payload.get("params", {}))

        if isinstance(raw_args, dict):
            args_dict, arg_err = dict(raw_args), None
        else:
            args_dict, arg_err = safe_parse_tool_args(raw_args)

        parse_error = arg_err
        if not name and not parse_error:
            parse_error = "Missing 'name' in fallback tool call payload."

        calls.append(
            ParsedToolCall(
                call_id=call_id,
                name=name,
                arguments=args_dict,
                raw_arguments=raw_body,
                source=source,
                parse_error=parse_error,
            )
        )
        return ""

    cleaned = _FALLBACK_TOOL_RE.sub(_collect, text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, calls


def tool_result_to_text(res: Any) -> str:
    """Canonical serializer converting a ``ToolResult`` (or arbitrary value) into LLM text."""
    if res is None:
        return ""
    llm_c = getattr(res, "llm_content", None)
    if isinstance(llm_c, str) and llm_c:
        return llm_c
    if hasattr(res, "to_event_dict") and callable(res.to_event_dict):
        return json.dumps(res.to_event_dict(), default=str)
    if isinstance(res, (dict, list)):
        return json.dumps(res, default=str)
    return str(res)


__all__ = [
    "CallerSurface",
    "CapabilityTier",
    "ExecutionMode",
    "FeatureHandoff",
    "ParsedToolCall",
    "TIER_TIMEOUTS",
    "ToolContext",
    "ToolResult",
    "ToolSpec",
    "_TIER_TIMEOUTS",
    "extract_fallback_tool_calls",
    "safe_parse_tool_args",
    "timeout_for_tier",
    "tool_result_to_text",
]
