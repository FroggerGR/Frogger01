import ast
import asyncio
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from frogger_backend.core.config import get_config

MAX_OUTPUT_BYTES = 64 * 1024
DEFAULT_TIMEOUT_SEC = 60.0

_NOTEBOOK_WORKER_SCRIPT = r"""
import ast
import contextlib
import io
import json
import sys
import traceback

ns = {"__name__": "__main__"}
MAX_BYTES = 64 * 1024

for raw_line in sys.stdin:
    raw_line = raw_line.strip()
    if not raw_line:
        continue
    try:
        req = json.loads(raw_line)
        code = str(req.get("code", ""))
    except Exception as exc:
        sys.stdout.write(json.dumps({"output": f"Protocol error: {exc}"}) + "\n")
        sys.stdout.flush()
        continue

    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            tree = ast.parse(code, mode="exec")
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                last_expr = ast.Expression(tree.body.pop().value)
                if tree.body:
                    exec(compile(tree, "<cell>", "exec"), ns)
                val = eval(compile(last_expr, "<cell>", "eval"), ns)
                if val is not None:
                    print(repr(val))
            else:
                exec(compile(tree, "<cell>", "exec"), ns)
    except BaseException:
        buf.write(traceback.format_exc())

    raw_out = buf.getvalue()
    encoded = raw_out.encode("utf-8", errors="replace")
    if len(encoded) > MAX_BYTES:
        raw_out = encoded[:MAX_BYTES].decode("utf-8", errors="replace").strip() + "\n...[output truncated at 64KB]"
    else:
        raw_out = raw_out.strip()
    sys.stdout.write(json.dumps({"output": raw_out}) + "\n")
    sys.stdout.flush()
"""


def _resolve_python_executable() -> str | None:
    if not getattr(sys, "frozen", False):
        return sys.executable
    for cand in ("python3", "python"):
        found = shutil.which(cand)
        if found:
            return found
    return None


@dataclass
class SandboxAppInfo:
    slug: str
    title: str
    directory: Path


class SandboxAppBuilder:
    def __init__(self, root_dir: Path | None = None) -> None:
        if root_dir is None:
            sandbox_base = os.environ.get("FROGGER_SANDBOX_DIR") or str(get_config().sandbox_dir)
            root_dir = Path(sandbox_base) / "apps"
        self.root_dir = root_dir

    async def create_project(self, slug: str, title: str, files: dict[str, str]) -> SandboxAppInfo:
        app_dir = self.root_dir / slug
        app_dir.mkdir(parents=True, exist_ok=True)
        for rel_name, content in files.items():
            safe_rel = Path(rel_name).name if ".." in rel_name else rel_name.lstrip("/")
            dest = app_dir / safe_rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
        return SandboxAppInfo(slug=slug, title=title, directory=app_dir)

    async def create_static_or_python_app(
        self, slug: str, title: str, entrypoint_html: str
    ) -> SandboxAppInfo:
        return await self.create_project(slug, title, {"index.html": entrypoint_html})


