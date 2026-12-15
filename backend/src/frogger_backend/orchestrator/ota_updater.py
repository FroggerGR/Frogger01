import argparse
import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import httpx

from frogger_backend.core.config import get_config
from frogger_backend.core.events import EventBus
from frogger_backend.core.logging import get_logger
from frogger_backend.core.system_advisor import analyze_host_models

logger = get_logger("frogger.ota")


class GitHubAndModelOtaUpdater:
    """
    1. Auto-downloads all manifest models on initial launch.
    2. Polls your GitHub repo for OS/WebApp commits or newer model manifests.
    3. Emits top-banner update notifications & executes 1-click OS + Model upgrades.
    """

    def __init__(
        self,
        repo_dir: Path,
        manifest_path: Path,
        event_bus: EventBus,
        # Configure your GitHub "username/repo" to enable remote OTA release/model checks.
        github_repo: str = "OWNER_PENDING/frogger-1",
        branch: str = "main",
        models_dir: Path | None = None,
    ) -> None:
        self.repo_dir = repo_dir
        self.manifest_path = manifest_path
        self.events = event_bus
        self.github_repo = github_repo
        self.branch = branch
        self.models_dir = models_dir or get_config().models_dir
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
            items.append({
                **m,
                "resolved_target_dir": str(target_dir),
                "installed": dest.exists() and dest.stat().st_size > 1024 * 1024,
                "size_bytes": dest.stat().st_size if dest.exists() else 0,
                "downloading": m["id"] in self._active_downloads,
            })
        return items

    @staticmethod
    def _is_direct_artifact_url(url: str) -> bool:
        clean = str(url or "").strip().lower()
        if not (clean.startswith("http://") or clean.startswith("https://")):
            return False
        if "/resolve/" in clean:
            return True
        path_only = clean.split("?", 1)[0]
        return path_only.endswith((".gguf", ".onnx", ".bin", ".safetensors", ".tar.gz", ".zip"))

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

    async def resolve_download_url(self, entry: dict[str, Any]) -> str:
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

        # Query HuggingFace API to verify exact filename or locate the matching quant GGUF.
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
                resp = await client.get(f"https://huggingface.co/api/models/{hf_repo}")
                if resp.status_code == 200:
                    siblings = resp.json().get("siblings") or []
                    files = [str(s.get("rfilename") or "") for s in siblings if s.get("rfilename")]
                    if filename in files:
                        return f"https://huggingface.co/{hf_repo}/resolve/main/{filename}"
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
        except Exception as exc:
            logger.debug("HuggingFace API lookup failed for %s: %s", hf_repo, exc)

        return f"https://huggingface.co/{hf_repo}/resolve/main/{filename}"

    async def download_model(self, entry: dict[str, Any], *, resolve_repo: bool = False) -> Path:
        model_id = entry["id"]
        target_dir = self._resolve_target_dir(entry["target_dir"])
        final_path = target_dir / entry["filename"]
        if resolve_repo:
            url = await self.resolve_download_url(entry)
        else:
            url = str(entry.get("url") or "").strip()
            if not self._is_direct_artifact_url(url):
                hint = entry.get("hf_repo") or url or model_id
                raise ValueError(
                    f"Model '{model_id}' uses repo catalog link ({hint}); select a quant or direct GGUF URL to download."
                )

        target_dir.mkdir(parents=True, exist_ok=True)
        part_path = target_dir / f"{entry['filename']}.part"

        if model_id in self._active_downloads:
            return final_path

        self._active_downloads.add(model_id)
        try:
            existing = part_path.stat().st_size if part_path.exists() else 0
            headers = {"Range": f"bytes={existing}-"} if existing > 0 else {}

            async with httpx.AsyncClient(follow_redirects=True, timeout=None) as client:
                async with client.stream("GET", url, headers=headers) as resp:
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
                                        "name": entry.get("name", model_id),
                                        "percent": pct,
                                        "status": "downloading",
                                    },
                                )

            part_path.replace(final_path)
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
            await self.events.publish(
                "ota_progress",
                {
                    "model_id": model_id,
                    "name": entry.get("name", model_id),
                    "percent": 0.0,
                    "status": "error",
                    "error": str(exc),
                },
            )
            raise
        finally:
            self._active_downloads.discard(model_id)

    def select_auto_download_models(self) -> list[dict[str, Any]]:
        """Select the host's best-fit LLM plus core voice models; leave others optional."""
        inventory = self.get_inventory()
        advisor = analyze_host_models(inventory, profile="auto", models_dir=self.models_dir)
        hw = advisor.get("hardware", {})
        storage_free_gb = float(hw.get("storage_free_gb") or 0.0)

        selected: list[dict[str, Any]] = []
        selected_ids: set[str] = set()

        best_llm = (advisor.get("recommendations") or {}).get("best_overall")
        if best_llm and best_llm.get("fit_tier") != "too_large":
            best_entry = next((m for m in inventory if m.get("id") == best_llm.get("id")), None)
            if best_entry and not best_entry.get("installed"):
                est_gb = float(best_entry.get("est_ram_gb") or 0.0)
                if storage_free_gb <= 0.0 or storage_free_gb >= est_gb + 2.0:
                    selected.append(best_entry)
                    selected_ids.add(str(best_entry["id"]))

        # Include lightweight core voice (STT/TTS) models when direct URLs and disk space are available.
        for item in inventory:
            if item.get("id") in selected_ids or item.get("installed") or item.get("optional"):
                continue
            if item.get("role") in ("stt", "tts") and self._is_direct_artifact_url(str(item.get("url") or "")):
                est_gb = float(item.get("est_ram_gb") or 0.0)
                if storage_free_gb <= 0.0 or storage_free_gb >= est_gb + 1.0:
                    selected.append(item)
                    selected_ids.add(str(item["id"]))

        return selected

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
        """Checks GitHub HEAD commit and remote models_manifest.json for newer models/code."""
        if self.github_repo.startswith("OWNER_PENDING/"):
            return self.update_status

        local_sha = ""
        if (self.repo_dir / ".git").exists():
            local_sha = subprocess.check_output(
                ["git", "-C", str(self.repo_dir), "rev-parse", "HEAD"], text=True
            ).strip()

        async with httpx.AsyncClient(timeout=15.0) as client:
            commit_resp = await client.get(
                f"https://api.github.com/repos/{self.github_repo}/commits/{self.branch}"
            )
            if commit_resp.status_code == 200:
                remote_sha = commit_resp.json().get("sha", "")
                self.update_status["latest_commit"] = remote_sha[:7]
                self.update_status["os_update_available"] = bool(
                    remote_sha and local_sha and remote_sha != local_sha
                )

            manifest_url = (
                f"https://raw.githubusercontent.com/{self.github_repo}/{self.branch}"
                "/backend/config/models_manifest.json"
            )
            m_resp = await client.get(manifest_url)
            if m_resp.status_code == 200:
                remote_models = m_resp.json().get("models", [])
                newer = []
                for rm in remote_models:
                    dest = self._resolve_target_dir(rm["target_dir"]) / rm["filename"]
                    if not dest.exists():
                        newer.append(rm["name"])
                self.update_status["updated_models"] = newer
                self.update_status["model_update_available"] = len(newer) > 0

        if self.update_status["os_update_available"] or self.update_status["model_update_available"]:
            await self.events.publish("system_update_available", self.update_status)
        return self.update_status

    async def apply_full_update(self) -> None:
        """Pulls latest GitHub repo code, downloads new models, and restarts services."""
        if (self.repo_dir / ".git").exists():
            subprocess.run(
                ["git", "-C", str(self.repo_dir), "pull", "--ff-only", "origin", self.branch],
                check=True,
            )
        for item in self.get_inventory():
            if (
                not item["installed"]
                and not item.get("optional")
                and self._is_direct_artifact_url(str(item.get("url") or ""))
            ):
                await self.download_model(item)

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
