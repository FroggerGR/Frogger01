"""Cross-platform thermal & system telemetry fallback for Windows/Linux/macOS."""

from __future__ import annotations

import platform
from typing import Any, Dict

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None


def read_desktop_telemetry() -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "platform": platform.system(),
        "cpu_percent": None,
        "ram_used_gb": None,
        "ram_total_gb": None,
        "temp_c": None,
    }
    if psutil is None:
        return data

    data["cpu_percent"] = psutil.cpu_percent(interval=0.1)
    vm = psutil.virtual_memory()
    data["ram_used_gb"] = round(vm.used / (1024 ** 3), 2)
    data["ram_total_gb"] = round(vm.total / (1024 ** 3), 2)

    if hasattr(psutil, "sensors_temperatures"):
        try:
            temps = psutil.sensors_temperatures() or {}
            for entries in temps.values():
                if entries and getattr(entries[0], "current", None) is not None:
                    data["temp_c"] = round(entries[0].current, 1)
                    break
        except Exception:
            pass
    return data
