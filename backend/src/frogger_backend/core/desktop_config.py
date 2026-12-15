"""Cross-platform desktop path & hardware detection helpers for Frogger."""

from __future__ import annotations

import os
import platform
import sys
from dataclasses import dataclass, field
from pathlib import Path


def default_data_dir() -> Path:
    """Return the OS-native application data directory for desktop installations."""
    system = platform.system()
    if system == "Windows":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "Frogger"
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Frogger"
    xdg = os.environ.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else Path.home() / ".local" / "share") / "frogger"


# Backwards-compatible alias for v0.6 overlay callers.
_default_data_dir = default_data_dir


def is_sbc_hardware() -> bool:
    """Return True only on Linux ARM SBCs (e.g., Orange Pi 6 Plus / CIX Sky1)."""
    if sys.platform != "linux":
        return False
    model_path = Path("/proc/device-tree/model")
    if model_path.exists():
        try:
            text = model_path.read_text(errors="ignore").lower()
            return any(k in text for k in ("orange pi", "cix", "radxa", "raspberry pi"))
        except OSError:
            return False
    return False


@dataclass
class DesktopSettings:
    desktop_mode: bool = True
    host: str = os.environ.get("FROGGER_BIND_HOST", "127.0.0.1")
    port: int = int(os.environ.get("FROGGER_PORT", "8420"))
    llama_url: str = os.environ.get("FROGGER_LLAMA_URL", "http://127.0.0.1:8080")
    sd_url: str = os.environ.get("FROGGER_SD_URL", "http://127.0.0.1:8082")
    allow_lan: bool = os.environ.get("FROGGER_ALLOW_LAN", "0") == "1"
    enable_sbc_npu: bool = field(default_factory=is_sbc_hardware)
    enable_oled_serial: bool = os.environ.get("FROGGER_OLED_SERIAL", "0") == "1"
    data_dir: Path = field(default_factory=default_data_dir)

    @property
    def models_dir(self) -> Path:
        path = self.data_dir / "models"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def media_dir(self) -> Path:
        path = self.data_dir / "media"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def effective_host(self) -> str:
        return "0.0.0.0" if self.allow_lan else self.host
