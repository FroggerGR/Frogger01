/**
 * Motion Studio Control Pane & Disposable 3D CAD Viewer Pane.
 * Zero frameworks, zero bundlers, zero persistent WebGL (0 MB VRAM when closed).
 */

function clampNum(val, min, max, fallback) {
  const n = Number(val);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(max, Math.max(min, n));
}

function escapeText(value) {
  return String(value ?? "");
}

/**
 * Mount a live Motion Studio parameter pane (`title`, `accent`, `fps`, `duration_sec`, `speed`)
 * with an MP4 Re-render action.
 *
 * @param {HTMLElement} containerEl
 * @param {Object} opts
 * @param {Object} [opts.params]
 * @param {Function} [opts.onRerender]
 */
export function mountMotionControlPane(containerEl, { params = {}, onRerender = null } = {}) {
  if (!containerEl) {
    throw new Error("mountMotionControlPane requires a valid containerEl");
  }

  const state = {
    title: String(params.title ?? "Frogger Motion Scene"),
    accent: String(params.accent ?? "#74C69D"),
    fps: clampNum(params.fps, 12, 60, 30),
    duration_sec: clampNum(params.duration_sec, 1, 60, 6),
    speed: clampNum(params.speed, 0.25, 3.0, 1.0),
    videoUrl: params.videoUrl || params.mp4_url || "",
  };

  const pane = document.createElement("div");
  pane.className = "fg-motion-pane";

  pane.innerHTML = `
    <div class="fg-motion-head">
      <div class="fg-motion-title-group">
        <strong>Motion Studio Controls</strong>
        <span class="fg-motion-badge" data-role="status">Ready</span>
      </div>
      <button type="button" class="fg-pill primary" data-role="rerender">Re-render MP4</button>
    </div>
    <div class="fg-motion-grid">
      <label class="fg-motion-field fg-motion-field-wide">
        <span>Scene Title</span>
        <input type="text" class="fg-input" data-field="title" maxlength="120" />
      </label>
      <label class="fg-motion-field">
        <span>Accent</span>
        <div class="fg-motion-color-row">
          <input type="color" class="fg-motion-color" data-field="accent" />
          <code data-readout="accent"></code>
        </div>
      </label>
      <label class="fg-motion-field">
        <span>FPS <strong data-readout="fps"></strong></span>
        <input type="range" min="12" max="60" step="1" data-field="fps" />
      </label>
      <label class="fg-motion-field">
        <span>Duration (s) <strong data-readout="duration_sec"></strong></span>
        <input type="range" min="1" max="30" step="0.5" data-field="duration_sec" />
      </label>
      <label class="fg-motion-field">
        <span>Speed <strong data-readout="speed"></strong></span>
        <input type="range" min="0.25" max="3.0" step="0.05" data-field="speed" />
      </label>
    </div>
    <div class="fg-motion-preview-wrap" data-role="preview-wrap" hidden>
      <video class="fg-motion-video" data-role="video" controls playsinline preload="metadata"></video>
    </div>
  `;

  containerEl.innerHTML = "";
  containerEl.appendChild(pane);

  const titleInput = pane.querySelector('[data-field="title"]');
  const accentInput = pane.querySelector('[data-field="accent"]');
  const fpsInput = pane.querySelector('[data-field="fps"]');
  const durationInput = pane.querySelector('[data-field="duration_sec"]');
  const speedInput = pane.querySelector('[data-field="speed"]');
  const rerenderBtn = pane.querySelector('[data-role="rerender"]');
  const statusEl = pane.querySelector('[data-role="status"]');
  const previewWrap = pane.querySelector('[data-role="preview-wrap"]');
  const videoEl = pane.querySelector('[data-role="video"]');

  const readouts = {
    accent: pane.querySelector('[data-readout="accent"]'),
    fps: pane.querySelector('[data-readout="fps"]'),
    duration_sec: pane.querySelector('[data-readout="duration_sec"]'),
    speed: pane.querySelector('[data-readout="speed"]'),
  };

  function syncUi() {
    if (titleInput) titleInput.value = state.title;
    if (accentInput) accentInput.value = /^#[0-9a-f]{6}$/i.test(state.accent) ? state.accent : "#74C69D";
    if (fpsInput) fpsInput.value = String(state.fps);
    if (durationInput) durationInput.value = String(state.duration_sec);
    if (speedInput) speedInput.value = String(state.speed);

    if (readouts.accent) readouts.accent.textContent = state.accent;
    if (readouts.fps) readouts.fps.textContent = `${state.fps} fps`;
    if (readouts.duration_sec) readouts.duration_sec.textContent = `${state.duration_sec}s`;
    if (readouts.speed) readouts.speed.textContent = `${state.speed.toFixed(2)}×`;

    if (previewWrap && videoEl) {
      if (state.videoUrl) {
        previewWrap.hidden = false;
        if (videoEl.getAttribute("src") !== state.videoUrl) {
          videoEl.setAttribute("src", state.videoUrl);
        }
      } else {
        previewWrap.hidden = true;
      }
    }
  }

  function setStatus(text, isError = false) {
    if (!statusEl) return;
    statusEl.textContent = escapeText(text);
    statusEl.classList.toggle("is-error", Boolean(isError));
  }

  function onInputChange() {
    state.title = String(titleInput?.value ?? "").trim() || "Frogger Motion Scene";
    state.accent = String(accentInput?.value ?? "#74C69D");
    state.fps = clampNum(fpsInput?.value, 12, 60, 30);
    state.duration_sec = clampNum(durationInput?.value, 1, 60, 6);
    state.speed = clampNum(speedInput?.value, 0.25, 3.0, 1.0);
    syncUi();
  }

  const inputs = [titleInput, accentInput, fpsInput, durationInput, speedInput].filter(Boolean);
  for (const input of inputs) {
    input.addEventListener("input", onInputChange);
  }

  let destroyed = false;
  async function handleRerender() {
    if (destroyed || !rerenderBtn) return;
    rerenderBtn.disabled = true;
    rerenderBtn.textContent = "Rendering…";
    setStatus("Rendering MP4…");

    const payload = {
      title: state.title,
      accent: state.accent,
      fps: state.fps,
      duration_sec: state.duration_sec,
      speed: state.speed,
    };

    try {
      let result = null;
      if (typeof onRerender === "function") {
        result = await onRerender(payload);
      } else {
        const res = await fetch("/api/v1/sandbox/motion/render", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        result = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(result.detail || result.error || `HTTP ${res.status}`);
        }
      }
      if (destroyed) return;
      const nextUrl = result?.mp4_url || result?.video_url || result?.videoUrl || result?.url || "";
      if (nextUrl) {
        state.videoUrl = nextUrl;
        syncUi();
      }
      setStatus(result?.status === "unavailable" ? "Manim/Remotion missing" : "Rendered");
    } catch (err) {
      if (!destroyed) {
        setStatus(err instanceof Error ? err.message : "Render failed", true);
      }
    } finally {
      if (!destroyed && rerenderBtn) {
        rerenderBtn.disabled = false;
        rerenderBtn.textContent = "Re-render MP4";
      }
    }
  }

  if (rerenderBtn) {
    rerenderBtn.addEventListener("click", handleRerender);
  }

  syncUi();

  function destroy() {
    destroyed = true;
    for (const input of inputs) {
      input.removeEventListener("input", onInputChange);
    }
    if (rerenderBtn) {
      rerenderBtn.removeEventListener("click", handleRerender);
    }
    if (videoEl) {
      videoEl.pause();
      videoEl.removeAttribute("src");
      videoEl.load();
    }
    pane.remove();
  }

  return {
    getParams: () => ({
      title: state.title,
      accent: state.accent,
      fps: state.fps,
      duration_sec: state.duration_sec,
      speed: state.speed,
    }),
    setParams(patch = {}) {
      Object.assign(state, patch);
      state.fps = clampNum(state.fps, 12, 60, 30);
      state.duration_sec = clampNum(state.duration_sec, 1, 60, 6);
      state.speed = clampNum(state.speed, 0.25, 3.0, 1.0);
      syncUi();
    },
    destroy,
  };
}

