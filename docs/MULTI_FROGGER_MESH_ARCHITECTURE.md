# Multi-Frogger Trusted LAN Mesh — Architecture Specification

> **Status:** Architecture Design & Systems-Engineering Thought Exercise Only.
> **Implementation Scope:** **ZERO mesh networking code is implemented or shipped in Frogger 1.** This document defines the security, transport, synchronization, and task-handoff architecture for a future Multi-Frogger LAN Mesh while preserving Frogger 1's strict single-appliance, offline-first invariants.

---

## 1. Design Principles & Non-Goals

Frogger 1 is an offline-first local AI appliance running on the **Orange Pi 6 Plus (CIX Sky1 SoC, Zhouyi Z3 NPU, Mali-G720 GPU)** with a LUKS-encrypted `/data` vault (`frogger_vault`), local SQLite state (`/data/frogger_state.db`), and a 256×128 SPI SSD1322 OLED display. Any future multi-device mesh must preserve these invariants:

1. **Disabled by Default (`mesh_enabled: false`):** A stock Frogger 1 boots in strict single-appliance isolation. No mesh listeners bind, no `_frogger._tcp.local` mDNS records are broadcast, and existing Wi-Fi AP / USB-C gadget lock semantics (`https://frogger.local`, `192.168.4.1`, `10.55.0.1`) remain untouched until the owner explicitly opts in.
2. **Zero Cloud Relays:** All discovery, authentication, state replication, and job handoff occur strictly over the local LAN (RFC1918 / IPv6 link-local / USB-C point-to-point). No STUN/TURN servers, no external signaling brokers, and no third-party CAs are ever contacted.
3. **Physical Consent Before Trust:** No device on the same Wi-Fi network may silently pair, read metadata, or enqueue compute. Pairing requires physical presence at **both** appliances using out-of-band OLED verification.
4. **Least-Privilege Data Boundaries:** Everything defaults to `local_only`. Private memories, credentials, cloud API keys, chat transcripts, and L3/L4 host execution contexts never cross the mesh.
5. **No Remote Privilege Escalation:** Remote task handoff is strictly bounded to L0/L1 (read-only research, synthesis, image/video generation). Remote L2 workspace writes, L3 host `sysop`, and L4 `self_code` execution are hard-blocked.

---

## 2. LAN Discovery (mDNS / DNS-SD)

### 2.1 Service Advertisement
Frogger 1 already runs `avahi-daemon` with `/etc/avahi/services/frogger.service` advertising `_https._tcp` on port `443` for browser/PWA access. The mesh plane introduces a separate, opt-in DNS-SD service:

- **Service Type:** `_frogger._tcp.local`
- **Default Port:** `8443/tcp` (dedicated mTLS mesh listener, isolated from browser HTTPS on `443 -> 8420`)
- **Lifecycle:** Managed by a dedicated opt-in Avahi service file (`/run/avahi/frogger-mesh.service` or dynamic D-Bus registration) that is **unlinked whenever `mesh_enabled` is `false`**.
- **Interface Binding:** Restricted to active LAN/USB interfaces (`wlan0`, `eth0`, `usb0`). When Frogger 1 is in captive-AP / Wi-Fi-locked mode, mesh discovery is suspended unless the user explicitly enables `mesh_on_ap`.

### 2.2 Minimal Privacy-Preserving TXT Records
mDNS packets are broadcast in cleartext across the LAN. To prevent passive reconnaissance of user projects, identities, or active tasks, TXT records expose only coarse hardware/protocol metadata:

| TXT Key | Example Value | Purpose |
| :--- | :--- | :--- |
| `proto` | `1` | Mesh wire protocol major version |
| `fp` | `a94f2c1e8b0d` | First 12 hex chars of SHA-256 over device Ed25519 public key |
| `role` | `pocket` \| `desk` | Power/form-factor hint (`desk` = AC-powered high-compute peer) |
| `ram_gb` | `32` | Total unified RAM (rounded integer) for coarse capability filtering |
| `npu` | `z3` | NPU accelerator identifier (`z3`, `none`) |
| `pair` | `0` \| `1` | `1` only during an active 120-second user-initiated pairing window |

