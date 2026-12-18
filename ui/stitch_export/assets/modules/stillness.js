/**
 * Pure Stillness Mode controller.
 * Manages `localStorage.frogger_stillness`, `body.pure-stillness`,
 * checkbox toggle bindings, and immediate cancellation of active frog rituals.
 */

const STORAGE_KEY = "frogger_stillness";

function readStoredStillness() {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    return raw === "1" || raw === "true";
  } catch {
    return false;
  }
}

function writeStoredStillness(enabled) {
  try {
    window.localStorage.setItem(STORAGE_KEY, enabled ? "1" : "0");
  } catch {
    // Storage unavailable (private mode or restricted context)
  }
}

function resolveElement(target) {
  if (!target) return null;
  if (typeof target === "string") return document.querySelector(target);
  return target;
}

/**
 * Create a PureStillnessController instance.
 * Can be called with or without `new`.
 *
 * @param {Function|Object} saveSettingOrOpts
 *   Either `saveSettingFn(patch)` or `{ saveSetting, checkbox, onCancelRituals, onChange }`.
 */
export function PureStillnessController(saveSettingOrOpts = null) {
  const opts =
    typeof saveSettingOrOpts === "function"
      ? { saveSetting: saveSettingOrOpts }
      : saveSettingOrOpts || {};

  const saveSettingFn = typeof opts.saveSetting === "function" ? opts.saveSetting : null;
  const boundCheckboxes = new Set();
  const checkboxListeners = new Map();
  const cancelCallbacks = new Set();
  const changeCallbacks = new Set();

  if (typeof opts.onCancelRituals === "function") {
    cancelCallbacks.add(opts.onCancelRituals);
  }
  if (typeof opts.onChange === "function") {
    changeCallbacks.add(opts.onChange);
  }

  let enabled = readStoredStillness();

  function syncDomAndCheckboxes() {
    if (document.body) {
      document.body.classList.toggle("pure-stillness", enabled);
    }
    for (const cb of boundCheckboxes) {
      if (cb && "checked" in cb) {
        cb.checked = enabled;
      }
    }
  }

  function cancelActiveRituals() {
    for (const fn of cancelCallbacks) {
      try {
        fn();
      } catch {
        // Keep controller resilient against external callback errors
      }
    }
  }

  function setEnabled(nextValue, options = {}) {
    const next = Boolean(nextValue);
    const persist = options.persist !== false;
    const notify = options.notify !== false;
    const changed = enabled !== next;

    enabled = next;
    syncDomAndCheckboxes();

    if (enabled) {
      cancelActiveRituals();
    }

    if (persist) {
      writeStoredStillness(enabled);
      if (saveSettingFn) {
        try {
          saveSettingFn({ pure_stillness: enabled });
        } catch {
          // Ignore backend sync errors while keeping local state authoritative
        }
      }
    }

    if (notify && changed) {
      for (const fn of changeCallbacks) {
        try {
          fn(enabled);
        } catch {
          // Ignore listener errors
        }
      }
    }

    return enabled;
  }

  function bindCheckbox(elOrSelector) {
    const cb = resolveElement(elOrSelector);
    if (!cb) return () => {};

    boundCheckboxes.add(cb);
    cb.checked = enabled;

    const existing = checkboxListeners.get(cb);
    if (existing) {
      cb.removeEventListener("change", existing);
    }

    const onInputChange = (ev) => {
      setEnabled(Boolean(ev.target?.checked), { persist: true, notify: true });
    };
    cb.addEventListener("change", onInputChange);
    checkboxListeners.set(cb, onInputChange);

    return () => {
      cb.removeEventListener("change", onInputChange);
      checkboxListeners.delete(cb);
      boundCheckboxes.delete(cb);
    };
  }

  function onCancel(fn) {
    if (typeof fn !== "function") return () => {};
    cancelCallbacks.add(fn);
    return () => cancelCallbacks.delete(fn);
  }

  function onChange(fn) {
    if (typeof fn !== "function") return () => {};
    changeCallbacks.add(fn);
    return () => changeCallbacks.delete(fn);
  }

  function syncFromSettings(settings) {
    if (!settings || typeof settings.pure_stillness !== "boolean") return enabled;
    const next = Boolean(settings.pure_stillness);
    writeStoredStillness(next);
    return setEnabled(next, { persist: false, notify: true });
  }

  function destroy() {
    for (const [cb, listener] of checkboxListeners.entries()) {
      cb.removeEventListener("change", listener);
    }
    checkboxListeners.clear();
    boundCheckboxes.clear();
    cancelCallbacks.clear();
    changeCallbacks.clear();
  }

  // Apply initial persisted state immediately
  syncDomAndCheckboxes();
  if (opts.checkbox) {
    bindCheckbox(opts.checkbox);
  }

  return {
    isEnabled: () => enabled,
    setEnabled,
    toggle: () => setEnabled(!enabled, { persist: true, notify: true }),
    bindCheckbox,
    bindToggle: bindCheckbox,
    onCancel,
    registerRitualCanceller: onCancel,
    onChange,
    syncFromSettings,
    apply: syncDomAndCheckboxes,
    destroy,
  };
}
