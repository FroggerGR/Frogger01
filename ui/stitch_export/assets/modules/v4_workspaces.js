/**
 * Frogger 1 V4+ Workspace UI Controllers.
 * Lightweight, zero-dependency DOM controllers for:
 *  - Reasoning Effort Dial (low | balanced | high | deep_think)
 *  - Audio Overviews Player + "Interrupt & Ask" voice call handoff
 *  - Voice Call Live Interpreter (lang_a <-> lang_b) + Camera/Screen Vision toggles
 *  - Visual Browser Takeover / Hand Back to Agent (noVNC iframe + status)
 *  - 1-Click Publish Local Site (/sites/<slug>/), CAD/Game/Office/Motion Studio actions,
 *    and Git Worktree Diff + Confidence-Scored Reviewer
 *  - V4 Settings: MCP Servers, Skills (SKILL.md), Tailscale/WireGuard Continuity,
 *    and Hardware Tier/Gating (green/yellow/red + hf_token + advanced_override)
 */

export const EFFORT_LEVELS = [
  { id: "low", label: "Low" },
  { id: "balanced", label: "Balanced" },
  { id: "high", label: "High" },
  { id: "deep_think", label: "Deep Think" },
];

const INTERPRETER_LANGS = [
  { code: "en", label: "English" },
  { code: "es", label: "Spanish" },
  { code: "fr", label: "French" },
  { code: "de", label: "German" },
  { code: "ja", label: "Japanese" },
  { code: "zh", label: "Chinese" },
  { code: "ko", label: "Korean" },
  { code: "pt", label: "Portuguese" },
  { code: "ar", label: "Arabic" },
  { code: "hi", label: "Hindi" },
];

const EFFORT_STORAGE_KEY = "frogger_reasoning_effort";

function escHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatClock(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, "0")}`;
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

// ============================================================================
// 1. Reasoning Effort Dial
// ============================================================================

export function createReasoningEffortDial(containerEl, { value = null, onChange = null } = {}) {
  if (!containerEl) throw new Error("createReasoningEffortDial requires containerEl");

  let stored = "balanced";
  try {
    stored = window.localStorage.getItem(EFFORT_STORAGE_KEY) || "balanced";
  } catch {
    stored = "balanced";
  }
  let current = EFFORT_LEVELS.some((l) => l.id === value)
    ? value
    : EFFORT_LEVELS.some((l) => l.id === stored)
    ? stored
    : "balanced";

  const root = document.createElement("div");
  root.className = "fg-effort-dial";
  root.setAttribute("role", "group");
  root.setAttribute("aria-label", "Reasoning Effort");

  const buttons = new Map();
  for (const level of EFFORT_LEVELS) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "fg-effort-pill";
    btn.dataset.effort = level.id;
    btn.textContent = level.label;
    btn.addEventListener("click", () => setValue(level.id, true));
    buttons.set(level.id, btn);
    root.appendChild(btn);
  }

  function syncUi() {
    for (const [id, btn] of buttons.entries()) {
      const active = id === current;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    }
  }

  function setValue(nextVal, notify = false) {
    if (!EFFORT_LEVELS.some((l) => l.id === nextVal)) return current;
    current = nextVal;
    try {
      window.localStorage.setItem(EFFORT_STORAGE_KEY, current);
    } catch {
      // Ignore storage error
    }
    syncUi();
    if (notify && typeof onChange === "function") {
      onChange(current);
    }
    return current;
  }

  containerEl.innerHTML = "";
  containerEl.appendChild(root);
  syncUi();

  return {
    getValue: () => current,
    setValue: (v) => setValue(v, false),
    destroy: () => root.remove(),
  };
}

// ============================================================================
// 2. Audio Overviews Player + "Interrupt & Ask"
// ============================================================================

export function createAudioOverviewPlayer(
  containerEl,
  { src = "", title = "Audio Overview", transcript = "", onInterruptAndAsk = null, onGenerate = null } = {}
) {
  if (!containerEl) throw new Error("createAudioOverviewPlayer requires containerEl");

  const state = {
    src: String(src || ""),
    title: String(title || "Audio Overview"),
    transcript: String(transcript || ""),
  };

  const root = document.createElement("div");
  root.className = "fg-audio-overview";
  root.innerHTML = `
    <div class="fg-audio-overview-head">
      <div>
        <strong class="fg-audio-overview-title" data-role="title"></strong>
        <span class="fg-audio-overview-time" data-role="time">0:00 / 0:00</span>
      </div>
      <div class="fg-audio-overview-actions">
        <button type="button" class="fg-mini-btn" data-role="speed" title="Cycle playback rate">1.0×</button>
        <button type="button" class="fg-mini-btn" data-role="generate">Generate Overview</button>
        <button type="button" class="fg-pill primary fg-audio-interrupt-btn" data-role="interrupt">Interrupt &amp; Ask</button>
      </div>
    </div>
    <audio class="fg-audio-overview-el" data-role="audio" controls preload="metadata"></audio>
    <p class="fg-audio-overview-status" data-role="status" hidden></p>
  `;

  containerEl.innerHTML = "";
  containerEl.appendChild(root);

  const titleEl = root.querySelector('[data-role="title"]');
  const timeEl = root.querySelector('[data-role="time"]');
  const speedBtn = root.querySelector('[data-role="speed"]');
  const genBtn = root.querySelector('[data-role="generate"]');
  const interruptBtn = root.querySelector('[data-role="interrupt"]');
  const audioEl = root.querySelector('[data-role="audio"]');
  const statusEl = root.querySelector('[data-role="status"]');

  const rates = [1.0, 1.25, 1.5, 1.75];
  let rateIdx = 0;

  function syncAudioMeta() {
    if (titleEl) titleEl.textContent = state.title;
    if (audioEl) {
      if (state.src) {
        if (audioEl.getAttribute("src") !== state.src) {
          audioEl.setAttribute("src", state.src);
        }
        audioEl.hidden = false;
      } else {
        audioEl.removeAttribute("src");
        audioEl.hidden = true;
      }
    }
    if (timeEl && audioEl) {
      timeEl.textContent = `${formatClock(audioEl.currentTime)} / ${formatClock(audioEl.duration)}`;
    }
  }

  function setStatus(msg, isError = false) {
    if (!statusEl) return;
    statusEl.textContent = String(msg || "");
    statusEl.hidden = !msg;
    statusEl.classList.toggle("is-error", Boolean(isError));
  }

  function onTimeUpdate() {
    if (timeEl && audioEl) {
      timeEl.textContent = `${formatClock(audioEl.currentTime)} / ${formatClock(audioEl.duration)}`;
    }
  }

  function onSpeedClick() {
    rateIdx = (rateIdx + 1) % rates.length;
    const rate = rates[rateIdx];
    if (audioEl) audioEl.playbackRate = rate;
    if (speedBtn) speedBtn.textContent = `${rate}×`;
  }

  async function onGenerateClick() {
    if (!genBtn) return;
    genBtn.disabled = true;
    setStatus("Synthesizing audio overview…");
    try {
      const res =
        typeof onGenerate === "function"
          ? await onGenerate({ title: state.title })
          : await apiJson("/api/v1/audio-overview/generate", {
              method: "POST",
              body: JSON.stringify({ title: state.title }),
            });
      if (res?.audio_url || res?.src) {
        state.src = res.audio_url || res.src;
      }
      if (res?.title) state.title = res.title;
      if (res?.transcript) {
        state.transcript = res.transcript;
      } else if (Array.isArray(res?.turns)) {
        state.transcript = res.turns.map((t) => `[${t.speaker}] ${t.text}`).join("\n");
      }
      syncAudioMeta();
      setStatus(res?.status === "unavailable" ? "Audio engine unavailable" : "");
    } catch (err) {
      setStatus(err instanceof Error ? err.message : "Could not generate overview", true);
    } finally {
      genBtn.disabled = false;
    }
  }

  function handleInterruptAndAsk() {
    const pausedAt = Number(audioEl?.currentTime || 0);
    if (audioEl && !audioEl.paused) {
      audioEl.pause();
    }
    const seedContext = {
      source: "audio_overview",
      title: state.title,
      timestamp_sec: Number(pausedAt.toFixed(2)),
      audio_src: state.src || null,
      transcript_excerpt: state.transcript ? state.transcript.slice(0, 800) : "",
    };

    if (typeof onInterruptAndAsk === "function") {
      onInterruptAndAsk(seedContext);
    } else {
      root.dispatchEvent(
        new CustomEvent("frogger:interrupt-and-ask", {
          detail: seedContext,
          bubbles: true,
        })
      );
    }
  }

  audioEl?.addEventListener("timeupdate", onTimeUpdate);
  audioEl?.addEventListener("loadedmetadata", onTimeUpdate);
  speedBtn?.addEventListener("click", onSpeedClick);
  genBtn?.addEventListener("click", onGenerateClick);
  interruptBtn?.addEventListener("click", handleInterruptAndAsk);
  syncAudioMeta();

  return {
    loadAudio({ src: nextSrc, title: nextTitle, transcript: nextTranscript } = {}) {
      if (nextSrc !== undefined) state.src = String(nextSrc || "");
      if (nextTitle !== undefined) state.title = String(nextTitle || "Audio Overview");
      if (nextTranscript !== undefined) state.transcript = String(nextTranscript || "");
      syncAudioMeta();
    },
    pause: () => audioEl?.pause(),
    destroy() {
      audioEl?.pause();
      audioEl?.removeEventListener("timeupdate", onTimeUpdate);
      audioEl?.removeEventListener("loadedmetadata", onTimeUpdate);
      speedBtn?.removeEventListener("click", onSpeedClick);
      genBtn?.removeEventListener("click", onGenerateClick);
      interruptBtn?.removeEventListener("click", handleInterruptAndAsk);
      root.remove();
    },
  };
}

// ============================================================================
// 3. Voice Call Bar: Live Interpreter Toggle + Camera/Screen Vision Toggles
// ============================================================================

export function createVoiceCallControlsBar(
  containerEl,
  {
    sendJson = null,
    visionStreamer = null,
    langA = "en",
    langB = "es",
    interpreterEnabled = false,
    onInterpreterChange = null,
    onVisionChange = null,
  } = {}
) {
  if (!containerEl) throw new Error("createVoiceCallControlsBar requires containerEl");

  const state = {
    enabled: Boolean(interpreterEnabled),
    lang_a: String(langA || "en"),
    lang_b: String(langB || "es"),
    visionSource: null, // "camera" | "screen" | null
  };

  const langOptionsHtml = INTERPRETER_LANGS.map(
    (l) => `<option value="${escHtml(l.code)}">${escHtml(l.label)} (${escHtml(l.code)})</option>`
  ).join("");

  const root = document.createElement("div");
  root.className = "fg-call-v4-bar";
  root.innerHTML = `
    <div class="fg-interp-group">
      <button type="button" class="fg-mini-btn" data-role="interp-toggle" aria-pressed="false">Interpreter: OFF</button>
      <select class="fg-select fg-interp-select" data-role="lang-a" aria-label="Primary language">${langOptionsHtml}</select>
      <button type="button" class="fg-mini-btn" data-role="lang-swap" title="Swap languages">⇄</button>
      <select class="fg-select fg-interp-select" data-role="lang-b" aria-label="Target language">${langOptionsHtml}</select>
    </div>
    <div class="fg-vision-group">
      <button type="button" class="fg-mini-btn fg-vision-btn" data-role="cam-toggle" aria-pressed="false">Camera Vision</button>
      <button type="button" class="fg-mini-btn fg-vision-btn" data-role="screen-toggle" aria-pressed="false">Screen Vision</button>
      <span class="fg-vision-status" data-role="vision-status"></span>
    </div>
  `;

  containerEl.innerHTML = "";
  containerEl.appendChild(root);

  const interpBtn = root.querySelector('[data-role="interp-toggle"]');
  const langASel = root.querySelector('[data-role="lang-a"]');
  const langBSel = root.querySelector('[data-role="lang-b"]');
  const swapBtn = root.querySelector('[data-role="lang-swap"]');
  const camBtn = root.querySelector('[data-role="cam-toggle"]');
  const screenBtn = root.querySelector('[data-role="screen-toggle"]');
  const visionStatusEl = root.querySelector('[data-role="vision-status"]');

  function syncUi() {
    if (interpBtn) {
      interpBtn.classList.toggle("active", state.enabled);
      interpBtn.setAttribute("aria-pressed", state.enabled ? "true" : "false");
      interpBtn.textContent = state.enabled
        ? `Interpreter: ${state.lang_a.toUpperCase()}⇄${state.lang_b.toUpperCase()}`
        : "Interpreter: OFF";
    }
    if (langASel) langASel.value = state.lang_a;
    if (langBSel) langBSel.value = state.lang_b;
    if (camBtn) {
      const active = state.visionSource === "camera";
      camBtn.classList.toggle("active", active);
      camBtn.setAttribute("aria-pressed", active ? "true" : "false");
    }
    if (screenBtn) {
      const active = state.visionSource === "screen";
      screenBtn.classList.toggle("active", active);
      screenBtn.setAttribute("aria-pressed", active ? "true" : "false");
    }
    if (visionStatusEl) {
      visionStatusEl.textContent = state.visionSource ? `${state.visionSource} @ 1.5 fps` : "";
    }
  }

  function emitInterpreter() {
    const payload = {
      type: "set_interpreter",
      enabled: state.enabled,
      lang_a: state.lang_a,
      lang_b: state.lang_b,
    };
    if (typeof sendJson === "function") {
      try {
        sendJson(payload);
      } catch {
        // Ignore WS disconnected state
      }
    }
    if (typeof onInterpreterChange === "function") {
      onInterpreterChange({ ...payload });
    }
    syncUi();
  }

  async function toggleVision(targetSource) {
    const currentlySame = state.visionSource === targetSource;
    if (currentlySame) {
      visionStreamer?.stop?.();
      state.visionSource = null;
      syncUi();
      onVisionChange?.({ active: false, source: null });
      return;
    }

    if (!visionStreamer || typeof visionStreamer.start !== "function") {
      if (visionStatusEl) visionStatusEl.textContent = "Vision streamer unavailable";
      return;
    }

    try {
      await visionStreamer.start(targetSource);
      state.visionSource = targetSource;
      syncUi();
      onVisionChange?.({ active: true, source: targetSource });
    } catch (err) {
      state.visionSource = null;
      syncUi();
      if (visionStatusEl) {
        visionStatusEl.textContent = err instanceof Error ? err.message : "Vision denied";
      }
      onVisionChange?.({ active: false, source: null, error: err });
    }
  }

  const onInterpClick = () => {
    state.enabled = !state.enabled;
    emitInterpreter();
  };
  const onLangAChange = () => {
    state.lang_a = langASel?.value || "en";
    emitInterpreter();
  };
  const onLangBChange = () => {
    state.lang_b = langBSel?.value || "es";
    emitInterpreter();
  };
  const onSwapClick = () => {
    const prevA = state.lang_a;
    state.lang_a = state.lang_b;
    state.lang_b = prevA;
    emitInterpreter();
  };
  const onCamClick = () => toggleVision("camera");
  const onScreenClick = () => toggleVision("screen");

  interpBtn?.addEventListener("click", onInterpClick);
  langASel?.addEventListener("change", onLangAChange);
  langBSel?.addEventListener("change", onLangBChange);
  swapBtn?.addEventListener("click", onSwapClick);
  camBtn?.addEventListener("click", onCamClick);
  screenBtn?.addEventListener("click", onScreenClick);

  syncUi();

  return {
    stopVision() {
      visionStreamer?.stop?.();
      state.visionSource = null;
      syncUi();
    },
    getState: () => ({ ...state }),
    destroy() {
      visionStreamer?.stop?.();
      interpBtn?.removeEventListener("click", onInterpClick);
      langASel?.removeEventListener("change", onLangAChange);
      langBSel?.removeEventListener("change", onLangBChange);
      swapBtn?.removeEventListener("click", onSwapClick);
      camBtn?.removeEventListener("click", onCamClick);
      screenBtn?.removeEventListener("click", onScreenClick);
      root.remove();
    },
  };
}

// ============================================================================
// 4. Visual Browser Takeover / Hand Back to Agent (noVNC iframe + status)
// ============================================================================

export function createBrowserTakeoverPane(
  containerEl,
  { vncUrl = "/novnc/vnc.html?autoconnect=1&resize=scale", status = "agent", onTakeover = null, onHandBack = null } = {}
) {
  if (!containerEl) throw new Error("createBrowserTakeoverPane requires containerEl");

  const state = {
    mode: status === "human" ? "human" : status === "offline" ? "offline" : "agent",
    vncUrl: String(vncUrl || "/novnc/vnc.html?autoconnect=1&resize=scale"),
    available: true,
    detail: "",
  };

  const root = document.createElement("div");
  root.className = "fg-takeover-pane";
  root.innerHTML = `
    <div class="fg-takeover-head">
      <div class="fg-takeover-title">
        <strong>Visual Browser Session</strong>
        <span class="fg-takeover-pill" data-role="pill">Agent Driving</span>
      </div>
      <div class="fg-takeover-actions">
        <button type="button" class="fg-mini-btn" data-role="takeover">Take Over Browser</button>
        <button type="button" class="fg-pill primary" data-role="handback" disabled>Hand Back to Agent</button>
      </div>
    </div>
    <div class="fg-takeover-stage" data-role="stage">
      <div class="fg-takeover-placeholder" data-role="placeholder">
        Click <strong>Take Over Browser</strong> to open the interactive noVNC viewport and solve logins or prompts directly.
      </div>
      <iframe class="fg-takeover-frame" data-role="frame" title="Visual Browser Takeover" hidden></iframe>
    </div>
  `;

  containerEl.innerHTML = "";
  containerEl.appendChild(root);

  const pillEl = root.querySelector('[data-role="pill"]');
  const takeoverBtn = root.querySelector('[data-role="takeover"]');
  const handbackBtn = root.querySelector('[data-role="handback"]');
  const placeholderEl = root.querySelector('[data-role="placeholder"]');
  const frameEl = root.querySelector('[data-role="frame"]');

  function syncUi() {
    if (pillEl) {
      pillEl.dataset.mode = state.mode;
      pillEl.textContent =
        state.mode === "human"
          ? "Human Takeover"
          : state.mode === "offline"
          ? "noVNC / Xvfb Unavailable"
          : "Agent Driving";
    }
    if (takeoverBtn) takeoverBtn.disabled = state.mode === "human";
    if (handbackBtn) handbackBtn.disabled = state.mode !== "human";

    if (frameEl && placeholderEl) {
      if (state.mode === "human" && state.available && state.vncUrl) {
        if (frameEl.getAttribute("src") !== state.vncUrl) {
          frameEl.setAttribute("src", state.vncUrl);
        }
        frameEl.hidden = false;
        placeholderEl.hidden = true;
      } else {
        frameEl.hidden = true;
        frameEl.removeAttribute("src");
        placeholderEl.hidden = false;
        if (state.detail) {
          placeholderEl.textContent = state.detail;
        }
      }
    }
  }

  async function handleTakeover() {
    if (takeoverBtn) takeoverBtn.disabled = true;
    try {
      const res =
        typeof onTakeover === "function"
          ? await onTakeover()
          : await apiJson("/api/v1/browser/default/takeover", { method: "POST", body: "{}" });
      if (res?.available === false || res?.status === "unavailable") {
        state.mode = "offline";
        state.available = false;
        state.detail = res.message || "xvfb/websockify/noVNC binaries not found on host.";
      } else {
        state.mode = "human";
        state.available = true;
        if (res?.vnc_url) state.vncUrl = res.vnc_url;
        state.detail = "";
      }
    } catch (err) {
      state.mode = "offline";
      state.available = false;
      state.detail = err instanceof Error ? err.message : "Takeover unavailable";
    }
    syncUi();
  }

  async function handleHandBack() {
    if (handbackBtn) handbackBtn.disabled = true;
    try {
      if (typeof onHandBack === "function") {
        await onHandBack();
      } else {
        await apiJson("/api/v1/browser/default/resume", { method: "POST", body: "{}" });
      }
      state.mode = "agent";
      state.detail = "Control returned to agent.";
    } catch (err) {
      state.detail = err instanceof Error ? err.message : "Failed to hand back browser";
    }
    syncUi();
  }

  takeoverBtn?.addEventListener("click", handleTakeover);
  handbackBtn?.addEventListener("click", handleHandBack);
  syncUi();

  return {
    setMode(nextMode, nextVncUrl = null) {
      state.mode = nextMode;
      if (nextVncUrl) state.vncUrl = nextVncUrl;
      syncUi();
    },
    destroy() {
      takeoverBtn?.removeEventListener("click", handleTakeover);
      handbackBtn?.removeEventListener("click", handleHandBack);
      if (frameEl) frameEl.removeAttribute("src");
      root.remove();
    },
  };
}

// ============================================================================
// 5. Publish Local Site, Studios (CAD/Game/Office/Motion), & Worktree Reviewer
// ============================================================================

export function createWorktreeReviewerPanel(
  containerEl,
  { onRefresh = null, onReview = null, onMerge = null, onDiscard = null } = {}
) {
  if (!containerEl) throw new Error("createWorktreeReviewerPanel requires containerEl");

  const root = document.createElement("div");
  root.className = "fg-worktree-panel";
  root.innerHTML = `
    <div class="fg-worktree-head">
      <div class="fg-worktree-title-group">
        <strong>Git Worktree Diff &amp; Confidence Reviewer</strong>
        <span class="fg-confidence-badge" data-role="confidence">—</span>
      </div>
      <div class="fg-worktree-actions">
        <button type="button" class="fg-mini-btn" data-role="refresh">Refresh Diff</button>
        <button type="button" class="fg-mini-btn" data-role="review">Run Review</button>
        <button type="button" class="fg-pill primary" data-role="merge">Approve &amp; Merge</button>
        <button type="button" class="fg-mini-btn danger" data-role="discard">Discard</button>
      </div>
    </div>
    <p class="fg-worktree-summary" data-role="summary">Load a worktree branch diff to inspect automated confidence scoring.</p>
    <pre class="fg-worktree-diff" data-role="diff"></pre>
  `;

  containerEl.innerHTML = "";
  containerEl.appendChild(root);

  const confEl = root.querySelector('[data-role="confidence"]');
  const summaryEl = root.querySelector('[data-role="summary"]');
  const diffEl = root.querySelector('[data-role="diff"]');
  const refreshBtn = root.querySelector('[data-role="refresh"]');
  const reviewBtn = root.querySelector('[data-role="review"]');
  const mergeBtn = root.querySelector('[data-role="merge"]');
  const discardBtn = root.querySelector('[data-role="discard"]');

  function renderData(raw = {}) {
    const data =
      typeof raw === "string"
        ? { diff: raw }
        : Array.isArray(raw)
          ? {
              findings: raw,
              summary: `${raw.length} finding(s)`,
              confidence_score: raw.length ? Math.min(...raw.map((f) => Number(f?.confidence ?? 70))) : 95,
            }
          : raw || {};
    const score = data.confidence_score ?? data.confidence ?? null;
    if (confEl) {
      if (score === null || score === undefined) {
        confEl.textContent = "Unscored";
        confEl.dataset.tier = "neutral";
      } else {
        const pct = score <= 1 ? Math.round(score * 100) : Math.round(score);
        confEl.textContent = `Confidence ${pct}%`;
        confEl.dataset.tier = pct >= 80 ? "green" : pct >= 50 ? "yellow" : "red";
      }
    }
    if (summaryEl) {
      const files = Array.isArray(data.files) ? `${data.files.length} file(s)` : "";
      const notes = data.summary || data.review_notes || "";
      summaryEl.textContent = [files, notes].filter(Boolean).join(" · ") || "Clean worktree.";
    }
    if (diffEl) {
      diffEl.textContent = String(data.diff || "(No pending diff)");
    }
  }

  async function refresh() {
    try {
      const data =
        typeof onRefresh === "function"
          ? await onRefresh()
          : await apiJson("/api/v1/sandbox/repos/frogger/diff/default");
      renderData(data);
    } catch (err) {
      if (summaryEl) summaryEl.textContent = err instanceof Error ? err.message : "Unable to load worktree diff";
    }
  }

  async function runReview() {
    if (reviewBtn) reviewBtn.disabled = true;
    try {
      const currentDiff = diffEl?.textContent && diffEl.textContent !== "(No pending diff)" ? diffEl.textContent : "";
      const data =
        typeof onReview === "function"
          ? await onReview(currentDiff)
          : await apiJson("/api/v1/sandbox/repos/frogger/review/default", {
              method: "POST",
              body: JSON.stringify({ diff: currentDiff, min_confidence: 65 }),
            });
      renderData(data);
    } catch (err) {
      if (summaryEl) summaryEl.textContent = err instanceof Error ? err.message : "Review failed";
    } finally {
      if (reviewBtn) reviewBtn.disabled = false;
    }
  }

  async function mergeWorktree() {
    if (mergeBtn) mergeBtn.disabled = true;
    try {
      if (typeof onMerge !== "function") {
        renderData({ summary: "Select an agent worktree in Sandbox to merge locally." });
        return;
      }
      const data = await onMerge();
      renderData({ ...(data || {}), summary: data?.summary || "Worktree merged cleanly." });
    } catch (err) {
      if (summaryEl) summaryEl.textContent = err instanceof Error ? err.message : "Merge failed";
    } finally {
      if (mergeBtn) mergeBtn.disabled = false;
    }
  }

  async function discardWorktree() {
    if (discardBtn) discardBtn.disabled = true;
    try {
      if (typeof onDiscard !== "function") {
        renderData({ diff: "", summary: "Select an agent worktree in Sandbox to discard locally." });
        return;
      }
      const data = await onDiscard();
      renderData({ ...(data || {}), diff: "", summary: data?.summary || "Worktree discarded." });
    } catch (err) {
      if (summaryEl) summaryEl.textContent = err instanceof Error ? err.message : "Discard failed";
    } finally {
      if (discardBtn) discardBtn.disabled = false;
    }
  }

  refreshBtn?.addEventListener("click", refresh);
  reviewBtn?.addEventListener("click", runReview);
  mergeBtn?.addEventListener("click", mergeWorktree);
  discardBtn?.addEventListener("click", discardWorktree);

  return {
    refresh,
    setDiff: renderData,
    destroy() {
      refreshBtn?.removeEventListener("click", refresh);
      reviewBtn?.removeEventListener("click", runReview);
      mergeBtn?.removeEventListener("click", mergeWorktree);
      discardBtn?.removeEventListener("click", discardWorktree);
      root.remove();
    },
  };
}

export function createStudioWorkspacesPanel(
  containerEl,
  { onLaunchStudio = null, onPublishSite = null, onWorktreeCallbacks = {} } = {}
) {
  if (!containerEl) throw new Error("createStudioWorkspacesPanel requires containerEl");

  const studios = [
    { id: "mago", label: "Mago Film Studio", desc: "AGPL-3.0 ComfyUI long-form movie & TV series takeover studio" },
    { id: "cad", label: "CAD Studio", desc: "Parametric OpenSCAD / CadQuery + 3D preview" },
    { id: "game", label: "Game Studio", desc: "Playable Canvas2D / micro-game sandbox" },
    { id: "office", label: "Office Suite", desc: "DOCX / XLSX / PPTX generation & LibreOffice export" },
    { id: "motion", label: "Motion Studio", desc: "Manim / Remotion parametric MP4 renderer" },
  ];

  const root = document.createElement("div");
  root.className = "fg-v4-studios-wrap";
  root.innerHTML = `
    <div class="fg-publish-card">
      <div class="fg-publish-head">
        <strong>1-Click Publish Local Site</strong>
        <span class="fg-publish-badge" data-role="pub-status">Idle</span>
      </div>
      <div class="fg-publish-row">
        <input type="text" class="fg-input" data-role="slug" placeholder="site-slug (e.g. pond-docs)" value="my-site" />
        <input type="text" class="fg-input" data-role="source" placeholder="Source path or project app" />
        <button type="button" class="fg-pill primary" data-role="publish">Publish to /sites/&lt;slug&gt;/</button>
      </div>
      <div class="fg-publish-result" data-role="pub-link" hidden></div>
    </div>

    <div class="fg-studio-grid" data-role="studios"></div>
    <div data-role="worktree-slot"></div>
  `;

  containerEl.innerHTML = "";
  containerEl.appendChild(root);

  const slugEl = root.querySelector('[data-role="slug"]');
  const sourceEl = root.querySelector('[data-role="source"]');
  const pubBtn = root.querySelector('[data-role="publish"]');
  const pubStatus = root.querySelector('[data-role="pub-status"]');
  const pubLink = root.querySelector('[data-role="pub-link"]');
  const studiosGrid = root.querySelector('[data-role="studios"]');
  const worktreeSlot = root.querySelector('[data-role="worktree-slot"]');

  const studioBtns = [];
  for (const s of studios) {
    const card = document.createElement("div");
    card.className = "fg-studio-card";
    card.innerHTML = `
      <div class="fg-studio-card-head">
        <strong>${escHtml(s.label)}</strong>
        <button type="button" class="fg-mini-btn" data-studio="${escHtml(s.id)}">Open</button>
      </div>
      <p class="fg-studio-card-desc">${escHtml(s.desc)}</p>
    `;
    const btn = card.querySelector("button");
    const handler = async () => {
      if (btn) btn.disabled = true;
      try {
        if (typeof onLaunchStudio === "function") {
          await onLaunchStudio(s.id);
        } else {
          const fallbackUrlMap = {
            cad: "/api/v1/sandbox/cad/render",
            motion: "/api/v1/sandbox/motion/render",
            game: "/api/v1/sandbox/game/scaffold",
            office: "/api/v1/sandbox/office/export",
          };
          const targetUrl = fallbackUrlMap[s.id];
          if (targetUrl) {
            await apiJson(targetUrl, { method: "POST", body: JSON.stringify({ slug: "frogger-demo" }) });
          }
        }
      } catch {
        // Optional endpoint may be degraded gracefully
      } finally {
        if (btn) btn.disabled = false;
      }
    };
    btn?.addEventListener("click", handler);
    studioBtns.push([btn, handler]);
    studiosGrid?.appendChild(card);
  }

  async function handlePublish() {
    const rawSlug = String(slugEl?.value || "my-site")
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9-_]+/g, "-")
      .replace(/^-+|-+$/g, "");
    const slug = rawSlug || "my-site";
    const source = String(sourceEl?.value || "").trim();

    if (pubBtn) pubBtn.disabled = true;
    if (pubStatus) pubStatus.textContent = "Publishing…";

    try {
      const res =
        typeof onPublishSite === "function"
          ? await onPublishSite({ slug, source })
          : await apiJson(`/api/v1/sites/${encodeURIComponent(slug)}/publish`, {
              method: "POST",
              body: JSON.stringify({ slug, source }),
            });
      const siteUrl = res?.url || `/sites/${slug}/`;
      if (pubStatus) pubStatus.textContent = "Published";
      if (pubLink) {
        pubLink.hidden = false;
        pubLink.innerHTML = "";
        const anchor = document.createElement("a");
        anchor.href = siteUrl;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        anchor.textContent = siteUrl;
        pubLink.append("Live at: ", anchor);
      }
    } catch (err) {
      if (pubStatus) pubStatus.textContent = err instanceof Error ? err.message : "Publish failed";
    } finally {
      if (pubBtn) pubBtn.disabled = false;
    }
  }

  pubBtn?.addEventListener("click", handlePublish);
  const worktreePanel = worktreeSlot ? createWorktreeReviewerPanel(worktreeSlot, onWorktreeCallbacks) : null;

  return {
    worktreePanel,
    destroy() {
      pubBtn?.removeEventListener("click", handlePublish);
      for (const [btn, handler] of studioBtns) {
        btn?.removeEventListener("click", handler);
      }
      worktreePanel?.destroy();
      root.remove();
    },
  };
}

// ============================================================================
// 6. V4 Settings: MCP Servers, Skills (SKILL.md), Continuity, Hardware Tier
// ============================================================================

export function createV4SettingsPanel(containerEl, { saveSetting = null, onStatusMessage = null } = {}) {
  if (!containerEl) throw new Error("createV4SettingsPanel requires containerEl");

  const root = document.createElement("div");
  root.className = "fg-v4-settings-grid";
  root.innerHTML = `
    <section class="fg-v4-setting-card">
      <div class="fg-v4-setting-head">
        <strong>Hardware Tier &amp; Model Gating</strong>
        <span class="fg-tier-badge tier-green" data-role="hw-tier">GREEN</span>
      </div>
      <p class="fg-v4-setting-desc" data-role="hw-summary">Checking local accelerator &amp; memory tier…</p>
      <label class="fg-v4-field">
        <span>HuggingFace Token (<code>hf_token</code>)</span>
        <div class="fg-v4-inline-row">
          <input type="password" class="fg-input" data-role="hf-token" placeholder="hf_••••••••••••••••" autocomplete="off" />
          <button type="button" class="fg-mini-btn" data-role="save-hf">Save Token</button>
        </div>
      </label>
      <label class="fg-v4-checkbox">
        <input type="checkbox" data-role="adv-override" />
        <span><code>advanced_override</code> — Allow gated / heavy models beyond tier recommendation</span>
      </label>
    </section>

    <section class="fg-v4-setting-card">
      <div class="fg-v4-setting-head">
        <strong>MCP Servers</strong>
        <button type="button" class="fg-mini-btn" data-role="mcp-refresh">Refresh</button>
      </div>
      <div class="fg-v4-inline-row">
        <input type="text" class="fg-input" data-role="mcp-name" placeholder="Server name" />
        <input type="text" class="fg-input" data-role="mcp-endpoint" placeholder="stdio cmd or https://..." />
        <button type="button" class="fg-mini-btn" data-role="mcp-add">Add</button>
      </div>
      <ul class="fg-v4-list" data-role="mcp-list"></ul>
    </section>

    <section class="fg-v4-setting-card">
      <div class="fg-v4-setting-head">
        <strong>Skills (<code>SKILL.md</code>)</strong>
        <button type="button" class="fg-mini-btn" data-role="skills-reload">Reload</button>
      </div>
      <ul class="fg-v4-list" data-role="skills-list"></ul>
    </section>

    <section class="fg-v4-setting-card">
      <div class="fg-v4-setting-head">
        <strong>Tailscale / WireGuard Continuity</strong>
        <button type="button" class="fg-mini-btn" data-role="net-refresh">Probe Mesh</button>
      </div>
      <p class="fg-v4-setting-desc" data-role="net-status">Probing Tailscale / WireGuard availability…</p>
      <div class="fg-v4-inline-row">
        <button type="button" class="fg-mini-btn" data-role="net-ts">Connect Tailscale</button>
        <button type="button" class="fg-mini-btn" data-role="net-wg">Toggle WireGuard</button>
      </div>
    </section>
  `;

  containerEl.innerHTML = "";
  containerEl.appendChild(root);

  const tierEl = root.querySelector('[data-role="hw-tier"]');
  const hwSummaryEl = root.querySelector('[data-role="hw-summary"]');
  const hfInput = root.querySelector('[data-role="hf-token"]');
  const saveHfBtn = root.querySelector('[data-role="save-hf"]');
  const overrideCb = root.querySelector('[data-role="adv-override"]');

  const mcpListEl = root.querySelector('[data-role="mcp-list"]');
  const mcpNameEl = root.querySelector('[data-role="mcp-name"]');
  const mcpEndpointEl = root.querySelector('[data-role="mcp-endpoint"]');
  const mcpAddBtn = root.querySelector('[data-role="mcp-add"]');
  const mcpRefreshBtn = root.querySelector('[data-role="mcp-refresh"]');

  const skillsListEl = root.querySelector('[data-role="skills-list"]');
  const skillsReloadBtn = root.querySelector('[data-role="skills-reload"]');

  const netStatusEl = root.querySelector('[data-role="net-status"]');
  const netRefreshBtn = root.querySelector('[data-role="net-refresh"]');
  const netTsBtn = root.querySelector('[data-role="net-ts"]');
  const netWgBtn = root.querySelector('[data-role="net-wg"]');

  function notify(msg, level = "info") {
    if (typeof onStatusMessage === "function") onStatusMessage(msg, level);
  }

  function applyTierUi(info = {}) {
    const tier = ["green", "yellow", "red"].includes(String(info.tier || "").toLowerCase())
      ? String(info.tier).toLowerCase()
      : "green";
    if (tierEl) {
      tierEl.textContent = tier.toUpperCase();
      tierEl.className = `fg-tier-badge tier-${tier}`;
    }
    if (hwSummaryEl) {
      hwSummaryEl.textContent =
        info.summary ||
        `Tier ${tier.toUpperCase()} · ${info.ram_gb ? `${info.ram_gb} GB RAM` : "Auto-detected hardware profile"}`;
    }
    if (overrideCb && typeof (info.advisor_advanced_override ?? info.advanced_override) === "boolean") {
      overrideCb.checked = Boolean(info.advisor_advanced_override ?? info.advanced_override);
    }
  }

  async function loadHardwareTier() {
    try {
      const data = await apiJson("/api/v1/system/advisor");
      const gate = data?.recommendations?.best_overall?.gate_tier || data?.tier || "green";
      const ramGb = data?.hardware?.memory_gb || data?.ram_gb || "";
      applyTierUi({
        ...data,
        tier: gate,
        ram_gb: ramGb,
        advisor_advanced_override: data?.advanced_override,
      });
    } catch {
      applyTierUi({ tier: "green", summary: "Default local hardware gating active" });
    }
  }

  function renderMcpServers(servers = []) {
    if (!mcpListEl) return;
    mcpListEl.innerHTML = "";
    if (!servers.length) {
      const li = document.createElement("li");
      li.className = "fg-v4-list-empty";
      li.textContent = "No MCP servers configured.";
      mcpListEl.appendChild(li);
      return;
    }
    for (const srv of servers) {
      const li = document.createElement("li");
      li.className = "fg-v4-list-item";
      const nameSpan = document.createElement("span");
      nameSpan.textContent = `${srv.name || srv.id} (${srv.status || "ready"})`;
      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = "fg-mini-btn";
      toggleBtn.textContent = srv.enabled === false ? "Enable" : "Disable";
      toggleBtn.addEventListener("click", async () => {
        try {
          const nextEnabled = srv.enabled === false;
          await apiJson("/api/v1/mcp/servers", {
            method: "POST",
            body: JSON.stringify({
              id: srv.id || srv.name,
              name: srv.name || srv.id,
              enabled: nextEnabled,
              auto_sync: nextEnabled,
            }),
          });
          await loadMcpServers();
        } catch (err) {
          notify(err instanceof Error ? err.message : "Failed to toggle MCP server", "error");
        }
      });
      li.append(nameSpan, toggleBtn);
      mcpListEl.appendChild(li);
    }
  }

  async function loadMcpServers() {
    try {
      const data = await apiJson("/api/v1/mcp/servers");
      renderMcpServers(Array.isArray(data) ? data : data.servers || []);
    } catch {
      renderMcpServers([]);
    }
  }

  function renderSkills(skills = []) {
    if (!skillsListEl) return;
    skillsListEl.innerHTML = "";
    if (!skills.length) {
      const li = document.createElement("li");
      li.className = "fg-v4-list-empty";
      li.textContent = "No SKILL.md manifests discovered.";
      skillsListEl.appendChild(li);
      return;
    }
    for (const sk of skills) {
      const li = document.createElement("li");
      li.className = "fg-v4-list-item";
      const infoWrap = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = sk.name || sk.id;
      const desc = document.createElement("small");
      desc.textContent = sk.description ? ` — ${sk.description}` : "";
      infoWrap.append(title, desc);

      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = sk.enabled !== false;
      cb.addEventListener("change", async () => {
        try {
          const slug = sk.slug || sk.id || sk.name;
          await apiJson(`/api/v1/skills/${encodeURIComponent(slug)}`);
          notify(`Skill '${slug}' ${cb.checked ? "enabled" : "checked"}`, "info");
        } catch (err) {
          notify(err instanceof Error ? err.message : "Skill inspection failed", "error");
        }
      });
      li.append(infoWrap, cb);
      skillsListEl.appendChild(li);
    }
  }

  async function loadSkills() {
    try {
      const data = await apiJson("/api/v1/skills");
      renderSkills(Array.isArray(data) ? data : data.skills || []);
    } catch {
      renderSkills([]);
    }
  }

  async function loadContinuity() {
    try {
      const data = await apiJson("/api/v1/system/vpn");
      if (netStatusEl) {
        const tsIp = data.tailscale?.ip || data.tailscale_ip;
        const wgIp = data.wireguard?.interface || data.wireguard_ip;
        const ts = data.tailscale?.available || tsIp ? `Tailscale: ${tsIp || "ready"}` : "Tailscale: not installed";
        const wg = data.wireguard?.available || wgIp ? `WireGuard: ${wgIp || "ready"}` : "WireGuard: not installed";
        const mode = data.enabled ? "Continuity ON" : "Local LAN";
        netStatusEl.textContent = `${mode} · ${ts} · ${wg}`;
      }
    } catch {
      if (netStatusEl) netStatusEl.textContent = "Tailscale / WireGuard status unavailable (local LAN mode).";
    }
  }

  const onSaveHf = async () => {
    const token = String(hfInput?.value || "").trim();
    if (!token) return notify("Enter a HuggingFace token first", "warn");
    try {
      await apiJson("/api/v1/system/hf-token", { method: "POST", body: JSON.stringify({ hf_token: token }) });
      if (hfInput) hfInput.value = "";
      notify("Saved HuggingFace token", "info");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to save hf_token", "error");
    }
  };

  const onOverrideChange = async () => {
    const enabled = Boolean(overrideCb?.checked);
    try {
      if (typeof saveSetting === "function") {
        saveSetting({ advisor_advanced_override: enabled });
      } else {
        await apiJson("/api/v1/system/settings", {
          method: "PUT",
          body: JSON.stringify({ advisor_advanced_override: enabled }),
        });
      }
      await loadHardwareTier();
      notify(`Advanced tier override: ${enabled ? "ON" : "OFF"}`, "info");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to update advisor_advanced_override", "error");
    }
  };

  const onAddMcp = async () => {
    const name = String(mcpNameEl?.value || "").trim();
    const endpoint = String(mcpEndpointEl?.value || "").trim();
    if (!name || !endpoint) return notify("Provide MCP server name and endpoint/command", "warn");
    const serverId = name.toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "") || "mcp-server";
    const isHttp = /^https?:\/\//i.test(endpoint);
    try {
      await apiJson("/api/v1/mcp/servers", {
        method: "POST",
        body: JSON.stringify({
          id: serverId,
          name,
          transport: isHttp ? "http" : "stdio",
          ...(isHttp ? { url: endpoint } : { command: endpoint }),
        }),
      });
      if (mcpNameEl) mcpNameEl.value = "";
      if (mcpEndpointEl) mcpEndpointEl.value = "";
      await loadMcpServers();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to add MCP server", "error");
    }
  };

  const onReloadSkills = () => loadSkills();
  const onConnectTs = async () => {
    try {
      const res = await apiJson("/api/v1/system/vpn", {
        method: "POST",
        body: JSON.stringify({ enabled: true, provider: "tailscale" }),
      });
      notify(res.message || "Tailscale continuity enabled", "info");
      await loadContinuity();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Tailscale unavailable", "warn");
    }
  };
  const onToggleWg = async () => {
    try {
      const res = await apiJson("/api/v1/system/vpn", {
        method: "POST",
        body: JSON.stringify({ enabled: true, provider: "wireguard" }),
      });
      notify(res.message || "WireGuard continuity enabled", "info");
      await loadContinuity();
    } catch (err) {
      notify(err instanceof Error ? err.message : "WireGuard unavailable", "warn");
    }
  };

  saveHfBtn?.addEventListener("click", onSaveHf);
  overrideCb?.addEventListener("change", onOverrideChange);
  mcpAddBtn?.addEventListener("click", onAddMcp);
  mcpRefreshBtn?.addEventListener("click", loadMcpServers);
  skillsReloadBtn?.addEventListener("click", onReloadSkills);
  netRefreshBtn?.addEventListener("click", loadContinuity);
  netTsBtn?.addEventListener("click", onConnectTs);
  netWgBtn?.addEventListener("click", onToggleWg);

  loadHardwareTier();
  loadMcpServers();
  loadSkills();
  loadContinuity();

  return {
    refresh: () => Promise.all([loadHardwareTier(), loadMcpServers(), loadSkills(), loadContinuity()]),
    applyTierUi,
    destroy() {
      saveHfBtn?.removeEventListener("click", onSaveHf);
      overrideCb?.removeEventListener("change", onOverrideChange);
      mcpAddBtn?.removeEventListener("click", onAddMcp);
      mcpRefreshBtn?.removeEventListener("click", loadMcpServers);
      skillsReloadBtn?.removeEventListener("click", onReloadSkills);
      netRefreshBtn?.removeEventListener("click", loadContinuity);
      netTsBtn?.removeEventListener("click", onConnectTs);
      netWgBtn?.removeEventListener("click", onToggleWg);
      root.remove();
    },
  };
}
