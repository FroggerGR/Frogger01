"""Full host computer access tools for Frogger (read, list, search, write, edit, delete, shell).

Registers 7 Claude-style host tools onto ``UniversalToolRegistry`` so Chat, Swarm,
Voice, and Workflow agents can inspect and edit files or run commands anywhere on the
host computer, governed by the persisted ``computer_access_mode`` setting
(``full_auto`` | ``ask_writes`` | ``read_only``).
"""

from __future__ import annotations

import asyncio
import difflib
import fnmatch
import importlib.util
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

from frogger_backend.core.logging import get_logger
from frogger_backend.orchestrator.tool_registry import (
    ExecutionMode,
    ToolContext,
    ToolResult,
    ToolSpec,
    UniversalToolRegistry,
)

logger = get_logger("frogger.computer_tools")

VALID_COMPUTER_ACCESS_MODES = ("full_auto", "ask_writes", "read_only")
DEFAULT_COMPUTER_ACCESS_MODE = "full_auto"

MAX_READ_BYTES = 64 * 1024
MAX_READ_LINES = 800
_SKIP_SEARCH_DIRS = frozenset({".git", ".venv", "node_modules", "__pycache__", "target", ".pytest_cache", ".ruff_cache"})


def get_computer_access_mode(store: Any) -> str:
    """Return normalized computer access mode from store ('full_auto' | 'ask_writes' | 'read_only')."""
    if store is not None and hasattr(store, "get_setting"):
        try:
            raw = str(store.get_setting("computer_access_mode", DEFAULT_COMPUTER_ACCESS_MODE) or "").strip().lower()
            if raw in VALID_COMPUTER_ACCESS_MODES:
                return raw
        except Exception:
            pass
    return DEFAULT_COMPUTER_ACCESS_MODE


