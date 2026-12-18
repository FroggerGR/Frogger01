"""Modular FastAPI v4+ router for MCP, Skills, VPN Continuity, Browser Takeover, Studios, and System tools."""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import mimetypes
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse

from frogger_backend.core.config import load_config
from frogger_backend.core.lan import get_vpn_addresses
from frogger_backend.core.logging import get_logger
from frogger_backend.schemas.mascot import FrogActivity, MascotStateEvent

logger = get_logger("frogger.routes_v4")

_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_SAFE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SAFE_FILENAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")

_RISK_PATTERNS: tuple[tuple[str, str, float, str], ...] = (
    ("conflict_marker", r"^(?:\+)(?:<<<<<<<|=======|>>>>>>>)", 0.45, "high"),
    ("secret_leak", r"(?:sk-[A-Za-z0-9]{16,}|hf_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|BEGIN (?:RSA|EC|OPENSSH) PRIVATE KEY)", 0.50, "high"),
    ("destructive_rm", r"\brm\s+-rf\s+/(?:\s|$)", 0.45, "high"),
    ("shell_true", r"subprocess\.[A-Za-z_]+\([^)]*shell\s*=\s*True", 0.20, "medium"),
    ("dynamic_exec", r"\b(?:eval|exec)\s*\(", 0.15, "medium"),
)


@dataclass
class V4RouterDeps:
    """Decoupled dependency container for build_v4_router()."""

    data_dir: Path | None = None
    sandbox_dir: Path | None = None
    media_dir: Path | None = None
    store: Any = None
    event_bus: Any = None
    lan_manager: Any = None
    mcp_bridge: Any = None
    tool_registry: Any = None
    skill_registry: Any = None
    deferred_daemon: Any = None
    browser_manager: Any = None
    worktree_manager: Any = None
    diff_reviewer: Callable[..., Any] | None = None
    cad_renderer: Callable[..., Any] | None = None
    game_scaffolder: Callable[..., Any] | None = None
    office_exporter: Callable[..., Any] | None = None
    motion_renderer: Callable[..., Any] | None = None
    audio_generator: Callable[..., Any] | None = None
    llm_router: Any = None
    mascot_emit: Callable[[dict[str, Any]], Awaitable[None]] | None = None


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _validate_id(value: str, label: str = "id") -> str:
    clean = (value or "").strip()
    if not _SAFE_ID_RE.match(clean):
        raise HTTPException(status_code=400, detail=f"Invalid {label}: '{value}'.")
    return clean


def _validate_slug(value: str, label: str = "slug") -> str:
    clean = (value or "").strip().lower()
    if not _SAFE_SLUG_RE.match(clean):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {label} '{value}'. Must match ^[a-z0-9][a-z0-9_-]{{0,63}}$.",
        )
    return clean


def _mask_secret(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:4]}***{secret[-4:]}"


def get_optional_binaries_status() -> dict[str, dict[str, Any]]:
    """Probe availability of optional external binaries and Python packages gracefully."""
    binary_probes: dict[str, tuple[str, ...]] = {
        "ffmpeg": ("ffmpeg",),
        "openscad": ("openscad",),
        "manim": ("manim",),
        "remotion": ("remotion",),
        "libreoffice": ("libreoffice", "soffice"),
        "playwright": ("playwright",),
        "xvfb": ("Xvfb", "xvfb-run"),
        "websockify": ("websockify",),
        "tailscale": ("tailscale",),
        "wg": ("wg",),
        "git": ("git",),
        "node": ("node",),
        "npx": ("npx",),
    }
    pkg_probes: tuple[str, ...] = ("cadquery", "trimesh", "manim", "playwright")

    statuses: dict[str, dict[str, Any]] = {}
    for name, candidates in binary_probes.items():
        found_path: str | None = None
        for cmd in candidates:
            found_path = shutil.which(cmd)
            if found_path:
                break
        if name == "ffmpeg" and not found_path:
            from frogger_backend.voice.audio_overview import resolve_ffmpeg_exe

            found_path = resolve_ffmpeg_exe()
        statuses[name] = {
            "available": bool(found_path),
            "path": found_path,
            "kind": "binary",
        }

    for pkg in pkg_probes:
        has_pkg = False
        try:
            has_pkg = importlib.util.find_spec(pkg) is not None
        except Exception:
            has_pkg = False
        existing = statuses.get(pkg)
        if existing is not None:
            if not existing["available"] and has_pkg:
                existing["available"] = True
                existing["kind"] = "python_pkg"
            existing["python_pkg"] = has_pkg
        else:
            statuses[pkg] = {
                "available": has_pkg,
                "path": None,
                "kind": "python_pkg",
                "python_pkg": has_pkg,
            }
    return statuses


