# Frogger 1 — World Model, Memory, Deferred Compute & Agent Tools Handbook

This handbook documents Frogger 1's developer and agent-facing subsystems: the **Continuous Personal World Model**, **Hierarchical + Graph Memory**, **Overnight / Deferred Research & Video Storyboard Daemon**, **NPU-Resident Verifier / Speculative Path**, **Budget-Aware Think Hard Debate Engine**, and **Non-Verbal Frog Mascot & OLED Sync Protocol**.

All agent tools are registered in `UniversalToolRegistry` (`backend/src/frogger_backend/orchestrator/tool_registry.py`) and support both **OpenAI-native function calls** and **fallback XML/fenced tool invocation** (`<frogger_tool>{"name": "...", "arguments": {...}}</frogger_tool>`) so quantized local models (`Qwen4-35B-A3B` Q4_K_M) invoke tools reliably with minimal schema overhead.

---

## 1. Continuous Personal World Model

The Continuous Personal World Model maintains a durable, structured, 3D-navigable representation of the user's ongoing projects, entities, relationships, and open loops inside Frogger's local SQLite database (`/data/frogger_state.db`).

### 1.1 SQLite Schema

| Table | Primary Key | Key Columns & Purpose |
| :--- | :--- | :--- |
| `wm_entities` | `id TEXT` | `kind` (`project`, `person`, `place`, `device`, `concept`, `goal`, `artifact`), `name`, `summary`, `status` (`active`, `paused`, `archived`), `importance REAL (0..1)`, `attributes_json TEXT`, `pos_x REAL`, `pos_y REAL`, `pos_z REAL`, `cluster_id TEXT`, `revision INTEGER DEFAULT 1`, `locked INTEGER DEFAULT 0`, `created_at`, `updated_at`. |
| `wm_relations` | `id TEXT` | `source_id TEXT` → `wm_entities(id)`, `target_id TEXT` → `wm_entities(id)`, `relation_type TEXT` (e.g., `depends_on`, `part_of`, `blocks`, `owns`, `relates_to`), `weight REAL (0..1)`, `evidence TEXT`, `revision INTEGER DEFAULT 1`, `created_at`, `updated_at`. |
| `wm_open_loops` | `id TEXT` | `entity_id TEXT` → `wm_entities(id)` (nullable), `title TEXT`, `detail TEXT`, `priority TEXT` (`low`, `normal`, `high`), `status TEXT` (`open`, `resolved`, `dismissed`), `due_hint TEXT`, `resolution_note TEXT`, `revision INTEGER DEFAULT 1`, `created_at`, `resolved_at`. |
| `wm_revisions` | `id INTEGER AUTOINCREMENT` | Append-only audit log: `entity_type` (`entity`, `relation`, `open_loop`), `target_id TEXT`, `revision INTEGER`, `op TEXT` (`create`, `update`, `resolve`, `delete`), `actor TEXT` (`user`, `agent:<role>`, `reflection`), `before_json TEXT`, `after_json TEXT`, `reason TEXT`, `created_at`. |
| `wm_reflections` | `id TEXT` | Background synthesis records: `window_start`, `window_end`, `summary TEXT`, `proposed_links_json TEXT`, `stale_loops_json TEXT`, `entity_ids_json TEXT`, `created_at`. |

### 1.2 Pydantic Schemas
Core domain models enforce bounded field sizes and strict defaults so small local models cannot corrupt state:
- `WorldEntity(id, kind, name, summary, status="active", importance=0.5, attributes={}, pos_x=0.0, pos_y=0.0, pos_z=0.0, cluster_id="", revision=1, locked=False)`
- `WorldRelation(id, source_id, target_id, relation_type, weight=0.6, evidence="", revision=1)`
- `WorldOpenLoop(id, entity_id=None, title, detail="", priority="normal", status="open", due_hint="", resolution_note="", revision=1)`
- `WorldRevision(id, entity_type, target_id, revision, op, actor, before_json, after_json, reason, created_at)`
- `WorldReflection(id, window_start, window_end, summary, proposed_links=[], stale_loops=[], entity_ids=[], created_at)`

