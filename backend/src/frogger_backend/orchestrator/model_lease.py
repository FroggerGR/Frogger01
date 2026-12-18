import asyncio
import logging
import shutil
import sys
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any, Literal
from urllib.parse import urlparse

from frogger_backend.core.config import DEFAULT_LLAMA_URL, DEFAULT_RAM_FLOORS_GB, get_config
from frogger_backend.core.thermal import read_system_memory_gb

logger = logging.getLogger("frogger.model_lease")

LeaseKind = Literal["llm", "image", "video", "idle"]
VALID_LEASE_KINDS: set[str] = {"llm", "image", "video", "idle"}

# Kept as an alias to config.DEFAULT_RAM_FLOORS_GB for backwards compatibility.
WORKLOAD_MIN_FREE_RAM_GB: Mapping[str, float] = DEFAULT_RAM_FLOORS_GB


class ModelLeaseManager:
    """Coordinates exclusive heavy-model RAM leases (LLM vs Image vs Video) on unified-memory devices.

    Gracefully tracks active lease state, reads live host RAM usage from /proc/meminfo,
    maintains a bounded transition history, coordinates LLM stream draining and exclusive
    media leases, and optionally pauses/resumes systemd llama-server without crashing
    when systemd or llama-server is absent.
    """

    def __init__(
        self,
        event_bus: Any = None,
        llama_service: str = "frogger-llama.service",
        manage_systemd: bool | None = None,
        max_history: int = 50,
        llama_url: str = DEFAULT_LLAMA_URL,
    ) -> None:
        self.event_bus = event_bus
        self.llama_service = llama_service
        if manage_systemd is None:
            manage_systemd = sys.platform == "linux" and bool(shutil.which("systemctl"))
        self.manage_systemd = manage_systemd
        self.max_history = max_history
        parsed = urlparse(llama_url)
        self.llama_host: str = parsed.hostname or "127.0.0.1"
        self.llama_port: int = int(parsed.port or (443 if parsed.scheme == "https" else 8080))

        self.active_lease: LeaseKind = "idle"
        self.holder: str = ""
        self.acquired_at: float = 0.0
        self.ram_total_gb: float = 32.0
        self.ram_used_gb: float = 0.0
        self.history: list[dict[str, Any]] = []

        self._lock = asyncio.Lock()
        self._media_lock = asyncio.Lock()
        self._media_lock_held: bool = False
        self._llm_admit_event = asyncio.Event()
        self._llm_admit_event.set()
        self._llm_drained_event = asyncio.Event()
        self._llm_drained_event.set()
        self._active_llm_count: int = 0
        self._llama_paused: bool = False
        self._refresh_ram()

    def _read_meminfo_gb(self) -> tuple[float, float, float] | None:
        """Read (total_gb, used_gb, avail_gb) cross-platform via /proc/meminfo or psutil."""
        return read_system_memory_gb()

    def _refresh_ram(self) -> tuple[float, float]:
        """Read total and used RAM in GB from /proc/meminfo with safe fallback."""
        mem = self._read_meminfo_gb()
        if mem is not None:
            total_gb, used_gb, _ = mem
            self.ram_total_gb = total_gb
            self.ram_used_gb = used_gb
            return total_gb, used_gb
        return self.ram_total_gb, self.ram_used_gb

    async def _wait_for_mem_floor(self, min_free_gb: float, timeout: float = 8.0) -> tuple[bool, float]:
        """Best-effort wait for /proc/meminfo MemAvailable to reach workload floor."""
        mem = self._read_meminfo_gb()
        if mem is None:
            return True, round(max(0.0, self.ram_total_gb - self.ram_used_gb), 1)
        total_gb, _, avail_gb = mem
        if total_gb < min_free_gb:
            return True, avail_gb
        if avail_gb >= min_free_gb:
            return True, avail_gb

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            await asyncio.sleep(min(0.25, max(0.0, deadline - time.monotonic())))
            mem = self._read_meminfo_gb()
            if mem is None:
                return True, avail_gb
            _, _, avail_gb = mem
            if avail_gb >= min_free_gb:
                return True, avail_gb
        return False, avail_gb

    @asynccontextmanager
    async def llm_slot(self, timeout: float = 30.0) -> AsyncIterator[None]:
        """Gate an active LLM stream so heavy media leases drain streams before stopping llama-server."""
        await asyncio.wait_for(self._llm_admit_event.wait(), timeout=timeout)
        self._active_llm_count += 1
        self._llm_drained_event.clear()
        try:
            yield
        finally:
            self._active_llm_count = max(0, self._active_llm_count - 1)
            if self._active_llm_count == 0:
                self._llm_drained_event.set()

    async def _drain_active_llm_streams(self, timeout: float = 12.0) -> bool:
        """Pause new LLM admissions and wait up to `timeout` seconds for active streams to drain."""
        self._llm_admit_event.clear()
        if self._active_llm_count <= 0:
            return True
        try:
            await asyncio.wait_for(self._llm_drained_event.wait(), timeout=timeout)
            return True
        except TimeoutError:
            logger.warning(
                "Timed out waiting %.1fs for %d active LLM stream(s) to drain",
                timeout,
                self._active_llm_count,
            )
            return False

    async def _run_systemctl(self, *args: str, timeout: float = 15.0) -> tuple[bool, str]:
        if not self.manage_systemd or not shutil.which("systemctl"):
            return False, "systemctl unavailable"
        try:
            proc = await asyncio.create_subprocess_exec(
                "systemctl",
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            ok = proc.returncode == 0
            detail = (stdout or stderr).decode("utf-8", errors="replace").strip()
            return ok, detail
        except Exception as exc:
            return False, str(exc)

    async def _poll_llama_health(self, timeout: float = 8.0, interval: float = 0.5) -> bool:
        """Best-effort poll of GET /health on the configured llama-server without blocking event loop."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.llama_host, self.llama_port),
                    timeout=1.0,
                )
                try:
                    writer.write(
                        f"GET /health HTTP/1.1\r\nHost: {self.llama_host}\r\nConnection: close\r\n\r\n".encode("ascii")
                    )
                    await writer.drain()
                    status_line = await asyncio.wait_for(reader.readline(), timeout=1.0)
                    if b" 200 " in status_line:
                        return True
                finally:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except Exception:
                        pass
            except Exception:
                pass
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            await asyncio.sleep(min(interval, remaining))
        return False

    @staticmethod
    def _get_workload_floor_gb(workload_kind: str) -> float:
        floors = get_config().ram_floors_gb
        if workload_kind in floors:
            return float(floors[workload_kind])
        return float(WORKLOAD_MIN_FREE_RAM_GB.get(workload_kind, 10.0))

    async def _pause_llama_if_running(self, workload_kind: str = "image") -> str:
        """Best-effort pause of llama-server when heavy image/video generation needs unified RAM."""
        if self._llama_paused:
            return "llama already paused"
        active, _ = await self._run_systemctl("is-active", "--quiet", self.llama_service)
        if not active:
            return "llama-server not running via systemd (no-op)"
        stopped, detail = await self._run_systemctl("stop", self.llama_service)
        if stopped:
            self._llama_paused = True
            floor_gb = self._get_workload_floor_gb(workload_kind)
            reached, avail_gb = await self._wait_for_mem_floor(floor_gb, timeout=8.0)
            if reached:
                return f"paused {self.llama_service} (mem_avail={avail_gb:.1f}GB)"
            return f"paused {self.llama_service} (mem_avail={avail_gb:.1f}GB < {floor_gb:.1f}GB floor)"
        logger.debug("Could not pause %s: %s", self.llama_service, detail)
        return f"pause skipped ({detail or 'permission/systemd'})"

    async def _resume_llama_if_paused(self) -> str:
        """Best-effort resume of llama-server after image/video lease release."""
        if not self._llama_paused:
            self._llm_admit_event.set()
            return "llama was not paused"
        started, detail = await self._run_systemctl("start", self.llama_service)
        self._llama_paused = False
        try:
            if started:
                healthy = await self._poll_llama_health(timeout=8.0, interval=0.5)
                if healthy:
                    return f"resumed {self.llama_service} (health ok)"
                return f"resumed {self.llama_service} (health pending)"
            logger.debug("Could not resume %s: %s", self.llama_service, detail)
            return f"resume skipped ({detail or 'permission/systemd'})"
        finally:
            self._llm_admit_event.set()

    def _release_media_lock_if_held(self) -> None:
        if self._media_lock_held and self._media_lock.locked():
            self._media_lock_held = False
            self._media_lock.release()

    def _record_event(
        self,
        action: str,
        kind: str,
        holder: str,
        prev_lease: str,
        note: str = "",
    ) -> dict[str, Any]:
        self._refresh_ram()
        entry = {
            "ts": round(time.time(), 3),
            "action": action,
            "kind": kind,
            "holder": holder,
            "prev_lease": prev_lease,
            "ram_used_gb": self.ram_used_gb,
            "ram_total_gb": self.ram_total_gb,
            "note": note,
        }
        self.history.append(entry)
        if len(self.history) > self.max_history:
            self.history = self.history[-self.max_history :]
        return entry

    async def _publish_status(self) -> None:
        if self.event_bus is not None and hasattr(self.event_bus, "publish"):
            try:
                await self.event_bus.publish("model_lease", self.status())
            except Exception:
                pass

    async def acquire(self, kind: str, holder: str = "") -> dict[str, Any]:
        """Acquire a model lease ('llm' | 'image' | 'video' | 'idle') for the given holder."""
        norm_kind = (kind or "idle").strip().lower()
        if norm_kind not in VALID_LEASE_KINDS:
            raise ValueError(f"Unsupported lease kind '{kind}'. Expected one of {sorted(VALID_LEASE_KINDS)}.")

        if norm_kind in ("image", "video"):
            await self._media_lock.acquire()
            try:
                await self._drain_active_llm_streams(timeout=12.0)
                async with self._lock:
                    prev = self.active_lease
                    note = await self._pause_llama_if_running(workload_kind=norm_kind)
                    self.active_lease = norm_kind  # type: ignore[assignment]
                    self.holder = holder or norm_kind
                    self.acquired_at = round(time.time(), 3)
                    self._media_lock_held = True
                    self._record_event("acquire", norm_kind, self.holder, prev, note=note)
                    snapshot = self.status()
            except Exception:
                if self._media_lock.locked() and not self._media_lock_held:
                    self._media_lock.release()
                self._llm_admit_event.set()
                raise
        else:
            async with self._lock:
                prev = self.active_lease
                note = ""
                if norm_kind == "llm":
                    note = await self._resume_llama_if_paused()
                else:
                    self._llm_admit_event.set()

                if prev in ("image", "video"):
                    self._release_media_lock_if_held()

                self.active_lease = norm_kind  # type: ignore[assignment]
                self.holder = "" if norm_kind == "idle" else (holder or norm_kind)
                self.acquired_at = 0.0 if norm_kind == "idle" else round(time.time(), 3)
                self._record_event("acquire", norm_kind, self.holder, prev, note=note)
                snapshot = self.status()

        await self._publish_status()
        return snapshot

    async def release(self, kind: str | None = None) -> dict[str, Any]:
        """Release the current lease (or only if matching `kind`) and return to 'idle'."""
        norm_kind = kind.strip().lower() if isinstance(kind, str) and kind.strip() else None

        async with self._lock:
            prev = self.active_lease
            prev_holder = self.holder
            if norm_kind and norm_kind != "all" and prev != norm_kind:
                # Lease already transitioned or held by another workload; do not clobber it.
                return self.status()

            note = ""
            if prev in ("image", "video") or self._llama_paused:
                note = await self._resume_llama_if_paused()
            else:
                self._llm_admit_event.set()

            self.active_lease = "idle"
            self.holder = ""
            self.acquired_at = 0.0
            self._release_media_lock_if_held()
            self._record_event("release", norm_kind or prev, prev_holder, prev, note=note)
            snapshot = self.status()

        await self._publish_status()
        return snapshot

    def status(self) -> dict[str, Any]:
        """Return current lease state, live host RAM metrics, and recent transition history."""
        self._refresh_ram()
        return {
            "active_lease": self.active_lease,
            "holder": self.holder,
            "ram_total_gb": self.ram_total_gb,
            "ram_used_gb": self.ram_used_gb,
            "ram_free_gb": round(max(0.0, self.ram_total_gb - self.ram_used_gb), 1),
            "acquired_at": self.acquired_at,
            "llama_paused": self._llama_paused,
            "active_llm_streams": self._active_llm_count,
            "llm_admitting": self._llm_admit_event.is_set(),
            "history": list(self.history[-20:]),
        }