**Explicitly excluded from mDNS:** hostnames containing personal names, project titles, World Model entity counts, model download URLs, or active job descriptions.

---

## 3. Pairing & Explicit User Consent (TOFU + OLED SAS)

Silent LAN pairing is unacceptable on shared home, office, or coffee-shop networks. Frogger 1 uses **Trust-On-First-Use (TOFU)** gated by an **out-of-band 6-digit Short Authentication String (SAS)** verified physically on both devices' **256×128 SSD1322 OLED** screens (`os/oled_boot/oled_mascot.py`).

### 3.1 Pairing Protocol Flow
```
  Initiator Frogger (A)                              Responder Frogger (B)
  ─────────────────────                              ─────────────────────
  1. User toggles "Pair New Frogger"                 1. User toggles "Accept Pairing"
     (120s window opens; pair=1)                        (120s window opens; pair=1)
  2. Discovers B via _frogger._tcp.local
  3. Opens ephemeral TLS 1.3 connection to B:8443
     Exchanges (PubKey_A, Nonce_A)  ──────────────►  4. Replies (PubKey_B, Nonce_B)
  5. Both compute SAS = HKDF-SHA256(
        ikm = sort(PubKey_A, PubKey_B),
        salt = Nonce_A || Nonce_B,
        info = "frogger-mesh-sas-v1"
     ) mod 1_000_000  →  6-digit code (e.g. "482 917")
  6. OLED A displays:                                6. OLED B displays:
     [PAIRING] SAS: 482 917                             [PAIRING] SAS: 482 917
     Press physical button to confirm                   Press physical button to confirm
  7. User presses physical confirm button on A       7. User presses physical confirm button on B
     (within 60s timeout)                               (within 60s timeout)
  8. Both sign PairingCommit(PubKey_A, PubKey_B, SAS) with their Ed25519 keys
     and persist the peer record into /data/frogger_state.db (`mesh_peers`).
```

### 3.2 Security Properties
- **MITM Resistance:** An active LAN attacker intercepting step 3 produces different `(PubKey_A, PubKey_Attacker)` and `(PubKey_Attacker, PubKey_B)` transcripts, yielding mismatched 6-digit SAS codes with probability $1 - 10^{-6}$ (and rate-limited to 3 failed attempts before a 10-minute pairing lockout).
- **Physical Presence Gate:** A compromised browser tab or background agent cannot complete pairing because confirmation requires a physical GPIO button press on the appliance chassis (the same hardware button surface used by `os/luks-boot/trigger-rollback.sh`). Headless developer builds without OLED/GPIO require an explicit local-console TTY confirmation rather than an HTTP API call.
- **Instant Revocation:** Removing a peer in **System & Settings** immediately deletes its pinned Ed25519 public key from `mesh_peers`, terminates any active mTLS sessions, and displays a brief confirmation icon on the OLED.

---

## 4. Transport & Cryptographic Identity (mTLS + Ed25519)

Frogger 1 currently generates a per-device RSA-2048 Local Appliance CA (`/etc/frogger/tls/ca.crt`, `server.crt`) via `frogger-gen-tls` (`frogger-tls.service`) for browser/iOS/Android HTTPS compatibility. The mesh layer intentionally **separates** its identity plane from browser TLS:

| Property | Browser / PWA Plane (Current) | Mesh Peer Plane (Proposed) |
| :--- | :--- | :--- |
| **Port** | `443` → `8420` (`uvicorn`) | `8443` (dedicated mesh listener) |
| **Key Type** | RSA-2048 (`/etc/frogger/tls/`) | Per-device **Ed25519** (`/data/mesh/identity.key`) |
| **Storage** | Root filesystem (`/etc/frogger/tls`) | **LUKS-encrypted `/data` vault** (`frogger_vault`, mode `0600`) |
| **Authentication** | Server-auth TLS (client installs `/ca.crt`) | **Mutual TLS (mTLS) 1.3** with strict peer public-key pinning |
| **Trust Anchor** | Device's own local CA | Local `mesh_peers` allowlist (pinned peer Ed25519 certs) |