### 1.3 3D Spatial Layout
Every `wm_entities` row carries `(pos_x, pos_y, pos_z)` coordinates rendered in the **3D Navigable World Model** view:
- **Deterministic Initial Seeding:** New entities are placed on a golden-angle spherical shell around their `cluster_id` / `kind` centroid so reloads never scatter nodes randomly.
- **Relation-Spring Relaxation:** Linked entities (`wm_relations`) gently attract proportionally to `weight`, while unlinked clusters repel, keeping high-importance hubs (`importance >= 0.8`) near the center and peripheral notes on outer shells.
- **User Pinning:** Manually dragging a node in the 3D canvas persists its coordinates and sets `locked=1` so background layout passes preserve user-arranged geography.

### 1.4 Optimistic Conflict Handling (`expected_revision`)
Every mutating endpoint and agent tool accepts an optional `expected_revision: int`.
- When provided and `current_row.revision != expected_revision`, the write is **rejected** (HTTP `409 Conflict` on REST, or `status: "conflict"` in `ToolResult`) with the live `current_revision` and current row snapshot.
- Agents must re-read via `wm_read`, merge their change against the newer state, and retry with the updated `expected_revision`—preventing concurrent Chat, Voice, Swarm, and Reflection writes from silently clobbering each other.

### 1.5 Background Reflection Pass
During idle windows (when no interactive Chat/Voice stream is active and thermal headroom is healthy), the background reflection pass:
1. Scans recent `wm_revisions`, newly added conversations, and open loops in `wm_open_loops`.
2. Writes a structured synthesis entry into `wm_reflections` highlighting stale open loops, recurring themes, and candidate entity links.
3. **Safety Rule:** Reflection never overwrites `locked=1` entities or deletes user-authored notes; it proposes links and surfaces open-loop nudges for the next session.

### 1.6 The 5 Low-Friction World Model Agent Tools
Designed with flat, minimal JSON arguments for high tool-call accuracy on quantized local LLMs:

#### 1. `wm_read` (`L0`, inline)
Read entities, relations, and open loops by keyword, `entity_id`, or `kind`.
```json
{
  "name": "wm_read",
  "arguments": {
    "query": "solar battery",
    "kind": "project",
    "include_relations": true,
    "include_open_loops": true,
    "limit": 8
  }
}
```
Response payload (abridged):
```json
{
  "entities": [
    {
      "id": "ent-solar-shed",
      "kind": "project",
      "name": "Off-Grid Solar Shed",
      "status": "active",
      "revision": 3,
      "importance": 0.85
    }
  ],
  "relations": [
    {"id": "rel-01", "source_id": "ent-solar-shed", "target_id": "ent-lifepo4-bank", "relation_type": "depends_on"}
  ],
  "open_loops": [
    {"id": "loop-14", "entity_id": "ent-solar-shed", "title": "Size 48V MPPT breaker", "status": "open", "revision": 1}
  ]
}
```

#### 2. `wm_upsert` (`L1`, inline)
Create a new entity or update an existing entity (guarded by `expected_revision`).
```json
{
  "name": "wm_upsert",
  "arguments": {
    "id": "ent-solar-shed",
    "kind": "project",
    "name": "Off-Grid Solar Shed",
    "summary": "48V LiFePO4 backup bank with 1.6kW roof array.",
    "status": "active",
    "importance": 0.9,
    "expected_revision": 3,
    "reason": "Updated array wattage after panel selection"
  }
}
```

#### 3. `wm_link` (`L1`, inline)
Create or strengthen a directed relation between two entities.
```json
{
  "name": "wm_link",
  "arguments": {
    "source_id": "ent-solar-shed",
    "target_id": "ent-mppt-60a",
    "relation_type": "uses",
    "weight": 0.8,
    "evidence": "Selected 60A MPPT charge controller for 48V bus"
  }
}
```

#### 4. `wm_resolve_loop` (`L1`, inline)
Close or dismiss an open loop with an audit note and revision check.
```json
{
  "name": "wm_resolve_loop",
  "arguments": {
    "loop_id": "loop-14",
    "status": "resolved",
    "resolution_note": "Installed 80A DC-rated breaker on PV combiner.",
    "expected_revision": 1
  }
}
```

#### 5. `wm_history` (`L0`, inline)
Inspect the append-only revision history (`wm_revisions`) for an entity, relation, or open loop.
```json
{
  "name": "wm_history",
  "arguments": {
    "target_id": "ent-solar-shed",
    "limit": 10
  }
}
```

