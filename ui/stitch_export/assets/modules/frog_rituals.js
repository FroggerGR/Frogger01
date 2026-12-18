/**
 * Silent-Frog Rituals Scheduler & Extra Prop SVG Helpers.
 *
 * Strictly non-verbal: zero speech bubbles, zero captions, zero mouth animations.
 * Uses low-frequency setTimeout + GPU-composited CSS animations on #frog-actor.
 */

export const SILENT_FROG_RITUALS = [
  {
    id: "pond_stretch",
    activity: "stretching",
    prop: "none",
    glance_at_user: true,
    animClass: "frog-anim-stretching",
    durationMs: 6200,
  },
  {
    id: "tea_sip",
    activity: "sipping",
    prop: "teacup",
    glance_at_user: false,
    animClass: "frog-anim-sipping",
    durationMs: 7400,
  },
  {
    id: "firefly_meditation",
    activity: "meditating",
    prop: "fireflies",
    glance_at_user: false,
    animClass: "frog-anim-meditating",
    durationMs: 8500,
  },
  {
    id: "stargazing",
    activity: "stargazing",
    prop: "constellation",
    glance_at_user: false,
    animClass: "frog-anim-stargazing",
    durationMs: 8000,
  },
  {
    id: "prism_inspect",
    activity: "puzzled",
    prop: "crystal_prism",
    glance_at_user: true,
    animClass: "frog-anim-puzzled",
    durationMs: 6800,
  },
  {
    id: "origami_inspect",
    activity: "nodding",
    prop: "origami",
    glance_at_user: true,
    animClass: "frog-anim-nodding",
    durationMs: 6600,
  },
  {
    id: "leaf_umbrella_peek",
    activity: "peeking",
    prop: "leaf_umbrella",
    glance_at_user: true,
    animClass: "frog-anim-peeking",
    durationMs: 6800,
  },
  {
    id: "binoculars_watch",
    activity: "curious",
    prop: "binoculars",
    glance_at_user: true,
    animClass: "frog-anim-curious",
    durationMs: 7000,
  },
  {
    id: "boom_mic_sway",
    activity: "listening",
    prop: "boom_mic",
    glance_at_user: false,
    animClass: "frog-anim-listening",
    durationMs: 7400,
  },
];

function isPureStillnessActive() {
  return Boolean(document.body && document.body.classList.contains("pure-stillness"));
}

function buildPalette(pal) {
  return {
    ink: "#162212",
    accent: "var(--fg-accent, #74C69D)",
    cyan: "var(--fg-cyan, #6BC4B8)",
    metal: "#C9D1D9",
    dark: "#1A212B",
    warm: "#FFF3B0",
    orange: "#FFAB40",
    leaf: "#65A847",
    leafLight: "#9AD46E",
    paper: "#E6EDF3",
    ...(pal || {}),
  };
}

/**
 * Render extra SVG props & subtle GPU-composited effect layers for the 128x128 #frog-actor viewBox.
 * Supports `binoculars`, `boom_mic`, and ritual effect props (`fireflies`, `teacup`,
 * `constellation`, `crystal_prism`, `leaf_umbrella`, `origami`).
 *
 * @param {string} prop
 * @param {Object} [pal]
 * @returns {string}
 */
