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
) -> None:
    """Register host filesystem and shell tools on UniversalToolRegistry."""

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