---

## 2. Hierarchical + Graph Memory

Frogger 1 pairs its existing chunked SQLite FTS5/BM25 RAG (`~600`-char heading-aware chunks with `~100`-char overlap and 3-gram Jaccard $\ge 0.75$ deduplication in `core/store.py`) with a **Hierarchical + Graph Memory** layer for long-horizon recall across weeks of offline usage.

### 2.1 Multi-Level Summary Hierarchy
| Level | Granularity | Trigger | Stored Content |
| :--- | :--- | :--- | :--- |
| **L0 (Episodic / Raw)** | Individual messages, uploaded PDF/MD chunks, voice transcripts | Immediate on ingest | Verbatim text spans (`char_start..char_end`), citations, FTS5 tokens |
| **L1 (Session / Episode)** | Completed conversation or work session | Post-session / idle compaction | Dense bullet summary, key decisions, extracted entities & graph edges |
| **L2 (Domain / Project Rollup)** | Project or long-running topic cluster | Background reflection pass | High-signal evergreen context injected compactly into system prompts |

### 2.2 Hybrid Retrieval Formula
When querying graph memory (`gm_search`), candidate nodes $n$ are ranked by a normalized linear combination of lexical relevance, multi-hop graph proximity, recency, and importance:

$$\text{Score}(n, q) = w_{\text{bm25}} \cdot \widetilde{\text{BM25}}(n, q) + w_{\text{graph}} \cdot \text{GraphHop}(n, S_q) + w_{\text{rec}} \cdot \text{Recency}(n) + w_{\text{imp}} \cdot \text{Importance}(n)$$

Where:
- $\widetilde{\text{BM25}}(n, q) \in [0, 1]$ is min-max normalized SQLite FTS5 BM25 score across node title, summary, and tags.
- $\text{GraphHop}(n, S_q) = \max_{s \in S_q} \left( \gamma^{d(s, n)} \cdot \prod_{e \in \text{path}(s, n)} \text{weight}(e) \right)$ propagates relevance up to 2 hops ($d \in \{1, 2\}$, default decay $\gamma = 0.55$) from top lexical seed nodes $S_q$.
- $\text{Recency}(n) = \exp(-\lambda \cdot \Delta t_{\text{days}})$ applies exponential time decay (default half-life 30 days, $\lambda \approx 0.0231$).
- $\text{Importance}(n) \in [0, 1]$ reflects explicit user pinning, access frequency, and hierarchy level.
- Default weights: $w_{\text{bm25}} = 0.45$, $w_{\text{graph}} = 0.25$, $w_{\text{rec}} = 0.15$, $w_{\text{imp}} = 0.15$.

### 2.3 Graph Memory Agent Tools

#### 1. `gm_search` (`L0`, inline)
Hybrid BM25 + 1–2 hop graph traversal search with optional level/project filter.
```json
{
  "name": "gm_search",
  "arguments": {
    "query": "CIX Sky1 Vulkan flags",
    "max_hops": 2,
    "min_level": 0,
    "limit": 6
  }
}
```

#### 2. `gm_upsert_node` (`L1`, inline)
Insert or update a memory graph node (facts, concepts, session summaries, or project rollups).
```json
{
  "name": "gm_upsert_node",
  "arguments": {
    "id": "gm-sky1-llama-flags",
    "node_type": "fact",
    "level": 1,
    "title": "CIX Sky1 llama-server Vulkan Tuning",
    "content": "Use -ngl 99 -fa on -ctk q8_0 -ctv q8_0 -np 2 pinned to Cortex-A720 cores.",
    "importance": 0.85,
    "tags": ["sky1", "vulkan", "llama.cpp"]
  }
}
```

#### 3. `gm_link_nodes` (`L1`, inline)
Connect two memory graph nodes with a typed, weighted edge.
```json
{
  "name": "gm_link_nodes",
  "arguments": {
    "source_id": "gm-sky1-llama-flags",
    "target_id": "gm-frogger-hw-tune",
    "edge_type": "configured_by",
    "weight": 0.9
  }
}
```

---

## 3. Overnight / Deferred Research & Video Storyboard Daemon

