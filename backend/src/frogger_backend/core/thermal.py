"""Power and thermal safety watchdog for Frogger 1."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from frogger_backend.core.config import FroggerConfig, get_config
from frogger_backend.core.desktop_config import is_sbc_hardware
from frogger_backend.core.logging import get_logger
from frogger_backend.core.store import LOCKED_COMPUTE_SETTINGS
from frogger_backend.core.thermal_desktop import read_desktop_telemetry

logger = get_logger("frogger.thermal")

VALID_POWER_PROFILES: tuple[str, ...] = ("turbo_oc",)
LOCKED_POWER_PROFILE: str = "turbo_oc"
COMPUTE_ENV_KEYS: tuple[str, ...] = (
    "power_profile",
    "kv_cache_quant",
    "flash_attention",
    "prefix_cache_enabled",
    "swarm_max_concurrency",
)
LOCKED_LLAMA_EXTRA_ARGS: str = (
    "-ngl 99 -fa on -ctk q8_0 -ctv q8_0 -c 32768 -np 2 -kvu -cb "
    "-b 2048 -ub 256 --cache-reuse 256 --mlock -t 8 -tb 8 --prio 2 --poll 50 --metrics"
)

THERMAL_SYSFS_BASE = Path("/sys/class/thermal")
CPUFREQ_SYSFS_BASE = Path("/sys/devices/system/cpu/cpufreq")
DEVFREQ_SYSFS_BASE = Path("/sys/class/devfreq")
PANTHOR_SYSFS_BASE = Path("/sys/bus/platform/drivers/panthor")

MIN_VALID_TEMP_C = -20.0
MAX_VALID_TEMP_C = 150.0
MILLIDEGREE_SCALE_THRESHOLD = 200
MILLIDEGREE_DIVISOR = 1000.0
SOFT_THROTTLE_MAX_CONCURRENCY = 2
HARD_THROTTLE_MAX_CONCURRENCY = 1


class _SettingsStoreLike(Protocol):
    def set_setting(self, key: str, value: Any) -> None: ...
    def get_all_settings(self) -> dict[str, Any]: ...


class _SwarmLike(Protocol):
    def set_max_concurrency(self, limit: int) -> None: ...


def read_system_memory_gb() -> tuple[float, float, float]:
    """Return (total_gb, used_gb, avail_gb) across Linux, macOS, and Windows."""
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        try:
            info: dict[str, int] = {}
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    info[parts[0].rstrip(":")] = int(parts[1])
            total_kb = info.get("MemTotal", 33554432)
            avail_kb = info.get("MemAvailable", info.get("MemFree", 16777216))
            total_gb = round(total_kb / (1024 * 1024), 1)
            avail_gb = round(avail_kb / (1024 * 1024), 1)
            used_gb = round(max(0.0, total_gb - avail_gb), 1)
            return total_gb, used_gb, avail_gb
        except Exception:
            pass
    try:
        import psutil

        vm = psutil.virtual_memory()
        total_gb = round(vm.total / (1024**3), 1)
        avail_gb = round(vm.available / (1024**3), 1)
        used_gb = round(max(0.0, total_gb - avail_gb), 1)
        return total_gb, used_gb, avail_gb
    except Exception:
        return 32.0, 0.0, 32.0


def read_all_thermals(
    *,
    thermal_base_dir: Path = THERMAL_SYSFS_BASE,
    fallback_temp_c: float | None = None,
) -> tuple[dict[str, float], float]:
    """Read Linux sysfs thermal zones or psutil desktop sensors and return (zone_map, peak_temp_c)."""
    fallback = (
        fallback_temp_c
        if fallback_temp_c is not None
        else get_config().thermal.fallback_c
    )
    thermals: dict[str, float] = {}
    if thermal_base_dir.is_dir():
        for tz_dir in sorted(thermal_base_dir.glob("thermal_zone*")):
            temp_file = tz_dir / "temp"
            type_file = tz_dir / "type"
            if not temp_file.is_file():
                continue
            try:
                raw_milli = int(temp_file.read_text(encoding="utf-8", errors="ignore").strip())
                val_c = round(
                    raw_milli / MILLIDEGREE_DIVISOR
                    if abs(raw_milli) > MILLIDEGREE_SCALE_THRESHOLD
                    else float(raw_milli),
                    1,
                )
                if MIN_VALID_TEMP_C <= val_c <= MAX_VALID_TEMP_C:
                    zone_name = tz_dir.name
                    if type_file.is_file():
                        tname = type_file.read_text(encoding="utf-8", errors="ignore").strip()
                        if tname:
                            zone_name = tname
                    if zone_name in thermals:
                        zone_name = f"{zone_name}_{tz_dir.name}"
                    thermals[zone_name] = val_c
            except Exception:
                continue
    if not thermals:
        desk = read_desktop_telemetry()
        if isinstance(desk.get("temp_c"), (int, float)):
            thermals["cpu_package"] = float(desk["temp_c"])
    peak_c = max(thermals.values()) if thermals else fallback
    return thermals, peak_c


def write_llama_env_best_effort(env_path: Path | None = None) -> bool:
    """Write llama runtime env locked to always-on max-performance settings (best-effort)."""
    target = env_path or get_config().llama_env_path
    if not is_sbc_hardware() and str(target).startswith("/run/"):
        return False
    env_text = (
        f"FROGGER_POWER_PROFILE={LOCKED_POWER_PROFILE}\n"
        "FROGGER_KV_CACHE_QUANT=q8_0\n"
        "FROGGER_FLASH_ATTENTION=1\n"
        "FROGGER_PREFIX_CACHE=1\n"
        "FROGGER_SWARM_MAX_CONCURRENCY=2\n"
        "FROGGER_LLAMA_THREADS=8\n"
        f'LLAMA_EXTRA_ARGS="{LOCKED_LLAMA_EXTRA_ARGS}"\n'
    )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(env_text, encoding="utf-8")
        return True
    except Exception:
        return False


class PowerThermalController:
    """Always-on max-performance controller (turbo_oc) with automatic thermal safety watchdog."""

    def __init__(
        self,
        *,
        config: FroggerConfig | None = None,
        store: _SettingsStoreLike | None = None,
        swarm_orchestrator: _SwarmLike | None = None,
        thermal_base_dir: Path = THERMAL_SYSFS_BASE,
        env_path: Path | None = None,
    ) -> None:
        self._config: FroggerConfig = config or get_config()
        self._store: _SettingsStoreLike | None = store
        self._swarm: _SwarmLike | None = swarm_orchestrator
        self._thermal_base_dir: Path = thermal_base_dir
        self._env_path: Path = env_path or self._config.llama_env_path

        self.thermal_state: str = "nominal"  # nominal | soft_throttle | hard_throttle | emergency
        self.last_temp_c: float = self._config.thermal.fallback_c
        self.last_thermals: dict[str, float] = {}

    def bind_store(self, store: _SettingsStoreLike) -> None:
        """Attach state store for persisting power_profile and reading compute_settings."""
        self._store = store

    def bind_swarm(self, swarm_orchestrator: _SwarmLike) -> None:
        """Attach swarm orchestrator for thermal concurrency throttling."""
        self._swarm = swarm_orchestrator

    @property
    def profile(self) -> str:
        """Current active power profile (locked to turbo_oc)."""
        return LOCKED_POWER_PROFILE

    @property
    def current_temp_c(self) -> float:
        """Most recently observed peak SoC temperature in degrees Celsius."""
        return self.last_temp_c

    def get_power_profile(self) -> str:
        return LOCKED_POWER_PROFILE

    def read_thermals(self) -> tuple[dict[str, float], float]:
        """Read sysfs thermal zones and update cached temperature telemetry."""
        thermals, peak_c = read_all_thermals(
            thermal_base_dir=self._thermal_base_dir,
            fallback_temp_c=self._config.thermal.fallback_c,
        )
        self.last_thermals = thermals
        self.last_temp_c = peak_c
        return thermals, peak_c

    def _apply_governor_best_effort(
        self, cpu_governor: str, devfreq_governor: str | None = None
    ) -> None:
        if CPUFREQ_SYSFS_BASE.is_dir():
            for gov_file in CPUFREQ_SYSFS_BASE.glob("policy*/scaling_governor"):
                try:
                    gov_file.write_text(cpu_governor, encoding="utf-8")
                except Exception:
                    pass
        df_gov = devfreq_governor or (
            "performance"
            if cpu_governor == "performance"
            else ("simple_ondemand" if cpu_governor == "schedutil" else "powersave")
        )
        if DEVFREQ_SYSFS_BASE.is_dir():
            for gov_file in DEVFREQ_SYSFS_BASE.glob("*/governor"):
                try:
                    gov_file.write_text(df_gov, encoding="utf-8")
                except Exception:
                    pass
        if PANTHOR_SYSFS_BASE.is_dir():
            for ctl_file in PANTHOR_SYSFS_BASE.glob("*/power/control"):
                try:
                    ctl_file.write_text("on", encoding="utf-8")
                except Exception:
                    pass

    def _apply_thermal_target(self) -> None:
        if self.thermal_state in ("hard_throttle", "emergency"):
            self._apply_governor_best_effort("powersave", "powersave")
        elif self.thermal_state == "soft_throttle":
            self._apply_governor_best_effort("schedutil", "simple_ondemand")
        else:
            self._apply_governor_best_effort("performance", "performance")

    def _apply_effective_concurrency(self) -> None:
        configured = int(LOCKED_COMPUTE_SETTINGS["swarm_max_concurrency"])
        if self.thermal_state in ("hard_throttle", "emergency"):
            effective = HARD_THROTTLE_MAX_CONCURRENCY
        elif self.thermal_state == "soft_throttle":
            effective = min(configured, SOFT_THROTTLE_MAX_CONCURRENCY)
        else:
            effective = configured
        if self._swarm is not None:
            self._swarm.set_max_concurrency(effective)

    def apply_profile(
        self, profile: str = LOCKED_POWER_PROFILE, *, persist: bool = True
    ) -> dict[str, Any]:
        """Apply the locked turbo_oc profile, governor target, concurrency, and llama env."""
        if persist and self._store is not None:
            self._store.set_setting("power_profile", LOCKED_POWER_PROFILE)
        self._apply_thermal_target()
        self._apply_effective_concurrency()
        write_llama_env_best_effort(self._env_path)
        return self.get_status()

    def set_profile(
        self, profile: str = LOCKED_POWER_PROFILE, *, persist: bool = True
    ) -> dict[str, Any]:
        """Alias for apply_profile() preserving locked turbo_oc semantics."""
        return self.apply_profile(profile, persist=persist)

    def poll_once(self) -> tuple[str, bool]:
        """Poll sensors once, apply hysteresis state machine, and return (state, changed)."""
        _, peak_c = self.read_thermals()
        prev = self.thermal_state
        t = self._config.thermal

        # Thermal hysteresis:
        # <nominal_restore_c nominal, >=warn_c soft_throttle,
        # >=throttle_c hard_throttle, >=critical_c emergency.
        if peak_c >= t.critical_c:
            nxt = "emergency"
        elif peak_c >= t.throttle_c:
            nxt = (
                "emergency"
                if (prev == "emergency" and peak_c >= t.emergency_hysteresis_c)
                else "hard_throttle"
            )
        elif peak_c >= t.warn_c:
            if prev == "emergency":
                nxt = "hard_throttle"
            elif prev == "hard_throttle" and peak_c >= t.hard_hysteresis_c:
                nxt = "hard_throttle"
            else:
                nxt = "soft_throttle"
        elif peak_c >= t.nominal_restore_c:
            if prev in ("emergency", "hard_throttle"):
                nxt = "soft_throttle"
            else:
                nxt = prev  # hold nominal or soft_throttle in deadband
        else:
            nxt = "nominal"

        changed = nxt != prev
        self.thermal_state = nxt
        if changed:
            logger.info(
                "thermal_state_changed",
                prev=prev,
                next=nxt,
                temp_c=peak_c,
            )
            self._apply_thermal_target()
            self._apply_effective_concurrency()
        return nxt, changed

    def poll_thermals(self) -> tuple[str, bool]:
        """Backwards-compatible alias for poll_once()."""
        return self.poll_once()

    def is_safe_for_background(self, max_temp_c: float | None = None) -> tuple[bool, str]:
        """Return (is_safe, reason) indicating whether background/overnight jobs may run."""
        ceiling = (
            max_temp_c
            if max_temp_c is not None
            else self._config.thermal.background_safe_c
        )
        _, peak_c = self.read_thermals()
        if self.thermal_state != "nominal":
            return (
                False,
                f"thermal_state={self.thermal_state} (temp={peak_c:.1f}C, ceiling={ceiling:.1f}C)",
            )
        if peak_c > ceiling:
            return (
                False,
                f"temp={peak_c:.1f}C exceeds background ceiling {ceiling:.1f}C",
            )
        return True, f"nominal at {peak_c:.1f}C (ceiling={ceiling:.1f}C)"

    def get_status(self) -> dict[str, Any]:
        """Return full thermal & power telemetry dictionary."""
        thermals, peak_c = self.read_thermals()
        settings = self._store.get_all_settings() if self._store is not None else {}
        t = self._config.thermal
        return {
            "power_profile": LOCKED_POWER_PROFILE,
            "locked": True,
            "thermal_state": self.thermal_state,
            "temp_c": peak_c,
            "thermals": thermals,
            "profiles": list(VALID_POWER_PROFILES),
            "thresholds": {
                "warn_c": t.warn_c,
                "throttle_c": t.throttle_c,
                "critical_c": t.critical_c,
                "background_safe_c": t.background_safe_c,
            },
            "compute_settings": {
                k: settings.get(k, LOCKED_COMPUTE_SETTINGS[k])
                for k in LOCKED_COMPUTE_SETTINGS
            },
        }

    def status(self) -> dict[str, Any]:
        """Backwards-compatible alias for get_status()."""
        return self.get_status()
