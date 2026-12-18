import ast
import asyncio
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
import uuid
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
                last_stmt = tree.body.pop()
                assert isinstance(last_stmt, ast.Expr)
                last_expr = ast.Expression(last_stmt.value)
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
                    last_stmt = tree.body.pop()
                    assert isinstance(last_stmt, ast.Expr)
                    last_expr = ast.Expression(last_stmt.value)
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


_SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")

_OPTIONAL_BINARY_HINTS: dict[str, str] = {
    "ffmpeg": "Install ffmpeg (e.g. apt install ffmpeg / winget install Gyan.FFmpeg).",
    "openscad": "Install OpenSCAD (e.g. apt install openscad / winget install OpenSCAD.OpenSCAD).",
    "libreoffice": "Install LibreOffice (e.g. apt install libreoffice / winget install TheDocumentFoundation.LibreOffice).",
    "manim": "Install Manim (pip install manim).",
    "remotion": "Install Remotion CLI (npm install @remotion/cli remotion).",
    "git": "Install git and ensure it is on PATH.",
    "tailscale": "Install Tailscale (https://tailscale.com/download).",
    "playwright": "Install Playwright (pip install playwright && python -m playwright install chromium).",
}


def _sanitize_slug(raw: str, fallback: str = "item") -> str:
    cleaned = _SAFE_SLUG_RE.sub("-", str(raw or "").strip()).strip("-.")
    return cleaned or fallback


def _resolve_sandbox_apps_dir(sandbox_dir: str | Path | None = None) -> Path:
    if sandbox_dir is not None:
        return Path(sandbox_dir).resolve() / "apps"
    sandbox_base = os.environ.get("FROGGER_SANDBOX_DIR") or str(get_config().sandbox_dir)
    return Path(sandbox_base) / "apps"


def _resolve_media_dir(media_dir: str | Path | None = None) -> Path:
    if media_dir is not None:
        return Path(media_dir).resolve()
    media_env = os.environ.get("FROGGER_MEDIA_DIR")
    if media_env and media_env.strip():
        return Path(media_env.strip()).resolve()
    return get_config().media_dir


async def _run_exec(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 120.0,
) -> tuple[int, str, str]:
    """Run a subprocess asynchronously without shell interpolation."""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd) if cwd is not None else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, "", f"Command timed out after {timeout:.0f}s"
    return (
        int(proc.returncode if proc.returncode is not None else -1),
        (stdout_b or b"").decode("utf-8", errors="replace"),
        (stderr_b or b"").decode("utf-8", errors="replace"),
    )


def probe_optional_binaries() -> dict[str, dict[str, Any]]:
    """Probe availability of optional creative, CAD, office, VCS, browser, and VPN binaries."""
    ffmpeg_path = shutil.which("ffmpeg")
    if not ffmpeg_path:
        try:
            import imageio_ffmpeg

            bundled_ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            if bundled_ffmpeg and Path(bundled_ffmpeg).is_file():
                ffmpeg_path = str(bundled_ffmpeg)
        except Exception:
            ffmpeg_path = None
    openscad_path = shutil.which("openscad")
    libreoffice_path = shutil.which("libreoffice") or shutil.which("soffice")
    manim_path = shutil.which("manim")
    manim_mod = importlib.util.find_spec("manim") is not None
    remotion_path = shutil.which("remotion")
    git_path = shutil.which("git")
    tailscale_path = shutil.which("tailscale")
    playwright_path = shutil.which("playwright")
    playwright_mod = importlib.util.find_spec("playwright") is not None

    entries: dict[str, tuple[bool, str | None]] = {
        "ffmpeg": (bool(ffmpeg_path), ffmpeg_path),
        "openscad": (bool(openscad_path), openscad_path),
        "libreoffice": (bool(libreoffice_path), libreoffice_path),
        "manim": (bool(manim_path) or manim_mod, manim_path),
        "remotion": (bool(remotion_path), remotion_path),
        "git": (bool(git_path), git_path),
        "tailscale": (bool(tailscale_path), tailscale_path),
        "playwright": (bool(playwright_path) or playwright_mod, playwright_path),
    }
    return {
        name: {
            "available": avail,
            "path": path,
            "install_hint": _OPTIONAL_BINARY_HINTS[name],
        }
        for name, (avail, path) in entries.items()
    }


# ---------------------------------------------------------------------------
# Git Worktree Isolation
# ---------------------------------------------------------------------------