// --- Lightweight Zero-VRAM 3D Mesh Parsers (.stl / .obj) ---

function normalizeMesh(triangles) {
  if (!triangles.length) {
    return { triangles: [], radius: 1, bounds: { x: 0, y: 0, z: 0 } };
  }
  let minX = Infinity;
  let minY = Infinity;
  let minZ = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  let maxZ = -Infinity;

  for (const tri of triangles) {
    for (let i = 0; i < 9; i += 3) {
      const x = tri[i];
      const y = tri[i + 1];
      const z = tri[i + 2];
      if (x < minX) minX = x;
      if (y < minY) minY = y;
      if (z < minZ) minZ = z;
      if (x > maxX) maxX = x;
      if (y > maxY) maxY = y;
      if (z > maxZ) maxZ = z;
    }
  }

  const cx = (minX + maxX) * 0.5;
  const cy = (minY + maxY) * 0.5;
  const cz = (minZ + maxZ) * 0.5;
  const dx = maxX - minX;
  const dy = maxY - minY;
  const dz = maxZ - minZ;
  const radius = Math.max(0.0001, Math.hypot(dx, dy, dz) * 0.5);

  const normalized = new Array(triangles.length);
  for (let t = 0; t < triangles.length; t += 1) {
    const src = triangles[t];
    const out = new Float32Array(9);
    for (let i = 0; i < 9; i += 3) {
      out[i] = (src[i] - cx) / radius;
      out[i + 1] = (src[i + 1] - cy) / radius;
      out[i + 2] = (src[i + 2] - cz) / radius;
    }
    normalized[t] = out;
  }

  return {
    triangles: normalized,
    radius,
    bounds: { x: dx, y: dy, z: dz },
  };
}