### 4.1 Identity Lifecycle
- On first opt-in, Frogger generates a device root Ed25519 keypair (`device_ca.key` / `device_ca.crt`) and a leaf mTLS identity certificate signed by that local device CA, stored exclusively inside `/data/mesh/`.
- Because `/data` is unlocked via `frogger-unlock-vault` (`cryptsetup luksOpen`), a powered-off stolen Frogger does not leak its mesh private key.
- Every inbound and outbound connection on port `8443` enforces **TLS 1.3 only**, disables session ticket resumption across revocation epochs, and verifies the peer's certificate public key against the exact SHA-256 fingerprint stored in `mesh_peers` during TOFU pairing.

---

## 5. Scoped World Model & RAG Slice Sharing

A multi-Frogger owner (e.g., one pocket Frogger 1 + one desk Frogger 1) rarely wants two appliances to merge all personal data indiscriminately. Replication is therefore **explicitly scoped** via per-project and per-entity Access Control List (ACL) tags.

### 5.1 ACL Tag Semantics
| ACL Tag | Default? | Outbound Export | Inbound Apply | Intended Use |
| :--- | :---: | :---: | :---: | :--- |
| `local_only` | **Yes (all records)** | Never | Rejected | Private journals, personal memories, credentials, default chats |
| `mesh_read` | No | Signed read-only snapshot/deltas | Stored in isolated `remote_mirror` namespace | Reference libraries, read-only RAG handbooks, project docs |
| `mesh_sync` | No | Signed append-only deltas | Applied via CRDT/revision merge | Active collaborative World Model projects shared across user's own devices |

### 5.2 Hard Exclusion List (Never Synced)
Regardless of user-level project settings, the serializer enforces a hard denylist that **never** leaves the host:
- `system_settings` secrets (optional cloud API keys, OTA tokens, Wi-Fi PSKs)
- Unscoped `user_memory` entries (unless explicitly promoted to a `mesh_sync` World Model entity)
- `self_code_patches` (`L4` diffs/backups), `sysop` (`L3`) command history, and host shell logs
- `/etc/frogger/tls/*`, `/data/mesh/*`, and LUKS vault metadata
- Raw voice call audio buffers and private chat conversations without an explicit project ACL tag

### 5.3 Signed Append-Only CRDT / Revision Deltas
Frogger's Continuous Personal World Model already tracks monotonic revisions in `wm_revisions` and optimistic concurrency via `expected_revision`. Mesh replication extends this cleanly without requiring a central coordinator:

- **Delta Envelope:**
  ```json
  {
    "delta_id": "dlt-9f2a1c8e",
    "origin_device_fp": "a94f2c1e8b0d",
    "project_id": "proj-home-lab",
    "acl_scope": "mesh_sync",
    "hlc": "2026-12-14T16:40:12.104Z#0001#a94f2c1e8b0d",
    "entity_id": "ent-nas-upgrade",
    "base_revision": 4,
    "op": "upsert_entity",
    "payload_sha256": "e3b0c442...",
    "parent_delta_sha256": "8c1f9a02...",
    "signature_ed25519": "base64..."
  }
  ```
- **Ordering & Causality:** Hybrid Logical Clocks (HLC) paired with `parent_delta_sha256` hash chains allow peers to detect missing causal predecessors and request targeted backfill ranges over mTLS.
- **RAG Slice Sharing:** For knowledge documents tagged `mesh_read` or `mesh_sync`, peers replicate the canonical source document + chunk hashes, and each peer rebuilds its own local SQLite FTS5/BM25 index (`knowledge_chunks`) rather than shipping raw SQLite binary pages.

---

## 6. Long-Running Task Handoff (Overnight Compute Offload)

A pocket Frogger 1 running on battery can offload heavy `overnight` or `research_later` workloads—such as a multi-scene **Wan 2.2 A14B** video storyboard or a deep multi-hop local research pass—to a plugged-in, higher-RAM or AC-powered **desk Frogger** on the same LAN.

