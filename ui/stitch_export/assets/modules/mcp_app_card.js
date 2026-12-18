/**
 * Sandboxed Inline MCP App Card.
 * Renders untrusted/generated mini-app HTML inside `<iframe sandbox="allow-scripts">`
 * (opaque origin isolation) with a strict `ev.source === frame.contentWindow`
 * and allow-listed `mcp_call` + `resize` postMessage bridge.
 */

const MIN_FRAME_HEIGHT = 88;
const MAX_FRAME_HEIGHT = 760;

function clampHeight(raw) {
  const num = Number(raw);
  if (!Number.isFinite(num)) return 240;
  return Math.max(MIN_FRAME_HEIGHT, Math.min(MAX_FRAME_HEIGHT, Math.round(num)));
}

function defaultToolCall(tool, args, { cardId }) {
  return fetch("/api/v1/mcp/call", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ card_id: cardId, tool, args: args || {} }),
  }).then(async (res) => {
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || data.error || `HTTP ${res.status}`);
    }
    return data;
  });
}

/**
 * Mount a sandboxed inline MCP App card into `containerEl`.
 *
 * @param {HTMLElement} containerEl
 * @param {Object} opts
 * @param {string} opts.cardId
 * @param {string} opts.html
 * @param {string[]} [opts.allowedTools=[]]
 * @param {Function} [opts.onToolCall]
 * @param {string} [opts.title]
 * @returns {{ frame: HTMLIFrameElement, card: HTMLElement, updateHtml: Function, destroy: Function }}
 */
export function mountInlineMcpApp(
  containerEl,
  { cardId = `mcp-${Date.now()}`, html = "", allowedTools = [], onToolCall = null, title = "" } = {}
) {
  if (!containerEl) {
    throw new Error("mountInlineMcpApp requires a valid containerEl");
  }

  const allowSet = new Set(
    Array.isArray(allowedTools) ? allowedTools.map((t) => String(t).trim()).filter(Boolean) : []
  );

  const card = document.createElement("div");
  card.className = "fg-mcp-card";
  card.dataset.mcpCardId = String(cardId);

  const header = document.createElement("div");
  header.className = "fg-mcp-card-head";

  const titleWrap = document.createElement("div");
  titleWrap.className = "fg-mcp-card-title";
  const titleText = document.createElement("strong");
  titleText.textContent = title || `MCP App · ${cardId}`;
  const sandboxPill = document.createElement("span");
  sandboxPill.className = "fg-mcp-sandbox-pill";
  sandboxPill.textContent = "sandboxed";
  titleWrap.append(titleText, sandboxPill);

  const toolsWrap = document.createElement("div");
  toolsWrap.className = "fg-mcp-card-tools";
  for (const toolName of allowSet) {
    const chip = document.createElement("span");
    chip.className = "fg-mcp-tool-chip";
    chip.textContent = toolName;
    toolsWrap.appendChild(chip);
  }
  if (allowSet.size === 0) {
    const chip = document.createElement("span");
    chip.className = "fg-mcp-tool-chip muted";
    chip.textContent = "read-only";
    toolsWrap.appendChild(chip);
  }

  header.append(titleWrap, toolsWrap);

  const frame = document.createElement("iframe");
  frame.className = "fg-mcp-card-frame";
  // STRICT SECURITY: only allow-scripts (opaque origin isolation)
  frame.setAttribute("sandbox", "allow-scripts");
  frame.setAttribute("referrerpolicy", "no-referrer");
  frame.setAttribute("loading", "lazy");
  frame.title = String(title || cardId);
  frame.style.height = "240px";
  frame.srcdoc = String(html || "");

  card.append(header, frame);
  containerEl.innerHTML = "";
  containerEl.appendChild(card);

  function replyToFrame(payload) {
    if (!frame.contentWindow) return;
    try {
      frame.contentWindow.postMessage(payload, "*");
    } catch {
      // Frame may have been unmounted
    }
  }

  async function onWindowMessage(ev) {
    // STRICT ORIGIN/SOURCE CHECK: only accept messages from this exact iframe instance
    if (!frame.contentWindow || ev.source !== frame.contentWindow) return;

    const msg = ev.data;
    if (!msg || typeof msg !== "object") return;

    if (msg.type === "resize") {
      const nextH = clampHeight(msg.height);
      frame.style.height = `${nextH}px`;
      return;
    }

    if (msg.type === "mcp_call") {
      const requestId = msg.requestId ?? null;
      const tool = typeof msg.tool === "string" ? msg.tool.trim() : "";
      const args = msg.args && typeof msg.args === "object" && !Array.isArray(msg.args) ? msg.args : {};

      if (!tool || !allowSet.has(tool)) {
        replyToFrame({
          type: "mcp_result",
          cardId,
          requestId,
          tool,
          ok: false,
          error: `Tool "${tool || "unknown"}" is not allow-listed on card ${cardId}.`,
        });
        return;
      }

      try {
        const caller = typeof onToolCall === "function" ? onToolCall : defaultToolCall;
        const result = await caller(tool, args, { cardId });
        replyToFrame({
          type: "mcp_result",
          cardId,
          requestId,
          tool,
          ok: true,
          result: result ?? null,
        });
      } catch (err) {
        replyToFrame({
          type: "mcp_result",
          cardId,
          requestId,
          tool,
          ok: false,
          error: err instanceof Error ? err.message : String(err),
        });
      }
    }
  }

  window.addEventListener("message", onWindowMessage);

  function updateHtml(nextHtml) {
    frame.srcdoc = String(nextHtml || "");
  }

  function destroy() {
    window.removeEventListener("message", onWindowMessage);
    frame.srcdoc = "";
    if (card.parentNode) {
      card.remove();
    }
  }

  return {
    card,
    frame,
    updateHtml,
    destroy,
  };
}