function parseAsciiStl(text) {
  const triangles = [];
  const vertexRe = /vertex\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)/g;
  let verts = [];
  let match;
  while ((match = vertexRe.exec(text)) !== null) {
    verts.push(Number(match[1]), Number(match[2]), Number(match[3]));
    if (verts.length === 9) {
      triangles.push(verts);
      verts = [];
    }
  }
  return normalizeMesh(triangles);
}

function parseBinaryStl(buffer) {
  if (buffer.byteLength < 84) return normalizeMesh([]);
  const view = new DataView(buffer);
  const count = view.getUint32(80, true);
  const maxPossible = Math.floor((buffer.byteLength - 84) / 50);
  const triCount = Math.min(count, maxPossible, 35000);
  const triangles = new Array(triCount);
  let offset = 84;
  for (let i = 0; i < triCount; i += 1) {
    const vOffset = offset + 12;
    triangles[i] = [
      view.getFloat32(vOffset, true),
      view.getFloat32(vOffset + 4, true),
      view.getFloat32(vOffset + 8, true),
      view.getFloat32(vOffset + 12, true),
      view.getFloat32(vOffset + 16, true),
      view.getFloat32(vOffset + 20, true),
      view.getFloat32(vOffset + 24, true),
      view.getFloat32(vOffset + 28, true),
      view.getFloat32(vOffset + 32, true),
    ];
    offset += 50;
  }
  return normalizeMesh(triangles);
}

function parseStl(buffer) {
  const bytes = new Uint8Array(buffer);
  const headerSlice = new TextDecoder("utf-8", { fatal: false }).decode(bytes.subarray(0, 128));
  if (headerSlice.trimStart().startsWith("solid")) {
    const fullText = new TextDecoder("utf-8", { fatal: false }).decode(bytes);
    if (fullText.includes("facet normal") && fullText.includes("vertex")) {
      return parseAsciiStl(fullText);
    }
  }
  return parseBinaryStl(buffer);
}

