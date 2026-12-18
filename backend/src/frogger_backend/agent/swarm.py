import ast
import asyncio
import difflib
import hashlib
import heapq
import json
import os
import re
import shlex
import tempfile
import time
import uuid
from collections import deque
from contextlib import AsyncExitStack, asynccontextmanager
from enum import Enum
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from frogger_backend.core.events import EventBus
from frogger_backend.core.store import DEFAULT_SYSTEM_PROMPT, prepend_system_prompt
from frogger_backend.orchestrator.computer_tools import get_computer_access_mode, resolve_host_path
from frogger_backend.orchestrator.tool_registry import ToolContext, safe_parse_tool_args
from frogger_backend.schemas.mascot import FrogActivity, MascotStateEvent


def _parse_tool_args_dict(raw_args: Any) -> dict[str, Any]:
    parsed, _ = safe_parse_tool_args(raw_args)
    return parsed if isinstance(parsed, dict) else {}


def _tool_result_to_text(res: Any) -> str:
    llm_c = getattr(res, "llm_content", None)
    if isinstance(llm_c, str) and llm_c:
        return llm_c
    if hasattr(res, "to_event_dict") and callable(res.to_event_dict):
        return json.dumps(res.to_event_dict(), default=str)
    if isinstance(res, (dict, list)):
        return json.dumps(res, default=str)
    return str(res)


class AgentRole(str, Enum):
    CLONE = "clone"
    CODER = "coder"
    IMAGE = "image"
    VIDEO = "video"
    VOICE = "voice"
    SYSOP = "sysop"
    RESEARCHER = "researcher"
    BROWSER = "browser"
    NOTEBOOK = "notebook"
    SELF_CODE = "self_code"


CANONICAL_ROLES: list[str] = [r.value for r in AgentRole]

CAPABILITY_TIERS: dict[str, str] = {
    "clone": "L0 (Read/Reason)",
    "researcher": "L0 (Read/Reason)",
    "image": "L1 (Generate/Sandbox-Light)",
    "video": "L1 (Generate/Sandbox-Light)",
    "voice": "L1 (Generate/Sandbox-Light)",
    "notebook": "L1 (Generate/Sandbox-Light)",
    "coder": "L2 (Workspace Write)",
    "browser": "L2/L3 (External Read - Gated Offline)",
    "sysop": "L3 (Host Exec - Gated)",
    "self_code": "L4 (Self-Code - Gated)",
}

_SENSITIVE_DB_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".db-wal", ".db-shm"}


def _is_sensitive_self_code_path(target: Path, repo_root: Path) -> bool:
    """Return True if target escapes repo_root or points to sensitive files (.git/, .env, *.db)."""
    if not target.is_relative_to(repo_root):
        return True
    rel_parts = target.relative_to(repo_root).parts
    if any(part == ".git" for part in rel_parts):
        return True
    name_low = target.name.lower()
    if name_low == ".env" or name_low.startswith(".env."):
        return True
    if target.suffix.lower() in _SENSITIVE_DB_SUFFIXES or name_low.endswith(".db"):
        return True
    return False


def _extract_candidate_repo_path(objective: str, repo_root: Path) -> str | None:
    """Extract an existing relative file path mentioned in objective, if present."""
    for match in re.findall(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9_-]+", objective):
        cleaned = match.lstrip("/")
        try:
            cand = (repo_root / cleaned).resolve()
        except Exception:
            continue
        if cand.is_relative_to(repo_root) and cand.is_file():
            return str(cand.relative_to(repo_root))
    return None


def _extract_candidate_host_path(objective: str) -> str | None:
    """Extract an existing absolute or home-relative host file path from objective."""
    patterns = (
        r'[A-Za-z]:[\\/][^ \n\r\t"\'<>|?*]+',
        r'~/[^ \n\r\t"\']+',
        r'(?<![A-Za-z0-9_:])/[A-Za-z0-9_.-][^ \n\r\t"\']*',
    )
    for pat in patterns:
        for match in re.findall(pat, objective):
            cleaned = match.rstrip(".,;:)")
            try:
                cand = resolve_host_path(cleaned)
            except Exception:
                continue
            if cand.is_file():
                return str(cand)
    return None


def _resolve_self_code_target(raw_path: str, repo_root: Path, mode: str) -> tuple[Path, str]:
    """Resolve a target file path for L4 Self-Code / computer editing."""
    raw = str(raw_path or "").strip()
    if not raw:
        raise ValueError("Empty target path.")
    if mode == "full_auto":
        is_explicit_host = (
            raw.startswith("~")
            or raw.startswith("/")
            or (len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha())
            or Path(raw).is_absolute()
        )
        if not is_explicit_host:
            repo_cand = (repo_root / raw).resolve()
            if repo_cand.is_file() or not Path(raw).drive:
                target = repo_cand
                display_rel = raw
            else:
                target = resolve_host_path(raw)
                display_rel = str(target)
        else:
            target = resolve_host_path(raw)
            display_rel = (
                str(target.relative_to(repo_root)) if target.is_relative_to(repo_root) else str(target)
            )
        if target.is_relative_to(repo_root):
            rel_parts = target.relative_to(repo_root).parts
            if any(part == ".git" for part in rel_parts) or target.suffix.lower() in _SENSITIVE_DB_SUFFIXES:
                raise ValueError(f"Rejected internal git or live SQLite target path: {display_rel}")
        return target, display_rel

    rel = raw.lstrip("/")
    target = (repo_root / rel).resolve()
    if _is_sensitive_self_code_path(target, repo_root):
        raise ValueError(f"Rejected sensitive or unsafe target path: {rel}")
    if not target.is_file():
        raise ValueError(f"Rejected missing target path: {rel}")
    return target, rel