async def create_agent_worktree(
    repo_path: str | Path,
    agent_id: str,
    base_ref: str = "HEAD",
) -> dict[str, Any]:
    """Create an isolated git worktree on branch ``frogger/agent-<id>`` under ``.frogger_worktrees/<id>``."""
    git_bin = shutil.which("git")
    if not git_bin:
        return {
            "status": "unavailable",
            "missing_binary": "git",
            "install_hint": _OPTIONAL_BINARY_HINTS["git"],
        }

    repo = Path(repo_path).resolve()
    safe_id = _sanitize_slug(agent_id, fallback="agent")
    branch = f"frogger/agent-{safe_id}"
    worktrees_root = repo / ".frogger_worktrees"
    worktree_dir = worktrees_root / safe_id

    if worktree_dir.exists() and (worktree_dir / ".git").exists():
        return {
            "status": "existing",
            "repo_path": str(repo),
            "agent_id": safe_id,
            "branch": branch,
            "worktree_path": str(worktree_dir),
            "base_ref": base_ref,
        }

    worktrees_root.mkdir(parents=True, exist_ok=True)
    rc, _, err = await _run_exec(
        [git_bin, "-C", str(repo), "worktree", "add", "-B", branch, str(worktree_dir), base_ref]
    )
    if rc != 0:
        return {
            "status": "error",
            "repo_path": str(repo),
            "agent_id": safe_id,
            "branch": branch,
            "worktree_path": str(worktree_dir),
            "error": err.strip() or f"git worktree add exited with {rc}",
        }
    return {
        "status": "created",
        "repo_path": str(repo),
        "agent_id": safe_id,
        "branch": branch,
        "worktree_path": str(worktree_dir),
        "base_ref": base_ref,
    }


async def get_worktree_diff(
    repo_path: str | Path,
    agent_id: str,
    *,
    include_untracked: bool = True,
) -> dict[str, Any]:
    """Return unified git diff (and optional untracked file list) for an agent worktree."""
    git_bin = shutil.which("git")
    if not git_bin:
        return {
            "status": "unavailable",
            "missing_binary": "git",
            "diff": "",
            "install_hint": _OPTIONAL_BINARY_HINTS["git"],
        }

    repo = Path(repo_path).resolve()
    safe_id = _sanitize_slug(agent_id, fallback="agent")
    worktree_dir = repo / ".frogger_worktrees" / safe_id
    if not worktree_dir.is_dir():
        return {
            "status": "error",
            "agent_id": safe_id,
            "worktree_path": str(worktree_dir),
            "error": f"Worktree not found: {worktree_dir}",
            "diff": "",
        }

    rc, diff_out, err = await _run_exec([git_bin, "-C", str(worktree_dir), "diff", "HEAD"])
    if rc != 0:
        # Fallback if repo has no HEAD commit yet
        rc2, diff_out, err2 = await _run_exec([git_bin, "-C", str(worktree_dir), "diff"])
        if rc2 != 0:
            return {
                "status": "error",
                "agent_id": safe_id,
                "worktree_path": str(worktree_dir),
                "error": (err2 or err).strip(),
                "diff": "",
            }

    _, names_out, _ = await _run_exec([git_bin, "-C", str(worktree_dir), "diff", "--name-only", "HEAD"])
    changed_files = [line.strip() for line in names_out.splitlines() if line.strip()]

    untracked_files: list[str] = []
    if include_untracked:
        _, untracked_out, _ = await _run_exec(
            [git_bin, "-C", str(worktree_dir), "ls-files", "--others", "--exclude-standard"]
        )
        untracked_files = [line.strip() for line in untracked_out.splitlines() if line.strip()]
        for rel in untracked_files:
            if rel not in changed_files:
                changed_files.append(rel)
            cand = worktree_dir / rel
            if cand.is_file():
                try:
                    raw = cand.read_bytes()
                    if b"\x00" not in raw[:2048] and len(raw) <= 32 * 1024:
                        lines = raw.decode("utf-8", errors="replace").splitlines()
                        body = "\n".join(f"+{ln}" for ln in lines)
                        diff_out += (
                            f"\ndiff --git a/{rel} b/{rel}\n"
                            f"new file mode 100644\n--- /dev/null\n+++ b/{rel}\n"
                            f"@@ -0,0 +1,{len(lines)} @@\n{body}\n"
                        )
                except OSError:
                    pass

    return {
        "status": "ok",
        "agent_id": safe_id,
        "branch": f"frogger/agent-{safe_id}",
        "worktree_path": str(worktree_dir),
        "diff": diff_out,
        "has_changes": bool(diff_out.strip() or changed_files),
        "changed_files": changed_files,
        "untracked_files": untracked_files,
    }


