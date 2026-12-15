# Frogger 1 — Offline-First Local AI Workstation & Dynamic Agent Swarm

## Download & Auto-Install (Windows, macOS, Linux)

- **One-Click Installers (GitHub Releases):** Download the native installer for your OS from [**Releases**](https://github.com/FroggerGR/Frogger01/releases):
  - **Windows:** `.exe` / `.msi` installer
  - **macOS (Apple Silicon & Intel):** `.dmg` drag-to-Applications bundle
  - **Linux:** `.AppImage` / `.deb` package
- **One-Line Auto-Installer (downloads & installs automatically):**
  - **Windows (PowerShell):**
    ```powershell
    irm https://raw.githubusercontent.com/FroggerGR/Frogger01/main/scripts/install.ps1 | iex
    ```
  - **macOS / Linux (Terminal):**
    ```bash
    curl -fsSL https://raw.githubusercontent.com/FroggerGR/Frogger01/main/scripts/install.sh | bash
    ```
- **Automatic Host-Aware Model Setup:** On first launch, Frogger 1 inspects your CPU, RAM, GPU/VRAM (or Apple Silicon Unified Memory), and disk space, automatically downloads the best-fit local model for your machine, and keeps all other LLMs, image, and video models available as one-click optional downloads in the chat **Options** menu.

---

Frogger 1 is an **offline-first personal AI workstation** and dynamic agent swarm engineered for both **standard desktops (Windows, macOS, Linux)** and the **Orange Pi 6 Plus (CIX Sky1 ARM64 SoC + Zhouyi Z3 NPU + Mali-G720 GPU)** hardware appliance. See [`README_DESKTOP.md`](README_DESKTOP.md) for the cross-platform Tauri v2 desktop app, local Wi-Fi device sharing, and desktop dev quickstart.

Its purpose is private, resilient local intelligence: every conversation, memory, world-model graph, document index, image/video render, voice call, and sandboxed mini-app runs locally on your hardware with zero mandatory cloud dependency.

---

## 100% Offline-First Philosophy & Local Compute Stack

- **Zero Internet Dependency After Initial Model Sync:** Once weights from `backend/config/models_manifest.json` are on `/data/models`, Frogger 1 operates completely air-gapped over local Wi-Fi AP (`192.168.4.1`), LAN mDNS (`frogger.local`), or direct USB-C Ethernet Gadget (`10.55.0.1`).
- **On-Device Model Stack (Unified Memory Coordinated via `ModelLeaseManager`):**
  - **Primary LLM:** `Qwen4-35B-A3B` (`Q4_K_M` + MTP speculative decoding, `q8_0` KV cache, 32K context) via `llama-server` Vulkan (`frogger-llama.service`) pinned to Cortex-A720 cores.
  - **Local Image & Video:** `FLUX.2 [klein] 4B` (`Q4_K_M`) and `Wan 2.2 A14B` (High/Low-Noise Experts, `Q4_K_S`) via `stable-diffusion.cpp` (`sd-cli`) with automatic LLM stream draining and `/proc/meminfo` RAM floor checks (`10.0 GB` image / `16.0 GB` video).
  - **NPU Voice & Verification:** `Moonshine v2` streaming ASR (~0.6 GB) + `Kokoro-82M` streaming TTS (~0.4 GB) + `NpuAcceleratorRunner` pinned to the **Zhouyi Z3 NPU** (`/dev/aipu`) with automatic **Cortex-A520 (`MIDR 0xd80`)** CPU fallback.
- **Optional Cloud APIs (Explicit Opt-In Only):** In **System & Settings**, you may optionally configure an OpenAI-compatible API key (OpenAI, OpenRouter, Google, Anthropic, or custom endpoint). Keys are stored locally in SQLite and masked in telemetry (`_masked_settings()`); default routing remains **100% Local** (`local_only: true`).

---

## Core Capabilities

- **3D Navigable Personal World Model:** Durable SQLite graph (`wm_entities`, `wm_relations`, `wm_open_loops`, `wm_revisions`, `wm_reflections`) with deterministic 3D spatial clustering, optimistic concurrency (`expected_revision`), idle background reflection, and 5 low-friction agent tools (`wm_read`, `wm_upsert`, `wm_link`, `wm_resolve_loop`, `wm_history`).
- **Hierarchical + Graph Memory:** Multi-level memory hierarchy (L0 raw chunks/episodes → L1 session summaries → L2 domain/project rollups) over chunked SQLite FTS5/BM25 RAG (including `pypdf` extraction and 3-gram Jaccard deduplication) with hybrid `BM25 + Graph Hop + Recency/Importance` scoring and 3 graph tools (`gm_search`, `gm_upsert_node`, `gm_link_nodes`).
- **NPU-Resident Acceleration (`NpuAcceleratorRunner`):** Offloads streaming voice (`Moonshine v2` / `Kokoro-82M`), fast RAG/claim verification, and speculative classification onto the Zhouyi Z3 NPU, degrading cleanly to Cortex-A520 cores so Cortex-A720 and Mali-G720 stay dedicated to LLM/diffusion.
- **Overnight / Deferred Research & Video Storyboard Daemon:** Priority-queued background engine (`urgent`, `normal`, `research_later`, `overnight`) protected by interactive-idle, SoC thermal, and `ModelLeaseManager` RAM gates. Executes two-stage **LLM scene-script → local `FLUX.2` / `Wan 2.2` video rendering** without stalling live chat or voice.
- **Budget-Aware Think Hard Debate Engine:** Structured **`Propose → Critique → Verify → Synthesize`** reasoning pipeline that adapts phase concurrency and token budgets to live `AdaptiveThroughputGate` decode speed (`current_tps`).
- **Non-Verbal Reactive Frog Mascot & OLED Sync:** Strictly non-verbal companion (posture, eye gaze, blinking, orbital halo, and contextual props—never speech bubbles or chatter) synchronized 1-to-1 over `wss://<host>/api/v1/ws` between mobile/desktop browsers and the 256×128 SPI SSD1322 OLED (`os/oled_boot/oled_mascot.py`) with pixel-shift burn-in protection and idle dimming.
- **Universal Tool Registry & Dynamic Agent Swarm:** Progressive tool discovery (`discover_tools`), safe JSON/XML fallback tool parsing (`<frogger_tool>`), priority-aware AIMD local concurrency (`AdaptiveThroughputGate`), and human-in-the-loop Approval Gates.

See [`docs/WORLD_MODEL_AND_TOOLS.md`](docs/WORLD_MODEL_AND_TOOLS.md) for full schemas, formulas, and agent tool JSON examples, and [`docs/MULTI_FROGGER_MESH_ARCHITECTURE.md`](docs/MULTI_FROGGER_MESH_ARCHITECTURE.md) for the future Trusted LAN Mesh architecture specification (**thought exercise only — zero mesh code shipped**).

---

## Security & Risk Model (L0–L4 Capability Matrix)

Frogger 1 enforces strict boundary separation between read-only reasoning, sandboxed mini-apps, and host/codebase access via one canonical matrix (`CAPABILITY_TIERS` in `backend/src/frogger_backend/agent/swarm.py`):

| Tier | Label | Agent Roles | Boundary & Enforcement |
| :--- | :--- | :--- | :--- |
| **L0** | `Read/Reason` | `clone`, `researcher` | Read-only local RAG, World Model / Graph Memory reads, multi-step synthesis. |
| **L1** | `Generate/Sandbox-Light` | `image`, `video`, `voice`, `notebook` | Local `FLUX.2`/`Wan 2.2` media, NPU audio, sandboxed Python notebook cells, World Model / Graph Memory writes. |
| **L2** | `Workspace Write` | `coder` | Build Studio & sandboxed mini-apps isolated under `sandbox/apps/{slug}` with persisted per-app `net: ON/OFF` permission toggles. |
| **L2/L3** | `External Read - Gated Offline` | `browser` | Optional web fetching/browsing; explicitly human-approval gated whenever `cloud_routing_mode` is `local_only` (default). |
| **L3** | `Host Exec - Gated` | `sysop` | Host shell commands always trigger an interactive **Approval Gate** displaying agent name, role, risk tier, and exact command before execution. |
| **L4** | `Self-Code - Gated` | `self_code` | Bounded to repository root (`FROGGER_REPO_DIR` / `/opt/frogger-1`), blocks `.git/`, `.env`, and `*.db`, previews `difflib.unified_diff` in the approval card, persists backups in SQLite (`self_code_patches`: `pending` → `applied` / `rejected` / `rolled_back`), and supports guarded Rollback (HTTP `409` on external drift + `Force Rollback`). |

---

## System Architecture & Repository Layout

```mermaid
flowchart LR
    Client["Desktop / iOS / Android PWA\n(HTTPS 443 + WSS /api/v1/ws & /call/ws)"] --> API["FastAPI Appliance Daemon\n(uvicorn :8420, Cortex-A520)"]
    API --> Bus["EventBus (Pub/Sub)"]
    Bus --> OLED["SPI SSD1322 OLED Daemon\n(256x128 Non-Verbal Frog)"]
    API --> Store["SQLite Vault (/data/frogger_state.db)\nFTS5 BM25 + World Model + Graph Memory"]
    API --> Lease["ModelLeaseManager + AdaptiveThroughputGate"]
    Lease --> LLM["llama-server (Vulkan Mali-G720\n+ Cortex-A720, Qwen4-35B-A3B)"]
    Lease --> Diff["sd-cli DiffusionRunner\n(FLUX.2 4B & Wan 2.2 A14B)"]
    API --> NPU["Zhouyi Z3 NPU / A520 Fallback\n(Moonshine v2, Kokoro-82M, Verifier)"]
```

```text
.
├── Makefile                            # lint, test, run-dev, build-image targets
├── README.md                           # Project overview, ops & verification guide
├── docs/
│   ├── WORLD_MODEL_AND_TOOLS.md        # World Model, Graph Memory, Deferred Daemon, NPU, Debate & Mascot specs
│   └── MULTI_FROGGER_MESH_ARCHITECTURE.md # Future Trusted LAN Mesh design spec (thought exercise only)
├── backend/
│   ├── pyproject.toml                  # Python >=3.11 dependencies (FastAPI, Pydantic, pypdf, Pillow, etc.)
│   ├── config/models_manifest.json     # Local model IDs, RAM floors & HuggingFace URLs
│   └── src/frogger_backend/
│       ├── app.py                      # FastAPI routes, SSE chat, WebSockets, SPA serving
│       ├── core/                       # SQLite store (FTS5/BM25/WM/GM) & EventBus
│       ├── agent/                      # Dynamic swarm (L0-L4), AdaptiveThroughputGate, sandbox_tools
│       ├── orchestrator/               # ModelLeaseManager, UniversalToolRegistry, OTA, runners (diffusion, npu_audio)
│       ├── schemas/                    # Pydantic models (mascot, media, world model)
│       └── voice/                      # Full-duplex voice call session manager
├── ui/stitch_export/                   # Local HTTPS SPA/PWA (Chat, Build, Gallery, Agents, Knowledge, Lab, System)
├── android_app/lib/main.dart           # Flutter Android companion (LAN discovery, CA trust flow, WSS alerts)
└── os/
    ├── image-builder/build-nvme-image.sh # Flashable GPT NVMe image builder (EFI + frogger_root + frogger_vault)
    ├── luks-boot/                      # LUKS vault unlock & BOOT+RESET overlay rollback scripts
    ├── oled_boot/oled_mascot.py        # 256x128 SPI SSD1322 OLED mascot & telemetry daemon
    ├── systemd/                        # frogger-{hw-tune,tls,llama,api,oled,usb-gadget,initial-models}.service
    └── usb-gadget/setup-usb-gadget.sh  # USB-C ECM Ethernet gadget (10.55.0.1/24)
```

---

## Workstation Tabs & Companion Surfaces

The non-verbal Frog companion reacts across every surface (holding a lantern/microscope in Research, piloting a spaceship in Explore Worlds & 3D World Model, wrench in Build Studio, camera/clapperboard in Media Gallery, terminal in Notebook, headphones in Voice Call, and shield/warning posture on L3/L4 gates):

1. **Chat:** Local streaming LLM chat with Stop/Regenerate/Edit/Branch, `Standard` / `Think` / `Think Hard` reasoning, clickable RAG citations, mid-call tool parity (`spawn_agents`), voice-call transcript saving, `100% LOCAL` / `Use Cloud` indicator, and side-by-side **Canvas** (Code, Markdown, HTML preview, Pin, Download).
2. **Build Studio:** Multi-file HTML/JS/Python mini-app builder with live sandboxed iframe preview, multi-file source inspector, per-app `net: ON/OFF` permission toggle, iterate mode, and version rollback.
3. **Media Gallery:** Local Image (`FLUX.2`) & Video (`Wan 2.2` / Overnight Storyboard) studios with unified filtering, favorites, Remix, Use as Reference, Send to Chat, and Canvas preview.
4. **Agents:** Throughput-adaptive dynamic agent swarm (`L0`–`L4` tiers) with human-in-the-loop Approval Gates (unified diff preview for `self_code`), Pause/Resume/Cancel with child propagation, and L4 Patch History & Rollback.
5. **Knowledge & Memory:** Offline chunked BM25 RAG (TXT/MD/PDF upload + optional URL ingestion) with Global vs. Current Chat scope, Hierarchical + Graph Memory, editable Persistent User Memory, and the **3D Navigable World Model**.
6. **Lab & Explore:** Advanced workstation umbrella featuring **Explore Worlds**, **Deep Research**, **Multi-Agent Debate (`Think Hard`)**, **Overnight / Deferred Jobs**, **Browser Agent**, **Stateful Python Notebook**, **Workflows & Custom Tools**, and **Prompt & Persona Library**.
7. **System & Settings:** CIX Sky1 SoC/NPU/RAM/NVMe telemetry, power profiles, Optional Cloud API config, Kokoro-82M voice selector, Dark/Light/High-Contrast themes, GitHub OTA, and full JSON export.
8. **Android Companion App (`android_app/lib/main.dart`):** Flutter wrapper that auto-discovers `https://frogger.local`, `https://192.168.4.1`, and `https://10.55.0.1`, guides Root CA installation, embeds the PWA WebView, and subscribes to `/api/v1/ws` for native approval-gate and OTA alerts.

---

## Key API Endpoints

- **Chat, Voice & Mascot:** `POST /api/v1/chat/stream`, `POST /api/v1/chats/{conv_id}/steer`, `POST /api/v1/chats/{conv_id}/voice_transcript`, `GET/POST /api/v1/mascot/state`, `WSS /api/v1/ws`, `WSS /api/v1/call/ws`
- **Swarm & L4 Self-Code:** `POST /api/v1/swarm/spawn`, `POST /api/v1/swarm/debate`, `GET /api/v1/swarm/approvals`, `GET /api/v1/swarm/patches`, `POST /api/v1/swarm/patches/{patch_id}/rollback`
- **Knowledge, Memory & World Model:** `POST /api/v1/knowledge/upload`, `GET /api/v1/knowledge/search`, `GET/POST/PATCH/DELETE /api/v1/memory`, plus World Model / Graph Memory / Deferred Job endpoints documented in `docs/WORLD_MODEL_AND_TOOLS.md`
- **Lab & Sandbox:** `POST /api/v1/lab/research`, `POST /api/v1/lab/explore`, `GET/POST/PATCH/DELETE /api/v1/lab/prompts`, `POST /api/v1/sandbox/apps/build`, `PATCH /api/v1/sandbox/apps/{slug}`
- **System, Lease & Cloud Opt-In:** `GET /api/v1/system/telemetry`, `GET/POST /api/v1/system/lease`, `POST /api/v1/system/cloud`, `GET /api/v1/system/export`, `GET /api/v1/health`

---

## Connecting Over HTTPS / WSS (Desktop, iPhone & Android)

- **Primary URLs:** Open `https://frogger.local` (mDNS), `https://192.168.4.1` (Wi-Fi AP), or `https://10.55.0.1` (USB-C Ethernet Gadget via `frogger-usb-gadget.service`).
- **Root CA Trust:** Tap **HTTPS Cert** in the top dock (or visit `/ca.crt`) to install and trust the per-device Local Appliance CA generated by `frogger-tls.service` (`/etc/frogger/tls/ca.crt`, port `443` → `8420`).
- **Zero Mixed Content:** All SPA API requests use same-origin HTTPS paths (including `/api/v1/sandbox/apps/{slug}/proxy` iframe previews and `/api/v1/media/file/{filename}`), and WebSockets automatically derive `wss://` from `window.location.protocol` for both `/api/v1/ws` and `/api/v1/call/ws`.

---

## Hardware Services, Local Development & NVMe Image Build

### Boot & Systemd Services (Orange Pi 6 Plus / Debian 13 ARM64)
- `frogger-hw-tune.service` — Detects Cortex-A720 (`0xd81`) vs. Cortex-A520 (`0xd80`) via `midr_el1`, pins `frogger-llama.service` to A720 and `frogger-api.service` to A520, and sets `performance` CPU/devfreq governors + Panthor GPU `on`.
- `frogger-tls.service` — Generates `/etc/frogger/tls/{ca,server}.{crt,key}` and redirects TCP `443` → `8420`.
- `frogger-llama.service` — Launches `llama-server` on `127.0.0.1:8080` (`-ngl 99 -fa on -ctk q8_0 -ctv q8_0 -c 32768 -np 2 --mlock`).
- `frogger-api.service` — Runs FastAPI/Uvicorn on `:8420` (`FROGGER_DB=/data/frogger_state.db`, `FROGGER_REPO_DIR=/opt/frogger-1`).
- `frogger-oled.service` — Runs `/usr/local/bin/frogger-oled-mascot` synced to `wss://127.0.0.1:8420/api/v1/ws`.
- `frogger-usb-gadget.service` — Configures `libcomposite` USB-C ECM Ethernet (`usb0` at `10.55.0.1/24`).
- `frogger-initial-models.service` — Runs `ota_updater --initial-sync` on first boot when online.
- **LUKS Vault & Recovery:** `os/luks-boot/unlock-vault.sh` unlocks `LABEL=frogger_vault` to `/data`; `os/luks-boot/trigger-rollback.sh` clears overlay upperdir on physical `BOOT + RESET`.

### Running Locally, Linting & Testing
```bash
# Install backend editable package (Python >= 3.11) with dev & LAN discovery extras
cd backend && python3 -m venv .venv && .venv/bin/pip install -e ".[dev,lan]"

# Run lint and pytest suite
make lint
make test

# Start local development server with auto-reload (http://127.0.0.1:8420)
make run-dev
```

### Building the Flashable NVMe Image
```bash
sudo ./os/image-builder/build-nvme-image.sh /path/to/orangepi6plus-base.img build/frogger-1-nvme.img 32
sudo dd if=build/frogger-1-nvme.img of=/dev/nvme0n1 bs=16M status=progress conv=fsync
```

---

## End-to-End Verification Checklist

1. **HTTPS & Mixed-Content Hygiene:** Load `https://frogger.local` after trusting `/ca.crt`; confirm DevTools shows zero mixed-content `ws://` or `http://` companion calls.
2. **WSS Telemetry & Voice Call:** Confirm `/api/v1/ws` (telemetry/mascot/approvals) and `/api/v1/call/ws?conv_id=...` (full-duplex voice) both connect over `wss://`.
3. **In-Call File Attach (Success & Failure):** Attach a file mid-call → verify `set_conv` + `attachment_added` injects content and emits `call_citations`; simulate upload/lookup failure → verify `call_session` records an explicit system error note in `history` and surfaces a toast.
4. **Browser Agent Offline Gate:** With `cloud_routing_mode: local_only` (default), spawn a `browser` (`L2/L3`) agent and verify human approval is required before outbound fetch.
5. **L4 Self-Code Apply, Rollback & Force Rollback:** Dispatch `self_code` (`L4`) → approve diff → verify `applied` → edit target file externally → verify rollback returns `409` and UI offers `Force Rollback` (`?force=true`).
6. **Chat Topic Frog — Writing:** Type or send *"write a document"* in Chat → verify non-verbal frog switches to `writing` with `pen_paper` prop (zero speech bubbles).
7. **Deep Research Frog:** Run *"deep research"* in Chat or Lab → verify frog switches to `researching` with `microscope`/`lantern` props.
8. **Explore Worlds & World Model Frog:** Generate a world in Lab → Explore Worlds or navigate the 3D World Model → verify `exploring` spaceship frog animates.
9. **Approval Gate Frog:** Trigger an `L3` (`sysop`) or `L4` (`self_code`) gate → verify `approving`/`alerting` frog with `shield`/`warning_flag` prop.
10. **Offline-First Default:** Start backend with no external API keys; confirm `GET /api/v1/system/telemetry` reports `settings.local_only: true` and `settings.cloud_enabled: false`.
11. **PDF Upload with `pypdf`:** Upload a `.pdf` via `POST /api/v1/knowledge/upload` and confirm chunked BM25 retrieval via `GET /api/v1/knowledge/search` (and clear warning toast/log if `pypdf` is unavailable or PDF is scanned).
12. **Sandbox Network Toggle Persistence:** Toggle `net: ON/OFF` on a Build Studio app (`PATCH /api/v1/sandbox/apps/{slug}` with `allow_network` / `permissions.network`) and verify state persists across reload.
