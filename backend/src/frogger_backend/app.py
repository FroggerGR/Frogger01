import asyncio
import difflib
import inspect
import io
import json
import logging
import mimetypes
import os
import platform
import shutil
import subprocess
import time
import uuid
import zipfile
from contextlib import AsyncExitStack, asynccontextmanager
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urlparse

import httpx
from fastapi import (
    BackgroundTasks,
    Body,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from frogger_backend import __version__
from frogger_backend.agent.debate_engine import (
    ReasoningEffort,
    ThinkHardDebateEngine,
    resolve_effort_routing,
    review_worktree_diff_with_confidence,
)
from frogger_backend.agent.mago_studio import MagoProjectStore, MagoStudioService
from frogger_backend.agent.sandbox_tools import (
    FroggerShellTool,
    SandboxAppBuilder,
    cad_render,
    create_agent_worktree,
    game_scaffold,
    get_worktree_diff,
    office_export,
    render_motion_explainer,
)
from frogger_backend.agent.swarm import (
    AgentSpawnSpec,
    FroggerSwarmOrchestrator,
    resolve_repo_root,
)
from frogger_backend.api.routes_audio_overview import build_audio_overview_router
from frogger_backend.api.routes_mago import MagoRouterDeps, build_mago_router
from frogger_backend.api.routes_sites import build_sites_router
from frogger_backend.api.routes_systems import build_systems_router
from frogger_backend.api.routes_v4 import V4RouterDeps, build_v4_router
from frogger_backend.core.config import get_config, resolve_binary
from frogger_backend.core.events import EventBus
from frogger_backend.core.graph_memory import GraphMemoryStore
from frogger_backend.core.lan import (
    LAN_COOKIE_NAME,
    LanAccessManager,
    LanGateMiddleware,
    is_loopback_host,
)
from frogger_backend.core.logging import configure_logging
from frogger_backend.core.store import (
    DEFAULT_SYSTEM_PROMPT,
    LOCKED_COMPUTE_SETTINGS,
    FroggerStateStore,
    prepend_system_prompt,
)
from frogger_backend.core.system_advisor import (
    TARGET_PROFILES,
    analyze_host_models,
    resolve_preset_recommendations,
)
from frogger_backend.core.thermal import PowerThermalController as CorePowerThermalController
from frogger_backend.core.thermal import (
    read_all_thermals,
    read_system_memory_gb,
)
from frogger_backend.core.world_model import PersonalWorldModel
from frogger_backend.orchestrator.computer_tools import (
    VALID_COMPUTER_ACCESS_MODES,
    VisualBrowserManager,
    get_computer_access_mode,
    register_computer_tools,
)
from frogger_backend.orchestrator.deferred_daemon import DeferredTaskDaemon
from frogger_backend.orchestrator.mcp_bridge import McpBridge
from frogger_backend.orchestrator.model_lease import ModelLeaseManager
from frogger_backend.orchestrator.ota_updater import GitHubAndModelOtaUpdater
from frogger_backend.orchestrator.runners.diffusion import DiffusionRunner
from frogger_backend.orchestrator.runners.npu_accelerator import NpuAcceleratorRunner
from frogger_backend.orchestrator.runners.npu_audio import NpuAudioRunner
from frogger_backend.orchestrator.runners.npu_desktop_guard import get_preferred_llm_backend, npu_available
from frogger_backend.orchestrator.skill_loader import SkillRegistry
from frogger_backend.orchestrator.systems_tools import register_phase2_tools
from frogger_backend.orchestrator.tool_registry import (
    FeatureHandoff,
    ToolContext,
    ToolResult,
    UniversalToolRegistry,
    extract_fallback_tool_calls,
    safe_parse_tool_args,
)
from frogger_backend.schemas.mascot import FrogActivity, MascotStateEvent
from frogger_backend.voice.audio_overview import AudioOverviewBuilder
from frogger_backend.voice.call_session import NpuVoiceCallManager

PdfReader: Any
try:
    from pypdf import PdfReader as _PyPdfReader

    PdfReader = _PyPdfReader
except ImportError:
    PdfReader = None

logger = logging.getLogger("frogger.api")
if PdfReader is None:
    logger.warning("pypdf is not installed; PDF text extraction will use plain-text fallback.")

frogger_cfg = get_config()
configure_logging(frogger_cfg.log_level)

WEBAPP_DIR = frogger_cfg.webapp_dir
TLS_CA_CERT = frogger_cfg.tls_ca_cert
LLAMA_URL = frogger_cfg.llama_url


class StreamTagParser:
    """Stream-safe incremental parser for <think>, <artifact>, and <frogger_tool> tags.

    Handles tags split arbitrarily across SSE chunks without leaking partial tag prefixes
    or raw XML tool calls into the visible chat stream.
    """

    def __init__(self) -> None:
        self._buf: str = ""
        self._mode: str = "delta"  # delta | thinking | artifact | tool_call

    @staticmethod
    def _append_event(events: list[tuple[str, str]], kind: str, text: str) -> None:
        if not text:
            return
        if events and events[-1][0] == kind:
            events[-1] = (kind, events[-1][1] + text)
        else:
            events.append((kind, text))

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        if not chunk:
            return []
        self._buf += chunk
        events: list[tuple[str, str]] = []

        while self._buf:
            idx = self._buf.find("<")
            if idx == -1:
                self._append_event(events, self._mode, self._buf)
                self._buf = ""
                break
            if idx > 0:
                self._append_event(events, self._mode, self._buf[:idx])
                self._buf = self._buf[idx:]

            low = self._buf.lower()
            if self._mode == "delta":
                if low.startswith("<think>"):
                    self._buf = self._buf[7:]
                    self._mode = "thinking"
                    continue
                if low.startswith("<artifact>"):
                    self._buf = self._buf[10:]
                    self._mode = "artifact"
                    continue
                if low.startswith("<artifact "):
                    end = self._buf.find(">")
                    if end != -1:
                        self._buf = self._buf[end + 1 :]
                        self._mode = "artifact"
                        continue
                    if len(self._buf) < 256:
                        break
                if low.startswith("<frogger_tool>"):
                    self._buf = self._buf[14:]
                    self._mode = "tool_call"
                    continue
                if low.startswith("<frogger_tool "):
                    end = self._buf.find(">")
                    if end != -1:
                        self._buf = self._buf[end + 1 :]
                        self._mode = "tool_call"
                        continue
                    if len(self._buf) < 256:
                        break
                if (
                    "<think>".startswith(low)
                    or "<artifact>".startswith(low)
                    or "<artifact ".startswith(low)
                    or "<frogger_tool>".startswith(low)
                    or "<frogger_tool ".startswith(low)
                ):
                    break
                # Not a recognized opening tag
                self._append_event(events, "delta", "<")
                self._buf = self._buf[1:]
            elif self._mode == "thinking":
                if low.startswith("</think>"):
                    self._buf = self._buf[8:]
                    self._mode = "delta"
                    continue
                if "</think>".startswith(low):
                    break
                self._append_event(events, "thinking", "<")
                self._buf = self._buf[1:]
            elif self._mode == "tool_call":
                if low.startswith("</frogger_tool>"):
                    self._buf = self._buf[15:]
                    self._mode = "delta"
                    continue
                if "</frogger_tool>".startswith(low):
                    break
                self._append_event(events, "tool_call", "<")
                self._buf = self._buf[1:]
            else:  # artifact
                if low.startswith("</artifact>"):
                    self._buf = self._buf[11:]
                    self._mode = "delta"
                    continue
                if "</artifact>".startswith(low):
                    break
                self._append_event(events, "artifact", "<")
                self._buf = self._buf[1:]

        return events

    def flush(self) -> list[tuple[str, str]]:
        if not self._buf:
            return []
        rem = self._buf
        self._buf = ""
        return [(self._mode, rem)]


class _HTMLTextExtractor(HTMLParser):
    """Stdlib HTML-to-plain-text extractor that strips tags, scripts, and styles."""

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            self._skip_depth += 1
        elif t == "title":
            self._in_title = True
        elif t in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "header", "footer"):
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
        if data:
            self._chunks.append(data)

    def get_title(self) -> str:
        return " ".join("".join(self.title_parts).split()).strip()

    def get_text(self) -> str:
        raw = "".join(self._chunks)
        lines = [" ".join(ln.split()) for ln in raw.splitlines()]
        return "\n".join(ln for ln in lines if ln)


def _strip_html_to_text(raw_html: str) -> tuple[str, str]:
    parser = _HTMLTextExtractor()
    parser.feed(raw_html)
    parser.close()
    return parser.get_text(), parser.get_title()


def _call_store_updater(updater: Any, item_id: str, body: dict[str, Any]) -> Any:
    """Invoke a store update_* method whether it expects (id, patch_dict) or (id, **kwargs)."""
    sig = inspect.signature(updater)
    params = list(sig.parameters.values())
    if len(params) == 2 and params[1].name in ("patch", "updates", "data", "body"):
        return updater(item_id, body)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    if has_var_kw:
        return updater(item_id, **body)
    accepted = {p.name for p in params[1:]}
    filtered = {k: v for k, v in body.items() if k in accepted}
    return updater(item_id, **filtered)


def _call_search_memories(
    searcher: Any,
    query: str = "",
    conv_id: str = "",
    category: str | None = None,
    pinned: bool | None = None,
    limit: int = 12,
) -> list[dict[str, Any]]:
    sig = inspect.signature(searcher)
    accepted = set(sig.parameters.keys())
    kwargs: dict[str, Any] = {}
    if "query" in accepted:
        kwargs["query"] = query
    elif "q" in accepted:
        kwargs["q"] = query
    if "conv_id" in accepted:
        kwargs["conv_id"] = conv_id
    if "category" in accepted and category is not None:
        kwargs["category"] = category
    if "pinned" in accepted and pinned is not None:
        kwargs["pinned"] = pinned
    if "limit" in accepted:
        kwargs["limit"] = limit
    return searcher(**kwargs)


def _get_llm_target(use_cloud: bool = False, default_model: str = "qwen4-35b-a3b") -> tuple[str, dict[str, str], str, bool]:
    """Offline-first LLM router: always defaults to local llama-server unless user explicitly
    enabled 'allow_cloud', configured a provider URL + API key, and requested cloud routing."""
    s = store.get_all_settings()
    if (
        use_cloud
        and s.get("cloud_routing_mode") == "allow_cloud"
        and str(s.get("cloud_base_url", "")).strip()
        and str(s.get("cloud_api_key", "")).strip()
    ):
        base = str(s["cloud_base_url"]).strip().rstrip("/")
        if not base.endswith("/v1"):
            base = f"{base}/v1"
        headers = {"Authorization": f"Bearer {str(s['cloud_api_key']).strip()}"}
        model = str(s.get("cloud_model") or default_model).strip()
        return f"{base}/chat/completions", headers, model, True
    return f"{LLAMA_URL}/v1/chat/completions", {}, default_model, False


def _masked_settings() -> dict[str, Any]:
    s = dict(store.get_all_settings())
    raw_key = str(s.pop("cloud_api_key", "") or "")
    raw_hf = str(s.pop("hf_token", "") or "")
    mode = str(s.get("cloud_routing_mode", "local_only"))
    base_url = str(s.get("cloud_base_url", "") or "").strip()
    s["cloud_routing_mode"] = mode
    s["cloud_api_key_set"] = bool(raw_key)
    s["cloud_api_key_masked"] = f"••••{raw_key[-4:]}" if len(raw_key) >= 4 else ("••••" if raw_key else "")
    s["hf_token_set"] = bool(raw_hf)
    s["hf_token_masked"] = f"••••{raw_hf[-4:]}" if len(raw_hf) >= 4 else ("••••" if raw_hf else "")
    s["local_only"] = mode != "allow_cloud"
    s["cloud_enabled"] = bool(mode == "allow_cloud" and raw_key and base_url)
    s["system_prompt"] = store.get_system_prompt()
    s["default_system_prompt"] = DEFAULT_SYSTEM_PROMPT
    return s


def _system_prompt_payload() -> dict[str, Any]:
    current = store.get_system_prompt()
    return {
        "system_prompt": current,
        "default_system_prompt": DEFAULT_SYSTEM_PROMPT,
        "is_custom": current.strip() != DEFAULT_SYSTEM_PROMPT.strip(),
    }


event_bus = EventBus()
DATA_DIR = frogger_cfg.data_dir
DATA_DIR.mkdir(parents=True, exist_ok=True)
MODELS_DIR = frogger_cfg.models_dir
store = FroggerStateStore(db_path=frogger_cfg.db_path)
lan_manager = LanAccessManager(store=store, config=frogger_cfg)
lan_manager.set_runtime_endpoint(
    port=frogger_cfg.port,
    scheme="https" if (TLS_CA_CERT.is_file() and frogger_cfg.is_sbc) else "http",
)
_REPO_ROOT = resolve_repo_root()
ota_updater = GitHubAndModelOtaUpdater(
    repo_dir=_REPO_ROOT,
    manifest_path=frogger_cfg.manifest_path,
    event_bus=event_bus,
    github_repo=os.environ.get("FROGGER_GITHUB_REPO", "FroggerGR/Frogger01"),
    models_dir=MODELS_DIR,
    hf_token_provider=lambda: str(store.get_setting("hf_token") or ""),
)
diffusion_runner = DiffusionRunner(
    sd_binary=resolve_binary("sd-cli", "/usr/local/bin/sd-cli", frogger_cfg.bin_dir),
    flux_model=MODELS_DIR / "active" / "image.bin",
    flux_vae=MODELS_DIR / "diffusion" / "ae.safetensors",
    flux_t5=MODELS_DIR / "diffusion" / "t5xxl_fp16.safetensors",
    wan_model=MODELS_DIR / "active" / "video_high.bin",
    wan_vae=MODELS_DIR / "video" / "wan_2.1_vae.safetensors",
    out_dir=frogger_cfg.media_dir,
)
npu_runner = NpuAudioRunner(
    whisper_bin=resolve_binary("whisper-cli", "/usr/local/bin/whisper-cli", frogger_cfg.bin_dir),
    whisper_model=MODELS_DIR / "npu" / "moonshine" / "ggml-base.en.bin",
    piper_bin=resolve_binary("piper", "/usr/local/bin/piper", frogger_cfg.bin_dir),
    piper_voice=MODELS_DIR / "npu" / "kokoro" / "en_US-lessac-medium.onnx",
    out_dir=frogger_cfg.media_dir / "voice",
)
app_builder = SandboxAppBuilder()
shell_tool = FroggerShellTool()
model_lease = ModelLeaseManager(event_bus=event_bus, llama_url=LLAMA_URL)
_conv_active_streams: dict[str, dict[str, Any]] = {}
_conv_locks: dict[str, asyncio.Lock] = {}


def _get_conv_lock(conv_id: str) -> asyncio.Lock:
    lock = _conv_locks.get(conv_id)
    if lock is None:
        lock = asyncio.Lock()
        _conv_locks[conv_id] = lock
    return lock


_llm_http: httpx.AsyncClient | None = None
_external_http: httpx.AsyncClient | None = None

_LOCKED_POWER_PROFILE = "turbo_oc"


def _get_llm_http() -> httpx.AsyncClient:
    global _llm_http
    if _llm_http is None or _llm_http.is_closed:
        _llm_http = httpx.AsyncClient(
            timeout=240.0,
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
        )
    return _llm_http


def _get_external_http() -> httpx.AsyncClient:
    global _external_http
    if _external_http is None or _external_http.is_closed:
        _external_http = httpx.AsyncClient(
            timeout=20.0,
            follow_redirects=True,
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
        )
    return _external_http


power_controller = CorePowerThermalController(
    config=frogger_cfg,
    store=store,
    swarm_orchestrator=None,
)

world_model = PersonalWorldModel(db_path=DATA_DIR / "world_model.db")
world_model.ensure_initial_seed()

graph_memory = GraphMemoryStore(db_path=DATA_DIR / "graph_memory.db")
try:
    graph_memory.sync_from_world_model(world_model)
except Exception as _sync_exc:
    logger.warning("Initial graph_memory sync skipped: %s", _sync_exc)

npu_accelerator = NpuAcceleratorRunner(model_dir=MODELS_DIR / "npu" / "verifier")


async def _phase2_llm_call(
    system_or_messages: str | list[dict[str, Any]],
    user_prompt: str | None = None,
    max_tokens: int = 768,
    enable_thinking: bool = True,
    **kwargs: Any,
) -> str:
    """Local-first LLM helper for Think Hard Debate and Overnight Scene Script generation."""
    if isinstance(system_or_messages, list):
        messages = system_or_messages
    else:
        messages = [
            {"role": "system", "content": str(system_or_messages)},
            {"role": "user", "content": str(user_prompt or "")},
        ]
    client = _get_llm_http()
    payload: dict[str, Any] = {
        "messages": messages,
        "temperature": float(kwargs.get("temperature", 0.35)),
        "max_tokens": int(kwargs.get("max_tokens", max_tokens)),
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": bool(enable_thinking)},
    }
    try:
        resp = await client.post(f"{LLAMA_URL}/v1/chat/completions", json=payload, timeout=90.0)
        if resp.status_code == 200:
            data = resp.json()
            choices = data.get("choices") or []
            if choices:
                return str(choices[0].get("message", {}).get("content") or "")
    except Exception as exc:
        logger.debug("Phase 2 local LLM call fallback (llama-server offline): %s", exc)
    last_user = str(user_prompt or "")[:240]
    if not last_user:
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user = str(m.get("content") or "")[:240]
                break
    return f"[Offline local synthesis] Structured analysis prepared for: {last_user}"


async def _phase2_video_render(scene: dict[str, Any]) -> dict[str, Any]:
    """Render a single storyboard scene via the local DiffusionRunner video pipeline."""
    prompt = str(scene.get("prompt") or scene.get("visual_prompt") or scene.get("title") or "ambient scene")
    seconds = int(scene.get("duration_sec") or 4)
    res = await diffusion_runner.generate_video(prompt=prompt, duration_sec=seconds)
    if isinstance(res, dict):
        return res
    return {"video_path": str(res), "prompt": prompt}


debate_engine = ThinkHardDebateEngine(
    _phase2_llm_call,
    npu_verifier=npu_accelerator,
    thermal_temp_fn=lambda: power_controller.current_temp_c,
)

