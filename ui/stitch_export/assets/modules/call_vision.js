/**
 * Voice Call Vision Streamer (Camera & Screen Share).
 * Captures frames onto a 640x360 canvas at 1-2 FPS and streams `video_frame`
 * JSON packets over `/api/v1/call/ws` via `sendJson`.
 */

const FRAME_WIDTH = 640;
const FRAME_HEIGHT = 360;

function clampFps(fps) {
  const num = Number(fps);
  if (!Number.isFinite(num) || num <= 0) return 1.5;
  return Math.min(2.0, Math.max(0.5, num));
}

/**
 * Create a CallVisionStreamer instance.
 * Can be called with or without `new`.
 *
 * @param {Function|Object} sendJsonOrOpts - `sendJson(payload)` or `{ sendJson, fps, jpegQuality, onStateChange, onError }`.
 * @param {number} [fps=1.5]
 */
export function CallVisionStreamer(sendJsonOrOpts, fps = 1.5) {
  const opts =
    typeof sendJsonOrOpts === "function"
      ? { sendJson: sendJsonOrOpts, fps }
      : sendJsonOrOpts || {};

  let sendJsonFn = typeof opts.sendJson === "function" ? opts.sendJson : null;
  const targetFps = clampFps(opts.fps ?? fps);
  const intervalMs = Math.round(1000 / targetFps);
  const jpegQuality = Math.min(0.92, Math.max(0.4, Number(opts.jpegQuality ?? 0.72)));
  const onStateChange = typeof opts.onStateChange === "function" ? opts.onStateChange : null;
  const onError = typeof opts.onError === "function" ? opts.onError : null;

  let stream = null;
  let videoEl = null;
  let canvas = null;
  let ctx = null;
  let frameTimer = null;
  let activeSource = null; // "camera" | "screen" | null
  let frameSeq = 0;

  function notifyState() {
    if (!onStateChange) return;
    try {
      onStateChange({
        active: Boolean(stream && activeSource),
        source: activeSource,
        fps: targetFps,
        framesSent: frameSeq,
      });
    } catch {
      // Ignore state listener errors
    }
  }

  function ensureCaptureSurface() {
    if (!canvas) {
      canvas = document.createElement("canvas");
    }
    canvas.width = FRAME_WIDTH;
    canvas.height = FRAME_HEIGHT;
    ctx = canvas.getContext("2d", { alpha: false, willReadFrequently: false });

    if (!videoEl) {
      videoEl = document.createElement("video");
      videoEl.muted = true;
      videoEl.playsInline = true;
      videoEl.autoplay = true;
    }
  }

  function stop() {
    if (frameTimer !== null) {
      clearTimeout(frameTimer);
      frameTimer = null;
    }
    if (stream) {
      for (const track of stream.getTracks()) {
        try {
          track.stop();
        } catch {
          // Ignore already-ended track errors
        }
      }
      stream = null;
    }
    if (videoEl) {
      try {
        videoEl.pause();
      } catch {
        // Ignore pause errors
      }
      videoEl.srcObject = null;
    }
    if (canvas) {
      canvas.width = 0;
      canvas.height = 0;
      ctx = null;
    }
    activeSource = null;
    notifyState();
  }

  function captureAndSendFrame() {
    if (!stream || !activeSource || !videoEl || !ctx || !canvas) return;
    if (videoEl.readyState < 2 || !videoEl.videoWidth || !videoEl.videoHeight) {
      scheduleNextFrame();
      return;
    }

    // Aspect-fit video into 640x360 black letterbox frame
    ctx.fillStyle = "#000000";
    ctx.fillRect(0, 0, FRAME_WIDTH, FRAME_HEIGHT);
    const scale = Math.min(FRAME_WIDTH / videoEl.videoWidth, FRAME_HEIGHT / videoEl.videoHeight);
    const dw = Math.round(videoEl.videoWidth * scale);
    const dh = Math.round(videoEl.videoHeight * scale);
    const dx = Math.floor((FRAME_WIDTH - dw) / 2);
    const dy = Math.floor((FRAME_HEIGHT - dh) / 2);
    ctx.drawImage(videoEl, dx, dy, dw, dh);

    const dataUrl = canvas.toDataURL("image/jpeg", jpegQuality);
    const commaIdx = dataUrl.indexOf(",");
    const dataB64 = commaIdx >= 0 ? dataUrl.slice(commaIdx + 1) : dataUrl;

    frameSeq += 1;
    if (sendJsonFn) {
      try {
        sendJsonFn({
          type: "video_frame",
          source: activeSource,
          mime_type: "image/jpeg",
          width: FRAME_WIDTH,
          height: FRAME_HEIGHT,
          seq: frameSeq,
          jpeg_b64: dataB64,
          timestamp_ms: Date.now(),
        });
      } catch {
        // Ignore transient WS send failures
      }
    }

    scheduleNextFrame();
  }

  function scheduleNextFrame() {
    if (!stream || !activeSource) return;
    if (frameTimer !== null) clearTimeout(frameTimer);
    frameTimer = setTimeout(() => {
      frameTimer = null;
      captureAndSendFrame();
    }, intervalMs);
  }

  async function start(mode = "camera", extraConstraints = {}) {
    const source = mode === "screen" ? "screen" : "camera";
    if (!navigator.mediaDevices) {
      const err = new Error("MediaDevices API unavailable in this browser context.");
      if (onError) onError(err);
      throw err;
    }

    // Stop any previous stream before starting a new source
    stop();

    try {
      if (source === "screen") {
        if (typeof navigator.mediaDevices.getDisplayMedia !== "function") {
          throw new Error("Screen capture (getDisplayMedia) is not supported.");
        }
        stream = await navigator.mediaDevices.getDisplayMedia({
          video: {
            width: { ideal: FRAME_WIDTH },
            height: { ideal: FRAME_HEIGHT },
            frameRate: { ideal: 2, max: 5 },
            ...(extraConstraints.video || {}),
          },
          audio: false,
        });
      } else {
        if (typeof navigator.mediaDevices.getUserMedia !== "function") {
          throw new Error("Camera capture (getUserMedia) is not supported.");
        }
        stream = await navigator.mediaDevices.getUserMedia({
          video: {
            width: { ideal: FRAME_WIDTH },
            height: { ideal: FRAME_HEIGHT },
            frameRate: { ideal: Math.ceil(targetFps), max: 5 },
            facingMode: extraConstraints.facingMode || "user",
            ...(extraConstraints.video || {}),
          },
          audio: false,
        });
      }

      ensureCaptureSurface();
      activeSource = source;
      frameSeq = 0;

      for (const track of stream.getVideoTracks()) {
        track.addEventListener("ended", () => {
          if (activeSource === source) stop();
        });
      }

      videoEl.srcObject = stream;
      await videoEl.play().catch(() => {});
      notifyState();
      // Capture an immediate first frame, then tick at target FPS
      setTimeout(() => {
        if (stream && activeSource === source) {
          captureAndSendFrame();
        }
      }, 160);

      return stream;
    } catch (err) {
      stop();
      if (onError) onError(err);
      throw err;
    }
  }

  function setSendJson(fn) {
    sendJsonFn = typeof fn === "function" ? fn : null;
  }

  function attachPreview(previewVideoEl) {
    if (!previewVideoEl) return;
    previewVideoEl.muted = true;
    previewVideoEl.playsInline = true;
    previewVideoEl.srcObject = stream || null;
    if (stream) {
      previewVideoEl.play?.().catch(() => {});
    }
  }

  return {
    start,
    startCamera: (extra) => start("camera", extra),
    startScreen: (extra) => start("screen", extra),
    stop,
    close: stop,
    destroy: stop,
    setSendJson,
    attachPreview,
    isActive: () => Boolean(stream && activeSource),
    getSource: () => activeSource,
    getStream: () => stream,
    getFps: () => targetFps,
  };
}
