# Frogger Desktop & Cross-Platform Guide (Windows, macOS, Linux)

Frogger runs natively as a standalone desktop AI workstation on **Windows, macOS, and Linux** — with optional **Wi-Fi / LAN device access** so phones, tablets, or other PCs on your local network can connect to your PC's Frogger instance.

## Architecture

- **`desktop/src-tauri/`** — Tauri v2 native window & system tray app. Picks collision-free ports, spawns `frogger-api` (and `llama-server` when an active GGUF model is installed), waits for `/api/v1/health`, and keeps serving in the background tray when closed.
- **`backend/src/frogger_backend/core/config.py` + `desktop_config.py`** — Automatically resolves OS-native data directories (`%LOCALAPPDATA%\Frogger` on Windows, `~/Library/Application Support/Frogger` on macOS, `~/.local/share/frogger` on Linux, and `/data` on Orange Pi 6 Plus SBCs).
- **`backend/src/frogger_backend/core/lan.py`** — Opt-in Wi-Fi / LAN access gate (`LanGateMiddleware`), active LAN IPv4 discovery, optional mDNS (`zeroconf`), and 6-digit PIN pairing for remote devices.
- **`backend/src/frogger_backend/core/thermal.py` + `thermal_desktop.py`** — Cross-platform CPU, memory, and thermal telemetry via Linux `sysfs` or `psutil`.
- **`backend/src/frogger_backend/orchestrator/runners/npu_desktop_guard.py`** — Detects CIX Sky1 SBCs vs. desktop PCs (`metal` on macOS, `vulkan` on Windows/Linux).
- **`backend/src/frogger_backend/orchestrator/runners/diffusion_desktop.py`** — Cross-platform `sd-cli` runner for local images and 5-second Wan 2.1/2.2 video clips.

## Running Locally (Live Dev Preview)

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\pip install -e ".[dev,lan]"
# macOS/Linux: .venv/bin/pip install -e ".[dev,lan]"

# Start with auto-reload (binds 0.0.0.0:8420; LAN stays gated until enabled in Settings -> Wi-Fi & Devices)
uvicorn frogger_backend.app:app --host 0.0.0.0 --port 8420 --reload
```

Open `http://127.0.0.1:8420` on your PC. To connect from a phone or tablet on the same Wi-Fi network:
1. Open **Settings → Wi-Fi & Devices** on the PC.
2. Enable **Allow Wi-Fi / LAN Connections**.
3. Open one of the displayed LAN URLs (e.g. `http://192.168.x.x:8420`) on your phone and enter the **6-digit Pairing PIN**.

## Building the Tauri v2 Desktop Installer

1. Place platform `llama-server-$TARGET_TRIPLE` (and optional `sd-cli-$TARGET_TRIPLE`) binaries in `desktop/src-tauri/binaries/`.
2. Build the Python backend sidecar:
   ```bash
   pip install pyinstaller "./backend[lan]"
   # Windows (PowerShell):
   pyinstaller --onefile --name "frogger-api-$(rustc --print host-tuple)" `
     --add-data "ui/stitch_export;ui/stitch_export" `
     --add-data "backend/config/models_manifest.json;backend/config" `
     backend/src/frogger_backend/desktop_entry.py
   ```
3. Run `cargo tauri build` inside `desktop/`.
