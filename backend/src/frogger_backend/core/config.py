"""Centralized, cross-platform configuration for Frogger 1 backend."""

from __future__ import annotations

import os
import platform
import shutil
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from frogger_backend.core.desktop_config import default_data_dir, is_sbc_hardware

# --- Default paths & endpoints ---
DEFAULT_DB_FILENAME = "frogger_state.db"
DEFAULT_LLAMA_URL = "http://127.0.0.1:8080"
DEFAULT_SD_URL = "http://127.0.0.1:8082"
DEFAULT_BIND_HOST = "127.0.0.1"
DEFAULT_PORT = 8420
DEFAULT_LOG_LEVEL = "INFO"

# --- Thermal thresholds (°C) ---
DEFAULT_THERMAL_WARN_C = 75.0
DEFAULT_THERMAL_THROTTLE_C = 85.0
DEFAULT_THERMAL_CRITICAL_C = 92.0
DEFAULT_THERMAL_BACKGROUND_SAFE_C = 68.0
DEFAULT_THERMAL_NOMINAL_RESTORE_C = 70.0
DEFAULT_THERMAL_HARD_HYSTERESIS_C = 80.0
DEFAULT_THERMAL_EMERGENCY_HYSTERESIS_C = 88.0
DEFAULT_THERMAL_FALLBACK_C = 46.0

# --- RAM floors (GiB) ---
DEFAULT_RAM_FLOORS_GB: Mapping[str, float] = MappingProxyType(
    {
        "image": 10.0,
        "video": 16.0,
        "npu_verifier": 1.2,
    }
)

# --- Tier timeouts (seconds) ---
DEFAULT_TIER_TIMEOUTS_S: Mapping[str, float] = MappingProxyType(
    {
        "L0": 30.0,
        "L1": 180.0,
        "L2": 240.0,
        "L2/L3": 360.0,
        "L3": 360.0,
        "L4": 360.0,
    }
)

# --- Overnight daemon defaults ---
DEFAULT_OVERNIGHT_ENABLED = True
DEFAULT_OVERNIGHT_WINDOW_START_HOUR = 1
DEFAULT_OVERNIGHT_WINDOW_END_HOUR = 6
DEFAULT_OVERNIGHT_IDLE_MIN_SECONDS = 900.0
DEFAULT_OVERNIGHT_POLL_INTERVAL_SECONDS = 60.0
DEFAULT_OVERNIGHT_MAX_RUNTIME_SECONDS = 1800.0


def _env_str(name: str, default: str) -> str:
    val = os.environ.get(name)
    if val is None or not val.strip():
        return default
    return val.strip()


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _meipass_root() -> Path | None:
    raw = getattr(sys, "_MEIPASS", None)
    return Path(raw) if raw else None


def _checkout_root() -> Path | None:
    # config.py -> core -> frogger_backend -> src -> backend -> <repo>
    cand = Path(__file__).resolve().parents[4]
    if (cand / "backend").is_dir() or (cand / "ui").is_dir():
        return cand
    return None


def resolve_default_data_dir() -> Path:
    """Resolve data directory: /data on Linux SBC appliances, OS app-data on desktop."""
    if sys.platform == "linux" and (is_sbc_hardware() or Path("/data").is_dir()):
        return Path("/data")
    return default_data_dir()


def resolve_default_webapp_dir() -> Path:
    """Locate ui/stitch_export across source checkouts, PyInstaller bundles, and SBC /opt."""
    meipass = _meipass_root()
    if meipass is not None:
        bundled = meipass / "ui" / "stitch_export"
        if bundled.is_dir():
            return bundled
    repo = _checkout_root()
    if repo is not None:
        local_ui = repo / "ui" / "stitch_export"
        if local_ui.is_dir():
            return local_ui
    opt_ui = Path("/opt/frogger-1/webapp")
    if opt_ui.is_dir():
        return opt_ui
    return (repo / "ui" / "stitch_export") if repo is not None else opt_ui


def resolve_default_manifest_path() -> Path:
    """Locate models_manifest.json across PyInstaller bundles, checkouts, and SBC /opt."""
    meipass = _meipass_root()
    if meipass is not None:
        bundled = meipass / "backend" / "config" / "models_manifest.json"
        if bundled.is_file():
            return bundled
    repo = _checkout_root()
    if repo is not None:
        local_manifest = repo / "backend" / "config" / "models_manifest.json"
        if local_manifest.is_file():
            return local_manifest
    return Path("/opt/frogger-1/backend/config/models_manifest.json")