def _heuristic_diff_review(slug: str, agent_id: str, diff_text: str) -> dict[str, Any]:
    """Deterministic confidence-scored static diff reviewer."""
    lines = diff_text.splitlines() if diff_text else []
    files: list[str] = []
    additions = 0
    deletions = 0
    findings: list[dict[str, Any]] = []

    for line in lines:
        if line.startswith("+++ b/"):
            fname = line[6:].strip()
            if fname and fname not in files:
                files.append(fname)
        elif line.startswith("+") and not line.startswith("+++"):
            additions += 1
            for code, pattern, penalty, severity in _RISK_PATTERNS:
                if re.search(pattern, line):
                    findings.append(
                        {
                            "rule": code,
                            "severity": severity,
                            "penalty": penalty,
                            "snippet": line[:160],
                        }
                    )
        elif line.startswith("-") and not line.startswith("---"):
            deletions += 1

    if not diff_text.strip():
        return {
            "slug": slug,
            "agent_id": agent_id,
            "confidence": 0.25,
            "risk_level": "medium",
            "verdict": "review_needed",
            "summary": "No diff changes detected for review.",
            "findings": [],
            "stats": {"files_changed": 0, "additions": 0, "deletions": 0},
        }

    score = 0.92
    if additions + deletions > 600:
        score -= 0.12
    elif additions + deletions > 250:
        score -= 0.05
    for f in findings:
        score -= float(f["penalty"])
    confidence = round(max(0.0, min(1.0, score)), 3)

    has_high = any(f["severity"] == "high" for f in findings)
    if has_high or confidence < 0.45:
        risk_level = "high"
        verdict = "reject"
    elif findings or confidence < 0.75:
        risk_level = "medium"
        verdict = "review_needed"
    else:
        risk_level = "low"
        verdict = "approve"

    return {
        "slug": slug,
        "agent_id": agent_id,
        "confidence": confidence,
        "risk_level": risk_level,
        "verdict": verdict,
        "summary": (
            f"Reviewed {len(files) or 1} file(s) (+{additions}/-{deletions} lines); "
            f"{len(findings)} finding(s), confidence={confidence:.2f} ({verdict})."
        ),
        "findings": findings,
        "stats": {
            "files_changed": len(files) if files else 1,
            "additions": additions,
            "deletions": deletions,
        },
    }