async def cleanup_agent_worktree(
    repo_path: str | Path,
    agent_id: str,
    *,
    delete_branch: bool = True,
    force: bool = True,
) -> dict[str, Any]:
    """Remove an agent's isolated git worktree and optionally delete its branch."""
    git_bin = shutil.which("git")
    if not git_bin:
        return {
            "status": "unavailable",
            "missing_binary": "git",
            "install_hint": _OPTIONAL_BINARY_HINTS["git"],
        }

    repo = Path(repo_path).resolve()
    safe_id = _sanitize_slug(agent_id, fallback="agent")
    branch = f"frogger/agent-{safe_id}"
    worktree_dir = repo / ".frogger_worktrees" / safe_id

    cmd = [git_bin, "-C", str(repo), "worktree", "remove"]
    if force:
        cmd.append("--force")
    cmd.append(str(worktree_dir))
    rc, _, err = await _run_exec(cmd)
    if rc != 0 and force and worktree_dir.exists():
        await asyncio.to_thread(shutil.rmtree, worktree_dir, True)
    await _run_exec([git_bin, "-C", str(repo), "worktree", "prune"])

    branch_deleted = False
    if delete_branch:
        b_rc, _, _ = await _run_exec([git_bin, "-C", str(repo), "branch", "-D", branch])
        branch_deleted = b_rc == 0

    return {
        "status": "removed",
        "agent_id": safe_id,
        "branch": branch,
        "branch_deleted": branch_deleted,
        "worktree_path": str(worktree_dir),
        "note": err.strip() if rc != 0 and err.strip() else "",
    }


# ---------------------------------------------------------------------------
# 3D CAD Renderer (OpenSCAD / CadQuery -> STL -> optional GLB via trimesh)
# ---------------------------------------------------------------------------


def _convert_stl_to_glb_sync(stl_path: Path, glb_path: Path) -> tuple[bool, str | None]:
    if importlib.util.find_spec("trimesh") is None:
        return False, "trimesh not installed"
    try:
        import trimesh

        mesh = trimesh.load(str(stl_path), force="mesh")
        mesh.export(str(glb_path))
        return glb_path.is_file(), None
    except Exception as exc:
        return False, str(exc)


async def cad_render(
    source: str,
    *,
    slug: str | None = None,
    engine: str = "auto",
    out_dir: str | Path | None = None,
    target: str = "media",
    convert_glb: bool = True,
) -> dict[str, Any]:
    """Compile OpenSCAD or CadQuery source to STL and optionally convert to GLB via trimesh."""
    safe_slug = _sanitize_slug(slug or f"cad-{uuid.uuid4().hex[:8]}", fallback="cad-model")
    if out_dir is not None:
        dest_dir = Path(out_dir).resolve()
    elif target == "sandbox":
        dest_dir = _resolve_sandbox_apps_dir() / safe_slug
    else:
        dest_dir = _resolve_media_dir() / "cad"

    norm_engine = (engine or "auto").strip().lower()
    openscad_bin = shutil.which("openscad")
    cadquery_spec = importlib.util.find_spec("cadquery")

    if norm_engine == "auto":
        looks_python = "import cadquery" in source or "cq." in source
        if looks_python and cadquery_spec is not None:
            chosen = "cadquery"
        elif openscad_bin:
            chosen = "openscad"
        elif cadquery_spec is not None:
            chosen = "cadquery"
        else:
            return {
                "status": "unavailable",
                "missing_binary": "openscad",
                "install_hint": f"{_OPTIONAL_BINARY_HINTS['openscad']} Or: pip install cadquery",
            }
    elif norm_engine == "openscad":
        if not openscad_bin:
            return {
                "status": "unavailable",
                "missing_binary": "openscad",
                "install_hint": _OPTIONAL_BINARY_HINTS["openscad"],
            }
        chosen = "openscad"
    elif norm_engine == "cadquery":
        if cadquery_spec is None:
            return {
                "status": "unavailable",
                "missing_binary": "cadquery",
                "install_hint": "pip install cadquery",
            }
        chosen = "cadquery"
    else:
        return {"status": "error", "error": f"Unsupported CAD engine '{engine}'. Expected openscad, cadquery, or auto."}

    dest_dir.mkdir(parents=True, exist_ok=True)
    stl_path = dest_dir / f"{safe_slug}.stl"
    glb_path = dest_dir / f"{safe_slug}.glb"

    if chosen == "openscad":
        assert openscad_bin is not None
        scad_path = dest_dir / f"{safe_slug}.scad"
        await asyncio.to_thread(scad_path.write_text, source, "utf-8")
        rc, _, err = await _run_exec([openscad_bin, "-o", str(stl_path), str(scad_path)])
        source_path = scad_path
    else:
        py_exe = _resolve_python_executable() or sys.executable
        cq_path = dest_dir / f"{safe_slug}_cq.py"
        wrapper = (
            f"{source}\n\n"
            "import cadquery as _cq\n"
            "_target_obj = locals().get('result') or locals().get('part') or locals().get('model')\n"
            "if _target_obj is None:\n"
            "    raise RuntimeError('CadQuery script must assign `result`, `part`, or `model`.')\n"
            f"_cq.exporters.export(_target_obj, {str(stl_path)!r})\n"
        )
        await asyncio.to_thread(cq_path.write_text, wrapper, "utf-8")
        rc, _, err = await _run_exec([py_exe, str(cq_path)], cwd=dest_dir)
        source_path = cq_path

    if rc != 0 or not stl_path.is_file():
        return {
            "status": "error",
            "engine": chosen,
            "source_path": str(source_path),
            "error": err.strip() or f"{chosen} exited with code {rc}",
        }

    glb_ok = False
    glb_note: str | None = None
    if convert_glb:
        glb_ok, glb_note = await asyncio.to_thread(_convert_stl_to_glb_sync, stl_path, glb_path)

    return {
        "status": "ok",
        "engine": chosen,
        "slug": safe_slug,
        "source_path": str(source_path),
        "stl_path": str(stl_path),
        "glb_path": str(glb_path) if glb_ok else None,
        "output_path": str(glb_path if glb_ok else stl_path),
        "format": "glb" if glb_ok else "stl",
        "trimesh_available": glb_ok,
        "note": glb_note,
    }


