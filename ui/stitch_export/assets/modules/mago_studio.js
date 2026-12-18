/**
 * Frogger 1 — Mago Video Studio (Custom Frogger Fork, AGPL-3.0 on ComfyUI).
 * Full-takeover long-form AI Movie & TV Series NLE subapp.
 *
 * Strictly zero frog animations / mascot actors / WebGL (0 MB UI VRAM).
 */

const MAGO_PROFILES = {
  ultra_low_4gb: {
    name: "ultra_low_4gb",
    label: "Ultra-Low VRAM (4 GB)",
    notes: "Aggressive Q3_K_S + 32-block swap + CPU VAE for 4 GB GPUs.",
    gguf_quant: "Q3_K_S",
    block_swap_enabled: true,
    blocks_to_swap: 32,
    distorch_enabled: true,
    virtual_vram_gb: 6.0,
    teacache_enabled: true,
    teacache_thresh: 0.42,
    lightx2v_steps: 4,
    tiled_vae_size: 256,
    inter_shot_purge: true,
    cli_flags: ["--novram", "--cpu-vae", "--async-offload", "--cache-lru", "1"],
  },
  low_8gb: {
    name: "low_8gb",
    label: "Low VRAM (8 GB)",
    notes: "Balanced Q4_K_M + 20-block swap + DisTorch 4 GB virtual VRAM.",
    gguf_quant: "Q4_K_M",
    block_swap_enabled: true,
    blocks_to_swap: 20,
    distorch_enabled: true,
    virtual_vram_gb: 4.0,
    teacache_enabled: true,
    teacache_thresh: 0.4,
    lightx2v_steps: 6,
    tiled_vae_size: 384,
    inter_shot_purge: true,
    cli_flags: ["--lowvram", "--reserve-vram", "1.0", "--use-pytorch-cross-attention", "--async-offload", "--cache-lru", "2"],
  },
  mid_12gb: {
    name: "mid_12gb",
    label: "Mid VRAM (12 GB)",
    notes: "Supports Q4_K_M/Q8_0 720p synthesis with 10-block swap & SageAttention.",
    gguf_quant: "Q4_K_M",
    block_swap_enabled: true,
    blocks_to_swap: 10,
    distorch_enabled: true,
    virtual_vram_gb: 2.0,
    teacache_enabled: true,
    teacache_thresh: 0.35,
    lightx2v_steps: 8,
    tiled_vae_size: 512,
    inter_shot_purge: true,
    cli_flags: ["--lowvram", "--use-sage-attention", "--cache-lru", "3"],
  },
  spark_high: {
    name: "spark_high",
    label: "Spark / High VRAM (24+ GB)",
    notes: "Full BF16/FP8 1080p pipeline with zero block swapping.",
    gguf_quant: "BF16",
    block_swap_enabled: false,
    blocks_to_swap: 0,
    distorch_enabled: false,
    virtual_vram_gb: 0.0,
    teacache_enabled: true,
    teacache_thresh: 0.3,
    lightx2v_steps: 20,
    tiled_vae_size: 1024,
    inter_shot_purge: false,
    cli_flags: ["--highvram", "--use-sage-attention", "--bf16-unet"],
  },
  cpu_story_lite: {
    name: "cpu_story_lite",
    label: "CPU Storyboard / Animatic Lite (0 GB VRAM)",
    notes: "Zero-VRAM offline PIL + numpy + ffmpeg storyboard/animatic renderer (480x270 -> 1280x720).",
    gguf_quant: "CPU_ANIMATIC",
    block_swap_enabled: false,
    blocks_to_swap: 0,
    distorch_enabled: false,
    virtual_vram_gb: 0.0,
    teacache_enabled: false,
    teacache_thresh: 0.0,
    lightx2v_steps: 1,
    tiled_vae_size: 0,
    inter_shot_purge: false,
    cli_flags: ["--cpu"],
  },
};

const WORKFLOW_PRESET_DEFAULTS = {
  wan22_lowvram_series: {
    _meta: {
      id: "wan22_lowvram_series",
      name: "Wan 2.2 Low-VRAM Series Engine",
      description: "Long-form series shot pipeline with GGUF, DisTorch, BlockSwap, TeaCache, Lightx2v, and Tiled VAE.",
    },
    "1": { class_type: "UnetLoaderGGUF", inputs: { unet_name: "wan2.2_t2v_14B_Q4_K_M.gguf", quant: "Q4_K_M" } },
    "2": { class_type: "DisTorchVirtualVRAM", inputs: { model: ["1", 0], virtual_vram_gb: 4.0, device: "cpu" } },
    "3": { class_type: "WanVideoBlockSwap", inputs: { model: ["2", 0], blocks_to_swap: 20, offload_txt_emb: true } },
    "4": { class_type: "TeaCache", inputs: { model: ["3", 0], rel_l1_thresh: 0.4 } },
    "5": { class_type: "LoraLoaderModelOnly", inputs: { model: ["4", 0], lora_name: "wan22_lightx2v_4step_distill.safetensors" } },
    "6": { class_type: "VAEDecodeTiled", inputs: { tile_size: 384, overlap: 64 } },
  },
  ltx25_heretic_av: {
    _meta: {
      id: "ltx25_heretic_av",
      name: "LTX-2.5 Heretic A/V",
      description: "Fast synchronized audio-video sequence graph with Lightx2v distillation.",
    },
    "1": { class_type: "CheckpointLoaderSimple", inputs: { ckpt_name: "ltx-2.5-heretic-fp8.safetensors" } },
    "2": { class_type: "TeaCache", inputs: { model: ["1", 0], rel_l1_thresh: 0.3 } },
    "3": { class_type: "KSampler", inputs: { steps: 8, cfg: 1.5 } },
    "4": { class_type: "VAEDecodeTiled", inputs: { tile_size: 512, overlap: 64 } },
  },
  mago_transform_restyle: {
    _meta: {
      id: "mago_transform_restyle",
      name: "Mago Transform Restyle (V2V)",
      description: "Shot-level video-to-video relight, restyle, and character replacement graph.",
    },
    "1": { class_type: "VHS_LoadVideo", inputs: { force_rate: 24, select_every_nth: 1 } },
    "2": { class_type: "KSampler", inputs: { steps: 6, denoise: 0.55 } },
    "3": { class_type: "VAEDecodeTiled", inputs: { tile_size: 384, overlap: 64 } },
  },
  cpu_story_lite: {
    _meta: {
      id: "cpu_story_lite",
      name: "CPU Storyboard / Animatic Lite",
      description: "Zero-VRAM offline storyboard & animatic motion renderer using PIL, numpy, and ffmpeg (480x270 -> 1280x720).",
    },
    "1": { class_type: "CpuStoryboardPlanner", inputs: { prompt: "", camera_motion: "slow_push_in", style_palette: "cinematic_noir" } },
    "2": { class_type: "CpuKineticPanZoomRenderer", inputs: { width: 480, height: 270, fps: 12, duration_sec: 2.0 } },
    "3": { class_type: "CpuFFmpegVideoMuxer", inputs: { fps: 12, upscale_width: 1280, upscale_height: 720, format: "video/h264-mp4" } },
  },
};

const NAV_VIEWS = [
  { id: "director", label: "Director & Series", code: "01" },
  { id: "workflows", label: "Low-VRAM & Workflows", code: "02" },
  { id: "timeline", label: "Timeline & Render", code: "03" },
  { id: "transform", label: "Mago Transform V2V", code: "04" },
];

const GGUF_QUANTS = ["Q3_K_S", "Q4_K_M", "Q8_0", "FP8", "BF16", "CPU_ANIMATIC"];
const TILED_VAE_SIZES = [0, 128, 256, 384, 512, 768, 1024];

function escHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function sleep(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

async function apiJson(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || data.error || `HTTP ${res.status}`);
  }
  return data;
}

function deepClone(obj) {
  try {
    return JSON.parse(JSON.stringify(obj));
  } catch {
    return {};
  }
}

function pathBasename(filePath) {
  const s = String(filePath || "").trim();
  if (!s) return "";
  const parts = s.split(/[\\/]/);
  return parts[parts.length - 1] || "";
}

function mediaUrlForPath(projectId, filePath) {
  const name = pathBasename(filePath);
  if (!projectId || !name) return "";
  return `/api/v1/mago/media/${encodeURIComponent(projectId)}/${encodeURIComponent(name)}`;
}

function buildComfyCliFlags(profileId, cfg = {}) {
  if (profileId === "cpu_story_lite") {
    return "python main.py --cpu\n# CPU Story Lite active (renders offline via PIL + numpy + ffmpeg)";
  }
  const flags = ["python main.py"];
  if (profileId === "ultra_low_4gb") {
    flags.push("--novram", "--cpu-vae", "--async-offload", "--cache-lru 1");
  } else if (profileId === "low_8gb") {
    flags.push("--lowvram", "--reserve-vram 1.0", "--use-pytorch-cross-attention", "--async-offload", "--cache-lru 2");
  } else if (profileId === "mid_12gb") {
    flags.push("--lowvram", "--use-sage-attention", "--cache-lru 3");
  } else {
    flags.push("--highvram", "--use-sage-attention", "--bf16-unet");
  }
  if (cfg.gguf_quant === "FP8") {
    flags.push("--fp8_e4m3fn-unet");
  }
  const meta = [
    `# quant=${cfg.gguf_quant || "Q4_K_M"}`,
    `blockswap=${cfg.block_swap_enabled ? Number(cfg.blocks_to_swap || 0) : 0}`,
    `distorch_gb=${cfg.distorch_enabled ? Number(cfg.virtual_vram_gb || 0) : 0}`,
    `teacache=${cfg.teacache_enabled ? Number(cfg.teacache_thresh || 0) : 0}`,
    `lightx2v_steps=${Number(cfg.lightx2v_steps ?? 6)}`,
    `tiled_vae=${Number(cfg.tiled_vae_size ?? 384)}`,
    `inter_shot_free=${cfg.inter_shot_purge ? "true" : "false"}`,
  ].join(" ");
  return `${flags.join(" ")}\n${meta}`;
}

function buildOptOverrides(profileId, cfg = {}) {
  return {
    vram_profile: profileId,
    gguf_quant: cfg.gguf_quant,
    blocks_to_swap: cfg.block_swap_enabled ? Number(cfg.blocks_to_swap || 0) : 0,
    virtual_vram_gb: cfg.distorch_enabled ? Number(cfg.virtual_vram_gb || 0) : 0,
    teacache_thresh: cfg.teacache_enabled ? Number(cfg.teacache_thresh || 0) : 0,
    lightx2v_steps: Number(cfg.lightx2v_steps ?? 6),
    tiled_vae_size: Number(cfg.tiled_vae_size ?? 384),
    inter_shot_purge: Boolean(cfg.inter_shot_purge),
  };
}