deferred_daemon = DeferredTaskDaemon(
    db_path=DATA_DIR / "deferred_jobs.db",
    llm_call_fn=_phase2_llm_call,
    video_render_fn=_phase2_video_render,
    world_model=world_model,
    world_reflection_fn=world_model.run_reflection_pass,
    model_lease=model_lease,
    thermal_check_fn=power_controller.is_safe_for_background,
    event_bus=event_bus,
    poll_interval_sec=frogger_cfg.overnight.poll_interval_seconds,
)


def get_available_models() -> list[dict[str, Any]]:
    """Return unified catalog of manifest models, /data/models/active/*.bin symlinks, and configured cloud model."""
    catalog: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    by_id: dict[str, dict[str, Any]] = {}
    by_role: dict[str, dict[str, Any]] = {}
    by_path: dict[str, dict[str, Any]] = {}

    inventory = ota_updater.get_inventory()
    stored_profile = str(store.get_setting("advisor_target_profile") or "auto").strip() or "auto"
    active_llm_id = str(store.get_setting("active_llm_model") or "").strip()
    mobile_edge_id = str(store.get_setting("mobile_edge_model") or "").strip()
    advisor = analyze_host_models(inventory, profile=stored_profile, models_dir=MODELS_DIR)
    scored_by_id = {str(m.get("id")): m for m in advisor.get("scored_models", []) if m.get("id")}

    for item in inventory:
        mid = str(item.get("id") or "").strip()
        advice = scored_by_id.get(mid, {})
        entry: dict[str, Any] = {
            **item,
            "route": "local",
            "source": "manifest",
            "active": bool(active_llm_id and mid == active_llm_id),
            "selected_desktop": bool(active_llm_id and mid == active_llm_id),
            "selected_mobile": bool(mobile_edge_id and mid == mobile_edge_id),
            "fit_tier": advice.get("fit_tier"),
            "fit_label": advice.get("fit_label"),
            "fit_score": advice.get("fit_score"),
            "fit_note": advice.get("fit_note"),
            "recommended_args": advice.get("recommended_args"),
            "recommended_cli": advice.get("recommended_cli"),
            "gate_status": advice.get("gate_status"),
            "gate_reason": advice.get("gate_reason"),
            "download_locked": bool(advice.get("download_locked", False)),
            "hf_gated": bool(item.get("hf_gated") or advice.get("hf_gated")),
            "paired_assets": item.get("paired_assets") or advice.get("paired_assets") or [],
            "effective_runtime_backend": advice.get("effective_runtime_backend"),
            "tier": advice.get("tier") or item.get("tier"),
        }
        if mid:
            seen_ids.add(mid)
            by_id[mid] = entry
        role = str(entry.get("role") or "").strip()
        if role and role not in by_role:
            by_role[role] = entry
        tdir = entry.get("resolved_target_dir") or entry.get("target_dir")
        fname = entry.get("filename")
        if tdir and fname:
            try:
                by_path[str((Path(tdir) / fname).resolve())] = entry
            except Exception:
                pass
        catalog.append(entry)

    active_dir = MODELS_DIR / "active"
    if active_dir.is_dir():
        for bin_path in sorted(active_dir.glob("*.bin")):
            try:
                resolved = bin_path.resolve()
                exists = bin_path.exists()
                size_bytes = resolved.stat().st_size if resolved.is_file() else 0
            except Exception:
                resolved = bin_path
                exists = False
                size_bytes = 0
            role = bin_path.stem
            matched = by_path.get(str(resolved)) or by_role.get(role)
            if matched is not None:
                matched["active"] = True
                if exists:
                    matched["installed"] = True
                if size_bytes and not matched.get("size_bytes"):
                    matched["size_bytes"] = size_bytes
                matched["active_path"] = str(bin_path)
            else:
                cand_id = resolved.stem if resolved.stem and resolved.stem not in seen_ids else f"active-{role}"
                if cand_id in seen_ids:
                    cand_id = f"active-{role}"
                seen_ids.add(cand_id)
                catalog.append(
                    {
                        "id": cand_id,
                        "name": f"{resolved.name or bin_path.name} (active {role})",
                        "role": role,
                        "route": "local",
                        "installed": exists,
                        "active": True,
                        "size_bytes": size_bytes,
                        "source": "active_dir",
                        "active_path": str(bin_path),
                    }
                )
        # Also honor JSON pointer files written on platforms without symlink permissions (e.g. Windows)
        for ptr_path in sorted(active_dir.glob("*.json")):
            try:
                ptr = json.loads(ptr_path.read_text(encoding="utf-8"))
                target = Path(str(ptr.get("path") or ""))
                role = str(ptr.get("role") or ptr_path.stem)
                ptr_mid = str(ptr.get("model_id") or "").strip()
                resolved_ptr = str(target.resolve()) if target.exists() else ""
                matched = (
                    (by_path.get(resolved_ptr) if resolved_ptr else None)
                    or (by_id.get(ptr_mid) if ptr_mid else None)
                    or by_role.get(role)
                )
                if matched is not None and target.is_file():
                    matched["active"] = True
                    matched["installed"] = True
                    matched["size_bytes"] = target.stat().st_size
                    matched["active_path"] = str(target)
            except Exception:
                continue

    s = store.get_all_settings()
    if (
        s.get("cloud_routing_mode") == "allow_cloud"
        and str(s.get("cloud_base_url", "")).strip()
        and str(s.get("cloud_api_key", "")).strip()
    ):
        cloud_model = str(s.get("cloud_model") or "cloud-default").strip()
        cloud_provider = str(s.get("cloud_provider") or "cloud").strip()
        if cloud_model and cloud_model not in seen_ids:
            seen_ids.add(cloud_model)
            catalog.append(
                {
                    "id": cloud_model,
                    "name": f"{cloud_model} ({cloud_provider} cloud)",
                    "role": "llm",
                    "route": "cloud",
                    "provider": cloud_provider,
                    "installed": True,
                    "active": True,
                    "source": "cloud_config",
                }
            )

    return catalog


swarm_orchestrator = FroggerSwarmOrchestrator(
    event_bus=event_bus,
    llama_url=LLAMA_URL,
    diffusion_runner=diffusion_runner,
    npu_runner=npu_runner,
    app_builder=app_builder,
    shell_tool=shell_tool,
    state_store=store,
    min_tokens_per_sec=8.0,
    llm_router=_get_llm_target,
    model_catalog_fn=get_available_models,
    model_lease=model_lease,
    llm_http=_get_llm_http(),
    external_http=_get_external_http(),
)
skill_registry = SkillRegistry(DATA_DIR / "skills")
skill_registry.scan()
swarm_orchestrator.set_skill_registry(skill_registry)
visual_browser_mgr = VisualBrowserManager(
    event_bus=event_bus,
    state_dir=DATA_DIR / "browser",
)
audio_overview_builder = AudioOverviewBuilder(
    llama_url=LLAMA_URL,
    out_dir=frogger_cfg.media_dir / "overviews",
)
mago_project_store = MagoProjectStore(data_dir=DATA_DIR)
mago_studio_service = MagoStudioService(
    store=mago_project_store,
    data_dir=DATA_DIR,
    event_bus=event_bus,
)
voice_call_manager = NpuVoiceCallManager(
    event_bus=event_bus,
    llama_url=LLAMA_URL,
    swarm_orchestrator=swarm_orchestrator,
    moonshine_model_dir=MODELS_DIR / "npu" / "moonshine",
    kokoro_model_dir=MODELS_DIR / "npu" / "kokoro",
    fallback_npu_runner=npu_runner,
    state_store=store,
    llm_router=_get_llm_target,
    llm_http=_get_llm_http(),
    overviews_dir=frogger_cfg.media_dir / "overviews",
)
tool_registry = UniversalToolRegistry(
    store=store,
    event_bus=event_bus,
    swarm=swarm_orchestrator,
    diffusion_runner=diffusion_runner,
    npu_runner=npu_runner,
    app_builder=app_builder,
    shell_tool=shell_tool,
    model_lease=model_lease,
    llm_router=_get_llm_target,
    model_catalog_fn=get_available_models,
)
mcp_bridge = McpBridge(
    data_dir=DATA_DIR,
    tool_registry=tool_registry,
    skill_registry=skill_registry,
    deferred_daemon=deferred_daemon,
    event_bus=event_bus,
)
swarm_orchestrator.set_tool_registry(tool_registry)
voice_call_manager.set_tool_registry(tool_registry)


def _safe_args_dict(raw_args: Any) -> dict[str, Any]:
    parsed, _err = safe_parse_tool_args(raw_args)
    return parsed if isinstance(parsed, dict) else {}


def _tool_result_to_llm_text(res: Any) -> str:
    llm_c = getattr(res, "llm_content", None)
    if isinstance(llm_c, str) and llm_c:
        return llm_c
    if hasattr(res, "to_event_dict") and callable(res.to_event_dict):
        return json.dumps(res.to_event_dict(), default=str)
    if isinstance(res, (dict, list)):
        return json.dumps(res, default=str)
    return str(res)


def _collect_expanded_names(tool_res: Any, expanded_tools: set[str]) -> None:
    res_data = getattr(tool_res, "data", None)
    if not isinstance(res_data, dict):
        return
    for key in ("expanded", "discovered", "tools"):
        extra = res_data.get(key)
        if isinstance(extra, list):
            for item in extra:
                if isinstance(item, str) and item.strip():
                    expanded_tools.add(item.strip())
                elif isinstance(item, dict) and item.get("name"):
                    expanded_tools.add(str(item["name"]).strip())


def _normalize_fallback_calls(raw_text: str) -> list[dict[str, Any]]:
    _cleaned, items = extract_fallback_tool_calls(raw_text)
    if not isinstance(items, list):
        return []
    calls: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        name = str(getattr(item, "name", "") or "").strip()
        if not name:
            continue
        raw_args = getattr(item, "arguments", {})
        args_dict = raw_args if isinstance(raw_args, dict) else _safe_args_dict(raw_args)
        cid = str(getattr(item, "call_id", None) or f"fb_call_{idx}_{uuid.uuid4().hex[:6]}")
        calls.append(
            {
                "id": cid,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args_dict)},
                "_parsed_args": args_dict,
            }
        )
    return calls


def _make_feature_handoff(
    feature: str,
    title: str,
    payload: dict[str, Any] | None = None,
    url: str = "",
    subtab: str | None = None,
) -> FeatureHandoff:
    params_dict: dict[str, Any] = dict(payload) if isinstance(payload, dict) else {}
    if url and "url" not in params_dict:
        params_dict["url"] = url
    return FeatureHandoff(
        tab=feature,
        subtab=subtab,
        label=title,
        auto_switch=False,
        params=params_dict,
    )


def _make_tool_result(
    name: str,
    summary: str,
    data: Any = None,
    status: str = "completed",
    ok: bool = True,
    artifacts: list[str] | None = None,
    handoff: FeatureHandoff | None = None,
    error: str | None = None,
    card_type: str = "generic",
) -> ToolResult:
    norm_status = "error" if (not ok or error) else ("ok" if status == "completed" else status)
    data_dict = data if isinstance(data, dict) else ({"result": data} if data is not None else {})
    if error and "error" not in data_dict:
        data_dict["error"] = error
    llm_body = summary
    if data_dict:
        try:
            llm_body = f"{summary}\n{json.dumps(data_dict, default=str)[:1800]}"
        except Exception:
            llm_body = summary
    art_list: list[dict[str, Any]] = [
        a if isinstance(a, dict) else {"url": str(a)} for a in (artifacts or [])
    ]
    return ToolResult(
        call_id="",
        tool=name,
        status=norm_status,
        summary=summary,
        llm_content=llm_body,
        data=data_dict,
        card_type=card_type,
        handoff=handoff,
        artifacts=art_list,
    )


def _compute_files_diff(prev_files: dict[str, str], new_files: dict[str, str]) -> str:
    """Compute a unified diff comparing previous and new sandbox app files (index.html first)."""
    all_keys = sorted(set(prev_files.keys()) | set(new_files.keys()))
    if "index.html" in all_keys:
        all_keys.remove("index.html")
        all_keys.insert(0, "index.html")
    diffs: list[str] = []
    for fname in all_keys:
        old_text = str(prev_files.get(fname, ""))
        new_text = str(new_files.get(fname, ""))
        if old_text == new_text:
            continue
        lines = list(
            difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile=f"a/{fname}",
                tofile=f"b/{fname}",
            )
        )
        if lines:
            diffs.append("".join(lines))
    return "\n".join(diffs)


