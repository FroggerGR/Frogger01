"""Hardware inspection & smart model advisor for Frogger 1 (PC, SBC, Spark, and Mobile).

Detects the current host's OS, CPU cores, total/usable RAM, discrete/unified GPU & VRAM
(including CUDA SM121 / GB10 Blackwell, CUDA, Vulkan, Metal, CPU), Zhouyi NPU devices,
and free NVMe/disk space — assigns a host tier (T1..T5), scores every manifest model
(LLMs + media/audio/music/sfx) with 6 GB OS headroom gating, and resolves presets.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from frogger_backend.core.config import get_config, is_sbc_hardware
from frogger_backend.core.thermal import read_system_memory_gb

_PROBE_LOCK = threading.Lock()
_CACHED_HW: dict[str, Any] | None = None
_CACHED_AT: float = 0.0
_CACHE_TTL_SEC = 60.0

OS_HEADROOM_DESKTOP_GB = 6.0

TARGET_PROFILES: dict[str, dict[str, Any]] = {
    "auto": {"label": "This Host (Auto-Detected)"},
    "desktop_12gb_32gb": {
        "label": "Desktop (12GB GPU + 32GB RAM)",
        "form_factor": "desktop",
        "is_mobile": False,
        "ram_total_gb": 32.0,
        "ram_usable_gb": 26.0,
        "os_reserve_gb": 6.0,
        "vram_gb": 12.0,
        "gpu_name": "RX 6700 XT / 12GB GPU",
        "unified_memory": False,
        "backend": "vulkan",
        "host_tier": "T2",
    },
    "spark_128gb": {
        "label": "DGX Spark / Workstation (128GB Unified GB10)",
        "form_factor": "desktop",
        "is_mobile": False,
        "ram_total_gb": 128.0,
        "ram_usable_gb": 122.0,
        "os_reserve_gb": 6.0,
        "vram_gb": 122.0,
        "gpu_name": "NVIDIA GB10 Blackwell (SM121 Unified)",
        "unified_memory": True,
        "backend": "cuda_sm121",
        "cuda_sm121": True,
        "host_tier": "T4",
    },
    "appliance_32g": {
        "label": "Frogger Appliance (32GB Unified + Zhouyi NPU)",
        "form_factor": "sbc",
        "is_mobile": False,
        "is_sbc": True,
        "ram_total_gb": 32.0,
        "ram_usable_gb": 26.0,
        "os_reserve_gb": 6.0,
        "vram_gb": 24.0,
        "gpu_name": "ARM Mali + Zhouyi Z3 NPU (32GB)",
        "unified_memory": True,
        "backend": "vulkan",
        "zhouyi_npu": True,
        "host_tier": "T2",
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
        "host_tier": "T1",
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
        "host_tier": "T1",
    },
    "apple_16gb": {
        "label": "Mac (16GB Apple Silicon)",
        "form_factor": "desktop",
        "is_mobile": False,
        "ram_total_gb": 16.0,
        "ram_usable_gb": 10.0,
        "os_reserve_gb": 6.0,
        "vram_gb": 10.0,
        "gpu_name": "Apple Silicon Unified Metal",
        "unified_memory": True,
        "backend": "metal",
        "host_tier": "T1",
    },
}

DEFAULT_PRESET_SPECS: dict[str, dict[str, Any]] = {
    "spark_max_creator": {
        "id": "spark_max_creator",
        "label": "Spark Max Creator (128 GB)",
        "target_tier": "T4",
        "model_ids": [
            "qwen35-122b-a10b-aggressive",
            "mistral-small-4-119b-abliterated",
            "qwen-image-2.1-heretic",
            "ltx-2.5-heretic-bundle",
            "kandinsky-6.0-pro",
            "ace-step-v1-3.5b",
            "stable-audio-open-small",
            "moonshine-v2-npu",
            "kokoro-82m-npu",
            "phonon-31m-en",
        ],
    },
    "spark_fast_coder": {
        "id": "spark_fast_coder",
        "label": "Spark Fast Coder (64-128 GB)",
        "target_tier": "T4",
        "model_ids": [
            "gpt-oss-120b-abliterated",
            "qwen38-27b-heretic",
            "qwen3.6-35b-a3b-abliterated-mtp",
            "chroma1-hd",
            "moonshine-v2-npu",
            "kokoro-82m-npu",
            "phonon-31m-en",
        ],
    },
    "appliance_32g_balanced": {
        "id": "appliance_32g_balanced",
        "label": "Appliance 32 GB Balanced",
        "target_tier": "T2",
        "model_ids": [
            "gemma-4-26b-a4b-qat-q4_0-abliterated",
            "qwen3.6-35b-a3b-abliterated-mtp",
            "qwen4-35b-a3b-uncensored",
            "z-image-turbo",
            "flux2-klein-4b",
            "wan22-a14b-high",
            "wan22-a14b-low",
            "ace-step-1.5",
            "stable-audio-open-small",
            "moonshine-v2-npu",
            "kokoro-82m-npu",
            "phonon-31m-en",
        ],
    },
    "edge_16g_lite": {
        "id": "edge_16g_lite",
        "label": "Edge 16 GB Lite",
        "target_tier": "T1",
        "model_ids": [
            "qwen3.5-4b-abliterated",
            "qwen3.5-2b-abliterated",
            "qwen35-9b-aggressive",
            "z-image-turbo",
            "flux2-klein-4b",
            "moonshine-v2-npu",
            "kokoro-82m-npu",
            "phonon-31m-en",
        ],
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


def _detect_zhouyi_npu() -> tuple[bool, list[str]]:
    """Detect Zhouyi Z3 NPU device nodes under /dev/aipu*."""
    try:
        dev_dir = Path("/dev")
        if not dev_dir.is_dir():
            return False, []
        nodes = sorted(str(p) for p in dev_dir.glob("aipu*"))
        return bool(nodes), nodes
    except OSError:
        return False, []


def _classify_host_tier(ram_total_gb: float, cluster_nodes: int = 1) -> str:
    """Assign T1..T5 tier based on host memory and multi-node cluster count."""
    if cluster_nodes > 1:
        return "T5"
    if ram_total_gb >= 112.0:
        return "T4"
    if ram_total_gb >= 56.0:
        return "T3"
    if ram_total_gb >= 24.0:
        return "T2"
    return "T1"


def _probe_nvidia_smi(ram_total_gb: float) -> tuple[str, float, str, str, bool] | None:
    """Return (gpu_name, vram_gb, backend, compute_cap, unified_memory) if nvidia-smi responds."""
    nvsmi = _run_quick_cmd(
        ["nvidia-smi", "--query-gpu=name,memory.total,compute_cap", "--format=csv,noheader,nounits"]
    )
    if not nvsmi:
        nvsmi = _run_quick_cmd(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    if not nvsmi or "," not in nvsmi:
        return None

    first = nvsmi.splitlines()[0]
    parts = [p.strip() for p in first.split(",")]
    gname = parts[0] if parts else "NVIDIA GPU"
    mb_str = parts[1] if len(parts) > 1 else "0"
    cap_str = parts[2] if len(parts) > 2 else ""

    low = gname.lower()
    is_gb10_or_spark = "gb10" in low or "spark" in low
    is_blackwell = is_gb10_or_spark or "blackwell" in low
    cap_val = 0.0
    if cap_str:
        try:
            cap_val = float(cap_str)
        except ValueError:
            cap_val = 0.0

    is_sm121 = cap_val >= 12.0 or is_blackwell
    backend = "cuda_sm121" if is_sm121 else "cuda"

    vram_gb = 0.0
    try:
        vram_gb = round(float(mb_str) / 1024.0, 1)
    except ValueError:
        vram_gb = 0.0

    if vram_gb <= 0.0 and is_gb10_or_spark:
        vram_gb = round(max(2.0, ram_total_gb - OS_HEADROOM_DESKTOP_GB), 1)

    return gname, vram_gb, backend, cap_str, is_gb10_or_spark


def _probe_gpu_windows(ram_total_gb: float) -> tuple[str, float, str, str, bool]:
    """Return (gpu_name, vram_gb, preferred_backend, compute_cap, unified_memory) on Windows."""
    nv = _probe_nvidia_smi(ram_total_gb)
    if nv is not None:
        return nv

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
        if not name or "microsoft basic" in low or vram_gb <= 0.0:
            return name or "Windows CPU", vram_gb, "cpu", "", False
        return name, vram_gb, "vulkan", "", False
    return "Windows CPU", 0.0, "cpu", "", False


def _probe_gpu_linux(ram_total_gb: float, is_sbc: bool) -> tuple[str, float, str, str, bool]:
    nv = _probe_nvidia_smi(ram_total_gb)
    if nv is not None:
        return nv
    for vram_file in sorted(Path("/sys/class/drm").glob("card*/device/mem_info_vram_total")):
        try:
            b = int(vram_file.read_text(encoding="utf-8").strip())
            if b > 0:
                return "AMD / DRM Vulkan GPU", round(b / (1024**3), 1), "vulkan", "", False
        except Exception:
            continue
    if is_sbc:
        return "ARM Mali + Zhouyi Z3 NPU", round(ram_total_gb * 0.75, 1), "vulkan", "", True
    if Path("/dev/dri/renderD128").exists():
        return "Linux DRM / Vulkan GPU", 0.0, "vulkan", "", False
    return "Linux CPU", 0.0, "cpu", "", False


def _probe_gpu_darwin(ram_total_gb: float, arch: str) -> tuple[str, float, str, str, bool]:
    unified = "arm" in arch.lower() or "aarch64" in arch.lower()
    gpu_name = "Apple Silicon Unified GPU" if unified else "macOS GPU"
    vram_gb = round(ram_total_gb * 0.75, 1) if unified else 0.0
    backend = "metal" if unified else "cpu"
    return gpu_name, vram_gb, backend, "", unified


def detect_host_hardware(*, models_dir: Path | None = None, force_refresh: bool = False) -> dict[str, Any]:
    """Detect real CPU, RAM, GPU/VRAM, backend, NPU, host tier, and disk space on the host."""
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
    zhouyi_npu, npu_devices = _detect_zhouyi_npu()

    unified_memory = is_sbc or is_android
    gpu_name = "CPU"
    vram_gb = 0.0
    backend = "cpu"
    compute_cap = ""

    if sys_name == "Windows":
        gpu_name, vram_gb, backend, compute_cap, gpu_unified = _probe_gpu_windows(ram_total_gb)
        unified_memory = unified_memory or gpu_unified
    elif sys_name == "Darwin":
        gpu_name, vram_gb, backend, compute_cap, unified_memory = _probe_gpu_darwin(ram_total_gb, arch)
    else:
        gpu_name, vram_gb, backend, compute_cap, gpu_unified = _probe_gpu_linux(ram_total_gb, is_sbc)
        unified_memory = unified_memory or gpu_unified

    disk_root = models_dir if (models_dir and models_dir.exists()) else Path.home()
    try:
        storage_free_gb = round(shutil.disk_usage(disk_root).free / (1024**3), 1)
    except OSError:
        storage_free_gb = 0.0

    # Usable memory budget calculation with 6 GB OS headroom on desktop/workstation hosts
    if is_android:
        form_factor = "mobile"
        os_reserve_gb = 4.5 if ram_total_gb >= 10.0 else 3.5
        ram_usable_gb = round(max(1.5, min(ram_total_gb - os_reserve_gb, ram_total_gb * 0.52)), 1)
        vram_gb = ram_usable_gb
    elif is_sbc:
        form_factor = "sbc"
        os_reserve_gb = min(OS_HEADROOM_DESKTOP_GB, round(max(2.0, ram_total_gb * 0.19), 1))
        ram_usable_gb = round(max(2.0, ram_total_gb - os_reserve_gb), 1)
    else:
        form_factor = "desktop"
        os_reserve_gb = OS_HEADROOM_DESKTOP_GB if ram_total_gb >= 10.0 else round(ram_total_gb * 0.35, 1)
        ram_usable_gb = round(max(2.0, ram_total_gb - os_reserve_gb), 1)

    try:
        cluster_nodes = max(1, int(os.environ.get("FROGGER_CLUSTER_NODES", "1") or "1"))
    except ValueError:
        cluster_nodes = 1
    host_tier = _classify_host_tier(ram_total_gb, cluster_nodes=cluster_nodes)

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
        "cuda_sm121": backend == "cuda_sm121",
        "compute_capability": compute_cap,
        "zhouyi_npu": zhouyi_npu,
        "npu_devices": npu_devices,
        "host_tier": host_tier,
        "cluster_nodes": cluster_nodes,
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


def _resolve_effective_runtime_backend(model: dict[str, Any], target: dict[str, Any]) -> str:
    """Resolve effective runtime backend, enforcing llama_cpp for gpt-oss-120b on cuda_sm121."""
    mid = str(model.get("id") or "")
    target_backend = str(target.get("backend") or "vulkan").lower()
    is_sm121 = target_backend == "cuda_sm121" or bool(target.get("cuda_sm121"))

    force_map = model.get("force_backend_on") or {}
    if isinstance(force_map, dict):
        if is_sm121 and "cuda_sm121" in force_map:
            return str(force_map["cuda_sm121"])
        if target_backend in force_map:
            return str(force_map[target_backend])

    if mid == "gpt-oss-120b-abliterated" and is_sm121:
        return "llama_cpp"

    if model.get("runtime_backend"):
        return str(model["runtime_backend"])

    role = str(model.get("role") or "")
    if role == "llm":
        return "llama_cpp"
    if role in ("stt", "tts", "verifier"):
        return "onnx"
    if role in ("music", "sfx"):
        return "audio"
    return "diffusers"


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

    rec_ctx = int(model.get("recommended_ctx") or 16384)
    if form == "mobile":
        ctx = min(rec_ctx, 8192 if est_ram >= 4.0 else 16384)
    elif est_ram > (vram_gb + ram_total_gb * 0.55):
        ctx = min(rec_ctx, 16384)
    else:
        ctx = rec_ctx
    args.extend(["-c", str(ctx)])

    if ple_gb > 0 and ram_total_gb <= 40.0 and "-ot" not in args:
        args.extend(["-ot", "per_layer_token_embd=CPU"])

    if not target.get("unified_memory") and vram_gb > 0:
        args.extend(["-ngl", "99" if est_ram <= vram_gb + 4.5 else "48"])
    elif target.get("unified_memory"):
        args.extend(["-ngl", "99"])

    return args


def _evaluate_gate(
    model: dict[str, Any],
    target: dict[str, Any],
    *,
    fit_tier: str,
    advanced_override: bool = False,
) -> tuple[str, str, bool]:
    """Evaluate green/yellow/red download & launch gate with 6 GB OS headroom."""
    est = float(model.get("est_ram_gb") or 0.0)
    form = str(target.get("form_factor") or "desktop")
    ram_total = float(target.get("ram_total_gb") or 16.0)
    raw_usable = float(target.get("ram_usable_gb") or ram_total * 0.85)
    # Enforce 6 GB OS headroom on non-mobile hosts
    if form == "mobile":
        ram_usable = raw_usable
    else:
        headroom = max(OS_HEADROOM_DESKTOP_GB, float(target.get("os_reserve_gb") or OS_HEADROOM_DESKTOP_GB))
        ram_usable = min(raw_usable, max(2.0, ram_total - headroom)) if ram_total >= 10.0 else raw_usable

    storage_free = float(target.get("storage_free_gb") or 0.0)
    installed = bool(model.get("installed"))
    disk_buf = 2.0 if est >= 2.0 else 0.25
    est_disk = float(model.get("est_disk_gb") or est)
    needed_disk = est_disk + disk_buf
    prof_spec = TARGET_PROFILES.get(str(target.get("profile_id") or ""), {})
    check_disk = (not bool(target.get("is_simulated"))) or ("storage_free_gb" in prof_spec)

    if check_disk and not installed and storage_free > 0.0 and est > 0.0 and storage_free < needed_disk:
        return (
            "red",
            f"Insufficient free disk ({storage_free:.1f} GB free, requires ~{needed_disk:.1f} GB).",
            not advanced_override,
        )

    if fit_tier == "too_large":
        return (
            "red",
            f"Exceeds usable RAM (~{ram_usable:.1f} GB after OS headroom); requires ~{est:.1f} GB.",
            not advanced_override,
        )

    if est <= ram_usable * 0.72 and fit_tier == "optimal":
        return (
            "green",
            f"Fits inside 72% of usable memory ({est:.1f} / {ram_usable:.1f} GB; 6 GB OS headroom preserved).",
            False,
        )

    return (
        "yellow",
        f"Fits via model_lease eviction or RAM/VRAM spill ({est:.1f} GB against {ram_usable:.1f} GB usable).",
        False,
    )


def _score_llm_for_target(
    model: dict[str, Any],
    target: dict[str, Any],
    *,
    advanced_override: bool = False,
) -> dict[str, Any]:
    est = float(model.get("est_ram_gb") or 0.0)
    mid = str(model.get("id") or "")
    form = str(target.get("form_factor") or "desktop")
    vram_gb = float(target.get("vram_gb") or 0.0)
    ram_total = float(target.get("ram_total_gb") or 16.0)
    ram_usable = float(target.get("ram_usable_gb") or ram_total * 0.85)
    unified = bool(target.get("unified_memory"))
    ple_gb = float(model.get("ple_size_gb") or 0.0)
    has_audio = "Audio" in (model.get("modalities") or [])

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

    # Model family capability baselines (aligned with Frogger desktop, mobile, and Spark benchmarks)
    if "qwen35-122b" in mid:
        base_overall, base_coding, base_voice = 96.0, 95.0, 78.0
    elif "mistral-small-4-119b" in mid:
        base_overall, base_coding, base_voice = 94.0, 91.0, 74.0
    elif "gpt-oss-120b" in mid:
        base_overall, base_coding, base_voice = 93.0, 96.0, 70.0
    elif "qwen38-27b-heretic" in mid:
        base_overall, base_coding, base_voice = 78.0, 82.0, 55.0
    elif "gemma-4-26b" in mid:
        base_overall, base_coding, base_voice = 82.0, 74.0, 78.0
    elif "qwen3.6-35b" in mid:
        base_overall, base_coding, base_voice = 79.0, 90.0, 62.0
    elif "qwen4-35b-a3b-uncensored" in mid:
        base_overall, base_coding, base_voice = 74.0, 78.0, 54.0
    elif "qwen4-35b" in mid:
        base_overall, base_coding, base_voice = 70.0, 77.0, 56.0
    elif "qwen35-9b" in mid:
        base_overall, base_coding, base_voice = 66.0, 68.0, 50.0
    elif "qwen3.5-4b" in mid:
        base_overall, base_coding, base_voice = 54.0, 60.0, 40.0
    elif "gemma-4-e4b" in mid:
        base_overall, base_coding, base_voice = 48.0, 42.0, 76.0
    elif "gemma-4-e2b" in mid:
        base_overall, base_coding, base_voice = 40.0, 34.0, 74.0
    elif "qwen3.5-2b" in mid:
        base_overall, base_coding, base_voice = 34.0, 36.0, 28.0
    else:
        tier_val = 88.0 if est >= 60.0 else 70.0 if est >= 12.0 else 48.0 if est >= 2.5 else 34.0
        base_overall = tier_val
        base_coding = tier_val + (8.0 if "qwen" in mid else 0.0)
        base_voice = tier_val + (22.0 if has_audio else 0.0)

    eff_bonus = max(0.0, (14.0 - est * 1.8) if form == "mobile" else (12.0 - est * 0.25))
    overall_score = round((base_overall + eff_bonus) * fit_mult, 1)
    coding_score = round((base_coding + eff_bonus * 0.6) * fit_mult, 1)
    voice_score = round(
        (
            base_voice
            + (10.0 if form == "mobile" and "e2b" in mid and est > ram_usable * 0.8 else eff_bonus * 0.5)
        )
        * fit_mult,
        1,
    )

    gate_status, gate_reason, download_locked = _evaluate_gate(
        model, target, fit_tier=fit_tier, advanced_override=advanced_override
    )
    launch_args = _build_llama_launch_args(model, target)
    return {
        **model,
        "fit_tier": fit_tier,
        "fit_label": fit_labels.get(fit_tier, fit_tier),
        "fit_score": overall_score,
        "fit_note": fit_note,
        "gate_status": gate_status,
        "gate_reason": gate_reason,
        "download_locked": download_locked,
        "advanced_override": bool(advanced_override),
        "hf_gated": bool(model.get("hf_gated", False)),
        "paired_assets": list(model.get("paired_assets") or []),
        "effective_runtime_backend": _resolve_effective_runtime_backend(model, target),
        "recommended_args": launch_args,
        "recommended_cli": "llama-server " + " ".join(launch_args),
        "scores": {
            "overall": overall_score,
            "coding": coding_score,
            "voice": voice_score,
        },
    }


def _score_media_or_audio_for_target(
    model: dict[str, Any],
    target: dict[str, Any],
    *,
    advanced_override: bool = False,
) -> dict[str, Any]:
    """Score non-LLM media, diffusion, video, TTS, STT, music, and SFX models with 6 GB OS headroom."""
    est = float(model.get("est_ram_gb") or 0.0)
    form = str(target.get("form_factor") or "desktop")
    vram_gb = float(target.get("vram_gb") or 0.0)
    ram_total = float(target.get("ram_total_gb") or 16.0)
    raw_usable = float(target.get("ram_usable_gb") or ram_total * 0.85)
    unified = bool(target.get("unified_memory"))
    effective_usable = (
        raw_usable if form == "mobile" else min(raw_usable, max(2.0, ram_total - OS_HEADROOM_DESKTOP_GB))
    )
    combined_pool = effective_usable if unified else (effective_usable + min(vram_gb, est) * 0.75)

    role = str(model.get("role") or "media")
    if role in ("stt", "tts", "verifier") and est <= effective_usable:
        fit_tier = "optimal" if est <= effective_usable * 0.72 else "spill_fit"
        fit_note = f"Lightweight {role.upper()} footprint (~{est:.1f} GB)."
    elif est <= effective_usable * 0.72 and (unified or vram_gb <= 0.0 or est <= max(vram_gb, effective_usable * 0.72)):
        fit_tier = "optimal"
        fit_note = "Fits comfortably in GPU/unified memory alongside 6 GB OS headroom."
    elif est <= effective_usable or (not unified and est <= combined_pool):
        fit_tier = "spill_fit"
        fit_note = f"Fits via model_lease LLM eviction or host RAM spill (~{est:.1f} GB)."
    else:
        fit_tier = "too_large"
        fit_note = f"Exceeds ~{effective_usable:.1f} GB usable memory budget (~{est:.1f} GB required)."

    fit_labels = {
        "optimal": "Optimal Fit",
        "spill_fit": "Lease / RAM Spill",
        "tight": "Tight Fit",
        "too_large": "Too Large",
    }
    fit_mult = {"optimal": 1.0, "spill_fit": 0.85, "tight": 0.65, "too_large": 0.0}.get(fit_tier, 0.5)
    base_score = 80.0 if est >= 20.0 else 65.0 if est >= 5.0 else 55.0
    overall_score = round(base_score * fit_mult, 1)

    gate_status, gate_reason, download_locked = _evaluate_gate(
        model, target, fit_tier=fit_tier, advanced_override=advanced_override
    )
    return {
        **model,
        "fit_tier": fit_tier,
        "fit_label": fit_labels.get(fit_tier, fit_tier),
        "fit_score": overall_score,
        "fit_note": fit_note,
        "gate_status": gate_status,
        "gate_reason": gate_reason,
        "download_locked": download_locked,
        "advanced_override": bool(advanced_override),
        "hf_gated": bool(model.get("hf_gated", False)),
        "paired_assets": list(model.get("paired_assets") or []),
        "effective_runtime_backend": _resolve_effective_runtime_backend(model, target),
        "recommended_args": [],
        "recommended_cli": "",
        "scores": {
            "overall": overall_score,
            "coding": 0.0,
            "voice": overall_score if role in ("stt", "tts", "music", "sfx") else 0.0,
        },
    }


def _score_model_for_target(
    model: dict[str, Any],
    target: dict[str, Any],
    *,
    advanced_override: bool = False,
) -> dict[str, Any]:
    if str(model.get("role") or "") == "llm":
        return _score_llm_for_target(model, target, advanced_override=advanced_override)
    return _score_media_or_audio_for_target(model, target, advanced_override=advanced_override)


def _load_preset_specs() -> dict[str, dict[str, Any]]:
    specs = {k: dict(v) for k, v in DEFAULT_PRESET_SPECS.items()}
    try:
        mpath = get_config().manifest_path
        if mpath.is_file():
            raw = json.loads(mpath.read_text(encoding="utf-8"))
            raw_presets = raw.get("presets") or {}
            if isinstance(raw_presets, dict):
                for pid, pspec in raw_presets.items():
                    if isinstance(pspec, dict):
                        specs[str(pid)] = dict(pspec)
    except Exception:
        pass
    return specs


def resolve_preset_recommendations(
    inventory: list[dict[str, Any]],
    hw: dict[str, Any],
    preset_id: str,
    *,
    advanced_override: bool = False,
) -> dict[str, Any]:
    """Resolve and gate all models belonging to a manifest preset against host hardware."""
    specs = _load_preset_specs()
    spec = specs.get(str(preset_id or "").strip())
    if not spec:
        return {
            "preset_id": preset_id,
            "label": preset_id,
            "target_tier": "",
            "host_tier": hw.get("host_tier", "T1"),
            "compatible": False,
            "error": f"Unknown preset: {preset_id}",
            "models": [],
            "by_role": {},
            "blocked_models": [],
            "warnings": [f"Unknown preset: {preset_id}"],
        }

    inv_by_id = {str(m.get("id")): m for m in inventory if m.get("id")}
    model_ids = [str(mid) for mid in (spec.get("model_ids") or [])]
    if not model_ids:
        model_ids = [str(m["id"]) for m in inventory if preset_id in (m.get("presets") or [])]

    scored_models: list[dict[str, Any]] = []
    for mid in model_ids:
        raw_entry = inv_by_id.get(mid)
        if raw_entry is not None:
            scored_models.append(_score_model_for_target(raw_entry, hw, advanced_override=advanced_override))

    by_role: dict[str, dict[str, Any]] = {}
    blocked: list[str] = []
    warnings: list[str] = []
    for item in scored_models:
        role = str(item.get("role") or "other")
        if item["gate_status"] == "red":
            blocked.append(str(item["id"]))
            warnings.append(f"{item['id']}: {item['gate_reason']}")
        elif item["gate_status"] == "yellow":
            warnings.append(f"{item['id']}: {item['gate_reason']}")
        if item.get("hf_gated"):
            warnings.append(f"{item['id']}: Requires HuggingFace gated token.")
        existing = by_role.get(role)
        if existing is None or (item["gate_status"] != "red" and existing["gate_status"] == "red") or (
            item["fit_score"] > existing["fit_score"] and item["gate_status"] != "red"
        ):
            by_role[role] = item

    has_fit_llm = any(m.get("role") == "llm" and m.get("gate_status") != "red" for m in scored_models)
    return {
        "preset_id": str(spec.get("id") or preset_id),
        "label": str(spec.get("label") or preset_id),
        "target_tier": str(spec.get("target_tier") or ""),
        "host_tier": str(hw.get("host_tier") or _classify_host_tier(float(hw.get("ram_total_gb") or 16.0))),
        "compatible": has_fit_llm and len(blocked) < len(scored_models),
        "models": scored_models,
        "by_role": by_role,
        "blocked_models": blocked,
        "warnings": warnings,
    }


def analyze_host_models(
    inventory: list[dict[str, Any]],
    *,
    profile: str = "auto",
    models_dir: Path | None = None,
    force_refresh: bool = False,
    advanced_override: bool = False,
) -> dict[str, Any]:
    """Analyze host hardware (or selected target profile) and recommend best LLMs & media/audio models."""
    hw = detect_host_hardware(models_dir=models_dir, force_refresh=force_refresh)
    prof_key = str(profile or "auto").strip()
    if prof_key != "auto" and prof_key in TARGET_PROFILES:
        spec = TARGET_PROFILES[prof_key]
        target = {
            **hw,
            **spec,
            "id": prof_key,
            "profile_id": prof_key,
            "cuda_sm121": bool(spec.get("cuda_sm121") or spec.get("backend") == "cuda_sm121"),
            "host_tier": str(
                spec.get("host_tier") or _classify_host_tier(float(spec.get("ram_total_gb") or 16.0))
            ),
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
                + f" + {hw['ram_total_gb']:.1f} GB RAM [{hw['host_tier']}]"
            ),
            "is_simulated": False,
        }

    scored = [_score_model_for_target(m, target, advanced_override=advanced_override) for m in inventory]
    llm_scored = [m for m in scored if m.get("role") == "llm"]
    eligible = [m for m in llm_scored if m["fit_tier"] != "too_large"] or llm_scored

    best_overall = max(eligible, key=lambda m: m["scores"]["overall"], default=None)
    best_coding = max(eligible, key=lambda m: m["scores"]["coding"], default=best_overall)
    best_voice = max(eligible, key=lambda m: m["scores"]["voice"], default=best_overall)

    mobile_target = TARGET_PROFILES["mobile_12gb"]
    llms = [m for m in inventory if m.get("role") == "llm"]
    mobile_scored = [
        _score_llm_for_target(m, mobile_target, advanced_override=advanced_override)
        for m in llms
        if "mobile" in (m.get("form_factors") or [])
    ]
    mobile_eligible = [m for m in mobile_scored if m["fit_tier"] != "too_large"] or mobile_scored
    mobile_smartest = max(mobile_eligible, key=lambda m: m["scores"]["coding"], default=None)
    mobile_voice = max(mobile_eligible, key=lambda m: m["scores"]["voice"], default=mobile_smartest)

    return {
        "hardware": hw,
        "target_profile": target,
        "available_profiles": [{"id": k, "label": v["label"]} for k, v in TARGET_PROFILES.items()],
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
                0 if m.get("role") == "llm" else 1,
                -m["scores"]["overall"],
            ),
        ),
    }


__all__ = [
    "DEFAULT_PRESET_SPECS",
    "OS_HEADROOM_DESKTOP_GB",
    "TARGET_PROFILES",
    "analyze_host_models",
    "detect_host_hardware",
    "resolve_preset_recommendations",
]