### 6.1 Capability & Lease Negotiation
Before dispatching a job, the requester sends a `POST /mesh/v1/capabilities` probe over mTLS. The peer responds with a signed capability snapshot:
- `ram_total_gb`, `ram_avail_gb` (live `/proc/meminfo`)
- `power_source`: `ac` | `battery` (and `soc_temp_c`)
- `manifest_version` & installed model IDs from `backend/config/models_manifest.json` (e.g., `qwen4-35b-a3b`, `flux2-klein-4b`, `wan22-a14b-high`, `wan22-a14b-low`)
- `lease_state`: current `ModelLeaseManager` lease (`idle`, `llm`, `image`, `video`) and deferred queue depth
- `max_remote_tier`: strictly `"L1"` (hard-enforced server-side)

### 6.2 Strict L2/L3/L4 Capability Boundary Enforcement
Remote task handoff **never** bypasses Frogger's `CAPABILITY_TIERS`:
- **Permitted remotely (`L0`–`L1` only):**
  - `L0`: Offline deep research synthesis over explicitly bundled `mesh_read`/`mesh_sync` RAG chunks, multi-agent `Think Hard` debate, World Model reflection.
  - `L1`: `FLUX.2 [klein] 4B` image generation, `Wan 2.2 A14B` video storyboard rendering, NPU audio synthesis.
- **Hard-Blocked remotely (`L2`, `L3`, `L4`):**
  - `coder` (`L2` workspace write), `browser` (`L2/L3` external read), `sysop` (`L3` host shell), and `self_code` (`L4` repo patch) are unconditionally rejected by the mesh daemon with `403 MESH_TIER_FORBIDDEN`. A remote peer can never write to another Frogger's filesystem, open outbound network sockets, or trigger host commands.

### 6.3 Signed Job Envelope & Result Return
1. **Dispatch:** Pocket Frogger packages the job spec (`priority: "overnight"`, scene script or research brief, content-addressed input slice hashes, max wall-clock & token budget) and signs it with its Ed25519 key.
2. **Execution:** Desk Frogger verifies the signature, checks thermal/idle gates and `ModelLeaseManager` RAM floors (`10.0 GB` image / `16.0 GB` video), executes Stage 1 (LLM storyboard) → Stage 2 (`sd-cli` Wan 2.2), and computes SHA-256 digests of every produced artifact.
3. **Signed Result Return:** Desk Frogger returns a signed `JobResultManifest` + streamed artifact blobs over mTLS. Pocket Frogger verifies the peer signature and SHA-256 digests before storing outputs in `/data/media/` and surfacing them in the Media Gallery or World Model with provenance metadata (`executed_on: <peer_alias>`).
4. **Disconnect Resilience:** If the pocket Frogger leaves the LAN mid-job, the desk Frogger retains the signed result bundle for a configurable TTL (default 72 hours) and delivers it automatically upon the next mTLS reconnection.

---

## 7. Threat Model & Failure Modes

