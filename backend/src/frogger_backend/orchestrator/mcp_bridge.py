"""MCP (Model Context Protocol) Bridge supporting stdio and Streamable HTTP/SSE servers."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from frogger_backend.core.config import load_config
from frogger_backend.core.logging import get_logger
from frogger_backend.orchestrator.deferred_daemon import VALID_JOB_KINDS, DeferredPriority
from frogger_backend.orchestrator.skill_loader import SkillRegistry, _split_frontmatter_and_body
from frogger_backend.orchestrator.tool_types import (
    ExecutionMode,
    ToolContext,
    ToolResult,
    ToolSpec,
)

logger = get_logger("frogger.mcp")

_SERVER_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
_VALID_TRANSPORTS = frozenset({"stdio", "http", "sse"})


class McpRpcError(RuntimeError):
    """Raised when an MCP JSON-RPC server returns an error object."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(f"MCP error {code}: {message}")
        self.code = code
        self.message = message
        self.data = data


class _BaseMcpTransport:
    async def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        raise NotImplementedError

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        raise NotImplementedError


class _StdioMcpTransport(_BaseMcpTransport):
    """Line-delimited JSON-RPC 2.0 transport over subprocess stdin/stdout."""

    def __init__(
        self,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        timeout_sec: float = 20.0,
    ) -> None:
        self.command = command
        self.args = list(args or [])
        self.env = dict(env or {})
        self.timeout_sec = timeout_sec
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._req_id = 0

    async def _ensure_started(self) -> asyncio.subprocess.Process:
        if self._proc is not None and self._proc.returncode is None:
            return self._proc
        merged_env = os.environ.copy()
        for k, v in self.env.items():
            merged_env[str(k)] = str(v)
        self._proc = await asyncio.create_subprocess_exec(
            self.command,
            *self.args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=merged_env,
        )
        return self._proc

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        async with self._lock:
            proc = await self._ensure_started()
            if proc.stdin is None:
                raise RuntimeError("MCP stdio process has no stdin")
            payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                payload["params"] = params
            line = (json.dumps(payload) + "\n").encode("utf-8")
            proc.stdin.write(line)
            await proc.stdin.drain()

    async def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        async with self._lock:
            proc = await self._ensure_started()
            if proc.stdin is None or proc.stdout is None:
                raise RuntimeError("MCP stdio process pipes unavailable")
            self._req_id += 1
            req_id = self._req_id
            payload: dict[str, Any] = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }
            proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
            await proc.stdin.drain()

            deadline = time.monotonic() + self.timeout_sec
            while True:
                remaining = max(0.1, deadline - time.monotonic())
                raw_line = await asyncio.wait_for(proc.stdout.readline(), timeout=remaining)
                if not raw_line:
                    stderr_snippet = ""
                    if proc.stderr is not None:
                        try:
                            err_bytes = await asyncio.wait_for(proc.stderr.read(2048), timeout=0.2)
                            stderr_snippet = err_bytes.decode("utf-8", errors="replace").strip()
                        except Exception:
                            pass
                    raise RuntimeError(
                        f"MCP stdio EOF while waiting for '{method}'"
                        + (f" ({stderr_snippet})" if stderr_snippet else "")
                    )
                text = raw_line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                # Skip server notifications or mismatched IDs
                if msg.get("id") != req_id:
                    continue
                if "error" in msg and msg["error"] is not None:
                    err = msg["error"]
                    if isinstance(err, dict):
                        raise McpRpcError(
                            int(err.get("code", -32000)),
                            str(err.get("message") or "Unknown MCP error"),
                            err.get("data"),
                        )
                    raise McpRpcError(-32000, str(err))
                return msg.get("result")

    async def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:
            pass
        if proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                    await asyncio.wait_for(proc.wait(), timeout=1.0)
                except Exception:
                    pass