function parseObj(text) {
  const vertices = [];
  const triangles = [];
  const lines = text.split(/\r?\n/);
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    if (line.startsWith("v ")) {
      const parts = line.split(/\s+/);
      if (parts.length >= 4) {
        vertices.push([Number(parts[1]), Number(parts[2]), Number(parts[3])]);
      }
    } else if (line.startsWith("f ")) {
      const parts = line.split(/\s+/).slice(1);
      const idxs = parts
        .map((p) => {
          const rawIdx = parseInt(p.split("/")[0], 10);
          return rawIdx < 0 ? vertices.length + rawIdx : rawIdx - 1;
        })
        .filter((idx) => Number.isInteger(idx) && idx >= 0 && idx < vertices.length);
      for (let i = 1; i + 1 < idxs.length; i += 1) {
        const a = vertices[idxs[0]];
        const b = vertices[idxs[i]];
        const c = vertices[idxs[i + 1]];
        triangles.push([a[0], a[1], a[2], b[0], b[1], b[2], c[0], c[1], c[2]]);
      }
    }
  }
  return normalizeMesh(triangles);
}

function createFallbackPrismMesh() {
  // Clean geometric octahedron fallback when no binary mesh URL is loaded yet
  const pts = [
    [0, 1, 0],
    [1, 0, 0],
    [0, 0, 1],
    [-1, 0, 0],
    [0, 0, -1],
    [0, -1, 0],
  ];
  const faces = [
    [0, 1, 2],
    [0, 2, 3],
    [0, 3, 4],
    [0, 4, 1],
    [5, 2, 1],
    [5, 3, 2],
    [5, 4, 3],
    [5, 1, 4],
  ];
  return normalizeMesh(faces.map(([a, b, c]) => [...pts[a], ...pts[b], ...pts[c]]));
}

/**
 * Mount a zero-VRAM interactive 3D CAD viewer pane.
 * Allocates an on-demand 2D-projected 3D canvas ONLY while open and disposes
 * all buffers, listeners, and canvas backing stores immediately on close.
 *
 * @param {HTMLElement} containerEl
 * @param {Object} opts
 * @param {string} [opts.assetUrl]
 * @param {Function} [opts.onClose]
 */