# ---------------------------------------------------------------------------
# Game Builder Scaffold (Phaser 3 / Three.js / Babylon.js)
# ---------------------------------------------------------------------------

_GAME_ASSET_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg", ".wav", ".mp3", ".ogg"})


def _collect_and_copy_game_assets_sync(
    media_root: Path,
    assets_dir: Path,
    explicit_files: list[str | Path] | None,
) -> list[str]:
    assets_dir.mkdir(parents=True, exist_ok=True)
    candidates: list[Path] = []
    if explicit_files:
        for item in explicit_files:
            p = Path(item)
            if p.is_file() and p.suffix.lower() in _GAME_ASSET_EXTS:
                candidates.append(p)
    elif media_root.is_dir():
        for sub in (media_root, media_root / "images", media_root / "sprites", media_root / "audio"):
            if sub.is_dir():
                for p in sorted(sub.iterdir()):
                    if p.is_file() and p.suffix.lower() in _GAME_ASSET_EXTS:
                        candidates.append(p)
                        if len(candidates) >= 24:
                            break

    copied: list[str] = []
    seen_names: set[str] = set()
    for src in candidates:
        name = src.name
        if name in seen_names:
            continue
        seen_names.add(name)
        dest = assets_dir / name
        try:
            shutil.copy2(src, dest)
            copied.append(f"assets/{name}")
        except OSError:
            continue
    return copied