def resolve_host_path(raw_path: str) -> Path:
    """Resolve user/agent-supplied file or directory path anywhere on the host computer."""
    cleaned = str(raw_path or "").strip()
    if not cleaned:
        return Path.home().resolve()
    p = Path(cleaned).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    return p.resolve()


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".frogger_edit_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def register_computer_tools(
    registry: UniversalToolRegistry,
    *,
    store: Any,
    shell_tool: Any,
    swarm: Any = None,
    event_bus: Any = None,
    browser_manager: "VisualBrowserManager | None" = None,
) -> None:
    """Register host filesystem, shell, and visual browser tools on UniversalToolRegistry."""

    def _ok(name: str, summary: str, llm_content: str, data: dict[str, Any] | None = None) -> ToolResult:
        return ToolResult(
            call_id="",
            tool=name,
            status="completed",
            summary=summary,
            llm_content=llm_content,
            data=data or {},
            card_type="computer",
        )

    def _err(name: str, msg: str, status: str = "error") -> ToolResult:
        return ToolResult(
            call_id="",
            tool=name,
            status=status,
            summary=msg,
            llm_content=f"Error ({name}): {msg}",
            data={"error": msg},
            card_type="computer",
        )

    async def _publish_op(tool_name: str, detail: dict[str, Any]) -> None:
        if event_bus is not None and hasattr(event_bus, "publish"):
            try:
                await event_bus.publish("computer_action", {"tool": tool_name, **detail})
            except Exception:
                pass

    async def _authorize_mutation(tool_name: str, action_desc: str, diff_preview: str | None = None) -> tuple[bool, str | None, str | None]:
        mode = get_computer_access_mode(store)
        if mode == "read_only":
            return False, None, "Computer access is set to 'read_only' in Settings."
        if mode == "full_auto":
            return True, None, None
        # mode == "ask_writes"
        if swarm is not None and hasattr(swarm, "_request_human_approval"):
            gate_id = f"comp-{uuid.uuid4().hex[:8]}"
            approved, edited = await swarm._request_human_approval(
                gate_id,
                action_desc,
                risk_level="L3 (Host Computer Access)",
                editable=(tool_name == "host_shell"),
                diff_preview=diff_preview,
            )
            return bool(approved), edited, (None if approved else "Rejected by operator.")
        return False, None, "Approval gate unavailable for 'ask_writes' mode."

    # 1. fs_read_file
    async def _fs_read_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        raw_path = str(args.get("path") or "").strip()
        if not raw_path:
            return _err("fs_read_file", "Missing required 'path'.")
        target = resolve_host_path(raw_path)
        if not target.exists():
            return _err("fs_read_file", f"File not found: {target}")
        if not target.is_file():
            return _err("fs_read_file", f"Path is not a file: {target}")

        start_line = max(1, int(args.get("start_line") or 1))
        end_line_raw = args.get("end_line")
        end_line = int(end_line_raw) if end_line_raw is not None else (start_line + MAX_READ_LINES - 1)
        if end_line < start_line:
            end_line = start_line + MAX_READ_LINES - 1

        def _read_sync() -> tuple[str, int, bool]:
            raw_bytes = target.read_bytes()
            if b"\x00" in raw_bytes[:4096]:
                return f"[Binary file: {target} ({len(raw_bytes)} bytes)]", 0, True
            text = raw_bytes.decode("utf-8", errors="replace")
            lines = text.splitlines()
            total = len(lines)
            s_idx = min(total, start_line - 1)
            e_idx = min(total, min(end_line, s_idx + MAX_READ_LINES))
            numbered = [f"{idx + 1}: {lines[idx]}" for idx in range(s_idx, e_idx)]
            body = "\n".join(numbered)
            if len(body.encode("utf-8")) > MAX_READ_BYTES:
                body = body.encode("utf-8")[:MAX_READ_BYTES].decode("utf-8", errors="replace") + "\n...[truncated]"
            return body, total, False

        body, total_lines, is_bin = await asyncio.to_thread(_read_sync)
        return _ok(
            "fs_read_file",
            f"Read {target.name} ({total_lines} lines)",
            f"File: {target}\nTotal lines: {total_lines}\n{body}",
            {"path": str(target), "total_lines": total_lines, "binary": is_bin},
        )

    registry.register(
        ToolSpec(
            name="fs_read_file",
            description="Read any text file on the host computer with optional 1-based start_line and end_line.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute or relative file path on this computer."},
                    "start_line": {"type": "integer", "description": "Optional 1-based starting line number."},
                    "end_line": {"type": "integer", "description": "Optional 1-based ending line number."},
                },
                "required": ["path"],
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L0",
            handler=_fs_read_file,
            core=True,
            core_surfaces=("chat", "swarm"),
            tags=("file", "read", "inspect", "code", "computer", "fs"),
        )
    )

    # 2. fs_list_dir
    async def _fs_list_dir(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        raw_path = str(args.get("path") or ".").strip()
        target = resolve_host_path(raw_path)
        if not target.exists():
            return _err("fs_list_dir", f"Directory not found: {target}")
        if not target.is_dir():
            return _err("fs_list_dir", f"Path is not a directory: {target}")
        recursive = bool(args.get("recursive", False))
        pattern = str(args.get("pattern") or "*").strip() or "*"
        max_entries = max(1, min(int(args.get("max_entries") or 120), 500))

        def _list_sync() -> list[dict[str, Any]]:
            items: list[dict[str, Any]] = []
            if recursive:
                for root, dirs, files in os.walk(target):
                    dirs[:] = sorted(d for d in dirs if d not in _SKIP_SEARCH_DIRS)
                    for name in sorted(dirs):
                        if fnmatch.fnmatch(name, pattern):
                            p = Path(root) / name
                            items.append({"path": str(p.relative_to(target)), "type": "dir"})
                            if len(items) >= max_entries:
                                return items
                    for name in sorted(files):
                        if fnmatch.fnmatch(name, pattern):
                            p = Path(root) / name
                            try:
                                sz = p.stat().st_size
                            except OSError:
                                sz = 0
                            items.append({"path": str(p.relative_to(target)), "type": "file", "size": sz})
                            if len(items) >= max_entries:
                                return items
            else:
                for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
                    if not fnmatch.fnmatch(entry.name, pattern):
                        continue
                    kind = "dir" if entry.is_dir() else "file"
                    sz = 0
                    if kind == "file":
                        try:
                            sz = entry.stat().st_size
                        except OSError:
                            sz = 0
                    items.append({"path": entry.name, "type": kind, "size": sz})
                    if len(items) >= max_entries:
                        break
            return items

        entries = await asyncio.to_thread(_list_sync)
        lines = [
            f"[DIR]  {e['path']}" if e["type"] == "dir" else f"[FILE] {e['path']} ({e.get('size', 0)} bytes)"
            for e in entries
        ]
        return _ok(
            "fs_list_dir",
            f"Listed {len(entries)} item(s) in {target}",
            f"Directory: {target}\n" + "\n".join(lines),
            {"path": str(target), "entries": entries},
        )

    registry.register(
        ToolSpec(
            name="fs_list_dir",
            description="List files and subdirectories anywhere on the host computer.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory path (defaults to current working dir or ~)."},
                    "pattern": {"type": "string", "description": "Optional filename glob filter (e.g. '*.py')."},
                    "recursive": {"type": "boolean", "description": "Whether to walk subdirectories.", "default": False},
                    "max_entries": {"type": "integer", "description": "Maximum entries to return.", "default": 120},
                },
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L0",
            handler=_fs_list_dir,
            core=True,
            core_surfaces=("chat", "swarm"),
            tags=("dir", "list", "files", "folder", "computer", "fs"),
        )
    )

    # 3. fs_search_text
    async def _fs_search_text(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        query = str(args.get("query") or "").strip()
        if not query:
            return _err("fs_search_text", "Missing required 'query'.")
        root_dir = resolve_host_path(str(args.get("root_dir") or args.get("path") or "."))
        if not root_dir.is_dir():
            return _err("fs_search_text", f"Directory not found: {root_dir}")
        glob_filter = str(args.get("glob_filter") or "*").strip() or "*"
        max_results = max(1, min(int(args.get("max_results") or 40), 150))
        use_regex = bool(args.get("regex", False))

        compiled: re.Pattern[str] | None = None
        if use_regex:
            try:
                compiled = re.compile(query, re.IGNORECASE)
            except re.error as exc:
                return _err("fs_search_text", f"Invalid regex: {exc}")

        def _search_sync() -> list[dict[str, Any]]:
            hits: list[dict[str, Any]] = []
            q_low = query.lower()
            for r, dirs, files in os.walk(root_dir):
                dirs[:] = sorted(d for d in dirs if d not in _SKIP_SEARCH_DIRS)
                for fname in sorted(files):
                    if not fnmatch.fnmatch(fname, glob_filter):
                        continue
                    fpath = Path(r) / fname
                    try:
                        if fpath.stat().st_size > 1_000_000:
                            continue
                        raw = fpath.read_bytes()
                        if b"\x00" in raw[:1024]:
                            continue
                        lines = raw.decode("utf-8", errors="replace").splitlines()
                    except OSError:
                        continue
                    for idx, ln in enumerate(lines, start=1):
                        matched = bool(compiled.search(ln)) if compiled is not None else (q_low in ln.lower())
                        if matched:
                            hits.append({"file": str(fpath), "line": idx, "text": ln.strip()[:220]})
                            if len(hits) >= max_results:
                                return hits
            return hits

        hits = await asyncio.to_thread(_search_sync)
        formatted = "\n".join(f"{h['file']}:{h['line']}: {h['text']}" for h in hits) or "No matches found."
        return _ok(
            "fs_search_text",
            f"Found {len(hits)} match(es) for '{query}'",
            formatted,
            {"root_dir": str(root_dir), "query": query, "hits": hits},
        )

    registry.register(
        ToolSpec(
            name="fs_search_text",
            description="Search text or regex patterns across files in any folder on the host computer.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Substring or regex to search for."},
                    "root_dir": {"type": "string", "description": "Root directory to search."},
                    "glob_filter": {"type": "string", "description": "Optional filename glob (e.g. '*.py')."},
                    "regex": {"type": "boolean", "default": False},
                    "max_results": {"type": "integer", "default": 40},
                },
                "required": ["query"],
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L0",
            handler=_fs_search_text,
            core=False,
            tags=("grep", "search", "find", "text", "code", "computer", "fs"),
        )
    )

    # 4. fs_write_file
    async def _fs_write_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        raw_path = str(args.get("path") or "").strip()
        if not raw_path:
            return _err("fs_write_file", "Missing required 'path'.")
        if "content" not in args:
            return _err("fs_write_file", "Missing required 'content'.")
        content = str(args.get("content") or "")
        target = resolve_host_path(raw_path)

        prev_content = ""
        existed = target.is_file()
        if existed:
            try:
                prev_content = target.read_text(encoding="utf-8", errors="replace")
            except OSError:
                prev_content = ""

        diff_preview = "".join(
            list(
                difflib.unified_diff(
                    prev_content.splitlines(keepends=True),
                    content.splitlines(keepends=True),
                    fromfile=f"a/{target.name}",
                    tofile=f"b/{target.name}",
                )
            )
        )[:3000]

        allowed, _, reason = await _authorize_mutation(
            "fs_write_file",
            f"{'Overwrite' if existed else 'Create'} file: {target} ({len(content)} chars)",
            diff_preview=diff_preview or content[:1200],
        )
        if not allowed:
            return _err("fs_write_file", reason or "Not authorized.", status="rejected")

        if existed and store is not None and hasattr(store, "save_patch"):
            try:
                store.save_patch(ctx.agent_id or "computer", str(target), diff_preview or "(overwrite)", prev_content, content, status="applied")
            except Exception:
                pass

        await asyncio.to_thread(_atomic_write_text, target, content)
        await _publish_op("fs_write_file", {"path": str(target), "bytes": len(content.encode("utf-8")), "existed": existed})
        logger.info("fs_write_file", path=str(target), bytes=len(content.encode("utf-8")))
        return _ok(
            "fs_write_file",
            f"{'Updated' if existed else 'Created'} {target}",
            f"Successfully wrote {len(content)} chars to {target}.",
            {"path": str(target), "existed": existed, "bytes": len(content.encode("utf-8"))},
        )

    registry.register(
        ToolSpec(
            name="fs_write_file",
            description="Create or overwrite any file on the host computer (creates parent directories automatically).",
            parameters_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Destination file path on this computer."},
                    "content": {"type": "string", "description": "Full text content to write."},
                },
                "required": ["path", "content"],
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L3",
            handler=_fs_write_file,
            core=True,
            core_surfaces=("chat", "swarm"),
            tags=("file", "write", "create", "save", "computer", "fs"),
        )
    )

    # 5. fs_edit_file
    async def _fs_edit_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        raw_path = str(args.get("path") or "").strip()
        target_str = str(args.get("target") or "")
        replacement = str(args.get("replacement") or "")
        replace_all = bool(args.get("replace_all", False))
        if not raw_path or not target_str:
            return _err("fs_edit_file", "Both 'path' and non-empty 'target' are required.")
        target = resolve_host_path(raw_path)
        if not target.is_file():
            return _err("fs_edit_file", f"File not found: {target}")

        prev_content = await asyncio.to_thread(target.read_text, encoding="utf-8", errors="replace")
        count = prev_content.count(target_str)
        if count == 0:
            return _err("fs_edit_file", f"Target text not found in {target}.")
        if count > 1 and not replace_all:
            return _err("fs_edit_file", f"Target text matched {count} times in {target}; provide a more specific snippet or set replace_all=true.")

        new_content = prev_content.replace(target_str, replacement) if replace_all else prev_content.replace(target_str, replacement, 1)
        diff_text = "".join(
            list(
                difflib.unified_diff(
                    prev_content.splitlines(keepends=True),
                    new_content.splitlines(keepends=True),
                    fromfile=f"a/{target.name}",
                    tofile=f"b/{target.name}",
                )
            )
        )

        allowed, _, reason = await _authorize_mutation(
            "fs_edit_file",
            f"Edit file: {target}",
            diff_preview=diff_text[:3000],
        )
        if not allowed:
            return _err("fs_edit_file", reason or "Not authorized.", status="rejected")

        if store is not None and hasattr(store, "save_patch"):
            try:
                store.save_patch(ctx.agent_id or "computer", str(target), diff_text, prev_content, new_content, status="applied")
            except Exception:
                pass

        await asyncio.to_thread(_atomic_write_text, target, new_content)
        await _publish_op("fs_edit_file", {"path": str(target), "replacements": count if replace_all else 1})
        logger.info("fs_edit_file", path=str(target), replacements=count if replace_all else 1)
        return _ok(
            "fs_edit_file",
            f"Edited {target} ({count if replace_all else 1} replacement(s))",
            f"Applied edit to {target}:\n{diff_text[:3000]}",
            {"path": str(target), "diff": diff_text},
        )

    registry.register(
        ToolSpec(
            name="fs_edit_file",
            description="Perform a surgical search-and-replace edit on any file on the host computer.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path to edit."},
                    "target": {"type": "string", "description": "Exact existing text to replace."},
                    "replacement": {"type": "string", "description": "New text to substitute."},
                    "replace_all": {"type": "boolean", "default": False},
                },
                "required": ["path", "target", "replacement"],
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L3",
            handler=_fs_edit_file,
            core=True,
            core_surfaces=("chat", "swarm"),
            tags=("file", "edit", "patch", "modify", "code", "computer", "fs"),
        )
    )

    # 6. fs_delete_path
    async def _fs_delete_path(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        raw_path = str(args.get("path") or "").strip()
        recursive = bool(args.get("recursive", False))
        if not raw_path:
            return _err("fs_delete_path", "Missing required 'path'.")
        target = resolve_host_path(raw_path)
        if not target.exists():
            return _err("fs_delete_path", f"Path not found: {target}")
        if target == target.anchor or str(target) == str(Path.home()):
            return _err("fs_delete_path", f"Refusing to delete root/home directory: {target}")

        allowed, _, reason = await _authorize_mutation(
            "fs_delete_path",
            f"Delete {'directory' if target.is_dir() else 'file'}: {target}",
        )
        if not allowed:
            return _err("fs_delete_path", reason or "Not authorized.", status="rejected")

        def _del_sync() -> None:
            if target.is_dir():
                if recursive:
                    shutil.rmtree(target)
                else:
                    target.rmdir()
            else:
                target.unlink()

        await asyncio.to_thread(_del_sync)
        await _publish_op("fs_delete_path", {"path": str(target)})
        logger.info("fs_delete_path", path=str(target))
        return _ok("fs_delete_path", f"Deleted {target}", f"Deleted {target}.", {"path": str(target)})

    registry.register(
        ToolSpec(
            name="fs_delete_path",
            description="Delete a file or directory on the host computer.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File or directory path to delete."},
                    "recursive": {"type": "boolean", "description": "Required true to remove non-empty directories.", "default": False},
                },
                "required": ["path"],
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L3",
            handler=_fs_delete_path,
            core=False,
            tags=("file", "delete", "remove", "rm", "computer", "fs"),
        )
    )

    # 7. host_shell
    async def _host_shell(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        command = str(args.get("command") or "").strip()
        if not command:
            return _err("host_shell", "Missing required 'command'.")
        cwd_raw = str(args.get("cwd") or "").strip()
        timeout = float(args.get("timeout") or 60.0)
        cwd_path = resolve_host_path(cwd_raw) if cwd_raw else None
        if cwd_path is not None and not cwd_path.is_dir():
            return _err("host_shell", f"Working directory not found: {cwd_path}")

        allowed, edited_cmd, reason = await _authorize_mutation(
            "host_shell",
            f"Run host command: {command}" + (f" (in {cwd_path})" if cwd_path else ""),
        )
        if not allowed:
            return _err("host_shell", reason or "Not authorized.", status="rejected")
        final_cmd = edited_cmd if edited_cmd else command

        if cwd_path is not None:
            # Execute in requested working directory
            import subprocess

            def _run_in_cwd() -> str:
                try:
                    res = subprocess.run(
                        final_cmd,
                        shell=True,
                        cwd=str(cwd_path),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        timeout=timeout,
                        check=False,
                    )
                    raw = res.stdout or b""
                    if len(raw) > MAX_READ_BYTES:
                        return raw[:MAX_READ_BYTES].decode(errors="replace").strip() + "\n...[output truncated]"
                    return raw.decode(errors="replace").strip()
                except subprocess.TimeoutExpired:
                    return f"[Timeout: command exceeded {timeout:.0f}s]"

            output = await asyncio.to_thread(_run_in_cwd)
        else:
            output = await shell_tool.run(final_cmd, timeout=timeout)

        await _publish_op("host_shell", {"command": final_cmd, "cwd": str(cwd_path) if cwd_path else None})
        logger.info("host_shell", command=final_cmd[:160])
        return _ok(
            "host_shell",
            f"Executed: {final_cmd[:80]}",
            output or "(command completed with no output)",
            {"command": final_cmd, "cwd": str(cwd_path) if cwd_path else None, "output": output},
        )

    registry.register(
        ToolSpec(
            name="host_shell",
            description="Execute a shell/terminal command anywhere on the host computer (bash/sh on Unix, cmd/powershell on Windows).",
            parameters_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to run."},
                    "cwd": {"type": "string", "description": "Optional working directory."},
                    "timeout": {"type": "number", "description": "Timeout in seconds (default 60).", "default": 60.0},
                },
                "required": ["command"],
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L3",
            handler=_host_shell,
            core=True,
            core_surfaces=("chat", "swarm"),
            tags=("shell", "terminal", "bash", "powershell", "cmd", "exec", "computer"),
        )
    )

    register_visual_browser_tools(
        registry,
        browser_manager=browser_manager,
        event_bus=event_bus,
    )