def _parse_trigger_config(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return {}


def _match_keyword_workflows(text: str) -> list[dict[str, Any]]:
    needle_src = (text or "").strip().lower()
    if not needle_src:
        return []
    matched: list[dict[str, Any]] = []
    for wf in store.list_workflows():
        if not wf.get("enabled", 1):
            continue
        if str(wf.get("trigger_type") or "").strip().lower() != "keyword":
            continue
        cfg = _parse_trigger_config(wf.get("trigger_config"))
        raw_kws = cfg.get("keywords")
        keywords: list[str] = []
        if isinstance(raw_kws, list):
            keywords = [str(k).strip().lower() for k in raw_kws if str(k).strip()]
        elif isinstance(raw_kws, str):
            keywords = [k.strip().lower() for k in raw_kws.split(",") if k.strip()]
        single_kw = str(cfg.get("keyword") or "").strip().lower()
        if single_kw and single_kw not in keywords:
            keywords.append(single_kw)
        hit = next((kw for kw in keywords if kw in needle_src), None)
        if hit:
            matched.append({**wf, "matched_keyword": hit})
    return matched


def _render_workflow_template(val: Any, prev_out: str, trigger_context: str) -> Any:
    if isinstance(val, str):
        out = val
        if prev_out:
            out = out.replace("{{prev.output}}", prev_out)
        if trigger_context:
            out = out.replace("{{trigger.text}}", trigger_context)
        return out
    if isinstance(val, dict):
        return {k: _render_workflow_template(v, prev_out, trigger_context) for k, v in val.items()}
    if isinstance(val, list):
        return [_render_workflow_template(v, prev_out, trigger_context) for v in val]
    return val


async def _run_workflow_step(
    wf_id: str,
    raw_step: dict[str, Any],
    prev_out: str,
    trigger_context: str,
) -> tuple[dict[str, Any], str]:
    s_copy = dict(raw_step)
    if s_copy.get("tool"):
        tool_name = str(s_copy["tool"]).strip()
        raw_args = s_copy.get("args") if "args" in s_copy else s_copy.get("arguments", {})
        rendered_args = _render_workflow_template(
            raw_args if isinstance(raw_args, dict) else {},
            prev_out,
            trigger_context,
        )
        call_id = f"wf_{wf_id}_{uuid.uuid4().hex[:6]}"
        ctx = ToolContext(
            surface="workflow",
            conv_id="",
            use_cloud=bool(s_copy.get("use_cloud", False)),
            emit=None,
        )
        tool_res = await tool_registry.execute(call_id, tool_name, rendered_args, ctx)
        ev_dict = (
            tool_res.to_event_dict()
            if hasattr(tool_res, "to_event_dict") and callable(tool_res.to_event_dict)
            else {"call_id": call_id, "tool": tool_name, "output": str(tool_res)}
        )
        step_out = str(
            getattr(tool_res, "output", None)
            or getattr(tool_res, "summary", None)
            or _tool_result_to_llm_text(tool_res)
        )
        return ev_dict, step_out

    if isinstance(s_copy.get("objective"), str):
        if prev_out:
            s_copy["objective"] = s_copy["objective"].replace("{{prev.output}}", prev_out)
        if trigger_context:
            s_copy["objective"] = s_copy["objective"].replace("{{trigger.text}}", trigger_context)
    step_res = (await swarm_orchestrator.spawn_batch([AgentSpawnSpec(**s_copy)]))[0]
    return step_res.model_dump(), (step_res.output or "")


async def _execute_workflow(wf: dict[str, Any], trigger_context: str = "") -> dict[str, Any]:
    wf_id = str(wf["id"])
    raw_specs = wf.get("agent_specs", [])
    mode = wf.get("execution_mode") or "sequential"
    store.mark_workflow_run(wf_id)
    dumped: list[dict[str, Any]] = []
    if mode == "sequential" and len(raw_specs) > 1:
        prev_out = trigger_context
        for raw_s in raw_specs:
            step_dump, prev_out = await _run_workflow_step(wf_id, raw_s, prev_out, trigger_context)
            dumped.append(step_dump)
    else:
        has_tool_steps = any(isinstance(s, dict) and s.get("tool") for s in raw_specs)
        if has_tool_steps:
            step_pairs = await asyncio.gather(
                *(_run_workflow_step(wf_id, raw_s, "", trigger_context) for raw_s in raw_specs)
            )
            dumped = [pair[0] for pair in step_pairs]
        else:
            specs = []
            for raw_s in raw_specs:
                s_copy = dict(raw_s)
                if trigger_context and isinstance(s_copy.get("objective"), str):
                    s_copy["objective"] = s_copy["objective"].replace("{{trigger.text}}", trigger_context)
                specs.append(AgentSpawnSpec(**s_copy))
            results = await swarm_orchestrator.spawn_batch(specs) if specs else []
            dumped = [r.model_dump() for r in results]
    payload = {
        "workflow_id": wf_id,
        "name": wf.get("name", ""),
        "status": "completed",
        "mode": mode,
        "results": dumped,
    }
    await event_bus.publish("workflow_run", payload)
    return payload


async def _periodic_workflow_scheduler() -> None:
    while True:
        try:
            await asyncio.sleep(30)
            now = time.time()
            for wf in store.list_workflows():
                if not wf.get("enabled", 1):
                    continue
                if str(wf.get("trigger_type") or "").strip().lower() != "interval":
                    continue
                cfg = _parse_trigger_config(wf.get("trigger_config"))
                try:
                    interval_sec = max(30.0, float(cfg.get("interval_sec") or 3600))
                except (TypeError, ValueError):
                    interval_sec = 3600.0
                last_run = float(wf.get("last_run") or 0.0)
                if (now - last_run) >= interval_sec:
                    try:
                        await _execute_workflow(wf)
                    except Exception as exc:
                        logger.warning("Scheduled workflow '%s' (%s) failed: %s", wf.get("name"), wf.get("id"), exc)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Workflow scheduler tick error: %s", exc)


async def _periodic_github_poll() -> None:
    while True:
        try:
            await ota_updater.check_github_updates()
        except Exception:
            pass
        await asyncio.sleep(1800)


async def _thermal_watchdog_loop() -> None:
    while True:
        try:
            state, changed = await asyncio.to_thread(power_controller.poll_thermals)
            if changed:
                await event_bus.publish(
                    "thermal_state",
                    {
                        "thermal_state": state,
                        "temp_c": power_controller.last_temp_c,
                        "power_profile": power_controller.get_power_profile(),
                    },
                )
            await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.debug("Thermal watchdog tick error: %s", exc)
            await asyncio.sleep(5.0)


_managed_llama_proc: subprocess.Popen[bytes] | None = None


def _find_installed_gguf() -> Path | None:
    ptr = MODELS_DIR / "active" / "llm.json"
    if ptr.is_file():
        try:
            p = Path(json.loads(ptr.read_text(encoding="utf-8")).get("path", ""))
            if p.is_file():
                return p
        except Exception:
            pass
    for sub in ("llm", "mobile"):
        d = MODELS_DIR / sub
        if d.is_dir():
            for f in sorted(d.glob("*.gguf")):
                if f.is_file() and f.stat().st_size > 1024 * 1024:
                    return f
    return None


async def _ensure_local_llama_running(model_path: Path | None = None) -> None:
    """Start local llama-server if unreachable and a GGUF model is installed (downloading runtime if needed)."""
    global _managed_llama_proc
    if _managed_llama_proc is not None and _managed_llama_proc.poll() is None:
        return
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            r = await client.get(f"{LLAMA_URL}/health")
            if r.status_code == 200:
                return
    except Exception:
        pass

    gguf = model_path if (model_path and model_path.is_file()) else _find_installed_gguf()
    if gguf is None:
        return

    bin_dir = frogger_cfg.bin_dir or (DATA_DIR / "bin")
    llama_exe = await ota_updater.ensure_llama_server_binary(bin_dir)
    if llama_exe is None or not llama_exe.is_file():
        return

    parsed = urlparse(LLAMA_URL)
    llama_port = str(parsed.port or 8080)
    cmd = [
        str(llama_exe),
        "-m",
        str(gguf),
        "--host",
        "127.0.0.1",
        "--port",
        llama_port,
        "-c",
        "16384",
        "-np",
        "2",
        "--no-warmup",
        "--jinja",
    ]
    try:
        _managed_llama_proc = subprocess.Popen(
            cmd,
            cwd=str(llama_exe.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        logger.info("Started managed llama-server on port %s with %s", llama_port, gguf.name)
    except Exception as exc:
        logger.warning("Failed to launch managed llama-server: %s", exc)


async def _run_initial_model_sync() -> None:
    """Auto-download the host's best-fit model(s) and ensure llama-server is running on startup."""
    def _on_model_ready(item: dict[str, Any]) -> None:
        if item.get("role") == "llm" and not str(store.get_setting("active_llm_model") or "").strip():
            store.set_setting("active_llm_model", str(item["id"]))

    try:
        await _ensure_local_llama_running()
        await ota_updater.initial_boot_sync(on_model_ready=_on_model_ready)
        await _ensure_local_llama_running()
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Initial host model sync error: %s", exc)


@asynccontextmanager
async def lifespan(_: FastAPI):
    llm_client = _get_llm_http()
    ext_client = _get_external_http()
    swarm_orchestrator.set_http_clients(llm_client, ext_client)
    voice_call_manager.set_http_client(llm_client)
    power_controller.set_swarm_orchestrator(swarm_orchestrator) if hasattr(power_controller, 'set_swarm_orchestrator') else setattr(power_controller, '_swarm', swarm_orchestrator)
    power_controller.poll_thermals()
    power_controller.apply_profile(_LOCKED_POWER_PROFILE, persist=True)
    await diffusion_runner.start()
    await npu_runner.start()
    await npu_accelerator.start()
    await deferred_daemon.start()
    try:
        await mcp_bridge.connect_all()
    except Exception as _mcp_exc:
        logger.debug("Initial MCP connect skipped: %s", _mcp_exc)
    if lan_manager.is_lan_enabled():
        lan_manager.start_mdns()
    poll_task = asyncio.create_task(_periodic_github_poll())
    workflow_task = asyncio.create_task(_periodic_workflow_scheduler())
    thermal_task = asyncio.create_task(_thermal_watchdog_loop())
    disable_auto_dl = os.environ.get("FROGGER_DISABLE_AUTO_DOWNLOAD", "").strip().lower() in {"1", "true", "yes"}
    boot_sync_task = None if disable_auto_dl else asyncio.create_task(_run_initial_model_sync())
    try:
        yield
    finally:
        if boot_sync_task is not None:
            boot_sync_task.cancel()
        if _managed_llama_proc is not None and _managed_llama_proc.poll() is None:
            _managed_llama_proc.terminate()
        poll_task.cancel()
        workflow_task.cancel()
        thermal_task.cancel()
        await asyncio.gather(
            *(t for t in (boot_sync_task, poll_task, workflow_task, thermal_task) if t is not None),
            return_exceptions=True,
        )
        await mcp_bridge.shutdown()
        await visual_browser_mgr.close_all()
        await tool_registry.shutdown()
        await shell_tool.reset_notebook_kernel()
        await voice_call_manager.shutdown()
        await swarm_orchestrator.shutdown()
        await diffusion_runner.stop()
        await deferred_daemon.stop()
        await npu_accelerator.stop()
        await npu_runner.stop()
        lan_manager.stop_mdns()
        if _llm_http is not None and not _llm_http.is_closed:
            await _llm_http.aclose()
        if _external_http is not None and not _external_http.is_closed:
            await _external_http.aclose()
        graph_memory.close()
        world_model.close()
        mago_project_store.close()
        store.close()


app = FastAPI(title="Frogger 1 Local AI Workstation", version=__version__, lifespan=lifespan)
app.add_middleware(LanGateMiddleware, lan_manager=lan_manager)


@app.middleware("http")
async def _no_cache_ui_assets(request: Request, call_next: Any) -> Response:
    response = await call_next(request)
    path = request.url.path or "/"
    if path in ("/", "/index.html", "/manifest.webmanifest") or path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response


# --- TLS Cert & PWA Manifest ---
@app.get("/ca.crt", include_in_schema=False)
async def download_ca_cert() -> Response:
    if TLS_CA_CERT.is_file():
        return FileResponse(TLS_CA_CERT, media_type="application/x-x509-ca-cert", filename="frogger-ca.crt")
    return JSONResponse(
        status_code=404,
        content={"detail": "Local CA certificate is not configured on this host (desktop HTTP mode active)."},
    )


@app.get("/manifest.webmanifest", include_in_schema=False)
async def pwa_manifest() -> JSONResponse:
    return JSONResponse(
        content={
            "name": "Frogger 1",
            "short_name": "Frogger 1",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#0D1014",
            "theme_color": "#76FF03",
            "description": "Local AI Appliance, Multimodal Studio & Dynamic Agent Swarm",
        },
        media_type="application/manifest+json",
    )


# --- 1. Core Conversation & Streaming Chat API ---
class ChatStreamRequest(BaseModel):
    conv_id: str
    prompt: str = ""
    parent_id: str | None = None
    regenerate_msg_id: str | None = None
    mode: str = "chat"  # chat | think | deep_research | build
    effort: str = "balanced"  # low | balanced | high | deep_think
    image_ref: str | None = None
    use_cloud: bool = False
    canvas_context: dict[str, Any] | None = None
    project_id: str | None = None


@app.get("/api/v1/projects")
async def list_projects() -> list[dict[str, Any]]:
    return store.list_projects()


@app.post("/api/v1/projects")
async def create_project(body: dict[str, Any]) -> dict[str, Any]:
    name = str(body.get("name", "")).strip()
    if not name:
        raise HTTPException(400, "Project name required")
    return store.create_project(
        name=name,
        description=str(body.get("description", "")),
        system_prompt=str(body.get("system_prompt", "")),
        persona_id=str(body.get("persona_id", "")),
    )


@app.patch("/api/v1/projects/{project_id}")
async def patch_project(project_id: str, body: dict[str, Any]) -> dict[str, Any]:
    updated = store.update_project(
        project_id,
        name=body.get("name"),
        description=body.get("description"),
        system_prompt=body.get("system_prompt"),
        persona_id=body.get("persona_id"),
    )
    if not updated:
        raise HTTPException(404, "Project not found")
    return updated


@app.delete("/api/v1/projects/{project_id}")
async def delete_project(project_id: str) -> dict[str, str]:
    store.delete_project(project_id)
    return {"status": "deleted", "id": project_id}


@app.get("/api/v1/chats")
async def list_chats(
    q: str = "", profile_id: str = "default", project_id: str | None = None
) -> list[dict[str, Any]]:
    return store.list_conversations(query=q, profile_id=profile_id, project_id=project_id)


@app.post("/api/v1/chats")
async def create_chat(body: dict[str, Any]) -> dict[str, Any]:
    return store.create_conversation(
        title=body.get("title", "New Chat"),
        system_prompt=body.get("system_prompt", ""),
        model_id=body.get("model_id", "qwen4-35b-a3b"),
        temperature=float(body.get("temperature", 0.7)),
        knowledge_mode=body.get("knowledge_mode", "web_and_local"),
        reasoning_mode=body.get("reasoning_mode", "standard"),
        mtp_enabled=bool(body.get("mtp_enabled", True)),
        profile_id=body.get("profile_id", "default"),
        project_id=str(body.get("project_id", "")),
    )


@app.get("/api/v1/chats/{conv_id}")
async def get_chat(conv_id: str) -> dict[str, Any]:
    conv = store.get_conversation(conv_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    return conv


@app.patch("/api/v1/chats/{conv_id}")
async def patch_chat(conv_id: str, body: dict[str, Any]) -> dict[str, Any]:
    conv = store.update_conversation(conv_id, body)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    return conv


@app.delete("/api/v1/chats/{conv_id}")
async def delete_chat(conv_id: str) -> dict[str, str]:
    store.delete_conversation(conv_id)
    return {"status": "deleted"}


@app.post("/api/v1/messages/{msg_id}/reaction")
async def react_message(msg_id: str, body: dict[str, str]) -> dict[str, str]:
    store.set_message_reaction(msg_id, body.get("reaction", ""))
    return {"status": "ok"}


@app.patch("/api/v1/messages/{msg_id}")
async def edit_message(msg_id: str, body: dict[str, str]) -> dict[str, Any]:
    msg = store.update_message(msg_id, body.get("content", ""))
    if not msg:
        raise HTTPException(404, "Message not found")
    return msg


@app.post("/api/v1/chats/{conv_id}/branch")
async def branch_chat(conv_id: str, body: dict[str, Any]) -> dict[str, Any]:
    branched = store.branch_conversation(conv_id, up_to_msg_id=body.get("up_to_msg_id"))
    if not branched:
        raise HTTPException(404, "Conversation not found")
    return branched


@app.post("/api/v1/chats/{conv_id}/voice_transcript")
async def save_voice_transcript(conv_id: str, body: dict[str, Any]) -> dict[str, Any]:
    conv = store.get_conversation(conv_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    turns = body.get("turns") or []
    added = []
    for t in turns:
        role = "user" if t.get("role") == "user" else "assistant"
        text = str(t.get("text", "")).strip()
        if text:
            added.append(store.add_message(conv_id, role=role, content=f"[Voice Call] {text}"))
    return {"status": "saved", "count": len(added)}


@app.get("/api/v1/models")
async def list_available_models() -> dict[str, Any]:
    models = get_available_models()
    return {
        "models": models,
        "count": len(models),
        "cloud_enabled": any(m.get("route") == "cloud" for m in models),
    }


@app.post("/api/v1/chats/{conv_id}/steer")
async def steer_chat_turn(conv_id: str, body: dict[str, Any]) -> dict[str, Any]:
    note = str(body.get("note") or body.get("message") or "").strip()
    if not note:
        raise HTTPException(400, "Steering note required")
    steered_agents = await swarm_orchestrator.steer_all_active(note, conv_id=conv_id)
    stream_entry = _conv_active_streams.get(conv_id)
    queued_for_stream = False
    if stream_entry is not None:
        stream_entry.setdefault("steers", []).append(note)
        queued_for_stream = True
    payload = {
        "conv_id": conv_id,
        "note": note,
        "stream_active": stream_entry is not None,
        "queued_for_stream": queued_for_stream,
        "steered_agents": steered_agents,
        "ts": round(time.time(), 3),
    }
    await event_bus.publish("chat_steer", payload)
    return {"status": "ok", **payload}


@app.post("/api/v1/chat/stream")
async def stream_chat_turn(req: ChatStreamRequest):
    conv = store.get_conversation(req.conv_id)
    if not conv:
        conv = store.create_conversation(
            title=req.prompt[:42] or "New Chat",
            project_id=str(req.project_id or ""),
        )

    prompt_text = req.prompt
    if req.regenerate_msg_id:
        store.delete_messages_after(conv["id"], req.regenerate_msg_id, inclusive=True)
        conv = store.get_conversation(conv["id"]) or conv
        msgs = conv.get("messages", [])
        last_user = next((m for m in reversed(msgs) if m["role"] == "user"), None)
        if last_user:
            user_msg = last_user
            prompt_text = last_user["content"]
        else:
            user_msg = store.add_message(conv["id"], role="user", content=prompt_text, parent_id=req.parent_id)
    else:
        user_msg = store.add_message(
            conv["id"], role="user", content=prompt_text, parent_id=req.parent_id
        )
        if conv["title"] == "New Chat" and prompt_text.strip():
            store.update_conversation(conv["id"], {"title": prompt_text.strip()[:44]})

    # Offload RAG + memory lookups off the event loop
    citations = await asyncio.to_thread(store.search_knowledge, prompt_text, conv_id=conv["id"], limit=4)
    search_memories_fn = getattr(store, "search_memories", None)
    all_mems = await asyncio.to_thread(store.list_memories, conv_id=conv["id"])
    pinned_mems = sorted(
        [m for m in all_mems if m.get("pinned")],
        key=lambda m: str(m.get("id") or ""),
    )
    pinned_ids = {m.get("id") for m in pinned_mems if m.get("id")}
    if callable(search_memories_fn):
        raw_rel = await asyncio.to_thread(
            _call_search_memories, search_memories_fn, query=prompt_text, conv_id=conv["id"], limit=8
        )
        relevant_mems = [m for m in raw_rel if not m.get("id") or m.get("id") not in pinned_ids]
    else:
        relevant_mems = [m for m in all_mems if not m.get("pinned")][:6]

    settings_snap = store.get_all_settings()
    active_sys_prompt = store.get_system_prompt()
    # Keep messages[0] strictly static across turns for llama.cpp KV-cache prefix hits
    sys_parts = [active_sys_prompt]
    if settings_snap.get("compact_prompt_mode", True):
        sys_parts.append(
            "Output Density: Lead directly with the answer. Be concise, concrete, and high-signal without filler."
        )
    proj_id = str(conv.get("project_id") or req.project_id or "").strip()
    if proj_id:
        proj = store.get_project(proj_id)
        if proj and str(proj.get("system_prompt") or "").strip():
            sys_parts.append(f"Project Instructions ({proj['name']}):\n{proj['system_prompt'].strip()}")
    conv_sys = str(conv.get("system_prompt") or "").strip()
    if conv_sys and conv_sys != active_sys_prompt:
        sys_parts.append(conv_sys)
    elif not conv_sys:
        hw_label = "Orange Pi 6 Plus / CIX Sky1" if frogger_cfg.is_sbc else f"{platform.system()} ({platform.machine()})"
        sys_parts.append(f"You are running locally on Frogger 1 ({hw_label}).")
    if settings_snap.get("safe_filter"):
        sys_parts.append("Safe Content Filter is active: keep all generated responses respectful and family-safe.")
    if pinned_mems:
        sys_parts.append("Pinned User Memory:\n" + "\n".join(f"- {m['content']}" for m in pinned_mems[:12]))
    if conv.get("knowledge_mode") == "strict_docs":
        sys_parts.append("Strict Uploaded Docs mode is active: if the answer is not in retrieved docs, say so clearly.")

    rmode = conv.get("reasoning_mode", "standard")
    effort_enum = ReasoningEffort.from_str(getattr(req, "effort", "balanced"))
    effort_route = resolve_effort_routing(
        effort_enum,
        active_model=str(conv.get("model_id") or "qwen4-35b-a3b"),
        fast_model="qwen3.5-2b-abliterated",
    )
    eff_rmode = (
        "think_hard"
        if (req.mode == "think_hard" or rmode == "think_hard" or effort_enum in (ReasoningEffort.HIGH, ReasoningEffort.DEEP_THINK))
        else ("think" if (req.mode == "think" or rmode == "think") else ("low" if effort_enum == ReasoningEffort.LOW else "standard"))
    )
    if eff_rmode == "think_hard":
        sys_parts.append(
            "Think Hard (Chain-of-Draft): Inside <think>...</think>, sketch minimal key steps, "
            "check edge cases and constraints concisely, then give a crisp final answer."
        )
    elif eff_rmode == "think":
        sys_parts.append(
            "Chain-of-Draft: Inside <think>...</think>, keep reasoning ultra-concise (5 words max per step), "
            "then give your direct final answer."
        )
    if effort_route.get("debate_synthesize"):
        sys_parts.append(
            "Deep Think Mode: Evaluate 3 distinct angles, critique potential edge cases, and synthesize one verified answer."
        )

    matched_skills = skill_registry.match_for_prompt(prompt_text, max_skills=2)
    for sk in matched_skills:
        if sk.body_markdown:
            sys_parts.append(f"[Matched Skill Playbook: {sk.name}]\n{sk.body_markdown[:3000]}")

    matched_kw_workflows = _match_keyword_workflows(prompt_text)
    for mwf in matched_kw_workflows:
        asyncio.create_task(_execute_workflow(mwf, trigger_context=prompt_text))

    base_sys_prompt = "\n\n".join(sys_parts)

    def _compose_system_msg(xml_mode: bool) -> dict[str, str]:
        cap_prompt = tool_registry.system_capability_prompt("chat", fallback_xml_mode=xml_mode)
        combined = f"{base_sys_prompt}\n\n{cap_prompt}" if cap_prompt else base_sys_prompt
        return {"role": "system", "content": combined}

    # Build volatile per-turn context block attached to the current user message (preserves KV cache)
    turn_ctx_parts: list[str] = []
    if relevant_mems:
        turn_ctx_parts.append(
            "Relevant Memory:\n" + "\n".join(f"- {m['content']}" for m in relevant_mems[:6])
        )
    if citations:
        rag_lines: list[str] = []
        rag_chars = 0
        for i, c in enumerate(citations):
            entry = f"[{i+1}] {c['title']}: {str(c.get('snippet') or '').strip()}"
            if rag_chars + len(entry) > 2400:
                rem = 2400 - rag_chars
                if rem > 40:
                    rag_lines.append(entry[:rem].rstrip() + "…")
                break
            rag_lines.append(entry)
            rag_chars += len(entry) + 2
        if rag_lines:
            turn_ctx_parts.append(
                "Retrieved Knowledge (cite using [1], [2], etc.):\n" + "\n\n".join(rag_lines)
            )
    if req.canvas_context:
        c_mode = str(req.canvas_context.get("mode") or "").strip()
        c_title = str(
            req.canvas_context.get("title")
            or req.canvas_context.get("filename")
            or "Active Canvas"
        )
        c_lang = str(req.canvas_context.get("language") or c_mode or "").strip()
        c_body = str(req.canvas_context.get("content") or "")[:8000]
        if c_body:
            lang_tag = f" [{c_lang}]" if c_lang else ""
            turn_ctx_parts.append(f"Active Canvas ({c_title}{lang_tag}):\n```\n{c_body}\n```")

    if turn_ctx_parts:
        joined_turn_ctx = "\n\n".join(turn_ctx_parts)
        user_turn_content = f"<turn_context>\n{joined_turn_ctx}\n</turn_context>\n\n{prompt_text}"
    else:
        user_turn_content = prompt_text

    # Block eviction on chat history: keep up to 24 messages; drop oldest 8 as a chunk when >24
    raw_hist = list(conv.get("messages", []))
    if not req.regenerate_msg_id and raw_hist and raw_hist[-1].get("id") == user_msg["id"]:
        raw_hist = raw_hist[:-1]
    if len(raw_hist) > 24:
        drop_blocks = ((len(raw_hist) - 24) + 7) // 8
        raw_hist = raw_hist[drop_blocks * 8 :]

    history_msgs: list[dict[str, Any]] = [_compose_system_msg(False)]
    for m in raw_hist:
        history_msgs.append({"role": m["role"], "content": m["content"]})
    if req.regenerate_msg_id and len(history_msgs) > 1 and history_msgs[-1].get("role") == "user":
        history_msgs[-1]["content"] = user_turn_content
    else:
        history_msgs.append({"role": "user", "content": user_turn_content})

    conv_id = conv["id"]

    async def event_stream():
        async with _get_conv_lock(conv_id):
            stream_state: dict[str, Any] = {
                "conv_id": conv_id,
                "started_at": round(time.time(), 3),
                "steers": [],
            }
            _conv_active_streams[conv_id] = stream_state
            try:
                yield f"data: {json.dumps({'type': 'meta', 'conv_id': conv_id, 'user_msg': user_msg, 'citations': citations})}\n\n"
                full_text = ""
                thinking_text = ""
                artifact_text = ""
                executed_tool_results: list[dict[str, Any]] = []
                expanded_tools: set[str] = set()
                fallback_xml_mode = False

                llm_url, llm_headers, llm_model, is_cloud = _get_llm_target(
                    use_cloud=req.use_cloud,
                    default_model=conv.get("model_id", "qwen4-35b-a3b"),
                )
                try:
                    client = _get_llm_http()
                    prefix_cache_enabled = bool(settings_snap.get("prefix_cache_enabled", True))
                    llm_slot_fn = getattr(model_lease, "llm_slot", None)
                    max_rounds = 4
                    for round_idx in range(max_rounds):
                        if stream_state["steers"]:
                            round_steers = list(stream_state["steers"])
                            stream_state["steers"].clear()
                            history_msgs.append(
                                {"role": "user", "content": swarm_orchestrator._format_steer_block(round_steers)}
                            )
                            yield f"data: {json.dumps({'type': 'steer_consumed', 'conv_id': conv_id, 'notes': round_steers})}\n\n"

                        history_msgs[0] = _compose_system_msg(fallback_xml_mode)

                        round_visible_text = ""
                        raw_round_content = ""
                        tool_calls_acc: dict[int, dict[str, Any]] = {}
                        retried_without_tools = False

                        while True:
                            tag_parser = StreamTagParser()
                            round_visible_text = ""
                            raw_round_content = ""
                            tool_calls_acc = {}

                            req_body: dict[str, Any] = {
                                "model": llm_model,
                                "messages": history_msgs,
                                "temperature": conv.get("temperature", 0.7),
                                "stream": True,
                            }
                            if not is_cloud:
                                if prefix_cache_enabled:
                                    req_body["cache_prompt"] = True
                                if eff_rmode == "think_hard":
                                    req_body["chat_template_kwargs"] = {
                                        "enable_thinking": True,
                                        "thinking_budget_tokens": 3072,
                                    }
                                    req_body["max_tokens"] = 4096
                                elif eff_rmode == "think":
                                    req_body["chat_template_kwargs"] = {
                                        "enable_thinking": True,
                                        "thinking_budget_tokens": 1024,
                                    }
                                    req_body["max_tokens"] = 3072
                                else:
                                    req_body["chat_template_kwargs"] = {"enable_thinking": False}
                                    req_body["max_tokens"] = 2048
                            if not fallback_xml_mode:
                                tool_schemas = tool_registry.openai_schemas(
                                    "chat",
                                    include_deferred=is_cloud,
                                    expanded_names=expanded_tools,
                                )
                                if tool_schemas:
                                    req_body["tools"] = tool_schemas

                            async with AsyncExitStack() as stack:
                                if not is_cloud:
                                    if callable(llm_slot_fn):
                                        await stack.enter_async_context(llm_slot_fn())
                                    await stack.enter_async_context(
                                        swarm_orchestrator._gate.slot(is_cloud=False, priority=100)
                                    )
                                resp = await stack.enter_async_context(
                                    client.stream(
                                        "POST",
                                        llm_url,
                                        headers=llm_headers,
                                        json=req_body,
                                    )
                                )
                                if (
                                    resp.status_code in (400, 422)
                                    and not fallback_xml_mode
                                    and not retried_without_tools
                                    and "tools" in req_body
                                ):
                                    fallback_xml_mode = True
                                    retried_without_tools = True
                                    history_msgs[0] = _compose_system_msg(True)
                                    continue
                                resp.raise_for_status()
                                async for line in resp.aiter_lines():
                                    if not line.startswith("data: ") or line == "data: [DONE]":
                                        continue
                                    parsed_sse = json.loads(line[6:])
                                    choices = parsed_sse.get("choices") or []
                                    if not choices:
                                        continue
                                    delta_obj = choices[0].get("delta", {})
                                    for tc in delta_obj.get("tool_calls") or []:
                                        idx = tc.get("index", 0)
                                        entry = tool_calls_acc.setdefault(
                                            idx,
                                            {
                                                "id": tc.get("id") or f"call_{round_idx}_{idx}_{uuid.uuid4().hex[:6]}",
                                                "type": "function",
                                                "function": {"name": "", "arguments": ""},
                                            },
                                        )
                                        if tc.get("id"):
                                            entry["id"] = tc["id"]
                                        fn = tc.get("function") or {}
                                        if fn.get("name"):
                                            entry["function"]["name"] += fn["name"]
                                        if fn.get("arguments"):
                                            entry["function"]["arguments"] += fn["arguments"]
                                    rc_delta = delta_obj.get("reasoning_content") or ""
                                    if rc_delta:
                                        thinking_text += rc_delta
                                        yield f"data: {json.dumps({'type': 'thinking', 'delta': rc_delta})}\n\n"
                                    delta = delta_obj.get("content") or ""
                                    if not delta:
                                        continue
                                    raw_round_content += delta
                                    for kind, piece in tag_parser.feed(delta):
                                        if kind == "thinking":
                                            thinking_text += piece
                                            yield f"data: {json.dumps({'type': 'thinking', 'delta': piece})}\n\n"
                                        elif kind == "artifact":
                                            artifact_text += piece
                                            yield f"data: {json.dumps({'type': 'artifact', 'delta': piece})}\n\n"
                                        elif kind == "tool_call":
                                            # Never leak raw <frogger_tool> XML into visible chat deltas
                                            continue
                                        else:
                                            round_visible_text += piece
                                            full_text += piece
                                            yield f"data: {json.dumps({'type': 'delta', 'delta': piece})}\n\n"
                                for kind, piece in tag_parser.flush():
                                    if kind == "thinking":
                                        thinking_text += piece
                                        yield f"data: {json.dumps({'type': 'thinking', 'delta': piece})}\n\n"
                                    elif kind == "artifact":
                                        artifact_text += piece
                                        yield f"data: {json.dumps({'type': 'artifact', 'delta': piece})}\n\n"
                                    elif kind == "tool_call":
                                        continue
                                    else:
                                        round_visible_text += piece
                                        full_text += piece
                                        yield f"data: {json.dumps({'type': 'delta', 'delta': piece})}\n\n"
                            break

                        ordered_native_calls = [tool_calls_acc[k] for k in sorted(tool_calls_acc)]
                        used_native_calls = bool(ordered_native_calls)
                        round_calls: list[dict[str, Any]] = []
                        if ordered_native_calls:
                            for tc in ordered_native_calls:
                                fn_name = str((tc.get("function") or {}).get("name") or "").strip()
                                if not fn_name:
                                    continue
                                parsed_args = _safe_args_dict((tc.get("function") or {}).get("arguments"))
                                round_calls.append(
                                    {
                                        "id": tc["id"],
                                        "type": "function",
                                        "function": {
                                            "name": fn_name,
                                            "arguments": (tc.get("function") or {}).get("arguments") or "{}",
                                        },
                                        "_parsed_args": parsed_args,
                                    }
                                )
                        elif raw_round_content:
                            round_calls = _normalize_fallback_calls(raw_round_content)

                        if not round_calls:
                            break

                        if used_native_calls:
                            history_msgs.append(
                                {
                                    "role": "assistant",
                                    "content": round_visible_text or None,
                                    "tool_calls": [
                                        {
                                            "id": c["id"],
                                            "type": "function",
                                            "function": c["function"],
                                        }
                                        for c in round_calls
                                    ],
                                }
                            )
                        else:
                            history_msgs.append({"role": "assistant", "content": raw_round_content})

                        for call in round_calls:
                            tc_id = call["id"]
                            fn_name = call["function"]["name"]
                            parsed_args = call["_parsed_args"]

                            if stream_state["steers"]:
                                pre_tool_steers = list(stream_state["steers"])
                                stream_state["steers"].clear()
                                yield f"data: {json.dumps({'type': 'steer_consumed', 'conv_id': conv_id, 'notes': pre_tool_steers})}\n\n"
                                history_msgs.append(
                                    {"role": "user", "content": swarm_orchestrator._format_steer_block(pre_tool_steers)}
                                )

                            ev_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

                            async def _emit(event_or_type: Any, data: dict[str, Any] | None = None) -> None:
                                if isinstance(event_or_type, str):
                                    ev_obj = {"type": event_or_type, **(data or {})}
                                elif isinstance(event_or_type, dict):
                                    ev_obj = dict(event_or_type)
                                else:
                                    return
                                await ev_queue.put(ev_obj)

                            ctx = ToolContext(
                                surface="chat",
                                conv_id=conv_id,
                                project_id=proj_id,
                                parent_id=user_msg["id"],
                                use_cloud=is_cloud,
                                emit=_emit,
                            )

                            async def _run_tool_call() -> Any:
                                try:
                                    return await tool_registry.execute(
                                        tc_id,
                                        fn_name,
                                        parsed_args,
                                        ctx,
                                        expanded_names=expanded_tools,
                                    )
                                finally:
                                    await ev_queue.put(None)

                            tool_task = asyncio.create_task(_run_tool_call())
                            emitted_result = False
                            while True:
                                ev = await ev_queue.get()
                                if ev is None:
                                    break
                                ev_type = ev.get("type")
                                if ev_type == "tool_result":
                                    emitted_result = True
                                elif ev_type == "artifact" and ev.get("delta"):
                                    artifact_text += str(ev["delta"])
                                yield f"data: {json.dumps(ev, default=str)}\n\n"

                            tool_res = await tool_task
                            _collect_expanded_names(tool_res, expanded_tools)
                            ev_dict = (
                                tool_res.to_event_dict()
                                if hasattr(tool_res, "to_event_dict") and callable(tool_res.to_event_dict)
                                else {"call_id": tc_id, "name": fn_name, "output": str(tool_res)}
                            )
                            executed_tool_results.append(ev_dict)
                            if not emitted_result:
                                yield f"data: {json.dumps({'type': 'tool_result', **ev_dict}, default=str)}\n\n"

                            llm_tool_text = _tool_result_to_llm_text(tool_res)
                            if used_native_calls:
                                history_msgs.append(
                                    {
                                        "role": "tool",
                                        "tool_call_id": tc_id,
                                        "content": llm_tool_text,
                                    }
                                )
                            else:
                                history_msgs.append(
                                    {
                                        "role": "user",
                                        "content": f"[Tool Result: {fn_name}]\n{llm_tool_text}",
                                    }
                                )
                except asyncio.CancelledError:
                    if not full_text:
                        full_text = "[Generation stopped by user]"
                except Exception as exc:
                    fallback = f"[Offline / Local Engine Ready Notice: llama-server unreachable ({exc}). Connect weights or start frogger-llama.service.]"
                    full_text = fallback
                    yield f"data: {json.dumps({'type': 'delta', 'delta': fallback})}\n\n"

                if stream_state["steers"]:
                    remaining = list(stream_state["steers"])
                    stream_state["steers"].clear()
                    yield f"data: {json.dumps({'type': 'unconsumed_steers', 'conv_id': conv_id, 'notes': remaining})}\n\n"

                asst_msg = store.add_message(
                    conv_id,
                    role="assistant",
                    content=full_text,
                    parent_id=user_msg["id"],
                    thinking=thinking_text,
                    citations=citations,
                    artifacts=[artifact_text] if artifact_text.strip() else [],
                    tool_results=executed_tool_results,
                )
                yield f"data: {json.dumps({'type': 'done', 'message': asst_msg}, default=str)}\n\n"
            finally:
                if _conv_active_streams.get(conv_id) is stream_state:
                    _conv_active_streams.pop(conv_id, None)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# --- 2. Knowledge Base, URL Ingestion & Persistent Memory ---
@app.get("/api/v1/knowledge")
async def get_knowledge(conv_id: str = "", project_id: str | None = None) -> dict[str, Any]:
    return {
        "docs": store.list_knowledge_docs(conv_id=conv_id, project_id=project_id),
        "memories": store.list_memories(conv_id=conv_id, project_id=project_id),
    }


@app.get("/api/v1/knowledge/search")
async def search_knowledge_endpoint(q: str = "", conv_id: str = "", limit: int = 8) -> list[dict[str, Any]]:
    return await asyncio.to_thread(store.search_knowledge, q, conv_id=conv_id, limit=limit)


@app.post("/api/v1/knowledge/upload")
async def upload_knowledge_doc(
    file: UploadFile = File(...),
    scope: str = Form("global"),
    conv_id: str = Form(""),
    project_id: str = Form(""),
) -> dict[str, Any]:
    raw = await file.read()
    fname = (file.filename or "uploaded.txt").lower()
    pdf_warning = ""
    if fname.endswith(".pdf"):
        if PdfReader is not None:
            def _extract_pdf(raw_bytes: bytes) -> str:
                reader = PdfReader(io.BytesIO(raw_bytes))
                return "\n".join(page.extract_text() or "" for page in reader.pages).strip()
            try:
                text = await asyncio.to_thread(_extract_pdf, raw)
                if not text:
                    pdf_warning = f"PDF '{file.filename}' contained no extractable text layer (possibly scanned)."
                    logger.warning(pdf_warning)
                    text = f"[{pdf_warning}]"
            except Exception as exc:
                pdf_warning = f"PDF extraction failed for '{file.filename}': {exc}"
                logger.warning(pdf_warning)
                text = f"[{pdf_warning}]"
        else:
            pdf_warning = "pypdf is not installed; PDF uploaded without full text extraction."
            logger.warning("%s (%s)", pdf_warning, file.filename)
            text = raw.decode("utf-8", errors="ignore")
            if not text.strip() or "%PDF-" in text[:16]:
                text = f"[PDF '{file.filename}' uploaded; install pypdf for full text extraction.]"
    else:
        text = raw.decode("utf-8", errors="replace")
    doc = await asyncio.to_thread(
        store.add_knowledge_doc,
        title=file.filename or "uploaded.txt",
        content=text[:200_000],
        source_type="file",
        scope=scope,
        conv_id=conv_id,
        project_id=project_id,
    )
    if pdf_warning:
        doc["warning"] = pdf_warning
    await event_bus.publish(
        "mascot",
        MascotStateEvent(activity=FrogActivity.READING, prop="book", glance_at_user=True).model_dump(),
    )
    return doc


@app.post("/api/v1/knowledge/url")
async def ingest_url_knowledge(body: dict[str, Any]) -> dict[str, Any]:
    url = str(body.get("url", "")).strip()
    if not url:
        raise HTTPException(400, "URL required")
    if store.get_setting("cloud_routing_mode", "local_only") != "allow_cloud":
        raise HTTPException(403, "Offline-first mode is active. Enable Optional Cloud / Online in System Settings to fetch external URLs.")
    import ipaddress
    from urllib.parse import urlparse
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(400, "Only http:// and https:// URLs are supported")
    host_l = parsed.hostname.lower()
    if host_l in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host_l.endswith(".local"):
        raise HTTPException(400, "Local or loopback URLs are blocked")
    try:
        ip_obj = ipaddress.ip_address(host_l)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            raise HTTPException(400, "Private or internal IP addresses are blocked")
    except ValueError:
        pass
    client = _get_external_http()
    r = await client.get(url, timeout=20.0)
    r.raise_for_status()
    content_type = r.headers.get("content-type", "")
    raw_text = r.text
    extracted_title = ""
    if "html" in content_type.lower() or "<html" in raw_text[:1000].lower() or "<body" in raw_text[:2000].lower():
        clean_text, extracted_title = _strip_html_to_text(raw_text)
        text = clean_text[:150_000]
    else:
        text = raw_text[:150_000]
    return store.add_knowledge_doc(
        title=body.get("title") or extracted_title or url,
        content=text,
        source_type="url",
        source_uri=url,
        scope=body.get("scope", "global"),
        conv_id=body.get("conv_id", ""),
        project_id=str(body.get("project_id", "")),
    )


@app.get("/api/v1/knowledge/docs/{doc_id}")
async def get_doc(doc_id: str) -> dict[str, Any]:
    getter = getattr(store, "get_knowledge_doc", None)
    doc = getter(doc_id) if callable(getter) else None
    if not doc:
        raise HTTPException(404, "Knowledge document not found")
    return doc


@app.patch("/api/v1/knowledge/docs/{doc_id}")
async def patch_doc(doc_id: str, body: dict[str, Any]) -> dict[str, Any]:
    if "active" in body and "enabled" not in body:
        body = {**body, "enabled": bool(body["active"])}
    updater = getattr(store, "update_knowledge_doc", None)
    if callable(updater):
        updated = _call_store_updater(updater, doc_id, body)
        if not updated:
            raise HTTPException(404, "Knowledge document not found")
        return updated
    doc = store.get_knowledge_doc(doc_id)
    if not doc:
        raise HTTPException(404, "Knowledge document not found")
    allowed: dict[str, Any] = {}
    if "scope" in body:
        allowed["scope"] = str(body["scope"])
    if "title" in body:
        allowed["title"] = str(body["title"])
    if "enabled" in body:
        allowed["enabled"] = int(bool(body["enabled"]))
    if allowed:
        with store._conn() as c:
            cols = {r["name"] for r in c.execute("PRAGMA table_info(knowledge_docs)").fetchall()}
            valid = {k: v for k, v in allowed.items() if k in cols}
            if valid:
                sets = ", ".join(f"{k} = ?" for k in valid)
                c.execute(f"UPDATE knowledge_docs SET {sets} WHERE id = ?", list(valid.values()) + [doc_id])
    res = store.get_knowledge_doc(doc_id) or doc
    if "enabled" in body and "enabled" not in res:
        res["enabled"] = int(bool(body["enabled"]))
    return res


@app.delete("/api/v1/knowledge/docs/{doc_id}")
async def delete_doc(doc_id: str) -> dict[str, str]:
    store.delete_knowledge_doc(doc_id)
    return {"status": "deleted"}


@app.get("/api/v1/memory/search")
async def search_memories_endpoint(
    q: str = "",
    conv_id: str = "",
    category: str | None = None,
    pinned: bool | None = None,
    limit: int = 12,
) -> list[dict[str, Any]]:
    searcher = getattr(store, "search_memories", None)
    if callable(searcher):
        return _call_search_memories(
            searcher, query=q, conv_id=conv_id, category=category, pinned=pinned, limit=limit
        )
    mems = store.list_memories(conv_id=conv_id)
    ql = q.strip().lower()
    if not ql:
        return mems[:limit]
    terms = [t for t in ql.split() if len(t) > 1]
    matched = [
        m
        for m in mems
        if ql in str(m.get("content", "")).lower()
        or any(
            t in str(m.get("content", "")).lower() or t in str(m.get("tags", "")).lower()
            for t in terms
        )
    ]
    return matched[:limit]


@app.post("/api/v1/memory")
async def save_memory(body: dict[str, Any]) -> dict[str, Any]:
    await event_bus.publish(
        "mascot",
        MascotStateEvent(activity=FrogActivity.WRITING, prop="bookmark", glance_at_user=True).model_dump(),
    )
    return store.upsert_memory(
        content=body["content"],
        scope=body.get("scope", "global"),
        conv_id=body.get("conv_id", ""),
        tags=body.get("tags", ""),
        mem_id=body.get("id"),
        category=str(body.get("category") or "general"),
        pinned=bool(body.get("pinned", False)),
        project_id=str(body.get("project_id", "")),
    )


@app.patch("/api/v1/memory/{mem_id}")
async def patch_memory(mem_id: str, body: dict[str, Any]) -> dict[str, Any]:
    updater = getattr(store, "update_memory", None)
    if callable(updater):
        updated = _call_store_updater(updater, mem_id, body)
        if not updated:
            raise HTTPException(404, "Memory not found")
        return updated
    with store._conn() as c:
        row = c.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Memory not found")
        cols = {r["name"] for r in c.execute("PRAGMA table_info(memories)").fetchall()}
        updates: dict[str, Any] = {}
        for k in ("content", "scope", "tags", "category"):
            if k in body and k in cols:
                updates[k] = str(body[k])
        if "pinned" in body and "pinned" in cols:
            updates["pinned"] = int(bool(body["pinned"]))
        if updates:
            updates["updated_at"] = time.time()
            sets = ", ".join(f"{k} = ?" for k in updates)
            c.execute(f"UPDATE memories SET {sets} WHERE id = ?", list(updates.values()) + [mem_id])
        row = c.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
    res = dict(row) if row else {"id": mem_id}
    for k in ("pinned", "category"):
        if k in body and k not in res:
            res[k] = body[k]
    return res


@app.delete("/api/v1/memory/{mem_id}")
async def remove_memory(mem_id: str) -> dict[str, str]:
    store.delete_memory(mem_id)
    return {"status": "deleted"}


# --- 3. Multimodal Generation & Unified Media Gallery ---
@app.post("/api/v1/media/image")
async def api_generate_image(body: dict[str, Any]) -> dict[str, Any]:
    await event_bus.publish(
        "mascot",
        MascotStateEvent(activity=FrogActivity.IMAGING, prop="camera", variant=2, glance_at_user=True).model_dump(),
    )
    async with swarm_orchestrator.track_tool_worker("generate_image", body, surface="gallery"):
        await model_lease.acquire("image", holder=str(body.get("model") or "flux-diffusion"))
        try:
            art = await diffusion_runner.generate_image(
                prompt=body["prompt"],
                width=int(body.get("width") or 1024),
                height=int(body.get("height") or 1024),
                steps=int(body.get("steps") or 4),
                seed=body.get("seed"),
            )
        finally:
            await model_lease.release("image")
    item = store.register_media("image", str(art.file_path), prompt=body["prompt"], meta=body)
    return {**item, "url": f"/api/v1/media/file/{Path(art.file_path).name}"}


@app.post("/api/v1/media/video")
async def api_generate_video(body: dict[str, Any]) -> dict[str, Any]:
    await event_bus.publish(
        "mascot",
        MascotStateEvent(activity=FrogActivity.VIDEOING, prop="clapperboard", variant=2, glance_at_user=True).model_dump(),
    )
    ref = Path(body["input_image_path"]) if body.get("input_image_path") else None
    async with swarm_orchestrator.track_tool_worker("generate_video", body, surface="gallery"):
        await model_lease.acquire("video", holder=str(body.get("model") or "wan-video"))
        try:
            art = await diffusion_runner.generate_video_isolated(
                prompt=body["prompt"],
                duration_seconds=int(body.get("duration_seconds") or 5),
                input_image_path=ref,
            )
        finally:
            await model_lease.release("video")
    item = store.register_media("video", str(art.file_path), prompt=body["prompt"], meta=body)
    return {**item, "url": f"/api/v1/media/file/{Path(art.file_path).name}"}


@app.get("/api/v1/media")
async def list_media_gallery(q: str = "", media_type: str = "", favorites: bool = False) -> list[dict[str, Any]]:
    items = store.list_media(query=q, media_type=media_type, favorites_only=favorites)
    for it in items:
        it["url"] = f"/api/v1/media/file/{Path(it['file_path']).name}"
    return items


@app.get("/api/v1/media/file/{filename}")
async def serve_media_file(filename: str) -> FileResponse:
    safe = Path(filename).name
    candidates = [
        diffusion_runner.out_dir / safe,
        npu_runner.out_dir / safe,
        DATA_DIR / "media" / safe,
        DATA_DIR / "media" / "voice" / safe,
    ]
    for p in candidates:
        if p.is_file():
            return FileResponse(p)
    # Deterministic fallback: match basename against registered media_items in SQLite
    for item in store.list_media():
        reg = Path(item.get("file_path", ""))
        if reg.name == safe and reg.is_file():
            return FileResponse(reg)
    raise HTTPException(404, "Media file not found")


@app.post("/api/v1/media/{media_id}/favorite")
async def favorite_media(media_id: str) -> dict[str, str]:
    store.toggle_media_favorite(media_id)
    return {"status": "ok"}


@app.delete("/api/v1/media/{media_id}")
async def delete_media_item(media_id: str) -> dict[str, str]:
    store.delete_media(media_id)
    return {"status": "deleted"}


# --- 4. App Builder / Sandbox Studio & Live Preview Proxy ---
@app.get("/api/v1/sandbox/apps")
async def list_sandbox_apps() -> list[dict[str, Any]]:
    return store.list_apps()


@app.get("/api/v1/sandbox/apps/{slug}/files")
async def get_sandbox_app_files(slug: str, version: int | None = None) -> dict[str, Any]:
    files = store.get_app_files(slug, version=version)
    if not files:
        raise HTTPException(404, "App files not found")
    return {"slug": slug, "files": files}


@app.put("/api/v1/sandbox/apps/{slug}/files")
async def update_sandbox_app_files(slug: str, body: dict[str, Any]) -> dict[str, Any]:
    files = body.get("files")
    if not isinstance(files, dict) or not files:
        raise HTTPException(400, "Non-empty 'files' mapping required")
    clean_files = {str(k): str(v) for k, v in files.items()}
    existing = store.get_app(slug)
    prev_files = store.get_app_files(slug)
    title = str(body.get("title") or (existing["title"] if existing and existing.get("title") else slug))
    prompt = str(body.get("prompt") or "Inline code edit")
    await app_builder.create_project(slug, title, clean_files)
    ver = store.save_app_version(slug, title, clean_files, prompt=prompt)
    diff_text = _compute_files_diff(prev_files, clean_files)
    return {"status": "saved", **ver, "files": clean_files, "diff_text": diff_text}


@app.get("/api/v1/sandbox/apps/{slug}/export")
async def export_sandbox_app_zip(slug: str, version: int | None = None) -> StreamingResponse:
    safe_slug = Path(slug).name
    files = store.get_app_files(safe_slug, version=version)
    if not files:
        raise HTTPException(404, "Sandbox app files not found")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_name, content in files.items():
            safe_rel = Path(rel_name).name if ".." in rel_name else rel_name.lstrip("/")
            zf.writestr(safe_rel, content)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{safe_slug}.zip"'},
    )


@app.post("/api/v1/sandbox/apps/build")
async def build_sandbox_app(body: dict[str, Any]) -> dict[str, Any]:
    prompt = body["prompt"]
    base_slug = body.get("slug") or f"app-{uuid.uuid4().hex[:6]}"
    prev_files = store.get_app_files(base_slug)
    existing_files = prev_files if body.get("iterate") else {}
    spec = AgentSpawnSpec(
        role="coder",  # type: ignore[arg-type]
        name=body.get("title") or "App Studio Builder",
        objective=(
            f"Iterate on existing files {json.dumps(existing_files)} with instructions: {prompt}"
            if existing_files else prompt
        ),
        target_slug=base_slug,
    )
    results = await swarm_orchestrator.spawn_batch([spec])
    new_files = store.get_app_files(base_slug)
    diff_text = _compute_files_diff(prev_files, new_files)
    return {**results[0].model_dump(), "slug": base_slug, "diff_text": diff_text}


@app.post("/api/v1/sandbox/apps/{slug}/rollback/{version}")
async def rollback_sandbox_app(slug: str, version: int) -> dict[str, Any]:
    files = store.get_app_files(slug, version=version)
    if not files:
        raise HTTPException(404, "Version not found")
    existing = store.get_app(slug)
    title = existing["title"] if existing and existing.get("title") else slug
    await app_builder.create_project(slug, title, files)
    store.save_app_version(slug, title, files, prompt=f"Rollback to v{version}")
    return {"status": "rolled_back", "version": version, "title": title}


@app.patch("/api/v1/sandbox/apps/{slug}")
async def patch_sandbox_app(slug: str, body: dict[str, Any]) -> dict[str, Any]:
    existing = store.get_app(slug)
    if not existing:
        raise HTTPException(404, "Sandbox app not found")
    merged_perms = dict(existing.get("permissions") or {"network": False, "fs": "sandbox"})
    if isinstance(body.get("permissions"), dict):
        merged_perms.update(body["permissions"])
    if "allow_network" in body:
        merged_perms["network"] = bool(body["allow_network"])
    pinned_val = bool(body["pinned"]) if "pinned" in body else None
    store.update_app_meta(
        slug,
        permissions=merged_perms,
        published=body.get("published"),
        pinned=pinned_val,
    )
    updated = store.get_app(slug) or existing
    return {
        "status": "updated",
        "slug": slug,
        "permissions": merged_perms,
        "allow_network": bool(merged_perms.get("network", False)),
        "published": bool(updated.get("published", False)),
        "pinned": bool(updated.get("pinned", False)),
    }


@app.get("/api/v1/sandbox/apps/{slug}/proxy")
@app.get("/api/v1/sandbox/apps/{slug}/proxy/{asset_path:path}")
async def proxy_sandbox_app(slug: str, asset_path: str = "index.html"):
    safe_slug = Path(slug).name
    rel_asset = asset_path or "index.html"
    media_type, _ = mimetypes.guess_type(rel_asset)
    media_type = media_type or "text/html"
    app_meta = store.get_app(safe_slug)
    allow_net = bool(app_meta.get("allow_network")) if isinstance(app_meta, dict) else False
    if isinstance(app_meta, dict) and isinstance(app_meta.get("permissions"), dict):
        allow_net = allow_net or bool(app_meta["permissions"].get("network"))
    csp_headers = (
        {}
        if allow_net
        else {"Content-Security-Policy": "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:; connect-src 'none';"}
    )
    for base_dir in (app_builder.root_dir, frogger_cfg.sandbox_dir / "apps"):
        target = (base_dir / safe_slug / rel_asset).resolve()
        if target.is_relative_to(base_dir.resolve()) and target.is_file():
            return FileResponse(target, media_type=media_type, headers=csp_headers)
    files = store.get_app_files(safe_slug)
    if rel_asset in files:
        return Response(content=files[rel_asset], media_type=media_type, headers=csp_headers)
    raise HTTPException(404, "Sandbox app asset not found")


# --- 6 & 7. Swarm Control, Approval Gates, Debate, Lab Notebooks & Workflows ---
@app.post("/api/v1/swarm/spawn")
async def spawn_swarm(specs: list[AgentSpawnSpec]) -> list[dict[str, Any]]:
    results = await swarm_orchestrator.spawn_batch(specs)
    return [r.model_dump() for r in results]


@app.post("/api/v1/swarm/debate")
async def start_swarm_debate(body: dict[str, Any]) -> dict[str, Any]:
    return await swarm_orchestrator.run_debate(
        topic=body["topic"],
        rounds=int(body.get("rounds", 2)),
        pro_role=str(body.get("pro_role") or "Architect"),
        con_role=str(body.get("con_role") or "Red-Team Critic"),
    )


@app.get("/api/v1/swarm/approvals")
async def list_pending_approvals() -> list[dict[str, Any]]:
    return swarm_orchestrator.get_pending_approvals()


@app.post("/api/v1/swarm/steer")
async def steer_swarm_all(body: dict[str, Any]) -> dict[str, Any]:
    note = str(body.get("note") or body.get("message") or "").strip()
    if not note:
        raise HTTPException(400, "Steering note required")
    conv_id = body.get("conv_id")
    steered = await swarm_orchestrator.steer_all_active(note, conv_id=conv_id)
    return {
        "status": "ok",
        "note": note,
        "conv_id": conv_id,
        "steered_agents": steered,
        "count": len(steered),
    }


@app.post("/api/v1/swarm/agents/{agent_id}/steer")
async def steer_swarm_agent(agent_id: str, body: dict[str, Any]) -> dict[str, Any]:
    note = str(body.get("note") or body.get("message") or "").strip()
    if not note:
        raise HTTPException(400, "Steering note required")
    return await swarm_orchestrator.steer_agent(agent_id, note)


@app.post("/api/v1/swarm/standby")
async def create_standby_agent(body: dict[str, Any]) -> dict[str, Any]:
    role = str(body.get("role") or "clone").strip().lower()
    name = str(body.get("name") or f"{role.title()} Frog").strip()
    objective = str(body.get("objective") or "").strip()
    system_persona = str(body.get("system_persona") or "").strip()
    model_id = str(body.get("model_id") or "").strip()
    retention_mode = str(body.get("retention_mode") or "project").strip()
    conv_id = str(body.get("conv_id") or "").strip()
    project_id = str(body.get("project_id") or "").strip()
    surface = str(body.get("surface") or "swarm").strip()
    entry = await swarm_orchestrator.retain_agent(
        agent_id=body.get("agent_id"),
        name=name,
        role=role,
        objective=objective,
        system_persona=system_persona,
        model_id=model_id,
        retention_mode=retention_mode,
        conv_id=conv_id,
        project_id=project_id,
        surface=surface,
    )
    return {"status": "standby", "agent": entry}


@app.post("/api/v1/swarm/agents/{agent_id}/retain")
async def retain_swarm_agent(agent_id: str, body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    payload = body if isinstance(body, dict) else {}
    entry = await swarm_orchestrator.retain_agent(
        agent_id=agent_id,
        retention_mode=str(payload.get("retention_mode") or "project"),
        conv_id=str(payload.get("conv_id") or ""),
        project_id=str(payload.get("project_id") or ""),
        objective=str(payload.get("objective") or ""),
    )
    return {"status": "retained", "agent": entry}


_pending_standby_assigns: set[str] = set()


@app.post("/api/v1/swarm/agents/{agent_id}/assign")
async def assign_standby_swarm_agent(
    agent_id: str,
    body: dict[str, Any],
    bg: BackgroundTasks,
) -> dict[str, Any]:
    objective = str(body.get("objective") or "").strip()
    if not objective:
        raise HTTPException(400, "Objective required")
    conv_id = str(body.get("conv_id") or "").strip() or None
    project_id = str(body.get("project_id") or "").strip() or None
    if agent_id in swarm_orchestrator._active_agents or agent_id in _pending_standby_assigns:
        raise HTTPException(409, f"Standby agent '{agent_id}' is already running a task")
    if agent_id not in swarm_orchestrator._standby_agents and store.get_standby_agent(agent_id) is None:
        raise HTTPException(404, f"Standby agent '{agent_id}' not found")
    _pending_standby_assigns.add(agent_id)

    async def _run_assigned() -> None:
        try:
            await swarm_orchestrator.assign_standby_agent(
                agent_id,
                objective,
                conv_id=conv_id,
                project_id=project_id,
            )
        finally:
            _pending_standby_assigns.discard(agent_id)

    bg.add_task(_run_assigned)
    return {"status": "assigned", "agent_id": agent_id, "objective": objective}


@app.post("/api/v1/swarm/agents/{agent_id}/dismiss")
async def dismiss_swarm_agent(agent_id: str) -> dict[str, Any]:
    await swarm_orchestrator.dismiss_agent(agent_id)
    return {"status": "dismissed", "agent_id": agent_id}


@app.post("/api/v1/swarm/agents/{agent_id}/{action}")
async def control_swarm_agent(
    agent_id: str,
    action: str,
    body: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    edited_action = (body.get("edited_action") or body.get("command") or body.get("action")) if isinstance(body, dict) else None
    if action == "pause":
        swarm_orchestrator.pause_agent(agent_id)
        await swarm_orchestrator._broadcast_swarm_state()
    elif action == "resume":
        swarm_orchestrator.resume_agent(agent_id)
        await swarm_orchestrator._broadcast_swarm_state()
    elif action == "cancel":
        swarm_orchestrator.cancel_agent(agent_id)
        await swarm_orchestrator._broadcast_swarm_state()
    elif action == "approve":
        swarm_orchestrator.resolve_approval(agent_id, True, edited_action=edited_action)
    elif action == "reject":
        swarm_orchestrator.resolve_approval(agent_id, False)
    else:
        raise HTTPException(400, f"Unknown agent control action: {action}")
    return {"status": "ok", "agent_id": agent_id, "action": action}


@app.get("/api/v1/swarm/metrics")
async def swarm_metrics() -> dict[str, Any]:
    return swarm_orchestrator.get_metrics()


@app.get("/api/v1/swarm/patches")
async def list_self_code_patches() -> list[dict[str, Any]]:
    return store.list_patches()


@app.post("/api/v1/swarm/patches/{patch_id}/rollback")
async def rollback_self_code_patch(patch_id: str, force: bool = False) -> dict[str, Any]:
    patch = store.get_patch(patch_id)
    if not patch:
        raise HTTPException(404, "Patch not found")
    if patch.get("status") != "applied":
        raise HTTPException(409, f"Cannot roll back patch in status '{patch.get('status')}'")
    repo_root = resolve_repo_root()
    target = Path(patch["target_path"]).resolve()
    if not target.is_relative_to(repo_root):
        raise HTTPException(400, "Patch target path escapes repository root")
    if not target.parent.exists():
        raise HTTPException(400, "Target directory no longer exists")
    if not force and target.is_file():
        current_text = target.read_text(encoding="utf-8")
        if current_text != patch["new_content"]:
            raise HTTPException(409, "Target file has newer changes since patch was applied; pass force=true to overwrite.")
    target.write_text(patch["prev_content"], encoding="utf-8")
    store.update_patch_status(patch_id, "rolled_back")
    return {"status": "rolled_back", "patch_id": patch_id, "target_path": str(target)}


@app.post("/api/v1/lab/notebook/run")
async def run_notebook_cell(body: dict[str, Any]) -> dict[str, Any]:
    await event_bus.publish(
        "mascot",
        MascotStateEvent(activity=FrogActivity.CODING, prop="terminal", variant=2).model_dump(),
    )
    t0 = time.monotonic()
    session_id = str(body.get("session_id") or "default")
    async with swarm_orchestrator.track_tool_worker("run_python", {"code": str(body.get("code", ""))[:160]}, surface="lab"):
        out = await shell_tool.run_python_cell(str(body.get("code", "")), session_id=session_id)
    duration_ms = int((time.monotonic() - t0) * 1000)
    is_err = out.startswith("[") or "Traceback" in out
    await event_bus.publish(
        "mascot",
        MascotStateEvent(
            activity=FrogActivity.ERROR if is_err else FrogActivity.SUCCESS,
            prop="warning_flag" if is_err else "checkmark",
        ).model_dump(),
    )
    return {"output": out, "stderr": out if is_err else "", "duration_ms": duration_ms}


@app.post("/api/v1/lab/notebook/reset")
async def reset_notebook_kernel(body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    session_id = body.get("session_id") if isinstance(body, dict) else None
    return await shell_tool.reset_notebook_kernel(session_id=session_id)


@app.post("/api/v1/lab/research/plan")
async def lab_deep_research_plan(body: dict[str, Any]) -> dict[str, Any]:
    topic = str(body.get("topic", "")).strip()
    if not topic:
        raise HTTPException(400, "Topic required")
    local_docs = await asyncio.to_thread(store.search_knowledge, topic, conv_id=str(body.get("conv_id", "")), limit=5)
    sub_questions = [
        f"Core architecture, principles, and current state of {topic}",
        f"Key trade-offs, bottlenecks, and failure modes in {topic}",
        f"Concrete implementation steps, benchmarks, and recommendations for {topic}",
    ]
    return {
        "topic": topic,
        "sub_questions": sub_questions,
        "local_sources": [{"title": d["title"], "snippet": d["snippet"][:160]} for d in local_docs],
    }


@app.post("/api/v1/lab/browser/run")
async def lab_browser_run(body: dict[str, Any]) -> dict[str, Any]:
    url = str(body.get("url", "")).strip()
    task = str(body.get("task", "")).strip() or "Summarize key information from this page"
    if not url:
        raise HTTPException(400, "URL required")
    routing_mode = store.get_setting("cloud_routing_mode", "local_only")
    if routing_mode != "allow_cloud":
        return {
            "status": "gated",
            "url": url,
            "task": task,
            "routing_mode": routing_mode,
            "steps": [{"step": "Offline-First Policy Gate", "status": "blocked", "detail": "External web fetch requires Cloud/Online mode or Swarm approval."}],
            "summary": "Offline-first mode is active. Enable Online mode in System Settings or use Launch in Swarm to approve this fetch.",
            "extracted_preview": "",
        }
    import ipaddress
    import re as _re
    from urllib.parse import urlparse
    parsed = urlparse(url)
    host_l = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host_l or host_l in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host_l.endswith(".local"):
        raise HTTPException(400, "Blocked unsafe or local-network URL")
    try:
        ip = ipaddress.ip_address(host_l)
        if ip.is_private or ip.is_loopback or ip.is_link_local:
            raise HTTPException(400, "Blocked private IP address")
    except ValueError:
        pass
    t0 = time.monotonic()
    steps = [{"step": "Validate URL & Safety Policy", "status": "done", "detail": f"Allowed external HTTPS/HTTP host: {host_l}"}]
    try:
        client = _get_external_http()
        if True:
            r = await client.get(url, timeout=15.0)
            r.raise_for_status()
            raw_html = _re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", r.text, flags=_re.I | _re.S)
            title_m = _re.search(r"<title[^>]*>(.*?)</title>", r.text, flags=_re.I | _re.S)
            page_title = _re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else host_l
            clean_txt = _re.sub(r"<[^>]+>", " ", raw_html)
            clean_txt = _re.sub(r"\s+", " ", clean_txt).strip()
            steps.append({"step": f"Fetch {host_l}", "status": "done", "detail": f"HTTP {r.status_code} · {len(clean_txt):,} chars extracted in {int((time.monotonic()-t0)*1000)}ms"})
    except Exception as exc:
        steps.append({"step": f"Fetch {host_l}", "status": "error", "detail": str(exc)})
        return {"status": "error", "url": url, "task": task, "routing_mode": routing_mode, "steps": steps, "summary": f"Fetch failed: {exc}", "extracted_preview": ""}
    summary = clean_txt[:900]
    try:
        llm_url, llm_headers, llm_model, _ = _get_llm_target(use_cloud=bool(body.get("use_cloud", False)))
        client = _get_llm_http()
        if True:
            resp = await client.post(
                llm_url,
                headers=llm_headers,
                timeout=45.0,
                json={
                    "model": llm_model,
                    "messages": prepend_system_prompt(store.get_system_prompt(), [{"role": "user", "content": f"Task: {task}\nPage Title: {page_title}\nExtracted Text:\n{clean_txt[:6000]}"}]),
                    "temperature": 0.3,
                },
            )
            resp.raise_for_status()
            summary = resp.json()["choices"][0]["message"]["content"]
            steps.append({"step": "Synthesize Answer", "status": "done", "detail": f"Model: {llm_model}"})
    except Exception:
        steps.append({"step": "Synthesize Answer", "status": "done", "detail": "Returned clean extracted page preview (LLM offline)."})
    return {
        "status": "completed",
        "url": url,
        "title": page_title,
        "task": task,
        "routing_mode": routing_mode,
        "steps": steps,
        "summary": summary,
        "extracted_preview": clean_txt[:1800],
    }


@app.post("/api/v1/lab/research")
async def lab_deep_research(body: dict[str, Any]) -> dict[str, Any]:
    topic = str(body.get("topic", "")).strip()
    if not topic:
        raise HTTPException(400, "Topic required")
    await event_bus.publish(
        "mascot",
        MascotStateEvent(activity=FrogActivity.RESEARCHING, prop="microscope", variant=2, glance_at_user=True).model_dump(),
    )
    use_cloud = bool(body.get("use_cloud", False))
    sub_questions = [str(q).strip() for q in (body.get("sub_questions") or []) if str(q).strip()]
    depth = str(body.get("depth") or "deep")
    local_docs = await asyncio.to_thread(store.search_knowledge, topic, conv_id=str(body.get("conv_id", "")), limit=6)
    doc_ctx = "\n".join(f"[{i+1}] {d['title']}: {d['snippet']}" for i, d in enumerate(local_docs))
    sub_q_ctx = "\n".join(f"- {q}" for q in sub_questions) if sub_questions else "Derive 3 focused angles automatically."
    llm_url, llm_headers, llm_model, is_cloud = _get_llm_target(use_cloud=use_cloud)
    prompt = (
        f"Conduct local-first Deep Research ({depth} depth) on: '{topic}'.\n"
        f"Research Plan Sub-Questions:\n{sub_q_ctx}\n\n"
        f"Local Knowledge Context:\n{doc_ctx or 'No local docs matched; use core model knowledge.'}\n\n"
        "Return ONLY valid JSON with keys: 'title' (string), 'summary' (string), "
        "'findings' (array of 4-6 detailed strings with inline [1] source markers where applicable), 'sources' (array of strings), "
        "and 'open_questions' (array of 2-3 strings)."
    )
    try:
        client = _get_llm_http()
        async with swarm_orchestrator.track_tool_worker("deep_research", {"topic": topic}, surface="lab", conv_id=str(body.get("conv_id", ""))):
            resp = await client.post(
                llm_url,
                headers=llm_headers,
                timeout=60.0,
                json={
                    "model": llm_model,
                    "messages": prepend_system_prompt(store.get_system_prompt(), [{"role": "user", "content": prompt}]),
                    "response_format": {"type": "json_object"},
                    "temperature": 0.4,
                },
            )
            resp.raise_for_status()
            data = json.loads(resp.json()["choices"][0]["message"]["content"])
            data["route_used"] = "cloud" if is_cloud else "local"
            if not data.get("sources") and local_docs:
                data["sources"] = [d["title"] for d in local_docs]
            return data
    except Exception:
        return {
            "title": f"Deep Research: {topic}",
            "summary": (
                f"Local RAG matched {len(local_docs)} source(s) for '{topic}'. "
                "Start llama-server for full local LLM synthesis, or review matched local snippets below."
            ),
            "findings": [f"[{d['title']}] {d['snippet'][:220]}" for d in local_docs] or [
                f"No local documents matched '{topic}' yet. Upload manuals or notes in Knowledge & Memory for offline RAG synthesis."
            ],
            "sources": [d["title"] for d in local_docs],
            "open_questions": [
                f"What local benchmarks or constraints apply to {topic}?",
                f"Which additional documents should be indexed for {topic}?",
            ],
            "route_used": "offline_fallback",
        }


def _infer_explore_mascot(topic: str) -> tuple[FrogActivity, str]:
    t = (topic or "").lower()
    if any(k in t for k in ("music", "synth", "audio", "jazz", "chord", "sound", "rhythm", "beat")):
        return FrogActivity.LISTENING, "headphones"
    if any(k in t for k in ("space", "orbit", "star", "galaxy", "rocket", "planet", "cosmos")):
        return FrogActivity.EXPLORING, "spaceship"
    if any(k in t for k in ("bio", "ocean", "forest", "cell", "chem", "nature", "micro")):
        return FrogActivity.RESEARCHING, "microscope"
    if any(k in t for k in ("compiler", "code", "system", "consensus", "crdt", "protocol", "network")):
        return FrogActivity.CODING, "terminal"
    return FrogActivity.WORLD_MAPPING, "compass"


@app.post("/api/v1/lab/notebook/draft")
async def lab_draft_notebook_cell(body: dict[str, Any]) -> dict[str, Any]:
    idea = str(body.get("idea", "")).strip()
    if not idea:
        raise HTTPException(400, "Idea required")
    use_cloud = bool(body.get("use_cloud", False))
    llm_url, llm_headers, llm_model, is_cloud = _get_llm_target(use_cloud=use_cloud)
    prompt = (
        f"Write a short, clean, self-contained Python 3 script for this user idea: '{idea}'.\n"
        "Use only the Python standard library when possible and print clear, well-formatted output. "
        "Return ONLY valid JSON with key 'code' (string)."
    )
    try:
        client = _get_llm_http()
        resp = await client.post(
            llm_url,
            headers=llm_headers,
            timeout=30.0,
            json={
                "model": llm_model,
                "messages": prepend_system_prompt(store.get_system_prompt(), [{"role": "user", "content": prompt}]),
                "response_format": {"type": "json_object"},
                "temperature": 0.2,
            },
        )
        resp.raise_for_status()
        parsed = json.loads(resp.json()["choices"][0]["message"]["content"])
        code = str(parsed.get("code") or "").strip()
        if code:
            return {"code": code, "route_used": "cloud" if is_cloud else "local"}
    except Exception:
        pass
    safe_comment = idea.replace("\n", " ")[:120]
    fallback_code = (
        f"# Idea: {safe_comment}\n"
        "import math, platform, statistics\n"
        f"idea = {idea!r}\n"
        'print("Running local Python scratchpad for:", idea)\n'
        "values = [round(math.sin(i * 0.4), 4) for i in range(1, 9)]\n"
        'print("Sample series:", values, "| mean:", round(statistics.mean(values), 4))\n'
        'print("Python:", platform.python_version())\n'
    )
    return {"code": fallback_code, "route_used": "offline_template"}


@app.post("/api/v1/lab/explore")
async def lab_explore_world(body: dict[str, Any]) -> dict[str, Any]:
    topic = str(body.get("topic", "")).strip()
    if not topic:
        raise HTTPException(400, "Topic required")
    explore_act, explore_prop = _infer_explore_mascot(topic)
    await event_bus.publish(
        "mascot",
        MascotStateEvent(activity=explore_act, prop=explore_prop, variant=2, glance_at_user=True).model_dump(),
    )
    use_cloud = bool(body.get("use_cloud", False))
    llm_url, llm_headers, llm_model, is_cloud = _get_llm_target(use_cloud=use_cloud)
    prompt = (
        f"Create a structured, navigable knowledge world for exploring the topic: '{topic}'. "
        "Return ONLY valid JSON with keys: "
        "'title' (string), 'summary' (2-sentence overview), "
        "'landmarks' (array of 4 objects, each with 'id', 'name', 'category', 'summary', "
        "'connections' (array of landmark names), and 'follow_up' (a deep question to ask next))."
    )
    try:
        client = _get_llm_http()
        if True:
            resp = await client.post(
                llm_url,
                headers=llm_headers,
                timeout=45.0,
                json={
                    "model": llm_model,
                    "messages": prepend_system_prompt(store.get_system_prompt(), [{"role": "user", "content": prompt}]),
                    "response_format": {"type": "json_object"},
                    "temperature": 0.5,
                },
            )
            resp.raise_for_status()
            data = json.loads(resp.json()["choices"][0]["message"]["content"])
            if "landmarks" in data:
                data["route_used"] = "cloud" if is_cloud else "local"
                return data
    except Exception:
        pass
    # Clean offline/fallback structured world so Explore Worlds works even without llama-server running
    return {
        "title": f"World of {topic}",
        "summary": f"An interactive local knowledge map for {topic} (structured offline scaffold; connect llama-server for dynamic synthesis).",
        "landmarks": [
            {
                "id": "core-principles",
                "name": "Core Principles & Architecture",
                "category": "Foundation",
                "summary": f"Fundamental mechanisms, constraints, and mental models underlying {topic}.",
                "connections": ["Key Trade-offs", "Practical Workflows"],
                "follow_up": f"What are the foundational first principles of {topic}?",
            },
            {
                "id": "trade-offs",
                "name": "Key Trade-offs & Bottlenecks",
                "category": "Analysis",
                "summary": f"Latency, memory, accuracy, and hardware trade-offs when working with {topic}.",
                "connections": ["Core Principles & Architecture", "Frontier & Experiments"],
                "follow_up": f"What are the main bottlenecks and trade-offs in {topic}?",
            },
            {
                "id": "workflows",
                "name": "Practical Workflows",
                "category": "Execution",
                "summary": f"Step-by-step patterns and local-first tools for applying {topic} on Orange Pi 6 Plus.",
                "connections": ["Core Principles & Architecture"],
                "follow_up": f"Show a concrete step-by-step workflow for {topic}.",
            },
            {
                "id": "frontier",
                "name": "Frontier & Open Questions",
                "category": "Exploration",
                "summary": f"Emerging techniques, benchmarks, and experimental directions in {topic}.",
                "connections": ["Key Trade-offs & Bottlenecks"],
                "follow_up": f"What are the most promising recent advances in {topic}?",
            },
        ],
    }


@app.get("/api/v1/lab/prompts")
async def get_lab_prompts() -> list[dict[str, Any]]:
    return store.list_prompts()


@app.post("/api/v1/lab/prompts")
async def create_lab_prompt(body: dict[str, Any]) -> dict[str, Any]:
    name = str(body.get("name", "")).strip()
    sys_p = str(body.get("system_prompt", "")).strip()
    if not name or not sys_p:
        raise HTTPException(400, "Name and system_prompt required")
    return store.save_prompt(
        name=name,
        system_prompt=sys_p,
        role=body.get("role", "assistant"),
        description=str(body.get("description", "")),
        temperature=float(body.get("temperature", 0.7)),
        thinking_mode=str(body.get("thinking_mode", "standard")),
    )


@app.patch("/api/v1/lab/prompts/{prompt_id}")
async def patch_lab_prompt(prompt_id: str, body: dict[str, Any]) -> dict[str, Any]:
    updated = store.update_prompt(
        prompt_id,
        name=body.get("name"),
        system_prompt=body.get("system_prompt"),
        description=body.get("description"),
        temperature=body.get("temperature"),
        thinking_mode=body.get("thinking_mode"),
    )
    if not updated:
        raise HTTPException(404, "Persona not found")
    return updated


@app.delete("/api/v1/lab/prompts/{prompt_id}")
async def remove_lab_prompt(prompt_id: str) -> dict[str, str]:
    store.delete_prompt(prompt_id)
    return {"status": "deleted"}


@app.get("/api/v1/workflows")
async def get_workflows() -> list[dict[str, Any]]:
    return store.list_workflows()


@app.post("/api/v1/workflows")
async def create_workflow(body: dict[str, Any]) -> dict[str, Any]:
    return store.save_workflow(
        name=body["name"],
        trigger_type=body.get("trigger_type", "manual"),
        trigger_config=body.get("trigger_config", {}),
        agent_specs=body.get("agent_specs", []),
    )


@app.delete("/api/v1/workflows/{wf_id}")
async def remove_workflow(wf_id: str) -> dict[str, str]:
    store.delete_workflow(wf_id)
    return {"status": "deleted"}


@app.post("/api/v1/workflows/check-keyword")
async def check_keyword_workflows(body: dict[str, Any]) -> dict[str, Any]:
    text = str(body.get("text") or body.get("prompt") or "").strip()
    execute = bool(body.get("execute", True))
    matched = _match_keyword_workflows(text)
    triggered: list[dict[str, Any]] = []
    if execute:
        for wf in matched:
            try:
                res = await _execute_workflow(wf, trigger_context=text)
                triggered.append(res)
            except Exception as exc:
                triggered.append({"workflow_id": wf["id"], "name": wf.get("name", ""), "status": "error", "error": str(exc)})
    return {
        "matched": [
            {"id": wf["id"], "name": wf.get("name", ""), "matched_keyword": wf.get("matched_keyword", "")}
            for wf in matched
        ],
        "triggered": triggered,
        "count": len(matched),
    }


@app.post("/api/v1/workflows/{wf_id}/run")
async def run_workflow(wf_id: str) -> dict[str, Any]:
    wf = store.get_workflow(wf_id)
    if not wf:
        raise HTTPException(404, "Workflow not found")
    return await _execute_workflow(wf)


@app.get("/api/v1/tools/registry")
async def get_tool_registry(surface: str = "chat") -> list[dict[str, Any]]:
    valid_surface = surface if surface in ("chat", "voice", "swarm", "workflow") else "chat"
    return tool_registry.catalog_summary(cast(Literal["chat", "voice", "swarm", "workflow"], valid_surface))


@app.get("/api/v1/tools/custom")
async def get_custom_tools() -> list[dict[str, Any]]:
    return store.list_custom_tools()


@app.post("/api/v1/tools/custom")
async def create_custom_tool(body: dict[str, Any]) -> dict[str, str]:
    store.save_custom_tool(
        name=body["name"],
        description=body["description"],
        parameters=body.get("parameters", {"type": "object", "properties": {}}),
        command_template=body["command_template"],
        requires_approval=bool(body.get("requires_approval", True)),
    )
    return {"status": "saved"}


@app.delete("/api/v1/tools/custom/{name}")
async def remove_custom_tool(name: str) -> dict[str, str]:
    store.delete_custom_tool(name)
    return {"status": "deleted"}


# --- 8 & 10. System Dashboard, Hardware Telemetry, Settings & Full Export ---
@app.get("/api/v1/system/telemetry")
async def system_telemetry() -> dict[str, Any]:
    mem_total_gb, mem_used_gb, _ = read_system_memory_gb()
    thermals, temp_c = read_all_thermals(fallback_temp_c=frogger_cfg.thermal.fallback_c)
    power_controller.last_thermals = thermals
    power_controller.last_temp_c = temp_c

    disk_target = DATA_DIR if DATA_DIR.exists() else Path.home()
    du = shutil.disk_usage(disk_target)
    inventory = ota_updater.get_inventory()
    stored_profile = str(store.get_setting("advisor_target_profile") or "auto").strip() or "auto"
    advisor = analyze_host_models(inventory, profile=stored_profile, models_dir=MODELS_DIR)
    hw = advisor.get("hardware", {})

    return {
        "hostname": platform.node() or "frogger",
        "platform": platform.system(),
        "arch": platform.machine(),
        "desktop_mode": frogger_cfg.desktop_mode,
        "is_sbc": frogger_cfg.is_sbc,
        "preferred_backend": hw.get("backend") or get_preferred_llm_backend(),
        "npu_online": npu_available() and (Path("/dev/aipu").exists() or Path("/dev/aipu0").exists()),
        "gpu_online": bool(hw.get("vram_gb"))
        or (
            Path("/dev/mali0").exists()
            or Path("/dev/dri/renderD128").exists()
            or platform.system() in ("Windows", "Darwin")
        ),
        "hardware": hw,
        "model_advisor": advisor,
        "temp_c": temp_c,
        "thermals": thermals,
        "thermal_state": power_controller.thermal_state,
        "power_profile": power_controller.get_power_profile(),
        "ram_used_gb": mem_used_gb,
        "ram_total_gb": mem_total_gb,
        "storage_used_gb": round(du.used / (1024**3), 1),
        "storage_total_gb": round(du.total / (1024**3), 1),
        "swarm": swarm_orchestrator.get_metrics(),
        "model_lease": model_lease.status(),
        "models": inventory,
        "ota": ota_updater.update_status,
        "lan": lan_manager.get_status(include_pin=False),
        "computer_access_mode": get_computer_access_mode(store),
        "settings": _masked_settings(),
    }


@app.get("/api/v1/system/advisor")
async def get_system_model_advisor(
    profile: str | None = None,
    refresh: bool = False,
    preset: str | None = None,
    advanced_override: bool = False,
) -> dict[str, Any]:
    stored_profile = str(store.get_setting("advisor_target_profile") or "auto").strip() or "auto"
    chosen = (profile or stored_profile or "auto").strip()
    if chosen not in TARGET_PROFILES:
        chosen = "auto"
    eff_override = advanced_override or bool(store.get_setting("advisor_advanced_override", False))
    inv = ota_updater.get_inventory()
    advisor = analyze_host_models(
        inv,
        profile=chosen,
        models_dir=MODELS_DIR,
        force_refresh=refresh,
        advanced_override=eff_override,
    )
    if preset:
        advisor["selected_preset"] = resolve_preset_recommendations(
            inv,
            advisor.get("target_profile") or advisor.get("hardware") or {},
            preset,
            advanced_override=eff_override,
        )
    return {
        **advisor,
        "stored_profile": stored_profile,
        "advanced_override": eff_override,
        "active_llm_model": str(store.get_setting("active_llm_model") or "").strip(),
        "mobile_edge_model": str(store.get_setting("mobile_edge_model") or "").strip(),
    }


@app.post("/api/v1/system/advisor/select")
async def select_advisor_model(body: dict[str, Any]) -> dict[str, Any]:
    if "profile" in body and body["profile"] is not None:
        prof = str(body["profile"]).strip()
        if prof not in TARGET_PROFILES:
            raise HTTPException(400, f"Invalid advisor profile: {prof}")
        store.set_setting("advisor_target_profile", prof)

    model_id = str(body.get("model_id") or "").strip()
    target = str(body.get("target") or "desktop").strip().lower()
    if model_id:
        valid_ids = {str(m.get("id")) for m in get_available_models() if m.get("id")}
        if model_id not in valid_ids:
            raise HTTPException(404, f"Unknown model id: {model_id}")
        if target == "mobile":
            store.set_setting("mobile_edge_model", model_id)
        else:
            store.set_setting("active_llm_model", model_id)

    stored_profile = str(store.get_setting("advisor_target_profile") or "auto").strip() or "auto"
    advisor = analyze_host_models(
        ota_updater.get_inventory(),
        profile=stored_profile,
        models_dir=MODELS_DIR,
    )
    payload = {
        "status": "updated",
        "advisor": advisor,
        "active_llm_model": str(store.get_setting("active_llm_model") or "").strip(),
        "mobile_edge_model": str(store.get_setting("mobile_edge_model") or "").strip(),
        "models": get_available_models(),
    }
    await event_bus.publish("model_advisor", payload)
    return payload


@app.get("/api/v1/system/computer-access")
async def get_computer_access_settings() -> dict[str, Any]:
    return {
        "mode": get_computer_access_mode(store),
        "valid_modes": list(VALID_COMPUTER_ACCESS_MODES),
    }


@app.post("/api/v1/system/computer-access")
async def update_computer_access_settings(body: dict[str, Any]) -> JSONResponse:
    mode = str(body.get("mode", "")).strip()
    if mode not in VALID_COMPUTER_ACCESS_MODES:
        return JSONResponse(
            {
                "error": f"Invalid computer access mode. Expected one of: {', '.join(VALID_COMPUTER_ACCESS_MODES)}"
            },
            status_code=400,
        )
    store.set_setting("computer_access_mode", mode)
    await event_bus.publish("system_settings", _masked_settings())
    return JSONResponse({"mode": mode, "valid_modes": list(VALID_COMPUTER_ACCESS_MODES)})


@app.get("/api/v1/system/lan/status")
async def get_lan_public_status(request: Request) -> dict[str, Any]:
    client_host = request.client.host if request.client else None
    cookie_tok = request.cookies.get(LAN_COOKIE_NAME)
    auth_hdr = request.headers.get("authorization", "")
    bearer = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else None
    allowed, _, _ = lan_manager.is_request_authorized(client_host, cookie_token=cookie_tok, bearer=bearer)
    return {
        "lan_enabled": lan_manager.is_lan_enabled(),
        "require_pin": lan_manager.require_pin(),
        "paired": allowed,
        "is_loopback": is_loopback_host(client_host),
    }


@app.get("/api/v1/system/lan")
async def get_lan_settings(request: Request) -> dict[str, Any]:
    client_host = request.client.host if request.client else None
    return lan_manager.get_status(include_pin=is_loopback_host(client_host))


@app.post("/api/v1/system/lan")
async def update_lan_settings(body: dict[str, Any]) -> dict[str, Any]:
    updated = lan_manager.configure(
        lan_enabled=body["lan_enabled"] if "lan_enabled" in body else None,
        require_pin=body["require_pin"] if "require_pin" in body else None,
        regenerate_pin=bool(body.get("regenerate_pin", False)),
    )
    await event_bus.publish("system_settings", _masked_settings())
    return updated


@app.post("/api/v1/system/lan/pair")
async def pair_lan_device(body: dict[str, Any]) -> JSONResponse:
    pin = str(body.get("pin") or "").strip()
    if lan_manager.require_pin() and not lan_manager.verify_pin(pin):
        raise HTTPException(status_code=401, detail="Invalid Wi-Fi pairing PIN.")
    token = lan_manager.issue_session_token()
    resp = JSONResponse({"paired": True, "token": token})
    resp.set_cookie(
        key=LAN_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
    )
    return resp


@app.get("/api/v1/system/power")
async def get_system_power() -> dict[str, Any]:
    return power_controller.status()


@app.put("/api/v1/system/power")
async def put_system_power(body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    # Max performance (turbo_oc) is always locked on; return locked state cleanly with HTTP 200.
    status = power_controller.apply_profile(_LOCKED_POWER_PROFILE, persist=True)
    await event_bus.publish("system_settings", _masked_settings())
    return {"status": "saved", "locked": True, **status}


@app.get("/api/v1/system/lease")
@app.get("/api/v1/system/model_lease")
async def get_model_lease() -> dict[str, Any]:
    return model_lease.status()


@app.post("/api/v1/system/lease/release")
@app.post("/api/v1/system/model_lease/release")
async def release_model_lease(body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    kind = body.get("kind") if isinstance(body, dict) else None
    snapshot = await model_lease.release(kind=kind)
    return {"status": "released", **snapshot}


@app.get("/api/v1/system/prompt")
async def get_system_prompt() -> dict[str, Any]:
    return _system_prompt_payload()


@app.put("/api/v1/system/prompt")
async def update_system_prompt(body: dict[str, Any]) -> dict[str, Any]:
    if "system_prompt" not in body:
        raise HTTPException(400, "system_prompt required")
    store.set_system_prompt(str(body.get("system_prompt") or ""))
    payload = _system_prompt_payload()
    await event_bus.publish("system_prompt", payload)
    await event_bus.publish("system_settings", {"system_prompt": payload["system_prompt"]})
    return payload


@app.post("/api/v1/system/prompt/reset")
async def reset_system_prompt() -> dict[str, Any]:
    store.reset_system_prompt()
    payload = _system_prompt_payload()
    await event_bus.publish("system_prompt", payload)
    await event_bus.publish("system_settings", {"system_prompt": payload["system_prompt"]})
    return payload


@app.get("/api/v1/system/settings")
async def get_system_settings() -> dict[str, Any]:
    return _masked_settings()


def _apply_settings_patch(body: dict[str, Any]) -> bool:
    prompt_updated = False
    compute_touched = False
    for k, v in body.items():
        if k == "system_prompt":
            store.set_system_prompt(str(v or ""))
            prompt_updated = True
        elif k in LOCKED_COMPUTE_SETTINGS:
            # Compute & power optimizations are permanently locked to max performance.
            store.set_setting(k, LOCKED_COMPUTE_SETTINGS[k])
            compute_touched = True
        else:
            store.set_setting(k, v)
    if compute_touched:
        power_controller.apply_profile(_LOCKED_POWER_PROFILE, persist=False)
    return prompt_updated


@app.put("/api/v1/system/settings")
async def put_system_settings(body: dict[str, Any]) -> dict[str, Any]:
    prompt_updated = _apply_settings_patch(body)
    masked = _masked_settings()
    await event_bus.publish("system_settings", masked)
    if prompt_updated:
        await event_bus.publish("system_prompt", _system_prompt_payload())
    return {"status": "saved", "settings": masked}


@app.post("/api/v1/system/settings")
async def update_system_setting(body: dict[str, Any]) -> dict[str, Any]:
    prompt_updated = _apply_settings_patch(body)
    masked = _masked_settings()
    await event_bus.publish("system_settings", masked)
    if prompt_updated:
        await event_bus.publish("system_prompt", _system_prompt_payload())
    return {"status": "saved", "settings": masked}


@app.post("/api/v1/system/cloud")
async def update_cloud_config(body: dict[str, Any]) -> dict[str, Any]:
    if "cloud_routing_mode" in body:
        mode = "allow_cloud" if body["cloud_routing_mode"] == "allow_cloud" else "local_only"
        store.set_setting("cloud_routing_mode", mode)
    if "cloud_provider" in body:
        store.set_setting("cloud_provider", str(body["cloud_provider"]))
    if "cloud_base_url" in body:
        store.set_setting("cloud_base_url", str(body["cloud_base_url"]).strip())
    if "cloud_model" in body:
        store.set_setting("cloud_model", str(body["cloud_model"]).strip())
    if "cloud_api_key" in body and body["cloud_api_key"] is not None:
        key_val = str(body["cloud_api_key"]).strip()
        if key_val != "__KEEP__":
            store.set_setting("cloud_api_key", key_val)
    return {"status": "saved", "settings": _masked_settings()}


@app.get("/api/v1/system/export")
async def export_all_data() -> JSONResponse:
    return JSONResponse(content=store.export_everything())


@app.get("/api/v1/health")
async def health() -> dict[str, Any]:
    wm_scene = world_model.get_3d_scene()
    return {
        "status": "ok",
        "version": __version__,
        "diffusion": await diffusion_runner.health(),
        "npu_audio": await npu_runner.health(),
        "npu_accelerator": await npu_accelerator.health(),
        "world_model": {
            "entities": len(wm_scene.nodes),
            "relations": len(wm_scene.edges),
            "open_loops": len(wm_scene.open_loops),
        },
        "graph_memory": {"status": "ready"},
        "deferred_daemon": deferred_daemon.get_status(),
        "thermal": {
            "temp_c": power_controller.current_temp_c,
            "state": power_controller.thermal_state,
            "background_safe": power_controller.is_safe_for_background()[0],
        },
        "ota": ota_updater.update_status,
    }


@app.post("/api/v1/system/models/{model_id}/download")
async def download_manifest_model(
    model_id: str,
    advanced_override: bool = False,
) -> dict[str, Any]:
    inventory = ota_updater.get_inventory()
    entry = next((m for m in inventory if str(m.get("id")) == model_id), None)
    if entry is None:
        raise HTTPException(404, f"Unknown model id: {model_id}")
    if entry.get("installed"):
        return {"status": "already_installed", "model_id": model_id, "name": entry.get("name", model_id)}
    if entry.get("downloading"):
        return {"status": "downloading", "model_id": model_id, "name": entry.get("name", model_id)}

    eff_override = advanced_override or bool(store.get_setting("advisor_advanced_override", False))
    advisor = analyze_host_models(inventory, profile="auto", models_dir=MODELS_DIR, advanced_override=eff_override)
    scored = next((m for m in advisor.get("scored_models", []) if str(m.get("id")) == model_id), None)
    if scored and scored.get("download_locked") and not eff_override:
        raise HTTPException(
            409,
            detail=f"Model '{model_id}' is RED-gated for this host ({scored.get('gate_reason') or 'insufficient RAM/disk'}). Enable advanced_override=true to force.",
        )
    if entry.get("hf_gated") and not str(store.get_setting("hf_token") or "").strip():
        raise HTTPException(
            401,
            detail=f"Model '{model_id}' requires a HuggingFace token (hf_gated). Save your HF token in Settings first.",
        )

    has_url = bool(str(entry.get("url") or "").strip())
    has_hf = bool(str(entry.get("hf_repo") or "").strip() and str(entry.get("filename") or "").strip())
    if not has_url and not has_hf:
        raise HTTPException(400, f"Model '{model_id}' does not have a download source configured.")

    async def _run_download() -> None:
        try:
            final_path = await ota_updater.download_model(
                entry,
                resolve_repo=True,
                advanced_override=eff_override,
            )
            if entry.get("role") == "llm":
                await _ensure_local_llama_running(final_path)
        except Exception as exc:
            logger.warning("Manual model download failed for %s: %s", model_id, exc)

    asyncio.create_task(_run_download())
    return {"status": "started", "model_id": model_id, "name": entry.get("name", model_id)}


@app.get("/api/v1/system/ota/status")
async def ota_status() -> dict[str, Any]:
    return {
        "updates": await ota_updater.check_github_updates(),
        "models": ota_updater.get_inventory(),
    }


@app.post("/api/v1/system/ota/apply")
async def ota_apply(bg: BackgroundTasks) -> dict[str, str]:
    bg.add_task(ota_updater.apply_full_update)
    return {"status": "started"}


@app.get("/api/v1/mascot/state")
async def get_mascot_state() -> dict[str, Any]:
    return event_bus.last_mascot_state


@app.post("/api/v1/mascot/state")
async def set_mascot_state(state: MascotStateEvent) -> dict[str, Any]:
    payload = state.model_dump()
    await event_bus.publish("mascot", payload)
    return payload


@app.websocket("/api/v1/ws")
async def telemetry_ws(ws: WebSocket) -> None:
    client_host = ws.client.host if ws.client else None
    allowed, status_code, _ = lan_manager.is_request_authorized(
        client_host,
        cookie_token=ws.cookies.get(LAN_COOKIE_NAME),
        bearer=ws.query_params.get("token"),
    )
    if not allowed:
        await ws.close(code=4400 + (status_code % 100))
        return
    await ws.accept()
    try:
        # Immediately hydrate new WebSocket clients (mobile browsers & OLED daemon) with current frog + swarm state
        await ws.send_json({"type": "mascot", "data": event_bus.last_mascot_state})
        metrics = swarm_orchestrator.get_metrics()
        await ws.send_json(
            {
                "type": "swarm_telemetry",
                "data": {
                    "active_count": len(metrics.get("active_agents") or []),
                    "running_count": sum(
                        1 for a in (metrics.get("active_agents") or []) if a.get("status") == "running"
                    ),
                    "standby_count": len(metrics.get("standby_agents") or []),
                    "tokens_per_sec": metrics.get("current_tps", 24.0),
                    "total_tokens": metrics.get("total_tokens", 0),
                    "agents": metrics.get("active_agents") or [],
                    "standby_agents": metrics.get("standby_agents") or [],
                    "recent_agents": metrics.get("recent_agents") or [],
                    "pending_approvals": metrics.get("pending_approvals") or [],
                },
            }
        )
        async for packet in event_bus.subscribe():
            await ws.send_json(packet)
    except WebSocketDisconnect:
        pass


@app.websocket("/api/v1/call/ws")
async def voice_call_ws(ws: WebSocket) -> None:
    client_host = ws.client.host if ws.client else None
    allowed, status_code, _ = lan_manager.is_request_authorized(
        client_host,
        cookie_token=ws.cookies.get(LAN_COOKIE_NAME),
        bearer=ws.query_params.get("token"),
    )
    if not allowed:
        await ws.close(code=4400 + (status_code % 100))
        return
    await voice_call_manager.handle_call_socket(ws)


def _register_universal_tool_handlers() -> None:
    """Bind Frogger's rich backend capability handlers onto tool_registry without duplicating business logic."""

    async def _handle_build_mini_app(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        prompt = str(args.get("prompt") or args.get("objective") or args.get("description") or "").strip()
        if not prompt:
            return _make_tool_result("build_mini_app", "Missing required 'prompt' argument.", ok=False, status="error", error="prompt required")
        body: dict[str, Any] = {
            "prompt": prompt,
            "slug": args.get("slug"),
            "title": args.get("title") or args.get("name"),
            "iterate": bool(args.get("iterate", False)),
        }
        res = await build_sandbox_app(body)
        slug = str(res.get("slug") or "")
        proxy_url = f"/api/v1/sandbox/apps/{slug}/proxy" if slug else ""
        handoff = _make_feature_handoff("build", title=str(body.get("title") or slug or "App Studio"), payload={"slug": slug, "url": proxy_url}, url=proxy_url)
        artifacts = list(res.get("artifacts") or [])
        if proxy_url and proxy_url not in artifacts:
            artifacts.append(proxy_url)
        return _make_tool_result(
            "build_mini_app",
            summary=str(res.get("output") or f"Built mini-app '{slug}'"),
            data=res,
            artifacts=artifacts,
            handoff=handoff,
        )

    async def _handle_deep_research(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        topic = str(args.get("topic") or args.get("query") or "").strip()
        if not topic:
            return _make_tool_result("deep_research", "Missing required 'topic' argument.", ok=False, status="error", error="topic required")
        body = {
            "topic": topic,
            "depth": str(args.get("depth") or "deep"),
            "sub_questions": args.get("sub_questions") or [],
            "conv_id": str(args.get("conv_id") or getattr(ctx, "conv_id", "")),
            "use_cloud": bool(args.get("use_cloud", getattr(ctx, "use_cloud", False))),
        }
        res = await lab_deep_research(body)
        handoff = _make_feature_handoff("research", title=str(res.get("title") or f"Deep Research: {topic}"), payload=res)
        return _make_tool_result(
            "deep_research",
            summary=str(res.get("summary") or f"Completed deep research on {topic}"),
            data=res,
            handoff=handoff,
        )

    async def _handle_explore_concept(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        topic = str(args.get("topic") or args.get("concept") or args.get("query") or "").strip()
        if not topic:
            return _make_tool_result("explore_concept", "Missing required 'topic' argument.", ok=False, status="error", error="topic required")
        body = {
            "topic": topic,
            "use_cloud": bool(args.get("use_cloud", getattr(ctx, "use_cloud", False))),
        }
        res = await lab_explore_world(body)
        handoff = _make_feature_handoff("explore", title=str(res.get("title") or f"Explore: {topic}"), payload=res)
        return _make_tool_result(
            "explore_concept",
            summary=str(res.get("summary") or f"Created navigable knowledge world for {topic}"),
            data=res,
            handoff=handoff,
        )

    async def _handle_browse_url(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        url = str(args.get("url") or "").strip()
        if not url:
            return _make_tool_result("browse_url", "Missing required 'url' argument.", ok=False, status="error", error="url required")
        task = str(args.get("task") or args.get("question") or args.get("prompt") or "Summarize key information from this page").strip()
        body = {
            "url": url,
            "task": task,
            "use_cloud": bool(args.get("use_cloud", getattr(ctx, "use_cloud", False))),
        }
        res = await lab_browser_run(body)
        status = str(res.get("status") or "completed")
        handoff = _make_feature_handoff("browser", title=str(res.get("title") or url), payload=res, url=url)
        return _make_tool_result(
            "browse_url",
            summary=str(res.get("summary") or f"Browsed {url}"),
            data=res,
            status=status,
            ok=(status == "completed"),
            handoff=handoff,
        )

    async def _handle_run_debate(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        topic = str(args.get("topic") or args.get("question") or "").strip()
        if not topic:
            return _make_tool_result("run_debate", "Missing required 'topic' argument.", ok=False, status="error", error="topic required")
        body = {
            "topic": topic,
            "rounds": int(args.get("rounds") or 2),
            "pro_role": str(args.get("pro_role") or "Architect"),
            "con_role": str(args.get("con_role") or "Red-Team Critic"),
        }
        res = await start_swarm_debate(body)
        handoff = _make_feature_handoff("debate", title=f"Debate: {topic}", payload=res)
        return _make_tool_result(
            "run_debate",
            summary=str(res.get("consensus") or f"Completed debate on {topic}"),
            data=res,
            handoff=handoff,
        )

    async def _handle_generate_image(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return _make_tool_result("generate_image", "Missing required 'prompt' argument.", ok=False, status="error", error="prompt required")
        body = {
            "prompt": prompt,
            "width": int(args.get("width") or 1024),
            "height": int(args.get("height") or 1024),
            "steps": int(args.get("steps") or 4),
            "seed": args.get("seed"),
            "model": args.get("model"),
        }
        res = await api_generate_image(body)
        url = str(res.get("url") or "")
        handoff = _make_feature_handoff("media", title="Generated Image", payload=res, url=url)
        return _make_tool_result(
            "generate_image",
            summary=f"Generated image: {url}" if url else "Generated image",
            data=res,
            artifacts=[url] if url else [],
            handoff=handoff,
        )

    async def _handle_generate_video(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return _make_tool_result("generate_video", "Missing required 'prompt' argument.", ok=False, status="error", error="prompt required")
        body = {
            "prompt": prompt,
            "duration_seconds": int(args.get("duration_seconds") or 5),
            "input_image_path": args.get("input_image_path"),
            "model": args.get("model"),
        }
        res = await api_generate_video(body)
        url = str(res.get("url") or "")
        handoff = _make_feature_handoff("media", title="Generated Video", payload=res, url=url)
        return _make_tool_result(
            "generate_video",
            summary=f"Generated video: {url}" if url else "Generated video",
            data=res,
            artifacts=[url] if url else [],
            handoff=handoff,
        )

    tool_registry.set_handler("build_mini_app", _handle_build_mini_app)
    tool_registry.set_handler("deep_research", _handle_deep_research)
    tool_registry.set_handler("explore_concept", _handle_explore_concept)
    tool_registry.set_handler("browse_url", _handle_browse_url)
    tool_registry.set_handler("run_debate", _handle_run_debate)
    tool_registry.set_handler("generate_image", _handle_generate_image)
    tool_registry.set_handler("generate_video", _handle_generate_video)


_register_universal_tool_handlers()
register_phase2_tools(
    tool_registry,
    world_model=world_model,
    graph_memory=graph_memory,
    deferred_daemon=deferred_daemon,
)
register_computer_tools(
    tool_registry,
    store=store,
    shell_tool=shell_tool,
    swarm=swarm_orchestrator,
    event_bus=event_bus,
    browser_manager=visual_browser_mgr,
)
app.include_router(
    build_systems_router(
        world_model=world_model,
        graph_memory=graph_memory,
        deferred_daemon=deferred_daemon,
        npu_accelerator=npu_accelerator,
        debate_engine=debate_engine,
        power_controller=power_controller,
        event_bus=event_bus,
    )
)
app.include_router(build_sites_router(DATA_DIR, store=store))
app.include_router(
    build_audio_overview_router(
        audio_overview_builder,
        store,
        event_bus,
        frogger_cfg.media_dir / "overviews",
    )
)
class _V4WorktreeAdapter:
    """Thin adapter connecting V4 router worktree requests to sandbox_tools."""

    def __init__(self, sandbox_dir: Path, fallback_repo: Path) -> None:
        self._sandbox_dir = sandbox_dir
        self._fallback_repo = fallback_repo

    def _repo_for(self, slug: str) -> Path:
        for cand in (
            self._sandbox_dir / "repos" / slug,
            self._sandbox_dir / "apps" / slug,
        ):
            if (cand / ".git").exists():
                return cand
        return self._fallback_repo

    async def create(self, slug: str, agent_id: str) -> dict[str, Any]:
        return await create_agent_worktree(self._repo_for(slug), agent_id)

    async def get_diff(self, slug: str, agent_id: str) -> dict[str, Any]:
        res = await get_worktree_diff(self._repo_for(slug), agent_id)
        if res.get("status") == "error" and "Worktree not found" in str(res.get("error") or ""):
            return {
                "slug": slug,
                "agent_id": agent_id,
                "status": "clean",
                "diff": "",
                "files": [],
                "summary": "Clean worktree (no active agent branch yet).",
            }
        return {"slug": slug, "agent_id": agent_id, **res}


async def _v4_diff_reviewer(
    slug: str,
    agent_id: str,
    diff_text: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    min_conf = int(payload.get("min_confidence", 65))
    res = await review_worktree_diff_with_confidence(
        diff_text,
        lambda p: _phase2_llm_call([{"role": "user", "content": p}], enable_thinking=False),
        min_confidence=min_conf,
    )
    return {"slug": slug, "agent_id": agent_id, "diff": diff_text, **res}


async def _v4_cad_renderer(body: dict[str, Any]) -> dict[str, Any]:
    source = str(body.get("code") or body.get("source") or body.get("script") or "").strip()
    if not source:
        source = "cube([10, 10, 10]);"
    return await cad_render(
        source,
        slug=str(body.get("slug") or "cad-model"),
        engine=str(body.get("engine") or "auto"),
        out_dir=DATA_DIR / "sandbox" / "cad",
        convert_glb=bool(body.get("convert_glb", True)),
    )


async def _v4_game_scaffolder(body: dict[str, Any]) -> dict[str, Any]:
    slug = str(body.get("slug") or "mini-game").strip() or "mini-game"
    title = str(body.get("title") or slug).strip() or slug
    engine = str(body.get("engine") or body.get("preset") or "phaser3").strip() or "phaser3"
    return await game_scaffold(
        slug,
        title,
        engine=engine,
        media_dir=frogger_cfg.media_dir,
        sandbox_dir=DATA_DIR / "sandbox",
    )


async def _v4_office_exporter(body: dict[str, Any]) -> dict[str, Any]:
    fmt = str(body.get("format") or body.get("fmt") or "docx").strip().lower()
    slug = str(body.get("slug") or body.get("title") or "document").strip() or "document"
    filename = str(body.get("filename") or f"{slug}.{fmt}")
    raw_content = body.get("content")
    content_dict = (
        raw_content
        if isinstance(raw_content, dict)
        else {"title": str(body.get("title") or slug), "body": str(raw_content or "")}
    )
    return await office_export(
        filename,
        fmt=fmt,
        content=content_dict,
        out_dir=frogger_cfg.media_dir / "office",
        convert_pdf=bool(body.get("convert_pdf", True)),
    )


async def _v4_motion_renderer(body: dict[str, Any]) -> dict[str, Any]:
    slug = str(body.get("slug") or body.get("title") or "motion-clip").strip() or "motion-clip"
    raw_params = body.get("params")
    params_dict: dict[str, Any] = (
        dict(raw_params)
        if isinstance(raw_params, dict)
        else {"title": str(body.get("title") or slug), "fps": int(body.get("fps") or 60)}
    )
    return await render_motion_explainer(
        slug,
        engine=str(body.get("engine") or "manim"),
        params=params_dict,
        script_source=body.get("script") or body.get("script_source"),
        out_format=str(body.get("out_format") or body.get("format") or "mp4"),
        media_dir=frogger_cfg.media_dir,
    )


async def _v4_audio_generator(body: dict[str, Any]) -> dict[str, Any]:
    mode = str(body.get("mode") or "music").strip().lower()
    default_model = "audio-ldm-sfx" if mode == "sfx" else "ace-step-1.5"
    return await diffusion_runner.generate_audio(
        prompt=str(body.get("prompt") or ""),
        model_id=str(body.get("model_id") or default_model),
        duration_sec=float(body.get("duration_sec") or 10.0),
        seed=int(body["seed"]) if body.get("seed") is not None else None,
    )


app.include_router(
    build_v4_router(
        V4RouterDeps(
            data_dir=DATA_DIR,
            sandbox_dir=DATA_DIR / "sandbox",
            media_dir=frogger_cfg.media_dir,
            store=store,
            event_bus=event_bus,
            lan_manager=lan_manager,
            mcp_bridge=mcp_bridge,
            tool_registry=tool_registry,
            skill_registry=skill_registry,
            deferred_daemon=deferred_daemon,
            browser_manager=visual_browser_mgr,
            worktree_manager=_V4WorktreeAdapter(DATA_DIR / "sandbox", _REPO_ROOT),
            diff_reviewer=_v4_diff_reviewer,
            cad_renderer=_v4_cad_renderer,
            game_scaffolder=_v4_game_scaffolder,
            office_exporter=_v4_office_exporter,
            motion_renderer=_v4_motion_renderer,
            audio_generator=_v4_audio_generator,
            llm_router=_get_llm_target,
        )
    )
)
app.include_router(
    build_mago_router(
        MagoRouterDeps(
            service=mago_studio_service,
            store=mago_project_store,
            event_bus=event_bus,
            media_root=mago_studio_service.media_root,
            llm_call=lambda p: _phase2_llm_call([{"role": "user", "content": p}], enable_thinking=False),
        )
    )
)


if WEBAPP_DIR.exists():
    if (WEBAPP_DIR / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=WEBAPP_DIR / "assets"), name="webapp_assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str) -> FileResponse:
        candidate = (WEBAPP_DIR / full_path).resolve()
        if full_path and candidate.is_relative_to(WEBAPP_DIR.resolve()) and candidate.is_file():
            return FileResponse(candidate)
        index_html = WEBAPP_DIR / "index.html"
        if not index_html.is_file() and (WEBAPP_DIR / "chat" / "code.html").is_file():
            index_html = WEBAPP_DIR / "chat" / "code.html"
        return FileResponse(index_html)