def _render_game_template(title: str, engine: str, copied_assets: list[str]) -> tuple[str, str]:
    safe_title = title.replace("<", "&lt;").replace(">", "&gt;")
    if engine == "phaser3":
        html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
  <style>
    html, body {{ margin: 0; padding: 0; background: #0b1220; color: #e2e8f0; font-family: system-ui, sans-serif; height: 100%; overflow: hidden; }}
    #hud {{ position: fixed; top: 12px; left: 12px; z-index: 10; background: rgba(15, 23, 42, 0.78); padding: 8px 12px; border-radius: 8px; font-size: 13px; }}
  </style>
  <script src="https://cdn.jsdelivr.net/npm/phaser@3.80.1/dist/phaser.min.js"></script>
</head>
<body>
  <div id="hud"><strong>{safe_title}</strong> &middot; Arrow keys / WASD to move</div>
  <div id="game-root"></div>
  <script type="module" src="./main.js"></script>
</body>
</html>
"""
        js = f"""const ASSETS = {json.dumps(copied_assets)};

class MainScene extends Phaser.Scene {{
  constructor() {{
    super('main');
    this.score = 0;
  }}

  preload() {{
    const imageAssets = ASSETS.filter((p) => /\\.(png|jpe?g|webp|svg)$/i.test(p));
    if (imageAssets.length > 0) {{
      this.load.image('hero', './' + imageAssets[0]);
    }}
    const audioAssets = ASSETS.filter((p) => /\\.(wav|mp3|ogg)$/i.test(p));
    if (audioAssets.length > 0) {{
      this.load.audio('sfx', './' + audioAssets[0]);
    }}
  }}

  create() {{
    if (!this.textures.exists('hero')) {{
      const g = this.make.graphics({{ x: 0, y: 0, add: false }});
      g.fillStyle(0x4ade80, 1);
      g.fillRoundedRect(0, 0, 48, 48, 10);
      g.generateTexture('hero', 48, 48);
      g.destroy();
    }}
    this.player = this.physics.add.image(400, 300, 'hero');
    this.player.setCollideWorldBounds(true);
    this.player.setDisplaySize(56, 56);
    this.cursors = this.input.keyboard.createCursorKeys();
    this.wasd = this.input.keyboard.addKeys('W,A,S,D');
    this.scoreText = this.add.text(16, 48, 'Score: 0', {{ fontSize: '18px', color: '#86efac' }});
  }}

  update() {{
    const speed = 260;
    let vx = 0;
    let vy = 0;
    if (this.cursors.left.isDown || this.wasd.A.isDown) vx = -speed;
    else if (this.cursors.right.isDown || this.wasd.D.isDown) vx = speed;
    if (this.cursors.up.isDown || this.wasd.W.isDown) vy = -speed;
    else if (this.cursors.down.isDown || this.wasd.S.isDown) vy = speed;
    this.player.setVelocity(vx, vy);
  }}
}}

new Phaser.Game({{
  type: Phaser.AUTO,
  parent: 'game-root',
  width: window.innerWidth,
  height: window.innerHeight,
  backgroundColor: '#0b1220',
  physics: {{ default: 'arcade', arcade: {{ debug: false }} }},
  scene: [MainScene],
}});
"""
        return html, js

    if engine == "threejs":
        html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
  <style>
    html, body {{ margin: 0; padding: 0; background: #090d16; color: #e2e8f0; font-family: system-ui, sans-serif; height: 100%; overflow: hidden; }}
    #hud {{ position: fixed; top: 12px; left: 12px; z-index: 10; background: rgba(15, 23, 42, 0.78); padding: 8px 12px; border-radius: 8px; font-size: 13px; }}
  </style>
</head>
<body>
  <div id="hud"><strong>{safe_title}</strong> &middot; Three.js 3D Starter (WASD / Arrows)</div>
  <script type="module" src="./main.js"></script>
</body>
</html>
"""
        js = f"""import * as THREE from 'https://cdn.jsdelivr.net/npm/three@0.168.0/build/three.module.js';

const ASSETS = {json.dumps(copied_assets)};
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x090d16);

const camera = new THREE.PerspectiveCamera(60, window.innerWidth / window.innerHeight, 0.1, 200);
camera.position.set(0, 4, 8);
camera.lookAt(0, 0, 0);

const renderer = new THREE.WebGLRenderer({{ antialias: true }});
renderer.setSize(window.innerWidth, window.innerHeight);
document.body.appendChild(renderer.domElement);

scene.add(new THREE.AmbientLight(0xffffff, 0.6));
const dirLight = new THREE.DirectionalLight(0xffffff, 1.1);
dirLight.position.set(5, 10, 7);
scene.add(dirLight);

const floor = new THREE.Mesh(
  new THREE.PlaneGeometry(30, 30),
  new THREE.MeshStandardMaterial({{ color: 0x1e293b, roughness: 0.9 }})
);
floor.rotation.x = -Math.PI / 2;
scene.add(floor);

const matOpts = {{ color: 0x4ade80, roughness: 0.4 }};
const imageAsset = ASSETS.find((p) => /\\.(png|jpe?g|webp)$/i.test(p));
if (imageAsset) {{
  matOpts.map = new THREE.TextureLoader().load('./' + imageAsset);
  matOpts.color = 0xffffff;
}}
const player = new THREE.Mesh(new THREE.BoxGeometry(1.2, 1.2, 1.2), new THREE.MeshStandardMaterial(matOpts));
player.position.y = 0.6;
scene.add(player);

const keys = new Set();
window.addEventListener('keydown', (e) => keys.add(e.code));
window.addEventListener('keyup', (e) => keys.delete(e.code));
window.addEventListener('resize', () => {{
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
}});

const clock = new THREE.Clock();
function animate() {{
  requestAnimationFrame(animate);
  const dt = clock.getDelta();
  const speed = 5 * dt;
  if (keys.has('KeyA') || keys.has('ArrowLeft')) player.position.x -= speed;
  if (keys.has('KeyD') || keys.has('ArrowRight')) player.position.x += speed;
  if (keys.has('KeyW') || keys.has('ArrowUp')) player.position.z -= speed;
  if (keys.has('KeyS') || keys.has('ArrowDown')) player.position.z += speed;
  player.rotation.y += 0.8 * dt;
  renderer.render(scene, camera);
}}
animate();
"""
        return html, js

    # babylonjs
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
  <style>
    html, body, #renderCanvas {{ width: 100%; height: 100%; margin: 0; padding: 0; overflow: hidden; background: #090d16; }}
    #hud {{ position: fixed; top: 12px; left: 12px; z-index: 10; background: rgba(15, 23, 42, 0.78); color: #e2e8f0; padding: 8px 12px; border-radius: 8px; font-family: system-ui, sans-serif; font-size: 13px; }}
  </style>
  <script src="https://cdn.babylonjs.com/babylon.js"></script>
</head>
<body>
  <div id="hud"><strong>{safe_title}</strong> &middot; Babylon.js 3D Starter</div>
  <canvas id="renderCanvas"></canvas>
  <script type="module" src="./main.js"></script>
</body>
</html>
"""
    js = f"""const ASSETS = {json.dumps(copied_assets)};
const canvas = document.getElementById('renderCanvas');
const engine = new BABYLON.Engine(canvas, true);

const createScene = () => {{
  const scene = new BABYLON.Scene(engine);
  scene.clearColor = new BABYLON.Color4(0.035, 0.05, 0.09, 1);
  const camera = new BABYLON.ArcRotateCamera('cam', -Math.PI / 2, Math.PI / 3, 10, BABYLON.Vector3.Zero(), scene);
  camera.attachControl(canvas, true);
  new BABYLON.HemisphericLight('hemi', new BABYLON.Vector3(0, 1, 0), scene);

  const ground = BABYLON.MeshBuilder.CreateGround('ground', {{ width: 16, height: 16 }}, scene);
  const groundMat = new BABYLON.StandardMaterial('groundMat', scene);
  groundMat.diffuseColor = new BABYLON.Color3(0.12, 0.16, 0.24);
  ground.material = groundMat;

  const box = BABYLON.MeshBuilder.CreateBox('hero', {{ size: 1.4 }}, scene);
  box.position.y = 0.7;
  const mat = new BABYLON.StandardMaterial('heroMat', scene);
  const imageAsset = ASSETS.find((p) => /\\.(png|jpe?g|webp)$/i.test(p));
  if (imageAsset) {{
    mat.diffuseTexture = new BABYLON.Texture('./' + imageAsset, scene);
  }} else {{
    mat.diffuseColor = new BABYLON.Color3(0.29, 0.87, 0.5);
  }}
  box.material = mat;
  scene.onBeforeRenderObservable.add(() => {{
    box.rotation.y += 0.01;
  }});
  return scene;
}};

const scene = createScene();
engine.runRenderLoop(() => scene.render());
window.addEventListener('resize', () => engine.resize());
"""
    return html, js


async def game_scaffold(
    slug: str,
    title: str,
    *,
    engine: str = "phaser3",
    media_dir: str | Path | None = None,
    sandbox_dir: str | Path | None = None,
    asset_files: list[str | Path] | None = None,
) -> dict[str, Any]:
    """Scaffold a Phaser 3 (2D), Three.js (3D), or Babylon.js (3D) game into ``sandbox/apps/<slug>``."""
    norm_engine = (engine or "phaser3").strip().lower()
    if norm_engine not in {"phaser3", "threejs", "babylonjs"}:
        return {
            "status": "error",
            "error": f"Unsupported game engine '{engine}'. Expected phaser3, threejs, or babylonjs.",
        }

    safe_slug = _sanitize_slug(slug, fallback="frogger-game")
    apps_dir = _resolve_sandbox_apps_dir(sandbox_dir)
    app_dir = apps_dir / safe_slug
    assets_dir = app_dir / "assets"
    media_root = _resolve_media_dir(media_dir)

    copied_assets = await asyncio.to_thread(
        _collect_and_copy_game_assets_sync, media_root, assets_dir, asset_files
    )
    html, js = _render_game_template(title or safe_slug, norm_engine, copied_assets)
    manifest = {"slug": safe_slug, "title": title or safe_slug, "engine": norm_engine, "assets": copied_assets}

    def _write_files() -> None:
        app_dir.mkdir(parents=True, exist_ok=True)
        (app_dir / "index.html").write_text(html, encoding="utf-8")
        (app_dir / "main.js").write_text(js, encoding="utf-8")
        (assets_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    await asyncio.to_thread(_write_files)
    return {
        "status": "created",
        "slug": safe_slug,
        "title": title or safe_slug,
        "engine": norm_engine,
        "directory": str(app_dir),
        "entrypoint": str(app_dir / "index.html"),
        "files": ["index.html", "main.js", "assets/manifest.json"],
        "copied_assets": copied_assets,
    }


# ---------------------------------------------------------------------------
# Native Office Export (.docx / .xlsx / .pptx + optional LibreOffice PDF)
# ---------------------------------------------------------------------------


def _build_office_file_sync(target: Path, fmt: str, content: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    title = str(content.get("title") or target.stem)

    if fmt == "docx":
        import docx

        doc = docx.Document()
        doc.add_heading(title, level=0)
        for sec in content.get("sections", []):
            if isinstance(sec, dict):
                heading = str(sec.get("heading") or "").strip()
                if heading:
                    doc.add_heading(heading, level=int(sec.get("level", 1)))
                body = str(sec.get("body") or "").strip()
                if body:
                    doc.add_paragraph(body)
            elif isinstance(sec, str) and sec.strip():
                doc.add_paragraph(sec.strip())
        for para in content.get("paragraphs", []):
            if str(para).strip():
                doc.add_paragraph(str(para))
        doc.save(str(target))
        return

    if fmt == "xlsx":
        import openpyxl

        wb = openpyxl.Workbook()
        sheets = content.get("sheets")
        if isinstance(sheets, list) and sheets:
            default_ws = wb.active
            for idx, sheet_spec in enumerate(sheets):
                if not isinstance(sheet_spec, dict):
                    continue
                ws = default_ws if idx == 0 else wb.create_sheet()
                assert ws is not None
                ws.title = str(sheet_spec.get("name") or f"Sheet{idx + 1}")[:31]
                headers = sheet_spec.get("headers")
                if isinstance(headers, list) and headers:
                    ws.append([str(h) for h in headers])
                for row in sheet_spec.get("rows", []):
                    if isinstance(row, list):
                        ws.append(row)
        else:
            ws = wb.active
            assert ws is not None
            ws.title = str(content.get("sheet_name") or title)[:31]
            headers = content.get("headers")
            if isinstance(headers, list) and headers:
                ws.append([str(h) for h in headers])
            for row in content.get("rows", []):
                if isinstance(row, list):
                    ws.append(row)
        wb.save(str(target))
        return

    if fmt == "pptx":
        from pptx import Presentation

        prs = Presentation()
        title_layout = prs.slide_layouts[0]
        slide0 = prs.slides.add_slide(title_layout)
        if slide0.shapes.title:
            slide0.shapes.title.text = title
        subtitle = str(content.get("subtitle") or "")
        if subtitle and len(slide0.placeholders) > 1:
            slide0.placeholders[1].text = subtitle

        bullet_layout = prs.slide_layouts[1] if len(prs.slide_layouts) > 1 else prs.slide_layouts[0]
        for slide_spec in content.get("slides", []):
            if not isinstance(slide_spec, dict):
                continue
            slide = prs.slides.add_slide(bullet_layout)
            if slide.shapes.title:
                slide.shapes.title.text = str(slide_spec.get("title") or "")
            bullets = slide_spec.get("bullets") or slide_spec.get("points") or []
            if len(slide.placeholders) > 1 and isinstance(bullets, list):
                tf = slide.placeholders[1].text_frame
                tf.clear()
                for idx, item in enumerate(bullets):
                    p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
                    p.text = str(item)
        prs.save(str(target))
        return

    raise ValueError(f"Unsupported office format: {fmt}")


async def office_export(
    filename: str,
    *,
    fmt: str | None = None,
    content: dict[str, Any] | None = None,
    out_dir: str | Path | None = None,
    convert_pdf: bool = True,
) -> dict[str, Any]:
    """Export native .docx / .xlsx / .pptx files and optionally convert to PDF via LibreOffice."""
    raw_name = Path(str(filename or "document.docx")).name
    inferred = Path(raw_name).suffix.lstrip(".").lower()
    norm_fmt = (fmt or inferred or "docx").strip().lower().lstrip(".")
    pkg_map: dict[str, tuple[str, str]] = {
        "docx": ("docx", "python-docx"),
        "xlsx": ("openpyxl", "openpyxl"),
        "pptx": ("pptx", "python-pptx"),
    }
    if norm_fmt not in pkg_map:
        return {"status": "error", "error": f"Unsupported office format '{norm_fmt}'. Expected docx, xlsx, or pptx."}

    mod_name, pip_name = pkg_map[norm_fmt]
    if importlib.util.find_spec(mod_name) is None:
        return {
            "status": "unavailable",
            "format": norm_fmt,
            "missing_package": pip_name,
            "install_hint": f"pip install {pip_name}",
        }

    dest_dir = Path(out_dir).resolve() if out_dir is not None else (_resolve_media_dir() / "office")
    stem = _sanitize_slug(Path(raw_name).stem, fallback="document")
    native_path = dest_dir / f"{stem}.{norm_fmt}"

    await asyncio.to_thread(_build_office_file_sync, native_path, norm_fmt, content or {})

    libreoffice_bin = shutil.which("libreoffice") or shutil.which("soffice")
    pdf_path: Path | None = None
    pdf_converted = False
    note = ""
    if convert_pdf:
        if not libreoffice_bin:
            note = "libreoffice not installed; returning direct native file download path."
        else:
            rc, _, err = await _run_exec(
                [libreoffice_bin, "--headless", "--convert-to", "pdf", "--outdir", str(dest_dir), str(native_path)]
            )
            candidate_pdf = dest_dir / f"{stem}.pdf"
            if rc == 0 and candidate_pdf.is_file():
                pdf_path = candidate_pdf
                pdf_converted = True
            else:
                note = f"libreoffice PDF conversion failed ({err.strip()}); returning native file path."

    return {
        "status": "ok",
        "format": norm_fmt,
        "file_path": str(native_path),
        "download_path": str(native_path),
        "pdf_path": str(pdf_path) if pdf_path else None,
        "pdf_converted": pdf_converted,
        "libreoffice_available": bool(libreoffice_bin),
        "note": note,
    }


# ---------------------------------------------------------------------------
# Programmatic Motion Graphics (Manim / Remotion)
# ---------------------------------------------------------------------------


def _default_manim_scene_source(params_path: Path) -> str:
    return f"""import json
from pathlib import Path
from manim import *

PARAMS = json.loads(Path({str(params_path)!r}).read_text(encoding="utf-8"))

class FroggerExplainerScene(Scene):
    def construct(self):
        title_txt = str(PARAMS.get("title", "Frogger Explainer"))
        accent = str(PARAMS.get("accent", "#4ade80"))
        speed = max(0.25, float(PARAMS.get("speed", 1.0)))
        title = Text(title_txt, color=accent).scale(0.9)
        self.play(Write(title), run_time=1.2 / speed)
        self.wait(max(0.5, float(PARAMS.get("duration_sec", 4.0)) - 1.5) / speed)
        self.play(FadeOut(title), run_time=0.6 / speed)
"""


async def render_motion_explainer(
    slug: str,
    *,
    engine: str = "manim",
    params: dict[str, Any] | None = None,
    script_source: str | None = None,
    out_format: str = "mp4",
    media_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Render programmatic motion graphics via Manim or Remotion with editable params.json."""
    norm_engine = (engine or "manim").strip().lower()
    if norm_engine not in {"manim", "remotion"}:
        return {"status": "error", "error": f"Unsupported motion engine '{engine}'. Expected manim or remotion."}

    norm_fmt = (out_format or "mp4").strip().lower().lstrip(".")
    if norm_fmt not in {"mp4", "webm"}:
        norm_fmt = "mp4"

    safe_slug = _sanitize_slug(slug, fallback="explainer")
    motion_root = _resolve_media_dir(media_dir) / "motion"
    project_dir = motion_root / safe_slug
    project_dir.mkdir(parents=True, exist_ok=True)
    params_path = project_dir / "params.json"

    existing_params: dict[str, Any] = {}
    if params_path.is_file():
        try:
            loaded = json.loads(params_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing_params = loaded
        except Exception:
            existing_params = {}

    merged_params: dict[str, Any] = {
        "title": safe_slug.replace("-", " ").title(),
        "accent": "#4ade80",
        "fps": 30,
        "duration_sec": 6.0,
        "speed": 1.0,
        **existing_params,
        **(params or {}),
    }
    await asyncio.to_thread(params_path.write_text, json.dumps(merged_params, indent=2), "utf-8")

    out_file = motion_root / f"{safe_slug}.{norm_fmt}"

    if norm_engine == "manim":
        manim_bin = shutil.which("manim")
        manim_mod = importlib.util.find_spec("manim") is not None
        if not manim_bin and not manim_mod:
            return {
                "status": "unavailable",
                "engine": "manim",
                "missing_binary": "manim",
                "params_path": str(params_path),
                "params": merged_params,
                "install_hint": _OPTIONAL_BINARY_HINTS["manim"],
            }
        scene_path = project_dir / "scene.py"
        if script_source or not scene_path.is_file():
            src = script_source or _default_manim_scene_source(params_path)
            await asyncio.to_thread(scene_path.write_text, src, "utf-8")

        base_cmd = [manim_bin] if manim_bin else [sys.executable, "-m", "manim"]
        cmd = [
            *base_cmd,
            "-ql",
            f"--format={norm_fmt}",
            "--fps",
            str(int(merged_params.get("fps", 30))),
            "--media_dir",
            str(project_dir / "render_out"),
            "-o",
            f"{safe_slug}.{norm_fmt}",
            str(scene_path),
            "FroggerExplainerScene",
        ]
        rc, _, err = await _run_exec(cmd, cwd=project_dir, timeout=300.0)
        if rc != 0:
            return {
                "status": "error",
                "engine": "manim",
                "params_path": str(params_path),
                "error": err.strip() or f"manim exited with {rc}",
            }
        rendered = list((project_dir / "render_out").rglob(f"{safe_slug}.{norm_fmt}"))
        if rendered:
            await asyncio.to_thread(shutil.copy2, rendered[0], out_file)
        return {
            "status": "ok",
            "engine": "manim",
            "output_path": str(out_file),
            "params_path": str(params_path),
            "params": merged_params,
            "format": norm_fmt,
        }

    # remotion
    npx_bin = shutil.which("npx")
    remotion_bin = shutil.which("remotion")
    local_remotion = project_dir / "node_modules" / ".bin" / ("remotion.cmd" if os.name == "nt" else "remotion")
    if not npx_bin or (not remotion_bin and not local_remotion.exists()):
        return {
            "status": "unavailable",
            "engine": "remotion",
            "missing_binary": "remotion",
            "params_path": str(params_path),
            "params": merged_params,
            "install_hint": _OPTIONAL_BINARY_HINTS["remotion"],
        }

    comp_id = str(merged_params.get("composition", "Main"))
    cmd = [
        npx_bin,
        "--no-install",
        "remotion",
        "render",
        comp_id,
        str(out_file),
        f"--props={params_path}",
    ]
    if norm_fmt == "webm":
        cmd.extend(["--codec=vp8"])
    rc, _, err = await _run_exec(cmd, cwd=project_dir, timeout=300.0)
    if rc != 0:
        return {
            "status": "error",
            "engine": "remotion",
            "params_path": str(params_path),
            "error": err.strip() or f"remotion render exited with {rc}",
        }
    return {
        "status": "ok",
        "engine": "remotion",
        "output_path": str(out_file),
        "params_path": str(params_path),
        "params": merged_params,
        "format": norm_fmt,
    }