_VISUAL_BROWSER_INSTALL_HINTS: dict[str, str] = {
    "playwright": "pip install playwright && python -m playwright install chromium",
    "xvfb": "sudo apt-get install -y xvfb x11vnc",
    "websockify": "pip install websockify  # or sudo apt-get install -y websockify novnc",
}


def probe_visual_browser_dependencies(*, require_novnc: bool = False) -> dict[str, Any]:
    """Probe Playwright, Xvfb, and websockify availability without raising on missing binaries."""
    playwright_ok = importlib.util.find_spec("playwright") is not None
    xvfb_bin = shutil.which("Xvfb") or shutil.which("xvfb-run")
    websockify_bin = shutil.which("websockify")
    x11vnc_bin = shutil.which("x11vnc")

    xvfb_ok = bool(xvfb_bin)
    websockify_ok = bool(websockify_bin)
    novnc_available = playwright_ok and xvfb_ok and websockify_ok
    available = novnc_available if require_novnc else playwright_ok

    missing: list[str] = []
    if not playwright_ok:
        missing.append("playwright")
    if not xvfb_ok:
        missing.append("xvfb")
    if not websockify_ok:
        missing.append("websockify")

    install_hints = {name: _VISUAL_BROWSER_INSTALL_HINTS[name] for name in missing}
    return {
        "available": available,
        "novnc_available": novnc_available,
        "dependencies": {
            "playwright": {"available": playwright_ok, "path": shutil.which("playwright")},
            "xvfb": {"available": xvfb_ok, "path": xvfb_bin},
            "websockify": {"available": websockify_ok, "path": websockify_bin},
            "x11vnc": {"available": bool(x11vnc_bin), "path": x11vnc_bin},
        },
        "missing": missing,
        "install_hints": install_hints,
    }