class _HttpMcpTransport(_BaseMcpTransport):
    """Streamable HTTP / SSE JSON-RPC 2.0 MCP transport using httpx.AsyncClient."""

    def __init__(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        timeout_sec: float = 20.0,
    ) -> None:
        self.url = url.strip()
        self.headers = {str(k): str(v) for k, v in (headers or {}).items()}
        self.timeout_sec = timeout_sec
        self._client: httpx.AsyncClient | None = None
        self._session_id: str | None = None
        self._req_id = 0
        self._lock = asyncio.Lock()

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self.timeout_sec, follow_redirects=True)
        return self._client

    def _build_headers(self) -> dict[str, str]:
        hdrs = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **self.headers,
        }
        if self._session_id:
            hdrs["Mcp-Session-Id"] = self._session_id
        return hdrs

    @staticmethod
    def _parse_sse_jsonrpc(body_text: str, req_id: int) -> dict[str, Any] | None:
        data_buf: list[str] = []
        last_obj: dict[str, Any] | None = None
        for line in body_text.splitlines():
            stripped = line.strip()
            if not stripped:
                if data_buf:
                    raw = "\n".join(data_buf)
                    data_buf.clear()
                    try:
                        parsed = json.loads(raw)
                        if isinstance(parsed, dict):
                            last_obj = parsed
                            if parsed.get("id") == req_id:
                                return parsed
                    except json.JSONDecodeError:
                        pass
                continue
            if stripped.startswith("data:"):
                data_buf.append(stripped[5:].strip())
        if data_buf:
            try:
                parsed = json.loads("\n".join(data_buf))
                if isinstance(parsed, dict):
                    last_obj = parsed
                    if parsed.get("id") == req_id:
                        return parsed
            except json.JSONDecodeError:
                pass
        return last_obj

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        client = self._get_client()
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        try:
            resp = await client.post(self.url, json=payload, headers=self._build_headers())
            sid = resp.headers.get("mcp-session-id")
            if sid:
                self._session_id = sid
        except Exception:
            pass

    async def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        async with self._lock:
            client = self._get_client()
            self._req_id += 1
            req_id = self._req_id
            payload: dict[str, Any] = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }
            resp = await client.post(self.url, json=payload, headers=self._build_headers())
            sid = resp.headers.get("mcp-session-id")
            if sid:
                self._session_id = sid
            resp.raise_for_status()

            ctype = (resp.headers.get("content-type") or "").lower()
            msg: dict[str, Any] | None
            if "text/event-stream" in ctype:
                msg = self._parse_sse_jsonrpc(resp.text, req_id)
            else:
                parsed = resp.json()
                msg = parsed if isinstance(parsed, dict) else None

            if msg is None:
                raise RuntimeError(f"Invalid MCP HTTP response for '{method}'")
            if "error" in msg and msg["error"] is not None:
                err = msg["error"]
                if isinstance(err, dict):
                    raise McpRpcError(
                        int(err.get("code", -32000)),
                        str(err.get("message") or "Unknown MCP error"),
                        err.get("data"),
                    )
                raise McpRpcError(-32000, str(err))
            return msg.get("result")

    async def close(self) -> None:
        client = self._client
        self._client = None
        if client is not None and not client.is_closed:
            try:
                await client.aclose()
            except Exception:
                pass


@dataclass
class _ServerRuntimeState:
    transport: _BaseMcpTransport | None = None
    connected: bool = False
    registered_tools: list[str] = field(default_factory=list)
    synced_skills: list[str] = field(default_factory=list)
    resources: list[dict[str, Any]] = field(default_factory=list)
    last_error: str = ""
    last_sync_at: float | None = None