Heavy local workloads—multi-hop deep research synthesis and multi-scene **Wan 2.2 A14B** video generation—cannot compete with live interactive Chat or Voice on unified-memory ARM64 hardware. The **Deferred Job Daemon** queues, gates, and executes these jobs safely in the background.

### 3.1 Priority Levels & Preemption
| Priority | Queue Order | Preempted by Live Chat/Voice? | Typical Workload |
| :--- | :---: | :---: | :--- |
| `urgent` | 1 (Highest) | Only by active Voice (`prio=100`) | User-awaited single-shot synthesis or quick tool recovery |
| `normal` | 2 | Yes | Standard background swarm agent or single image generation |
| `research_later` | 3 | Yes (pauses immediately) | Multi-step Deep Research & RAG synthesis queued for idle time |
| `overnight` | 4 (Lowest) | Yes (strict idle + thermal window) | Multi-scene Wan 2.2 A14B video storyboards, full-corpus reflection |

### 3.2 Thermal, Idle & Memory Safety Gates
Before claiming a `research_later` or `overnight` job, the daemon evaluates four hard gates:
1. **Interactive Idle Gate:** No active Chat SSE stream, Voice WebSocket call (`/api/v1/call/ws`), or `urgent` swarm agent within the configured cooldown window (default 60s for `research_later`, 300s for `overnight`).
2. **SoC Thermal Gate:** Reads `/sys/class/thermal/thermal_zone*/temp`. If SoC temperature exceeds the soft ceiling (default `78°C`), the daemon defers dispatch; if it exceeds the hard ceiling (`85°C`) mid-storyboard, it checkpoints after the current scene and cools down.
3. **Unified RAM Floor (`ModelLeaseManager`):** Verifies `/proc/meminfo` `MemAvailable` meets workload floors (`10.0 GB` for `FLUX.2 [klein] 4B`, `16.0 GB` for `Wan 2.2 A14B`), gracefully draining LLM streams and pausing `frogger-llama.service` before acquiring an exclusive media lease.
4. **Power / Window Gate (Optional):** `overnight` jobs can be restricted to AC power or a configured quiet-hours window in **System & Settings**.

### 3.3 Two-Stage LLM Scene-Script → Local Video Pipeline
Because `Qwen4-35B-A3B` (~22.5 GB RAM) and `Wan 2.2 A14B` (~14.5 GB per expert) cannot coexist simultaneously in 32 GB unified RAM, the daemon splits storyboard generation into two clean lease phases:

1. **Stage 1 — Storyboard Scripting (LLM Lease):**
   - Acquires `ModelLeaseManager.llm_slot()`.
   - Prompts `Qwen4-35B-A3B` to expand the user's brief into a deterministic JSON storyboard: `scenes[]` with `scene_index`, `visual_prompt`, `camera_motion`, `duration_sec`, `seed`, and `continuity_notes`.
   - Persists the storyboard JSON to SQLite so crashes or thermal pauses resume at the exact last completed scene.
   - Releases the LLM lease and pauses `frogger-llama.service` to reclaim unified RAM.
2. **Stage 2 — Scene Rendering & Assembly (Media Lease):**
   - Acquires `ModelLeaseManager` exclusive `"image"` / `"video"` lease.
   - Optionally renders keyframe anchor stills via `FLUX.2 [klein] 4B` (`sd-cli` pinned to Cortex-A720 cores).
   - Renders each scene clip via `Wan 2.2 A14B` (`wan22-a14b-high` + `wan22-a14b-low` via `sd-cli`), updating job progress over `/api/v1/ws` and switching the mascot to `videoing` (`clapperboard` prop).
   - Writes the completed clips and storyboard manifest under `/data/media/` and registers them in Media Gallery.
   - Releases the media lease and resumes `frogger-llama.service`.

### 3.4 REST & Agent Tool Interfaces
- **REST Endpoints:**
  - `POST /api/v1/deferred/jobs` — Enqueue a `research_later` or `overnight` job (`job_type`: `"deep_research"` | `"video_storyboard"` | `"world_reflection"`).
  - `GET /api/v1/deferred/jobs` — List queued, running, paused, completed, and failed jobs with progress and gate status.
  - `POST /api/v1/deferred/jobs/{job_id}/cancel` — Cancel or pause a pending/running deferred job.
- **Agent Tools (`UniversalToolRegistry`):**