export function renderExtraPropSvg(prop, pal = null) {
  const p = buildPalette(pal);

  if (prop === "binoculars") {
    return `
      <g class="frog-props frog-binoculars-scan">
        <rect x="86" y="66" width="13" height="19" rx="4" fill="${p.dark}" stroke="${p.ink}" stroke-width="1.8"/>
        <rect x="102" y="66" width="13" height="19" rx="4" fill="${p.dark}" stroke="${p.ink}" stroke-width="1.8"/>
        <rect x="97" y="71" width="7" height="5" rx="1.5" fill="${p.metal}" stroke="${p.ink}" stroke-width="1.3"/>
        <circle cx="92.5" cy="70.5" r="3.4" fill="rgba(107,196,184,0.34)" stroke="${p.cyan}" stroke-width="1.5"/>
        <circle cx="108.5" cy="70.5" r="3.4" fill="rgba(107,196,184,0.34)" stroke="${p.cyan}" stroke-width="1.5"/>
        <circle cx="91.4" cy="69.4" r="1.1" fill="#FFFFFF" opacity="0.85"/>
        <circle cx="107.4" cy="69.4" r="1.1" fill="#FFFFFF" opacity="0.85"/>
      </g>`;
  }

  if (prop === "boom_mic") {
    return `
      <g class="frog-props frog-boom-sway">
        <path d="M118 96 L112 58 L95 48" fill="none" stroke="${p.metal}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>
        <circle cx="112" cy="58" r="2.6" fill="${p.dark}" stroke="${p.cyan}" stroke-width="1.4"/>
        <rect x="86" y="42" width="12" height="8" rx="4" fill="${p.dark}" stroke="${p.accent}" stroke-width="1.7" transform="rotate(-18 92 46)"/>
        <path class="frog-wave-arc" d="M82 37 Q78 42 81 48" fill="none" stroke="${p.cyan}" stroke-width="1.6" stroke-linecap="round" opacity="0.82"/>
      </g>`;
  }

  if (prop === "fireflies") {
    return `
      <g class="frog-firefly-drift">
        <circle class="frog-firefly" cx="22" cy="48" r="2.5" fill="${p.accent}"/>
        <circle class="frog-firefly" style="animation-delay:0.45s" cx="106" cy="42" r="2.3" fill="${p.warm}"/>
        <circle class="frog-firefly" style="animation-delay:0.9s" cx="27" cy="84" r="2.1" fill="${p.warm}"/>
        <circle class="frog-firefly" style="animation-delay:1.3s" cx="107" cy="81" r="2.4" fill="${p.accent}"/>
      </g>`;
  }

  if (prop === "teacup") {
    return `
      <g class="frog-props">
        <path class="frog-steam-rise" d="M97 65 Q95 60 98 55" fill="none" stroke="${p.paper}" stroke-width="1.6" stroke-linecap="round" opacity="0.8"/>
        <path class="frog-steam-rise" style="animation-delay:0.55s" d="M104 64 Q106 59 103 54" fill="none" stroke="${p.paper}" stroke-width="1.6" stroke-linecap="round" opacity="0.7"/>
        <path d="M92 69 H110 V79 C110 84 106 86 101 86 C96 86 92 84 92 79 Z" fill="${p.paper}" stroke="${p.ink}" stroke-width="1.8"/>
        <path d="M110 72 C115 72 115 80 110 80" fill="none" stroke="${p.paper}" stroke-width="2.2" stroke-linecap="round"/>
        <ellipse cx="101" cy="87" rx="11" ry="2.4" fill="${p.leafLight}" stroke="${p.ink}" stroke-width="1.4"/>
      </g>`;
  }

  if (prop === "constellation") {
    return `
      <g class="frog-twinkle">
        <polyline points="18,26 36,16 62,14 90,18 110,28" fill="none" stroke="${p.cyan}" stroke-width="1.2" stroke-dasharray="3 3" opacity="0.72"/>
        <circle cx="18" cy="26" r="2.1" fill="${p.warm}"/>
        <circle cx="36" cy="16" r="2.5" fill="${p.accent}"/>
        <circle cx="62" cy="14" r="2.1" fill="${p.warm}"/>
        <circle cx="90" cy="18" r="2.5" fill="${p.cyan}"/>
        <circle cx="110" cy="28" r="2.1" fill="${p.warm}"/>
      </g>`;
  }

  if (prop === "crystal_prism") {
    return `
      <g class="frog-props frog-prism-shimmer">
        <polygon points="102,58 113,80 91,80" fill="rgba(107,196,184,0.22)" stroke="${p.cyan}" stroke-width="1.8" stroke-linejoin="round"/>
        <line x1="102" y1="58" x2="104" y2="80" stroke="#FFFFFF" stroke-width="1.2" opacity="0.72"/>
        <line x1="109" y1="68" x2="122" y2="63" stroke="${p.orange}" stroke-width="1.8" stroke-linecap="round"/>
        <line x1="110" y1="71" x2="123" y2="71" stroke="${p.accent}" stroke-width="1.8" stroke-linecap="round"/>
        <line x1="111" y1="74" x2="122" y2="78" stroke="${p.cyan}" stroke-width="1.8" stroke-linecap="round"/>
      </g>`;
  }

  if (prop === "leaf_umbrella") {
    return `
      <g class="frog-props frog-leaf-sway">
        <line x1="102" y1="54" x2="102" y2="86" stroke="${p.leaf}" stroke-width="2.4" stroke-linecap="round"/>
        <path d="M84 56 Q102 36 120 56 Q102 52 84 56 Z" fill="${p.leaf}" stroke="${p.ink}" stroke-width="1.8" stroke-linejoin="round"/>
        <line x1="102" y1="45" x2="102" y2="54" stroke="${p.leafLight}" stroke-width="1.5"/>
      </g>`;
  }

  if (prop === "origami") {
    return `
      <g class="frog-props frog-prop-float">
        <polygon points="91,76 104,61 117,71 105,83" fill="${p.paper}" stroke="${p.ink}" stroke-width="1.6" stroke-linejoin="round"/>
        <line x1="91" y1="76" x2="117" y2="71" stroke="${p.cyan}" stroke-width="1.3"/>
        <line x1="104" y1="61" x2="105" y2="83" stroke="#8B98A9" stroke-width="1.2"/>
      </g>`;
  }

  return "";
}