class VisualBrowserSession:
    """Isolated Playwright/Chromium browser session with optional Xvfb + noVNC and human-takeover gate."""

    def __init__(
        self,
        session_id: str = "default",
        *,
        event_bus: Any = None,
        headless: bool = True,
        use_novnc: bool = False,
        display_num: int = 99,
        vnc_port: int = 5900,
        novnc_port: int = 6080,
        storage_state_path: Path | None = None,
    ) -> None:
        self.session_id = session_id
        self.event_bus = event_bus
        self.headless = headless
        self.use_novnc = use_novnc
        self.display_num = display_num
        self.vnc_port = vnc_port
        self.novnc_port = novnc_port
        self.storage_state_path = storage_state_path

        self._agent_resume_gate = asyncio.Event()
        self._agent_resume_gate.set()
        self._takeover_active = False
        self._takeover_reason = ""
        self._current_url = ""
        self._started = False

        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._xvfb_proc: asyncio.subprocess.Process | None = None
        self._x11vnc_proc: asyncio.subprocess.Process | None = None
        self._websockify_proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()

    @property
    def novnc_url(self) -> str | None:
        if self._websockify_proc is not None and self._websockify_proc.returncode is None:
            return f"http://127.0.0.1:{self.novnc_port}/vnc.html"
        return None

    def probe(self) -> dict[str, Any]:
        return probe_visual_browser_dependencies(require_novnc=self.use_novnc)

    def status(self) -> dict[str, Any]:
        probe = self.probe()
        return {
            "session_id": self.session_id,
            "available": probe["available"],
            "novnc_available": probe["novnc_available"],
            "started": self._started,
            "takeover_active": self._takeover_active,
            "takeover_reason": self._takeover_reason,
            "paused": not self._agent_resume_gate.is_set(),
            "current_url": self._current_url,
            "novnc_url": self.novnc_url,
            "missing": probe["missing"],
            "install_hints": probe["install_hints"],
        }

    async def _publish_event(self, event_type: str, data: dict[str, Any]) -> None:
        if self.event_bus is not None and hasattr(self.event_bus, "publish"):
            try:
                await self.event_bus.publish(event_type, data)
            except Exception as exc:
                logger.debug("visual_browser_event_error", event_type=event_type, error=str(exc))

    async def _start_novnc_stack(self) -> str | None:
        """Best-effort launch of Xvfb + x11vnc + websockify for visual human takeover."""
        xvfb_bin = shutil.which("Xvfb")
        websockify_bin = shutil.which("websockify")
        if not xvfb_bin or not websockify_bin:
            return None
        display = f":{self.display_num}"
        self._xvfb_proc = await asyncio.create_subprocess_exec(
            xvfb_bin,
            display,
            "-screen",
            "0",
            "1280x800x24",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        x11vnc_bin = shutil.which("x11vnc")
        if x11vnc_bin:
            self._x11vnc_proc = await asyncio.create_subprocess_exec(
                x11vnc_bin,
                "-display",
                display,
                "-nopw",
                "-forever",
                "-shared",
                "-rfbport",
                str(self.vnc_port),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        self._websockify_proc = await asyncio.create_subprocess_exec(
            websockify_bin,
            str(self.novnc_port),
            f"127.0.0.1:{self.vnc_port}",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        return display

    async def start(self) -> dict[str, Any]:
        """Start the Playwright Chromium session, degrading gracefully when dependencies are missing."""
        async with self._lock:
            if self._started and self._page is not None:
                return {"available": True, "status": "running", **self.status()}

            probe = self.probe()
            if not probe["available"]:
                return {
                    "available": False,
                    "status": "unavailable",
                    "session_id": self.session_id,
                    "missing": probe["missing"],
                    "install_hints": probe["install_hints"],
                }

            try:
                from playwright.async_api import async_playwright
            except Exception as exc:
                return {
                    "available": False,
                    "status": "unavailable",
                    "session_id": self.session_id,
                    "error": str(exc),
                    "missing": probe["missing"] or ["playwright"],
                    "install_hints": _VISUAL_BROWSER_INSTALL_HINTS,
                }

            launch_env = dict(os.environ)
            headless = self.headless
            if self.use_novnc and probe["novnc_available"]:
                display = await self._start_novnc_stack()
                if display:
                    launch_env["DISPLAY"] = display
                    headless = False

            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(headless=headless, env=launch_env)
            ctx_kwargs: dict[str, Any] = {}
            if self.storage_state_path is not None and self.storage_state_path.is_file():
                ctx_kwargs["storage_state"] = str(self.storage_state_path)
            self._context = await self._browser.new_context(**ctx_kwargs)
            self._page = await self._context.new_page()
            self._started = True
            return {"available": True, "status": "started", **self.status()}

    async def wait_if_paused(self, timeout: float | None = None) -> bool:
        """Pause agent browser actions while human takeover holds `_agent_resume_gate`."""
        if self._agent_resume_gate.is_set():
            return True
        if timeout is None:
            await self._agent_resume_gate.wait()
            return True
        try:
            await asyncio.wait_for(self._agent_resume_gate.wait(), timeout=timeout)
            return True
        except TimeoutError:
            return False

    async def request_human_takeover(
        self,
        reason: str,
        *,
        wait_for_resume: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Clear `_agent_resume_gate`, emit `browser_takeover_required`, and pause until resumed."""
        clean_reason = str(reason or "Human assistance required in visual browser.").strip()
        self._agent_resume_gate.clear()
        self._takeover_active = True
        self._takeover_reason = clean_reason
        payload = {
            "session_id": self.session_id,
            "reason": clean_reason,
            "url": self._current_url,
            "novnc_url": self.novnc_url,
            "takeover_active": True,
        }
        await self._publish_event("browser_takeover_required", payload)
        if not wait_for_resume:
            return {"status": "awaiting_human_takeover", **payload}

        resumed = await self.wait_if_paused(timeout=timeout)
        if not resumed:
            return {"status": "takeover_timeout", **payload}
        return {
            "status": "resumed",
            "session_id": self.session_id,
            "reason": clean_reason,
            "url": self._current_url,
            "cookies_preserved": True,
        }

    async def resume_from_human(self) -> dict[str, Any]:
        """Persist browser storage state if configured and set `_agent_resume_gate` so agent resumes."""
        if self._context is not None and self.storage_state_path is not None:
            try:
                self.storage_state_path.parent.mkdir(parents=True, exist_ok=True)
                await self._context.storage_state(path=str(self.storage_state_path))
            except Exception as exc:
                logger.debug("visual_browser_storage_state_save_failed", error=str(exc))

        self._takeover_active = False
        self._takeover_reason = ""
        self._agent_resume_gate.set()
        payload = {
            "session_id": self.session_id,
            "url": self._current_url,
            "takeover_active": False,
            "cookies_preserved": True,
        }
        await self._publish_event("browser_takeover_resumed", payload)
        return {"status": "resumed", **payload}

    async def _ensure_ready(self) -> dict[str, Any] | None:
        await self.wait_if_paused()
        if not self._started or self._page is None:
            res = await self.start()
            if not res.get("available"):
                return res
        return None

    async def navigate(
        self, url: str, *, wait_until: str = "domcontentloaded", timeout_ms: int = 30000
    ) -> dict[str, Any]:
        err = await self._ensure_ready()
        if err is not None:
            return err
        assert self._page is not None
        await self._page.goto(url, wait_until=wait_until, timeout=timeout_ms)
        self._current_url = str(self._page.url)
        title = await self._page.title()
        return {
            "available": True,
            "status": "ok",
            "session_id": self.session_id,
            "url": self._current_url,
            "title": title,
        }

    async def dom_snapshot(self, *, max_chars: int = 16000) -> dict[str, Any]:
        err = await self._ensure_ready()
        if err is not None:
            return err
        assert self._page is not None
        self._current_url = str(self._page.url)
        title = await self._page.title()
        snapshot = await self._page.evaluate(
            """(limit) => {
                const text = (document.body && document.body.innerText ? document.body.innerText : '').slice(0, limit);
                const interactive = Array.from(document.querySelectorAll('a,button,input,textarea,select')).slice(0, 80).map((el) => ({
                    tag: el.tagName.toLowerCase(),
                    id: el.id || '',
                    name: el.getAttribute('name') || '',
                    type: el.getAttribute('type') || '',
                    text: (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 120),
                    href: el.getAttribute('href') || ''
                }));
                return { text, interactive };
            }""",
            max_chars,
        )
        return {
            "available": True,
            "status": "ok",
            "session_id": self.session_id,
            "url": self._current_url,
            "title": title,
            "text": snapshot.get("text", "") if isinstance(snapshot, dict) else "",
            "interactive": snapshot.get("interactive", []) if isinstance(snapshot, dict) else [],
        }

    async def click(self, selector: str, *, timeout_ms: int = 10000) -> dict[str, Any]:
        err = await self._ensure_ready()
        if err is not None:
            return err
        assert self._page is not None
        await self._page.click(selector, timeout=timeout_ms)
        self._current_url = str(self._page.url)
        return {
            "available": True,
            "status": "ok",
            "session_id": self.session_id,
            "selector": selector,
            "url": self._current_url,
        }

    async def type_text(
        self,
        selector: str,
        text: str,
        *,
        clear_first: bool = True,
        press_enter: bool = False,
        timeout_ms: int = 10000,
    ) -> dict[str, Any]:
        err = await self._ensure_ready()
        if err is not None:
            return err
        assert self._page is not None
        if clear_first:
            await self._page.fill(selector, text, timeout=timeout_ms)
        else:
            await self._page.type(selector, text, timeout=timeout_ms)
        if press_enter:
            await self._page.press(selector, "Enter", timeout=timeout_ms)
        self._current_url = str(self._page.url)
        return {
            "available": True,
            "status": "ok",
            "session_id": self.session_id,
            "selector": selector,
            "chars": len(text),
            "url": self._current_url,
        }

    async def close(self) -> None:
        if self._context is not None and self.storage_state_path is not None:
            try:
                self.storage_state_path.parent.mkdir(parents=True, exist_ok=True)
                await self._context.storage_state(path=str(self.storage_state_path))
            except Exception:
                pass
        for obj in (self._page, self._context, self._browser):
            if obj is not None:
                try:
                    await obj.close()
                except Exception:
                    pass
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
        for proc in (self._websockify_proc, self._x11vnc_proc, self._xvfb_proc):
            if proc is not None and proc.returncode is None:
                try:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=3.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None
        self._websockify_proc = None
        self._x11vnc_proc = None
        self._xvfb_proc = None
        self._started = False
        self._agent_resume_gate.set()


class VisualBrowserManager:
    """Manages isolated VisualBrowserSession instances and human-takeover coordination."""

    def __init__(
        self,
        *,
        event_bus: Any = None,
        headless: bool = True,
        use_novnc: bool = False,
        base_novnc_port: int = 6080,
        base_vnc_port: int = 5900,
        base_display_num: int = 99,
        state_dir: Path | None = None,
    ) -> None:
        self.event_bus = event_bus
        self.headless = headless
        self.use_novnc = use_novnc
        self.base_novnc_port = base_novnc_port
        self.base_vnc_port = base_vnc_port
        self.base_display_num = base_display_num
        self.state_dir = state_dir
        self._sessions: dict[str, VisualBrowserSession] = {}

    def probe(self) -> dict[str, Any]:
        return probe_visual_browser_dependencies(require_novnc=self.use_novnc)

    def get_session(self, session_id: str = "default") -> VisualBrowserSession:
        sid = str(session_id or "default").strip() or "default"
        sess = self._sessions.get(sid)
        if sess is None:
            idx = len(self._sessions)
            storage_path = (self.state_dir / f"{sid}_storage.json") if self.state_dir else None
            sess = VisualBrowserSession(
                session_id=sid,
                event_bus=self.event_bus,
                headless=self.headless,
                use_novnc=self.use_novnc,
                display_num=self.base_display_num + idx,
                vnc_port=self.base_vnc_port + idx,
                novnc_port=self.base_novnc_port + idx,
                storage_state_path=storage_path,
            )
            self._sessions[sid] = sess
        return sess

    async def request_human_takeover(
        self,
        reason: str,
        *,
        session_id: str = "default",
        wait_for_resume: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        return await self.get_session(session_id).request_human_takeover(
            reason, wait_for_resume=wait_for_resume, timeout=timeout
        )

    async def resume_from_human(self, session_id: str = "default") -> dict[str, Any]:
        return await self.get_session(session_id).resume_from_human()

    def status(self) -> dict[str, Any]:
        probe = self.probe()
        return {
            **probe,
            "sessions": {sid: s.status() for sid, s in self._sessions.items()},
        }

    async def close_all(self) -> None:
        for sess in list(self._sessions.values()):
            await sess.close()
        self._sessions.clear()


def register_visual_browser_tools(
    registry: UniversalToolRegistry,
    *,
    browser_manager: VisualBrowserManager | None = None,
    event_bus: Any = None,
) -> VisualBrowserManager:
    """Register the 5 visual browser tools onto UniversalToolRegistry."""
    manager = browser_manager or VisualBrowserManager(event_bus=event_bus)

    def _browser_result(tool_name: str, res: dict[str, Any], summary_ok: str) -> ToolResult:
        if not res.get("available", True) or res.get("status") == "unavailable":
            missing = ", ".join(res.get("missing") or ["playwright"])
            hints = res.get("install_hints") or _VISUAL_BROWSER_INSTALL_HINTS
            return ToolResult(
                call_id="",
                tool=tool_name,
                status="error",
                summary=f"Visual browser unavailable (missing: {missing})",
                llm_content=f"Visual browser unavailable. Missing: {missing}. Install hints: {hints}",
                data=res,
                card_type="browser",
            )
        return ToolResult(
            call_id="",
            tool=tool_name,
            status="completed",
            summary=summary_ok,
            llm_content=str(res),
            data=res,
            card_type="browser",
        )

    async def _browser_navigate(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        url = str(args.get("url") or "").strip()
        if not url:
            return ToolResult(
                call_id="",
                tool="browser_navigate",
                status="error",
                summary="Missing required 'url'.",
                llm_content="Error (browser_navigate): Missing required 'url'.",
                data={"error": "Missing required 'url'."},
                card_type="browser",
            )
        sid = str(args.get("session_id") or ctx.conv_id or "default")
        wait_until = str(args.get("wait_until") or "domcontentloaded")
        res = await manager.get_session(sid).navigate(url, wait_until=wait_until)
        return _browser_result("browser_navigate", res, f"Navigated to {res.get('url', url)}")

    async def _browser_dom_snapshot(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        sid = str(args.get("session_id") or ctx.conv_id or "default")
        max_chars = max(500, min(int(args.get("max_chars") or 16000), 64000))
        res = await manager.get_session(sid).dom_snapshot(max_chars=max_chars)
        return _browser_result("browser_dom_snapshot", res, f"Captured DOM snapshot ({len(res.get('interactive', []))} elements)")

    async def _browser_click(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        selector = str(args.get("selector") or "").strip()
        if not selector:
            return ToolResult(
                call_id="",
                tool="browser_click",
                status="error",
                summary="Missing required 'selector'.",
                llm_content="Error (browser_click): Missing required 'selector'.",
                data={"error": "Missing required 'selector'."},
                card_type="browser",
            )
        sid = str(args.get("session_id") or ctx.conv_id or "default")
        res = await manager.get_session(sid).click(selector)
        return _browser_result("browser_click", res, f"Clicked '{selector}'")

    async def _browser_type(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        selector = str(args.get("selector") or "").strip()
        text = str(args.get("text") or "")
        if not selector:
            return ToolResult(
                call_id="",
                tool="browser_type",
                status="error",
                summary="Missing required 'selector'.",
                llm_content="Error (browser_type): Missing required 'selector'.",
                data={"error": "Missing required 'selector'."},
                card_type="browser",
            )
        sid = str(args.get("session_id") or ctx.conv_id or "default")
        res = await manager.get_session(sid).type_text(
            selector,
            text,
            clear_first=bool(args.get("clear_first", True)),
            press_enter=bool(args.get("press_enter", False)),
        )
        return _browser_result("browser_type", res, f"Typed {len(text)} chars into '{selector}'")

    async def _browser_request_human_takeover(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        reason = str(args.get("reason") or "Human takeover requested.").strip()
        sid = str(args.get("session_id") or ctx.conv_id or "default")
        wait_for_resume = bool(args.get("wait_for_resume", True))
        timeout_val = args.get("timeout")
        timeout = float(timeout_val) if isinstance(timeout_val, (int, float)) else None
        res = await manager.request_human_takeover(
            reason,
            session_id=sid,
            wait_for_resume=wait_for_resume,
            timeout=timeout,
        )
        return ToolResult(
            call_id="",
            tool="browser_request_human_takeover",
            status="completed",
            summary=f"Browser human takeover: {res.get('status')}",
            llm_content=str(res),
            data=res,
            card_type="browser",
        )

    registry.register(
        ToolSpec(
            name="browser_navigate",
            description="Navigate an isolated visual Chromium session to a URL.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Target URL to open."},
                    "session_id": {"type": "string", "description": "Optional browser session ID."},
                    "wait_until": {"type": "string", "description": "Playwright load state (domcontentloaded, load, networkidle)."},
                },
                "required": ["url"],
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L1",
            handler=_browser_navigate,
            tags=("browser", "web", "navigate", "playwright"),
        )
    )
    registry.register(
        ToolSpec(
            name="browser_dom_snapshot",
            description="Capture visible page text and interactive DOM elements from the visual browser session.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "session_id": {"type": "string", "description": "Optional browser session ID."},
                    "max_chars": {"type": "integer", "description": "Maximum text length to capture."},
                },
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L0",
            handler=_browser_dom_snapshot,
            tags=("browser", "dom", "snapshot", "web"),
        )
    )
    registry.register(
        ToolSpec(
            name="browser_click",
            description="Click an element by CSS/Playwright selector in the visual browser session.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "selector": {"type": "string", "description": "CSS or Playwright selector to click."},
                    "session_id": {"type": "string", "description": "Optional browser session ID."},
                },
                "required": ["selector"],
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L1",
            handler=_browser_click,
            tags=("browser", "click", "web"),
        )
    )
    registry.register(
        ToolSpec(
            name="browser_type",
            description="Type text into an input element in the visual browser session.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "selector": {"type": "string", "description": "CSS or Playwright selector of the target input."},
                    "text": {"type": "string", "description": "Text to enter."},
                    "clear_first": {"type": "boolean", "default": True},
                    "press_enter": {"type": "boolean", "default": False},
                    "session_id": {"type": "string", "description": "Optional browser session ID."},
                },
                "required": ["selector", "text"],
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L1",
            handler=_browser_type,
            tags=("browser", "type", "input", "web"),
        )
    )
    registry.register(
        ToolSpec(
            name="browser_request_human_takeover",
            description="Pause automated browser actions and request human takeover (e.g. for login, 2FA, or CAPTCHA) while preserving cookies/session.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "Why human takeover is requested."},
                    "session_id": {"type": "string", "description": "Optional browser session ID."},
                    "wait_for_resume": {"type": "boolean", "default": True},
                    "timeout": {"type": "number", "description": "Optional max seconds to wait for human resume."},
                },
                "required": ["reason"],
            },
            execution_mode=ExecutionMode.INLINE_AUTO,
            risk_tier="L1",
            handler=_browser_request_human_takeover,
            tags=("browser", "takeover", "human", "novnc"),
        )
    )
    return manager
