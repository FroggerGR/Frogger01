"""Hardware inspection & smart model advisor for Frogger 1 (PC, SBC, and Mobile).

Detects the current host's OS, CPU cores, total/usable RAM, discrete/unified GPU & VRAM,
and free disk space — then scores every manifest LLM to recommend optimal models and
exact ``llama.cpp`` launch flags for both desktop workstations and mobile devices.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from frogger_backend.core.config import is_sbc_hardware
from frogger_backend.core.thermal import read_system_memory_gb

_PROBE_LOCK = threading.Lock()
_CACHED_HW: dict[str, Any] | None = None
_CACHED_AT: float = 0.0
_CACHE_TTL_SEC = 60.0

TARGET_PROFILES: dict[str, dict[str, Any]] = {
    "auto": {"label": "This Host (Auto-Detected)"},
    "desktop_12gb_32gb": {
        "label": "Desktop (12GB GPU + 32GB RAM)",
        "form_factor": "desktop",
        "is_mobile": False,
        "ram_total_gb": 32.0,
        "ram_usable_gb": 29.0,
        "vram_gb": 12.0,
        "gpu_name": "RX 6700 XT / 12GB GPU",
        "unified_memory": False,
        "backend": "vulkan",
    },
    "mobile_12gb": {
        "label": "Phone (12GB Flagship Android)",
        "form_factor": "mobile",
        "is_mobile": True,
        "ram_total_gb": 12.0,
        "ram_usable_gb": 5.5,
        "os_reserve_gb": 4.5,
        "vram_gb": 5.5,
        "gpu_name": "Adreno / Mobile NPU (Unified)",
        "unified_memory": True,
        "backend": "vulkan",
    },
    "mobile_8gb": {
        "label": "Phone (8GB Edge Mobile)",
        "form_factor": "mobile",
        "is_mobile": True,
        "ram_total_gb": 8.0,
        "ram_usable_gb": 3.4,
        "os_reserve_gb": 3.8,
        "vram_gb": 3.4,
        "gpu_name": "Mobile GPU / NPU (Unified)",
        "unified_memory": True,
        "backend": "vulkan",
    },
    "apple_16gb": {
        "label": "Mac (16GB Apple Silicon)",
        "form_factor": "desktop",
        "is_mobile": False,
        "ram_total_gb": 16.0,
        "ram_usable_gb": 12.0,
        "vram_gb": 12.0,
        "gpu_name": "Apple Silicon Unified Metal",
        "unified_memory": True,
        "backend": "metal",
    },
}


def _is_android_env() -> bool:
    if os.environ.get("ANDROID_ROOT") or os.environ.get("ANDROID_DATA") or os.environ.get("TERMUX_VERSION"):
        return True
    return sys.platform == "linux" and Path("/system/build.prop").exists()


def _run_quick_cmd(cmd: list[str], timeout: float = 2.5) -> str:
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if res.returncode == 0:
            return (res.stdout or "").strip()
    except Exception:
        pass
    return ""


def _probe_gpu_windows() -> tuple[str, float, str]:
    """Return (gpu_name, vram_gb, preferred_backend) on Windows using 64-bit registry + CIM."""
    ps_script = (
        "$bestName=''; $bestBytes=0; "
        "Get-ItemProperty -Path 'HKLM:\\SYSTEM\\ControlSet001\\Control\\Class\\{4d36e968-e325-11ce-bfc1-08002be10318}\\0*' "
        "-ErrorAction SilentlyContinue | ForEach-Object { "
        "$n = $_.'DriverDesc'; $mem = $_.'HardwareInformation.qwMemorySize'; $bytes = 0; "
        "if ($mem -is [int64] -or $mem -is [uint64] -or $mem -is [int32]) { $bytes = [uint64]$mem } "
        "elseif ($mem -is [byte[]] -and $mem.Length -ge 8) { $bytes = [System.BitConverter]::ToUInt64($mem, 0) } "
        "elseif ($mem -is [byte[]] -and $mem.Length -ge 4) { $bytes = [uint64][System.BitConverter]::ToUInt32($mem, 0) }; "
        "if ($n -and $bytes -gt $bestBytes) { $bestName=$n; $bestBytes=$bytes } "
        "}; "
        "if (-not $bestName) { "
        "$vc = Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | "
        "Sort-Object AdapterRAM -Descending | Select-Object -First 1; "
        "if ($vc) { $bestName=$vc.Name; if ($vc.AdapterRAM) { $bestBytes=[int64]$vc.AdapterRAM } } "
        "}; "
        'Write-Output "$bestName|$bestBytes"'
    )
    raw = _run_quick_cmd(["powershell", "-NoProfile", "-Command", ps_script], timeout=3.5)
    if "|" in raw:
        name, _, bstr = raw.partition("|")
        name = name.strip()
        try:
            vram_gb = round(int(bstr.strip()) / (1024**3), 1)
        except Exception:
            vram_gb = 0.0
        low = name.lower()
        if "nvidia" in low or "rtx" in low or "gtx" in low:
            backend = "vulkan"
        elif "amd" in low or "radeon" in low:
            backend = "vulkan"
        else:
            backend = "vulkan"
        return name or "Windows GPU", vram_gb, backend
    return "Windows GPU", 0.0, "vulkan"


def _probe_gpu_linux(ram_total_gb: float, is_sbc: bool) -> tuple[str, float, str]:
    nvsmi = _run_quick_cmd(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    if nvsmi and "," in nvsmi:
        first = nvsmi.splitlines()[0]
        gname, _, mb = first.partition(",")
        try:
            return gname.strip(), round(float(mb.strip()) / 1024.0, 1), "cuda"
        except Exception:
            pass
    for vram_file in sorted(Path("/sys/class/drm").glob("card*/device/mem_info_vram_total")):
        try:
            b = int(vram_file.read_text(encoding="utf-8").strip())
            if b > 0:
                return "AMD / DRM Vulkan GPU", round(b / (1024**3), 1), "vulkan"
        except Exception:
            continue
    if is_sbc:
        return "ARM Mali + Zhouyi Z3 NPU", round(ram_total_gb * 0.75, 1), "vulkan"
    return "Linux CPU / Vulkan", 0.0, "vulkan"


def _probe_gpu_darwin(ram_total_gb: float, arch: str) -> tuple[str, float, str, bool]:
    unified = "arm" in arch.lower() or "aarch64" in arch.lower()
    gpu_name = "Apple Silicon Unified GPU" if unified else "macOS GPU"
    vram_gb = round(ram_total_gb * 0.75, 1) if unified else 0.0
    backend = "metal" if unified else "cpu"
    return gpu_name, vram_gb, backend, unified


def detect_host_hardware(*, models_dir: Path | None = None, force_refresh: bool = False) -> dict[str, Any]:
    """Detect real CPU, RAM, GPU/VRAM, OS form-factor, and disk space on the host."""
    global _CACHED_HW, _CACHED_AT
    now = time.time()
    with _PROBE_LOCK:
        if not force_refresh and _CACHED_HW is not None and (now - _CACHED_AT) < _CACHE_TTL_SEC:
            return dict(_CACHED_HW)

    sys_name = platform.system()
    arch = platform.machine()
    ram_total_gb, ram_used_gb, _ = read_system_memory_gb()
    if ram_total_gb <= 0:
        ram_total_gb = 16.0
    is_sbc = is_sbc_hardware()
    is_android = _is_android_env()

    unified_memory = is_sbc or is_android
    gpu_name = "CPU / Vulkan"
    vram_gb = 0.0
    backend = "vulkan"

    if sys_name == "Windows":
        gpu_name, vram_gb, backend = _probe_gpu_windows()
    elif sys_name == "Darwin":
        gpu_name, vram_gb, backend, unified_memory = _probe_gpu_darwin(ram_total_gb, arch)
    else:
        gpu_name, vram_gb, backend = _probe_gpu_linux(ram_total_gb, is_sbc)

    disk_root = models_dir if (models_dir and models_dir.exists()) else Path.home()
    try:
        storage_free_gb = round(shutil.disk_usage(disk_root).free / (1024**3), 1)
    except OSError:
        storage_free_gb = 0.0

    # Usable memory budget calculation
    if is_android:
        form_factor = "mobile"
        os_reserve_gb = 4.5 if ram_total_gb >= 10.0 else 3.5
        # Leave margin before Android low-memory killer terminates heavy allocations
        ram_usable_gb = round(max(1.5, min(ram_total_gb - os_reserve_gb, ram_total_gb * 0.52)), 1)
        vram_gb = ram_usable_gb
    elif is_sbc:
        form_factor = "sbc"
        os_reserve_gb = 2.0
        ram_usable_gb = round(max(2.0, ram_total_gb - os_reserve_gb), 1)
    else:
        form_factor = "desktop"
        os_reserve_gb = min(4.0, round(ram_total_gb * 0.14, 1))
        ram_usable_gb = round(max(2.0, ram_total_gb - os_reserve_gb), 1)

    hw = {
        "platform": sys_name,
        "arch": arch,
        "cpu_cores": os.cpu_count() or 4,
        "form_factor": form_factor,
        "is_sbc": is_sbc,
        "is_mobile": is_android,
        "gpu_name": gpu_name,
        "vram_gb": vram_gb,
        "unified_memory": unified_memory,
        "backend": backend,
        "ram_total_gb": round(ram_total_gb, 1),
        "ram_used_gb": round(ram_used_gb, 1),
        "ram_usable_gb": ram_usable_gb,
        "os_reserve_gb": os_reserve_gb,
        "storage_free_gb": storage_free_gb,
    }
    with _PROBE_LOCK:
        _CACHED_HW = dict(hw)
        _CACHED_AT = now
    return hw


def _build_llama_launch_args(model: dict[str, Any], target: dict[str, Any]) -> list[str]:
    """Compute recommended llama-server flags tailored to the target device & model."""
    args: list[str] = []
    extra = [str(x) for x in (model.get("llama_extra_args") or []) if str(x).strip()]
    for flag in extra:
        if flag not in args:
            args.append(flag)

    est_ram = float(model.get("est_ram_gb") or 0.0)
    vram_gb = float(target.get("vram_gb") or 0.0)
    ram_total_gb = float(target.get("ram_total_gb") or 16.0)
    ple_gb = float(model.get("ple_size_gb") or 0.0)
    form = str(target.get("form_factor") or "desktop")

    if "--flash-attn" not in args:
        args.append("--flash-attn")

    kv = str(model.get("kv_cache_type") or "q8_0")
    if kv and kv != "none":
        args.extend(["-ctk", kv, "-ctv", kv])

    # Context sizing by memory ceiling
    rec_ctx = int(model.get("recommended_ctx") or 16384)
    if form == "mobile":
        ctx = min(rec_ctx, 8192 if est_ram >= 4.0 else 16384)
    elif est_ram > (vram_gb + ram_total_gb * 0.55):
        ctx = min(rec_ctx, 16384)
    else:
        ctx = rec_ctx
    args.extend(["-c", str(ctx)])

    # Automatic PLE offload for 32GB hosts running heavy PLE models (e.g. Qwen4 Unbound)
    if ple_gb > 0 and ram_total_gb <= 40.0:
        if "-ot" not in args:
            args.extend(["-ot", "per_layer_token_embd=CPU"])

    # GPU layer offload hint for discrete GPU setups
    if not target.get("unified_memory") and vram_gb > 0:
        args.extend(["-ngl", "99" if est_ram <= vram_gb + 4.5 else "48"])
    elif target.get("unified_memory"):
        args.extend(["-ngl", "99"])

    return args


def _score_llm_for_target(model: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    est = float(model.get("est_ram_gb") or 0.0)
    mid = str(model.get("id") or "")
    form = str(target.get("form_factor") or "desktop")
    vram_gb = float(target.get("vram_gb") or 0.0)
    ram_total = float(target.get("ram_total_gb") or 16.0)
    ram_usable = float(target.get("ram_usable_gb") or ram_total * 0.85)
    unified = bool(target.get("unified_memory"))
    ple_gb = float(model.get("ple_size_gb") or 0.0)
    has_audio = "Audio" in (model.get("modalities") or [])

    # Total pool available for discrete GPU + host RAM vs unified phone/Mac
    combined_pool = ram_usable if unified else (ram_usable + min(vram_gb, est) * 0.75)

    if form == "mobile":
        if est <= ram_usable * 0.68:
            fit_tier = "optimal"
            fit_note = f"Fits comfortably inside ~{ram_usable:.1f} GB mobile budget."
        elif est <= ram_usable:
            fit_tier = "tight"
            fit_note = f"Fits on {ram_total:.0f} GB mobile at moderate context (~8-16K) to avoid OS kill."
        else:
            fit_tier = "too_large"
            fit_note = f"Too large (~{est:.1f} GB) for {ram_total:.0f} GB mobile (~{ram_usable:.1f} GB usable after Android OS)."
    else:
        crowds_host = (not unified) and ram_total <= 36.0 and est >= (ram_total + 1.5)
        if est <= max(vram_gb - 0.5, 0.0) or (unified and est <= ram_usable * 0.72):
            fit_tier = "optimal"
            fit_note = "Fits in GPU/unified memory at full speed."
        elif not unified and vram_gb >= 10.0 and est <= (vram_gb + 6.0) and est <= ram_usable:
            fit_tier = "optimal"
            spill = max(0.0, round(est - vram_gb + 1.5, 1))
            fit_note = f"Nearly full GPU residency (~{spill} GB DDR spill) — very fast."
        elif not crowds_host and (est <= ram_usable or (ple_gb > 0 and est <= combined_pool)):
            fit_tier = "spill_fit" if ple_gb == 0 else "tight"
            if ple_gb > 0 and ram_total <= 40.0:
                fit_note = (
                    f"Needs -ot per_layer_token_embd=CPU (~{ple_gb:.1f} GB PLE offload); fits {vram_gb:.0f}GB VRAM + {ram_total:.0f}GB RAM."
                )
            else:
                fit_note = f"Splits cleanly across {vram_gb:.0f} GB GPU + {ram_total:.0f} GB RAM."
        else:
            fit_tier = "too_large"
            if ple_gb > 0 and crowds_host:
                fit_note = (
                    f"Crowds {ram_total:.0f} GB system RAM (~{est:.1f} GB + {ple_gb:.1f} GB PLE); use Q3_K_M or IQ4_XS with -ot per_layer_token_embd=CPU."
                )
            else:
                fit_note = f"Exceeds ~{ram_total:.0f} GB host RAM + GPU pool cleanly."

    fit_labels = {
        "optimal": "Optimal Fit",
        "spill_fit": "GPU + RAM Split",
        "tight": "Tight / CPU Offload",
        "too_large": "Too Large",
    }
    fit_mult = {
        "optimal": 1.0,
        "spill_fit": 0.90,
        "tight": 0.65,
        "too_large": 0.0,
    }.get(fit_tier, 0.5)

    # Model family capability baselines (aligned with Frogger desktop & mobile benchmarks)
    if "gemma-4-26b" in mid:
        base_overall, base_coding, base_voice = 82.0, 74.0, 78.0
    elif "qwen3.6-35b" in mid:
        base_overall, base_coding, base_voice = 79.0, 90.0, 62.0
    elif "qwen4-35b" in mid:
        base_overall, base_coding, base_voice = 70.0, 77.0, 56.0
    elif "qwen3.5-4b" in mid:
        base_overall, base_coding, base_voice = 54.0, 60.0, 40.0
    elif "gemma-4-e4b" in mid:
        base_overall, base_coding, base_voice = 48.0, 42.0, 76.0
    elif "gemma-4-e2b" in mid:
        base_overall, base_coding, base_voice = 40.0, 34.0, 74.0
    elif "qwen3.5-2b" in mid:
        base_overall, base_coding, base_voice = 34.0, 36.0, 28.0
    else:
        tier_val = 70.0 if est >= 12.0 else 48.0 if est >= 2.5 else 34.0
        base_overall = tier_val
        base_coding = tier_val + (8.0 if "qwen" in mid else 0.0)
        base_voice = tier_val + (22.0 if has_audio else 0.0)

    # Slight speed/thermal tiebreaker, especially on battery-constrained mobile devices
    eff_bonus = max(0.0, (14.0 - est * 1.8) if form == "mobile" else (12.0 - est * 0.25))
    overall_score = round((base_overall + eff_bonus) * fit_mult, 1)
    coding_score = round((base_coding + eff_bonus * 0.6) * fit_mult, 1)
    voice_score = round((base_voice + (10.0 if form == "mobile" and "e2b" in mid and est > ram_usable * 0.8 else eff_bonus * 0.5)) * fit_mult, 1)

    launch_args = _build_llama_launch_args(model, target)
    return {
        **model,
        "fit_tier": fit_tier,
        "fit_label": fit_labels.get(fit_tier, fit_tier),
        "fit_score": overall_score,
        "fit_note": fit_note,
        "recommended_args": launch_args,
        "recommended_cli": "llama-server " + " ".join(launch_args),
        "scores": {
            "overall": overall_score,
            "coding": coding_score,
            "voice": voice_score,
        },
    }


def analyze_host_models(
    inventory: list[dict[str, Any]],
    *,
    profile: str = "auto",
    models_dir: Path | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Analyze host hardware (or selected target profile) and recommend best LLMs."""
    hw = detect_host_hardware(models_dir=models_dir, force_refresh=force_refresh)
    prof_key = str(profile or "auto").strip()
    if prof_key != "auto" and prof_key in TARGET_PROFILES:
        spec = TARGET_PROFILES[prof_key]
        target = {
            **hw,
            **spec,
            "id": prof_key,
            "profile_id": prof_key,
            "is_simulated": True,
        }
    else:
        prof_key = "auto"
        target = {
            **hw,
            "id": "auto",
            "profile_id": "auto",
            "label": (
                f"{hw['platform']} · {hw['gpu_name']}"
                + (f" ({hw['vram_gb']:.1f} GB VRAM)" if hw["vram_gb"] > 0 and not hw["unified_memory"] else "")
                + f" + {hw['ram_total_gb']:.1f} GB RAM"
            ),
            "is_simulated": False,
        }

    llms = [m for m in inventory if m.get("role") == "llm"]
    scored = [_score_llm_for_target(m, target) for m in llms]
    eligible = [m for m in scored if m["fit_tier"] != "too_large"] or scored

    best_overall = max(eligible, key=lambda m: m["scores"]["overall"], default=None)
    best_coding = max(eligible, key=lambda m: m["scores"]["coding"], default=best_overall)
    best_voice = max(eligible, key=lambda m: m["scores"]["voice"], default=best_overall)

    # Also compute mobile-companion picks explicitly for phone pairing
    mobile_target = TARGET_PROFILES["mobile_12gb"]
    mobile_scored = [
        _score_llm_for_target(m, mobile_target)
        for m in llms
        if "mobile" in (m.get("form_factors") or [])
    ]
    mobile_eligible = [m for m in mobile_scored if m["fit_tier"] != "too_large"] or mobile_scored
    mobile_smartest = max(mobile_eligible, key=lambda m: m["scores"]["coding"], default=None)
    mobile_voice = max(mobile_eligible, key=lambda m: m["scores"]["voice"], default=mobile_smartest)

    return {
        "hardware": hw,
        "target_profile": target,
        "available_profiles": [
            {"id": k, "label": v["label"]} for k, v in TARGET_PROFILES.items()
        ],
        "recommendations": {
            "best_overall": best_overall,
            "best_coding": best_coding,
            "best_voice": best_voice,
            "mobile_smartest": mobile_smartest,
            "mobile_voice": mobile_voice,
        },
        "scored_models": sorted(
            scored,
            key=lambda m: (
                {"optimal": 0, "spill_fit": 1, "tight": 2, "too_large": 3}.get(m["fit_tier"], 9),
                -m["scores"]["overall"],
            ),
        ),
    }


__all__ = [
    "TARGET_PROFILES",
    "analyze_host_models",
    "detect_host_hardware",
]