/**
 * Low-frequency scheduler for silent idle frog rituals.
 * Can be invoked with or without `new`.
 *
 * @param {Object} opts
 * @param {Function} [opts.canRun] - Returns true when idle rituals are allowed to run.
 * @param {Function} [opts.applyPose] - Called with `{ activity, prop, glance_at_user, ritualId }`.
 * @param {Function} [opts.onRevert] - Called when the active ritual finishes or is cancelled.
 * @param {number} [opts.minDelayMs=20000]
 * @param {number} [opts.maxDelayMs=38000]
 */
export function FrogRitualScheduler({
  canRun = () => true,
  applyPose = null,
  onRevert = null,
  minDelayMs = 20000,
  maxDelayMs = 38000,
} = {}) {
  let running = false;
  let scheduleTimer = null;
  let revertTimer = null;
  let activeRitual = null;
  let lastIndex = -1;

  function clearTimers() {
    if (scheduleTimer !== null) {
      clearTimeout(scheduleTimer);
      scheduleTimer = null;
    }
    if (revertTimer !== null) {
      clearTimeout(revertTimer);
      revertTimer = null;
    }
  }

  function decorateActor(ritual) {
    const actor = document.getElementById("frog-actor");
    if (!actor) return;
    if (ritual) {
      actor.dataset.frogRitual = ritual.id;
      if (ritual.animClass) {
        actor.classList.add(ritual.animClass);
      }
    } else {
      delete actor.dataset.frogRitual;
    }
  }

  function pickNextRitual(ritualId = null) {
    if (ritualId) {
      const found = SILENT_FROG_RITUALS.find((r) => r.id === ritualId);
      if (found) return found;
    }
    let idx = Math.floor(Math.random() * SILENT_FROG_RITUALS.length);
    if (idx === lastIndex && SILENT_FROG_RITUALS.length > 1) {
      idx = (idx + 1) % SILENT_FROG_RITUALS.length;
    }
    lastIndex = idx;
    return SILENT_FROG_RITUALS[idx];
  }

  function revertActive() {
    if (revertTimer !== null) {
      clearTimeout(revertTimer);
      revertTimer = null;
    }
    if (!activeRitual) return;
    activeRitual = null;
    decorateActor(null);
    if (typeof onRevert === "function") {
      try {
        onRevert();
      } catch {
        // Keep scheduler resilient
      }
    }
  }

  function scheduleNext() {
    if (!running || isPureStillnessActive()) return;
    if (scheduleTimer !== null) clearTimeout(scheduleTimer);
    const span = Math.max(1000, maxDelayMs - minDelayMs);
    const delay = minDelayMs + Math.floor(Math.random() * span);
    scheduleTimer = setTimeout(() => {
      scheduleTimer = null;
      if (!running) return;
      if (!isPureStillnessActive() && (!canRun || canRun())) {
        triggerNow();
      } else {
        scheduleNext();
      }
    }, delay);
  }

  function triggerNow(ritualId = null) {
    if (isPureStillnessActive()) {
      cancel();
      return null;
    }
    if (canRun && !canRun()) {
      if (running) scheduleNext();
      return null;
    }

    revertActive();
    const ritual = pickNextRitual(ritualId);
    activeRitual = ritual;

    if (typeof applyPose === "function") {
      try {
        applyPose({
          activity: ritual.activity,
          prop: ritual.prop,
          glance_at_user: Boolean(ritual.glance_at_user),
          ritualId: ritual.id,
        });
      } catch {
        // Continue safely
      }
    }
    // Decorate after applyPose in case applyPose replaced the #frog-actor SVG node
    decorateActor(ritual);

    revertTimer = setTimeout(() => {
      revertTimer = null;
      revertActive();
      if (running) scheduleNext();
    }, ritual.durationMs);

    return ritual;
  }

  function start() {
    if (isPureStillnessActive()) return false;
    if (running) return true;
    running = true;
    scheduleNext();
    return true;
  }

  function cancel() {
    clearTimers();
    revertActive();
  }

  function stop() {
    running = false;
    cancel();
  }

  return {
    start,
    stop,
    cancel,
    triggerNow,
    isRunning: () => running,
    isActive: () => activeRitual !== null,
    currentRitual: () => activeRitual,
    listRituals: () => SILENT_FROG_RITUALS.slice(),
    destroy: stop,
  };
}