def build_v4_router(deps: V4RouterDeps | None = None) -> APIRouter:
    """Create modular FastAPI router for Frogger 1 V4+ endpoints."""
    cfg_defaults = load_config()
    d = deps or V4RouterDeps()
    data_dir = Path(d.data_dir) if d.data_dir is not None else cfg_defaults.data_dir
    sandbox_dir = Path(d.sandbox_dir) if d.sandbox_dir is not None else (data_dir / "sandbox")
    media_dir = Path(d.media_dir) if d.media_dir is not None else (data_dir / "media")

    router = APIRouter(prefix="/api/v1", tags=["frogger-v4"])

    async def _emit_mascot(activity: FrogActivity, prop: str | None = None, *, glance_at_user: bool = False) -> None:
        payload = MascotStateEvent(
            activity=activity,
            prop=prop,
            glance_at_user=glance_at_user,
        ).model_dump()
        if d.mascot_emit is not None:
            try:
                await d.mascot_emit(payload)
            except Exception:
                pass
        elif d.event_bus is not None and hasattr(d.event_bus, "publish"):
            try:
                await d.event_bus.publish("mascot", payload)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 1. MCP Servers & Events
    # ------------------------------------------------------------------
    @router.get("/mcp/servers")
    async def list_mcp_servers() -> dict[str, Any]:
        if d.mcp_bridge is None:
            return {"servers": [], "count": 0, "configured": False}
        servers = d.mcp_bridge.list_servers()
        return {"servers": servers, "count": len(servers), "configured": True}

    @router.post("/mcp/servers")
    async def upsert_mcp_server(body: dict[str, Any]) -> dict[str, Any]:
        if d.mcp_bridge is None:
            raise HTTPException(status_code=503, detail="MCP bridge is not initialized")
        raw_id = str(body.get("id") or body.get("server_id") or "").strip()
        if not raw_id:
            raise HTTPException(status_code=400, detail="MCP server 'id' is required")
        server_id = _validate_id(raw_id, "server_id")
        try:
            saved = d.mcp_bridge.upsert_server(server_id, body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        sync_result: dict[str, Any] | None = None
        if bool(body.get("auto_sync", True)) and bool(saved.get("enabled", True)):
            sync_result = await d.mcp_bridge.connect_server(server_id)
            saved = d.mcp_bridge.get_server(server_id) or saved
        return {"status": "saved", "server": saved, "sync": sync_result}

    @router.delete("/mcp/servers/{server_id}")
    async def delete_mcp_server(server_id: str) -> dict[str, Any]:
        if d.mcp_bridge is None:
            raise HTTPException(status_code=503, detail="MCP bridge is not initialized")
        clean_id = _validate_id(server_id, "server_id")
        removed = await d.mcp_bridge.remove_server(clean_id)
        if not removed:
            raise HTTPException(status_code=404, detail=f"MCP server '{clean_id}' not found")
        return {"status": "deleted", "server_id": clean_id}

    @router.post("/mcp/servers/{server_id}/sync")
    async def sync_mcp_server(server_id: str) -> dict[str, Any]:
        if d.mcp_bridge is None:
            raise HTTPException(status_code=503, detail="MCP bridge is not initialized")
        clean_id = _validate_id(server_id, "server_id")
        try:
            res = await d.mcp_bridge.connect_server(clean_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await _emit_mascot(FrogActivity.CURIOUS, prop="antenna", glance_at_user=True)
        return res

    @router.post("/mcp/events/{source}")
    async def ingest_mcp_event(
        source: str,
        body: dict[str, Any] | None = Body(default=None),
    ) -> dict[str, Any]:
        clean_source = _validate_id(source, "source")
        payload = body if isinstance(body, dict) else {}
        if d.mcp_bridge is not None:
            return await d.mcp_bridge.handle_event(clean_source, payload)

        job = None
        if d.deferred_daemon is not None:
            job = d.deferred_daemon.enqueue(
                kind="research_later",
                title=str(payload.get("title") or f"MCP event from {clean_source}"),
                payload={"mcp_source": clean_source, "event": payload},
            )
        if d.event_bus is not None and hasattr(d.event_bus, "publish"):
            await d.event_bus.publish(
                "mcp_event_enqueued",
                {
                    "source": clean_source,
                    "job_id": job.get("id") if isinstance(job, dict) else None,
                    "payload": payload,
                },
            )
        return {"status": "enqueued", "source": clean_source, "job": job}

    @router.post("/mcp/call")
    async def call_mcp_tool(body: dict[str, Any]) -> dict[str, Any]:
        registry = d.tool_registry or (getattr(d.mcp_bridge, "_tool_registry", None) if d.mcp_bridge is not None else None)
        if registry is None:
            raise HTTPException(status_code=503, detail="Tool registry is not initialized")

        raw_name = str(body.get("name") or body.get("tool") or "").strip()
        server_id = str(body.get("server_id") or "").strip()
        arguments = body.get("arguments") if isinstance(body.get("arguments"), dict) else {}
        if not raw_name:
            raise HTTPException(status_code=400, detail="Provide MCP tool 'name' or 'tool'.")

        candidates = [raw_name]
        if server_id and not raw_name.startswith("mcp."):
            candidates.insert(0, f"mcp.{server_id}.{raw_name}")

        registered_names: set[str] = (
            {str(t.name) for t in registry.list_tools()}
            if hasattr(registry, "list_tools")
            else set()
        )
        resolved_name: str | None = None
        for cand in candidates:
            if cand in registered_names or (hasattr(registry, "get") and registry.get(cand) is not None):
                resolved_name = cand
                break
        if resolved_name is None:
            raise HTTPException(status_code=404, detail=f"MCP tool '{raw_name}' is not registered")
        if not resolved_name.startswith("mcp."):
            raise HTTPException(status_code=403, detail="Only MCP-namespaced tools may be invoked via /mcp/call")

        from frogger_backend.orchestrator.tool_registry import ToolContext

        ctx = ToolContext(
            surface="chat",
            conv_id=str(body.get("conv_id") or "mcp_card"),
        )
        res = await registry.execute(f"mcp_{uuid.uuid4().hex[:8]}", resolved_name, arguments, ctx)
        await _emit_mascot(FrogActivity.CODING, prop="antenna", glance_at_user=False)
        return {
            "status": res.status,
            "tool": res.tool,
            "summary": res.summary,
            "data": res.data,
            "card_type": res.card_type,
        }

    # ------------------------------------------------------------------
    # 2. Skills Registry
    # ------------------------------------------------------------------
    @router.get("/skills")
    async def list_skills() -> dict[str, Any]:
        if d.skill_registry is None:
            return {"skills": [], "count": 0}
        skills = d.skill_registry.list_index()
        return {"skills": skills, "count": len(skills)}

    @router.post("/skills")
    async def create_or_update_skill(body: dict[str, Any]) -> dict[str, Any]:
        if d.skill_registry is None:
            raise HTTPException(status_code=503, detail="Skill registry is not initialized")
        slug = _validate_slug(str(body.get("slug") or ""), "slug")
        try:
            pkg = d.skill_registry.save_skill(
                slug,
                name=str(body.get("name") or slug),
                description=str(body.get("description") or ""),
                triggers=body.get("triggers") if isinstance(body.get("triggers"), list) else None,
                allowed_tools=body.get("allowed_tools") if isinstance(body.get("allowed_tools"), list) else None,
                body_markdown=str(body.get("body_markdown") or body.get("body") or ""),
                extra_files=body.get("extra_files") if isinstance(body.get("extra_files"), dict) else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "saved", "skill": pkg.to_dict()}

    @router.get("/skills/{slug}")
    async def get_skill_detail(slug: str) -> dict[str, Any]:
        if d.skill_registry is None:
            raise HTTPException(status_code=503, detail="Skill registry is not initialized")
        clean_slug = (slug or "").strip().lower()
        pkg = d.skill_registry.get_skill(clean_slug)
        if pkg is None:
            raise HTTPException(status_code=404, detail=f"Skill '{slug}' not found")
        return pkg.to_dict()

    # ------------------------------------------------------------------
    # 3. VPN / Tailscale / WireGuard Continuity
    # ------------------------------------------------------------------
    @router.get("/system/vpn")
    async def get_vpn_status() -> dict[str, Any]:
        if d.lan_manager is not None and hasattr(d.lan_manager, "get_vpn_status"):
            return d.lan_manager.get_vpn_status()
        info = get_vpn_addresses()
        return {
            "enabled": False,
            "vpn_continuity_enabled": False,
            "provider": "auto",
            "require_pin": True,
            "urls": [],
            **info,
        }

    @router.post("/system/vpn")
    async def update_vpn_settings(body: dict[str, Any]) -> dict[str, Any]:
        if d.lan_manager is None or not hasattr(d.lan_manager, "configure_vpn"):
            raise HTTPException(status_code=503, detail="LAN/VPN manager is not initialized")
        enabled = body.get("enabled", body.get("vpn_continuity_enabled"))
        provider = body.get("provider", body.get("vpn_provider"))
        require_pin = body.get("require_pin", body.get("vpn_require_pin"))
        try:
            updated = d.lan_manager.configure_vpn(
                enabled=bool(enabled) if enabled is not None else None,
                provider=str(provider) if provider is not None else None,
                require_pin=bool(require_pin) if require_pin is not None else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if d.event_bus is not None and hasattr(d.event_bus, "publish"):
            await d.event_bus.publish("vpn_settings", updated)
        return updated

    # ------------------------------------------------------------------
    # 4. Visual Browser Takeover
    # ------------------------------------------------------------------
    @router.get("/browser/status")
    async def get_browser_status() -> dict[str, Any]:
        bins = get_optional_binaries_status()
        browser_bins = {
            k: bins[k] for k in ("playwright", "xvfb", "websockify") if k in bins
        }
        mgr_status: dict[str, Any] = {}
        if d.browser_manager is not None:
            if hasattr(d.browser_manager, "get_status"):
                mgr_status = await _maybe_await(d.browser_manager.get_status())
            elif hasattr(d.browser_manager, "status"):
                mgr_status = await _maybe_await(d.browser_manager.status())
        return {
            "available": bool(browser_bins.get("playwright", {}).get("available")),
            "takeover_ready": bool(
                browser_bins.get("xvfb", {}).get("available")
                and browser_bins.get("websockify", {}).get("available")
            ),
            "binaries": browser_bins,
            "sessions": mgr_status.get("sessions", []),
            **{k: v for k, v in mgr_status.items() if k != "sessions"},
        }

    @router.post("/browser/{session_id}/takeover")
    async def browser_takeover(
        session_id: str,
        body: dict[str, Any] | None = Body(default=None),
    ) -> dict[str, Any]:
        sid = _validate_id(session_id, "session_id")
        if d.browser_manager is None:
            raise HTTPException(status_code=503, detail="Visual browser takeover manager is not initialized")
        payload = body or {}
        fn = getattr(d.browser_manager, "takeover", None)
        if callable(fn):
            sig = inspect.signature(fn)
            res = await _maybe_await(fn(sid, payload) if len(sig.parameters) >= 2 else fn(sid))
        else:
            req_fn = getattr(d.browser_manager, "request_human_takeover", None)
            if not callable(req_fn):
                raise HTTPException(status_code=501, detail="Browser takeover not supported by active manager")
            reason = str(payload.get("reason") or "Human takeover requested from Frogger UI.").strip()
            res = await _maybe_await(req_fn(reason, session_id=sid, wait_for_resume=False))
        if res is None:
            raise HTTPException(status_code=404, detail=f"Browser session '{sid}' not found")
        await _emit_mascot(FrogActivity.PEEKING, prop="laptop", glance_at_user=True)
        return res if isinstance(res, dict) else {"session_id": sid, "takeover": True, "result": res}

    @router.post("/browser/{session_id}/resume")
    async def browser_resume(
        session_id: str,
        body: dict[str, Any] | None = Body(default=None),
    ) -> dict[str, Any]:
        sid = _validate_id(session_id, "session_id")
        if d.browser_manager is None:
            raise HTTPException(status_code=503, detail="Visual browser takeover manager is not initialized")
        fn = getattr(d.browser_manager, "resume", None)
        if callable(fn):
            sig = inspect.signature(fn)
            res = await _maybe_await(fn(sid, body or {}) if len(sig.parameters) >= 2 else fn(sid))
        else:
            res_fn = getattr(d.browser_manager, "resume_from_human", None)
            if not callable(res_fn):
                raise HTTPException(status_code=501, detail="Browser resume not supported by active manager")
            res = await _maybe_await(res_fn(session_id=sid))
        if res is None:
            raise HTTPException(status_code=404, detail=f"Browser session '{sid}' not found")
        await _emit_mascot(FrogActivity.EXPLORING, prop="compass", glance_at_user=False)
        return res if isinstance(res, dict) else {"session_id": sid, "takeover": False, "result": res}

    @router.get("/browser/vnc/{session_id}")
    async def get_browser_vnc(session_id: str) -> dict[str, Any]:
        sid = _validate_id(session_id, "session_id")
        if d.browser_manager is None:
            raise HTTPException(status_code=503, detail="Visual browser takeover manager is not initialized")
        fn = getattr(d.browser_manager, "get_vnc_info", None) or getattr(d.browser_manager, "get_session", None)
        if not callable(fn):
            raise HTTPException(status_code=501, detail="Browser VNC info not supported by active manager")
        info = await _maybe_await(fn(sid))
        if not info:
            raise HTTPException(status_code=404, detail=f"Browser session '{sid}' not found")
        if not isinstance(info, dict) and hasattr(info, "status") and callable(info.status):
            info = info.status()
        return info if isinstance(info, dict) else {"session_id": sid, "vnc": str(info)}

    # ------------------------------------------------------------------
    # 5. Studio Worktrees, Confidence-Scored Diff Reviewer & Creative Engines
    # ------------------------------------------------------------------
    async def _resolve_repo_diff(slug: str, agent_id: str) -> dict[str, Any]:
        safe_slug = _validate_slug(slug, "slug")
        safe_agent = _validate_id(agent_id, "agent_id")
        if d.worktree_manager is not None and hasattr(d.worktree_manager, "get_diff"):
            res = await _maybe_await(d.worktree_manager.get_diff(safe_slug, safe_agent))
            if res is None:
                raise HTTPException(status_code=404, detail=f"Worktree '{safe_agent}' for '{safe_slug}' not found")
            if isinstance(res, str):
                return {"slug": safe_slug, "agent_id": safe_agent, "diff": res}
            return dict(res)

        candidates = (
            sandbox_dir / "repos" / safe_slug / "worktrees" / safe_agent,
            sandbox_dir / "worktrees" / safe_slug / safe_agent,
            sandbox_dir / "repos" / safe_slug,
            sandbox_dir / "apps" / safe_slug,
        )
        repo_path = next((p for p in candidates if (p / ".git").exists()), None)
        if repo_path is None:
            raise HTTPException(status_code=404, detail=f"Git repo/worktree for '{safe_slug}' ({safe_agent}) not found")
        git_bin = shutil.which("git")
        if not git_bin:
            return {"slug": safe_slug, "agent_id": safe_agent, "diff": "", "available": False, "detail": "git binary not installed"}
        proc = subprocess.run(
            [git_bin, "-C", str(repo_path), "diff", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return {
            "slug": safe_slug,
            "agent_id": safe_agent,
            "repo_path": str(repo_path),
            "diff": proc.stdout,
            "stderr": proc.stderr.strip(),
        }

    @router.get("/sandbox/repos/{slug}/diff/{agent_id}")
    async def get_repo_agent_diff(slug: str, agent_id: str) -> dict[str, Any]:
        return await _resolve_repo_diff(slug, agent_id)

    @router.post("/sandbox/repos/{slug}/review/{agent_id}")
    async def review_repo_agent_diff(
        slug: str,
        agent_id: str,
        body: dict[str, Any] | None = Body(default=None),
    ) -> dict[str, Any]:
        safe_slug = _validate_slug(slug, "slug")
        safe_agent = _validate_id(agent_id, "agent_id")
        payload = body or {}
        diff_text = payload.get("diff")
        if diff_text is None:
            diff_data = await _resolve_repo_diff(safe_slug, safe_agent)
            diff_text = str(diff_data.get("diff") or "")
        else:
            diff_text = str(diff_text)

        if d.diff_reviewer is not None:
            res = await _maybe_await(d.diff_reviewer(safe_slug, safe_agent, diff_text, payload))
            return res if isinstance(res, dict) else {"result": res}

        review = _heuristic_diff_review(safe_slug, safe_agent, diff_text)
        await _emit_mascot(FrogActivity.READING, prop="magnifier", glance_at_user=True)
        return review

    @router.post("/sandbox/cad/render")
    async def render_cad_model(body: dict[str, Any]) -> dict[str, Any]:
        if d.cad_renderer is not None:
            res = await _maybe_await(d.cad_renderer(body))
            return res if isinstance(res, dict) else {"result": res}

        slug = _validate_slug(str(body.get("slug") or "cad-model"), "slug")
        code = str(body.get("code") or body.get("script") or "").strip()
        engine = str(body.get("engine") or "auto").strip().lower()
        fmt = str(body.get("format") or "stl").strip().lower()
        if fmt not in {"stl", "step", "obj", "glb", "off"}:
            raise HTTPException(status_code=400, detail=f"Unsupported CAD format '{fmt}'.")

        cad_dir = (sandbox_dir / "cad" / slug).resolve()
        if not cad_dir.is_relative_to(sandbox_dir.resolve()):
            raise HTTPException(status_code=403, detail="Invalid CAD directory")
        cad_dir.mkdir(parents=True, exist_ok=True)
        ext = "scad" if engine == "openscad" or "module " in code or "cube(" in code else "py"
        src_path = cad_dir / f"model.{ext}"
        if code:
            src_path.write_text(code, encoding="utf-8")

        bins = get_optional_binaries_status()
        has_openscad = bins["openscad"]["available"]
        has_cadquery = bins["cadquery"]["available"]
        has_trimesh = bins["trimesh"]["available"]

        if ext == "scad" and has_openscad and code:
            out_path = cad_dir / f"model.{fmt}"
            proc = await asyncio.create_subprocess_exec(
                str(bins["openscad"]["path"]),
                "-o",
                str(out_path),
                str(src_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=60.0)
            if proc.returncode == 0 and out_path.is_file():
                await _emit_mascot(FrogActivity.BUILDING, prop="blueprint", glance_at_user=True)
                return {
                    "status": "rendered",
                    "available": True,
                    "engine": "openscad",
                    "slug": slug,
                    "source_path": str(src_path),
                    "output_path": str(out_path),
                    "format": fmt,
                }
            return {
                "status": "error",
                "available": True,
                "engine": "openscad",
                "slug": slug,
                "detail": stderr_b.decode("utf-8", errors="replace").strip() or "OpenSCAD render failed",
            }

        missing = [
            name
            for name, ok in (("openscad", has_openscad), ("cadquery", has_cadquery), ("trimesh", has_trimesh))
            if not ok
        ]
        return {
            "status": "degraded" if not (has_openscad or has_cadquery or has_trimesh) else "ready",
            "available": bool(has_openscad or has_cadquery or has_trimesh),
            "engine": engine,
            "slug": slug,
            "source_path": str(src_path),
            "missing": missing,
            "detail": "CAD backend binary/package unavailable or no renderable script provided.",
        }

    @router.post("/sandbox/game/scaffold")
    async def scaffold_game_project(body: dict[str, Any]) -> dict[str, Any]:
        if d.game_scaffolder is not None:
            res = await _maybe_await(d.game_scaffolder(body))
            return res if isinstance(res, dict) else {"result": res}

        slug = _validate_slug(str(body.get("slug") or "mini-game"), "slug")
        title = str(body.get("title") or slug).strip()
        engine = str(body.get("engine") or "canvas2d").strip().lower()
        app_dir = (sandbox_dir / "apps" / slug).resolve()
        if not app_dir.is_relative_to(sandbox_dir.resolve()):
            raise HTTPException(status_code=403, detail="Invalid game directory")
        app_dir.mkdir(parents=True, exist_ok=True)

        index_html = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            f"<title>{title}</title>"
            "<link rel='stylesheet' href='style.css'></head>"
            f"<body><main><h1>{title}</h1>"
            "<canvas id='game' width='640' height='360'></canvas>"
            "<script src='game.js'></script></main></body></html>\n"
        )
        style_css = (
            "body{margin:0;background:#0f172a;color:#e2e8f0;font-family:system-ui,sans-serif;"
            "display:grid;place-items:center;min-height:100vh;}"
            "canvas{border:2px solid #22c55e;border-radius:12px;background:#020617;}\n"
        )
        game_js = (
            "// Starter Frogger Studio Game Scaffold\n"
            "const canvas = document.getElementById('game');\n"
            "const ctx = canvas.getContext('2d');\n"
            "let x = 320, y = 180, vx = 2.2, vy = 1.6;\n"
            "function tick(){\n"
            "  ctx.clearRect(0,0,canvas.width,canvas.height);\n"
            "  x += vx; y += vy;\n"
            "  if(x<16||x>canvas.width-16) vx *= -1;\n"
            "  if(y<16||y>canvas.height-16) vy *= -1;\n"
            "  ctx.fillStyle='#22c55e'; ctx.beginPath(); ctx.arc(x,y,14,0,Math.PI*2); ctx.fill();\n"
            "  requestAnimationFrame(tick);\n"
            "}\n"
            "tick();\n"
        )
        files = {"index.html": index_html, "style.css": style_css, "game.js": game_js}
        for fname, content in files.items():
            (app_dir / fname).write_text(content, encoding="utf-8")

        if d.store is not None and hasattr(d.store, "save_app_version"):
            try:
                d.store.save_app_version(slug, title, files, prompt=f"Game scaffold ({engine})")
            except Exception:
                pass
        await _emit_mascot(FrogActivity.BUILDING, prop="laptop", glance_at_user=True)
        return {
            "status": "scaffolded",
            "slug": slug,
            "title": title,
            "engine": engine,
            "path": str(app_dir),
            "preview_url": f"/api/v1/sandbox/apps/{slug}/proxy",
            "files": list(files.keys()),
        }

    @router.post("/sandbox/office/export")
    async def export_office_document(body: dict[str, Any]) -> dict[str, Any]:
        if d.office_exporter is not None:
            res = await _maybe_await(d.office_exporter(body))
            return res if isinstance(res, dict) else {"result": res}

        slug = _validate_slug(str(body.get("slug") or body.get("title") or "document"), "slug")
        fmt = str(body.get("format") or "pdf").strip().lower()
        if fmt not in {"pdf", "docx", "xlsx", "pptx", "md", "html", "csv"}:
            raise HTTPException(status_code=400, detail=f"Unsupported office export format '{fmt}'.")
        content = str(body.get("content") or f"# {slug}\n")

        office_dir = (media_dir / "office").resolve()
        office_dir.mkdir(parents=True, exist_ok=True)
        src_ext = "html" if "<html" in content.lower() else ("csv" if fmt == "csv" else "md")
        src_path = (office_dir / f"{slug}.{src_ext}").resolve()
        if not src_path.is_relative_to(office_dir):
            raise HTTPException(status_code=403, detail="Invalid office export path")
        src_path.write_text(content, encoding="utf-8")

        if fmt in {"md", "html", "csv"}:
            return {
                "status": "exported",
                "available": True,
                "format": fmt,
                "slug": slug,
                "output_path": str(src_path),
            }

        bins = get_optional_binaries_status()
        lo_info = bins["libreoffice"]
        if not lo_info["available"]:
            return {
                "status": "degraded",
                "available": False,
                "format": fmt,
                "slug": slug,
                "missing": ["libreoffice"],
                "fallback_path": str(src_path),
                "detail": "LibreOffice is not installed; saved source document as fallback.",
            }

        proc = await asyncio.create_subprocess_exec(
            str(lo_info["path"]),
            "--headless",
            "--convert-to",
            fmt,
            "--outdir",
            str(office_dir),
            str(src_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=60.0)
        out_path = office_dir / f"{slug}.{fmt}"
        if proc.returncode == 0 and out_path.is_file():
            return {
                "status": "exported",
                "available": True,
                "format": fmt,
                "slug": slug,
                "output_path": str(out_path),
            }
        return {
            "status": "error",
            "available": True,
            "format": fmt,
            "slug": slug,
            "fallback_path": str(src_path),
            "detail": stderr_b.decode("utf-8", errors="replace").strip() or "LibreOffice export failed",
        }

    @router.post("/sandbox/motion/render")
    async def render_motion_graphics(body: dict[str, Any]) -> dict[str, Any]:
        if d.motion_renderer is not None:
            res = await _maybe_await(d.motion_renderer(body))
            return res if isinstance(res, dict) else {"result": res}

        slug = _validate_slug(str(body.get("slug") or body.get("title") or "motion-clip"), "slug")
        engine = str(body.get("engine") or "manim").strip().lower()
        bins = get_optional_binaries_status()
        required_bin = "remotion" if engine == "remotion" else ("ffmpeg" if engine == "ffmpeg" else "manim")
        if not bins.get(required_bin, {}).get("available"):
            return {
                "status": "degraded",
                "available": False,
                "engine": engine,
                "slug": slug,
                "missing": [required_bin],
                "detail": f"Optional motion engine '{required_bin}' is not installed.",
            }

        motion_dir = (media_dir / "motion").resolve()
        motion_dir.mkdir(parents=True, exist_ok=True)
        script_text = str(body.get("script") or "").strip()
        script_path = motion_dir / f"{slug}.py"
        if script_text:
            script_path.write_text(script_text, encoding="utf-8")
        await _emit_mascot(FrogActivity.VIDEOING, prop="clapperboard", glance_at_user=True)
        return {
            "status": "ready",
            "available": True,
            "engine": engine,
            "slug": slug,
            "script_path": str(script_path),
            "detail": f"Motion engine '{required_bin}' is available.",
        }

    @router.get("/media/motion/{filename}")
    async def serve_motion_media(filename: str) -> FileResponse:
        if ".." in filename or "/" in filename or "\\" in filename or not _SAFE_FILENAME_RE.match(filename):
            raise HTTPException(status_code=403, detail="Invalid motion media filename")
        motion_root = (media_dir / "motion").resolve()
        target = (motion_root / filename).resolve()
        if not target.is_relative_to(motion_root):
            raise HTTPException(status_code=403, detail="Path traversal blocked")
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Motion media file not found")
        media_type, _ = mimetypes.guess_type(str(target))
        return FileResponse(target, media_type=media_type or "application/octet-stream")

    @router.post("/media/audio")
    async def generate_media_audio(body: dict[str, Any]) -> dict[str, Any]:
        if d.audio_generator is not None:
            res = await _maybe_await(d.audio_generator(body))
            return res if isinstance(res, dict) else {"result": res}

        mode = str(body.get("mode") or "sfx").strip().lower()
        prompt = str(body.get("prompt") or "").strip()
        bins = get_optional_binaries_status()
        ffmpeg_ok = bool(bins.get("ffmpeg", {}).get("available"))
        return {
            "status": "degraded",
            "available": False,
            "mode": mode,
            "prompt": prompt,
            "ffmpeg_available": ffmpeg_ok,
            "detail": "Music/SFX synthesis backend is not configured on this host.",
        }

    @router.get("/system/binaries")
    async def get_system_binaries() -> dict[str, Any]:
        bins = get_optional_binaries_status()
        return {"binaries": bins}

    # ------------------------------------------------------------------
    # 6. HuggingFace Token & Advanced Override
    # ------------------------------------------------------------------
    @router.post("/system/hf-token")
    async def save_hf_token(body: dict[str, Any]) -> dict[str, Any]:
        if d.store is None:
            raise HTTPException(status_code=503, detail="State store is not initialized")
        raw_token = str(body.get("hf_token") if "hf_token" in body else body.get("token") or "").strip()
        clear = bool(body.get("clear", False))
        if not raw_token and not clear:
            raise HTTPException(status_code=400, detail="Provide 'hf_token' or set 'clear': true.")
        d.store.set_setting("hf_token", "" if clear else raw_token)
        if d.event_bus is not None and hasattr(d.event_bus, "publish"):
            await d.event_bus.publish("system_settings", {"hf_token_configured": bool(raw_token and not clear)})
        return {
            "status": "cleared" if clear else "saved",
            "configured": bool(raw_token and not clear),
            "masked": "" if clear else _mask_secret(raw_token),
        }

    return router


__all__ = ["V4RouterDeps", "build_v4_router", "get_optional_binaries_status"]