| Threat / Failure Mode | Attack Vector or Trigger | Architectural Mitigation |
| :--- | :--- | :--- |
| **Split-Brain World Model Edits** | Two Froggers edit the same `wm_entities` row while disconnected on separate trips. | Every delta carries `base_revision` + HLC. Concurrent mutations to the same `(entity_id, base_revision)` do **not** silently overwrite: the higher HLC wins the active projection while the losing delta is preserved in `wm_revisions` with `conflict=true` and an open loop (`wm_open_loops`) alerting the user to reconcile. |
| **Compromised or Stolen Paired LAN Device** | A paired Frogger is physically stolen or rooted by an adversary on the LAN. | (1) Powered-off theft is mitigated by LUKS encryption on `frogger_vault` (`/data`). (2) If compromised while unlocked, blast radius is strictly limited to `mesh_read`/`mesh_sync` slices and `L0`/`L1` compute—zero `L2`/`L3`/`L4` host access and zero `local_only` data. (3) Owner revokes the peer's Ed25519 pin on surviving Froggers immediately. |
| **Silent LAN Pairing / Rogue Peer** | Attacker on shared Wi-Fi advertises fake `_frogger._tcp.local` or initiates pairing. | Pairing is disabled by default (`pair=0`), requires an explicit 120s window on both devices, and requires physical button confirmation of a 6-digit OLED SAS code. |
| **Stale mDNS / DHCP IP Churn** | Router reassigns peer IP (`192.168.1.42` → `192.168.1.87`) or stale Avahi cache points to a different host. | Peers are identified strictly by **Ed25519 public-key fingerprint**, never IP address. An IP collision fails mTLS handshake immediately. Reconnects trigger an mDNS browse refresh with jittered exponential backoff. |
| **Asymmetric `models_manifest.json`** | Pocket Frogger requests a Wan 2.2 storyboard from a peer that only has `qwen4-35b-a3b` installed. | Pre-dispatch `/mesh/v1/capabilities` check validates exact model IDs and quantization tags. On mismatch, the job either falls back to local `overnight` queueing or splits stages (LLM storyboard on peer, diffusion locally, or vice versa). |
| **Thermal / OOM Contention on Peer** | Offloaded `overnight` job collides with interactive user chat on the desk Frogger. | Desk Frogger maps all remote jobs to `priority <= research_later/overnight` inside `AdaptiveThroughputGate` and `ModelLeaseManager`; local interactive Chat/Voice (`priority=100`) always preempts remote compute immediately. |

---

## 8. Architectural Design Options Comparison

| Criterion | Option A: Star-Hub | Option B: Peer-to-Peer CRDT Mesh | Option C: Explicit Pull-Only Federation |
| :--- | :--- | :--- | :--- |
| **Topology** | One designated "Home Base" Frogger acts as canonical coordinator; pocket units sync only with hub. | Any paired Frogger gossips signed CRDT deltas with any reachable peer on the LAN. | No background gossip. Peers perform explicit on-demand or scheduled signed slice pulls and direct mTLS job RPCs. |
| **Conflict Resolution** | Simple (hub serializes writes; rejects stale `expected_revision`). | Complex (HLC + causal hash chains + LWW/conflict-branch CRDTs across N peers). | Deterministic (pull-time 3-way diff against `wm_revisions`; explicit conflict queue). |
| **Availability When Hub Is Off** | Poor — two pocket Froggers cannot sync or hand off jobs without the hub. | High — any two paired devices on the same LAN can converge directly. | High for pairwise handoff; sync occurs whenever two peers are mutually reachable and user/schedule triggers pull. |
| **Battery & Idle Overhead** | Moderate (periodic hub heartbeats). | Higher (continuous mDNS watch, gossip digests, anti-entropy loops). | **Minimal** (zero background sync traffic; mTLS sockets open only during explicit pull or job handoff). |
| **Attack Surface & Complexity** | Low–Medium (single point of trust; hub compromise exposes all shared slices). | Highest (gossip amplification, subtle CRDT edge cases, harder to audit). | **Lowest** (small stateless RPC surface, easy to audit, strictly user-driven). |
| **Best Fit For** | Households with 1 always-on desk Frogger + 2–3 pocket units. | Small teams co-editing a live World Model in real time on a shared LAN. | Privacy-first single owners with 2 Froggers wanting selective sync + overnight compute offload. |

---

## 9. Concrete Recommendation

**Adopt a phased rollout starting with Option C (Explicit Pull-Only Federation + Direct mTLS Task Handoff) for Mesh v1:**

1. **Why Option C First:** It directly delivers the two highest-value multi-Frogger capabilities—**offloading `overnight` Wan 2.2 / deep-research jobs to an AC-powered peer** and **pulling explicitly tagged `mesh_read` / `mesh_sync` World Model & RAG slices**—with the smallest possible attack surface, zero background battery/radio drain on pocket appliances, and completely predictable conflict handling.
2. **Evolution Path (Mesh v2):** Because Option C's delta format already uses signed append-only `wm_revisions` envelopes with HLC timestamps and `parent_delta_sha256` links, Frogger can later layer selective **Option B (Peer-to-Peer CRDT convergence)** exclusively onto `mesh_sync`-tagged project slices without breaking wire compatibility, key pinning, or the L0/L1 task-handoff boundary.
