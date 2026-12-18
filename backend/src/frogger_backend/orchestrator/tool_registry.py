"""Frogger's Universal Capability & Tool Registry.

Provides a unified tool catalog, Progressive Discovery (`discover_tools`),
safe argument parsing, XML/fenced fallback tool-call extraction, model-lease
coordination for media generation, and non-blocking voice execution across
Chat, Voice, Swarm, and Workflow surfaces.
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

logger = logging.getLogger("frogger.tool_registry")

_CURRENT_CALL_ID: contextvars.ContextVar[str] = contextvars.ContextVar(
    "frogger_tool_call_id", default=""
)

_DEFAULT_CANONICAL_ROLES: list[str] = [
    "clone",
    "coder",
    "image",
    "video",
    "voice",
    "sysop",
    "researcher",
    "browser",
    "notebook",
    "self_code",
]


class ExecutionMode(str, Enum):
    INLINE_AUTO = "inline_auto"
    BACKGROUND_OR_HANDOFF = "background_or_handoff"
    APPROVAL_GATED = "approval_gated"


CallerSurface = Literal["chat", "voice", "swarm", "workflow"]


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


_TIER_TIMEOUTS: dict[str, float] = {
    "L0": 30.0,
    "L1": 180.0,
    "L2": 240.0,
    "L2/L3": 360.0,
    "L3": 360.0,
    "L0-L4": 360.0,
    "L4": 360.0,
}


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters_schema: dict[str, Any] | Callable[[], dict[str, Any]]
    execution_mode: ExecutionMode
    risk_tier: str
    handler: Callable[[dict[str, Any], ToolContext], Awaitable[ToolResult]]
    allowed_surfaces: tuple[str, ...] = ("chat", "voice", "swarm", "workflow")
    core: bool = False
    core_surfaces: tuple[str, ...] | None = None
    voice_non_blocking: bool = False
    tags: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Parsing & Fallback Tool-Call Extraction Helpers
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


# ---------------------------------------------------------------------------
# Default card types & handoffs for voice background-start responses
# ---------------------------------------------------------------------------

_DEFAULT_TOOL_META: dict[str, tuple[str, FeatureHandoff | None]] = {
    "discover_tools": ("generic", None),
    "search_knowledge": ("knowledge", None),
    "save_memory": ("memory", None),
    "search_memory": ("memory", None),
    "run_python": (
        "python",
        FeatureHandoff(tab="lab", subtab="lab-notebook", label="Open in Python Notebook"),
    ),
    "open_canvas_artifact": ("generic", None),
    "spawn_swarm_agent": (
        "swarm",
        FeatureHandoff(tab="agents", subtab="ag-overview", label="Open Swarm Control"),
    ),
    "build_mini_app": (
        "mini_app",
        FeatureHandoff(tab="build", label="Open in App Studio"),
    ),
    "generate_image": (
        "image",
        FeatureHandoff(tab="gallery", subtab="gal-img", label="View in Media Gallery"),
    ),
    "generate_video": (
        "video",
        FeatureHandoff(tab="gallery", subtab="gal-vid", label="View in Media Gallery"),
    ),
    "deep_research": (
        "research",
        FeatureHandoff(tab="lab", subtab="lab-research", label="Open in Deep Research"),
    ),
    "run_debate": (
        "debate",
        FeatureHandoff(tab="lab", subtab="lab-debate", label="Open in Debate Arena"),
    ),
    "explore_concept": (
        "explore",
        FeatureHandoff(tab="lab", subtab="lab-explore", label="Open in Explore Worlds"),
    ),
    "browse_url": (
        "browser",
        FeatureHandoff(tab="lab", subtab="lab-browser", label="Open in Autonomous Browser"),
    ),
    "run_custom_tool": ("generic", None),
}


# ---------------------------------------------------------------------------
# UniversalToolRegistry
# ---------------------------------------------------------------------------


class UniversalToolRegistry:
    """Unified capability & tool registry for Chat, Voice, Swarm, and Workflows."""

    def __init__(
        self,
        *,
        store: Any = None,
        event_bus: Any = None,
        swarm: Any = None,
        diffusion_runner: Any = None,
        npu_runner: Any = None,
        app_builder: Any = None,
        shell_tool: Any = None,
        model_lease: Any = None,
        llm_router: Any = None,
        model_catalog_fn: Callable[[], list[dict[str, Any]]] | None = None,
        extra_handlers: dict[str, Any] | None = None,
    ) -> None:
        self.store = store
        self.event_bus = event_bus
        self.swarm = swarm
        self.diffusion_runner = diffusion_runner
        self.npu_runner = npu_runner
        self.app_builder = app_builder
        self.shell_tool = shell_tool
        self.model_lease = model_lease
        self.llm_router = llm_router
        self.model_catalog_fn = model_catalog_fn
        self._extra_handlers: dict[str, Any] = dict(extra_handlers or {})
        self._tools: dict[str, ToolSpec] = {}
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._schema_version: int = 0
        self._schema_cache: dict[tuple[Any, ...], list[dict[str, Any]]] = {}

        self.register_builtin_tools()

    # --- Registration & Handler Injection ---

    def _invalidate_schema_cache(self) -> None:
        self._schema_version += 1
        self._schema_cache.clear()

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec
        self._invalidate_schema_cache()

    def set_handler(self, name: str, handler: Callable[..., Any]) -> None:
        """Plug in a custom or shared coroutine handler for a registered tool."""
        self._extra_handlers[name] = handler
        if name in self._tools:
            self._tools[name].handler = self._wrap_external_handler(name, handler)
            self._invalidate_schema_cache()

    async def shutdown(self) -> None:
        """Cancel and await all tracked background tool tasks."""
        tasks = list(self._background_tasks)
        for t in tasks:
            if not t.done():
                t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._background_tasks.clear()

    @staticmethod
    def _is_core_for_surface(spec: ToolSpec, surface: CallerSurface) -> bool:
        if spec.core_surfaces is not None:
            return surface in spec.core_surfaces
        return spec.core

    @staticmethod
    def _timeout_for_spec(spec: ToolSpec) -> float:
        base = _TIER_TIMEOUTS.get(spec.risk_tier, 120.0)
        if spec.execution_mode == ExecutionMode.BACKGROUND_OR_HANDOFF:
            return max(base, 300.0)
        if spec.execution_mode == ExecutionMode.APPROVAL_GATED:
            return max(base, 360.0)
        return base

    def _wrap_external_handler(
        self, name: str, handler: Callable[..., Any]
    ) -> Callable[[dict[str, Any], ToolContext], Awaitable[ToolResult]]:
        sig = inspect.signature(handler)
        params = [
            p
            for p in sig.parameters.values()
            if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
        ]
        takes_two = len(params) >= 2 or any(
            p.kind == p.VAR_POSITIONAL for p in sig.parameters.values()
        )
        default_card, default_handoff = _DEFAULT_TOOL_META.get(name, ("generic", None))

        async def _wrapped(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
            raw = await handler(args, ctx) if takes_two else await handler(args)
            if isinstance(raw, ToolResult):
                return raw
            call_id = _CURRENT_CALL_ID.get() or ""
            if isinstance(raw, dict):
                status = str(raw.get("status") or "completed")
                summary = str(
                    raw.get("summary")
                    or raw.get("title")
                    or f"{name} {status}"
                )
                handoff = default_handoff
                if name == "build_mini_app" and raw.get("slug"):
                    handoff = FeatureHandoff(
                        tab="build",
                        label=f"Open {raw.get('slug')} in App Studio",
                        params={"slug": str(raw["slug"])},
                    )
                return ToolResult(
                    call_id=call_id,
                    tool=name,
                    status=status,
                    summary=summary[:240],
                    llm_content=json.dumps(raw, default=str)[:6000],
                    data=raw,
                    card_type=default_card,
                    handoff=handoff,
                )
            text = str(raw)
            return ToolResult(
                call_id=call_id,
                tool=name,
                status="completed",
                summary=text[:200] or f"{name} completed",
                llm_content=text[:6000],
                data={"output": text},
                card_type=default_card,
                handoff=default_handoff,
            )

        return _wrapped

    # --- Introspection & Schema Generation ---

    def _resolve_schema(self, spec: ToolSpec) -> dict[str, Any]:
        if callable(spec.parameters_schema):
            try:
                return spec.parameters_schema()
            except Exception as exc:
                logger.warning("Dynamic schema for %s failed: %s", spec.name, exc)
                return {"type": "object", "properties": {}}
        return spec.parameters_schema

    def list_tools(
        self,
        surface: CallerSurface = "chat",
        include_deferred: bool = True,
        expanded_names: set[str] | None = None,
    ) -> list[ToolSpec]:
        unlocked = expanded_names or set()
        core_specs: list[ToolSpec] = []
        deferred_specs: list[ToolSpec] = []
        for spec in self._tools.values():
            if surface not in spec.allowed_surfaces:
                continue
            if self._is_core_for_surface(spec, surface):
                core_specs.append(spec)
            elif include_deferred or spec.name in unlocked:
                deferred_specs.append(spec)
        deferred_specs.sort(key=lambda s: s.name)
        return core_specs + deferred_specs

    def catalog_summary(self, surface: CallerSurface = "chat") -> list[dict[str, Any]]:
        """Compact metadata catalog for GET /api/v1/tools/registry and prompt indexing."""
        items: list[dict[str, Any]] = []
        for spec in self.list_tools(surface=surface, include_deferred=True):
            items.append(
                {
                    "name": spec.name,
                    "description": spec.description,
                    "execution_mode": spec.execution_mode.value,
                    "risk_tier": spec.risk_tier,
                    "core": self._is_core_for_surface(spec, surface),
                    "voice_non_blocking": spec.voice_non_blocking,
                    "allowed_surfaces": list(spec.allowed_surfaces),
                    "tags": list(spec.tags),
                    "parameters": self._resolve_schema(spec),
                }
            )
        return items

    def openai_schemas(
        self,
        surface: CallerSurface = "chat",
        include_deferred: bool = False,
        expanded_names: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Return deterministic OpenAI-compatible function tool schemas (cached by version).

        Core tools appear in fixed registration order, followed by unlocked deferred
        tools sorted alphabetically to preserve LLM KV-cache prefixes.
        """
        expanded_key = tuple(sorted(expanded_names)) if expanded_names else ()
        models_key = tuple(self._get_model_ids())
        cache_key = (self._schema_version, surface, bool(include_deferred), expanded_key, models_key)
        cached = self._schema_cache.get(cache_key)
        if cached is not None:
            return cached
        specs = self.list_tools(
            surface=surface,
            include_deferred=include_deferred,
            expanded_names=expanded_names,
        )
        schemas = [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": self._resolve_schema(spec),
                },
            }
            for spec in specs
        ]
        if len(self._schema_cache) > 64:
            self._schema_cache.clear()
        self._schema_cache[cache_key] = schemas
        return schemas

    def system_capability_prompt(
        self, surface: CallerSurface = "chat", fallback_xml_mode: bool = False
    ) -> str:
        """Compact ~250-token directory of Frogger capabilities for the system prompt."""
        all_specs = self.list_tools(surface=surface, include_deferred=True)
        core_names = [s.name for s in all_specs if self._is_core_for_surface(s, surface)]
        deferred_lines = [
            f"- {s.name} ({s.risk_tier}): {s.description.split('.')[0]}"
            for s in all_specs
            if not self._is_core_for_surface(s, surface)
        ]

        custom_names: list[str] = []
        if self.store is not None and hasattr(self.store, "list_custom_tools"):
            try:
                custom_names = [
                    str(t.get("name", "")).strip()
                    for t in self.store.list_custom_tools()
                    if t.get("name")
                ]
            except Exception:
                custom_names = []

        lines = [
            "Frogger Tools & Studios:",
            f"Core (ready now): {', '.join(core_names)}.",
            "Specialized Studios (call discover_tools(query) first to load exact schemas):",
            *deferred_lines,
        ]
        if custom_names:
            lines.append(
                f"Registered Custom Tools (via run_custom_tool, L3 approval): {', '.join(custom_names[:12])}."
            )
        lines.append(
            "Full Host Computer Access tools: fs_read_file, fs_list_dir, fs_search_text, "
            "fs_write_file, fs_edit_file, fs_delete_path, host_shell (read, search, create, "
            "edit, delete files anywhere on the host computer and run shell commands)."
        )
        lines.append(
            "Use tools directly when the user asks to read/edit/create/search files anywhere on this computer, "
            "run code or shell commands, search docs/memory, open Canvas, "
            "spawn agents, build mini-apps, generate images/video, research, debate, explore, or browse. "
            "Never defer tasks or research to run later automatically—only schedule background/later jobs when the user explicitly asks to do it later or overnight."
        )
        if fallback_xml_mode:
            lines.append(
                'To invoke a tool, emit: <frogger_tool>{"name": "<tool_name>", "arguments": {...}}</frogger_tool>'
            )
        return "\n".join(lines)

    # --- Execution Engine ---

    async def _safe_emit(
        self, ctx: ToolContext, payload: dict[str, Any]
    ) -> None:
        if ctx.emit is not None:
            try:
                await ctx.emit(payload)
            except Exception as exc:
                logger.debug("Tool emit error (%s): %s", payload.get("type"), exc)

    async def _publish_bus(self, event_type: str, data: dict[str, Any]) -> None:
        if self.event_bus is not None and hasattr(self.event_bus, "publish"):
            try:
                await self.event_bus.publish(event_type, data)
            except Exception as exc:
                logger.debug("EventBus publish error (%s): %s", event_type, exc)

    @asynccontextmanager
    async def _track_tool_worker_ctx(
        self,
        name: str,
        args: dict[str, Any],
        ctx: ToolContext,
    ):
        # spawn_swarm_agent spawns full multi-agent workers via swarm.spawn_batch;
        # discover_tools is a lightweight local schema lookup.
        if (
            self.swarm is not None
            and hasattr(self.swarm, "track_tool_worker")
            and name not in ("discover_tools", "spawn_swarm_agent")
        ):
            async with self.swarm.track_tool_worker(
                name,
                args,
                surface=getattr(ctx, "surface", "chat") or "chat",
                conv_id=getattr(ctx, "conv_id", "") or "",
                project_id=getattr(ctx, "project_id", "") or "",
            ):
                yield
        else:
            yield

    async def execute(
        self,
        call_id: str,
        name: str,
        arguments: dict[str, Any],
        ctx: ToolContext,
        expanded_names: set[str] | None = None,
    ) -> ToolResult:
        cid = call_id or f"call-{uuid.uuid4().hex[:8]}"
        args = arguments if isinstance(arguments, dict) else {}
        spec = self._tools.get(name)

        if spec is None:
            err_res = ToolResult(
                call_id=cid,
                tool=name,
                status="error",
                summary=f"Unknown tool '{name}'.",
                llm_content=f"Error: unknown tool '{name}'. Call discover_tools(query) to find available tools.",
                data={"error": f"unknown tool: {name}"},
                card_type="generic",
            )
            await self._safe_emit(ctx, err_res.to_event_dict())
            return err_res

        if ctx.surface not in spec.allowed_surfaces:
            gated_res = ToolResult(
                call_id=cid,
                tool=name,
                status="gated",
                summary=f"Tool '{name}' is not enabled on surface '{ctx.surface}'.",
                llm_content=f"Tool '{name}' cannot be invoked from the '{ctx.surface}' surface.",
                data={"surface": ctx.surface, "allowed_surfaces": list(spec.allowed_surfaces)},
                card_type="generic",
            )
            await self._safe_emit(ctx, gated_res.to_event_dict())
            return gated_res

        await self._safe_emit(
            ctx,
            {
                "type": "tool_start",
                "call_id": cid,
                "tool": name,
                "arguments": args,
                "risk_tier": spec.risk_tier,
                "execution_mode": spec.execution_mode.value,
            },
        )

        # Progressive Discovery meta-tool: unlock matched schemas into expanded_names
        if name == "discover_tools":
            t0 = time.monotonic()
            res = await self._handle_discover_tools(args, ctx, expanded_names=expanded_names)
            res.call_id = cid
            res.tool = name
            res.duration_ms = int((time.monotonic() - t0) * 1000)
            await self._safe_emit(ctx, res.to_event_dict())
            return res

        # Voice non-blocking dispatch: start in background and return immediately
        if ctx.surface == "voice" and spec.voice_non_blocking:
            default_card, default_handoff = _DEFAULT_TOOL_META.get(name, ("generic", None))

            async def _run_background() -> None:
                token = _CURRENT_CALL_ID.set(cid)
                t0 = time.monotonic()
                timeout_sec = self._timeout_for_spec(spec)
                try:
                    async with self._track_tool_worker_ctx(name, args, ctx):
                        bg_res = await asyncio.wait_for(spec.handler(args, ctx), timeout=timeout_sec)
                except asyncio.TimeoutError:
                    logger.warning("Background voice tool '%s' timed out after %.1fs", name, timeout_sec)
                    bg_res = ToolResult(
                        call_id=cid,
                        tool=name,
                        status="error",
                        summary=f"{name} timed out after {int(timeout_sec)}s.",
                        llm_content=f"Error: {name} timed out after {int(timeout_sec)}s.",
                        data={"error": "timeout", "timeout_sec": timeout_sec},
                        card_type=default_card,
                        handoff=default_handoff,
                    )
                except Exception as exc:
                    logger.exception("Background voice tool '%s' failed", name)
                    bg_res = ToolResult(
                        call_id=cid,
                        tool=name,
                        status="error",
                        summary=f"{name} failed: {exc}",
                        llm_content=f"Error executing {name}: {exc}",
                        data={"error": str(exc)},
                        card_type=default_card,
                        handoff=default_handoff,
                    )
                finally:
                    _CURRENT_CALL_ID.reset(token)

                bg_res.call_id = cid
                bg_res.tool = name
                bg_res.duration_ms = int((time.monotonic() - t0) * 1000)
                evt = bg_res.to_event_dict()
                await self._safe_emit(ctx, evt)
                await self._publish_bus("tool_result", evt)
                if bg_res.handoff is not None:
                    ho_evt = {
                        "type": "feature_handoff",
                        "call_id": cid,
                        "tool": name,
                        **bg_res.handoff.to_dict(),
                    }
                    await self._safe_emit(ctx, ho_evt)
                    await self._publish_bus("feature_handoff", ho_evt)

            task = asyncio.create_task(_run_background())
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)

            started_res = ToolResult(
                call_id=cid,
                tool=name,
                status="started",
                summary=f"Started {name} in the background.",
                llm_content=(
                    f"Started '{name}' in the background so voice conversation can continue. "
                    "Results will appear in the Frogger UI once complete."
                ),
                data={"background": True, "arguments": args},
                card_type=default_card,
                handoff=default_handoff,
                duration_ms=0,
            )
            await self._safe_emit(ctx, started_res.to_event_dict())
            if started_res.handoff is not None:
                await self._safe_emit(
                    ctx,
                    {
                        "type": "feature_handoff",
                        "call_id": cid,
                        "tool": name,
                        **started_res.handoff.to_dict(),
                    },
                )
            return started_res

        # Standard synchronous-await execution with per-tier timeout
        token = _CURRENT_CALL_ID.set(cid)
        t0 = time.monotonic()
        timeout_sec = self._timeout_for_spec(spec)
        try:
            async with self._track_tool_worker_ctx(name, args, ctx):
                res = await asyncio.wait_for(spec.handler(args, ctx), timeout=timeout_sec)
        except asyncio.TimeoutError:
            logger.warning("Tool '%s' timed out after %.1fs", name, timeout_sec)
            default_card, default_handoff = _DEFAULT_TOOL_META.get(name, ("generic", None))
            res = ToolResult(
                call_id=cid,
                tool=name,
                status="error",
                summary=f"{name} timed out after {int(timeout_sec)}s.",
                llm_content=f"Error: {name} timed out after {int(timeout_sec)}s.",
                data={"error": "timeout", "timeout_sec": timeout_sec},
                card_type=default_card,
                handoff=default_handoff,
            )
        except Exception as exc:
            logger.exception("Tool '%s' execution error", name)
            default_card, default_handoff = _DEFAULT_TOOL_META.get(name, ("generic", None))
            res = ToolResult(
                call_id=cid,
                tool=name,
                status="error",
                summary=f"{name} failed: {exc}",
                llm_content=f"Error executing {name}: {exc}",
                data={"error": str(exc)},
                card_type=default_card,
                handoff=default_handoff,
            )
        finally:
            _CURRENT_CALL_ID.reset(token)

        res.call_id = cid
        res.tool = name
        res.duration_ms = int((time.monotonic() - t0) * 1000)

        await self._safe_emit(ctx, res.to_event_dict())
        if res.handoff is not None:
            await self._safe_emit(
                ctx,
                {
                    "type": "feature_handoff",
                    "call_id": cid,
                    "tool": name,
                    **res.handoff.to_dict(),
                },
            )
        return res

    # --- Dynamic Schemas ---

    def _get_model_ids(self) -> list[str]:
        catalog: list[dict[str, Any]] = []
        if callable(self.model_catalog_fn):
            try:
                catalog = self.model_catalog_fn() or []
            except Exception:
                catalog = []
        elif self.swarm is not None and hasattr(self.swarm, "get_available_models"):
            try:
                catalog = self.swarm.get_available_models() or []
            except Exception:
                catalog = []

        model_ids: list[str] = []
        seen: set[str] = set()
        for m in catalog:
            mid = str(m.get("id") or "").strip()
            if not mid or mid in seen:
                continue
            role = str(m.get("role") or "").lower()
            route = str(m.get("route") or "local").lower()
            installed = bool(m.get("installed", True))
            if route == "cloud" or (role in ("llm", "chat", "cloud") and installed):
                seen.add(mid)
                model_ids.append(mid)
        return model_ids

    def _spawn_swarm_schema(self) -> dict[str, Any]:
        model_ids = self._get_model_ids()
        model_prop: dict[str, Any] = {
            "type": "string",
            "description": "Optional local or cloud model ID for this sub-agent.",
        }
        if model_ids:
            model_prop["enum"] = model_ids

        item_props: dict[str, Any] = {
            "role": {"type": "string", "enum": list(_DEFAULT_CANONICAL_ROLES)},
            "name": {"type": "string"},
            "objective": {"type": "string"},
            "system_persona": {"type": "string"},
            "priority": {"type": "integer", "default": 5},
            "model_id": model_prop,
            "retain_on_standby": {
                "type": "boolean",
                "description": "Set true to retain this frog on standby after finishing instead of despawning.",
            },
            "retention_mode": {
                "type": "string",
                "enum": ["ephemeral", "project", "chat"],
                "description": "Standby scope when retained: 'project' or 'chat'.",
            },
        }
        return {
            "type": "object",
            "properties": {
                "agents": {
                    "type": "array",
                    "description": "One or more specialized sub-agents to spawn in parallel.",
                    "items": {
                        "type": "object",
                        "properties": item_props,
                        "required": ["role", "name", "objective"],
                    },
                },
            },
            "required": ["agents"],
        }

    # --- Built-in Tool Registration (All 15 Unified Tools) ---

    def register_builtin_tools(self) -> None:
        # 1. discover_tools (Core, L0, inline_auto)
        self.register(
            ToolSpec(
                name="discover_tools",
                description=(
                    "Search and unlock specialized Frogger studio tools and registered custom tools "
                    "by keyword or intent (e.g. 'image', 'video', 'mini app', 'research', 'debate', "
                    "'explore', 'browse', 'memory', 'custom'). Returns exact parameter schemas."
                ),
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Keyword, studio name, or user intent to search for.",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum number of matching tools to return (default 6).",
                            "default": 6,
                        },
                    },
                    "required": ["query"],
                },
                execution_mode=ExecutionMode.INLINE_AUTO,
                risk_tier="L0",
                handler=self._handle_discover_tools,
                core=True,
                voice_non_blocking=False,
                tags=("meta", "discovery", "tools", "capabilities", "search"),
            )
        )

        # 2. search_knowledge (Core, L0, inline_auto)
        self.register(
            ToolSpec(
                name="search_knowledge",
                description="Search indexed local Knowledge Base documents and uploaded files using BM25/FTS5 RAG.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query for local knowledge docs."},
                        "limit": {"type": "integer", "description": "Max chunks to return (default 6).", "default": 6},
                    },
                    "required": ["query"],
                },
                execution_mode=ExecutionMode.INLINE_AUTO,
                risk_tier="L0",
                handler=self._handle_search_knowledge,
                core=True,
                voice_non_blocking=False,
                tags=("knowledge", "rag", "docs", "documents", "search", "files"),
            )
        )

        # 3. save_memory (Core, L0, inline_auto)
        self.register(
            ToolSpec(
                name="save_memory",
                description="Save an enduring user fact, preference, or project note to persistent local memory.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "Fact or preference to remember."},
                        "category": {"type": "string", "description": "Category (e.g. preference, project, profile, general).", "default": "general"},
                        "tags": {"type": "string", "description": "Comma-separated tags.", "default": ""},
                        "pinned": {"type": "boolean", "description": "Pin as core memory.", "default": False},
                        "scope": {"type": "string", "enum": ["global", "conversation"], "default": "global"},
                    },
                    "required": ["content"],
                },
                execution_mode=ExecutionMode.INLINE_AUTO,
                risk_tier="L0",
                handler=self._handle_save_memory,
                core=True,
                voice_non_blocking=False,
                tags=("memory", "remember", "preference", "note", "profile"),
            )
        )

        # 4. run_python (Core, L1, inline_auto)
        self.register(
            ToolSpec(
                name="run_python",
                description="Execute Python code in Frogger's stateful local Python Notebook kernel and return stdout/expression output.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "code": {"type": "string", "description": "Python code cell to execute."},
                        "session_id": {"type": "string", "description": "Optional notebook session ID."},
                        "timeout": {"type": "number", "description": "Execution timeout in seconds (default 60).", "default": 60},
                    },
                    "required": ["code"],
                },
                execution_mode=ExecutionMode.INLINE_AUTO,
                risk_tier="L1",
                handler=self._handle_run_python,
                core=True,
                core_surfaces=("chat", "swarm", "workflow"),
                voice_non_blocking=False,
                tags=("python", "code", "notebook", "compute", "math", "script", "data"),
            )
        )

        # 5. open_canvas_artifact (Core, L0, inline_auto)
        self.register(
            ToolSpec(
                name="open_canvas_artifact",
                description="Open or update a live side-panel Canvas artifact (code, HTML preview, SVG, or markdown document).",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Title displayed on the Canvas tab."},
                        "content": {"type": "string", "description": "Full text/code content to render in Canvas."},
                        "language": {"type": "string", "description": "Syntax language (e.g. python, html, markdown, svg, javascript).", "default": "markdown"},
                        "mode": {"type": "string", "enum": ["code", "preview", "markdown", "html", "svg"], "default": "code"},
                    },
                    "required": ["title", "content"],
                },
                execution_mode=ExecutionMode.INLINE_AUTO,
                risk_tier="L0",
                handler=self._handle_open_canvas_artifact,
                core=True,
                core_surfaces=("chat", "swarm", "workflow"),
                voice_non_blocking=False,
                tags=("canvas", "artifact", "document", "code", "preview", "html", "svg", "markdown"),
            )
        )

        # 6. spawn_swarm_agent (Core, L0-L4, background_or_handoff, voice_non_blocking)
        self.register(
            ToolSpec(
                name="spawn_swarm_agent",
                description="Delegate complex or multi-step work to one or more specialized Frogger Swarm sub-agents in parallel.",
                parameters_schema=self._spawn_swarm_schema,
                execution_mode=ExecutionMode.BACKGROUND_OR_HANDOFF,
                risk_tier="L0-L4",
                handler=self._handle_spawn_swarm_agent,
                core=True,
                voice_non_blocking=True,
                tags=("swarm", "agent", "agents", "delegate", "parallel", "subagent", "coder", "sysop", "self_code"),
            )
        )

        # 7. search_memory (Deferred, L0, inline_auto)
        self.register(
            ToolSpec(
                name="search_memory",
                description="Search saved long-term memories by keyword, category, or pinned status.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query for memories.", "default": ""},
                        "category": {"type": "string", "description": "Optional category filter."},
                        "pinned": {"type": "boolean", "description": "Optional filter for pinned memories."},
                        "limit": {"type": "integer", "description": "Max memories to return (default 10).", "default": 10},
                    },
                },
                execution_mode=ExecutionMode.INLINE_AUTO,
                risk_tier="L0",
                handler=self._handle_search_memory,
                core=False,
                voice_non_blocking=False,
                tags=("memory", "recall", "remember", "history", "preferences", "facts"),
            )
        )

        # 8. build_mini_app (Deferred, L2, background_or_handoff, voice_non_blocking)
        self.register(
            ToolSpec(
                name="build_mini_app",
                description="Create or iterate on an interactive sandboxed HTML/JS mini-app in Frogger App Studio.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string", "description": "Detailed specification of the mini-app to build or modify."},
                        "title": {"type": "string", "description": "Human-readable app title."},
                        "slug": {"type": "string", "description": "Optional slug for creating or iterating on an existing app."},
                        "iterate": {"type": "boolean", "description": "Whether to iterate on existing files for slug.", "default": False},
                    },
                    "required": ["prompt"],
                },
                execution_mode=ExecutionMode.BACKGROUND_OR_HANDOFF,
                risk_tier="L2",
                handler=self._handle_build_mini_app,
                core=False,
                voice_non_blocking=True,
                tags=("app", "mini_app", "build", "studio", "webapp", "html", "ui", "interactive", "game", "dashboard"),
            )
        )

        # 9. generate_image (Deferred, L1, background_or_handoff, voice_non_blocking)
        self.register(
            ToolSpec(
                name="generate_image",
                description="Generate an image locally using FLUX diffusion and save it to the Media Gallery.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string", "description": "Visual prompt describing the image to generate."},
                        "width": {"type": "integer", "default": 1024},
                        "height": {"type": "integer", "default": 1024},
                        "steps": {"type": "integer", "default": 4},
                        "seed": {"type": "integer"},
                    },
                    "required": ["prompt"],
                },
                execution_mode=ExecutionMode.BACKGROUND_OR_HANDOFF,
                risk_tier="L1",
                handler=self._handle_generate_image,
                core=False,
                voice_non_blocking=True,
                tags=("image", "picture", "photo", "art", "draw", "illustration", "flux", "diffusion", "gallery"),
            )
        )

        # 10. generate_video (Deferred, L1, background_or_handoff, voice_non_blocking)
        self.register(
            ToolSpec(
                name="generate_video",
                description="Generate a short video clip locally using Wan diffusion and save it to the Media Gallery.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string", "description": "Scene and motion prompt for the video."},
                        "duration_seconds": {"type": "integer", "default": 5},
                        "input_image_path": {"type": "string", "description": "Optional conditioning image path."},
                    },
                    "required": ["prompt"],
                },
                execution_mode=ExecutionMode.BACKGROUND_OR_HANDOFF,
                risk_tier="L1",
                handler=self._handle_generate_video,
                core=False,
                voice_non_blocking=True,
                tags=("video", "clip", "animation", "movie", "wan", "diffusion", "gallery"),
            )
        )

        # 11. deep_research (Deferred, L0, background_or_handoff, voice_non_blocking)
        self.register(
            ToolSpec(
                name="deep_research",
                description="Run structured local-first Deep Research synthesizing Knowledge Base docs and multi-angle findings.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string", "description": "Research topic or question."},
                        "sub_questions": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional focused sub-questions.",
                        },
                        "depth": {"type": "string", "enum": ["quick", "standard", "deep"], "default": "deep"},
                    },
                    "required": ["topic"],
                },
                execution_mode=ExecutionMode.BACKGROUND_OR_HANDOFF,
                risk_tier="L0",
                handler=self._handle_deep_research,
                core=False,
                voice_non_blocking=True,
                tags=("research", "deep_research", "report", "investigate", "analysis", "study", "lab"),
            )
        )

        # 12. run_debate (Deferred, L0, background_or_handoff, voice_non_blocking)
        self.register(
            ToolSpec(
                name="run_debate",
                description="Run a multi-agent Pro vs. Red-Team Critic debate with a Consensus Judge verdict in Debate Arena.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string", "description": "Decision, architecture, or thesis to debate."},
                        "rounds": {"type": "integer", "default": 2},
                        "pro_role": {"type": "string", "default": "Architect"},
                        "con_role": {"type": "string", "default": "Red-Team Critic"},
                    },
                    "required": ["topic"],
                },
                execution_mode=ExecutionMode.BACKGROUND_OR_HANDOFF,
                risk_tier="L0",
                handler=self._handle_run_debate,
                core=False,
                voice_non_blocking=True,
                tags=("debate", "argue", "pros", "cons", "red_team", "critique", "decision", "consensus", "lab"),
            )
        )

        # 13. explore_concept (Deferred, L0, inline_auto)
        self.register(
            ToolSpec(
                name="explore_concept",
                description="Generate an interactive Explore Worlds knowledge map of connected landmarks for a concept.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string", "description": "Topic or domain to map into interactive landmarks."},
                    },
                    "required": ["topic"],
                },
                execution_mode=ExecutionMode.INLINE_AUTO,
                risk_tier="L0",
                handler=self._handle_explore_concept,
                core=False,
                voice_non_blocking=False,
                tags=("explore", "world", "concept", "map", "learn", "curriculum", "landmarks", "lab"),
            )
        )

        # 14. browse_url (Deferred, L2/L3, approval_gated)
        self.register(
            ToolSpec(
                name="browse_url",
                description="Fetch and summarize an external web URL via Frogger's Autonomous Browser (gated in offline-first mode).",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "External http(s) URL to inspect."},
                        "task": {
                            "type": "string",
                            "description": "What information to extract or summarize from the page.",
                            "default": "Summarize key information from this page",
                        },
                    },
                    "required": ["url"],
                },
                execution_mode=ExecutionMode.APPROVAL_GATED,
                risk_tier="L2/L3",
                handler=self._handle_browse_url,
                core=False,
                voice_non_blocking=False,
                tags=("browse", "browser", "web", "url", "website", "fetch", "scrape", "http", "internet", "lab"),
            )
        )

        # 15. run_custom_tool (Deferred, L3, approval_gated)
        self.register(
            ToolSpec(
                name="run_custom_tool",
                description="Execute a user-registered custom CLI tool from the Frogger store behind L3 human approval.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "tool_name": {"type": "string", "description": "Exact name of the registered custom tool."},
                        "arguments": {
                            "type": "object",
                            "description": "Key-value arguments matching the custom tool's template parameters.",
                            "default": {},
                        },
                    },
                    "required": ["tool_name"],
                },
                execution_mode=ExecutionMode.APPROVAL_GATED,
                risk_tier="L3",
                handler=self._handle_run_custom_tool,
                core=False,
                voice_non_blocking=False,
                tags=("custom", "tool", "shell", "command", "cli", "script", "plugin", "automation"),
            )
        )

        # Bind any pre-supplied extra_handlers over defaults
        for h_name, h_fn in list(self._extra_handlers.items()):
            if h_name in self._tools and callable(h_fn):
                self._tools[h_name].handler = self._wrap_external_handler(h_name, h_fn)

    # --- Built-in Tool Handlers ---

    async def _handle_discover_tools(
        self,
        args: dict[str, Any],
        ctx: ToolContext,
        expanded_names: set[str] | None = None,
    ) -> ToolResult:
        query = str(args.get("query") or "").strip()
        limit = max(1, min(int(args.get("limit") or 6), 20))
        q_low = query.lower()
        tokens = [t for t in re.findall(r"[a-z0-9_]+", q_low) if len(t) > 1]
        show_all = not q_low or q_low in ("all", "*", "list", "tools", "studios")

        scored: list[tuple[float, ToolSpec]] = []
        for spec in self._tools.values():
            if self._is_core_for_surface(spec, ctx.surface) or ctx.surface not in spec.allowed_surfaces:
                continue
            if show_all:
                scored.append((1.0, spec))
                continue
            name_l = spec.name.lower()
            desc_l = spec.description.lower()
            tags_l = " ".join(spec.tags).lower()
            score = 0.0
            if q_low in name_l:
                score += 6.0
            if q_low in tags_l:
                score += 4.0
            if q_low in desc_l:
                score += 2.5
            for tok in tokens:
                if tok in name_l:
                    score += 3.0
                if any(tok == tg or tok in tg for tg in spec.tags):
                    score += 2.5
                if tok in desc_l:
                    score += 1.0
            if score > 0:
                scored.append((score, spec))

        scored.sort(key=lambda item: item[0], reverse=True)
        matched_specs = [s for _, s in scored[:limit]]

        # Also search registered custom tools in store
        matched_custom: list[dict[str, Any]] = []
        if self.store is not None and hasattr(self.store, "list_custom_tools"):
            try:
                all_custom = self.store.list_custom_tools() or []
            except Exception:
                all_custom = []
            for ct in all_custom:
                ct_name = str(ct.get("name") or "").lower()
                ct_desc = str(ct.get("description") or "").lower()
                if show_all or (q_low and (q_low in ct_name or q_low in ct_desc)) or any(
                    tok in ct_name or tok in ct_desc for tok in tokens
                ):
                    matched_custom.append(
                        {
                            "name": ct.get("name"),
                            "description": ct.get("description", ""),
                            "parameters": ct.get("parameters", {}),
                            "requires_approval": bool(ct.get("requires_approval", True)),
                            "invoke_via": "run_custom_tool",
                        }
                    )

        unlocked: list[str] = []
        for spec in matched_specs:
            if expanded_names is not None:
                expanded_names.add(spec.name)
            unlocked.append(spec.name)

        if matched_custom:
            if expanded_names is not None:
                expanded_names.add("run_custom_tool")
            if "run_custom_tool" not in unlocked:
                unlocked.append("run_custom_tool")

        matched_payload = [
            {
                "name": s.name,
                "description": s.description,
                "risk_tier": s.risk_tier,
                "execution_mode": s.execution_mode.value,
                "parameters": self._resolve_schema(s),
            }
            for s in matched_specs
        ]

        if not matched_payload and not matched_custom:
            all_deferred = sorted(
                s.name
                for s in self._tools.values()
                if not self._is_core_for_surface(s, ctx.surface) and ctx.surface in s.allowed_surfaces
            )
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="discover_tools",
                status="completed",
                summary=f"No specialized tools matched '{query}'.",
                llm_content=(
                    f"No tools matched '{query}'. Available deferred tools: {', '.join(all_deferred)}."
                ),
                data={
                    "query": query,
                    "matched_tools": [],
                    "custom_tools": [],
                    "unlocked": [],
                    "available_deferred": all_deferred,
                },
                card_type="generic",
            )

        summary_names = ", ".join(unlocked)
        llm_payload = {
            "query": query,
            "unlocked": unlocked,
            "tools": matched_payload,
            "custom_tools": matched_custom,
        }
        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="discover_tools",
            status="completed",
            summary=f"Unlocked {len(unlocked)} tool(s): {summary_names}",
            llm_content=(
                "The following specialized tools are now unlocked and ready to call:\n"
                + json.dumps(llm_payload, separators=(",", ":"))
            ),
            data={
                "query": query,
                "matched_tools": matched_payload,
                "custom_tools": matched_custom,
                "unlocked": unlocked,
            },
            card_type="generic",
        )

    async def _handle_search_knowledge(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        query = str(args.get("query") or "").strip()
        limit = max(1, min(int(args.get("limit") or 6), 20))
        if not query:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="search_knowledge",
                status="error",
                summary="Query is required for search_knowledge.",
                llm_content="Error: 'query' parameter is required.",
                card_type="knowledge",
            )
        if self.store is None or not hasattr(self.store, "search_knowledge"):
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="search_knowledge",
                status="error",
                summary="Knowledge store is unavailable.",
                llm_content="Error: local knowledge store is unavailable.",
                card_type="knowledge",
            )

        hits = self.store.search_knowledge(query, conv_id=ctx.conv_id or None, limit=limit)
        if hits:
            header = f"Knowledge Base matches for '{query}':\n"
            lines: list[str] = []
            used_chars = len(header)
            for i, h in enumerate(hits):
                line = (
                    f"[{i + 1}] {h.get('title', 'Untitled')}"
                    + (f" ({h['heading']})" if h.get("heading") else "")
                    + f": {str(h.get('snippet', ''))[:450]}"
                )
                if used_chars + len(line) + 1 > 2400:
                    rem = 2400 - used_chars - 1
                    if rem > 40:
                        lines.append(line[:rem].rstrip() + "…")
                    break
                lines.append(line)
                used_chars += len(line) + 1
            llm_text = (header + "\n".join(lines))[:2400]
            summary = f"Found {len(hits)} knowledge chunk(s) for '{query}'."
        else:
            llm_text = f"No local knowledge documents matched '{query}'."
            summary = f"No knowledge matches for '{query}'."

        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="search_knowledge",
            status="completed",
            summary=summary,
            llm_content=llm_text,
            data={"query": query, "count": len(hits), "results": hits},
            card_type="knowledge",
        )

    async def _handle_save_memory(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        content = str(args.get("content") or "").strip()
        if not content:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="save_memory",
                status="error",
                summary="Memory content is required.",
                llm_content="Error: 'content' parameter is required to save a memory.",
                card_type="memory",
            )
        if self.store is None or not hasattr(self.store, "upsert_memory"):
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="save_memory",
                status="error",
                summary="Memory store is unavailable.",
                llm_content="Error: persistent memory store is unavailable.",
                card_type="memory",
            )

        mem = self.store.upsert_memory(
            content=content,
            scope=str(args.get("scope") or "global"),
            conv_id=ctx.conv_id,
            tags=str(args.get("tags") or ""),
            category=str(args.get("category") or "general"),
            pinned=bool(args.get("pinned", False)),
            project_id=ctx.project_id,
        )
        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="save_memory",
            status="completed",
            summary=f"Saved memory ({mem.get('category', 'general')}): {content[:80]}",
            llm_content=f"Saved memory {mem.get('id')}: {content}",
            data=mem,
            card_type="memory",
        )

    async def _handle_search_memory(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        if self.store is None or not hasattr(self.store, "search_memories"):
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="search_memory",
                status="error",
                summary="Memory store is unavailable.",
                llm_content="Error: persistent memory store is unavailable.",
                card_type="memory",
            )
        query = str(args.get("query") or "").strip()
        category = args.get("category")
        pinned = args.get("pinned")
        limit = max(1, min(int(args.get("limit") or 10), 30))
        memories = self.store.search_memories(
            query=query,
            category=str(category) if category else None,
            pinned=bool(pinned) if pinned is not None else None,
            limit=limit,
            conv_id=ctx.conv_id or None,
        )
        if memories:
            lines = [
                f"- [{m.get('category', 'general')}] {m.get('content', '')}"
                for m in memories
            ]
            llm_text = "Matching memories:\n" + "\n".join(lines)
            summary = f"Found {len(memories)} memory item(s)."
        else:
            llm_text = f"No saved memories matched '{query}'."
            summary = "No matching memories found."

        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="search_memory",
            status="completed",
            summary=summary,
            llm_content=llm_text,
            data={"query": query, "count": len(memories), "memories": memories},
            card_type="memory",
        )

    async def _handle_run_python(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        code = str(args.get("code") or "")
        if not code.strip():
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="run_python",
                status="error",
                summary="Python code is required.",
                llm_content="Error: 'code' parameter is required.",
                card_type="python",
            )
        session_id = str(args.get("session_id") or ctx.conv_id or "default")
        timeout = float(args.get("timeout") or 60.0)
        handoff = FeatureHandoff(
            tab="lab",
            subtab="lab-notebook",
            label="Open in Python Notebook",
            params={"session_id": session_id},
        )
        if self.shell_tool is None or not hasattr(self.shell_tool, "run_python_cell"):
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="run_python",
                status="error",
                summary="Python notebook runner is unavailable.",
                llm_content="Error: shell_tool Python kernel is unavailable.",
                card_type="python",
                handoff=handoff,
            )

        output = await self.shell_tool.run_python_cell(
            code, session_id=session_id, timeout=timeout
        )
        first_line = (output.splitlines()[0] if output else "(no output)")[:120]
        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="run_python",
            status="completed",
            summary=f"Python executed: {first_line}",
            llm_content=output if output else "(Python cell executed with no stdout output.)",
            data={"code": code, "output": output, "session_id": session_id},
            card_type="python",
            handoff=handoff,
        )

    async def _handle_open_canvas_artifact(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        title = str(args.get("title") or "Untitled Artifact").strip()
        content = str(args.get("content") or "")
        language = str(args.get("language") or "markdown").strip()
        mode = str(args.get("mode") or "code").strip()
        call_id = _CURRENT_CALL_ID.get() or f"call-{uuid.uuid4().hex[:8]}"

        artifact_event = {
            "type": "artifact",
            "call_id": call_id,
            "title": title,
            "language": language,
            "mode": mode,
            "delta": content,
            "replace": True,
        }
        await self._safe_emit(ctx, artifact_event)

        artifact_meta = {
            "title": title,
            "language": language,
            "mode": mode,
            "chars": len(content),
        }
        return ToolResult(
            call_id=call_id,
            tool="open_canvas_artifact",
            status="completed",
            summary=f"Opened Canvas artifact '{title}' ({language}, {len(content):,} chars).",
            llm_content=f"Canvas artifact '{title}' ({language}, mode={mode}) is now open for the user.",
            data=artifact_meta,
            card_type="generic",
            artifacts=[artifact_meta],
        )

    async def _handle_spawn_swarm_agent(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        handoff = FeatureHandoff(
            tab="agents",
            subtab="ag-overview",
            label="Open Swarm Control",
        )
        if self.swarm is None or not hasattr(self.swarm, "spawn_batch"):
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="spawn_swarm_agent",
                status="error",
                summary="Swarm orchestrator is unavailable.",
                llm_content="Error: swarm orchestrator is unavailable.",
                card_type="swarm",
                handoff=handoff,
            )

        raw_agents = args.get("agents")
        if not raw_agents and args.get("objective"):
            raw_agents = [
                {
                    "role": args.get("role") or "clone",
                    "name": args.get("name") or "Swarm Worker",
                    "objective": args.get("objective"),
                    "system_persona": args.get("system_persona"),
                    "priority": args.get("priority", 5),
                    "model_id": args.get("model_id"),
                }
            ]
        if not isinstance(raw_agents, list) or not raw_agents:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="spawn_swarm_agent",
                status="error",
                summary="At least one agent specification is required.",
                llm_content="Error: provide 'agents' list (or role/name/objective) to spawn.",
                card_type="swarm",
                handoff=handoff,
            )

        # Lazy import to avoid circular dependency with swarm.py
        from frogger_backend.agent.swarm import AgentRole, AgentSpawnSpec

        specs: list[Any] = []
        for item in raw_agents:
            if not isinstance(item, dict):
                continue
            role_raw = str(item.get("role") or "clone").strip().lower()
            try:
                role_enum = AgentRole(role_raw)
            except ValueError:
                role_enum = AgentRole.CLONE
            retain_flag = bool(
                item.get("retain_on_standby", args.get("retain_on_standby", False))
            )
            rmode = str(
                item.get("retention_mode") or args.get("retention_mode") or ("project" if retain_flag else "ephemeral")
            ).strip()
            specs.append(
                AgentSpawnSpec(
                    role=role_enum,
                    name=str(item.get("name") or f"{role_enum.value.title()} Agent"),
                    objective=str(item.get("objective") or ""),
                    system_persona=item.get("system_persona"),
                    priority=int(item.get("priority") or 5),
                    model_id=item.get("model_id"),
                    conv_id=ctx.conv_id or None,
                    project_id=ctx.project_id or None,
                    surface=getattr(ctx, "surface", "chat") or "chat",
                    retain_on_standby=retain_flag,
                    retention_mode=rmode,
                )
            )

        if not specs:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="spawn_swarm_agent",
                status="error",
                summary="No valid agent specs provided.",
                llm_content="Error: no valid agent specs could be parsed.",
                card_type="swarm",
                handoff=handoff,
            )

        if getattr(ctx, "surface", "") == "voice":
            await self._safe_emit(
                ctx,
                {
                    "type": "call_agents_spawned",
                    "agents": [{"name": s.name, "role": s.role.value} for s in specs],
                },
            )

        parent_id = ctx.agent_id or ctx.parent_id or "root"
        results = await self.swarm.spawn_batch(
            specs, depth=ctx.depth + 1, parent_id=parent_id
        )
        dumped = [
            r.model_dump() if hasattr(r, "model_dump") else dict(r)
            for r in results
        ]
        summary_lines = [
            f"- {r.get('name', 'Agent')} ({r.get('role', 'clone')}, {r.get('status', 'done')}): "
            f"{str(r.get('output', ''))[:300]}"
            for r in dumped
        ]
        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="spawn_swarm_agent",
            status="completed",
            summary=f"Completed {len(dumped)} swarm agent(s).",
            llm_content="Swarm agent results:\n" + "\n".join(summary_lines),
            data={"count": len(dumped), "agents": dumped},
            card_type="swarm",
            handoff=handoff,
        )

    async def _handle_build_mini_app(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="build_mini_app",
                status="error",
                summary="Prompt is required to build a mini-app.",
                llm_content="Error: 'prompt' is required for build_mini_app.",
                card_type="mini_app",
                handoff=FeatureHandoff(tab="build", label="Open App Studio"),
            )

        slug = str(args.get("slug") or f"app-{uuid.uuid4().hex[:6]}").strip()
        title = str(args.get("title") or "App Studio Builder").strip()
        handoff = FeatureHandoff(
            tab="build",
            label=f"Open {title} in App Studio",
            params={"slug": slug},
        )

        if self.swarm is None or not hasattr(self.swarm, "spawn_batch"):
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="build_mini_app",
                status="error",
                summary="Swarm coder agent unavailable to build mini-app.",
                llm_content="Error: swarm orchestrator is unavailable for build_mini_app.",
                card_type="mini_app",
                handoff=handoff,
            )

        existing_files: dict[str, str] = {}
        if args.get("iterate") and self.store is not None and hasattr(self.store, "get_app_files"):
            existing_files = self.store.get_app_files(slug) or {}

        from frogger_backend.agent.swarm import AgentRole, AgentSpawnSpec

        spec = AgentSpawnSpec(
            role=AgentRole.CODER,
            name=title,
            objective=(
                f"Iterate on existing files {json.dumps(existing_files)} with instructions: {prompt}"
                if existing_files
                else prompt
            ),
            target_slug=slug,
            conv_id=ctx.conv_id or None,
        )
        results = await self.swarm.spawn_batch(
            [spec], depth=ctx.depth + 1, parent_id=ctx.agent_id or "root"
        )
        first = results[0].model_dump() if hasattr(results[0], "model_dump") else dict(results[0])
        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="build_mini_app",
            status=str(first.get("status") or "completed"),
            summary=f"Built mini-app '{title}' (slug: {slug}).",
            llm_content=(
                f"Mini-app '{title}' built at slug '{slug}' (preview: /sandbox/apps/{slug}/index.html).\n"
                f"{str(first.get('output', ''))[:1500]}"
            ),
            data={**first, "slug": slug, "title": title, "preview_url": f"/sandbox/apps/{slug}/index.html"},
            card_type="mini_app",
            handoff=handoff,
        )

    async def _handle_generate_image(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        prompt = str(args.get("prompt") or "").strip()
        handoff = FeatureHandoff(
            tab="gallery", subtab="gal-img", label="View in Media Gallery"
        )
        if not prompt:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="generate_image",
                status="error",
                summary="Prompt is required to generate an image.",
                llm_content="Error: 'prompt' is required for generate_image.",
                card_type="image",
                handoff=handoff,
            )
        if self.diffusion_runner is None or not hasattr(self.diffusion_runner, "generate_image"):
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="generate_image",
                status="error",
                summary="Image diffusion runner is unavailable.",
                llm_content="Error: diffusion_runner is unavailable.",
                card_type="image",
                handoff=handoff,
            )

        if self.model_lease is not None and hasattr(self.model_lease, "acquire"):
            await self.model_lease.acquire("image", holder=f"tool:{ctx.surface}:generate_image")
        try:
            art = await self.diffusion_runner.generate_image(
                prompt=prompt,
                width=int(args.get("width") or 1024),
                height=int(args.get("height") or 1024),
                steps=int(args.get("steps") or 4),
                seed=args.get("seed"),
            )
        finally:
            if self.model_lease is not None and hasattr(self.model_lease, "release"):
                await self.model_lease.release("image")

        file_path = str(art.file_path)
        url = f"/api/v1/media/file/{Path(file_path).name}"
        item: dict[str, Any] = {
            "media_type": "image",
            "file_path": file_path,
            "prompt": prompt,
            "url": url,
        }
        if self.store is not None and hasattr(self.store, "register_media"):
            reg = self.store.register_media("image", file_path, prompt=prompt, meta=args)
            item = {**reg, "url": url}

        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="generate_image",
            status="completed",
            summary=f"Generated image: {prompt[:80]}",
            llm_content=f"Generated image saved to gallery: {url} (prompt: {prompt})",
            data=item,
            card_type="image",
            handoff=handoff,
            artifacts=[{"type": "image", "url": url, "file_path": file_path}],
        )

    async def _handle_generate_video(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        prompt = str(args.get("prompt") or "").strip()
        handoff = FeatureHandoff(
            tab="gallery", subtab="gal-vid", label="View in Media Gallery"
        )
        if not prompt:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="generate_video",
                status="error",
                summary="Prompt is required to generate a video.",
                llm_content="Error: 'prompt' is required for generate_video.",
                card_type="video",
                handoff=handoff,
            )
        if self.diffusion_runner is None or not hasattr(
            self.diffusion_runner, "generate_video_isolated"
        ):
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="generate_video",
                status="error",
                summary="Video diffusion runner is unavailable.",
                llm_content="Error: diffusion_runner video generation is unavailable.",
                card_type="video",
                handoff=handoff,
            )

        ref = Path(args["input_image_path"]) if args.get("input_image_path") else None
        if self.model_lease is not None and hasattr(self.model_lease, "acquire"):
            await self.model_lease.acquire("video", holder=f"tool:{ctx.surface}:generate_video")
        try:
            art = await self.diffusion_runner.generate_video_isolated(
                prompt=prompt,
                duration_seconds=int(args.get("duration_seconds") or 5),
                input_image_path=ref,
            )
        finally:
            if self.model_lease is not None and hasattr(self.model_lease, "release"):
                await self.model_lease.release("video")

        file_path = str(art.file_path)
        url = f"/api/v1/media/file/{Path(file_path).name}"
        item: dict[str, Any] = {
            "media_type": "video",
            "file_path": file_path,
            "prompt": prompt,
            "url": url,
        }
        if self.store is not None and hasattr(self.store, "register_media"):
            reg = self.store.register_media("video", file_path, prompt=prompt, meta=args)
            item = {**reg, "url": url}

        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="generate_video",
            status="completed",
            summary=f"Generated video: {prompt[:80]}",
            llm_content=f"Generated video saved to gallery: {url} (prompt: {prompt})",
            data=item,
            card_type="video",
            handoff=handoff,
            artifacts=[{"type": "video", "url": url, "file_path": file_path}],
        )

    async def _handle_deep_research(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        topic = str(args.get("topic") or "").strip()
        handoff = FeatureHandoff(
            tab="lab", subtab="lab-research", label="Open in Deep Research"
        )
        if not topic:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="deep_research",
                status="error",
                summary="Research topic is required.",
                llm_content="Error: 'topic' is required for deep_research.",
                card_type="research",
                handoff=handoff,
            )

        local_docs: list[dict[str, Any]] = []
        if self.store is not None and hasattr(self.store, "search_knowledge"):
            local_docs = self.store.search_knowledge(
                topic, conv_id=ctx.conv_id or None, limit=6
            )

        if self.swarm is not None and hasattr(self.swarm, "spawn_batch"):
            from frogger_backend.agent.swarm import AgentRole, AgentSpawnSpec

            sub_qs = args.get("sub_questions") or []
            sub_ctx = f"\nSub-questions: {', '.join(str(q) for q in sub_qs)}" if sub_qs else ""
            res = (
                await self.swarm.spawn_batch(
                    [
                        AgentSpawnSpec(
                            role=AgentRole.RESEARCHER,
                            name=f"Researcher: {topic[:40]}",
                            objective=f"Conduct deep research on: {topic}{sub_ctx}",
                            conv_id=ctx.conv_id or None,
                        )
                    ],
                    depth=ctx.depth + 1,
                    parent_id=ctx.agent_id or "root",
                )
            )[0]
            out = res.output if hasattr(res, "output") else str(res)
            data = {
                "title": f"Deep Research: {topic}",
                "topic": topic,
                "summary": out[:600],
                "findings": [out],
                "sources": [d.get("title", "") for d in local_docs],
            }
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="deep_research",
                status="completed",
                summary=f"Completed deep research on '{topic}'.",
                llm_content=out[:5000],
                data=data,
                card_type="research",
                handoff=handoff,
            )

        data = {
            "title": f"Deep Research: {topic}",
            "topic": topic,
            "summary": f"Matched {len(local_docs)} local knowledge source(s) for '{topic}'.",
            "findings": [
                f"[{d.get('title', 'Doc')}] {str(d.get('snippet', ''))[:240]}"
                for d in local_docs
            ],
            "sources": [d.get("title", "") for d in local_docs],
        }
        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="deep_research",
            status="completed",
            summary=str(data.get("summary") or "Deep research complete."),
            llm_content=json.dumps(data, indent=2),
            data=data,
            card_type="research",
            handoff=handoff,
        )

    async def _handle_run_debate(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        topic = str(args.get("topic") or "").strip()
        handoff = FeatureHandoff(
            tab="lab", subtab="lab-debate", label="Open in Debate Arena"
        )
        if not topic:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="run_debate",
                status="error",
                summary="Debate topic is required.",
                llm_content="Error: 'topic' is required for run_debate.",
                card_type="debate",
                handoff=handoff,
            )
        if self.swarm is None or not hasattr(self.swarm, "run_debate"):
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="run_debate",
                status="error",
                summary="Swarm debate engine is unavailable.",
                llm_content="Error: swarm.run_debate is unavailable.",
                card_type="debate",
                handoff=handoff,
            )

        debate = await self.swarm.run_debate(
            topic=topic,
            rounds=int(args.get("rounds") or 2),
            pro_role=str(args.get("pro_role") or "Architect"),
            con_role=str(args.get("con_role") or "Red-Team Critic"),
        )
        consensus = str(debate.get("consensus") or "")
        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="run_debate",
            status="completed",
            summary=f"Debate complete on '{topic}'.",
            llm_content=f"Debate Verdict on '{topic}':\n{consensus[:4500]}",
            data=debate,
            card_type="debate",
            handoff=handoff,
        )

    async def _handle_explore_concept(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        topic = str(args.get("topic") or "").strip()
        handoff = FeatureHandoff(
            tab="lab", subtab="lab-explore", label="Open in Explore Worlds"
        )
        if not topic:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="explore_concept",
                status="error",
                summary="Topic is required for explore_concept.",
                llm_content="Error: 'topic' is required for explore_concept.",
                card_type="explore",
                handoff=handoff,
            )

        world = {
            "title": f"World of {topic}",
            "summary": f"Interactive local knowledge map for exploring {topic}.",
            "landmarks": [
                {
                    "id": "core-principles",
                    "name": "Core Principles & Architecture",
                    "category": "Foundation",
                    "summary": f"Fundamental mechanisms and mental models underlying {topic}.",
                    "connections": ["Key Trade-offs", "Practical Workflows"],
                    "follow_up": f"What are the foundational first principles of {topic}?",
                },
                {
                    "id": "trade-offs",
                    "name": "Key Trade-offs & Bottlenecks",
                    "category": "Analysis",
                    "summary": f"Core constraints, costs, and trade-offs when working with {topic}.",
                    "connections": ["Core Principles & Architecture", "Frontier & Open Questions"],
                    "follow_up": f"What are the main trade-offs in {topic}?",
                },
                {
                    "id": "workflows",
                    "name": "Practical Workflows",
                    "category": "Execution",
                    "summary": f"Concrete step-by-step patterns for applying {topic}.",
                    "connections": ["Core Principles & Architecture"],
                    "follow_up": f"Show a step-by-step workflow for {topic}.",
                },
                {
                    "id": "frontier",
                    "name": "Frontier & Open Questions",
                    "category": "Exploration",
                    "summary": f"Emerging techniques and open problems in {topic}.",
                    "connections": ["Key Trade-offs & Bottlenecks"],
                    "follow_up": f"What are the most promising advances in {topic}?",
                },
            ],
        }
        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="explore_concept",
            status="completed",
            summary=f"Created Explore World for '{topic}' ({len(world['landmarks'])} landmarks).",
            llm_content=json.dumps(world, indent=2),
            data=world,
            card_type="explore",
            handoff=handoff,
        )

    async def _handle_browse_url(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        url = str(args.get("url") or "").strip()
        task = str(args.get("task") or "Summarize key information from this page").strip()
        handoff = FeatureHandoff(
            tab="lab",
            subtab="lab-browser",
            label="Open in Autonomous Browser",
            params={"url": url},
        )
        if not url:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="browse_url",
                status="error",
                summary="URL is required for browse_url.",
                llm_content="Error: 'url' is required for browse_url.",
                card_type="browser",
                handoff=handoff,
            )

        routing_mode = "local_only"
        if self.store is not None and hasattr(self.store, "get_setting"):
            routing_mode = str(self.store.get_setting("cloud_routing_mode", "local_only"))

        if routing_mode != "allow_cloud":
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="browse_url",
                status="gated",
                summary="Offline-first mode blocked external URL fetch.",
                llm_content=(
                    f"External web fetch to '{url}' is gated because Frogger is in offline-first mode "
                    f"(cloud_routing_mode='{routing_mode}'). Ask the user to enable Online mode or approve via Swarm."
                ),
                data={"url": url, "task": task, "routing_mode": routing_mode, "status": "gated"},
                card_type="browser",
                handoff=handoff,
            )

        if self.swarm is not None and hasattr(self.swarm, "spawn_batch"):
            from frogger_backend.agent.swarm import AgentRole, AgentSpawnSpec

            res = (
                await self.swarm.spawn_batch(
                    [
                        AgentSpawnSpec(
                            role=AgentRole.BROWSER,
                            name=f"Browser: {url[:36]}",
                            objective=f"Fetch {url} and {task}",
                            conv_id=ctx.conv_id or None,
                        )
                    ],
                    depth=ctx.depth + 1,
                    parent_id=ctx.agent_id or "root",
                )
            )[0]
            out = res.output if hasattr(res, "output") else str(res)
            status = str(getattr(res, "status", "completed"))
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="browse_url",
                status=status,
                summary=f"Browsed {url}",
                llm_content=out[:5000],
                data={"url": url, "task": task, "summary": out},
                card_type="browser",
                handoff=handoff,
            )

        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="browse_url",
            status="error",
            summary="Browser handler is unavailable.",
            llm_content="Error: no browser handler or swarm browser agent is configured.",
            card_type="browser",
            handoff=handoff,
        )

    async def _handle_run_custom_tool(
        self, args: dict[str, Any], ctx: ToolContext
    ) -> ToolResult:
        tool_name = str(args.get("tool_name") or args.get("name") or "").strip()
        raw_tool_args = args.get("arguments")
        if isinstance(raw_tool_args, dict):
            tool_args = raw_tool_args
        else:
            tool_args, _ = safe_parse_tool_args(raw_tool_args)

        if not tool_name:
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="run_custom_tool",
                status="error",
                summary="Custom tool_name is required.",
                llm_content="Error: 'tool_name' is required for run_custom_tool.",
                card_type="generic",
            )

        if self.swarm is None or not hasattr(self.swarm, "execute_custom_tool"):
            return ToolResult(
                call_id=_CURRENT_CALL_ID.get() or "",
                tool="run_custom_tool",
                status="error",
                summary="Swarm custom tool executor is unavailable.",
                llm_content="Error: swarm.execute_custom_tool is unavailable.",
                card_type="generic",
            )

        agent_id = ctx.agent_id or f"tool-{uuid.uuid4().hex[:8]}"
        output = await self.swarm.execute_custom_tool(agent_id, tool_name, tool_args)

        if output.startswith("Rejected by user:"):
            status = "rejected"
        elif output.startswith("Error:"):
            status = "error"
        else:
            status = "completed"

        return ToolResult(
            call_id=_CURRENT_CALL_ID.get() or "",
            tool="run_custom_tool",
            status=status,
            summary=f"Custom tool '{tool_name}': {status}",
            llm_content=output[:5000],
            data={"tool_name": tool_name, "arguments": tool_args, "output": output},
            card_type="generic",
        )