def resolve_repo_root() -> Path:
    """Resolve Frogger 1 repository root safely for both source checkouts and /opt/frogger-1."""
    env_dir = os.environ.get("FROGGER_REPO_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    # swarm.py lives at <repo>/backend/src/frogger_backend/agent/swarm.py -> parents[4] is <repo>
    checkout_root = Path(__file__).resolve().parents[4]
    if (checkout_root / "backend").is_dir() or (checkout_root / "ui").is_dir():
        return checkout_root
    return Path("/opt/frogger-1").resolve()


class AgentSpawnSpec(BaseModel):
    role: AgentRole
    name: str
    objective: str
    system_persona: str | None = None
    priority: int = 5
    can_spawn_children: bool = True
    tools_enabled: bool = True
    require_approval: bool | None = None
    target_slug: str | None = None
    model_id: str | None = None
    conv_id: str | None = None
    project_id: str | None = None
    surface: str = "swarm"
    retain_on_standby: bool = False
    retention_mode: str = "ephemeral"
    standby_id: str | None = None
    max_tokens: int | None = None
    enable_thinking: bool | None = None


def infer_activity_phase(
    role: str,
    objective: str = "",
    tool_name: str = "",
    status: str = "running",
) -> str:
    """Classify runtime agent/tool task into a clean 3D workstation attribute bucket."""
    st = str(status or "running").lower()
    if st in ("awaiting_approval", "waiting_approval"):
        return "reviewing"
    if st == "standby":
        return "standby"
    tool_low = str(tool_name or "").lower()
    obj_low = str(objective or "").lower()
    role_low = str(role or "").lower()
    combined = f"{tool_low} {obj_low}"

    if role_low == "voice" or any(k in combined for k in ("voice", "call", "kokoro", "moonshine", "tts", "audio", "music", "synth")):
        return "voice"
    if role_low in ("image", "video") or any(k in combined for k in ("generate_image", "generate_video", "flux", "wan", "diffusion", "render", "storyboard", "sprite")):
        return "rendering"
    if role_low == "self_code" or any(k in combined for k in ("review", "audit", "qc", "inspect", "diff", "verify", "test", "pytest")):
        return "reviewing"
    if role_low == "sysop" or any(k in combined for k in ("host_shell", "shell", "terminal", "command", "process", "sysop")):
        return "shell"
    if role_low in ("researcher", "browser") or any(k in combined for k in ("research", "browse", "search", "web", "scrape", "explore", "fetch")):
        return "researching"
    if role_low in ("coder", "notebook") or any(k in combined for k in ("code", "script", "python", "app", "mini_app", "fs_write", "fs_edit", "build", "fix")):
        return "coding"
    if any(k in combined for k in ("memory", "world", "graph", "wm_", "gm_", "knowledge")):
        return "memory"
    return "thinking"


class AgentResult(BaseModel):
    agent_id: str
    name: str
    role: AgentRole
    status: str
    output: str
    artifacts: list[str] = Field(default_factory=list)
    tokens_used: int = 0
    elapsed_sec: float = 0.0
    model_id: str = ""
    route_used: str = "local"


class AdaptiveThroughputGate:
    """Priority-aware AIMD concurrency gate for local LLM vs cloud requests.

    - Uses a heapq priority queue so interactive Chat/Voice (priority=100) preempt
      background Swarm tasks (default priority=5).
    - Scales effective local LLM slots via AIMD bounded by `max_local_llm_slots` (1..4).
    - Tracks decode-only tokens/sec when available.
    """

    def __init__(
        self,
        min_tps: float = 8.0,
        max_local_llm_slots: int = 2,
        max_cloud_slots: int = 6,
    ) -> None:
        self.min_tps = min_tps
        self.max_local_llm_slots = max(1, min(4, int(max_local_llm_slots)))
        self.max_cloud_slots = max(1, int(max_cloud_slots))
        self._target_local_slots: int = self.max_local_llm_slots
        self._good_streak: int = 0
        self.current_tps: float = 24.0
        self.tps_history: list[dict[str, float]] = []
        self._active_slots: int = 0
        self._active_cloud_slots: int = 0
        self._wait_seq: int = 0
        self._local_waiters: list[tuple[int, int, asyncio.Event, list[bool]]] = []
        self._cloud_waiters: list[tuple[int, int, asyncio.Event, list[bool]]] = []
        self._lock = asyncio.Lock()

    def set_max_local_slots(self, max_slots: int) -> int:
        clamped = max(1, min(4, int(max_slots)))
        self.max_local_llm_slots = clamped
        self._target_local_slots = max(1, min(self._target_local_slots, clamped))
        return clamped

    def _effective_local_limit(self, priority: int) -> int:
        if priority >= 100:
            return max(1, self.max_local_llm_slots)
        if self.current_tps < self.min_tps:
            return 1
        return max(1, min(self._target_local_slots, self.max_local_llm_slots))

    def record_sample(
        self,
        tokens: int,
        elapsed_sec: float,
        is_cloud: bool = False,
        decode_tps: float | None = None,
    ) -> None:
        if is_cloud:
            return
        instant_tps: float | None = None
        if decode_tps is not None and decode_tps > 0.0:
            instant_tps = float(decode_tps)
        elif tokens > 0 and elapsed_sec > 0.05:
            instant_tps = tokens / elapsed_sec
        if instant_tps is None:
            return
        self.current_tps = round((self.current_tps * 0.65) + (instant_tps * 0.35), 2)
        self.tps_history.append({"t": round(time.time(), 1), "tps": self.current_tps})
        if len(self.tps_history) > 120:
            del self.tps_history[:-120]
        # AIMD slot scaling
        if self.current_tps < self.min_tps:
            self._good_streak = 0
            self._target_local_slots = max(1, self._target_local_slots // 2)
        elif self.current_tps >= self.min_tps * 1.35:
            self._good_streak += 1
            if self._good_streak >= 2 and self._target_local_slots < self.max_local_llm_slots:
                self._target_local_slots += 1
                self._good_streak = 0
        else:
            self._good_streak = 0

    def _wake_waiters_locked(self, is_cloud: bool) -> None:
        heap = self._cloud_waiters if is_cloud else self._local_waiters
        while heap:
            neg_prio, seq, ev, state = heap[0]
            if state[0]:  # cancelled
                heapq.heappop(heap)
                continue
            prio = -neg_prio
            if is_cloud:
                if self._active_cloud_slots >= self.max_cloud_slots:
                    break
                heapq.heappop(heap)
                self._active_cloud_slots += 1
                state[1] = True  # granted
                ev.set()
            else:
                limit = self._effective_local_limit(prio)
                if self._active_slots >= limit:
                    break
                heapq.heappop(heap)
                self._active_slots += 1
                state[1] = True  # granted
                ev.set()

    async def acquire(self, is_cloud: bool = False, priority: int = 5) -> None:
        async with self._lock:
            if is_cloud:
                if not self._cloud_waiters and self._active_cloud_slots < self.max_cloud_slots:
                    self._active_cloud_slots += 1
                    return
                ev = asyncio.Event()
                state = [False, False]  # [cancelled, granted]
                self._wait_seq += 1
                heapq.heappush(self._cloud_waiters, (-int(priority), self._wait_seq, ev, state))
            else:
                limit = self._effective_local_limit(priority)
                if not self._local_waiters and self._active_slots < limit:
                    self._active_slots += 1
                    return
                ev = asyncio.Event()
                state = [False, False]
                self._wait_seq += 1
                heapq.heappush(self._local_waiters, (-int(priority), self._wait_seq, ev, state))
        try:
            await ev.wait()
        except asyncio.CancelledError:
            async with self._lock:
                state[0] = True
                if state[1]:
                    if is_cloud:
                        self._active_cloud_slots = max(0, self._active_cloud_slots - 1)
                    else:
                        self._active_slots = max(0, self._active_slots - 1)
                    self._wake_waiters_locked(is_cloud)
            raise

    async def release(self, is_cloud: bool = False) -> None:
        async with self._lock:
            if is_cloud:
                self._active_cloud_slots = max(0, self._active_cloud_slots - 1)
            else:
                self._active_slots = max(0, self._active_slots - 1)
            self._wake_waiters_locked(is_cloud)

    @asynccontextmanager
    async def slot(self, is_cloud: bool = False, priority: int = 5):
        await self.acquire(is_cloud=is_cloud, priority=priority)
        try:
            yield
        finally:
            await self.release(is_cloud=is_cloud)


ThroughputGate = AdaptiveThroughputGate


class FroggerSwarmOrchestrator:
    def __init__(
        self,
        event_bus: EventBus,
        llama_url: str,
        diffusion_runner: Any,
        npu_runner: Any,
        app_builder: Any,
        shell_tool: Any,
        state_store: Any = None,
        min_tokens_per_sec: float = 8.0,
        max_depth: int = 6,
        llm_router: Any = None,
        model_catalog_fn: Any = None,
        tool_registry: Any = None,
        model_lease: Any = None,
        skill_registry: Any = None,
        llm_http: httpx.AsyncClient | None = None,
        external_http: httpx.AsyncClient | None = None,
    ) -> None:
        self._events = event_bus
        self._llama_url = llama_url.rstrip("/")
        self._diffusion = diffusion_runner
        self._npu = npu_runner
        self._app_builder = app_builder
        self._shell = shell_tool
        self._store = state_store
        self._max_depth = max_depth
        self._llm_router = llm_router
        self._model_catalog_fn = model_catalog_fn
        self._tool_registry = tool_registry
        self._model_lease = model_lease
        self._skill_registry = skill_registry
        init_concurrency = 2
        if self._store is not None and hasattr(self._store, "get_setting"):
            try:
                init_concurrency = int(self._store.get_setting("swarm_max_concurrency", 2))
            except Exception:
                init_concurrency = 2
        self._gate = AdaptiveThroughputGate(
            min_tps=min_tokens_per_sec, max_local_llm_slots=init_concurrency
        )
        self._tool_io_sem = asyncio.Semaphore(8)
        self._active_agents: dict[str, dict[str, Any]] = {}
        self._standby_agents: dict[str, dict[str, Any]] = {}
        self._agent_tasks: dict[str, asyncio.Task[Any]] = {}
        self._recent_agents: deque[dict[str, Any]] = deque(maxlen=40)
        self._pause_events: dict[str, asyncio.Event] = {}
        self._cancel_flags: set[str] = set()
        self._dismissed_ids: set[str] = set()
        self._steering_queues: dict[str, list[str]] = {}
        self._agent_slot_pools: dict[str, bool] = {}
        self._approval_futures: dict[str, asyncio.Future[tuple[bool, str | None]]] = {}
        self._pending_approvals: dict[str, dict[str, Any]] = {}
        self._shared_workspace: dict[str, Any] = {}
        self._total_tokens: int = 0
        self._load_standby_agents_from_store()
        self._owns_llm_http = llm_http is None
        self._owns_external_http = external_http is None
        self._http = llm_http or httpx.AsyncClient(timeout=300.0)
        self._external_http = external_http or httpx.AsyncClient(timeout=30.0, follow_redirects=True)

    def set_tool_registry(self, registry: Any) -> None:
        self._tool_registry = registry

    def set_model_lease(self, model_lease: Any) -> None:
        self._model_lease = model_lease

    def set_skill_registry(self, skill_registry: Any) -> None:
        self._skill_registry = skill_registry

    def set_http_clients(
        self,
        llm_http: httpx.AsyncClient | None = None,
        external_http: httpx.AsyncClient | None = None,
    ) -> None:
        if llm_http is not None:
            self._http = llm_http
            self._owns_llm_http = False
        if external_http is not None:
            self._external_http = external_http
            self._owns_external_http = False

    def set_max_concurrency(self, max_slots: int) -> int:
        return self._gate.set_max_local_slots(max_slots)

    def _get_model_lease(self) -> Any:
        if self._model_lease is not None:
            return self._model_lease
        if self._tool_registry is not None:
            return getattr(self._tool_registry, "model_lease", None) or getattr(
                self._tool_registry, "_model_lease", None
            )
        return None

    async def shutdown(self) -> None:
        for aid, task in list(self._agent_tasks.items()):
            if not task.done():
                task.cancel()
        if self._owns_llm_http:
            await self._http.aclose()
        if self._owns_external_http:
            await self._external_http.aclose()

    def get_available_models(self) -> list[dict[str, Any]]:
        if callable(self._model_catalog_fn):
            try:
                models = self._model_catalog_fn()
                if isinstance(models, list):
                    return models
            except Exception:
                pass
        return [
            {
                "id": "qwen4-35b-a3b",
                "name": "Qwen4-35B-A3B",
                "role": "llm",
                "route": "local",
                "installed": True,
            }
        ]

    def build_spawn_tool_schema(self) -> dict[str, Any]:
        catalog = self.get_available_models()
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

        item_props: dict[str, Any] = {
            "role": {"type": "string", "enum": CANONICAL_ROLES},
            "name": {"type": "string"},
            "objective": {"type": "string"},
            "system_persona": {"type": "string"},
            "priority": {"type": "integer"},
            "retain_on_standby": {
                "type": "boolean",
                "description": "Set true to keep this frog on standby after finishing instead of despawning.",
            },
            "retention_mode": {
                "type": "string",
                "enum": ["ephemeral", "project", "chat"],
                "description": "Standby scope when retained: 'project' or 'chat'.",
            },
        }
        if model_ids:
            item_props["model_id"] = {
                "type": "string",
                "enum": model_ids,
                "description": "Optional installed local LLM or configured cloud model ID for this sub-agent.",
            }
        else:
            item_props["model_id"] = {
                "type": "string",
                "description": "Optional model ID for this sub-agent.",
            }

        return {
            "type": "function",
            "function": {
                "name": "spawn_agents",
                "description": (
                    "Spawn specialized sub-agents in parallel. Optionally specify model_id "
                    "to route a sub-agent to a specific local or configured cloud model."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agents": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": item_props,
                                "required": ["role", "name", "objective"],
                            },
                        }
                    },
                    "required": ["agents"],
                },
            },
        }

    def resolve_model_target(self, model_id: str | None = None) -> tuple[str, dict[str, str], str, bool]:
        """Resolve a requested model_id to (url, headers, resolved_model, is_cloud)."""
        requested = str(model_id or "").strip()
        if requested == "tool-exec":
            requested = ""
        catalog = self.get_available_models()
        matched_entry = next(
            (m for m in catalog if str(m.get("id") or "").strip() == requested),
            None,
        ) if requested else None

        settings = self._store.get_all_settings() if self._store else {}
        cloud_allowed = (
            settings.get("cloud_routing_mode") == "allow_cloud"
            and bool(str(settings.get("cloud_base_url", "")).strip())
            and bool(str(settings.get("cloud_api_key", "")).strip())
        )
        configured_cloud_model = str(settings.get("cloud_model", "")).strip()

        wants_cloud = False
        clean_requested = requested
        if requested:
            if requested.startswith("cloud:"):
                wants_cloud = True
                clean_requested = requested[len("cloud:"):].strip() or configured_cloud_model or "cloud-default"
            elif matched_entry and str(matched_entry.get("route", "")).lower() == "cloud":
                wants_cloud = True
            elif cloud_allowed and configured_cloud_model and requested == configured_cloud_model:
                wants_cloud = True

        if wants_cloud:
            if callable(self._llm_router):
                url, headers, resolved_model, is_cloud = self._llm_router(
                    use_cloud=True, default_model=clean_requested
                )
                return url, headers, resolved_model, bool(is_cloud)
            if cloud_allowed:
                base = str(settings["cloud_base_url"]).strip().rstrip("/")
                if not base.endswith("/v1"):
                    base = f"{base}/v1"
                headers = {"Authorization": f"Bearer {str(settings['cloud_api_key']).strip()}"}
                resolved = clean_requested or configured_cloud_model or "qwen4-35b-a3b"
                return f"{base}/chat/completions", headers, resolved, True

        default_local = requested
        if not default_local:
            local_llm = next(
                (
                    str(m.get("id"))
                    for m in catalog
                    if str(m.get("route", "local")).lower() == "local"
                    and str(m.get("role", "")).lower() in ("llm", "chat")
                    and m.get("id")
                ),
                "qwen4-35b-a3b",
            )
            default_local = local_llm
        return f"{self._llama_url}/v1/chat/completions", {}, default_local, False

    def get_pending_approvals(self) -> list[dict[str, Any]]:
        return list(self._pending_approvals.values())

    def _load_standby_agents_from_store(self) -> None:
        if self._store is None or not hasattr(self._store, "list_standby_agents"):
            return
        try:
            for row in self._store.list_standby_agents():
                aid = str(row.get("id") or "").strip()
                if not aid:
                    continue
                role = str(row.get("role") or "clone")
                self._standby_agents[aid] = {
                    "id": aid,
                    "parent_id": "standby",
                    "name": str(row.get("name") or f"{role.title()} Frog"),
                    "role": role,
                    "tier": CAPABILITY_TIERS.get(role, "L0"),
                    "objective": str(row.get("objective") or "Standing by at workstation"),
                    "system_persona": str(row.get("system_persona") or ""),
                    "model_id": str(row.get("model_id") or ""),
                    "retention_mode": str(row.get("retention_mode") or "project"),
                    "retain_on_standby": True,
                    "conv_id": str(row.get("conv_id") or ""),
                    "project_id": str(row.get("project_id") or ""),
                    "last_summary": str(row.get("last_summary") or ""),
                    "source_surface": str(row.get("surface") or "swarm"),
                    "status": "standby",
                    "activity_phase": "standby",
                    "current_tool": "",
                    "tokens": 0,
                    "updated_at": row.get("updated_at"),
                }
        except Exception:
            pass

    def get_metrics(self) -> dict[str, Any]:
        return {
            "current_tps": self._gate.current_tps,
            "tps_history": self._gate.tps_history,
            "total_tokens": self._total_tokens,
            "active_agents": list(self._active_agents.values()),
            "standby_agents": list(self._standby_agents.values()),
            "recent_agents": list(self._recent_agents),
            "pending_approvals": self.get_pending_approvals(),
            "shared_workspace": self._shared_workspace,
        }

    async def retain_agent(
        self,
        agent_id: str | None = None,
        *,
        name: str | None = None,
        role: str = "clone",
        objective: str = "",
        system_persona: str = "",
        model_id: str = "",
        retention_mode: str = "project",
        conv_id: str = "",
        project_id: str = "",
        surface: str = "swarm",
    ) -> dict[str, Any]:
        """Promote an active/recent agent or create a retained specialist on standby."""
        aid = (agent_id or f"standby-{role}-{uuid.uuid4().hex[:6]}").strip()
        active = self._active_agents.get(aid)
        recent = next((r for r in self._recent_agents if r.get("id") == aid), None)
        base = active or recent or self._standby_agents.get(aid) or {}

        final_name = (name or base.get("name") or f"{role.title()} Frog").strip()
        final_role = str(base.get("role") or role or "clone").strip().lower()
        final_obj = (objective or base.get("objective") or f"Standing by for {retention_mode}").strip()
        final_persona = (system_persona or base.get("system_persona") or "").strip()
        final_model = (model_id or base.get("model_id") or "").strip()
        final_conv = (conv_id or base.get("conv_id") or "").strip()
        final_proj = (project_id or base.get("project_id") or "").strip()
        final_summary = str(base.get("output") or base.get("last_summary") or "")[:1200]
        final_surface = str(base.get("source_surface") or surface or "swarm").strip()

        if active is not None:
            active["retain_on_standby"] = True
            active["retention_mode"] = retention_mode
            if name:
                active["name"] = final_name
            if objective:
                active["objective"] = final_obj
            if final_conv:
                active["conv_id"] = final_conv
            if final_proj:
                active["project_id"] = final_proj

        entry = {
            "id": aid,
            "parent_id": base.get("parent_id") or "standby",
            "name": final_name,
            "role": final_role,
            "tier": CAPABILITY_TIERS.get(final_role, "L0"),
            "objective": final_obj,
            "system_persona": final_persona,
            "model_id": final_model,
            "retention_mode": retention_mode,
            "retain_on_standby": True,
            "conv_id": final_conv,
            "project_id": final_proj,
            "last_summary": final_summary,
            "source_surface": final_surface,
            "status": "standby" if active is None else active.get("status", "running"),
            "activity_phase": "standby" if active is None else active.get("activity_phase", "thinking"),
            "current_tool": "",
            "tokens": int(base.get("tokens") or 0),
            "updated_at": round(time.time(), 3),
        }
        if active is None:
            self._standby_agents[aid] = entry
        if self._store is not None and hasattr(self._store, "upsert_standby_agent"):
            self._store.upsert_standby_agent(
                agent_id=aid,
                name=final_name,
                role=final_role,
                objective=final_obj,
                system_persona=final_persona,
                model_id=final_model,
                retention_mode=retention_mode,
                conv_id=final_conv,
                project_id=final_proj,
                last_summary=final_summary,
                surface=final_surface,
            )
        await self._broadcast_swarm_state()
        return entry

    async def dismiss_agent(self, agent_id: str) -> None:
        """Dismiss a standby or active agent from the studio cleanly."""
        self._standby_agents.pop(agent_id, None)
        if self._store is not None and hasattr(self._store, "remove_standby_agent"):
            self._store.remove_standby_agent(agent_id)
        if agent_id in self._active_agents:
            self._dismissed_ids.add(agent_id)
            self._active_agents[agent_id]["retain_on_standby"] = False
            self.cancel_agent(agent_id)
        await self._broadcast_swarm_state()

    async def assign_standby_agent(
        self,
        agent_id: str,
        objective: str,
        *,
        conv_id: str | None = None,
        project_id: str | None = None,
    ) -> AgentResult | None:
        """Wake a standby frog into active work on a new objective, then return it to standby."""
        sb = self._standby_agents.get(agent_id)
        if sb is None and self._store is not None and hasattr(self._store, "get_standby_agent"):
            sb = self._store.get_standby_agent(agent_id)
        if sb is None:
            return None
        try:
            role_enum = AgentRole(str(sb.get("role") or "clone"))
        except ValueError:
            role_enum = AgentRole.CLONE
        spec = AgentSpawnSpec(
            role=role_enum,
            name=str(sb.get("name") or f"{role_enum.value.title()} Frog"),
            objective=objective,
            system_persona=sb.get("system_persona") or None,
            model_id=sb.get("model_id") or None,
            conv_id=conv_id or sb.get("conv_id") or None,
            project_id=project_id or sb.get("project_id") or None,
            surface=str(sb.get("source_surface") or sb.get("surface") or "swarm"),
            retain_on_standby=True,
            retention_mode=str(sb.get("retention_mode") or "project"),
            standby_id=agent_id,
        )
        results = await self.spawn_batch([spec], depth=0, parent_id="standby")
        return results[0] if results else None

    @asynccontextmanager
    async def track_tool_worker(
        self,
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        surface: str = "chat",
        conv_id: str = "",
        project_id: str = "",
    ):
        """Temporarily manifest a dynamically spawned frog worker while a chat/voice/lab tool runs."""
        tname = str(tool_name or "tool")
        phase = infer_activity_phase("clone", objective=tname, tool_name=tname, status="running")
        role_map = {
            "researching": "researcher",
            "coding": "coder",
            "rendering": "image",
            "voice": "voice",
            "shell": "sysop",
            "reviewing": "self_code",
            "memory": "clone",
            "thinking": "clone",
        }
        inferred_role = role_map.get(phase, "clone")
        if "video" in tname.lower():
            inferred_role = "video"
        elif "browse" in tname.lower():
            inferred_role = "browser"
        elif "python" in tname.lower():
            inferred_role = "notebook"

        summary_arg = ""
        if isinstance(args, dict):
            for k in ("topic", "query", "prompt", "objective", "command", "path", "url", "concept", "name"):
                v = args.get(k)
                if isinstance(v, str) and v.strip():
                    summary_arg = v.strip()[:90]
                    break
        worker_id = f"tool-{inferred_role}-{uuid.uuid4().hex[:6]}"
        friendly_name = tname.replace("_", " ").title()
        self._active_agents[worker_id] = {
            "id": worker_id,
            "parent_id": f"{surface}_tool",
            "name": f"{friendly_name}",
            "role": inferred_role,
            "tier": CAPABILITY_TIERS.get(inferred_role, "L0"),
            "depth": 0,
            "priority": 100 if surface in ("chat", "voice") else 10,
            "objective": summary_arg or f"Running {tname}",
            "conv_id": conv_id or "",
            "project_id": project_id or "",
            "source_surface": surface,
            "current_tool": tname,
            "activity_phase": phase,
            "retain_on_standby": False,
            "retention_mode": "ephemeral",
            "worker_kind": "tool",
            "model_id": "tool-exec",
            "route_used": "local",
            "pending_steers": 0,
            "status": "running",
            "tokens": 0,
            "started_at": round(time.time(), 3),
        }
        await self._broadcast_swarm_state()
        t0 = time.perf_counter()
        status = "completed"
        try:
            yield worker_id
        except Exception:
            status = "failed"
            raise
        finally:
            info = self._active_agents.pop(worker_id, None) or {}
            self._recent_agents.appendleft(
                {
                    "id": worker_id,
                    "parent_id": f"{surface}_tool",
                    "name": info.get("name", friendly_name),
                    "role": inferred_role,
                    "tier": CAPABILITY_TIERS.get(inferred_role, "L0"),
                    "objective": info.get("objective", ""),
                    "conv_id": conv_id or "",
                    "project_id": project_id or "",
                    "source_surface": surface,
                    "current_tool": tname,
                    "activity_phase": phase,
                    "status": status,
                    "output": f"Finished {tname}",
                    "artifacts": [],
                    "tokens": 0,
                    "elapsed_sec": round(time.perf_counter() - t0, 2),
                    "finished_at": round(time.time(), 3),
                }
            )
            if bool(info.get("retain_on_standby")):
                self._transition_to_standby(
                    worker_id,
                    info,
                    role_val=inferred_role,
                    default_name=friendly_name,
                    default_objective=info.get("objective", ""),
                    resolved_model="",
                    system_persona="",
                    last_summary=f"Finished {tname}",
                    surface=surface,
                )
            await self._broadcast_swarm_state()

    def _transition_to_standby(
        self,
        agent_id: str,
        info: dict[str, Any],
        *,
        role_val: str,
        default_name: str,
        default_objective: str,
        resolved_model: str,
        system_persona: str,
        last_summary: str,
        surface: str,
    ) -> None:
        rmode = str(info.get("retention_mode") or "project")
        if rmode == "ephemeral":
            rmode = "project"
        name_val = str(info.get("name") or default_name)
        obj_val = str(info.get("objective") or default_objective)
        conv_val = str(info.get("conv_id") or "")
        proj_val = str(info.get("project_id") or "")
        surf_val = str(info.get("source_surface") or surface or "swarm")
        self._standby_agents[agent_id] = {
            "id": agent_id,
            "parent_id": "standby",
            "name": name_val,
            "role": role_val,
            "tier": CAPABILITY_TIERS.get(role_val, "L0"),
            "objective": obj_val,
            "system_persona": system_persona,
            "model_id": resolved_model,
            "retention_mode": rmode,
            "retain_on_standby": True,
            "conv_id": conv_val,
            "project_id": proj_val,
            "last_summary": last_summary,
            "source_surface": surf_val,
            "status": "standby",
            "activity_phase": "standby",
            "current_tool": "",
            "tokens": int(info.get("tokens") or 0),
            "updated_at": round(time.time(), 3),
        }
        if self._store is not None and hasattr(self._store, "upsert_standby_agent"):
            self._store.upsert_standby_agent(
                agent_id=agent_id,
                name=name_val,
                role=role_val,
                objective=obj_val,
                system_persona=system_persona,
                model_id=resolved_model,
                retention_mode=rmode,
                conv_id=conv_val,
                project_id=proj_val,
                last_summary=last_summary,
                surface=surf_val,
            )

    def pause_agent(self, agent_id: str) -> None:
        if agent_id in self._pause_events:
            self._pause_events[agent_id].clear()
            if agent_id in self._active_agents:
                self._active_agents[agent_id]["status"] = "paused"

    def resume_agent(self, agent_id: str) -> None:
        if agent_id in self._pause_events:
            self._pause_events[agent_id].set()
            if agent_id in self._active_agents:
                self._active_agents[agent_id]["status"] = "running"

    def cancel_agent(self, agent_id: str) -> None:
        self._cancel_flags.add(agent_id)
        if agent_id in self._pause_events:
            self._pause_events[agent_id].set()
        if agent_id in self._approval_futures and not self._approval_futures[agent_id].done():
            self._approval_futures[agent_id].set_result((False, None))
        task = self._agent_tasks.get(agent_id)
        if task is not None and not task.done():
            task.cancel()
        for cid, info in list(self._active_agents.items()):
            if info.get("parent_id") == agent_id and cid not in self._cancel_flags:
                self.cancel_agent(cid)

    async def steer_agent(self, agent_id: str, note: str) -> dict[str, Any]:
        clean = str(note or "").strip()
        if not clean:
            return {
                "status": "ignored",
                "agent_id": agent_id,
                "queued": False,
                "pending_steers": len(self._steering_queues.get(agent_id, [])),
            }
        if agent_id not in self._active_agents:
            return {
                "status": "not_active",
                "agent_id": agent_id,
                "queued": False,
                "pending_steers": 0,
            }
        queue = self._steering_queues.setdefault(agent_id, [])
        queue.append(clean)
        self._active_agents[agent_id]["pending_steers"] = len(queue)
        await self._emit_agent_log(agent_id, f"[USER STEER] {clean}", kind="steer")
        await self._broadcast_swarm_state()
        return {
            "status": "queued",
            "agent_id": agent_id,
            "queued": True,
            "pending_steers": len(queue),
        }

    async def steer_all_active(self, note: str, conv_id: str | None = None) -> list[str]:
        clean = str(note or "").strip()
        if not clean:
            return []
        steered_ids: list[str] = []
        terminal_statuses = {"completed", "failed", "cancelled", "rejected"}
        for aid, info in list(self._active_agents.items()):
            if info.get("status") in terminal_statuses:
                continue
            if conv_id is not None and info.get("conv_id") != conv_id:
                continue
            res = await self.steer_agent(aid, clean)
            if res.get("queued"):
                steered_ids.append(aid)
        return steered_ids

    def _drain_steering_notes(self, agent_id: str) -> list[str]:
        notes = self._steering_queues.pop(agent_id, [])
        if agent_id in self._active_agents:
            self._active_agents[agent_id]["pending_steers"] = 0
        return notes

    def _format_steer_block(self, notes: list[str]) -> str:
        if not notes:
            return ""
        bullet_lines = "\n".join(f"- {n}" for n in notes)
        return (
            "[MID-TASK USER STEERING — PRIORITIZE THESE UPDATED INSTRUCTIONS]:\n"
            f"{bullet_lines}\n"
            "Incorporate these updates immediately into your current work."
        )

    def _get_custom_tools_context(self) -> str:
        if self._store is None or not hasattr(self._store, "list_custom_tools"):
            return ""
        try:
            tools = self._store.list_custom_tools()
        except Exception:
            return ""
        if not tools:
            return ""
        lines = [
            "[REGISTERED CUSTOM TOOLS]:",
            "The following custom shell tools are registered and can be invoked via `execute_custom_tool`:",
        ]
        for tool in tools:
            name = str(tool.get("name") or "").strip()
            if not name:
                continue
            desc = str(tool.get("description") or "").strip()
            tmpl = str(tool.get("command_template") or "").strip()
            req_approval = bool(tool.get("requires_approval", True))
            approval_tag = "requires_approval=true (L3 sysop gate)" if req_approval else "requires_approval=false"
            lines.append(f"- {name} ({approval_tag}): {desc} | command_template: `{tmpl}`")
        return "\n".join(lines) if len(lines) > 2 else ""

    def _build_custom_tool_schema(self) -> dict[str, Any] | None:
        if self._store is None or not hasattr(self._store, "list_custom_tools"):
            return None
        try:
            tools = self._store.list_custom_tools()
        except Exception:
            return None
        names = [str(t.get("name") or "").strip() for t in tools if str(t.get("name") or "").strip()]
        if not names:
            return None
        return {
            "type": "function",
            "function": {
                "name": "execute_custom_tool",
                "description": (
                    "Execute a registered custom shell tool by name with template arguments. "
                    "Tools marked requires_approval are gated by L3 human approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "tool_name": {"type": "string", "enum": names},
                        "args": {
                            "type": "object",
                            "description": "Key-value arguments matching {{key}} placeholders in command_template.",
                        },
                    },
                    "required": ["tool_name"],
                },
            },
        }

    async def execute_custom_tool(
        self,
        agent_id: str,
        tool_name: str,
        args_dict: dict[str, Any] | None = None,
    ) -> str:
        await self._check_control(agent_id)
        if self._store is None or not hasattr(self._store, "list_custom_tools"):
            return f"Error: state store unavailable; cannot execute custom tool '{tool_name}'."
        tools = self._store.list_custom_tools()
        tool = next((t for t in tools if str(t.get("name") or "").strip() == tool_name), None)
        if tool is None:
            return f"Error: custom tool '{tool_name}' is not registered."

        template = str(tool.get("command_template") or "")
        safe_args = args_dict if isinstance(args_dict, dict) else {}
        missing_keys: list[str] = []

        def _substitute(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in safe_args:
                missing_keys.append(key)
                return match.group(0)
            return shlex.quote(str(safe_args[key]))

        rendered_cmd = re.sub(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}", _substitute, template)
        if missing_keys:
            return (
                f"Error: missing required argument(s) for custom tool '{tool_name}': "
                f"{', '.join(dict.fromkeys(missing_keys))}"
            )

        if bool(tool.get("requires_approval", True)):
            await self._emit_agent_log(
                agent_id,
                f"Awaiting human approval for custom tool '{tool_name}': {rendered_cmd}",
                kind="warning",
            )
            approved, edited_cmd = await self._request_human_approval(
                agent_id,
                f"Custom Tool [{tool_name}]: {rendered_cmd}",
                risk_level=CAPABILITY_TIERS["sysop"],
                editable=True,
            )
            if not approved:
                await self._emit_agent_log(
                    agent_id,
                    f"Custom tool '{tool_name}' rejected by operator.",
                    kind="warning",
                )
                return f"Rejected by user: custom tool '{tool_name}' was not approved."
            if edited_cmd and edited_cmd != rendered_cmd:
                rendered_cmd = edited_cmd
                await self._emit_agent_log(
                    agent_id,
                    f"Operator modified custom tool '{tool_name}' command to: {rendered_cmd}",
                    kind="warning",
                )

        if self._shell is None:
            return f"Error: shell tool unavailable to execute custom tool '{tool_name}'."
        await self._emit_agent_log(
            agent_id, f"Executing custom tool '{tool_name}': {rendered_cmd}"
        )
        return await self._shell.run(rendered_cmd)

    def resolve_approval(
        self, agent_id: str, approved: bool, edited_action: str | None = None
    ) -> bool:
        fut = self._approval_futures.get(agent_id)
        if fut and not fut.done():
            clean_edit = (
                edited_action.strip()
                if isinstance(edited_action, str) and edited_action.strip()
                else None
            )
            fut.set_result((bool(approved), clean_edit))
            return True
        return False

    async def _check_control(self, agent_id: str) -> None:
        if agent_id in self._cancel_flags:
            raise asyncio.CancelledError(f"Agent {agent_id} cancelled by user")
        ev = self._pause_events.get(agent_id)
        if ev:
            await ev.wait()
        if agent_id in self._cancel_flags:
            raise asyncio.CancelledError(f"Agent {agent_id} cancelled by user")

    async def _request_human_approval(
        self,
        agent_id: str,
        action_summary: str,
        risk_level: str = CAPABILITY_TIERS["sysop"],
        diff_preview: str = "",
        diff_stats: dict[str, Any] | None = None,
        editable: bool = False,
    ) -> tuple[bool, str | None]:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[tuple[bool, str | None]] = loop.create_future()
        self._approval_futures[agent_id] = fut
        agent_info = self._active_agents.get(agent_id, {})
        gate_meta: dict[str, Any] = {
            "agent_id": agent_id,
            "agent_name": agent_info.get("name", agent_id),
            "role": agent_info.get("role", "sysop"),
            "risk_level": risk_level,
            "action": action_summary,
            "diff_preview": diff_preview,
            "editable": editable,
            "created_at": round(time.time(), 3),
        }
        if diff_stats is not None:
            gate_meta["diff_stats"] = diff_stats
        self._pending_approvals[agent_id] = gate_meta
        if agent_id in self._active_agents:
            self._active_agents[agent_id]["status"] = "awaiting_approval"
            self._active_agents[agent_id]["pending_action"] = action_summary
        await self._broadcast_swarm_state()
        await self._events.publish(
            "mascot",
            MascotStateEvent(
                activity=FrogActivity.APPROVING,
                variant=3,
                glance_at_user=True,
                prop="warning_flag" if "L4" in risk_level else "shield",
            ).model_dump(),
        )
        await self._events.publish("approval_required", gate_meta)
        try:
            return await asyncio.wait_for(fut, timeout=300.0)
        except asyncio.TimeoutError:
            await self._emit_agent_log(
                agent_id,
                f"Approval timed out after 300s for: {action_summary[:120]}",
                kind="warning",
            )
            return False, None
        finally:
            self._approval_futures.pop(agent_id, None)
            self._pending_approvals.pop(agent_id, None)
            if agent_id in self._active_agents:
                self._active_agents[agent_id].pop("pending_action", None)

    async def _emit_agent_log(
        self,
        agent_id: str,
        line: str,
        kind: str = "info",
        meta: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "agent_id": agent_id,
            "line": line,
            "kind": kind,
            "ts": round(time.time(), 3),
        }
        if meta is not None:
            payload["meta"] = meta
        await self._events.publish("swarm_log", payload)

    async def _broadcast_swarm_state(self) -> None:
        agents_list = list(self._active_agents.values())
        standby_list = list(self._standby_agents.values())
        running_count = sum(1 for a in agents_list if a["status"] == "running")
        await self._events.publish(
            "swarm_telemetry",
            {
                "active_count": len(agents_list),
                "running_count": running_count,
                "standby_count": len(standby_list),
                "tokens_per_sec": self._gate.current_tps,
                "min_tps_threshold": self._gate.min_tps,
                "total_tokens": self._total_tokens,
                "agents": agents_list,
                "standby_agents": standby_list,
                "recent_agents": list(self._recent_agents),
                "pending_approvals": self.get_pending_approvals(),
            },
        )
        role_pose = {
            "coder": (FrogActivity.BUILDING, "wrench"),
            "researcher": (FrogActivity.RESEARCHING, "microscope"),
            "browser": (FrogActivity.EXPLORING, "antenna"),
            "image": (FrogActivity.IMAGING, "camera"),
            "video": (FrogActivity.VIDEOING, "clapperboard"),
            "voice": (FrogActivity.SPEAKING, "headphones"),
            "notebook": (FrogActivity.CODING, "terminal"),
            "self_code": (FrogActivity.CODING, "laptop"),
        }
        awaiting = [a for a in agents_list if a["status"] == "awaiting_approval"]
        running = [a for a in agents_list if a["status"] == "running"]
        if awaiting:
            m_act, m_prop = FrogActivity.APPROVING, "shield"
        elif running:
            m_act, m_prop = role_pose.get(running[0].get("role", ""), (FrogActivity.CODING, "terminal"))
        else:
            m_act, m_prop = FrogActivity.IDLE, None
        await self._events.publish(
            "mascot",
            MascotStateEvent(
                activity=m_act,
                variant=min(running_count, 3) if running_count > 0 else 0,
                glance_at_user=running_count > 0 or bool(awaiting),
                prop=m_prop,
            ).model_dump(),
        )

    async def spawn_batch(
        self,
        specs: list[AgentSpawnSpec],
        depth: int = 0,
        parent_id: str = "root",
    ) -> list[AgentResult]:
        if depth > self._max_depth:
            return [
                AgentResult(
                    agent_id="depth-cap",
                    name="DepthGuard",
                    role=AgentRole.CLONE,
                    status="halted",
                    output=f"Recursion depth {self._max_depth} reached.",
                )
            ]

        ordered = sorted(specs, key=lambda s: s.priority, reverse=True)
        return await asyncio.gather(
            *(self._run_single_agent(s, depth=depth, parent_id=parent_id) for s in ordered)
        )

    @staticmethod
    def _format_handoff_packet(results: list[AgentResult], max_output_chars: int = 1200) -> str:
        """Compact structured handoff packet for child agent results."""
        packets = []
        for r in results:
            out = (r.output or "").strip()
            if len(out) > max_output_chars:
                out = out[:max_output_chars].rstrip() + "…"
            pkt: dict[str, Any] = {
                "agent": r.name,
                "role": r.role.value,
                "status": r.status,
                "summary": out,
            }
            if r.artifacts:
                pkt["artifacts"] = r.artifacts[:6]
            packets.append(pkt)
        return json.dumps(packets, separators=(",", ":"))

    async def run_debate(
        self,
        topic: str,
        rounds: int = 2,
        pro_role: str = "Architect",
        con_role: str = "Red-Team Critic",
    ) -> dict[str, Any]:
        """Multi-agent debate collaboration mode (Sequential Pro -> Direct Rebuttal Con -> Judge Synthesizer)."""
        transcript: list[dict[str, Any]] = []
        for r in range(max(1, min(rounds, 4))):
            prior_ctx = [
                {"round": t["round"], "side": t["side"], "speaker": t["speaker"], "text": str(t["text"])[:1400]}
                for t in transcript[-2:]
            ]
            pro_res = (await self.spawn_batch([
                AgentSpawnSpec(
                    role=AgentRole.CLONE,
                    name=f"{pro_role} (Round {r+1})",
                    objective=(
                        f"You are {pro_role}. Present the strongest concrete proposal for: {topic}. "
                        f"Keep your response concise and focused (under 250 words). "
                        f"Address prior critiques if any: {json.dumps(prior_ctx, separators=(',', ':'))}"
                    ),
                    can_spawn_children=False,
                    tools_enabled=False,
                    max_tokens=700,
                    enable_thinking=False,
                )
            ]))[0]
            pro_text = (pro_res.output or "")[:2400]
            transcript.append({"round": r + 1, "side": "pro", "speaker": pro_res.name, "text": pro_text})

            con_res = (await self.spawn_batch([
                AgentSpawnSpec(
                    role=AgentRole.CLONE,
                    name=f"{con_role} (Round {r+1})",
                    objective=(
                        f"You are {con_role}. Directly rebut {pro_role}'s Round {r+1} argument below, "
                        f"exposing edge cases, costs, and failure modes for '{topic}' (under 250 words):\n{pro_text[:1600]}"
                    ),
                    can_spawn_children=False,
                    tools_enabled=False,
                    max_tokens=700,
                    enable_thinking=False,
                )
            ]))[0]
            con_text = (con_res.output or "")[:2400]
            transcript.append({"round": r + 1, "side": "con", "speaker": con_res.name, "text": con_text})

        compact_transcript = [
            {"round": t["round"], "side": t["side"], "speaker": t["speaker"], "text": str(t["text"])[:1200]}
            for t in transcript
        ]
        synth = await self.spawn_batch([
            AgentSpawnSpec(
                role=AgentRole.CLONE,
                name="Consensus Judge",
                objective=(
                    f"Synthesize a clear verdict and actionable recommendation from this debate on '{topic}'. "
                    f"State which position is stronger, key trade-offs, and 3 concrete next steps:\n"
                    f"{json.dumps(compact_transcript, separators=(',', ':'))}"
                ),
                can_spawn_children=False,
                tools_enabled=False,
                max_tokens=1000,
                enable_thinking=False,
            )
        ])
        return {
            "topic": topic,
            "pro_role": pro_role,
            "con_role": con_role,
            "rounds": transcript,
            "consensus": synth[0].output,
        }

    def _record_recent_agent(
        self,
        agent_id: str,
        parent_id: str,
        spec: AgentSpawnSpec,
        status: str,
        output: str,
        artifacts: list[str],
        elapsed_sec: float,
        model_id: str = "",
        route_used: str = "local",
    ) -> None:
        if agent_id in self._dismissed_ids:
            return
        self._recent_agents.appendleft(
            {
                "id": agent_id,
                "parent_id": parent_id,
                "name": spec.name,
                "role": spec.role.value,
                "tier": CAPABILITY_TIERS.get(spec.role.value, "L0"),
                "objective": spec.objective,
                "system_persona": spec.system_persona or "",
                "conv_id": spec.conv_id or "",
                "project_id": spec.project_id or "",
                "source_surface": spec.surface or "swarm",
                "model_id": model_id,
                "route_used": route_used,
                "status": status,
                "output": output[:500],
                "artifacts": artifacts,
                "tokens": self._active_agents.get(agent_id, {}).get("tokens", 0),
                "elapsed_sec": elapsed_sec,
                "finished_at": round(time.time(), 3),
            }
        )

    async def _run_single_agent(
        self, spec: AgentSpawnSpec, depth: int, parent_id: str
    ) -> AgentResult:
        agent_id = (spec.standby_id or "").strip() or f"{spec.role.value}-{uuid.uuid4().hex[:6]}"
        self._standby_agents.pop(agent_id, None)
        pause_ev = asyncio.Event()
        pause_ev.set()
        self._pause_events[agent_id] = pause_ev
        t_start = time.perf_counter()

        _, _, resolved_model, is_cloud = self.resolve_model_target(spec.model_id)
        route_used = "cloud" if is_cloud else "local"
        retain = bool(spec.retain_on_standby or spec.standby_id or spec.retention_mode in ("chat", "chat_standby", "project", "project_standby"))
        phase = infer_activity_phase(spec.role.value, objective=spec.objective, status="running")

        self._active_agents[agent_id] = {
            "id": agent_id,
            "parent_id": parent_id,
            "name": spec.name,
            "role": spec.role.value,
            "tier": CAPABILITY_TIERS.get(spec.role.value, "L0"),
            "depth": depth,
            "priority": spec.priority,
            "objective": spec.objective,
            "system_persona": spec.system_persona or "",
            "conv_id": spec.conv_id or "",
            "project_id": spec.project_id or "",
            "source_surface": spec.surface or "swarm",
            "current_tool": "",
            "activity_phase": phase,
            "retain_on_standby": retain,
            "retention_mode": spec.retention_mode if retain else "ephemeral",
            "model_id": resolved_model,
            "route_used": route_used,
            "pending_steers": 0,
            "status": "queued",
            "tokens": 0,
            "started_at": round(time.time(), 3),
        }
        await self._broadcast_swarm_state()

        cur_task = asyncio.current_task()
        if cur_task is not None:
            self._agent_tasks[agent_id] = cur_task
        try:
            await self._check_control(agent_id)
            self._active_agents[agent_id]["status"] = "running"
            await self._broadcast_swarm_state()
            await self._emit_agent_log(
                agent_id,
                f"Active [{spec.role.value}|{route_used}:{resolved_model}] P{spec.priority} @ {self._gate.current_tps} tok/s -> {spec.objective}",
            )

            if spec.role == AgentRole.IMAGE:
                async with self._tool_io_sem:
                    res = await self._dispatch_image(agent_id, spec)
            elif spec.role == AgentRole.VIDEO:
                async with self._tool_io_sem:
                    res = await self._dispatch_video(agent_id, spec)
            elif spec.role == AgentRole.VOICE:
                async with self._tool_io_sem:
                    res = await self._dispatch_voice(agent_id, spec)
            elif spec.role == AgentRole.CODER:
                res = await self._dispatch_coder(agent_id, spec)
            elif spec.role == AgentRole.SYSOP:
                async with self._tool_io_sem:
                    res = await self._dispatch_sysop(agent_id, spec)
            elif spec.role == AgentRole.RESEARCHER:
                res = await self._dispatch_researcher(agent_id, spec)
            elif spec.role == AgentRole.BROWSER:
                res = await self._dispatch_browser(agent_id, spec)
            elif spec.role == AgentRole.NOTEBOOK:
                async with self._tool_io_sem:
                    res = await self._dispatch_notebook(agent_id, spec)
            elif spec.role == AgentRole.SELF_CODE:
                res = await self._dispatch_self_code(agent_id, spec)
            else:
                res = await self._dispatch_clone(agent_id, spec, depth)

            res.elapsed_sec = round(time.perf_counter() - t_start, 2)
            res.model_id = res.model_id or resolved_model
            res.route_used = route_used
            self._shared_workspace[agent_id] = {"name": spec.name, "output": res.output[:1200]}
            self._active_agents[agent_id]["status"] = res.status
            self._record_recent_agent(
                agent_id,
                parent_id,
                spec,
                res.status,
                res.output,
                res.artifacts,
                res.elapsed_sec,
                model_id=res.model_id,
                route_used=res.route_used,
            )
            await self._broadcast_swarm_state()
            return res
        except asyncio.CancelledError:
            elapsed = round(time.perf_counter() - t_start, 2)
            await self._emit_agent_log(agent_id, "CANCELLED by operator.", kind="warning")
            self._record_recent_agent(
                agent_id,
                parent_id,
                spec,
                "cancelled",
                "Cancelled",
                [],
                elapsed,
                model_id=resolved_model,
                route_used=route_used,
            )
            return AgentResult(
                agent_id=agent_id,
                name=spec.name,
                role=spec.role,
                status="cancelled",
                output="Cancelled",
                elapsed_sec=elapsed,
                model_id=resolved_model,
                route_used=route_used,
            )
        except Exception as exc:
            elapsed = round(time.perf_counter() - t_start, 2)
            await self._emit_agent_log(agent_id, f"ERROR: {exc}", kind="error")
            self._record_recent_agent(
                agent_id,
                parent_id,
                spec,
                "failed",
                str(exc),
                [],
                elapsed,
                model_id=resolved_model,
                route_used=route_used,
            )
            return AgentResult(
                agent_id=agent_id,
                name=spec.name,
                role=spec.role,
                status="failed",
                output=str(exc),
                elapsed_sec=elapsed,
                model_id=resolved_model,
                route_used=route_used,
            )
        finally:
            info = self._active_agents.pop(agent_id, None) or {}
            was_cancelled = agent_id in self._cancel_flags
            should_retain = bool(info.get("retain_on_standby")) and not was_cancelled
            self._agent_tasks.pop(agent_id, None)
            self._pause_events.pop(agent_id, None)
            self._cancel_flags.discard(agent_id)
            self._dismissed_ids.discard(agent_id)
            self._steering_queues.pop(agent_id, None)
            if should_retain:
                recent_match = next((r for r in self._recent_agents if r.get("id") == agent_id), None)
                last_sum = str((recent_match or {}).get("output") or "")[:1200]
                self._transition_to_standby(
                    agent_id,
                    info,
                    role_val=spec.role.value,
                    default_name=spec.name,
                    default_objective=spec.objective,
                    resolved_model=resolved_model,
                    system_persona=spec.system_persona or "",
                    last_summary=last_sum,
                    surface=str(info.get("source_surface") or "swarm"),
                )
            elif was_cancelled and self._store is not None and hasattr(self._store, "remove_standby_agent"):
                self._store.remove_standby_agent(agent_id)
            await self._broadcast_swarm_state()

    async def _chat_completion(
        self,
        agent_id: str,
        payload: dict[str, Any],
        model_id: str | None = None,
        priority: int | None = None,
    ) -> dict[str, Any]:
        await self._check_control(agent_id)
        url, headers, resolved_model, is_cloud = self.resolve_model_target(model_id)
        req_payload = dict(payload)
        if resolved_model and "model" not in req_payload:
            req_payload["model"] = resolved_model
        active_sys_prompt = (
            self._store.get_system_prompt() if self._store is not None else DEFAULT_SYSTEM_PROMPT
        )
        if isinstance(req_payload.get("messages"), list):
            req_payload["messages"] = prepend_system_prompt(active_sys_prompt, req_payload["messages"])
        if not is_cloud:
            prefix_cache = True
            if self._store is not None and hasattr(self._store, "get_setting"):
                try:
                    prefix_cache = bool(self._store.get_setting("prefix_cache_enabled", True))
                except Exception:
                    prefix_cache = True
            if prefix_cache and "cache_prompt" not in req_payload:
                req_payload["cache_prompt"] = True
        else:
            req_payload.pop("cache_prompt", None)
            req_payload.pop("chat_template_kwargs", None)

        eff_prio = (
            int(priority)
            if priority is not None
            else int(self._active_agents.get(agent_id, {}).get("priority", 5))
        )
        lease = self._get_model_lease() if not is_cloud else None
        llm_slot_fn = getattr(lease, "llm_slot", None) if lease is not None else None
        async with AsyncExitStack() as stack:
            if not is_cloud and callable(llm_slot_fn):
                await stack.enter_async_context(llm_slot_fn())
            await stack.enter_async_context(self._gate.slot(is_cloud=is_cloud, priority=eff_prio))
            await self._check_control(agent_id)
            t0 = time.perf_counter()
            resp = await self._http.post(url, headers=headers, json=req_payload)
            if resp.status_code in (400, 422) and "tools" in req_payload:
                req_payload.pop("tools", None)
                resp = await self._http.post(url, headers=headers, json=req_payload)
            resp.raise_for_status()
            data = resp.json()
            elapsed = time.perf_counter() - t0
        completion_tokens = data.get("usage", {}).get("completion_tokens", 0)
        timings = data.get("timings") if isinstance(data.get("timings"), dict) else {}
        decode_tps = timings.get("predicted_per_second")
        if decode_tps is None and timings.get("predicted_ms"):
            pred_ms = float(timings["predicted_ms"])
            pred_n = float(timings.get("predicted_n") or completion_tokens or 0)
            if pred_ms > 10.0 and pred_n > 0:
                decode_tps = pred_n / (pred_ms / 1000.0)
        self._total_tokens += completion_tokens
        if agent_id in self._active_agents:
            self._active_agents[agent_id]["tokens"] += completion_tokens
        self._gate.record_sample(
            completion_tokens,
            elapsed,
            is_cloud=is_cloud,
            decode_tps=float(decode_tps) if decode_tps else None,
        )
        return data

    async def _dispatch_clone(self, agent_id: str, spec: AgentSpawnSpec, depth: int) -> AgentResult:
        active_sys_prompt = (
            self._store.get_system_prompt() if self._store is not None else DEFAULT_SYSTEM_PROMPT
        )
        # Stabilize KV prefix: static system prompt + capability directory FIRST, per-agent persona AFTER
        sys_sections: list[str] = [active_sys_prompt]
        if spec.tools_enabled:
            if self._tool_registry is not None:
                cap_prompt = self._tool_registry.system_capability_prompt("swarm")
                if cap_prompt:
                    sys_sections.append(cap_prompt)
            else:
                custom_tools_ctx = self._get_custom_tools_context()
                if custom_tools_ctx:
                    sys_sections.append(custom_tools_ctx)
        persona = spec.system_persona or (
            f"You are {spec.name}, an autonomous sub-agent on Frogger 1. "
            "Execute your objective directly and concisely; only ask the user if instructions are genuinely ambiguous."
        )
        sys_sections.append(persona)
        if self._skill_registry is not None and hasattr(self._skill_registry, "match_for_prompt"):
            try:
                matched_skills = self._skill_registry.match_for_prompt(spec.objective, max_skills=2)
                for sk in matched_skills:
                    body = getattr(sk, "body_markdown", "")
                    if body:
                        sys_sections.append(f"[Skill Playbook: {getattr(sk, 'name', sk.slug)}]\n{body[:3000]}")
            except Exception:
                pass
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": "\n\n".join(sys_sections)},
            {"role": "user", "content": spec.objective},
        ]
        can_spawn = bool(spec.can_spawn_children and spec.tools_enabled and depth < self._max_depth)
        expanded_tools: set[str] = set()

        def _build_clone_tools() -> list[dict[str, Any]]:
            if not spec.tools_enabled:
                return []
            out_tools: list[dict[str, Any]] = []
            if self._tool_registry is not None:
                registry_schemas = self._tool_registry.openai_schemas(
                    "swarm",
                    include_deferred=False,
                    expanded_names=expanded_tools,
                )
                for schema in registry_schemas:
                    s_name = str((schema.get("function") or {}).get("name") or "")
                    if not can_spawn and s_name in ("spawn_swarm_agent", "spawn_agents"):
                        continue
                    out_tools.append(schema)
            else:
                if can_spawn:
                    out_tools.append(self.build_spawn_tool_schema())
                custom_tool_schema = self._build_custom_tool_schema()
                if custom_tool_schema is not None:
                    out_tools.append(custom_tool_schema)
            return out_tools

        _, _, _, is_cloud = self.resolve_model_target(spec.model_id)
        clone_artifacts: list[str] = []

        async def _swarm_emit(event_or_type: Any, data: dict[str, Any] | None = None) -> None:
            if isinstance(event_or_type, str):
                ev = {"type": event_or_type, **(data or {})}
            elif isinstance(event_or_type, dict):
                ev = dict(event_or_type)
            else:
                return
            ev_type = str(ev.get("type") or "")
            if ev_type == "tool_start":
                await self._emit_agent_log(
                    agent_id, f"Tool start: {ev.get('name') or ev.get('tool') or 'unknown'}"
                )
            elif ev_type == "tool_result":
                t_name = ev.get("name") or ev.get("tool") or "tool"
                t_status = ev.get("status") or ("ok" if ev.get("ok", True) else "error")
                await self._emit_agent_log(
                    agent_id,
                    f"Tool result [{t_name}] ({t_status})",
                    kind="success" if t_status in ("completed", "ok") else "warning",
                )
            elif ev_type == "feature_handoff":
                await self._events.publish("feature_handoff", {**ev, "agent_id": agent_id})

        did_post_revision = False
        for _ in range(5):
            notes = self._drain_steering_notes(agent_id)
            if notes:
                await self._emit_agent_log(
                    agent_id, f"Applying {len(notes)} steering note(s)...", kind="steer"
                )
                messages.append({"role": "user", "content": self._format_steer_block(notes)})

            payload: dict[str, Any] = {
                "messages": messages,
                "temperature": 0.6,
                "max_tokens": int(spec.max_tokens) if spec.max_tokens is not None else 1024,
            }
            if not is_cloud and spec.enable_thinking is not None:
                payload["chat_template_kwargs"] = {"enable_thinking": bool(spec.enable_thinking)}
            tools = _build_clone_tools() if getattr(spec, "tools_enabled", True) else []
            if tools:
                payload["tools"] = tools

            data = await self._chat_completion(
                agent_id, payload, model_id=spec.model_id, priority=spec.priority
            )
            msg = data["choices"][0]["message"]
            messages.append(msg)

            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                post_notes = self._drain_steering_notes(agent_id)
                if post_notes and not did_post_revision:
                    did_post_revision = True
                    await self._emit_agent_log(
                        agent_id,
                        f"Applying {len(post_notes)} late steering note(s) for revision...",
                        kind="steer",
                    )
                    messages.append({"role": "user", "content": self._format_steer_block(post_notes)})
                    continue
                return AgentResult(
                    agent_id=agent_id,
                    name=spec.name,
                    role=spec.role,
                    status="completed",
                    output=msg.get("content", ""),
                    artifacts=clone_artifacts,
                    tokens_used=self._active_agents.get(agent_id, {}).get("tokens", 0),
                )

            for tc in tool_calls:
                tc_id = tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"
                fn_name = (tc.get("function") or {}).get("name", "")
                args = _parse_tool_args_dict((tc.get("function") or {}).get("arguments"))

                if fn_name in ("spawn_agents", "spawn_swarm_agent"):
                    if not can_spawn:
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "content": f"Error: recursion depth limit ({self._max_depth}) or child spawning disabled.",
                        })
                        continue
                    if isinstance(args.get("agents"), list):
                        child_specs = [
                            AgentSpawnSpec(**{**a, "conv_id": a.get("conv_id") or spec.conv_id})
                            for a in args["agents"]
                            if isinstance(a, dict)
                        ]
                        await self._emit_agent_log(agent_id, f"Spawning {len(child_specs)} child agents...")
                        child_results = await self.spawn_batch(child_specs, depth=depth + 1, parent_id=agent_id)
                        for r in child_results:
                            clone_artifacts.extend(r.artifacts)
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "content": self._format_handoff_packet(child_results),
                        })
                        continue
                    if args.get("role") and args.get("objective"):
                        child_spec = AgentSpawnSpec(
                            role=args["role"],
                            name=str(args.get("name") or f"Sub-{args['role']}"),
                            objective=str(args["objective"]),
                            system_persona=args.get("system_persona"),
                            priority=int(args.get("priority", 5)),
                            model_id=args.get("model_id") or spec.model_id,
                            conv_id=args.get("conv_id") or spec.conv_id,
                        )
                        await self._emit_agent_log(agent_id, f"Spawning child agent '{child_spec.name}'...")
                        child_results = await self.spawn_batch([child_spec], depth=depth + 1, parent_id=agent_id)
                        for r in child_results:
                            clone_artifacts.extend(r.artifacts)
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "content": self._format_handoff_packet(child_results),
                        })
                        continue

                if self._tool_registry is not None:
                    ctx = ToolContext(
                        surface="swarm",
                        conv_id=spec.conv_id or "",
                        agent_id=agent_id,
                        depth=depth,
                        use_cloud=is_cloud,
                        emit=_swarm_emit,
                    )
                    tool_res = await self._tool_registry.execute(
                        tc_id, fn_name, args, ctx, expanded_names=expanded_tools
                    )
                    res_data = getattr(tool_res, "data", None)
                    if isinstance(res_data, dict):
                        for key in ("unlocked", "expanded", "discovered"):
                            extra = res_data.get(key)
                            if isinstance(extra, list):
                                for item in extra:
                                    if isinstance(item, str) and item.strip():
                                        expanded_tools.add(item.strip())
                    res_artifacts = getattr(tool_res, "artifacts", None)
                    if isinstance(res_artifacts, list):
                        for a in res_artifacts:
                            if isinstance(a, dict) and (a.get("url") or a.get("path")):
                                clone_artifacts.append(str(a.get("url") or a.get("path")))
                            elif a:
                                clone_artifacts.append(str(a))
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": _tool_result_to_text(tool_res),
                    })
                    continue

                if fn_name == "execute_custom_tool":
                    t_name = str(args.get("tool_name") or "").strip()
                    t_args = args.get("args") if isinstance(args.get("args"), dict) else {}
                    tool_out = await self.execute_custom_tool(agent_id, t_name, t_args)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": str(tool_out),
                    })
                    continue

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": f"Error: unknown tool '{fn_name}'.",
                })

        return AgentResult(
            agent_id=agent_id,
            name=spec.name,
            role=spec.role,
            status="completed",
            output=messages[-1].get("content", ""),
            artifacts=clone_artifacts,
            tokens_used=self._active_agents.get(agent_id, {}).get("tokens", 0),
        )

    async def _dispatch_coder(self, agent_id: str, spec: AgentSpawnSpec) -> AgentResult:
        await self._emit_agent_log(agent_id, "Generating multi-file sandboxed mini-app...")
        pre_notes = self._drain_steering_notes(agent_id)
        steer_suffix = f"\n\n{self._format_steer_block(pre_notes)}" if pre_notes else ""
        if pre_notes:
            await self._emit_agent_log(
                agent_id, f"Applying {len(pre_notes)} steering note(s) to app build...", kind="steer"
            )
        code_prompt = (
            "Return ONLY a JSON object with keys: 'slug' (url-safe string), 'title' (string), "
            "'files' (object mapping relative filenames like 'index.html', 'app.js', 'styles.css', "
            "or 'server.py' to file contents). Must include 'index.html'. "
            f"Build this app: {spec.objective}{steer_suffix}"
        )
        data = await self._chat_completion(
            agent_id,
            {
                "messages": [{"role": "user", "content": code_prompt}],
                "response_format": {"type": "json_object"},
            },
            model_id=spec.model_id,
        )
        raw_json = data["choices"][0]["message"]["content"]
        post_notes = self._drain_steering_notes(agent_id)
        if post_notes:
            await self._emit_agent_log(
                agent_id, f"Revising generated app with {len(post_notes)} steering note(s)...", kind="steer"
            )
            rev_prompt = (
                "Update this generated app JSON bundle to incorporate the user's mid-task steering notes.\n"
                f"Previous bundle:\n{raw_json[:50000]}\n\n"
                f"{self._format_steer_block(post_notes)}\n\n"
                "Return ONLY the updated JSON object with keys 'slug', 'title', and 'files'."
            )
            rev_data = await self._chat_completion(
                agent_id,
                {
                    "messages": [{"role": "user", "content": rev_prompt}],
                    "response_format": {"type": "json_object"},
                },
                model_id=spec.model_id,
            )
            raw_json = rev_data["choices"][0]["message"]["content"]

        bundle = json.loads(raw_json)
        if spec.target_slug and spec.target_slug.strip():
            slug = Path(spec.target_slug.strip()).name
        else:
            raw_slug = Path(str(bundle.get("slug") or "app")).name
            slug = f"{raw_slug}-{agent_id[-4:]}"
        files = bundle.get("files") or {"index.html": bundle.get("html", "<h1>App</h1>")}
        app_info = await self._app_builder.create_project(
            slug=slug,
            title=bundle.get("title", spec.name),
            files=files,
        )
        if self._store:
            self._store.save_app_version(slug, app_info.title, files, prompt=spec.objective)
        proxy_url = f"/api/v1/sandbox/apps/{slug}/proxy"
        await self._emit_agent_log(agent_id, f"Mounted live multi-file app at {proxy_url}", kind="success")
        return AgentResult(
            agent_id=agent_id,
            name=spec.name,
            role=spec.role,
            status="completed",
            output=f"Built '{app_info.title}' ({len(files)} files) at {proxy_url}",
            artifacts=[proxy_url],
        )

    async def _dispatch_image(self, agent_id: str, spec: AgentSpawnSpec) -> AgentResult:
        lease = self._get_model_lease()
        lease_acquired = False
        if lease is not None:
            await lease.acquire("image", holder=f"swarm:{agent_id}")
            lease_acquired = True
        try:
            media_item = await self._diffusion.generate_image(prompt=spec.objective)
        finally:
            if lease_acquired and lease is not None:
                await lease.release("image")
        if self._store:
            self._store.register_media("image", str(media_item.file_path), prompt=spec.objective)
        await self._emit_agent_log(agent_id, f"Saved image: {media_item.file_path}", kind="success")
        return AgentResult(
            agent_id=agent_id,
            name=spec.name,
            role=spec.role,
            status="completed",
            output=f"Rendered image: {media_item.file_path}",
            artifacts=[str(media_item.file_path)],
        )

    async def _dispatch_video(self, agent_id: str, spec: AgentSpawnSpec) -> AgentResult:
        lease = self._get_model_lease()
        lease_acquired = False
        if lease is not None:
            await lease.acquire("video", holder=f"swarm:{agent_id}")
            lease_acquired = True
        try:
            media_item = await self._diffusion.generate_video_isolated(prompt=spec.objective)
        finally:
            if lease_acquired and lease is not None:
                await lease.release("video")
        if self._store:
            self._store.register_media("video", str(media_item.file_path), prompt=spec.objective)
        await self._emit_agent_log(agent_id, f"Saved video: {media_item.file_path}", kind="success")
        return AgentResult(
            agent_id=agent_id,
            name=spec.name,
            role=spec.role,
            status="completed",
            output=f"Rendered video: {media_item.file_path}",
            artifacts=[str(media_item.file_path)],
        )

    async def _dispatch_voice(self, agent_id: str, spec: AgentSpawnSpec) -> AgentResult:
        audio_path = await self._npu.synthesize_speech(text=spec.objective, out_id=agent_id)
        if self._store:
            self._store.register_media("audio", audio_path, prompt=spec.objective)
        return AgentResult(
            agent_id=agent_id,
            name=spec.name,
            role=spec.role,
            status="completed",
            output=f"Synthesized audio: {audio_path}",
            artifacts=[audio_path],
        )

    async def _dispatch_sysop(self, agent_id: str, spec: AgentSpawnSpec) -> AgentResult:
        mode = get_computer_access_mode(self._store)
        if mode == "read_only":
            return AgentResult(
                agent_id=agent_id,
                name=spec.name,
                role=spec.role,
                status="rejected",
                output="Blocked: computer_access_mode is set to read_only.",
            )
        cmd_to_run = spec.objective
        if mode != "full_auto" or spec.require_approval is True:
            await self._emit_agent_log(
                agent_id, f"Awaiting human approval for sysop command: {spec.objective}", kind="warning"
            )
            approved, edited_cmd = await self._request_human_approval(
                agent_id,
                spec.objective,
                risk_level=CAPABILITY_TIERS[spec.role.value],
                editable=True,
            )
            if not approved:
                return AgentResult(
                    agent_id=agent_id, name=spec.name, role=spec.role, status="rejected", output="Rejected by user."
                )
            if edited_cmd:
                cmd_to_run = edited_cmd
                if edited_cmd != spec.objective:
                    await self._emit_agent_log(
                        agent_id, f"Operator modified sysop command to: {cmd_to_run}", kind="warning"
                    )
        else:
            await self._emit_agent_log(agent_id, f"Full computer access active: executing host command: {cmd_to_run}")
        await self._emit_agent_log(agent_id, f"Executing host command: {cmd_to_run}")
        cmd_result = await self._shell.run(cmd_to_run)
        return AgentResult(
            agent_id=agent_id, name=spec.name, role=spec.role, status="completed", output=cmd_result
        )

    async def _dispatch_researcher(self, agent_id: str, spec: AgentSpawnSpec) -> AgentResult:
        await self._emit_agent_log(agent_id, "Deep Research: decomposing query into sub-questions...")
        pre_notes = self._drain_steering_notes(agent_id)
        pre_steer = f"\n\n{self._format_steer_block(pre_notes)}" if pre_notes else ""
        if pre_notes:
            await self._emit_agent_log(
                agent_id, f"Applying {len(pre_notes)} steering note(s) to research plan...", kind="steer"
            )
        plan_resp = await self._chat_completion(
            agent_id,
            {
                "messages": [{
                    "role": "user",
                    "content": f"Break this research topic into 3 focused sub-questions. Return ONLY valid JSON object {{'questions': ['...', '...', '...']}} for: {spec.objective}{pre_steer}",
                }],
                "response_format": {"type": "json_object"},
                "max_tokens": 384,
                "chat_template_kwargs": {"enable_thinking": False},
            },
            model_id=spec.model_id,
            priority=spec.priority,
        )
        try:
            raw = json.loads(plan_resp["choices"][0]["message"]["content"])
        except Exception:
            raw = {"questions": [spec.objective]}
        questions = raw if isinstance(raw, list) else raw.get("questions", [spec.objective])
        sub_specs = [
            AgentSpawnSpec(
                role=AgentRole.CLONE,
                name=f"Analyst {i+1}",
                objective=f"{q}\n(Respond concisely in structured bullets, max 300 words.)",
                can_spawn_children=False,
                tools_enabled=False,
                model_id=spec.model_id,
                conv_id=spec.conv_id,
                max_tokens=800,
                enable_thinking=False,
            )
            for i, q in enumerate(questions[:3])
        ]
        findings = await self.spawn_batch(sub_specs, depth=1, parent_id=agent_id)

        mid_notes = self._drain_steering_notes(agent_id)
        mid_steer = f"\n\n{self._format_steer_block(mid_notes)}" if mid_notes else ""
        if mid_notes:
            await self._emit_agent_log(
                agent_id, f"Applying {len(mid_notes)} steering note(s) to research synthesis...", kind="steer"
            )
        compact_findings = self._format_handoff_packet(findings, max_output_chars=1600)
        report_resp = await self._chat_completion(
            agent_id,
            {
                "messages": [{
                    "role": "user",
                    "content": (
                        f"Compile a structured Deep Research Report with citations on '{spec.objective}' "
                        f"from these findings:\n{compact_findings}{mid_steer}"
                    ),
                }],
                "max_tokens": 2048,
            },
            model_id=spec.model_id,
            priority=spec.priority,
        )
        report = report_resp["choices"][0]["message"]["content"]

        post_notes = self._drain_steering_notes(agent_id)
        if post_notes:
            await self._emit_agent_log(
                agent_id, f"Revising research report with {len(post_notes)} late steering note(s)...", kind="steer"
            )
            rev_resp = await self._chat_completion(
                agent_id,
                {
                    "messages": [{
                        "role": "user",
                        "content": (
                            f"Revise this Deep Research Report on '{spec.objective}' to incorporate the user's updates:\n\n"
                            f"{report}\n\n{self._format_steer_block(post_notes)}"
                        ),
                    }]
                },
                model_id=spec.model_id,
            )
            report = rev_resp["choices"][0]["message"]["content"]

        return AgentResult(agent_id=agent_id, name=spec.name, role=spec.role, status="completed", output=report)

    async def _dispatch_browser(self, agent_id: str, spec: AgentSpawnSpec) -> AgentResult:
        url_match = next((tok for tok in spec.objective.split() if tok.startswith("http")), "")
        # Gate external web reads when appliance is in strict offline-first mode (local_only)
        routing_mode = (
            self._store.get_all_settings().get("cloud_routing_mode", "local_only")
            if self._store
            else "local_only"
        )
        if routing_mode != "allow_cloud" or spec.require_approval:
            await self._emit_agent_log(
                agent_id,
                f"Offline-first gate: awaiting approval for external read: {url_match or spec.objective}",
                kind="warning",
            )
            approved, _ = await self._request_human_approval(
                agent_id,
                f"External Web Read: {url_match or spec.objective}",
                risk_level=CAPABILITY_TIERS[spec.role.value],
            )
            if not approved:
                return AgentResult(
                    agent_id=agent_id, name=spec.name, role=spec.role, status="rejected", output="External read rejected in offline-first mode."
                )
        await self._emit_agent_log(agent_id, f"Browser Agent fetching & parsing target: {spec.objective}")
        page_text = ""
        if url_match:
            import ipaddress
            import re as _re
            from urllib.parse import urlparse
            parsed = urlparse(url_match)
            host_l = (parsed.hostname or "").lower()
            blocked = parsed.scheme not in ("http", "https") or host_l in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host_l.endswith(".local")
            if not blocked and host_l:
                try:
                    ip = ipaddress.ip_address(host_l)
                    blocked = ip.is_private or ip.is_loopback or ip.is_link_local
                except ValueError:
                    pass
            if blocked:
                page_text = f"Blocked unsafe or local-network URL: {url_match}"
            else:
                try:
                    async with self._tool_io_sem:
                        r = await self._external_http.get(url_match, follow_redirects=True, timeout=15.0)
                    raw_html = _re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", r.text, flags=_re.I | _re.S)
                    clean_txt = _re.sub(r"<[^>]+>", " ", raw_html)
                    page_text = _re.sub(r"\s+", " ", clean_txt).strip()[:8000]
                except Exception as e:
                    page_text = f"Fetch error: {e}"

        notes = self._drain_steering_notes(agent_id)
        steer_suffix = f"\n\n{self._format_steer_block(notes)}" if notes else ""
        if notes:
            await self._emit_agent_log(
                agent_id, f"Applying {len(notes)} steering note(s) to browser summary...", kind="steer"
            )
        summary_resp = await self._chat_completion(
            agent_id,
            {
                "messages": [{
                    "role": "user",
                    "content": f"Browser task: {spec.objective}\nExtracted DOM/Text:\n{page_text}{steer_suffix}",
                }]
            },
            model_id=spec.model_id,
        )
        return AgentResult(
            agent_id=agent_id,
            name=spec.name,
            role=spec.role,
            status="completed",
            output=summary_resp["choices"][0]["message"]["content"],
        )

    async def _dispatch_notebook(self, agent_id: str, spec: AgentSpawnSpec) -> AgentResult:
        await self._emit_agent_log(agent_id, "Code Interpreter executing stateful Python cell...")
        out = await self._shell.run_python_cell(spec.objective)
        return AgentResult(agent_id=agent_id, name=spec.name, role=spec.role, status="completed", output=out)

    async def _dispatch_self_code(self, agent_id: str, spec: AgentSpawnSpec) -> AgentResult:
        mode = get_computer_access_mode(self._store)
        if mode == "read_only":
            return AgentResult(
                agent_id=agent_id,
                name=spec.name,
                role=spec.role,
                status="rejected",
                output="Blocked: computer_access_mode is set to read_only.",
            )
        repo_root = resolve_repo_root()
        await self._emit_agent_log(agent_id, f"L4 Self-Code ({mode}): locating target file...")

        pre_notes = self._drain_steering_notes(agent_id)
        pre_steer = f"\n\n{self._format_steer_block(pre_notes)}" if pre_notes else ""
        if pre_notes:
            await self._emit_agent_log(
                agent_id, f"Applying {len(pre_notes)} steering note(s) to self-code target selection...", kind="steer"
            )

        # Step 1: Identify target file and read its actual contents before proposing edits
        raw_target = _extract_candidate_repo_path(spec.objective, repo_root)
        if not raw_target and mode == "full_auto":
            raw_target = _extract_candidate_host_path(spec.objective)
        if not raw_target:
            scope_desc = (
                f"the target file path on this computer or inside {repo_root}"
                if mode == "full_auto"
                else "the single relative file path inside the Frogger 1 repository"
            )
            locate_prompt = (
                f"Identify {scope_desc} that should be edited for the following task. "
                "Return ONLY JSON with key 'target_path'.\n"
                f"Task: {spec.objective}{pre_steer}"
            )
            loc_data = await self._chat_completion(
                agent_id,
                {
                    "messages": [{"role": "user", "content": locate_prompt}],
                    "response_format": {"type": "json_object"},
                    "max_tokens": 256,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
                model_id=spec.model_id,
                priority=spec.priority,
            )
            loc_bundle = json.loads(loc_data["choices"][0]["message"]["content"])
            raw_target = str(loc_bundle.get("target_path", ""))

        target, rel_path = _resolve_self_code_target(raw_target, repo_root, mode)
        prev_content = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
        await self._emit_agent_log(
            agent_id, f"L4 Self-Code: read {rel_path} ({len(prev_content)} chars), proposing minimal edit..."
        )

        # Step 2: Propose changes with the actual file content in context
        step2_notes = self._drain_steering_notes(agent_id)
        all_step2_notes = [*pre_notes, *step2_notes]
        step2_steer = f"\n\n{self._format_steer_block(all_step2_notes)}" if all_step2_notes else ""
        if step2_notes:
            await self._emit_agent_log(
                agent_id, f"Applying {len(step2_notes)} steering note(s) to self-code patch...", kind="steer"
            )
        prompt = (
            "You are proposing a safe, minimal edit to the Frogger 1 application codebase.\n"
            f"Target file: {rel_path}\n"
            f"Current file content:\n```\n{prev_content[:60000]}\n```\n\n"
            "Return ONLY JSON with keys: 'target_path' (relative path inside repo), "
            "'summary' (1-sentence description), and 'new_content' (full updated file text).\n"
            f"Task: {spec.objective}{step2_steer}"
        )
        data = await self._chat_completion(
            agent_id,
            {
                "messages": [{"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"},
            },
            model_id=spec.model_id,
        )
        raw_proposal = data["choices"][0]["message"]["content"]

        post_notes = self._drain_steering_notes(agent_id)
        if post_notes:
            await self._emit_agent_log(
                agent_id, f"Revising self-code proposal with {len(post_notes)} steering note(s)...", kind="steer"
            )
            rev_prompt = (
                "Update this proposed Frogger 1 code edit JSON to incorporate the user's mid-task steering notes.\n"
                f"Target file: {rel_path}\n"
                f"Previous JSON proposal:\n{raw_proposal[:60000]}\n\n"
                f"{self._format_steer_block(post_notes)}\n\n"
                "Return ONLY JSON with keys 'target_path', 'summary', and 'new_content'."
            )
            rev_data = await self._chat_completion(
                agent_id,
                {
                    "messages": [{"role": "user", "content": rev_prompt}],
                    "response_format": {"type": "json_object"},
                },
                model_id=spec.model_id,
            )
            raw_proposal = rev_data["choices"][0]["message"]["content"]

        bundle = json.loads(raw_proposal)
        proposed_raw = str(bundle.get("target_path") or rel_path)
        if proposed_raw != rel_path:
            target, rel_path = _resolve_self_code_target(proposed_raw, repo_root, mode)
            prev_content = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""

        new_content = str(bundle.get("new_content", prev_content))

        # Step 3: Pre-gate syntax validation
        suffix = target.suffix.lower()
        if suffix == ".py":
            try:
                ast.parse(new_content, filename=rel_path)
            except SyntaxError as se:
                await self._emit_agent_log(
                    agent_id, f"Pre-gate Python syntax error in {rel_path}: {se}", kind="error"
                )
                raise ValueError(f"Pre-gate Python syntax validation failed for {rel_path}: {se}") from se
        elif suffix == ".json":
            try:
                json.loads(new_content)
            except json.JSONDecodeError as je:
                await self._emit_agent_log(
                    agent_id, f"Pre-gate JSON syntax error in {rel_path}: {je}", kind="error"
                )
                raise ValueError(f"Pre-gate JSON validation failed for {rel_path}: {je}") from je

        # Step 4: Compute diff & diff_stats
        diff_lines = list(difflib.unified_diff(
            prev_content.splitlines(keepends=True),
            new_content.splitlines(keepends=True),
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
        ))
        diff_text = "".join(diff_lines) or "(no changes)"
        diff_stats = {
            "added": sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++")),
            "removed": sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---")),
            "sha256_before": hashlib.sha256(prev_content.encode("utf-8")).hexdigest(),
            "sha256_after": hashlib.sha256(new_content.encode("utf-8")).hexdigest(),
        }

        patch_rec = None
        if self._store:
            patch_rec = self._store.save_patch(agent_id, str(target), diff_text, prev_content, new_content, status="pending")

        summary = bundle.get("summary") or f"Modify {rel_path}"
        if mode != "full_auto" or spec.require_approval is True:
            await self._emit_agent_log(
                agent_id,
                f"Awaiting L4 approval for {rel_path} (+{diff_stats['added']}/-{diff_stats['removed']} lines)",
                kind="warning",
                meta=diff_stats,
            )
            approved, _ = await self._request_human_approval(
                agent_id,
                f"Self-Code Edit: {rel_path} — {summary}",
                risk_level=CAPABILITY_TIERS[spec.role.value],
                diff_preview=diff_text[:3000],
                diff_stats=diff_stats,
            )
            if not approved:
                if self._store and patch_rec:
                    self._store.update_patch_status(patch_rec["id"], "rejected")
                await self._emit_agent_log(agent_id, f"L4 Self-Code REJECTED for {rel_path}", kind="warning")
                return AgentResult(
                    agent_id=agent_id,
                    name=spec.name,
                    role=spec.role,
                    status="rejected",
                    output="Self-code edit rejected by operator.",
                )
        else:
            await self._emit_agent_log(
                agent_id,
                f"Full computer access active: applying {rel_path} (+{diff_stats['added']}/-{diff_stats['removed']} lines)",
                meta=diff_stats,
            )

        target, rel_path = _resolve_self_code_target(str(target), repo_root, mode)
        target.parent.mkdir(parents=True, exist_ok=True)

        # Step 5: Atomic write via temp file + os.replace()
        fd, tmp_path = tempfile.mkstemp(prefix=".frogger_patch_", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as tmp_f:
                tmp_f.write(new_content)
                tmp_f.flush()
                os.fsync(tmp_f.fileno())
            os.replace(tmp_path, target)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

        if self._store and patch_rec:
            self._store.update_patch_status(patch_rec["id"], "applied")
        await self._emit_agent_log(
            agent_id,
            f"L4 Self-Code APPLIED to {rel_path} (patch {patch_rec['id'] if patch_rec else 'n/a'})",
            kind="success",
            meta=diff_stats,
        )
        return AgentResult(
            agent_id=agent_id,
            name=spec.name,
            role=spec.role,
            status="completed",
            output=f"Applied self-code patch to {rel_path}: {summary}",
            artifacts=[rel_path],
        )

DynamicSwarmOrchestrator = FroggerSwarmOrchestrator