def resolve_binary(name: str, linux_fallback: str | None = None, bin_dir: Path | None = None) -> Path:
    """Find an executable in FROGGER_BIN_DIR, PATH, or legacy Linux location."""
    exe_names = [f"{name}.exe", name] if platform.system() == "Windows" else [name]
    if bin_dir is not None and bin_dir.is_dir():
        for exe in exe_names:
            cand = bin_dir / exe
            if cand.is_file():
                return cand
            # Tauri sidecars may carry a target triple suffix during dev
            matches = sorted(bin_dir.glob(f"{name}-*"))
            for m in matches:
                if m.is_file() and (platform.system() != "Windows" or m.suffix.lower() == ".exe"):
                    return m
    for exe in exe_names:
        found = shutil.which(exe)
        if found:
            return Path(found)
    if linux_fallback and sys.platform == "linux":
        return Path(linux_fallback)
    return (bin_dir / exe_names[0]) if bin_dir is not None else Path(exe_names[0])


@dataclass(frozen=True)
class ThermalThresholds:
    """All thermal safety & hysteresis thresholds in degrees Celsius."""

    warn_c: float = DEFAULT_THERMAL_WARN_C
    throttle_c: float = DEFAULT_THERMAL_THROTTLE_C
    critical_c: float = DEFAULT_THERMAL_CRITICAL_C
    background_safe_c: float = DEFAULT_THERMAL_BACKGROUND_SAFE_C
    nominal_restore_c: float = DEFAULT_THERMAL_NOMINAL_RESTORE_C
    hard_hysteresis_c: float = DEFAULT_THERMAL_HARD_HYSTERESIS_C
    emergency_hysteresis_c: float = DEFAULT_THERMAL_EMERGENCY_HYSTERESIS_C
    fallback_c: float = DEFAULT_THERMAL_FALLBACK_C


@dataclass(frozen=True)
class OvernightDaemonConfig:
    """Idle and schedule-window defaults for overnight background maintenance."""

    enabled: bool = DEFAULT_OVERNIGHT_ENABLED
    window_start_hour: int = DEFAULT_OVERNIGHT_WINDOW_START_HOUR
    window_end_hour: int = DEFAULT_OVERNIGHT_WINDOW_END_HOUR
    idle_min_seconds: float = DEFAULT_OVERNIGHT_IDLE_MIN_SECONDS
    poll_interval_seconds: float = DEFAULT_OVERNIGHT_POLL_INTERVAL_SECONDS
    max_temp_c: float = DEFAULT_THERMAL_BACKGROUND_SAFE_C
    max_runtime_seconds: float = DEFAULT_OVERNIGHT_MAX_RUNTIME_SECONDS


@dataclass(frozen=True)
class FroggerConfig:
    """Immutable runtime configuration for the Frogger 1 backend."""

    data_dir: Path = field(default_factory=resolve_default_data_dir)
    db_path: Path = field(default_factory=lambda: resolve_default_data_dir() / DEFAULT_DB_FILENAME)
    models_dir: Path = field(default_factory=lambda: resolve_default_data_dir() / "models")
    media_dir: Path = field(default_factory=lambda: resolve_default_data_dir() / "media")
    sandbox_dir: Path = field(default_factory=lambda: resolve_default_data_dir() / "sandbox")
    webapp_dir: Path = field(default_factory=resolve_default_webapp_dir)
    manifest_path: Path = field(default_factory=resolve_default_manifest_path)
    bin_dir: Path | None = None
    llama_url: str = DEFAULT_LLAMA_URL
    sd_url: str = DEFAULT_SD_URL
    bind_host: str = DEFAULT_BIND_HOST
    port: int = DEFAULT_PORT
    allow_lan: bool = False
    desktop_mode: bool = True
    is_sbc: bool = False
    tls_ca_cert: Path = Path("/etc/frogger/tls/ca.crt")
    llama_env_path: Path = Path("/run/frogger-llama.env")
    log_level: str = DEFAULT_LOG_LEVEL

    thermal: ThermalThresholds = field(default_factory=ThermalThresholds)
    ram_floors_gb: Mapping[str, float] = field(default_factory=lambda: DEFAULT_RAM_FLOORS_GB)
    tier_timeouts_s: Mapping[str, float] = field(default_factory=lambda: DEFAULT_TIER_TIMEOUTS_S)
    overnight: OvernightDaemonConfig = field(default_factory=OvernightDaemonConfig)

    @property
    def thermal_warn_c(self) -> float:
        return self.thermal.warn_c

    @property
    def thermal_throttle_c(self) -> float:
        return self.thermal.throttle_c

    @property
    def thermal_critical_c(self) -> float:
        return self.thermal.critical_c

    @property
    def thermal_background_safe_c(self) -> float:
        return self.thermal.background_safe_c

    def ram_floor_for(self, workload: str, default: float = 0.0) -> float:
        return float(self.ram_floors_gb.get(workload, default))

    def timeout_for_tier(self, tier: str, default: float = 180.0) -> float:
        return float(self.tier_timeouts_s.get(tier, default))