export function mountCadViewerPane(containerEl, { assetUrl = "", onClose = null } = {}) {
  if (!containerEl) {
    throw new Error("mountCadViewerPane requires a valid containerEl");
  }

  const pane = document.createElement("div");
  pane.className = "fg-cad-pane";

  pane.innerHTML = `
    <div class="fg-cad-head">
      <div class="fg-cad-title-group">
        <strong>CAD 3D Preview</strong>
        <span class="fg-cad-meta" data-role="meta">0 MB VRAM · Interactive Orbit</span>
      </div>
      <div class="fg-cad-actions">
        <button type="button" class="fg-mini-btn" data-role="wireframe">Wireframe</button>
        <button type="button" class="fg-mini-btn" data-role="reset">Reset View</button>
        <button type="button" class="fg-mini-btn" data-role="close" aria-label="Close CAD viewer">Close ✕</button>
      </div>
    </div>
    <div class="fg-cad-canvas-wrap" data-role="wrap">
      <canvas class="fg-cad-canvas" data-role="canvas"></canvas>
      <div class="fg-cad-status" data-role="status"></div>
    </div>
  `;

  containerEl.innerHTML = "";
  containerEl.appendChild(pane);

  const canvas = pane.querySelector('[data-role="canvas"]');
  const wrap = pane.querySelector('[data-role="wrap"]');
  const metaEl = pane.querySelector('[data-role="meta"]');
  const statusEl = pane.querySelector('[data-role="status"]');
  const wireBtn = pane.querySelector('[data-role="wireframe"]');
  const resetBtn = pane.querySelector('[data-role="reset"]');
  const closeBtn = pane.querySelector('[data-role="close"]');

  let ctx = canvas.getContext("2d");
  let mesh = createFallbackPrismMesh();
  let yaw = 0.65;
  let pitch = 0.42;
  let zoom = 1.0;
  let wireframe = false;
  let dragging = false;
  let lastX = 0;
  let lastY = 0;
  let disposed = false;
  let fetchController = null;
  let drawQueued = false;

  function setStatus(text) {
    if (!statusEl) return;
    statusEl.textContent = escapeText(text);
    statusEl.hidden = !text;
  }

  function resizeCanvas() {
    if (disposed || !canvas || !wrap) return;
    const rect = wrap.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(240, Math.floor(rect.width || 480));
    const h = Math.max(200, Math.floor(rect.height || 300));
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
    if (ctx) {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    requestDraw();
  }

  function drawScene() {
    drawQueued = false;
    if (disposed || !ctx || !canvas) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = canvas.width / dpr;
    const h = canvas.height / dpr;
    if (w <= 0 || h <= 0) return;

    const styles = getComputedStyle(document.documentElement);
    const bg = styles.getPropertyValue("--fg-code-bg").trim() || "#161616";
    const accent = styles.getPropertyValue("--fg-accent").trim() || "#74C69D";
    const cyan = styles.getPropertyValue("--fg-cyan").trim() || "#6BC4B8";
    const border = styles.getPropertyValue("--fg-border").trim() || "#303030";

    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    const cx = w * 0.5;
    const cy = h * 0.52;
    const scale = Math.min(w, h) * 0.36 * zoom;

    const cosY = Math.cos(yaw);
    const sinY = Math.sin(yaw);
    const cosP = Math.cos(pitch);
    const sinP = Math.sin(pitch);

    function project(x, y, z) {
      const rx = x * cosY - z * sinY;
      const rz1 = x * sinY + z * cosY;
      const ry = y * cosP - rz1 * sinP;
      const rz = y * sinP + rz1 * cosP;
      const depth = 3.2 / Math.max(0.6, 3.2 - rz);
      return [cx + rx * scale * depth, cy - ry * scale * depth, rz];
    }

    // Subtle reference floor grid
    ctx.strokeStyle = border;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let g = -1; g <= 1; g += 0.5) {
      const a = project(g, -0.85, -1);
      const b = project(g, -0.85, 1);
      ctx.moveTo(a[0], a[1]);
      ctx.lineTo(b[0], b[1]);
      const c = project(-1, -0.85, g);
      const d = project(1, -0.85, g);
      ctx.moveTo(c[0], c[1]);
      ctx.lineTo(d[0], d[1]);
    }
    ctx.stroke();

    const projected = [];
    const tris = mesh.triangles || [];
    for (let i = 0; i < tris.length; i += 1) {
      const t = tris[i];
      const p0 = project(t[0], t[1], t[2]);
      const p1 = project(t[3], t[4], t[5]);
      const p2 = project(t[6], t[7], t[8]);

      const ux = p1[0] - p0[0];
      const uy = p1[1] - p0[1];
      const vx = p2[0] - p0[0];
      const vy = p2[1] - p0[1];
      const crossZ = ux * vy - uy * vx;
      if (!wireframe && crossZ > 0) continue; // Back-face cull in solid mode

      const avgZ = (p0[2] + p1[2] + p2[2]) / 3;
      const shade = Math.max(0.25, Math.min(1.0, 0.55 + (avgZ * 0.25)));
      projected.push({ p0, p1, p2, avgZ, shade });
    }

    projected.sort((a, b) => a.avgZ - b.avgZ);

    for (const face of projected) {
      ctx.beginPath();
      ctx.moveTo(face.p0[0], face.p0[1]);
      ctx.lineTo(face.p1[0], face.p1[1]);
      ctx.lineTo(face.p2[0], face.p2[1]);
      ctx.closePath();

      if (!wireframe) {
        ctx.fillStyle = accent;
        ctx.globalAlpha = 0.25 + face.shade * 0.45;
        ctx.fill();
        ctx.globalAlpha = 0.55;
        ctx.strokeStyle = cyan;
        ctx.lineWidth = 0.85;
        ctx.stroke();
        ctx.globalAlpha = 1;
      } else {
        ctx.strokeStyle = cyan;
        ctx.lineWidth = 1;
        ctx.stroke();
      }
    }
  }

  function requestDraw() {
    if (disposed || drawQueued) return;
    drawQueued = true;
    setTimeout(drawScene, 16);
  }

  async function loadAsset(url) {
    if (disposed) return;
    if (fetchController) {
      fetchController.abort();
      fetchController = null;
    }
    if (!url) {
      mesh = createFallbackPrismMesh();
      setStatus("Preview primitive (no asset URL)");
      requestDraw();
      return;
    }

    fetchController = new AbortController();
    setStatus("Loading CAD mesh…");
    try {
      const res = await fetch(url, { signal: fetchController.signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const lower = url.toLowerCase();
      if (lower.endsWith(".obj")) {
        const text = await res.text();
        mesh = parseObj(text);
      } else {
        const buf = await res.arrayBuffer();
        mesh = parseStl(buf);
      }
      if (!mesh.triangles.length) {
        mesh = createFallbackPrismMesh();
        setStatus("Parsed 0 facets · showing reference geometry");
      } else {
        const b = mesh.bounds;
        if (metaEl) {
          metaEl.textContent = `${mesh.triangles.length} tris · ${b.x.toFixed(1)}×${b.y.toFixed(1)}×${b.z.toFixed(1)} · 0 MB VRAM`;
        }
        setStatus("");
      }
      requestDraw();
    } catch (err) {
      if (err?.name === "AbortError" || disposed) return;
      mesh = createFallbackPrismMesh();
      setStatus(`CAD preview unavailable (${err.message})`);
      requestDraw();
    }
  }

  function onPointerDown(ev) {
    dragging = true;
    lastX = ev.clientX;
    lastY = ev.clientY;
    canvas.setPointerCapture?.(ev.pointerId);
  }
  function onPointerMove(ev) {
    if (!dragging || disposed) return;
    const dx = ev.clientX - lastX;
    const dy = ev.clientY - lastY;
    lastX = ev.clientX;
    lastY = ev.clientY;
    yaw += dx * 0.012;
    pitch = Math.max(-1.45, Math.min(1.45, pitch + dy * 0.012));
    requestDraw();
  }
  function onPointerUp(ev) {
    dragging = false;
    canvas.releasePointerCapture?.(ev.pointerId);
  }
  function onWheel(ev) {
    ev.preventDefault();
    zoom = Math.max(0.4, Math.min(3.0, zoom * (ev.deltaY > 0 ? 0.92 : 1.09)));
    requestDraw();
  }
  function onToggleWireframe() {
    wireframe = !wireframe;
    wireBtn?.classList.toggle("active", wireframe);
    requestDraw();
  }
  function onResetView() {
    yaw = 0.65;
    pitch = 0.42;
    zoom = 1.0;
    requestDraw();
  }

  function dispose() {
    if (disposed) return;
    disposed = true;
    if (fetchController) {
      fetchController.abort();
      fetchController = null;
    }
    canvas.removeEventListener("pointerdown", onPointerDown);
    canvas.removeEventListener("pointermove", onPointerMove);
    canvas.removeEventListener("pointerup", onPointerUp);
    canvas.removeEventListener("pointercancel", onPointerUp);
    canvas.removeEventListener("wheel", onWheel);
    window.removeEventListener("resize", resizeCanvas);
    wireBtn?.removeEventListener("click", onToggleWireframe);
    resetBtn?.removeEventListener("click", onResetView);
    closeBtn?.removeEventListener("click", handleCloseClick);

    // Release mesh buffers & backing canvas surface (0 MB VRAM)
    mesh = { triangles: [], radius: 1, bounds: { x: 0, y: 0, z: 0 } };
    ctx = null;
    canvas.width = 0;
    canvas.height = 0;
    pane.remove();
    containerEl.innerHTML = "";
  }

  function handleCloseClick() {
    dispose();
    if (typeof onClose === "function") {
      onClose();
    }
  }

  canvas.addEventListener("pointerdown", onPointerDown);
  canvas.addEventListener("pointermove", onPointerMove);
  canvas.addEventListener("pointerup", onPointerUp);
  canvas.addEventListener("pointercancel", onPointerUp);
  canvas.addEventListener("wheel", onWheel, { passive: false });
  window.addEventListener("resize", resizeCanvas);
  wireBtn?.addEventListener("click", onToggleWireframe);
  resetBtn?.addEventListener("click", onResetView);
  closeBtn?.addEventListener("click", handleCloseClick);

  resizeCanvas();
  loadAsset(assetUrl);

  return {
    setAssetUrl: loadAsset,
    close: handleCloseClick,
    dispose,
  };
}
