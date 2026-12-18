import argparse
import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Callable, NoReturn

import httpx

from frogger_backend import __version__ as _APP_VERSION
from frogger_backend.core.config import get_config
from frogger_backend.core.events import EventBus
from frogger_backend.core.logging import get_logger
from frogger_backend.core.system_advisor import analyze_host_models

logger = get_logger("frogger.ota")


class GitHubAndModelOtaUpdater:
    """
    1. Auto-downloads host-matched manifest models on initial launch.
    2. Polls GitHub for OS/WebApp commits or newer model manifests.
    3. Executes atomic multi-file model downloads with HF gating, min_bytes, and RAM/disk gate checks.
    """

    def __init__(
        self,
        repo_dir: Path,
        manifest_path: Path,
        event_bus: EventBus,
        github_repo: str = "FroggerGR/Frogger01",
        branch: str = "main",
        models_dir: Path | None = None,
        hf_token_provider: Callable[[], str | None] | None = None,
    ) -> None:
        self.repo_dir = repo_dir
        self.manifest_path = manifest_path
        self.events = event_bus
        self.github_repo = github_repo
        self.branch = branch
        self.models_dir = models_dir or get_config().models_dir
        self.hf_token_provider = hf_token_provider
        self._active_downloads: set[str] = set()
        self.update_status: dict[str, Any] = {
            "os_update_available": False,
            "model_update_available": False,
            "latest_commit": None,
            "updated_models": [],
        }

    def load_manifest(self) -> dict[str, Any]:
        if self.manifest_path.is_file():
            return json.loads(self.manifest_path.read_text(encoding="utf-8"))
        local_fallback = Path(__file__).resolve().parents[3] / "config" / "models_manifest.json"
        if local_fallback.is_file():
            return json.loads(local_fallback.read_text(encoding="utf-8"))
        return {"models": []}

    def _resolve_target_dir(self, raw_target_dir: str) -> Path:
        """Map Linux appliance /data/models/* manifest paths to cross-platform models_dir on desktop."""
        norm = str(raw_target_dir or "").replace("\\", "/")
        prefix = "/data/models/"
        if norm.startswith(prefix) and not Path("/data/models").is_dir():
            rel = norm[len(prefix) :].strip("/")
            return self.models_dir / rel if rel else self.models_dir
        if norm == "/data/models" and not Path("/data/models").is_dir():
            return self.models_dir
        return Path(raw_target_dir)

    def _resolve_hf_token(self, hf_token: str | None = None) -> str | None:
        if hf_token and hf_token.strip():
            return hf_token.strip()
        if self.hf_token_provider is not None:
            try:
                provided = self.hf_token_provider()
                if provided and provided.strip():
                    return provided.strip()
            except Exception:
                pass
        for env_name in ("HF_TOKEN", "HUGGINGFACE_HUB_TOKEN"):
            val = os.environ.get(env_name, "").strip()
            if val:
                return val
        return None

    @staticmethod
    def _hf_auth_headers(url: str, token: str | None) -> dict[str, str]:
        if token and "huggingface.co" in url.lower():
            return {"Authorization": f"Bearer {token}"}
        return {}

    @staticmethod
    def _raise_hf_gated_error(model_id: str, hf_repo: str, status_code: int, has_token: bool) -> NoReturn:
        repo_hint = f"https://huggingface.co/{hf_repo}" if hf_repo else "HuggingFace"
        if has_token:
            msg = (
                f"hf_gated access denied (HTTP {status_code}) for '{model_id}' ({repo_hint}). "
                "Your HF token was rejected or you have not accepted the model license terms on HuggingFace."
            )
        else:
            msg = (
                f"hf_gated model '{model_id}' ({repo_hint}) returned HTTP {status_code}. "
                "Accept the model license on HuggingFace and provide an hf_token (or set HF_TOKEN)."
            )
        raise PermissionError(msg)

    @staticmethod
    def _entry_min_bytes(entry: dict[str, Any], default_bytes: int = 1024 * 1024) -> int:
        raw = entry.get("min_bytes")
        if raw is not None:
            try:
                return max(1, int(raw))
            except (TypeError, ValueError):
                pass
        return default_bytes

    def _collect_companion_entries(self, entry: dict[str, Any]) -> list[dict[str, Any]]:
        """Normalize paired_assets and companion_files into downloadable asset dicts."""
        model_id = str(entry.get("id") or "")
        parent_repo = str(entry.get("hf_repo") or "").strip()
        parent_dir = str(entry.get("target_dir") or "/data/models")
        companions: list[dict[str, Any]] = []

        raw_list: list[Any] = []
        for key in ("paired_assets", "companion_files"):
            val = entry.get(key)
            if isinstance(val, list):
                raw_list.extend(val)

        for item in raw_list:
            if isinstance(item, str):
                fname = item.strip()
                if not fname:
                    continue
                url = f"https://huggingface.co/{parent_repo}/resolve/main/{fname}" if parent_repo else ""
                companions.append(
                    {
                        "id": f"{model_id}:{fname}",
                        "filename": fname,
                        "hf_repo": parent_repo,
                        "target_dir": parent_dir,
                        "url": url,
                        "required": True,
                    }
                )
            elif isinstance(item, dict):
                fname = str(item.get("filename") or "").strip()
                if not fname:
                    continue
                repo = str(item.get("hf_repo") or parent_repo).strip()
                url = str(item.get("url") or "").strip()
                if not url and repo:
                    url = f"https://huggingface.co/{repo}"
                companions.append(
                    {
                        **item,
                        "id": str(item.get("id") or f"{model_id}:{fname}"),
                        "filename": fname,
                        "hf_repo": repo,
                        "target_dir": str(item.get("target_dir") or parent_dir),
                        "url": url,
                        "required": bool(item.get("required", True)),
                    }
                )
        return companions

    def resolve_model_path(self, role_id: str) -> Path:
        """Dynamically resolves the current model path for a role across desktop & SBC."""
        for m in self.load_manifest().get("models", []):
            if m["id"] == role_id or m.get("role") == role_id:
                return self._resolve_target_dir(m["target_dir"]) / m["filename"]
        raise KeyError(f"No model configured for role/id: {role_id}")

    def get_inventory(self) -> list[dict[str, Any]]:
        items = []
        for m in self.load_manifest().get("models", []):
            target_dir = self._resolve_target_dir(m["target_dir"])
            dest = target_dir / m["filename"]
            min_bytes = self._entry_min_bytes(m, default_bytes=1024 * 1024)
            primary_size = dest.stat().st_size if dest.exists() else 0
            primary_ok = dest.exists() and primary_size >= min_bytes

            companions = self._collect_companion_entries(m)
            missing_companions: list[str] = []
            for comp in companions:
                c_dir = self._resolve_target_dir(str(comp["target_dir"]))
                c_dest = c_dir / str(comp["filename"])
                default_comp_min = 1 if str(comp["filename"]).lower().endswith((".txt", ".json", ".yaml")) else 50000
                c_min = self._entry_min_bytes(comp, default_bytes=default_comp_min)
                c_ok = c_dest.exists() and c_dest.stat().st_size >= c_min
                if comp.get("required", True) and not c_ok:
                    missing_companions.append(str(comp["filename"]))

            items.append(
                {
                    **m,
                    "resolved_target_dir": str(target_dir),
                    "installed": primary_ok and not missing_companions,
                    "size_bytes": primary_size,
                    "missing_paired_assets": missing_companions,
                    "paired_assets_installed": not missing_companions,
                    "downloading": m["id"] in self._active_downloads,
                }
            )
        return items

    @staticmethod
    def _is_direct_artifact_url(url: str) -> bool:
        clean = str(url or "").strip().lower()
        if not (clean.startswith("http://") or clean.startswith("https://")):
            return False
        if "/resolve/" in clean:
            return True
        path_only = clean.split("?", 1)[0]
        return path_only.endswith((".gguf", ".onnx", ".bin", ".safetensors", ".tar.gz", ".zip", ".txt", ".json"))

    @staticmethod
    def _extract_hf_repo(entry: dict[str, Any]) -> str:
        hf_repo = str(entry.get("hf_repo") or "").strip().strip("/")
        if hf_repo and "/" in hf_repo:
            return hf_repo
        url = str(entry.get("url") or "").strip()
        prefix = "https://huggingface.co/"
        if url.startswith(prefix):
            parts = [p for p in url[len(prefix) :].split("/") if p]
            if len(parts) >= 2:
                return f"{parts[0]}/{parts[1]}"
        return ""

    async def resolve_download_url(
        self,
        entry: dict[str, Any],
        *,
        hf_token: str | None = None,
    ) -> str:
        """Return a direct artifact download URL, resolving HuggingFace repo catalogs when needed."""
        model_id = str(entry.get("id") or "")
        url = str(entry.get("url") or "").strip()
        if self._is_direct_artifact_url(url):
            return url

        hf_repo = self._extract_hf_repo(entry)
        filename = str(entry.get("filename") or "").strip()
        if not hf_repo or not filename:
            hint = hf_repo or url or model_id
            raise ValueError(
                f"Model '{model_id}' has no direct download URL or HuggingFace repo/filename ({hint})."
            )

        token = self._resolve_hf_token(hf_token)
        api_url = f"https://huggingface.co/api/models/{hf_repo}"
        headers = self._hf_auth_headers(api_url, token)

        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
                resp = await client.get(api_url, headers=headers)
                if resp.status_code in (401, 403):
                    self._raise_hf_gated_error(model_id, hf_repo, resp.status_code, bool(token))
                if resp.status_code == 200:
                    siblings = resp.json().get("siblings") or []
                    files = [str(s.get("rfilename") or "") for s in siblings if s.get("rfilename")]
                    if filename in files:
                        return f"https://huggingface.co/{hf_repo}/resolve/main/{filename}"

                    is_mmproj = entry.get("kind") == "mmproj" or "mmproj" in filename.lower()
                    if is_mmproj:
                        mmprojs = [f for f in files if "mmproj" in f.lower() and f.lower().endswith(".gguf")]
                        if mmprojs:
                            return f"https://huggingface.co/{hf_repo}/resolve/main/{mmprojs[0]}"

                    quant_hint = str(entry.get("quant") or "").split()[0].upper()
                    ggufs = [f for f in files if f.lower().endswith(".gguf") and "mmproj" not in f.lower()]
                    if quant_hint:
                        for f in ggufs:
                            if quant_hint in f.upper():
                                return f"https://huggingface.co/{hf_repo}/resolve/main/{f}"
                    for pref in ("Q4_K_M", "Q4_0", "Q3_K_M", "Q4_K_S"):
                        for f in ggufs:
                            if pref in f.upper():
                                return f"https://huggingface.co/{hf_repo}/resolve/main/{f}"
                    if ggufs:
                        return f"https://huggingface.co/{hf_repo}/resolve/main/{ggufs[0]}"

                    ext = Path(filename).suffix.lower()
                    if ext in (".safetensors", ".onnx", ".bin"):
                        matches = [f for f in files if f.lower().endswith(ext)]
                        if matches:
                            return f"https://huggingface.co/{hf_repo}/resolve/main/{matches[0]}"
        except PermissionError:
            raise
        except Exception as exc:
            logger.debug("HuggingFace API lookup failed for %s: %s", hf_repo, exc)

        return f"https://huggingface.co/{hf_repo}/resolve/main/{filename}"

    async def _stream_to_part(
        self,
        *,
        client: httpx.AsyncClient,
        url: str,
        part_path: Path,
        model_id: str,
        display_name: str,
        hf_repo: str,
        token: str | None,
        min_bytes: int,
    ) -> None:
        part_path.parent.mkdir(parents=True, exist_ok=True)
        existing = part_path.stat().st_size if part_path.exists() else 0
        headers: dict[str, str] = self._hf_auth_headers(url, token)
        if existing > 0:
            headers["Range"] = f"bytes={existing}-"

        async with client.stream("GET", url, headers=headers) as resp:
            if resp.status_code in (401, 403):
                part_path.unlink(missing_ok=True)
                self._raise_hf_gated_error(model_id, hf_repo, resp.status_code, bool(token))
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", 0)) + existing
            downloaded = existing if resp.status_code == 206 else 0
            mode = "ab" if resp.status_code == 206 else "wb"

            with part_path.open(mode) as fh:
                last_emit = 0
                async for chunk in resp.aiter_bytes(chunk_size=1024 * 1024):
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if downloaded - last_emit >= 8 * 1024 * 1024:
                        last_emit = downloaded
                        pct = round((downloaded / total) * 100, 1) if total else 0.0
                        await self.events.publish(
                            "ota_progress",
                            {
                                "model_id": model_id,
                                "name": display_name,
                                "percent": pct,
                                "status": "downloading",
                            },
                        )

        actual_size = part_path.stat().st_size if part_path.exists() else 0
        if actual_size < min_bytes:
            part_path.unlink(missing_ok=True)
            raise ValueError(
                f"Downloaded artifact '{part_path.stem}' is too small ({actual_size} bytes < min_bytes={min_bytes})."
            )

    async def download_model(
        self,
        entry: dict[str, Any],
        *,
        resolve_repo: bool = False,
        hf_token: str | None = None,
        check_gate: bool = True,
        advanced_override: bool = False,
    ) -> Path:
        model_id = str(entry["id"])
        target_dir = self._resolve_target_dir(entry["target_dir"])
        final_path = target_dir / entry["filename"]
        token = self._resolve_hf_token(hf_token)

        if resolve_repo:
            url = await self.resolve_download_url(entry, hf_token=token)
        else:
            url = str(entry.get("url") or "").strip()
            if not self._is_direct_artifact_url(url):
                hint = entry.get("hf_repo") or url or model_id
                raise ValueError(
                    f"Model '{model_id}' uses repo catalog link ({hint}); select a quant or direct GGUF URL to download."
                )

        if check_gate and not advanced_override:
            advisor = analyze_host_models(
                [entry],
                profile="auto",
                models_dir=self.models_dir,
                advanced_override=False,
            )
            scored = advisor.get("scored_models") or []
            if scored and (scored[0].get("gate_status") == "red" or scored[0].get("download_locked")):
                reason = str(scored[0].get("gate_reason") or "Blocked by host memory/disk red gate.")
                await self.events.publish(
                    "ota_progress",
                    {
                        "model_id": model_id,
                        "name": entry.get("name", model_id),
                        "percent": 0.0,
                        "status": "error",
                        "download_locked": True,
                        "gate_status": "red",
                        "error": reason,
                    },
                )
                raise PermissionError(
                    f"Download locked by red gate for '{model_id}': {reason} Pass advanced_override=True to override."
                )

        companions = self._collect_companion_entries(entry)
        staged_downloads: list[tuple[str, Path, Path, str, int, bool]] = [
            (
                url,
                target_dir / f"{entry['filename']}.part",
                final_path,
                self._extract_hf_repo(entry),
                self._entry_min_bytes(entry, default_bytes=1),
                True,
            )
        ]

        for comp in companions:
            c_dir = self._resolve_target_dir(str(comp["target_dir"]))
            c_dest = c_dir / str(comp["filename"])
            c_part = c_dir / f"{comp['filename']}.part"
            if resolve_repo or not self._is_direct_artifact_url(str(comp.get("url") or "")):
                c_url = await self.resolve_download_url(comp, hf_token=token)
            else:
                c_url = str(comp["url"]).strip()
            c_min = self._entry_min_bytes(comp, default_bytes=1)
            staged_downloads.append(
                (
                    c_url,
                    c_part,
                    c_dest,
                    self._extract_hf_repo(comp),
                    c_min,
                    bool(comp.get("required", True)),
                )
            )

        if model_id in self._active_downloads:
            return final_path

        self._active_downloads.add(model_id)
        committed_pairs: list[tuple[Path, Path]] = []
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            async with httpx.AsyncClient(follow_redirects=True, timeout=None) as client:
                for item_url, part_path, dest_path, item_repo, min_b, required in staged_downloads:
                    try:
                        await self._stream_to_part(
                            client=client,
                            url=item_url,
                            part_path=part_path,
                            model_id=model_id,
                            display_name=str(entry.get("name", model_id)),
                            hf_repo=item_repo,
                            token=token,
                            min_bytes=min_b,
                        )
                        committed_pairs.append((part_path, dest_path))
                    except Exception:
                        if required:
                            raise

            # Atomic promotion: commit primary + paired assets only after all required downloads succeed.
            for part_path, dest_path in committed_pairs:
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                part_path.replace(dest_path)

            if "role" in entry:
                active_dir = self.models_dir / "active"
                active_dir.mkdir(parents=True, exist_ok=True)
                link = active_dir / f"{entry['role']}.bin"
                try:
                    link.unlink(missing_ok=True)
                    link.symlink_to(final_path)
                except OSError:
                    # Windows without Developer Mode blocks symlinks; record pointer JSON instead.
                    pass
                pointer = active_dir / f"{entry['role']}.json"
                pointer.write_text(
                    json.dumps({"role": entry["role"], "model_id": model_id, "path": str(final_path)}),
                    encoding="utf-8",
                )

            await self.events.publish(
                "ota_progress",
                {"model_id": model_id, "name": entry.get("name", model_id), "percent": 100.0, "status": "completed"},
            )
            return final_path
        except Exception as exc:
            err_payload: dict[str, Any] = {
                "model_id": model_id,
                "name": entry.get("name", model_id),
                "percent": 0.0,
                "status": "error",
                "error": str(exc),
            }
            if "hf_gated" in str(exc):
                err_payload["hf_gated"] = True
            await self.events.publish("ota_progress", err_payload)
            raise
        finally:
            self._active_downloads.discard(model_id)

    def select_auto_download_models(self) -> list[dict[str, Any]]:
        """Select the host's best-fit LLM plus core voice models; leave gated/heavy/optional models out."""
        inventory = self.get_inventory()
        advisor = analyze_host_models(inventory, profile="auto", models_dir=self.models_dir)
        hw = advisor.get("hardware", {})
        storage_free_gb = float(hw.get("storage_free_gb") or 0.0)
        scored_by_id = {str(m.get("id")): m for m in (advisor.get("scored_models") or []) if m.get("id")}

        selected: list[dict[str, Any]] = []
        selected_ids: set[str] = set()

        best_llm = (advisor.get("recommendations") or {}).get("best_overall")
        if best_llm and best_llm.get("fit_tier") != "too_large" and not best_llm.get("download_locked"):
            best_entry = next((m for m in inventory if m.get("id") == best_llm.get("id")), None)
            if best_entry and not best_entry.get("installed") and not best_entry.get("hf_gated"):
                est_gb = float(best_entry.get("est_ram_gb") or 0.0)
                if storage_free_gb <= 0.0 or storage_free_gb >= est_gb + 2.0:
                    selected.append(best_entry)
                    selected_ids.add(str(best_entry["id"]))

        # Include lightweight core voice (STT/TTS) models when direct URLs and disk space are available.
        for item in inventory:
            item_id = str(item.get("id") or "")
            if item_id in selected_ids or item.get("installed") or item.get("optional") or item.get("hf_gated"):
                continue
            scored = scored_by_id.get(item_id, {})
            if scored.get("download_locked"):
                continue
            if item.get("role") in ("stt", "tts") and self._is_direct_artifact_url(str(item.get("url") or "")):
                est_gb = float(item.get("est_ram_gb") or 0.0)
                if storage_free_gb <= 0.0 or storage_free_gb >= est_gb + 1.0:
                    selected.append(item)
                    selected_ids.add(item_id)

        return selected

    async def ensure_llama_server_binary(self, bin_dir: Path) -> Path | None:
        """Return local llama-server path, downloading the OS-native llama.cpp release if missing."""
        exe_name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
        for cand in [bin_dir / exe_name, Path(shutil.which(exe_name) or "")]:
            if cand and str(cand) != "." and cand.is_file():
                return cand

        bin_dir.mkdir(parents=True, exist_ok=True)
        arch = platform.machine().lower()
        if sys.platform == "win32":
            hw = analyze_host_models([], profile="auto", models_dir=self.models_dir).get("hardware", {})
            vram_gb = float(hw.get("vram_gb") or 0.0)
            patterns = (
                ["bin-win-cpu-x64.zip"]
                if vram_gb < 2.0
                else ["bin-win-vulkan-x64.zip", "bin-win-cpu-x64.zip"]
            )
        elif sys.platform == "darwin":
            is_arm = "arm" in arch or "aarch64" in arch
            patterns = (
                ["bin-macos-arm64.tar.gz", "bin-macos-arm64.zip"]
                if is_arm
                else ["bin-macos-x64.tar.gz", "bin-macos-x64.zip"]
            )
        else:
            patterns = ["bin-ubuntu-vulkan-x64.tar.gz", "bin-ubuntu-x64.tar.gz"]

        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=30.0,
                headers={"User-Agent": "Frogger-Runtime-Installer"},
            ) as client:
                rel_resp = await client.get("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=5")
                rel_resp.raise_for_status()
                releases = rel_resp.json() or []
                asset = None
                for rel in releases:
                    assets = rel.get("assets") or []
                    for pat in patterns:
                        asset = next(
                            (a for a in assets if str(a.get("name") or "").lower().endswith(pat)),
                            None,
                        )
                        if asset:
                            break
                    if asset:
                        break
                if not asset or not asset.get("browser_download_url"):
                    return None

                await self.events.publish(
                    "ota_progress",
                    {"model_id": "llama-server", "name": "llama-server runtime", "percent": 10.0, "status": "downloading"},
                )
                tmp_archive = Path(tempfile.gettempdir()) / str(asset["name"])
                async with client.stream("GET", str(asset["browser_download_url"]), timeout=None) as dl:
                    dl.raise_for_status()
                    with tmp_archive.open("wb") as fh:
                        async for chunk in dl.aiter_bytes(chunk_size=1024 * 1024):
                            fh.write(chunk)

                if tmp_archive.name.lower().endswith(".zip"):
                    with zipfile.ZipFile(tmp_archive, "r") as zf:
                        zf.extractall(bin_dir)
                else:
                    with tarfile.open(tmp_archive, "r:*") as tf:
                        tf.extractall(bin_dir)

                found = next(bin_dir.rglob(exe_name), None)
                if found and found.parent != bin_dir:
                    for item in found.parent.iterdir():
                        dest = bin_dir / item.name
                        if item.is_file() and not dest.exists():
                            shutil.copy2(item, dest)
                    found = bin_dir / exe_name
                if found and found.is_file():
                    if sys.platform != "win32":
                        found.chmod(0o755)
                    await self.events.publish(
                        "ota_progress",
                        {"model_id": "llama-server", "name": "llama-server runtime", "percent": 100.0, "status": "completed"},
                    )
                    return found
        except Exception as exc:
            logger.warning("Automatic llama-server download failed: %s", exc)
        return None

    async def initial_boot_sync(
        self,
        *,
        on_model_ready: Callable[[dict[str, Any]], None] | None = None,
    ) -> list[str]:
        """Automatically download the best-fit model(s) for this host on initial launch."""
        downloaded: list[str] = []
        for item in self.select_auto_download_models():
            try:
                await self.download_model(item, resolve_repo=True)
                downloaded.append(str(item["id"]))
                if on_model_ready is not None:
                    on_model_ready(item)
            except Exception as exc:
                logger.warning("Auto-download skipped/failed for %s: %s", item.get("id"), exc)
        return downloaded

    async def check_github_updates(self) -> dict[str, Any]:
        """Checks GitHub releases, HEAD commit, and remote models_manifest.json for newer versions."""
        if self.github_repo.startswith("OWNER_PENDING/"):
            return self.update_status

        local_sha = ""
        if (self.repo_dir / ".git").exists():
            try:
                local_sha = subprocess.check_output(
                    ["git", "-C", str(self.repo_dir), "rev-parse", "HEAD"], text=True
                ).strip()
            except Exception:
                local_sha = ""

        local_manifest = self.load_manifest()
        local_manifest_ver = str(local_manifest.get("manifest_version") or "").strip()

        async with httpx.AsyncClient(
            timeout=15.0,
            headers={"User-Agent": "Frogger-OTA-Updater"},
        ) as client:
            if local_sha:
                commit_resp = await client.get(
                    f"https://api.github.com/repos/{self.github_repo}/commits/{self.branch}"
                )
                if commit_resp.status_code == 200:
                    remote_sha = commit_resp.json().get("sha", "")
                    self.update_status["latest_commit"] = remote_sha[:7]
                    self.update_status["os_update_available"] = bool(
                        remote_sha and local_sha and remote_sha != local_sha
                    )

            rel_resp = await client.get(
                f"https://api.github.com/repos/{self.github_repo}/releases?per_page=1"
            )
            if rel_resp.status_code == 200:
                releases = rel_resp.json() or []
                if isinstance(releases, list) and releases:
                    rel = releases[0]
                    tag = str(rel.get("tag_name") or "").lstrip("v").strip()
                    self.update_status["latest_release"] = rel.get("tag_name")
                    self.update_status["release_url"] = rel.get("html_url")
                    self.update_status["release_assets"] = [
                        {
                            "name": a.get("name"),
                            "url": a.get("browser_download_url"),
                        }
                        for a in (rel.get("assets") or [])
                    ]
                    if tag and tag != _APP_VERSION.lstrip("v").strip() and not local_sha:
                        self.update_status["os_update_available"] = True

            manifest_url = (
                f"https://raw.githubusercontent.com/{self.github_repo}/{self.branch}"
                "/backend/config/models_manifest.json"
            )
            m_resp = await client.get(manifest_url)
            if m_resp.status_code == 200:
                remote_manifest = m_resp.json()
                remote_ver = str(remote_manifest.get("manifest_version") or "").strip()
                if remote_ver and remote_ver != local_manifest_ver:
                    self.update_status["updated_models"] = [f"Manifest v{remote_ver}"]
                    self.update_status["model_update_available"] = True
                else:
                    self.update_status["updated_models"] = []
                    self.update_status["model_update_available"] = False

        if self.update_status["os_update_available"] or self.update_status["model_update_available"]:
            await self.events.publish("system_update_available", self.update_status)
        return self.update_status

    async def apply_full_update(self) -> None:
        """Pulls latest GitHub repo code (or launches latest desktop installer) and syncs host model."""
        if (self.repo_dir / ".git").exists():
            subprocess.run(
                ["git", "-C", str(self.repo_dir), "pull", "--ff-only", "origin", self.branch],
                check=True,
            )
        else:
            assets = self.update_status.get("release_assets") or []
            pattern = (
                "setup.exe" if sys.platform == "win32" else ".dmg" if sys.platform == "darwin" else ".AppImage"
            )
            match = next(
                (a for a in assets if str(a.get("name") or "").lower().endswith(pattern.lower())),
                None,
            )
            if match and match.get("url"):
                dl_path = Path(tempfile.gettempdir()) / str(match["name"])
                async with httpx.AsyncClient(follow_redirects=True, timeout=None) as client:
                    async with client.stream("GET", str(match["url"])) as resp:
                        resp.raise_for_status()
                        with dl_path.open("wb") as fh:
                            async for chunk in resp.aiter_bytes(chunk_size=1024 * 1024):
                                fh.write(chunk)
                if sys.platform == "win32":
                    subprocess.Popen([str(dl_path)])
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", str(dl_path)])

        await self.initial_boot_sync()

        self.update_status["os_update_available"] = False
        self.update_status["model_update_available"] = False
        await self.events.publish("system_update_completed", {"status": "restarting"})
        if sys.platform == "linux" and shutil.which("systemctl"):
            subprocess.Popen(["systemctl", "restart", "frogger-llama.service", "frogger-api.service"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--initial-sync", action="store_true")
    args = parser.parse_args()
    if args.initial_sync:
        updater = GitHubAndModelOtaUpdater(
            repo_dir=Path("/opt/frogger-1"),
            manifest_path=Path("/opt/frogger-1/backend/config/models_manifest.json"),
            event_bus=EventBus(),
        )
        asyncio.run(updater.initial_boot_sync())