class McpBridge:
    """Manages MCP server configs, transports, ToolRegistry registration, SkillRegistry sync, and events."""

    def __init__(
        self,
        *,
        data_dir: Path | None = None,
        tool_registry: Any = None,
        skill_registry: SkillRegistry | None = None,
        deferred_daemon: Any = None,
        event_bus: Any = None,
    ) -> None:
        cfg_data_dir = Path(data_dir) if data_dir is not None else load_config().data_dir
        self.data_dir = cfg_data_dir
        self.config_path = self.data_dir / "config" / "mcp_servers.json"
        self.tool_registry = tool_registry
        self.skill_registry = skill_registry
        self.deferred_daemon = deferred_daemon
        self.event_bus = event_bus
        self._servers: dict[str, dict[str, Any]] = {}
        self._runtime: dict[str, _ServerRuntimeState] = {}
        self._load_config()

    def _load_config(self) -> None:
        if not self.config_path.is_file():
            self._servers = {}
            return
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("mcp_config_load_failed", path=str(self.config_path), error=str(exc))
            self._servers = {}
            return

        loaded: dict[str, dict[str, Any]] = {}
        if isinstance(raw, dict) and isinstance(raw.get("servers"), dict):
            items = raw["servers"].items()
            for sid, cfg in items:
                if isinstance(cfg, dict):
                    norm = self._normalize_server_config(str(sid), cfg)
                    loaded[norm["id"]] = norm
        elif isinstance(raw, dict) and isinstance(raw.get("servers"), list):
            for cfg in raw["servers"]:
                if isinstance(cfg, dict) and cfg.get("id"):
                    norm = self._normalize_server_config(str(cfg["id"]), cfg)
                    loaded[norm["id"]] = norm
        elif isinstance(raw, dict):
            for sid, cfg in raw.items():
                if isinstance(cfg, dict):
                    norm = self._normalize_server_config(str(sid), cfg)
                    loaded[norm["id"]] = norm
        self._servers = loaded

    def _save_config(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"servers": self._servers}
        self.config_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @staticmethod
    def _normalize_server_config(server_id: str, raw: dict[str, Any]) -> dict[str, Any]:
        sid = server_id.strip()
        if not _SERVER_ID_RE.match(sid):
            raise ValueError(f"Invalid MCP server ID '{server_id}'.")
        transport = str(raw.get("transport") or ("http" if raw.get("url") else "stdio")).strip().lower()
        if transport not in _VALID_TRANSPORTS:
            raise ValueError(f"Unsupported MCP transport '{transport}'. Expected one of {sorted(_VALID_TRANSPORTS)}.")
        args_raw = raw.get("args")
        args = [str(a) for a in args_raw] if isinstance(args_raw, list) else []
        env_raw = raw.get("env")
        env = {str(k): str(v) for k, v in env_raw.items()} if isinstance(env_raw, dict) else {}
        hdr_raw = raw.get("headers")
        headers = {str(k): str(v) for k, v in hdr_raw.items()} if isinstance(hdr_raw, dict) else {}
        return {
            "id": sid,
            "name": str(raw.get("name") or sid).strip(),
            "transport": transport,
            "command": str(raw.get("command") or "").strip(),
            "args": args,
            "env": env,
            "url": str(raw.get("url") or "").strip(),
            "headers": headers,
            "enabled": bool(raw.get("enabled", True)),
            "risk_tier": str(raw.get("risk_tier") or "L1").strip(),
        }

    def list_servers(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for sid in sorted(self._servers):
            cfg = dict(self._servers[sid])
            rt = self._runtime.get(sid)
            cfg["connected"] = rt.connected if rt else False
            cfg["tool_count"] = len(rt.registered_tools) if rt else 0
            cfg["skill_count"] = len(rt.synced_skills) if rt else 0
            cfg["resource_count"] = len(rt.resources) if rt else 0
            cfg["tools"] = list(rt.registered_tools) if rt else []
            cfg["skills"] = list(rt.synced_skills) if rt else []
            cfg["last_error"] = rt.last_error if rt else ""
            cfg["last_sync_at"] = rt.last_sync_at if rt else None
            out.append(cfg)
        return out

    def get_server(self, server_id: str) -> dict[str, Any] | None:
        for item in self.list_servers():
            if item["id"] == server_id:
                return item
        return None

    def upsert_server(self, server_id: str, config: dict[str, Any]) -> dict[str, Any]:
        norm = self._normalize_server_config(server_id, config)
        if norm["transport"] == "stdio" and not norm["command"]:
            raise ValueError("MCP stdio server requires 'command'.")
        if norm["transport"] in {"http", "sse"} and not norm["url"]:
            raise ValueError(f"MCP {norm['transport']} server requires 'url'.")
        self._servers[norm["id"]] = norm
        self._save_config()
        return self.get_server(norm["id"]) or norm

    async def remove_server(self, server_id: str) -> bool:
        if server_id not in self._servers:
            return False
        await self.disconnect_server(server_id)
        self._servers.pop(server_id, None)
        self._runtime.pop(server_id, None)
        self._save_config()
        return True

    def _unregister_server_tools(self, server_id: str) -> None:
        prefix = f"mcp.{server_id}."
        if self.tool_registry is not None:
            tools_map = getattr(self.tool_registry, "_tools", None)
            if isinstance(tools_map, dict):
                for name in [k for k in list(tools_map.keys()) if k.startswith(prefix)]:
                    tools_map.pop(name, None)
                invalidate = getattr(self.tool_registry, "_invalidate_schema_cache", None)
                if callable(invalidate):
                    invalidate()
        if self.skill_registry is not None:
            self.skill_registry.unregister_mcp_server(server_id)

    async def disconnect_server(self, server_id: str) -> None:
        rt = self._runtime.get(server_id)
        if rt is not None and rt.transport is not None:
            await rt.transport.close()
            rt.transport = None
            rt.connected = False
            rt.registered_tools.clear()
            rt.synced_skills.clear()
            rt.resources.clear()
        self._unregister_server_tools(server_id)

    def _build_transport(self, cfg: dict[str, Any]) -> _BaseMcpTransport:
        if cfg["transport"] == "stdio":
            return _StdioMcpTransport(
                command=cfg["command"],
                args=cfg.get("args") or [],
                env=cfg.get("env") or {},
            )
        return _HttpMcpTransport(
            url=cfg["url"],
            headers=cfg.get("headers") or {},
        )

    @staticmethod
    def _extract_mcp_text(result: Any) -> str:
        if isinstance(result, str):
            return result
        if not isinstance(result, dict):
            return json.dumps(result, default=str)
        blocks = result.get("content")
        if isinstance(blocks, list):
            parts: list[str] = []
            for blk in blocks:
                if isinstance(blk, dict):
                    if blk.get("type") == "text" and "text" in blk:
                        parts.append(str(blk["text"]))
                    else:
                        parts.append(json.dumps(blk, default=str))
                else:
                    parts.append(str(blk))
            if parts:
                return "\n".join(parts)
        return json.dumps(result, default=str)

    def _register_mcp_tool(
        self,
        server_id: str,
        transport: _BaseMcpTransport,
        tool_def: dict[str, Any],
        risk_tier: str,
    ) -> str | None:
        raw_name = str(tool_def.get("name") or "").strip()
        if not raw_name or self.tool_registry is None:
            return None
        safe_name = re.sub(r"[^a-zA-Z0-9_-]", "_", raw_name)
        full_name = f"mcp.{server_id}.{safe_name}"
        desc = str(tool_def.get("description") or f"MCP tool {raw_name} from server {server_id}.").strip()
        schema = tool_def.get("inputSchema") or tool_def.get("parameters") or {
            "type": "object",
            "properties": {},
        }
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}

        async def _handler(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
            try:
                res = await transport.request("tools/call", {"name": raw_name, "arguments": args or {}})
                is_err = isinstance(res, dict) and bool(res.get("isError"))
                text = self._extract_mcp_text(res)
                payload = res if isinstance(res, dict) else {"result": res}
                return ToolResult(
                    call_id=f"mcp-{server_id}",
                    tool=full_name,
                    status="error" if is_err else "completed",
                    summary=text[:240] if text else f"{full_name} completed",
                    llm_content=text[:12000],
                    data=payload,
                )
            except Exception as exc:
                return ToolResult(
                    call_id=f"mcp-{server_id}",
                    tool=full_name,
                    status="error",
                    summary=f"{full_name} failed: {exc}",
                    llm_content=f"Error calling {full_name}: {exc}",
                    data={"error": str(exc)},
                )

        spec = ToolSpec(
            name=full_name,
            description=desc,
            parameters_schema=schema,
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier=risk_tier or "L1",
            handler=_handler,
            core=False,
            tags=("mcp", server_id),
        )
        self.tool_registry.register(spec)
        return full_name

    async def _list_optional(self, transport: _BaseMcpTransport, method: str, key: str) -> list[dict[str, Any]]:
        try:
            res = await transport.request(method, {})
        except McpRpcError as exc:
            # -32601 = Method not found (server does not expose prompts or resources)
            if exc.code == -32601:
                return []
            raise
        if isinstance(res, dict) and isinstance(res.get(key), list):
            return [item for item in res[key] if isinstance(item, dict)]
        if isinstance(res, list):
            return [item for item in res if isinstance(item, dict)]
        return []

    async def connect_server(self, server_id: str) -> dict[str, Any]:
        cfg = self._servers.get(server_id)
        if cfg is None:
            raise KeyError(f"Unknown MCP server '{server_id}'")

        await self.disconnect_server(server_id)
        rt = _ServerRuntimeState()
        self._runtime[server_id] = rt

        if not cfg.get("enabled", True):
            return {
                "server_id": server_id,
                "connected": False,
                "enabled": False,
                "tools": [],
                "skills": [],
                "resources": [],
            }

        transport = self._build_transport(cfg)
        rt.transport = transport
        try:
            try:
                await transport.request(
                    "initialize",
                    {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "frogger", "version": "0.6.0"},
                    },
                )
                await transport.notify("notifications/initialized", {})
            except McpRpcError as exc:
                if exc.code != -32601:
                    raise

            tools = await self._list_optional(transport, "tools/list", "tools")
            prompts = await self._list_optional(transport, "prompts/list", "prompts")
            resources = await self._list_optional(transport, "resources/list", "resources")

            registered_tools: list[str] = []
            for t in tools:
                reg_name = self._register_mcp_tool(server_id, transport, t, cfg.get("risk_tier", "L1"))
                if reg_name:
                    registered_tools.append(reg_name)

            synced_skills: list[str] = []
            if self.skill_registry is not None:
                for p in prompts:
                    pname = str(p.get("name") or "").strip()
                    if not pname:
                        continue
                    pdesc = str(p.get("description") or "").strip()
                    args_info = p.get("arguments")
                    body_lines = [pdesc] if pdesc else []
                    if isinstance(args_info, list) and args_info:
                        body_lines.append("Prompt arguments:")
                        for a in args_info:
                            if isinstance(a, dict):
                                body_lines.append(
                                    f"- `{a.get('name', '')}`: {a.get('description', '')}"
                                )
                    pkg = self.skill_registry.register_mcp_skill(
                        server_id=server_id,
                        slug=pname,
                        name=pname,
                        description=pdesc,
                        triggers=[pname],
                        body_markdown="\n".join(body_lines),
                        metadata={"mcp_type": "prompt"},
                    )
                    synced_skills.append(pkg.slug)

                for r in resources:
                    uri = str(r.get("uri") or "").strip()
                    if not uri.startswith("skill://"):
                        continue
                    rname = str(r.get("name") or uri.removeprefix("skill://").strip("/") or "skill").strip()
                    rdesc = str(r.get("description") or "").strip()
                    body_md = rdesc
                    fm: dict[str, Any] = {}
                    try:
                        read_res = await transport.request("resources/read", {"uri": uri})
                        contents = read_res.get("contents") if isinstance(read_res, dict) else None
                        if isinstance(contents, list) and contents:
                            first = contents[0]
                            if isinstance(first, dict) and isinstance(first.get("text"), str):
                                fm, parsed_body = _split_frontmatter_and_body(first["text"])
                                body_md = parsed_body or first["text"]
                    except Exception:
                        pass
                    pkg = self.skill_registry.register_mcp_skill(
                        server_id=server_id,
                        slug=uri.removeprefix("skill://").strip("/") or rname,
                        name=str(fm.get("name") or rname),
                        description=str(fm.get("description") or rdesc),
                        triggers=fm.get("triggers") if isinstance(fm.get("triggers"), list) else [rname],
                        allowed_tools=fm.get("allowed_tools") if isinstance(fm.get("allowed_tools"), list) else None,
                        body_markdown=body_md,
                        metadata={"mcp_type": "resource", "uri": uri},
                    )
                    synced_skills.append(pkg.slug)

            rt.connected = True
            rt.registered_tools = registered_tools
            rt.synced_skills = synced_skills
            rt.resources = resources
            rt.last_error = ""
            rt.last_sync_at = time.time()
            return {
                "server_id": server_id,
                "connected": True,
                "tools": registered_tools,
                "skills": synced_skills,
                "resources": resources,
            }
        except Exception as exc:
            rt.connected = False
            rt.last_error = str(exc)
            rt.last_sync_at = time.time()
            await transport.close()
            rt.transport = None
            logger.warning("mcp_connect_failed", server_id=server_id, error=str(exc))
            return {
                "server_id": server_id,
                "connected": False,
                "error": str(exc),
                "tools": [],
                "skills": [],
                "resources": [],
            }

    async def connect_all(self) -> dict[str, Any]:
        results: dict[str, Any] = {}
        for sid in list(self._servers.keys()):
            if self._servers[sid].get("enabled", True):
                results[sid] = await self.connect_server(sid)
        return results

    async def handle_event(self, source: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Enqueue an incoming MCP webhook/event trigger into deferred_daemon and publish EventBus notification."""
        clean_source = re.sub(r"[^a-zA-Z0-9._-]", "_", (source or "mcp").strip()) or "mcp"
        evt_payload = dict(payload or {})
        raw_kind = str(evt_payload.get("kind") or "research_later").strip().lower()
        kind = raw_kind if raw_kind in VALID_JOB_KINDS else "research_later"
        title = str(evt_payload.get("title") or f"MCP event from {clean_source}").strip()
        priority = (
            DeferredPriority.URGENT if evt_payload.get("urgent") else DeferredPriority.NORMAL
        )

        job: dict[str, Any] | None = None
        if self.deferred_daemon is not None:
            job_payload = {
                "mcp_source": clean_source,
                "event": evt_payload,
                "prompt": str(
                    evt_payload.get("prompt")
                    or evt_payload.get("message")
                    or f"Process MCP event from {clean_source}: {json.dumps(evt_payload, default=str)[:500]}"
                ),
            }
            job = self.deferred_daemon.enqueue(
                kind=kind,
                title=title,
                payload=job_payload,
                priority=priority,
                force=bool(evt_payload.get("force", False)),
            )

        bus_packet = {
            "source": clean_source,
            "kind": kind,
            "title": title,
            "job_id": job.get("id") if isinstance(job, dict) else None,
            "payload": evt_payload,
        }
        if self.event_bus is not None and hasattr(self.event_bus, "publish"):
            await self.event_bus.publish("mcp_event_enqueued", bus_packet)

        return {
            "status": "enqueued",
            "source": clean_source,
            "job": job,
            "event": bus_packet,
        }

    async def shutdown(self) -> None:
        """Cleanly close all active stdio subprocesses and HTTP clients."""
        for sid in list(self._runtime.keys()):
            try:
                await self.disconnect_server(sid)
            except Exception as exc:
                logger.debug("mcp_shutdown_error", server_id=sid, error=str(exc))
