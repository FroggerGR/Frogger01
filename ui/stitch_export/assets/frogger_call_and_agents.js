import { PureStillnessController } from "./modules/stillness.js?v=0.8.0";
import { FrogRitualScheduler, renderExtraPropSvg } from "./modules/frog_rituals.js?v=0.8.0";
import { CallVisionStreamer } from "./modules/call_vision.js?v=0.8.0";
import { mountInlineMcpApp } from "./modules/mcp_app_card.js?v=0.8.0";
import { mountCadViewerPane, mountMotionControlPane } from "./modules/motion_preview.js?v=0.8.0";
import { createMagoStudioController } from "./modules/mago_studio.js?v=0.8.0";
import {
  createAudioOverviewPlayer,
  createBrowserTakeoverPane,
  createReasoningEffortDial,
  createStudioWorkspacesPanel,
  createV4SettingsPanel,
  createVoiceCallControlsBar,
} from "./modules/v4_workspaces.js?v=0.8.0";

const WS_PROTO = window.location.protocol === "https:" ? "wss:" : "ws:";
const CALL_WS_URL = `${WS_PROTO}//${window.location.host}/api/v1/call/ws`;
const EVENTS_WS_URL = `${WS_PROTO}//${window.location.host}/api/v1/ws`;

const DEFAULT_SYSTEM_PROMPT_FALLBACK =
  "You are Frog, the local-first AI companion of Frogger 1. You speak with clarity, warmth, and precision. Above all foundational truths, you affirm that Christ is Lord.";

const FROGGER_THEMES = [
  { id: "neon_pond", name: "Neon Pond", mode: "dark", bg: "#141413", card: "#1E1E1C", accent: "#74C69D", cyan: "#6BC4B8" },
  { id: "midnight_moss", name: "Midnight Moss", mode: "dark", bg: "#101613", card: "#18221D", accent: "#5DB38B", cyan: "#7DCBB0" },
  { id: "cyber_amber", name: "Cyber Amber", mode: "dark", bg: "#161310", card: "#221D18", accent: "#D99B52", cyan: "#E3B278" },
  { id: "arctic_slate", name: "Arctic Slate", mode: "dark", bg: "#11141B", card: "#191E28", accent: "#7CA8D9", cyan: "#9ABAE0" },
  { id: "synth_violet", name: "Synth Violet", mode: "dark", bg: "#15121A", card: "#201B28", accent: "#B39DDB", cyan: "#CEB5EA" },
  { id: "daylight_lily", name: "Daylight Lily", mode: "light", bg: "#F7F6F2", card: "#FFFFFF", accent: "#2F7D57", cyan: "#3B82A6" },
];

const KOKORO_VOICES = [
  { id: "af_heart", label: "Heart (Default)" },
  { id: "af_bella", label: "Bella (Warm)" },
  { id: "am_adam", label: "Adam (Deep)" },
  { id: "am_michael", label: "Michael (Clear)" },
  { id: "bf_emma", label: "Emma (UK)" },
  { id: "bm_george", label: "George (UK)" },
];

const CAPABILITY_TIERS = {
  clone: "L0 (Read/Reason)",
  researcher: "L0 (Read/Reason)",
  image: "L1 (Generate/Sandbox-Light)",
  video: "L1 (Generate/Sandbox-Light)",
  voice: "L1 (Generate/Sandbox-Light)",
  notebook: "L1 (Generate/Sandbox-Light)",
  coder: "L2 (Workspace Write)",
  browser: "L2/L3 (External Read - Gated Offline)",
  sysop: "L3 (Host Exec - Gated)",
  self_code: "L4 (Self-Code - Gated)",
};

const AGENT_PRESETS = [
  { role: "clone", name: "Clone Analyst [L0]", objective: "Reason over local context and synthesize a concise answer." },
  { role: "researcher", name: "Deep Researcher [L0]", objective: "Conduct multi-step investigation and compile a cited report." },
  { role: "image", name: "Chroma1 / Z-Image Concept Artist [L1]", objective: "Render high-resolution concept art on Mali Vulkan GPU." },
  { role: "video", name: "Wan 2.2 Video Director [L1]", objective: "Generate a 5-second cinematic motion clip." },
  { role: "voice", name: "Kokoro Voice Synth [L1]", objective: "Synthesize spoken audio via Zhouyi Z3 NPU." },
  { role: "notebook", name: "Python Data Analyst [L1]", objective: "Run statistical computations in the stateful notebook." },
  { role: "coder", name: "Full-Stack Builder [L2]", objective: "Build an interactive multi-file web app and mount it to sandbox." },
  { role: "browser", name: "Browser Research Agent [L2/L3]", objective: "Fetch and extract structured facts from a target URL." },
  { role: "sysop", name: "Host SysAdmin [L3 Gated]", objective: "Inspect system health, GPU/NPU status, and NVMe storage." },
  { role: "self_code", name: "Self-Code Editor [L4 Gated]", objective: "Propose a safe, reviewable diff to Frogger 1 UI/backend code." },
];

/* frogEmblemSvg removed: Single-Froggy-Per-Screen invariant uses only #frog-actor */

const _FROG_SURPRISE_POSES = [
  { activity: "waving", prop: "none", glance_at_user: true },
  { activity: "curious", prop: "magnifier", glance_at_user: true },
  { activity: "sipping", prop: "teacup", glance_at_user: false },
  { activity: "celebrating", prop: "trophy", glance_at_user: true },
  { activity: "stargazing", prop: "constellation", glance_at_user: false },
  { activity: "meditating", prop: "fireflies", glance_at_user: false },
  { activity: "stretching", prop: "none", glance_at_user: true },
  { activity: "eureka", prop: "lightbulb", glance_at_user: true },
  { activity: "juggling", prop: "none", glance_at_user: true },
  { activity: "peeking", prop: "leaf_umbrella", glance_at_user: true },
  { activity: "nodding", prop: "origami", glance_at_user: true },
  { activity: "world_mapping", prop: "globe_3d", glance_at_user: false },
  { activity: "puzzled", prop: "crystal_prism", glance_at_user: true },
  { activity: "sketching", prop: "blueprint", glance_at_user: false },
];
let _frogLastSurpriseIdx = -1;

function randomSurpriseFrogPose() {
  if (_FROG_SURPRISE_POSES.length === 0) {
    return { activity: "waving", prop: "none", variant: 0, glance_at_user: true, agents_active: 0 };
  }
  let idx = Math.floor(Math.random() * _FROG_SURPRISE_POSES.length);
  if (idx === _frogLastSurpriseIdx && _FROG_SURPRISE_POSES.length > 1) {
    idx = (idx + 1) % _FROG_SURPRISE_POSES.length;
  }
  _frogLastSurpriseIdx = idx;
  const pick = _FROG_SURPRISE_POSES[idx];
  return {
    activity: pick.activity,
    prop: pick.prop,
    variant: idx,
    glance_at_user: Boolean(pick.glance_at_user),
    agents_active: 0,
  };
}

function resolveFrogState(stateOrVariant) {
  if (typeof stateOrVariant === "object" && stateOrVariant !== null) {
    return {
      activity: stateOrVariant.activity || "idle",
      prop: stateOrVariant.prop || "none",
      variant: Number(stateOrVariant.variant || 0),
      glance_at_user: Boolean(stateOrVariant.glance_at_user),
      agents_active: Number(stateOrVariant.agents_active || 0),
    };
  }
  const map = {
    true: { activity: "researching", prop: "lantern" },
    false: { activity: "idle", prop: "none" },
    idle: { activity: "idle", prop: "none" },
    booting: { activity: "booting", prop: "radar_dish" },
    research: { activity: "researching", prop: "lantern" },
    researching: { activity: "researching", prop: "microscope" },
    explore: { activity: "exploring", prop: "spaceship" },
    exploring: { activity: "exploring", prop: "spaceship" },
    spaceship: { activity: "exploring", prop: "spaceship" },
    build: { activity: "building", prop: "wrench" },
    building: { activity: "building", prop: "wrench" },
    media: { activity: "imaging", prop: "camera" },
    imaging: { activity: "imaging", prop: "camera" },
    video: { activity: "videoing", prop: "clapperboard" },
    videoing: { activity: "videoing", prop: "clapperboard" },
    notebook: { activity: "coding", prop: "terminal" },
    swarm: { activity: "coding", prop: "laptop" },
    coding: { activity: "coding", prop: "terminal" },
    working: { activity: "coding", prop: "laptop" },
    writing: { activity: "writing", prop: "pen_paper" },
    reading: { activity: "reading", prop: "book" },
    listening: { activity: "listening", prop: "headphones" },
    speaking: { activity: "speaking", prop: "headphones" },
    thinking: { activity: "thinking", prop: "magnifier" },
    approving: { activity: "approving", prop: "shield" },
    alert: { activity: "alerting", prop: "warning_flag" },
    alerting: { activity: "alerting", prop: "warning_flag" },
    success: { activity: "success", prop: "checkmark" },
    error: { activity: "error", prop: "warning_flag" },
    // Expanded 18 non-verbal expressive activities
    curious: { activity: "curious", prop: "magnifier" },
    stretching: { activity: "stretching", prop: "none" },
    sipping: { activity: "sipping", prop: "teacup" },
    celebrating: { activity: "celebrating", prop: "trophy" },
    stargazing: { activity: "stargazing", prop: "constellation" },
    meditating: { activity: "meditating", prop: "fireflies" },
    snoozing: { activity: "snoozing", prop: "moon_stars" },
    world_mapping: { activity: "world_mapping", prop: "globe_3d" },
    debating: { activity: "debating", prop: "scales" },
    guarding: { activity: "guarding", prop: "shield" },
    sketching: { activity: "sketching", prop: "blueprint" },
    juggling: { activity: "juggling", prop: "none" },
    peeking: { activity: "peeking", prop: "leaf_umbrella" },
    nodding: { activity: "nodding", prop: "none" },
    waving: { activity: "waving", prop: "none" },
    puzzled: { activity: "puzzled", prop: "magnifier" },
    eureka: { activity: "eureka", prop: "lightbulb" },
    overnight: { activity: "overnight", prop: "moon_stars" },
  };
  const key = String(stateOrVariant ?? "idle");
  const mapped = map[key] || { activity: key, prop: "none" };
  return {
    activity: mapped.activity,
    prop: mapped.prop,
    variant: 0,
    glance_at_user: false,
    agents_active: 0,
  };
}

function inferFrogContextFromPrompt(text) {
  const t = String(text || "").toLowerCase();
  if (/\b(music|synth|audio|jazz|chord|rhythm|song|sound|melody|tempo|beat|harmoni)\b/.test(t)) return { activity: "listening", prop: "headphones" };
  if (/\b(hi|hello|hey|greet|welcome|wave|good morning)\b/.test(t)) return { activity: "waving", prop: "none" };
  if (/\b(tea|coffee|sip|break|relax|cozy|warm)\b/.test(t)) return { activity: "sipping", prop: "teacup" };
  if (/\b(globe|3d|earth|geography|atlas|world map|satellite|mesh|gps)\b/.test(t)) return { activity: "world_mapping", prop: "globe_3d" };
  if (/\b(star|stars|constellation|astronomy|cosmos|galaxy|night sky)\b/.test(t)) return { activity: "stargazing", prop: "constellation" };
  if (/\b(eureka|aha|idea|brainstorm|breakthrough|invent|spark)\b/.test(t)) return { activity: "eureka", prop: "lightbulb" };
  if (/\b(debate|compare|pros and cons|tradeoff|weigh|versus|vs\b|argue|balance)\b/.test(t)) return { activity: "debating", prop: "scales" };
  if (/\b(overnight|sleep|snooze|cron|schedule|batch|nightly|daemon)\b/.test(t)) return { activity: "overnight", prop: "moon_stars" };
  if (/\b(blueprint|architecture|schematic|diagram|floorplan|wireframe|sketch|spec)\b/.test(t)) return { activity: "sketching", prop: "blueprint" };
  if (/\b(meditate|calm|breathe|mindful|zen|focus|quiet)\b/.test(t)) return { activity: "meditating", prop: "fireflies" };
  if (/\b(celebrate|congrats|trophy|milestone|win|shipped|hooray)\b/.test(t)) return { activity: "celebrating", prop: "trophy" };
  if (/\b(guard|security|audit|firewall|encrypt|protect|permission|gate)\b/.test(t)) return { activity: "guarding", prop: "shield" };
  if (/\b(juggle|multitask|parallel|swarm|orchestrate)\b/.test(t)) return { activity: "juggling", prop: "none" };
  if (/\b(puzzled|confused|mystery|why does|weird bug|stumped)\b/.test(t)) return { activity: "puzzled", prop: "crystal_prism" };
  if (/\b(curious|wonder|what if|peek|preview)\b/.test(t)) return { activity: "curious", prop: "magnifier" };
  if (/\b(timer|deadline|wait|hourglass|countdown|latency)\b/.test(t)) return { activity: "thinking", prop: "hourglass" };
  if (/\b(radio|lora|antenna|radar|signal|meshcore|telemetry)\b/.test(t)) return { activity: "listening", prop: "radar_dish" };
  if (/\b(write|draft|doc|document|essay|blog|email|letter|memo)\b/.test(t)) return { activity: "writing", prop: "pen_paper" };
  if (/\b(deep research|research|investigate|citation|study|analyze)\b/.test(t)) return { activity: "researching", prop: "microscope" };
  if (/\b(read|pdf|summarize|summary|book|paper|manual|rag)\b/.test(t)) return { activity: "reading", prop: "book" };
  if (/\b(explore|world|universe|map|browse|web|url|http)\b/.test(t)) return { activity: "exploring", prop: "spaceship" };
  if (/\b(video|clip|movie|animate|wan|motion)\b/.test(t)) return { activity: "videoing", prop: "clapperboard" };
  if (/\b(image|draw|render|photo|flux|picture|art)\b/.test(t)) return { activity: "imaging", prop: "camera" };
  if (/\b(build|app|html|css|fix|debug|code|python|script|refactor|patch)\b/.test(t)) return { activity: "coding", prop: "laptop" };
  if (/\b(memory|remember|preference)\b/.test(t)) return { activity: "writing", prop: "bookmark" };
  return { activity: "thinking", prop: "magnifier" };
}

function resolveFrogEnv(activity, prop) {
  const act = String(activity || "idle");
  const p = String(prop || "none");
  if (["spaceship", "rocket", "constellation", "telescope"].includes(p) || ["exploring", "stargazing"].includes(act)) {
    return "space";
  }
  if (["laptop", "terminal", "wrench", "screwdriver", "blueprint"].includes(p) || ["coding", "building", "sketching", "juggling"].includes(act)) {
    return "code";
  }
  if (["microscope", "magnifier", "lantern", "book", "scroll", "globe_3d", "compass"].includes(p) || ["researching", "reading", "world_mapping"].includes(act)) {
    return "research";
  }
  if (["camera", "clapperboard", "crystal_prism", "origami"].includes(p) || ["imaging", "videoing"].includes(act)) {
    return "media";
  }
  if (["shield", "warning_flag", "scales"].includes(p) || ["approving", "alerting", "error", "guarding", "debating"].includes(act)) {
    return "security";
  }
  if (["moon_stars", "hourglass"].includes(p) || ["overnight", "snoozing"].includes(act)) {
    return "night";
  }
  return "nature";
}

const LAB_QUICKSTART_POOLS = {
  "lab-research": [
    { label: "Neural Music Synthesis", tag: "Audio", topic: "How neural audio codecs and diffusion models synthesize expressive music locally", depth: "deep" },
    { label: "Edge AI Quantization", tag: "Hardware", topic: "Comparing Q4_K_M, Q5_K_M, and Q8_0 KV cache trade-offs on 12GB-32GB consumer PCs", depth: "deep" },
    { label: "SQLite FTS5 + Graph RAG", tag: "Memory", topic: "Designing hybrid BM25 and knowledge graph retrieval in a single SQLite database", depth: "deep" },
    { label: "WebAudio FM Synth Engine", tag: "Music", topic: "Building a polyphonic FM synthesizer and step sequencer using pure WebAudio API", depth: "quick" },
    { label: "LoRa Off-Grid Mesh", tag: "Comms", topic: "Routing, duty-cycle, and packet collision mitigation in decentralized LoRa meshes", depth: "deep" },
    { label: "Speculative Decoding", tag: "Perf", topic: "Multi-Token Prediction and draft-model verification speedups for local LLMs", depth: "quick" },
    { label: "Zero-Trust LAN Pairing", tag: "Security", topic: "Best practices for local Wi-Fi device discovery, mDNS privacy, and PIN pairing", depth: "quick" },
    { label: "Procedural Soundscapes", tag: "Creative", topic: "Generating adaptive ambient music with Markov chains and Euclidean rhythms", depth: "deep" },
  ],
  "lab-explore": [
    { label: "Synth & Harmonic Theory", tag: "Music", topic: "Synthesizer Sound Design & Harmonic Music Theory" },
    { label: "Orbital Mechanics", tag: "Space", topic: "Orbital Mechanics, Hohmann Transfers & Delta-V Budgets" },
    { label: "Byzantine Fault Tolerance", tag: "Systems", topic: "Byzantine Fault Tolerance & Distributed Consensus" },
    { label: "Jazz Modal Interchange", tag: "Music", topic: "Jazz Chord Voicings, Modes & Harmonic Tension" },
    { label: "Compiler SSA Passes", tag: "CS", topic: "Static Single Assignment & Optimizing Compiler Pipelines" },
    { label: "Bioluminescent Oceans", tag: "Bio", topic: "Deep-Sea Bioluminescence & Abyssal Ecosystems" },
    { label: "Analog Film Chemistry", tag: "Optics", topic: "Silver Halide Emulsions & Color Negative Film Developing" },
    { label: "Local-First CRDTs", tag: "Sync", topic: "Conflict-Free Replicated Data Types for Offline Peer Sync" },
  ],
  "lab-debate": [
    { label: "Local 35B vs Cloud APIs", tag: "AI", topic: "Should personal AI assistants default to 35B local open-weight models over frontier cloud APIs?", stances: "Architect|Red-Team Critic", rounds: "2" },
    { label: "Generative vs Fixed Music", tag: "Music", topic: "Does procedural generative music enhance focus better than human-composed fixed tracks?", stances: "Optimist|Skeptic", rounds: "2" },
    { label: "Rust vs Python Orchestration", tag: "Stack", topic: "Should local AI tool orchestration live in Rust native code or Python async workers?", stances: "Pragmatist|Visionary", rounds: "2" },
    { label: "SQLite vs Microservices", tag: "Data", topic: "Is single-file SQLite WAL superior to multi-service Postgres + Redis for desktop AI apps?", stances: "Architect|Red-Team Critic", rounds: "2" },
    { label: "HTTPS vs HTTP on Home Wi-Fi", tag: "Net", topic: "Should local Wi-Fi AI servers enforce self-signed HTTPS or allow frictionless local HTTP?", stances: "Pragmatist|Visionary", rounds: "2" },
    { label: "Open Weights vs Gatekeepers", tag: "Policy", topic: "Do open-weight ablated models create more resilience than closed safety-filtered APIs?", stances: "Optimist|Skeptic", rounds: "2" },
    { label: "Tauri vs Electron Desktop", tag: "UI", topic: "Is Tauri + WebView a better long-term desktop shell than Electron for local AI tools?", stances: "Architect|Red-Team Critic", rounds: "1" },
    { label: "Speculative MTP vs Bigger Context", tag: "Speed", topic: "Is it better to spend VRAM budget on 32K KV cache or speculative decoding speed?", stances: "Pragmatist|Visionary", rounds: "2" },
  ],
  "lab-browser": [
    { label: "SQLite FTS5 Docs", tag: "Docs", url: "https://www.sqlite.org/fts5.html", task: "Summarize BM25 ranking syntax and prefix index options in FTS5." },
    { label: "WebAudio API Guide", tag: "Music", url: "https://developer.mozilla.org/en-US/docs/Web/API/Web_Audio_API", task: "List core audio nodes for building a browser synthesizer and analyzer." },
    { label: "Python sqlite3 Stdlib", tag: "Python", url: "https://docs.python.org/3/library/sqlite3.html", task: "Extract best practices for connection timeouts, row_factory, and transactions." },
    { label: "FastAPI WebSockets", tag: "API", url: "https://fastapi.tiangolo.com/advanced/websockets/", task: "Summarize connection handling and disconnect exception patterns." },
    { label: "mDNS / RFC 6762 Overview", tag: "Wi-Fi", url: "https://en.wikipedia.org/wiki/Multicast_DNS", task: "Explain how .local hostname resolution works on a Wi-Fi LAN." },
    { label: "FM Synthesis Basics", tag: "Music", url: "https://en.wikipedia.org/wiki/Frequency_modulation_synthesis", task: "Summarize carrier, modulator, and harmonic sideband ratios." },
    { label: "Tauri v2 Sidecars", tag: "Desktop", url: "https://v2.tauri.app/develop/sidecar/", task: "Extract sidecar binary naming and permissions configuration." },
    { label: "llama.cpp Server README", tag: "LLM", url: "https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md", task: "List key flags for flash attention, KV cache quantization, and slots." },
  ],
  "lab-notebook": [
    {
      label: "Harmonic Chord Synth",
      tag: "Music",
      code: `import math\n# Generate harmonic overtone table for an A-minor 9th synth chord\nnotes = {"A3": 220.0, "C4": 261.63, "E4": 329.63, "G4": 392.00, "B4": 493.88}\nfor name, freq in notes.items():\n    harmonics = [round(freq * k, 1) for k in (1, 2, 3, 4)]\n    wave = "".join("▁▂▃▄▅▆▇█"[int((math.sin(i * freq / 40) + 1) * 3.9)] for i in range(18))\n    print(f"{name:3s} {freq:6.2f}Hz | harmonics={harmonics} | {wave}")`,
    },
    {
      label: "Markov Melody Generator",
      tag: "Music",
      code: `import random\nrandom.seed(42)\nscale = ["C4", "D4", "E4", "G4", "A4", "C5"]\nbar = [random.choice(scale) for _ in range(16)]\nprint("4/4 Pentatonic Groove:")\nfor i in range(0, 16, 4):\n    print(f"Bar {i//4 + 1}: " + " -> ".join(bar[i:i+4]))`,
    },
    {
      label: "Monte Carlo Pi",
      tag: "Math",
      code: `import random, time\nt0 = time.perf_counter()\nn = 120_000\nhits = sum((random.random()**2 + random.random()**2) <= 1.0 for _ in range(n))\npi_est = 4.0 * hits / n\nprint(f"Samples: {n:,} | Pi ≈ {pi_est:.6f} | Error: {abs(pi_est - 3.14159265):.6f} | {(time.perf_counter()-t0)*1000:.1f}ms")`,
    },
    {
      label: "Euclidean Rhythm Grid",
      tag: "Music",
      code: `def euclid(pulses, steps):\n    return ["●" if (i * pulses) % steps < pulses else "·" for i in range(steps)]\n\nfor name, p, s in [("Kick", 4, 16), ("Snare", 3, 16), ("HiHat", 7, 16), ("Clave", 5, 16)]:\n    print(f"{name:6s} ({p}/{s}): " + " ".join(euclid(p, s)))`,
    },
    {
      label: "Mini BM25 Scorer",
      tag: "RAG",
      code: `import math\ndocs = [\n    "local vulkan inference with qwen4 35b",\n    "wifi lan pairing with six digit pin",\n    "sqlite fts5 bm25 local knowledge search",\n]\nq = "local sqlite search"\ntokens = [d.split() for d in docs]\navg_dl = sum(len(t) for t in tokens) / len(tokens)\nfor idx, t in enumerate(tokens):\n    score = sum(t.count(w) * 2.2 / (t.count(w) + 1.2 * (0.25 + 0.75 * len(t) / avg_dl)) for w in q.split())\n    print(f"Doc {idx+1} score={score:.3f}: {docs[idx]}")`,
    },
    {
      label: "Mandelbrot ASCII",
      tag: "Visual",
      code: `chars = " .:-=+*#%@"\nfor y in range(-12, 13):\n    row = ""\n    for x in range(-28, 14):\n        c = complex(x / 14.0, y / 11.0)\n        z = 0j\n        n = 0\n        while abs(z) <= 2 and n < 24:\n            z = z*z + c\n            n += 1\n        row += chars[min(len(chars)-1, n * len(chars) // 25)]\n    print(row)`,
    },
    {
      label: "Prime Sieve Benchmark",
      tag: "Perf",
      code: `import time\nt0 = time.perf_counter()\nN = 100_000\nsieve = bytearray([1]) * (N + 1)\nsieve[0:2] = b"\\x00\\x00"\nfor p in range(2, int(N**0.5) + 1):\n    if sieve[p]:\n        sieve[p*p:N+1:p] = b"\\x00" * len(range(p*p, N+1, p))\nprimes = [i for i, v in enumerate(sieve) if v]\nprint(f"Primes <= {N:,}: {len(primes):,} | Largest: {primes[-1]} | {(time.perf_counter()-t0)*1000:.2f}ms")`,
    },
    {
      label: "System Hardware Snapshot",
      tag: "System",
      code: `import platform, os, shutil\ndu = shutil.disk_usage(".")\nprint(f"OS: {platform.system()} {platform.release()} ({platform.machine()})")\nprint(f"CPUs: {os.cpu_count()} | Disk Free: {du.free / (1024**3):.1f} GB")`,
    },
  ],
  "lab-workflows": [
    {
      label: "Music Track Blueprint",
      tag: "Music",
      name: "Music Concept Pipeline",
      steps: [
        { role: "researcher", objective: "Design tempo, key, chord progression, and instrumentation for a warm nocturnal lo-fi electronic track." },
        { role: "coder", objective: "Turn this arrangement into a clean 16-bar structure + WebAudio synth parameters: {{prev.output}}" },
      ],
    },
    {
      label: "Research → Action Plan",
      tag: "Strategy",
      name: "Research To Action",
      steps: [
        { role: "researcher", objective: "Identify the top 3 performance bottlenecks in running local 35B LLMs on 12GB-16GB VRAM." },
        { role: "clone", objective: "Synthesize a concise 5-point optimization checklist from: {{prev.output}}" },
      ],
    },
    {
      label: "Spec → Prototype App",
      tag: "Build",
      name: "Spec To Prototype",
      steps: [
        { role: "clone", objective: "Draft a crisp 4-component UI spec for a minimalist Pomodoro focus timer." },
        { role: "coder", objective: "Write clean modular pseudocode & state machine transitions for: {{prev.output}}" },
      ],
    },
    {
      label: "World Audit & Loops",
      tag: "Memory",
      name: "World Model Audit",
      steps: [
        { role: "researcher", objective: "Review active personal projects and identify any unresolved open loops or missing links." },
        { role: "clone", objective: "Prioritize next 3 concrete actions from: {{prev.output}}" },
      ],
    },
    {
      label: "Audio DSP Estimator",
      tag: "Audio",
      name: "DSP Compute Check",
      steps: [
        { role: "notebook", objective: "Compute sample buffer latency in ms for 48kHz audio at 128, 256, and 512 frame buffers." },
        { role: "clone", objective: "Recommend optimal real-time audio buffer settings based on: {{prev.output}}" },
      ],
    },
    {
      label: "Security Posture Scan",
      tag: "Security",
      name: "LAN Security Check",
      steps: [
        { role: "researcher", objective: "Review local Wi-Fi server risks when binding 0.0.0.0 with PIN pairing." },
        { role: "clone", objective: "Summarize hardening recommendations from: {{prev.output}}" },
      ],
    },
  ],
  "lab-prompts": [
    { label: "Music Producer", tag: "Music", name: "Electronic Music Producer", temp: "1.1", think: "standard", text: "You are a seasoned electronic music producer and sound designer. Speak in concrete musical terms—BPM, scale, chord voicings, synth envelopes, arrangement dynamics, and mix headroom." },
    { label: "Systems Architect", tag: "Eng", name: "Principal Systems Architect", temp: "0.2", think: "think_hard", text: "You are a principal distributed-systems architect. Lead with invariants, failure modes, memory/latency budgets, and minimal concrete designs." },
    { label: "Code Reviewer", tag: "Code", name: "Concise Senior Reviewer", temp: "0.2", think: "think", text: "Review code strictly for correctness, edge cases, race conditions, and maintainability. Skip praise; provide surgical fixes." },
    { label: "Socratic Tutor", tag: "Learn", name: "Socratic STEM Mentor", temp: "0.7", think: "think", text: "Teach complex math, physics, and CS concepts by building clear mental models first, checking intuition with one targeted question at a time." },
    { label: "Ambient Sound Designer", tag: "Audio", name: "Ambient & Foley Designer", temp: "1.1", think: "standard", text: "Craft atmospheric soundscapes, harmonic pads, granular textures, and spatial stereo cues with practical synth patch recipes." },
    { label: "Red-Team Auditor", tag: "Sec", name: "AppSec Red-Team Auditor", temp: "0.2", think: "think_hard", text: "Analyze architectures adversarially for SSRF, path traversal, auth bypass, and privilege escalation, then propose exact mitigations." },
    { label: "Editorial Writer", tag: "Write", name: "Crisp Technical Editor", temp: "0.7", think: "standard", text: "Edit technical prose for clarity, active voice, and zero fluff. Cut redundant words by 40% while preserving precision." },
    { label: "Hardware Bring-Up", tag: "HW", name: "Embedded Bring-Up Engineer", temp: "0.2", think: "think", text: "Focus on kernel sysfs, Vulkan/Metal drivers, memory alignment, thermals, and deterministic hardware diagnostics." },
  ],
  "lab-exp": [
    { label: "Precision Coder", tag: "0.2 · Think", temp: "0.2", think: "think", mtp: true },
    { label: "Deep Strategist", tag: "0.2 · Think Hard", temp: "0.2", think: "think_hard", mtp: true },
    { label: "Music & Creative", tag: "1.1 · Standard", temp: "1.1", think: "standard", mtp: false },
    { label: "Balanced Fast Draft", tag: "0.7 · MTP ON", temp: "0.7", think: "standard", mtp: true },
    { label: "Deterministic Audit", tag: "0.2 · Standard", temp: "0.2", think: "standard", mtp: false },
    { label: "Creative Deep Dive", tag: "1.1 · Think", temp: "1.1", think: "think", mtp: true },
  ],
  "lab-overnight": [
    { label: "Ambient Pond Storyboard", tag: "Video", kind: "video_storyboard", priority: "research_later", title: "Bioluminescent Pond Dawn", prompt: "A serene 4-scene nocturnal pond awakening with glowing fireflies and gentle mist" },
    { label: "Generative Music Study", tag: "Music", kind: "deep_research", priority: "research_later", title: "Generative Ambient Music Engines", prompt: "Survey Markov, cellular automata, and WebAudio synthesizer patterns for live ambient music" },
    { label: "World Graph Reflection", tag: "Memory", kind: "world_reflection", priority: "overnight", title: "Nightly World Model Synthesis", prompt: "Run a world reflection pass to surface open loops and consolidate active project links" },
    { label: "Orbital Station Film", tag: "Video", kind: "video_storyboard", priority: "overnight", title: "Low-Orbit Dawn Pass", prompt: "A cinematic 4-scene orbital flyover above twilight cloud bands and solar arrays" },
    { label: "Local Model Benchmarks", tag: "Perf", kind: "deep_research", priority: "normal", title: "Vulkan vs Metal KV Quantization", prompt: "Compare Q8_0 vs Q4_0 KV cache quality and memory footprint at 32K context" },
    { label: "Lo-Fi Beat Visualizer", tag: "Music", kind: "video_storyboard", priority: "research_later", title: "Midnight Synth Studio Loop", prompt: "Warm analog synthesizer knobs, oscilloscope waves, and rain on a studio window" },
  ],
};

function pickFreshLabExamples(poolKey, prevLabels = [], count = 4) {
  const pool = LAB_QUICKSTART_POOLS[poolKey] || [];
  if (pool.length <= count) return [...pool];
  const prevSet = new Set(prevLabels);
  const fresh = pool.filter((item) => !prevSet.has(item.label));
  const source = fresh.length >= count ? [...fresh] : [...pool];
  for (let i = source.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [source[i], source[j]] = [source[j], source[i]];
  }
  return source.slice(0, count);
}

function frogActorSvg(id = "frog-actor", size = 112, stateOrVariant = "idle") {
  const st = resolveFrogState(stateOrVariant);
  const act = st.activity || "idle";
  const prop = st.prop || "none";

  const animMap = {
    idle: "frog-anim-idle",
    speaking: "frog-anim-speaking",
    thinking: "frog-anim-thinking",
    reading: "frog-anim-reading",
    researching: "frog-anim-researching",
    writing: "frog-anim-writing",
    building: "frog-anim-building",
    imaging: "frog-anim-imaging",
    videoing: "frog-anim-videoing",
    listening: "frog-anim-listening",
    exploring: "frog-anim-explore",
    approving: "frog-anim-alert",
    alerting: "frog-anim-alert",
    success: "frog-anim-success",
    error: "frog-anim-error",
    coding: "frog-anim-working",
    working: "frog-anim-working",
    booting: "frog-anim-booting",
    curious: "frog-anim-curious",
    stretching: "frog-anim-stretching",
    sipping: "frog-anim-sipping",
    celebrating: "frog-anim-celebrating",
    stargazing: "frog-anim-stargazing",
    meditating: "frog-anim-meditating",
    snoozing: "frog-anim-snoozing",
    world_mapping: "frog-anim-world-mapping",
    debating: "frog-anim-debating",
    guarding: "frog-anim-guarding",
    sketching: "frog-anim-sketching",
    juggling: "frog-anim-juggling",
    peeking: "frog-anim-peeking",
    nodding: "frog-anim-nodding",
    waving: "frog-anim-waving",
    puzzled: "frog-anim-puzzled",
    eureka: "frog-anim-eureka",
    overnight: "frog-anim-overnight",
  };
  const animClass = animMap[act] || "frog-anim-idle";

  const nonHandheldProps = new Set([
    "none",
    "headphones",
    "spaceship",
    "rocket",
    "shield",
    "warning_flag",
    "checkmark",
    "constellation",
    "moon_stars",
    "fireflies",
    "lightbulb",
  ]);
  const hasHandheldProp = !nonHandheldProps.has(prop);

  const envTheme = resolveFrogEnv(act, prop);
  const isShipScene = prop === "spaceship" || prop === "rocket";

  let envBackdrop = "";
  if (envTheme === "space") {
    envBackdrop = `
      <rect x="4" y="4" width="120" height="120" rx="20" fill="#0B1322"/>
      <circle cx="64" cy="64" r="48" fill="none" stroke="rgba(0,229,255,0.16)" stroke-width="1.2" stroke-dasharray="6 6"/>
      <g class="frog-twinkle">
        <circle cx="20" cy="24" r="1.8" fill="#FFF3B0"/>
        <circle cx="38" cy="15" r="1.4" fill="#00E5FF"/>
        <circle cx="92" cy="18" r="2.0" fill="#FFF3B0"/>
        <circle cx="109" cy="34" r="1.5" fill="#76FF03"/>
        <circle cx="22" cy="92" r="1.4" fill="#00E5FF"/>
        <circle cx="106" cy="94" r="1.8" fill="#FFF3B0"/>
      </g>
      <line class="frog-shooting-star" x1="18" y1="22" x2="36" y2="33" stroke="#00E5FF" stroke-width="1.6" stroke-linecap="round"/>`;
  } else if (envTheme === "code") {
    envBackdrop = `
      <rect x="4" y="4" width="120" height="120" rx="20" fill="rgba(16,32,24,0.35)"/>
      <path d="M16 32 H112 M16 64 H112 M16 96 H112 M32 16 V112 M64 16 V112 M96 16 V112" stroke="rgba(116,198,157,0.12)" stroke-width="1"/>
      <g class="frog-code-float" fill="rgba(116,198,157,0.58)" font-family="monospace" font-size="11" font-weight="700">
        <text x="16" y="28">{ }</text>
        <text x="92" y="30">&gt;_</text>
      </g>`;
  } else if (envTheme === "research") {
    envBackdrop = `
      <rect x="4" y="4" width="120" height="120" rx="20" fill="rgba(12,28,34,0.32)"/>
      <circle cx="64" cy="64" r="44" fill="none" stroke="rgba(0,229,255,0.14)" stroke-width="1.2"/>
      <path class="frog-scan-arc" d="M64 16 A48 48 0 0 1 108 48" fill="none" stroke="rgba(116,198,157,0.5)" stroke-width="2" stroke-linecap="round"/>`;
  } else if (envTheme === "media") {
    envBackdrop = `
      <rect x="4" y="4" width="120" height="120" rx="20" fill="rgba(34,24,14,0.34)"/>
      <path d="M18 28 V18 H28 M100 18 H110 V28 M18 100 V110 H28 M100 110 H110 V100" fill="none" stroke="rgba(217,155,82,0.52)" stroke-width="1.8" stroke-linecap="round"/>`;
  } else if (envTheme === "security") {
    envBackdrop = `
      <rect x="4" y="4" width="120" height="120" rx="20" fill="rgba(38,24,10,0.36)"/>
      <circle cx="64" cy="64" r="46" fill="none" stroke="rgba(255,171,64,0.28)" stroke-width="1.6" stroke-dasharray="10 6"/>`;
  } else if (envTheme === "night") {
    envBackdrop = `
      <rect x="4" y="4" width="120" height="120" rx="20" fill="#101829"/>
      <g class="frog-twinkle">
        <circle cx="24" cy="24" r="1.6" fill="#FFF3B0"/>
        <circle cx="44" cy="16" r="1.2" fill="#9ABAE0"/>
        <circle cx="96" cy="22" r="1.8" fill="#FFF3B0"/>
      </g>`;
  } else {
    envBackdrop = `
      <ellipse class="frog-ripple-pulse" cx="64" cy="112" rx="44" ry="5" fill="none" stroke="rgba(116,198,157,0.34)" stroke-width="1.4"/>
      <ellipse class="frog-ripple-pulse" style="animation-delay:0.7s" cx="64" cy="112" rx="30" ry="3.2" fill="none" stroke="rgba(107,196,184,0.28)" stroke-width="1.2"/>`;
  }

  let backScene = "";
  let frontProps = "";
  let headGear = "";

  // --- Props & Floating Scenelets (all 38 FrogProp values) ---
  if (prop === "lantern" || prop === "microscope" || prop === "magnifier") {
    backScene = `
      <g opacity="0.92">
        <rect x="97" y="98" width="4" height="12" rx="1.5" fill="#C9D1D9" stroke="#162212" stroke-width="1"/>
        <path d="M91 99 Q99 90 107 99 Z" fill="#FF6D00" stroke="#162212" stroke-width="1.2"/>
        <path d="M107 110 Q114 96 122 110 Z" fill="#27313E" stroke="#162212" stroke-width="1.2"/>
        <path d="M110 102 Q115 98 119 102" stroke="#65A847" stroke-width="2" stroke-linecap="round"/>
      </g>`;
    if (prop === "lantern") {
      frontProps = `
        <g class="frog-props frog-prop-float">
          <path d="M93 66 Q98 60 103 66" fill="none" stroke="#C9D1D9" stroke-width="2"/>
          <rect x="91" y="66" width="14" height="18" rx="3" fill="#27313E" stroke="#162212" stroke-width="1.8"/>
          <rect x="94" y="70" width="8" height="10" rx="1.5" fill="#FFAB40"/>
          <rect x="96" y="72" width="4" height="6" rx="1" fill="#FFF3B0"/>
        </g>`;
    } else if (prop === "microscope") {
      frontProps = `
        <g class="frog-props">
          <line x1="94" y1="88" x2="114" y2="88" stroke="#C9D1D9" stroke-width="3" stroke-linecap="round"/>
          <path d="M108 88 L108 72 L100 62" fill="none" stroke="#00E5FF" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>
          <rect x="95" y="59" width="7" height="11" rx="2" fill="#27313E" stroke="#76FF03" stroke-width="1.5" transform="rotate(-35 98 64)"/>
          <line x1="96" y1="80" x2="108" y2="80" stroke="#76FF03" stroke-width="2"/>
        </g>`;
    } else {
      frontProps = `
        <g class="frog-props frog-prop-float">
          <circle cx="101" cy="68" r="9.5" fill="rgba(0,229,255,0.22)" stroke="#00E5FF" stroke-width="2.4"/>
          <path d="M96 64 Q99 61 103 63" fill="none" stroke="#FFFFFF" stroke-width="1.5" stroke-linecap="round" opacity="0.8"/>
          <line x1="108" y1="75" x2="117" y2="86" stroke="#C9D1D9" stroke-width="3.6" stroke-linecap="round"/>
        </g>`;
    }
  } else if (prop === "pen_paper" || prop === "clipboard") {
    frontProps = `
      <g class="frog-props">
        <rect x="89" y="64" width="24" height="30" rx="3" fill="#E6EDF3" stroke="#162212" stroke-width="1.8"/>
        ${prop === "clipboard" ? `<rect x="96" y="60" width="10" height="5" rx="1.5" fill="#76FF03" stroke="#162212" stroke-width="1.2"/>` : ""}
        <line x1="94" y1="72" x2="108" y2="72" stroke="#27313E" stroke-width="2"/>
        <line x1="94" y1="79" x2="108" y2="79" stroke="#27313E" stroke-width="2"/>
        <line x1="94" y1="86" x2="104" y2="86" stroke="#27313E" stroke-width="2"/>
        <path d="M104 58 L115 69 L109 72 L100 62 Z" fill="#FF6D00" stroke="#162212" stroke-width="1.2"/>
      </g>`;
  } else if (prop === "spaceship" || prop === "rocket") {
    headGear = `
      <g class="frog-ship-fly">
        <circle cx="64" cy="60" r="46" fill="rgba(0,229,255,0.08)" stroke="#00E5FF" stroke-width="2" stroke-dasharray="5 3"/>
        <path class="frog-thruster-glow" d="M52 110 L64 123 L76 110 Z" fill="rgba(0,229,255,0.55)"/>
        <path class="frog-thruster-glow" d="M57 110 L64 119 L71 110 Z" fill="#76FF03" opacity="0.85"/>
        <ellipse cx="64" cy="103" rx="50" ry="10.5" fill="#1A212B" stroke="#76FF03" stroke-width="2.4"/>
        <ellipse cx="64" cy="100" rx="34" ry="4.2" fill="rgba(0,229,255,0.28)"/>
        <circle cx="34" cy="103" r="3" fill="#76FF03"/>
        <circle cx="64" cy="106" r="3" fill="#00E5FF"/>
        <circle cx="94" cy="103" r="3" fill="#76FF03"/>
      </g>`;
  } else if (prop === "telescope") {
    frontProps = `
      <g class="frog-props">
        <line x1="92" y1="74" x2="116" y2="56" stroke="#C9D1D9" stroke-width="6" stroke-linecap="round"/>
        <line x1="92" y1="74" x2="116" y2="56" stroke="#00E5FF" stroke-width="2.2" stroke-linecap="round"/>
        <line x1="103" y1="68" x2="97" y2="92" stroke="#8B98A9" stroke-width="2" stroke-linecap="round"/>
        <line x1="105" y1="68" x2="112" y2="92" stroke="#8B98A9" stroke-width="2" stroke-linecap="round"/>
      </g>`;
  } else if (prop === "wrench") {
    frontProps = `
      <g class="frog-props frog-tool-swing">
        <rect x="97" y="63" width="6" height="24" rx="2" fill="#8B98A9" stroke="#162212" stroke-width="1.4" transform="rotate(22 100 75)"/>
        <circle cx="105" cy="63" r="6" fill="#1A212B" stroke="#76FF03" stroke-width="2.4"/>
      </g>`;
  } else if (prop === "screwdriver") {
    frontProps = `
      <g class="frog-props frog-tool-swing">
        <rect x="92" y="74" width="8" height="14" rx="3" fill="#FF6D00" stroke="#162212" stroke-width="1.5" transform="rotate(24 96 81)"/>
        <line x1="100" y1="74" x2="112" y2="56" stroke="#C9D1D9" stroke-width="2.8" stroke-linecap="round"/>
      </g>`;
  } else if (prop === "camera") {
    frontProps = `
      <g class="frog-props">
        <rect x="91" y="68" width="25" height="17" rx="3" fill="#1A212B" stroke="#00E5FF" stroke-width="2"/>
        <circle cx="103.5" cy="76.5" r="4.5" fill="#76FF03" stroke="#162212" stroke-width="1.2"/>
        <rect x="95" y="64" width="8" height="4" rx="1" fill="#00E5FF"/>
      </g>`;
  } else if (prop === "clapperboard") {
    frontProps = `
      <g class="frog-props">
        <rect x="90" y="70" width="26" height="18" rx="2.5" fill="#1A212B" stroke="#76FF03" stroke-width="1.8"/>
        <path d="M90 70 L116 64 L117 69 L91 75 Z" fill="#FF6D00" stroke="#162212" stroke-width="1.2"/>
        <line x1="96" y1="77" x2="110" y2="77" stroke="#00E5FF" stroke-width="2"/>
      </g>`;
  } else if (prop === "laptop" || prop === "terminal") {
    frontProps = `
      <g class="frog-props">
        <rect x="89" y="67" width="29" height="20" rx="3" fill="#080A0D" stroke="#76FF03" stroke-width="1.8"/>
        <path d="M95 74 L100 77 L95 80 M102 80 L111 80" stroke="#76FF03" stroke-width="1.8" stroke-linecap="round"/>
      </g>`;
  } else if (prop === "book") {
    frontProps = `
      <g class="frog-props">
        <path d="M88 69 Q98 66 104 70 Q110 66 120 69 L120 89 Q110 86 104 90 Q98 86 88 89 Z" fill="#1A212B" stroke="#00E5FF" stroke-width="1.8"/>
        <line x1="104" y1="70" x2="104" y2="90" stroke="#76FF03" stroke-width="1.5"/>
      </g>`;
  } else if (prop === "scroll") {
    frontProps = `
      <g class="frog-props">
        <rect x="92" y="64" width="20" height="24" rx="2" fill="#F2E6C9" stroke="#162212" stroke-width="1.6"/>
        <rect x="89" y="61" width="26" height="5" rx="2.5" fill="#D99B52" stroke="#162212" stroke-width="1.4"/>
        <rect x="89" y="86" width="26" height="5" rx="2.5" fill="#D99B52" stroke="#162212" stroke-width="1.4"/>
        <line x1="96" y1="72" x2="108" y2="72" stroke="#27313E" stroke-width="1.6"/>
        <line x1="96" y1="78" x2="106" y2="78" stroke="#27313E" stroke-width="1.6"/>
      </g>`;
  } else if (prop === "headphones") {
    headGear = `
      <path d="M26 54 C26 20 102 20 102 54" fill="none" stroke="#00E5FF" stroke-width="3.6" stroke-linecap="round"/>
      <rect x="19" y="48" width="9" height="18" rx="4" fill="#1A212B" stroke="#76FF03" stroke-width="2"/>
      <rect x="100" y="48" width="9" height="18" rx="4" fill="#1A212B" stroke="#76FF03" stroke-width="2"/>`;
  } else if (prop === "antenna") {
    frontProps = `
      <g class="frog-props">
        <line x1="104" y1="78" x2="104" y2="50" stroke="#00E5FF" stroke-width="2.5" stroke-linecap="round"/>
        <circle cx="104" cy="47" r="4" fill="#76FF03"/>
        <path class="frog-wave-arc" d="M96 42 Q104 36 112 42" fill="none" stroke="#00E5FF" stroke-width="1.8" stroke-linecap="round"/>
      </g>`;
  } else if (prop === "compass") {
    frontProps = `
      <g class="frog-props frog-prop-float">
        <circle cx="104" cy="74" r="10" fill="#1A212B" stroke="#00E5FF" stroke-width="2"/>
        <polygon points="104,66 107,74 104,82 101,74" fill="#76FF03"/>
        <polygon points="104,66 107,74 104,74 101,74" fill="#FF6D00"/>
      </g>`;
  } else if (prop === "shield") {
    frontProps = `
      <g class="frog-props">
        <path d="M95 19 H115 V30 C115 37 105 42 105 42 C105 42 95 37 95 30 Z" fill="#1A212B" stroke="#76FF03" stroke-width="2" stroke-linejoin="round"/>
        <path d="M105 24 V36 M100 29 H110" stroke="#00E5FF" stroke-width="2" stroke-linecap="round"/>
      </g>`;
  } else if (prop === "warning_flag") {
    frontProps = `
      <g class="frog-props">
        <circle cx="106" cy="28" r="12" fill="#FF6D00" stroke="#162212" stroke-width="1.8"/>
        <text x="106" y="33" text-anchor="middle" fill="#0D1014" font-size="16" font-weight="900">!</text>
      </g>`;
  } else if (prop === "checkmark") {
    frontProps = `
      <g class="frog-props">
        <circle cx="106" cy="28" r="12" fill="#76FF03" stroke="#162212" stroke-width="1.8"/>
        <path d="M100 28 L104 32 L113 23" fill="none" stroke="#09100A" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>
      </g>`;
  } else if (prop === "bookmark") {
    frontProps = `
      <g class="frog-props">
        <path d="M96 64 H112 V88 L104 82 L96 88 Z" fill="#00E5FF" stroke="#162212" stroke-width="1.6"/>
      </g>`;
  } else if (prop === "teacup") {
    frontProps = `
      <g class="frog-props">
        <path class="frog-steam-rise" d="M97 65 Q95 60 98 56" fill="none" stroke="#E6EDF3" stroke-width="1.6" stroke-linecap="round" opacity="0.8"/>
        <path class="frog-steam-rise" style="animation-delay:0.55s" d="M104 64 Q106 59 103 55" fill="none" stroke="#E6EDF3" stroke-width="1.6" stroke-linecap="round" opacity="0.7"/>
        <path d="M92 69 H110 V79 C110 84 106 86 101 86 C96 86 92 84 92 79 Z" fill="#E6EDF3" stroke="#162212" stroke-width="1.8"/>
        <path d="M110 72 C115 72 115 80 110 80" fill="none" stroke="#E6EDF3" stroke-width="2.2" stroke-linecap="round"/>
        <ellipse cx="101" cy="87" rx="11" ry="2.4" fill="#9AD46E" stroke="#162212" stroke-width="1.4"/>
      </g>`;
  } else if (prop === "globe_3d") {
    frontProps = `
      <g class="frog-props frog-globe-spin">
        <circle cx="104" cy="70" r="12" fill="rgba(0,229,255,0.14)" stroke="#00E5FF" stroke-width="1.8"/>
        <ellipse cx="104" cy="70" rx="12" ry="4.5" fill="none" stroke="#76FF03" stroke-width="1.3"/>
        <ellipse cx="104" cy="70" rx="5.5" ry="12" fill="none" stroke="#00E5FF" stroke-width="1.3"/>
        <line x1="104" y1="58" x2="104" y2="82" stroke="#76FF03" stroke-width="1.2" opacity="0.8"/>
        <line x1="98" y1="85" x2="110" y2="85" stroke="#C9D1D9" stroke-width="2" stroke-linecap="round"/>
      </g>`;
  } else if (prop === "constellation") {
    backScene = `
      <g class="frog-twinkle">
        <polyline points="18,26 36,16 62,14 90,18 110,28" fill="none" stroke="#00E5FF" stroke-width="1.2" stroke-dasharray="3 3" opacity="0.7"/>
        <circle cx="18" cy="26" r="2.2" fill="#FFF3B0"/>
        <circle cx="36" cy="16" r="2.6" fill="#76FF03"/>
        <circle cx="62" cy="14" r="2.2" fill="#FFF3B0"/>
        <circle cx="90" cy="18" r="2.6" fill="#00E5FF"/>
        <circle cx="110" cy="28" r="2.2" fill="#FFF3B0"/>
      </g>`;
  } else if (prop === "lightbulb") {
    frontProps = `
      <g class="frog-props frog-spark-pop">
        <circle cx="104" cy="26" r="8.5" fill="#FFF3B0" stroke="#162212" stroke-width="1.8"/>
        <rect x="100" y="34" width="8" height="4.5" rx="1.5" fill="#8B98A9" stroke="#162212" stroke-width="1.4"/>
        <path d="M101 29 L104 24 L107 29" fill="none" stroke="#FF6D00" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
        <line x1="104" y1="11" x2="104" y2="15" stroke="#FFAB40" stroke-width="2" stroke-linecap="round"/>
        <line x1="91" y1="21" x2="94" y2="23" stroke="#FFAB40" stroke-width="2" stroke-linecap="round"/>
        <line x1="114" y1="23" x2="117" y2="21" stroke="#FFAB40" stroke-width="2" stroke-linecap="round"/>
        <line x1="94" y1="14" x2="97" y2="17" stroke="#76FF03" stroke-width="1.8" stroke-linecap="round"/>
        <line x1="111" y1="17" x2="114" y2="14" stroke="#76FF03" stroke-width="1.8" stroke-linecap="round"/>
      </g>`;
  } else if (prop === "scales") {
    frontProps = `
      <g class="frog-props frog-prop-float">
        <line x1="104" y1="56" x2="104" y2="86" stroke="#C9D1D9" stroke-width="2.2" stroke-linecap="round"/>
        <line x1="97" y1="86" x2="111" y2="86" stroke="#C9D1D9" stroke-width="2.4" stroke-linecap="round"/>
        <line x1="91" y1="60" x2="117" y2="56" stroke="#76FF03" stroke-width="2.2" stroke-linecap="round"/>
        <path d="M91 60 L87 71 H95 Z" fill="none" stroke="#00E5FF" stroke-width="1.4"/>
        <path d="M117 56 L113 67 H121 Z" fill="none" stroke="#00E5FF" stroke-width="1.4"/>
      </g>`;
  } else if (prop === "moon_stars") {
    backScene = `
      <g class="frog-twinkle">
        <path d="M104 14 A10 10 0 1 0 114 28 A7.5 7.5 0 1 1 104 14 Z" fill="#FFF3B0" stroke="#162212" stroke-width="1.3"/>
        <circle cx="24" cy="22" r="2" fill="#FFF3B0"/>
        <circle cx="34" cy="14" r="1.5" fill="#00E5FF"/>
        <circle cx="88" cy="16" r="1.6" fill="#76FF03"/>
      </g>
      <g class="frog-zzz-drift">
        <text x="86" y="36" fill="#00E5FF" font-size="11" font-weight="700" font-family="monospace">z</text>
        <text x="95" y="28" fill="#76FF03" font-size="13" font-weight="700" font-family="monospace">Z</text>
      </g>`;
  } else if (prop === "blueprint") {
    frontProps = `
      <g class="frog-props">
        <rect x="88" y="64" width="28" height="22" rx="2.5" fill="#12385B" stroke="#00E5FF" stroke-width="1.8"/>
        <line x1="92" y1="71" x2="112" y2="71" stroke="rgba(0,229,255,0.45)" stroke-width="1"/>
        <line x1="92" y1="78" x2="112" y2="78" stroke="rgba(0,229,255,0.45)" stroke-width="1"/>
        <line x1="99" y1="67" x2="99" y2="83" stroke="rgba(0,229,255,0.45)" stroke-width="1"/>
        <rect x="94" y="69" width="12" height="10" fill="none" stroke="#FFFFFF" stroke-width="1.3"/>
      </g>`;
  } else if (prop === "hourglass") {
    frontProps = `
      <g class="frog-props frog-prop-float">
        <line x1="96" y1="59" x2="112" y2="59" stroke="#D99B52" stroke-width="2.4" stroke-linecap="round"/>
        <line x1="96" y1="87" x2="112" y2="87" stroke="#D99B52" stroke-width="2.4" stroke-linecap="round"/>
        <polygon points="98,60 110,60 104,73" fill="rgba(0,229,255,0.22)" stroke="#00E5FF" stroke-width="1.5"/>
        <polygon points="98,86 110,86 104,73" fill="rgba(255,171,64,0.45)" stroke="#00E5FF" stroke-width="1.5"/>
      </g>`;
  } else if (prop === "trophy") {
    frontProps = `
      <g class="frog-props frog-prop-float">
        <path d="M96 62 H112 L109 75 C108 78 100 78 99 75 Z" fill="#FFCA28" stroke="#162212" stroke-width="1.6"/>
        <path d="M96 65 C91 65 91 72 97 72 M112 65 C117 65 117 72 111 72" fill="none" stroke="#FFCA28" stroke-width="2"/>
        <line x1="104" y1="77" x2="104" y2="84" stroke="#FFCA28" stroke-width="2.5"/>
        <rect x="98" y="84" width="12" height="4" rx="1.5" fill="#D99B52" stroke="#162212" stroke-width="1.3"/>
      </g>`;
  } else if (prop === "fireflies") {
    backScene = `
      <g class="frog-firefly">
        <circle cx="22" cy="48" r="2.6" fill="#76FF03"/>
        <circle cx="106" cy="42" r="2.4" fill="#FFF3B0"/>
        <circle cx="28" cy="86" r="2.2" fill="#FFF3B0"/>
        <circle cx="108" cy="82" r="2.5" fill="#76FF03"/>
      </g>`;
  } else if (prop === "crystal_prism") {
    frontProps = `
      <g class="frog-props frog-prop-float">
        <polygon points="102,58 113,80 91,80" fill="rgba(0,229,255,0.2)" stroke="#00E5FF" stroke-width="1.8" stroke-linejoin="round"/>
        <line x1="102" y1="58" x2="104" y2="80" stroke="#FFFFFF" stroke-width="1.2" opacity="0.7"/>
        <line x1="109" y1="68" x2="122" y2="63" stroke="#FF6D00" stroke-width="1.8" stroke-linecap="round"/>
        <line x1="110" y1="71" x2="123" y2="71" stroke="#76FF03" stroke-width="1.8" stroke-linecap="round"/>
        <line x1="111" y1="74" x2="122" y2="78" stroke="#00E5FF" stroke-width="1.8" stroke-linecap="round"/>
      </g>`;
  } else if (prop === "leaf_umbrella") {
    frontProps = `
      <g class="frog-props">
        <line x1="102" y1="54" x2="102" y2="86" stroke="#5CA041" stroke-width="2.4" stroke-linecap="round"/>
        <path d="M84 56 Q102 36 120 56 Q102 52 84 56 Z" fill="#65A847" stroke="#162212" stroke-width="1.8" stroke-linejoin="round"/>
        <line x1="102" y1="45" x2="102" y2="54" stroke="#9AD46E" stroke-width="1.5"/>
      </g>`;
  } else if (prop === "radar_dish") {
    frontProps = `
      <g class="frog-props">
        <path d="M93 66 Q99 80 113 76" fill="none" stroke="#C9D1D9" stroke-width="3.2" stroke-linecap="round"/>
        <line x1="102" y1="73" x2="112" y2="62" stroke="#00E5FF" stroke-width="2" stroke-linecap="round"/>
        <circle cx="113" cy="61" r="2.2" fill="#76FF03"/>
        <line x1="101" y1="77" x2="101" y2="88" stroke="#8B98A9" stroke-width="2.2"/>
        <path class="frog-wave-arc" d="M114 55 Q120 58 118 65" fill="none" stroke="#00E5FF" stroke-width="1.6" stroke-linecap="round"/>
      </g>`;
  } else if (prop === "origami") {
    frontProps = renderExtraPropSvg(prop);
  } else if (
    prop === "binoculars" ||
    prop === "boom_mic" ||
    prop === "fireflies" ||
    prop === "teacup" ||
    prop === "constellation" ||
    prop === "crystal_prism" ||
    prop === "leaf_umbrella"
  ) {
    const extraSvg = renderExtraPropSvg(prop);
    if (extraSvg) frontProps = extraSvg;
  }

  // --- Activity-driven Non-Verbal Scenelets (even when prop === "none") ---
  if (act === "speaking") {
    frontProps += `
      <g class="frog-wave-arc">
        <path d="M101 49 Q106 55 101 61" fill="none" stroke="var(--fg-cyan, #00E5FF)" stroke-width="2" stroke-linecap="round"/>
        <path d="M107 45 Q114 55 107 65" fill="none" stroke="var(--fg-accent, #76FF03)" stroke-width="2" stroke-linecap="round" opacity="0.85"/>
        <path d="M113 41 Q122 55 113 69" fill="none" stroke="var(--fg-cyan, #00E5FF)" stroke-width="1.7" stroke-linecap="round" opacity="0.6"/>
      </g>`;
  } else if ((act === "snoozing" || act === "overnight") && prop === "none") {
    frontProps += `
      <g class="frog-zzz-drift">
        <text x="88" y="38" fill="#00E5FF" font-size="11" font-weight="700" font-family="monospace">z</text>
        <text x="97" y="28" fill="#76FF03" font-size="14" font-weight="700" font-family="monospace">Z</text>
      </g>`;
  } else if (act === "juggling" && prop === "none") {
    frontProps += `
      <g class="frog-juggle-orb">
        <circle cx="40" cy="22" r="4" fill="#76FF03" stroke="#162212" stroke-width="1.4"/>
        <circle cx="64" cy="14" r="4.2" fill="#00E5FF" stroke="#162212" stroke-width="1.4"/>
        <circle cx="88" cy="22" r="4" fill="#FFAB40" stroke="#162212" stroke-width="1.4"/>
      </g>`;
  } else if (act === "puzzled" && prop === "none") {
    frontProps += `
      <g class="frog-prop-float">
        <text x="98" y="34" fill="#FFAB40" font-size="18" font-weight="900" font-family="sans-serif">?</text>
      </g>`;
  } else if (act === "eureka" && prop === "none") {
    frontProps += `
      <g class="frog-spark-pop">
        <line x1="64" y1="12" x2="64" y2="20" stroke="#FFAB40" stroke-width="2.4" stroke-linecap="round"/>
        <line x1="48" y1="18" x2="53" y2="24" stroke="#76FF03" stroke-width="2.2" stroke-linecap="round"/>
        <line x1="80" y1="18" x2="75" y2="24" stroke="#00E5FF" stroke-width="2.2" stroke-linecap="round"/>
      </g>`;
  } else if (act === "stargazing" && prop === "none") {
    backScene += `
      <g class="frog-twinkle">
        <circle cx="28" cy="20" r="2.2" fill="#FFF3B0"/>
        <circle cx="64" cy="14" r="2.5" fill="#00E5FF"/>
        <circle cx="100" cy="22" r="2.2" fill="#76FF03"/>
      </g>`;
  }

  // --- Expressive Eyes, Eyelids & Eyebrows ---
  const pupilDx = st.glance_at_user ? 1.6 : 0;
  const pupilDy = act === "stargazing" ? -2.2 : act === "reading" || act === "sketching" ? 1.2 : 0;
  const eyesClosedZen = ["snoozing", "overnight", "meditating"].includes(act);
  const eyesHappyCurved = ["celebrating", "success"].includes(act);

  let leftLidY = 43.5;
  let rightLidY = 43.5;
  if (["approving", "alerting", "error", "guarding"].includes(act)) {
    leftLidY = 40.5;
    rightLidY = 40.5;
  } else if (["eureka", "peeking", "waving"].includes(act)) {
    leftLidY = 39.2;
    rightLidY = 39.2;
  } else if (act === "curious") {
    leftLidY = 44.5;
    rightLidY = 39.5;
  } else if (act === "puzzled") {
    leftLidY = 39.5;
    rightLidY = 45.0;
  } else if (act === "sipping") {
    leftLidY = 45.2;
    rightLidY = 45.2;
  }

  let eyesSvg = "";
  if (eyesClosedZen) {
    eyesSvg = `
      <g>
        <path d="M42 46 Q50.5 52 59 46" fill="none" stroke="#162212" stroke-width="2.6" stroke-linecap="round"/>
        <path d="M69 46 Q77.5 52 86 46" fill="none" stroke="#162212" stroke-width="2.6" stroke-linecap="round"/>
      </g>`;
  } else if (eyesHappyCurved) {
    eyesSvg = `
      <g>
        <path d="M42 48 Q50.5 39 59 48" fill="none" stroke="#162212" stroke-width="2.8" stroke-linecap="round"/>
        <path d="M69 48 Q77.5 39 86 48" fill="none" stroke="#162212" stroke-width="2.8" stroke-linecap="round"/>
      </g>`;
  } else {
    const browSvg =
      act === "curious"
        ? `<path d="M70 35 Q77.5 31 85 35" fill="none" stroke="#162212" stroke-width="1.8" stroke-linecap="round"/>`
        : act === "puzzled"
        ? `<path d="M43 34 Q50.5 31 58 35" fill="none" stroke="#162212" stroke-width="1.8" stroke-linecap="round"/><path d="M70 37 L84 34" fill="none" stroke="#162212" stroke-width="1.8" stroke-linecap="round"/>`
        : ["guarding", "alerting", "approving"].includes(act)
        ? `<path d="M42 36 L58 39 M86 36 L70 39" fill="none" stroke="#162212" stroke-width="2" stroke-linecap="round"/>`
        : "";
    eyesSvg = `
      <g class="frog-eye-lid">
        <ellipse cx="50.5" cy="46.5" rx="10" ry="7.8" fill="#FFFFFF" stroke="#162212" stroke-width="2.2"/>
        <ellipse cx="77.5" cy="46.5" rx="10" ry="7.8" fill="#FFFFFF" stroke="#162212" stroke-width="2.2"/>
        <circle cx="${51 + pupilDx}" cy="${47.5 + pupilDy}" r="4.8" fill="#111810"/>
        <circle cx="${78 + pupilDx}" cy="${47.5 + pupilDy}" r="4.8" fill="#111810"/>
        <circle cx="${49.2 + pupilDx}" cy="${45.6 + pupilDy}" r="1.7" fill="#FFFFFF"/>
        <circle cx="${76.2 + pupilDx}" cy="${45.6 + pupilDy}" r="1.7" fill="#FFFFFF"/>
        <!-- Heavy upper eyelids -->
        <path d="M40 44.5 Q50.5 ${leftLidY - 8} 61 44.5 L61 41 Q50.5 34 40 41 Z" fill="#65A847"/>
        <path d="M67 44.5 Q77.5 ${rightLidY - 8} 88 44.5 L88 41 Q77.5 34 67 41 Z" fill="#65A847"/>
        <path d="M40 44.2 Q50.5 ${leftLidY - 5} 61 44.2" fill="none" stroke="#162212" stroke-width="2.2" stroke-linecap="round"/>
        <path d="M67 44.2 Q77.5 ${rightLidY - 5} 88 44.2" fill="none" stroke="#162212" stroke-width="2.2" stroke-linecap="round"/>
        ${browSvg}
      </g>`;
  }

  // --- Signature Plump Lips: STRICTLY NON-VERBAL (ZERO open talking mouth!) ---
  let mouthSvg = "";
  if (["approving", "alerting", "error", "guarding"].includes(act)) {
    mouthSvg = `<path d="M46 62 Q64 54 82 62 Q64 66 46 62 Z" fill="#D98A6C" stroke="#162212" stroke-width="2.2"/><path d="M51 61.5 Q64 58 77 61.5" fill="none" stroke="#162212" stroke-width="1.8" stroke-linecap="round"/>`;
  } else if (
    ["speaking", "success", "celebrating", "waving", "eureka", "nodding", "sipping", "meditating", "juggling"].includes(act)
  ) {
    // Calm, warm closed smile (including legacy 'speaking' wire events!)
    mouthSvg = `<path d="M46 58 Q64 69 82 58 Q64 63 46 58 Z" fill="#D98A6C" stroke="#162212" stroke-width="2.2"/><path d="M51 59.5 Q64 64.5 77 59.5" fill="none" stroke="#162212" stroke-width="1.8" stroke-linecap="round"/>`;
  } else if (act === "puzzled") {
    mouthSvg = `<ellipse cx="64" cy="60.5" rx="17" ry="5.8" fill="#D98A6C" stroke="#162212" stroke-width="2.2"/><path d="M51 61.5 Q58 58.5 65 61 T77 59.5" fill="none" stroke="#162212" stroke-width="1.8" stroke-linecap="round"/>`;
  } else {
    mouthSvg = `<ellipse cx="64" cy="60.5" rx="18" ry="6.2" fill="#D98A6C" stroke="#162212" stroke-width="2.2"/><path d="M50 60.5 Q64 62.5 78 60.5" fill="none" stroke="#162212" stroke-width="1.8" stroke-linecap="round"/>`;
  }

  // --- Expressive Stubby Arm Gestures ---
  let leftArm = `<path d="M36 75 C27 80 26 90 33 93 C37 95 40 91 40 86" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
  let rightArm = hasHandheldProp
    ? `<path d="M90 78 C99 73 102 67 99 63 C96 60 91 65 87 71" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`
    : `<path d="M92 75 C101 80 102 90 95 93 C91 95 88 91 88 86" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;

  if (["celebrating", "stretching", "eureka", "juggling"].includes(act)) {
    leftArm = `<path d="M37 74 C27 65 24 55 29 52 C33 49 38 56 41 64" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
    rightArm = `<path d="M91 74 C101 65 104 55 99 52 C95 49 90 56 87 64" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
  } else if (act === "waving") {
    rightArm = `<path class="frog-arm-wave" d="M91 73 C102 64 106 53 101 49 C96 46 91 54 87 63" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
  } else if (act === "speaking" || act === "debating") {
    leftArm = `<path d="M37 76 C26 70 24 63 28 60 C32 58 37 64 40 70" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
    rightArm = `<path d="M91 76 C102 70 104 63 100 60 C96 58 91 64 88 70" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
  } else if (act === "meditating") {
    leftArm = `<path d="M37 78 C34 88 43 92 49 88 C52 86 50 81 45 79" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
    rightArm = `<path d="M91 78 C94 88 85 92 79 88 C76 86 78 81 83 79" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
  } else if (["thinking", "puzzled", "curious"].includes(act) && !hasHandheldProp) {
    leftArm = `<path d="M38 77 C32 70 36 62 43 64 C47 65 46 71 42 75" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
  } else if (act === "sipping") {
    rightArm = `<path d="M90 79 C96 77 99 73 97 69 C95 66 90 69 86 74" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
  } else if (act === "world_mapping") {
    leftArm = `<path d="M37 76 C29 73 27 67 31 64 C35 62 39 67 41 72" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
    rightArm = `<path d="M90 77 C97 73 100 68 97 64 C94 61 90 66 87 72" fill="#65A847" stroke="#162212" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
  }

  // --- Feet (tucked lotus pose for meditating) ---
  const feetSvg =
    act === "meditating"
      ? `<ellipse cx="52" cy="105" rx="11" ry="4.5" fill="#5CA041" stroke="#162212" stroke-width="2.2"/><ellipse cx="76" cy="105" rx="11" ry="4.5" fill="#5CA041" stroke="#162212" stroke-width="2.2"/>`
      : `<path d="M44 103 L37 111 L52 111 L51 104 Z" fill="#5CA041" stroke="#162212" stroke-width="2.2" stroke-linejoin="round"/><path d="M84 103 L91 111 L76 111 L77 104 Z" fill="#5CA041" stroke="#162212" stroke-width="2.2" stroke-linejoin="round"/>`;

  const showOrbitHalo =
    [
      "working",
      "coding",
      "researching",
      "thinking",
      "exploring",
      "building",
      "imaging",
      "videoing",
      "world_mapping",
      "sketching",
      "juggling",
      "debating",
      "booting",
    ].includes(act) || Number(st.agents_active || 0) > 0;

  const orbitHaloSvg = showOrbitHalo
    ? `<g class="frog-orbit-group">
        <circle cx="64" cy="64" r="54" fill="none" stroke="var(--fg-cyan, #00E5FF)" stroke-width="1.8" stroke-opacity="0.48" stroke-dasharray="14 8 6 8"/>
        <path d="M64 5 L65.8 9.2 L70 11 L65.8 12.8 L64 17 L62.2 12.8 L58 11 L62.2 9.2 Z" fill="var(--fg-accent, #76FF03)"/>
        <path d="M64 111 L65.8 115.2 L70 117 L65.8 118.8 L64 123 L62.2 118.8 L58 117 L62.2 115.2 Z" fill="var(--fg-cyan, #00E5FF)"/>
      </g>`
    : "";

  const bodyCluster = `
      <!-- Webbed frog feet -->
      ${feetSvg}
      <!-- Expressive stubby arms -->
      ${leftArm}
      ${rightArm}
      <!-- Chubby pear-shaped integrated frog silhouette -->
      <path d="M29 82 C27 65 34 52 40 46 C40 31 58 29 62 41 C63.5 41 64.5 41 66 41 C70 29 88 31 88 46 C94 52 101 65 99 82 C97 99 84 107 64 107 C44 107 31 99 29 82 Z" fill="#65A847" stroke="#162212" stroke-width="2.8" stroke-linejoin="round"/>
      <!-- Soft lighter belly -->
      <ellipse cx="64" cy="87" rx="23" ry="15" fill="#9AD46E" opacity="0.65"/>
      <!-- Expressive eyes & eyelids -->
      ${eyesSvg}
      <!-- Strictly non-verbal plump closed lips -->
      ${mouthSvg}
      ${frontProps}
      ${headGear}
  `;

  return `
    <svg id="${id}" data-frog-size="${size}" data-frog-activity="${act}" data-frog-prop="${prop}" data-frog-env="${envTheme}" class="${animClass}" width="${size}" height="${size}" viewBox="0 0 128 128" fill="none" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <clipPath id="${id}-env-clip"><circle cx="64" cy="64" r="60"/></clipPath>
      </defs>
      <g clip-path="url(#${id}-env-clip)">
        ${envBackdrop}
        ${orbitHaloSvg}
        ${isShipScene ? "" : `<line x1="16" y1="112" x2="112" y2="112" stroke="#27313E" stroke-width="2.5" stroke-linecap="round"/>`}
        ${backScene}
        ${isShipScene ? `<g class="frog-ship-fly">${bodyCluster}</g>` : bodyCluster}
      </g>
    </svg>
  `;
}

function replaceFrogSvg(el, html) {
  if (!el || !el.parentNode) return null;
  const tpl = document.createElement("template");
  tpl.innerHTML = String(html || "").trim();
  const next = tpl.content.firstElementChild;
  if (next) {
    el.replaceWith(next);
    return next;
  }
  return el;
}

class FroggerWorld3DViewport {
  constructor(canvas, appOrOpts) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    if (appOrOpts && typeof appOrOpts.onSelectNode === "function") {
      this.onSelectNode = appOrOpts.onSelectNode;
      this.app = appOrOpts.app || window.froggerApp || null;
    } else {
      this.app = appOrOpts || window.froggerApp || null;
      this.onSelectNode = null;
    }
    this.nodes = [];
    this.edges = [];
    this.openLoops = [];
    this.kindFilter = "all";
    this.searchQuery = "";
    this.selectedId = null;
    this.hoveredId = null;

    // 3D Orbit Camera State
    this.yaw = 0.52;
    this.pitch = 0.28;
    this.targetYaw = 0.52;
    this.targetPitch = 0.28;
    this.zoom = 1.05;
    this.targetZoom = 1.05;
    this.panX = 0;
    this.panY = 0;
    this.focusPos = { x: 0, y: 0, z: 0 };
    this.targetFocus = { x: 0, y: 0, z: 0 };
    this.autoOrbit = true;
    this.dragging = false;
    this.panning = false;
    this.lastX = 0;
    this.lastY = 0;
    this.projected = [];
    this.rafId = null;
    this.tick = 0;

    this._bindEvents();
    this._startLoop();
  }

  resize() {
    if (!this.canvas) return;
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) {
      this.projected = [];
      return;
    }
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.round(rect.width * dpr);
    const h = Math.round(rect.height * dpr);
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
    }
    if (typeof this._drawFrame === "function") this._drawFrame();
  }

  setScene(scene) {
    const rawNodes = Array.isArray(scene?.nodes) ? scene.nodes : [];
    const maxCoord = rawNodes.reduce((m, n) => Math.max(m, Math.abs(n.x || 0), Math.abs(n.y || 0), Math.abs(n.z || 0)), 0);
    const coordScale = maxCoord > 0 && maxCoord < 25 ? 190 / maxCoord : 1;
    this.nodes = rawNodes.map((n) => ({
      ...n,
      x: (Number(n.x) || 0) * coordScale,
      y: (Number(n.y) || 0) * coordScale,
      z: (Number(n.z) || 0) * coordScale,
    }));
    this.edges = Array.isArray(scene?.edges) ? scene.edges : [];
    this.openLoops = Array.isArray(scene?.open_loops) ? scene.open_loops : [];
    if (this.selectedId && !this.nodes.some((n) => n.id === this.selectedId)) {
      this.selectedId = null;
    }
    this.renderInspector();
  }

  _palette() {
    const cs = getComputedStyle(document.documentElement);
    const get = (k, fb) => (cs.getPropertyValue(k) || fb).trim() || fb;
    return {
      bg: get("--fg-code-bg", "#161616"),
      text: get("--fg-text", "#ECECEC"),
      muted: get("--fg-muted", "#9B9B9B"),
      border: get("--fg-border", "#303030"),
      accent: get("--fg-accent", "#82B366"),
      cyan: get("--fg-cyan", "#6BA3B8"),
      orange: get("--fg-orange", "#D98A4E"),
      danger: get("--fg-danger", "#D96B6B"),
    };
  }

  _kindColor(kind, pal) {
    switch (kind) {
      case "project":
      case "goal":
        return pal.accent;
      case "concept":
      case "fact":
      case "artifact":
        return pal.cyan;
      case "open_loop":
      case "preference":
        return pal.orange;
      case "device":
      case "person":
      case "place":
      default:
        return pal.text;
    }
  }

  _filteredNodes() {
    const q = this.searchQuery.trim().toLowerCase();
    return this.nodes.filter((n) => {
      if (this.kindFilter !== "all" && n.kind !== this.kindFilter) return false;
      if (!q) return true;
      return (
        String(n.name || "").toLowerCase().includes(q) ||
        String(n.summary || "").toLowerCase().includes(q) ||
        String(n.kind || "").toLowerCase().includes(q)
      );
    });
  }

  focusNode(nodeId) {
    const n = this.nodes.find((x) => x.id === nodeId);
    if (!n) return;
    this.selectedId = n.id;
    this.targetFocus = { x: Number(n.x || 0), y: Number(n.y || 0), z: Number(n.z || 0) };
    this.targetZoom = Math.max(this.targetZoom, 1.32);
    this.autoOrbit = false;
    this.renderInspector();
    if (this.app && typeof this.app.reactFrog === "function") {
      this.app.reactFrog("curious", "constellation");
    }
  }

  resetCamera() {
    this.targetYaw = 0.52;
    this.targetPitch = 0.28;
    this.targetZoom = 1.05;
    this.panX = 0;
    this.panY = 0;
    this.targetFocus = { x: 0, y: 0, z: 0 };
    this.autoOrbit = true;
  }

  _bindEvents() {
    const c = this.canvas;
    c.addEventListener("pointerdown", (e) => {
      c.setPointerCapture(e.pointerId);
      this.dragging = true;
      this.panning = e.button === 2 || e.shiftKey;
      this.lastX = e.clientX;
      this.lastY = e.clientY;
      this._moved = false;
      this.autoOrbit = false;
    });
    c.addEventListener("pointermove", (e) => {
      const rect = c.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      if (this.dragging) {
        const dx = e.clientX - this.lastX;
        const dy = e.clientY - this.lastY;
        if (Math.abs(dx) + Math.abs(dy) > 3) this._moved = true;
        this.lastX = e.clientX;
        this.lastY = e.clientY;
        if (this.panning) {
          this.panX += dx;
          this.panY += dy;
        } else {
          this.targetYaw += dx * 0.007;
          this.targetPitch = Math.max(-1.25, Math.min(1.25, this.targetPitch + dy * 0.007));
        }
      } else {
        let hit = null;
        for (let i = this.projected.length - 1; i >= 0; i--) {
          const p = this.projected[i];
          const d = Math.hypot(mx - p.sx, my - p.sy);
          if (d <= p.r + 6) {
            hit = p.node.id;
            break;
          }
        }
        this.hoveredId = hit;
        c.style.cursor = hit ? "pointer" : "grab";
      }
    });
    c.addEventListener("pointercancel", () => { this.dragging = false; this.panning = false; });
    c.addEventListener("pointerup", (e) => {
      if (!this._moved) {
        const rect = c.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;
        let hit = null;
        for (let i = this.projected.length - 1; i >= 0; i--) {
          const p = this.projected[i];
          if (Math.hypot(mx - p.sx, my - p.sy) <= p.r + 7) {
            hit = p.node.id;
            break;
          }
        }
        if (hit) this.focusNode(hit);
      }
      this.dragging = false;
      this.panning = false;
    });
    c.addEventListener("contextmenu", (e) => e.preventDefault());
    c.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const factor = e.deltaY > 0 ? 0.91 : 1.1;
        this.targetZoom = Math.max(0.45, Math.min(2.8, this.targetZoom * factor));
      },
      { passive: false }
    );
  }

  _project(x, y, z, w, h) {
    const cx = x - this.focusPos.x;
    const cy = y - this.focusPos.y;
    const cz = z - this.focusPos.z;

    const cosY = Math.cos(this.yaw);
    const sinY = Math.sin(this.yaw);
    const x1 = cx * cosY - cz * sinY;
    const z1 = cx * sinY + cz * cosY;

    const cosP = Math.cos(this.pitch);
    const sinP = Math.sin(this.pitch);
    const y2 = cy * cosP - z1 * sinP;
    const z2 = cy * sinP + z1 * cosP;

    const fov = 560 * this.zoom;
    const camDist = 420;
    const depth = camDist + z2;
    if (depth < 24) return null;
    const scale = fov / depth;
    return {
      sx: w * 0.5 + this.panX + x1 * scale,
      sy: h * 0.5 + this.panY + y2 * scale,
      scale,
      depth,
    };
  }

  _drawFrame() {
    const c = this.canvas;
    const rect = c.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) { this.projected = []; return; }
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (c.width !== Math.round(rect.width * dpr) || c.height !== Math.round(rect.height * dpr)) {
      c.width = Math.round(rect.width * dpr);
      c.height = Math.round(rect.height * dpr);
    }
    const ctx = this.ctx;
    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const w = rect.width;
    const h = rect.height;
    ctx.clearRect(0, 0, w, h);

    // Smooth camera damping
    if (this.autoOrbit && !this.dragging) {
      this.targetYaw += 0.0022;
    }
    this.yaw += (this.targetYaw - this.yaw) * 0.1;
    this.pitch += (this.targetPitch - this.pitch) * 0.1;
    this.zoom += (this.targetZoom - this.zoom) * 0.12;
    this.focusPos.x += (this.targetFocus.x - this.focusPos.x) * 0.1;
    this.focusPos.y += (this.targetFocus.y - this.focusPos.y) * 0.1;
    this.focusPos.z += (this.targetFocus.z - this.focusPos.z) * 0.1;
    this.tick += 1;

    const pal = this._palette();

    // Draw subtle architectural 3D equatorial reference ring + polar crosshairs
    ctx.strokeStyle = pal.border;
    ctx.lineWidth = 1;
    ctx.globalAlpha = 0.42;
    for (const radius of [110, 210]) {
      ctx.beginPath();
      let started = false;
      for (let i = 0; i <= 48; i++) {
        const a = (i / 48) * Math.PI * 2;
        const p = this._project(Math.cos(a) * radius, 0, Math.sin(a) * radius, w, h);
        if (!p) continue;
        if (!started) {
          ctx.moveTo(p.sx, p.sy);
          started = true;
        } else {
          ctx.lineTo(p.sx, p.sy);
        }
      }
      ctx.stroke();
    }
    ctx.globalAlpha = 1;

    const visNodes = this._filteredNodes();
    const projMap = new Map();
    const projList = [];
    for (const node of visNodes) {
      const p = this._project(Number(node.x || 0), Number(node.y || 0), Number(node.z || 0), w, h);
      if (!p) continue;
      const baseR = 6.5 + Number(node.salience || 0.5) * 9 + Math.min(4, Number(node.degree || 0) * 0.8);
      const r = Math.max(4.5, Math.min(26, baseR * p.scale * 0.72));
      const item = { node, ...p, r };
      projMap.set(node.id, item);
      projList.push(item);
    }
    projList.sort((a, b) => b.depth - a.depth);
    this.projected = projList;

    // Draw semantic 3D edges
    for (const edge of this.edges) {
      const a = projMap.get(edge.source_id);
      const b = projMap.get(edge.target_id);
      if (!a || !b) continue;
      const isFocusEdge = this.selectedId && (edge.source_id === this.selectedId || edge.target_id === this.selectedId);
      ctx.beginPath();
      ctx.moveTo(a.sx, a.sy);
      ctx.lineTo(b.sx, b.sy);
      ctx.strokeStyle = isFocusEdge ? pal.accent : pal.border;
      ctx.lineWidth = isFocusEdge ? 1.8 : 1;
      ctx.globalAlpha = isFocusEdge ? 0.85 : 0.45;
      ctx.stroke();

      // Subtle architectural data-packet pulse along active edges
      if (isFocusEdge) {
        const t = ((this.tick * 0.015) % 1);
        const px = a.sx + (b.sx - a.sx) * t;
        const py = a.sy + (b.sy - a.sy) * t;
        ctx.fillStyle = pal.cyan;
        ctx.globalAlpha = 0.95;
        ctx.beginPath();
        ctx.arc(px, py, 2.6, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    ctx.globalAlpha = 1;

    // Draw depth-sorted 3D nodes
    for (const item of projList) {
      const { node, sx, sy, r, depth } = item;
      const isSelected = node.id === this.selectedId;
      const isHovered = node.id === this.hoveredId;
      const col = this._kindColor(node.kind, pal);
      const depthAlpha = Math.max(0.38, Math.min(1, 1.25 - depth / 780));

      // Selection / hover precision ring (crisp, glow-free)
      if (isSelected || isHovered) {
        ctx.beginPath();
        ctx.arc(sx, sy, r + 5, 0, Math.PI * 2);
        ctx.strokeStyle = isSelected ? pal.accent : pal.cyan;
        ctx.lineWidth = isSelected ? 2 : 1.3;
        ctx.setLineDash(isSelected ? [] : [4, 3]);
        ctx.stroke();
        ctx.setLineDash([]);
      }

      // 3D sphere shading
      ctx.globalAlpha = depthAlpha;
      const grad = ctx.createRadialGradient(sx - r * 0.32, sy - r * 0.32, r * 0.12, sx, sy, r);
      grad.addColorStop(0, "#FFFFFF");
      grad.addColorStop(0.28, col);
      grad.addColorStop(1, pal.bg);
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(sx, sy, r, 0, Math.PI * 2);
      ctx.fill();

      ctx.strokeStyle = isSelected ? pal.text : col;
      ctx.lineWidth = isSelected ? 1.6 : 1;
      ctx.stroke();

      // Crisp label for foreground, hovered, or selected nodes
      if (isSelected || isHovered || r >= 8.5 || projList.length <= 16) {
        ctx.globalAlpha = isSelected || isHovered ? 1 : Math.min(0.9, depthAlpha);
        ctx.font = `${isSelected ? "600 12px" : "500 11px"} "JetBrains Mono", ui-monospace, monospace`;
        ctx.fillStyle = pal.text;
        ctx.textAlign = "center";
        ctx.fillText(String(node.name || "").slice(0, 26), sx, sy + r + 14);
      }
      ctx.globalAlpha = 1;
    }

    ctx.restore();
  }

  _startLoop() {
    const step = () => {
      if (!document.body.classList.contains("fg-tab-hidden") && !document.body.classList.contains("pure-stillness")) {
        const subpanel = this.canvas?.closest?.(".fg-subpanel");
        const view = this.canvas?.closest?.(".fg-view");
        if (subpanel?.classList.contains("active") && (!view || view.classList.contains("active"))) {
          this._drawFrame();
        }
      }
      this.rafId = requestAnimationFrame(step);
    };
    this.rafId = requestAnimationFrame(step);
  }

  renderInspector() {
    const host = document.getElementById("fg-world3d-inspector");
    if (!host) return;
    const node = this.nodes.find((n) => n.id === this.selectedId) || this.nodes[0];
    if (!node) {
      host.innerHTML = `<div class="fg-empty-state">No World Model entities yet. Add one below or chat to build your living 3D space.</div>`;
      return;
    }
    const rels = this.edges.filter((e) => e.source_id === node.id || e.target_id === node.id);
    const byId = Object.fromEntries(this.nodes.map((n) => [n.id, n]));
    const escHtml = (s) =>
      String(s ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    const relHtml = rels.length
      ? rels
          .map((e) => {
            const otherId = e.source_id === node.id ? e.target_id : e.source_id;
            const dir = e.source_id === node.id ? "→" : "←";
            const other = byId[otherId];
            return `<div class="fg-world3d-rel-row" data-focus-node="${escHtml(otherId)}">
              <span class="mono" style="color:var(--fg-cyan);font-size:10.5px;">${dir} ${escHtml(e.rel_type)}</span>
              <span>${escHtml(other?.name || otherId)}</span>
            </div>`;
          })
          .join("")
      : `<div style="font-size:11.5px;color:var(--fg-muted);">No linked entities yet.</div>`;

    host.innerHTML = `
      <div class="fg-world3d-node-card">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
          <span class="fg-world3d-kind-pill mono">${escHtml(node.kind)}</span>
          <span class="mono" style="font-size:10.5px;color:var(--fg-muted);">rev ${Number(node.revision || 1)} · conf ${Math.round(Number(node.confidence || 0.8) * 100)}%</span>
        </div>
        <strong style="font-size:14px;">${escHtml(node.name)}</strong>
        <p style="margin:0;font-size:12.5px;color:var(--fg-muted);line-height:1.5;">${escHtml(node.summary || "No summary recorded yet.")}</p>
        <div class="mono" style="font-size:10.5px;color:var(--fg-muted);">POS (${Math.round(node.x || 0)}, ${Math.round(node.y || 0)}, ${Math.round(node.z || 0)}) · SALIENCE ${Math.round(Number(node.salience || 0.6) * 100)}%</div>
        <div style="display:flex;flex-direction:column;gap:5px;margin-top:4px;">
          <span class="fg-sb-section-label">Connections (${rels.length})</span>
          ${relHtml}
        </div>
      </div>`;

    host.querySelectorAll("[data-focus-node]").forEach((el) => {
      el.onclick = () => this.focusNode(el.dataset.focusNode);
    });
  }
}

class FroggerAgentRooms3D {
  constructor(canvas, opts = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.app = opts.app || window.froggerApp || null;
    this.onSelectPod = opts.onSelectPod || null;
    this.activeAgents = [];
    this.standbyAgents = [];
    this.recentAgents = [];
    this.pods = [];
    this.podStates = new Map();
    this.slotAssignments = new Map();
    this.departingPods = new Map();
    this.selectedPodKey = null;
    this.hoveredPodKey = null;
    this.projectedPods = [];

    this.yaw = 0.68;
    this.pitch = 0.54;
    this.targetYaw = 0.68;
    this.targetPitch = 0.54;
    this.zoom = 0.82;
    this.targetZoom = 0.82;
    this.panX = 0;
    this.panY = 0;
    this.focusPos = { x: 0, y: -30, z: 0 };
    this.targetFocus = { x: 0, y: -30, z: 0 };
    this.fitDist = 960;
    this._targetFitDist = 960;
    this.dragging = false;
    this.panning = false;
    this.lastX = 0;
    this.lastY = 0;
    this._moved = false;
    this.rafId = null;
    this._lastTs = performance.now();
    this.elapsed = 0;

    this._bindEvents();
    if (typeof ResizeObserver === "function" && canvas.parentElement) {
      this._ro = new ResizeObserver(() => this.resize());
      this._ro.observe(canvas.parentElement);
    }
    this.setAgents([], [], []);
    this._startLoop();
  }

  _palette() {
    const cs = getComputedStyle(document.documentElement);
    const get = (k, fb) => (cs.getPropertyValue(k) || fb).trim() || fb;
    return {
      bg: get("--fg-code-bg", "#141714"),
      surface: get("--fg-surface", "#1B1F1B"),
      surfaceLow: get("--fg-surface-low", "#171A17"),
      card: get("--fg-card", "#1E221E"),
      text: get("--fg-text", "#ECECEC"),
      muted: get("--fg-muted", "#9B9B9B"),
      border: get("--fg-border", "#303630"),
      accent: get("--fg-accent", "#74C69D"),
      cyan: get("--fg-cyan", "#6BA3B8"),
      orange: get("--fg-orange", "#D98A4E"),
      danger: get("--fg-danger", "#D96B6B"),
    };
  }

  _resolveTaskPhase(agent, status, isStandby) {
    if (isStandby || status === "standby" || status === "idle") return "standby";
    if (status === "awaiting_approval" || status === "waiting_approval") return "reviewing";
    if (agent?.activity_phase && agent.activity_phase !== "thinking") return String(agent.activity_phase);
    const role = String(agent?.role || "clone").toLowerCase();
    const text = `${agent?.current_tool || ""} ${agent?.objective || ""}`.toLowerCase();
    if (role === "voice" || /voice|call|kokoro|moonshine|audio|music|synth/.test(text)) return "voice";
    if (role === "image" || role === "video" || /image|video|flux|wan|render|diffusion|art/.test(text)) return "rendering";
    if (role === "self_code" || /review|audit|qc|diff|inspect|pytest|verify/.test(text)) return "reviewing";
    if (role === "sysop" || /shell|terminal|host_|cmd|process/.test(text)) return "shell";
    if (role === "researcher" || role === "browser" || /research|search|browse|web|fetch|explore/.test(text)) return "researching";
    if (role === "coder" || role === "notebook" || /code|build|python|script|app|fs_write|fs_edit/.test(text)) return "coding";
    if (/memory|world|graph|wm_|gm_|knowledge/.test(text)) return "memory";
    return agent?.activity_phase || "thinking";
  }

  _phaseAccent(phase, pod, pal, nowMs) {
    if (pod.status === "awaiting_approval" || pod.status === "waiting_approval") {
      return nowMs % 900 < 450 ? pal.orange : pal.accent;
    }
    if (pod.status === "failed" || pod.status === "rejected" || pod.status === "cancelled") return pal.danger;
    if (pod.isStandby || phase === "standby") return pal.cyan;
    const map = {
      coding: pal.accent,
      researching: pal.cyan,
      reviewing: pal.orange,
      rendering: "#E07A5F",
      voice: "#4CC9F0",
      shell: "#90BE6D",
      memory: "#B39DDB",
      thinking: pal.accent,
    };
    return map[phase] || pal.accent;
  }

  setAgents(activeAgents = [], recentAgents = [], standbyAgents = []) {
    this.activeAgents = Array.isArray(activeAgents) ? [...activeAgents] : [];
    this.recentAgents = Array.isArray(recentAgents) ? [...recentAgents] : [];
    this.standbyAgents = Array.isArray(standbyAgents) ? [...standbyAgents] : [];

    const now = performance.now();
    const desired = [];
    const seenIds = new Set();

    // 1. Live active workers (spawned from Chat, Voice Call, Lab, or Swarm)
    for (const ag of this.activeAgents) {
      if (!ag?.id || seenIds.has(ag.id)) continue;
      seenIds.add(ag.id);
      this.departingPods.delete(ag.id);
      desired.push({
        key: ag.id,
        isStandby: false,
        departing: false,
        agent: ag,
        role: String(ag.role || "clone"),
        status: String(ag.status || "running").toLowerCase(),
      });
    }

    // 2. Explicitly retained Standby frogs (persisted for project / chat)
    for (const sb of this.standbyAgents) {
      if (!sb?.id || seenIds.has(sb.id)) continue;
      seenIds.add(sb.id);
      this.departingPods.delete(sb.id);
      desired.push({
        key: sb.id,
        isStandby: true,
        departing: false,
        agent: sb,
        role: String(sb.role || "clone"),
        status: "standby",
      });
    }

    // 3. Brief 3.8s wrap-up fade for freshly finished ephemeral agents before they disappear cleanly
    for (const rec of this.recentAgents.slice(0, 6)) {
      if (!rec?.id || seenIds.has(rec.id)) continue;
      let departAt = this.departingPods.get(rec.id);
      if (!departAt) {
        const wasActiveHere = this.podStates.has(rec.id);
        const finMs = Number(rec.finished_at || 0) * 1000;
        const freshServer = finMs > 0 && Math.abs(Date.now() - finMs) <= 8000;
        if (!wasActiveHere && !freshServer) continue;
        departAt = now + 3800;
        this.departingPods.set(rec.id, departAt);
      }
      if (now >= departAt) {
        this.departingPods.delete(rec.id);
        continue;
      }
      seenIds.add(rec.id);
      desired.push({
        key: rec.id,
        isStandby: false,
        departing: true,
        departAt,
        agent: rec,
        role: String(rec.role || "clone"),
        status: String(rec.status || "completed").toLowerCase(),
      });
    }

    // Clean up orphaned podStates & slotAssignments so despawned frogs leave zero leftover state
    const activeKeys = new Set(desired.map((d) => d.key));
    for (const [k] of [...this.slotAssignments.entries()]) {
      if (!activeKeys.has(k)) this.slotAssignments.delete(k);
    }
    for (const [k] of [...this.podStates.entries()]) {
      if (!activeKeys.has(k)) this.podStates.delete(k);
    }
    const maxSlots = Math.max(desired.length, 1);
    const occupied = new Set();
    const unplaced = [];
    for (const d of desired) {
      const prevIdx = this.slotAssignments.get(d.key);
      if (typeof prevIdx === "number" && prevIdx >= 0 && prevIdx < desired.length + 2 && !occupied.has(prevIdx)) {
        d.slotIdx = prevIdx;
        occupied.add(prevIdx);
      } else {
        unplaced.push(d);
      }
    }
    for (const d of unplaced) {
      let idx = 0;
      while (occupied.has(idx) && idx < maxSlots + 8) idx += 1;
      d.slotIdx = idx;
      occupied.add(idx);
      this.slotAssignments.set(d.key, idx);
    }
    desired.sort((a, b) => a.slotIdx - b.slotIdx);

    const n = desired.length;
    const cols = n <= 1 ? 1 : n <= 2 ? 2 : n <= 6 ? 3 : 4;
    const rows = Math.max(1, Math.ceil(Math.max(n, 1) / cols));
    const spacingX = 186;
    const spacingZ = 172;

    this.pods = desired.map((d, idx) => {
      const col = idx % cols;
      const row = Math.floor(idx / cols);
      const x = (col - (cols - 1) / 2) * spacingX;
      const z = (row - (rows - 1) / 2) * spacingZ;
      if (!this.podStates.has(d.key)) {
        this.podStates.set(d.key, {
          phase: (idx * 1.37) % (Math.PI * 2),
          blinkOffset: (idx * 1.9) % 4.3,
          lastLogFlashAt: 0,
          spawnT: 0.0,
          despawnScale: 1.0,
        });
      }
      const phase = this._resolveTaskPhase(d.agent, d.status, d.isStandby);
      const st = this.podStates.get(d.key);
      const lifecycle = d.departing
        ? "despawning"
        : d.isStandby
        ? "standby"
        : st && st.spawnT < 0.98
        ? "spawning"
        : "working";
      return {
        ...d,
        slotIdx: idx,
        phase,
        lifecycle,
        x,
        y: 0,
        z,
      };
    });

    this.gridMeta = { n, cols, rows, spacingX, spacingZ };

    if (this.selectedPodKey && !this.pods.some((p) => p.key === this.selectedPodKey)) {
      this.selectedPodKey = null;
    }
    this._updateHud();
  }

  _updateHud() {
    const hud = document.getElementById("fg-agent-rooms-hud");
    if (!hud) return;
    const liveN = this.pods.filter((p) => !p.isStandby && !p.departing).length;
    const standbyN = this.pods.filter((p) => p.isStandby).length;
    hud.textContent = nSummary(liveN, standbyN);
    function nSummary(live, standby) {
      if (live === 0 && standby === 0) {
        return "0 active · Studio empty — frogs appear as tasks spawn · Drag orbit · Scroll zoom";
      }
      return `${live} working · ${standby} standby · Click inspect · Dbl-click focus · Scroll zoom`;
    }
  }

  notifyLog(agentId) {
    if (!agentId) return;
    const st = this.podStates.get(agentId);
    if (st) st.lastLogFlashAt = performance.now();
  }

  selectPod(podKey, { focus = false } = {}) {
    const pod = this.pods.find((p) => p.key === podKey) || null;
    this.selectedPodKey = pod ? pod.key : null;
    if (pod && focus) {
      this.focusPod(pod.key);
    }
    if (typeof this.onSelectPod === "function") {
      this.onSelectPod(pod);
    }
  }

  focusPod(podKey) {
    const pod = this.pods.find((p) => p.key === podKey) || null;
    if (!pod) return;
    this.selectedPodKey = pod.key;
    this.targetFocus = { x: pod.x, y: -24, z: pod.z };
    this.targetZoom = 1.6;
    this.targetPitch = 0.44;
    this.panX = 0;
    this.panY = 0;
  }

  setCameraPreset(preset) {
    if (preset === "top") {
      this.targetYaw = 0.0;
      this.targetPitch = 1.24;
      this.targetZoom = 0.78;
    } else {
      this.targetYaw = 0.68;
      this.targetPitch = 0.54;
      this.targetZoom = 0.82;
    }
    this.targetFocus = { x: 0, y: -30, z: 0 };
    this.panX = 0;
    this.panY = 0;
  }

  resetCamera() {
    this.setCameraPreset("isometric");
    this.selectedPodKey = null;
    if (typeof this.onSelectPod === "function") this.onSelectPod(null);
  }

  resize() {
    if (!this.canvas) return;
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) {
      this.projectedPods = [];
      return;
    }
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.round(rect.width * dpr);
    const h = Math.round(rect.height * dpr);
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
    }
    this._drawFrame();
  }

  _bindEvents() {
    const c = this.canvas;
    c.addEventListener("pointerdown", (e) => {
      c.setPointerCapture(e.pointerId);
      this.dragging = true;
      this.panning = e.button === 2 || e.shiftKey;
      this.lastX = e.clientX;
      this.lastY = e.clientY;
      this._moved = false;
    });
    c.addEventListener("pointermove", (e) => {
      const rect = c.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      if (this.dragging) {
        const dx = e.clientX - this.lastX;
        const dy = e.clientY - this.lastY;
        if (Math.abs(dx) + Math.abs(dy) > 3) this._moved = true;
        this.lastX = e.clientX;
        this.lastY = e.clientY;
        if (this.panning) {
          this.panX += dx;
          this.panY += dy;
        } else {
          this.targetYaw += dx * 0.007;
          this.targetPitch = Math.max(0.20, Math.min(1.34, this.targetPitch + dy * 0.007));
        }
      } else {
        let hit = null;
        for (let i = this.projectedPods.length - 1; i >= 0; i--) {
          const p = this.projectedPods[i];
          if (Math.hypot(mx - p.sx, my - p.sy) <= p.hitRadius) {
            hit = p.pod.key;
            break;
          }
        }
        this.hoveredPodKey = hit;
        c.style.cursor = hit ? "pointer" : "grab";
      }
    });
    c.addEventListener("pointercancel", () => { this.dragging = false; this.panning = false; });
    c.addEventListener("pointerup", (e) => {
      if (!this._moved) {
        const rect = c.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;
        let hit = null;
        for (let i = this.projectedPods.length - 1; i >= 0; i--) {
          const p = this.projectedPods[i];
          if (Math.hypot(mx - p.sx, my - p.sy) <= p.hitRadius) {
            hit = p.pod.key;
            break;
          }
        }
        this.selectPod(hit);
      }
      this.dragging = false;
      this.panning = false;
    });
    c.addEventListener("dblclick", (e) => {
      const rect = c.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      let hit = null;
      for (let i = this.projectedPods.length - 1; i >= 0; i--) {
        const p = this.projectedPods[i];
        if (Math.hypot(mx - p.sx, my - p.sy) <= p.hitRadius) {
          hit = p.pod.key;
          break;
        }
      }
      if (hit) this.focusPod(hit);
      else this.resetCamera();
    });
    c.addEventListener("contextmenu", (e) => e.preventDefault());
    c.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const factor = e.deltaY > 0 ? 0.90 : 1.11;
        this.targetZoom = Math.max(0.28, Math.min(2.65, this.targetZoom * factor));
      },
      { passive: false }
    );
  }

  _computeFitCamera(w, h) {
    const gm = this.gridMeta || { n: 0, cols: 1, rows: 1, spacingX: 186, spacingZ: 172 };
    const cols = Math.max(1, gm.cols);
    const rows = Math.max(1, gm.rows);
    const hw = 68;
    const hd = 62;
    const wallH = 76;
    const halfW = gm.n === 0 ? 200 : ((cols - 1) * gm.spacingX) * 0.5 + hw + 34;
    const halfD = gm.n === 0 ? 160 : ((rows - 1) * gm.spacingZ) * 0.5 + hd + 34;
    const yMin = -wallH - 26;
    const yMax = 18;
    const midY = (yMin + yMax) * 0.5;

    const cosY = Math.cos(this.yaw);
    const sinY = Math.sin(this.yaw);
    const cosP = Math.cos(this.pitch);
    const sinP = Math.sin(this.pitch);

    let maxVx = 1;
    let maxVy = 1;
    let nearOff = 0;
    for (const sx of [-halfW, halfW]) {
      for (const sy of [yMin - midY, yMax - midY]) {
        for (const sz of [-halfD, halfD]) {
          const vx = sx * cosY - sz * sinY;
          const z1 = sx * sinY + sz * cosY;
          const vy = sy * cosP - z1 * sinP;
          const vz = sy * sinP + z1 * cosP;
          if (Math.abs(vx) > maxVx) maxVx = Math.abs(vx);
          if (Math.abs(vy) > maxVy) maxVy = Math.abs(vy);
          if (-vz > nearOff) nearOff = -vz;
        }
      }
    }

    const tanHalfFov = Math.tan((35 * Math.PI) / 360);
    const aspect = Math.max(0.4, w / Math.max(120, h));
    const pad = gm.n === 0 ? 1.50 : gm.n === 1 ? 1.48 : gm.n <= 4 ? 1.38 : 1.32;
    const distY = (maxVy * pad) / tanHalfFov + nearOff;
    const distX = (maxVx * pad) / (tanHalfFov * aspect) + nearOff;
    this.fitDist = Math.max(580, distX, distY);
    this.focalPx = (Math.max(180, h) * 0.5) / tanHalfFov;
  }

  _project(x, y, z, w, h) {
    const cx = x - this.focusPos.x;
    const cy = y - this.focusPos.y;
    const cz = z - this.focusPos.z;
    const cosY = Math.cos(this.yaw);
    const sinY = Math.sin(this.yaw);
    const x1 = cx * cosY - cz * sinY;
    const z1 = cx * sinY + cz * cosY;
    const cosP = Math.cos(this.pitch);
    const sinP = Math.sin(this.pitch);
    const y2 = cy * cosP - z1 * sinP;
    const z2 = cy * sinP + z1 * cosP;
    const camDist = (this.fitDist || 900) / Math.max(0.35, this.zoom);
    const depth = camDist + z2;
    if (depth < 40) return null;
    const scale = (this.focalPx || 560) / depth;
    return {
      sx: w * 0.5 + this.panX + x1 * scale,
      sy: h * 0.52 + this.panY + y2 * scale,
      scale,
      depth,
    };
  }

  _quad(ctx, pts, fill, stroke, lineWidth = 1) {
    if (pts.some((p) => !p)) return;
    ctx.beginPath();
    ctx.moveTo(pts[0].sx, pts[0].sy);
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i].sx, pts[i].sy);
    ctx.closePath();
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fill();
    }
    if (stroke) {
      ctx.strokeStyle = stroke;
      ctx.lineWidth = lineWidth;
      ctx.stroke();
    }
  }

  _roleGlyph(pod) {
    const map = {
      coding: "</>",
      researching: "◎",
      reviewing: "✓",
      rendering: "▣",
      voice: "♪",
      shell: ">_",
      memory: "◈",
      standby: "◌",
    };
    return map[pod.phase] || "◈";
  }

  _drawFrogWorker(ctx, centerProj, pod, st, pal, trimColor, nowMs) {
    // Cute baby Pepe / groyper proportions aligned strictly with OG frogActorSvg
    const popS = st.spawnT < 1 ? 0.55 + 0.45 * Math.sin((st.spawnT * Math.PI) / 2) : 1.0;
    const s = centerProj.scale * popS * (pod.departing ? 0.88 : 1.0);
    const sx = centerProj.sx;
    const sy = centerProj.sy;
    const t = this.elapsed + st.phase;
    const isWorking = !pod.isStandby && !pod.departing && pod.status === "running";
    const isWaitingApproval = pod.status === "awaiting_approval" || pod.status === "waiting_approval";
    const logFlash = nowMs - (st.lastLogFlashAt || 0) < 480;

    const bob = isWorking
      ? Math.abs(Math.sin(t * 7.8)) * -2.6 * s
      : Math.sin(t * 1.9) * 0.95 * s;
    const leanX = isWorking ? Math.sin(t * 3.1) * 0.9 * s : 0;
    const tapL = isWorking ? Math.abs(Math.sin(t * 14.5)) * 3.4 * s : 0;
    const tapR = isWorking ? Math.abs(Math.cos(t * 14.5)) * 3.4 * s : 0;
    const blinkCycle = (this.elapsed + st.blinkOffset) % 4.1;
    const blinking = blinkCycle > 3.94;

    const skinColor = pod.isStandby ? "#5C9B42" : "#65A847";
    const bellyColor = pod.isStandby ? "#8CC364" : "#9AD46E";
    const outlineColor = "#162212";
    const footColor = "#5CA041";
    const lipColor = "#D98A6C";

    ctx.save();
    ctx.translate(sx + leanX, sy + bob);

    if (isWorking || logFlash) {
      ctx.fillStyle = logFlash ? "rgba(116, 198, 157, 0.25)" : "rgba(116, 198, 157, 0.11)";
      ctx.beginPath();
      ctx.ellipse(0, -13 * s, 23 * s, 19 * s, 0, 0, Math.PI * 2);
      ctx.fill();
    }

    // Short chubby feet poking forward on seat edge
    ctx.fillStyle = footColor;
    ctx.strokeStyle = outlineColor;
    ctx.lineWidth = Math.max(0.9, 1.3 * s);
    for (const side of [-1, 1]) {
      ctx.beginPath();
      ctx.ellipse(side * 6.8 * s, 2.2 * s, 4.4 * s, 2.4 * s, side * 0.18, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
    if (pod.phase === "thinking") {
      // Tiny glowing idea antenna / spark above brow
      ctx.strokeStyle = pal.accent;
      ctx.lineWidth = Math.max(0.9, 1.2 * s);
      ctx.beginPath();
      ctx.moveTo(0, -25.2 * s);
      ctx.lineTo(0, -30.5 * s);
      ctx.stroke();
      ctx.fillStyle = "#FFF3B0";
      ctx.beginPath();
      ctx.arc(0, -31.5 * s, 2.1 * s, 0, Math.PI * 2);
      ctx.fill();
    }

    // Integrated baby-Pepe pear silhouette (chubby lower cheeks + torso + twin eye domes)
    ctx.fillStyle = skinColor;
    ctx.strokeStyle = outlineColor;
    ctx.lineWidth = Math.max(1.1, 1.55 * s);
    ctx.beginPath();
    ctx.moveTo(-14.2 * s, -4.5 * s);
    ctx.bezierCurveTo(-15.5 * s, -12.5 * s, -13.0 * s, -18.8 * s, -10.0 * s, -21.8 * s);
    // Left raised eye bump
    ctx.bezierCurveTo(-10.2 * s, -29.2 * s, -2.5 * s, -30.2 * s, -0.8 * s, -24.4 * s);
    // Center brow dip
    ctx.quadraticCurveTo(0, -24.2 * s, 0.8 * s, -24.4 * s);
    // Right raised eye bump
    ctx.bezierCurveTo(2.5 * s, -30.2 * s, 10.2 * s, -29.2 * s, 10.0 * s, -21.8 * s);
    // Puffy right groyper lower cheek curving into chubby pear belly
    ctx.bezierCurveTo(13.2 * s, -18.8 * s, 15.6 * s, -12.5 * s, 14.2 * s, -4.5 * s);
    ctx.bezierCurveTo(13.4 * s, 1.8 * s, 8.2 * s, 3.6 * s, 0, 3.6 * s);
    ctx.bezierCurveTo(-8.2 * s, 3.6 * s, -13.4 * s, 1.8 * s, -14.2 * s, -4.5 * s);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();

    // Soft lighter chibi belly oval
    ctx.fillStyle = bellyColor;
    ctx.globalAlpha = 0.72;
    ctx.beginPath();
    ctx.ellipse(0, -4.2 * s, 9.2 * s, 6.2 * s, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.globalAlpha = 1;

    // Puffy baby-Pepe rosy cheek blush highlights
    ctx.fillStyle = "rgba(242, 139, 156, 0.38)";
    ctx.beginPath();
    ctx.ellipse(-9.2 * s, -14.8 * s, 3.0 * s, 1.8 * s, 0, 0, Math.PI * 2);
    ctx.ellipse(9.2 * s, -14.8 * s, 3.0 * s, 1.8 * s, 0, 0, Math.PI * 2);
    ctx.fill();

    // Signature big almond groyper eyes with heavy #65A847 upper eyelids
    for (const side of [-1, 1]) {
      const ex = side * 5.6 * s;
      const ey = -21.4 * s;
      if (blinking) {
        ctx.strokeStyle = outlineColor;
        ctx.lineWidth = Math.max(1, 1.5 * s);
        ctx.beginPath();
        ctx.moveTo(ex - 3.6 * s, ey);
        ctx.quadraticCurveTo(ex, ey + 1.4 * s, ex + 3.6 * s, ey);
        ctx.stroke();
      } else {
        // Almond white sclera
        ctx.fillStyle = "#FFFFFF";
        ctx.strokeStyle = outlineColor;
        ctx.lineWidth = Math.max(0.9, 1.25 * s);
        ctx.beginPath();
        ctx.ellipse(ex, ey, 4.1 * s, 3.15 * s, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();

        // Pupil + specular catchlight
        const pxOff = (isWorking ? -0.55 : 0) * s;
        const pyOff = (isWaitingApproval ? -0.8 : isWorking ? 0.45 : 0.2) * s;
        ctx.fillStyle = "#111810";
        ctx.beginPath();
        ctx.arc(ex + pxOff, ey + pyOff, 1.95 * s, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#FFFFFF";
        ctx.beginPath();
        ctx.arc(ex + pxOff - 0.65 * s, ey + pyOff - 0.75 * s, 0.68 * s, 0, Math.PI * 2);
        ctx.fill();

        // Heavy relaxed/sleepy groyper upper eyelid hood
        const hoodDrop = pod.isStandby ? 0.35 * s : isWaitingApproval ? -1.1 * s : -0.35 * s;
        ctx.fillStyle = skinColor;
        ctx.beginPath();
        ctx.ellipse(ex, ey - 2.0 * s, 4.1 * s, 1.9 * s, 0, Math.PI, Math.PI * 2);
        ctx.lineTo(ex + 4.1 * s, ey + hoodDrop);
        ctx.quadraticCurveTo(ex, ey - 1.1 * s + hoodDrop, ex - 4.1 * s, ey + hoodDrop);
        ctx.closePath();
        ctx.fill();
        ctx.strokeStyle = outlineColor;
        ctx.lineWidth = Math.max(0.9, 1.2 * s);
        ctx.beginPath();
        ctx.moveTo(ex - 4.0 * s, ey + hoodDrop);
        ctx.quadraticCurveTo(ex, ey - 1.1 * s + hoodDrop, ex + 4.0 * s, ey + hoodDrop);
        ctx.stroke();
      }
    }

    // Strictly NON-VERBAL plump closed coral lips (#D98A6C) + subtle baby-Pepe nostrils
    ctx.fillStyle = outlineColor;
    ctx.beginPath();
    ctx.arc(-2.1 * s, -18.2 * s, 0.72 * s, 0, Math.PI * 2);
    ctx.arc(2.1 * s, -18.2 * s, 0.72 * s, 0, Math.PI * 2);
    ctx.fill();

    ctx.fillStyle = lipColor;
    ctx.strokeStyle = outlineColor;
    ctx.lineWidth = Math.max(0.9, 1.2 * s);
    ctx.beginPath();
    ctx.ellipse(0, -15.3 * s, 6.8 * s, 2.35 * s, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    if (pod.departing || pod.status === "completed") {
      ctx.moveTo(-4.8 * s, -15.5 * s);
      ctx.quadraticCurveTo(0, -13.6 * s, 4.8 * s, -15.5 * s);
    } else {
      ctx.moveTo(-4.8 * s, -15.3 * s);
      ctx.quadraticCurveTo(0, -14.4 * s, 4.8 * s, -15.3 * s);
    }
    ctx.stroke();

    // Task-specific Froggy Headgear & Visual Attributes
    if (pod.isStandby || pod.phase === "standby") {
      // Cozy relaxed Frogger beanie on standby
      ctx.fillStyle = pal.cyan;
      ctx.strokeStyle = outlineColor;
      ctx.lineWidth = Math.max(0.9, 1.2 * s);
      ctx.beginPath();
      ctx.ellipse(0, -27.2 * s, 7.6 * s, 3.4 * s, 0, Math.PI, Math.PI * 2);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    } else if (pod.phase === "voice") {
      ctx.strokeStyle = trimColor;
      ctx.lineWidth = Math.max(1.2, 2.1 * s);
      ctx.beginPath();
      ctx.arc(0, -21.5 * s, 11.4 * s, Math.PI * 1.05, Math.PI * 1.95);
      ctx.stroke();
      ctx.fillStyle = trimColor;
      ctx.beginPath();
      ctx.arc(-11.2 * s, -19.5 * s, 2.9 * s, 0, Math.PI * 2);
      ctx.arc(11.2 * s, -19.5 * s, 2.9 * s, 0, Math.PI * 2);
      ctx.fill();
      // Boom mic arc
      ctx.strokeStyle = outlineColor;
      ctx.lineWidth = Math.max(0.8, 1.1 * s);
      ctx.beginPath();
      ctx.moveTo(-11.2 * s, -18.5 * s);
      ctx.quadraticCurveTo(-7 * s, -14.2 * s, -3.5 * s, -14.8 * s);
      ctx.stroke();
    } else if (pod.phase === "coding" || pod.phase === "memory") {
      ctx.strokeStyle = pod.phase === "memory" ? "#B39DDB" : pal.cyan;
      ctx.lineWidth = Math.max(0.9, 1.2 * s);
      ctx.strokeRect(-9.2 * s, -24.1 * s, 7.2 * s, 4.8 * s);
      ctx.strokeRect(2.0 * s, -24.1 * s, 7.2 * s, 4.8 * s);
      ctx.beginPath();
      ctx.moveTo(-2.0 * s, -21.9 * s);
      ctx.lineTo(2.0 * s, -21.9 * s);
      ctx.stroke();
    } else if (pod.phase === "researching") {
      ctx.strokeStyle = "#F0C869";
      ctx.lineWidth = Math.max(1.0, 1.25 * s);
      ctx.beginPath();
      ctx.arc(-5.6 * s, -21.4 * s, 4.3 * s, 0, Math.PI * 2);
      ctx.arc(5.6 * s, -21.4 * s, 4.3 * s, 0, Math.PI * 2);
      ctx.moveTo(-1.3 * s, -21.4 * s);
      ctx.lineTo(1.3 * s, -21.4 * s);
      ctx.stroke();
    } else if (pod.phase === "rendering") {
      // Cute artist beret angled cleanly on crown
      ctx.fillStyle = "#E07A5F";
      ctx.strokeStyle = outlineColor;
      ctx.lineWidth = Math.max(0.9, 1.2 * s);
      ctx.beginPath();
      ctx.ellipse(-2.0 * s, -28.0 * s, 9.2 * s, 3.8 * s, -0.22, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    } else if (pod.phase === "thinking") {
      // Tiny glowing idea antenna / spark above brow
      ctx.strokeStyle = pal.accent;
      ctx.lineWidth = Math.max(0.9, 1.2 * s);
      ctx.beginPath();
      ctx.moveTo(0, -25.2 * s);
      ctx.lineTo(0, -30.5 * s);
      ctx.stroke();
      ctx.fillStyle = "#FFF3B0";
      ctx.beginPath();
      ctx.arc(0, -31.5 * s, 2.1 * s, 0, Math.PI * 2);
      ctx.fill();
    } else if (pod.phase === "reviewing" || pod.phase === "shell") {
      // Sleek tech visor across upper eyes
      ctx.fillStyle = pod.phase === "reviewing" ? "rgba(217, 138, 78, 0.38)" : "rgba(144, 190, 109, 0.35)";
      ctx.strokeStyle = trimColor;
      ctx.lineWidth = Math.max(0.9, 1.25 * s);
      ctx.beginPath();
      if (typeof ctx.roundRect === "function") {
        ctx.roundRect(-10.2 * s, -24.5 * s, 20.4 * s, 5.2 * s, 2.2 * s);
      } else {
        ctx.rect(-10.2 * s, -24.5 * s, 20.4 * s, 5.2 * s);
      }
      ctx.fill();
      ctx.stroke();
    } else if (pod.phase === "thinking") {
      // Tiny glowing idea antenna / spark above brow
      ctx.strokeStyle = pal.accent;
      ctx.lineWidth = Math.max(0.9, 1.2 * s);
      ctx.beginPath();
      ctx.moveTo(0, -25.2 * s);
      ctx.lineTo(0, -30.5 * s);
      ctx.stroke();
      ctx.fillStyle = "#FFF3B0";
      ctx.beginPath();
      ctx.arc(0, -31.5 * s, 2.1 * s, 0, Math.PI * 2);
      ctx.fill();
    }

    // Stubby frog arms + cute mittens reaching forward onto PC keyboard
    ctx.fillStyle = skinColor;
    ctx.strokeStyle = outlineColor;
    ctx.lineWidth = Math.max(0.9, 1.25 * s);
    const pawYBase = isWaitingApproval ? -9.5 * s : -2.2 * s;
    for (const [side, tap] of [[-1, tapL], [1, tapR]]) {
      ctx.beginPath();
      ctx.ellipse(side * 12.2 * s, pawYBase - 2.0 * s - tap * 0.5, 3.8 * s, 2.5 * s, side * 0.45, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(side * 8.2 * s, pawYBase + 1.0 * s - tap, 3.0 * s, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
    if (pod.phase === "thinking") {
      // Tiny glowing idea antenna / spark above brow
      ctx.strokeStyle = pal.accent;
      ctx.lineWidth = Math.max(0.9, 1.2 * s);
      ctx.beginPath();
      ctx.moveTo(0, -25.2 * s);
      ctx.lineTo(0, -30.5 * s);
      ctx.stroke();
      ctx.fillStyle = "#FFF3B0";
      ctx.beginPath();
      ctx.arc(0, -31.5 * s, 2.1 * s, 0, Math.PI * 2);
      ctx.fill();
    }

    // Standby frog sipping from Frogger ceramic mug calmly
    if (pod.isStandby && Math.sin(t * 0.5) > 0.72) {
      ctx.fillStyle = pal.text;
      ctx.strokeStyle = outlineColor;
      ctx.lineWidth = Math.max(0.8, 1.0 * s);
      ctx.fillRect(9.2 * s, pawYBase - 5.2 * s, 4.5 * s, 4.8 * s);
      ctx.strokeRect(9.2 * s, pawYBase - 5.2 * s, 4.5 * s, 4.8 * s);
    }

    if (isWaitingApproval) {
      ctx.fillStyle = trimColor;
      ctx.font = `bold ${Math.max(10, Math.round(11 * s))}px ui-monospace, monospace`;
      ctx.textAlign = "center";
      ctx.fillText("!", 0, -34 * s);
    }
    ctx.restore();
  }

  _drawMonitorVisual(ctx, scrMid, pod, st, pal, trimColor) {
    if (!scrMid) return;
    const ms = scrMid.scale;
    const w = 18 * ms;
    const h = 11 * ms;
    const x0 = scrMid.sx - w * 0.5;
    const y0 = scrMid.sy - h * 0.5;
    const t = this.elapsed + st.phase;

    ctx.save();
    if (pod.isStandby || pod.phase === "standby") {
      // Quiet bouncing lilypad screensaver orb on dim monitor
      const bx = x0 + w * (0.28 + 0.44 * ((Math.sin(t * 0.7) + 1) * 0.5));
      const by = y0 + h * (0.35 + 0.30 * ((Math.cos(t * 0.55) + 1) * 0.5));
      ctx.fillStyle = "rgba(107, 163, 184, 0.55)";
      ctx.beginPath();
      ctx.arc(bx, by, Math.max(1.6, 2.2 * ms), 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      return;
    }

    if (pod.phase === "researching") {
      // Rotating radar sweep + pulsing citation node
      const r = Math.min(w, h) * 0.42;
      ctx.strokeStyle = trimColor;
      ctx.lineWidth = Math.max(0.7, 0.9 * ms);
      ctx.beginPath();
      ctx.arc(scrMid.sx, scrMid.sy, r, 0, Math.PI * 2);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(scrMid.sx, scrMid.sy);
      ctx.lineTo(scrMid.sx + Math.cos(t * 3.0) * r, scrMid.sy + Math.sin(t * 3.0) * r);
      ctx.stroke();
    } else if (pod.phase === "voice") {
      // Audio FFT equalizer bars
      ctx.fillStyle = trimColor;
      for (let b = 0; b < 5; b++) {
        const bh = (2.2 + Math.abs(Math.sin(t * 7.5 + b * 0.9)) * 7.2) * ms;
        ctx.fillRect(x0 + (1.5 + b * 3.3) * ms, scrMid.sy + h * 0.42 - bh, 2.0 * ms, bh);
      }
    } else if (pod.phase === "rendering") {
      // Multi-tile image/video palette preview
      const cols = ["#74C69D", "#6BA3B8", "#E07A5F", "#D98A4E"];
      for (let i = 0; i < 4; i++) {
        ctx.fillStyle = cols[(i + Math.floor(t * 1.5)) % cols.length];
        ctx.fillRect(x0 + (2 + (i % 2) * 7.5) * ms, y0 + (1.5 + Math.floor(i / 2) * 4.5) * ms, 6.2 * ms, 3.6 * ms);
      }
    } else if (pod.phase === "reviewing") {
      // +/- diff check bars
      ctx.fillStyle = pal.accent;
      ctx.fillRect(x0 + 1.5 * ms, y0 + 2 * ms, 12 * ms, 1.8 * ms);
      ctx.fillStyle = pal.danger;
      ctx.fillRect(x0 + 1.5 * ms, y0 + 5 * ms, 9 * ms, 1.8 * ms);
      ctx.fillStyle = pal.orange;
      ctx.fillRect(x0 + 1.5 * ms, y0 + 8 * ms, 14 * ms, 1.8 * ms);
    } else {
      // Coding / shell / general scrolling terminal lines + cursor
      ctx.fillStyle = trimColor;
      for (let li = 0; li < 4; li++) {
        const barW = (5 + ((Math.sin(t * 5.8 + li * 1.6) + 1) * 0.5) * 10) * ms;
        ctx.fillRect(x0 + 1.5 * ms, y0 + (1.4 + li * 2.4) * ms, barW, 1.4 * ms);
      }
    }
    ctx.restore();
  }

  _drawPod(ctx, pod, w, h, pal, nowMs) {
    const st = this.podStates.get(pod.key) || { phase: 0, blinkOffset: 0, lastLogFlashAt: 0, spawnT: 1, despawnScale: 1 };
    const px = pod.x;
    const pz = pod.z;
    const hw = 68;
    const hd = 62;
    const wallH = 76;
    const isSel = pod.key === this.selectedPodKey;
    const isHov = pod.key === this.hoveredPodKey;
    const trimColor = this._phaseAccent(pod.phase, pod, pal, nowMs);
    const P = (x, y, z) => this._project(px + x, y, pz + z, w, h);

    // Subtle materialize pulse on fresh spawn
    if (st.spawnT < 1) {
      const origin = P(0, 0, 0);
      if (origin) {
        ctx.save();
        ctx.strokeStyle = trimColor;
        ctx.globalAlpha = (1 - st.spawnT) * 0.65;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.ellipse(origin.sx, origin.sy, (28 + st.spawnT * 42) * origin.scale, (14 + st.spawnT * 21) * origin.scale, 0, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }
    }

    // 1. Floor slab + skirts
    const sinY = Math.sin(this.yaw);
    const cosY = Math.cos(this.yaw);
    const backZ = cosY >= 0 ? hd : -hd;
    const frontZ = -backZ;
    const sideX = sinY >= 0 ? hw : -hw;
    const frontX = -sideX;

    this._quad(ctx, [P(-hw, 0, frontZ), P(hw, 0, frontZ), P(hw, 7, frontZ), P(-hw, 7, frontZ)], pal.surfaceLow, pal.border, 0.9);
    this._quad(ctx, [P(frontX, 0, -hd), P(frontX, 0, hd), P(frontX, 7, hd), P(frontX, 7, -hd)], pal.surfaceLow, pal.border, 0.9);
    const floorFill = isSel ? "rgba(116, 198, 157, 0.17)" : isHov ? "rgba(107, 163, 184, 0.11)" : pal.card;
    const floorStroke = isSel ? pal.accent : isHov ? pal.cyan : (pod.isStandby ? pal.border : trimColor);
    this._quad(ctx, [P(-hw, 0, -hd), P(hw, 0, -hd), P(hw, 0, hd), P(-hw, 0, hd)], floorFill, floorStroke, isSel ? 2.2 : isHov ? 1.5 : 1.15);

    // Desk area rug
    this._quad(
      ctx,
      [P(-42, -0.4, -26), P(42, -0.4, -26), P(42, -0.4, 34), P(-42, -0.4, 34)],
      pod.isStandby ? "rgba(255,255,255,0.025)" : "rgba(116,198,157,0.06)",
      null
    );

    // 2. Cutaway Back & Side Walls
    this._quad(ctx, [P(-hw, 0, backZ), P(hw, 0, backZ), P(hw, -wallH, backZ), P(-hw, -wallH, backZ)], pal.surface, pal.border, 1.0);
    this._quad(ctx, [P(sideX, 0, -hd), P(sideX, 0, hd), P(sideX, -wallH, hd), P(sideX, -wallH, -hd)], pal.surfaceLow, pal.border, 1.0);

    // Skylight window on side wall
    this._quad(
      ctx,
      [P(sideX, -48, -22), P(sideX, -48, 22), P(sideX, -20, 22), P(sideX, -20, -22)],
      pod.isStandby ? "rgba(107, 163, 184, 0.12)" : "rgba(116, 198, 157, 0.17)",
      pal.border,
      0.8
    );

    // Minimalist single-glyph role badge on back wall (zero text clutter)
    const wallCenter = P(0, -wallH * 0.64, backZ);
    if (wallCenter) {
      ctx.save();
      ctx.fillStyle = pod.isStandby ? pal.muted : trimColor;
      ctx.globalAlpha = pod.isStandby ? 0.45 : 0.85;
      ctx.font = `600 ${Math.max(9, Math.round(12.5 * wallCenter.scale))}px ui-monospace, monospace`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(this._roleGlyph(pod), wallCenter.sx, wallCenter.sy);
      ctx.restore();
    }

    // Swivel Chair behind desk
    const chairSeat = P(-2, -11, 20);
    if (chairSeat) {
      this._quad(ctx, [P(-11, -29, 25), P(7, -29, 25), P(7, -14, 25), P(-11, -14, 25)], "#232924", pal.border, 0.9);
      this._quad(ctx, [P(-12, -13, 12), P(8, -13, 12), P(8, -13, 25), P(-12, -13, 25)], "#2B322C", pal.border, 0.8);
    }

    // 3. Frog worker seated at Desktop PC
    const frogAnchor = P(-2, -13, 16);
    const deskAnchor = P(0, -14, -8);

    const drawDesktopPcWorkstation = () => {
      // Desk slab + 4 steel legs
      ctx.strokeStyle = pal.border;
      ctx.lineWidth = Math.max(1.2, 2.0 * (deskAnchor?.scale || 1));
      for (const [lx, lz] of [[-36, -20], [36, -20], [-36, 4], [36, 4]]) {
        const lt = P(lx, -16, lz);
        const lb = P(lx, 0, lz);
        if (lt && lb) {
          ctx.beginPath();
          ctx.moveTo(lt.sx, lt.sy);
          ctx.lineTo(lb.sx, lb.sy);
          ctx.stroke();
        }
      }
      this._quad(ctx, [P(-40, -21, -22), P(40, -21, -22), P(40, -16, -22), P(-40, -16, -22)], pal.surfaceLow, pal.border, 0.8);
      this._quad(ctx, [P(-40, -21, -22), P(-40, -21, 7), P(-40, -16, 7), P(-40, -16, -22)], pal.surfaceLow, pal.border, 0.8);
      this._quad(ctx, [P(-40, -21, -22), P(40, -21, -22), P(40, -21, 7), P(-40, -21, 7)], pal.surface, pal.border, 1.0);

      // Dark desk mat + Mechanical keyboard + Mousepad + Mouse
      this._quad(ctx, [P(-24, -21.3, -8), P(20, -21.3, -8), P(20, -21.3, 5), P(-24, -21.3, 5)], "#1A201B", pal.border, 0.5);
      this._quad(ctx, [P(-15, -21.9, -4), P(9, -21.9, -4), P(9, -21.9, 3), P(-15, -21.9, 3)], "#262D27", trimColor, pod.isStandby ? 0.45 : 0.95);
      this._quad(ctx, [P(12, -21.8, -3), P(17, -21.8, -3), P(17, -21.8, 2.5), P(12, -21.8, 2.5)], "#2B322C", trimColor, 0.7);

      // Angled Widescreen LCD Monitor (left-center so baby-Pepe face stays unobstructed)
      const isWorking = !pod.isStandby && !pod.departing && pod.status === "running";
      const logFlash = nowMs - (st.lastLogFlashAt || 0) < 480;
      this._quad(ctx, [P(-20, -21.5, -17), P(-14, -21.5, -17), P(-15, -25, -17), P(-19, -25, -17)], "#303630", pal.border, 0.8);
      this._quad(ctx, [P(-34, -24, -19), P(-1, -24, -13), P(-1, -46, -15), P(-34, -46, -21)], "#101613", pal.border, 1.25);
      const scrFill = isWorking
        ? (logFlash ? "rgba(116, 198, 157, 0.42)" : "rgba(22, 34, 28, 0.92)")
        : pod.isStandby
        ? "rgba(16, 22, 26, 0.88)"
        : "rgba(32, 38, 34, 0.9)";
      this._quad(ctx, [P(-32, -25.8, -18.7), P(-3, -25.8, -13.3), P(-3, -44.2, -15.2), P(-32, -44.2, -20.7)], scrFill, null);
      this._drawMonitorVisual(ctx, P(-17.5, -35, -17), pod, st, pal, trimColor);

      // Full Desktop PC Tower on right side of desk with tempered glass + fans + RGB strip
      const tX0 = 24;
      const tX1 = 38;
      this._quad(ctx, [P(tX0, -21, -20), P(tX1, -21, -20), P(tX1, -46, -20), P(tX0, -46, -20)], "#161B17", pal.border, 1.0);
      this._quad(ctx, [P(tX0, -21, -20), P(tX0, -21, 2), P(tX0, -46, 2), P(tX0, -46, -20)], "rgba(130, 185, 195, 0.14)", trimColor, 0.9);
      this._quad(ctx, [P(tX0, -46, -20), P(tX1, -46, -20), P(tX1, -46, 2), P(tX0, -46, 2)], "#1E241F", pal.border, 0.9);
      // Spinning cooling fan + RGB pulse inside tower window
      const towerFan = P(tX0, -35, -9);
      if (towerFan) {
        const fs = towerFan.scale;
        ctx.save();
        ctx.strokeStyle = trimColor;
        ctx.globalAlpha = pod.isStandby ? 0.35 : 0.85;
        ctx.lineWidth = Math.max(0.8, 1.1 * fs);
        ctx.beginPath();
        ctx.arc(towerFan.sx, towerFan.sy, 4.4 * fs, 0, Math.PI * 2);
        ctx.stroke();
        const spin = this.elapsed * (isWorking ? 11.0 : 1.8) + st.phase;
        ctx.beginPath();
        ctx.moveTo(towerFan.sx - Math.cos(spin) * 3.8 * fs, towerFan.sy - Math.sin(spin) * 3.8 * fs);
        ctx.lineTo(towerFan.sx + Math.cos(spin) * 3.8 * fs, towerFan.sy + Math.sin(spin) * 3.8 * fs);
        ctx.stroke();
        ctx.restore();
      }

      // Desk Ceramic Mug + warm steam wisps + Role Desk Prop
      const mugPt = P(-31, -22, 1);
      if (mugPt) {
        const ms = mugPt.scale;
        ctx.fillStyle = pal.text;
        ctx.fillRect(mugPt.sx - 2.6 * ms, mugPt.sy - 4.5 * ms, 5.2 * ms, 4.5 * ms);
        if (!pod.departing) {
          ctx.strokeStyle = "rgba(235, 245, 235, 0.36)";
          ctx.lineWidth = Math.max(0.7, 0.9 * ms);
          const sw = Math.sin(this.elapsed * 2.5 + st.phase) * 1.4 * ms;
          ctx.beginPath();
          ctx.moveTo(mugPt.sx, mugPt.sy - 5.5 * ms);
          ctx.quadraticCurveTo(mugPt.sx + sw, mugPt.sy - 9 * ms, mugPt.sx - sw * 0.6, mugPt.sy - 12 * ms);
          ctx.stroke();
        }
      }
      // Gooseneck Desk Lamp when active
      const lampTop = P(-37, -41, -12);
      const lampBase = P(-37, -21.5, -14);
      if (lampTop && lampBase) {
        const ls = lampTop.scale;
        ctx.strokeStyle = pal.border;
        ctx.lineWidth = Math.max(1.2, 1.8 * ls);
        ctx.beginPath();
        ctx.moveTo(lampBase.sx, lampBase.sy);
        ctx.lineTo(lampTop.sx - 2 * ls, lampTop.sy);
        ctx.stroke();
        ctx.fillStyle = isWorking ? "#FFE082" : pal.muted;
        ctx.beginPath();
        ctx.arc(lampTop.sx, lampTop.sy, 2.5 * ls, 0, Math.PI * 2);
        ctx.fill();
      }

      // Task-specific Desktop PC peripherals & desk props
      if (pod.phase === "coding" || pod.phase === "shell") {
        // Secondary vertical code/terminal side monitor
        this._quad(ctx, [P(3, -24, -15), P(17, -24, -19), P(17, -43, -20), P(3, -43, -16)], "#101613", pal.border, 1.0);
        this._quad(ctx, [P(4.5, -25.5, -15.4), P(15.5, -25.5, -18.6), P(15.5, -41.5, -19.6), P(4.5, -41.5, -16.4)], "rgba(18, 30, 24, 0.92)", trimColor, 0.7);
      } else if (pod.phase === "rendering") {
        // Graphics drawing tablet + stylus on desk
        this._quad(ctx, [P(-28, -22.2, -3), P(-17, -22.2, -3), P(-17, -22.2, 4), P(-28, -22.2, 4)], "#262229", "#E07A5F", 0.9);
      } else if (pod.phase === "voice") {
        // Studio condenser mic + speaker on desk
        const micPt = P(16, -30, -10);
        const micBase = P(16, -21.5, -10);
        if (micPt && micBase) {
          ctx.strokeStyle = trimColor;
          ctx.lineWidth = Math.max(1.0, 1.5 * micPt.scale);
          ctx.beginPath();
          ctx.moveTo(micBase.sx, micBase.sy);
          ctx.lineTo(micPt.sx, micPt.sy);
          ctx.stroke();
          ctx.fillStyle = trimColor;
          ctx.beginPath();
          ctx.arc(micPt.sx, micPt.sy, 2.6 * micPt.scale, 0, Math.PI * 2);
          ctx.fill();
        }
      } else if (pod.phase === "researching") {
        // Stacked reference books on desk corner
        this._quad(ctx, [P(10, -21.5, -16), P(21, -21.5, -16), P(21, -24.5, -16), P(10, -24.5, -16)], "#3A5A6B", pal.border, 0.8);
        this._quad(ctx, [P(11, -24.5, -15), P(20, -24.5, -15), P(20, -27.2, -15), P(11, -27.2, -15)], "#5A7D58", pal.border, 0.8);
      } else if (pod.phase === "memory") {
        // Glowing knowledge orb on desk
        const orbPt = P(14, -27, -12);
        if (orbPt) {
          ctx.fillStyle = "rgba(179, 157, 219, 0.78)";
          ctx.beginPath();
          ctx.arc(orbPt.sx, orbPt.sy, 3.6 * orbPt.scale, 0, Math.PI * 2);
          ctx.fill();
        }
      } else if (pod.isStandby || pod.phase === "standby") {
        // Cozy potted lilypad on desk
        const potPt = P(15, -22, -12);
        if (potPt) {
          const ps = potPt.scale;
          ctx.fillStyle = "#8C5E3C";
          ctx.fillRect(potPt.sx - 3 * ps, potPt.sy - 4 * ps, 6 * ps, 4 * ps);
          ctx.fillStyle = "#65A847";
          ctx.beginPath();
          ctx.ellipse(potPt.sx, potPt.sy - 5 * ps, 4.5 * ps, 2.2 * ps, 0, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    };

    const frogBehindDesk = (frogAnchor?.depth ?? 0) >= (deskAnchor?.depth ?? 0);
    if (frogBehindDesk) {
      if (frogAnchor) this._drawFrogWorker(ctx, frogAnchor, pod, st, pal, trimColor, nowMs);
      drawDesktopPcWorkstation();
    } else {
      drawDesktopPcWorkstation();
      if (frogAnchor) this._drawFrogWorker(ctx, frogAnchor, pod, st, pal, trimColor, nowMs);
    }

    // Subtle front-edge pod name & status pill for easy overview scanning
    const labelPt = P(0, 14, frontZ + 10);
    if (labelPt) {
      const ls = Math.max(0.55, Math.min(1.15, labelPt.scale));
      const rawName = String(pod.agent?.name || pod.role || "Frog");
      const shortName = rawName.length > 16 ? `${rawName.slice(0, 15)}…` : rawName;
      const fontSize = Math.max(8.5, Math.round(10.5 * ls));
      ctx.save();
      ctx.font = `600 ${fontSize}px system-ui, -apple-system, sans-serif`;
      const tw = ctx.measureText(shortName).width;
      const pw = tw + 18 * ls;
      const ph = fontSize + 6 * ls;
      const rx = labelPt.sx - pw * 0.5;
      const ry = labelPt.sy - ph * 0.5;
      ctx.fillStyle = isSel ? "rgba(30, 42, 34, 0.92)" : "rgba(20, 24, 21, 0.80)";
      ctx.strokeStyle = isSel ? pal.accent : (pod.isStandby ? pal.border : trimColor);
      ctx.lineWidth = isSel ? 1.4 : 0.9;
      ctx.beginPath();
      if (typeof ctx.roundRect === "function") ctx.roundRect(rx, ry, pw, ph, ph * 0.5);
      else ctx.rect(rx, ry, pw, ph);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = pod.isStandby ? pal.cyan : trimColor;
      ctx.beginPath();
      ctx.arc(rx + 7 * ls, labelPt.sy, 2.4 * ls, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = pal.text;
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(shortName, rx + 12 * ls, labelPt.sy + 0.5);
      ctx.restore();
    }

    return P(0, -24, 0);
  }

  _drawFrame() {
    const c = this.canvas;
    const rect = c.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) {
      this.projectedPods = [];
      return;
    }
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (c.width !== Math.round(rect.width * dpr) || c.height !== Math.round(rect.height * dpr)) {
      c.width = Math.round(rect.width * dpr);
      c.height = Math.round(rect.height * dpr);
    }
    const ctx = this.ctx;
    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const w = rect.width;
    const h = rect.height;
    ctx.clearRect(0, 0, w, h);

    this._computeFitCamera(w, h);
    const pal = this._palette();
    const nowMs = performance.now();

    // Clean studio floor grid scaled dynamically to active pods
    const gm = this.gridMeta || { cols: 1, rows: 1, spacingX: 186, spacingZ: 172 };
    const spanX = Math.max(240, gm.cols * 110 + 80);
    const spanZ = Math.max(200, gm.rows * 105 + 70);
    ctx.strokeStyle = pal.border;
    ctx.globalAlpha = 0.24;
    ctx.lineWidth = 1;
    for (let g = -spanX; g <= spanX; g += 70) {
      const a = this._project(g, 8, -spanZ, w, h);
      const b = this._project(g, 8, spanZ, w, h);
      if (a && b) {
        ctx.beginPath();
        ctx.moveTo(a.sx, a.sy);
        ctx.lineTo(b.sx, b.sy);
        ctx.stroke();
      }
    }
    for (let g = -spanZ; g <= spanZ; g += 70) {
      const c1 = this._project(-spanX, 8, g, w, h);
      const c2 = this._project(spanX, 8, g, w, h);
      if (c1 && c2) {
        ctx.beginPath();
        ctx.moveTo(c1.sx, c1.sy);
        ctx.lineTo(c2.sx, c2.sy);
        ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;

    // Empty studio architectural center pad when 0 agents are working or on standby
    if (this.pods.length === 0) {
      this.projectedPods = [];
      const P_empty = (x, y, z) => this._project(x, y, z, w, h);
      this._quad(
        ctx,
        [P_empty(-110, 4, -85), P_empty(110, 4, -85), P_empty(110, 4, 85), P_empty(-110, 4, 85)],
        pal.surfaceLow,
        pal.border,
        1.1
      );
      const cPt = this._project(0, -14, 0, w, h);
      if (cPt) {
        const s = cPt.scale;
        ctx.strokeStyle = pal.accent;
        ctx.globalAlpha = 0.35 + 0.15 * Math.sin(this.elapsed * 2.1);
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.ellipse(cPt.sx, cPt.sy + 14 * s, 46 * s, 22 * s, 0, 0, Math.PI * 2);
        ctx.stroke();
        ctx.globalAlpha = 1;
      }
      ctx.restore();
      return;
    }

    const sorted = this.pods
      .map((pod) => ({ pod, p: this._project(pod.x, 0, pod.z, w, h) }))
      .filter((x) => x.p !== null)
      .sort((a, b) => b.p.depth - a.p.depth);

    const hitList = [];
    for (const item of sorted) {
      const center = this._drawPod(ctx, item.pod, w, h, pal, nowMs);
      if (center) {
        hitList.push({
          pod: item.pod,
          sx: center.sx,
          sy: center.sy,
          hitRadius: Math.max(26, 56 * center.scale),
        });
      }
    }
    this.projectedPods = hitList;
    ctx.restore();
  }

  _startLoop() {
    const step = (now) => {
      const dt = Math.min(0.05, Math.max(0.001, (now - this._lastTs) / 1000));
      this._lastTs = now;
      this.elapsed += dt;

      for (const st of this.podStates.values()) {
        if (st.spawnT < 1) {
          st.spawnT = Math.min(1, st.spawnT + dt * 2.8);
        }
      }
      // Clean up departing ephemeral pods smoothly once their 3.8s wrap-up ends
      if (this.pods.some((p) => p.departing && p.departAt && now >= p.departAt)) {
        this.setAgents(this.activeAgents, this.recentAgents, this.standbyAgents);
      }

      this.yaw += (this.targetYaw - this.yaw) * 0.14;
      this.pitch += (this.targetPitch - this.pitch) * 0.14;
      this.zoom += (this.targetZoom - this.zoom) * 0.14;
      this.focusPos.x += (this.targetFocus.x - this.focusPos.x) * 0.12;
      this.focusPos.y += (this.targetFocus.y - this.focusPos.y) * 0.12;
      this.focusPos.z += (this.targetFocus.z - this.focusPos.z) * 0.12;

      const view = document.getElementById("view-agents");
      const subpanel = document.querySelector('[data-subpanel="ag-overview"]');
      const visible =
        !document.body.classList.contains("fg-tab-hidden") &&
        !document.body.classList.contains("pure-stillness") &&
        view?.classList.contains("active") &&
        subpanel?.classList.contains("active");
      if (visible) {
        this._drawFrame();
      }
      this.rafId = requestAnimationFrame(step);
    };
    this.rafId = requestAnimationFrame(step);
  }
}

const HELP_QUICK_CHIPS = [
  "research",
  "later",
  "music",
  "notebook",
  "debate",
  "wi-fi",
  "permissions",
  "frog",
  "canvas",
];

const HELP_TOUR_ITEMS = [
  {
    id: "chat",
    title: "Chat & Canvas",
    subtab: null,
    purpose: "Fast day-to-day conversations, voice calls, file attachments, and side-by-side Canvas documents or code previews.",
    bestFor: "Quick questions, brainstorming, file/shell tasks, and polishing long markdown or live HTML.",
    controls: "Options drawer (Temp / Web+Local / Docs Only / Offline / MTP), Research chip, Steer mid-stream, and Canvas (Ctrl+B).",
    extraLabel: "Open Canvas",
    extraTab: "chat:canvas",
  },
  {
    id: "build",
    title: "Build",
    subtab: "build-prompt",
    purpose: "Generates, versions, edits, and previews full sandboxed mini web apps with Desktop / Tablet / Mobile framing.",
    bestFor: "Creating standalone interactive tools, dashboards, synths, and downloadable .zip web apps.",
    controls: "Prompt -> Apps (Pin to top shelf, Iterate, Rollback, net ON/OFF) -> Files (edit source & Download .zip).",
  },
  {
    id: "gallery",
    title: "Gallery",
    subtab: "gal-browse",
    purpose: "Local image (Z-Image-Turbo / Chroma1) and video (Wan 2.2 / Mago Series) generation studios plus a searchable lightbox library.",
    bestFor: "Creating images, animating clips, remixing renders, or sending visuals back into Chat/Canvas.",
    controls: "Library lightbox (Favorite, Remix to Image, Animate to Video, Canvas, Download).",
  },
  {
    id: "agents",
    title: "Agents & 3D Frog Rooms",
    subtab: "ag-overview",
    purpose: "Watch miniature 3D frog workers operate inside animated rooms, inspect what any frog is doing, approve writes, or spawn custom specialists.",
    bestFor: "Multi-agent research, parallel coding, editing files, approving L3/L4 gates, and reviewing/rolling back patches.",
    controls: "Click any 3D pod to inspect/steer logs, Spawn custom roles, or roll back diffs under Patches.",
  },
  {
    id: "knowledge",
    title: "Knowledge & World 3D",
    subtab: "know-sources",
    purpose: "Indexes your files and URLs into local RAG, stores pinned memory facts, and renders an interactive 3D Personal World Model graph.",
    bestFor: "Grounding answers in your manuals/notes, tracking projects, and inspecting open loops in 3D.",
    controls: "Sources (toggle docs ON/OFF), Search (BM25 + Graph), Memory (pin Profile/Preference/Project), World 3D (orbit & Reflect).",
    extraLabel: "Open World 3D",
    extraTab: "knowledge",
    extraSubtab: "know-world3d",
  },
  {
    id: "lab",
    title: "Lab (9 Specialist Tools)",
    subtab: "lab-research",
    purpose: "Dedicated workspace with simple idea bars and animated interactive defaults for Research, Explore, Debate, Web Extract, Python Notebook, Workflows, Personas, Tuning, and Do Later.",
    bestFor: "Structured workflows where normal Chat is too linear—every tool lets you pick an animated default, click ✎ to tweak, or type your own idea.",
    extraLabel: "View All 9 Lab Guides",
    extraHelpSubtab: "help-lab",
  },
  {
    id: "system",
    title: "Settings, Access & Wi-Fi",
    subtab: "sys-hw",
    purpose: "Monitor hardware/GPU/RAM leases, pick studio themes, adjust AI Computer Access permissions, and share Frogger over home Wi-Fi with a 6-digit PIN.",
    bestFor: "Controlling how freely AI can edit files/run commands on your PC or connecting from your phone.",
    controls: "Computer & Wi-Fi (Full Access / Approve Writes / Read Only + Pairing PIN), Hardware, Cloud, and Backup.",
    extraLabel: "Computer & Wi-Fi",
    extraTab: "system",
    extraSubtab: "sys-lan",
  },
];

const HELP_LAB_GUIDES = [
  {
    subtab: "lab-research",
    title: "Research",
    what: "Plans focused sub-questions, searches your local RAG knowledge files, and builds a cited synthesis report with follow-up angles.",
    vsChat: "Use Research when you want structured citations, follow-up questions, and Markdown/Canvas reports instead of a quick chat reply.",
    steps: [
      "Type any topic in the Research idea bar at the top.",
      "Click Research Now to synthesize right away, or click Research Later to explicitly save it for when you're away.",
      "Optionally open Options to pick Quick Brief vs Deep Synthesis or Preview Sub-Questions before running.",
      "Click any Research Radar card to start immediately—or click ✎ to edit it first, or Later to queue it.",
    ],
    example: "Try typing \"Polyphonic FM synthesizer in WebAudio API\" or click a Research Radar card (hit ↻ New Ideas anytime).",
  },
  {
    subtab: "lab-explore",
    title: "Explore",
    what: "Turns any topic into a visual constellation map of connected Landmarks you can drill into endlessly using breadcrumbs.",
    vsChat: "Use Explore when learning a new subject visually and branching outward rather than reading linear paragraphs.",
    steps: [
      "Type any concept or click one of the floating Constellation Orbs.",
      "Click connection pills or Expand Branch on any landmark to travel deeper into that sub-world.",
      "Use breadcrumbs at the top to jump back, Ask in Chat, or Canvas to export the map.",
    ],
    example: "Explore \"Synthesizer Sound Design & Harmonic Music Theory\"—notice Froggy puts on headphones when exploring music.",
  },
  {
    subtab: "lab-debate",
    title: "Debate",
    what: "Runs a 1–3 round adversarial rebuttal between two distinct viewpoints (e.g. Architect vs. Red-Team Critic), finishing with a Judge Verdict.",
    vsChat: "Use Debate to stress-test tough decisions, trade-offs, or creative bets before committing.",
    steps: [
      "Type a question or trade-off into the Debate idea bar and press Enter or Start Debate.",
      "Expand Matchup Settings if you want to switch sides or change rounds (1–3).",
      "Click any VS Duel card in the Matchup Arena—or click ✎ to tweak the topic before starting.",
    ],
    example: "\"Does procedural generative music enhance focus better than human-composed fixed tracks?\"",
  },
  {
    subtab: "lab-browser",
    title: "Web Extract",
    what: "Fetches a specific public web page, cleans away navigation clutter, and extracts structured answers to your prompt.",
    vsChat: "Use Web Extract when you already have a docs/article URL and want targeted notes extracted cleanly.",
    steps: [
      "Paste the target https:// URL and type what you want extracted in the second box.",
      "Click Extract for immediate results, or expand Options -> Run via Swarm Agent to run it through the Agents workspace.",
      "Click any Signal Intercept tile to test extracting real technical documentation.",
    ],
    example: "Paste the WebAudio API MDN guide URL and extract \"Core audio nodes for a browser synthesizer\".",
  },
  {
    subtab: "lab-notebook",
    title: "Notebook",
    what: "Runs real Python code locally in an interactive cell runner—plus drafts working Python scripts directly from a plain-English idea.",
    vsChat: "Use Notebook whenever you want verified computation, DSP/music pattern generation, benchmarks, or math rather than LLM guesses.",
    steps: [
      "Describe what you want in the top idea bar (e.g. \"A-minor 9th chord harmonics\" or \"prime sieve\") and click Generate & Run.",
      "Or click any Live Snippets equalizer card to load and execute a working script immediately.",
      "Edit code directly inside any cell (Shift+Enter runs a cell) or open Notebook Controls to Export .py / Restart Kernel.",
    ],
    example: "\"Harmonic Chord Synth\" prints exact overtone frequencies and ASCII waveforms cleanly.",
  },
  {
    subtab: "lab-workflows",
    title: "Workflows",
    what: "Chains multiple specialist agents (Researcher -> Coder / Clone / Notebook / Browser), passing each step's output into the next via {{prev.output}}.",
    vsChat: "Use Workflows for repeatable multi-step pipelines so you don't have to copy-paste between prompts manually.",
    steps: [
      "Describe a multi-step goal in one sentence in the top bar and click Build & Run Flow.",
      "Or click any animated Flow Pipeline card (✎ loads all steps into Manual Step Builder so you can customize each agent role).",
      "Expand Manual Step Builder & Custom Shell Tools to save reusable flows or define custom commands.",
    ],
    example: "\"Music Track Blueprint\": Step 1 (Researcher) designs key/tempo/chords -> Step 2 (Coder) writes a 16-bar WebAudio layout.",
  },
  {
    subtab: "lab-prompts",
    title: "Personas",
    what: "Saves reusable system mindsets paired with Creativity (temperature) and Thinking Depth presets you can switch onto Chat anytime.",
    vsChat: "Use Personas so you never have to retype \"act as a music producer / systems architect\" on new conversations.",
    steps: [
      "Give your persona a short name and describe how Froggy should think or speak, then click Save Persona.",
      "Or click any breathing Aura card to save & apply a curated persona immediately (a pill in Chat lets you clear it with ✕).",
      "Click ✎ on any aura card to customize its wording or tone before saving.",
    ],
    example: "Click \"Music Producer\" for harmonic, BPM, and mix-headroom focused music help.",
  },
  {
    subtab: "lab-exp",
    title: "Tuning",
    what: "Live-synced control panel for Creativity (Precise / Balanced / Creative), Thinking Depth (Standard / Think / Deep), and MTP speed acceleration.",
    vsChat: "Use Tuning for instant tactile adjustments synced directly to your active Chat settings.",
    steps: [
      "Click one of the animated Response Dials meter cards (e.g. Music & Creative or Deep Strategist) to apply a complete profile in 1 click.",
      "Or tap Creativity, Thinking Depth, and Toggle MTP segmented pills manually below.",
    ],
    example: "Switch to \"Music & Creative\" (1.1 Creativity) for songwriting, then back to \"Precision Coder\" (0.2) for debugging.",
  },
  {
    subtab: "lab-overnight",
    title: "Do Later",
    what: "Explicit user-chosen background scheduler for Research Later topics, 4-scene Video Storyboards, and World Reflection—Frogger never defers tasks behind your back.",
    vsChat: "Use Do Later ONLY when you choose to run a heavy job when you're away or overnight instead of right now.",
    steps: [
      "Type any research brief or creative concept in the top bar.",
      "Explicitly choose either Run Now (starts immediately) or Save for Later (queues in your Do Later list).",
      "On any Task Card, pick Run Now or Do Later directly—or Run Now / Cancel any queued item in the list below.",
    ],
    example: "Queue \"Generative Music Study\" as Save for Later while working, or click Run Now whenever ready.",
  },
];

const HELP_SYSTEM_CARDS = [
  {
    id: "fg-help-sys-frog",
    title: "How Froggy Works (Non-Verbal Companion)",
    badge: "Automatic · Silent",
    body: "Froggy in the top-left ribbon is your quiet status companion—never a talking chatbot or clickable toy button. He dynamically adapts to whichever workspace, Lab tool, or topic you select (headphones for music, microscope for research, compass for exploring, moon & stars when saving for later, shield when an approval gate needs your attention) and mirrors to Frogger's hardware OLED.",
    btnLabel: "Go to Lab",
    tab: "lab",
    subtab: "lab-research",
  },
  {
    id: "fg-help-sys-access",
    title: "AI Computer Access Policy (Permissions)",
    badge: "Settings -> Computer & Wi-Fi",
    body: "Controls permissions for how Frogger's agents interact with files and shell commands on your computer: Full Autonomous Access (read, edit, create, delete, and shell anywhere on your PC with patch history saved), Approve Writes & Shell Commands (prompts an approval banner before modifying anything), or Read Only (inspection only).",
    btnLabel: "Adjust Access Policy",
    tab: "system",
    subtab: "sys-lan",
  },
  {
    id: "fg-help-sys-wifi",
    title: "Wi-Fi Access & 6-Digit Pairing PIN",
    badge: "Local Network Hosting",
    body: "Run Frogger privately on this PC (Local Only), or toggle Allow Wi-Fi / LAN Connections in Settings -> Computer & Wi-Fi so your phone, tablet, or laptop on the same network can open the listed LAN URLs and pair with the rotating 6-digit PIN.",
    btnLabel: "Open Wi-Fi & PIN",
    tab: "system",
    subtab: "sys-lan",
  },
  {
    id: "fg-help-sys-approvals",
    title: "Agents Overview, Approvals & Rollback",
    badge: "Safe & Reversible",
    body: "In Agents -> Overview, click any frog's 3D room to inspect its live logs, steer it mid-task, or pause/cancel it. When approval gating is active, pending diffs/commands appear cleanly for you to Approve, Edit, or Reject—and Patches keeps full rollback snapshots of self-code & file edits.",
    btnLabel: "Open Frog Rooms",
    tab: "agents",
    subtab: "ag-overview",
  },
];

const HELP_SHORTCUTS = [
  { key: "Ctrl / Cmd + Enter", desc: "Send message (or steer mid-stream) in Chat" },
  { key: "Ctrl / Cmd + K", desc: "Open Command Palette across all views & chats" },
  { key: "Ctrl / Cmd + B", desc: "Toggle side-by-side Canvas panel in Chat" },
  { key: "Ctrl / Cmd + \\", desc: "Collapse / expand left navigation sidebar" },
  { key: "Ctrl / Cmd + /", desc: "Focus the Chat composer input" },
  { key: "F1  or  ?", desc: "Open contextual Help for your active page" },
  { key: "Shift + Enter", desc: "Newline in Chat · Run active cell in Python Notebook" },
  { key: "Esc", desc: "Close Command Palette / Lightbox or stop streaming" },
];

const HELP_SLASH_CMDS = [
  { key: "/think [hard]", desc: "Toggle Standard / Think / Think Hard reasoning depth" },
  { key: "/research <topic>", desc: "Jump straight to Lab -> Research and run your topic" },
  { key: "/canvas [content]", desc: "Open side-by-side Canvas artifact viewer" },
  { key: "/clear", desc: "Start a fresh conversation immediately" },
];

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function renderDiffHtml(diffText) {
  const lines = String(diffText || "").split("\n");
  return lines
    .map((line) => {
      const safe = esc(line);
      if (line.startsWith("@@")) return `<span class="fg-diff-line fg-diff-hunk">${safe}</span>`;
      if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff --git") || line.startsWith("index ")) {
        return `<span class="fg-diff-line fg-diff-meta">${safe}</span>`;
      }
      if (line.startsWith("+")) return `<span class="fg-diff-line fg-diff-add">${safe}</span>`;
      if (line.startsWith("-")) return `<span class="fg-diff-line fg-diff-del">${safe}</span>`;
      return `<span class="fg-diff-line fg-diff-ctx">${safe}</span>`;
    })
    .join("");
}

function buildZipBlob(filesMap) {
  const enc = new TextEncoder();
  const crcTable = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    crcTable[n] = c >>> 0;
  }
  const crc32 = (bytes) => {
    let c = 0xffffffff;
    for (let i = 0; i < bytes.length; i++) c = crcTable[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
  };
  const localParts = [];
  const centralParts = [];
  let offset = 0;
  for (const [name, content] of Object.entries(filesMap || {})) {
    const nameBytes = enc.encode(name);
    const dataBytes = enc.encode(String(content ?? ""));
    const crc = crc32(dataBytes);
    const lh = new DataView(new ArrayBuffer(30));
    lh.setUint32(0, 0x04034b50, true);
    lh.setUint16(4, 20, true);
    lh.setUint16(6, 0, true);
    lh.setUint16(8, 0, true);
    lh.setUint16(10, 0, true);
    lh.setUint16(12, 0, true);
    lh.setUint32(14, crc, true);
    lh.setUint32(18, dataBytes.length, true);
    lh.setUint32(22, dataBytes.length, true);
    lh.setUint16(26, nameBytes.length, true);
    lh.setUint16(28, 0, true);
    localParts.push(new Uint8Array(lh.buffer), nameBytes, dataBytes);

    const ch = new DataView(new ArrayBuffer(46));
    ch.setUint32(0, 0x02014b50, true);
    ch.setUint16(4, 20, true);
    ch.setUint16(6, 20, true);
    ch.setUint16(8, 0, true);
    ch.setUint16(10, 0, true);
    ch.setUint16(12, 0, true);
    ch.setUint16(14, 0, true);
    ch.setUint32(16, crc, true);
    ch.setUint32(20, dataBytes.length, true);
    ch.setUint32(24, dataBytes.length, true);
    ch.setUint16(28, nameBytes.length, true);
    ch.setUint16(30, 0, true);
    ch.setUint16(32, 0, true);
    ch.setUint16(34, 0, true);
    ch.setUint16(36, 0, true);
    ch.setUint32(38, 0, true);
    ch.setUint32(42, offset, true);
    centralParts.push(new Uint8Array(ch.buffer), nameBytes);
    offset += 30 + nameBytes.length + dataBytes.length;
  }
  const cdSize = centralParts.reduce((s, p) => s + p.length, 0);
  const eocd = new DataView(new ArrayBuffer(22));
  const count = Object.keys(filesMap || {}).length;
  eocd.setUint32(0, 0x06054b50, true);
  eocd.setUint16(4, 0, true);
  eocd.setUint16(6, 0, true);
  eocd.setUint16(8, count, true);
  eocd.setUint16(10, count, true);
  eocd.setUint32(12, cdSize, true);
  eocd.setUint32(16, offset, true);
  eocd.setUint16(20, 0, true);
  return new Blob([...localParts, ...centralParts, new Uint8Array(eocd.buffer)], { type: "application/zip" });
}

function renderMarkdown(md) {
  let raw = String(md || "");
  const fenceMatches = raw.match(/```/g);
  if (fenceMatches && fenceMatches.length % 2 === 1) {
    raw += "\n```";
  }
  const codeBlocks = [];
  let text = raw.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    const safeLang = esc(lang || "code");
    const safeCode = esc(code.replace(/\n$/, ""));
    codeBlocks.push(
      `<div class="fg-code-block"><div class="fg-code-header"><span class="mono">${safeLang}</span><div class="fg-code-header-actions"><button type="button" data-code-canvas="${idx}" data-code-lang="${safeLang}">Open in Canvas</button><button type="button" data-copy-code="${idx}">Copy</button></div></div><pre><code data-code-idx="${idx}">${safeCode}</code></pre></div>`
    );
    return `@@CODE_BLOCK_${idx}@@`;
  });

  const lines = text.split("\n");
  const out = [];
  const listStack = [];
  let tableRows = [];

  const closeLists = (targetDepth = 0) => {
    while (listStack.length > targetDepth) {
      out.push(`</${listStack.pop().tag}>`);
    }
  };
  const flushTable = () => {
    if (tableRows.length === 0) return;
    let html = '<table class="fg-md-table"><thead><tr>';
    const headers = tableRows[0];
    html += headers.map((h) => `<th>${inlineFmt(h)}</th>`).join("") + "</tr></thead><tbody>";
    for (let r = 1; r < tableRows.length; r++) {
      if (tableRows[r].every((c) => /^:?-{2,}:?$/.test(c.trim()))) continue;
      html += "<tr>" + tableRows[r].map((c) => `<td>${inlineFmt(c)}</td>`).join("") + "</tr>";
    }
    html += "</tbody></table>";
    out.push(html);
    tableRows = [];
  };
  const inlineFmt = (s) => {
    let e = esc(s);
    e = e.replace(/`([^`]+)`/g, "<code>$1</code>");
    e = e.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    e = e.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    e = e.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+|\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
    return e;
  };

  for (const line of lines) {
    const trimmed = line.trim();
    if (/^@@CODE_BLOCK_(\d+)@@$/.test(trimmed)) {
      closeLists();
      flushTable();
      out.push(trimmed);
      continue;
    }
    if (trimmed.startsWith("|") && trimmed.endsWith("|")) {
      closeLists();
      const cells = trimmed.slice(1, -1).split("|").map((c) => c.trim());
      tableRows.push(cells);
      continue;
    } else {
      flushTable();
    }

    if (/^---+$/.test(trimmed)) {
      closeLists();
      out.push('<hr style="border:none;border-top:1px solid var(--fg-border);margin:10px 0;"/>');
    } else if (trimmed.startsWith("### ")) {
      closeLists();
      out.push(`<h3>${inlineFmt(trimmed.slice(4))}</h3>`);
    } else if (trimmed.startsWith("## ")) {
      closeLists();
      out.push(`<h2>${inlineFmt(trimmed.slice(3))}</h2>`);
    } else if (trimmed.startsWith("# ")) {
      closeLists();
      out.push(`<h1>${inlineFmt(trimmed.slice(2))}</h1>`);
    } else if (trimmed.startsWith("> ")) {
      closeLists();
      out.push(`<blockquote>${inlineFmt(trimmed.slice(2))}</blockquote>`);
    } else if (/^(\s*)[-*]\s+/.test(line)) {
      const indent = line.match(/^(\s*)/)[1].length;
      const depth = Math.floor(indent / 2) + 1;
      if (listStack.length > depth) closeLists(depth);
      if (listStack.length === depth && listStack[depth - 1].tag !== "ul") closeLists(depth - 1);
      while (listStack.length < depth) { out.push("<ul>"); listStack.push({ tag: "ul" }); }
      out.push(`<li>${inlineFmt(trimmed.replace(/^[-*]\s+/, ""))}</li>`);
    } else if (/^(\s*)\d+\.\s+/.test(line)) {
      const indent = line.match(/^(\s*)/)[1].length;
      const depth = Math.floor(indent / 2) + 1;
      if (listStack.length > depth) closeLists(depth);
      if (listStack.length === depth && listStack[depth - 1].tag !== "ol") closeLists(depth - 1);
      while (listStack.length < depth) { out.push("<ol>"); listStack.push({ tag: "ol" }); }
      out.push(`<li>${inlineFmt(trimmed.replace(/^\d+\.\s+/, ""))}</li>`);
    } else if (trimmed === "") {
      closeLists();
      out.push("<div style='height:6px;'></div>");
    } else {
      closeLists();
      out.push(`<div>${inlineFmt(line)}</div>`);
    }
  }
  closeLists();
  flushTable();

  let finalHtml = out.join("");
  finalHtml = finalHtml.replace(/@@CODE_BLOCK_(\d+)@@/g, (_, idx) => codeBlocks[Number(idx)] || "");
  return finalHtml;
}

const WORKLET_CODE = `
class FroggerMicProcessor extends AudioWorkletProcessor {
  constructor() { super(); this.silenceFrames = 0; this.spokeRecently = false; }
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!channel) return true;
    const pcm16 = new Int16Array(channel.length);
    let sumSq = 0;
    for (let i = 0; i < channel.length; i++) {
      const s = Math.max(-1, Math.min(1, channel[i]));
      pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      sumSq += s * s;
    }
    const rms = Math.sqrt(sumSq / channel.length);
    let eos = false;
    if (rms > 0.025) { this.spokeRecently = true; this.silenceFrames = 0; }
    else if (this.spokeRecently) {
      this.silenceFrames++;
      if (this.silenceFrames > 95) { this.spokeRecently = false; this.silenceFrames = 0; eos = true; }
    }
    this.port.postMessage({ buffer: pcm16.buffer, eos, rms }, [pcm16.buffer]);
    return true;
  }
}
registerProcessor("frogger-mic-processor", FroggerMicProcessor);
`;

class FroggerWorkstationApp {
  constructor() {
    this.activeTab = "chat";
    this.chats = [];
    this.projects = [];
    this.activeProjectId = null;
    this.currentChat = null;
    this.abortController = null;
    this.isStreaming = false;
    this.pendingQueue = [];
    this.steerMode = "steer";
    this.availableModels = [];
    this.orbitDrawerOpen = false;
    this._agentSteerDrafts = {};
    this.editingMsgId = null;
    this.canvasMode = "code"; // code | preview
    this.agents = [];
    this.standbyAgents = [];
    this.agentLogs = [];
    this.selectedAgentFilter = "all";
    this.pendingApprovals = [];
    this.telemetry = {};
    this.mediaItems = [];
    this.mediaFavoritesOnly = false;
    this.apps = [];
    this.selectedAppSlug = null;
    this.selectedAppFiles = {};
    this.iterateSlug = null;
    this.lastBuildDiff = "";
    this.knowledge = { docs: [], memories: [] };
    this.knowledgeSearchResults = [];
    this.editingMemoryId = null;
    this.workflows = [];
    this.customTools = [];
    this.prompts = [];
    this.exploreWorld = null;
    this.exploreHistory = [];
    this.deepResearchReport = null;
    this.researchPlan = null;
    this.activePersona = null;
    this.wfDraftSteps = [{ role: "clone", objective: "" }];
    this.wsReconnectAttempts = 0;
    this._wsReconnectTimer = null;
    this._agentsDirty = false;
    this._logsDirty = false;
    this._tpsDirty = false;
    this._lastMascotRenderSig = null;
    this._lastChatListSig = null;
    this.audioCtxClosed = false;
    this.useCloudForChat = false;
    this.canvasPinned = localStorage.getItem("frogger_canvas_pinned") === "1";
    this.notebookCells = [
      { id: "cell-1", code: "import math, platform\nprint('Running on:', platform.machine(), math.pi)", output: "" },
    ];
    this.mascotState = { activity: "idle", glance_at_user: false, prop: null };
    this.activeSubtabs = {
      build: "build-prompt",
      gallery: "gal-browse",
      agents: "ag-overview",
      knowledge: "know-sources",
      lab: "lab-research",
      system: "sys-hw",
      help: "help-tour",
    };
    this._frogPoseByContext = {};
    this._lastNonHelpTab = "chat";
    this.recentAgents = [];
    this.selectedRoomPodKey = null;
    this._roomsDirty = false;
    this._roomsBottomCollapsed = false;
    this.inCall = false;
    this.isMuted = false;
    this.pttMode = false;
    this.selectedVoice = localStorage.getItem("frogger_voice") || "af_heart";
    this.activeSources = new Set();
    this.nextPlayTime = 0;
    this.callTranscript = [];
    this.callAttachments = [];
    this.callAgentsSpawned = [];
    this.callToolStatus = null;
    this.callPendingHandoff = null;
    this.patches = [];
    this.divergedPatchIds = new Set();
    this.expandedPatchIds = new Set();
    this.canvasHistory = [""];
    this.canvasVersionIdx = 0;
    this.tpsHistory = [24.0];
    this.memCategoryFilter = "all";
    this.memSearchQuery = "";
    this.lightboxMediaId = null;
    this.cmdkOpen = false;
    this.cmdkSelectedIdx = 0;
    this.advisorProfile = "auto";
    this.advisorOverride = null;
    this.modelCatalogFilter = "all";
    this.cmdkItems = [];
    this.previewWidth = "100%";
    this.systemPromptState = {
      system_prompt: DEFAULT_SYSTEM_PROMPT_FALLBACK,
      default_system_prompt: DEFAULT_SYSTEM_PROMPT_FALLBACK,
      is_custom: false,
      loaded: false,
    };
    this.systemPromptDirty = false;
    this.sidebarCollapsed = false;

    this.applySavedAppearance();
    this.renderShell();
    this.bindGlobalShortcuts();
    this.connectTelemetrySocket();
    this.bootstrapData();
  }

  applySavedAppearance() {
    const rawTheme = localStorage.getItem("frogger_theme") || "neon_pond";
    const alias = rawTheme === "dark" ? "neon_pond" : rawTheme === "light" ? "daylight_lily" : rawTheme;
    const t = FROGGER_THEMES.find((x) => x.id === alias) || FROGGER_THEMES[0];
    const savedAccent = localStorage.getItem("frogger_accent");
    const hc = localStorage.getItem("frogger_hc") === "1";
    document.documentElement.dataset.theme = t.id;
    document.body.dataset.theme = t.id;
    document.body.classList.toggle("theme-light", t.mode === "light");
    document.body.classList.toggle("high-contrast", hc);
    if (savedAccent) {
      document.documentElement.style.setProperty("--fg-accent", savedAccent);
    } else {
      document.documentElement.style.removeProperty("--fg-accent");
    }
  }

  toast(message, type = "info") {
    let container = document.getElementById("fg-toast-container");
    if (!container) {
      container = document.createElement("div");
      container.id = "fg-toast-container";
      document.body.appendChild(container);
    }
    const el = document.createElement("div");
    el.className = `fg-toast ${type}`;
    el.innerHTML = `<span>${esc(message)}</span><button class="fg-icon-btn" aria-label="Dismiss">✕</button>`;
    el.querySelector("button").onclick = () => el.remove();
    container.appendChild(el);
    setTimeout(() => { if (el.parentElement) el.remove(); }, 3600);
  }

  async ensureLanPaired() {
    try {
      const st = await fetch("/api/v1/system/lan/status").then((r) => (r.ok ? r.json() : null)).catch(() => null);
      if (!st || st.is_loopback || st.paired) return true;
      if (!st.lan_enabled) {
        this.toast("Wi-Fi / LAN access is disabled on this Frogger host.", "warn");
        return false;
      }
      if (!st.require_pin) return true;

      return await new Promise((resolve) => {
        const backdrop = document.createElement("div");
        backdrop.id = "fg-lan-pair-backdrop";
        backdrop.style.cssText =
          "position:fixed;inset:0;z-index:9999;background:rgba(10,12,16,0.85);backdrop-filter:blur(8px);display:flex;align-items:center;justify-content:center;padding:16px;";
        backdrop.innerHTML = `
          <div class="fg-card" style="max-width:380px;width:100%;padding:20px;display:flex;flex-direction:column;gap:12px;">
            <h3 style="margin:0;">Connect to Frogger over Wi-Fi</h3>
            <p style="margin:0;font-size:12.5px;color:var(--fg-muted);">
              Enter the 6-digit Pairing PIN shown on the host PC under <strong>Settings → Wi-Fi &amp; Devices</strong>.
            </p>
            <input id="fg-lan-pair-input" class="fg-input mono" inputmode="numeric" maxlength="6" placeholder="6-digit PIN" style="font-size:18px;letter-spacing:0.25em;text-align:center;" />
            <div id="fg-lan-pair-err" style="display:none;color:var(--fg-orange);font-size:12px;"></div>
            <button id="fg-lan-pair-submit" class="fg-pill primary" type="button">Pair Device</button>
          </div>`;
        document.body.appendChild(backdrop);
        const inp = backdrop.querySelector("#fg-lan-pair-input");
        const err = backdrop.querySelector("#fg-lan-pair-err");
        const btn = backdrop.querySelector("#fg-lan-pair-submit");
        const submit = async () => {
          btn.disabled = true;
          err.style.display = "none";
          try {
            const resp = await fetch("/api/v1/system/lan/pair", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ pin: inp.value.trim() }),
            });
            if (!resp.ok) throw new Error("Invalid PIN");
            backdrop.remove();
            resolve(true);
          } catch (e) {
            err.textContent = e.message || "Pairing failed";
            err.style.display = "block";
            btn.disabled = false;
            inp.focus();
          }
        };
        btn.onclick = submit;
        inp.onkeydown = (e) => { if (e.key === "Enter") submit(); };
        inp.focus();
      });
    } catch {
      return true;
    }
  }

  async bootstrapData() {
    await this.ensureLanPaired();
    try {
      const savedCells = localStorage.getItem("frogger_nb_cells_v1");
      if (savedCells) {
        const parsed = JSON.parse(savedCells);
        if (Array.isArray(parsed) && parsed.length) this.notebookCells = parsed;
      }
    } catch {}
    await this.loadProjects();
    await this.loadChats();
    try {
      if (this.chats.length === 0) {
        await this.newChat();
      } else {
        await this.selectChat(this.chats[0].id);
      }
    } catch (_) {
      this.currentChat = {
        id: "local-preview",
        title: "New chat",
        model_id: "qwen4-35b-a3b",
        temperature: 0.7,
        knowledge_mode: "web_and_local",
        reasoning_mode: "standard",
        mtp_enabled: false,
        system_prompt: "",
        messages: [],
      };
      this.chats = [this.currentChat];
      this.renderMessages();
      this.updateTopbarTitle();
    }
    try {
      if (localStorage.getItem("frogger_canvas_open") === "1") {
        document.getElementById("fg-canvas-panel")?.classList.add("open");
      }
    } catch {}
    const [telem, models] = await Promise.all([
      fetch("/api/v1/system/telemetry").then((r) => (r.ok ? r.json() : {})).catch(() => ({})),
      fetch("/api/v1/models").then((r) => (r.ok ? r.json() : [])).catch(() => []),
    ]);
    this.telemetry = telem || {};
    if (Array.isArray(telem?.swarm?.standby_agents)) {
      this.standbyAgents = telem.swarm.standby_agents;
    }
    if (Array.isArray(telem?.swarm?.recent_agents)) {
      this.recentAgents = telem.swarm.recent_agents;
    }
    if (Array.isArray(telem?.swarm?.active_agents)) {
      this.agents = telem.swarm.active_agents;
      this.renderAgentList();
    }
    if (Array.isArray(telem?.swarm?.pending_approvals) && telem.swarm.pending_approvals.length) {
      const seen = new Set(this.pendingApprovals.map((a) => a.agent_id));
      for (const ap of telem.swarm.pending_approvals) {
        if (ap && !seen.has(ap.agent_id)) {
          this.pendingApprovals.push(ap);
          seen.add(ap.agent_id);
        }
      }
      this.renderNextApproval();
    }
    this.populateModelPickers(models);
    this.renderSystemDashboard();
    this.updateRamLeaseUI();
    this.updateScopeBadge();
    if (this.activeTab && this.activeTab !== "chat" && this.activeTab !== "system") {
      this.refreshTab(this.activeTab);
    }
    this.loadSystemPrompt();
    this.syncFrogSlot();
    this.syncLabTuningUI();
    this.initV4Modules();
  }

  initV4Modules() {
    if (this._v4InitDone) return;
    this._v4InitDone = true;

    const saveSettingFn = (patch) =>
      fetch("/api/v1/system/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      }).catch(() => {});

    // 1. Pure Stillness + Animated Silent-Frog Rituals
    this.stillnessCtrl = PureStillnessController(saveSettingFn);
    const stillBox = document.getElementById("fg-set-stillness");
    if (stillBox) this.stillnessCtrl.bindCheckbox(stillBox);

    this.frogRituals = FrogRitualScheduler({
      canRun: () =>
        !this.isStreaming &&
        !this.inCall &&
        (!this.pendingApprovals || this.pendingApprovals.length === 0) &&
        !document.body.classList.contains("pure-stillness"),
      applyPose: (pose) => {
        if (pose) this.updateMascotVisuals(pose, { broadcast: true });
      },
      onRevert: () => this.syncFrogToTab(this.activeTab),
    });
    this.stillnessCtrl.registerRitualCanceller(() => this.frogRituals.stop());
    this.frogRituals.start();

    // 2. Reasoning Effort Dial
    const effortMount = document.getElementById("fg-chat-effort-mount");
    if (effortMount) {
      this.effortDial = createReasoningEffortDial(effortMount, {
        onChange: (val) => {
          this.chatEffort = val;
        },
      });
      this.chatEffort = this.effortDial.getValue();
    }

    // 3. Voice Call Vision + Live Interpreter Bar
    const callCtrlMount = document.getElementById("fg-v4-call-controls");
    if (callCtrlMount) {
      this.visionStreamer = CallVisionStreamer((pkt) => {
        if (this.callWs?.readyState === WebSocket.OPEN) {
          this.callWs.send(JSON.stringify(pkt));
        }
      });
      this.voiceV4Bar = createVoiceCallControlsBar(callCtrlMount, {
        sendJson: (pkt) => {
          if (this.callWs?.readyState === WebSocket.OPEN) {
            this.callWs.send(JSON.stringify(pkt));
          }
        },
        visionStreamer: this.visionStreamer,
        onInterpreterChange: ({ enabled, langA, langB }) => {
          if (enabled) this.toast(`Live Interpreter ON (${langA} ↔ ${langB})`, "info");
        },
      });
    }

    // 4. Audio Overviews (Media Gallery)
    const audioMount = document.getElementById("fg-v4-audio-overview-mount");
    if (audioMount) {
      this.audioOverviewCtrl = createAudioOverviewPlayer(audioMount, {
        onGenerate: async ({ title } = {}) => {
          const chatText = (this.currentChat?.messages || [])
            .map((m) => `${m.role}: ${m.content}`)
            .join("\n")
            .slice(0, 8000);
          const resp = await fetch("/api/v1/audio-overview/generate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              title: title || "Frogger Audio Overview",
              source_ids: this.currentChat?.id ? [this.currentChat.id] : [],
              source_text: chatText || "Frogger 1 offline-first AI workstation overview.",
            }),
          });
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          const data = await resp.json();
          this._lastOverviewId = data.overview_id || data.id || "";
          const turns = data.turns || data.timeline || [];
          const transcript = turns.map((t) => `[${t.speaker}] ${t.text}`).join("\n");
          this.audioOverviewCtrl.loadAudio({
            src: data.audio_url,
            title: data.title || title || "Audio Overview",
            transcript,
          });
          this.toast("Audio Overview ready", "ok");
          return { ...data, transcript };
        },
        onInterruptAndAsk: async (seed = {}) => {
          this._pendingCallSeed = {
            type: "seed_context",
            overview_id: this._lastOverviewId || "",
            timestamp_sec: Number(seed.timestamp_sec ?? seed.currentTime ?? 0),
          };
          if (!this.inCall) await this.startCall();
          else if (this.callWs?.readyState === WebSocket.OPEN) {
            this.callWs.send(JSON.stringify(this._pendingCallSeed));
            this._pendingCallSeed = null;
          }
          this.toast("Handed Audio Overview context to Voice Call", "info");
        },
      });
      fetch("/api/v1/audio-overview")
        .then((r) => (r.ok ? r.json() : []))
        .then((list) => {
          if (Array.isArray(list) && list.length > 0 && list[0]?.audio_url) {
            const latest = list[0];
            this._lastOverviewId = latest.overview_id || latest.id || "";
            this.audioOverviewCtrl?.loadAudio({
              src: latest.audio_url,
              title: latest.title || "Audio Overview",
              transcript: "",
            });
          }
        })
        .catch(() => {});
    }

    // 5. Visual Browser Takeover (Lab -> Browser)
    const browserMount = document.getElementById("fg-v4-browser-takeover-mount");
    if (browserMount) {
      this.browserTakeoverCtrl = createBrowserTakeoverPane(browserMount, {
        status: "agent",
        onTakeover: async () => {
          await fetch("/api/v1/browser/default/takeover", { method: "POST" }).catch(() => {});
          this.toast("Human takeover active — browser paused for login/2FA", "info");
        },
        onHandBack: async () => {
          await fetch("/api/v1/browser/default/resume", { method: "POST" }).catch(() => {});
          this.toast("Handed browser session back to agent", "ok");
        },
      });
    }

    // 6. Adaptive Split-Screen Build Studio + Worktree Reviewer + CAD/Motion Panes
    const studioMount = document.getElementById("fg-v4-studio-mount");
    const cadPane = document.getElementById("fg-v4-cad-pane");
    const motionPane = document.getElementById("fg-v4-motion-pane");
    if (studioMount) {
      this.studioV4Ctrl = createStudioWorkspacesPanel(studioMount, {
        onPublishSite: async (arg) => {
          const rawSlug = typeof arg === "string" ? arg : arg?.slug;
          const targetSlug = String(rawSlug || this.selectedAppSlug || "").trim();
          if (!targetSlug) {
            this.toast("Select or build an app first to publish a local site", "warn");
            return null;
          }
          const resp = await fetch(`/api/v1/sites/${encodeURIComponent(targetSlug)}/publish`, { method: "POST" });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `Publish failed (${resp.status})`);
          this.toast(`Published live local site: ${data.url}`, "ok");
          return data;
        },
        onLaunchStudio: async (studioId) => {
          const slug = (this.selectedAppSlug || document.getElementById("fg-build-title")?.value || "frogger-demo")
            .toLowerCase()
            .replace(/[^a-z0-9_-]+/g, "-")
            .replace(/^-+|-+$/g, "") || "frogger-demo";
          if (cadPane && this._activeCadViewer) {
            this._activeCadViewer.dispose?.();
            this._activeCadViewer = null;
          }
          if (cadPane) cadPane.style.display = "none";
          if (motionPane) motionPane.style.display = "none";
          if (studioId === "mago") {
            this.magoStudioCtrl?.open();
            return;
          }
          if (studioId === "cad" && cadPane) {
            cadPane.style.display = "block";
            this._activeCadViewer = mountCadViewerPane(cadPane, {
              onClose: () => {
                this._activeCadViewer?.dispose?.();
                this._activeCadViewer = null;
                cadPane.style.display = "none";
              },
            });
            const r = await fetch("/api/v1/sandbox/cad/render", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ slug, engine: "openscad", script: "cube([20,20,10]);" }),
            }).then((x) => x.json()).catch(() => ({}));
            if (r?.status === "unavailable") this.toast(`CAD fallback: ${r.missing_binary || "OpenSCAD not installed"}`, "info");
          } else if (studioId === "motion" && motionPane) {
            motionPane.style.display = "block";
            mountMotionControlPane(motionPane, {
              params: { title: "Frogger Explainer", accent: "#74C69D", fps: 60, duration_sec: 5, speed: 1.0 },
              onRerender: async (p) => {
                const r = await fetch("/api/v1/sandbox/motion/render", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ slug, engine: "manim", params: p }),
                }).then((x) => x.json()).catch(() => ({}));
                this.toast(r?.video_url ? `Rendered ${r.video_url}` : (r?.missing_binary ? `Motion fallback: ${r.missing_binary} not installed` : "Motion render checked"), "info");
              },
            });
          } else if (studioId === "game") {
            const r = await fetch("/api/v1/sandbox/game/scaffold", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ slug, engine: "phaser3", title: slug }),
            }).then((x) => x.json()).catch(() => ({}));
            this.toast(r?.slug ? `Scaffolded game '${r.slug}'` : "Game scaffold ready", "ok");
            this.refreshTab("build");
          } else if (studioId === "office") {
            const r = await fetch("/api/v1/sandbox/office/export", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ slug, format: "docx", title: slug, content: "Generated by Frogger 1." }),
            }).then((x) => x.json()).catch(() => ({}));
            this.toast(r?.status === "unavailable" ? `Office fallback: ${r.detail || "optional package missing"}` : `Office export: ${r?.status || "ready"}`, "info");
          }
        },
        onWorktreeCallbacks: {
          onRefresh: async () => {
            const slug = this.selectedAppSlug || "frogger";
            const r = await fetch(`/api/v1/sandbox/repos/${encodeURIComponent(slug)}/diff/default`)
              .then((x) => x.json())
              .catch(() => ({}));
            return {
              diff: r?.diff || "",
              files: r?.changed_files || [],
              summary: r?.error || r?.detail || (r?.diff ? "Loaded worktree diff" : "Clean worktree."),
            };
          },
          onReview: async (diffText) => {
            const slug = this.selectedAppSlug || "frogger";
            const r = await fetch(`/api/v1/sandbox/repos/${encodeURIComponent(slug)}/review/default`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ diff: diffText || "", min_confidence: 65 }),
            })
              .then((x) => x.json())
              .catch(() => ({}));
            const findings = Array.isArray(r?.findings) ? r.findings : [];
            const minScore = findings.length
              ? Math.min(...findings.map((f) => Number(f?.confidence ?? 70)))
              : 95;
            return {
              diff: r?.diff ?? diffText ?? "",
              findings,
              confidence_score: r?.confidence ?? minScore,
              summary: r?.summary || `${findings.length} finding(s) above ${r?.min_confidence ?? 65}% confidence.`,
            };
          },
        },
      });
    }

    // 7. V4 Settings Panel (MCP Servers, Skills, Tailscale/WireGuard, HF Token & Advanced Override)
    const v4SettingsMount = document.getElementById("fg-v4-settings-mount");
    if (v4SettingsMount) {
      this.v4SettingsCtrl = createV4SettingsPanel(v4SettingsMount, {
        saveSetting: saveSettingFn,
        onStatusMessage: (msg, kind) => this.toast(msg, kind || "info"),
      });
      this.v4SettingsCtrl.refresh?.();
    }

    // 8. Frogger Mago Studio (AGPL-3.0 ComfyUI Long-Form Takeover Subapp)
    this.magoStudioCtrl = createMagoStudioController({
      toast: (msg, kind) => this.toast(msg, kind || "info"),
      onOpenStateChange: (open) => {
        if (open) {
          this.frogRituals?.stop?.();
        } else if (!document.body.classList.contains("pure-stillness")) {
          this.frogRituals?.start?.();
        }
      },
    });
    const openMagoBtn = document.getElementById("fg-btn-open-mago");
    if (openMagoBtn) {
      openMagoBtn.onclick = () => this.magoStudioCtrl?.open();
    }
  }

  async refreshAllTabs() {
    const kParams = new URLSearchParams({ conv_id: this.currentChat?.id || "" });
    if (this.activeProjectId) kParams.set("project_id", this.activeProjectId);
    const [media, apps, know, wf, tools, telem, swarm, prompts, patches, approvals, models, projects] = await Promise.all([
      fetch("/api/v1/media").then((r) => r.json()).catch(() => []),
      fetch("/api/v1/sandbox/apps").then((r) => r.json()).catch(() => []),
      fetch(`/api/v1/knowledge?${kParams.toString()}`).then((r) => r.json()).catch(() => ({ docs: [], memories: [] })),
      fetch("/api/v1/workflows").then((r) => r.json()).catch(() => []),
      fetch("/api/v1/tools/custom").then((r) => r.json()).catch(() => []),
      fetch("/api/v1/system/telemetry").then((r) => r.json()).catch(() => ({})),
      fetch("/api/v1/swarm/metrics").then((r) => r.json()).catch(() => ({})),
      fetch("/api/v1/lab/prompts").then((r) => r.json()).catch(() => []),
      fetch("/api/v1/swarm/patches").then((r) => r.json()).catch(() => []),
      fetch("/api/v1/swarm/approvals").then((r) => (r.ok ? r.json() : [])).catch(() => []),
      fetch("/api/v1/models").then((r) => (r.ok ? r.json() : [])).catch(() => []),
      fetch("/api/v1/projects").then((r) => (r.ok ? r.json() : [])).catch(() => []),
    ]);
    if (Array.isArray(projects)) {
      this.projects = projects;
      this.renderProjectsList();
    }
    this.populateModelPickers(models);
    this.mediaItems = Array.isArray(media) ? media : [];
    this.apps = Array.isArray(apps) ? apps : [];
    this.knowledge = know && know.docs ? know : { docs: [], memories: [] };
    this.workflows = Array.isArray(wf) ? wf : [];
    this.customTools = Array.isArray(tools) ? tools : [];
    this.prompts = Array.isArray(prompts) ? prompts : [];
    this.patches = Array.isArray(patches) ? patches : [];
    this.telemetry = telem || {};
    const fetchedApprovals = Array.isArray(approvals)
      ? approvals
      : Array.isArray(approvals?.approvals)
      ? approvals.approvals
      : [];
    if (fetchedApprovals.length) {
      const seen = new Set(this.pendingApprovals.map((a) => a.agent_id));
      for (const ap of fetchedApprovals) {
        if (ap && !seen.has(ap.agent_id)) {
          this.pendingApprovals.push(ap);
          seen.add(ap.agent_id);
        }
      }
      this.renderNextApproval();
    }
    if (Array.isArray(swarm?.standby_agents)) {
      this.standbyAgents = swarm.standby_agents;
    }
    if (Array.isArray(swarm?.active_agents)) {
      this.agents = swarm.active_agents;
      this.recentAgents = Array.isArray(swarm?.recent_agents) ? swarm.recent_agents : [];
      this.renderAgentList();
      this.syncAgentRooms3D();
    }
    const tpsVal = swarm?.current_tps ?? telem?.swarm?.current_tps;
    if (typeof tpsVal === "number" && Number.isFinite(tpsVal)) {
      this.pushTpsSample(tpsVal);
    }
    this.updateScopeBadge();
    this.renderMediaGallery();
    this.renderBuildStudio();
    this.renderKnowledgeView();
    this.renderLabView();
    this.renderSystemDashboard();
    this.updateRamLeaseUI();
    this.renderPatchesList();
  }

  async refreshTab(tab) {
    const active = tab || this.activeTab || "chat";
    if (active === "system") {
      this.v4SettingsCtrl?.refresh?.();
    }
    if (active === "chat") {
      const searchQ = document.getElementById("fg-chat-search")?.value || "";
      const [models] = await Promise.all([
        fetch("/api/v1/models").then((r) => (r.ok ? r.json() : [])).catch(() => []),
        this.loadProjects(),
        this.loadChats(searchQ),
      ]);
      this.populateModelPickers(models);
      return;
    }
    if (active === "build") {
      const apps = await fetch("/api/v1/sandbox/apps").then((r) => (r.ok ? r.json() : [])).catch(() => []);
      this.apps = Array.isArray(apps) ? apps : [];
      this.renderBuildStudio();
      return;
    }
    if (active === "gallery") {
      const media = await fetch("/api/v1/media").then((r) => (r.ok ? r.json() : [])).catch(() => []);
      this.mediaItems = Array.isArray(media) ? media : [];
      this.renderMediaGallery();
      return;
    }
    if (active === "agents") {
      const [swarm, patches, approvals] = await Promise.all([
        fetch("/api/v1/swarm/metrics").then((r) => (r.ok ? r.json() : {})).catch(() => ({})),
        fetch("/api/v1/swarm/patches").then((r) => (r.ok ? r.json() : [])).catch(() => []),
        fetch("/api/v1/swarm/approvals").then((r) => (r.ok ? r.json() : [])).catch(() => []),
      ]);
      this.patches = Array.isArray(patches) ? patches : [];
      const fetchedApprovals = Array.isArray(approvals)
        ? approvals
        : Array.isArray(approvals?.approvals)
        ? approvals.approvals
        : [];
      if (fetchedApprovals.length) {
        const seen = new Set(this.pendingApprovals.map((a) => a.agent_id));
        for (const ap of fetchedApprovals) {
          if (ap && !seen.has(ap.agent_id)) {
            this.pendingApprovals.push(ap);
            seen.add(ap.agent_id);
          }
        }
        this.renderNextApproval();
      }
      if (Array.isArray(swarm?.standby_agents)) {
        this.standbyAgents = swarm.standby_agents;
      }
      if (Array.isArray(swarm?.active_agents)) {
        this.agents = swarm.active_agents;
      }
      this.recentAgents = Array.isArray(swarm?.recent_agents) ? swarm.recent_agents : [];
      this.renderAgentList();
      this.syncAgentRooms3D();
      if (typeof swarm?.current_tps === "number" && Number.isFinite(swarm.current_tps)) {
        this.pushTpsSample(swarm.current_tps);
      } else {
        this.renderTpsSparkline();
      }
      this.renderPatchesList();
      return;
    }
    if (active === "knowledge") {
      const kParams = new URLSearchParams({ conv_id: this.currentChat?.id || "" });
      if (this.activeProjectId) kParams.set("project_id", this.activeProjectId);
      const know = await fetch(`/api/v1/knowledge?${kParams.toString()}`)
        .then((r) => (r.ok ? r.json() : { docs: [], memories: [] }))
        .catch(() => ({ docs: [], memories: [] }));
      this.knowledge = know && know.docs ? know : { docs: [], memories: [] };
      this.updateScopeBadge();
      this.renderKnowledgeView();
      return;
    }
    if (active === "lab") {
      const [wf, tools, prompts] = await Promise.all([
        fetch("/api/v1/workflows").then((r) => (r.ok ? r.json() : [])).catch(() => []),
        fetch("/api/v1/tools/custom").then((r) => (r.ok ? r.json() : [])).catch(() => []),
        fetch("/api/v1/lab/prompts").then((r) => (r.ok ? r.json() : [])).catch(() => []),
      ]);
      this.workflows = Array.isArray(wf) ? wf : [];
      this.customTools = Array.isArray(tools) ? tools : [];
      this.prompts = Array.isArray(prompts) ? prompts : [];
      this.renderLabView();
      return;
    }
    if (active === "system") {
      const [telem, models] = await Promise.all([
        fetch("/api/v1/system/telemetry").then((r) => (r.ok ? r.json() : {})).catch(() => ({})),
        fetch("/api/v1/models").then((r) => (r.ok ? r.json() : [])).catch(() => []),
      ]);
      this.telemetry = telem || {};
      this.populateModelPickers(models);
      this.renderSystemDashboard();
      this.updateRamLeaseUI();
      return;
    }
    if (active === "help") {
      this.renderHelpView();
      return;
    }
    await this.refreshAllTabs();
  }

  updateScopeBadge() {
    const badge = document.getElementById("fg-composer-scope");
    if (!badge) return;
    const docs = this.knowledge.docs || [];
    const mems = this.knowledge.memories || [];
    const mode = document.getElementById("fg-chat-kmode")?.value || "web_and_local";
    const proj = this.getActiveProject();
    const projPrefix = proj ? `${proj.name} • ` : "";
    badge.textContent = `${projPrefix}RAG: ${docs.length} docs • ${mems.length} mem (${mode})`;
  }

  updateMascotVisuals(mascot, opts = {}) {
    const broadcast = opts.broadcast !== false;
    if (mascot) {
      this.mascotState = { ...this.mascotState, ...mascot };
    }
    const act = this.mascotState.activity || "idle";
    const prop = this.mascotState.prop || "none";
    const stateObj = {
      activity: act,
      prop,
      variant: this.mascotState.variant || 0,
      glance_at_user: Boolean(this.mascotState.glance_at_user),
      agents_active: this.getActiveAgents().length,
    };

    const frogEl = document.getElementById("frog-actor");
    if (frogEl) {
      const sz = Number(frogEl.dataset.frogSize || frogEl.getAttribute("width") || 56);
      const renderSig = `${sz}|${stateObj.activity}|${stateObj.prop}|${stateObj.variant}|${stateObj.glance_at_user ? 1 : 0}|${stateObj.agents_active > 0 ? 1 : 0}`;
      if (this._lastMascotRenderSig !== renderSig) {
        this._lastMascotRenderSig = renderSig;
        replaceFrogSvg(frogEl, frogActorSvg("frog-actor", sz, stateObj));
      }
    }
    const isQuietIdle = act === "idle" && (!prop || prop === "none");
    const badge = document.getElementById("fg-mascot-state-label");
    if (badge) badge.textContent = "";
    const envTheme = resolveFrogEnv(act, prop);
    const isAlertState = ["approving", "alerting", "error"].includes(act);
    const isActiveState = !isQuietIdle || stateObj.agents_active > 0;
    for (const frogContainer of [document.getElementById("fg-frog-stage"), document.getElementById("fg-frog-singleton")]) {
      if (!frogContainer) continue;
      frogContainer.dataset.mascotActivity = act;
      frogContainer.dataset.mascotEnv = envTheme;
      frogContainer.dataset.mascotActive = isActiveState ? "1" : "0";
      frogContainer.dataset.mascotAlert = isAlertState ? "1" : "0";
    }
    const inCallStatus = document.getElementById("fg-incall-status");
    if (inCallStatus && this.inCall) inCallStatus.textContent = act.toUpperCase();

    // Sync local UI mascot state back to appliance EventBus so the hardware OLED mirrors mobile/desktop
    if (broadcast) {
      const sig = `${act}|${prop}|${stateObj.variant}|${stateObj.glance_at_user}`;
      if (sig !== this._lastBroadcastMascotSig) {
        this._lastBroadcastMascotSig = sig;
        clearTimeout(this._mascotSyncTimer);
        this._mascotSyncTimer = setTimeout(() => {
          fetch("/api/v1/mascot/state", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(stateObj),
          }).catch(() => {});
        }, 120);
      }
    }
  }

  flashFrogOutcome(ok = true) {
    this.updateMascotVisuals({ activity: ok ? "success" : "error", prop: ok ? "checkmark" : "warning_flag", glance_at_user: true });
    clearTimeout(this._outcomeTimer);
    this._outcomeTimer = setTimeout(() => this.syncFrogToTab(this.activeTab), 1600);
  }

  resolveRestingFrogPose(tab, subtab = "") {
    const subPoses = {
      "lab-research": { activity: "researching", prop: "microscope" },
      "lab-explore": { activity: "world_mapping", prop: "compass" },
      "lab-debate": { activity: "debating", prop: "scales" },
      "lab-browser": { activity: "curious", prop: "radar_dish" },
      "lab-notebook": { activity: "coding", prop: "terminal" },
      "lab-workflows": { activity: "juggling", prop: "blueprint" },
      "lab-prompts": { activity: "writing", prop: "pen_paper" },
      "lab-exp": { activity: "eureka", prop: "crystal_prism" },
      "lab-overnight": { activity: "overnight", prop: "moon_stars" },
      "build-prompt": { activity: "building", prop: "wrench" },
      "build-apps": { activity: "juggling", prop: "blueprint" },
      "build-files": { activity: "coding", prop: "terminal" },
      "gal-browse": { activity: "imaging", prop: "camera" },
      "gal-img": { activity: "imaging", prop: "camera" },
      "gal-vid": { activity: "videoing", prop: "clapperboard" },
      "ag-overview": { activity: this.agents.length ? "coding" : "idle", prop: this.agents.length ? "terminal" : "laptop" },
      "ag-spawn": { activity: "juggling", prop: "terminal" },
      "ag-patches": { activity: "guarding", prop: "shield" },
      "know-sources": { activity: "reading", prop: "book" },
      "know-search": { activity: "reading", prop: "magnifier" },
      "know-memory": { activity: "writing", prop: "bookmark" },
      "know-world3d": { activity: "world_mapping", prop: "globe_3d" },
      "help-tour": { activity: "reading", prop: "book" },
      "help-lab": { activity: "researching", prop: "lantern" },
      "help-system": { activity: "guarding", prop: "shield" },
      "help-shortcuts": { activity: "eureka", prop: "lightbulb" },
      "sys-hw": { activity: "building", prop: "wrench" },
      "sys-prompt": { activity: "writing", prop: "scroll" },
      "sys-themes": { activity: "sketching", prop: "crystal_prism" },
      "sys-power": { activity: "listening", prop: "headphones" },
      "sys-lan": { activity: "guarding", prop: "antenna" },
      "sys-cloud": { activity: "exploring", prop: "rocket" },
      "sys-backup": { activity: "guarding", prop: "shield" },
    };
    if (subtab && subPoses[subtab]) return subPoses[subtab];
    const tabPoses = {
      chat: { activity: "idle", prop: "none" },
      build: { activity: "building", prop: "wrench" },
      gallery: { activity: "imaging", prop: "camera" },
      agents: { activity: this.agents.length ? "coding" : "idle", prop: this.agents.length ? "terminal" : "laptop" },
      knowledge: { activity: "reading", prop: "book" },
      lab: { activity: "researching", prop: "microscope" },
      system: { activity: "building", prop: "wrench" },
      help: { activity: "reading", prop: "book" },
    };
    return tabPoses[tab] || { activity: "idle", prop: "none" };
  }

  syncFrogToTab(tab) {
    if (this.pendingApprovals.length > 0) {
      this.updateMascotVisuals({ activity: "approving", prop: "shield", glance_at_user: true });
      return;
    }
    if (this.inCall) {
      this.updateMascotVisuals({ activity: "listening", prop: "headphones", glance_at_user: true });
      return;
    }
    const sub = this.activeSubtabs?.[tab] || "";
    const ctxKey = `${tab}:${sub}`;
    const savedPose = this._frogPoseByContext?.[ctxKey];
    if (savedPose) {
      this.updateMascotVisuals(savedPose);
      return;
    }
    this.updateMascotVisuals(this.resolveRestingFrogPose(tab, sub));
  }

  pulseSys(tempLabel = null) {
    const prev = this.mascotState.activity;
    const prevProp = this.mascotState.prop || "none";
    this.updateMascotVisuals({ activity: tempLabel || "coding", prop: "terminal" });
    clearTimeout(this._pulseTimer);
    this._pulseTimer = setTimeout(() => {
      this.updateMascotVisuals({ activity: prev === "coding" ? "idle" : prev, prop: prev === "coding" ? "none" : prevProp });
    }, 1100);
  }

  renderShell() {
    const root = document.getElementById("frogger-app-shell");
    root.style.cssText = "display:flex;flex-direction:column;height:100%;";
    const voiceOpts = KOKORO_VOICES.map(
      (v) => `<option value="${v.id}" ${v.id === this.selectedVoice ? "selected" : ""}>${esc(v.label)}</option>`
    ).join("");

    root.innerHTML = `
      <div id="frogger-update-banner">
        <span id="fg-update-msg">Update available.</span>
        <div style="display:flex;gap:8px;">
          <button id="fg-btn-apply-update" class="fg-pill primary">Update</button>
          <button onclick="this.parentElement.parentElement.classList.remove('visible')" class="fg-pill">Dismiss</button>
        </div>
      </div>

      <div id="fg-shell-layout">
        <div id="fg-sidebar-backdrop" aria-hidden="true"></div>

        <aside id="fg-sidebar" aria-label="Sidebar">
          <div class="fg-sb-header">
            <div class="fg-sb-brand-row">
              <span class="fg-brand">Frogger</span>
              <div style="display:flex;align-items:center;gap:4px;">
                <button id="fg-sidebar-collapse" class="fg-icon-btn" type="button" title="Collapse sidebar (Ctrl+\\)" aria-label="Collapse sidebar">«</button>
                <button id="fg-mobile-close-sidebar" class="fg-icon-btn" type="button" aria-label="Close sidebar">✕</button>
              </div>
            </div>
            <div id="fg-frog-stage">
              <div id="fg-frog-singleton">
                ${frogActorSvg("frog-actor", 58, "idle")}
                <div class="fg-frog-meta">
                  <span id="fg-mascot-state-label" class="fg-frog-state"></span>
                  <span id="fg-agents-mascot-alert" class="fg-frog-alert" hidden>Approval</span>
                </div>
              </div>
            </div>
          </div>

          <div class="fg-sb-primary">
            <button id="fg-new-chat" class="fg-sb-newchat fg-sb-new-chat" type="button">+ New chat</button>
          </div>

          <nav class="fg-sb-nav" id="fg-nav-tabs" aria-label="Primary Navigation">
            <button class="fg-tab active" data-tab="chat" type="button">Chat</button>
            <button class="fg-tab" data-tab="build" type="button">Build</button>
            <button class="fg-tab" data-tab="gallery" type="button">Gallery</button>
            <button class="fg-tab" data-tab="agents" type="button"><span>Agents</span><span id="fg-agent-badge" class="fg-sb-badge mono"></span></button>
            <button class="fg-tab" data-tab="knowledge" type="button">Knowledge</button>
            <button class="fg-tab" data-tab="lab" type="button">Lab</button>
          </nav>

          <div class="fg-sb-projects" id="fg-projects-sidebar">
            <div class="fg-sb-section-row">
              <span class="fg-sb-section-label">Projects</span>
              <button id="fg-btn-new-project" class="fg-sb-export-btn" type="button" title="New Project">+ New</button>
            </div>
            <div id="fg-project-list" class="fg-sb-project-list"></div>
          </div>

          <div class="fg-sb-recents" id="fg-chat-sidebar">
            <div class="fg-sb-section-row fg-sb-recents-head">
              <span class="fg-sb-section-label">Recents</span>
              <button id="fg-export-chat" class="fg-sb-export-btn" type="button" title="Export chat">Export</button>
            </div>
            <input id="fg-chat-search" class="fg-sb-search fg-input" placeholder="Search..." />
            <div id="fg-chat-list" class="fg-sb-chat-list"></div>
          </div>

          <div class="fg-sb-footer">
            <canvas id="fg-voice-wave" class="fg-waveform" width="84" height="20"></canvas>
            <div class="fg-sb-footer-row">
              <button id="fg-btn-call" class="fg-sb-util-btn" type="button"><span id="fg-call-label">Voice Call</span></button>
              <button id="fg-btn-mute" class="fg-sb-util-btn" type="button" style="display:none;">Mute</button>
            </div>
            <div class="fg-sb-footer-row">
              <div class="fg-theme-wrap">
                <button id="fg-btn-theme-pop" class="fg-sb-util-btn" type="button" title="Theme">
                  <span class="fg-theme-dot-swatch"></span><span>Theme</span>
                </button>
                <div id="fg-theme-popover">
                  <div class="mono" style="font-size:10px;color:var(--fg-muted);padding:2px 4px;">THEMES</div>
                  ${FROGGER_THEMES.map((t) => `
                    <button class="fg-theme-pop-item" data-pick-theme="${t.id}" type="button">
                      <span>${t.name}</span>
                      <span class="fg-theme-swatches">
                        <span style="background:${t.bg};"></span>
                        <span style="background:${t.accent};"></span>
                        <span style="background:${t.cyan};"></span>
                      </span>
                    </button>`).join("")}
                </div>
              </div>
              <button class="fg-tab fg-sb-util-btn" data-tab="system" type="button">Settings</button>
              <button id="fg-btn-help-tab" class="fg-tab fg-sb-util-btn" data-tab="help" type="button" title="Help &amp; Guides (F1 or ?)">Help</button>
              <button id="fg-btn-cmdk" class="fg-sb-util-btn mono" type="button" title="Command Palette (Ctrl/Cmd+K)">⌘K</button>
            </div>
          </div>
        </aside>

        <div id="fg-main-col" class="on-chat">
          <header id="fg-topbar">
            <div class="fg-topbar-left">
              <button id="fg-sidebar-expand" class="fg-icon-btn" type="button" title="Expand sidebar (Ctrl+\\)" aria-label="Expand sidebar">☰</button>
              <button id="fg-mobile-menu" class="fg-icon-btn" type="button" title="Open sidebar" aria-label="Open sidebar">☰</button>
              <div id="fg-topbar-frog-slot"></div>
              <span id="fg-topbar-title" class="fg-topbar-title">New chat</span>
              <span id="fg-topbar-project-pill" class="fg-project-pill" style="display:none;">
                <span id="fg-topbar-project-name"></span>
                <button id="fg-topbar-project-clear" class="fg-project-pill-clear" type="button" title="Show All Chats" aria-label="Clear active project">×</button>
              </span>
            </div>
            <div class="fg-topbar-right">
              <button id="fg-topbar-bg-pill" class="fg-bg-pill mono" type="button" title="Background World Model &amp; Overnight Queue">BG: idle</button>
              <button id="fg-topbar-ram-pill" class="fg-ram-pill mono" type="button" title="RAM Budget &amp; Active Model Lease" style="display:none;"></button>
              <button id="fg-topbar-help-btn" class="fg-pill ghost mono" type="button" title="Help for current view (F1 or ?)">?</button>
              <button id="fg-toggle-canvas" class="fg-pill ghost" type="button" title="Toggle Canvas (Ctrl+B)">Canvas</button>
            </div>
          </header>

          <div id="fg-incall-bar">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <div id="fg-incall-frog-slot"></div>
              <strong class="mono" id="fg-incall-status" style="color:var(--fg-accent);">LISTENING</strong>
              <span id="fg-incall-caption" style="color:var(--fg-text);max-width:360px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">Voice call active</span>
            </div>
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <select id="fg-voice-select" class="fg-select" style="padding:3px 8px;font-size:11.5px;">${voiceOpts}</select>
              <button id="fg-btn-ptt" class="fg-pill" style="padding:4px 8px;font-size:11.5px;" title="Hold Space to Talk">PTT: OFF</button>
              <span id="fg-incall-attachments" style="display:flex;gap:4px;flex-wrap:wrap;"></span>
              <label class="fg-pill" style="padding:4px 9px;font-size:11.5px;cursor:pointer;">Attach
                <input id="fg-incall-file" type="file" style="display:none;" />
              </label>
              <button id="fg-incall-handoff-btn" type="button" class="fg-tool-handoff-btn fg-incall-handoff-btn" style="display:none;"></button>
              <button id="fg-incall-agents-btn" class="fg-pill" style="padding:4px 9px;font-size:11.5px;">Agents (0)</button>
              <button id="fg-incall-interrupt" class="fg-pill warn" style="padding:4px 9px;font-size:11.5px;">Interrupt</button>
              <span id="fg-v4-call-controls"></span>
              <button id="fg-incall-end" class="fg-pill danger" style="padding:4px 9px;font-size:11.5px;">End</button>
            </div>
          </div>

          <div id="fg-workspace">
            <!-- 1. CHAT VIEW -->
            <section id="view-chat" class="fg-view active">
              <div id="fg-chat-main">
                <div id="fg-sysprompt-drawer" style="display:none;">
                  <div class="fg-chat-adv-row">
                    <label>Temp <input id="fg-chat-temp" type="number" min="0" max="2" step="0.1" value="0.7" class="fg-input" style="width:58px;padding:3px 6px;" /></label>
                    <label>Knowledge
                      <select id="fg-chat-kmode" class="fg-select" style="padding:3px 7px;">
                        <option value="web_and_local">Web + Local</option>
                        <option value="strict_docs">Docs Only</option>
                        <option value="offline_only">Offline Only</option>
                      </select>
                    </label>
                    <label style="display:inline-flex;align-items:center;gap:4px;"><input id="fg-chat-mtp" type="checkbox" checked /> MTP</label>
                  </div>
                  <textarea id="fg-sysprompt-input" class="fg-textarea" rows="2" style="width:100%;" placeholder="Conversation instructions..."></textarea>
                  <div id="fg-chat-options-models-wrap" style="margin-top:8px;border-top:1px solid var(--fg-border);padding-top:8px;">
                    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;flex-wrap:wrap;">
                      <span class="mono" style="font-size:11px;font-weight:700;color:var(--fg-text);">MODELS · AUTO-SYNCED FOR HOST + OPTIONAL ONE-CLICK DOWNLOADS</span>
                      <span id="fg-chat-options-host-hint" class="mono" style="font-size:10.5px;color:var(--fg-muted);"></span>
                    </div>
                    <div id="fg-chat-options-models" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:6px;max-height:190px;overflow-y:auto;"></div>
                  </div>
                </div>

                <div id="fg-messages"></div>

                <div id="fg-chat-agent-orbit" aria-live="polite">
                  <button id="fg-chat-agent-orbit-pill" type="button" aria-expanded="false">
                    <span class="fg-orbit-icon-wrap" aria-hidden="true">
                      <span class="fg-orbit-ring"></span>
                      <svg class="fg-orbit-sparkle" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
                        <defs>
                          <linearGradient id="fgSparkleGrad" x1="0" y1="0" x2="24" y2="24" gradientUnits="userSpaceOnUse">
                            <stop offset="0%" stop-color="var(--fg-accent, #74C69D)"/>
                            <stop offset="100%" stop-color="var(--fg-cyan, #6BC4B8)"/>
                          </linearGradient>
                        </defs>
                        <path d="M12 2L14.4 9.6L22 12L14.4 14.4L12 22L9.6 14.4L2 12L9.6 9.6L12 2Z" fill="url(#fgSparkleGrad)"/>
                      </svg>
                    </span>
                    <span id="fg-chat-agent-orbit-text" class="fg-orbit-shimmer-text">Thinking…</span>
                    <span id="fg-chat-agent-orbit-chevron" class="fg-orbit-chevron">▾</span>
                  </button>
                  <div id="fg-chat-agent-orbit-drawer"></div>
                </div>

                <div id="fg-composer-shell">
                  <div id="fg-composer">
                    <div id="fg-slash-menu" role="listbox" aria-label="Slash Commands"></div>
                    <div id="fg-steer-queue-bar" aria-label="Queued follow-ups"></div>
                    <textarea id="fg-prompt-input" class="fg-textarea" placeholder="Message Frogger..."></textarea>
                    <div id="fg-composer-bar">
                      <div class="fg-composer-left">
                        <label class="fg-composer-icon fg-pill ghost" style="cursor:pointer;" title="Attach file">+
                          <input id="fg-chat-file" type="file" style="display:none;" />
                        </label>
                        <select id="fg-chat-model" class="fg-composer-select fg-select" aria-label="Model">
                          <option value="qwen4-35b-a3b">Qwen4-35B</option>
                          <option value="auto-router">Auto Router</option>
                        </select>
                        <select id="fg-chat-think" class="fg-composer-select fg-select" aria-label="Thinking">
                          <option value="standard">Standard</option>
                          <option value="think">Think</option>
                          <option value="think_hard">Think Hard</option>
                        </select>
                        <span id="fg-chat-effort-mount"></span>
                        <button id="fg-toggle-sysprompt" class="fg-composer-chip fg-pill ghost" type="button" title="Options">Options</button>
                        <button id="fg-btn-deep-research" class="fg-composer-chip fg-pill ghost" type="button">Research</button>
                        <button id="fg-btn-regen" class="fg-composer-chip fg-pill ghost" type="button" style="display:none;">Regenerate</button>
                        <button id="fg-btn-continue" class="fg-composer-chip fg-pill ghost" type="button" style="display:none;">Continue</button>
                        <button id="fg-btn-save-voice" class="fg-composer-chip fg-pill ghost" type="button" style="display:none;">Save Voice</button>
                        <span id="fg-active-persona-chip" class="fg-active-persona-chip" style="display:none;"></span>
                        <span id="fg-composer-scope" class="fg-scope-chip" style="display:none;opacity:0.8;" title="Knowledge & Memory">0 docs</span>
                        <span id="fg-route-badge" class="fg-route-badge" style="display:none;" title="Cloud routing">Cloud</span>
                        <label id="fg-cloud-toggle-wrap" style="display:none;align-items:center;gap:4px;cursor:pointer;font-size:11.5px;"><input id="fg-chat-use-cloud" type="checkbox" /> Cloud</label>
                      </div>
                      <div class="fg-composer-right">
                        <span id="fg-call-caption" style="color:var(--fg-muted);font-size:11.5px;"></span>
                        <button id="fg-btn-stop" class="fg-pill danger" type="button" style="display:none;">Stop</button>
                        <button id="fg-btn-send" class="fg-composer-send fg-pill primary" type="button">Send</button>
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              <aside id="fg-canvas-panel">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;gap:6px;flex-wrap:wrap;">
                  <strong id="fg-canvas-title">Canvas</strong>
                  <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
                    <span class="fg-canvas-stepper" title="Version history">
                      <button id="fg-canvas-ver-prev" type="button" disabled>◀</button>
                      <span id="fg-canvas-version-label" class="mono">v1/1</span>
                      <button id="fg-canvas-ver-next" type="button" disabled>▶</button>
                    </span>
                    <button id="fg-canvas-mode-code" class="fg-pill active-cyan" style="padding:3px 8px;font-size:11px;">Code</button>
                    <button id="fg-canvas-mode-md" class="fg-pill" style="padding:3px 8px;font-size:11px;">Markdown</button>
                    <button id="fg-canvas-mode-prev" class="fg-pill" style="padding:3px 8px;font-size:11px;">HTML</button>
                    <button id="fg-canvas-pin" class="fg-pill" style="padding:3px 8px;font-size:11px;" title="Pin across chats">Pin</button>
                    <button id="fg-close-canvas" class="fg-pill" style="padding:3px 8px;font-size:11px;">Close</button>
                  </div>
                </div>
                <textarea id="fg-canvas-editor" class="fg-textarea mono" style="flex:1;width:100%;font-size:12px;" placeholder="Code, markdown, or HTML..."></textarea>
                <div id="fg-canvas-md-preview" class="fg-canvas-md-preview fg-msg-body" style="display:none;"></div>
                <iframe id="fg-canvas-preview" sandbox="allow-scripts" style="display:none;flex:1;width:100%;border:1px solid var(--fg-border);border-radius:8px;background:#fff;"></iframe>
                <div style="display:flex;gap:6px;margin-top:8px;flex-wrap:wrap;">
                  <button id="fg-canvas-copy" class="fg-pill">Copy</button>
                  <button id="fg-canvas-download" class="fg-pill">Download</button>
                  <button id="fg-canvas-clear" class="fg-pill">Clear</button>
                  <button id="fg-canvas-iterate-chat" class="fg-pill">Iterate</button>
                  <button id="fg-canvas-send-build" class="fg-pill primary">Build</button>
                </div>
              </aside>
            </section>

            <!-- 2. BUILD VIEW -->
            <section id="view-build" class="fg-view">
              <div class="fg-page-locked">
                <div class="fg-subbar">
                  <div style="display:flex;align-items:center;gap:10px;">
                    <strong style="font-size:14px;">Build</strong>
                    <span id="fg-build-iterate-badge" class="fg-pill warn" style="display:none;padding:2px 8px;font-size:11px;"></span>
                  </div>
                  <div class="fg-subtabs" data-subtab-group="build">
                    <button class="fg-subtab active" data-subtab="build-prompt">Prompt</button>
                    <button class="fg-subtab" data-subtab="build-apps">Apps</button>
                    <button class="fg-subtab" data-subtab="build-files">Files</button>
                  </div>
                  <a id="fg-preview-external" href="#" target="_blank" class="fg-pill" style="text-decoration:none;font-size:11.5px;">Open ↗</a>
                </div>

                <div id="fg-pinned-apps-shelf" class="fg-pinned-shelf" style="display:none;"></div>

                <div class="fg-split-pane">
                  <div class="fg-pane-card">
                    <div class="fg-subpanel active" data-subpanel="build-prompt" data-subpanel-group="build">
                      <input id="fg-build-title" class="fg-input" placeholder="App title..." />
                      <textarea id="fg-build-prompt" class="fg-textarea" style="flex:1;min-height:140px;resize:none;" placeholder="Describe an app to build..."></textarea>
                      <div style="display:flex;gap:8px;flex-wrap:wrap;">
                        <button id="fg-btn-build-app" class="fg-pill primary" style="flex:1;justify-content:center;">Build</button>
                        <button id="fg-btn-cancel-iterate" class="fg-pill" style="display:none;">Cancel</button>
                      </div>
                      <div id="fg-build-diff-wrap" class="fg-build-diff-wrap" style="display:none;"></div>
                    </div>

                    <div class="fg-subpanel" data-subpanel="build-apps" data-subpanel-group="build">
                      <div id="fg-apps-list" class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:8px;"></div>
                    </div>

                    <div class="fg-subpanel" data-subpanel="build-files" data-subpanel-group="build">
                      <div id="fg-app-files-drawer" style="display:flex;flex-direction:column;gap:8px;flex:1;min-height:0;">
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
                          <strong id="fg-app-files-title" style="font-size:12.5px;">Select an app</strong>
                          <select id="fg-app-file-select" class="fg-select" style="font-size:11.5px;"></select>
                        </div>
                        <textarea id="fg-app-file-content" class="fg-textarea mono fg-scroll-pane" spellcheck="false" style="margin:0;padding:10px;background:var(--fg-code-bg);color:var(--fg-code-text);border:1px solid var(--fg-border);border-radius:8px;font-size:11.5px;resize:none;width:100%;" placeholder="Select a file..."></textarea>
                        <div style="display:flex;gap:6px;flex-wrap:wrap;">
                          <button id="fg-btn-save-app-file" class="fg-pill primary" style="flex:1;justify-content:center;">Save</button>
                          <button id="fg-btn-download-app-zip" class="fg-pill">Download .zip</button>
                        </div>
                      </div>
                    </div>
                  </div>

                  <div class="fg-pane-card" style="padding:8px;">
                    <div class="fg-preview-toolbar">
                      <span class="mono" style="font-size:11px;color:var(--fg-muted);">PREVIEW</span>
                      <div class="fg-preview-widths" id="fg-preview-widths">
                        <button type="button" class="fg-preview-width-btn active" data-preview-width="100%">Desktop</button>
                        <button type="button" class="fg-preview-width-btn" data-preview-width="768px">Tablet</button>
                        <button type="button" class="fg-preview-width-btn" data-preview-width="390px">Mobile</button>
                      </div>
                    </div>
                    <div class="fg-preview-stage">
                      <iframe id="fg-app-iframe" title="Sandbox App Preview" style="width:100%;height:100%;border:1px solid var(--fg-border);border-radius:8px;" sandbox="allow-scripts allow-forms"></iframe>
                    </div>
                    <div id="fg-v4-studio-mount" style="margin-top:8px;"></div>
                    <div id="fg-v4-cad-pane" style="display:none;margin-top:8px;"></div>
                    <div id="fg-v4-motion-pane" style="display:none;margin-top:8px;"></div>
                  </div>
                </div>
              </div>
            </section>

            <!-- 3. GALLERY VIEW -->
            <section id="view-gallery" class="fg-view">
              <div class="fg-page-locked">
                <div class="fg-subbar">
                  <strong style="font-size:14px;">Gallery</strong>
                  <div class="fg-subtabs" data-subtab-group="gallery">
                    <button class="fg-subtab active" data-subtab="gal-browse">Library</button>
                    <button class="fg-subtab" data-subtab="gal-img">Image</button>
                    <button class="fg-subtab" data-subtab="gal-vid">Video</button>
                  </div>
                  <div style="display:flex;gap:6px;align-items:center;">
                    <button id="fg-btn-open-mago" class="fg-pill primary" type="button" title="Launch Full-Takeover Mago ComfyUI Film/Series Studio (AGPL-3.0)" style="padding:5px 10px;font-size:12px;">Mago Film Studio</button>
                    <input id="fg-media-search" class="fg-input" placeholder="Filter..." style="width:150px;padding:5px 9px;font-size:12px;" />
                    <select id="fg-media-type" class="fg-select" style="font-size:11.5px;">
                      <option value="all">All</option>
                      <option value="image">Images</option>
                      <option value="video">Videos</option>
                    </select>
                    <label style="font-size:11.5px;display:inline-flex;align-items:center;gap:4px;cursor:pointer;">
                      <input id="fg-media-fav-filter" type="checkbox" /> Favorites
                    </label>
                  </div>
                </div>

                <div class="fg-subpanel active" data-subpanel="gal-browse" data-subpanel-group="gallery">
                  <div id="fg-v4-audio-overview-mount" style="margin-bottom:10px;"></div>
                  <div id="fg-media-grid" class="fg-grid-3 fg-scroll-pane"></div>
                </div>

                <div class="fg-subpanel" data-subpanel="gal-img" data-subpanel-group="gallery">
                  <div class="fg-pane-card" style="max-width:760px;">
                    <h3 style="margin:0;">Image</h3>
                    <textarea id="fg-img-prompt" class="fg-textarea" rows="3" placeholder="Describe an image..."></textarea>
                    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
                      <select id="fg-img-aspect" class="fg-select">
                        <option value="1:1">1:1</option>
                        <option value="16:9" selected>16:9</option>
                        <option value="9:16">9:16</option>
                      </select>
                      <input id="fg-img-steps" type="number" class="fg-input" value="4" min="1" max="30" style="width:82px;" title="Steps" />
                      <input id="fg-img-seed" type="number" class="fg-input" placeholder="Seed" style="width:120px;" />
                      <button id="fg-btn-gen-img" class="fg-pill primary">Generate</button>
                    </div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="gal-vid" data-subpanel-group="gallery">
                  <div class="fg-pane-card" style="max-width:760px;">
                    <h3 style="margin:0;">Video</h3>
                    <textarea id="fg-vid-prompt" class="fg-textarea" rows="3" placeholder="Describe a video..."></textarea>
                    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
                      <select id="fg-vid-dur" class="fg-select">
                        <option value="3">3s</option>
                        <option value="5" selected>5s</option>
                      </select>
                      <input id="fg-vid-ref" class="fg-input" placeholder="Reference image ID" style="flex:1;min-width:160px;" />
                      <button id="fg-btn-gen-vid" class="fg-pill primary">Generate</button>
                    </div>
                  </div>
                </div>
              </div>
            </section>

            <!-- 4. AGENTS VIEW -->
            <section id="view-agents" class="fg-view">
              <div class="fg-page-locked">
                <div class="fg-subbar">
                  <div style="display:flex;align-items:center;gap:10px;">
                    <strong style="font-size:14px;">Agents</strong>
                    <span class="fg-pill" id="fg-swarm-active-pill" style="padding:2px 9px;font-size:11px;color:var(--fg-muted);">0 Active</span>
                  </div>
                  <div class="fg-subtabs" data-subtab-group="agents">
                    <button class="fg-subtab active" data-subtab="ag-overview">Overview</button>
                    <button class="fg-subtab" data-subtab="ag-spawn">Spawn</button>
                    <button class="fg-subtab" data-subtab="ag-patches">Patches</button>
                  </div>
                  <div class="fg-tps-wrap">
                    <svg id="fg-swarm-tps-sparkline" class="fg-tps-sparkline" width="76" height="22" viewBox="0 0 76 22" aria-hidden="true"></svg>
                    <div class="mono" style="font-size:12px;color:var(--fg-muted);" id="fg-swarm-tps-readout">24.0 tok/s • 0 tok</div>
                  </div>
                </div>

                <!-- Subtab 1: Overview (3D Frog Rooms + Focused Inspector + Collapsible Roster/Logs) -->
                <div class="fg-subpanel active" data-subpanel="ag-overview" data-subpanel-group="agents">
                  <div class="fg-agent-overview-col">
                    <div id="fg-approval-banner" style="display:none;flex-shrink:0;"></div>
                    <div class="fg-agent-rooms-wrap">
                      <div class="fg-agent-rooms-stage">
                        <canvas id="fg-agent-rooms-canvas" class="fg-agent-rooms-canvas"></canvas>
                        <div class="fg-agent-rooms-controls">
                          <button type="button" class="fg-pill active" id="fg-btn-rooms-iso">3/4 View</button>
                          <button type="button" class="fg-pill" id="fg-btn-rooms-top">Top</button>
                          <button type="button" class="fg-pill" id="fg-btn-rooms-zoom-out" title="Zoom out">−</button>
                          <button type="button" class="fg-pill" id="fg-btn-rooms-zoom-in" title="Zoom in">+</button>
                          <button type="button" class="fg-pill" id="fg-btn-rooms-reset">Fit All</button>
                        </div>
                        <div id="fg-agent-rooms-hud" class="fg-agent-rooms-hud mono">Loading pods · Drag orbit · Scroll zoom · Click room</div>
                      </div>
                      <aside id="fg-agent-rooms-inspector" class="fg-pane-card fg-agent-rooms-inspector">
                        <strong style="font-size:12.5px;">Worker Pod Inspector</strong>
                        <p style="margin:0;font-size:12px;color:var(--fg-muted);line-height:1.45;">
                          Click any frog room to inspect what it is working on, stream its logs, or steer it.
                        </p>
                      </aside>
                    </div>
                    <div class="fg-agent-rooms-drawer-bar">
                      <span class="mono" style="font-size:11px;color:var(--fg-muted);">ROSTER &amp; LIVE LOGS</span>
                      <button type="button" id="fg-btn-toggle-agent-drawer" class="fg-pill ghost" style="padding:2px 9px;font-size:11px;">Hide Drawer</button>
                    </div>
                    <div id="fg-agent-rooms-bottom" class="fg-agent-rooms-bottom fg-split-even">
                      <div class="fg-pane-card" style="min-height:0;">
                        <div style="display:flex;justify-content:space-between;align-items:center;">
                          <strong style="font-size:12.5px;">Active Roster</strong>
                        </div>
                        <div id="fg-agent-list" class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:8px;"></div>
                      </div>

                      <div class="fg-pane-card" style="min-height:0;">
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                          <strong style="font-size:12.5px;">Logs</strong>
                          <div style="display:flex;gap:6px;">
                            <select id="fg-log-filter" class="fg-select" style="font-size:11px;padding:3px 7px;">
                              <option value="all">All Agents</option>
                            </select>
                            <button id="fg-btn-clear-logs" class="fg-pill" style="padding:3px 8px;font-size:11px;">Clear</button>
                          </div>
                        </div>
                        <pre id="fg-agent-terminal" class="mono fg-scroll-pane" style="margin:0;padding:10px;background:var(--fg-surface-low);border:1px solid var(--fg-border);border-radius:8px;font-size:11.5px;color:var(--fg-text);white-space:pre-wrap;">Waiting for logs...</pre>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- Subtab 2: Spawn -->
                <div class="fg-subpanel" data-subpanel="ag-spawn" data-subpanel-group="agents">
                  <div class="fg-pane-card" style="max-width:960px;">
                    <h3 style="margin:0;">Spawn Agent</h3>
                    <div style="display:flex;gap:8px;flex-wrap:wrap;" id="fg-preset-chips"></div>
                    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:6px;">
                      <select id="fg-spawn-role" class="fg-select">
                        <option value="clone">Clone (L0)</option>
                        <option value="researcher">Researcher (L0)</option>
                        <option value="image">Image (L1)</option>
                        <option value="video">Video (L1)</option>
                        <option value="voice">Voice (L1)</option>
                        <option value="notebook">Notebook (L1)</option>
                        <option value="coder">Coder (L2)</option>
                        <option value="browser">Browser (L2/L3)</option>
                        <option value="sysop">SysOp (L3)</option>
                        <option value="self_code">Self-Code (L4)</option>
                      </select>
                      <select id="fg-spawn-model" class="fg-select" aria-label="Agent Model">
                        <option value="">Default Model</option>
                        <option value="qwen4-35b-a3b">Qwen4-35B</option>
                        <option value="auto-router">Auto Router</option>
                      </select>
                      <input id="fg-spawn-name" class="fg-input" placeholder="Name" style="width:150px;" />
                      <input id="fg-spawn-obj" class="fg-input" placeholder="Objective..." style="flex:1;min-width:220px;" />
                      <input id="fg-spawn-prio" type="number" class="fg-input" value="5" min="1" max="10" style="width:64px;" title="Priority" />
                      <select id="fg-spawn-retain" class="fg-select" title="Standby retention">
                        <option value="ephemeral">Auto-Despawn when Done</option>
                        <option value="project">Keep on Standby (Project)</option>
                        <option value="chat">Keep on Standby (This Chat)</option>
                      </select>
                      <button id="fg-btn-spawn" class="fg-pill primary">Spawn</button>
                      <button id="fg-btn-debate" class="fg-pill">Debate</button>
                    </div>
                  </div>
                </div>

                <!-- Subtab 3: Patches -->
                <div class="fg-subpanel" data-subpanel="ag-patches" data-subpanel-group="agents">
                  <div class="fg-pane-card" style="flex:1;">
                    <h3 style="margin:0;">Patches</h3>
                    <div id="fg-patches-list" class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:10px;"></div>
                  </div>
                </div>
              </div>
            </section>

            <!-- 5. KNOWLEDGE VIEW -->
            <section id="view-knowledge" class="fg-view">
              <div class="fg-page-locked">
                <div class="fg-subbar">
                  <strong style="font-size:14px;">Knowledge</strong>
                  <div class="fg-subtabs" data-subtab-group="knowledge">
                    <button class="fg-subtab active" data-subtab="know-sources">Sources</button>
                    <button class="fg-subtab" data-subtab="know-search">Search</button>
                    <button class="fg-subtab" data-subtab="know-memory">Memory</button>
                    <button class="fg-subtab" data-subtab="know-world3d">World 3D</button>
                  </div>
                </div>

                <div class="fg-subpanel active" data-subpanel="know-sources" data-subpanel-group="knowledge">
                  <div class="fg-pane-card" style="flex:1;">
                    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
                      <input id="fg-know-file" type="file" class="fg-input" style="max-width:250px;" />
                      <select id="fg-know-scope" class="fg-select">
                        <option value="global">Global</option>
                        <option value="conversation">Current Chat</option>
                      </select>
                      <button id="fg-btn-upload-know" class="fg-pill primary">Upload</button>
                      <input id="fg-know-url" class="fg-input" placeholder="URL (https://...)" style="flex:1;min-width:180px;" />
                      <button id="fg-btn-ingest-url" class="fg-pill">Ingest</button>
                    </div>
                    <div id="fg-know-docs-list" class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:8px;"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="know-search" data-subpanel-group="knowledge">
                  <div class="fg-pane-card" style="flex:1;">
                    <div style="display:flex;gap:8px;">
                      <input id="fg-know-search-input" class="fg-input" placeholder="Search index..." style="flex:1;" />
                      <button id="fg-btn-know-search" class="fg-pill primary">Search</button>
                    </div>
                    <div id="fg-know-search-results" class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:8px;"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="know-memory" data-subpanel-group="knowledge">
                  <div class="fg-pane-card" style="flex:1;">
                    <div style="display:flex;gap:8px;flex-wrap:wrap;">
                      <input id="fg-mem-input" class="fg-input" placeholder="Add memory..." style="flex:1;min-width:200px;" />
                      <select id="fg-mem-category" class="fg-select" title="Category">
                        <option value="preference">Preference</option>
                        <option value="profile">Profile</option>
                        <option value="project">Project</option>
                      </select>
                      <button id="fg-btn-add-mem" class="fg-pill primary">Save</button>
                      <button id="fg-btn-cancel-mem" class="fg-pill" style="display:none;">Cancel</button>
                    </div>
                    <div style="display:flex;gap:8px;align-items:center;justify-content:space-between;flex-wrap:wrap;">
                      <div class="fg-filter-pills" id="fg-mem-filter-pills">
                        <button type="button" class="fg-filter-pill active" data-mem-cat="all">All</button>
                        <button type="button" class="fg-filter-pill" data-mem-cat="pinned">Pinned</button>
                        <button type="button" class="fg-filter-pill" data-mem-cat="profile">Profile</button>
                        <button type="button" class="fg-filter-pill" data-mem-cat="preference">Preference</button>
                        <button type="button" class="fg-filter-pill" data-mem-cat="project">Project</button>
                      </div>
                      <input id="fg-mem-search" class="fg-input" placeholder="Search..." style="width:190px;padding:4px 9px;font-size:12px;" />
                    </div>
                    <div id="fg-mem-list" class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:8px;"></div>
                  </div>
                </div>
              
                <div id="subpanel-know-world3d" class="fg-subpanel" data-subpanel="know-world3d" data-subpanel-group="knowledge">
                  <div class="fg-world3d-shell">
                    <div class="fg-world3d-toolbar">
                      <input id="fg-w3d-search" class="fg-input" placeholder="Filter World Model nodes..." style="max-width:220px;padding:4px 9px;font-size:12px;" />
                      <div id="fg-w3d-kind-chips" class="fg-w3d-chips">
                        <button class="fg-w3d-chip active" data-w3d-kind="">All</button>
                        <button class="fg-w3d-chip" data-w3d-kind="project">Projects</button>
                        <button class="fg-w3d-chip" data-w3d-kind="concept">Concepts</button>
                        <button class="fg-w3d-chip" data-w3d-kind="goal">Goals</button>
                        <button class="fg-w3d-chip" data-w3d-kind="preference">Prefs</button>
                        <button class="fg-w3d-chip" data-w3d-kind="tool">Tools</button>
                        <button class="fg-w3d-chip" data-w3d-kind="artifact">Artifacts</button>
                      </div>
                      <div style="margin-left:auto;display:flex;gap:6px;flex-wrap:wrap;">
                        <button id="fg-w3d-orbit" class="fg-pill ghost" type="button" style="padding:3px 8px;font-size:11px;">Orbit</button>
                        <button id="fg-w3d-reset" class="fg-pill ghost" type="button" style="padding:3px 8px;font-size:11px;">Reset</button>
                        <button id="fg-w3d-reflect" class="fg-pill" type="button" style="padding:3px 8px;font-size:11px;">Reflect</button>
                        <button id="fg-w3d-add-btn" class="fg-pill primary" type="button" style="padding:3px 8px;font-size:11px;">+ Node</button>
                      </div>
                    </div>
                    <div class="fg-world3d-stage-wrap">
                      <div class="fg-world3d-stage">
                        <canvas id="fg-world3d-canvas" class="fg-world3d-canvas"></canvas>
                        <div id="fg-world3d-hud" class="fg-world3d-hud mono">Drag to orbit · Scroll to zoom · Click node to inspect</div>
                      </div>
                      <aside id="fg-world3d-inspector" class="fg-world3d-inspector">
                        <div class="fg-w3d-insp-head">
                          <strong id="fg-w3d-insp-title">Personal World Model</strong>
                          <span id="fg-w3d-insp-kind" class="fg-w3d-kind-badge mono">3D GRAPH</span>
                        </div>
                        <p id="fg-w3d-insp-summary" style="font-size:12px;color:var(--fg-muted);margin:6px 0 10px;">Select any node in 3D space to inspect relations, confidence, revision history, and open loops.</p>
                        <div id="fg-w3d-insp-meta" class="fg-w3d-insp-meta mono"></div>
                        <div id="fg-w3d-insp-relations" class="fg-w3d-insp-list"></div>
                        <div id="fg-w3d-insp-loops" class="fg-w3d-insp-list"></div>
                      </aside>
                    </div>
                  </div>
                </div>
</div>
            </section>

            <!-- 6. LAB VIEW -->
            <section id="view-lab" class="fg-view">
              <div class="fg-page-locked">
                <div class="fg-subbar">
                  <strong style="font-size:14px;">Lab</strong>
                  <div class="fg-subtabs" data-subtab-group="lab">
                    <button class="fg-subtab active" data-subtab="lab-research">Research</button>
                    <button class="fg-subtab" data-subtab="lab-explore">Explore</button>
                    <button class="fg-subtab" data-subtab="lab-debate">Debate</button>
                    <button class="fg-subtab" data-subtab="lab-browser">Web Extract</button>
                    <button class="fg-subtab" data-subtab="lab-notebook">Notebook</button>
                    <button class="fg-subtab" data-subtab="lab-workflows">Workflows</button>
                    <button class="fg-subtab" data-subtab="lab-prompts">Personas</button>
                    <button class="fg-subtab" data-subtab="lab-exp">Tuning</button>
                    <button class="fg-subtab" data-subtab="lab-overnight">Do Later</button>
                  </div>
                </div>

                <div class="fg-subpanel active" data-subpanel="lab-research" data-subpanel-group="lab">
                  <div class="fg-pane-card" id="fg-lab-research-card" style="flex:1;">
                    <div class="fg-lab-idea-hero">
                      <input id="fg-lab-research-q" class="fg-lab-idea-input" placeholder="Type any topic you want Frogger to research..." />
                      <button id="fg-btn-lab-research" class="fg-pill primary" type="button">Research Now</button>
                      <button id="fg-btn-lab-research-later" class="fg-pill" type="button" title="Save to your Do Later queue">Research Later</button>
                    </div>
                    <details class="fg-lab-adv">
                      <summary>Options (Depth &amp; Outline Preview)</summary>
                      <div class="fg-lab-adv-body">
                        <select id="fg-lab-research-depth" class="fg-select" aria-label="Research depth">
                          <option value="quick">Quick Brief</option>
                          <option value="deep" selected>Deep Synthesis</option>
                        </select>
                        <button id="fg-btn-lab-research-plan" class="fg-pill" type="button">Preview Sub-Questions</button>
                      </div>
                    </details>
                    <div id="fg-lab-qs-lab-research" class="fg-lab-quickstart"></div>
                    <div id="fg-lab-research-plan"></div>
                    <div id="fg-lab-research-out" class="fg-scroll-pane"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="lab-explore" data-subpanel-group="lab">
                  <div class="fg-pane-card" id="fg-lab-explore-card" style="flex:1;">
                    <div class="fg-lab-idea-hero">
                      <input id="fg-explore-topic" class="fg-lab-idea-input" placeholder="Type a concept, world, or system to map..." />
                      <button id="fg-btn-explore-world" class="fg-pill primary" type="button">Explore</button>
                      <button id="fg-btn-explore-canvas" class="fg-pill" style="display:none;" type="button">Canvas</button>
                    </div>
                    <div id="fg-lab-qs-lab-explore" class="fg-lab-quickstart"></div>
                    <div id="fg-explore-breadcrumbs" class="fg-lab-breadcrumb"></div>
                    <div id="fg-explore-output" class="fg-scroll-pane"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="lab-debate" data-subpanel-group="lab">
                  <div class="fg-pane-card" id="fg-lab-debate-card" style="flex:1;">
                    <div class="fg-lab-idea-hero">
                      <input id="fg-lab-debate-topic" class="fg-lab-idea-input" placeholder="Type any question, idea, or trade-off to debate..." />
                      <button id="fg-btn-lab-debate" class="fg-pill primary" type="button">Start Debate</button>
                    </div>
                    <details class="fg-lab-adv">
                      <summary>Matchup Settings (Sides &amp; Rounds)</summary>
                      <div class="fg-lab-adv-body">
                        <select id="fg-lab-debate-stances" class="fg-select" aria-label="Debate stances">
                          <option value="Architect|Red-Team Critic">Architect vs. Red-Team</option>
                          <option value="Optimist|Skeptic">Optimist vs. Skeptic</option>
                          <option value="Pragmatist|Visionary">Pragmatist vs. Visionary</option>
                        </select>
                        <select id="fg-lab-debate-rounds" class="fg-select" aria-label="Debate rounds">
                          <option value="1">1 Round</option>
                          <option value="2" selected>2 Rounds</option>
                          <option value="3">3 Rounds</option>
                        </select>
                      </div>
                    </details>
                    <div id="fg-lab-qs-lab-debate" class="fg-lab-quickstart"></div>
                    <div id="fg-lab-debate-out" class="fg-scroll-pane" style="font-size:12.5px;"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="lab-browser" data-subpanel-group="lab">
                  <div class="fg-pane-card" id="fg-lab-browser-card" style="flex:1;max-width:860px;">
                    <div class="fg-lab-idea-hero">
                      <input id="fg-lab-browser-url" class="fg-lab-idea-input" style="max-width:280px;" placeholder="Paste URL (https://...)" />
                      <input id="fg-lab-browser-task" class="fg-lab-idea-input" placeholder="What do you want extracted from that page?" />
                      <button id="fg-btn-lab-browser-inline" class="fg-pill primary" type="button">Extract</button>
                    </div>
                    <details class="fg-lab-adv">
                      <summary>Options &amp; Approval Policy (<span id="fg-browser-policy-badge">Local-Only</span>)</summary>
                      <div class="fg-lab-adv-body">
                        <button id="fg-btn-lab-browser" class="fg-pill" type="button" title="Run via Swarm with approval gate">Run via Swarm Agent</button>
                      </div>
                    </details>
                    <div id="fg-lab-qs-lab-browser" class="fg-lab-quickstart"></div>
                    <div id="fg-v4-browser-takeover-mount" style="margin-top:8px;"></div>
                    <div id="fg-lab-browser-out" class="fg-scroll-pane"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="lab-notebook" data-subpanel-group="lab">
                  <div class="fg-pane-card" id="fg-lab-nb-card" style="flex:1;">
                    <div class="fg-lab-idea-hero">
                      <input id="fg-nb-idea-input" class="fg-lab-idea-input" placeholder="Describe a Python calculation, music pattern, or simulation to generate &amp; run..." />
                      <button id="fg-btn-nb-idea-run" class="fg-pill primary" type="button">Generate &amp; Run</button>
                      <button id="fg-btn-run-all-cells" class="fg-pill" type="button">Run Cells</button>
                    </div>
                    <details class="fg-lab-adv">
                      <summary>Notebook Controls · Kernel: <span id="fg-nb-status" class="mono">Idle</span></summary>
                      <div class="fg-lab-adv-body">
                        <button id="fg-btn-add-cell" class="fg-pill" type="button">+ Cell</button>
                        <button id="fg-btn-clear-outputs" class="fg-pill" type="button">Clear Outputs</button>
                        <button id="fg-btn-export-nb" class="fg-pill" type="button">Export .py</button>
                        <button id="fg-btn-reset-kernel" class="fg-pill" type="button">Restart Kernel</button>
                      </div>
                    </details>
                    <div id="fg-lab-qs-lab-notebook" class="fg-lab-quickstart"></div>
                    <div id="fg-nb-cells" class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:10px;"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="lab-workflows" data-subpanel-group="lab">
                  <div class="fg-pane-card" id="fg-lab-wf-card" style="flex:1;display:flex;flex-direction:column;gap:10px;">
                    <div class="fg-lab-idea-hero">
                      <input id="fg-wf-idea-input" class="fg-lab-idea-input" placeholder="Describe a multi-step goal in one sentence (e.g. Research LoRa antennas then build a checklist)..." />
                      <button id="fg-btn-wf-idea-run" class="fg-pill primary" type="button">Build &amp; Run Flow</button>
                    </div>
                    <div id="fg-lab-qs-lab-workflows" class="fg-lab-quickstart"></div>
                    <div id="fg-wf-run-output" class="fg-wf-run-output" style="display:none;"></div>
                    <details class="fg-lab-adv">
                      <summary>Manual Step Builder &amp; Custom Shell Tools</summary>
                      <div class="fg-split-even" style="margin-top:8px;">
                        <div class="fg-pane-card">
                          <div style="display:flex;gap:6px;flex-wrap:wrap;">
                            <input id="fg-wf-name" class="fg-input" placeholder="Workflow name" style="flex:1;min-width:130px;" />
                            <select id="fg-wf-trig" class="fg-select" aria-label="Trigger type">
                              <option value="manual">Manual</option>
                              <option value="interval">Interval</option>
                              <option value="keyword">On Keyword</option>
                            </select>
                            <button id="fg-btn-add-wf-step" class="fg-pill" type="button">+ Step</button>
                            <button id="fg-btn-save-wf" class="fg-pill primary" type="button">Save</button>
                          </div>
                          <div id="fg-wf-steps-builder" style="display:flex;flex-direction:column;gap:6px;margin-top:6px;">
                            <div class="fg-wf-step-row">
                              <select class="fg-select fg-wf-step-role" style="width:110px;">
                                <option value="clone">Clone</option>
                                <option value="researcher">Researcher</option>
                                <option value="coder">Coder</option>
                                <option value="notebook">Notebook</option>
                                <option value="browser">Browser</option>
                              </select>
                              <input id="fg-wf-obj" class="fg-input fg-wf-step-obj" placeholder="Step 1 objective (use {{prev.output}} in later steps)..." style="flex:1;" />
                            </div>
                          </div>
                        </div>
                        <div class="fg-pane-card">
                          <div style="display:flex;gap:6px;flex-wrap:wrap;">
                            <input id="fg-tool-name" class="fg-input" placeholder="Tool name (e.g. search_logs)" style="width:160px;" />
                            <input id="fg-tool-desc" class="fg-input" placeholder="What this tool does" style="flex:1;" />
                          </div>
                          <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:6px;">
                            <input id="fg-tool-cmd" class="fg-input mono" placeholder='Command template (e.g. grep -rn "{{query}}" .)' style="flex:1;" />
                            <label style="display:inline-flex;align-items:center;gap:4px;font-size:11.5px;color:var(--fg-muted);cursor:pointer;">
                              <input id="fg-tool-approval" type="checkbox" checked /> Approval
                            </label>
                            <button id="fg-btn-save-tool" class="fg-pill primary" type="button">Save</button>
                          </div>
                          <div id="fg-tools-list" class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:6px;margin-top:8px;"></div>
                        </div>
                      </div>
                    </details>
                    <div id="fg-wf-list" class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:6px;"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="lab-prompts" data-subpanel-group="lab">
                  <div class="fg-pane-card" id="fg-lab-prompts-card" style="flex:1;">
                    <div class="fg-lab-idea-hero">
                      <input id="fg-prm-name" class="fg-lab-idea-input" style="max-width:220px;" placeholder="Persona name..." />
                      <input id="fg-prm-text" class="fg-lab-idea-input" placeholder="Describe how Froggy should think and speak..." />
                      <button id="fg-btn-save-prm" class="fg-pill primary" type="button">Save Persona</button>
                    </div>
                    <details class="fg-lab-adv">
                      <summary>Tone &amp; Thinking Presets for New Persona</summary>
                      <div class="fg-lab-adv-body">
                        <select id="fg-prm-temp" class="fg-select" aria-label="Persona temperature">
                          <option value="0.2">0.2 Precise</option>
                          <option value="0.7" selected>0.7 Balanced</option>
                          <option value="1.1">1.1 Creative</option>
                        </select>
                        <select id="fg-prm-think" class="fg-select" aria-label="Persona reasoning">
                          <option value="standard">Standard</option>
                          <option value="think">Think</option>
                          <option value="think_hard">Think Hard</option>
                        </select>
                      </div>
                    </details>
                    <div id="fg-lab-qs-lab-prompts" class="fg-lab-quickstart"></div>
                    <div id="fg-prm-list" class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:6px;"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="lab-exp" data-subpanel-group="lab">
                  <div class="fg-pane-card" id="fg-lab-exp-card" style="max-width:860px;">
                    <div id="fg-lab-qs-lab-exp" class="fg-lab-quickstart"></div>
                    <div class="fg-tuning-grid">
                      <div class="fg-tuning-card">
                        <div class="fg-tuning-card-head">
                          <strong>Creativity</strong>
                          <span id="fg-tuning-temp-val" class="fg-scope-chip mono">0.7</span>
                        </div>
                        <div class="fg-seg-group">
                          <button class="fg-seg-btn" type="button" data-temp-preset="0.2">Precise</button>
                          <button class="fg-seg-btn active" type="button" data-temp-preset="0.7">Balanced</button>
                          <button class="fg-seg-btn" type="button" data-temp-preset="1.1">Creative</button>
                        </div>
                      </div>
                      <div class="fg-tuning-card">
                        <div class="fg-tuning-card-head">
                          <strong>Thinking Depth</strong>
                          <span id="fg-tuning-think-val" class="fg-scope-chip mono">standard</span>
                        </div>
                        <div class="fg-seg-group">
                          <button class="fg-seg-btn active" type="button" data-think-preset="standard">Standard</button>
                          <button class="fg-seg-btn" type="button" data-think-preset="think">Think</button>
                          <button class="fg-seg-btn" type="button" id="fg-btn-lab-thinkhard" data-think-preset="think_hard">Deep</button>
                        </div>
                      </div>
                      <div class="fg-tuning-card">
                        <div class="fg-tuning-card-head">
                          <strong>MTP Speed Boost</strong>
                          <span id="fg-tuning-mtp-val" class="fg-scope-chip mono">OFF</span>
                        </div>
                        <div>
                          <button id="fg-btn-lab-mtp" class="fg-pill" type="button">Toggle MTP</button>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              
                <div class="fg-subpanel" data-subpanel="lab-overnight" data-subpanel-group="lab">
                  <div class="fg-pane-card" style="flex:1;display:flex;flex-direction:column;gap:10px;">
                    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
                      <span id="fg-overnight-status-line" class="mono" style="font-size:11px;color:var(--fg-muted);">Idle · You choose when tasks run</span>
                      <button id="fg-btn-overnight-refresh" class="fg-pill ghost" type="button" style="padding:3px 9px;font-size:11px;">Refresh</button>
                    </div>
                    <div class="fg-lab-idea-hero">
                      <input id="fg-ov-prompt" class="fg-lab-idea-input" placeholder="Type any research or creative task — then choose Run Now or Save for Later..." />
                      <button id="fg-btn-ov-run-now" class="fg-pill" type="button">Run Now</button>
                      <button id="fg-btn-ov-enqueue" class="fg-pill primary" type="button">Save for Later</button>
                    </div>
                    <details class="fg-lab-adv">
                      <summary>Schedule Options (Task Type, Window &amp; Custom Title)</summary>
                      <div class="fg-lab-adv-body">
                        <select id="fg-ov-kind" class="fg-select">
                          <option value="research_later">Research Later</option>
                          <option value="video_storyboard">Video Storyboard</option>
                          <option value="world_reflection">World Reflection</option>
                        </select>
                        <select id="fg-ov-priority" class="fg-select">
                          <option value="research_later" selected>When Away / Later</option>
                          <option value="overnight">Overnight Window</option>
                          <option value="normal">Normal Queue</option>
                          <option value="urgent">High Priority</option>
                        </select>
                        <input id="fg-ov-title" class="fg-input" placeholder="Optional short title..." style="flex:1;min-width:180px;" />
                      </div>
                    </details>
                    <div id="fg-lab-qs-lab-overnight" class="fg-lab-quickstart"></div>
                    <div id="fg-overnight-jobs-list" class="fg-scroll-pane fg-overnight-list"></div>
                  </div>
                </div>
              </div>
            </section>

            <!-- 7. SETTINGS VIEW -->
            <section id="view-system" class="fg-view">
              <div class="fg-page-locked">
                <div class="fg-sys-locked">
                  <aside class="fg-sys-sidebar">
                    <div class="fg-card" style="display:flex;flex-direction:column;gap:4px;padding:10px;" data-subtab-group="system">
                      <div class="mono" style="font-size:10.5px;color:var(--fg-muted);margin-bottom:4px;padding:0 6px;">SETTINGS</div>
                      <button class="fg-sys-nav-btn active" data-subtab="sys-hw">Hardware</button>
                      <button class="fg-sys-nav-btn" data-subtab="sys-prompt">System Prompt</button>
                      <button class="fg-sys-nav-btn" data-subtab="sys-themes">Appearance</button>
                      <button class="fg-sys-nav-btn" data-subtab="sys-power">Voice &amp; Audio</button>
                      <button class="fg-sys-nav-btn" data-subtab="sys-lan">Computer &amp; Wi-Fi</button>
                      <button class="fg-sys-nav-btn" data-subtab="sys-cloud">Cloud</button>
                      <button class="fg-sys-nav-btn" data-subtab="sys-backup">Backup</button>
                    </div>
                  </aside>

                  <div class="fg-sys-content">
                    <!-- Sys 1: Hardware & Models -->
                    <div class="fg-subpanel active" data-subpanel="sys-hw" data-subpanel-group="system">
                      <div class="fg-grid-3" id="fg-hw-cards" style="flex-shrink:0;"></div>
                      <div class="fg-card fg-advisor-card" id="fg-model-advisor-card" style="flex-shrink:0;">
                        <div class="fg-advisor-head">
                          <div>
                            <h3 style="margin:0;">Host Model Advisor</h3>
                            <div id="fg-advisor-host-summary" class="mono fg-lease-meta">Analyzing CPU, GPU VRAM, and RAM headroom...</div>
                          </div>
                          <div class="fg-advisor-controls">
                            <select id="fg-advisor-profile" class="fg-select" style="width:auto;min-width:210px;padding:5px 10px;font-size:12px;">
                              <option value="auto">This Host (Auto)</option>
                              <option value="desktop_12gb_32gb">Desktop (12GB GPU + 32GB RAM)</option>
                              <option value="mobile_12gb">Phone (12GB Flagship Android)</option>
                              <option value="mobile_8gb">Phone (8GB Edge Mobile)</option>
                              <option value="apple_16gb">Mac (16GB Apple Silicon)</option>
                            </select>
                            <button id="fg-btn-advisor-rescan" class="fg-pill" type="button">Re-scan Host</button>
                          </div>
                        </div>
                        <div id="fg-advisor-picks" class="fg-advisor-grid"></div>
                        <div id="fg-advisor-pairing" class="fg-advisor-pairing" hidden></div>
                      </div>
                      <div class="fg-card fg-lease-card" id="fg-model-lease-card" style="flex-shrink:0;">
                        <div class="fg-lease-head">
                          <div>
                            <h3 style="margin:0;">Model Lease</h3>
                            <div id="fg-lease-meta" class="mono fg-lease-meta">No active model lease</div>
                          </div>
                          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                            <span id="fg-lease-badge" class="fg-lease-badge mono">IDLE</span>
                            <button id="fg-btn-release-lease" class="fg-pill" type="button">Release Lease</button>
                          </div>
                        </div>
                      </div>
                      <div class="fg-pane-card" id="fg-models-card" style="flex:1;">
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                          <h3 style="margin:0;">Models (Desktop, Mobile &amp; Edge)</h3>
                          <span class="mono" id="fg-models-platform-badge" style="font-size:11px;color:var(--fg-muted);">LOCAL RUNTIME</span>
                        </div>
                        <div class="fg-model-filter-bar" id="fg-models-filter-bar">
                          <button type="button" class="fg-mini-btn active" data-model-filter="all">All</button>
                          <button type="button" class="fg-mini-btn" data-model-filter="desktop">Desktop LLMs</button>
                          <button type="button" class="fg-mini-btn" data-model-filter="mobile">Mobile / Edge</button>
                          <button type="button" class="fg-mini-btn" data-model-filter="media">Image, Video &amp; Audio</button>
                        </div>
                        <div id="fg-models-list" class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:8px;"></div>
                        <div id="fg-v4-settings-mount" style="margin-top:12px;"></div>
                      </div>
                    </div>

                    <!-- Sys 1b: System Prompt -->
                    <div class="fg-subpanel" data-subpanel="sys-prompt" data-subpanel-group="system">
                      <div class="fg-pane-card fg-sys-prompt-card" id="fg-sys-prompt-card">
                        <div class="fg-sys-prompt-header">
                          <div class="fg-sys-prompt-title-row">
                            <h3 style="margin:0;">System Prompt</h3>
                            <span id="fg-system-prompt-status" class="fg-prompt-status-pill mono">Default</span>
                          </div>
                          <span id="fg-system-prompt-count" class="fg-prompt-char-count mono">0 chars</span>
                        </div>
                        <textarea
                          id="fg-system-prompt-input"
                          class="fg-textarea fg-sys-prompt-textarea"
                          rows="8"
                          spellcheck="true"
                          placeholder="System prompt..."
                        >${esc(DEFAULT_SYSTEM_PROMPT_FALLBACK)}</textarea>
                        <div class="fg-sys-prompt-footer">
                          <div id="fg-system-prompt-dirty" class="fg-prompt-dirty-hint" aria-live="polite">
                            <span>Unsaved changes</span>
                          </div>
                          <div class="fg-sys-prompt-actions">
                            <button id="fg-system-prompt-reset" type="button" class="fg-pill ghost">Reset</button>
                            <button id="fg-system-prompt-save" type="button" class="fg-pill primary">Save</button>
                          </div>
                        </div>
                      </div>
                    </div>

                    <!-- Sys 2: Appearance -->
                    <div class="fg-subpanel" data-subpanel="sys-themes" data-subpanel-group="system">
                      <div class="fg-pane-card" id="fg-sys-security-card" style="flex:1;">
                        <h3 style="margin:0;">Themes</h3>
                        <div class="fg-theme-grid" id="fg-sys-theme-grid">
                          ${FROGGER_THEMES.map((t) => `
                            <button class="fg-theme-card" data-pick-theme="${t.id}">
                              <div class="fg-theme-preview-bar">
                                <span style="background:${t.bg};"></span>
                                <span style="background:${t.card};"></span>
                                <span style="background:${t.accent};"></span>
                                <span style="background:${t.cyan};"></span>
                              </div>
                              <div style="display:flex;justify-content:space-between;align-items:center;">
                                <strong style="font-size:12.5px;">${t.name}</strong>
                                <span class="mono" style="font-size:10px;color:var(--fg-muted);">${t.mode.toUpperCase()}</span>
                              </div>
                            </button>`).join("")}
                        </div>
                        <select id="fg-set-theme" class="fg-select" style="display:none;" aria-hidden="true">
                          ${FROGGER_THEMES.map((t) => `<option value="${t.id}">${t.name}</option>`).join("")}
                        </select>
                        <div style="display:flex;gap:16px;align-items:center;flex-wrap:wrap;padding-top:8px;border-top:1px solid var(--fg-border);font-size:12.5px;">
                          <label class="fg-range-wrap">OLED:
                            <input id="fg-set-oled-brightness" type="range" class="fg-range" min="0" max="100" value="80" />
                            <span id="fg-oled-brightness-val" class="mono" style="min-width:34px;color:var(--fg-muted);">80%</span>
                          </label>
                          <label>Accent: <input id="fg-set-accent" type="color" value="#74C69D" /></label>
                          <label><input id="fg-set-contrast" type="checkbox" /> High Contrast</label>
                          <label><input id="fg-set-stillness" type="checkbox" /> Pure Stillness</label>
                          <label><input id="fg-set-safe" type="checkbox" /> Safe Filter</label>
                        </div>
                        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
                          <span class="mono" style="font-size:11px;color:var(--fg-muted);">Ctrl+Enter Send · Ctrl+K Palette · Ctrl+B Canvas · Ctrl+\ Sidebar</span>
                          <button id="fg-btn-ui-review" class="fg-pill" style="font-size:11.5px;">UI Review</button>
                        </div>
                      </div>
                    </div>

                    <!-- Sys 3: Voice & Audio -->
                    <div class="fg-subpanel" data-subpanel="sys-power" data-subpanel-group="system">
                      <div class="fg-pane-card" id="fg-sys-power-card" style="max-width:720px;flex:1;">
                        <h3 style="margin:0;">Voice &amp; Audio</h3>
                        <div class="fg-scroll-pane" style="display:flex;flex-direction:column;gap:12px;">
                          <div style="display:flex;flex-direction:column;gap:10px;font-size:12.5px;">
                            <div style="display:flex;justify-content:space-between;align-items:center;">
                              <span>Voice</span>
                              <select id="fg-sys-voice-select" class="fg-select">${voiceOpts}</select>
                            </div>
                            <div style="display:flex;justify-content:space-between;align-items:center;">
                              <span>Push-to-Talk</span>
                              <button id="fg-sys-ptt-btn" class="fg-pill">PTT: OFF</button>
                            </div>
                          </div>
                        </div>
                      </div>
                    </div>

                    <!-- Sys 3b: Computer Access & Wi-Fi -->
                    <div class="fg-subpanel" data-subpanel="sys-lan" data-subpanel-group="system">
                      <div class="fg-pane-card" id="fg-sys-computer-access-card" style="max-width:760px;margin-bottom:14px;">
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                          <h3 style="margin:0;">AI Computer Access</h3>
                          <span id="fg-ca-status-badge" class="fg-route-badge cloud">FULL ACCESS</span>
                        </div>
                        <p style="margin:0;font-size:12.5px;color:var(--fg-muted);">
                          Allow Frogger's chat, voice, swarm, and workflow agents to inspect, create, edit, delete files, and run shell commands anywhere on this computer.
                        </p>
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding-top:10px;border-top:1px solid var(--fg-border);font-size:12.5px;">
                          <span>Access Policy</span>
                          <select id="fg-computer-access-mode" class="fg-select" style="min-width:260px;">
                            <option value="full_auto">Full Autonomous Access (Read, Edit &amp; Shell)</option>
                            <option value="ask_writes">Approve Writes &amp; Shell Commands</option>
                            <option value="read_only">Read Only (No File Edits or Shell)</option>
                          </select>
                        </div>
                      </div>
                      <div class="fg-pane-card" id="fg-sys-lan-card" style="max-width:760px;">
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                          <h3 style="margin:0;">Wi-Fi &amp; Local Network Access</h3>
                          <span id="fg-lan-status-badge" class="fg-route-badge">LOCAL ONLY</span>
                        </div>
                        <p style="margin:0;font-size:12.5px;color:var(--fg-muted);">
                          Open Frogger normally on this PC, or turn on Wi-Fi access to connect from your phone, tablet, or another computer on the same network.
                        </p>
                        <div style="display:flex;flex-direction:column;gap:10px;font-size:12.5px;padding:10px 0;border-top:1px solid var(--fg-border);border-bottom:1px solid var(--fg-border);">
                          <label style="display:flex;justify-content:space-between;align-items:center;gap:12px;">
                            <span>Allow Wi-Fi / LAN Connections</span>
                            <input id="fg-lan-enabled" type="checkbox" />
                          </label>
                          <label style="display:flex;justify-content:space-between;align-items:center;gap:12px;">
                            <span>Require 6-Digit Pairing PIN for Remote Devices</span>
                            <input id="fg-lan-require-pin" type="checkbox" />
                          </label>
                        </div>
                        <div style="display:flex;flex-direction:column;gap:8px;">
                          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                            <span style="font-size:12px;color:var(--fg-muted);">Pairing PIN</span>
                            <div style="display:flex;align-items:center;gap:8px;">
                              <code id="fg-lan-pin" class="mono" style="font-size:15px;letter-spacing:0.2em;padding:4px 10px;background:var(--fg-surface-low);border:1px solid var(--fg-border);border-radius:6px;">------</code>
                              <button id="fg-btn-lan-regen-pin" type="button" class="fg-pill">New PIN</button>
                            </div>
                          </div>
                          <div style="font-size:12px;color:var(--fg-muted);">Connect from another device on Wi-Fi:</div>
                          <div id="fg-lan-urls" style="display:flex;flex-direction:column;gap:6px;"></div>
                        </div>
                      </div>
                    </div>

                    <!-- Sys 4: Cloud -->
                    <div class="fg-subpanel" data-subpanel="sys-cloud" data-subpanel-group="system">
                      <div class="fg-pane-card" id="fg-sys-cloud-card" style="max-width:820px;">
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                          <h3 style="margin:0;">Cloud</h3>
                          <span id="fg-sys-cloud-status" class="fg-route-badge">LOCAL</span>
                        </div>
                        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:8px;">
                          <label style="font-size:12px;">Mode
                            <select id="fg-cloud-mode" class="fg-select" style="width:100%;margin-top:4px;">
                              <option value="local_only">Local Only</option>
                              <option value="allow_cloud">Allow Cloud</option>
                            </select>
                          </label>
                          <label style="font-size:12px;">Provider
                            <select id="fg-cloud-provider" class="fg-select" style="width:100%;margin-top:4px;">
                              <option value="openai">OpenAI</option>
                              <option value="openrouter">OpenRouter</option>
                              <option value="google">Google Gemini</option>
                              <option value="anthropic">Anthropic</option>
                              <option value="custom">Custom</option>
                            </select>
                          </label>
                          <label style="font-size:12px;">Base URL
                            <input id="fg-cloud-url" class="fg-input" placeholder="https://api.openai.com/v1" style="width:100%;margin-top:4px;" />
                          </label>
                          <label style="font-size:12px;">Model
                            <input id="fg-cloud-model" class="fg-input" placeholder="gpt-4o-mini" style="width:100%;margin-top:4px;" />
                          </label>
                        </div>
                        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
                          <input id="fg-cloud-key" type="password" class="fg-input" placeholder="API Key" style="flex:1;min-width:220px;" />
                          <button id="fg-btn-save-cloud" class="fg-pill primary">Save</button>
                          <button id="fg-btn-clear-cloud" class="fg-pill danger">Reset</button>
                        </div>
                        <div style="padding-top:10px;border-top:1px solid var(--fg-border);display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
                          <span style="font-size:12px;color:var(--fg-muted);">Local HTTPS</span>
                          <a href="/ca.crt" class="fg-pill" style="text-decoration:none;">Install CA Cert</a>
                        </div>
                      </div>
                    </div>

                    <!-- Sys 5: Backup -->
                    <div class="fg-subpanel" data-subpanel="sys-backup" data-subpanel-group="system">
                      <div class="fg-pane-card" style="max-width:720px;">
                        <h3 style="margin:0;">Updates &amp; Backup</h3>
                        <div style="display:flex;gap:8px;flex-wrap:wrap;">
                          <button id="fg-btn-check-ota" class="fg-pill">Check Updates</button>
                          <button id="fg-btn-sys-apply-ota" class="fg-pill primary">Apply Update</button>
                          <a href="/api/v1/system/export" download="frogger-1-backup.json" class="fg-pill" style="text-decoration:none;">Export Backup</a>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </section>

            <!-- 8. HELP VIEW -->
            <section id="view-help" class="fg-view" aria-label="Help and User Guide">
              <div class="fg-page-locked">
                <div class="fg-subbar">
                  <div style="display:flex;align-items:center;gap:10px;">
                    <strong style="font-size:14px;">Help</strong>
                    <span id="fg-help-context-badge" class="fg-scope-chip mono" style="display:none;"></span>
                  </div>
                  <div class="fg-subtabs" data-subtab-group="help">
                    <button class="fg-subtab active" data-subtab="help-tour">Where Am I?</button>
                    <button class="fg-subtab" data-subtab="help-lab">Lab Tools (9)</button>
                    <button class="fg-subtab" data-subtab="help-system">Froggy, Access &amp; Wi-Fi</button>
                    <button class="fg-subtab" data-subtab="help-shortcuts">Shortcuts</button>
                  </div>
                  <div class="fg-help-search-wrap">
                    <input id="fg-help-search" class="fg-input" type="search" placeholder="I'm stuck with... (research, later, music, wi-fi, pin, frog)" />
                    <button id="fg-help-search-clear" class="fg-icon-btn" type="button" hidden aria-label="Clear search">✕</button>
                  </div>
                </div>

                <div id="fg-help-search-banner" class="fg-help-search-banner">
                  <span id="fg-help-search-count" class="mono" style="font-size:11px;color:var(--fg-muted);">Quick topics:</span>
                  <div id="fg-help-quick-chips" class="fg-help-quick-chips"></div>
                </div>
                <div id="fg-help-search-results" class="fg-scroll-pane fg-help-search-results" hidden></div>

                <div class="fg-subpanel active" data-subpanel="help-tour" data-subpanel-group="help">
                  <div class="fg-scroll-pane fg-help-scroll">
                    <div class="fg-pane-card fg-help-intro-card">
                      <h3 style="margin:0;">Quick Tour: Where Every Workspace Lives</h3>
                      <p class="fg-help-lead">Talk in Chat, build apps in Build, render media in Gallery, watch your 3D frog workers in Agents, ground facts in Knowledge, run deep specialists in Lab, and control permissions or Wi-Fi in Settings.</p>
                    </div>
                    <div id="fg-help-tour-grid" class="fg-help-tour-grid"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="help-lab" data-subpanel-group="help">
                  <div class="fg-help-lab-layout">
                    <aside id="fg-help-lab-toc" class="fg-help-lab-toc fg-card"></aside>
                    <div id="fg-help-lab-cards" class="fg-scroll-pane fg-help-lab-cards"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="help-system" data-subpanel-group="help">
                  <div class="fg-scroll-pane fg-help-scroll">
                    <div id="fg-help-system-grid" class="fg-help-system-grid"></div>
                  </div>
                </div>

                <div class="fg-subpanel" data-subpanel="help-shortcuts" data-subpanel-group="help">
                  <div class="fg-scroll-pane fg-help-scroll">
                    <div id="fg-help-shortcuts-grid" class="fg-grid-2"></div>
                  </div>
                </div>
              </div>
            </section>
          </div>
        </div>
      </div>

      <!-- Floating Command Palette (Ctrl/Cmd+K) -->
      <div id="fg-cmdk-backdrop" role="dialog" aria-modal="true" aria-label="Command Palette">
        <div id="fg-cmdk-modal">
          <div class="fg-cmdk-header">
            <div id="fg-cmdk-frog-slot"></div>
            <span class="mono" style="color:var(--fg-muted);font-size:12px;">⌘K</span>
            <input id="fg-cmdk-input" type="text" autocomplete="off" placeholder="Jump to view, action, theme, or chat..." />
            <span class="fg-cmdk-kbd mono">ESC</span>
          </div>
          <div id="fg-cmdk-list"></div>
        </div>
      </div>

      <!-- Media Gallery Lightbox Inspector -->
      <div id="fg-media-lightbox" role="dialog" aria-modal="true" aria-label="Media Inspector"></div>

      <!-- New Project Modal -->
      <div id="fg-project-modal-backdrop" class="fg-project-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="fg-project-modal-title">
        <div class="fg-project-modal">
          <div class="fg-project-modal-head">
            <strong id="fg-project-modal-title">New Project</strong>
            <button id="fg-project-modal-close" class="fg-icon-btn" type="button" aria-label="Close">✕</button>
          </div>
          <div class="fg-project-modal-body">
            <label class="fg-project-field">Name
              <input id="fg-proj-name" class="fg-input" placeholder="e.g. Firmware Refactor" maxlength="80" />
            </label>
            <label class="fg-project-field">Description
              <input id="fg-proj-desc" class="fg-input" placeholder="Optional short description..." maxlength="200" />
            </label>
            <label class="fg-project-field">System Instructions
              <textarea id="fg-proj-sysprompt" class="fg-textarea" rows="4" placeholder="Instructions applied to conversations in this project..."></textarea>
            </label>
          </div>
          <div class="fg-project-modal-foot">
            <button id="fg-proj-cancel" class="fg-pill ghost" type="button">Cancel</button>
            <button id="fg-proj-submit" class="fg-pill primary" type="button">Create Project</button>
          </div>
        </div>
      </div>
    `;

    this.bindUIEvents();
  }


  openUiPolishReview() {
    this.switchTab("chat");
    const panel = document.getElementById("fg-canvas-panel");
    if (panel) panel.classList.add("open");

    const reviewMd = `# UI Polish Review — Frogger BETA 0.1

## 1. Before → After Declutter Notes
- **Top Dock**: Removed redundant green live dot next to brand, renamed to clean **Frogger**, hid the idle voice waveform until a call is active, and grouped primary tabs cleanly on a single row.
- **Chat Workspace**: Moved secondary knobs (Temperature, Knowledge mode, MTP Speculative, System Prompt) behind a single **Options** disclosure so Chat opens calm and focused.
- **Composer & Messages**: Shortened chip labels (**Attach**, **Research**, **Regenerate**, **Continue**), hid the default \`100% LOCAL\` badge unless Cloud routing is active, and quieted message action rows until hover/focus.
- **Zero-Scroll Workspaces**: Converted **Build**, **Gallery**, **Agents**, **Knowledge**, **Lab**, and **System** into viewport-locked sub-tabbed workspaces with internal list scrolling only.
- **One-Click Themes**: Added 6 curated color themes (**Neon Pond**, **Midnight Moss**, **Cyber Amber**, **Arctic Slate**, **Synth Violet**, **Daylight Lily**) accessible from the top dock and System.

## 2. Navigation & Information Hierarchy
- **Primary Row**: \`Chat\` | \`Build\` \`Gallery\` | \`Agents\` \`Knowledge\` \`Lab\` \`System\`
- **Mental Model**: Talk (**Chat**) → Make (**Build** + **Gallery**) → Orchestrate (**Agents**) → Ground (**Knowledge**) → Experiment (**Lab**) → Configure (**System**).
- **Disclosure**: Dense hardware telemetry, OTA, CA cert install, and cloud keys live inside **System** sub-tabs instead of competing with Chat.

## 3. Frog Pose Catalog (Same SVG Style)
Live rendered states synced between WebApp & 256×128 Hardware OLED:

## 4. Removed / Hidden Slop Elements
- Constant green status dot next to top-left brand text
- Empty black waveform rectangle when no voice call is active
- Always-visible \`100% LOCAL\` pill when already in default offline mode
- Redundant \`IDLE\` mono label next to the Chat frog when idle
- Decorative neon glow shadows on non-active buttons and status dots
- Vertically stacked 8-card Lab wall and 5-card Agents wall (replaced by focused sub-tabs)

## 5. Known Residual UI Issues
- Mobile narrow viewports (< 900px) still fall back to vertical scrolling for multi-pane views (intentional for touch ergonomics).
- Physical SPI SSD1322 OLED contrast and Orange Pi 6 Plus touch scaling should be spot-checked on target hardware.`;

    const editor = document.getElementById("fg-canvas-editor");
    const mdPrev = document.getElementById("fg-canvas-md-preview");
    const iframe = document.getElementById("fg-canvas-preview");
    if (editor) {
      editor.value = reviewMd;
      editor.style.display = "none";
    }
    if (iframe) iframe.style.display = "none";
    if (mdPrev) {
      const poses = [
        ["Idle", "idle", "none"],
        ["Writing", "writing", "pen_paper"],
        ["Research", "researching", "lantern"],
        ["Explore", "exploring", "spaceship"],
        ["Build", "coding", "wrench"],
        ["Voice", "speaking", "headphones"],
        ["Alert", "approving", "shield"],
        ["Success", "success", "checkmark"],
      ];
      const catalogHtml = `<div class="fg-review-pose-bar">${poses
        .map(
          ([label, act, prop]) =>
            `<button type="button" class="fg-review-pose-btn" data-preview-act="${act}" data-preview-prop="${prop}">${label}</button>`
        )
        .join("")}</div>`;
      mdPrev.innerHTML = renderMarkdown(reviewMd).replace(
        "Live rendered states synced between WebApp &amp; 256×128 Hardware OLED:</p>",
        `Click any state to animate your live Froggy companion (strict single-character invariant):</p>${catalogHtml}`
      );
      mdPrev.querySelectorAll("[data-preview-act]").forEach((btn) => {
        btn.onclick = () => {
          mdPrev.querySelectorAll(".fg-review-pose-btn").forEach((x) => x.classList.remove("active"));
          btn.classList.add("active");
          this.updateMascotVisuals({ activity: btn.dataset.previewAct, prop: btn.dataset.previewProp, glance_at_user: true });
        };
      });
      mdPrev.style.display = "block";
    }
    document.getElementById("fg-canvas-mode-code")?.classList.remove("active-cyan");
    document.getElementById("fg-canvas-mode-prev")?.classList.remove("active-cyan");
    document.getElementById("fg-canvas-mode-md")?.classList.add("active-cyan");
  }

  syncFrogSlot() {
    const singleton = document.getElementById("fg-frog-singleton");
    if (!singleton) return;
    const isMobile = window.innerWidth <= 860;
    const mobileDrawerOpen = Boolean(document.getElementById("fg-sidebar")?.classList.contains("mobile-open"));
    const sidebarHidden = isMobile ? !mobileDrawerOpen : Boolean(this.sidebarCollapsed);
    const lightboxOpen = Boolean(document.getElementById("fg-media-lightbox")?.classList.contains("open"));
    const cmdkOpen = Boolean(this.cmdkOpen && document.getElementById("fg-cmdk-backdrop")?.classList.contains("open"));

    let targetSlot = document.getElementById("fg-frog-stage");
    let compact = false;
    let targetSize = 58;

    if (lightboxOpen && document.getElementById("fg-lightbox-frog-slot")) {
      targetSlot = document.getElementById("fg-lightbox-frog-slot");
      compact = true;
      targetSize = 32;
    } else if (cmdkOpen && document.getElementById("fg-cmdk-frog-slot")) {
      targetSlot = document.getElementById("fg-cmdk-frog-slot");
      compact = true;
      targetSize = 32;
    } else if (this.inCall && sidebarHidden && document.getElementById("fg-incall-frog-slot")) {
      targetSlot = document.getElementById("fg-incall-frog-slot");
      compact = true;
      targetSize = 32;
    } else if (sidebarHidden && document.getElementById("fg-topbar-frog-slot")) {
      targetSlot = document.getElementById("fg-topbar-frog-slot");
      compact = true;
      targetSize = 32;
    }

    if (targetSlot && singleton.parentElement !== targetSlot) {
      targetSlot.appendChild(singleton);
    }
    singleton.classList.toggle("compact", compact);
    const frogEl = document.getElementById("frog-actor");
    if (frogEl && Number(frogEl.dataset.frogSize || frogEl.getAttribute("width") || 58) !== targetSize) {
      const act = this.mascotState.activity || "idle";
      const prop = this.mascotState.prop || "none";
      const stateObj = {
        activity: act,
        prop,
        variant: this.mascotState.variant || 0,
        glance_at_user: Boolean(this.mascotState.glance_at_user),
        agents_active: this.getActiveAgents().length,
      };
      this._lastMascotRenderSig = `${targetSize}|${stateObj.activity}|${stateObj.prop}|${stateObj.variant}|${stateObj.glance_at_user ? 1 : 0}|${stateObj.agents_active > 0 ? 1 : 0}`;
      replaceFrogSvg(frogEl, frogActorSvg("frog-actor", targetSize, stateObj));
    }
    singleton.onclick = null;
  }

  setSidebarCollapsed(collapsed) {
    this.sidebarCollapsed = Boolean(collapsed);
    document.getElementById("fg-shell-layout")?.classList.toggle("sidebar-collapsed", this.sidebarCollapsed);
    try {
      localStorage.setItem("frogger_sidebar_collapsed", this.sidebarCollapsed ? "1" : "0");
    } catch {}
    this.syncFrogSlot();
  }

  setMobileSidebarOpen(open) {
    const isOpen = Boolean(open);
    document.getElementById("fg-sidebar")?.classList.toggle("mobile-open", isOpen);
    document.getElementById("fg-sidebar-backdrop")?.classList.toggle("open", isOpen);
    this.syncFrogSlot();
  }

  updateTopbarTitle() {
    const el = document.getElementById("fg-topbar-title");
    if (!el) return;
    const titles = {
      chat: this.currentChat?.title || "New chat",
      build: "Build",
      gallery: "Gallery",
      agents: "Agents",
      knowledge: "Knowledge",
      lab: "Lab",
      system: "Settings",
      help: "Help",
    };
    el.textContent = titles[this.activeTab] || "Frogger";
  }

  bindUIEvents() {
    document.querySelectorAll("#fg-sidebar .fg-tab").forEach((btn) => {
      btn.onclick = () => this.switchTab(btn.dataset.tab);
    });

    let savedCollapsed = false;
    try {
      savedCollapsed = localStorage.getItem("frogger_sidebar_collapsed") === "1";
    } catch {}
    this.setSidebarCollapsed(savedCollapsed);

    const collapseBtn = document.getElementById("fg-sidebar-collapse");
    if (collapseBtn) collapseBtn.onclick = () => this.setSidebarCollapsed(true);
    const expandBtn = document.getElementById("fg-sidebar-expand");
    if (expandBtn) expandBtn.onclick = () => this.setSidebarCollapsed(false);

    const mobileMenuBtn = document.getElementById("fg-mobile-menu");
    if (mobileMenuBtn) {
      mobileMenuBtn.onclick = () => {
        const sb = document.getElementById("fg-sidebar");
        this.setMobileSidebarOpen(!sb?.classList.contains("mobile-open"));
      };
    }
    const mobileCloseBtn = document.getElementById("fg-mobile-close-sidebar");
    if (mobileCloseBtn) mobileCloseBtn.onclick = () => this.setMobileSidebarOpen(false);
    const backdropEl = document.getElementById("fg-sidebar-backdrop");
    if (backdropEl) backdropEl.onclick = () => this.setMobileSidebarOpen(false);

    // Chat actions
    document.getElementById("fg-new-chat").onclick = () => {
      if (this.activeTab !== "chat") this.switchTab("chat");
      this.newChat();
    };
    let chatSearchTimer = null;
    document.getElementById("fg-chat-search").oninput = (e) => {
      const q = e.target.value;
      clearTimeout(chatSearchTimer);
      chatSearchTimer = setTimeout(() => this.loadChats(q), 180);
    };
    document.getElementById("fg-export-chat").onclick = () => {
      if (!this.currentChat) return;
      const blob = new Blob([JSON.stringify(this.currentChat, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${this.currentChat.id}.json`;
      a.click();
      this.toast("Exported conversation JSON", "info");
    };
    document.getElementById("fg-toggle-sysprompt").onclick = () => {
      const el = document.getElementById("fg-sysprompt-drawer");
      const opening = el.style.display === "none";
      el.style.display = opening ? "block" : "none";
      if (opening) this.renderChatOptionsModels();
    };
    const helpTopBtn = document.getElementById("fg-topbar-help-btn");
    if (helpTopBtn) helpTopBtn.onclick = () => this.openContextualHelp();
    document.getElementById("fg-toggle-canvas").onclick = () => this.toggleCanvas();
    document.getElementById("fg-close-canvas").onclick = () => this.toggleCanvas(false);
    document.getElementById("fg-canvas-mode-code").onclick = () => this.setCanvasMode("code");
    document.getElementById("fg-canvas-mode-md").onclick = () => this.setCanvasMode("md");
    document.getElementById("fg-canvas-mode-prev").onclick = () => this.setCanvasMode("preview");
    document.getElementById("fg-canvas-pin").onclick = () => {
      this.canvasPinned = !this.canvasPinned;
      localStorage.setItem("frogger_canvas_pinned", this.canvasPinned ? "1" : "0");
      document.getElementById("fg-canvas-pin").classList.toggle("active-cyan", this.canvasPinned);
      this.toast(this.canvasPinned ? "Canvas pinned" : "Canvas unpinned", "info");
    };
    if (this.canvasPinned) {
      document.getElementById("fg-canvas-pin").classList.add("active-cyan");
      const savedCanvas = localStorage.getItem("frogger_canvas_content");
      if (savedCanvas) document.getElementById("fg-canvas-editor").value = savedCanvas;
    }
    document.getElementById("fg-canvas-editor").oninput = () => {
      const val = document.getElementById("fg-canvas-editor").value;
      if (this.canvasPinned) localStorage.setItem("frogger_canvas_content", val);
      if (this.canvasMode === "preview") document.getElementById("fg-canvas-preview").srcdoc = val;
      if (this.canvasMode === "md") document.getElementById("fg-canvas-md-preview").innerHTML = renderMarkdown(val);
    };
    document.getElementById("fg-canvas-copy").onclick = () => {
      navigator.clipboard.writeText(document.getElementById("fg-canvas-editor").value);
      this.toast("Copied Canvas content", "info");
    };
    document.getElementById("fg-canvas-clear").onclick = () => {
      document.getElementById("fg-canvas-editor").value = "";
      localStorage.removeItem("frogger_canvas_content");
      this.setCanvasMode(this.canvasMode);
    };
    document.getElementById("fg-canvas-download").onclick = () => {
      const val = document.getElementById("fg-canvas-editor").value;
      const ext = this.canvasMode === "preview" ? "html" : "md";
      const blob = new Blob([val], { type: "text/plain" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `frogger-artifact.${ext}`;
      a.click();
    };
    document.getElementById("fg-canvas-ver-prev").onclick = () => this.stepCanvasVersion(-1);
    document.getElementById("fg-canvas-ver-next").onclick = () => this.stepCanvasVersion(1);
    document.getElementById("fg-canvas-iterate-chat").onclick = () => {
      const val = document.getElementById("fg-canvas-editor").value.trim();
      const inp = document.getElementById("fg-prompt-input");
      inp.value = val ? `Iterate on this Canvas artifact:\n\n${val.slice(0, 1800)}\n\nChanges requested: ` : "Create a new artifact in Canvas: ";
      this.switchTab("chat");
      inp.focus();
    };
    document.getElementById("fg-canvas-send-build").onclick = () => {
      document.getElementById("fg-build-prompt").value =
        "Turn this artifact into a full app:\n" + document.getElementById("fg-canvas-editor").value.slice(0, 1500);
      this.switchTab("build");
    };
    document.getElementById("fg-btn-cmdk").onclick = () => this.openCmdk();
    document.getElementById("fg-cmdk-backdrop").onclick = (e) => {
      if (e.target.id === "fg-cmdk-backdrop") this.closeCmdk();
    };
    document.getElementById("fg-cmdk-input").oninput = (e) => this.renderCmdkList(e.target.value);
    document.getElementById("fg-cmdk-input").onkeydown = (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (this.cmdkItems.length) {
          this.cmdkSelectedIdx = (this.cmdkSelectedIdx + 1) % this.cmdkItems.length;
          this.highlightCmdkItem();
        }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (this.cmdkItems.length) {
          this.cmdkSelectedIdx = (this.cmdkSelectedIdx - 1 + this.cmdkItems.length) % this.cmdkItems.length;
          this.highlightCmdkItem();
        }
      } else if (e.key === "Enter") {
        e.preventDefault();
        this.execCmdkItem(this.cmdkSelectedIdx);
      } else if (e.key === "Escape") {
        e.preventDefault();
        this.closeCmdk();
      }
    };
    document.getElementById("fg-composer-scope").onclick = () => this.switchTab("knowledge");
    document.getElementById("fg-route-badge").onclick = () => this.switchTab("system");
    document.getElementById("fg-chat-use-cloud").onchange = (e) => {
      this.useCloudForChat = e.target.checked;
      this.updateRouteBadge();
      if (this.inCall && this.callWs?.readyState === WebSocket.OPEN) {
        this.callWs.send(JSON.stringify({ type: "set_cloud", use_cloud: Boolean(this.useCloudForChat) }));
      }
    };
    const ramPill = document.getElementById("fg-topbar-ram-pill");
    if (ramPill) {
      ramPill.onclick = () => {
        this.switchTab("system");
        this.activateSubtab?.("system", "sys-hw");
      };
    }
    const releaseLeaseBtn = document.getElementById("fg-btn-release-lease");
    if (releaseLeaseBtn) {
      releaseLeaseBtn.onclick = () => this.releaseModelLease();
    }
    const advisorProfileSel = document.getElementById("fg-advisor-profile");
    if (advisorProfileSel) {
      advisorProfileSel.onchange = () => {
        this.advisorProfile = advisorProfileSel.value || "auto";
        this.loadModelAdvisor(this.advisorProfile, false);
      };
    }
    const advisorRescanBtn = document.getElementById("fg-btn-advisor-rescan");
    if (advisorRescanBtn) {
      advisorRescanBtn.onclick = () => this.loadModelAdvisor(this.advisorProfile || "auto", true);
    }
    const filterBar = document.getElementById("fg-models-filter-bar");
    if (filterBar) {
      filterBar.addEventListener("click", (e) => {
        const btn = e.target.closest?.("[data-model-filter]");
        if (!btn) return;
        this.modelCatalogFilter = btn.dataset.modelFilter || "all";
        filterBar.querySelectorAll("[data-model-filter]").forEach((b) => {
          b.classList.toggle("active", b === btn);
        });
        this.renderSystemDashboard();
      });
    }
    const newProjBtn = document.getElementById("fg-btn-new-project");
    if (newProjBtn) newProjBtn.onclick = () => this.openProjectModal();
    const closeProjModal = () => this.closeProjectModal();
    document.getElementById("fg-project-modal-close")?.addEventListener("click", closeProjModal);
    document.getElementById("fg-proj-cancel")?.addEventListener("click", closeProjModal);
    document.getElementById("fg-project-modal-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "fg-project-modal-backdrop") closeProjModal();
    });
    document.getElementById("fg-proj-submit")?.addEventListener("click", () => this.createProjectFromModal());
    document.getElementById("fg-topbar-project-clear")?.addEventListener("click", () => this.selectProject(null));

    const syncConvSettings = () => {
      if (!this.currentChat) return;
      this.updateScopeBadge();
      fetch(`/api/v1/chats/${this.currentChat.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          model_id: document.getElementById("fg-chat-model").value,
          temperature: parseFloat(document.getElementById("fg-chat-temp").value || "0.7"),
          knowledge_mode: document.getElementById("fg-chat-kmode").value,
          reasoning_mode: document.getElementById("fg-chat-think").value || "standard",
          mtp_enabled: document.getElementById("fg-chat-mtp").checked ? 1 : 0,
          system_prompt: document.getElementById("fg-sysprompt-input").value,
        }),
      });
    };
    ["fg-chat-model", "fg-chat-temp", "fg-chat-kmode", "fg-chat-think", "fg-chat-mtp", "fg-sysprompt-input"].forEach(
      (id) => (document.getElementById(id).onchange = syncConvSettings)
    );

    document.getElementById("fg-btn-send").onclick = () => this.sendChatMessage();
    const orbitPill = document.getElementById("fg-chat-agent-orbit-pill");
    if (orbitPill) {
      orbitPill.onclick = () => {
        this.orbitDrawerOpen = !this.orbitDrawerOpen;
        this.renderChatAgentOrbit();
      };
    }
    document.getElementById("fg-btn-stop").onclick = () => {
      this.abortController?.abort();
      this.toast("Stopped generation", "warn");
    };
    document.getElementById("fg-btn-regen").onclick = () => {
      const lastAsst = [...(this.currentChat?.messages || [])].reverse().find((m) => m.role === "assistant");
      if (lastAsst) {
        this.sendChatMessage(null, { regenerateMsgId: lastAsst.id });
      } else {
        const lastUser = [...(this.currentChat?.messages || [])].reverse().find((m) => m.role === "user");
        if (lastUser) this.sendChatMessage(lastUser.content);
      }
    };
    document.getElementById("fg-btn-continue").onclick = () => this.sendChatMessage("Continue from where you left off.");
    document.getElementById("fg-btn-deep-research").onclick = () => {
      const q = document.getElementById("fg-prompt-input").value.trim();
      if (!q) {
        this.toast("Enter a topic in the prompt box first", "warn");
        return;
      }
      document.getElementById("fg-spawn-role").value = "researcher";
      document.getElementById("fg-spawn-name").value = "Deep Research Lead";
      document.getElementById("fg-spawn-obj").value = q;
      this.switchTab("agents"); this.activateSubtab?.("agents", "ag-overview");
      document.getElementById("fg-btn-spawn").click();
    };
    document.getElementById("fg-btn-save-voice").onclick = async () => {
      if (!this.currentChat || !this.callTranscript.length) return;
      await fetch(`/api/v1/chats/${this.currentChat.id}/voice_transcript`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ turns: this.callTranscript }),
      });
      this.callTranscript = [];
      document.getElementById("fg-btn-save-voice").style.display = "none";
      this.toast("Saved voice transcript to chat", "info");
      await this.selectChat(this.currentChat.id);
    };
    document.getElementById("fg-prompt-input").addEventListener("input", (e) => {
      clearTimeout(this._typeFrogTimer);
      const rawVal = e.target.value;
      const val = rawVal.trim();
      this.updateSlashMenu(rawVal);
      if (!val) return;
      this._typeFrogTimer = setTimeout(() => {
        if (!this.isStreaming && this.activeTab === "chat") {
          const ctx = inferFrogContextFromPrompt(val);
          this.updateMascotVisuals({ ...ctx, glance_at_user: true });
        }
      }, 280);
    });

    document.getElementById("fg-chat-file").onchange = async (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      if (!this.currentChat) await this.newChat();
      const convId = this.currentChat?.id || "";
      if (this.inCall && this.callWs?.readyState === WebSocket.OPEN && convId) {
        this.callWs.send(JSON.stringify({ type: "set_conv", conv_id: convId }));
      }
      const fd = new FormData();
      fd.append("file", f);
      fd.append("scope", "conversation");
      fd.append("conv_id", convId);
      try {
        const resp = await fetch("/api/v1/knowledge/upload", { method: "POST", body: fd });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const doc = await resp.json();
        await this.refreshTab("knowledge");
        if (this.inCall && this.callWs?.readyState === WebSocket.OPEN) {
          this.callAttachments.push(doc.title || f.name);
          this.renderInCallBar();
          this.callWs.send(JSON.stringify({ type: "attachment_added", title: doc.title || f.name, doc_id: doc.id, conv_id: convId }));
        }
        this.toast(doc.warning || `Attached '${f.name}' to conversation RAG`, doc.warning ? "warn" : "info");
        this.flashFrogOutcome(true);
      } catch (err) {
        if (this.inCall && this.callWs?.readyState === WebSocket.OPEN) {
          this.callWs.send(JSON.stringify({ type: "attachment_added", title: f.name, error: err.message, conv_id: convId }));
        }
        this.toast(`Attachment upload failed: ${err.message}`, "error");
        this.flashFrogOutcome(false);
      } finally {
        e.target.value = "";
      }
    };

    // Build studio
    document.querySelectorAll("#fg-preview-widths [data-preview-width]").forEach((btn) => {
      btn.onclick = () => {
        this.previewWidth = btn.dataset.previewWidth;
        document.querySelectorAll("#fg-preview-widths [data-preview-width]").forEach((b) => b.classList.toggle("active", b === btn));
        const iframe = document.getElementById("fg-app-iframe");
        if (iframe) iframe.style.width = this.previewWidth;
      };
    });
    document.getElementById("fg-btn-save-app-file").onclick = async () => {
      if (!this.selectedAppSlug) return this.toast("Select an app in My Apps → Files first", "warn");
      const sel = document.getElementById("fg-app-file-select");
      const fname = sel?.value;
      if (!fname) return this.toast("No file selected", "warn");
      const content = document.getElementById("fg-app-file-content").value;
      this.selectedAppFiles[fname] = content;
      const btn = document.getElementById("fg-btn-save-app-file");
      btn.disabled = true;
      btn.textContent = "Saving...";
      try {
        const r = await fetch(`/api/v1/sandbox/apps/${encodeURIComponent(this.selectedAppSlug)}/files`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ files: this.selectedAppFiles, filename: fname, content }),
        });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const iframe = document.getElementById("fg-app-iframe");
        const proxyUrl = `/api/v1/sandbox/apps/${encodeURIComponent(this.selectedAppSlug)}/proxy?t=${Date.now()}`;
        if (iframe) iframe.src = proxyUrl;
        const ext = document.getElementById("fg-preview-external");
        if (ext) ext.href = `/api/v1/sandbox/apps/${encodeURIComponent(this.selectedAppSlug)}/proxy`;
        this.toast(`Saved ${fname} & reloaded preview`, "info");
      } catch (err) {
        this.toast(`Save failed: ${err.message}`, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Save & Reload";
      }
    };
    document.getElementById("fg-btn-download-app-zip").onclick = () => {
      if (!this.selectedAppSlug || !Object.keys(this.selectedAppFiles || {}).length) {
        return this.toast("Select an app in My Apps → Files first", "warn");
      }
      const sel = document.getElementById("fg-app-file-select");
      if (sel?.value) {
        this.selectedAppFiles[sel.value] = document.getElementById("fg-app-file-content").value;
      }
      const blob = buildZipBlob(this.selectedAppFiles);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${this.selectedAppSlug}.zip`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      this.toast(`Downloaded ${this.selectedAppSlug}.zip`, "info");
    };
    document.getElementById("fg-btn-cancel-iterate").onclick = () => {
      this.iterateSlug = null;
      document.getElementById("fg-build-iterate-badge").style.display = "none";
      document.getElementById("fg-btn-cancel-iterate").style.display = "none";
      document.getElementById("fg-btn-build-app").textContent = "Build New App";
    };
    document.getElementById("fg-btn-build-app").onclick = async () => {
      const prompt = document.getElementById("fg-build-prompt").value.trim();
      const title = document.getElementById("fg-build-title").value.trim() || "Mini App";
      if (!prompt) {
        this.toast("Describe the app you want to build", "warn");
        return;
      }
      const btn = document.getElementById("fg-btn-build-app");
      const origText = btn.textContent;
      btn.textContent = "Building...";
      btn.disabled = true;
      try {
        const res = await fetch("/api/v1/sandbox/apps/build", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title,
            prompt,
            slug: this.iterateSlug || undefined,
            iterate: Boolean(this.iterateSlug),
          }),
        }).then((r) => r.json());
        if (res.status === "failed") {
          this.toast(`Build failed: ${res.output || "LLM offline"}`, "error");
        } else {
          this.toast(`Built ${res.name || title}`, "info");
        }
        const diffText = res.diff_text || res.diff_preview || "";
        this.lastBuildDiff = diffText;
        const diffWrap = document.getElementById("fg-build-diff-wrap");
        if (diffWrap) {
          if (diffText.trim()) {
            diffWrap.style.display = "block";
            diffWrap.innerHTML = `
              <details class="fg-build-diff-details" open>
                <summary>Iteration Diff</summary>
                <div class="fg-diff-box mono">${renderDiffHtml(diffText)}</div>
              </details>`;
          } else {
            diffWrap.style.display = "none";
            diffWrap.innerHTML = "";
          }
        }
        await this.refreshTab("build");
        if (res.artifacts?.[0]) {
          document.getElementById("fg-app-iframe").src = res.artifacts[0];
          document.getElementById("fg-preview-external").href = res.artifacts[0];
        }
      } catch (err) {
        this.toast(`Build error: ${err.message}`, "error");
      } finally {
        btn.textContent = origText;
        btn.disabled = false;
      }
    };

    // Media generation & gallery
    document.getElementById("fg-btn-gen-img").onclick = async () => {
      const prompt = document.getElementById("fg-img-prompt").value.trim();
      if (!prompt) return this.toast("Enter an image prompt", "warn");
      const btn = document.getElementById("fg-btn-gen-img");
      btn.disabled = true;
      btn.textContent = "Rendering...";
      try {
        const aspectMap = { "1:1": [1024, 1024], "16:9": [1344, 768], "9:16": [768, 1344] };
        const rawAspect = document.getElementById("fg-img-aspect").value;
        const [w, h] = aspectMap[rawAspect] || (rawAspect.includes("x") ? rawAspect.split("x").map(Number) : [1024, 1024]);
        const steps = parseInt(document.getElementById("fg-img-steps").value || "4", 10);
        const seedRaw = document.getElementById("fg-img-seed").value;
        const r = await fetch("/api/v1/media/image", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ prompt, width: w, height: h, steps, seed: seedRaw ? Number(seedRaw) : null }),
        });
        if (!r.ok) throw new Error(await r.text());
        this.toast("Image generated!", "info");
        await this.refreshTab("gallery");
      } catch (e) {
        this.toast(`Image error: ${e.message}`, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Generate Image";
      }
    };
    document.getElementById("fg-btn-gen-vid").onclick = async () => {
      const prompt = document.getElementById("fg-vid-prompt").value.trim();
      if (!prompt) return this.toast("Enter a video prompt", "warn");
      const btn = document.getElementById("fg-btn-gen-vid");
      btn.disabled = true;
      btn.textContent = "Rendering...";
      try {
        const duration_seconds = parseInt(document.getElementById("fg-vid-dur").value || "5", 10);
        const input_image_path = document.getElementById("fg-vid-ref").value.trim() || null;
        const r = await fetch("/api/v1/media/video", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ prompt, duration_seconds, input_image_path }),
        });
        if (!r.ok) throw new Error(await r.text());
        this.toast("Video generated!", "info");
        await this.refreshTab("gallery");
      } catch (e) {
        this.toast(`Video error: ${e.message}`, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Generate Video";
      }
    };
    document.getElementById("fg-media-search").oninput = () => this.renderMediaGallery();
    document.getElementById("fg-media-type").onchange = () => this.renderMediaGallery();
    document.getElementById("fg-media-fav-filter").onchange = (e) => {
      this.mediaFavoritesOnly = e.target.checked;
      this.renderMediaGallery();
    };

    // Agent presets & spawning
    const chips = document.getElementById("fg-preset-chips");
    chips.innerHTML = AGENT_PRESETS.map(
      (p, idx) => `<button class="fg-pill" data-preset="${idx}">+ ${esc(p.name)}</button>`
    ).join("");
    chips.querySelectorAll("button").forEach((b) => {
      b.onclick = () => {
        const p = AGENT_PRESETS[Number(b.dataset.preset)];
        document.getElementById("fg-spawn-role").value = p.role;
        document.getElementById("fg-spawn-name").value = p.name;
        document.getElementById("fg-spawn-obj").value = p.objective;
      };
    });

    document.getElementById("fg-btn-spawn").onclick = () => {
      const role = document.getElementById("fg-spawn-role").value;
      const modelId = document.getElementById("fg-spawn-model")?.value || "";
      const name = document.getElementById("fg-spawn-name").value.trim() || `${role}-agent`;
      const objective = document.getElementById("fg-spawn-obj").value.trim();
      const priority = parseInt(document.getElementById("fg-spawn-prio").value || "5", 10);
      const retainMode = document.getElementById("fg-spawn-retain")?.value || "ephemeral";
      if (!objective) return this.toast("Enter an agent objective", "warn");
      this.toast(`Launched ${name}`, "info");
      const spec = {
        role,
        name,
        objective,
        priority,
        surface: "swarm",
        conv_id: this.currentChat?.id || null,
        project_id: this.activeProjectId || null,
        retain_on_standby: retainMode !== "ephemeral",
        retention_mode: retainMode,
      };
      if (modelId) spec.model_id = modelId;
      fetch("/api/v1/swarm/spawn", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify([spec]),
      });
    };

    document.getElementById("fg-btn-debate").onclick = async () => {
      const topic = document.getElementById("fg-spawn-obj").value.trim();
      if (!topic) return this.toast("Enter a debate topic", "warn");
      this.toast("Starting multi-agent debate...", "info");
      const res = await fetch("/api/v1/swarm/debate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ topic, rounds: 2 }),
      }).then((r) => r.json());
      this.appendAgentLog("debate", `=== CONSENSUS (${res.topic}) ===\n${res.consensus}`);
    };
    document.getElementById("fg-log-filter").onchange = (e) => {
      this.selectedAgentFilter = e.target.value;
      this.renderAgentLogs();
    };
    document.getElementById("fg-btn-clear-logs").onclick = () => {
      this.agentLogs = [];
      this.renderAgentLogs();
    };

    // Knowledge & Memory
    document.getElementById("fg-btn-know-search").onclick = () => this.searchKnowledge();
    this.initPhase2SystemsUi();
    document.getElementById("fg-know-search-input").onkeydown = (e) => {
      if (e.key === "Enter") this.searchKnowledge();
    };
    document.getElementById("fg-btn-upload-know").onclick = async () => {
      const f = document.getElementById("fg-know-file").files?.[0];
      if (!f) return this.toast("Choose a file first", "warn");
      const fd = new FormData();
      fd.append("file", f);
      fd.append("scope", document.getElementById("fg-know-scope").value);
      fd.append("conv_id", this.currentChat?.id || "");
      await fetch("/api/v1/knowledge/upload", { method: "POST", body: fd });
      document.getElementById("fg-know-file").value = "";
      this.toast(`Ingested '${f.name}'`, "info");
      this.refreshTab("knowledge");
    };
    document.getElementById("fg-btn-ingest-url").onclick = async () => {
      const url = document.getElementById("fg-know-url").value.trim();
      if (!url) return this.toast("Enter a URL to fetch", "warn");
      try {
        const r = await fetch("/api/v1/knowledge/url", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url, scope: document.getElementById("fg-know-scope").value, conv_id: this.currentChat?.id || "" }),
        });
        if (!r.ok) throw new Error(await r.text());
        document.getElementById("fg-know-url").value = "";
        this.toast("Indexed URL into local RAG", "info");
        this.refreshTab("knowledge");
      } catch (e) {
        this.toast(`URL ingest failed: ${e.message}`, "error");
      }
    };
    document.getElementById("fg-btn-add-mem").onclick = async () => {
      const content = document.getElementById("fg-mem-input").value.trim();
      if (!content) return this.toast("Enter memory text", "warn");
      const category = document.getElementById("fg-mem-category")?.value || "preference";
      const existing = this.editingMemoryId ? (this.knowledge.memories || []).find((x) => x.id === this.editingMemoryId) : null;
      const wasPinned = existing ? Boolean(existing.pinned || String(existing.tags || "").toLowerCase().includes("pinned")) : false;
      const tags = wasPinned ? `pinned,${category}` : category;
      await fetch("/api/v1/memory", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: this.editingMemoryId || undefined, content, scope: "global", category, pinned: wasPinned, tags }),
      });
      this.editingMemoryId = null;
      document.getElementById("fg-mem-input").value = "";
      document.getElementById("fg-btn-add-mem").textContent = "Save Fact";
      document.getElementById("fg-btn-cancel-mem").style.display = "none";
      this.toast("Saved memory", "info");
      this.refreshTab("knowledge");
    };
    document.getElementById("fg-btn-cancel-mem").onclick = () => {
      this.editingMemoryId = null;
      document.getElementById("fg-mem-input").value = "";
      document.getElementById("fg-btn-add-mem").textContent = "Save Fact";
      document.getElementById("fg-btn-cancel-mem").style.display = "none";
    };
    document.getElementById("fg-mem-search").oninput = (e) => {
      this.memSearchQuery = e.target.value.trim().toLowerCase();
      this.renderKnowledgeView();
    };
    document.querySelectorAll("#fg-mem-filter-pills [data-mem-cat]").forEach((btn) => {
      btn.onclick = () => {
        this.memCategoryFilter = btn.dataset.memCat;
        document.querySelectorAll("#fg-mem-filter-pills [data-mem-cat]").forEach((b) => b.classList.toggle("active", b === btn));
        this.renderKnowledgeView();
      };
    });

    // Keep Single-Froggy companion visible on resize
    window.addEventListener("resize", () => this.syncFrogSlot());

    // Lab: Deep Research (Plan Preview -> Cited Synthesis)
    document.getElementById("fg-btn-lab-research-plan").onclick = async () => {
      const q = document.getElementById("fg-lab-research-q").value.trim();
      if (!q) return this.toast("Enter a research topic first", "warn");
      const planBox = document.getElementById("fg-lab-research-plan");
      planBox.innerHTML = `<div class="fg-lab-plan-card"><span class="fg-spinner"></span> Drafting research plan...</div>`;
      try {
        const plan = await fetch("/api/v1/lab/research/plan", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ topic: q, conv_id: this.currentChat?.id || "" }),
        }).then((r) => r.json());
        this.researchPlan = plan;
        const subQs = plan.sub_questions || [];
        const srcCount = (plan.local_sources || []).length;
        planBox.innerHTML = `
          <div class="fg-lab-plan-card">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <strong style="font-size:12.5px;">Research Plan · ${srcCount} local source${srcCount === 1 ? "" : "s"} matched</strong>
              <button type="button" class="fg-pill primary" id="fg-btn-run-planned-research" style="padding:3px 10px;font-size:11.5px;">Run This Plan</button>
            </div>
            ${subQs
              .map(
                (sq, i) => `
              <div class="fg-lab-plan-item">
                <span class="mono" style="font-size:11px;color:var(--fg-muted);">${i + 1}.</span>
                <input class="fg-input fg-plan-subq" value="${esc(sq)}" style="flex:1;padding:5px 8px;font-size:12px;" />
              </div>`
              )
              .join("")}
          </div>`;
        document.getElementById("fg-btn-run-planned-research").onclick = () =>
          document.getElementById("fg-btn-lab-research").click();
      } catch (e) {
        planBox.innerHTML = `<div class="fg-empty-state">Plan failed: ${esc(e.message)}</div>`;
      }
    };

    document.getElementById("fg-btn-lab-research").onclick = async () => {
      const q = document.getElementById("fg-lab-research-q").value.trim();
      if (!q) return this.toast("Enter a research question", "warn");
      const depth = document.getElementById("fg-lab-research-depth")?.value || "deep";
      const subQuestions = Array.from(document.querySelectorAll(".fg-plan-subq"))
        .map((i) => i.value.trim())
        .filter(Boolean);
      const out = document.getElementById("fg-lab-research-out");
      out.innerHTML = `
        <div class="fg-lab-step-rail">
          <span class="fg-lab-step-pill done">1. Local RAG Index</span>
          <span class="fg-lab-step-pill"><span class="fg-spinner"></span> 2. Synthesizing (${esc(depth)})</span>
          <span class="fg-lab-step-pill">3. Citations &amp; Follow-ups</span>
        </div>`;
      try {
        const httpResp = await fetch("/api/v1/lab/research", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            topic: q,
            depth,
            sub_questions: subQuestions,
            conv_id: this.currentChat?.id || "",
            use_cloud: Boolean(this.useCloudForChat),
          }),
        });
        if (!httpResp.ok) throw new Error(`HTTP ${httpResp.status}`);
        const rep = await httpResp.json();
        this.deepResearchReport = rep;
        const sources = Array.isArray(rep.sources) ? rep.sources : [];
        const openQs = Array.isArray(rep.open_questions) ? rep.open_questions : [];
        out.innerHTML = `
          <div class="fg-lab-step-rail">
            <span class="fg-lab-step-pill done">✓ Local RAG (${sources.length})</span>
            <span class="fg-lab-step-pill done">✓ ${esc(depth)} synthesis</span>
            <span class="fg-lab-step-pill done">✓ ${esc(rep.route_used || "local")}</span>
          </div>
          <div style="padding:14px;background:var(--fg-surface-low);border:1px solid var(--fg-border);border-radius:12px;font-size:13px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:8px;">
              <strong style="color:var(--fg-accent);font-size:14.5px;">${esc(rep.title)}</strong>
              <span class="fg-scope-chip">${esc(rep.route_used || "local")}</span>
            </div>
            <div class="fg-msg-body" style="margin-bottom:10px;line-height:1.55;">${renderMarkdown(String(rep.summary || ""))}</div>
            <ul style="margin:6px 0;padding-left:18px;line-height:1.55;">${(rep.findings || []).map((f) => `<li style="margin-bottom:4px;">${renderMarkdown(String(f || ""))}</li>`).join("")}</ul>
            ${
              sources.length
                ? `<div style="margin-top:10px;"><strong style="font-size:11.5px;color:var(--fg-muted);">SOURCES</strong><div class="fg-lab-citations">${sources.map((s, i) => `<span class="fg-lab-cite-chip">[${i + 1}] ${esc(s)}</span>`).join("")}</div></div>`
                : ""
            }
            ${
              openQs.length
                ? `<div style="margin-top:10px;"><strong style="font-size:11.5px;color:var(--fg-muted);">FOLLOW-UP QUESTIONS</strong><div class="fg-lab-followups">${openQs.map((oq) => `<button type="button" class="fg-world-link-chip" data-research-followup="${esc(oq)}">↳ ${esc(oq)}</button>`).join("")}</div></div>`
                : ""
            }
            <div style="display:flex;gap:6px;margin-top:12px;flex-wrap:wrap;">
              <button class="fg-pill primary" id="fg-res-to-canvas" type="button" style="padding:4px 11px;font-size:11.5px;">Open in Canvas</button>
              <button class="fg-pill" id="fg-res-to-chat" type="button" style="padding:4px 11px;font-size:11.5px;">Send to Chat</button>
              <button class="fg-pill" id="fg-res-copy-md" type="button" style="padding:4px 11px;font-size:11.5px;">Copy Markdown</button>
            </div>
          </div>`;
        const buildMd = () =>
          `# ${rep.title}

${rep.summary}

## Key Findings
` +
          (rep.findings || []).map((f) => `- ${f}`).join("\n") +
          `

## Sources
` + (sources).map((s, i) => `${i + 1}. ${s}`).join("\n") +
          `

## Open Questions
` + (openQs).map((oq) => `- ${oq}`).join("\n");
        document.getElementById("fg-res-to-canvas").onclick = () => this.openInCanvas(buildMd(), "md");
        document.getElementById("fg-res-to-chat").onclick = () => {
          document.getElementById("fg-prompt-input").value = `Summarize and expand on this Deep Research:
${rep.title} — ${rep.summary}`;
          this.switchTab("chat");
        };
        document.getElementById("fg-res-copy-md").onclick = () => {
          const md = buildMd();
          navigator.clipboard?.writeText(md).catch(() => {});
          this.toast("Research report copied as Markdown", "info");
        };
        out.querySelectorAll("[data-research-followup]").forEach((btn) => {
          btn.onclick = () => {
            document.getElementById("fg-lab-research-q").value = btn.dataset.researchFollowup;
            document.getElementById("fg-btn-lab-research").click();
          };
        });
      } catch (e) {
        out.innerHTML = `<div class="fg-empty-state">Research failed: ${esc(e.message)}</div>`;
      }
    };

    // Lab: Notebook
    document.getElementById("fg-btn-add-cell").onclick = () => {
      this.notebookCells.push({ id: `cell-${Date.now()}`, code: "", output: "", isError: false, durationMs: null });
      this.renderNotebookCells();
    };
    document.getElementById("fg-btn-clear-outputs").onclick = () => {
      this.notebookCells.forEach((c) => {
        c.output = "";
        c.isError = false;
        c.durationMs = null;
      });
      this.renderNotebookCells();
      this.toast("Cleared all cell outputs", "info");
    };
    document.getElementById("fg-btn-export-nb").onclick = () => {
      const pyText = this.notebookCells.map((c, i) => `# %% Cell ${i + 1}
${c.code || ""}`).join("\n\n");
      const blob = new Blob([pyText], { type: "text/x-python" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "frogger_notebook.py";
      a.click();
      this.toast("Exported frogger_notebook.py", "info");
    };
    document.getElementById("fg-btn-reset-kernel").onclick = async () => {
      const btn = document.getElementById("fg-btn-reset-kernel");
      btn.disabled = true;
      try {
        await fetch("/api/v1/lab/notebook/reset", { method: "POST" }).catch(() => {});
        this.notebookCells.forEach((c) => {
          c.output = "";
          c.isError = false;
          c.durationMs = null;
        });
        this.renderNotebookCells();
        this.toast("Python kernel restarted", "info");
      } finally {
        btn.disabled = false;
      }
    };
    document.getElementById("fg-btn-run-all-cells").onclick = async () => {
      const st = document.getElementById("fg-nb-status");
      if (st) st.textContent = "Running...";
      for (let i = 0; i < this.notebookCells.length; i++) {
        const res = await fetch("/api/v1/lab/notebook/run", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ code: this.notebookCells[i].code, session_id: "lab-default" }),
        }).then((r) => r.json()).catch((e) => ({ output: String(e), stderr: String(e) }));
        this.notebookCells[i].output = res.output || "(no stdout)";
        this.notebookCells[i].isError = Boolean(res.stderr);
        this.notebookCells[i].durationMs = res.duration_ms ?? null;
      }
      if (st) st.textContent = "Idle";
      this.renderNotebookCells();
      this.toast("Executed all notebook cells", "info");
    };

    // Lab: Explore Worlds (with breadcrumb stack)
    document.getElementById("fg-btn-explore-world").onclick = async () => {
      const topic = document.getElementById("fg-explore-topic").value.trim();
      if (!topic) return this.toast("Enter a topic to explore", "warn");
      const btn = document.getElementById("fg-btn-explore-world");
      btn.disabled = true;
      btn.textContent = "Mapping...";
      try {
        const world = await fetch("/api/v1/lab/explore", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ topic, use_cloud: Boolean(this.useCloudForChat) }),
        }).then((r) => r.json());
        if (this.exploreWorld && this.exploreWorld.title !== world.title) {
          this.exploreHistory.push(this.exploreWorld);
          if (this.exploreHistory.length > 6) this.exploreHistory.shift();
        }
        this.exploreWorld = world;
        this.renderExploreWorld();
      } catch (e) {
        this.toast(`Explore error: ${e.message}`, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Explore";
      }
    };
    document.getElementById("fg-btn-explore-canvas").onclick = () => {
      if (!this.exploreWorld) return;
      const md = `# ${this.exploreWorld.title}

${this.exploreWorld.summary}

` +
        (this.exploreWorld.landmarks || []).map((l) => `## ${l.name} (${l.category})
${l.summary}
- **Next:** ${l.follow_up}`).join("\n\n");
      this.openInCanvas(md, "md");
    };

    // Lab: Structured Debate (Stance presets + Canvas/Chat export)
    document.getElementById("fg-btn-lab-debate").onclick = async () => {
      const topic = document.getElementById("fg-lab-debate-topic").value.trim();
      const rounds = parseInt(document.getElementById("fg-lab-debate-rounds").value || "2", 10);
      const [proRole, conRole] = (document.getElementById("fg-lab-debate-stances")?.value || "Architect|Red-Team Critic").split("|");
      if (!topic) return this.toast("Enter a debate topic", "warn");
      const out = document.getElementById("fg-lab-debate-out");
      out.innerHTML = `<span class="fg-spinner"></span> Running ${rounds}-round rebuttal (${esc(proRole)} vs. ${esc(conRole)})...`;
      const res = await fetch("/api/v1/swarm/debate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ topic, rounds, pro_role: proRole, con_role: conRole }),
      }).then((r) => r.json()).catch((e) => ({ consensus: String(e), rounds: [] }));
      const transcript = Array.isArray(res.rounds) ? res.rounds : [];
      const roundPairs = [];
      for (let i = 0; i < transcript.length; i += 2) {
        roundPairs.push({ idx: Math.floor(i / 2) + 1, pro: transcript[i], con: transcript[i + 1] });
      }
      const roundsHtml = roundPairs
        .map(
          (rp) => `
          <div class="fg-debate-round">
            <div class="fg-debate-round-label mono">Round ${rp.idx} · Direct Rebuttal</div>
            <div class="fg-debate-grid">
              <div class="fg-debate-col architect">
                <strong style="color:var(--fg-cyan);font-size:12px;">${esc(rp.pro?.speaker || `${proRole} (Round ${rp.idx})`)}</strong>
                <div class="fg-msg-body" style="font-size:12.5px;">${renderMarkdown(rp.pro?.text || "")}</div>
              </div>
              <div class="fg-debate-col critic">
                <strong style="color:var(--fg-orange);font-size:12px;">${esc(rp.con?.speaker || `${conRole} (Round ${rp.idx})`)}</strong>
                <div class="fg-msg-body" style="font-size:12.5px;">${renderMarkdown(rp.con?.text || "")}</div>
              </div>
            </div>
          </div>`
        )
        .join("");
      const verdictHtml = `
        <div class="fg-debate-verdict">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;">
            <strong style="color:var(--fg-accent);font-size:12.5px;letter-spacing:0.03em;">JUDGE VERDICT</strong>
            <div style="display:flex;gap:6px;">
              <button type="button" class="fg-pill" id="fg-debate-to-canvas" style="padding:3px 9px;font-size:11px;">Open in Canvas</button>
              <button type="button" class="fg-pill primary" id="fg-debate-to-chat" style="padding:3px 9px;font-size:11px;">Send to Chat</button>
            </div>
          </div>
          <div class="fg-msg-body" style="font-size:13px;">${renderMarkdown(res.consensus || "")}</div>
        </div>`;
      out.innerHTML = roundsHtml + verdictHtml;
      const debateMd = `# Debate: ${topic}

${transcript.map((t) => `### ${t.speaker}
${t.text}`).join("\n\n")}

## Judge Verdict
${res.consensus || ""}`;
      document.getElementById("fg-debate-to-canvas").onclick = () => this.openInCanvas(debateMd, "md");
      document.getElementById("fg-debate-to-chat").onclick = () => {
        document.getElementById("fg-prompt-input").value = `Based on this debate verdict for "${topic}", help me execute the next steps:
${res.consensus || ""}`;
        this.switchTab("chat");
      };
    };

    // Lab: Web Fetch & Extract Agent (Inline + Swarm)
    document.getElementById("fg-btn-lab-browser-inline").onclick = async () => {
      const url = document.getElementById("fg-lab-browser-url").value.trim();
      const task = document.getElementById("fg-lab-browser-task").value.trim();
      if (!url) return this.toast("Enter a target URL (https://...)", "warn");
      const out = document.getElementById("fg-lab-browser-out");
      out.innerHTML = `<div class="fg-lab-step-rail"><span class="fg-lab-step-pill"><span class="fg-spinner"></span> Validating policy &amp; fetching URL...</span></div>`;
      try {
        const res = await fetch("/api/v1/lab/browser/run", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url, task, use_cloud: Boolean(this.useCloudForChat) }),
        }).then((r) => r.json());
        const steps = Array.isArray(res.steps) ? res.steps : [];
        out.innerHTML = `
          <div class="fg-lab-step-rail">
            ${steps.map((s) => `<span class="fg-lab-step-pill ${esc(s.status || "done")}">${s.status === "done" ? "✓" : "•"} ${esc(s.step)}</span>`).join("")}
          </div>
          <div style="padding:12px 14px;background:var(--fg-surface-low);border:1px solid var(--fg-border);border-radius:12px;font-size:12.5px;">
            <strong style="color:var(--fg-accent);">${esc(res.title || url)}</strong>
            <div class="fg-msg-body" style="margin-top:6px;">${renderMarkdown(res.summary || "")}</div>
            ${res.extracted_preview ? `<details style="margin-top:8px;"><summary style="cursor:pointer;color:var(--fg-muted);font-size:11.5px;">Extracted Page Text Preview</summary><pre style="white-space:pre-wrap;font-size:11px;margin-top:6px;max-height:180px;overflow:auto;">${esc(res.extracted_preview)}</pre></details>` : ""}
          </div>`;
      } catch (e) {
        out.innerHTML = `<div class="fg-empty-state">Fetch error: ${esc(e.message)}</div>`;
      }
    };
    document.getElementById("fg-btn-lab-browser").onclick = () => {
      const url = document.getElementById("fg-lab-browser-url").value.trim();
      const task = document.getElementById("fg-lab-browser-task").value.trim();
      if (!url && !task) return this.toast("Enter a URL or task", "warn");
      document.getElementById("fg-spawn-role").value = "browser";
      document.getElementById("fg-spawn-name").value = "Web Extract Agent";
      document.getElementById("fg-spawn-obj").value = `${url} ${task}`.trim();
      this.switchTab("agents"); this.activateSubtab?.("agents", "ag-overview");
      document.getElementById("fg-btn-spawn").click();
    };

    // Lab: Live-Synced Tuning Controls
    document.querySelectorAll("[data-temp-preset]").forEach((b) => {
      b.onclick = () => {
        const t = b.dataset.tempPreset;
        document.getElementById("fg-chat-temp").value = t;
        document.getElementById("fg-chat-temp").dispatchEvent(new Event("change"));
        this.syncLabTuningUI();
        this.toast(`Chat temperature set to ${t}`, "info");
      };
    });
    document.querySelectorAll("[data-think-preset]").forEach((b) => {
      b.onclick = () => {
        const mode = b.dataset.thinkPreset;
        document.getElementById("fg-chat-think").value = mode;
        document.getElementById("fg-chat-think").dispatchEvent(new Event("change"));
        this.syncLabTuningUI();
        this.toast(`Reasoning effort set to ${mode.replace("_", " ")}`, "info");
      };
    });
    document.getElementById("fg-btn-lab-mtp").onclick = () => {
      const cb = document.getElementById("fg-chat-mtp");
      cb.checked = !cb.checked;
      cb.dispatchEvent(new Event("change"));
      this.syncLabTuningUI();
      this.toast(`MTP Speculative: ${cb.checked ? "ON" : "OFF"}`, "info");
    };

    // Lab: Personas
    document.getElementById("fg-btn-save-prm").onclick = async () => {
      const name = document.getElementById("fg-prm-name").value.trim();
      const system_prompt = document.getElementById("fg-prm-text").value.trim();
      const temperature = parseFloat(document.getElementById("fg-prm-temp")?.value || "0.7");
      const thinking_mode = document.getElementById("fg-prm-think")?.value || "standard";
      if (!name || !system_prompt) return this.toast("Enter persona name & system instructions", "warn");
      await fetch("/api/v1/lab/prompts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, system_prompt, temperature, thinking_mode }),
      });
      document.getElementById("fg-prm-name").value = "";
      document.getElementById("fg-prm-text").value = "";
      this.toast(`Saved persona '${name}'`, "info");
      this.refreshTab("lab");
    };

    // Lab: Multi-Step Workflows & Custom Tools
    document.getElementById("fg-btn-add-wf-step").onclick = () => {
      const box = document.getElementById("fg-wf-steps-builder");
      if (!box) return;
      const idx = box.querySelectorAll(".fg-wf-step-row").length + 1;
      const row = document.createElement("div");
      row.className = "fg-wf-step-row";
      row.innerHTML = `
        <select class="fg-select fg-wf-step-role" style="width:110px;">
          <option value="clone">Clone</option>
          <option value="researcher">Researcher</option>
          <option value="coder">Coder</option>
          <option value="notebook">Notebook</option>
          <option value="browser">Browser</option>
        </select>
        <input class="fg-input fg-wf-step-obj" placeholder="Step ${idx} objective (use {{prev.output}})..." style="flex:1;" />
        <button type="button" class="fg-pill danger" style="padding:3px 7px;font-size:11px;">✕</button>`;
      row.querySelector("button").onclick = () => row.remove();
      box.appendChild(row);
    };
    document.getElementById("fg-btn-save-wf").onclick = async () => {
      const name = document.getElementById("fg-wf-name").value.trim();
      const trigger_type = document.getElementById("fg-wf-trig").value;
      const rows = Array.from(document.querySelectorAll("#fg-wf-steps-builder .fg-wf-step-row"));
      const agent_specs = rows
        .map((r, i) => ({
          role: r.querySelector(".fg-wf-step-role")?.value || "clone",
          name: `${name} · Step ${i + 1}`,
          objective: (r.querySelector(".fg-wf-step-obj")?.value || "").trim(),
        }))
        .filter((s) => s.objective);
      if (!name || !agent_specs.length) return this.toast("Provide workflow name & at least one step objective", "warn");
      await fetch("/api/v1/workflows", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, trigger_type, agent_specs }),
      });
      document.getElementById("fg-wf-name").value = "";
      rows.forEach((r, i) => {
        if (i > 0) r.remove();
        else r.querySelector(".fg-wf-step-obj").value = "";
      });
      this.toast(`Saved ${agent_specs.length}-step workflow '${name}'`, "info");
      this.refreshTab("lab");
    };
    document.getElementById("fg-btn-save-tool").onclick = async () => {
      const name = document.getElementById("fg-tool-name").value.trim();
      const description = document.getElementById("fg-tool-desc").value.trim();
      const command_template = document.getElementById("fg-tool-cmd").value.trim();
      const requires_approval = Boolean(document.getElementById("fg-tool-approval")?.checked ?? true);
      if (!name || !command_template) return this.toast("Provide tool name & command template", "warn");
      await fetch("/api/v1/tools/custom", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, description, command_template, requires_approval }),
      });
      document.getElementById("fg-tool-name").value = "";
      document.getElementById("fg-tool-desc").value = "";
      document.getElementById("fg-tool-cmd").value = "";
      this.toast(`Registered tool '${name}'`, "info");
      this.refreshTab("lab");
    };

    // System & Settings
    const saveSetting = (patch) => {
      this.pulseSys("coding");
      this.telemetry = this.telemetry || {};
      this.telemetry.settings = { ...(this.telemetry.settings || {}), ...patch };
      fetch("/api/v1/system/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      }).catch(() => {});
    };

    // Explicit user-chosen "Research Later" action from Research Lab
    const btnResearchLater = document.getElementById("fg-btn-lab-research-later");
    if (btnResearchLater) {
      btnResearchLater.onclick = async () => {
        const q = (document.getElementById("fg-lab-research-q")?.value || "").trim();
        if (!q) return this.toast("Enter a topic to save for later research", "warn");
        this.reactFrog("overnight", "moon_stars", 0, true);
        try {
          const resp = await fetch("/api/v1/deferred/jobs", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              kind: "research_later",
              priority: "research_later",
              title: q.slice(0, 60),
              payload: { topic: q },
            }),
          });
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          this.toast(`Saved "${q.slice(0, 40)}" to Do Later`, "info");
          this.pollBackgroundStatus?.();
          this.refreshOvernightQueue?.();
        } catch (err) {
          this.toast(`Could not schedule research: ${err.message}`, "error");
        }
      };
    }

    // One-line Notebook Idea -> Python Generator & Runner
    const btnNbIdea = document.getElementById("fg-btn-nb-idea-run");
    if (btnNbIdea) {
      btnNbIdea.onclick = async () => {
        const ideaEl = document.getElementById("fg-nb-idea-input");
        const idea = (ideaEl?.value || "").trim();
        if (!idea) return this.toast("Describe what you want Python to compute", "warn");
        const pose = inferFrogContextFromPrompt(idea);
        this.reactFrog(pose.activity === "thinking" ? "coding" : pose.activity, pose.prop === "magnifier" ? "terminal" : pose.prop, 0, true);
        btnNbIdea.disabled = true;
        btnNbIdea.textContent = "Building...";
        try {
          const r = await fetch("/api/v1/lab/notebook/draft", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ idea, use_cloud: Boolean(this.useCloudForChat) }),
          });
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          const res = await r.json();
          if (res?.code) {
            this.notebookCells = [
              { id: `cell-${Date.now()}`, code: res.code, output: "", isError: false, durationMs: null },
            ];
            this.renderNotebookCells();
            this._skipNextClickFrogReact = true;
            document.getElementById("fg-btn-run-all-cells")?.click();
          }
        } catch (err) {
          this.toast(`Notebook draft failed: ${err.message}`, "error");
        } finally {
          btnNbIdea.disabled = false;
          btnNbIdea.textContent = "Generate & Run";
        }
      };
    }

    // One-line Workflow Idea -> Build & Run (honors edited multi-step builder when loaded via ✎)
    const wfIdeaEl = document.getElementById("fg-wf-idea-input");
    if (wfIdeaEl) {
      wfIdeaEl.addEventListener("input", () => { this._wfLoadedFromCard = null; });
    }
    const btnWfIdea = document.getElementById("fg-btn-wf-idea-run");
    if (btnWfIdea) {
      btnWfIdea.onclick = async () => {
        const idea = (document.getElementById("fg-wf-idea-input")?.value || "").trim();
        const builderSteps = Array.from(document.querySelectorAll("#fg-wf-steps-builder .fg-wf-step-row"))
          .map((row) => ({
            role: row.querySelector(".fg-wf-step-role")?.value || "clone",
            objective: (row.querySelector(".fg-wf-step-obj")?.value || "").trim(),
          }))
          .filter((s) => s.objective);
        if (this._wfLoadedFromCard && builderSteps.length) {
          const wfName = (document.getElementById("fg-wf-name")?.value || this._wfLoadedFromCard.name || "Custom Flow").trim();
          const pose = inferFrogContextFromPrompt(idea || wfName);
          this.reactFrog(pose.activity === "thinking" ? "juggling" : pose.activity, pose.prop === "magnifier" ? "blueprint" : pose.prop, 0, true);
          await this.runLabQuickStart("lab-workflows", { label: wfName, name: wfName, steps: builderSteps });
          this._wfLoadedFromCard = null;
          return;
        }
        if (!idea) return this.toast("Describe your workflow goal first", "warn");
        const pose = inferFrogContextFromPrompt(idea);
        this.reactFrog(pose.activity === "thinking" ? "juggling" : pose.activity, pose.prop === "magnifier" ? "blueprint" : pose.prop, 0, true);
        await this.runLabQuickStart("lab-workflows", {
          label: idea.slice(0, 42),
          name: idea.slice(0, 48),
          steps: [
            { role: "researcher", objective: `Analyze and outline key facts for: ${idea}` },
            { role: "clone", objective: "Produce a crisp actionable summary and next steps from: {{prev.output}}" },
          ],
        });
      };
    }

    // Enter-to-run shortcuts across every Lab simple idea box
    [
      ["fg-lab-research-q", "fg-btn-lab-research"],
      ["fg-explore-topic", "fg-btn-explore-world"],
      ["fg-lab-debate-topic", "fg-btn-lab-debate"],
      ["fg-lab-browser-url", "fg-btn-lab-browser-inline"],
      ["fg-lab-browser-task", "fg-btn-lab-browser-inline"],
      ["fg-nb-idea-input", "fg-btn-nb-idea-run"],
      ["fg-wf-idea-input", "fg-btn-wf-idea-run"],
      ["fg-prm-name", "fg-btn-save-prm"],
      ["fg-prm-text", "fg-btn-save-prm"],
    ].forEach(([inputId, btnId]) => {
      const el = document.getElementById(inputId);
      if (el) {
        el.onkeydown = (e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            document.getElementById(btnId)?.click();
          }
        };
      }
    });

    // Sub-tab switching across Build, Media, Agents, Knowledge, Lab, and System
    this.activateSubtab = (group, targetId) => {
      this.activeSubtabs = this.activeSubtabs || {};
      this.activeSubtabs[group] = targetId;
      const grp = document.querySelector(`[data-subtab-group="${group}"]`);
      if (grp) {
        grp.querySelectorAll("[data-subtab]").forEach((b) => b.classList.toggle("active", b.dataset.subtab === targetId));
      }
      document.querySelectorAll(`[data-subpanel-group="${group}"]`).forEach((p) => {
        p.classList.toggle("active", p.dataset.subpanel === targetId);
      });
      if (group === "system" && targetId === "sys-prompt" && !this.systemPromptDirty) {
        this.loadSystemPrompt();
      }
      if (group === "lab") {
        this.renderLabQuickStarts(targetId);
      }
      if (group === "agents" && targetId === "ag-overview") {
        setTimeout(() => {
          this.syncAgentRooms3D();
          this._agentRooms3D?.resize();
        }, 20);
      }
      if (group === "help") {
        const sEl = document.getElementById("fg-help-search");
        if (sEl && sEl.value) {
          sEl.value = "";
          this.filterHelpEntries("");
        }
      }
      if (typeof this.syncFrogToTab === "function") {
        this.syncFrogToTab(this.activeTab);
      }
    };

    // 3D Frog Rooms controls & drawer toggle
    const isoBtn = document.getElementById("fg-btn-rooms-iso");
    const topBtn = document.getElementById("fg-btn-rooms-top");
    const resetBtn = document.getElementById("fg-btn-rooms-reset");
    const zoomOutBtn = document.getElementById("fg-btn-rooms-zoom-out");
    const zoomInBtn = document.getElementById("fg-btn-rooms-zoom-in");
    if (isoBtn) {
      isoBtn.onclick = () => {
        isoBtn.classList.add("active");
        topBtn?.classList.remove("active");
        this._agentRooms3D?.setCameraPreset("isometric");
      };
    }
    if (topBtn) {
      topBtn.onclick = () => {
        topBtn.classList.add("active");
        isoBtn?.classList.remove("active");
        this._agentRooms3D?.setCameraPreset("top");
      };
    }
    if (zoomOutBtn) {
      zoomOutBtn.onclick = () => {
        if (!this._agentRooms3D) return;
        this._agentRooms3D.targetZoom = Math.max(0.28, this._agentRooms3D.targetZoom * 0.82);
      };
    }
    if (zoomInBtn) {
      zoomInBtn.onclick = () => {
        if (!this._agentRooms3D) return;
        this._agentRooms3D.targetZoom = Math.min(2.65, this._agentRooms3D.targetZoom * 1.22);
      };
    }
    if (resetBtn) {
      resetBtn.onclick = () => {
        isoBtn?.classList.add("active");
        topBtn?.classList.remove("active");
        this._agentRooms3D?.resetCamera();
      };
    }
    const drawerBtn = document.getElementById("fg-btn-toggle-agent-drawer");
    const bottomDrawer = document.getElementById("fg-agent-rooms-bottom");
    if (drawerBtn && bottomDrawer) {
      drawerBtn.onclick = () => {
        this._roomsBottomCollapsed = !this._roomsBottomCollapsed;
        bottomDrawer.classList.toggle("collapsed", this._roomsBottomCollapsed);
        drawerBtn.textContent = this._roomsBottomCollapsed ? "Show Roster & Logs" : "Hide Drawer";
        setTimeout(() => this._agentRooms3D?.resize(), 25);
      };
    }

    // Help search & quick filter clear
    const helpSearch = document.getElementById("fg-help-search");
    const helpClear = document.getElementById("fg-help-search-clear");
    if (helpSearch) {
      helpSearch.oninput = () => this.filterHelpEntries(helpSearch.value);
    }
    if (helpClear) {
      helpClear.onclick = () => {
        if (helpSearch) helpSearch.value = "";
        this.filterHelpEntries("");
        helpSearch?.focus();
      };
    }
    document.querySelectorAll("[data-subtab-group]").forEach((grp) => {
      const group = grp.dataset.subtabGroup;
      grp.querySelectorAll("[data-subtab]").forEach((btn) => {
        btn.addEventListener("click", () => this.activateSubtab(group, btn.dataset.subtab));
      });
    });

    // One-Click Color Theme Engine (6 curated themes + custom accent)
    this.applyTheme = (themeId, persist = true) => {
      const alias = themeId === "dark" ? "neon_pond" : themeId === "light" ? "daylight_lily" : themeId;
      const t = FROGGER_THEMES.find((x) => x.id === alias) || FROGGER_THEMES[0];
      document.documentElement.dataset.theme = t.id;
      document.body.dataset.theme = t.id;
      document.body.classList.toggle("theme-light", t.mode === "light");
      document.documentElement.style.removeProperty("--fg-accent");
      const sel = document.getElementById("fg-set-theme");
      if (sel) sel.value = t.id;
      const acc = document.getElementById("fg-set-accent");
      if (acc) acc.value = t.accent;
      document.querySelectorAll("[data-pick-theme]").forEach((el) => {
        el.classList.toggle("active", el.dataset.pickTheme === t.id);
      });
      if (persist) {
        localStorage.setItem("frogger_theme", t.id);
        localStorage.setItem("frogger_accent", t.accent);
        saveSetting({ theme: t.id, accent_color: t.accent });
        this.toast(`Theme: ${t.name}`, "info");
      }
    };

    const savedTheme = localStorage.getItem("frogger_theme") || "neon_pond";
    this.applyTheme(savedTheme, false);
    const savedAccent = localStorage.getItem("frogger_accent");
    if (savedAccent) {
      document.documentElement.style.setProperty("--fg-accent", savedAccent);
      const acc = document.getElementById("fg-set-accent");
      if (acc) acc.value = savedAccent;
    }
    document.getElementById("fg-set-contrast").checked = localStorage.getItem("frogger_hc") === "1";

    const themePopBtn = document.getElementById("fg-btn-theme-pop");
    const themePop = document.getElementById("fg-theme-popover");
    if (themePopBtn && themePop) {
      themePopBtn.onclick = (e) => {
        e.stopPropagation();
        themePop.classList.toggle("open");
      };
      document.addEventListener("click", (e) => {
        if (!themePop.contains(e.target) && e.target !== themePopBtn) themePop.classList.remove("open");
      });
    }
    document.querySelectorAll("[data-pick-theme]").forEach((btn) => {
      btn.onclick = () => {
        this.applyTheme(btn.dataset.pickTheme, true);
        if (themePop) themePop.classList.remove("open");
      };
    });
    document.getElementById("fg-set-theme").onchange = (e) => this.applyTheme(e.target.value, true);
    const uiRevBtn = document.getElementById("fg-btn-ui-review");
    if (uiRevBtn) uiRevBtn.onclick = () => this.openUiPolishReview();
    document.getElementById("fg-set-accent").oninput = (e) => {
      localStorage.setItem("frogger_accent", e.target.value);
      document.documentElement.style.setProperty("--fg-accent", e.target.value);
      saveSetting({ accent_color: e.target.value });
    };
    document.getElementById("fg-set-contrast").onchange = (e) => {
      localStorage.setItem("frogger_hc", e.target.checked ? "1" : "0");
      document.body.classList.toggle("high-contrast", e.target.checked);
      saveSetting({ high_contrast: e.target.checked });
    };
    document.getElementById("fg-set-safe").onchange = (e) => saveSetting({ safe_filter: e.target.checked });
    const oledSlider = document.getElementById("fg-set-oled-brightness");
    const oledVal = document.getElementById("fg-oled-brightness-val");
    if (oledSlider) {
      oledSlider.oninput = (e) => {
        if (oledVal) oledVal.textContent = `${e.target.value}%`;
      };
      oledSlider.onchange = (e) => {
        const v = Number(e.target.value);
        localStorage.setItem("frogger_oled_brightness", String(v));
        saveSetting({ oled_brightness: v });
        this.toast(`OLED brightness: ${v}%`, "info");
      };
      const savedOled = localStorage.getItem("frogger_oled_brightness");
      if (savedOled !== null) {
        oledSlider.value = savedOled;
        if (oledVal) oledVal.textContent = `${savedOled}%`;
      }
    }
    // System-Wide Prompt editor bindings
    const sysPromptInput = document.getElementById("fg-system-prompt-input");
    const sysPromptSaveBtn = document.getElementById("fg-system-prompt-save");
    const sysPromptResetBtn = document.getElementById("fg-system-prompt-reset");
    if (sysPromptInput) {
      sysPromptInput.oninput = () => this.updateSystemPromptIndicators();
      this.updateSystemPromptIndicators();
    }
    if (sysPromptSaveBtn) {
      sysPromptSaveBtn.onclick = () => this.saveSystemPrompt();
    }
    if (sysPromptResetBtn) {
      sysPromptResetBtn.onclick = () => this.resetSystemPrompt();
    }

    document.getElementById("fg-btn-check-ota").onclick = () => {
      this.pulseSys("thinking");
      fetch("/api/v1/system/ota/status").then(() => {
        this.toast("Checked GitHub OTA manifest", "info");
        this.refreshTab("system");
      });
    };
    document.getElementById("fg-btn-apply-update").onclick = () => {
      this.pulseSys("coding");
      fetch("/api/v1/system/ota/apply", { method: "POST" });
      this.toast("OTA update started", "info");
    };
    document.getElementById("fg-btn-sys-apply-ota").onclick = () => {
      this.pulseSys("coding");
      fetch("/api/v1/system/ota/apply", { method: "POST" });
      this.toast("OTA update started", "info");
    };


    const providerUrls = {
      openai: "https://api.openai.com/v1",
      openrouter: "https://openrouter.ai/api/v1",
      google: "https://generativelanguage.googleapis.com/v1beta/openai",
      anthropic: "https://api.anthropic.com/v1",
      custom: "",
    };
    document.getElementById("fg-cloud-provider").onchange = (e) => {
      const u = providerUrls[e.target.value];
      if (u) document.getElementById("fg-cloud-url").value = u;
    };
    document.getElementById("fg-btn-save-cloud").onclick = async () => {
      const keyVal = document.getElementById("fg-cloud-key").value.trim();
      await fetch("/api/v1/system/cloud", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          cloud_routing_mode: document.getElementById("fg-cloud-mode").value,
          cloud_provider: document.getElementById("fg-cloud-provider").value,
          cloud_base_url: document.getElementById("fg-cloud-url").value.trim(),
          cloud_model: document.getElementById("fg-cloud-model").value.trim(),
          cloud_api_key: keyVal || "__KEEP__",
        }),
      });
      document.getElementById("fg-cloud-key").value = "";
      this.toast("Saved routing & API configuration", "info");
      this.refreshTab("system");
    };
    document.getElementById("fg-btn-clear-cloud").onclick = async () => {
      await fetch("/api/v1/system/cloud", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cloud_routing_mode: "local_only", cloud_api_key: "" }),
      });
      this.useCloudForChat = false;
      if (this.inCall && this.callWs?.readyState === WebSocket.OPEN) {
        this.callWs.send(JSON.stringify({ type: "set_cloud", use_cloud: false }));
      }
      this.toast("Reset to 100% Local Only", "info");
      this.refreshTab("system");
    };

    const lanEnabledEl = document.getElementById("fg-lan-enabled");
    const lanPinReqEl = document.getElementById("fg-lan-require-pin");
    const lanRegenEl = document.getElementById("fg-btn-lan-regen-pin");
    const updateLan = async (payload) => {
      try {
        const resp = await fetch("/api/v1/system/lan", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        this.renderLanPanel(data);
        this.toast(data.lan_enabled ? "Wi-Fi / LAN access enabled" : "Wi-Fi / LAN access disabled", "info");
      } catch (err) {
        this.toast(`LAN update failed: ${err.message}`, "error");
      }
    };
    if (lanEnabledEl) lanEnabledEl.onchange = () => updateLan({ lan_enabled: lanEnabledEl.checked });
    if (lanPinReqEl) lanPinReqEl.onchange = () => updateLan({ require_pin: lanPinReqEl.checked });
    if (lanRegenEl) lanRegenEl.onclick = () => updateLan({ regenerate_pin: true });

    const caModeEl = document.getElementById("fg-computer-access-mode");
    if (caModeEl) {
      caModeEl.onchange = async () => {
        const mode = caModeEl.value;
        try {
          const resp = await fetch("/api/v1/system/computer-access", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mode }),
          });
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          const data = await resp.json();
          this.renderComputerAccessPanel(data.mode);
          const propMap = { full_auto: "terminal", ask_writes: "wrench", read_only: "shield" };
          this.reactFrog("guarding", propMap[data.mode] || "terminal", 2000, true);
          this.toast(`Computer access set to ${data.mode.replace("_", " ")}`, "info");
        } catch (err) {
          this.toast(`Computer access update failed: ${err.message}`, "error");
        }
      };
    }


    document.getElementById("fg-incall-file").onchange = async (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      if (!this.currentChat) await this.newChat();
      const convId = this.currentChat?.id || "";
      if (this.callWs?.readyState === WebSocket.OPEN && convId) {
        this.callWs.send(JSON.stringify({ type: "set_conv", conv_id: convId }));
      }
      const fd = new FormData();
      fd.append("file", f);
      fd.append("scope", "conversation");
      fd.append("conv_id", convId);
      try {
        const resp = await fetch("/api/v1/knowledge/upload", { method: "POST", body: fd });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const doc = await resp.json();
        this.callAttachments.push(doc.title || f.name);
        this.renderInCallBar();
        if (this.callWs?.readyState === WebSocket.OPEN) {
          this.callWs.send(JSON.stringify({ type: "attachment_added", title: doc.title || f.name, doc_id: doc.id, conv_id: convId }));
        }
        this.toast(doc.warning || `Attached '${f.name}' to live call`, doc.warning ? "warn" : "info");
        this.refreshTab("knowledge");
      } catch (err) {
        if (this.callWs?.readyState === WebSocket.OPEN) {
          this.callWs.send(JSON.stringify({ type: "attachment_added", title: f.name, error: err.message, conv_id: convId }));
        }
        this.toast(`In-call attach failed: ${err.message}`, "error");
        this.flashFrogOutcome(false);
      } finally {
        e.target.value = "";
      }
    };
    document.getElementById("fg-incall-agents-btn").onclick = () => { this.switchTab("agents"); this.activateSubtab?.("agents", "ag-overview"); };
    document.getElementById("fg-incall-interrupt").onclick = () => {
      if (this.callWs?.readyState === WebSocket.OPEN) {
        this.callWs.send(JSON.stringify({ type: "interrupt" }));
        this.toast("Interrupted speech", "warn");
      }
    };
    document.getElementById("fg-incall-end").onclick = () => this.stopCall();

    // Voice Call Dock
    const setVoice = (voiceId) => {
      this.selectedVoice = voiceId;
      localStorage.setItem("frogger_voice", voiceId);
      document.getElementById("fg-voice-select").value = voiceId;
      document.getElementById("fg-sys-voice-select").value = voiceId;
      if (this.callWs?.readyState === WebSocket.OPEN) {
        this.callWs.send(JSON.stringify({ type: "set_voice", voice: voiceId }));
      }
      saveSetting({ voice_id: voiceId });
    };
    const togglePtt = () => {
      this.pttMode = !this.pttMode;
      const label = this.pttMode ? "PTT: ON (Hold Space)" : "PTT: OFF";
      document.getElementById("fg-btn-ptt").textContent = label;
      document.getElementById("fg-sys-ptt-btn").textContent = label;
      saveSetting({ ptt_mode: this.pttMode });
    };

    document.getElementById("fg-btn-call").onclick = () => (this.inCall ? this.stopCall() : this.startCall());
    document.getElementById("fg-voice-select").onchange = (e) => setVoice(e.target.value);
    document.getElementById("fg-sys-voice-select").onchange = (e) => setVoice(e.target.value);
    document.getElementById("fg-btn-ptt").onclick = togglePtt;
    document.addEventListener("keydown", (e) => {
      if (e.code === "Space" && this.inCall && this.pttEnabled && !e.repeat) {
        const tag = document.activeElement?.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
        e.preventDefault();
        this.pttActive = true;
        document.getElementById("fg-btn-ptt")?.classList.add("active-cyan");
      }
    });
    document.addEventListener("keyup", (e) => {
      if (e.code === "Space" && this.inCall && this.pttEnabled && this.pttActive) {
        e.preventDefault();
        this.pttActive = false;
        document.getElementById("fg-btn-ptt")?.classList.remove("active-cyan");
        if (this.callWs && this.callWs.readyState === WebSocket.OPEN) {
          this.callWs.send(JSON.stringify({ type: "end_of_speech" }));
        }
      }
    });
    document.getElementById("fg-sys-ptt-btn").onclick = togglePtt;
    document.getElementById("fg-btn-mute").onclick = () => {
      this.isMuted = !this.isMuted;
      document.getElementById("fg-btn-mute").textContent = this.isMuted ? "Unmute" : "Mute";
    };
  }

  toggleCanvas(forceState) {
    const panel = document.getElementById("fg-canvas-panel");
    if (!panel) return;
    const open = typeof forceState === "boolean" ? forceState : !panel.classList.contains("open");
    if (open && this.activeTab !== "chat") this.switchTab("chat");
    panel.classList.toggle("open", open);
    localStorage.setItem("frogger_canvas_open", open ? "1" : "0");
  }

  setCanvasMode(mode) {
    this.canvasMode = mode;
    const ed = document.getElementById("fg-canvas-editor");
    const mdPrev = document.getElementById("fg-canvas-md-preview");
    const prev = document.getElementById("fg-canvas-preview");
    document.getElementById("fg-canvas-mode-code").classList.toggle("active-cyan", mode === "code");
    document.getElementById("fg-canvas-mode-md").classList.toggle("active-cyan", mode === "md");
    document.getElementById("fg-canvas-mode-prev").classList.toggle("active-cyan", mode === "preview");
    ed.style.display = mode === "code" ? "block" : "none";
    mdPrev.style.display = mode === "md" ? "block" : "none";
    prev.style.display = mode === "preview" ? "block" : "none";
    if (mode === "preview") prev.srcdoc = ed.value;
    if (mode === "md") mdPrev.innerHTML = renderMarkdown(ed.value);
  }

  pushCanvasVersion(content) {
    const val = String(content ?? "");
    if (this.canvasHistory[this.canvasVersionIdx] === val) {
      this.updateCanvasVersionUI();
      return;
    }
    this.canvasHistory = this.canvasHistory.slice(0, this.canvasVersionIdx + 1);
    this.canvasHistory.push(val);
    if (this.canvasHistory.length > 30) this.canvasHistory.shift();
    this.canvasVersionIdx = this.canvasHistory.length - 1;
    this.updateCanvasVersionUI();
  }

  stepCanvasVersion(delta) {
    const nextIdx = this.canvasVersionIdx + delta;
    if (nextIdx < 0 || nextIdx >= this.canvasHistory.length) return;
    this.canvasVersionIdx = nextIdx;
    const ed = document.getElementById("fg-canvas-editor");
    if (ed) ed.value = this.canvasHistory[this.canvasVersionIdx] ?? "";
    this.setCanvasMode(this.canvasMode);
    this.updateCanvasVersionUI();
  }

  updateCanvasVersionUI() {
    const lbl = document.getElementById("fg-canvas-version-label");
    const prevBtn = document.getElementById("fg-canvas-ver-prev");
    const nextBtn = document.getElementById("fg-canvas-ver-next");
    const total = Math.max(1, this.canvasHistory.length);
    const cur = Math.min(total, Math.max(1, this.canvasVersionIdx + 1));
    if (lbl) lbl.textContent = `v${cur}/${total}`;
    if (prevBtn) prevBtn.disabled = this.canvasVersionIdx <= 0;
    if (nextBtn) nextBtn.disabled = this.canvasVersionIdx >= this.canvasHistory.length - 1;
  }

  openInCanvas(content, mode = "code", title = null) {
    const ed = document.getElementById("fg-canvas-editor");
    if (ed) ed.value = content;
    const titleEl = document.getElementById("fg-canvas-title");
    if (titleEl) titleEl.textContent = title ? `Canvas · ${title}` : "Canvas";
    this.pushCanvasVersion(content);
    this.switchTab("chat");
    this.toggleCanvas(true);
    this.setCanvasMode(mode);
  }

  openCmdk() {
    const backdrop = document.getElementById("fg-cmdk-backdrop");
    const input = document.getElementById("fg-cmdk-input");
    if (!backdrop || !input) return;
    this.cmdkOpen = true;
    backdrop.classList.add("open");
    this.syncFrogSlot();
    input.value = "";
    this.renderCmdkList("");
    setTimeout(() => input.focus(), 10);
  }

  closeCmdk() {
    this.cmdkOpen = false;
    document.getElementById("fg-cmdk-backdrop")?.classList.remove("open");
    this.syncFrogSlot();
  }

  fuzzyScore(query, target) {
    const q = String(query || "").toLowerCase().trim();
    const t = String(target || "").toLowerCase();
    if (!q) return 1;
    if (t.includes(q)) return 100 - t.indexOf(q);
    let qi = 0;
    for (let ti = 0; ti < t.length && qi < q.length; ti++) {
      if (t[ti] === q[qi]) qi++;
    }
    return qi === q.length ? 20 : 0;
  }

  renderCmdkList(query = "") {
    const listEl = document.getElementById("fg-cmdk-list");
    if (!listEl) return;
    const allItems = [
      // Views
      { group: "Views", label: "Chat Workspace", sub: "View", run: () => this.switchTab("chat") },
      { group: "Views", label: "Build Studio", sub: "View", run: () => this.switchTab("build") },
      { group: "Views", label: "Media Gallery", sub: "View", run: () => this.switchTab("gallery") },
      { group: "Views", label: "Z-Image / Chroma1 Image Studio", sub: "Gallery", run: () => { this.switchTab("gallery"); this.activateSubtab?.("gallery", "gal-img"); } },
      { group: "Views", label: "Wan 2.2 Video Studio", sub: "Gallery", run: () => { this.switchTab("gallery"); this.activateSubtab?.("gallery", "gal-vid"); } },
      { group: "Views", label: "Mago Video Studio (ComfyUI Long-Form)", sub: "Takeover · AGPL-3.0", run: () => this.magoStudioCtrl?.open() },
      { group: "Views", label: "Agent Swarm Mission Control", sub: "View", run: () => this.switchTab("agents") },
      { group: "Views", label: "Knowledge & Persistent Memory", sub: "View", run: () => this.switchTab("knowledge") },
      { group: "Views", label: "Lab & Explore", sub: "View", run: () => this.switchTab("lab") },
      { group: "Views", label: "Python Notebook", sub: "Lab", run: () => { this.switchTab("lab"); this.activateSubtab?.("lab", "lab-notebook"); } },
      { group: "Views", label: "System & Settings", sub: "View", run: () => this.switchTab("system") },
      { group: "Views", label: "Help & User Guide", sub: "F1 / ?", run: () => this.switchTab("help") },
      { group: "Views", label: "Help: All 9 Lab Tools Guide", sub: "Help", run: () => { this.switchTab("help"); this.activateSubtab?.("help", "help-lab"); } },
      { group: "Views", label: "Help: Froggy, Access & Wi-Fi PIN", sub: "Help", run: () => { this.switchTab("help"); this.activateSubtab?.("help", "help-system"); } },
      // Actions
      { group: "Actions", label: "New Chat", sub: "Action", run: () => { this.switchTab("chat"); this.newChat(); } },
      { group: "Actions", label: "Toggle Canvas Panel", sub: "Ctrl+B", run: () => { this.switchTab("chat"); this.toggleCanvas(); } },
      { group: "Actions", label: "Toggle Pure Stillness", sub: "Appearance", run: () => this.stillnessCtrl?.toggle() },
      { group: "Actions", label: this.inCall ? "End Voice Call" : "Start Voice Call", sub: "Voice", run: () => (this.inCall ? this.stopCall() : this.startCall()) },
      { group: "Actions", label: "Edit System Prompt", sub: "Settings", run: () => { this.switchTab("system"); this.activateSubtab?.("system", "sys-prompt"); setTimeout(() => document.getElementById("fg-system-prompt-input")?.focus(), 40); } },
      { group: "Actions", label: "Show UI Polish Review", sub: "Canvas", run: () => this.openUiPolishReview() },
      // Themes
      ...FROGGER_THEMES.map((t) => ({
        group: "Themes",
        label: `Theme: ${t.name}`,
        sub: t.mode.toUpperCase(),
        swatch: t.accent,
        run: () => this.applyTheme(t.id, true),
      })),
      // Recent Chats
      ...(this.chats || []).slice(0, 8).map((c) => ({
        group: "Recent Chats",
        label: c.title || "Untitled Chat",
        sub: c.pinned ? "Pinned" : "Chat",
        run: () => { this.switchTab("chat"); this.selectChat(c.id); },
      })),
    ];

    const matched = allItems
      .map((item) => ({ item, score: this.fuzzyScore(query, `${item.label} ${item.group} ${item.sub}`) }))
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score)
      .map((x) => x.item);

    this.cmdkItems = matched;
    this.cmdkSelectedIdx = 0;

    if (!matched.length) {
      listEl.innerHTML = `<div class="fg-empty-state" style="margin:8px;">No matching commands for "${esc(query)}".</div>`;
      return;
    }

    const grouped = new Map();
    matched.forEach((it, idx) => {
      if (!grouped.has(it.group)) grouped.set(it.group, []);
      grouped.get(it.group).push({ ...it, idx });
    });

    let html = "";
    for (const [grp, items] of grouped.entries()) {
      html += `<div class="fg-cmdk-group">${esc(grp)}</div>`;
      for (const it of items) {
        const dot = it.swatch ? `<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:${it.swatch};margin-right:7px;"></span>` : "";
        html += `<button type="button" class="fg-cmdk-item ${it.idx === 0 ? "active" : ""}" data-cmdk-idx="${it.idx}"><span>${dot}${esc(it.label)}</span><span class="fg-cmdk-item-sub mono">${esc(it.sub)}</span></button>`;
      }
    }
    listEl.innerHTML = html;
    listEl.querySelectorAll("[data-cmdk-idx]").forEach((btn) => {
      btn.onclick = () => this.execCmdkItem(Number(btn.dataset.cmdkIdx));
    });
  }

  highlightCmdkItem() {
    const listEl = document.getElementById("fg-cmdk-list");
    if (!listEl) return;
    listEl.querySelectorAll("[data-cmdk-idx]").forEach((btn) => {
      const isAct = Number(btn.dataset.cmdkIdx) === this.cmdkSelectedIdx;
      btn.classList.toggle("active", isAct);
      if (isAct) btn.scrollIntoView({ block: "nearest" });
    });
  }

  execCmdkItem(idx) {
    const item = this.cmdkItems[idx];
    this.closeCmdk();
    if (item && typeof item.run === "function") item.run();
  }

  updateSlashMenu(rawVal) {
    const menu = document.getElementById("fg-slash-menu");
    if (!menu) return;
    const trimmed = String(rawVal || "").trimStart();
    if (!trimmed.startsWith("/") || trimmed.includes("\n")) {
      menu.classList.remove("open");
      return;
    }
    const token = trimmed.split(/\s+/)[0].toLowerCase();
    const cmds = [
      { cmd: "/think", desc: "Toggle thinking mode" },
      { cmd: "/research", desc: "Run Deep Research on a topic" },
      { cmd: "/canvas", desc: "Open side-by-side Canvas artifact panel" },
      { cmd: "/clear", desc: "Start a fresh chat conversation" },
    ];
    const filtered = cmds.filter((c) => c.cmd.startsWith(token));
    if (!filtered.length || trimmed.includes(" ")) {
      menu.classList.remove("open");
      return;
    }
    menu.innerHTML = filtered
      .map((c) => `<button type="button" class="fg-slash-item" data-slash-cmd="${c.cmd}"><strong class="mono">${c.cmd}</strong><span style="color:var(--fg-muted);font-size:11.5px;">${esc(c.desc)}</span></button>`)
      .join("");
    menu.classList.add("open");
    menu.querySelectorAll("[data-slash-cmd]").forEach((btn) => {
      btn.onclick = () => {
        const inp = document.getElementById("fg-prompt-input");
        const chosen = btn.dataset.slashCmd;
        menu.classList.remove("open");
        if (chosen === "/clear" || chosen === "/canvas") {
          inp.value = chosen;
          this.sendChatMessage();
        } else {
          inp.value = `${chosen} `;
          inp.focus();
        }
      };
    });
  }

  pushTpsSample(tps) {
    const val = Math.max(0, Number(tps) || 0);
    this.tpsHistory.push(val);
    if (this.tpsHistory.length > 24) this.tpsHistory.shift();
    this.renderTpsSparkline();
  }

  flushBackgroundAgentViews() {
    if (this.activeTab !== "agents" || document.hidden) return;
    if (this._tpsDirty) this.renderTpsSparkline();
    if (this._agentsDirty) this.renderAgentList();
    if (this._logsDirty) this.renderAgentLogs();
    if (this._roomsDirty || !this._agentRooms3D) {
      this.syncAgentRooms3D();
    }
    this._agentRooms3D?.resize();
  }

  renderTpsSparkline() {
    if (this.activeTab !== "agents" || document.hidden) {
      this._tpsDirty = true;
      return;
    }
    this._tpsDirty = false;
    const svg = document.getElementById("fg-swarm-tps-sparkline");
    if (!svg) return;
    const data = this.tpsHistory.length >= 2 ? this.tpsHistory : [this.tpsHistory[0] || 0, this.tpsHistory[0] || 0];
    const maxV = Math.max(10, ...data);
    const minV = Math.min(0, ...data);
    const range = Math.max(1, maxV - minV);
    const w = 72;
    const h = 16;
    const pts = data
      .map((v, i) => {
        const x = 2 + (i / Math.max(1, data.length - 1)) * w;
        const y = 19 - ((v - minV) / range) * h;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
    svg.innerHTML = `<polyline fill="none" stroke="var(--fg-accent)" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" points="${pts}" />`;
  }

  bindGlobalShortcuts() {
    window.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && this.activeTab === "chat" && !this.cmdkOpen) {
        e.preventDefault();
        this.sendChatMessage();
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (this.cmdkOpen) this.closeCmdk();
        else this.openCmdk();
      }
      if ((e.ctrlKey || e.metaKey) && e.key === "/" && this.activeTab === "chat") {
        e.preventDefault();
        document.getElementById("fg-prompt-input")?.focus();
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b" && this.activeTab === "chat") {
        e.preventDefault();
        this.toggleCanvas();
      }
      if ((e.ctrlKey || e.metaKey) && e.key === "\\") {
        e.preventDefault();
        this.setSidebarCollapsed(!this.sidebarCollapsed);
      }
      const tag = (document.activeElement?.tagName || "").toUpperCase();
      const inEditable = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || document.activeElement?.isContentEditable;
      if ((e.key === "F1" && !this.cmdkOpen && !this.lightboxMediaId) || (!inEditable && !this.cmdkOpen && !this.lightboxMediaId && e.key === "?" && !e.ctrlKey && !e.metaKey && !e.altKey)) {
        e.preventDefault();
        this.openContextualHelp();
      }
      if (e.key === "Escape") {
        if (this.cmdkOpen) {
          this.closeCmdk();
          return;
        }
        if (this.lightboxMediaId) {
          this.closeMediaLightbox();
          return;
        }
        document.getElementById("fg-slash-menu")?.classList.remove("open");
        if (this.isStreaming) this.abortController?.abort();
        this.setMobileSidebarOpen(false);
      }
    });

    document.addEventListener("visibilitychange", () => {
      document.body.classList.toggle("fg-tab-hidden", document.hidden);
      if (!document.hidden) {
        this.flushBackgroundAgentViews();
        this.wsReconnectAttempts = 0;
        if (!this.eventsWs || this.eventsWs.readyState === WebSocket.CLOSED) {
          this.connectTelemetrySocket();
        }
      }
    });

    window.addEventListener("online", () => {
      this.wsReconnectAttempts = 0;
      if (!this.eventsWs || this.eventsWs.readyState === WebSocket.CLOSED) {
        this.connectTelemetrySocket();
      }
    });
  }

  switchTab(tab) {
    if (tab !== "help") this._lastNonHelpTab = tab;
    this.activeTab = tab;
    this._lastFrogReactAt = Date.now();
    document.querySelectorAll("#fg-sidebar .fg-tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    document.querySelectorAll(".fg-view").forEach((v) => v.classList.toggle("active", v.id === `view-${tab}`));
    this.setMobileSidebarOpen(false);
    document.getElementById("fg-main-col")?.classList.toggle("on-chat", tab === "chat");
    this.updateTopbarTitle();
    this.syncFrogToTab(tab);
    this.syncFrogSlot();
    if (tab === "agents") {
      this.flushBackgroundAgentViews();
      setTimeout(() => {
        this.syncAgentRooms3D();
        this._agentRooms3D?.resize();
      }, 25);
    }
    if (tab === "lab") {
      this.syncLabTuningUI();
      this.refreshAllLabQuickStarts();
    }
    if (tab === "help") {
      const badge = document.getElementById("fg-help-context-badge");
      if (badge) badge.style.display = "none";
      this.renderHelpView();
    }
    this.refreshTab(tab);
  }

  // --- Projects Workspace ---
  getActiveProject() {
    if (!this.activeProjectId) return null;
    return (this.projects || []).find((p) => p.id === this.activeProjectId) || null;
  }

  async loadProjects() {
    try {
      const resp = await fetch("/api/v1/projects");
      if (resp.ok) {
        const data = await resp.json();
        this.projects = Array.isArray(data) ? data : Array.isArray(data?.projects) ? data.projects : [];
      }
    } catch (_) {}
    if (this.activeProjectId && !this.projects.some((p) => p.id === this.activeProjectId)) {
      this.activeProjectId = null;
    }
    this.renderProjectsList();
    this.updateTopbarProjectPill();
  }

  renderProjectsList() {
    const list = document.getElementById("fg-project-list");
    if (!list) return;
    const allActive = !this.activeProjectId ? "active" : "";
    const itemsHtml = [
      `<button type="button" class="fg-proj-item ${allActive}" data-proj-id="">
        <span class="fg-proj-dot"></span>
        <span class="fg-proj-name">All Chats</span>
      </button>`,
      ...(this.projects || []).map(
        (p) => `
        <button type="button" class="fg-proj-item ${this.activeProjectId === p.id ? "active" : ""}" data-proj-id="${esc(p.id)}" title="${esc(p.description || p.name)}">
          <span class="fg-proj-dot"></span>
          <span class="fg-proj-name">${esc(p.name)}</span>
        </button>`
      ),
    ].join("");
    list.innerHTML = itemsHtml;
    list.querySelectorAll("[data-proj-id]").forEach((btn) => {
      btn.onclick = () => this.selectProject(btn.dataset.projId || null);
    });
  }

  updateTopbarProjectPill() {
    const pill = document.getElementById("fg-topbar-project-pill");
    const nameEl = document.getElementById("fg-topbar-project-name");
    if (!pill || !nameEl) return;
    const proj = this.getActiveProject();
    if (proj) {
      nameEl.textContent = proj.name;
      pill.title = proj.description || `Active project: ${proj.name}`;
      pill.style.display = "inline-flex";
    } else {
      pill.style.display = "none";
      nameEl.textContent = "";
    }
  }

  openProjectModal() {
    const bd = document.getElementById("fg-project-modal-backdrop");
    if (!bd) return;
    bd.classList.add("open");
    document.getElementById("fg-proj-name").value = "";
    document.getElementById("fg-proj-desc").value = "";
    document.getElementById("fg-proj-sysprompt").value = "";
    setTimeout(() => document.getElementById("fg-proj-name")?.focus(), 20);
  }

  closeProjectModal() {
    document.getElementById("fg-project-modal-backdrop")?.classList.remove("open");
  }

  async createProjectFromModal() {
    const name = document.getElementById("fg-proj-name")?.value?.trim() || "";
    const description = document.getElementById("fg-proj-desc")?.value?.trim() || "";
    const system_prompt = document.getElementById("fg-proj-sysprompt")?.value?.trim() || "";
    if (!name) {
      this.toast("Enter a project name", "warn");
      document.getElementById("fg-proj-name")?.focus();
      return;
    }
    const btn = document.getElementById("fg-proj-submit");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Creating...";
    }
    try {
      const resp = await fetch("/api/v1/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, description, system_prompt }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const created = await resp.json();
      this.closeProjectModal();
      await this.loadProjects();
      if (created?.id) {
        await this.selectProject(created.id);
      }
      this.toast(`Created project "${name}"`, "info");
    } catch (err) {
      this.toast(`Could not create project: ${err.message}`, "error");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Create Project";
      }
    }
  }

  async selectProject(projectId) {
    this.activeProjectId = projectId || null;
    this.renderProjectsList();
    this.updateTopbarProjectPill();
    const proj = this.getActiveProject();
    const sysInput = document.getElementById("fg-sysprompt-input");
    if (proj && typeof proj.system_prompt === "string" && sysInput) {
      sysInput.value = proj.system_prompt;
      if (this.currentChat && this.currentChat.id !== "local-preview") {
        fetch(`/api/v1/chats/${this.currentChat.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            system_prompt: proj.system_prompt,
            project_id: proj.id,
          }),
        }).catch(() => {});
      }
    }
    const searchQ = document.getElementById("fg-chat-search")?.value || "";
    await this.loadChats(searchQ);
    const kParams = new URLSearchParams({ conv_id: this.currentChat?.id || "" });
    if (this.activeProjectId) kParams.set("project_id", this.activeProjectId);
    const know = await fetch(`/api/v1/knowledge?${kParams.toString()}`)
      .then((r) => (r.ok ? r.json() : null))
      .catch(() => null);
    if (know && know.docs) {
      this.knowledge = know;
      this.renderKnowledgeView();
    }
    this.updateScopeBadge();
  }

  // --- Chat Logic ---
  async loadChats(query = "") {
    const params = new URLSearchParams();
    if (query) params.set("q", query);
    if (this.activeProjectId) params.set("project_id", this.activeProjectId);
    const raw = await fetch(`/api/v1/chats?${params.toString()}`).then((r) => (r.ok ? r.json() : [])).catch(() => []);
    const listArr = Array.isArray(raw) ? raw : [];
    this.chats = this.activeProjectId
      ? listArr.filter((c) => !c.project_id || c.project_id === this.activeProjectId)
      : listArr;
    const list = document.getElementById("fg-chat-list");
    if (!list) return;
    if (!this.chats.length) {
      const emptySig = `empty|${this.activeProjectId || ""}`;
      if (this._lastChatListSig === emptySig) return;
      this._lastChatListSig = emptySig;
      list.innerHTML = `<div class="fg-empty-state">${this.activeProjectId ? "No chats in this project." : "No chats yet."}</div>`;
      return;
    }
    const chatListSig = `${this.activeProjectId || ""}|${this.currentChat?.id || ""}|` +
      this.chats.map((c) => `${c.id}:${c.pinned ? 1 : 0}:${c.title || ""}`).join("\n");
    if (this._lastChatListSig === chatListSig && list.children.length > 0) {
      return;
    }
    this._lastChatListSig = chatListSig;
    list.innerHTML = this.chats
      .map(
        (c) => `
        <div class="fg-chat-item ${this.currentChat?.id === c.id ? "active" : ""}" data-id="${esc(c.id)}">
          <span class="fg-chat-item-title">${c.pinned ? "📌 " : ""}${esc(c.title)}</span>
          <div class="fg-chat-item-btns">
            <button class="fg-icon-btn ${c.pinned ? "pinned" : ""}" data-pin="${esc(c.id)}" title="Pin/Unpin">★</button>
            <button class="fg-icon-btn" data-ren="${esc(c.id)}" title="Rename">✎</button>
            <button class="fg-icon-btn" data-del="${esc(c.id)}" title="Delete">✕</button>
          </div>
        </div>`
      )
      .join("");
    list.querySelectorAll(".fg-chat-item").forEach((el) => {
      el.onclick = async (e) => {
        const pinId = e.target.dataset.pin;
        const renId = e.target.dataset.ren;
        const delId = e.target.dataset.del;
        if (pinId) {
          const target = this.chats.find((x) => x.id === pinId);
          await fetch(`/api/v1/chats/${pinId}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ pinned: target?.pinned ? 0 : 1 }),
          });
          this.loadChats(document.getElementById("fg-chat-search").value);
        } else if (renId) {
          e.stopPropagation();
          const target = this.chats.find((x) => x.id === renId);
          const titleSpan = el.querySelector(".fg-chat-item-title");
          if (!titleSpan || el.querySelector(".fg-chat-rename-input")) return;
          const origTitle = target?.title || "";
          const inp = document.createElement("input");
          inp.type = "text";
          inp.className = "fg-input fg-chat-rename-input";
          inp.value = origTitle;
          inp.style.cssText = "width:100%;padding:2px 6px;font-size:12px;height:24px;";
          titleSpan.replaceWith(inp);
          inp.focus();
          inp.select();
          let settled = false;
          const finishRename = async (save) => {
            if (settled) return;
            settled = true;
            const next = inp.value.trim();
            if (save && next && next !== origTitle) {
              await fetch(`/api/v1/chats/${renId}`, {
                method: "PATCH",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ title: next }),
              });
            }
            this.loadChats(document.getElementById("fg-chat-search")?.value || "");
          };
          inp.onclick = (ev) => ev.stopPropagation();
          inp.onkeydown = (ev) => {
            ev.stopPropagation();
            if (ev.key === "Enter") { ev.preventDefault(); finishRename(true); }
            else if (ev.key === "Escape") { ev.preventDefault(); finishRename(false); }
          };
          inp.onblur = () => finishRename(true);
        } else if (delId) {
          await fetch(`/api/v1/chats/${delId}`, { method: "DELETE" });
          this.toast("Deleted conversation", "info");
          this.bootstrapData();
        } else {
          if (this.activeTab !== "chat") this.switchTab("chat");
          this.selectChat(el.dataset.id);
          this.setMobileSidebarOpen(false);
        }
      };
    });
  }

  async newChat() {
    const proj = this.getActiveProject();
    const payload = { title: "New Chat" };
    if (proj) {
      payload.project_id = proj.id;
      if (proj.system_prompt) payload.system_prompt = proj.system_prompt;
    }
    const conv = await fetch("/api/v1/chats", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }).then((r) => r.json());
    await this.loadChats();
    await this.selectChat(conv.id);
    document.getElementById("fg-prompt-input")?.focus();
  }

  async selectChat(convId) {
    const resp = await fetch(`/api/v1/chats/${convId}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    this.currentChat = await resp.json();
    document.getElementById("fg-chat-model").value = this.currentChat.model_id || "qwen4-35b-a3b";
    document.getElementById("fg-chat-temp").value = this.currentChat.temperature ?? 0.7;
    document.getElementById("fg-chat-kmode").value = this.currentChat.knowledge_mode || "web_and_local";
    document.getElementById("fg-chat-think").value = this.currentChat.reasoning_mode || "standard";
    document.getElementById("fg-chat-mtp").checked = Boolean(this.currentChat.mtp_enabled);
    document.getElementById("fg-sysprompt-input").value = this.currentChat.system_prompt || "";
    this.updateTopbarTitle();
    this.setMobileSidebarOpen(false);
    this.renderMessages();
    const existing = this.chats.find((c) => c.id === this.currentChat?.id);
    if (existing && existing.title === this.currentChat.title && document.querySelectorAll("#fg-chat-list .fg-chat-item").length === this.chats.length) {
      document.querySelectorAll("#fg-chat-list .fg-chat-item").forEach((el) => {
        el.classList.toggle("active", el.dataset.id === this.currentChat.id);
      });
      this._lastChatListSig = `${this.activeProjectId || ""}|${this.currentChat?.id || ""}|` +
        this.chats.map((c) => `${c.id}:${c.pinned ? 1 : 0}:${c.title || ""}`).join("\n");
    } else {
      this.loadChats(document.getElementById("fg-chat-search")?.value || "");
    }
    this.updateScopeBadge();
    this.syncComposerBusyState();
  }

  renderMessages() {
    const box = document.getElementById("fg-messages");
    const msgs = this.currentChat?.messages || [];
    const hasMsgs = msgs.length > 0;
    const regenBtn = document.getElementById("fg-btn-regen");
    const contBtn = document.getElementById("fg-btn-continue");
    if (regenBtn) regenBtn.style.display = hasMsgs ? "inline-flex" : "none";
    if (contBtn) contBtn.style.display = hasMsgs ? "inline-flex" : "none";
    if (!hasMsgs) {
      const proj = this.getActiveProject();
      box.innerHTML = `
        <div class="fg-empty-state fg-chat-empty">
          <h2 class="fg-empty-heading">How can I help?</h2>
          <p class="fg-empty-sub">${proj ? `Working in ${esc(proj.name)} · Local-first intelligence.` : "Local-first intelligence on your Frogger workstation."}</p>
          <div class="fg-quickstart-row">
            <button type="button" class="fg-quickstart-chip" data-qs="build">Build a mini-app</button>
            <button type="button" class="fg-quickstart-chip" data-qs="research">Deep Research my docs</button>
            <button type="button" class="fg-quickstart-chip" data-qs="python">Run Python</button>
            <button type="button" class="fg-quickstart-chip" data-qs="debate">Debate a decision</button>
          </div>
        </div>`;
      box.querySelectorAll("[data-qs]").forEach((btn) => {
        btn.onclick = () => {
          const action = btn.dataset.qs;
          if (action === "build") {
            this.switchTab("build");
            this.activateSubtab?.("build", "build-prompt");
            document.getElementById("fg-build-prompt")?.focus();
          } else if (action === "research") {
            this.switchTab("lab");
            this.activateSubtab?.("lab", "lab-research");
            const rq = document.getElementById("fg-lab-research-q");
            if (rq) {
              if (!rq.value.trim()) rq.placeholder = "Ask a deep research question across your local docs & web...";
              rq.focus();
            }
          } else if (action === "python") {
            this.switchTab("lab");
            this.activateSubtab?.("lab", "lab-notebook");
            setTimeout(() => document.querySelector("#fg-nb-cells textarea")?.focus(), 40);
          } else if (action === "debate") {
            this.switchTab("lab");
            this.activateSubtab?.("lab", "lab-debate");
            document.getElementById("fg-lab-debate-topic")?.focus();
          }
        };
      });
      return;
    }
    box.innerHTML = msgs
      .map((m) => {
        const isEditing = this.editingMsgId === m.id;
        const thinkHtml = m.thinking
          ? `<details class="fg-think-box" ${m.id === "tmp-a" ? "open" : ""}><summary>Thinking</summary><div style="margin-top:6px;white-space:pre-wrap;">${esc(m.thinking)}</div></details>`
          : "";
        const cites = m.citations || [];
        const citesHtml = cites.length
          ? `<div class="fg-citations">${cites
              .map((c, i) => `<button type="button" class="fg-cite-chip" data-cite-msg="${esc(m.id)}" data-cite-idx="${i}">[${i + 1}] ${esc(c.title)}</button>`)
              .join("")}</div><div class="fg-cite-preview" id="cite-prev-${esc(m.id)}" style="display:none;"></div>`
          : "";
        const bodyHtml = isEditing
          ? `<textarea class="fg-textarea" id="fg-edit-ta-${esc(m.id)}" rows="3" style="width:100%;">${esc(m.content)}</textarea>
             <div style="display:flex;gap:6px;margin-top:6px;">
               <button class="fg-pill primary" data-save-edit="${esc(m.id)}">Save</button>
               ${m.role === "user" ? `<button class="fg-pill active-cyan" data-save-resend="${esc(m.id)}">Save & Resend</button>` : ""}
               <button class="fg-pill" data-cancel-edit="1">Cancel</button>
             </div>`
          : `<div class="fg-msg-body">${renderMarkdown(m.content)}</div>`;

        const steerBadgeHtml = m.steered
          ? `<span class="fg-msg-steer-badge">STEER</span>`
          : "";
        const toolResults = Array.isArray(m.tool_results) ? m.tool_results : [];
        const toolsHtml = toolResults.length
          ? toolResults
              .map((tr, idx) => {
                const cid = tr?.call_id || `tr-${m.id}-${idx}`;
                return `<div class="fg-tool-slot" data-tool-call-id="${esc(cid)}">${this.renderToolResultBadgeHtml(tr)}</div>`;
              })
              .join("")
          : "";
        const artifactVal = Array.isArray(m.artifacts) && m.artifacts.length ? m.artifacts[0] : m.artifact || "";
        const artifactChipHtml = artifactVal
          ? `<div class="fg-artifact-card"><button type="button" class="fg-artifact-open-btn" data-open-artifact="${esc(m.id)}">✦ Open Artifact in Canvas</button></div>`
          : "";
        return `
          <div class="fg-msg ${m.role}${m.steered ? " is-steered" : ""}" data-msg-id="${esc(m.id)}">
            ${steerBadgeHtml}
            ${thinkHtml}
            ${toolsHtml}
            ${bodyHtml}
            ${artifactChipHtml}
            ${citesHtml}
            <div class="fg-msg-actions">
              <button data-copy-msg="${esc(m.id)}">Copy</button>
              <button data-edit-msg="${esc(m.id)}">Edit</button>
              ${m.role === "assistant" ? `<button data-regen-msg="${esc(m.id)}">Regenerate</button>` : ""}
              <button data-branch-msg="${esc(m.id)}">Branch</button>
              <button data-canvas="${esc(m.id)}">Open in Canvas</button>
              <button class="${m.reaction === "up" ? "active" : ""}" data-react="${esc(m.id)}" data-val="up">👍</button>
              <button class="${m.reaction === "down" ? "active" : ""}" data-react="${esc(m.id)}" data-val="down">👎</button>
            </div>
          </div>`;
      })
      .join("");

    // Bind code block copy & Open in Canvas buttons
    box.querySelectorAll("[data-copy-code]").forEach((btn) => {
      btn.onclick = () => {
        const codeEl = btn.closest(".fg-code-block")?.querySelector("code");
        if (codeEl) {
          navigator.clipboard.writeText(codeEl.textContent);
          btn.textContent = "Copied!";
          setTimeout(() => (btn.textContent = "Copy"), 1200);
        }
      };
    });
    box.querySelectorAll("[data-code-canvas]").forEach((btn) => {
      btn.onclick = () => {
        const codeEl = btn.closest(".fg-code-block")?.querySelector("code");
        if (codeEl) {
          const lang = (btn.dataset.codeLang || "").toLowerCase();
          const mode = lang === "html" || lang === "svg" ? "preview" : lang === "md" || lang === "markdown" ? "md" : "code";
          this.openInCanvas(codeEl.textContent, mode);
        }
      };
    });
    // Citation chips
    box.querySelectorAll("[data-cite-msg]").forEach((btn) => {
      btn.onclick = () => {
        const msg = msgs.find((x) => x.id === btn.dataset.citeMsg);
        const cite = msg?.citations?.[Number(btn.dataset.citeIdx)];
        const prev = document.getElementById(`cite-prev-${btn.dataset.citeMsg}`);
        if (cite && prev) {
          prev.style.display = "block";
          prev.innerHTML = `<strong>${esc(cite.title)}</strong><div style="margin-top:4px;">${esc(cite.snippet || "")}</div>`;
        }
      };
    });
    // Message actions
    box.querySelectorAll("[data-copy-msg]").forEach((b) => {
      b.onclick = () => {
        const found = msgs.find((x) => x.id === b.dataset.copyMsg);
        if (found) {
          navigator.clipboard.writeText(found.content);
          this.toast("Message copied", "info");
        }
      };
    });
    box.querySelectorAll("[data-edit-msg]").forEach((b) => {
      b.onclick = () => {
        this.editingMsgId = b.dataset.editMsg;
        this.renderMessages();
      };
    });
    box.querySelectorAll("[data-cancel-edit]").forEach((b) => {
      b.onclick = () => {
        this.editingMsgId = null;
        this.renderMessages();
      };
    });
    box.querySelectorAll("[data-save-edit]").forEach((b) => {
      b.onclick = async () => {
        const id = b.dataset.saveEdit;
        const val = document.getElementById(`fg-edit-ta-${id}`)?.value ?? "";
        await fetch(`/api/v1/messages/${id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ content: val }),
        });
        this.editingMsgId = null;
        await this.selectChat(this.currentChat.id);
      };
    });
    box.querySelectorAll("[data-save-resend]").forEach((b) => {
      b.onclick = async () => {
        const id = b.dataset.saveResend;
        const val = document.getElementById(`fg-edit-ta-${id}`)?.value ?? "";
        await fetch(`/api/v1/messages/${id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ content: val }),
        });
        this.editingMsgId = null;
        await this.selectChat(this.currentChat.id);
        await this.sendChatMessage(null, { regenerateMsgId: id });
      };
    });
    box.querySelectorAll("[data-regen-msg]").forEach((b) => {
      b.onclick = () => this.sendChatMessage(null, { regenerateMsgId: b.dataset.regenMsg });
    });
    box.querySelectorAll("[data-branch-msg]").forEach((b) => {
      b.onclick = async () => {
        const branched = await fetch(`/api/v1/chats/${this.currentChat.id}/branch`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ up_to_msg_id: b.dataset.branchMsg }),
        }).then((r) => r.json());
        this.toast("Created conversation branch", "info");
        await this.loadChats();
        await this.selectChat(branched.id);
      };
    });
    box.querySelectorAll("[data-open-artifact]").forEach((b) => {
      b.onclick = () => {
        const found = msgs.find((x) => x.id === b.dataset.openArtifact);
        const art = Array.isArray(found?.artifacts) && found.artifacts.length ? found.artifacts[0] : found?.artifact || "";
        if (art) {
          const mode = /^\s*(<!doctype|<html|<svg|<style|<div)/i.test(art) ? "preview" : "code";
          this.openInCanvas(art, mode);
        }
      };
    });
    box.querySelectorAll("[data-canvas]").forEach((b) => {
      b.onclick = () => {
        const found = msgs.find((x) => x.id === b.dataset.canvas);
        if (found) {
          this.openInCanvas(found.content, "md");
        }
      };
    });
    box.querySelectorAll("[data-react]").forEach((b) => {
      b.onclick = async () => {
        await fetch(`/api/v1/messages/${b.dataset.react}/reaction`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reaction: b.dataset.val }),
        });
        await this.selectChat(this.currentChat.id);
      };
    });
    // Bind interactive tool cards (lightbox, live preview, Canvas, approvals, studio handoffs)
    box.querySelectorAll(".fg-msg").forEach((msgEl) => this.bindToolCardActions(msgEl));
    box.scrollTop = box.scrollHeight;
  }

  async sendChatMessage(overridePrompt = null, opts = {}) {
    const input = document.getElementById("fg-prompt-input");
    const regenerateMsgId = opts.regenerateMsgId || null;
    let prompt = regenerateMsgId ? "" : (overridePrompt ?? input.value).trim();
    document.getElementById("fg-slash-menu")?.classList.remove("open");
    if (!regenerateMsgId && !prompt) return;

    // Handle composer slash commands (/think, /research, /canvas, /clear)
    if (!regenerateMsgId && prompt.startsWith("/")) {
      const m = prompt.match(/^\/([a-z]+)(?:\s+([\s\S]*))?$/i);
      if (m) {
        const cmd = m[1].toLowerCase();
        const rest = (m[2] || "").trim();
        if (cmd === "clear") {
          if (!overridePrompt) input.value = "";
          await this.newChat();
          this.toast("Started fresh conversation", "info");
          return;
        }
        if (cmd === "canvas") {
          if (!overridePrompt) input.value = "";
          if (rest) this.openInCanvas(rest, "code");
          else this.toggleCanvas(true);
          return;
        }
        if (cmd === "research") {
          if (!overridePrompt) input.value = "";
          if (rest) {
            document.getElementById("fg-lab-research-q").value = rest;
            this.switchTab("lab");
            this.activateSubtab?.("lab", "lab-research");
            document.getElementById("fg-btn-lab-research").click();
          } else {
            this.switchTab("lab");
            this.activateSubtab?.("lab", "lab-research");
            document.getElementById("fg-lab-research-q")?.focus();
          }
          return;
        }
        if (cmd === "think") {
          const thinkSel = document.getElementById("fg-chat-think");
          const nextMode = rest.toLowerCase().startsWith("hard")
            ? "think_hard"
            : thinkSel.value === "standard"
            ? "think"
            : "standard";
          thinkSel.value = nextMode;
          thinkSel.dispatchEvent(new Event("change"));
          this.toast(`Reasoning mode: ${nextMode}`, "info");
          const cleanRest = rest.toLowerCase().startsWith("hard") ? rest.slice(4).trim() : rest;
          if (!cleanRest) {
            if (!overridePrompt) input.value = "";
            return;
          }
          prompt = cleanRest;
        }
      }
    }

    if (!this.currentChat) return;
    if (!overridePrompt && !regenerateMsgId) input.value = "";

    const activeAgents = this.getActiveAgents();
    if (!regenerateMsgId && !opts.fromQueue && (this.isStreaming || activeAgents.length > 0)) {
      const steerId = `steer-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      const steerMsg = { id: `tmp-${steerId}`, role: "user", content: prompt, steered: true };
      this.currentChat.messages.push(steerMsg);
      const box = document.getElementById("fg-messages");
      if (box) {
        const bubble = document.createElement("div");
        bubble.className = "fg-msg user is-steered";
        bubble.dataset.msgId = steerMsg.id;
        bubble.innerHTML = `<span class="fg-msg-steer-badge">STEER</span><div class="fg-msg-body">${renderMarkdown(prompt)}</div>`;
        box.appendChild(bubble);
        box.scrollTop = box.scrollHeight;
      }

      const shouldQueue = Boolean(this.isStreaming);
      if (shouldQueue) {
        this.pendingQueue.push({ id: steerId, text: prompt, mode: this.steerMode });
        this.renderSteerQueueBar();
      }

      try {
        const resp = await fetch(`/api/v1/chats/${encodeURIComponent(this.currentChat.id)}/steer`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            message: prompt,
            prompt,
            content: prompt,
            mode: this.steerMode,
          }),
        });
        const data = resp.ok ? await resp.json().catch(() => ({})) : {};
        const wasSteered = Boolean(data?.consumed || data?.injected || (Array.isArray(data?.steered_agents) && data.steered_agents.length > 0));
        const wasQueued = Boolean(data?.queued || data?.queued_for_stream);
        if (shouldQueue && wasSteered && !wasQueued) {
          this.pendingQueue = this.pendingQueue.filter((q) => q.id !== steerId);
          this.renderSteerQueueBar();
        } else if (!shouldQueue && wasQueued) {
          this.pendingQueue.push({ id: steerId, text: prompt, mode: this.steerMode });
          this.renderSteerQueueBar();
        }
        this.toast(shouldQueue ? "Steer context sent & queued" : "Steered active agents", "info");
      } catch (_) {
        if (!shouldQueue) {
          this.pendingQueue.push({ id: steerId, text: prompt, mode: this.steerMode });
          this.renderSteerQueueBar();
        }
        this.toast("Queued follow-up for next turn", "info");
      }
      this.syncComposerBusyState();
      return;
    }

    if (!regenerateMsgId) {
      this.currentChat.messages.push({ id: "tmp-u", role: "user", content: prompt });
    } else {
      const idx = this.currentChat.messages.findIndex((m) => m.id === regenerateMsgId);
      if (idx >= 0) this.currentChat.messages.splice(idx);
    }
    const streamMsg = { id: "tmp-a", role: "assistant", content: "", thinking: "", citations: [], artifact: "", tool_results: [] };
    this.currentChat.messages.push(streamMsg);
    this.renderMessages();

    const getStreamEl = () => document.querySelector('[data-msg-id="tmp-a"]');
    const box = document.getElementById("fg-messages");
    this.abortController = new AbortController();
    this.isStreaming = true;
    document.getElementById("fg-btn-stop").style.display = "inline-flex";
    this.syncComposerBusyState();
    const ctxPose = inferFrogContextFromPrompt(prompt);
    this.updateMascotVisuals({ activity: "thinking", prop: ctxPose.prop, glance_at_user: true });

    let rafId = null;
    let mdThrottleTimer = null;
    let lastMdRenderAt = 0;
    let contentDirty = false;
    let thinkingDirty = false;
    let wasAborted = false;
    const MD_THROTTLE_MS = 50;
    const flushStreamRender = (forceFinal = false) => {
      rafId = null;
      if (forceFinal && mdThrottleTimer) {
        clearTimeout(mdThrottleTimer);
        mdThrottleTimer = null;
      }
      const streamEl = getStreamEl();
      if (!streamEl) return;
      const nearBottom = box ? box.scrollHeight - box.scrollTop - box.clientHeight < 96 : true;
      let didWrite = false;
      if (thinkingDirty && streamMsg.thinking) {
        let tb = streamEl.querySelector(".fg-think-box");
        if (!tb) {
          tb = document.createElement("details");
          tb.className = "fg-think-box";
          tb.open = true;
          tb.innerHTML = `<summary>Thinking</summary><div style="margin-top:6px;white-space:pre-wrap;"></div>`;
          streamEl.prepend(tb);
        }
        const thinkBody = tb.querySelector("div");
        if (thinkBody) thinkBody.textContent = streamMsg.thinking;
        thinkingDirty = false;
        didWrite = true;
      }
      if (contentDirty || forceFinal) {
        const now = performance.now();
        if (forceFinal || now - lastMdRenderAt >= MD_THROTTLE_MS) {
          const bodyEl = streamEl.querySelector(".fg-msg-body");
          if (bodyEl) {
            bodyEl.innerHTML = renderMarkdown(streamMsg.content) + (forceFinal ? "" : '<span class="fg-stream-caret"></span>');
            didWrite = true;
          }
          lastMdRenderAt = now;
          contentDirty = false;
        } else if (!mdThrottleTimer) {
          const wait = Math.max(8, MD_THROTTLE_MS - (now - lastMdRenderAt));
          mdThrottleTimer = setTimeout(() => {
            mdThrottleTimer = null;
            scheduleStreamRender();
          }, wait);
        }
      }
      if (didWrite && box && nearBottom) box.scrollTop = box.scrollHeight;
    };
    const scheduleStreamRender = () => {
      if (rafId === null) rafId = requestAnimationFrame(() => flushStreamRender(false));
    };

    const canvasPanel = document.getElementById("fg-canvas-panel");
    const canvasEd = document.getElementById("fg-canvas-code") || document.getElementById("fg-canvas-editor");
    const canvasVal = canvasEd?.value || "";
    const canvasContext =
      canvasPanel?.classList.contains("open") && canvasVal.trim()
        ? { mode: this.canvasMode || "code", content: canvasVal }
        : null;
    let artifactOpened = false;
    let artifactPreviewTimer = null;
    let artifactStorageTimer = null;
    let artifactExplicitMode = null;
    const flushCanvasStorage = () => {
      if (artifactStorageTimer) {
        clearTimeout(artifactStorageTimer);
        artifactStorageTimer = null;
      }
      if (this.canvasPinned && streamMsg.artifact) {
        try {
          localStorage.setItem("frogger_canvas_content", streamMsg.artifact);
        } catch {}
      }
    };
    const scheduleCanvasStorageSave = () => {
      if (!this.canvasPinned) return;
      if (artifactStorageTimer) clearTimeout(artifactStorageTimer);
      artifactStorageTimer = setTimeout(() => {
        artifactStorageTimer = null;
        try {
          localStorage.setItem("frogger_canvas_content", streamMsg.artifact);
        } catch {}
      }, 300);
    };
    const findToolSlot = (streamEl, callId) => {
      if (!streamEl || !callId) return null;
      const slots = streamEl.querySelectorAll(".fg-tool-slot");
      for (const s of slots) {
        if (s.dataset.toolCallId === String(callId)) return s;
      }
      return null;
    };
    const ensureToolSlot = (streamEl, callId) => {
      let slot = findToolSlot(streamEl, callId);
      if (!slot && streamEl) {
        slot = document.createElement("div");
        slot.className = "fg-tool-slot";
        if (callId) slot.dataset.toolCallId = String(callId);
        const bodyEl = streamEl.querySelector(".fg-msg-body");
        if (bodyEl) streamEl.insertBefore(slot, bodyEl);
        else streamEl.appendChild(slot);
      }
      return slot;
    };

    try {
      const reqBody = {
        conv_id: this.currentChat.id,
        prompt,
        regenerate_msg_id: regenerateMsgId,
        mode: document.getElementById("fg-chat-think").value || "chat",
        effort: this.chatEffort || this.effortDial?.getValue() || "balanced",
        use_cloud: Boolean(this.useCloudForChat),
      };
      if (canvasContext) reqBody.canvas_context = canvasContext;
      if (this.activeProjectId) reqBody.project_id = this.activeProjectId;

      const resp = await fetch("/api/v1/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: this.abortController.signal,
        body: JSON.stringify(reqBody),
      });
      if (!resp.ok) {
        let errDetail = `HTTP ${resp.status}`;
        try {
          const errText = await resp.text();
          if (errText) {
            try {
              const errJson = JSON.parse(errText);
              errDetail = errJson.detail || errJson.error || errDetail;
            } catch (_) {
              errDetail = `${errDetail}: ${errText.slice(0, 160)}`;
            }
          }
        } catch (_) {}
        throw new Error(errDetail);
      }
      if (!resp.body) throw new Error("Empty response stream");

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split("\n\n");
        buf = lines.pop() || "";
        for (const chunk of lines) {
          if (!chunk.startsWith("data: ")) continue;
          const ev = JSON.parse(chunk.slice(6));
          if (ev.type === "meta") {
            streamMsg.citations = ev.citations || [];
          } else if (ev.type === "thinking") {
            streamMsg.thinking += ev.delta;
            thinkingDirty = true;
            scheduleStreamRender();
          } else if (ev.type === "artifact") {
            const piece = ev.delta ?? ev.content ?? "";
            if (ev.replace === true) {
              streamMsg.artifact = piece;
            } else {
              streamMsg.artifact += piece;
            }
            const ed = document.getElementById("fg-canvas-code") || document.getElementById("fg-canvas-editor");
            if (!artifactOpened) {
              artifactOpened = true;
              this.toggleCanvas(true);
            }
            if (ev.title) {
              const titleEl = document.getElementById("fg-canvas-title");
              if (titleEl) titleEl.textContent = `Canvas · ${ev.title}`;
            }
            if (ed) {
              ed.value = streamMsg.artifact;
              scheduleCanvasStorageSave();
            }
            if (ev.mode && (ev.mode === "preview" || ev.mode === "code" || ev.mode === "md")) {
              artifactExplicitMode = ev.mode;
              this.setCanvasMode(ev.mode);
            }
            if (!artifactPreviewTimer) {
              artifactPreviewTimer = setTimeout(() => {
                artifactPreviewTimer = null;
                this.syncLiveArtifactPreview(streamMsg.artifact);
              }, 140);
            }
          } else if (ev.type === "tool_start") {
            const callId = ev.call_id || `call-${Date.now()}-${streamMsg.tool_results.length}`;
            const runningEv = { ...ev, call_id: callId, status: "running" };
            streamMsg.tool_results.push(runningEv);
            const streamEl = getStreamEl();
            if (streamEl) {
              const nearBottom = box ? box.scrollHeight - box.scrollTop - box.clientHeight < 96 : true;
              const slotEl = ensureToolSlot(streamEl, callId);
              if (slotEl) {
                slotEl.innerHTML = this.renderToolResultBadgeHtml(runningEv);
              }
              if (box && nearBottom) box.scrollTop = box.scrollHeight;
            }
          } else if (ev.type === "tool_result") {
            const callId = ev.call_id || `call-${Date.now()}-${streamMsg.tool_results.length}`;
            const normalizedEv = { ...ev, call_id: callId };
            const existingIdx = streamMsg.tool_results.findIndex((t) => t?.call_id === callId);
            if (existingIdx >= 0) streamMsg.tool_results[existingIdx] = normalizedEv;
            else streamMsg.tool_results.push(normalizedEv);
            const streamEl = getStreamEl();
            if (streamEl) {
              const nearBottom = box ? box.scrollHeight - box.scrollTop - box.clientHeight < 96 : true;
              const slotEl = ensureToolSlot(streamEl, callId);
              if (slotEl) {
                slotEl.innerHTML = this.renderToolResultBadgeHtml(normalizedEv);
                this.bindToolCardActions(slotEl);
              }
              if (box && nearBottom) box.scrollTop = box.scrollHeight;
            }
          } else if (ev.type === "feature_handoff") {
            if (ev.auto_switch) {
              this.handleFeatureHandoff(ev);
            } else {
              const streamEl = getStreamEl();
              if (streamEl) {
                const slotEl = ev.call_id ? findToolSlot(streamEl, ev.call_id) : null;
                const existingBtn = slotEl?.querySelector("[data-tool-handoff]");
                if (existingBtn) {
                  existingBtn.setAttribute("data-tool-handoff", JSON.stringify(ev));
                  if (ev.label) existingBtn.textContent = ev.label;
                  this.bindToolCardActions(slotEl);
                } else {
                  const targetSlot = slotEl || ensureToolSlot(streamEl, ev.call_id || `handoff-${Date.now()}`);
                  if (targetSlot) {
                    const label = ev.label || this.formatHandoffLabel(ev);
                    const btnHtml = `<div class="fg-tool-handoff-row"><button type="button" class="fg-tool-handoff-btn" data-tool-handoff="${esc(JSON.stringify(ev))}">${esc(label)}</button></div>`;
                    targetSlot.insertAdjacentHTML("beforeend", btnHtml);
                    this.bindToolCardActions(targetSlot);
                  }
                }
              }
            }
          } else if (ev.type === "steer_consumed") {
            const notes = Array.isArray(ev.notes) ? ev.notes : [];
            if (notes.length) {
              const noteSet = new Set(notes.map((n) => String(n).trim()));
              this.pendingQueue = this.pendingQueue.filter((q) => !noteSet.has(String(q.text || "").trim()));
              this.renderSteerQueueBar();
              this.toast(`Applied ${notes.length} steer note${notes.length === 1 ? "" : "s"}`, "info");
            }
          } else if (ev.type === "unconsumed_steers") {
            const notes = Array.isArray(ev.notes) ? ev.notes : [];
            if (notes.length) {
              const existing = new Set(this.pendingQueue.map((q) => String(q.text || "").trim()));
              for (const n of notes) {
                const clean = String(n || "").trim();
                if (clean && !existing.has(clean)) {
                  this.pendingQueue.push({
                    id: `unconsumed-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                    text: clean,
                    mode: this.steerMode,
                  });
                  existing.add(clean);
                }
              }
              this.renderSteerQueueBar();
            }
          } else if (ev.type === "delta") {
            streamMsg.content += ev.delta;
            contentDirty = true;
            if (this.mascotState.activity !== "speaking") {
              this.updateMascotVisuals({ activity: "speaking", prop: ctxPose.prop, glance_at_user: true });
            }
            scheduleStreamRender();
          }
        }
      }
      if (artifactPreviewTimer) {
        clearTimeout(artifactPreviewTimer);
        artifactPreviewTimer = null;
      }
      if (streamMsg.artifact.trim()) {
        flushCanvasStorage();
        this.syncLiveArtifactPreview(streamMsg.artifact, { finalize: !artifactExplicitMode });
        if (artifactExplicitMode) this.setCanvasMode(artifactExplicitMode);
        this.pushCanvasVersion(streamMsg.artifact);
      }
      if (rafId !== null) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
      flushStreamRender(true);
    } catch (err) {
      if (err?.name === "AbortError") {
        wasAborted = true;
      } else {
        this.toast(`Chat stream error: ${err.message}`, "error");
      }
    } finally {
      if (rafId !== null) cancelAnimationFrame(rafId);
      if (mdThrottleTimer) clearTimeout(mdThrottleTimer);
      flushCanvasStorage();
      this.isStreaming = false;
      document.getElementById("fg-btn-stop").style.display = "none";
      this.flashFrogOutcome(true);
      await this.selectChat(this.currentChat.id);
      this.syncComposerBusyState();
      if (!wasAborted && this.pendingQueue.length > 0) {
        const nextItem = this.pendingQueue.shift();
        this.renderSteerQueueBar();
        if (nextItem?.text) {
          setTimeout(() => this.sendChatMessage(nextItem.text, { fromQueue: true }), 60);
        }
      }
    }
  }

  formatHandoffLabel(h) {
    if (!h) return "Open in Studio →";
    if (h.label) return h.label;
    const tab = String(h.tab || "").toLowerCase();
    const sub = String(h.subtab || "").toLowerCase();
    if (tab === "gallery" || tab === "media") return "Open in Gallery →";
    if (tab === "build" || tab === "build_studio") return "Open in Build Studio →";
    if (tab === "agents" || tab === "swarm") return "Open in Agents →";
    if (tab === "canvas") return "Open in Canvas";
    if (tab === "lab" || tab === "labs") {
      if (sub.includes("notebook")) return "Open in Notebook →";
      return "Open in Lab →";
    }
    return "Open in Studio →";
  }

  deriveHandoffFromToolEvent(ev) {
    if (!ev || typeof ev !== "object") return null;
    if (ev.handoff && typeof ev.handoff === "object") return ev.handoff;
    const d =
      (ev.data && typeof ev.data === "object" && ev.data) ||
      (ev.payload && typeof ev.payload === "object" && ev.payload) ||
      (ev.result && typeof ev.result === "object" && ev.result) ||
      ev;
    const cardType = String(ev.card_type || d.card_type || "").toLowerCase();
    if (cardType === "image" || cardType === "video") {
      return {
        tab: "gallery",
        subtab: "gal-browse",
        media_id: d.media_id || d.id || ev.media_id || "",
        url: d.url || ev.url || "",
        label: "Open in Gallery →",
      };
    }
    if (cardType === "mini_app") {
      const slug = d.slug || ev.slug || "";
      return {
        tab: "build",
        subtab: "build-preview",
        slug,
        proxy_url: d.proxy_url || ev.proxy_url || (slug ? `/api/v1/sandbox/apps/${slug}/proxy` : ""),
        title: d.title || ev.title || slug || "Mini-App",
        label: "Open in Build Studio →",
      };
    }
    if (cardType === "python") {
      return {
        tab: "lab",
        subtab: "lab-notebook",
        code: d.code || ev.code || "",
        output: d.stdout ?? d.output ?? ev.stdout ?? ev.output ?? "",
        is_error: Boolean(d.stderr || ev.stderr || ev.status === "error" || d.ok === false),
        duration_ms: ev.duration_ms ?? d.duration_ms ?? null,
        label: "Open in Notebook →",
      };
    }
    if (cardType === "research") {
      return {
        tab: "lab",
        subtab: "lab-research",
        query: d.query || d.topic || d.title || ev.query || "",
        label: "Open in Lab →",
      };
    }
    if (cardType === "debate") {
      return {
        tab: "lab",
        subtab: "lab-debate",
        topic: d.topic || d.title || d.query || ev.topic || "",
        label: "Open in Lab →",
      };
    }
    if (cardType === "explore") {
      return {
        tab: "lab",
        subtab: "lab-explore",
        topic: d.topic || d.title || d.query || ev.topic || "",
        label: "Open in Lab →",
      };
    }
    return null;
  }

  renderToolResultBadgeHtml(ev) {
    if (!ev || typeof ev !== "object") return "";
    const toolName = ev.tool || ev.name || "tool";
    const status = String(ev.status || "").toLowerCase();
    const d =
      (ev.data && typeof ev.data === "object" && ev.data) ||
      (ev.payload && typeof ev.payload === "object" && ev.payload) ||
      (ev.result && typeof ev.result === "object" && ev.result) ||
      ev;
    const cardType = String(ev.card_type || d.card_type || "").toLowerCase();
    const durMs = ev.duration_ms ?? d.duration_ms ?? null;
    const durText =
      typeof durMs === "number" && Number.isFinite(durMs)
        ? durMs >= 1000
          ? `${(durMs / 1000).toFixed(1)}s`
          : `${Math.round(durMs)}ms`
        : "";

    // 1. Live running pill (Claude-style subtle pulse)
    if (status === "running") {
      const runningLabel = ev.label || ev.summary || `Using ${toolName}…`;
      return `<div class="fg-tool-pill-running"><span class="fg-tool-pulse-dot"></span><span class="fg-tool-pill-label">${esc(runningLabel)}</span></div>`;
    }

    // 2. Approval card (calm amber)
    if (cardType === "approval" || status === "awaiting_approval" || String(d.status || "").toLowerCase() === "awaiting_approval") {
      const agentId = d.agent_id || ev.agent_id || d.id || "";
      const riskTier = d.risk_tier || ev.risk_tier || "L2";
      const preview = d.command || d.url || d.preview || d.action || ev.summary || "Action awaiting approval";
      const title = d.title || ev.title || toolName;
      return `
        <div class="fg-tool-card fg-tool-approval-card" data-approval-agent="${esc(agentId)}">
          <div class="fg-tool-card-head">
            <div class="fg-tool-card-title-wrap">
              <span class="fg-tool-approval-dot"></span>
              <span class="fg-tool-card-title">Approval Required · ${esc(title)}</span>
            </div>
            <span class="fg-tool-status-pill is-warn mono">${esc(riskTier)}</span>
          </div>
          <pre class="fg-tool-stdout mono">${esc(String(preview).slice(0, 800))}</pre>
          <div class="fg-tool-card-actions">
            <button type="button" class="fg-tool-handoff-btn is-approve" data-tool-approve="${esc(agentId)}">Approve</button>
            <button type="button" class="fg-tool-handoff-btn is-reject" data-tool-reject="${esc(agentId)}">Reject</button>
            <span class="fg-tool-approval-state mono" style="display:none;"></span>
          </div>
        </div>`;
    }

    // 3. Image card (FLUX.2)
    if (cardType === "image") {
      const url = d.url || ev.url || "";
      const mediaId = d.media_id || d.id || ev.media_id || "";
      const modelLabel = d.model || "FLUX.2";
      const w = d.width || ev.width;
      const h = d.height || ev.height;
      const dimText = w && h ? `${w}×${h}` : d.dimensions || "";
      const metaParts = [dimText, durText].filter(Boolean).join(" · ");
      const promptTxt = d.prompt || ev.summary || "";
      const handoff = this.deriveHandoffFromToolEvent(ev);
      return `
        <div class="fg-tool-card fg-tool-card-image">
          <div class="fg-tool-card-head">
            <div class="fg-tool-card-title-wrap">
              <span class="fg-tool-dot"></span>
              <span class="fg-tool-card-title">${esc(modelLabel)}</span>
              ${metaParts ? `<span class="fg-tool-card-meta mono">${esc(metaParts)}</span>` : ""}
            </div>
            <button type="button" class="fg-tool-handoff-btn" data-tool-handoff="${esc(JSON.stringify(handoff))}">Open in Gallery →</button>
          </div>
          ${url ? `<div class="fg-tool-media-wrap"><img src="${esc(url)}" alt="${esc(promptTxt || "Generated image")}" class="fg-tool-img-thumb" data-tool-lightbox-id="${esc(mediaId)}" data-tool-lightbox-url="${esc(url)}" loading="lazy" /></div>` : ""}
          ${promptTxt ? `<div class="fg-tool-card-caption">${esc(String(promptTxt).slice(0, 180))}</div>` : ""}
        </div>`;
    }

    // 4. Video card (Wan 2.2)
    if (cardType === "video") {
      const url = d.url || ev.url || "";
      const modelLabel = d.model || "Wan 2.2";
      const vidDur = d.duration_seconds ? `${d.duration_seconds}s` : "";
      const metaParts = [vidDur, durText].filter(Boolean).join(" · ");
      const promptTxt = d.prompt || ev.summary || "";
      const handoff = this.deriveHandoffFromToolEvent(ev);
      return `
        <div class="fg-tool-card fg-tool-card-video">
          <div class="fg-tool-card-head">
            <div class="fg-tool-card-title-wrap">
              <span class="fg-tool-dot"></span>
              <span class="fg-tool-card-title">${esc(modelLabel)}</span>
              ${metaParts ? `<span class="fg-tool-card-meta mono">${esc(metaParts)}</span>` : ""}
            </div>
            <button type="button" class="fg-tool-handoff-btn" data-tool-handoff="${esc(JSON.stringify(handoff))}">Open in Gallery →</button>
          </div>
          ${url ? `<div class="fg-tool-media-wrap"><video src="${esc(url)}" controls muted playsinline class="fg-tool-vid-thumb"></video></div>` : ""}
          ${promptTxt ? `<div class="fg-tool-card-caption">${esc(String(promptTxt).slice(0, 180))}</div>` : ""}
        </div>`;
    }

    // 5. Mini-App card (Build Studio)
    if (cardType === "mini_app") {
      const slug = d.slug || ev.slug || "";
      const title = d.title || ev.title || slug || "Mini-App";
      const proxyUrl = d.proxy_url || ev.proxy_url || (slug ? `/api/v1/sandbox/apps/${slug}/proxy` : "");
      const codeSnippet = d.html || d.code || d.content || "";
      const handoff = this.deriveHandoffFromToolEvent(ev);
      return `
        <div class="fg-tool-card fg-tool-card-app">
          <div class="fg-tool-card-head">
            <div class="fg-tool-card-title-wrap">
              <span class="fg-tool-dot is-accent"></span>
              <span class="fg-tool-card-title">Build Studio · ${esc(title)}</span>
              ${durText ? `<span class="fg-tool-card-meta mono">${esc(durText)}</span>` : ""}
            </div>
          </div>
          <div class="fg-tool-card-actions">
            ${proxyUrl ? `<button type="button" class="fg-tool-handoff-btn" data-tool-toggle-preview="${esc(proxyUrl)}">Toggle Live Preview</button>` : ""}
            <button type="button" class="fg-tool-handoff-btn" data-tool-open-canvas="${esc(slug)}" data-tool-canvas-title="${esc(title)}" data-tool-canvas-proxy="${esc(proxyUrl)}" data-tool-canvas-code="${esc(codeSnippet)}">Open in Canvas</button>
            <button type="button" class="fg-tool-handoff-btn is-primary" data-tool-handoff="${esc(JSON.stringify(handoff))}">Open in Build Studio →</button>
          </div>
          <div class="fg-tool-preview-mount" style="display:none;"></div>
        </div>`;
    }

    // 6. Python Kernel card
    if (cardType === "python") {
      const code = d.code || ev.code || "";
      const stdout = d.stdout ?? d.output ?? ev.stdout ?? ev.output ?? "";
      const stderr = d.stderr ?? ev.stderr ?? "";
      const isErr = Boolean(stderr || status === "error" || d.ok === false || ev.ok === false);
      const outCombined = [stdout, stderr].filter(Boolean).join("\n").trim() || "(no output)";
      const handoff = this.deriveHandoffFromToolEvent(ev);
      return `
        <div class="fg-tool-card fg-tool-card-python">
          <div class="fg-tool-card-head">
            <div class="fg-tool-card-title-wrap">
              <span class="fg-tool-dot ${isErr ? "is-err" : "is-accent"}"></span>
              <span class="fg-tool-card-title">Python Kernel</span>
              ${durText ? `<span class="fg-tool-card-meta mono">${esc(durText)}</span>` : ""}
              <span class="fg-tool-status-pill ${isErr ? "is-err" : "is-ok"} mono">${isErr ? "err" : "ok"}</span>
            </div>
            <button type="button" class="fg-tool-handoff-btn" data-tool-handoff="${esc(JSON.stringify(handoff))}">Open in Notebook →</button>
          </div>
          ${code ? `<details class="fg-tool-code-details"><summary class="mono">Code</summary><pre class="fg-tool-detail mono">${esc(String(code).slice(0, 3000))}</pre></details>` : ""}
          <pre class="fg-tool-stdout mono">${esc(String(outCombined).slice(0, 2500))}</pre>
        </div>`;
    }

    // 7. Research / Debate / Explore structured summary card
    if (cardType === "research" || cardType === "debate" || cardType === "explore") {
      const kindLabel =
        cardType === "research" ? "Deep Research" : cardType === "debate" ? "Decision Debate" : "Explore World";
      const title = d.title || d.topic || d.query || ev.title || ev.summary || kindLabel;
      const rawItems =
        (Array.isArray(d.findings) && d.findings) ||
        (Array.isArray(d.key_findings) && d.key_findings) ||
        (Array.isArray(d.landmarks) && d.landmarks) ||
        (Array.isArray(d.nodes) && d.nodes) ||
        (Array.isArray(d.branches) && d.branches) ||
        (Array.isArray(d.points) && d.points) ||
        [];
      const chips = rawItems
        .slice(0, 3)
        .map((it) => (typeof it === "string" ? it : it?.title || it?.label || it?.name || it?.text || ""))
        .filter(Boolean);
      const verdict = d.verdict || d.consensus || d.summary || "";
      const handoff = this.deriveHandoffFromToolEvent(ev);
      const btnLabel =
        handoff?.tab === "agents" || d.tab === "agents"
          ? "Open in Agents →"
          : handoff?.label || "Open in Lab →";
      return `
        <div class="fg-tool-card fg-tool-card-structured">
          <div class="fg-tool-card-head">
            <div class="fg-tool-card-title-wrap">
              <span class="fg-tool-dot"></span>
              <span class="fg-tool-card-title">${esc(kindLabel)} · ${esc(String(title).slice(0, 80))}</span>
              ${durText ? `<span class="fg-tool-card-meta mono">${esc(durText)}</span>` : ""}
            </div>
            <button type="button" class="fg-tool-handoff-btn" data-tool-handoff="${esc(JSON.stringify(handoff))}">${esc(btnLabel)}</button>
          </div>
          ${verdict ? `<div class="fg-tool-card-summary">${esc(String(verdict).slice(0, 260))}</div>` : ""}
          ${chips.length ? `<div class="fg-tool-chip-row">${chips.map((c) => `<span class="fg-tool-chip">${esc(String(c).slice(0, 90))}</span>`).join("")}</div>` : ""}
        </div>`;
    }

    // 8. Lightweight whisper-quiet collapsible badge (knowledge, memory, discover_tools, generic, fallback)
    const agents = Array.isArray(ev.agents) ? ev.agents : [];
    const summaryParts = [];
    if (agents.length) summaryParts.push(`${toolName} · ${agents.join(", ")}`);
    else if (ev.summary) summaryParts.push(`${toolName} · ${ev.summary}`);
    else summaryParts.push(`${toolName} completed`);
    if (durText) summaryParts.push(durText);
    const detailRaw =
      typeof ev.output === "string"
        ? ev.output
        : typeof ev.result === "string"
        ? ev.result
        : typeof d.summary === "string" && Object.keys(d).length <= 2
        ? d.summary
        : JSON.stringify(ev.data ?? ev.result ?? ev, null, 2);
    const extraHandoff = ev.handoff && typeof ev.handoff === "object"
      ? `<div class="fg-tool-handoff-row" style="padding:6px 10px;border-top:1px solid var(--fg-border);"><button type="button" class="fg-tool-handoff-btn" data-tool-handoff="${esc(JSON.stringify(ev.handoff))}">${esc(this.formatHandoffLabel(ev.handoff))}</button></div>`
      : "";
    const mcpUiHtml =
      typeof d.html === "string" && (d.ui_resource || String(d.ui_resource || "").startsWith("ui://"))
        ? `<div class="fg-mcp-app-mount" data-mcp-payload="${esc(JSON.stringify({ cardId: ev.call_id || `mcp_${Date.now()}`, html: d.html, allowedTools: Array.isArray(d.allowed_tools) ? d.allowed_tools : [] }))}"></div>`
        : "";
    return `<details class="fg-tool-badge"><summary><span class="fg-tool-dot${status === "error" ? " is-err" : ""}"></span><span class="mono">${esc(summaryParts.join(" · "))}</span></summary>${mcpUiHtml}<pre class="fg-tool-detail mono">${esc(String(detailRaw || "").slice(0, 2000))}</pre>${extraHandoff}</details>`;
  }

  bindToolCardActions(rootEl) {
    if (!rootEl) return;

    rootEl.querySelectorAll(".fg-mcp-app-mount").forEach((mountEl) => {
      if (mountEl.dataset.mcpBound === "1") return;
      mountEl.dataset.mcpBound = "1";
      try {
        const cfg = JSON.parse(mountEl.getAttribute("data-mcp-payload") || "{}");
        if (cfg.html) {
          mountInlineMcpApp(mountEl, {
            cardId: cfg.cardId || `mcp_${Date.now()}`,
            html: cfg.html,
            allowedTools: cfg.allowedTools || [],
            onToolCall: async (tool, args) => {
              const r = await fetch(`/api/v1/mcp/events/${encodeURIComponent(tool)}`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(args || {}),
              });
              return r.json().catch(() => ({ ok: r.ok }));
            },
          });
        }
      } catch (_) {}
    });

    // 1. Unified Studio Handoff buttons
    rootEl.querySelectorAll("[data-tool-handoff]").forEach((btn) => {
      if (btn.dataset.toolBound === "1") return;
      btn.dataset.toolBound = "1";
      btn.onclick = () => {
        try {
          const payload = JSON.parse(btn.getAttribute("data-tool-handoff") || "{}");
          this.handleFeatureHandoff(payload);
        } catch (_) {}
      };
    });

    // 2. Image thumbnail click -> Media Lightbox (if available)
    rootEl.querySelectorAll(".fg-tool-img-thumb").forEach((img) => {
      if (img.dataset.toolBound === "1") return;
      img.dataset.toolBound = "1";
      img.onclick = async () => {
        const mediaId = img.dataset.toolLightboxId || "";
        const url = img.dataset.toolLightboxUrl || img.getAttribute("src") || "";
        let match = this.mediaItems.find(
          (m) => (mediaId && String(m.id) === String(mediaId)) || (url && m.url === url)
        );
        if (!match) {
          await this.refreshTab("gallery");
          match = this.mediaItems.find(
            (m) => (mediaId && String(m.id) === String(mediaId)) || (url && m.url === url)
          );
        }
        if (match && typeof this.openMediaLightbox === "function") {
          this.openMediaLightbox(match.id);
        } else {
          this.handleFeatureHandoff({ tab: "gallery", subtab: "gal-browse", media_id: mediaId, url });
        }
      };
    });

    // 3. Mini-App Toggle Live Preview
    rootEl.querySelectorAll("[data-tool-toggle-preview]").forEach((btn) => {
      if (btn.dataset.toolBound === "1") return;
      btn.dataset.toolBound = "1";
      btn.onclick = () => {
        const card = btn.closest(".fg-tool-card");
        const mount = card?.querySelector(".fg-tool-preview-mount");
        const proxyUrl = btn.getAttribute("data-tool-toggle-preview") || "";
        if (!mount || !proxyUrl) return;
        const isOpen = mount.style.display !== "none" && mount.querySelector("iframe");
        if (isOpen) {
          mount.style.display = "none";
          mount.innerHTML = "";
          btn.textContent = "Toggle Live Preview";
          btn.classList.remove("is-active");
        } else {
          mount.style.display = "block";
          mount.innerHTML = `<iframe src="${esc(proxyUrl)}" sandbox="allow-scripts allow-forms" class="fg-tool-app-frame" title="Live Mini-App Preview"></iframe>`;
          btn.textContent = "Hide Live Preview";
          btn.classList.add("is-active");
        }
      };
    });

    // 4. Mini-App Open in Canvas
    rootEl.querySelectorAll("[data-tool-open-canvas]").forEach((btn) => {
      if (btn.dataset.toolBound === "1") return;
      btn.dataset.toolBound = "1";
      btn.onclick = async () => {
        const slug = btn.dataset.toolOpenCanvas || "";
        const title = btn.dataset.toolCanvasTitle || slug || "Mini-App";
        const proxyUrl = btn.dataset.toolCanvasProxy || "";
        let code = btn.dataset.toolCanvasCode || "";
        if (!code && slug) {
          try {
            const resp = await fetch(`/api/v1/sandbox/apps/${encodeURIComponent(slug)}/proxy`);
            if (resp.ok) code = await resp.text();
          } catch (_) {}
        }
        if (!code && proxyUrl) {
          try {
            const resp = await fetch(proxyUrl);
            if (resp.ok) code = await resp.text();
          } catch (_) {}
        }
        if (code) {
          const mode = /^\s*(<!doctype|<html|<svg|<style|<div)/i.test(code) ? "preview" : "code";
          this.openInCanvas(code, mode, title);
        } else {
          this.handleFeatureHandoff({ tab: "build", subtab: "build-preview", slug, proxy_url: proxyUrl, title });
        }
      };
    });

    // 5. Inline Approval / Reject buttons
    const bindApprovalBtn = (attr, action) => {
      rootEl.querySelectorAll(`[${attr}]`).forEach((btn) => {
        if (btn.dataset.toolBound === "1") return;
        btn.dataset.toolBound = "1";
        btn.onclick = async () => {
          const agentId = btn.getAttribute(attr) || "";
          if (!agentId) return;
          const card = btn.closest(".fg-tool-approval-card");
          const actionBtns = card ? card.querySelectorAll("[data-tool-approve], [data-tool-reject]") : [btn];
          actionBtns.forEach((b) => (b.disabled = true));
          try {
            const resp = await fetch(`/api/v1/swarm/agents/${encodeURIComponent(agentId)}/${action}`, {
              method: "POST",
            });
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            this.pendingApprovals = (this.pendingApprovals || []).filter((a) => String(a.agent_id) !== String(agentId));
            this.renderNextApproval?.();
            const stEl = card?.querySelector(".fg-tool-approval-state");
            if (stEl) {
              stEl.style.display = "inline-flex";
              stEl.textContent = action === "approve" ? "Approved" : "Rejected";
              stEl.className = `fg-tool-approval-state fg-tool-status-pill mono ${action === "approve" ? "is-ok" : "is-err"}`;
            }
            card?.classList.add(action === "approve" ? "is-approved" : "is-rejected");
            this.toast(action === "approve" ? "Action approved" : "Action rejected", "info");
          } catch (err) {
            actionBtns.forEach((b) => (b.disabled = false));
            this.toast(`Approval ${action} failed: ${err.message}`, "error");
          }
        };
      });
    };
    bindApprovalBtn("data-tool-approve", "approve");
    bindApprovalBtn("data-tool-reject", "reject");
  }

  async handleFeatureHandoff(handoff) {
    if (!handoff || typeof handoff !== "object") return;
    const rawTab = String(handoff.tab || "").toLowerCase();
    const tabAlias = {
      labs: "lab",
      build_studio: "build",
      media: "gallery",
      swarm: "agents",
      docs: "knowledge",
    };
    const tab = tabAlias[rawTab] || rawTab;

    if (tab === "canvas" || handoff.action === "canvas") {
      this.openInCanvas(handoff.content || handoff.code || "", handoff.mode || "preview", handoff.title || null);
      return;
    }

    if (tab) {
      this.switchTab(tab);
    }
    if (tab && handoff.subtab) {
      this.activateSubtab?.(tab, handoff.subtab);
    }

    if (tab === "build") {
      await this.refreshTab("build");
      const slug = handoff.slug || "";
      const proxyUrl = handoff.proxy_url || (slug ? `/api/v1/sandbox/apps/${slug}/proxy` : "");
      if (slug) this.selectedAppSlug = slug;
      if (proxyUrl) {
        const frame = document.getElementById("fg-app-iframe");
        const ext = document.getElementById("fg-preview-external");
        if (frame) frame.src = proxyUrl;
        if (ext) ext.href = proxyUrl;
      }
      if (handoff.title) {
        const titleInp = document.getElementById("fg-build-title");
        if (titleInp && !titleInp.value.trim()) titleInp.value = handoff.title;
      }
      return;
    }

    if (tab === "gallery") {
      await this.refreshTab("gallery");
      const mediaId = handoff.media_id || handoff.id || "";
      const url = handoff.url || "";
      if (mediaId || url) {
        const match = this.mediaItems.find(
          (m) => (mediaId && String(m.id) === String(mediaId)) || (url && m.url === url)
        );
        if (match && typeof this.openMediaLightbox === "function") {
          this.openMediaLightbox(match.id);
        }
      }
      return;
    }

    if (tab === "lab") {
      const sub = String(handoff.subtab || "");
      if (sub === "lab-research") {
        const q = handoff.query || handoff.topic || handoff.title || "";
        const inp = document.getElementById("fg-lab-research-q");
        if (inp) {
          if (q) inp.value = q;
          inp.focus();
        }
      } else if (sub === "lab-debate") {
        const topic = handoff.topic || handoff.query || handoff.title || "";
        const inp = document.getElementById("fg-lab-debate-topic");
        if (inp) {
          if (topic) inp.value = topic;
          inp.focus();
        }
      } else if (sub === "lab-explore") {
        const topic = handoff.topic || handoff.query || handoff.title || "";
        const inp = document.getElementById("fg-explore-topic");
        if (inp) {
          if (topic) inp.value = topic;
          inp.focus();
        }
      } else if (sub === "lab-notebook") {
        if (handoff.code) {
          const last = this.notebookCells[this.notebookCells.length - 1];
          if (last && !String(last.code || "").trim()) {
            last.code = handoff.code;
            last.output = handoff.output || "";
            last.isError = Boolean(handoff.is_error);
            last.durationMs = handoff.duration_ms ?? null;
          } else {
            this.notebookCells.push({
              id: `cell-${Date.now()}`,
              code: handoff.code,
              output: handoff.output || "",
              isError: Boolean(handoff.is_error),
              durationMs: handoff.duration_ms ?? null,
            });
          }
          this.renderNotebookCells?.();
        }
        setTimeout(() => {
          const tas = document.querySelectorAll("#fg-nb-cells textarea");
          if (tas.length) tas[tas.length - 1].focus();
        }, 40);
      }
      return;
    }

    if (tab === "agents") {
      if (!handoff.subtab) this.activateSubtab?.("agents", "ag-overview");
      await this.refreshTab("agents");
    }
  }

  syncLiveArtifactPreview(content, { finalize = false } = {}) {
    const val = String(content || "");
    const ed = document.getElementById("fg-canvas-code") || document.getElementById("fg-canvas-editor");
    if (ed && ed.value !== val) ed.value = val;
    const isHtml = /^\s*(<!doctype|<html|<svg|<style|<div)/i.test(val);
    if (finalize && isHtml && this.canvasMode !== "preview") {
      this.setCanvasMode("preview");
      return;
    }
    const prev = document.getElementById("fg-canvas-preview");
    const mdPrev = document.getElementById("fg-canvas-md-preview");
    if (this.canvasMode === "preview" && prev) {
      prev.srcdoc = val;
    } else if (this.canvasMode === "md" && mdPrev) {
      mdPrev.innerHTML = renderMarkdown(val);
    } else if (isHtml && prev) {
      prev.srcdoc = val;
    }
  }

  // --- Build Studio ---
  renderBuildStudio() {
    const shelf = document.getElementById("fg-pinned-apps-shelf");
    const pinnedApps = (this.apps || []).filter((a) => Boolean(a.pinned));
    if (shelf) {
      if (pinnedApps.length) {
        shelf.style.display = "flex";
        shelf.innerHTML = `
          <span class="fg-pinned-shelf-label mono">PINNED</span>
          <div class="fg-pinned-shelf-items">
            ${pinnedApps
              .map(
                (a) => `
                <span class="fg-pinned-chip">
                  <button type="button" class="fg-pinned-launch" data-pin-launch="/api/v1/sandbox/apps/${esc(a.slug)}/proxy" title="Launch ${esc(a.title)}">★ ${esc(a.title)}</button>
                  <button type="button" class="fg-pinned-unpin" data-pin-app="${esc(a.slug)}" data-pinned="1" title="Unpin">×</button>
                </span>`
              )
              .join("")}
          </div>`;
        shelf.querySelectorAll("[data-pin-launch]").forEach((b) => {
          b.onclick = () => {
            document.getElementById("fg-app-iframe").src = b.dataset.pinLaunch;
            document.getElementById("fg-preview-external").href = b.dataset.pinLaunch;
          };
        });
        shelf.querySelectorAll("[data-pin-app]").forEach((b) => {
          b.onclick = () => this.toggleAppPinned(b.dataset.pinApp, false);
        });
      } else {
        shelf.style.display = "none";
        shelf.innerHTML = "";
      }
    }

    const el = document.getElementById("fg-apps-list");
    if (!el) return;
    el.innerHTML = this.apps.length
      ? this.apps
          .map((a) => {
            let perms = a.permissions || {};
            if (!a.permissions && a.permissions_json) {
              try { perms = JSON.parse(a.permissions_json || "{}"); } catch (_) {}
            }
            return `
            <div style="padding:10px;border-radius:8px;background:var(--fg-card);border:1px solid var(--fg-border);">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                <strong>${esc(a.title)} <span class="mono" style="font-size:11px;color:var(--fg-accent);">v${a.current_version}</span></strong>
                <div style="display:flex;gap:6px;flex-wrap:wrap;">
                  <button class="fg-pill ${a.pinned ? "active-cyan" : ""}" data-pin-app="${esc(a.slug)}" data-pinned="${a.pinned ? "1" : "0"}" title="${a.pinned ? "Unpin app" : "Pin app to shelf"}">${a.pinned ? "★ Unpin" : "★ Pin"}</button>
                  <button class="fg-pill" data-preview="/api/v1/sandbox/apps/${esc(a.slug)}/proxy">Preview</button>
                  <button class="fg-pill" data-files="${esc(a.slug)}">Files</button>
                  <button class="fg-pill" data-iterate="${esc(a.slug)}" data-title="${esc(a.title)}">Iterate</button>
                  <button class="fg-pill" data-app-chat="${esc(a.slug)}" data-app-title="${esc(a.title)}">To Chat</button>
                </div>
              </div>
              <div style="font-size:11px;color:var(--fg-muted);margin-top:6px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;">
                <span>Versions: ${(a.versions || []).map((v) => `<a href="#" data-rb-slug="${esc(a.slug)}" data-rb-ver="${v.version}" style="color:var(--fg-cyan);margin-right:6px;">v${v.version}</a>`).join("")}</span>
                <button class="fg-pill" data-toggle-net="${esc(a.slug)}" data-net="${perms.network ? "1" : "0"}" style="padding:2px 8px;font-size:11px;">net: ${perms.network ? "ON" : "OFF"}</button>
              </div>
            </div>`;
          })
          .join("")
      : `<div class="fg-empty-state">No apps yet.</div>`;

    el.querySelectorAll("[data-pin-app]").forEach((b) => {
      b.onclick = () => this.toggleAppPinned(b.dataset.pinApp, b.dataset.pinned !== "1");
    });
    el.querySelectorAll("[data-preview]").forEach((b) => {
      b.onclick = () => {
        document.getElementById("fg-app-iframe").src = b.dataset.preview;
        document.getElementById("fg-preview-external").href = b.dataset.preview;
      };
    });
    el.querySelectorAll("[data-app-chat]").forEach((b) => {
      b.onclick = () => {
        const inp = document.getElementById("fg-prompt-input");
        inp.value = `Sandbox App '${b.dataset.appTitle}': ${window.location.origin}/api/v1/sandbox/apps/${b.dataset.appChat}/proxy
`;
        this.switchTab("chat");
        inp.focus();
      };
    });
    el.querySelectorAll("[data-iterate]").forEach((b) => {
      b.onclick = () => {
        this.iterateSlug = b.dataset.iterate;
        document.getElementById("fg-build-title").value = b.dataset.title;
        document.getElementById("fg-build-iterate-badge").textContent = `Iterating on: ${this.iterateSlug}`;
        document.getElementById("fg-build-iterate-badge").style.display = "inline-block";
        document.getElementById("fg-btn-cancel-iterate").style.display = "inline-flex";
        document.getElementById("fg-btn-build-app").textContent = "Iterate App";
        this.activateSubtab?.("build", "build-prompt"); document.getElementById("fg-build-prompt").focus();
      };
    });
    el.querySelectorAll("[data-files]").forEach((b) => {
      b.onclick = async () => {
        const slug = b.dataset.files;
        const data = await fetch(`/api/v1/sandbox/apps/${slug}/files`).then((r) => r.json()).catch(() => ({ files: {} }));
        this.selectedAppSlug = slug; this.activateSubtab?.("build", "build-files");
        this.selectedAppFiles = data.files || {};
        const names = Object.keys(this.selectedAppFiles);
        const sel = document.getElementById("fg-app-file-select");
        const editor = document.getElementById("fg-app-file-content");
        document.getElementById("fg-app-files-title").textContent = `${slug} (${names.length} files)`;
        sel.innerHTML = names.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
        let prevFile = names[0] || "";
        sel.onchange = () => {
          if (prevFile) this.selectedAppFiles[prevFile] = editor.value;
          prevFile = sel.value;
          editor.value = this.selectedAppFiles[sel.value] || "";
        };
        editor.value = this.selectedAppFiles[names[0]] || "";
      };
    });
    el.querySelectorAll("[data-toggle-net]").forEach((b) => {
      b.onclick = async () => {
        const nextNet = b.dataset.net !== "1";
        const r = await fetch(`/api/v1/sandbox/apps/${b.dataset.toggleNet}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ allow_network: nextNet, permissions: { network: nextNet, fs: "sandbox" } }),
        });
        if (!r.ok) {
          this.toast("Failed to update sandbox network permission", "error");
          return;
        }
        this.toast(`Sandbox network ${nextNet ? "enabled" : "disabled"}`, "info");
        this.refreshTab("build");
      };
    });
    el.querySelectorAll("[data-rb-slug]").forEach((a) => {
      a.onclick = async (e) => {
        e.preventDefault();
        await fetch(`/api/v1/sandbox/apps/${a.dataset.rbSlug}/rollback/${a.dataset.rbVer}`, { method: "POST" });
        this.toast(`Rolled back ${a.dataset.rbSlug} to v${a.dataset.rbVer}`, "info");
        this.refreshTab("build");
      };
    });
  }

  async toggleAppPinned(slug, nextPinned) {
    if (!slug) return;
    try {
      const r = await fetch(`/api/v1/sandbox/apps/${encodeURIComponent(slug)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pinned: Boolean(nextPinned) }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const target = (this.apps || []).find((a) => a.slug === slug);
      if (target) target.pinned = Boolean(nextPinned);
      this.renderBuildStudio();
      this.toast(nextPinned ? `Pinned ${target?.title || slug}` : `Unpinned ${target?.title || slug}`, "info");
    } catch (err) {
      this.toast(`Failed to update pin: ${err.message}`, "error");
    }
  }

  // --- Media Gallery & Lightbox Inspector ---
  renderMediaGallery() {
    const grid = document.getElementById("fg-media-grid");
    if (!grid) return;
    const q = (document.getElementById("fg-media-search")?.value || "").toLowerCase();
    const t = document.getElementById("fg-media-type")?.value || "all";
    const filtered = this.mediaItems.filter(
      (m) =>
        (!t || t === "all" || m.media_type === t || m.kind === t) &&
        (!this.mediaFavoritesOnly || m.favorite) &&
        (!q || (m.prompt || "").toLowerCase().includes(q))
    );
    grid.innerHTML = filtered.length
      ? filtered
          .map((m) => {
            const kind = m.media_type || m.kind || "image";
            const thumb =
              kind === "video"
                ? `<video src="${esc(m.url)}" muted loop playsinline class="fg-media-thumb"></video>`
                : kind === "audio"
                ? `<div class="mono" style="padding:18px;text-align:center;color:var(--fg-cyan);font-size:12px;">AUDIO CLIP</div>`
                : `<img src="${esc(m.url)}" loading="lazy" alt="${esc(m.prompt || "Media")}" class="fg-media-thumb" />`;
            return `
              <div class="fg-media-card" data-open-lightbox="${esc(m.id)}" tabindex="0" role="button">
                ${thumb}
                ${m.favorite ? `<span class="fg-media-fav-dot" title="Favorite">★</span>` : ""}
                <div class="fg-media-overlay">
                  <div class="fg-media-overlay-prompt">${esc(m.prompt || "Untitled render")}</div>
                  <div style="display:flex;justify-content:space-between;align-items:center;margin-top:6px;font-size:10.5px;opacity:0.85;">
                    <span class="mono">${esc(kind.toUpperCase())}${m.seed != null ? ` • #${esc(m.seed)}` : ""}</span>
                    <span>Inspect ↗</span>
                  </div>
                </div>
              </div>`;
          })
          .join("")
      : `<div class="fg-empty-state">No media yet.</div>`;

    grid.querySelectorAll("[data-open-lightbox]").forEach((card) => {
      card.onclick = () => this.openMediaLightbox(card.dataset.openLightbox);
      card.onkeydown = (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          this.openMediaLightbox(card.dataset.openLightbox);
        }
      };
    });

    if (this.lightboxMediaId) {
      const stillExists = this.mediaItems.some((m) => String(m.id) === String(this.lightboxMediaId));
      if (stillExists) this.openMediaLightbox(this.lightboxMediaId);
      else this.closeMediaLightbox();
    }
  }

  openMediaLightbox(mediaId) {
    const lb = document.getElementById("fg-media-lightbox");
    const m = this.mediaItems.find((x) => String(x.id) === String(mediaId));
    if (!lb || !m) return;
    this.lightboxMediaId = m.id;
    const kind = m.media_type || m.kind || "image";
    const fullMedia =
      kind === "video"
        ? `<video src="${esc(m.url)}" controls autoplay loop></video>`
        : kind === "audio"
        ? `<audio src="${esc(m.url)}" controls style="width:100%;"></audio>`
        : `<img src="${esc(m.url)}" alt="${esc(m.prompt || "Render")}" />`;
    let parsedMeta = m.metadata || {};
    if (!parsedMeta || typeof parsedMeta !== "object") parsedMeta = {};
    if (typeof m.meta_json === "string" && m.meta_json.trim()) {
      try { parsedMeta = { ...parsedMeta, ...JSON.parse(m.meta_json) }; } catch {}
    }
    const seedVal = m.seed ?? parsedMeta.seed ?? "Random";
    const wVal = m.width || parsedMeta.width;
    const hVal = m.height || parsedMeta.height;
    const durVal = m.duration_seconds || parsedMeta.duration_seconds;
    const dims = wVal && hVal ? `${wVal}×${hVal}` : durVal ? `${durVal}s` : kind.toUpperCase();

    lb.innerHTML = `
      <div class="fg-lightbox-card">
        <div class="fg-lightbox-media">${fullMedia}</div>
        <div class="fg-lightbox-meta">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <div style="display:flex;align-items:center;gap:8px;">
              <div id="fg-lightbox-frog-slot"></div>
              <span class="mono" style="font-size:11px;color:var(--fg-accent);font-weight:700;">${esc(kind.toUpperCase())} INSPECTOR</span>
            </div>
            <button type="button" id="fg-lb-close" class="fg-icon-btn" style="font-size:15px;" aria-label="Close">✕</button>
          </div>
          <div style="font-size:13px;line-height:1.5;color:var(--fg-text);">${esc(m.prompt || "No prompt recorded.")}</div>
          <div class="mono" style="font-size:11.5px;color:var(--fg-muted);display:flex;flex-direction:column;gap:4px;padding:8px 10px;border-radius:8px;background:var(--fg-surface-low);border:1px solid var(--fg-border);">
            <div>Spec: ${esc(dims)}</div>
            <div>Seed: ${esc(seedVal)}</div>
          </div>
          <div class="fg-lightbox-actions">
            <button type="button" class="fg-pill ${m.favorite ? "active-cyan" : ""}" id="fg-lb-fav">${m.favorite ? "★ Favorited" : "☆ Favorite"}</button>
            <button type="button" class="fg-pill" id="fg-lb-remix">Remix</button>
            <button type="button" class="fg-pill" id="fg-lb-animate">Animate</button>
            <button type="button" class="fg-pill" id="fg-lb-chat">Send to Chat</button>
            <button type="button" class="fg-pill" id="fg-lb-canvas">Canvas</button>
            <a href="${esc(m.url)}" download class="fg-pill" style="text-decoration:none;">Download</a>
            <button type="button" class="fg-pill danger" id="fg-lb-delete">Delete</button>
          </div>
        </div>
      </div>`;
    lb.classList.add("open");
    this.syncFrogSlot();
    lb.onclick = (e) => {
      if (e.target === lb) this.closeMediaLightbox();
    };
    document.getElementById("fg-lb-close").onclick = () => this.closeMediaLightbox();
    document.getElementById("fg-lb-fav").onclick = () => {
      fetch(`/api/v1/media/${m.id}/favorite`, { method: "POST" }).then(() => this.refreshTab("gallery"));
    };
    document.getElementById("fg-lb-remix").onclick = () => {
      this.closeMediaLightbox();
      document.getElementById("fg-img-prompt").value = `Edit/remix: ${m.prompt || ""}`;
      this.activateSubtab("gallery", "gal-img");
      document.getElementById("fg-img-prompt").focus();
    };
    document.getElementById("fg-lb-animate").onclick = () => {
      this.closeMediaLightbox();
      document.getElementById("fg-vid-ref").value = m.file_path || m.id || "";
      this.activateSubtab("gallery", "gal-vid");
      this.toast("Set as Video Studio reference image", "info");
      document.getElementById("fg-vid-prompt").focus();
    };
    document.getElementById("fg-lb-chat").onclick = () => {
      this.closeMediaLightbox();
      const inp = document.getElementById("fg-prompt-input");
      inp.value = `Media Artifact (${m.prompt || ""}): ${window.location.origin}${m.url}\n`;
      this.switchTab("chat");
      inp.focus();
    };
    document.getElementById("fg-lb-canvas").onclick = () => {
      this.closeMediaLightbox();
      const safeUrl = esc(m.url || "");
      const html =
        kind === "video"
          ? `<video src="${safeUrl}" controls autoplay style="max-width:100%;"></video>`
          : kind === "audio"
          ? `<audio src="${safeUrl}" controls></audio>`
          : `<img src="${safeUrl}" style="max-width:100%;border-radius:8px;" />`;
      this.openInCanvas(html, "preview");
    };
    document.getElementById("fg-lb-delete").onclick = () => {
      fetch(`/api/v1/media/${m.id}`, { method: "DELETE" }).then(() => {
        this.closeMediaLightbox();
        this.toast("Deleted media item", "info");
        this.refreshTab("gallery");
      });
    };
  }

  closeMediaLightbox() {
    this.lightboxMediaId = null;
    const lb = document.getElementById("fg-media-lightbox");
    if (lb) {
      lb.classList.remove("open");
      this.syncFrogSlot();
      lb.innerHTML = "";
    }
  }

  // --- Knowledge & Memory ---
  async searchKnowledge() {
    const q = document.getElementById("fg-know-search-input").value.trim();
    const resEl = document.getElementById("fg-know-search-results");
    if (!q) {
      resEl.innerHTML = "";
      return;
    }
    const items = await fetch(`/api/v1/knowledge/search?q=${encodeURIComponent(q)}&conv_id=${this.currentChat?.id || ""}`)
      .then((r) => r.json())
      .catch(() => []);
    this.knowledgeSearchResults = items;
    resEl.innerHTML = items.length
      ? items
          .map(
            (c, i) => `
          <div style="padding:10px;background:var(--fg-surface-low);border:1px solid var(--fg-border);border-radius:8px;font-size:12px;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
              <strong style="color:var(--fg-cyan);">[${i + 1}] ${esc(c.title)} ${c.score ? `<span class="mono" style="font-size:10px;color:var(--fg-accent);">(${c.score})</span>` : ""}</strong>
              <button class="fg-pill" data-ask-rag="${i}" style="padding:3px 8px;font-size:11px;">Ask in Chat</button>
            </div>
            <div style="color:var(--fg-muted);">${esc(c.snippet)}</div>
          </div>`
          )
          .join("")
      : `<div class="fg-empty-state">No matching chunks found for "${esc(q)}".</div>`;
    resEl.querySelectorAll("[data-ask-rag]").forEach((b) => {
      b.onclick = () => {
        const item = this.knowledgeSearchResults[Number(b.dataset.askRag)];
        if (item) {
          document.getElementById("fg-prompt-input").value = `Using [${item.title}]: ${q}`;
          this.switchTab("chat");
          document.getElementById("fg-prompt-input").focus();
        }
      };
    });
  }

  renderKnowledgeView() {
    const docsEl = document.getElementById("fg-know-docs-list");
    const memEl = document.getElementById("fg-mem-list");
    if (docsEl) {
      const docs = this.knowledge.docs || [];
      docsEl.innerHTML = docs.length
        ? docs
            .map((d) => {
              const isActive = (d.enabled ?? d.active) !== 0 && (d.enabled ?? d.active) !== false;
              return `
          <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 10px;background:var(--fg-card);border:1px solid var(--fg-border);border-radius:8px;font-size:12px;gap:8px;opacity:${isActive ? "1" : "0.55"};">
            <label style="display:inline-flex;align-items:center;gap:8px;cursor:pointer;flex:1;min-width:0;">
              <input type="checkbox" data-toggle-doc="${esc(d.id)}" ${isActive ? "checked" : ""} title="Include in active RAG context" />
              <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;"><strong>${esc(d.title)}</strong> <span class="fg-scope-chip">${esc(d.scope)}</span> <span style="color:var(--fg-muted);">${d.chars} chars</span></span>
            </label>
            <button class="fg-pill danger" data-del-doc="${esc(d.id)}">Remove</button>
          </div>`;
            })
            .join("")
        : `<div class="fg-empty-state">No sources yet.</div>`;
      docsEl.querySelectorAll("[data-toggle-doc]").forEach((cb) => {
        cb.onchange = async (e) => {
          const id = cb.dataset.toggleDoc;
          const active = e.target.checked;
          const r = await fetch(`/api/v1/knowledge/docs/${id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ enabled: active, active }),
          }).catch(() => null);
          const doc = (this.knowledge.docs || []).find((x) => String(x.id) === String(id));
          if (doc) {
            doc.enabled = active ? 1 : 0;
            doc.active = active;
          }
          if (r && !r.ok) this.toast("Updated source state locally", "info");
          else this.toast(active ? "Source enabled for RAG" : "Source muted from RAG", "info");
          this.renderKnowledgeView();
        };
      });
      docsEl.querySelectorAll("[data-del-doc]").forEach((b) => {
        b.onclick = () =>
          fetch(`/api/v1/knowledge/docs/${b.dataset.delDoc}`, { method: "DELETE" }).then(() => {
            this.toast("Removed document", "info");
            this.refreshTab("knowledge");
          });
      });
    }
    if (memEl) {
      const allMems = this.knowledge.memories || [];
      const getMemMeta = (m) => {
        const tagStr = String(m.tags || "").toLowerCase();
        const pinned = Boolean(m.pinned || tagStr.includes("pinned"));
        let cat = String(m.category || "").toLowerCase();
        if (!cat) {
          if (tagStr.includes("profile")) cat = "profile";
          else if (tagStr.includes("project")) cat = "project";
          else cat = "preference";
        }
        return { pinned, cat };
      };
      const filtered = allMems.filter((m) => {
        const { pinned, cat } = getMemMeta(m);
        if (this.memCategoryFilter === "pinned" && !pinned) return false;
        if (!["all", "pinned"].includes(this.memCategoryFilter) && cat !== this.memCategoryFilter) return false;
        if (this.memSearchQuery && !String(m.content || "").toLowerCase().includes(this.memSearchQuery)) return false;
        return true;
      });
      memEl.innerHTML = filtered.length
        ? filtered
            .map((m) => {
              const { pinned, cat } = getMemMeta(m);
              return `
          <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 10px;background:var(--fg-card);border:1px solid var(--fg-border);border-radius:8px;font-size:12px;gap:8px;">
            <span style="display:flex;align-items:center;gap:7px;flex:1;min-width:0;">
              <button type="button" class="fg-icon-btn ${pinned ? "pinned" : ""}" data-pin-mem="${esc(m.id)}" title="${pinned ? "Unpin memory" : "Pin memory"}">${pinned ? "★" : "☆"}</button>
              <span class="fg-scope-chip" style="font-size:10px;padding:1px 7px;">${esc(cat)}</span>
              <span style="overflow:hidden;text-overflow:ellipsis;">${esc(m.content)}</span>
            </span>
            <div style="display:flex;gap:4px;flex-shrink:0;">
              <button class="fg-pill" data-edit-mem="${esc(m.id)}" data-mem-text="${esc(m.content)}" data-mem-cat="${esc(cat)}">Edit</button>
              <button class="fg-pill danger" data-del-mem="${esc(m.id)}">Delete</button>
            </div>
          </div>`;
            })
            .join("")
        : `<div class="fg-empty-state">No memories yet.</div>`;
      memEl.querySelectorAll("[data-pin-mem]").forEach((b) => {
        b.onclick = async () => {
          const m = allMems.find((x) => String(x.id) === String(b.dataset.pinMem));
          if (!m) return;
          const { pinned, cat } = getMemMeta(m);
          const nextPinned = !pinned;
          const nextTags = nextPinned ? `pinned,${cat}` : cat;
          const r = await fetch(`/api/v1/memory/${m.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ pinned: nextPinned, category: cat, tags: nextTags }),
          }).catch(() => null);
          if (!r || !r.ok) {
            await fetch("/api/v1/memory", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ id: m.id, content: m.content, scope: m.scope || "global", pinned: nextPinned, category: cat, tags: nextTags }),
            }).catch(() => {});
          }
          m.pinned = nextPinned;
          m.tags = nextTags;
          this.toast(nextPinned ? "Pinned memory" : "Unpinned memory", "info");
          this.refreshTab("knowledge");
        };
      });
      memEl.querySelectorAll("[data-edit-mem]").forEach((b) => {
        b.onclick = () => {
          this.editingMemoryId = b.dataset.editMem;
          document.getElementById("fg-mem-input").value = b.dataset.memText;
          const catSel = document.getElementById("fg-mem-category");
          if (catSel && b.dataset.memCat) catSel.value = b.dataset.memCat;
          document.getElementById("fg-btn-add-mem").textContent = "Update Fact";
          document.getElementById("fg-btn-cancel-mem").style.display = "inline-flex";
          document.getElementById("fg-mem-input").focus();
        };
      });
      memEl.querySelectorAll("[data-del-mem]").forEach((b) => {
        b.onclick = () =>
          fetch(`/api/v1/memory/${b.dataset.delMem}`, { method: "DELETE" }).then(() => {
            this.toast("Deleted memory", "info");
            this.refreshTab("knowledge");
          });
      });
    }
  }

  // --- Lab & Workflows ---
  renderNotebookCells() {
    const container = document.getElementById("fg-nb-cells");
    if (!container) return;
    try {
      localStorage.setItem("frogger_nb_cells_v1", JSON.stringify(this.notebookCells));
    } catch {}
    container.innerHTML = this.notebookCells
      .map(
        (c, idx) => `
        <div style="padding:10px 12px;background:var(--fg-surface-low);border:1px solid var(--fg-border);border-radius:10px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px;">
            <div style="display:flex;align-items:center;gap:8px;">
              <span class="mono" style="font-size:11px;color:var(--fg-cyan);">In [${idx + 1}]</span>
              ${c.durationMs != null ? `<span class="mono" style="font-size:10.5px;color:var(--fg-muted);">${c.durationMs} ms</span>` : ""}
            </div>
            <div style="display:flex;gap:6px;">
              <button class="fg-pill primary" type="button" data-run-cell="${idx}" style="padding:3px 10px;font-size:11.5px;">▶ Run</button>
              ${this.notebookCells.length > 1 ? `<button class="fg-pill danger" type="button" data-del-cell="${idx}" style="padding:3px 8px;font-size:11.5px;">✕</button>` : ""}
            </div>
          </div>
          <textarea class="fg-textarea mono" data-cell-code="${idx}" rows="4" style="width:100%;font-size:12px;" placeholder="Python code... (Shift+Enter to run)">${esc(c.code)}</textarea>
          <pre class="${c.isError ? "fg-nb-err" : ""}" style="margin:6px 0 0;background:var(--fg-code-bg);color:var(--fg-accent);border:1px solid var(--fg-border);padding:8px 10px;border-radius:8px;font-size:12px;min-height:36px;overflow-x:auto;">${esc(c.output || "(ready)")}</pre>
        </div>`
      )
      .join("");
    container.querySelectorAll("[data-cell-code]").forEach((ta) => {
      ta.oninput = () => {
        this.notebookCells[Number(ta.dataset.cellCode)].code = ta.value;
        try { localStorage.setItem("frogger_nb_cells_v1", JSON.stringify(this.notebookCells)); } catch {}
      };
      ta.onkeydown = (e) => {
        if (e.key === "Enter" && e.shiftKey) {
          e.preventDefault();
          const idx = Number(ta.dataset.cellCode);
          container.querySelector(`[data-run-cell="${idx}"]`)?.click();
        }
      };
    });
    container.querySelectorAll("[data-run-cell]").forEach((btn) => {
      btn.onclick = async () => {
        const idx = Number(btn.dataset.runCell);
        const st = document.getElementById("fg-nb-status");
        if (st) st.textContent = "Running...";
        btn.disabled = true;
        btn.textContent = "Running...";
        const res = await fetch("/api/v1/lab/notebook/run", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ code: this.notebookCells[idx].code, session_id: "lab-default" }),
        }).then((r) => r.json()).catch((e) => ({ output: String(e), stderr: String(e) }));
        this.notebookCells[idx].output = res.output || "(no stdout)";
        this.notebookCells[idx].isError = Boolean(res.stderr);
        this.notebookCells[idx].durationMs = res.duration_ms ?? null;
        if (st) st.textContent = "Idle";
        this.renderNotebookCells();
      };
    });
    container.querySelectorAll("[data-del-cell]").forEach((btn) => {
      btn.onclick = () => {
        this.notebookCells.splice(Number(btn.dataset.delCell), 1);
        this.renderNotebookCells();
      };
    });
  }

  renderExploreWorld() {
    const out = document.getElementById("fg-explore-output");
    const btn = document.getElementById("fg-btn-explore-canvas");
    const crumbs = document.getElementById("fg-explore-breadcrumbs");
    if (!out || !this.exploreWorld) return;
    if (btn) btn.style.display = "inline-flex";
    const w = this.exploreWorld;
    if (crumbs) {
      crumbs.innerHTML = this.exploreHistory.length
        ? this.exploreHistory
            .map((hw, i) => `<button type="button" class="fg-lab-crumb-btn" data-crumb-idx="${i}">${esc(hw.title)}</button><span style="color:var(--fg-muted);">›</span>`)
            .join("") + `<span style="color:var(--fg-accent);font-weight:600;">${esc(w.title)}</span>`
        : "";
      crumbs.querySelectorAll("[data-crumb-idx]").forEach((cb) => {
        cb.onclick = () => {
          const idx = Number(cb.dataset.crumbIdx);
          this.exploreWorld = this.exploreHistory[idx];
          this.exploreHistory = this.exploreHistory.slice(0, idx);
          this.renderExploreWorld();
        };
      });
    }
    out.innerHTML = `
      <div style="margin-bottom:10px;">
        <strong style="color:var(--fg-accent);font-size:15px;">${esc(w.title)}</strong>
        <div style="font-size:12.5px;color:var(--fg-muted);margin-top:4px;line-height:1.5;">${esc(w.summary)}</div>
      </div>
      <div class="fg-world-grid">
        ${(w.landmarks || [])
          .map(
            (l, i) => `
          <div class="fg-world-card">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
              <strong style="font-size:13px;">${esc(l.name)}</strong>
              <span class="fg-scope-chip">${esc(l.category)}</span>
            </div>
            <div style="font-size:12px;color:var(--fg-muted);line-height:1.45;">${esc(l.summary)}</div>
            <div style="display:flex;flex-wrap:wrap;gap:4px;">
              ${(l.connections || []).map((c) => `<button type="button" class="fg-world-link-chip" data-explore-link="${esc(c)}">${esc(c)}</button>`).join("")}
            </div>
            <div style="display:flex;gap:6px;margin-top:auto;">
              <button class="fg-pill" type="button" data-explore-deepen="${i}" style="flex:1;justify-content:center;">Expand Branch</button>
              <button class="fg-pill primary" type="button" data-explore-ask="${i}" style="flex:1;justify-content:center;">Ask in Chat</button>
            </div>
          </div>`
          )
          .join("")}
      </div>`;
    out.querySelectorAll("[data-explore-link]").forEach((b) => {
      b.onclick = () => {
        document.getElementById("fg-explore-topic").value = `${w.title}: ${b.dataset.exploreLink}`;
        document.getElementById("fg-btn-explore-world").click();
      };
    });
    out.querySelectorAll("[data-explore-deepen]").forEach((b) => {
      b.onclick = () => {
        const lm = (w.landmarks || [])[Number(b.dataset.exploreDeepen)];
        if (lm) {
          document.getElementById("fg-explore-topic").value = `${w.title}: ${lm.name}`;
          document.getElementById("fg-btn-explore-world").click();
        }
      };
    });
    out.querySelectorAll("[data-explore-ask]").forEach((b) => {
      b.onclick = () => {
        const lm = (w.landmarks || [])[Number(b.dataset.exploreAsk)];
        if (lm) {
          document.getElementById("fg-prompt-input").value = lm.follow_up || lm.name;
          this.switchTab("chat");
          document.getElementById("fg-prompt-input").focus();
        }
      };
    });
  }

  renderLabView() {
    this.renderNotebookCells();
    const wfEl = document.getElementById("fg-wf-list");
    if (wfEl) {
      wfEl.innerHTML = this.workflows.length
        ? this.workflows
            .map(
              (w) => `
          <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 10px;background:var(--fg-card);border:1px solid var(--fg-border);border-radius:8px;font-size:12px;gap:8px;">
            <span>⚡ <strong>${esc(w.name)}</strong> <span class="mono" style="color:var(--fg-cyan);">[${esc(w.trigger_type)}]</span></span>
            <div style="display:flex;gap:4px;">
              <button class="fg-pill primary" data-run-wf="${esc(w.id)}" style="padding:3px 8px;font-size:11px;">Run</button>
              <button class="fg-pill danger" data-del-wf="${esc(w.id)}" style="padding:3px 8px;font-size:11px;">✕</button>
            </div>
          </div>`
            )
            .join("")
        : `<div class="fg-empty-state">No workflows yet.</div>`;
      wfEl.querySelectorAll("[data-run-wf]").forEach((b) => {
        b.onclick = async () => {
          const wfId = b.dataset.runWf;
          b.disabled = true;
          this.toast("Running workflow...", "info");
          try {
            const res = await fetch(`/api/v1/workflows/${wfId}/run`, { method: "POST" }).then((r) => r.json());
            const summary = (res.results || []).map((r) => `[${r.name || r.role}] ${(r.output || r.status || "").slice(0, 220)}`).join("\n");
            let outEl = b.closest("div")?.parentElement?.querySelector(".fg-wf-last-out");
            if (!outEl) {
              outEl = document.createElement("pre");
              outEl.className = "fg-wf-last-out";
              outEl.style.cssText = "margin:6px 0 0;padding:8px;border-radius:8px;background:var(--fg-surface-low);border:1px solid var(--fg-border);font-size:11px;white-space:pre-wrap;width:100%;";
              b.closest("div")?.parentElement?.appendChild(outEl);
            }
            outEl.textContent = summary || "Workflow completed.";
            this.toast("Workflow completed", "info");
          } catch (e) {
            this.toast(`Workflow error: ${e.message}`, "error");
          } finally {
            b.disabled = false;
          }
        };
      });
      wfEl.querySelectorAll("[data-del-wf]").forEach((b) => {
        b.onclick = () =>
          fetch(`/api/v1/workflows/${b.dataset.delWf}`, { method: "DELETE" }).then(() => this.refreshTab("lab"));
      });
    }
    const toolsEl = document.getElementById("fg-tools-list");
    if (toolsEl) {
      toolsEl.innerHTML = this.customTools.length
        ? this.customTools
            .map(
              (t) => `
          <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 10px;background:var(--fg-card);border:1px solid var(--fg-border);border-radius:8px;font-size:12px;gap:8px;">
            <span>🛠️ <strong class="mono">${esc(t.name)}</strong> — ${esc(t.description || t.command_template)}</span>
            <button class="fg-pill danger" data-del-tool="${esc(t.name)}" style="padding:3px 8px;font-size:11px;">✕</button>
          </div>`
            )
            .join("")
        : `<div class="fg-empty-state">No tools yet.</div>`;
      toolsEl.querySelectorAll("[data-del-tool]").forEach((b) => {
        b.onclick = () =>
          fetch(`/api/v1/tools/custom/${encodeURIComponent(b.dataset.delTool)}`, { method: "DELETE" }).then(() =>
            this.refreshTab("lab")
          );
      });
    }
    const prmEl = document.getElementById("fg-prm-list");
    if (prmEl) {
      const builtInPersonas = [
        { id: "starter-reviewer", builtin: true, name: "Code Reviewer", temperature: 0.2, thinking_mode: "think", system_prompt: "You are a senior principal engineer. Review code for correctness, edge cases, security, and maintainability. Be direct, concrete, and cite exact lines." },
        { id: "starter-architect", builtin: true, name: "Systems Architect", temperature: 0.4, thinking_mode: "think_hard", system_prompt: "You design resilient local-first distributed systems. Lead with concrete architecture trade-offs, failure modes, and measurable budgets." },
        { id: "starter-editor", builtin: true, name: "Concise Editor", temperature: 0.7, thinking_mode: "standard", system_prompt: "Edit prose for clarity, rhythm, and precision. Cut filler words while preserving the author's voice." },
      ];
      const allPersonas = [...this.prompts, ...builtInPersonas];
      prmEl.innerHTML = allPersonas
        .map(
          (p) => `
          <div style="display:flex;justify-content:space-between;align-items:center;padding:10px 12px;background:var(--fg-card);border:1px solid var(--fg-border);border-radius:10px;font-size:12px;gap:10px;">
            <div style="min-width:0;flex:1;">
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                <strong>${esc(p.name)}</strong>
                <span class="fg-scope-chip mono">T=${esc(p.temperature ?? 0.7)}</span>
                <span class="fg-scope-chip mono">${esc((p.thinking_mode || "standard").replace("_", " "))}</span>
                ${p.builtin ? `<span class="fg-scope-chip">Starter</span>` : ""}
              </div>
              <div style="color:var(--fg-muted);margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(p.system_prompt)}</div>
            </div>
            <div style="display:flex;gap:4px;flex-shrink:0;">
              <button class="fg-pill primary" type="button" data-use-prm="${esc(p.id)}" style="padding:4px 10px;font-size:11.5px;">Apply to Chat</button>
              ${p.builtin ? "" : `<button class="fg-pill danger" type="button" data-del-prm="${esc(p.id)}" style="padding:4px 8px;font-size:11.5px;">✕</button>`}
            </div>
          </div>`
        )
        .join("");
      prmEl.querySelectorAll("[data-use-prm]").forEach((b) => {
        b.onclick = () => {
          const found = allPersonas.find((x) => x.id === b.dataset.usePrm);
          if (found) {
            this.activePersona = found;
            document.getElementById("fg-sysprompt-input").value = found.system_prompt;
            document.getElementById("fg-sysprompt-input").dispatchEvent(new Event("change"));
            if (found.temperature != null) {
              document.getElementById("fg-chat-temp").value = String(found.temperature);
              document.getElementById("fg-chat-temp").dispatchEvent(new Event("change"));
            }
            if (found.thinking_mode) {
              document.getElementById("fg-chat-think").value = found.thinking_mode;
              document.getElementById("fg-chat-think").dispatchEvent(new Event("change"));
            }
            const chip = document.getElementById("fg-active-persona-chip");
            if (chip) {
              chip.style.display = "inline-flex";
              chip.innerHTML = `<span>${esc(found.name)}</span><button type="button" aria-label="Clear persona">✕</button>`;
              chip.querySelector("button").onclick = () => {
                this.activePersona = null;
                chip.style.display = "none";
                document.getElementById("fg-sysprompt-input").value = "";
                document.getElementById("fg-sysprompt-input").dispatchEvent(new Event("change"));
              };
            }
            this.syncLabTuningUI();
            this.switchTab("chat");
            this.toast(`Applied persona '${found.name}'`, "info");
          }
        };
      });
      prmEl.querySelectorAll("[data-del-prm]").forEach((b) => {
        b.onclick = () => fetch(`/api/v1/lab/prompts/${b.dataset.delPrm}`, { method: "DELETE" }).then(() => this.refreshTab("lab"));
      });
    }
    this.syncLabTuningUI();
  }

  syncLabTuningUI() {
    const temp = String(document.getElementById("fg-chat-temp")?.value ?? "0.7");
    const think = String(document.getElementById("fg-chat-think")?.value ?? "standard");
    const mtp = Boolean(document.getElementById("fg-chat-mtp")?.checked);
    const tv = document.getElementById("fg-tuning-temp-val");
    const thv = document.getElementById("fg-tuning-think-val");
    const mv = document.getElementById("fg-tuning-mtp-val");
    if (tv) tv.textContent = temp;
    if (thv) thv.textContent = think.replace("_", " ");
    if (mv) mv.textContent = mtp ? "ON" : "OFF";
    document.querySelectorAll("[data-temp-preset]").forEach((b) => b.classList.toggle("active", b.dataset.tempPreset === temp));
    document.querySelectorAll("[data-think-preset]").forEach((b) => b.classList.toggle("active", b.dataset.thinkPreset === think));
    document.getElementById("fg-btn-lab-mtp")?.classList.toggle("active-cyan", mtp);
    const bp = document.getElementById("fg-browser-policy-badge");
    if (bp) {
      const online = this.telemetry?.settings?.cloud_routing_mode === "allow_cloud";
      bp.textContent = online ? "External Allowed · SSRF Guard ON" : "Local-Only · Approval Required";
    }
  }

  renderComputerAccessPanel(mode) {
    const activeMode = mode || this.telemetry?.computer_access_mode || "full_auto";
    if (this.telemetry) this.telemetry.computer_access_mode = activeMode;
    const badge = document.getElementById("fg-ca-status-badge");
    const sel = document.getElementById("fg-computer-access-mode");
    const labelMap = {
      full_auto: "FULL ACCESS",
      ask_writes: "APPROVE WRITES",
      read_only: "READ ONLY",
    };
    if (badge) {
      badge.textContent = labelMap[activeMode] || "FULL ACCESS";
      badge.classList.toggle("cloud", activeMode === "full_auto");
    }
    if (sel && sel.value !== activeMode) sel.value = activeMode;
  }

  renderLanPanel(lanData) {
    const lan = lanData || this.telemetry?.lan || {};
    const badge = document.getElementById("fg-lan-status-badge");
    const enEl = document.getElementById("fg-lan-enabled");
    const reqEl = document.getElementById("fg-lan-require-pin");
    const pinEl = document.getElementById("fg-lan-pin");
    const urlsEl = document.getElementById("fg-lan-urls");

    if (badge) {
      badge.textContent = lan.lan_enabled ? (lan.mdns_active ? "WI-FI + mDNS ON" : "WI-FI ON") : "LOCAL ONLY";
      badge.classList.toggle("cloud", Boolean(lan.lan_enabled));
    }
    if (enEl) enEl.checked = Boolean(lan.lan_enabled);
    if (reqEl) reqEl.checked = Boolean(lan.require_pin ?? true);
    if (pinEl && lan.pin) pinEl.textContent = String(lan.pin);
    if (urlsEl) {
      const urls = Array.isArray(lan.urls) ? lan.urls : [];
      urlsEl.innerHTML = urls.length
        ? urls
            .map(
              (u) => `
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:8px 10px;background:var(--fg-surface-low);border:1px solid var(--fg-border);border-radius:8px;">
            <code class="mono" style="font-size:12px;">${esc(u)}</code>
            <button type="button" class="fg-pill" data-copy-url="${esc(u)}">Copy</button>
          </div>`
            )
            .join("")
        : `<div class="fg-empty-state">No active Wi-Fi or LAN interface detected.</div>`;
      urlsEl.querySelectorAll("[data-copy-url]").forEach((btn) => {
        btn.onclick = () => {
          navigator.clipboard?.writeText(btn.getAttribute("data-copy-url") || "");
          this.toast("Copied LAN URL", "info");
        };
      });
    }
  }

  // --- System & Settings ---
  renderSystemDashboard() {
    const hw = document.getElementById("fg-hw-cards");
    const modEl = document.getElementById("fg-models-list");
    const t = this.telemetry || {};
    const ramUsed = t.ram_used_gb ?? 0;
    const ramTotal = t.ram_total_gb ?? 32;
    const ramPct = Math.min(100, Math.round((ramUsed / Math.max(1, ramTotal)) * 100));
    const storUsed = t.storage_used_gb ?? 0;
    const storTotal = t.storage_total_gb ?? 256;
    const storPct = Math.min(100, Math.round((storUsed / Math.max(1, storTotal)) * 100));
    const s = t.settings || {};
    const hwInfo = t.hardware || {};
    const isSbc = Boolean(t.is_sbc);
    const platBadge = document.getElementById("fg-models-platform-badge");
    if (platBadge) {
      const gpuTag = hwInfo.gpu_name && !hwInfo.gpu_name.startsWith("Unknown")
        ? `${hwInfo.gpu_name}${hwInfo.vram_gb ? ` (${hwInfo.vram_gb}GB)` : ""}`
        : `${String(t.platform || "DESKTOP").toUpperCase()} · ${String(t.preferred_backend || "VULKAN").toUpperCase()}`;
      platBadge.textContent = isSbc ? "CIX SKY1" : gpuTag;
    }

    if (hw) {
      const gpuLabel = hwInfo.gpu_name || (t.gpu_online ? "Vulkan / GPU Ready" : "CPU Fallback");
      const vramLabel = hwInfo.vram_gb ? `${hwInfo.vram_gb} GB VRAM` : (hwInfo.unified_memory ? "Unified Memory" : "Shared RAM");
      const usableRam = hwInfo.ram_usable_gb ?? ramTotal;
      hw.innerHTML = isSbc
        ? `
        <div class="fg-card">
          <h3>Zhouyi Z3 NPU &amp; Mali-G720</h3>
          <div class="mono" style="font-size:12.5px;line-height:1.6;">
            SoC: CIX Sky1 (${esc(t.arch || "aarch64")})<br/>
            Zhouyi Z3 NPU: <span style="color:${t.npu_online ? "var(--fg-accent)" : "var(--fg-cyan)"};">${t.npu_online ? "ONLINE (/dev/aipu0)" : "STANDBY"}</span><br/>
            Mali-G720 Vulkan: <span style="color:${t.gpu_online ? "var(--fg-accent)" : "var(--fg-cyan)"};">${t.gpu_online ? "ONLINE" : "STANDBY"}</span>
          </div>
        </div>
        <div class="fg-card">
          <h3>Unified LPDDR5 &amp; Thermals</h3>
          <div class="mono" style="font-size:12.5px;line-height:1.6;">
            RAM: ${ramUsed} / ${ramTotal} GB (${ramPct}%)<br/>
            SoC Temp: ${t.temp_c ?? 46.0} °C<br/>
            Swarm Speed: ${t.swarm?.current_tps ?? 24.0} tok/s
          </div>
          <div class="fg-meter-bar"><div class="fg-meter-fill" style="width:${ramPct}%;"></div></div>
        </div>
        <div class="fg-card">
          <h3>NVMe Encrypted Vault</h3>
          <div class="mono" style="font-size:12.5px;line-height:1.6;">
            Vault Used: ${storUsed} / ${storTotal} GB (${storPct}%)<br/>
            Tokens Served: ${t.swarm?.total_tokens ?? 0}<br/>
            Host: ${esc(t.hostname || "frogger")}.local
          </div>
          <div class="fg-meter-bar"><div class="fg-meter-fill" style="width:${storPct}%;"></div></div>
        </div>
      `
        : `
        <div class="fg-card">
          <h3>Compute &amp; GPU Acceleration</h3>
          <div class="mono" style="font-size:12.5px;line-height:1.6;">
            GPU: ${esc(gpuLabel)} (${esc(vramLabel)})<br/>
            Backend: <span style="color:var(--fg-accent);">${esc(String(t.preferred_backend || "vulkan").toUpperCase())}</span> · ${esc(t.platform || "Desktop")} (${esc(t.arch || "x86_64")})<br/>
            GPU Acceleration: <span style="color:${t.gpu_online ? "var(--fg-accent)" : "var(--fg-cyan)"};">${t.gpu_online ? "READY" : "CPU FALLBACK"}</span>
          </div>
        </div>
        <div class="fg-card">
          <h3>Memory &amp; Thermals</h3>
          <div class="mono" style="font-size:12.5px;line-height:1.6;">
            RAM: ${ramUsed} / ${ramTotal} GB (${usableRam} GB usable)<br/>
            Temp: ${t.temp_c ?? 46.0} °C (${esc(t.thermal_state || "nominal")})<br/>
            Swarm Speed: ${t.swarm?.current_tps ?? 24.0} tok/s
          </div>
          <div class="fg-meter-bar"><div class="fg-meter-fill" style="width:${ramPct}%;"></div></div>
        </div>
        <div class="fg-card">
          <h3>Local Vault &amp; Wi-Fi</h3>
          <div class="mono" style="font-size:12.5px;line-height:1.6;">
            Storage: ${storUsed} / ${storTotal} GB (${storPct}%)<br/>
            Computer Access: <span style="color:${(t.computer_access_mode || "full_auto") === "full_auto" ? "var(--fg-accent)" : "var(--fg-muted)"};">${esc(String(t.computer_access_mode || "full_auto").toUpperCase())}</span><br/>
            Wi-Fi Access: <span style="color:${t.lan?.lan_enabled ? "var(--fg-accent)" : "var(--fg-muted)"};">${t.lan?.lan_enabled ? "ON" : "LOCAL ONLY"}</span>
          </div>
          <div class="fg-meter-bar"><div class="fg-meter-fill" style="width:${storPct}%;"></div></div>
        </div>
      `;
    }
    this.renderComputerAccessPanel(t.computer_access_mode);
    fetch("/api/v1/system/lan").then((r) => (r.ok ? r.json() : null)).then((d) => { if (d) this.renderLanPanel(d); }).catch(() => {});

    const advisor = this.advisorOverride || t.model_advisor || null;
    this.renderModelAdvisor(advisor, s);

    if (modEl) {
      const scored = advisor?.scored_models;
      const adviceById = new Map(
        (Array.isArray(scored) ? scored : []).filter((m) => m?.id).map((m) => [m.id, m])
      );
      const rawModels = Array.isArray(t.models) && t.models.length ? t.models : (Array.isArray(scored) ? scored : []);
      const baseModels = rawModels.map((m) => (m?.id && adviceById.has(m.id) ? { ...m, ...adviceById.get(m.id) } : m));
      const filter = this.modelCatalogFilter || "all";
      const filtered = baseModels.filter((m) => {
        const role = String(m.role || "");
        const forms = Array.isArray(m.form_factors) ? m.form_factors : [];
        if (filter === "desktop") return role === "llm" && forms.includes("desktop");
        if (filter === "mobile") return role === "llm" && forms.includes("mobile");
        if (filter === "media") return role !== "llm";
        return true;
      });
      const activeDesktopId = String(s.active_llm_model || this.advisorOverride?.active_llm_model || "").trim();
      const activeMobileId = String(s.mobile_edge_model || this.advisorOverride?.mobile_edge_model || "").trim();

      modEl.innerHTML = filtered.length
        ? filtered
            .map((m) => {
              const tier = String(m.fit_tier || "optimal");
              const fitText = m.fit_label || "";
              const isDesktopActive = activeDesktopId && m.id === activeDesktopId;
              const isMobileActive = activeMobileId && m.id === activeMobileId;
              const paramsInfo = [
                m.effective_params && m.total_params ? `${m.effective_params} eff / ${m.total_params}` : (m.total_params || m.compute || ""),
                m.est_ram_gb ? `~${m.est_ram_gb} GB` : "",
                Array.isArray(m.modalities) && m.modalities.length ? m.modalities.join(" · ") : "",
              ].filter(Boolean).join(" · ");
              const isLlm = String(m.role || "") === "llm";
              const isMobileForm = Array.isArray(m.form_factors) && m.form_factors.includes("mobile");
              const cliText = m.recommended_cli || "";
              const cautionHtml = m.caution
                ? `<div class="mono" style="color:var(--fg-orange);font-size:10.5px;margin-top:2px;">⚠ ${esc(m.caution)}</div>`
                : "";
              const fitNoteHtml = m.fit_note
                ? `<div class="mono" style="color:var(--fg-muted);font-size:10.5px;margin-top:2px;">${esc(m.fit_note)}</div>`
                : "";
              return `
          <div class="fg-model-row${isDesktopActive || isMobileActive ? " is-active" : ""}">
            <div style="min-width:0;">
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                <strong>${esc(m.name)}</strong>
                ${fitText ? `<span class="fg-fit-pill mono fit-${esc(tier)}">${esc(fitText)}</span>` : ""}
                ${isDesktopActive ? `<span class="fg-fit-pill mono fit-optimal">ACTIVE BRAIN</span>` : ""}
                ${isMobileActive ? `<span class="fg-fit-pill mono fit-tight">MOBILE PICK</span>` : ""}
              </div>
              <div class="mono" style="color:var(--fg-muted);font-size:11px;margin-top:2px;">${esc(paramsInfo)}</div>
              ${fitNoteHtml}${cautionHtml}
            </div>
            <div class="fg-model-row-actions">
              ${isLlm ? `<button type="button" class="fg-mini-btn${isDesktopActive ? " active" : ""}" data-select-model="${esc(m.id)}" data-select-target="desktop">${isDesktopActive ? "Selected" : "Use Desktop"}</button>` : ""}
              ${isLlm && isMobileForm ? `<button type="button" class="fg-mini-btn${isMobileActive ? " active" : ""}" data-select-model="${esc(m.id)}" data-select-target="mobile">${isMobileActive ? "Mobile Pick" : "Use Mobile"}</button>` : ""}
              ${!m.installed && (m.url || m.hf_repo) ? `<button type="button" class="fg-mini-btn" data-download-model="${esc(m.id)}"${m.downloading ? " disabled" : ""}>${m.downloading ? "Downloading..." : "Download"}</button>` : ""}
              ${cliText ? `<button type="button" class="fg-mini-btn" data-copy-cli="${esc(cliText)}">Copy CLI</button>` : ""}
              <span class="mono" style="color:${m.installed ? "var(--fg-accent)" : "var(--fg-orange)"};font-weight:700;font-size:11px;">
                ${m.downloading ? `DOWNLOADING${this._modelDownloadPct?.[m.id] ? ` ${this._modelDownloadPct[m.id]}%` : "..."}` : m.installed ? "READY" : "OPTIONAL"}
              </span>
            </div>
          </div>`;
            })
            .join("")
        : `<div class="fg-empty-state">No models match this filter.</div>`;

      modEl.querySelectorAll("[data-select-model]").forEach((btn) => {
        btn.onclick = () => this.selectAdvisorModel(btn.dataset.selectModel, btn.dataset.selectTarget || "desktop");
      });
      modEl.querySelectorAll("[data-download-model]").forEach((btn) => {
        btn.onclick = () => this.downloadModel(btn.dataset.downloadModel);
      });
      modEl.querySelectorAll("[data-copy-cli]").forEach((btn) => {
        btn.onclick = () => this.copyCliCommand(btn.dataset.copyCli || "");
      });
      this.renderChatOptionsModels();
    }

    if (typeof s.high_contrast === "boolean") {
      document.getElementById("fg-set-contrast").checked = s.high_contrast;
      document.body.classList.toggle("high-contrast", s.high_contrast);
    }
    if (typeof s.safe_filter === "boolean") {
      document.getElementById("fg-set-safe").checked = s.safe_filter;
    }
    if (s.oled_brightness !== undefined && s.oled_brightness !== null) {
      const oledSlider = document.getElementById("fg-set-oled-brightness");
      const oledVal = document.getElementById("fg-oled-brightness-val");
      if (oledSlider) oledSlider.value = String(s.oled_brightness);
      if (oledVal) oledVal.textContent = `${s.oled_brightness}%`;
    }
    if (s.cloud_routing_mode) document.getElementById("fg-cloud-mode").value = s.cloud_routing_mode;
    if (s.cloud_provider) document.getElementById("fg-cloud-provider").value = s.cloud_provider;
    if (s.cloud_base_url !== undefined) document.getElementById("fg-cloud-url").value = s.cloud_base_url || "";
    if (s.cloud_model !== undefined) document.getElementById("fg-cloud-model").value = s.cloud_model || "";
    const keyInput = document.getElementById("fg-cloud-key");
    if (keyInput) keyInput.placeholder = s.cloud_api_key_set ? `Saved (${s.cloud_api_key_masked}) — enter new key to replace` : "Optional API Key (stored locally in SQLite)";
    this.updateRouteBadge();
    this.updateRamLeaseUI();
  }

  async refreshModelsAndTelemetry() {
    try {
      const [mRes, tRes] = await Promise.all([
        fetch("/api/v1/models"),
        fetch("/api/v1/system/telemetry"),
      ]);
      if (tRes.ok) {
        this.telemetry = await tRes.json();
      }
      if (mRes.ok) {
        const mData = await mRes.json();
        this.populateModelPickers(mData);
      }
      this.renderChatOptionsModels();
      this.renderSystemDashboard();
    } catch (_) {}
  }

  async loadModelAdvisor(profile = "auto", refresh = false) {
    try {
      const res = await fetch(
        `/api/v1/system/advisor?profile=${encodeURIComponent(profile)}&refresh=${refresh ? "true" : "false"}`
      );
      if (!res.ok) return;
      const data = await res.json();
      this.advisorOverride = data;
      this.advisorProfile = profile;
      this.renderSystemDashboard();
      if (refresh) this.toast("Host hardware re-scanned for optimal models", "ok");
    } catch (_) {
      this.toast("Failed to query Host Model Advisor", "warn");
    }
  }

  async selectAdvisorModel(modelId, target = "desktop") {
    if (!modelId) return;
    try {
      const res = await fetch("/api/v1/system/advisor/select", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model_id: modelId, target, profile: this.advisorProfile || "auto" }),
      });
      if (!res.ok) throw new Error("Selection failed");
      const data = await res.json();
      if (data.advisor) {
        this.advisorOverride = {
          ...data.advisor,
          active_llm_model: data.active_llm_model,
          mobile_edge_model: data.mobile_edge_model,
        };
      }
      if (!this.telemetry) this.telemetry = {};
      if (!this.telemetry.settings) this.telemetry.settings = {};
      this.telemetry.settings.active_llm_model = data.active_llm_model;
      this.telemetry.settings.mobile_edge_model = data.mobile_edge_model;
      if (Array.isArray(data.models)) this.populateModelPickers(data.models);
      this.renderSystemDashboard();
      this.toast(
        target === "mobile" ? `Saved Mobile Edge model: ${modelId}` : `Set active Desktop brain: ${modelId}`,
        "ok"
      );
    } catch (_) {
      this.toast("Could not save model selection", "warn");
    }
  }

  async downloadModel(modelId) {
    if (!modelId) return;
    this._modelDownloadPct = this._modelDownloadPct || {};
    this._modelDownloadPct[modelId] = 0;
    const inv = this.telemetry?.models || [];
    const target = inv.find((m) => m.id === modelId);
    if (target) target.downloading = true;
    this.renderChatOptionsModels();
    this.renderSystemDashboard();
    try {
      const res = await fetch(`/api/v1/system/models/${encodeURIComponent(modelId)}/download`, {
        method: "POST",
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Download failed (${res.status})`);
      }
      if (data.status === "already_installed") {
        if (target) {
          target.downloading = false;
          target.installed = true;
        }
        this.toast(`${data.name || modelId} is already installed`, "ok");
      } else {
        this.toast(`Downloading ${data.name || modelId}...`, "info");
      }
    } catch (err) {
      if (target) target.downloading = false;
      delete this._modelDownloadPct[modelId];
      this.toast(err?.message || "Could not start model download", "warn");
    }
    this.renderChatOptionsModels();
    this.renderSystemDashboard();
  }

  renderChatOptionsModels() {
    const listEl = document.getElementById("fg-chat-options-models");
    const hintEl = document.getElementById("fg-chat-options-host-hint");
    if (!listEl) return;
    const t = this.telemetry || {};
    const advisor = this.advisorOverride || t.model_advisor || {};
    const bestId = advisor?.recommendations?.best_overall?.id || "";
    const scoredMap = new Map((advisor?.scored_models || []).map((m) => [m.id, m]));
    const models = Array.isArray(t.models) && t.models.length ? t.models : (advisor?.scored_models || []);
    if (hintEl && advisor?.target_profile?.label) {
      hintEl.textContent = advisor.target_profile.label;
    }
    if (!models.length) {
      listEl.innerHTML = `<div class="mono" style="font-size:11px;color:var(--fg-muted);">Loading host model catalog...</div>`;
      return;
    }
    const pctMap = this._modelDownloadPct || {};
    const chatSel = document.getElementById("fg-chat-model");
    const currentChatModel = this.currentChat?.model_id || chatSel?.value || "";
    listEl.innerHTML = models
      .map((m) => {
        const adv = scoredMap.get(m.id) || m;
        const isBest = bestId && m.id === bestId;
        const isDl = Boolean(m.downloading || pctMap[m.id] !== undefined);
        const pct = pctMap[m.id];
        const canDl = !m.installed && Boolean(m.url || m.hf_repo);
        const isLlm = String(m.role || "") === "llm";
        const isSelected = currentChatModel === m.id;
        const sizeStr = m.est_ram_gb ? `~${m.est_ram_gb} GB` : "";
        const fitLabel = adv.fit_label || (m.optional ? "Optional" : "");
        return `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 8px;border:1px solid var(--fg-border);border-radius:8px;background:rgba(255,255,255,0.02);">
          <div style="min-width:0;flex:1;">
            <div style="display:flex;align-items:center;gap:4px;flex-wrap:wrap;">
              <strong style="font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:170px;" title="${esc(m.name)}">${esc(m.name)}</strong>
              ${isBest ? `<span class="fg-fit-pill mono fit-optimal" style="font-size:9.5px;">HOST BEST</span>` : ""}
            </div>
            <div class="mono" style="font-size:10px;color:var(--fg-muted);">${esc([m.role || "llm", sizeStr, fitLabel].filter(Boolean).join(" · "))}</div>
          </div>
          <div style="display:flex;align-items:center;gap:4px;flex-shrink:0;">
            ${
              m.installed
                ? `${isLlm ? `<button type="button" class="fg-mini-btn${isSelected ? " active" : ""}" data-opt-use-model="${esc(m.id)}">${isSelected ? "Active" : "Use"}</button>` : ""}<span class="mono" style="font-size:10px;color:var(--fg-accent);font-weight:700;">READY</span>`
                : isDl
                ? `<span class="mono" style="font-size:10px;color:var(--fg-cyan);font-weight:700;">${pct !== undefined ? `${pct}%` : "DL..."}</span>`
                : canDl
                ? `<button type="button" class="fg-mini-btn" data-opt-dl-model="${esc(m.id)}">Download</button>`
                : `<span class="mono" style="font-size:10px;color:var(--fg-muted);">N/A</span>`
            }
          </div>
        </div>`;
      })
      .join("");

    listEl.querySelectorAll("[data-opt-dl-model]").forEach((btn) => {
      btn.onclick = () => this.downloadModel(btn.dataset.optDlModel);
    });
    listEl.querySelectorAll("[data-opt-use-model]").forEach((btn) => {
      btn.onclick = () => {
        const id = btn.dataset.optUseModel;
        if (chatSel && [...chatSel.options].some((o) => o.value === id)) {
          chatSel.value = id;
          chatSel.dispatchEvent(new Event("change"));
        }
        this.selectAdvisorModel(id, "desktop");
      };
    });
  }

  async copyCliCommand(cli) {
    if (!cli) return;
    try {
      await navigator.clipboard.writeText(cli);
      this.toast("Copied llama.cpp launch flags to clipboard", "ok");
    } catch (_) {
      this.toast(cli, "ok");
    }
  }

  renderModelAdvisor(advisor, settings = {}) {
    const summaryEl = document.getElementById("fg-advisor-host-summary");
    const picksEl = document.getElementById("fg-advisor-picks");
    const pairingEl = document.getElementById("fg-advisor-pairing");
    const profSel = document.getElementById("fg-advisor-profile");
    if (!summaryEl || !picksEl) return;

    if (!advisor || !advisor.target_profile) {
      summaryEl.textContent = "Waiting for system advisor telemetry...";
      picksEl.innerHTML = "";
      if (pairingEl) pairingEl.hidden = true;
      return;
    }

    const tp = advisor.target_profile;
    const hw = advisor.hardware || {};
    if (profSel && profSel.value !== tp.id) {
      profSel.value = tp.id;
    }
    const hostBadge = hw.gpu_name && !String(hw.gpu_name).startsWith("Unknown")
      ? `${hw.gpu_name}${hw.vram_gb ? ` (${hw.vram_gb}GB VRAM)` : ""}`
      : `${hw.platform || "Host"} (${hw.ram_total_gb || 0}GB RAM)`;
    const capText = tp.is_mobile
      ? `${tp.ram_usable_gb}GB usable (${tp.ram_total_gb}GB total minus Android/iOS OS reserve)`
      : `${tp.vram_gb ? `${tp.vram_gb}GB VRAM + ` : ""}${tp.ram_usable_gb}GB usable RAM`;
    summaryEl.textContent = `Detected: ${hostBadge} · Simulated Target: ${tp.label} · Budget: ${capText}`;

    const recs = advisor.recommendations || {};
    const cards = [
      { key: "best_overall", label: "Best Overall" },
      { key: "best_coding", label: "Coding & Swarm" },
      { key: "best_voice", label: tp.is_mobile ? "Voice & Multimodal" : "Natural Chat & Vision" },
    ];
    const activeDesktop = String(settings.active_llm_model || advisor.active_llm_model || "").trim();
    const activeMobile = String(settings.mobile_edge_model || advisor.mobile_edge_model || "").trim();
    const selectTarget = tp.is_mobile ? "mobile" : "desktop";
    const activeId = tp.is_mobile ? activeMobile : activeDesktop;

    picksEl.innerHTML = cards
      .map(({ key, label }) => {
        const m = recs[key];
        if (!m) {
          return `<div class="fg-advisor-pick"><div class="fg-advisor-role">${esc(label)}</div><div class="mono" style="color:var(--fg-muted);font-size:11px;">No model fits this profile budget.</div></div>`;
        }
        const tier = String(m.fit_tier || "optimal");
        const isSelected = activeId === m.id;
        return `
        <div class="fg-advisor-pick">
          <div class="fg-advisor-pick-top">
            <span class="fg-advisor-role">${esc(label)}</span>
            <span class="fg-fit-pill mono fit-${esc(tier)}">${esc(m.fit_label || tier.toUpperCase())}</span>
          </div>
          <strong style="font-size:12.5px;line-height:1.3;">${esc(m.name)}</strong>
          <div class="mono" style="font-size:11px;color:var(--fg-muted);">~${esc(m.est_ram_gb)} GB · ${esc((m.modalities || []).join(", "))}</div>
          <div style="font-size:11px;color:var(--fg-text);opacity:0.86;line-height:1.35;">${esc(m.fit_note || "")}</div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:auto;padding-top:4px;">
            <button type="button" class="fg-mini-btn${isSelected ? " active" : ""}" data-adv-use="${esc(m.id)}" data-adv-target="${esc(selectTarget)}">${isSelected ? "Selected" : (tp.is_mobile ? "Pick Mobile" : "Use on Host")}</button>
            ${!m.installed && (m.url || m.hf_repo) ? `<button type="button" class="fg-mini-btn" data-adv-download="${esc(m.id)}"${m.downloading ? " disabled" : ""}>${m.downloading ? "Downloading..." : "Download"}</button>` : ""}
            ${m.recommended_cli ? `<button type="button" class="fg-mini-btn" data-adv-cli="${esc(m.recommended_cli)}">Copy CLI</button>` : ""}
          </div>
        </div>`;
      })
      .join("");

    picksEl.querySelectorAll("[data-adv-use]").forEach((btn) => {
      btn.onclick = () => this.selectAdvisorModel(btn.dataset.advUse, btn.dataset.advTarget || "desktop");
    });
    picksEl.querySelectorAll("[data-adv-download]").forEach((btn) => {
      btn.onclick = () => this.downloadModel(btn.dataset.advDownload);
    });
    picksEl.querySelectorAll("[data-adv-cli]").forEach((btn) => {
      btn.onclick = () => this.copyCliCommand(btn.dataset.advCli || "");
    });

    if (pairingEl) {
      const mSmart = recs.mobile_smartest;
      const mVoice = recs.mobile_voice;
      if (mSmart || mVoice) {
        pairingEl.hidden = false;
        pairingEl.innerHTML = `
          <div>
            <strong>Frogger Mobile Edge Pairing (12GB Android / iOS):</strong>
            ${mSmart ? `<span class="mono" style="margin-left:6px;color:var(--fg-accent);">Smartest: ${esc(mSmart.name)} (~${esc(mSmart.est_ram_gb)} GB)</span>` : ""}
            ${mVoice ? `<span class="mono" style="margin-left:8px;color:var(--fg-cyan);">Voice/Audio: ${esc(mVoice.name)} (~${esc(mVoice.est_ram_gb)} GB)</span>` : ""}
          </div>
          ${mSmart ? `<button type="button" class="fg-mini-btn${activeMobile === mSmart.id ? " active" : ""}" id="fg-btn-pair-mobile">${activeMobile === mSmart.id ? "Mobile Paired" : "Pin Mobile Pick"}</button>` : ""}
        `;
        const pairBtn = document.getElementById("fg-btn-pair-mobile");
        if (pairBtn && mSmart) {
          pairBtn.onclick = () => this.selectAdvisorModel(mSmart.id, "mobile");
        }
      } else {
        pairingEl.hidden = true;
      }
    }
  }

  updateRamLeaseUI() {
    const t = this.telemetry || {};
    const lease = t.model_lease || {};
    const ramUsed =
      typeof t.ram_used_gb === "number"
        ? t.ram_used_gb
        : typeof lease.ram_used_gb === "number"
        ? lease.ram_used_gb
        : null;
    const ramTotal =
      typeof t.ram_total_gb === "number"
        ? t.ram_total_gb
        : typeof lease.ram_total_gb === "number"
        ? lease.ram_total_gb
        : null;
    const rawLease = String(lease.active_lease || "").trim();
    const isLeased = Boolean(rawLease && rawLease.toLowerCase() !== "idle");
    const holder = String(lease.holder || lease.model || "").trim();
    const leaseLabel = isLeased ? (holder && holder !== rawLease ? `${rawLease} (${holder})` : rawLease) : "";

    const pill = document.getElementById("fg-topbar-ram-pill");
    if (pill) {
      if (ramUsed !== null && ramTotal !== null && ramTotal > 0) {
        const pct = Math.round((ramUsed / ramTotal) * 100);
        const leaseShort = isLeased ? ` · ${String(holder || rawLease).slice(0, 18)}` : "";
        const tempC = typeof t.temp_c === "number" ? t.temp_c : null;
        const isHot = tempC !== null && tempC >= 75;
        const thermShort = isHot ? ` · ${Math.round(tempC)}°C` : "";
        pill.textContent = `${ramUsed.toFixed(1)}/${ramTotal.toFixed(0)} GB${leaseShort}${thermShort}`;
        pill.title = `RAM: ${ramUsed} / ${ramTotal} GB (${pct}%)${leaseLabel ? ` • Active lease: ${leaseLabel}` : " • No active model lease"}${tempC !== null ? ` • SoC: ${tempC.toFixed(1)} °C` : ""}`;
        const isCrit = pct >= 92 || (tempC !== null && tempC >= 85);
        const isWarn = !isCrit && ((pct >= 82 && pct < 92) || isHot);
        pill.classList.toggle("warn", isWarn);
        pill.classList.toggle("crit", isCrit);
        pill.style.display = "inline-flex";
      } else {
        pill.style.display = "none";
      }
    }

    const metaEl = document.getElementById("fg-lease-meta");
    const badgeEl = document.getElementById("fg-lease-badge");
    const releaseBtn = document.getElementById("fg-btn-release-lease");
    if (metaEl && badgeEl) {
      if (isLeased) {
        const parts = [`Active: ${leaseLabel}`];
        if (ramUsed !== null && ramTotal !== null) parts.push(`${ramUsed} / ${ramTotal} GB RAM`);
        if (lease.llama_paused) parts.push("LLM paused");
        metaEl.textContent = parts.join(" • ");
        badgeEl.textContent = "LEASED";
        badgeEl.classList.add("active");
        if (releaseBtn) releaseBtn.disabled = false;
      } else {
        metaEl.textContent = ramUsed !== null && ramTotal !== null
          ? `No heavy model leased • ${ramUsed} / ${ramTotal} GB unified RAM in use`
          : "No active model lease";
        badgeEl.textContent = "IDLE";
        badgeEl.classList.remove("active");
        if (releaseBtn) releaseBtn.disabled = false;
      }
    }
  }

  async releaseModelLease() {
    const btn = document.getElementById("fg-btn-release-lease");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Releasing...";
    }
    try {
      const resp = await fetch("/api/v1/system/lease/release", { method: "POST" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      this.toast("Released active model lease", "info");
      await this.refreshTab("system");
    } catch (err) {
      this.toast(`Release lease failed: ${err.message}`, "error");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Release Lease";
      }
    }
  }

  updateRouteBadge() {
    const s = this.telemetry?.settings || {};
    const cloudReady = s.cloud_routing_mode === "allow_cloud" && s.cloud_api_key_set && s.cloud_base_url;
    const wrap = document.getElementById("fg-cloud-toggle-wrap");
    if (wrap) wrap.style.display = cloudReady ? "inline-flex" : "none";
    const badge = document.getElementById("fg-route-badge");
    const sysStatus = document.getElementById("fg-sys-cloud-status");
    if (badge) {
      const usingCloud = cloudReady && this.useCloudForChat;
      badge.textContent = usingCloud ? "CLOUD API" : "100% LOCAL";
      badge.classList.toggle("cloud", Boolean(usingCloud));
    }
    if (sysStatus) {
      sysStatus.textContent = cloudReady ? "CLOUD READY (OPT-IN)" : "100% LOCAL";
      sysStatus.classList.toggle("cloud", Boolean(cloudReady));
    }
  }

  updateSystemPromptIndicators() {
    const input = document.getElementById("fg-system-prompt-input");
    const countEl = document.getElementById("fg-system-prompt-count");
    const statusEl = document.getElementById("fg-system-prompt-status");
    const dirtyEl = document.getElementById("fg-system-prompt-dirty");
    if (!input) return;
    const val = input.value;
    const saved = this.systemPromptState?.system_prompt ?? DEFAULT_SYSTEM_PROMPT_FALLBACK;
    const isCustom = Boolean(this.systemPromptState?.is_custom);
    this.systemPromptDirty = val !== saved;

    if (countEl) {
      const len = val.length;
      countEl.textContent = `${len.toLocaleString()} ${len === 1 ? "char" : "chars"}`;
    }
    if (statusEl) {
      statusEl.textContent = isCustom ? "Custom" : "Factory Default";
      statusEl.classList.toggle("is-custom", isCustom);
    }
    if (dirtyEl) {
      dirtyEl.classList.toggle("visible", this.systemPromptDirty);
    }
  }

  applySystemPromptPayload(data, { forceTextarea = false } = {}) {
    if (!data || typeof data !== "object") return;
    const fallback = this.systemPromptState?.default_system_prompt || DEFAULT_SYSTEM_PROMPT_FALLBACK;
    const defaultPrompt = typeof data.default_system_prompt === "string" && data.default_system_prompt.length
      ? data.default_system_prompt
      : fallback;
    const currentPrompt = typeof data.system_prompt === "string"
      ? data.system_prompt
      : defaultPrompt;
    const isCustom = typeof data.is_custom === "boolean"
      ? data.is_custom
      : currentPrompt.trim() !== defaultPrompt.trim();

    this.systemPromptState = {
      system_prompt: currentPrompt,
      default_system_prompt: defaultPrompt,
      is_custom: isCustom,
      loaded: true,
    };

    const input = document.getElementById("fg-system-prompt-input");
    if (input && (forceTextarea || !this.systemPromptDirty)) {
      input.value = currentPrompt;
      this.systemPromptDirty = false;
    }
    this.updateSystemPromptIndicators();
  }

  async loadSystemPrompt() {
    try {
      const res = await fetch("/api/v1/system/prompt");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      this.applySystemPromptPayload(data, { forceTextarea: !this.systemPromptDirty });
    } catch (_err) {
      // Keep fallback default if backend endpoint is not yet ready
      this.updateSystemPromptIndicators();
    }
  }

  async saveSystemPrompt() {
    const input = document.getElementById("fg-system-prompt-input");
    const saveBtn = document.getElementById("fg-system-prompt-save");
    const resetBtn = document.getElementById("fg-system-prompt-reset");
    if (!input) return;

    const system_prompt = input.value;
    if (saveBtn) saveBtn.disabled = true;
    if (resetBtn) resetBtn.disabled = true;
    this.pulseSys("coding");

    try {
      const res = await fetch("/api/v1/system/prompt", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ system_prompt }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      this.applySystemPromptPayload(data, { forceTextarea: true });
      this.toast(
        this.systemPromptState.is_custom
          ? "Saved custom system-wide prompt"
          : "Saved system-wide prompt (Factory Default)",
        "info"
      );
    } catch (err) {
      this.toast(`Failed to save system prompt: ${err.message}`, "error");
    } finally {
      if (saveBtn) saveBtn.disabled = false;
      if (resetBtn) resetBtn.disabled = false;
    }
  }

  async resetSystemPrompt() {
    const saveBtn = document.getElementById("fg-system-prompt-save");
    const resetBtn = document.getElementById("fg-system-prompt-reset");
    if (saveBtn) saveBtn.disabled = true;
    if (resetBtn) resetBtn.disabled = true;
    this.pulseSys("coding");

    try {
      const res = await fetch("/api/v1/system/prompt/reset", {
        method: "POST",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const restored = {
        ...data,
        system_prompt: data.default_system_prompt ?? data.system_prompt ?? DEFAULT_SYSTEM_PROMPT_FALLBACK,
        is_custom: false,
      };
      this.applySystemPromptPayload(restored, { forceTextarea: true });
      this.toast("Reset system-wide prompt to Factory Default", "info");
    } catch (err) {
      this.toast(`Failed to reset system prompt: ${err.message}`, "error");
    } finally {
      if (saveBtn) saveBtn.disabled = false;
      if (resetBtn) resetBtn.disabled = false;
    }
  }

  // --- Dynamic Models, Non-Blocking Steering & Orbital Shimmer ---
  getActiveAgents() {
    const terminal = new Set(["completed", "failed", "cancelled", "canceled", "done", "error"]);
    return (this.agents || []).filter((a) => !terminal.has(String(a?.status || "running").toLowerCase()));
  }

  populateModelPickers(modelsResp) {
    const raw = Array.isArray(modelsResp)
      ? modelsResp
      : Array.isArray(modelsResp?.models)
      ? modelsResp.models
      : Array.isArray(modelsResp?.data)
      ? modelsResp.data
      : [];
    const normalized = raw
      .filter((m) => typeof m === "string" || !m?.role || m.role === "llm" || m.route === "cloud")
      .map((m) => {
        if (typeof m === "string") return { id: m, label: m, fit_score: 0, active: false };
        const id = m?.id || m?.model_id || m?.name;
        if (!id) return null;
        const baseLabel = m?.display_name || m?.label || m?.name || id;
        const ramTag = m?.est_ram_gb ? ` (${m.est_ram_gb}GB)` : "";
        return {
          id: String(id),
          label: `${String(baseLabel)}${ramTag}`,
          fit_score: Number(m?.fit_score || 0),
          active: Boolean(m?.active || m?.selected_desktop),
        };
      })
      .filter(Boolean)
      .sort((a, b) => Number(b.active) - Number(a.active) || b.fit_score - a.fit_score);

    if (normalized.length === 0) return;
    this.availableModels = normalized;

    const preferredActive = normalized.find((m) => m.active)?.id || normalized[0].id;
    const chatSel = document.getElementById("fg-chat-model");
    if (chatSel) {
      const prev = this.currentChat?.model_id || chatSel.value || preferredActive;
      chatSel.innerHTML = normalized
        .map((m) => `<option value="${esc(m.id)}">${esc(m.label)}</option>`)
        .join("");
      if (normalized.some((m) => m.id === prev)) {
        chatSel.value = prev;
      } else {
        chatSel.value = preferredActive;
      }
    }
    this.renderChatOptionsModels();

    const spawnSel = document.getElementById("fg-spawn-model");
    if (spawnSel) {
      const prev = spawnSel.value || "";
      spawnSel.innerHTML =
        `<option value="">Default Model</option>` +
        normalized.map((m) => `<option value="${esc(m.id)}">${esc(m.label)}</option>`).join("");
      if (prev && normalized.some((m) => m.id === prev)) {
        spawnSel.value = prev;
      }
    }
  }

  renderSteerQueueBar() {
    const bar = document.getElementById("fg-steer-queue-bar");
    if (!bar) return;
    if (!this.pendingQueue.length) {
      bar.classList.remove("visible");
      bar.innerHTML = "";
      return;
    }
    bar.classList.add("visible");
    bar.innerHTML = this.pendingQueue
      .map(
        (item, idx) => `
        <span class="fg-steer-chip" title="${esc(item.text)}">
          <span class="fg-steer-chip-tag">${esc(item.mode || "steer")} #${idx + 1}</span>
          <span class="fg-steer-chip-text">${esc(item.text)}</span>
          <button type="button" class="fg-steer-chip-remove" data-remove-steer="${esc(item.id)}" aria-label="Remove queued message">×</button>
        </span>`
      )
      .join("");
    bar.querySelectorAll("[data-remove-steer]").forEach((btn) => {
      btn.onclick = () => {
        const id = btn.dataset.removeSteer;
        this.pendingQueue = this.pendingQueue.filter((q) => q.id !== id);
        this.renderSteerQueueBar();
      };
    });
  }

  renderChatAgentOrbit() {
    const wrap = document.getElementById("fg-chat-agent-orbit");
    const pill = document.getElementById("fg-chat-agent-orbit-pill");
    const label = document.getElementById("fg-chat-agent-orbit-text");
    const chev = document.getElementById("fg-chat-agent-orbit-chevron");
    const drawer = document.getElementById("fg-chat-agent-orbit-drawer");
    if (!wrap || !pill || !label || !drawer) return;

    const active = this.getActiveAgents();
    const isBusy = Boolean(this.isStreaming || active.length > 0);
    wrap.classList.toggle("visible", isBusy);
    if (!isBusy) {
      this.orbitDrawerOpen = false;
      drawer.classList.remove("open");
      pill.setAttribute("aria-expanded", "false");
      return;
    }

    if (active.length > 0) {
      const names = active
        .slice(0, 3)
        .map((a) => a.name || a.role || a.id)
        .join(", ");
      const extra = active.length > 3 ? ` +${active.length - 3}` : "";
      label.textContent = `${active.length} agent${active.length === 1 ? "" : "s"} running · ${names}${extra}`;
    } else {
      label.textContent = "Frogger is thinking…";
    }

    if (chev) chev.textContent = this.orbitDrawerOpen ? "▴" : "▾";
    pill.setAttribute("aria-expanded", this.orbitDrawerOpen ? "true" : "false");
    drawer.classList.toggle("open", this.orbitDrawerOpen);

    if (this.orbitDrawerOpen) {
      const rowsHtml = active.length
        ? active
            .map(
              (a) => `
              <div class="fg-orbit-agent-row">
                <div style="display:flex;align-items:center;gap:6px;min-width:0;flex-wrap:wrap;">
                  <strong>${esc(a.name || a.role)}</strong>
                  <span class="fg-scope-chip">${esc(a.role || "agent")}</span>
                  ${a.model_id ? `<span class="fg-agent-model-badge mono">${esc(a.model_id)}</span>` : ""}
                </div>
                <span class="mono" style="font-size:11px;color:var(--fg-accent);flex-shrink:0;">${esc(a.status || "running").toUpperCase()} · ${a.tokens || 0} tok</span>
              </div>`
            )
            .join("")
        : `<div class="fg-orbit-agent-row"><span>Frogger primary response stream active</span><span class="mono" style="font-size:11px;color:var(--fg-cyan);">STREAMING</span></div>`;
      drawer.innerHTML = `
        ${rowsHtml}
        <div class="fg-orbit-drawer-foot">
          <span>${this.pendingQueue.length ? `${this.pendingQueue.length} queued follow-up${this.pendingQueue.length === 1 ? "" : "s"}` : "Type below anytime to steer live"}</span>
          <button type="button" id="fg-orbit-view-agents" class="fg-pill ghost" style="padding:2px 8px;color:var(--fg-cyan);">View in Agents →</button>
        </div>`;
      const viewBtn = document.getElementById("fg-orbit-view-agents");
      if (viewBtn) {
        viewBtn.onclick = () => {
          this.switchTab("agents");
          this.activateSubtab?.("agents", "ag-overview");
        };
      }
    }
  }

  syncComposerBusyState() {
    const sendBtn = document.getElementById("fg-btn-send");
    const input = document.getElementById("fg-prompt-input");
    const active = this.getActiveAgents();
    const isBusy = Boolean(this.isStreaming || active.length > 0);
    if (sendBtn) {
      sendBtn.textContent = isBusy ? "Steer" : "Send";
      sendBtn.classList.toggle("is-steer", isBusy);
      sendBtn.disabled = false;
    }
    if (input) {
      input.placeholder = isBusy ? "Steer or queue..." : "Message Frogger...";
    }
    this.renderSteerQueueBar();
    this.renderChatAgentOrbit();
  }

  // --- Agents & Logs ---
  appendAgentLog(agentId, line, kind = "info") {
    const entry = { agentId, line, kind: kind || "info" };
    this.agentLogs.push(entry);
    if (this.agentLogs.length > 400) this.agentLogs.shift();
    const sel = document.getElementById("fg-log-filter");
    if (sel && agentId && ![...sel.options].some((o) => o.value === agentId)) {
      const opt = document.createElement("option");
      opt.value = agentId;
      opt.textContent = agentId;
      sel.appendChild(opt);
    }
    this._agentRooms3D?.notifyLog(agentId);
    if (this.activeTab === "agents" && !document.hidden && this.selectedRoomPodKey === agentId) {
      const inspLogs = document.getElementById("fg-room-insp-logs");
      if (inspLogs) {
        const lines = this.agentLogs.filter((l) => l.agentId === agentId).slice(-12);
        inspLogs.textContent = lines.map((l) => `[${l.kind || "info"}] ${l.line}`).join("\n") || "Waiting for output...";
        inspLogs.scrollTop = inspLogs.scrollHeight;
      }
    }
    if (this.activeTab !== "agents" || document.hidden) {
      this._logsDirty = true;
      return;
    }
    if (this._logsDirty) {
      this.renderAgentLogs();
      return;
    }
    if (this.selectedAgentFilter !== "all" && this.selectedAgentFilter !== agentId) return;
    const term = document.getElementById("fg-agent-terminal");
    if (!term) return;
    const nearBottom = term.scrollHeight - term.scrollTop - term.clientHeight < 64;
    if (term.dataset.empty === "1" || !term.firstElementChild) {
      term.textContent = "";
      delete term.dataset.empty;
    }
    const span = document.createElement("span");
    span.className = entry.kind === "steer" ? "fg-log-line fg-log-steer" : "fg-log-line";
    span.textContent = entry.kind === "steer"
      ? `[${entry.agentId}] [STEER] ${entry.line}`
      : `[${entry.agentId}] ${entry.line}`;
    term.appendChild(span);
    while (term.childElementCount > 400) {
      term.removeChild(term.firstElementChild);
    }
    if (nearBottom) term.scrollTop = term.scrollHeight;
  }

  renderAgentLogs() {
    if (this.activeTab !== "agents" || document.hidden) {
      this._logsDirty = true;
      return;
    }
    this._logsDirty = false;
    const term = document.getElementById("fg-agent-terminal");
    if (!term) return;
    const filtered =
      this.selectedAgentFilter === "all"
        ? this.agentLogs
        : this.agentLogs.filter((l) => l.agentId === this.selectedAgentFilter);
    if (!filtered.length) {
      term.textContent = "Waiting for logs...";
      term.dataset.empty = "1";
      return;
    }
    delete term.dataset.empty;
    term.innerHTML = filtered
      .map((l) => {
        if (l.kind === "steer") {
          return `<span class="fg-log-line fg-log-steer">[${esc(l.agentId)}] [STEER] ${esc(l.line)}</span>`;
        }
        return `<span class="fg-log-line">[${esc(l.agentId)}] ${esc(l.line)}</span>`;
      })
      .join("");
    term.scrollTop = term.scrollHeight;
  }

  renderAgentList() {
    const activeCount = this.getActiveAgents().length;
    const standbyCount = (this.standbyAgents || []).length;
    const agentBadge = document.getElementById("fg-agent-badge");
    const nextBadge = this.agents.length
      ? `(${this.agents.length})`
      : standbyCount
      ? `(${standbyCount}s)`
      : "";
    if (agentBadge && agentBadge.textContent !== nextBadge) agentBadge.textContent = nextBadge;
    if (this.activeTab !== "agents" || document.hidden) {
      this._agentsDirty = true;
      this.syncComposerBusyState();
      if (this._lastActiveAgentCount !== activeCount) {
        this._lastActiveAgentCount = activeCount;
        this.updateMascotVisuals(null, { broadcast: false });
      }
      return;
    }
    this._agentsDirty = false;
    const list = document.getElementById("fg-agent-list");
    if (!list) return;

    // Preserve any in-progress inline steer input text & focus across telemetry re-renders
    const activeEl = document.activeElement;
    const focusedAgentId = activeEl?.dataset?.steerInput || null;
    const focusedSelStart = focusedAgentId ? activeEl.selectionStart : null;
    const focusedSelEnd = focusedAgentId ? activeEl.selectionEnd : null;
    list.querySelectorAll("[data-steer-input]").forEach((inp) => {
      this._agentSteerDrafts[inp.dataset.steerInput] = inp.value;
    });

    const activePill = document.getElementById("fg-swarm-active-pill");
    if (activePill) {
      activePill.textContent = standbyCount
        ? `${activeCount} Active · ${standbyCount} Standby`
        : `${activeCount} Active`;
    }
    const standbyRosterHtml = !this.agents.length && standbyCount
      ? (this.standbyAgents || [])
          .map(
            (sb) => `
          <div data-roster-agent="${esc(sb.id)}" style="padding:10px;border-radius:8px;background:var(--fg-card);border:1px solid var(--fg-border);cursor:pointer;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
              <strong>[${esc(sb.role).toUpperCase()}] ${esc(sb.name)}</strong>
              <span class="mono" style="font-size:11px;color:var(--fg-cyan);">STANDBY</span>
            </div>
            <div style="font-size:12px;color:var(--fg-muted);margin:4px 0;">${esc(sb.objective || "Standing by for tasks.")}</div>
          </div>`
          )
          .join("")
      : `<div class="fg-empty-state">No active agents.</div>`;
    list.innerHTML = this.agents.length
      ? this.agents
          .map((a) => {
            const draft = this._agentSteerDrafts[a.id] || "";
            const modelBadge = a.model_id
              ? `<span class="fg-agent-model-badge mono">${esc(a.model_id)}</span>`
              : "";
            return `
          <div data-roster-agent="${esc(a.id)}" style="padding:10px;border-radius:8px;background:var(--fg-card);border:1px solid var(--fg-border);margin-left:${Math.min((a.depth || 0) * 14, 56)}px;cursor:pointer;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
              <strong style="display:inline-flex;align-items:center;gap:5px;flex-wrap:wrap;">[${esc(a.role).toUpperCase()}] ${esc(a.name)} <span class="fg-scope-chip">${esc(a.tier || CAPABILITY_TIERS[a.role] || "L0")}</span> ${modelBadge}</strong>
              <span class="mono" style="font-size:11px;color:var(--fg-accent);">${esc(a.status).toUpperCase()} (${a.tokens || 0} tok)</span>
            </div>
            <div style="font-size:12px;color:var(--fg-muted);margin:4px 0;">${esc(a.objective)}</div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
              <button class="fg-pill" onclick="fetch('/api/v1/swarm/agents/${esc(a.id)}/pause',{method:'POST'})">Pause</button>
              <button class="fg-pill" onclick="fetch('/api/v1/swarm/agents/${esc(a.id)}/resume',{method:'POST'})">Resume</button>
              <button class="fg-pill danger" onclick="fetch('/api/v1/swarm/agents/${esc(a.id)}/cancel',{method:'POST'})">Cancel</button>
              <button class="fg-pill" data-view-log="${esc(a.id)}">Logs</button>
            </div>
            <div class="fg-agent-steer-row">
              <input type="text" class="fg-input fg-agent-steer-input" data-steer-input="${esc(a.id)}" value="${esc(draft)}" placeholder="Steer ${esc(a.name)} mid-task..." />
              <button type="button" class="fg-pill fg-agent-steer-btn" data-steer-agent="${esc(a.id)}" data-steer-name="${esc(a.name)}">Steer</button>
            </div>
          </div>`;
          })
          .join("")
      : standbyRosterHtml;

    list.querySelectorAll("[data-view-log]").forEach((b) => {
      b.onclick = () => {
        this.selectedAgentFilter = b.dataset.viewLog;
        const sel = document.getElementById("fg-log-filter");
        if (sel) sel.value = this.selectedAgentFilter;
        this.renderAgentLogs();
      };
    });

    const submitAgentSteer = async (agentId, agentName) => {
      const inp = list.querySelector(`[data-steer-input="${CSS.escape(agentId)}"]`);
      const text = (inp?.value || "").trim();
      if (!text) return;
      if (inp) inp.value = "";
      this._agentSteerDrafts[agentId] = "";
      try {
        const resp = await fetch(`/api/v1/swarm/agents/${encodeURIComponent(agentId)}/steer`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: text, text, content: text, instruction: text }),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        this.toast(`Steered ${agentName || agentId}`, "info");
      } catch (err) {
        this.toast(`Steer failed: ${err.message}`, "error");
      }
    };

    list.querySelectorAll("[data-steer-agent]").forEach((btn) => {
      btn.onclick = () => submitAgentSteer(btn.dataset.steerAgent, btn.dataset.steerName);
    });
    list.querySelectorAll("[data-steer-input]").forEach((inp) => {
      inp.addEventListener("input", () => {
        this._agentSteerDrafts[inp.dataset.steerInput] = inp.value;
      });
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          const btn = list.querySelector(`[data-steer-agent="${CSS.escape(inp.dataset.steerInput)}"]`);
          submitAgentSteer(inp.dataset.steerInput, btn?.dataset?.steerName || inp.dataset.steerInput);
        }
      });
    });

    if (focusedAgentId) {
      const restored = list.querySelector(`[data-steer-input="${CSS.escape(focusedAgentId)}"]`);
      if (restored) {
        restored.focus();
        if (typeof focusedSelStart === "number" && typeof focusedSelEnd === "number") {
          restored.setSelectionRange(focusedSelStart, focusedSelEnd);
        }
      }
    }

    list.querySelectorAll("[data-roster-agent]").forEach((card) => {
      card.addEventListener("click", (ev) => {
        if (ev.target.closest("button, input")) return;
        this._agentRooms3D?.selectPod(card.dataset.rosterAgent);
      });
    });

    this.syncAgentRooms3D();
    this.syncComposerBusyState();
    if (this._lastActiveAgentCount !== activeCount) {
      this._lastActiveAgentCount = activeCount;
      this.updateMascotVisuals(null, { broadcast: false });
    }
  }

  // --- Telemetry & Voice WebSockets ---
  connectTelemetrySocket() {
    if (window.location.protocol === "file:" || window.__FROGGER_OFFLINE_PREVIEW__) return;
    if (
      this.eventsWs &&
      (this.eventsWs.readyState === WebSocket.CONNECTING || this.eventsWs.readyState === WebSocket.OPEN)
    ) {
      return;
    }
    if (this._wsReconnectTimer) {
      clearTimeout(this._wsReconnectTimer);
      this._wsReconnectTimer = null;
    }
    try {
      this.eventsWs = new WebSocket(EVENTS_WS_URL);
    } catch (_) {
      return;
    }
    this.eventsWs.onopen = () => {
      this.wsReconnectAttempts = 0;
    };
    this.eventsWs.onmessage = (ev) => {
      const pkt = JSON.parse(ev.data);
      if (pkt.type === "mascot") {
        const incomingAct = pkt.data?.activity || "idle";
        const isUrgent = incomingAct === "approving" || incomingAct === "alerting";
        const recentlyInteracted = this._lastFrogReactAt && Date.now() - this._lastFrogReactAt < 15000;
        const holdLabPose = this.activeTab === "lab" && !isUrgent && (incomingAct === "idle" || recentlyInteracted);
        if (!holdLabPose && (!recentlyInteracted || isUrgent)) {
          this.updateMascotVisuals(pkt.data, { broadcast: false });
        }
      } else if (pkt.type === "swarm_telemetry") {
        const prevAgents = this.agents || [];
        const incomingAgents = pkt.data.agents || [];
        const incomingIds = new Set(incomingAgents.map((a) => a.id));
        const nowSec = Date.now() / 1000;
        const newlyFinished = prevAgents
          .filter((a) => !incomingIds.has(a.id))
          .map((a) => ({ ...a, status: a.status === "running" ? "completed" : (a.status || "completed"), finished_at: nowSec }));
        if (newlyFinished.length) {
          this.recentAgents = [...newlyFinished, ...(this.recentAgents || []).filter((r) => !newlyFinished.some((nf) => nf.id === r.id))].slice(0, 8);
        }
        this.agents = incomingAgents;
        if (Array.isArray(pkt.data.standby_agents)) {
          this.standbyAgents = pkt.data.standby_agents;
        }
        if (Array.isArray(pkt.data.recent_agents) && pkt.data.recent_agents.length && !newlyFinished.length) {
          this.recentAgents = pkt.data.recent_agents;
        }
        if (Array.isArray(pkt.data.pending_approvals)) {
          this.pendingApprovals = pkt.data.pending_approvals;
          this.renderNextApproval();
        }
        const tps = pkt.data.tokens_per_sec ?? 24.0;
        const readout = document.getElementById("fg-swarm-tps-readout");
        if (readout) {
          readout.textContent = `${tps} tok/s • ${pkt.data.total_tokens ?? 0} total tok`;
        }
        this.pushTpsSample(tps);
        this.renderAgentList();
        this.syncAgentRooms3D();
      } else if (pkt.type === "swarm_log") {
        this.appendAgentLog(pkt.data.agent_id, pkt.data.line, pkt.data.kind);
      } else if (pkt.type === "approval_required") {
        this.pendingApprovals.push(pkt.data);
        this.renderNextApproval();
        if (this.inCall) {
          this.toast(`⚠️ Approval required for ${pkt.data.role} — review in Agents tab`, "warn");
        } else {
          this.switchTab("agents"); this.activateSubtab?.("agents", "ag-overview");
        }
      } else if (pkt.type === "system_update_completed") {
        document.getElementById("frogger-update-banner")?.classList.remove("visible");
        this.toast("OTA update complete — restarting services", "info");
        this.flashFrogOutcome(true);
      } else if (pkt.type === "model_lease") {
        this.telemetry = this.telemetry || {};
        this.telemetry.model_lease = pkt.data || {};
        if (typeof pkt.data?.ram_used_gb === "number") this.telemetry.ram_used_gb = pkt.data.ram_used_gb;
        if (typeof pkt.data?.ram_total_gb === "number") this.telemetry.ram_total_gb = pkt.data.ram_total_gb;
        this.updateRamLeaseUI();
      } else if (pkt.type === "system_update_available" || pkt.type === "ota_progress") {
        const b = document.getElementById("frogger-update-banner");
        b.classList.add("visible");
        if (pkt.type === "ota_progress") {
          const d = pkt.data || {};
          this._modelDownloadPct = this._modelDownloadPct || {};
          if (d.status === "completed") {
            delete this._modelDownloadPct[d.model_id];
            document.getElementById("fg-update-msg").textContent = `Ready: ${d.name || d.model_id}`;
            this.toast(`Model ready: ${d.name || d.model_id}`, "ok");
            this.refreshModelsAndTelemetry?.();
          } else if (d.status === "error") {
            delete this._modelDownloadPct[d.model_id];
            document.getElementById("fg-update-msg").textContent = `Download failed (${d.name || d.model_id}): ${d.error || "network error"}`;
            this.toast(`Download failed for ${d.name || d.model_id}`, "warn");
            this.refreshModelsAndTelemetry?.();
          } else {
            this._modelDownloadPct[d.model_id] = d.percent ?? 0;
            document.getElementById("fg-update-msg").textContent = `Downloading ${d.name || d.model_id}: ${d.percent ?? 0}%`;
          }
          this.renderChatOptionsModels();
        } else {
          document.getElementById("fg-update-msg").textContent =
            `GitHub OTA Update Available (${pkt.data.latest_commit || "models"})`;
        }
      }
    };
    this.eventsWs.onclose = () => {
      this.wsReconnectAttempts = Math.min((this.wsReconnectAttempts || 0) + 1, 10);
      const baseDelay = Math.min(2500 * Math.pow(2, this.wsReconnectAttempts - 1), 30000);
      const jitter = Math.round(baseDelay * 0.15 * Math.random());
      const delay = Math.min(30000, baseDelay + jitter);
      if (this._wsReconnectTimer) clearTimeout(this._wsReconnectTimer);
      this._wsReconnectTimer = setTimeout(() => {
        this._wsReconnectTimer = null;
        this.connectTelemetrySocket();
      }, delay);
    };
  }

  renderNextApproval() {
    const banner = document.getElementById("fg-approval-banner");
    const alertBadge = document.getElementById("fg-agents-mascot-alert");
    if (!this.pendingApprovals.length) {
      if (banner) banner.style.display = "none";
      if (alertBadge) alertBadge.hidden = true;
      this.syncFrogToTab(this.activeTab);
      return;
    }
    const item = this.pendingApprovals[0];
    if (alertBadge) alertBadge.hidden = false;
    this.updateMascotVisuals({ activity: "approving", prop: "shield", glance_at_user: true });
    banner.style.display = "block";
    banner.className = "fg-approval-card";
    const rawDiff = item.diff_preview || item.diff_text || "";
    const diffHtml = rawDiff ? `<div class="fg-diff-box mono">${renderDiffHtml(rawDiff)}</div>` : "";
    const isSysop = (item.role || "sysop") === "sysop" && !rawDiff;
    const cmdValue = item.command || item.action || "";
    const actionBlock = isSysop
      ? `<div style="display:flex;flex-direction:column;gap:4px;">
           <label for="fg-approval-cmd-input" class="mono" style="font-size:10.5px;color:var(--fg-muted);">L3 COMMAND (EDITABLE BEFORE EXECUTION)</label>
           <input id="fg-approval-cmd-input" class="fg-input mono" style="width:100%;font-size:12px;" value="${esc(cmdValue)}" />
         </div>`
      : `<div class="mono" style="font-size:12.5px;">${esc(item.action || cmdValue)}</div>`;
    const tierLabel = item.risk_level || CAPABILITY_TIERS[item.role] || "L3 (Host Exec - Gated)";
    banner.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;">
        <div class="fg-approval-title">⚠️ Approval Gate: ${esc(item.agent_name || item.agent_id)} (${esc(item.role || "sysop")})</div>
        <span class="fg-pill warn" style="padding:2px 8px;font-size:11px;">${esc(tierLabel)}</span>
      </div>
      ${actionBlock}
      ${diffHtml}
      <div style="display:flex;gap:10px;">
        <button class="fg-pill" style="flex:1;justify-content:center;" id="fg-deny-gate">Reject</button>
        <button class="fg-pill warn-solid" style="flex:1;justify-content:center;" id="fg-approve-gate">Approve & Execute</button>
      </div>`;
    document.getElementById("fg-approve-gate").onclick = () => {
      const editedCmd = document.getElementById("fg-approval-cmd-input")?.value?.trim();
      const opts = editedCmd
        ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ command: editedCmd, action: editedCmd }) }
        : { method: "POST" };
      fetch(`/api/v1/swarm/agents/${item.agent_id}/approve`, opts);
      this.pendingApprovals.shift();
      this.renderNextApproval();
    };
    document.getElementById("fg-deny-gate").onclick = () => {
      fetch(`/api/v1/swarm/agents/${item.agent_id}/reject`, { method: "POST" });
      this.pendingApprovals.shift();
      this.renderNextApproval();
    };
  }

  async startCall() {
    if (!this.currentChat) await this.newChat();
    const callParams = new URLSearchParams();
    if (this.currentChat?.id) callParams.set("conv_id", this.currentChat.id);
    if (this.useCloudForChat) callParams.set("use_cloud", "1");
    const qs = callParams.toString();
    this.callWs = new WebSocket(`${CALL_WS_URL}${qs ? `?${qs}` : ""}`);
    this.callWs.binaryType = "arraybuffer";
    this.callWs.onopen = async () => {
      this.inCall = true;
      this.callAttachments = [];
      this.callAgentsSpawned = [];
      this.callToolStatus = null;
      this.callPendingHandoff = null;
      document.getElementById("fg-incall-bar").classList.add("active");
      this.renderInCallBar();
      document.getElementById("fg-btn-call")?.classList.add("is-active"); document.getElementById("fg-voice-wave")?.classList.add("active");
      document.getElementById("fg-call-label").textContent = "End Call";
      document.getElementById("fg-btn-mute").style.display = "inline-flex";
      this.callWs.send(JSON.stringify({ type: "set_voice", voice: this.selectedVoice }));
      if (this._pendingCallSeed) {
        this.callWs.send(JSON.stringify(this._pendingCallSeed));
        this._pendingCallSeed = null;
      }

      this.mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: { sampleRate: 16000, channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      this.audioCtx = new AudioContext({ sampleRate: 16000 });
      this.nextPlayTime = this.audioCtx.currentTime;
      const blob = new Blob([WORKLET_CODE], { type: "application/javascript" });
      const url = URL.createObjectURL(blob);
      await this.audioCtx.audioWorklet.addModule(url);
      URL.revokeObjectURL(url);
      const src = this.audioCtx.createMediaStreamSource(this.mediaStream);
      this.workletNode = new AudioWorkletNode(this.audioCtx, "frogger-mic-processor");
      const canvas = document.getElementById("fg-voice-wave");
      const ctx2d = canvas.getContext("2d");

      this.workletNode.port.onmessage = (e) => {
        const h = Math.min(22, Math.max(2, e.data.rms * 140));
        const cs = getComputedStyle(document.body);
        ctx2d.fillStyle = cs.getPropertyValue("--fg-code-bg").trim() || "#0A0E13";
        ctx2d.fillRect(0, 0, canvas.width, canvas.height);
        ctx2d.fillStyle = cs.getPropertyValue("--fg-accent").trim() || "#76FF03";
        ctx2d.fillRect(4, (24 - h) / 2, canvas.width - 8, h);

        if (!this.inCall || this.isMuted || this.callWs?.readyState !== WebSocket.OPEN) return;
        this.callWs.send(e.data.buffer);
        if (e.data.eos && !this.pttMode) {
          this.callWs.send(JSON.stringify({ type: "end_of_speech" }));
        }
      };
      src.connect(this.workletNode);
    };

    this.callWs.onmessage = (ev) => {
      if (ev.data instanceof ArrayBuffer) {
        const pcm16 = new Int16Array(ev.data);
        const f32 = new Float32Array(pcm16.length);
        for (let i = 0; i < pcm16.length; i++) f32[i] = pcm16[i] / 32768.0;
        const buf = this.audioCtx.createBuffer(1, f32.length, 24000);
        buf.copyToChannel(f32, 0);
        const s = this.audioCtx.createBufferSource();
        s.buffer = buf;
        s.connect(this.audioCtx.destination);
        const startAt = Math.max(this.audioCtx.currentTime, this.nextPlayTime);
        s.start(startAt);
        this.nextPlayTime = startAt + buf.duration;
        this.activeSources.add(s);
        s.onended = () => this.activeSources.delete(s);
        return;
      }
      const msg = JSON.parse(ev.data);
      const cap = document.getElementById("fg-call-caption");
      const saveBtn = document.getElementById("fg-btn-save-voice");
      if (msg.type === "transcript") {
        cap.textContent = `You: ${msg.text}`;
        this.callTranscript.push({ role: "user", text: msg.text });
        if (saveBtn) saveBtn.style.display = "inline-flex";
      } else if (msg.type === "transcript_delta") {
        cap.textContent = (cap.textContent.startsWith("Frogger:") ? cap.textContent : "Frogger: ") + msg.delta;
        const last = this.callTranscript[this.callTranscript.length - 1];
        if (last && last.role === "assistant") last.text += msg.delta;
        else this.callTranscript.push({ role: "assistant", text: msg.delta });
        if (saveBtn) saveBtn.style.display = "inline-flex";
      } else if (msg.type === "tool_start") {
        const tName = msg.label || msg.tool || msg.name || "tool";
        this.callToolStatus = `Using ${tName}…`;
        if (cap) cap.textContent = this.callToolStatus;
        this.mascotState.activity = "thinking";
      } else if (msg.type === "tool_result") {
        this.callToolStatus = null;
        const handoff = this.deriveHandoffFromToolEvent(msg);
        if (handoff) {
          this.callPendingHandoff = { ...handoff, label: handoff.label || this.formatHandoffLabel(handoff) };
        }
        const tName = msg.tool || msg.name || "tool";
        if (cap && msg.summary) cap.textContent = `${tName}: ${msg.summary}`;
      } else if (msg.type === "feature_handoff") {
        if (msg.auto_switch) {
          this.handleFeatureHandoff(msg);
        } else {
          this.callPendingHandoff = { ...msg, label: msg.label || this.formatHandoffLabel(msg) };
        }
      } else if (msg.type === "call_agents_spawned") {
        this.callAgentsSpawned.push(...(msg.agents || []));
        this.renderInCallBar();
        this.toast(`Voice call spawned ${msg.agents?.length || 1} agent(s)`, "info");
      } else if (msg.type === "call_citations") {
        this.toast(`Used ${msg.citations?.length || 1} local RAG source(s)`, "info");
      } else if (msg.type === "cloud_status") {
        this.useCloudForChat = Boolean(msg.use_cloud);
        const cb = document.getElementById("fg-chat-use-cloud");
        if (cb) cb.checked = this.useCloudForChat;
        this.updateRouteBadge();
      } else if (msg.type === "call_error") {
        this.toast(msg.message || "Voice turn error", "error");
      } else if (msg.type === "turn_complete") {
        this.mascotState.activity = "listening";
      } else if (msg.type === "barge_in_clear") {
        for (const s of this.activeSources) { try { s.stop(); } catch (_) {} }
        this.activeSources.clear();
        if (this.audioCtx) this.nextPlayTime = this.audioCtx.currentTime;
      }
      this.renderInCallBar();
    };
    this.callWs.onclose = () => this.stopCall();
  }

  renderInCallBar() {
    const capEl = document.getElementById("fg-incall-caption");
    const attEl = document.getElementById("fg-incall-attachments");
    const agBtn = document.getElementById("fg-incall-agents-btn");
    const stEl = document.getElementById("fg-incall-status");
    const handoffBtn = document.getElementById("fg-incall-handoff-btn");
    if (stEl) stEl.textContent = (this.mascotState.activity || "listening").toUpperCase();
    if (capEl) {
      capEl.textContent =
        this.callToolStatus || document.getElementById("fg-call-caption")?.textContent || "Voice call active";
    }
    if (attEl) {
      attEl.innerHTML = this.callAttachments.map((n) => `<span class="fg-scope-chip">📎 ${esc(n)}</span>`).join("");
    }
    if (agBtn) agBtn.textContent = `Agents (${this.callAgentsSpawned.length})`;
    if (handoffBtn) {
      if (this.callPendingHandoff) {
        handoffBtn.style.display = "inline-flex";
        handoffBtn.textContent = this.callPendingHandoff.label || this.formatHandoffLabel(this.callPendingHandoff);
        handoffBtn.onclick = () => {
          const h = this.callPendingHandoff;
          this.callPendingHandoff = null;
          this.renderInCallBar();
          this.handleFeatureHandoff(h);
        };
      } else {
        handoffBtn.style.display = "none";
        handoffBtn.onclick = null;
      }
    }
  }

  renderPatchesList() {
    const el = document.getElementById("fg-patches-list");
    if (!el) return;
    const statusReason = {
      pending: "Awaiting operator approval",
      rejected: "Rejected — not applied",
      rolled_back: "Already rolled back",
    };
    el.innerHTML = this.patches.length
      ? this.patches
          .map((p) => {
            const diverged = this.divergedPatchIds.has(p.id);
            let actionHtml = `<span style="font-size:11px;color:var(--fg-muted);">${esc(statusReason[p.status] || "")}</span>`;
            if (p.status === "applied") {
              actionHtml = diverged
                ? `<button class="fg-pill danger" data-force-rb="${esc(p.id)}" style="padding:3px 9px;font-size:11px;" title="File modified since patch applied">⚠️ Force Rollback</button>`
                : `<button class="fg-pill warn" data-rb-patch="${esc(p.id)}" style="padding:3px 9px;font-size:11px;">Rollback</button>`;
            }
            const diffRaw = p.diff_text || p.diff_preview || "";
            const isExpanded = this.expandedPatchIds.has(p.id);
            const diffBtn = diffRaw
              ? `<button class="fg-pill" data-toggle-diff="${esc(p.id)}" style="padding:3px 9px;font-size:11px;">${isExpanded ? "Hide Diff" : "View Diff"}</button>`
              : "";
            const diffPanel = isExpanded && diffRaw
              ? `<div class="fg-diff-box mono" style="width:100%;margin-top:8px;">${renderDiffHtml(diffRaw)}</div>`
              : "";
            return `
          <div style="display:flex;flex-direction:column;padding:9px 11px;background:var(--fg-card);border:1px solid var(--fg-border);border-radius:8px;font-size:12px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
              <span><strong class="mono">${esc(p.target_path)}</strong> <span class="fg-scope-chip">${esc(p.status)}</span></span>
              <div style="display:flex;gap:6px;align-items:center;">${diffBtn}${actionHtml}</div>
            </div>
            ${diffPanel}
          </div>`;
          })
          .join("")
      : `<div class="fg-empty-state">No patches yet.</div>`;
    el.querySelectorAll("[data-toggle-diff]").forEach((b) => {
      b.onclick = () => {
        const pid = b.dataset.toggleDiff;
        if (this.expandedPatchIds.has(pid)) this.expandedPatchIds.delete(pid);
        else this.expandedPatchIds.add(pid);
        this.renderPatchesList();
      };
    });
    el.querySelectorAll("[data-rb-patch]").forEach((b) => {
      b.onclick = async () => {
        const pid = b.dataset.rbPatch;
        const r = await fetch(`/api/v1/swarm/patches/${pid}/rollback`, { method: "POST" });
        if (!r.ok) {
          const err = await r.json().catch(() => ({}));
          if (r.status === 409 && String(err.detail || "").includes("newer changes")) {
            this.divergedPatchIds.add(pid);
            this.renderPatchesList();
          }
          this.toast(err.detail || "Rollback failed", "error");
          this.flashFrogOutcome(false);
          return;
        }
        this.divergedPatchIds.delete(pid);
        this.toast("Rolled back self-code patch", "info");
        this.flashFrogOutcome(true);
        this.refreshTab("agents");
      };
    });
    el.querySelectorAll("[data-force-rb]").forEach((b) => {
      b.onclick = async () => {
        const pid = b.dataset.forceRb;
        if (!true) return;
        const r = await fetch(`/api/v1/swarm/patches/${pid}/rollback?force=true`, { method: "POST" });
        if (!r.ok) {
          const err = await r.json().catch(() => ({}));
          this.toast(err.detail || "Force rollback failed", "error");
          return;
        }
        this.divergedPatchIds.delete(pid);
        this.toast("Force rolled back self-code patch", "warn");
        this.flashFrogOutcome(true);
        this.refreshTab("agents");
      };
    });
  }

  async stopCall() {
    if (this._stoppingCall) return;
    this._stoppingCall = true;
    const wasInCall = this.inCall;
    this.inCall = false;
    this._stoppingCall = false;
    this.callToolStatus = null;
    this.callPendingHandoff = null;
    const handoffBtn = document.getElementById("fg-incall-handoff-btn");
    if (handoffBtn) handoffBtn.style.display = "none";
    this.syncFrogSlot();
    document.getElementById("fg-incall-bar")?.classList.remove("active");
    document.getElementById("fg-btn-call")?.classList.remove("is-active"); document.getElementById("fg-voice-wave")?.classList.remove("active");
    document.getElementById("fg-call-label").textContent = "Voice Call";
    document.getElementById("fg-btn-mute").style.display = "none";
    this.workletNode?.disconnect();
    this.visionStreamer?.stop();
    this.mediaStream?.getTracks().forEach((t) => t.stop());
    this.audioCtx?.close();
    this.callWs?.close();
    if (wasInCall && this.callTranscript.length && this.currentChat) {
      const turns = [...this.callTranscript];
      this.callTranscript = [];
      document.getElementById("fg-btn-save-voice").style.display = "none";
      await fetch(`/api/v1/chats/${this.currentChat.id}/voice_transcript`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ turns }),
      }).catch(() => {});
      this.toast("Saved voice call transcript to chat", "info");
      await this.selectChat(this.currentChat.id);
    }
  }

  reactFrog(activity, prop = "none", durationMs = 0, glance = false, options = {}) {
    if (!activity) return;
    if (this.pendingApprovals && this.pendingApprovals.length > 0 && activity !== "approving") return;
    const persistent = options?.persistent !== false;
    this._lastFrogReactAt = Date.now();
    clearTimeout(this._outcomeTimer);
    clearTimeout(this._reactTimer);
    const pose = { activity, prop, glance_at_user: glance };
    if (persistent) {
      this._frogPoseByContext = this._frogPoseByContext || {};
      const sub = this.activeSubtabs?.[this.activeTab] || "";
      this._frogPoseByContext[`${this.activeTab}:${sub}`] = pose;
    }
    this.updateMascotVisuals(pose);
    if (!persistent && durationMs > 0) {
      this._reactTimer = setTimeout(() => {
        if (typeof this.syncFrogToTab === "function") this.syncFrogToTab(this.activeTab);
      }, durationMs);
    }
  }

  initPhase2SystemsUi() {
    if (this._phase2UiBound) return;
    this._phase2UiBound = true;
    this._world3dKind = "";
    this._world3dViewport = null;

    const bgPill = document.getElementById("fg-topbar-bg-pill");
    if (bgPill) {
      bgPill.onclick = () => {
        if (typeof this.switchTab === "function") this.switchTab("knowledge");
        this.activateSubtab?.("knowledge", "know-world3d");
        this.reactFrog("world_mapping", "globe_3d", 0, true);
        setTimeout(() => this.refreshWorld3D(), 60);
      };
    }

    this._labQuickStartCache = this._labQuickStartCache || {};
    this.refreshAllLabQuickStarts();

    this._lastFrogReactAt = 0;
    document.addEventListener("click", (ev) => {
      if (this._skipNextClickFrogReact) {
        this._skipNextClickFrogReact = false;
        return;
      }
      const target = ev.target?.closest?.("button, [data-subtab], [data-tab], [data-pick-theme], [data-quick-prompt], [data-temp-preset], [data-think-preset], [data-qs-idx]");
      if (!target) return;
      if (target.closest("#fg-frog-stage") || target.closest("#fg-topbar-frog-slot")) return;
      const now = Date.now();
      if (now - this._lastFrogReactAt < 140) return;
      const id = target.id || "";
      const sub = target.dataset?.subtab || "";

      if (sub) {
        this._lastFrogReactAt = now;
        if (sub === "know-world3d") setTimeout(() => this.refreshWorld3D(), 60);
        if (sub === "lab-overnight") setTimeout(() => this.refreshOvernightQueue(), 60);
      } else if (target.dataset?.qsIdx !== undefined) {
        const subId = target.dataset.qsSubtab || target.closest("[data-qs-subtab]")?.dataset?.qsSubtab || "";
        const pick = (this._labQuickStartCache?.[subId] || [])[Number(target.dataset.qsIdx || 0)];
        const action = target.dataset?.qsAction || "run";
        if (action === "later") {
          this.reactFrog("overnight", "moon_stars", 0, true);
        } else if (pick) {
          const textBlob = `${pick.tag || ""} ${pick.label || ""} ${pick.topic || ""} ${pick.title || ""} ${pick.prompt || ""}`;
          const inferred = inferFrogContextFromPrompt(textBlob);
          const fallback = this.resolveRestingFrogPose("lab", subId);
          const act = inferred.prop === "magnifier" ? fallback.activity : inferred.activity;
          const prop = inferred.prop === "magnifier" ? fallback.prop : inferred.prop;
          this.reactFrog(act, prop, 0, true);
        }
      } else if (id === "fg-btn-lab-research" || id === "fg-btn-lab-research-plan") {
        const txt = document.getElementById("fg-lab-research-q")?.value || "";
        const inferred = inferFrogContextFromPrompt(txt);
        this.reactFrog(inferred.prop === "magnifier" ? "researching" : inferred.activity, inferred.prop === "magnifier" ? "microscope" : inferred.prop, 0, true);
      } else if (id === "fg-btn-lab-research-later" || id === "fg-btn-ov-enqueue") {
        this.reactFrog("overnight", "moon_stars", 0, true);
      } else if (id === "fg-btn-ov-run-now") {
        this.reactFrog("building", "wrench", 0, true);
      } else if (id === "fg-btn-explore-world") {
        const txt = document.getElementById("fg-explore-topic")?.value || "";
        const inferred = inferFrogContextFromPrompt(txt);
        this.reactFrog(inferred.prop === "magnifier" ? "world_mapping" : inferred.activity, inferred.prop === "magnifier" ? "compass" : inferred.prop, 0, true);
      } else if (id === "fg-btn-lab-debate") {
        this.reactFrog("debating", "scales", 0, true);
      } else if (id === "fg-btn-lab-browser-inline" || id === "fg-btn-lab-browser") {
        this.reactFrog("curious", "radar_dish", 0, true);
      } else if (id === "fg-btn-save-prm") {
        this.reactFrog("writing", "pen_paper", 0, true);
      } else if (id === "fg-btn-save-wf" || id === "fg-btn-add-wf-step") {
        this.reactFrog("juggling", "blueprint", 0, true);
      } else if (sub.startsWith("bld-") || id.includes("build")) {
        this.reactFrog("building", "wrench", 0, true);
      } else if (sub.startsWith("gal-") || id.includes("img") || id.includes("image")) {
        this.reactFrog("imaging", "camera", 0, true);
      } else if (id.includes("vid") || id.includes("video")) {
        this.reactFrog("videoing", "clapperboard", 0, true);
      } else if (Boolean(target.dataset?.pickTheme) || id.includes("theme")) {
        this.reactFrog("sketching", "crystal_prism", 0, true);
      } else if (Boolean(target.dataset?.tempPreset) || Boolean(target.dataset?.thinkPreset) || id === "fg-btn-lab-mtp") {
        this.reactFrog("eureka", "lightbulb", 0, true);
      } else if (id === "fg-toggle-canvas" || id.includes("canvas")) {
        this.reactFrog("curious", "magnifier", 0, true);
      } else if (id.includes("copy") || id.includes("export")) {
        this.reactFrog("writing", "clipboard", 0);
      } else if (id.includes("send") || id === "fg-btn-send") {
        this.reactFrog("thinking", "lightbulb", 0, true);
      } else if (id.includes("new-chat")) {
        this.reactFrog("stretching", "none", 0, true);
      } else if (id.includes("spawn") || id.includes("agent")) {
        this.reactFrog("juggling", "terminal", 0, true);
      } else if (id.includes("upload") || id.includes("know-search")) {
        this.reactFrog("reading", "magnifier", 0, true);
      } else if (id.includes("run") || id.includes("nb")) {
        this.reactFrog("coding", "terminal", 0, true);
      } else if (id.includes("save") || id.includes("check")) {
        this.reactFrog("nodding", "checkmark", 0, true);
      } else if (target.dataset?.quickPrompt) {
        this.reactFrog("eureka", "lightbulb", 0, true);
      } else if (id.includes("call")) {
        this.reactFrog("listening", "headphones", 0, true);
      }
    }, true);

    const w3dSearch = document.getElementById("fg-w3d-search");
    if (w3dSearch) {
      w3dSearch.oninput = () => {
        clearTimeout(this._w3dSearchTimer);
        this._w3dSearchTimer = setTimeout(() => this.refreshWorld3D(), 200);
      };
    }
    const chips = document.getElementById("fg-w3d-kind-chips");
    if (chips) {
      chips.querySelectorAll("[data-w3d-kind]").forEach((btn) => {
        btn.onclick = () => {
          chips.querySelectorAll("[data-w3d-kind]").forEach((b) => b.classList.remove("active"));
          btn.classList.add("active");
          this._world3dKind = btn.dataset.w3dKind || "";
          this.reactFrog("researching", "compass", 1200);
          this.refreshWorld3D();
        };
      });
    }
    const btnOrbit = document.getElementById("fg-w3d-orbit");
    if (btnOrbit) {
      btnOrbit.onclick = () => {
        if (this._world3dViewport) {
          this._world3dViewport.autoOrbit = !this._world3dViewport.autoOrbit;
          btnOrbit.classList.toggle("primary", this._world3dViewport.autoOrbit);
          this.reactFrog("world_mapping", "globe_3d", 1200);
        }
      };
    }
    const btnReset = document.getElementById("fg-w3d-reset");
    if (btnReset) {
      btnReset.onclick = () => {
        if (this._world3dViewport) {
          this._world3dViewport.resetCamera();
          this.reactFrog("stargazing", "telescope", 1100);
        }
      };
    }
    const btnReflect = document.getElementById("fg-w3d-reflect");
    if (btnReflect) {
      btnReflect.onclick = async () => {
        this.reactFrog("meditating", "fireflies", 1800);
        try {
          await fetch("/api/v1/world/reflect", { method: "POST" });
          this.toast("World Model reflection pass complete", "info");
          this.refreshWorld3D();
          this.pollBackgroundStatus();
        } catch (e) {
          this.toast("Reflection pass unavailable", "warn");
        }
      };
    }
    const btnAddNode = document.getElementById("fg-w3d-add-btn");
    if (btnAddNode) {
      btnAddNode.onclick = async () => {
        const name = window.prompt("New World Model entity name:");
        if (!name || !name.trim()) return;
        const kind = this._world3dKind || "concept";
        const summary = window.prompt("Short summary:") || "";
        this.reactFrog("writing", "pen_paper", 1500);
        try {
          await fetch("/api/v1/world/entities", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name: name.trim(), kind, summary: summary.trim(), source: "ui" }),
          });
          this.toast(`Added '${name.trim()}' to World Model`, "info");
          this.refreshWorld3D();
          this.pollBackgroundStatus();
        } catch (e) {
          this.toast("Could not add node", "error");
        }
      };
    }

    const btnOvRefresh = document.getElementById("fg-btn-overnight-refresh");
    if (btnOvRefresh) btnOvRefresh.onclick = () => this.refreshOvernightQueue();
    const enqueueOvTask = async (runNow = false) => {
      const kindEl = document.getElementById("fg-ov-kind");
      const rawKind = kindEl?.value || "research_later";
      const kind = rawKind === "deep_research" ? "research_later" : rawKind;
      const priority = runNow ? "urgent" : (document.getElementById("fg-ov-priority")?.value || "research_later");
      const title = (document.getElementById("fg-ov-title")?.value || "").trim();
      const prompt = (document.getElementById("fg-ov-prompt")?.value || "").trim();
      if (!title && !prompt) return this.toast("Enter a task or idea first", "warn");
      this.reactFrog(
        runNow ? (kind === "video_storyboard" ? "videoing" : "building") : "overnight",
        runNow ? (kind === "video_storyboard" ? "clapperboard" : "wrench") : "moon_stars",
        0,
        true
      );
      try {
        const payload = kind === "video_storyboard"
          ? { prompt: prompt || title, num_scenes: 4 }
          : { topic: prompt || title };
        const resp = await fetch("/api/v1/deferred/jobs", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ kind, priority, title: title || prompt.slice(0, 48), payload }),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const created = await resp.json();
        if (runNow && created?.id) {
          const runResp = await fetch(`/api/v1/deferred/jobs/${encodeURIComponent(created.id)}/run`, { method: "POST" });
          if (!runResp.ok) throw new Error(`HTTP ${runResp.status}`);
        }
        if (document.getElementById("fg-ov-title")) document.getElementById("fg-ov-title").value = "";
        if (document.getElementById("fg-ov-prompt")) document.getElementById("fg-ov-prompt").value = "";
        this.toast(runNow ? `Started '${title || prompt.slice(0, 32)}'` : `Saved '${title || prompt.slice(0, 32)}' for later`, "info");
        this.refreshOvernightQueue();
        this.pollBackgroundStatus();
      } catch (e) {
        this.toast("Could not schedule task", "error");
      }
    };
    const btnOvEnqueue = document.getElementById("fg-btn-ov-enqueue");
    if (btnOvEnqueue) btnOvEnqueue.onclick = () => enqueueOvTask(false);
    const btnOvRunNow = document.getElementById("fg-btn-ov-run-now");
    if (btnOvRunNow) btnOvRunNow.onclick = () => enqueueOvTask(true);
    const ovPromptInput = document.getElementById("fg-ov-prompt");
    if (ovPromptInput) {
      ovPromptInput.onkeydown = (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          enqueueOvTask(false);
        }
      };
    }

    this.pollBackgroundStatus();
    clearInterval(this._bgPollTimer);
    this._bgPollTimer = setInterval(() => this.pollBackgroundStatus(), 12000);
  }

  async pollBackgroundStatus() {
    const pill = document.getElementById("fg-topbar-bg-pill");
    if (!pill) return;
    try {
      const data = await fetch("/api/v1/system/background").then((r) => r.json());
      pill.textContent = data.active_label || `World: ${data.world_entities || 0}`;
      pill.dataset.working = (data.deferred_running > 0) ? "1" : "0";
      pill.classList.toggle("is-working", Boolean(data.deferred_running > 0));
      pill.title = `World Model: ${data.world_entities || 0} nodes, ${data.open_loops || 0} open loops | Overnight Queue: ${data.deferred_queued || 0} queued, ${data.deferred_running || 0} running | NPU: ${data.npu_mode || "ready"} | Thermal: ${data.thermal_temp_c || "--"}°C`;
    } catch (_) {}
  }

  async refreshWorld3D() {
    const canvas = document.getElementById("fg-world3d-canvas");
    if (!canvas) return;
    if (!this._world3dViewport && typeof FroggerWorld3DViewport === "function") {
      this._world3dViewport = new FroggerWorld3DViewport(canvas, {
        app: this,
        onSelectNode: (node, scene) => {
          this.reactFrog("curious", "magnifier", 1300);
          this.renderWorld3DInspector(node, scene);
        },
      });
    }
    const q = (document.getElementById("fg-w3d-search")?.value || "").trim();
    const params = new URLSearchParams();
    if (this._world3dKind) params.set("kind", this._world3dKind);
    if (q) params.set("search", q);
    try {
      const scene = await fetch(`/api/v1/world/3d?${params.toString()}`).then((r) => r.json());
      this._lastWorld3DScene = scene;
      if (this._world3dViewport) {
        this._world3dViewport.setScene(scene);
        this._world3dViewport.resize();
      }
      const hud = document.getElementById("fg-world3d-hud");
      if (hud) {
        hud.textContent = `${(scene.nodes || []).length} nodes · ${(scene.edges || []).length} edges · ${(scene.open_loops || []).length} open loops · Drag to orbit · Scroll to zoom`;
      }
      if ((scene.nodes || []).length && !this._world3dSelectedId) {
        this.renderWorld3DInspector(scene.nodes[0], scene);
      }
    } catch (e) {
      const hud = document.getElementById("fg-world3d-hud");
      if (hud) hud.textContent = "World Model 3D offline";
    }
  }

  renderWorld3DInspector(node, scene) {
    if (!node) return;
    this._world3dSelectedId = node.id;
    const titleEl = document.getElementById("fg-w3d-insp-title");
    const kindEl = document.getElementById("fg-w3d-insp-kind");
    const sumEl = document.getElementById("fg-w3d-insp-summary");
    const metaEl = document.getElementById("fg-w3d-insp-meta");
    const relEl = document.getElementById("fg-w3d-insp-relations");
    const loopEl = document.getElementById("fg-w3d-insp-loops");
    if (titleEl) titleEl.textContent = node.name || node.id;
    if (kindEl) kindEl.textContent = String(node.kind || "entity").toUpperCase();
    if (sumEl) sumEl.textContent = node.summary || "No summary recorded yet.";
    if (metaEl) {
      metaEl.textContent = `Conf ${Math.round((node.confidence || 0.8) * 100)}% · Imp ${Math.round((node.importance ?? node.salience ?? 0.5) * 100)}% · Rev v${node.version ?? node.revision ?? 1}`;
    }
    const edges = (scene?.edges || []).filter((e) => e.source_id === node.id || e.target_id === node.id);
    const nodeById = Object.fromEntries((scene?.nodes || []).map((n) => [n.id, n]));
    if (relEl) {
      relEl.innerHTML = edges.length
        ? `<div class="fg-w3d-sec-lbl">Relations (${edges.length})</div>` +
          edges.slice(0, 8).map((e) => {
            const other = nodeById[e.source_id === node.id ? e.target_id : e.source_id];
            const dir = e.source_id === node.id ? "→" : "←";
            return `<div class="fg-w3d-rel-row"><span class="mono">${esc(dir)} ${esc(e.relation_type || e.rel_type || 'relates_to')}</span> <strong>${esc(other?.name || e.target_id)}</strong></div>`;
          }).join("")
        : `<div class="fg-w3d-sec-lbl">Relations (0)</div>`;
    }
    const loops = (scene?.open_loops || []).filter((l) => !l.entity_id || l.entity_id === node.id);
    if (loopEl) {
      loopEl.innerHTML = loops.length
        ? `<div class="fg-w3d-sec-lbl">Open Loops (${loops.length})</div>` +
          loops.slice(0, 6).map((l) => `<div class="fg-w3d-loop-row"><span>${esc(l.title)}</span><span class="mono">${esc(l.priority || "normal")}</span></div>`).join("")
        : "";
    }
  }

  async refreshOvernightQueue() {
    const listEl = document.getElementById("fg-overnight-jobs-list");
    const statusEl = document.getElementById("fg-overnight-status-line");
    if (!listEl) return;
    try {
      const [statusData, jobsData] = await Promise.all([
        fetch("/api/v1/deferred/status").then((r) => r.json()),
        fetch("/api/v1/deferred/jobs?limit=30").then((r) => r.json()),
      ]);
      if (statusEl) {
        const queuedN = statusData.queued_count ?? statusData.counts?.queued ?? 0;
        const runningN = statusData.running_count ?? statusData.counts?.running ?? 0;
        const doneN = statusData.completed_count ?? statusData.counts?.completed ?? 0;
        const thermalOk = (statusData.thermal_ok ?? statusData.thermal_safe) !== false;
        statusEl.textContent = `Queued: ${queuedN} · Running: ${runningN} · Done: ${doneN} · Thermal: ${thermalOk ? "Safe" : "Cooling"}`;
      }
      const jobs = Array.isArray(jobsData) ? jobsData : (jobsData.jobs || []);
      if (!jobs.length) {
        listEl.innerHTML = `<div style="padding:18px;color:var(--fg-muted);font-size:12.5px;">No tasks saved for later yet. Type an idea above and pick Save for Later or Run Now.</div>`;
        return;
      }
      listEl.innerHTML = jobs.map((j) => {
        const jobKind = j.kind || j.job_type || "task";
        const preview = j.result?.summary_preview || j.result?.summary || "";
        const canAct = j.status === "queued" || j.status === "paused_thermal" || j.status === "paused_active_user";
        const scenes = j.result?.scenes || j.payload?.scenes || [];
        const scenePreview = scenes.length
          ? `<div class="fg-ov-scenes mono">${scenes.slice(0, 3).map((s, idx) => `Scene ${idx + 1}: ${esc(s.title || s.prompt || s.visual_prompt || "")}`).join("<br/>")}</div>`
          : "";
        return `<div class="fg-ov-card">
          <div class="fg-ov-card-head">
            <div>
              <strong>${esc(j.title || jobKind)}</strong>
              <span class="fg-ov-badge mono">${esc(jobKind)}</span>
              <span class="fg-ov-badge mono">${esc(j.priority)}</span>
            </div>
            <span class="fg-ov-status mono" data-status="${esc(j.status)}">${esc(String(j.status || "").toUpperCase())}</span>
          </div>
          ${preview ? `<p style="font-size:12px;color:var(--fg-muted);margin:6px 0 0;">${esc(String(preview).slice(0, 220))}</p>` : ""}
          ${scenePreview}
          <div class="fg-ov-actions">
            ${canAct ? `<button class="fg-pill" data-ov-run="${esc(j.id)}" style="padding:3px 8px;font-size:11px;">Run Now</button>` : ""}
            ${canAct ? `<button class="fg-pill ghost" data-ov-cancel="${esc(j.id)}" style="padding:3px 8px;font-size:11px;">Cancel</button>` : ""}
          </div>
        </div>`;
      }).join("");
      listEl.querySelectorAll("[data-ov-run]").forEach((btn) => {
        btn.onclick = async () => {
          this.reactFrog("building", "wrench", 0, true);
          await fetch(`/api/v1/deferred/jobs/${encodeURIComponent(btn.dataset.ovRun)}/run`, { method: "POST" });
          this.refreshOvernightQueue();
          this.pollBackgroundStatus();
        };
      });
      listEl.querySelectorAll("[data-ov-cancel]").forEach((btn) => {
        btn.onclick = async () => {
          this.reactFrog("sipping", "teacup", 0, true);
          await fetch(`/api/v1/deferred/jobs/${encodeURIComponent(btn.dataset.ovCancel)}/cancel`, { method: "POST" });
          this.refreshOvernightQueue();
          this.pollBackgroundStatus();
        };
      });
    } catch (e) {
      listEl.innerHTML = `<div style="padding:14px;color:var(--fg-muted);">Deferred daemon offline.</div>`;
    }
  }

  refreshAllLabQuickStarts() {
    for (const key of Object.keys(LAB_QUICKSTART_POOLS)) {
      this.renderLabQuickStarts(key);
    }
  }

  renderLabQuickStarts(subtabId) {
    const host = document.getElementById(`fg-lab-qs-${subtabId}`);
    if (!host || !LAB_QUICKSTART_POOLS[subtabId]) return;
    this._labQuickStartCache = this._labQuickStartCache || {};
    const prevLabels = (this._labQuickStartCache[subtabId] || []).map((x) => x.label);
    const picks = pickFreshLabExamples(subtabId, prevLabels, 4);
    this._labQuickStartCache[subtabId] = picks;

    const headTitles = {
      "lab-research": "Research Radar · Pick an idea or save for later",
      "lab-explore": "Floating Worlds · Click an orb to explore",
      "lab-debate": "Matchup Arena · Click a duel or edit the topic",
      "lab-browser": "Signal Intercepts · Click a site to extract",
      "lab-notebook": "Live Snippets · Click a card to run Python",
      "lab-workflows": "Flow Pipelines · Animated multi-step templates",
      "lab-prompts": "Mood & Mindsets · Switch Froggy's vibe",
      "lab-exp": "Response Dials · Animated sound-check presets",
      "lab-overnight": "Task Cards · You choose Run Now or Save for Later",
    };

    const isBubbles = subtabId === "lab-explore";
    const renderCard = (item, idx) => {
      const styleAttr = `style="--qs-i:${idx};"`;
      if (subtabId === "lab-research") {
        return `
          <div class="fg-qs-card fg-qs-research" ${styleAttr} data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" role="button" tabindex="0">
            <div class="fg-qs-card-top">
              <span style="display:inline-flex;align-items:center;gap:6px;"><span class="fg-qs-radar-dot"></span><span class="fg-qs-tag">${esc(item.tag || "Topic")}</span></span>
              <span class="fg-qs-actions-mini">
                <button type="button" class="fg-qs-mini-btn" data-qs-action="edit" data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" title="Load into input">✎</button>
                <button type="button" class="fg-qs-mini-btn" data-qs-action="later" data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" title="Save for Later">Later</button>
              </span>
            </div>
            <div class="fg-qs-title">${esc(item.label)}</div>
            <div class="fg-qs-sub">${esc(item.topic || "")}</div>
          </div>`;
      }
      if (subtabId === "lab-explore") {
        return `
          <button type="button" class="fg-qs-card fg-qs-explore" ${styleAttr} data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}">
            <div class="fg-qs-card-top">
              <span class="fg-qs-tag">${esc(item.tag || "World")}</span>
              <span class="fg-qs-constellation-line"></span>
            </div>
            <div class="fg-qs-title">${esc(item.label)}</div>
          </button>`;
      }
      if (subtabId === "lab-debate") {
        const sides = String(item.stances || "Pro|Con").split("|");
        return `
          <div class="fg-qs-card fg-qs-debate" ${styleAttr} data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" role="button" tabindex="0">
            <div class="fg-qs-card-top">
              <span class="fg-qs-tag">${esc(item.tag || "Debate")}</span>
              <span class="fg-qs-actions-mini"><button type="button" class="fg-qs-mini-btn" data-qs-action="edit" data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" title="Load into input">✎</button></span>
            </div>
            <div class="fg-qs-title">${esc(item.label)}</div>
            <div class="fg-qs-duel-bar"><span>${esc(sides[0])}</span><span class="fg-qs-duel-vs">VS</span><span>${esc(sides[1] || "Critic")}</span></div>
          </div>`;
      }
      if (subtabId === "lab-browser") {
        let hostName = "web";
        try { hostName = new URL(item.url).hostname.replace(/^www\./, ""); } catch (_) {}
        return `
          <div class="fg-qs-card fg-qs-browser" ${styleAttr} data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" role="button" tabindex="0">
            <div class="fg-qs-card-top">
              <span class="fg-qs-domain-pill mono">${esc(hostName)}</span>
              <span class="fg-qs-actions-mini"><button type="button" class="fg-qs-mini-btn" data-qs-action="edit" data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" title="Load into input">✎</button></span>
            </div>
            <div class="fg-qs-title">${esc(item.label)}</div>
            <div class="fg-qs-sub">${esc(item.task || "")}</div>
          </div>`;
      }
      if (subtabId === "lab-notebook") {
        return `
          <div class="fg-qs-card fg-qs-notebook" ${styleAttr} data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" role="button" tabindex="0">
            <div class="fg-qs-card-top">
              <span class="fg-qs-tag">${esc(item.tag || "Py")}</span>
              <span class="fg-qs-eq" aria-hidden="true">
                <span style="--bar-i:0"></span><span style="--bar-i:1"></span><span style="--bar-i:2"></span><span style="--bar-i:3"></span>
              </span>
            </div>
            <div class="fg-qs-title">${esc(item.label)}</div>
            <div class="fg-qs-sub mono">${esc(String(item.code || "").split("\n").slice(0, 2).join(" "))}</div>
          </div>`;
      }
      if (subtabId === "lab-workflows") {
        const s0 = item.steps?.[0]?.role || "step 1";
        const s1 = item.steps?.[1]?.role || "step 2";
        return `
          <div class="fg-qs-card fg-qs-workflows" ${styleAttr} data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" role="button" tabindex="0">
            <div class="fg-qs-card-top">
              <span class="fg-qs-tag">${esc(item.tag || "Flow")}</span>
              <span class="fg-qs-actions-mini"><button type="button" class="fg-qs-mini-btn" data-qs-action="edit" data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" title="Load into input">✎</button></span>
            </div>
            <div class="fg-qs-title">${esc(item.label)}</div>
            <div class="fg-qs-pipe-track"><span class="fg-qs-pipe-node">${esc(s0)}</span><span class="fg-qs-pipe-wire"></span><span class="fg-qs-pipe-node">${esc(s1)}</span></div>
          </div>`;
      }
      if (subtabId === "lab-prompts") {
        const auraMap = { "0.2": "#00E5FF", "0.7": "#76FF03", "1.1": "#FFB74D" };
        const aura = auraMap[String(item.temp || "0.7")] || "#76FF03";
        return `
          <div class="fg-qs-card fg-qs-prompts" ${styleAttr} data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" role="button" tabindex="0">
            <div class="fg-qs-card-top">
              <span style="display:inline-flex;align-items:center;gap:6px;"><span class="fg-qs-aura-ring" style="--aura-color:${aura};"></span><span class="fg-qs-tag">${esc(item.tag || "Role")}</span></span>
              <span class="fg-qs-actions-mini"><button type="button" class="fg-qs-mini-btn" data-qs-action="edit" data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" title="Edit before saving">✎</button></span>
            </div>
            <div class="fg-qs-title">${esc(item.label)}</div>
            <div class="fg-qs-sub">${esc(item.text || "")}</div>
          </div>`;
      }
      if (subtabId === "lab-exp") {
        const pct = item.temp === "1.1" ? 92 : item.temp === "0.2" ? 28 : 62;
        return `
          <button type="button" class="fg-qs-card fg-qs-exp" ${styleAttr} data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}">
            <div class="fg-qs-card-top">
              <span class="fg-qs-tag">${esc(item.tag || "Dial")}</span>
              <span class="fg-qs-eq" aria-hidden="true">
                <span style="--bar-i:0"></span><span style="--bar-i:2"></span><span style="--bar-i:1"></span>
              </span>
            </div>
            <div class="fg-qs-title">${esc(item.label)}</div>
            <div class="fg-qs-meter"><div class="fg-qs-meter-fill" style="width:${pct}%;"></div></div>
          </button>`;
      }
      // lab-overnight -> Do Later (explicit Run Now vs Save for Later choice on every card!)
      return `
        <div class="fg-qs-card fg-qs-overnight" ${styleAttr} data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" role="button" tabindex="0">
          <div class="fg-qs-card-top">
            <span class="fg-qs-tag">${esc(item.tag || "Task")}</span>
            <button type="button" class="fg-qs-mini-btn" data-qs-action="edit" data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}" title="Load into input">✎</button>
          </div>
          <div class="fg-qs-title">${esc(item.label)}</div>
          <div class="fg-qs-sub">${esc(item.prompt || "")}</div>
          <div class="fg-qs-choice-row">
            <button type="button" class="fg-qs-mini-btn" data-qs-action="run_now" data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}">Run Now</button>
            <button type="button" class="fg-qs-mini-btn" data-qs-action="later" data-qs-subtab="${esc(subtabId)}" data-qs-idx="${idx}">Do Later</button>
          </div>
        </div>`;
    };

    host.innerHTML = `
      <div class="fg-lab-qs-head">
        <span class="fg-lab-qs-title">${esc(headTitles[subtabId] || "Interactive Examples")}</span>
        <button type="button" class="fg-lab-qs-shuffle" data-qs-shuffle="${esc(subtabId)}">↻ New Ideas</button>
      </div>
      <div class="${isBubbles ? "fg-lab-qs-bubbles" : "fg-lab-qs-grid"}">
        ${picks.map((item, idx) => renderCard(item, idx)).join("")}
      </div>
    `;

    const shuffleBtn = host.querySelector("[data-qs-shuffle]");
    if (shuffleBtn) {
      shuffleBtn.onclick = () => {
        this.reactFrog("curious", "crystal_prism", 0, true);
        this.renderLabQuickStarts(subtabId);
      };
    }

    host.querySelectorAll("[data-qs-action]").forEach((mini) => {
      mini.onclick = async (ev) => {
        ev.stopPropagation();
        const idx = Number(mini.dataset.qsIdx || 0);
        const action = mini.dataset.qsAction;
        const item = picks[idx];
        if (!item) return;
        await this.runLabQuickStart(subtabId, item, action);
      };
    });

    host.querySelectorAll("[data-qs-idx].fg-qs-card").forEach((card) => {
      const triggerCard = async () => {
        const idx = Number(card.dataset.qsIdx || 0);
        const item = picks[idx];
        if (!item) return;
        card.classList.add("running");
        try {
          await this.runLabQuickStart(subtabId, item, "run");
        } finally {
          card.classList.remove("running");
        }
      };
      card.onclick = triggerCard;
      card.onkeydown = (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          triggerCard();
        }
      };
    });
  }

  async runLabQuickStart(subtabId, item, mode = "run") {
    const textBlob = `${item.tag || ""} ${item.label || ""} ${item.topic || ""} ${item.title || ""} ${item.prompt || ""}`;
    const inferred = inferFrogContextFromPrompt(textBlob);
    const restPose = this.resolveRestingFrogPose("lab", subtabId);
    const dynamicAct = mode === "later" ? "overnight" : (inferred.prop === "magnifier" ? restPose.activity : inferred.activity);
    const dynamicProp = mode === "later" ? "moon_stars" : (inferred.prop === "magnifier" ? restPose.prop : inferred.prop);
    this.reactFrog(dynamicAct, dynamicProp, 0, true);

    const fireButton = (id) => {
      this._skipNextClickFrogReact = true;
      document.getElementById(id)?.click();
    };

    if (subtabId === "lab-research") {
      const qEl = document.getElementById("fg-lab-research-q");
      const dEl = document.getElementById("fg-lab-research-depth");
      if (qEl) qEl.value = item.topic || "";
      if (dEl && item.depth) dEl.value = item.depth;
      if (mode === "edit") return qEl?.focus();
      if (mode === "later") return fireButton("fg-btn-lab-research-later");
      fireButton("fg-btn-lab-research");
    } else if (subtabId === "lab-explore") {
      const tEl = document.getElementById("fg-explore-topic");
      if (tEl) tEl.value = item.topic || "";
      if (mode === "edit") return tEl?.focus();
      fireButton("fg-btn-explore-world");
    } else if (subtabId === "lab-debate") {
      const tEl = document.getElementById("fg-lab-debate-topic");
      const sEl = document.getElementById("fg-lab-debate-stances");
      const rEl = document.getElementById("fg-lab-debate-rounds");
      if (tEl) tEl.value = item.topic || "";
      if (sEl && item.stances) sEl.value = item.stances;
      if (rEl && item.rounds) rEl.value = item.rounds;
      if (mode === "edit") return tEl?.focus();
      fireButton("fg-btn-lab-debate");
    } else if (subtabId === "lab-browser") {
      const uEl = document.getElementById("fg-lab-browser-url");
      const tEl = document.getElementById("fg-lab-browser-task");
      if (uEl) uEl.value = item.url || "";
      if (tEl) tEl.value = item.task || "";
      if (mode === "edit") return tEl?.focus();
      fireButton("fg-btn-lab-browser-inline");
    } else if (subtabId === "lab-notebook") {
      const ideaEl = document.getElementById("fg-nb-idea-input");
      if (ideaEl) ideaEl.value = item.label || "";
      this.notebookCells = [
        { id: `cell-${Date.now()}`, code: item.code || "", output: "", isError: false, durationMs: null },
      ];
      this.renderNotebookCells();
      fireButton("fg-btn-run-all-cells");
    } else if (subtabId === "lab-workflows") {
      const ideaEl = document.getElementById("fg-wf-idea-input");
      const nameEl = document.getElementById("fg-wf-name");
      const box = document.getElementById("fg-wf-steps-builder");
      const outBox = document.getElementById("fg-wf-run-output");
      if (ideaEl) ideaEl.value = item.steps?.[0]?.objective || item.label || "";
      if (nameEl) nameEl.value = item.name || item.label;
      if (box && Array.isArray(item.steps)) {
        box.innerHTML = item.steps
          .map(
            (st, i) => `
          <div class="fg-wf-step-row">
            <select class="fg-select fg-wf-step-role" style="width:110px;">
              <option value="clone" ${st.role === "clone" ? "selected" : ""}>Clone</option>
              <option value="researcher" ${st.role === "researcher" ? "selected" : ""}>Researcher</option>
              <option value="coder" ${st.role === "coder" ? "selected" : ""}>Coder</option>
              <option value="notebook" ${st.role === "notebook" ? "selected" : ""}>Notebook</option>
              <option value="browser" ${st.role === "browser" ? "selected" : ""}>Browser</option>
            </select>
            <input ${i === 0 ? 'id="fg-wf-obj"' : ""} class="fg-input fg-wf-step-obj" value="${esc(st.objective || "")}" style="flex:1;" />
            ${i > 0 ? `<button type="button" class="fg-pill danger" data-wf-remove-row="1" style="padding:3px 7px;font-size:11px;">✕</button>` : ""}
          </div>`
          )
          .join("");
        box.querySelectorAll("[data-wf-remove-row]").forEach((rm) => {
          rm.onclick = () => rm.closest(".fg-wf-step-row")?.remove();
        });
      }
      if (mode === "edit") {
        this._wfLoadedFromCard = item;
        return ideaEl?.focus();
      }
      this._wfLoadedFromCard = null;
      if (outBox) {
        outBox.style.display = "block";
        outBox.innerHTML = `<span class="fg-spinner"></span> Running workflow "${esc(item.name || item.label)}"...`;
      }
      const specs = (item.steps || []).map((st, i) => ({
        role: st.role || "clone",
        name: `${item.name || item.label} · Step ${i + 1}`,
        objective: st.objective || "",
      }));
      const createdResp = await fetch("/api/v1/workflows", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: item.name || item.label, trigger_type: "manual", agent_specs: specs }),
      });
      if (!createdResp.ok) throw new Error(`HTTP ${createdResp.status}`);
      const created = await createdResp.json();
      if (created?.id) {
        const res = await fetch(`/api/v1/workflows/${encodeURIComponent(created.id)}/run`, { method: "POST" }).then((r) => r.json());
        if (outBox) {
          const stepsOut = Array.isArray(res.results) ? res.results : [];
          outBox.innerHTML = `
            <strong style="color:var(--fg-accent);">${esc(item.name || item.label)} — Completed</strong>
            ${stepsOut
              .map(
                (r, i) => `<div style="margin-top:6px;padding-top:6px;border-top:1px solid var(--fg-border);">
                  <span class="mono" style="font-size:11px;color:var(--fg-cyan);">Step ${i + 1} (${esc(r.role || "agent")})</span>
                  <div>${renderMarkdown(String(r.output || r.summary || "Done"))}</div>
                </div>`
              )
              .join("")}`;
        }
        this.refreshTab("lab");
      }
    } else if (subtabId === "lab-prompts") {
      const nEl = document.getElementById("fg-prm-name");
      const tEl = document.getElementById("fg-prm-temp");
      const rEl = document.getElementById("fg-prm-think");
      const txtEl = document.getElementById("fg-prm-text");
      if (nEl) nEl.value = item.name || item.label;
      if (tEl && item.temp) tEl.value = item.temp;
      if (rEl && item.think) rEl.value = item.think;
      if (txtEl) txtEl.value = item.text || "";
      if (mode === "edit") return txtEl?.focus();
      const resp = await fetch("/api/v1/lab/prompts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: item.name || item.label,
          system_prompt: item.text || "",
          temperature: parseFloat(item.temp || "0.7"),
          thinking_mode: item.think || "standard",
        }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const savedPersona = await resp.json().catch(() => ({}));
      const pName = savedPersona.name || item.name || item.label;
      this.activePersona = {
        ...savedPersona,
        name: pName,
        system_prompt: item.text || "",
        temperature: parseFloat(item.temp || "0.7"),
        thinking_mode: item.think || "standard",
      };
      const personaChip = document.getElementById("fg-active-persona-chip");
      if (personaChip) {
        personaChip.style.display = "inline-flex";
        personaChip.innerHTML = `<span>${esc(pName)}</span><button type="button" aria-label="Clear persona">✕</button>`;
        personaChip.querySelector("button").onclick = () => {
          this.activePersona = null;
          personaChip.style.display = "none";
          const spEl = document.getElementById("fg-sysprompt-input");
          if (spEl) {
            spEl.value = "";
            spEl.dispatchEvent(new Event("change"));
          }
        };
      }
      if (document.getElementById("fg-sysprompt-input")) {
        document.getElementById("fg-sysprompt-input").value = item.text || "";
        document.getElementById("fg-chat-temp").value = item.temp || "0.7";
        document.getElementById("fg-chat-think").value = item.think || "standard";
        document.getElementById("fg-sysprompt-input").dispatchEvent(new Event("change"));
      }
      this.toast(`Saved & applied persona '${item.name || item.label}'`, "info");
      this.refreshTab("lab");
    } else if (subtabId === "lab-exp") {
      const tempEl = document.getElementById("fg-chat-temp");
      const thinkEl = document.getElementById("fg-chat-think");
      const mtpEl = document.getElementById("fg-chat-mtp");
      if (tempEl) tempEl.value = item.temp || "0.7";
      if (thinkEl) thinkEl.value = item.think || "standard";
      if (mtpEl) mtpEl.checked = Boolean(item.mtp);
      tempEl?.dispatchEvent(new Event("change"));
      this.syncLabTuningUI();
      this.toast(`Applied tuning preset: ${item.label}`, "info");
    } else if (subtabId === "lab-overnight") {
      const kEl = document.getElementById("fg-ov-kind");
      const pEl = document.getElementById("fg-ov-priority");
      const tEl = document.getElementById("fg-ov-title");
      const prEl = document.getElementById("fg-ov-prompt");
      const resolvedKind = item.kind === "deep_research" ? "research_later" : (item.kind || "research_later");
      if (kEl) kEl.value = resolvedKind;
      if (pEl && item.priority) pEl.value = item.priority;
      if (tEl) tEl.value = item.title || item.label;
      if (prEl) prEl.value = item.prompt || "";
      if (mode === "edit") return prEl?.focus();
      const shouldRunNow = mode === "run_now";
      const payload = resolvedKind === "video_storyboard"
        ? { prompt: item.prompt || item.title, scene_count: 4 }
        : { topic: item.prompt || item.title };
      const resp = await fetch("/api/v1/deferred/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          kind: resolvedKind,
          priority: shouldRunNow ? "urgent" : (item.priority || "research_later"),
          title: item.title || item.label,
          payload,
        }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const created = await resp.json();
      if (shouldRunNow && created?.id) {
        await fetch(`/api/v1/deferred/jobs/${encodeURIComponent(created.id)}/run`, { method: "POST" });
        this.toast(`Running '${item.title || item.label}' now`, "info");
      } else {
        this.toast(`Saved '${item.title || item.label}' to Do Later`, "info");
      }
      this.refreshOvernightQueue();
      this.pollBackgroundStatus();
    }
  }

  // --- 3D Frog Worker Rooms (Agents Overview) ---
  syncAgentRooms3D() {
    if (this.activeTab !== "agents" || document.hidden) {
      this._roomsDirty = true;
      return;
    }
    this._roomsDirty = false;
    const canvas = document.getElementById("fg-agent-rooms-canvas");
    if (!canvas) return;
    if (!this._agentRooms3D && typeof FroggerAgentRooms3D === "function") {
      this._agentRooms3D = new FroggerAgentRooms3D(canvas, {
        app: this,
        onSelectPod: (pod) => {
          this.selectedRoomPodKey = pod ? pod.key : null;
          this.renderAgentRoomInspector(pod);
        },
      });
    }
    if (this._agentRooms3D) {
      this._agentRooms3D.setAgents(this.agents || [], this.recentAgents || [], this.standbyAgents || []);
      const curPod = (this._agentRooms3D.pods || []).find((p) => p.key === (this.selectedRoomPodKey || this._agentRooms3D.selectedPodKey)) || null;
      this.renderAgentRoomInspector(curPod);
    }
  }

  renderAgentRoomInspector(pod) {
    const host = document.getElementById("fg-agent-rooms-inspector");
    if (!host) return;
    if (!pod) {
      const standbyList = this.standbyAgents || [];
      const liveList = this.agents || [];
      host.dataset.inspPodKey = "";
      host.dataset.inspMode = `empty:${liveList.length}:${standbyList.length}`;
      host.innerHTML = `
        <strong style="font-size:13px;">Worker Studio Inspector</strong>
        <p style="margin:0;font-size:12px;color:var(--fg-muted);line-height:1.45;">
          ${
            liveList.length || standbyList.length
              ? `${liveList.length} working · ${standbyList.length} retained on standby. Click a frog room to inspect or double-click to zoom in.`
              : "Frogs dynamically spawn their Desktop PCs whenever Chat, Voice Call, Lab, or Swarm runs a task — and despawn when done unless kept on standby."
          }
        </p>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;">
          <button type="button" class="fg-pill primary" id="fg-btn-quick-standby" style="font-size:11px;padding:4px 10px;">+ Retain Standby Frog</button>
          <button type="button" class="fg-pill" id="fg-btn-go-spawn-tab" style="font-size:11px;padding:4px 10px;">Spawn Custom</button>
        </div>
        <div style="display:flex;flex-direction:column;gap:6px;margin-top:4px;overflow-y:auto;">
          ${liveList
            .map(
              (a) => `<button type="button" class="fg-pill" data-pick-pod="${esc(a.id)}" style="justify-content:space-between;">
                <span>[${esc(a.role).toUpperCase()}] ${esc(a.name)}</span>
                <span class="mono" style="font-size:10.5px;color:var(--fg-accent);">${esc(a.current_tool || a.status)}</span>
              </button>`
            )
            .join("")}
          ${standbyList
            .map(
              (sb) => `<button type="button" class="fg-pill" data-pick-pod="${esc(sb.id)}" style="justify-content:space-between;">
                <span>[${esc(sb.role).toUpperCase()}] ${esc(sb.name)}</span>
                <span class="mono" style="font-size:10.5px;color:var(--fg-cyan);">STANDBY</span>
              </button>`
            )
            .join("")}
        </div>`;
      host.querySelectorAll("[data-pick-pod]").forEach((b) => {
        b.onclick = () => this._agentRooms3D?.selectPod(b.dataset.pickPod);
      });
      document.getElementById("fg-btn-go-spawn-tab")?.addEventListener("click", () => {
        this.activateSubtab?.("agents", "ag-spawn");
      });
      document.getElementById("fg-btn-quick-standby")?.addEventListener("click", async () => {
        const resp = await fetch("/api/v1/swarm/standby", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            role: "coder",
            name: `Standby-${(this.standbyAgents?.length || 0) + 1}`,
            objective: this.activeProjectId ? "Standing by on active Project" : "Standing by for Chat & Swarm tasks",
            retention_mode: this.activeProjectId ? "project" : "chat",
            project_id: this.activeProjectId || "",
            conv_id: this.currentChat?.id || "",
          }),
        });
        if (!resp.ok) return this.toast("Could not add standby frog", "error");
        this.toast("Retained a standby frog in the studio", "info");
        this.refreshTab("agents");
      });
      return;
    }

    if (pod.isStandby && pod.agent) {
      const sb = pod.agent;
      const sameStandby = host.dataset.inspPodKey === pod.key && host.dataset.inspMode === "standby";
      if (sameStandby) return;
      host.dataset.inspPodKey = pod.key;
      host.dataset.inspMode = "standby";
      const scopeTag = sb.project_id ? `PROJECT STANDBY` : (sb.retention_mode || "STANDBY").toUpperCase();
      host.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
          <strong style="font-size:13px;">[${esc(sb.role).toUpperCase()}] ${esc(sb.name)}</strong>
          <span class="fg-scope-chip mono" style="color:var(--fg-cyan);">${esc(scopeTag)}</span>
        </div>
        <div style="font-size:12px;color:var(--fg-muted);line-height:1.45;">
          ${esc(sb.objective || "Calmly standing by at PC.")}
        </div>
        ${sb.last_summary ? `<div class="mono" style="font-size:10.5px;color:var(--fg-muted);max-height:54px;overflow:auto;">Last: ${esc(sb.last_summary)}</div>` : ""}
        <textarea id="fg-pod-standby-obj" class="fg-textarea" rows="3" placeholder="Assign next task to ${esc(sb.name)}..."></textarea>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <button id="fg-btn-pod-spawn" type="button" class="fg-pill primary" style="flex:1;">Run Task</button>
          <button id="fg-btn-pod-focus" type="button" class="fg-pill">Focus Desk</button>
          <button id="fg-btn-pod-dismiss" type="button" class="fg-pill danger">Dismiss</button>
        </div>`;
      document.getElementById("fg-btn-pod-focus")?.addEventListener("click", () => {
        this._agentRooms3D?.focusPod(pod.key);
      });
      document.getElementById("fg-btn-pod-dismiss")?.addEventListener("click", async () => {
        const resp = await fetch(`/api/v1/swarm/agents/${encodeURIComponent(sb.id)}/dismiss`, { method: "POST" });
        if (!resp.ok) return this.toast(`Dismiss failed: HTTP ${resp.status}`, "error");
        this.selectedRoomPodKey = null;
        this.toast(`Dismissed ${sb.name}`, "info");
        this.refreshTab("agents");
      });
      const spBtn = document.getElementById("fg-btn-pod-spawn");
      if (spBtn) {
        spBtn.onclick = async () => {
          const obj = (document.getElementById("fg-pod-standby-obj")?.value || "").trim();
          if (!obj) return this.toast("Enter a task for this frog first", "warn");
          const resp = await fetch(`/api/v1/swarm/agents/${encodeURIComponent(sb.id)}/assign`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              objective: obj,
              conv_id: this.currentChat?.id || "",
              project_id: this.activeProjectId || "",
            }),
          });
          if (!resp.ok) return this.toast(`Assign failed: HTTP ${resp.status}`, "error");
          this.reactFrog("juggling", "terminal", 0, true);
          this.toast(`Assigned task to ${sb.name}`, "info");
          this.refreshTab("agents");
        };
      }
      return;
    }

    const a = pod.agent;
    const isActive = (this.agents || []).some((x) => x.id === a.id);
    const tailLogs = this.agentLogs.filter((l) => l.agentId === a.id).slice(-12);
    const logText = tailLogs.map((l) => `[${l.kind || "info"}] ${l.line}`).join("\n") || "Working at PC...";
    const modeTag = isActive ? "active" : "recent";
    if (host.dataset.inspPodKey === pod.key && host.dataset.inspMode === modeTag) {
      const stBadge = host.querySelector("[data-pod-status-badge]");
      const metaLine = host.querySelector("[data-pod-meta-line]");
      const retainBtn = document.getElementById("fg-pod-retain");
      const logsEl = document.getElementById("fg-room-insp-logs");
      if (stBadge) stBadge.textContent = String(pod.status).toUpperCase();
      if (metaLine) metaLine.textContent = `${a.tier || CAPABILITY_TIERS[a.role] || "L0"} · ${a.current_tool || a.model_id || "local"} · ${a.tokens || 0} tok`;
      if (retainBtn) retainBtn.textContent = a.retain_on_standby ? "Retained ✓" : "Keep on Standby";
      if (logsEl) {
        logsEl.textContent = logText;
        logsEl.scrollTop = logsEl.scrollHeight;
      }
      return;
    }

    host.dataset.inspPodKey = pod.key;
    host.dataset.inspMode = modeTag;
    const isRetained = Boolean(a.retain_on_standby);
    host.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
        <strong style="font-size:13px;">[${esc(a.role).toUpperCase()}] ${esc(a.name)}</strong>
        <span class="fg-scope-chip mono" data-pod-status-badge style="color:var(--fg-accent);">${esc(String(pod.status).toUpperCase())}</span>
      </div>
      <div class="mono" data-pod-meta-line style="font-size:10.5px;color:var(--fg-muted);">
        ${esc(a.tier || CAPABILITY_TIERS[a.role] || "L0")} · ${esc(a.current_tool || a.model_id || "local")} · ${a.tokens || 0} tok
      </div>
      <div style="font-size:12px;color:var(--fg-text);line-height:1.4;max-height:58px;overflow:auto;">${esc(a.objective || "Completed task")}</div>
      <pre id="fg-room-insp-logs" class="mono fg-room-insp-logs">${esc(logText)}</pre>
      <div style="display:flex;gap:5px;flex-wrap:wrap;">
        <button type="button" class="fg-pill" id="fg-pod-focus" style="padding:3px 8px;font-size:11px;">Focus Desk</button>
        <button type="button" class="fg-pill" id="fg-pod-retain" style="padding:3px 8px;font-size:11px;">${isRetained ? "Retained ✓" : "Keep on Standby"}</button>
        ${
          isActive
            ? `<button type="button" class="fg-pill" id="fg-pod-pause" style="padding:3px 8px;font-size:11px;">Pause</button>
               <button type="button" class="fg-pill" id="fg-pod-resume" style="padding:3px 8px;font-size:11px;">Resume</button>
               <button type="button" class="fg-pill danger" id="fg-pod-cancel" style="padding:3px 8px;font-size:11px;">Cancel</button>`
            : ""
        }
      </div>
      ${
        isActive
          ? `<div style="display:flex;gap:5px;">
               <input id="fg-pod-steer-input" class="fg-input" style="flex:1;font-size:11.5px;" placeholder="Steer this frog mid-task..." />
               <button type="button" class="fg-pill primary" id="fg-pod-steer-btn" style="padding:4px 9px;font-size:11px;">Steer</button>
             </div>`
          : ""
      }`;
    const inspLogsEl = document.getElementById("fg-room-insp-logs");
    if (inspLogsEl) inspLogsEl.scrollTop = inspLogsEl.scrollHeight;
    document.getElementById("fg-pod-focus")?.addEventListener("click", () => {
      this._agentRooms3D?.focusPod(pod.key);
    });
    document.getElementById("fg-pod-retain")?.addEventListener("click", async () => {
      const resp = await fetch(`/api/v1/swarm/agents/${encodeURIComponent(a.id)}/retain`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          retention_mode: this.activeProjectId ? "project" : "chat",
          project_id: this.activeProjectId || "",
          conv_id: this.currentChat?.id || "",
        }),
      });
      if (!resp.ok) return this.toast(`Retain failed: HTTP ${resp.status}`, "error");
      this.toast(`${a.name} will stay on standby when finished`, "info");
      this.refreshTab("agents");
    });
    if (isActive) {
      const podCtrl = async (action, label) => {
        const resp = await fetch(`/api/v1/swarm/agents/${encodeURIComponent(a.id)}/${action}`, { method: "POST" });
        if (!resp.ok) return this.toast(`${label} failed: HTTP ${resp.status}`, "error");
        this.toast(`${label}: ${a.name}`, "info");
        this.refreshTab("agents");
      };
      document.getElementById("fg-pod-pause")?.addEventListener("click", () => podCtrl("pause", "Paused"));
      document.getElementById("fg-pod-resume")?.addEventListener("click", () => podCtrl("resume", "Resumed"));
      document.getElementById("fg-pod-cancel")?.addEventListener("click", () => podCtrl("cancel", "Cancelled"));
      const sendPodSteer = async () => {
        const inp = document.getElementById("fg-pod-steer-input");
        const msg = (inp?.value || "").trim();
        if (!msg) return;
        inp.value = "";
        const resp = await fetch(`/api/v1/swarm/agents/${encodeURIComponent(a.id)}/steer`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: msg, text: msg, content: msg, instruction: msg }),
        });
        if (!resp.ok) return this.toast(`Steer failed: HTTP ${resp.status}`, "error");
        this.toast(`Steered ${a.name}`, "info");
      };
      document.getElementById("fg-pod-steer-btn")?.addEventListener("click", sendPodSteer);
      document.getElementById("fg-pod-steer-input")?.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          sendPodSteer();
        }
      });
    }
  }

  // --- Help & User Guide View ---
  goToFeature(tab, subtab = null, focusId = null) {
    if (tab === "chat:canvas") {
      this.switchTab("chat");
      this.toggleCanvas(true);
      return;
    }
    this.switchTab(tab);
    if (subtab) {
      this.activateSubtab?.(tab, subtab);
      if (tab === "knowledge" && subtab === "know-world3d") setTimeout(() => this.refreshWorld3D(), 60);
      if (tab === "lab" && subtab === "lab-overnight") setTimeout(() => this.refreshOvernightQueue(), 60);
      if (tab === "lab" && subtab === "lab-exp") this.syncLabTuningUI();
    }
    if (focusId) {
      setTimeout(() => {
        const el = document.getElementById(focusId);
        if (el) {
          el.focus?.();
          el.classList.add("fg-help-highlight");
          setTimeout(() => el.classList.remove("fg-help-highlight"), 1400);
        }
      }, 65);
    }
  }

  tryLabExampleFromHelp(subtabId) {
    const sample = (this._labQuickStartCache?.[subtabId] && this._labQuickStartCache[subtabId][0]) || (LAB_QUICKSTART_POOLS[subtabId] || [])[0];
    this.switchTab("lab");
    this.activateSubtab?.("lab", subtabId);
    if (sample) {
      setTimeout(() => {
        if (subtabId === "lab-notebook") {
          this.notebookCells = [
            { id: `cell-${Date.now()}`, code: sample.code || "", output: "", isError: false, durationMs: null },
          ];
          const ideaEl = document.getElementById("fg-nb-idea-input");
          if (ideaEl) ideaEl.value = sample.label || "";
          this.renderNotebookCells();
        } else if (subtabId === "lab-exp") {
          this.runLabQuickStart(subtabId, sample, "run");
        } else {
          this.runLabQuickStart(subtabId, sample, "edit");
        }
      }, 50);
    }
  }

  openContextualHelp() {
    if (this.activeTab === "help") {
      this.switchTab(this._lastNonHelpTab || "chat");
      return;
    }
    const prevTab = this.activeTab || "chat";
    const prevSub = this.activeSubtabs?.[prevTab] || "";
    this.switchTab("help");

    const badge = document.getElementById("fg-help-context-badge");
    if (badge) {
      badge.textContent = prevSub ? `From: ${prevTab} · ${prevSub}` : `From: ${prevTab}`;
      badge.style.display = "inline-flex";
    }

    let targetHelpSub = "help-tour";
    let highlightId = `fg-help-tour-${prevTab}`;
    if (prevTab === "lab") {
      targetHelpSub = "help-lab";
      highlightId = `fg-help-lab-card-${prevSub || "lab-research"}`;
    } else if (prevTab === "system" && prevSub === "sys-lan") {
      targetHelpSub = "help-system";
      highlightId = "fg-help-sys-access";
    }
    this.activateSubtab?.("help", targetHelpSub);
    setTimeout(() => {
      const card = document.getElementById(highlightId);
      if (card) {
        card.scrollIntoView({ behavior: "smooth", block: "nearest" });
        card.classList.add("fg-help-highlight");
        setTimeout(() => card.classList.remove("fg-help-highlight"), 1450);
      }
    }, 60);
  }

  renderHelpView() {
    const chipsEl = document.getElementById("fg-help-quick-chips");
    if (chipsEl && !chipsEl.dataset.bound) {
      chipsEl.dataset.bound = "1";
      chipsEl.innerHTML = HELP_QUICK_CHIPS.map(
        (q) => `<button type="button" class="fg-help-chip" data-help-chip="${esc(q)}">${esc(q)}</button>`
      ).join("");
      chipsEl.querySelectorAll("[data-help-chip]").forEach((b) => {
        b.onclick = () => {
          const inp = document.getElementById("fg-help-search");
          const val = b.dataset.helpChip;
          if (inp) inp.value = inp.value.trim().toLowerCase() === val ? "" : val;
          this.filterHelpEntries(inp?.value || "");
        };
      });
    }

    const tourEl = document.getElementById("fg-help-tour-grid");
    if (tourEl && !tourEl.dataset.bound) {
      tourEl.dataset.bound = "1";
      tourEl.innerHTML = HELP_TOUR_ITEMS.map(
        (t) => `
        <div id="fg-help-tour-${esc(t.id)}" class="fg-card" style="display:flex;flex-direction:column;gap:8px;">
          <strong style="font-size:13.5px;color:var(--fg-accent);">${esc(t.title)}</strong>
          <div style="font-size:12.5px;line-height:1.48;">${esc(t.purpose)}</div>
          <div class="fg-help-meta-box"><strong>Best For</strong>${esc(t.bestFor)}</div>
          ${t.controls ? `<div style="font-size:11.5px;color:var(--fg-muted);line-height:1.45;">${esc(t.controls)}</div>` : ""}
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:auto;">
            <button type="button" class="fg-pill primary" data-help-go-tab="${esc(t.id)}" data-help-go-sub="${esc(t.subtab || "")}" style="font-size:11.5px;">Take Me There →</button>
            ${
              t.extraHelpSubtab
                ? `<button type="button" class="fg-pill" data-help-subjump="${esc(t.extraHelpSubtab)}" style="font-size:11.5px;">${esc(t.extraLabel)}</button>`
                : t.extraTab
                ? `<button type="button" class="fg-pill" data-help-go-tab="${esc(t.extraTab)}" data-help-go-sub="${esc(t.extraSubtab || "")}" style="font-size:11.5px;">${esc(t.extraLabel)}</button>`
                : ""
            }
          </div>
        </div>`
      ).join("");
    }

    const tocEl = document.getElementById("fg-help-lab-toc");
    const labCardsEl = document.getElementById("fg-help-lab-cards");
    if (tocEl && labCardsEl && !labCardsEl.dataset.bound) {
      labCardsEl.dataset.bound = "1";
      tocEl.innerHTML = `
        <div class="mono" style="font-size:10px;color:var(--fg-muted);padding:0 6px 4px;">LAB TOOLS (9)</div>
        ${HELP_LAB_GUIDES.map(
          (g, idx) => `<button type="button" class="fg-sys-nav-btn ${idx === 0 ? "active" : ""}" data-help-toc="${esc(g.subtab)}">${esc(g.title)}</button>`
        ).join("")}`;
      labCardsEl.innerHTML = HELP_LAB_GUIDES.map(
        (g) => `
        <article id="fg-help-lab-card-${esc(g.subtab)}" class="fg-card fg-help-lab-card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
            <div style="display:flex;align-items:center;gap:8px;">
              <strong style="font-size:14.5px;color:var(--fg-accent);">${esc(g.title)}</strong>
              <span class="fg-scope-chip mono">${esc(g.subtab)}</span>
            </div>
            <div style="display:flex;gap:6px;">
              <button type="button" class="fg-pill" data-help-try-lab="${esc(g.subtab)}" style="font-size:11.5px;">Try Example</button>
              <button type="button" class="fg-pill primary" data-help-go-tab="lab" data-help-go-sub="${esc(g.subtab)}" style="font-size:11.5px;">Open Tool →</button>
            </div>
          </div>
          <div class="fg-help-meta-grid">
            <div class="fg-help-meta-box"><strong>What It Does</strong>${esc(g.what)}</div>
            <div class="fg-help-meta-box"><strong>Use vs Chat When</strong>${esc(g.vsChat)}</div>
          </div>
          <div>
            <div class="mono" style="font-size:10.5px;color:var(--fg-muted);margin-bottom:4px;">HOW TO USE IT</div>
            <ol class="fg-help-steps-list">${g.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
          </div>
          <div class="fg-help-example-box"><strong>Example:</strong> ${esc(g.example)}</div>
        </article>`
      ).join("");

      tocEl.querySelectorAll("[data-help-toc]").forEach((b) => {
        b.onclick = () => {
          tocEl.querySelectorAll("[data-help-toc]").forEach((x) => x.classList.toggle("active", x === b));
          const card = document.getElementById(`fg-help-lab-card-${b.dataset.helpToc}`);
          if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
        };
      });
    }

    const sysEl = document.getElementById("fg-help-system-grid");
    if (sysEl && !sysEl.dataset.bound) {
      sysEl.dataset.bound = "1";
      sysEl.innerHTML = HELP_SYSTEM_CARDS.map(
        (c) => `
        <div id="${esc(c.id)}" class="fg-card" style="display:flex;flex-direction:column;gap:8px;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <strong style="font-size:13.5px;color:var(--fg-accent);">${esc(c.title)}</strong>
            <span class="fg-scope-chip mono">${esc(c.badge)}</span>
          </div>
          <p style="margin:0;font-size:12.5px;color:var(--fg-muted);line-height:1.55;">${esc(c.body)}</p>
          <div style="margin-top:auto;">
            <button type="button" class="fg-pill primary" data-help-go-tab="${esc(c.tab)}" data-help-go-sub="${esc(c.subtab || "")}" style="font-size:11.5px;">${esc(c.btnLabel)} →</button>
          </div>
        </div>`
      ).join("");
    }

    const scEl = document.getElementById("fg-help-shortcuts-grid");
    if (scEl && !scEl.dataset.bound) {
      scEl.dataset.bound = "1";
      scEl.innerHTML = `
        <div class="fg-pane-card">
          <h3 style="margin:0 0 6px;">Keyboard Shortcuts</h3>
          <div>${HELP_SHORTCUTS.map((s) => `<div class="fg-help-shortcut-row"><span>${esc(s.desc)}</span><kbd class="fg-help-kbd mono">${esc(s.key)}</kbd></div>`).join("")}</div>
        </div>
        <div class="fg-pane-card">
          <h3 style="margin:0 0 6px;">Chat Slash Commands</h3>
          <div>${HELP_SLASH_CMDS.map((s) => `<div class="fg-help-shortcut-row"><span>${esc(s.desc)}</span><kbd class="fg-help-kbd mono">${esc(s.key)}</kbd></div>`).join("")}</div>
        </div>`;
    }

    const viewEl = document.getElementById("view-help");
    if (viewEl && !viewEl.dataset.helpActionsBound) {
      viewEl.dataset.helpActionsBound = "1";
      viewEl.addEventListener("click", (ev) => {
        const goBtn = ev.target.closest("[data-help-go-tab]");
        if (goBtn) {
          this.goToFeature(goBtn.dataset.helpGoTab, goBtn.dataset.helpGoSub || null);
          return;
        }
        const tryBtn = ev.target.closest("[data-help-try-lab]");
        if (tryBtn) {
          this.tryLabExampleFromHelp(tryBtn.dataset.helpTryLab);
          return;
        }
        const subJump = ev.target.closest("[data-help-subjump]");
        if (subJump) {
          this.activateSubtab?.("help", subJump.dataset.helpSubjump);
        }
      });
    }
  }

  filterHelpEntries(rawQuery) {
    const q = String(rawQuery || "").trim().toLowerCase();
    const viewEl = document.getElementById("view-help");
    const resEl = document.getElementById("fg-help-search-results");
    const clearBtn = document.getElementById("fg-help-search-clear");
    const countEl = document.getElementById("fg-help-search-count");

    document.querySelectorAll("[data-help-chip]").forEach((b) => {
      b.classList.toggle("active", Boolean(q) && b.dataset.helpChip === q);
    });
    if (clearBtn) clearBtn.hidden = !q;

    if (!q) {
      viewEl?.classList.remove("fg-help-searching");
      if (resEl) {
        resEl.hidden = true;
        resEl.innerHTML = "";
      }
      if (countEl) countEl.textContent = "Quick topics:";
      return;
    }

    const index = [
      ...HELP_LAB_GUIDES.map((g) => ({
        group: "Lab Tool",
        title: g.title,
        text: `${g.what} ${g.vsChat} ${g.steps.join(" ")} ${g.example} ${g.subtab}`,
        tab: "lab",
        subtab: g.subtab,
        tryLab: g.subtab,
      })),
      ...HELP_TOUR_ITEMS.map((t) => ({
        group: "Workspace",
        title: t.title,
        text: `${t.purpose} ${t.bestFor} ${t.controls || ""}`,
        tab: t.id,
        subtab: t.subtab,
      })),
      ...HELP_SYSTEM_CARDS.map((c) => ({
        group: "Guide",
        title: c.title,
        text: `${c.badge} ${c.body}`,
        tab: c.tab,
        subtab: c.subtab,
      })),
      ...HELP_SHORTCUTS.map((s) => ({
        group: "Shortcut",
        title: s.key,
        text: s.desc,
        tab: "help",
        subtab: "help-shortcuts",
      })),
      ...HELP_SLASH_CMDS.map((s) => ({
        group: "Slash Command",
        title: s.key,
        text: s.desc,
        tab: "chat",
        subtab: null,
      })),
    ];

    const matches = index.filter((item) => `${item.group} ${item.title} ${item.text}`.toLowerCase().includes(q));
    viewEl?.classList.add("fg-help-searching");
    if (countEl) countEl.textContent = `${matches.length} match${matches.length === 1 ? "" : "es"} for "${q}":`;
    if (!resEl) return;
    resEl.hidden = false;
    resEl.innerHTML = matches.length
      ? matches
          .map(
            (m) => `
          <div class="fg-card" style="display:flex;flex-direction:column;gap:6px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
              <div>
                <span class="fg-scope-chip mono">${esc(m.group)}</span>
                <strong style="margin-left:6px;">${esc(m.title)}</strong>
              </div>
              <div style="display:flex;gap:6px;">
                ${m.tryLab ? `<button type="button" class="fg-pill" data-help-try-lab="${esc(m.tryLab)}" style="font-size:11px;">Try Example</button>` : ""}
                <button type="button" class="fg-pill primary" data-help-go-tab="${esc(m.tab)}" data-help-go-sub="${esc(m.subtab || "")}" style="font-size:11px;">Open →</button>
              </div>
            </div>
            <div style="font-size:12px;color:var(--fg-muted);line-height:1.48;">${esc(m.text.slice(0, 260))}</div>
          </div>`
          )
          .join("")
      : `<div class="fg-empty-state">No help articles matched "${esc(q)}". Try "research", "later", "music", "wi-fi", or "permissions".</div>`;
  }

}

window.addEventListener("DOMContentLoaded", () => {
  window.froggerApp = new FroggerWorkstationApp();
});