def load_config() -> FroggerConfig:
    """Load FroggerConfig from environment variables with cross-platform typed defaults."""
    sbc = is_sbc_hardware()
    default_dir = resolve_default_data_dir()
    data_dir = Path(_env_str("FROGGER_DATA_DIR", str(default_dir)))
    db_override = os.environ.get("FROGGER_DB", "").strip()
    db_path = Path(db_override) if db_override else (data_dir / DEFAULT_DB_FILENAME)
    models_dir = Path(_env_str("FROGGER_MODELS_DIR", str(data_dir / "models")))
    media_dir = Path(_env_str("FROGGER_MEDIA_DIR", str(data_dir / "media")))
    sandbox_dir = Path(_env_str("FROGGER_SANDBOX_DIR", str(data_dir / "sandbox")))
    webapp_dir = Path(_env_str("FROGGER_WEBAPP_DIR", str(resolve_default_webapp_dir())))
    manifest_path = Path(_env_str("FROGGER_MODELS_MANIFEST", str(resolve_default_manifest_path())))
    bin_dir_raw = os.environ.get("FROGGER_BIN_DIR", "").strip()
    bin_dir = Path(bin_dir_raw) if bin_dir_raw else None

    llama_url = _env_str("FROGGER_LLAMA_URL", DEFAULT_LLAMA_URL).rstrip("/")
    sd_url = _env_str("FROGGER_SD_URL", DEFAULT_SD_URL).rstrip("/")
    bind_host = _env_str("FROGGER_BIND_HOST", DEFAULT_BIND_HOST)
    port = _env_int("FROGGER_PORT", DEFAULT_PORT)
    allow_lan = _env_bool("FROGGER_ALLOW_LAN", False)
    desktop_mode = _env_bool("FROGGER_DESKTOP_MODE", not sbc)

    default_ca = (
        Path("/etc/frogger/tls/ca.crt")
        if (sbc or Path("/etc/frogger/tls/ca.crt").is_file())
        else (data_dir / "tls" / "ca.crt")
    )
    tls_ca_cert = Path(_env_str("FROGGER_TLS_CA_CERT", str(default_ca)))
    llama_env_path = Path(
        _env_str(
            "FROGGER_LLAMA_ENV_PATH",
            "/run/frogger-llama.env" if sbc else str(data_dir / "frogger-llama.env"),
        )
    )
    log_level = _env_str("FROGGER_LOG_LEVEL", DEFAULT_LOG_LEVEL).upper()

    thermal = ThermalThresholds(
        warn_c=_env_float("FROGGER_THERMAL_WARN_C", DEFAULT_THERMAL_WARN_C),
        throttle_c=_env_float("FROGGER_THERMAL_THROTTLE_C", DEFAULT_THERMAL_THROTTLE_C),
        critical_c=_env_float("FROGGER_THERMAL_CRITICAL_C", DEFAULT_THERMAL_CRITICAL_C),
        background_safe_c=_env_float(
            "FROGGER_THERMAL_BACKGROUND_SAFE_C", DEFAULT_THERMAL_BACKGROUND_SAFE_C
        ),
        nominal_restore_c=_env_float(
            "FROGGER_THERMAL_NOMINAL_RESTORE_C", DEFAULT_THERMAL_NOMINAL_RESTORE_C
        ),
        hard_hysteresis_c=_env_float(
            "FROGGER_THERMAL_HARD_HYSTERESIS_C", DEFAULT_THERMAL_HARD_HYSTERESIS_C
        ),
        emergency_hysteresis_c=_env_float(
            "FROGGER_THERMAL_EMERGENCY_HYSTERESIS_C", DEFAULT_THERMAL_EMERGENCY_HYSTERESIS_C
        ),
        fallback_c=_env_float("FROGGER_THERMAL_FALLBACK_C", DEFAULT_THERMAL_FALLBACK_C),
    )

    ram_floors = MappingProxyType(
        {
            "image": _env_float("FROGGER_RAM_FLOOR_IMAGE_GB", DEFAULT_RAM_FLOORS_GB["image"]),
            "video": _env_float("FROGGER_RAM_FLOOR_VIDEO_GB", DEFAULT_RAM_FLOORS_GB["video"]),
            "npu_verifier": _env_float(
                "FROGGER_RAM_FLOOR_NPU_VERIFIER_GB", DEFAULT_RAM_FLOORS_GB["npu_verifier"]
            ),
        }
    )

    tier_timeouts = MappingProxyType(
        {
            "L0": _env_float("FROGGER_TIMEOUT_L0_S", DEFAULT_TIER_TIMEOUTS_S["L0"]),
            "L1": _env_float("FROGGER_TIMEOUT_L1_S", DEFAULT_TIER_TIMEOUTS_S["L1"]),
            "L2": _env_float("FROGGER_TIMEOUT_L2_S", DEFAULT_TIER_TIMEOUTS_S["L2"]),
            "L2/L3": _env_float("FROGGER_TIMEOUT_L2_L3_S", DEFAULT_TIER_TIMEOUTS_S["L2/L3"]),
            "L3": _env_float("FROGGER_TIMEOUT_L3_S", DEFAULT_TIER_TIMEOUTS_S["L3"]),
            "L4": _env_float("FROGGER_TIMEOUT_L4_S", DEFAULT_TIER_TIMEOUTS_S["L4"]),
        }
    )

    overnight = OvernightDaemonConfig(
        enabled=_env_bool("FROGGER_OVERNIGHT_ENABLED", DEFAULT_OVERNIGHT_ENABLED),
        window_start_hour=_env_int(
            "FROGGER_OVERNIGHT_START_HOUR", DEFAULT_OVERNIGHT_WINDOW_START_HOUR
        ),
        window_end_hour=_env_int(
            "FROGGER_OVERNIGHT_END_HOUR", DEFAULT_OVERNIGHT_WINDOW_END_HOUR
        ),
        idle_min_seconds=_env_float(
            "FROGGER_OVERNIGHT_IDLE_MIN_S", DEFAULT_OVERNIGHT_IDLE_MIN_SECONDS
        ),
        poll_interval_seconds=_env_float(
            "FROGGER_OVERNIGHT_POLL_S", DEFAULT_OVERNIGHT_POLL_INTERVAL_SECONDS
        ),
        max_temp_c=_env_float("FROGGER_OVERNIGHT_MAX_TEMP_C", thermal.background_safe_c),
        max_runtime_seconds=_env_float(
            "FROGGER_OVERNIGHT_MAX_RUNTIME_S", DEFAULT_OVERNIGHT_MAX_RUNTIME_SECONDS
        ),
    )

    return FroggerConfig(
        data_dir=data_dir,
        db_path=db_path,
        models_dir=models_dir,
        media_dir=media_dir,
        sandbox_dir=sandbox_dir,
        webapp_dir=webapp_dir,
        manifest_path=manifest_path,
        bin_dir=bin_dir,
        llama_url=llama_url,
        sd_url=sd_url,
        bind_host=bind_host,
        port=port,
        allow_lan=allow_lan,
        desktop_mode=desktop_mode,
        is_sbc=sbc,
        tls_ca_cert=tls_ca_cert,
        llama_env_path=llama_env_path,
        log_level=log_level,
        thermal=thermal,
        ram_floors_gb=ram_floors,
        tier_timeouts_s=tier_timeouts,
        overnight=overnight,
    )


@lru_cache(maxsize=1)
def get_config() -> FroggerConfig:
    """Return the process-wide cached FroggerConfig singleton."""
    return load_config()


def reset_config_cache() -> None:
    """Clear the cached singleton so the next get_config() reloads from env."""
    get_config.cache_clear()