function normalizeProject(raw, presetsMap = WORKFLOW_PRESET_DEFAULTS) {
  if (!raw || typeof raw !== "object") return null;
  const projId = String(raw.id || "");
  const rawProf = String(raw.vram_profile || raw.low_vram_profile || "low_8gb");
  const profileId = MAGO_PROFILES[rawProf] ? rawProf : "low_8gb";
  const baseProfile = MAGO_PROFILES[profileId];
  const rawCfg =
    (raw.workflow_overrides && typeof raw.workflow_overrides === "object" && raw.workflow_overrides) ||
    (raw.low_vram_config && typeof raw.low_vram_config === "object" && raw.low_vram_config) ||
    {};

  const forked = raw.forked_workflows && typeof raw.forked_workflows === "object" ? deepClone(raw.forked_workflows) : {};
  const rawPreset = String(raw.workflow_preset || "wan22_lowvram_series");
  const presetId = forked[rawPreset] || presetsMap[rawPreset] ? rawPreset : "wan22_lowvram_series";
  const activeGraph =
    (raw.workflow_graph && typeof raw.workflow_graph === "object" && raw.workflow_graph) ||
    forked[presetId] ||
    presetsMap[presetId] ||
    WORKFLOW_PRESET_DEFAULTS.wan22_lowvram_series;

  const episodes = Array.isArray(raw.episodes) ? raw.episodes : [];
  const episodeNumberById = new Map();
  for (const ep of episodes) {
    if (ep?.id) episodeNumberById.set(String(ep.id), Number(ep.episode_number || 1));
  }

  const shots = Array.isArray(raw.shots)
    ? raw.shots.map((s, idx) => {
        const epNum = Number(s.episode || episodeNumberById.get(String(s.episode_id || "")) || 1);
        const clipUrl = String(s.clip_url || s.output_url || mediaUrlForPath(projId, s.output_clip_path) || "");
        const prevUrl = String(s.preview_url || s.last_frame_url || mediaUrlForPath(projId, s.last_frame_path) || "");
        return {
          id: String(s.id || `shot_${idx + 1}`),
          episode_id: String(s.episode_id || ""),
          episode: epNum,
          scene_number: Number(s.scene_number || s.scene || 1),
          shot_number: Number(s.shot_number || idx + 1),
          title: String(s.title || ""),
          prompt: String(s.prompt || ""),
          dialogue: String(s.dialogue || ""),
          camera_motion: String(s.camera_motion || s.camera || "slow_push_in"),
          duration_sec: Number(s.duration_sec || 2),
          continuity_from_shot_id: String(s.continuity_from_shot_id || ""),
          continuity_from_prev: Boolean(s.continuity_from_shot_id || s.continuity_from_prev || idx > 0),
          preview_url: prevUrl,
          clip_url: clipUrl,
          status: String(s.status || "planned"),
        };
      })
    : [];

  const characters = Array.isArray(raw.characters)
    ? raw.characters.map((c, idx) => ({
        id: String(c.id || `char_${idx + 1}`),
        name: String(c.name || "Character"),
        role: String(c.role || "lead"),
        seed: Number(c.seed ?? 101 + idx),
        appearance: String(c.appearance || c.appearance_prompt || c.prompt || ""),
      }))
    : [];

  const masterUrl = String(raw.master_cut_url || mediaUrlForPath(projId, raw.master_cut_path) || "");

  return {
    id: projId,
    title: String(raw.title || "Untitled Frogger Feature"),
    format_kind: raw.format_kind === "movie" || raw.format === "movie" ? "movie" : "series",
    episode_count: Math.max(1, Number(raw.episode_count || episodes.length || 1)),
    scenes_per_episode: Math.max(1, Number(raw.scenes_per_episode || 2)),
    shots_per_scene: Math.max(1, Number(raw.shots_per_scene || 2)),
    premise: String(raw.premise || ""),
    visual_style: String(raw.visual_style || raw.style_bible || "cinematic noir"),
    characters,
    episodes,
    shots,
    vram_profile: profileId,
    low_vram_config: {
      gguf_quant: String(rawCfg.gguf_quant || baseProfile.gguf_quant),
      block_swap_enabled: rawCfg.block_swap_enabled ?? Number(rawCfg.blocks_to_swap ?? baseProfile.blocks_to_swap) > 0,
      blocks_to_swap: Number(rawCfg.blocks_to_swap ?? baseProfile.blocks_to_swap),
      distorch_enabled: rawCfg.distorch_enabled ?? Number(rawCfg.virtual_vram_gb ?? baseProfile.virtual_vram_gb) > 0,
      virtual_vram_gb: Number(rawCfg.virtual_vram_gb ?? rawCfg.distorch_vram_gb ?? baseProfile.virtual_vram_gb),
      teacache_enabled: rawCfg.teacache_enabled ?? Number(rawCfg.teacache_thresh ?? baseProfile.teacache_thresh) > 0,
      teacache_thresh: Number(rawCfg.teacache_thresh ?? rawCfg.teacache_threshold ?? baseProfile.teacache_thresh),
      lightx2v_steps: Number(rawCfg.lightx2v_steps ?? baseProfile.lightx2v_steps),
      tiled_vae_size: Number(rawCfg.tiled_vae_size ?? baseProfile.tiled_vae_size),
      inter_shot_purge: rawCfg.inter_shot_purge ?? baseProfile.inter_shot_purge,
    },
    workflow_preset: presetId,
    forked_workflows: forked,
    workflow_graph: deepClone(activeGraph),
    fork_name: `${presetId}_fork`,
    master_cut_url: masterUrl,
    render_mode: String(raw.render_mode || "auto"),
    render_logs: Array.isArray(raw.render_logs) ? raw.render_logs.map(String) : [],
    comfy_url: String(raw.comfy_url || raw.comfyui_url || "http://127.0.0.1:8188"),
    dirty: Boolean(raw.dirty),
  };
}

function makeBlankDraftProject(recommendedProfile = "low_8gb") {
  const profileId = MAGO_PROFILES[recommendedProfile] ? recommendedProfile : "low_8gb";
  return normalizeProject({
    id: "",
    title: "Untitled Frogger Feature",
    format_kind: "movie",
    episode_count: 1,
    scenes_per_episode: 2,
    shots_per_scene: 2,
    premise: "",
    visual_style: "35mm anamorphic cinema, naturalistic lighting, cohesive color grade",
    characters: [],
    shots: [],
    vram_profile: profileId,
    workflow_preset: profileId === "cpu_story_lite" ? "cpu_story_lite" : "wan22_lowvram_series",
  });
}

function getShellTargets() {
  const targets = [];
  for (const id of ["frogger-app-shell", "fg-app-shell"]) {
    const el = document.getElementById(id);
    if (el && !targets.includes(el)) targets.push(el);
  }
  return targets;
}

function studioSvgIcon(kind) {
  switch (kind) {
    case "aperture":
      return `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M14.31 8l5.74 9.94M9.69 8h11.48M7.38 12l5.74-9.94M9.69 16L3.95 6.06M14.31 16H2.83M16.62 12l-5.74 9.94"/></svg>`;
    case "lock":
      return `<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="9" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>`;
    case "film":
      return `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 12h18"/></svg>`;
    default:
      return "";
  }
}