class FroggerShellTool:
    """Cross-platform host operator & stateful Python notebook runner."""

    def __init__(self) -> None:
        sandbox_base = os.environ.get("FROGGER_SANDBOX_DIR") or str(get_config().sandbox_dir)
        self._notebook_dir = Path(sandbox_base) / "notebook"
        self._notebook_dir.mkdir(parents=True, exist_ok=True)
        self._kernels: dict[str, subprocess.Popen[bytes]] = {}
        self._inproc_ns: dict[str, dict[str, Any]] = {}
        self._kernel_locks: dict[str, asyncio.Lock] = {}

    async def run(self, command: str, timeout: float = DEFAULT_TIMEOUT_SEC) -> str:
        def _run_sync() -> str:
            try:
                res = subprocess.run(
                    command,
                    shell=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return f"[Timeout: command exceeded {timeout:.0f}s and was terminated]"
            raw = res.stdout or b""
            if len(raw) > MAX_OUTPUT_BYTES:
                truncated = raw[:MAX_OUTPUT_BYTES].decode(errors="replace").strip()
                return f"{truncated}\n...[output truncated at 64KB]"
            return raw.decode(errors="replace").strip()

        return await asyncio.to_thread(_run_sync)

    def _ensure_kernel_sync(self, session_id: str) -> subprocess.Popen[bytes] | None:
        proc = self._kernels.get(session_id)
        if proc is not None and proc.poll() is None:
            return proc
        py_exe = _resolve_python_executable()
        if not py_exe:
            return None
        self._notebook_dir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(
            [py_exe, "-u", "-c", _NOTEBOOK_WORKER_SCRIPT],
            cwd=str(self._notebook_dir),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self._kernels[session_id] = proc
        return proc

    def _terminate_kernel_sync(self, session_id: str) -> None:
        proc = self._kernels.pop(session_id, None)
        if proc is not None:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            if proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=3.0)
                except Exception:
                    pass
        self._inproc_ns.pop(session_id, None)

    async def reset_notebook_kernel(self, session_id: str | None = None) -> dict[str, Any]:
        """Reset persistent notebook kernel state for a specific session or all sessions."""
        if session_id is None:
            targets = list(set(self._kernels.keys()) | set(self._inproc_ns.keys()))
            for sid in targets:
                await asyncio.to_thread(self._terminate_kernel_sync, sid)
            return {"status": "reset", "session_id": "all", "cleared": len(targets)}
        await asyncio.to_thread(self._terminate_kernel_sync, session_id)
        return {"status": "reset", "session_id": session_id, "cleared": 1}

    def _run_inproc_cell(self, code: str, session_id: str) -> str:
        ns = self._inproc_ns.setdefault(session_id, {"__name__": "__main__"})
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                tree = ast.parse(code, mode="exec")
                if tree.body and isinstance(tree.body[-1], ast.Expr):
                    last_expr = ast.Expression(tree.body.pop().value)
                    if tree.body:
                        exec(compile(tree, "<cell>", "exec"), ns)
                    val = eval(compile(last_expr, "<cell>", "eval"), ns)
                    if val is not None:
                        print(repr(val))
                else:
                    exec(compile(tree, "<cell>", "exec"), ns)
        except BaseException:
            buf.write(traceback.format_exc())
        raw_out = buf.getvalue()
        encoded = raw_out.encode("utf-8", errors="replace")
        if len(encoded) > MAX_OUTPUT_BYTES:
            return encoded[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace").strip() + "\n...[output truncated at 64KB]"
        return raw_out.strip()

    async def run_python_cell(
        self, code: str, session_id: str = "default", timeout: float = DEFAULT_TIMEOUT_SEC
    ) -> str:
        lock = self._kernel_locks.setdefault(session_id, asyncio.Lock())
        async with lock:
            def _exec_sync() -> str:
                proc = self._ensure_kernel_sync(session_id)
                if proc is None:
                    return self._run_inproc_cell(code, session_id)
                assert proc.stdin is not None and proc.stdout is not None
                payload = (json.dumps({"code": code}) + "\n").encode("utf-8")
                try:
                    proc.stdin.write(payload)
                    proc.stdin.flush()
                    raw_resp = proc.stdout.readline()
                except Exception as exc:
                    self._terminate_kernel_sync(session_id)
                    return f"[Kernel error: {exc}]"

                if not raw_resp:
                    self._terminate_kernel_sync(session_id)
                    return "[Kernel exited unexpectedly; state reset]"

                line = raw_resp.decode("utf-8", errors="replace").strip()
                try:
                    data = json.loads(line)
                    return str(data.get("output", ""))
                except json.JSONDecodeError:
                    return line

            try:
                return await asyncio.wait_for(asyncio.to_thread(_exec_sync), timeout=timeout)
            except asyncio.TimeoutError:
                await asyncio.to_thread(self._terminate_kernel_sync, session_id)
                return f"[Timeout: notebook cell exceeded {timeout:.0f}s; kernel restarted]"
