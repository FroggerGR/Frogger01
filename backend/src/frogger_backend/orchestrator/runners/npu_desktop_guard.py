"""Safely disables Orange Pi CIX NPU calls when running on standard PCs."""

from __future__ import annotations

from frogger_backend.core.desktop_config import is_sbc_hardware


def npu_available() -> bool:
    return is_sbc_hardware()


def get_preferred_llm_backend() -> str:
    if is_sbc_hardware():
        return "npu"
    import platform
    if platform.system() == "Darwin":
        return "metal"
    return "vulkan"