export function createMagoStudioController({ onOpenStateChange = null, toast = null } = {}) {
  const state = {
    isLoading: false,
    isOpen: false,
    dirty: false,
    activeView: "director",
    closeConfirmOpen: false,
    newProjectOpen: false,
    busyAction: "",
    status: {
      comfyui_connected: false,
      default_comfy_url: "http://127.0.0.1:8188",
      vram_tier: "cpu_story_lite",
      recommended_profile: "low_8gb",
      gpu_name: "CPU",
      vram_gb: 0,
      ffmpeg_available: false,
    },
    presets: {
      profiles: deepClone(MAGO_PROFILES),
      workflow_presets: deepClone(WORKFLOW_PRESET_DEFAULTS),
    },
    projects: [],
    project: makeBlankDraftProject("low_8gb"),
    workflowGraphText: JSON.stringify(WORKFLOW_PRESET_DEFAULTS.wan22_lowvram_series, null, 2),
    workflowGraphError: "",
    compiledResult: null,
    cliFlagsOverride: "",
    transformState: {
      shot_id: "",
      mode: "restyle",
      start_frame: 0,
      end_frame: 48,
      strength: 0.65,
      prompt: "",
      output_url: "",
      status_text: "",
    },
    addShotOpen: false,
    renderCacheBust: 0,
    loaderEl: null,
    takeoverEl: null,
    shellSnapshots: [],
    pulseTimer: null,
    abortedDuringLoad: false,
  };

  function emitToast(message, level = "info") {
    if (typeof toast === "function") {
      try {
        toast(message, level);
      } catch {
        // Ignore toast callback failures
      }
    }
  }

  function notifyOpenState(open) {
    if (typeof onOpenStateChange === "function") {
      try {
        onOpenStateChange(Boolean(open), {
          open: Boolean(open),
          dirty: Boolean(state.dirty),
          projectId: state.project?.id || null,
        });
      } catch {
        // Ignore callback failures
      }
    }
  }

  function lockShell() {
    document.body.classList.add("fg-mago-locked");
    state.shellSnapshots = [];
    for (const el of getShellTargets()) {
      state.shellSnapshots.push({
        el,
        inert: el.inert,
        ariaHidden: el.getAttribute("aria-hidden"),
      });
      el.inert = true;
      el.setAttribute("aria-hidden", "true");
    }
  }

  function unlockShell() {
    document.body.classList.remove("fg-mago-locked");
    for (const snap of state.shellSnapshots) {
      snap.el.inert = Boolean(snap.inert);
      if (snap.ariaHidden === null) {
        snap.el.removeAttribute("aria-hidden");
      } else {
        snap.el.setAttribute("aria-hidden", snap.ariaHidden);
      }
    }
    state.shellSnapshots = [];
  }

  function onKeyDownCapture(e) {
    if (!state.isOpen && !state.isLoading) return;
    const key = String(e.key || "").toLowerCase();
    const isCmdShortcut = (e.ctrlKey || e.metaKey) && (key === "k" || key === "b");
    if (e.key === "Escape" || isCmdShortcut) {
      e.preventDefault();
      e.stopPropagation();
      if (typeof e.stopImmediatePropagation === "function") {
        e.stopImmediatePropagation();
      }
      if (e.key === "Escape" && state.isOpen) {
        const msg = state.dirty
          ? "Save or Close Studio to exit focus lock"
          : "Click Save & Exit or Close Studio to leave";
        pulseFocusLockPill(msg);
      } else if (isCmdShortcut && state.isOpen) {
        pulseFocusLockPill("Focus Lock active · Exit Studio first");
      }
    }
  }

  function onBeforeUnload(e) {
    if ((state.isOpen || state.isLoading) && state.dirty) {
      e.preventDefault();
      e.returnValue = "";
    }
  }

  function attachGlobalGuards() {
    window.addEventListener("keydown", onKeyDownCapture, true);
    window.addEventListener("beforeunload", onBeforeUnload);
  }

  function detachGlobalGuards() {
    window.removeEventListener("keydown", onKeyDownCapture, true);
    window.removeEventListener("beforeunload", onBeforeUnload);
  }

  function pulseFocusLockPill(customText = "") {
    if (!state.takeoverEl) return;
    const pill = state.takeoverEl.querySelector('[data-role="focus-lock-pill"]');
    if (!pill) return;
    if (customText) {
      pill.innerHTML = `${studioSvgIcon("lock")} <span>${escHtml(customText)}</span>`;
    }
    pill.classList.remove("is-pulsing");
    void pill.offsetWidth;
    pill.classList.add("is-pulsing");
    if (state.pulseTimer) window.clearTimeout(state.pulseTimer);
    state.pulseTimer = window.setTimeout(() => {
      syncHeaderState();
    }, 1800);
  }

  function markDirty(nextDirty = true) {
    state.dirty = Boolean(nextDirty);
    if (!state.dirty) {
      state.closeConfirmOpen = false;
    }
    syncHeaderState();
    notifyOpenState(state.isOpen);
  }

  function syncHeaderState() {
    if (!state.takeoverEl) return;
    const pill = state.takeoverEl.querySelector('[data-role="focus-lock-pill"]');
    if (pill) {
      pill.classList.toggle("is-dirty", state.dirty);
      pill.classList.toggle("is-saved", !state.dirty);
      pill.innerHTML = `${studioSvgIcon("lock")} <span>${
        state.dirty ? "Focus Lock · Unsaved Changes" : "Focus Lock · Saved"
      }</span>`;
    }
    const saveBtn = state.takeoverEl.querySelector('[data-action="save-project"]');
    if (saveBtn) {
      saveBtn.disabled = Boolean(state.busyAction);
      saveBtn.textContent = state.busyAction === "save" ? "Saving..." : state.dirty ? "Save Project*" : "Save Project";
    }
    const saveExitBtn = state.takeoverEl.querySelector('[data-action="save-exit"]');
    if (saveExitBtn) {
      saveExitBtn.disabled = Boolean(state.busyAction);
      saveExitBtn.textContent = state.busyAction === "save_exit" ? "Saving..." : "Save & Exit";
    }
    const confirmBar = state.takeoverEl.querySelector('[data-role="close-confirm-bar"]');
    if (confirmBar) {
      confirmBar.hidden = !state.closeConfirmOpen;
    }
    const comfyBadge = state.takeoverEl.querySelector('[data-role="comfy-badge"]');
    if (comfyBadge) {
      const connected = Boolean(state.status.comfyui_connected);
      comfyBadge.classList.toggle("is-connected", connected);
      comfyBadge.textContent = connected
        ? "ComfyUI Connected"
        : "ComfyUI Offline (CPU Story Lite Ready)";
    }
  }

  function mergePresetsPayload(payload) {
    if (!payload || typeof payload !== "object") return;
    const rawProfiles = payload.vram_profiles || payload.profiles;
    if (rawProfiles) {
      const list = Array.isArray(rawProfiles)
        ? rawProfiles
        : Object.entries(rawProfiles).map(([name, val]) => ({ name, ...val }));
      for (const item of list) {
        const key = item?.name || item?.id;
        if (!key) continue;
        state.presets.profiles[key] = {
          ...(MAGO_PROFILES[key] || {}),
          ...item,
          name: key,
        };
      }
    }
    const rawWorkflows = payload.workflow_presets || payload.workflows;
    if (rawWorkflows) {
      const list = Array.isArray(rawWorkflows)
        ? rawWorkflows
        : Object.entries(rawWorkflows).map(([id, val]) => ({ id, ...val }));
      for (const item of list) {
        const id = item?.id || item?._meta?.id;
        if (!id) continue;
        const cloned = deepClone(item);
        delete cloned.id;
        state.presets.workflow_presets[id] = cloned;
      }
    }
  }

  function applyLoadedProject(rawProject) {
    const normalized = normalizeProject(rawProject, state.presets.workflow_presets);
    if (!normalized) return;
    state.project = normalized;
    state.workflowGraphText = JSON.stringify(normalized.workflow_graph || {}, null, 2);
    state.workflowGraphError = "";
    state.compiledResult = null;
    state.cliFlagsOverride = "";
    if (!state.transformState.shot_id && normalized.shots.length > 0) {
      state.transformState.shot_id = normalized.shots[0].id;
    }
    if (!normalized.comfy_url) {
      normalized.comfy_url = state.status.default_comfy_url || "http://127.0.0.1:8188";
    }
    upsertProjectInList(normalized);
  }

  function upsertProjectInList(proj) {
    if (!proj?.id) return;
    const idx = state.projects.findIndex((p) => p.id === proj.id);
    const summary = {
      id: proj.id,
      title: proj.title,
      format_kind: proj.format_kind,
    };
    if (idx >= 0) {
      state.projects[idx] = { ...state.projects[idx], ...summary };
    } else {
      state.projects.unshift(summary);
    }
  }

  function renderLoader(steps = {}) {
    if (!state.loaderEl) {
      const loader = document.createElement("div");
      loader.id = "fg-mago-loader";
      loader.className = "fg-mago-loader";
      loader.setAttribute("role", "dialog");
      loader.setAttribute("aria-modal", "true");
      loader.setAttribute("aria-label", "Loading Mago Video Studio");
      document.body.appendChild(loader);
      state.loaderEl = loader;
    }
    const statusText = (k, fallback) => escHtml(steps[k] || fallback);
    state.loaderEl.innerHTML = `
      <div class="fg-mago-loader-card">
        <div class="fg-mago-loader-brand">
          <span class="fg-mago-loader-icon">${studioSvgIcon("aperture")}</span>
          <div>
            <div class="fg-mago-loader-title">MAGO VIDEO STUDIO · FROGGER FORK</div>
            <div class="fg-mago-loader-sub">AGPL-3.0 · Long-Form AI Movie &amp; Series NLE on ComfyUI</div>
          </div>
        </div>
        <div class="fg-mago-loader-bar"><div class="fg-mago-loader-bar-fill"></div></div>
        <ul class="fg-mago-loader-steps">
          <li class="${steps.statusDone ? "is-done" : ""}">Hardware VRAM Tier · ${statusText("status", "Probing GPU & FFmpeg...")}</li>
          <li class="${steps.presetsDone ? "is-done" : ""}">Low-VRAM ComfyUI Compiler · ${statusText("presets", "Loading GGUF / BlockSwap / DisTorch...")}</li>
          <li class="${steps.projectsDone ? "is-done" : ""}">Project Vault · ${statusText("projects", "Mounting series & storyboard archive...")}</li>
        </ul>
      </div>
    `;
  }

  async function bootstrapData(requestedProjectId) {
    const steps = {};
    renderLoader(steps);

    const statusPromise = apiJson("/api/v1/mago/status")
      .then((data) => {
        const det = data.detected_profile || {};
        const hw = data.hardware || {};
        const profName = det.name || data.recommended_profile || "low_8gb";
        state.status = {
          ...state.status,
          ...data,
          recommended_profile: profName,
          vram_tier: profName,
          gpu_name: hw.gpu_name || data.gpu_name || "CPU",
          vram_gb: Number(hw.vram_gb ?? data.vram_gb ?? 0),
          default_comfy_url: data.default_comfy_url || data.comfyui_url || "http://127.0.0.1:8188",
          comfyui_connected: Boolean(data.comfy_probe?.connected ?? data.comfyui_connected),
        };
        steps.statusDone = true;
        steps.status = `${state.status.gpu_name} (${profName})`;
        renderLoader(steps);
      })
      .catch(() => {
        steps.statusDone = true;
        steps.status = "CPU Story Lite Ready";
        renderLoader(steps);
      });

    const presetsPromise = apiJson("/api/v1/mago/presets")
      .then((data) => {
        mergePresetsPayload(data);
        steps.presetsDone = true;
        steps.presets = "Profiles & Node Graphs Ready";
        renderLoader(steps);
      })
      .catch(() => {
        steps.presetsDone = true;
        steps.presets = "Built-in Low-VRAM Presets Ready";
        renderLoader(steps);
      });

    const projectsPromise = apiJson("/api/v1/mago/projects")
      .then((data) => {
        const list = Array.isArray(data) ? data : Array.isArray(data.projects) ? data.projects : [];
        state.projects = list;
        steps.projectsDone = true;
        steps.projects = `${list.length} Project${list.length === 1 ? "" : "s"} Loaded`;
        renderLoader(steps);
      })
      .catch(() => {
        state.projects = [];
        steps.projectsDone = true;
        steps.projects = "New Local Project Ready";
        renderLoader(steps);
      });

    await Promise.all([sleep(560), statusPromise, presetsPromise, projectsPromise]);
    if (state.abortedDuringLoad) return;

    const targetId = requestedProjectId || state.projects[0]?.id || "";
    if (targetId) {
      try {
        const detail = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(targetId)}`);
        applyLoadedProject(detail.project || detail);
        state.dirty = Boolean(detail.project?.dirty);
      } catch {
        state.project = makeBlankDraftProject(state.status.recommended_profile);
        state.dirty = false;
      }
    } else {
      state.project = makeBlankDraftProject(state.status.recommended_profile);
      state.dirty = false;
    }
  }

  function projectUpdatePayload() {
    const p = state.project;
    return {
      title: p.title || "Untitled Frogger Feature",
      format_kind: p.format_kind === "movie" ? "movie" : "series",
      premise: p.premise || "",
      visual_style: p.visual_style || "cinematic noir",
      vram_profile: p.vram_profile || "low_8gb",
      workflow_preset: p.workflow_preset || "wan22_lowvram_series",
      comfy_url: p.comfy_url || state.status.default_comfy_url || "http://127.0.0.1:8188",
      workflow_overrides: buildOptOverrides(p.vram_profile, p.low_vram_config),
    };
  }

  async function ensureServerProject() {
    if (state.project.id) return state.project.id;
    const res = await apiJson("/api/v1/mago/projects", {
      method: "POST",
      body: JSON.stringify(projectUpdatePayload()),
    });
    const created = res.project || res;
    applyLoadedProject(created);
    return state.project.id;
  }

  async function syncProjectEditsToServer() {
    const id = await ensureServerProject();
    const dirtyShots = (state.project.shots || []).filter((s) => s && s._dirty && s.id);
    for (const sh of dirtyShots) {
      try {
        await apiJson(`/api/v1/mago/projects/${encodeURIComponent(id)}/shots/${encodeURIComponent(sh.id)}`, {
          method: "PUT",
          body: JSON.stringify({
            prompt: sh.prompt,
            camera_motion: sh.camera_motion,
            duration_sec: sh.duration_sec,
            dialogue: sh.dialogue,
            title: sh.title,
          }),
        });
      } catch (err) {
        if (String(err?.message || "").includes("404") || String(err?.message || "").includes("not found")) {
          const created = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(id)}/shots`, {
            method: "POST",
            body: JSON.stringify({
              prompt: sh.prompt || "Storyboard shot",
              camera_motion: sh.camera_motion || "slow_push_in",
              duration_sec: sh.duration_sec || 2,
              dialogue: sh.dialogue || "",
              title: sh.title || "",
            }),
          });
          if (created?.shot?.id) sh.id = created.shot.id;
        } else {
          throw err;
        }
      }
      sh._dirty = false;
    }
    const res = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(projectUpdatePayload()),
    });
    if (res.project) {
      // Preserve local transient UI fields like render_logs and episode/shot counts
      const logs = state.project.render_logs;
      const epCount = state.project.episode_count;
      const scPerEp = state.project.scenes_per_episode;
      const shPerSc = state.project.shots_per_scene;
      applyLoadedProject(res.project);
      state.project.render_logs = logs;
      state.project.episode_count = epCount;
      state.project.scenes_per_episode = scPerEp;
      state.project.shots_per_scene = shPerSc;
    }
    return id;
  }

  async function saveProject({ mode = "save" } = {}) {
    if (state.busyAction) return false;
    state.busyAction = mode;
    syncHeaderState();
    try {
      const id = await syncProjectEditsToServer();
      const res = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(id)}/save`, {
        method: "POST",
      });
      if (res.project) {
        const logs = state.project.render_logs;
        const epCount = state.project.episode_count;
        const scPerEp = state.project.scenes_per_episode;
        const shPerSc = state.project.shots_per_scene;
        applyLoadedProject(res.project);
        state.project.render_logs = logs;
        state.project.episode_count = epCount;
        state.project.scenes_per_episode = scPerEp;
        state.project.shots_per_scene = shPerSc;
      } else {
        upsertProjectInList(state.project);
      }
      state.dirty = false;
      state.closeConfirmOpen = false;
      emitToast(`Saved "${state.project.title}"`, "success");
      return true;
    } catch (err) {
      emitToast(`Save failed: ${err.message}`, "error");
      return false;
    } finally {
      state.busyAction = "";
      if (state.isOpen) {
        renderHeaderProjectControls();
        syncHeaderState();
      }
    }
  }

  async function createNewProjectFromForm(formEl) {
    const fd = new FormData(formEl);
    const title = String(fd.get("title") || "").trim() || "Untitled AI Production";
    const formatKind = fd.get("format_kind") === "movie" ? "movie" : "series";
    const episodeCount = formatKind === "series" ? Math.max(1, Number(fd.get("episode_count") || 2)) : 1;
    const premise = String(fd.get("premise") || "").trim();
    const prof = state.status.recommended_profile || "low_8gb";

    state.busyAction = "new_project";
    renderStudio();
    try {
      const res = await apiJson("/api/v1/mago/projects", {
        method: "POST",
        body: JSON.stringify({
          title,
          format_kind: formatKind,
          premise,
          visual_style: state.project.visual_style,
          vram_profile: prof,
          workflow_preset: prof === "cpu_story_lite" ? "cpu_story_lite" : "wan22_lowvram_series",
          comfy_url: state.status.default_comfy_url,
        }),
      });
      applyLoadedProject(res.project || res);
      state.project.episode_count = episodeCount;
      state.dirty = false;
      state.newProjectOpen = false;
      state.activeView = "director";
      emitToast(`Created ${formatKind === "series" ? "Series" : "Movie"}: ${state.project.title}`, "success");
    } catch (err) {
      emitToast(`Could not create project: ${err.message}`, "error");
    } finally {
      state.busyAction = "";
      renderStudio();
    }
  }

  async function switchProject(projectId) {
    if (!projectId || projectId === state.project.id) return;
    if (state.dirty) {
      const saved = await saveProject({ mode: "save" });
      if (!saved) return;
    }
    state.busyAction = "switch";
    renderStudio();
    try {
      const res = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(projectId)}`);
      applyLoadedProject(res.project || res);
      state.dirty = Boolean(res.project?.dirty);
      emitToast(`Loaded "${state.project.title}"`, "info");
    } catch (err) {
      emitToast(`Failed to load project: ${err.message}`, "error");
    } finally {
      state.busyAction = "";
      renderStudio();
    }
  }

  async function probeComfyUI() {
    const urlInput = state.takeoverEl?.querySelector('[data-field="comfy_url"]');
    const url = String(urlInput?.value || state.project.comfy_url || state.status.default_comfy_url || "http://127.0.0.1:8188").trim();
    state.project.comfy_url = url;
    state.status.default_comfy_url = url;
    state.busyAction = "probe";
    syncHeaderState();
    try {
      const res = await apiJson("/api/v1/mago/comfy/probe", {
        method: "POST",
        body: JSON.stringify({ comfy_url: url }),
      });
      state.status.comfyui_connected = Boolean(res.connected ?? res.comfyui_connected ?? res.ok);
      emitToast(
        state.status.comfyui_connected ? `ComfyUI connected at ${url}` : "ComfyUI offline · CPU Story Lite Ready",
        state.status.comfyui_connected ? "success" : "info"
      );
    } catch (err) {
      state.status.comfyui_connected = false;
      emitToast(`ComfyUI probe failed (${err.message}) · CPU Story Lite Ready`, "info");
    } finally {
      state.busyAction = "";
      syncHeaderState();
    }
  }

  async function addCharacterFromForm(formEl) {
    const fd = new FormData(formEl);
    const name = String(fd.get("name") || "").trim();
    if (!name) {
      emitToast("Character name is required", "error");
      return;
    }
    const character = {
      name,
      role: String(fd.get("role") || "lead").trim() || "lead",
      seed: Math.max(1, Number(fd.get("seed") || Math.floor(10000 + Math.random() * 89999))),
      appearance: String(fd.get("appearance") || "").trim(),
    };

    state.busyAction = "add_character";
    renderMainView();
    try {
      const id = await ensureServerProject();
      const res = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(id)}/characters`, {
        method: "POST",
        body: JSON.stringify(character),
      });
      if (res.project) {
        applyLoadedProject(res.project);
      } else {
        state.project.characters.push({ id: res.character?.id || `char_${Date.now()}`, ...character });
      }
      markDirty(true);
      emitToast(`Locked character "${character.name}" (seed ${character.seed})`, "success");
    } catch (err) {
      emitToast(`Add character failed: ${err.message}`, "error");
    } finally {
      state.busyAction = "";
      renderMainView();
    }
  }

  async function runDirectorSwarm() {
    state.busyAction = "director_swarm";
    renderMainView();
    try {
      const id = await syncProjectEditsToServer();
      const res = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(id)}/director-swarm`, {
        method: "POST",
        body: JSON.stringify({
          premise: state.project.premise,
          format_kind: state.project.format_kind,
          episode_count: state.project.format_kind === "series" ? state.project.episode_count : 1,
          scenes_per_episode: state.project.scenes_per_episode,
          shots_per_scene: state.project.shots_per_scene,
          replace_existing: true,
        }),
      });
      if (res.project) {
        applyLoadedProject(res.project);
      }
      if (state.project.shots.length > 0 && !state.transformState.shot_id) {
        state.transformState.shot_id = state.project.shots[0].id;
      }
      markDirty(true);
      emitToast(`Director Swarm generated ${state.project.shots.length} continuity-linked shots`, "success");
    } catch (err) {
      emitToast(`Swarm Director failed: ${err.message}`, "error");
    } finally {
      state.busyAction = "";
      renderMainView();
    }
  }

  function parseWorkflowGraphText() {
    try {
      const parsed = JSON.parse(state.workflowGraphText || "{}");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("Workflow graph must be a JSON object keyed by ComfyUI node IDs");
      }
      state.workflowGraphError = "";
      state.project.workflow_graph = parsed;
      return parsed;
    } catch (err) {
      state.workflowGraphError = err.message;
      return null;
    }
  }

  async function forkAndApplyWorkflow() {
    const graph = parseWorkflowGraphText();
    if (!graph) {
      renderMainView();
      return;
    }
    state.busyAction = "fork_workflow";
    renderMainView();
    try {
      const id = await syncProjectEditsToServer();
      const forkName = String(state.project.fork_name || `${state.project.workflow_preset}_fork`).trim();
      const basePreset = state.presets.workflow_presets[state.project.workflow_preset]
        ? state.project.workflow_preset
        : "wan22_lowvram_series";
      const res = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(id)}/workflows/fork`, {
        method: "POST",
        body: JSON.stringify({
          fork_name: forkName,
          base_preset: basePreset,
          workflow: graph,
        }),
      });
      const appliedName = res.fork_name || forkName;
      if (res.project) {
        applyLoadedProject(res.project);
        state.project.workflow_preset = appliedName;
        state.project.fork_name = appliedName;
      }
      state.compiledResult = { fork_name: appliedName, workflow: res.workflow || graph };
      markDirty(true);
      emitToast(`Forked workflow "${appliedName}"`, "success");
    } catch (err) {
      emitToast(`Fork workflow failed: ${err.message}`, "error");
    } finally {
      state.busyAction = "";
      renderMainView();
    }
  }

  async function compileAndInspectWorkflow() {
    const graph = parseWorkflowGraphText();
    if (!graph) {
      renderMainView();
      return;
    }
    state.busyAction = "compile_workflow";
    renderMainView();
    try {
      const id = await syncProjectEditsToServer();
      const res = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(id)}/compile-workflow`, {
        method: "POST",
        body: JSON.stringify({
          workflow_preset: state.project.workflow_preset,
          workflow: graph,
          shot_id: state.project.shots[0]?.id || null,
          opt_overrides: buildOptOverrides(state.project.vram_profile, state.project.low_vram_config),
        }),
      });
      state.compiledResult = res;
      if (res.profile?.cli_command) {
        state.cliFlagsOverride = String(res.profile.cli_command);
      }
      emitToast("ComfyUI graph compiled cleanly", "success");
    } catch (err) {
      emitToast(`Compile failed: ${err.message}`, "error");
    } finally {
      state.busyAction = "";
      renderMainView();
    }
  }

  async function addShotFromForm(formEl) {
    const fd = new FormData(formEl);
    const nextNum = state.project.shots.length + 1;
    const epIdx = Math.max(0, Number(fd.get("episode") || 1) - 1);
    const epId = state.project.episodes[epIdx]?.id || null;
    const prevShotId = state.project.shots[state.project.shots.length - 1]?.id || "";
    const shotPayload = {
      prompt: String(fd.get("prompt") || "").trim() || `Shot ${nextNum}: cinematic establishing frame`,
      episode_id: epId,
      scene_number: Math.max(1, Number(fd.get("scene_number") || 1)),
      shot_number: Math.max(1, Number(fd.get("shot_number") || nextNum)),
      camera_motion: String(fd.get("camera_motion") || "slow_push_in").trim(),
      duration_sec: Math.max(0.5, Number(fd.get("duration_sec") || 2)),
      continuity_from_shot_id: prevShotId,
    };

    state.busyAction = "add_shot";
    renderMainView();
    try {
      const id = await ensureServerProject();
      const res = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(id)}/shots`, {
        method: "POST",
        body: JSON.stringify(shotPayload),
      });
      if (res.project) {
        applyLoadedProject(res.project);
      }
      state.addShotOpen = false;
      markDirty(true);
      emitToast("Added storyboard shot", "success");
    } catch (err) {
      emitToast(`Add shot failed: ${err.message}`, "error");
    } finally {
      state.busyAction = "";
      renderMainView();
    }
  }

  async function runSwarmRender() {
    if (!state.project.shots.length) {
      emitToast("Add at least 1 shot or run Swarm Director Breakdown first", "error");
      return;
    }
    state.busyAction = "render";
    const logs = [
      `[${new Date().toLocaleTimeString()}] Starting Mega-Swarm Render (${state.project.render_mode}) · ${state.project.shots.length} shots...`,
    ];
    state.project.render_logs = logs;
    renderMainView();
    try {
      const id = await syncProjectEditsToServer();
      const res = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(id)}/render`, {
        method: "POST",
        body: JSON.stringify({
          render_mode: state.project.render_mode || "auto",
          opt_overrides: buildOptOverrides(state.project.vram_profile, state.project.low_vram_config),
        }),
      });
      if (res.master_cut_url) {
        state.project.master_cut_url = String(res.master_cut_url);
      }
      if (Array.isArray(res.rendered_shots)) {
        for (const out of res.rendered_shots) {
          const target = state.project.shots.find((s) => s.id === out.shot_id);
          if (target) {
            if (out.last_frame_url) target.preview_url = out.last_frame_url;
            if (out.clip_url) target.clip_url = out.clip_url;
            target.status = "rendered";
          }
        }
      }
      logs.push(
        `[${new Date().toLocaleTimeString()}] Engine=${res.engine || state.project.render_mode} · Clips=${res.clip_count ?? state.project.shots.length} · Purges=${res.inter_shot_purges ?? 0}`
      );
      if (res.master_cut_url) {
        logs.push(`[${new Date().toLocaleTimeString()}] Master Cut assembled -> ${res.master_cut_url}`);
      }
      state.project.render_logs = logs;
      state.renderCacheBust = Date.now();
      state.dirty = false;
      syncHeaderState();
      emitToast("Swarm Render finished · master_cut.mp4 ready", "success");
    } catch (err) {
      state.project.render_logs = [...logs, `[ERROR] ${err.message}`];
      emitToast(`Render failed: ${err.message}`, "error");
    } finally {
      state.busyAction = "";
      renderMainView();
    }
  }

  async function runTransformV2V() {
    const t = state.transformState;
    if (!t.shot_id && state.project.shots.length > 0) {
      t.shot_id = state.project.shots[0].id;
    }
    if (!t.shot_id) {
      emitToast("Select or create a shot before running Mago Transform", "error");
      return;
    }
    if (!String(t.prompt || "").trim()) {
      emitToast("Enter a relight or restyle prompt for Mago Transform", "error");
      return;
    }
    state.busyAction = "transform";
    t.status_text = "Running Mago V2V Transform...";
    renderMainView();
    try {
      const id = await ensureServerProject();
      const res = await apiJson(`/api/v1/mago/projects/${encodeURIComponent(id)}/transform`, {
        method: "POST",
        body: JSON.stringify({
          shot_id: t.shot_id,
          prompt: t.prompt,
          start_frame: Math.max(0, Number(t.start_frame || 0)),
          end_frame: Math.max(1, Number(t.end_frame || 48)),
          strength: Number(t.strength ?? 0.65),
          mode: t.mode,
        }),
      });
      t.output_url = String(res.clip_url || res.output_url || res.last_frame_url || "");
      t.status_text = `Completed (${res.engine || t.mode}) · frames ${res.start_frame}–${res.end_frame}`;
      if (t.output_url) {
        const target = state.project.shots.find((s) => s.id === t.shot_id);
        if (target) {
          target.clip_url = t.output_url;
          if (res.last_frame_url) target.preview_url = res.last_frame_url;
          target.status = "transformed";
          markDirty(true);
        }
      }
      state.renderCacheBust = Date.now();
      emitToast("Mago Transform V2V completed", "success");
    } catch (err) {
      t.status_text = `Error: ${err.message}`;
      emitToast(`Transform failed: ${err.message}`, "error");
    } finally {
      state.busyAction = "";
      renderMainView();
    }
  }

  function renderHeaderProjectControls() {
    if (!state.takeoverEl) return;
    const select = state.takeoverEl.querySelector('[data-role="project-select"]');
    if (!select) return;
    const items = [...state.projects];
    if (state.project.id && !items.some((p) => p.id === state.project.id)) {
      items.unshift({ id: state.project.id, title: state.project.title, format_kind: state.project.format_kind });
    }
    const optionsHtml = items.length
      ? items
          .map(
            (p) =>
              `<option value="${escHtml(p.id)}" ${p.id === state.project.id ? "selected" : ""}>${escHtml(
                p.title || p.id
              )} (${p.format_kind === "movie" ? "Movie" : "Series"})</option>`
          )
          .join("")
      : `<option value="">Draft · ${escHtml(state.project.title)}</option>`;
    select.innerHTML = optionsHtml;
  }

  function renderDirectorView(container) {
    const p = state.project;
    const totalExpectedShots =
      (p.format_kind === "series" ? p.episode_count : 1) * p.scenes_per_episode * p.shots_per_scene;

    container.innerHTML = `
      <div class="fg-mago-view-head">
        <div>
          <h2 class="fg-mago-h2">Director &amp; Series Bible</h2>
          <p class="fg-mago-sub">Architect long-form movies or multi-episode TV series with character seed locks and Swarm Director continuity breakdowns.</p>
        </div>
        <div class="fg-mago-actions">
          <button type="button" class="fg-mago-btn fg-mago-btn-primary" data-action="director-swarm" ${
            state.busyAction ? "disabled" : ""
          }>
            ${state.busyAction === "director_swarm" ? "Breaking Down..." : "Swarm Director Breakdown"}
          </button>
        </div>
      </div>

      <div class="fg-mago-grid-2">
        <section class="fg-mago-card">
          <div class="fg-mago-card-title">Production Blueprint</div>
          <div class="fg-mago-form-grid">
            <label class="fg-mago-field fg-mago-span-2">
              <span>Project Title</span>
              <input class="fg-mago-input" type="text" data-project-field="title" value="${escHtml(p.title)}" />
            </label>
            <label class="fg-mago-field">
              <span>Format</span>
              <select class="fg-mago-select" data-project-field="format_kind">
                <option value="movie" ${p.format_kind === "movie" ? "selected" : ""}>Feature Movie</option>
                <option value="series" ${p.format_kind === "series" ? "selected" : ""}>TV Series</option>
              </select>
            </label>
            <label class="fg-mago-field">
              <span>Episodes</span>
              <input class="fg-mago-input" type="number" min="1" max="12" data-project-field="episode_count" value="${escHtml(
                p.format_kind === "series" ? p.episode_count : 1
              )}" ${p.format_kind === "movie" ? "disabled" : ""} />
            </label>
            <label class="fg-mago-field">
              <span>Scenes / Episode</span>
              <input class="fg-mago-input" type="number" min="1" max="8" data-project-field="scenes_per_episode" value="${escHtml(
                p.scenes_per_episode
              )}" />
            </label>
            <label class="fg-mago-field">
              <span>Shots / Scene</span>
              <input class="fg-mago-input" type="number" min="1" max="8" data-project-field="shots_per_scene" value="${escHtml(
                p.shots_per_scene
              )}" />
            </label>
            <label class="fg-mago-field fg-mago-span-2">
              <span>Premise &amp; Story Arc</span>
              <textarea class="fg-mago-textarea" rows="4" data-project-field="premise" placeholder="Logline, central conflict, episode arcs...">${escHtml(
                p.premise
              )}</textarea>
            </label>
            <label class="fg-mago-field fg-mago-span-2">
              <span>Visual Style Bible</span>
              <textarea class="fg-mago-textarea" rows="3" data-project-field="visual_style" placeholder="Camera stocks, color palette, lens language, lighting rules...">${escHtml(
                p.visual_style
              )}</textarea>
            </label>
          </div>
          <div class="fg-mago-stat-strip">
            <span>Planned Target: <strong>${totalExpectedShots}</strong> shots</span>
            <span>Generated Storyboard: <strong>${p.shots.length}</strong> shots</span>
            <button type="button" class="fg-mago-link-btn" data-nav-jump="timeline">Open Timeline &rarr;</button>
          </div>
        </section>

        <section class="fg-mago-card">
          <div class="fg-mago-card-title">Cast &amp; Character Seed Vault (${p.characters.length})</div>
          <form class="fg-mago-form-grid" data-form="add-character">
            <label class="fg-mago-field">
              <span>Character Name</span>
              <input class="fg-mago-input" name="name" type="text" placeholder="e.g. Elena Vance" required />
            </label>
            <label class="fg-mago-field">
              <span>Role</span>
              <input class="fg-mago-input" name="role" type="text" value="lead" placeholder="lead / antagonist" />
            </label>
            <label class="fg-mago-field">
              <span>Consistent Seed Lock</span>
              <div class="fg-mago-inline-input">
                <input class="fg-mago-input" name="seed" type="number" min="1" value="${Math.floor(
                  10000 + Math.random() * 89999
                )}" data-role="char-seed-input" />
                <button type="button" class="fg-mago-btn fg-mago-btn-ghost" data-action="randomize-seed">Rand</button>
              </div>
            </label>
            <label class="fg-mago-field fg-mago-span-2">
              <span>Appearance Prompt</span>
              <textarea class="fg-mago-textarea" name="appearance" rows="2" placeholder="Exact wardrobe, facial structure, hair, lighting anchor..."></textarea>
            </label>
            <div class="fg-mago-span-2">
              <button type="submit" class="fg-mago-btn" ${state.busyAction ? "disabled" : ""}>+ Lock Character to Vault</button>
            </div>
          </form>

          <div class="fg-mago-list">
            ${
              p.characters.length
                ? p.characters
                    .map(
                      (c) => `
                  <div class="fg-mago-list-card">
                    <div class="fg-mago-list-card-head">
                      <strong>${escHtml(c.name)}</strong>
                      <span class="fg-mago-chip">Seed ${escHtml(c.seed)}</span>
                      <span class="fg-mago-chip fg-mago-chip-muted">${escHtml(c.role)}</span>
                    </div>
                    <div class="fg-mago-list-card-body">${escHtml(c.appearance || "No appearance prompt set")}</div>
                  </div>`
                    )
                    .join("")
                : `<div class="fg-mago-empty">No cast locked yet. Add characters with fixed seeds to preserve identity across shots.</div>`
            }
          </div>
        </section>
      </div>
    `;
  }

  function renderWorkflowsView(container) {
    const p = state.project;
    const cfg = p.low_vram_config;
    const profiles = Object.values(state.presets.profiles || MAGO_PROFILES);
    const workflowEntries = [
      ...Object.entries(state.presets.workflow_presets || WORKFLOW_PRESET_DEFAULTS).map(([id, wf]) => ({
        id,
        label: wf._meta?.name || id,
        description: wf._meta?.description || "",
      })),
      ...Object.entries(p.forked_workflows || {}).map(([id, wf]) => ({
        id,
        label: `${id} (Forked)`,
        description: wf._meta?.description || "Custom forked project graph",
      })),
    ];
    const activeWf =
      (p.forked_workflows && p.forked_workflows[p.workflow_preset]) ||
      (state.presets.workflow_presets && state.presets.workflow_presets[p.workflow_preset]) ||
      WORKFLOW_PRESET_DEFAULTS.wan22_lowvram_series;
    const cliFlags = state.cliFlagsOverride || buildComfyCliFlags(p.vram_profile, cfg);

    container.innerHTML = `
      <div class="fg-mago-view-head">
        <div>
          <h2 class="fg-mago-h2">Low-VRAM Engine &amp; ComfyUI Node Graphs</h2>
          <p class="fg-mago-sub">Tune GGUF quantization, BlockSwap, DisTorch virtual VRAM, TeaCache, Lightx2v distillation, Tiled VAE, and inter-shot /free purge.</p>
        </div>
        <div class="fg-mago-actions">
          <button type="button" class="fg-mago-btn" data-action="compile-workflow" ${state.busyAction ? "disabled" : ""}>
            ${state.busyAction === "compile_workflow" ? "Compiling..." : "Compile & Inspect Graph"}
          </button>
          <button type="button" class="fg-mago-btn fg-mago-btn-primary" data-action="fork-workflow" ${
            state.busyAction ? "disabled" : ""
          }>
            ${state.busyAction === "fork_workflow" ? "Forking..." : "Fork & Apply Workflow"}
          </button>
        </div>
      </div>

      <div class="fg-mago-grid-2">
        <section class="fg-mago-card">
          <div class="fg-mago-card-title">Hardware VRAM Profile &amp; Memory Tuning</div>
          <label class="fg-mago-field">
            <span>VRAM Profile</span>
            <select class="fg-mago-select" data-role="profile-select">
              ${profiles
                .map((prof) => {
                  const profId = prof.name || prof.id;
                  return `<option value="${escHtml(profId)}" ${p.vram_profile === profId ? "selected" : ""}>${escHtml(
                    prof.label || profId
                  )}</option>`;
                })
                .join("")}
            </select>
          </label>
          <div class="fg-mago-hint">${escHtml((state.presets.profiles[p.vram_profile] || {}).notes || "")}</div>

          <div class="fg-mago-tuning-list">
            <div class="fg-mago-tuning-row">
              <span>GGUF Quantization</span>
              <select class="fg-mago-select fg-mago-select-sm" data-vram-field="gguf_quant">
                ${GGUF_QUANTS.map(
                  (q) => `<option value="${q}" ${cfg.gguf_quant === q ? "selected" : ""}>${q}</option>`
                ).join("")}
              </select>
            </div>

            <div class="fg-mago-tuning-row">
              <label class="fg-mago-check">
                <input type="checkbox" data-vram-check="block_swap_enabled" ${cfg.block_swap_enabled ? "checked" : ""} />
                <span>BlockSwap (blocks_to_swap)</span>
              </label>
              <div class="fg-mago-slider-wrap">
                <input type="range" min="0" max="40" step="1" data-vram-range="blocks_to_swap" value="${escHtml(
                  cfg.blocks_to_swap
                )}" ${cfg.block_swap_enabled ? "" : "disabled"} />
                <span class="fg-mago-mono-val" data-vram-readout="blocks_to_swap">${escHtml(cfg.blocks_to_swap)}</span>
              </div>
            </div>

            <div class="fg-mago-tuning-row">
              <label class="fg-mago-check">
                <input type="checkbox" data-vram-check="distorch_enabled" ${cfg.distorch_enabled ? "checked" : ""} />
                <span>DisTorch Virtual VRAM (GB)</span>
              </label>
              <div class="fg-mago-slider-wrap">
                <input type="range" min="0" max="24" step="0.5" data-vram-range="virtual_vram_gb" value="${escHtml(
                  cfg.virtual_vram_gb
                )}" ${cfg.distorch_enabled ? "" : "disabled"} />
                <span class="fg-mago-mono-val" data-vram-readout="virtual_vram_gb">${escHtml(cfg.virtual_vram_gb)}G</span>
              </div>
            </div>

            <div class="fg-mago-tuning-row">
              <label class="fg-mago-check">
                <input type="checkbox" data-vram-check="teacache_enabled" ${cfg.teacache_enabled ? "checked" : ""} />
                <span>TeaCache Threshold</span>
              </label>
              <div class="fg-mago-slider-wrap">
                <input type="range" min="0" max="0.6" step="0.05" data-vram-range="teacache_thresh" value="${escHtml(
                  cfg.teacache_thresh
                )}" ${cfg.teacache_enabled ? "" : "disabled"} />
                <span class="fg-mago-mono-val" data-vram-readout="teacache_thresh">${escHtml(cfg.teacache_thresh)}</span>
              </div>
            </div>

            <div class="fg-mago-tuning-row">
              <span>Lightx2v Step Distillation</span>
              <div class="fg-mago-slider-wrap">
                <input type="range" min="1" max="30" step="1" data-vram-range="lightx2v_steps" value="${escHtml(
                  cfg.lightx2v_steps
                )}" />
                <span class="fg-mago-mono-val" data-vram-readout="lightx2v_steps">${escHtml(cfg.lightx2v_steps)} st</span>
              </div>
            </div>

            <div class="fg-mago-tuning-row">
              <span>Tiled VAE Size</span>
              <select class="fg-mago-select fg-mago-select-sm" data-vram-field="tiled_vae_size">
                ${TILED_VAE_SIZES.map(
                  (sz) =>
                    `<option value="${sz}" ${Number(cfg.tiled_vae_size) === sz ? "selected" : ""}>${
                      sz === 0 ? "Off (CPU)" : `${sz} px`
                    }</option>`
                ).join("")}
              </select>
            </div>

            <div class="fg-mago-tuning-row">
              <label class="fg-mago-check">
                <input type="checkbox" data-vram-check="inter_shot_purge" ${cfg.inter_shot_purge ? "checked" : ""} />
                <span>Inter-Shot VRAM Purge (POST /free)</span>
              </label>
              <span class="fg-mago-chip">${cfg.inter_shot_purge ? "Enabled" : "Off"}</span>
            </div>
          </div>

          <div class="fg-mago-cli-box">
            <div class="fg-mago-cli-head">
              <span>Generated ComfyUI CLI Flags</span>
              <button type="button" class="fg-mago-btn fg-mago-btn-ghost" data-action="copy-cli">Copy Flags</button>
            </div>
            <pre class="fg-mago-code" data-role="cli-flags-box">${escHtml(cliFlags)}</pre>
          </div>
        </section>

        <section class="fg-mago-card">
          <div class="fg-mago-card-title">Workflow Preset Forker &amp; Node Graph JSON</div>
          <div class="fg-mago-form-grid">
            <label class="fg-mago-field">
              <span>Workflow Preset</span>
              <select class="fg-mago-select" data-role="workflow-preset-select">
                ${workflowEntries
                  .map(
                    (wf) =>
                      `<option value="${escHtml(wf.id)}" ${p.workflow_preset === wf.id ? "selected" : ""}>${escHtml(
                        wf.label
                      )}</option>`
                  )
                  .join("")}
              </select>
            </label>
            <label class="fg-mago-field">
              <span>Fork Target Name</span>
              <input class="fg-mago-input" type="text" data-project-field="fork_name" value="${escHtml(p.fork_name)}" />
            </label>
          </div>
          <div class="fg-mago-hint">${escHtml(activeWf._meta?.description || "")}</div>

          <label class="fg-mago-field">
            <span>Editable ComfyUI Node Graph JSON</span>
            <textarea class="fg-mago-textarea fg-mago-code-area" rows="13" data-role="workflow-json">${escHtml(
              state.workflowGraphText
            )}</textarea>
          </label>
          ${
            state.workflowGraphError
              ? `<div class="fg-mago-error">${escHtml(state.workflowGraphError)}</div>`
              : ""
          }

          <div class="fg-mago-inspector">
            <div class="fg-mago-card-title">Compiled Graph Inspector</div>
            ${
              state.compiledResult
                ? `<pre class="fg-mago-code">${escHtml(JSON.stringify(state.compiledResult, null, 2))}</pre>`
                : `<div class="fg-mago-empty">Click "Compile &amp; Inspect Graph" to verify node graph patches and VRAM budget.</div>`
            }
          </div>
        </section>
      </div>
    `;
  }

  function renderTimelineView(container) {
    const p = state.project;
    const logsText = p.render_logs.length ? p.render_logs.join("\n") : "Idle · Ready to render storyboard or full master_cut.mp4.";
    const bust = state.renderCacheBust ? `?t=${state.renderCacheBust}` : "";
    const masterSrc = p.master_cut_url
      ? `${p.master_cut_url}${p.master_cut_url.includes("?") ? "&" : "?"}t=${state.renderCacheBust || 1}`
      : "";

    container.innerHTML = `
      <div class="fg-mago-view-head">
        <div>
          <h2 class="fg-mago-h2">Timeline &amp; Mega-Swarm Render</h2>
          <p class="fg-mago-sub">Edit sequential continuity shots, render via ComfyUI or offline CPU Story Lite, and review the assembled master cut.</p>
        </div>
        <div class="fg-mago-actions">
          <select class="fg-mago-select" data-project-field="render_mode" aria-label="Render Mode">
            <option value="auto" ${p.render_mode === "auto" ? "selected" : ""}>Render Mode: Auto</option>
            <option value="cpu_story_lite" ${p.render_mode === "cpu_story_lite" ? "selected" : ""}>CPU Story Lite (Offline)</option>
            <option value="comfyui" ${p.render_mode === "comfyui" ? "selected" : ""}>ComfyUI GPU Graph</option>
          </select>
          <button type="button" class="fg-mago-btn" data-action="toggle-add-shot" ${state.busyAction ? "disabled" : ""}>+ Add Shot</button>
          <button type="button" class="fg-mago-btn fg-mago-btn-primary" data-action="swarm-render" ${
            state.busyAction ? "disabled" : ""
          }>
            ${state.busyAction === "render" ? "Rendering Cut..." : "Swarm Render Full Cut"}
          </button>
        </div>
      </div>

      ${
        state.addShotOpen
          ? `
        <form class="fg-mago-card fg-mago-inline-panel" data-form="add-shot">
          <div class="fg-mago-card-title">Add Continuity Shot</div>
          <div class="fg-mago-form-grid">
            <label class="fg-mago-field">
              <span>Episode</span>
              <input class="fg-mago-input" name="episode" type="number" min="1" value="1" />
            </label>
            <label class="fg-mago-field">
              <span>Scene</span>
              <input class="fg-mago-input" name="scene_number" type="number" min="1" value="1" />
            </label>
            <label class="fg-mago-field">
              <span>Shot #</span>
              <input class="fg-mago-input" name="shot_number" type="number" min="1" value="${p.shots.length + 1}" />
            </label>
            <label class="fg-mago-field">
              <span>Duration (sec)</span>
              <input class="fg-mago-input" name="duration_sec" type="number" min="0.5" max="30" step="0.5" value="2" />
            </label>
            <label class="fg-mago-field fg-mago-span-2">
              <span>Camera Motion</span>
              <input class="fg-mago-input" name="camera_motion" type="text" value="slow_push_in" />
            </label>
            <label class="fg-mago-field fg-mago-span-2">
              <span>Shot Prompt</span>
              <textarea class="fg-mago-textarea" name="prompt" rows="2" placeholder="Describe action, framing, subject continuity..." required></textarea>
            </label>
            <div class="fg-mago-span-2 fg-mago-actions">
              <button type="submit" class="fg-mago-btn fg-mago-btn-primary">Append Shot</button>
              <button type="button" class="fg-mago-btn fg-mago-btn-ghost" data-action="toggle-add-shot">Cancel</button>
            </div>
          </div>
        </form>`
          : ""
      }

      <div class="fg-mago-timeline-layout">
        <div class="fg-mago-shots-col">
          ${
            p.shots.length
              ? p.shots
                  .map(
                    (s, idx) => `
                <article class="fg-mago-shot-card" data-shot-id="${escHtml(s.id)}">
                  <div class="fg-mago-shot-head">
                    <div class="fg-mago-shot-badges">
                      <span class="fg-mago-chip fg-mago-chip-accent">E${String(s.episode).padStart(2, "0")} · S${String(
                        s.scene_number
                      ).padStart(2, "0")} · SH${String(s.shot_number).padStart(2, "0")}</span>
                      ${
                        s.continuity_from_prev || idx > 0
                          ? `<span class="fg-mago-chip">&larr; Prev Last Frame</span>`
                          : `<span class="fg-mago-chip fg-mago-chip-muted">Anchor Shot</span>`
                      }
                      <span class="fg-mago-chip fg-mago-chip-muted">${escHtml(s.status)}</span>
                    </div>
                    <button type="button" class="fg-mago-link-btn" data-transform-shot="${escHtml(s.id)}">Transform V2V &rarr;</button>
                  </div>

                  <div class="fg-mago-shot-body">
                    <div class="fg-mago-shot-fields">
                      <label class="fg-mago-field">
                        <span>Prompt</span>
                        <textarea class="fg-mago-textarea" rows="2" data-shot-field="prompt" data-shot-id="${escHtml(
                          s.id
                        )}">${escHtml(s.prompt)}</textarea>
                      </label>
                      <div class="fg-mago-shot-meta-row">
                        <label class="fg-mago-field">
                          <span>Camera Motion</span>
                          <input class="fg-mago-input" type="text" data-shot-field="camera_motion" data-shot-id="${escHtml(
                            s.id
                          )}" value="${escHtml(s.camera_motion)}" />
                        </label>
                        <label class="fg-mago-field fg-mago-field-narrow">
                          <span>Sec</span>
                          <input class="fg-mago-input" type="number" min="0.5" max="30" step="0.5" data-shot-field="duration_sec" data-shot-id="${escHtml(
                            s.id
                          )}" value="${escHtml(s.duration_sec)}" />
                        </label>
                      </div>
                    </div>
                    ${
                      s.clip_url || s.preview_url
                        ? `<div class="fg-mago-shot-media">
                            ${
                              s.clip_url && !/\.(png|jpe?g|webp|gif)(\?.*)?$/i.test(s.clip_url)
                                ? `<video class="fg-mago-shot-video" controls preload="metadata" src="${escHtml(
                                    s.clip_url + bust
                                  )}"></video>`
                                : `<img class="fg-mago-shot-thumb" src="${escHtml(
                                    (s.clip_url || s.preview_url) + bust
                                  )}" alt="Shot preview" />`
                            }
                           </div>`
                        : ""
                    }
                  </div>
                </article>`
                  )
                  .join("")
              : `<div class="fg-mago-card fg-mago-empty">No shots yet. Run <strong>Swarm Director Breakdown</strong> in View 01 or click <strong>+ Add Shot</strong>.</div>`
          }
        </div>

        <aside class="fg-mago-theater-col">
          <div class="fg-mago-card">
            <div class="fg-mago-card-title">Master Cut Theater (master_cut.mp4)</div>
            ${
              masterSrc
                ? `<video class="fg-mago-theater-video" controls playsinline preload="metadata" src="${escHtml(
                    masterSrc
                  )}"></video>
                   <div class="fg-mago-theater-foot">
                     <span>Source: <code>${escHtml(p.master_cut_url)}</code></span>
                     <a class="fg-mago-link-btn" href="${escHtml(masterSrc)}" target="_blank" rel="noopener">Open MP4</a>
                   </div>`
                : `<div class="fg-mago-theater-placeholder">
                    ${studioSvgIcon("film")}
                    <div>No master cut rendered yet. Click <strong>Swarm Render Full Cut</strong> to assemble all shots.</div>
                  </div>`
            }
          </div>

          <div class="fg-mago-card">
            <div class="fg-mago-card-title">Swarm Render Progress Log</div>
            <pre class="fg-mago-code fg-mago-log-box">${escHtml(logsText)}</pre>
          </div>
        </aside>
      </div>
    `;
  }

  function renderTransformView(container) {
    const p = state.project;
    const t = state.transformState;
    if (!t.shot_id && p.shots.length > 0) {
      t.shot_id = p.shots[0].id;
    }
    const isImage = /\.(png|jpe?g|webp|gif)(\?.*)?$/i.test(t.output_url || "");
    const previewSrc = t.output_url
      ? `${t.output_url}${t.output_url.includes("?") ? "&" : "?"}t=${state.renderCacheBust || 1}`
      : "";

    container.innerHTML = `
      <div class="fg-mago-view-head">
        <div>
          <h2 class="fg-mago-h2">Mago Transform V2V</h2>
          <p class="fg-mago-sub">Selective frame-range video-to-video restyle, relighting, and character replacement.</p>
        </div>
        <div class="fg-mago-actions">
          <button type="button" class="fg-mago-btn fg-mago-btn-primary" data-action="run-transform" ${
            state.busyAction ? "disabled" : ""
          }>
            ${state.busyAction === "transform" ? "Transforming..." : "Run Transform"}
          </button>
        </div>
      </div>

      <div class="fg-mago-grid-2">
        <section class="fg-mago-card">
          <div class="fg-mago-card-title">Transform Parameters</div>
          <div class="fg-mago-form-grid">
            <label class="fg-mago-field">
              <span>Target Shot</span>
              <select class="fg-mago-select" data-transform-field="shot_id">
                ${
                  p.shots.length
                    ? p.shots
                        .map(
                          (s) =>
                            `<option value="${escHtml(s.id)}" ${t.shot_id === s.id ? "selected" : ""}>E${String(
                              s.episode
                            ).padStart(2, "0")}·S${String(s.scene_number).padStart(2, "0")}·SH${String(
                              s.shot_number
                            ).padStart(2, "0")} — ${escHtml(s.prompt.slice(0, 42) || s.id)}</option>`
                        )
                        .join("")
                    : `<option value="">No shots available</option>`
                }
              </select>
            </label>
            <label class="fg-mago-field">
              <span>Transform Mode</span>
              <select class="fg-mago-select" data-transform-field="mode">
                <option value="restyle" ${t.mode === "restyle" ? "selected" : ""}>Restyle</option>
                <option value="relight" ${t.mode === "relight" ? "selected" : ""}>Relight</option>
                <option value="character_replace" ${t.mode === "character_replace" ? "selected" : ""}>Character Replace</option>
              </select>
            </label>
            <label class="fg-mago-field">
              <span>Start Frame</span>
              <input class="fg-mago-input" type="number" min="0" data-transform-field="start_frame" value="${escHtml(
                t.start_frame
              )}" />
            </label>
            <label class="fg-mago-field">
              <span>End Frame</span>
              <input class="fg-mago-input" type="number" min="1" data-transform-field="end_frame" value="${escHtml(
                t.end_frame
              )}" />
            </label>
            <label class="fg-mago-field fg-mago-span-2">
              <span>Denoise / Transform Strength (<strong data-role="transform-strength-val">${escHtml(t.strength)}</strong>)</span>
              <input type="range" min="0.05" max="1" step="0.05" data-transform-field="strength" value="${escHtml(
                t.strength
              )}" />
            </label>
            <label class="fg-mago-field fg-mago-span-2">
              <span>Relight / Restyle / Mask Prompt</span>
              <textarea class="fg-mago-textarea" rows="3" data-transform-field="prompt" placeholder="Golden hour volumetric rim light, 16mm grain, wet asphalt reflections...">${escHtml(
                t.prompt
              )}</textarea>
            </label>
          </div>
        </section>

        <section class="fg-mago-card">
          <div class="fg-mago-card-title">V2V Transform Preview</div>
          ${
            previewSrc
              ? isImage
                ? `<img class="fg-mago-theater-video" src="${escHtml(previewSrc)}" alt="Transform preview" />`
                : `<video class="fg-mago-theater-video" controls playsinline preload="metadata" src="${escHtml(
                    previewSrc
                  )}"></video>`
              : `<div class="fg-mago-theater-placeholder">
                  ${studioSvgIcon("film")}
                  <div>Run Mago Transform V2V to preview the relit/restyled shot segment.</div>
                </div>`
          }
          <div class="fg-mago-hint">${escHtml(t.status_text || "Ready for shot-level restyle / relight / character replace.")}</div>
        </section>
      </div>
    `;
  }

  function renderMainView() {
    if (!state.takeoverEl) return;
    const bodyEl = state.takeoverEl.querySelector('[data-role="main-view"]');
    if (!bodyEl) return;

    for (const btn of state.takeoverEl.querySelectorAll("[data-nav-view]")) {
      const active = btn.dataset.navView === state.activeView;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-current", active ? "page" : "false");
    }

    if (state.activeView === "director") {
      renderDirectorView(bodyEl);
    } else if (state.activeView === "workflows") {
      renderWorkflowsView(bodyEl);
    } else if (state.activeView === "timeline") {
      renderTimelineView(bodyEl);
    } else {
      renderTransformView(bodyEl);
    }
  }

  function renderStudio() {
    if (!state.takeoverEl) {
      const root = document.createElement("div");
      root.id = "fg-mago-takeover";
      root.className = "fg-mago-takeover";
      root.setAttribute("role", "dialog");
      root.setAttribute("aria-modal", "true");
      root.setAttribute("aria-label", "Mago Video Studio");
      document.body.appendChild(root);
      state.takeoverEl = root;
      bindTakeoverEvents(root);
    }

    state.takeoverEl.innerHTML = `
      <header class="fg-mago-header">
        <div class="fg-mago-header-left">
          <div class="fg-mago-brand">
            <span class="fg-mago-brand-icon">${studioSvgIcon("aperture")}</span>
            <span class="fg-mago-brand-name">MAGO STUDIO</span>
            <span class="fg-mago-agpl-badge">FROGGER FORK · AGPL-3.0 · ComfyUI</span>
          </div>
          <span class="fg-mago-focus-pill" data-role="focus-lock-pill"></span>
        </div>

        <div class="fg-mago-header-center">
          <select class="fg-mago-select" data-role="project-select" aria-label="Active Film or Series Project"></select>
          <button type="button" class="fg-mago-btn" data-action="toggle-new-project">+ New Film / Series</button>
          <div class="fg-mago-comfy-group">
            <input class="fg-mago-input fg-mago-url-input" type="text" data-field="comfy_url" value="${escHtml(
              state.project.comfy_url || state.status.default_comfy_url
            )}" aria-label="ComfyUI URL" />
            <button type="button" class="fg-mago-btn" data-action="probe-comfy">Probe ComfyUI</button>
            <span class="fg-mago-comfy-badge" data-role="comfy-badge"></span>
          </div>
        </div>

        <div class="fg-mago-header-right">
          <button type="button" class="fg-mago-btn" data-action="save-project">Save Project</button>
          <button type="button" class="fg-mago-btn fg-mago-btn-primary" data-action="save-exit">Save &amp; Exit</button>
          <button type="button" class="fg-mago-btn fg-mago-btn-danger" data-action="close-studio">Close Studio</button>
        </div>
      </header>

      <div class="fg-mago-confirm-bar" data-role="close-confirm-bar" ${state.closeConfirmOpen ? "" : "hidden"}>
        <span>Unsaved project changes — choose how to exit Mago Focus Lock:</span>
        <div class="fg-mago-actions">
          <button type="button" class="fg-mago-btn fg-mago-btn-primary" data-action="save-exit">Save &amp; Exit</button>
          <button type="button" class="fg-mago-btn fg-mago-btn-danger" data-action="discard-close">Discard &amp; Close</button>
          <button type="button" class="fg-mago-btn fg-mago-btn-ghost" data-action="stay-studio">Stay</button>
        </div>
      </div>

      ${
        state.newProjectOpen
          ? `
        <form class="fg-mago-confirm-bar fg-mago-new-bar" data-form="new-project">
          <input class="fg-mago-input" name="title" type="text" placeholder="Film or Series Title..." required />
          <select class="fg-mago-select" name="format_kind">
            <option value="movie">Movie</option>
            <option value="series">TV Series</option>
          </select>
          <input class="fg-mago-input fg-mago-field-narrow" name="episode_count" type="number" min="1" value="2" title="Episode count (series)" />
          <input class="fg-mago-input" name="premise" type="text" placeholder="Short premise..." />
          <button type="submit" class="fg-mago-btn fg-mago-btn-primary">Create</button>
          <button type="button" class="fg-mago-btn fg-mago-btn-ghost" data-action="toggle-new-project">Cancel</button>
        </form>`
          : ""
      }

      <div class="fg-mago-workspace">
        <nav class="fg-mago-rail" aria-label="Mago Studio Views">
          ${NAV_VIEWS.map(
            (v) => `
            <button type="button" class="fg-mago-rail-btn ${v.id === state.activeView ? "is-active" : ""}" data-nav-view="${
              v.id
            }">
              <span class="fg-mago-rail-code">${v.code}</span>
              <span>${escHtml(v.label)}</span>
            </button>`
          ).join("")}
          <div class="fg-mago-rail-foot">
            <div>Tier: <strong>${escHtml(state.status.vram_tier || "cpu_story_lite")}</strong></div>
            <div>Profile: <strong>${escHtml(state.project.vram_profile)}</strong></div>
            <div>0 MB UI WebGL</div>
          </div>
        </nav>

        <main class="fg-mago-main" data-role="main-view" tabindex="-1"></main>
      </div>
    `;

    renderHeaderProjectControls();
    syncHeaderState();
    renderMainView();
  }

  function bindTakeoverEvents(root) {
    root.addEventListener("click", async (e) => {
      const navBtn = e.target.closest("[data-nav-view]");
      if (navBtn) {
        state.activeView = navBtn.dataset.navView;
        renderMainView();
        return;
      }

      const jumpBtn = e.target.closest("[data-nav-jump]");
      if (jumpBtn) {
        state.activeView = jumpBtn.dataset.navJump;
        renderMainView();
        return;
      }

      const transformJump = e.target.closest("[data-transform-shot]");
      if (transformJump) {
        state.transformState.shot_id = transformJump.dataset.transformShot;
        state.activeView = "transform";
        renderMainView();
        return;
      }

      const actionBtn = e.target.closest("[data-action]");
      if (!actionBtn) return;
      const action = actionBtn.dataset.action;

      if (action === "toggle-new-project") {
        state.newProjectOpen = !state.newProjectOpen;
        renderStudio();
      } else if (action === "probe-comfy") {
        await probeComfyUI();
      } else if (action === "save-project") {
        await saveProject({ mode: "save" });
      } else if (action === "save-exit") {
        const ok = await saveProject({ mode: "save_exit" });
        if (ok) close({ force: true });
      } else if (action === "close-studio") {
        if (state.dirty) {
          state.closeConfirmOpen = true;
          syncHeaderState();
        } else {
          close({ force: true });
        }
      } else if (action === "discard-close") {
        state.dirty = false;
        close({ force: true });
      } else if (action === "stay-studio") {
        state.closeConfirmOpen = false;
        syncHeaderState();
      } else if (action === "randomize-seed") {
        const seedInput = root.querySelector('[data-role="char-seed-input"]');
        if (seedInput) seedInput.value = String(Math.floor(10000 + Math.random() * 899999));
      } else if (action === "director-swarm") {
        await runDirectorSwarm();
      } else if (action === "fork-workflow") {
        await forkAndApplyWorkflow();
      } else if (action === "compile-workflow") {
        await compileAndInspectWorkflow();
      } else if (action === "copy-cli") {
        const text = state.cliFlagsOverride || buildComfyCliFlags(state.project.vram_profile, state.project.low_vram_config);
        try {
          await navigator.clipboard.writeText(text);
          emitToast("Copied ComfyUI CLI flags", "success");
        } catch {
          emitToast("Clipboard unavailable — select text in CLI box", "info");
        }
      } else if (action === "toggle-add-shot") {
        state.addShotOpen = !state.addShotOpen;
        renderMainView();
      } else if (action === "swarm-render") {
        await runSwarmRender();
      } else if (action === "run-transform") {
        await runTransformV2V();
      }
    });

    root.addEventListener("change", async (e) => {
      const target = e.target;

      if (target.matches('[data-role="project-select"]')) {
        await switchProject(target.value);
        return;
      }

      if (target.matches('[data-role="profile-select"]')) {
        const profileId = target.value;
        const preset = state.presets.profiles[profileId] || MAGO_PROFILES[profileId];
        state.project.vram_profile = profileId;
        if (preset) {
          const blocks = Number(preset.blocks_to_swap ?? state.project.low_vram_config.blocks_to_swap);
          const virt = Number(preset.virtual_vram_gb ?? state.project.low_vram_config.virtual_vram_gb);
          const tea = Number(preset.teacache_thresh ?? state.project.low_vram_config.teacache_thresh);
          state.project.low_vram_config = {
            ...state.project.low_vram_config,
            gguf_quant: preset.gguf_quant ?? state.project.low_vram_config.gguf_quant,
            block_swap_enabled: blocks > 0,
            blocks_to_swap: blocks,
            distorch_enabled: virt > 0,
            virtual_vram_gb: virt,
            teacache_enabled: tea > 0,
            teacache_thresh: tea,
            lightx2v_steps: Number(preset.lightx2v_steps ?? state.project.low_vram_config.lightx2v_steps),
            tiled_vae_size: Number(preset.tiled_vae_size ?? state.project.low_vram_config.tiled_vae_size),
            inter_shot_purge: preset.inter_shot_purge ?? state.project.low_vram_config.inter_shot_purge,
          };
        }
        state.cliFlagsOverride = "";
        markDirty(true);
        renderMainView();
        return;
      }

      if (target.matches('[data-role="workflow-preset-select"]')) {
        const wfId = target.value;
        const wf =
          state.project.forked_workflows?.[wfId] ||
          state.presets.workflow_presets[wfId] ||
          WORKFLOW_PRESET_DEFAULTS[wfId];
        state.project.workflow_preset = wfId;
        state.project.fork_name = `${wfId}_fork`;
        if (wf) {
          state.project.workflow_graph = deepClone(wf);
          state.workflowGraphText = JSON.stringify(state.project.workflow_graph, null, 2);
          state.workflowGraphError = "";
        }
        markDirty(true);
        renderMainView();
        return;
      }

      if (target.matches("[data-vram-check]")) {
        const key = target.dataset.vramCheck;
        state.project.low_vram_config[key] = Boolean(target.checked);
        state.cliFlagsOverride = "";
        markDirty(true);
        renderMainView();
        return;
      }

      if (target.matches("[data-vram-field]")) {
        const key = target.dataset.vramField;
        state.project.low_vram_config[key] = key === "tiled_vae_size" ? Number(target.value) : target.value;
        state.cliFlagsOverride = "";
        markDirty(true);
        updateCliFlagsPreview();
        return;
      }

      if (target.matches('[data-project-field="format_kind"]')) {
        state.project.format_kind = target.value === "movie" ? "movie" : "series";
        if (state.project.format_kind === "movie") state.project.episode_count = 1;
        markDirty(true);
        renderMainView();
        return;
      }

      if (target.matches("[data-transform-field]")) {
        const key = target.dataset.transformField;
        state.transformState[key] =
          key === "start_frame" || key === "end_frame" || key === "strength"
            ? Number(target.value)
            : target.value;
      }
    });

    root.addEventListener("input", (e) => {
      const target = e.target;

      if (target.matches('[data-field="comfy_url"]')) {
        state.project.comfy_url = target.value;
        state.status.default_comfy_url = target.value;
        markDirty(true);
        return;
      }

      if (target.matches("[data-project-field]")) {
        const key = target.dataset.projectField;
        const val =
          key === "episode_count" || key === "scenes_per_episode" || key === "shots_per_scene"
            ? Math.max(1, Number(target.value || 1))
            : target.value;
        state.project[key] = val;
        markDirty(true);
        return;
      }

      if (target.matches("[data-shot-field]")) {
        const key = target.dataset.shotField;
        const shotId = target.dataset.shotId;
        const shot = state.project.shots.find((s) => s.id === shotId);
        if (shot) {
          shot[key] = key === "duration_sec" ? Math.max(0.5, Number(target.value || 2)) : target.value;
          shot._dirty = true;
          markDirty(true);
        }
        return;
      }

      if (target.matches("[data-vram-range]")) {
        const key = target.dataset.vramRange;
        const num = Number(target.value);
        state.project.low_vram_config[key] = num;
        state.cliFlagsOverride = "";
        const readout = root.querySelector(`[data-vram-readout="${key}"]`);
        if (readout) {
          const suffix = key === "virtual_vram_gb" ? "G" : key === "lightx2v_steps" ? " st" : "";
          readout.textContent = `${num}${suffix}`;
        }
        markDirty(true);
        updateCliFlagsPreview();
        return;
      }

      if (target.matches('[data-role="workflow-json"]')) {
        state.workflowGraphText = target.value;
        markDirty(true);
        return;
      }

      if (target.matches("[data-transform-field]")) {
        const key = target.dataset.transformField;
        state.transformState[key] =
          key === "start_frame" || key === "end_frame" || key === "strength"
            ? Number(target.value)
            : target.value;
        if (key === "strength") {
          const readout = root.querySelector('[data-role="transform-strength-val"]');
          if (readout) readout.textContent = String(state.transformState.strength);
        }
      }
    });

    root.addEventListener("submit", async (e) => {
      e.preventDefault();
      const form = e.target;
      const kind = form.dataset.form;
      if (kind === "new-project") {
        await createNewProjectFromForm(form);
      } else if (kind === "add-character") {
        await addCharacterFromForm(form);
      } else if (kind === "add-shot") {
        await addShotFromForm(form);
      }
    });
  }

  function updateCliFlagsPreview() {
    const box = state.takeoverEl?.querySelector('[data-role="cli-flags-box"]');
    if (!box) return;
    box.textContent = state.cliFlagsOverride || buildComfyCliFlags(state.project.vram_profile, state.project.low_vram_config);
  }

  async function open(projectId = null) {
    if (state.isLoading) return;
    if (state.isOpen) {
      if (projectId && projectId !== state.project.id) {
        await switchProject(projectId);
      }
      return;
    }

    state.isLoading = true;
    state.abortedDuringLoad = false;
    state.closeConfirmOpen = false;
    lockShell();
    attachGlobalGuards();
    renderLoader();

    try {
      await bootstrapData(projectId);
      if (state.abortedDuringLoad) return;
      state.loaderEl?.remove();
      state.loaderEl = null;
      state.isLoading = false;
      state.isOpen = true;
      renderStudio();
      const mainEl = state.takeoverEl?.querySelector('[data-role="main-view"]');
      mainEl?.focus?.();
      notifyOpenState(true);
    } catch (err) {
      state.isLoading = false;
      close({ force: true });
      emitToast(`Failed to open Mago Studio: ${err.message}`, "error");
    }
  }

  function close({ force = false } = {}) {
    if (!state.isOpen && !state.isLoading) return true;
    if (state.isOpen && state.dirty && !force) {
      state.closeConfirmOpen = true;
      syncHeaderState();
      pulseFocusLockPill("Unsaved changes · Save & Exit or Discard");
      return false;
    }

    if (state.isLoading) {
      state.abortedDuringLoad = true;
    }
    if (state.pulseTimer) {
      window.clearTimeout(state.pulseTimer);
      state.pulseTimer = null;
    }

    state.loaderEl?.remove();
    state.loaderEl = null;
    state.takeoverEl?.remove();
    state.takeoverEl = null;

    state.isLoading = false;
    state.isOpen = false;
    state.closeConfirmOpen = false;
    state.newProjectOpen = false;
    state.addShotOpen = false;
    detachGlobalGuards();
    unlockShell();
    notifyOpenState(false);
    return true;
  }

  return {
    open,
    close,
    saveProject,
    isOpen: () => Boolean(state.isOpen || state.isLoading),
    isDirty: () => Boolean(state.dirty),
    getProjectId: () => state.project?.id || null,
    destroy: () => close({ force: true }),
  };
}

let _defaultController = null;

function getDefaultController() {
  if (!_defaultController) {
    _defaultController = createMagoStudioController();
  }
  return _defaultController;
}

export function openMagoStudio(projectId = null, options = null) {
  let targetId = projectId;
  let opts = options;
  if (projectId && typeof projectId === "object") {
    opts = projectId;
    targetId = projectId.projectId || null;
  }
  if (opts && typeof opts === "object" && !_defaultController) {
    _defaultController = createMagoStudioController(opts);
  }
  return getDefaultController().open(targetId);
}

export function isOpen() {
  return _defaultController ? _defaultController.isOpen() : false;
}

export function isDirty() {
  return _defaultController ? _defaultController.isDirty() : false;
}

export function close(opts = undefined) {
  return _defaultController ? _defaultController.close(opts) : true;
}