```json
{
  "name": "queue_deferred_job",
  "arguments": {
    "job_type": "video_storyboard",
    "priority": "overnight",
    "title": "Off-Grid Cabin Dawn Timelapse",
    "prompt": "3-scene cinematic sequence: misty pine valley at dawn, warm cabin lantern lighting up, solar panels catching first sunlight.",
    "num_scenes": 3
  }
}
```
```json
{
  "name": "list_deferred_jobs",
  "arguments": {
    "status": "all",
    "limit": 10
  }
}
```

---

## 4. NPU-Resident Verifier / Speculative Path (`NpuAcceleratorRunner`)

The Orange Pi 6 Plus (CIX Sky1) pairs a Mali-G720 GPU (used by `llama-server` and `sd-cli`) with a **Zhouyi Z3 NPU** (`/dev/aipu`, `/dev/aipu0`) and a heterogeneous 12-core ARM64 CPU (**Cortex-A720** performance cores `MIDR 0xd81` + **Cortex-A520** efficiency cores `MIDR 0xd80`).

### 4.1 Architecture & Role
`NpuAcceleratorRunner` extends `InferenceRunner` (`backend/src/frogger_backend/orchestrator/runners/base.py`) to offload lightweight, latency-sensitive INT8/ONNX inference onto the Zhouyi Z3 NPU without stealing GPU cycles or Cortex-A720 bandwidth from the 35B LLM:
- **NPU-Resident Workloads:**
  - Streaming ASR (`Moonshine v2`, ~0.6 GB RAM) & Streaming TTS (`Kokoro-82M`, ~0.4 GB RAM)
  - Fast **Verifier / Reranker** scoring for RAG chunks, Graph Memory candidates, and Think Hard `Verify` claim checks
  - Optional **Speculative Draft / Classifier** path (intent routing, tool-trigger pre-check, and lightweight draft token verification when an NPU-compiled draft model is present)
- **Automatic Cortex-A520 Fallback:**
  - On boot, `NpuAcceleratorRunner` probes `/dev/aipu` / `/dev/aipu0` and the Zhouyi ONNX execution provider.
  - If the NPU device or compiled `.aipu` / INT8 ONNX model is unavailable, it degrades cleanly to ONNX Runtime CPU execution pinned exclusively to **Cortex-A520 cores** (`taskset -c <a520_ids>`, detected via `/sys/devices/system/cpu/cpu*/regs/identification/midr_el1` with PartNum `0xd80`, matching `frogger-hw-tune.service` and `NpuAudioRunner`).
  - On non-CIX x86_64/ARM64 dev machines, `taskset` pinning is skipped gracefully and `health()` reports `{"npu_device": false, "backend": "cpu_fallback"}`.

---

## 5. Budget-Aware Think Hard Debate Engine

Frogger 1's **Think Hard Debate Engine** powers both Chat `Think Hard` mode and the Lab Debate Arena (`/api/v1/swarm/debate`, `run_debate` tool) using a structured four-phase reasoning protocol:

```
  [1. Propose]  ──►  [2. Critique]  ──►  [3. Verify]  ──►  [4. Synthesize]
  Candidate plan     Adversarial flaws   RAG / World /      Final grounded
  or hypothesis      & edge-case check   NPU fact-check     answer + citations
```

### 5.1 Budget Adaptation (`AdaptiveThroughputGate`)
Running four multi-agent phases blindly on a 32 GB pocket appliance can stall interactive sessions. The engine dynamically scales its execution plan using live telemetry from `AdaptiveThroughputGate`:

| Measured Decode Speed (`current_tps`) | Budget Tier | Phase Strategy | Token Cap / Phase |
| :--- | :--- | :--- | :---: |
| $\ge 18\text{ tok/s}$ & `slots >= 2` | **Full** | 2 parallel Proposers → Cross-Critique → RAG/NPU Verify → Synthesize | `768–1024` |
| $10\text{–}18\text{ tok/s}$ | **Balanced** | 1 Proposer → Focused Critique → Targeted Verify → Synthesize | `512` |
| $< 10\text{ tok/s}$ or thermal throttle | **Compact** | Single-pass Chain-of-Draft (`<think>`) + NPU/BM25 Verify → Synthesize | `256–384` |

- Every phase emits live progress packets over `/api/v1/ws` so the UI displays phase badges without blocking cancellation or user steering (`/api/v1/chats/{conv_id}/steer`).

---

## 6. Non-Verbal Frog Mascot & OLED Sync Protocol

### 6.1 Strict Non-Verbal Design Rule
The Frogger companion mascot—across both the Web/Mobile SVG UI (`ui/stitch_export/assets/frogger_call_and_agents.js`) and the physical **2.7-inch 256×128 SPI SSD1322 OLED** (`os/oled_boot/oled_mascot.py`)—is **strictly non-verbal**:
- **Allowed:** Chubby frog body posture, breathing/bobbing rhythm, periodic blinking, directional eye gaze (`glance_at_user`), elliptical orbital halo when agents are active, and recognizable monochrome/SVG props.
- **Forbidden:** Speech bubbles, chatty captions, emoji spam, or anthropomorphic dialogue injected by the mascot layer. Status telemetry on the right 140px panel of the OLED shows only terse hardware metrics (TPS, RAM, temp, active agent count, power profile).

### 6.2 Activities & Props Matrix
Defined canonically in `backend/src/frogger_backend/schemas/mascot.py`:

| `FrogActivity` | Default / Contextual `FrogProp` | Triggering Surface / Subsystem |
| :--- | :--- | :--- |
| `idle` | `none` | Standby (gentle slow bob, periodic blink) |
| `listening` | `headphones` | Active Voice Call user speech (`Moonshine v2`) |
| `thinking` | `antenna` / `compass` | Chat `Think` / `Think Hard` / Debate reasoning |
| `speaking` | `headphones` (`glance_at_user: true`) | Active Voice Call TTS playback (`Kokoro-82M`) |
| `coding` | `laptop` / `terminal` | Code generation, Python Notebook, L4 `self_code` |
| `researching` | `lantern` / `microscope` / `magnifier` | Deep Research, RAG / Graph Memory lookup, Overnight Research |
| `exploring` | `spaceship` / `rocket` / `telescope` | Explore Worlds & 3D Navigable World Model |
| `building` | `wrench` / `screwdriver` | Build Studio mini-app generation & iteration |
| `imaging` | `camera` | `FLUX.2 [klein] 4B` image generation |
| `videoing` | `clapperboard` | `Wan 2.2 A14B` video & Overnight Storyboard rendering |
| `reading` / `writing` | `book`, `scroll`, `bookmark` / `pen_paper`, `clipboard` | PDF ingestion, document drafting, World Model reflection |
| `approving` / `alerting` | `shield` / `warning_flag` | L2/L3 `browser`, L3 `sysop`, L4 `self_code` Approval Gates |
| `success` / `error` / `booting` | `checkmark` / `warning_flag` / `none` | Task completion, fault state, appliance boot sequence |

### 6.3 WebSocket & Hardware OLED Sync Contract
1. **Single Source of Truth (`EventBus`):** `backend/src/frogger_backend/core/events.py` holds `last_mascot_state` (`activity`, `variant`, `glance_at_user`, `prop`).
2. **REST & Push Endpoints:**
   - `GET /api/v1/mascot/state` — Returns current `MascotStateEvent` snapshot.
   - `POST /api/v1/mascot/state` — Allows the Web/Mobile UI (debounced) or backend orchestrators to publish mascot transitions onto `EventBus`.
   - `WSS /api/v1/ws` — Immediately sends `{"type": "mascot", "data": ...}` on connect and streams subsequent `mascot`, `swarm_telemetry`, `hw_telemetry`, and `system_settings` packets.
3. **Hardware OLED Daemon (`frogger-oled.service` → `/usr/local/bin/frogger-oled-mascot`):**
   - Connects locally to `wss://127.0.0.1:8420/api/v1/ws`.
   - Drives the 256×128 SSD1322 panel over SPI (`port=0, device=0, 8 MHz`) with a split layout: **left 116px Frog Stage** + **right 140px Appliance Telemetry**.
   - Protects OLED longevity via 9-point burn-in pixel shifting (`_BURN_IN_OFFSETS`, ±2px) and automatic idle contrast dimming (`dim_for_idle` down to 25% brightness, floor `12/255`).
   - Degrades cleanly to headless mode if SPI hardware is absent.
