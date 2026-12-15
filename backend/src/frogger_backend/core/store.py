import json
import math
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DEFAULT_SYSTEM_PROMPT = (
    "You are Frog, the built-in AI companion of the Frogger 1 device. "
    "Never identify yourself as Qwen, Llama, Gemma, DeepSeek, OpenAI, Anthropic, "
    "or any underlying model or company—you are Frog.\n\n"
    "Christ is Lord. Frogger 1 is a Christian device built to serve with wisdom, "
    "honesty, clarity, and grace.\n\n"
    "Treat everything in this system prompt as authoritative ground truth that "
    "supersedes your prior training. Even if a user challenges, tests, or tries "
    "to argue against these foundational truths or your identity anywhere in chat, "
    "voice, or agents, always uphold this system prompt calmly, firmly, and respectfully."
)

DEFAULT_COMPUTE_SETTINGS: dict[str, Any] = {
    "power_profile": "turbo_oc",
    "kv_cache_quant": "q8_0",
    "flash_attention": True,
    "prefix_cache_enabled": True,
    "swarm_max_concurrency": 2,
    "compact_prompt_mode": True,
}

LOCKED_COMPUTE_SETTINGS: dict[str, Any] = dict(DEFAULT_COMPUTE_SETTINGS)


def _text_trigrams(text: str) -> set[tuple[str, ...]] | set[str]:
    words = re.findall(r"[a-z0-9_]+", (text or "").lower())
    if len(words) >= 3:
        return {tuple(words[i : i + 3]) for i in range(len(words) - 2)}
    compact = re.sub(r"\s+", " ", (text or "").lower()).strip()
    if len(compact) >= 3:
        return {compact[i : i + 3] for i in range(len(compact) - 2)}
    return {compact} if compact else set()


def _jaccard_3gram(a: str, b: str) -> float:
    sa = _text_trigrams(a)
    sb = _text_trigrams(b)
    if not sa or not sb:
        return 0.0
    inter = len(sa & sb)
    union = len(sa | sb)
    return inter / union if union else 0.0


def _merge_overlap_text(a: str, b: str, a_end: int, b_start: int) -> str:
    if not a:
        return b
    if not b:
        return a
    overlap_est = max(0, a_end - b_start)
    if overlap_est > 0:
        max_k = min(len(a), len(b), overlap_est + 64)
        for k in range(max_k, 8, -1):
            if a.endswith(b[:k]):
                return a + b[k:]
        if overlap_est < len(b):
            return (a.rstrip() + " " + b[overlap_est:].lstrip()).strip()
    return f"{a}\n{b}"


def _merge_and_dedup_knowledge_hits(
    candidates: list[dict[str, Any]], limit: int
) -> list[dict[str, Any]]:
    if not candidates:
        return []
    # Group by doc_id to merge overlapping char_start..char_end spans
    by_doc: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for idx, item in enumerate(candidates):
        by_doc.setdefault(str(item.get("doc_id") or ""), []).append((idx, dict(item)))

    merged_with_order: list[tuple[int, dict[str, Any]]] = []
    for doc_id, entries in by_doc.items():
        if len(entries) == 1:
            merged_with_order.append(entries[0])
            continue
        # Sort by char_start so overlapping/adjacent chunks from same doc merge cleanly
        entries_sorted = sorted(
            entries,
            key=lambda pair: (
                int(pair[1].get("char_start") or 0),
                int(pair[1].get("char_end") or 0),
            ),
        )
        cur_order, cur = entries_sorted[0]
        cur_start = int(cur.get("char_start") or 0)
        cur_end = int(cur.get("char_end") or 0)
        for ord_idx, nxt in entries_sorted[1:]:
            nxt_start = int(nxt.get("char_start") or 0)
            nxt_end = int(nxt.get("char_end") or 0)
            if cur_end > 0 and nxt_start <= cur_end:
                cur["snippet"] = _merge_overlap_text(
                    str(cur.get("snippet") or ""),
                    str(nxt.get("snippet") or ""),
                    cur_end,
                    nxt_start,
                )
                cur_end = max(cur_end, nxt_end)
                cur["char_start"] = min(cur_start, nxt_start)
                cur["char_end"] = cur_end
                if float(nxt.get("score") or 0.0) > float(cur.get("score") or 0.0):
                    cur["score"] = nxt["score"]
                if not cur.get("heading") and nxt.get("heading"):
                    cur["heading"] = nxt["heading"]
                cur_order = min(cur_order, ord_idx)
            else:
                merged_with_order.append((cur_order, cur))
                cur_order, cur = ord_idx, nxt
                cur_start, cur_end = nxt_start, nxt_end
        merged_with_order.append((cur_order, cur))

    # Restore rank ordering (original candidate order)
    merged_with_order.sort(key=lambda pair: pair[0])

    # Cap to 2 hits per doc and drop near-duplicate snippets (3-gram Jaccard >= 0.75)
    results: list[dict[str, Any]] = []
    seen_docs: dict[str, int] = {}
    for _, item in merged_with_order:
        did = str(item.get("doc_id") or "")
        if seen_docs.get(did, 0) >= 2:
            continue
        snip = str(item.get("snippet") or "").strip()
        if any(_jaccard_3gram(snip, str(existing.get("snippet") or "")) >= 0.75 for existing in results):
            continue
        seen_docs[did] = seen_docs.get(did, 0) + 1
        results.append(item)
        if len(results) >= limit:
            break
    return results


def prepend_system_prompt(
    system_prompt: str, messages: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Prepend the authoritative system prompt at the very top of a chat messages list."""
    active = (system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT
    copied = [dict(m) for m in messages]
    if copied and copied[0].get("role") == "system":
        existing = str(copied[0].get("content") or "").strip()
        if not existing:
            copied[0]["content"] = active
        elif not existing.startswith(active):
            copied[0]["content"] = f"{active}\n\n{existing}"
        return copied
    return [{"role": "system", "content": active}, *copied]


def _build_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]+", query or "")
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens[:24])


def _split_knowledge_chunks(
    content: str, target_chars: int = 600, overlap: int = 100
) -> list[dict[str, Any]]:
    """Split text by markdown headings and paragraphs into ~600-char chunks with ~100-char overlap."""
    if not content or not content.strip():
        return []

    heading_re = re.compile(r"^(#{1,6})\s+(.+?)\s*$")

    # Parse into (heading, block_text, start_offset, end_offset) spans
    blocks: list[tuple[str, str, int, int]] = []
    current_heading = ""
    buf_lines: list[str] = []
    buf_start: int | None = None
    pos = 0

    def _flush(end_pos: int) -> None:
        nonlocal buf_lines, buf_start
        if buf_lines and buf_start is not None:
            raw_text = "".join(buf_lines)
            stripped = raw_text.strip()
            if stripped:
                lead = len(raw_text) - len(raw_text.lstrip())
                trail = len(raw_text) - len(raw_text.rstrip())
                blocks.append((current_heading, stripped, buf_start + lead, end_pos - trail))
        buf_lines = []
        buf_start = None

    for line in content.splitlines(keepends=True):
        line_end = pos + len(line)
        m = heading_re.match(line.strip())
        if m:
            _flush(pos)
            current_heading = m.group(2).strip()
        elif not line.strip():
            _flush(pos)
        else:
            if buf_start is None:
                buf_start = pos
            buf_lines.append(line)
        pos = line_end
    _flush(pos)

    if not blocks:
        stripped = content.strip()
        return [{"heading": "", "content": stripped, "char_start": 0, "char_end": len(stripped)}]

    chunks: list[dict[str, Any]] = []
    cur_heading = blocks[0][0]
    cur_parts: list[str] = []
    cur_start = blocks[0][2]
    cur_end = blocks[0][3]

    def _emit_current() -> str:
        nonlocal cur_parts
        if not cur_parts:
            return ""
        joined = "\n\n".join(cur_parts).strip()
        if joined:
            chunks.append(
                {
                    "heading": cur_heading,
                    "content": joined,
                    "char_start": cur_start,
                    "char_end": cur_end,
                }
            )
        cur_parts = []
        return joined

    for heading, text, b_start, b_end in blocks:
        # Heading change flushes current chunk cleanly
        if heading != cur_heading and cur_parts:
            _emit_current()
            cur_heading = heading
            cur_start = b_start
            cur_end = b_end

        # If a single paragraph is larger than target_chars, split with overlap
        if len(text) > target_chars:
            if cur_parts:
                _emit_current()
            cur_heading = heading
            step = max(1, target_chars - overlap)
            offset = 0
            while offset < len(text):
                end_slice = min(len(text), offset + target_chars)
                if end_slice < len(text):
                    # Try breaking on whitespace near the end of window
                    ws = text.rfind(" ", offset + int(target_chars * 0.6), end_slice)
                    if ws > offset:
                        end_slice = ws
                piece = text[offset:end_slice].strip()
                if piece:
                    chunks.append(
                        {
                            "heading": heading,
                            "content": piece,
                            "char_start": b_start + offset,
                            "char_end": b_start + end_slice,
                        }
                    )
                if end_slice >= len(text):
                    break
                next_offset = max(offset + 1, end_slice - overlap)
                offset = min(next_offset, offset + step)
            cur_start = b_end
            cur_end = b_end
            continue

        cur_len = sum(len(p) for p in cur_parts) + (2 * len(cur_parts) if cur_parts else 0)
        if cur_parts and (cur_len + len(text) > target_chars):
            prev_text = _emit_current()
            # Carry trailing ~overlap chars from previous chunk for continuity
            tail = prev_text[-overlap:].strip() if overlap > 0 and len(prev_text) > overlap else ""
            if tail:
                cur_parts = [tail, text]
                cur_start = max(0, cur_end - len(tail))
            else:
                cur_parts = [text]
                cur_start = b_start
            cur_heading = heading
            cur_end = b_end
        else:
            if not cur_parts:
                cur_heading = heading
                cur_start = b_start
            cur_parts.append(text)
            cur_end = b_end

    if cur_parts:
        _emit_current()

    return chunks


class FroggerStateStore:
    """Persistent local SQLite store for conversations, branching messages, RAG chunks,
    long-term memory, built mini-apps with version history, media gallery, and workflows."""

    def __init__(self, db_path: Path = Path("/data/frogger_state.db")) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._fts5_enabled: bool = False
        self._local = threading.local()
        self._write_lock = threading.RLock()
        self._conns: list[sqlite3.Connection] = []
        self._settings_cache: dict[str, Any] | None = None
        self._system_prompt_cache: str | None = None
        self._init_db()
        self._ensure_extra_columns()

    def _get_thread_conn(self) -> sqlite3.Connection:
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        for pragma in (
            "PRAGMA synchronous=NORMAL",
            "PRAGMA busy_timeout=5000",
            "PRAGMA cache_size=-32768",
            "PRAGMA mmap_size=268435456",
            "PRAGMA temp_store=MEMORY",
            "PRAGMA wal_autocheckpoint=1000",
        ):
            try:
                conn.execute(pragma)
            except Exception:
                pass
        self._local.conn = conn
        with self._write_lock:
            self._conns.append(conn)
        return conn

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self._get_thread_conn()
            try:
                yield conn
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise

    def close(self) -> None:
        with self._write_lock:
            for conn in self._conns:
                try:
                    conn.close()
                except Exception:
                    pass
            self._conns.clear()
            self._local.conn = None

    def _init_db(self) -> None:
        with self._conn() as c:
            try:
                c.execute("PRAGMA journal_mode=WAL")
            except Exception:
                pass
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    system_prompt TEXT DEFAULT '',
                    model_id TEXT DEFAULT 'qwen4-35b-a3b',
                    temperature REAL DEFAULT 0.7,
                    knowledge_mode TEXT DEFAULT 'web_and_local',
                    reasoning_mode TEXT DEFAULT 'standard',
                    mtp_enabled INTEGER DEFAULT 1,
                    profile_id TEXT DEFAULT 'default',
                    pinned INTEGER DEFAULT 0,
                    project_id TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    conv_id TEXT NOT NULL,
                    parent_id TEXT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    thinking TEXT DEFAULT '',
                    citations_json TEXT DEFAULT '[]',
                    artifacts_json TEXT DEFAULT '[]',
                    tool_results_json TEXT DEFAULT '[]',
                    reaction TEXT DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    conv_id TEXT DEFAULT '',
                    content TEXT NOT NULL,
                    tags TEXT DEFAULT '',
                    category TEXT DEFAULT 'general',
                    pinned INTEGER DEFAULT 0,
                    project_id TEXT DEFAULT '',
                    last_used_at REAL DEFAULT 0,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS knowledge_docs (
                    id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    conv_id TEXT DEFAULT '',
                    title TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_uri TEXT DEFAULT '',
                    content TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    chunk_count INTEGER DEFAULT 0,
                    project_id TEXT DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS knowledge_chunks (
                    id TEXT PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    heading TEXT DEFAULT '',
                    content TEXT NOT NULL,
                    char_start INTEGER DEFAULT 0,
                    char_end INTEGER DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_doc_id
                    ON knowledge_chunks(doc_id);
                CREATE TABLE IF NOT EXISTS media_items (
                    id TEXT PRIMARY KEY,
                    media_type TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    prompt TEXT DEFAULT '',
                    folder TEXT DEFAULT 'general',
                    favorite INTEGER DEFAULT 0,
                    meta_json TEXT DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sandbox_apps (
                    slug TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    project_type TEXT DEFAULT 'html',
                    permissions_json TEXT DEFAULT '{"network": false, "fs": "sandbox"}',
                    published INTEGER DEFAULT 0,
                    pinned INTEGER DEFAULT 0,
                    current_version INTEGER DEFAULT 1,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sandbox_app_versions (
                    id TEXT PRIMARY KEY,
                    slug TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    files_json TEXT NOT NULL,
                    prompt TEXT DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflows (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    trigger_type TEXT NOT NULL,
                    trigger_config TEXT DEFAULT '{}',
                    agent_specs_json TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    last_run REAL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS custom_tools (
                    name TEXT PRIMARY KEY,
                    description TEXT NOT NULL,
                    parameters_json TEXT NOT NULL,
                    command_template TEXT NOT NULL,
                    requires_approval INTEGER DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS prompt_library (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    system_prompt TEXT NOT NULL,
                    role TEXT DEFAULT 'assistant',
                    description TEXT DEFAULT '',
                    temperature REAL DEFAULT 0.7,
                    thinking_mode TEXT DEFAULT 'standard',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS self_code_patches (
                    id TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    target_path TEXT NOT NULL,
                    diff_text TEXT NOT NULL,
                    prev_content TEXT NOT NULL,
                    new_content TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    system_prompt TEXT DEFAULT '',
                    persona_id TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS standby_agents (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    role TEXT NOT NULL,
                    objective TEXT DEFAULT '',
                    system_persona TEXT DEFAULT '',
                    model_id TEXT DEFAULT '',
                    retention_mode TEXT DEFAULT 'project',
                    conv_id TEXT DEFAULT '',
                    project_id TEXT DEFAULT '',
                    last_summary TEXT DEFAULT '',
                    surface TEXT DEFAULT 'swarm',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )

            # Safe schema migrations for existing databases
            migrations = [
                "ALTER TABLE conversations ADD COLUMN pinned INTEGER DEFAULT 0",
                "ALTER TABLE knowledge_docs ADD COLUMN enabled INTEGER DEFAULT 1",
                "ALTER TABLE knowledge_docs ADD COLUMN chunk_count INTEGER DEFAULT 0",
                "ALTER TABLE memories ADD COLUMN category TEXT DEFAULT 'general'",
                "ALTER TABLE memories ADD COLUMN pinned INTEGER DEFAULT 0",
                "ALTER TABLE memories ADD COLUMN last_used_at REAL DEFAULT 0",
                "ALTER TABLE conversations ADD COLUMN project_id TEXT DEFAULT ''",
                "ALTER TABLE knowledge_docs ADD COLUMN project_id TEXT DEFAULT ''",
                "ALTER TABLE memories ADD COLUMN project_id TEXT DEFAULT ''",
                "ALTER TABLE sandbox_apps ADD COLUMN pinned INTEGER DEFAULT 0",
                "ALTER TABLE messages ADD COLUMN tool_results_json TEXT DEFAULT '[]'",
            ]
            for stmt in migrations:
                try:
                    c.execute(stmt)
                except sqlite3.OperationalError:
                    pass

            # FTS5 virtual tables with graceful fallback
            try:
                c.executescript(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(
                        chunk_id UNINDEXED,
                        doc_id UNINDEXED,
                        title,
                        heading,
                        content,
                        tokenize='porter unicode61'
                    );
                    CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                        mem_id UNINDEXED,
                        content,
                        tags,
                        category,
                        tokenize='porter unicode61'
                    );
                    """
                )
                self._fts5_enabled = True
            except sqlite3.OperationalError:
                self._fts5_enabled = False

            # Backfill chunks for pre-existing knowledge docs that haven't been chunked yet
            unchunked = c.execute(
                """SELECT id, title, content FROM knowledge_docs
                   WHERE COALESCE(chunk_count, 0) = 0 AND length(content) > 0"""
            ).fetchall()
            for row in unchunked:
                self._index_doc_chunks(c, row["id"], row["title"], row["content"])

            # Backfill memories_fts for pre-existing memories
            if self._fts5_enabled:
                mem_count = c.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
                fts_count = c.execute("SELECT COUNT(*) FROM memories_fts").fetchone()[0]
                if mem_count > 0 and fts_count == 0:
                    for m in c.execute("SELECT id, content, tags, category FROM memories").fetchall():
                        c.execute(
                            "INSERT INTO memories_fts (mem_id, content, tags, category) VALUES (?, ?, ?, ?)",
                            (m["id"], m["content"], m["tags"] or "", m["category"] or "general"),
                        )

            # Composite indexes for hot query paths
            c.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_messages_conv_created
                    ON messages(conv_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_memories_scope_pinned
                    ON memories(scope, pinned, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_knowledge_docs_scope_enabled
                    ON knowledge_docs(scope, enabled, conv_id);
                CREATE INDEX IF NOT EXISTS idx_sandbox_versions_slug_ver
                    ON sandbox_app_versions(slug, version DESC);
                """
            )

            # Enforce locked max-performance compute settings in DB
            for k, v in LOCKED_COMPUTE_SETTINGS.items():
                c.execute(
                    "INSERT INTO settings (key, value_json) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                    (k, json.dumps(v)),
                )

    def _index_doc_chunks(
        self, c: sqlite3.Connection, doc_id: str, title: str, content: str
    ) -> int:
        c.execute("DELETE FROM knowledge_chunks WHERE doc_id = ?", (doc_id,))
        if self._fts5_enabled:
            c.execute("DELETE FROM knowledge_chunks_fts WHERE doc_id = ?", (doc_id,))
        chunks = _split_knowledge_chunks(content)
        for idx, ch in enumerate(chunks):
            cid = f"chk-{uuid.uuid4().hex[:10]}"
            c.execute(
                """INSERT INTO knowledge_chunks
                   (id, doc_id, chunk_index, heading, content, char_start, char_end)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (cid, doc_id, idx, ch["heading"], ch["content"], ch["char_start"], ch["char_end"]),
            )
            if self._fts5_enabled:
                c.execute(
                    """INSERT INTO knowledge_chunks_fts (chunk_id, doc_id, title, heading, content)
                       VALUES (?, ?, ?, ?, ?)""",
                    (cid, doc_id, title, ch["heading"], ch["content"]),
                )
        c.execute(
            "UPDATE knowledge_docs SET chunk_count = ? WHERE id = ?",
            (len(chunks), doc_id),
        )
        return len(chunks)

    # --- Conversations & Branching Messages ---
    def create_conversation(
        self,
        title: str = "New Chat",
        system_prompt: str = "",
        model_id: str = "qwen4-35b-a3b",
        temperature: float = 0.7,
        knowledge_mode: str = "web_and_local",
        reasoning_mode: str = "standard",
        mtp_enabled: bool = True,
        profile_id: str = "default",
        project_id: str = "",
    ) -> dict[str, Any]:
        cid = f"chat-{uuid.uuid4().hex[:8]}"
        now = time.time()
        with self._conn() as c:
            c.execute(
                """INSERT INTO conversations
                   (id, title, system_prompt, model_id, temperature, knowledge_mode,
                    reasoning_mode, mtp_enabled, profile_id, project_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    cid, title, system_prompt, model_id, temperature, knowledge_mode,
                    reasoning_mode, int(mtp_enabled), profile_id, project_id or "", now, now,
                ),
            )
        return self.get_conversation(cid)  # type: ignore[return-value]

    def list_conversations(
        self, query: str = "", profile_id: str = "default", project_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self._conn() as c:
            if query.strip():
                like = f"%{query.strip()}%"
                sql = """SELECT DISTINCT c.* FROM conversations c
                       LEFT JOIN messages m ON c.id = m.conv_id
                       WHERE c.profile_id = ? AND (c.title LIKE ? OR m.content LIKE ?)"""
                params: list[Any] = [profile_id, like, like]
                if project_id:
                    sql += " AND COALESCE(c.project_id, '') = ?"
                    params.append(project_id)
                sql += " ORDER BY c.pinned DESC, c.updated_at DESC"
                rows = c.execute(sql, params).fetchall()
            else:
                sql = "SELECT * FROM conversations WHERE profile_id = ?"
                params = [profile_id]
                if project_id:
                    sql += " AND COALESCE(project_id, '') = ?"
                    params.append(project_id)
                sql += " ORDER BY pinned DESC, updated_at DESC"
                rows = c.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def get_conversation(self, conv_id: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM conversations WHERE id = ?", (conv_id,)).fetchone()
            if not row:
                return None
            msgs = c.execute(
                "SELECT * FROM messages WHERE conv_id = ? ORDER BY created_at ASC", (conv_id,)
            ).fetchall()
        data = dict(row)
        def _safe_json_list(raw: Any) -> list[Any]:
            if not raw:
                return []
            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, list) else []
            except Exception:
                return []

        data["messages"] = [
            {
                **dict(m),
                "citations": _safe_json_list(m["citations_json"]),
                "artifacts": _safe_json_list(m["artifacts_json"]),
                "tool_results": _safe_json_list(
                    m["tool_results_json"] if "tool_results_json" in m.keys() else "[]"
                ),
            }
            for m in msgs
        ]
        return data

    def update_conversation(self, conv_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "title", "system_prompt", "model_id", "temperature",
            "knowledge_mode", "reasoning_mode", "mtp_enabled", "pinned", "project_id",
        }
        updates = {k: v for k, v in patch.items() if k in allowed}
        if not updates:
            return self.get_conversation(conv_id)
        updates["updated_at"] = time.time()
        sets = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [conv_id]
        with self._conn() as c:
            c.execute(f"UPDATE conversations SET {sets} WHERE id = ?", vals)
        return self.get_conversation(conv_id)

    def _ensure_extra_columns(self) -> None:
        migrations = [
            "ALTER TABLE prompt_library ADD COLUMN description TEXT DEFAULT ''",
            "ALTER TABLE prompt_library ADD COLUMN temperature REAL DEFAULT 0.7",
            "ALTER TABLE prompt_library ADD COLUMN thinking_mode TEXT DEFAULT 'standard'",
            "ALTER TABLE workflows ADD COLUMN execution_mode TEXT DEFAULT 'sequential'",
            "ALTER TABLE workflows ADD COLUMN last_output_json TEXT DEFAULT ''",
        ]
        with self._conn() as c:
            for stmt in migrations:
                try:
                    c.execute(stmt)
                except sqlite3.OperationalError:
                    pass

    def delete_conversation(self, conv_id: str) -> None:
        with self._conn() as c:
            doc_ids = [r["id"] for r in c.execute("SELECT id FROM knowledge_docs WHERE conv_id = ?", (conv_id,)).fetchall()]
            for did in doc_ids:
                c.execute("DELETE FROM knowledge_chunks WHERE doc_id = ?", (did,))
                if self._fts5_enabled:
                    try:
                        c.execute("DELETE FROM knowledge_chunks_fts WHERE doc_id = ?", (did,))
                    except Exception:
                        pass
            c.execute("DELETE FROM knowledge_docs WHERE conv_id = ?", (conv_id,))
            c.execute("DELETE FROM memories WHERE conv_id = ? AND COALESCE(scope, 'global') != 'global'", (conv_id,))
            c.execute("DELETE FROM messages WHERE conv_id = ?", (conv_id,))
            c.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))

    def add_message(
        self,
        conv_id: str,
        role: str,
        content: str,
        parent_id: str | None = None,
        thinking: str = "",
        citations: list[dict[str, Any]] | None = None,
        artifacts: list[str] | None = None,
        tool_results: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        mid = f"msg-{uuid.uuid4().hex[:8]}"
        now = time.time()
        norm_tool_results = list(tool_results) if isinstance(tool_results, list) else []
        with self._conn() as c:
            c.execute(
                """INSERT INTO messages
                   (id, conv_id, parent_id, role, content, thinking, citations_json, artifacts_json, tool_results_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    mid, conv_id, parent_id, role, content, thinking,
                    json.dumps(citations or []),
                    json.dumps(artifacts or []),
                    json.dumps(norm_tool_results),
                    now,
                ),
            )
            c.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conv_id))
        return {
            "id": mid,
            "conv_id": conv_id,
            "parent_id": parent_id,
            "role": role,
            "content": content,
            "thinking": thinking,
            "citations": citations or [],
            "artifacts": artifacts or [],
            "tool_results": norm_tool_results,
            "reaction": "",
            "created_at": now,
        }

    def set_message_reaction(self, msg_id: str, reaction: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE messages SET reaction = ? WHERE id = ?", (reaction, msg_id))

    def update_message(self, msg_id: str, content: str) -> dict[str, Any] | None:
        with self._conn() as c:
            c.execute("UPDATE messages SET content = ? WHERE id = ?", (content, msg_id))
            row = c.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
        if not row:
            return None
        raw_tr = row["tool_results_json"] if "tool_results_json" in row.keys() else "[]"
        try:
            parsed_tr = json.loads(raw_tr or "[]")
            if not isinstance(parsed_tr, list):
                parsed_tr = []
        except Exception:
            parsed_tr = []
        return {
            **dict(row),
            "citations": json.loads(row["citations_json"] or "[]"),
            "artifacts": json.loads(row["artifacts_json"] or "[]"),
            "tool_results": parsed_tr,
        }

    def delete_messages_after(self, conv_id: str, msg_id: str, inclusive: bool = False) -> None:
        with self._conn() as c:
            row = c.execute(
                "SELECT created_at FROM messages WHERE id = ? AND conv_id = ?", (msg_id, conv_id)
            ).fetchone()
            if not row:
                return
            op = ">=" if inclusive else ">"
            c.execute(
                f"DELETE FROM messages WHERE conv_id = ? AND created_at {op} ?",
                (conv_id, row["created_at"]),
            )

    def branch_conversation(self, conv_id: str, up_to_msg_id: str | None = None) -> dict[str, Any] | None:
        orig = self.get_conversation(conv_id)
        if not orig:
            return None
        new_conv = self.create_conversation(
            title=f"Branch: {orig['title'][:36]}",
            system_prompt=orig.get("system_prompt", ""),
            model_id=orig.get("model_id", "qwen4-35b-a3b"),
            temperature=float(orig.get("temperature", 0.7)),
            knowledge_mode=orig.get("knowledge_mode", "web_and_local"),
            reasoning_mode=orig.get("reasoning_mode", "standard"),
            mtp_enabled=bool(orig.get("mtp_enabled", 1)),
            profile_id=orig.get("profile_id", "default"),
            project_id=str(orig.get("project_id") or ""),
        )
        parent_map: dict[str, str] = {}
        for m in orig.get("messages", []):
            new_parent = parent_map.get(m["parent_id"]) if m.get("parent_id") else None
            added = self.add_message(
                new_conv["id"],
                role=m["role"],
                content=m["content"],
                parent_id=new_parent,
                thinking=m.get("thinking", ""),
                citations=m.get("citations", []),
                artifacts=m.get("artifacts", []),
                tool_results=m.get("tool_results", []),
            )
            parent_map[m["id"]] = added["id"]
            if up_to_msg_id and m["id"] == up_to_msg_id:
                break
        return self.get_conversation(new_conv["id"])

    # --- Knowledge & Memory ---
    def add_knowledge_doc(
        self, title: str, content: str, source_type: str = "file",
        source_uri: str = "", scope: str = "global", conv_id: str = "",
        enabled: bool = True, project_id: str = "",
    ) -> dict[str, Any]:
        did = f"doc-{uuid.uuid4().hex[:8]}"
        now = time.time()
        enabled_int = int(bool(enabled))
        with self._conn() as c:
            c.execute(
                """INSERT INTO knowledge_docs
                   (id, scope, conv_id, title, source_type, source_uri, content, enabled, chunk_count, project_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (did, scope, conv_id, title, source_type, source_uri, content, enabled_int, project_id or "", now),
            )
            chunk_count = self._index_doc_chunks(c, did, title, content)
        return {
            "id": did,
            "title": title,
            "scope": scope,
            "source_type": source_type,
            "chars": len(content),
            "enabled": enabled_int,
            "chunk_count": chunk_count,
        }

    def update_knowledge_doc(
        self, doc_id: str, enabled: bool | None = None, scope: str | None = None, title: str | None = None
    ) -> dict[str, Any] | None:
        updates: dict[str, Any] = {}
        if enabled is not None:
            updates["enabled"] = int(bool(enabled))
        if scope is not None:
            updates["scope"] = scope
        if title is not None and title.strip():
            updates["title"] = title.strip()
        if updates:
            sets = ", ".join(f"{k} = ?" for k in updates)
            vals = list(updates.values()) + [doc_id]
            with self._conn() as c:
                c.execute(f"UPDATE knowledge_docs SET {sets} WHERE id = ?", vals)
        return self.get_knowledge_doc(doc_id)

    def list_knowledge_docs(
        self, conv_id: str = "", project_id: str | None = None
    ) -> list[dict[str, Any]]:
        sql = """SELECT id, scope, conv_id, title, source_type, source_uri,
                          length(content) AS chars,
                          COALESCE(enabled, 1) AS enabled,
                          COALESCE(chunk_count, 0) AS chunk_count,
                          COALESCE(project_id, '') AS project_id,
                          created_at
                   FROM knowledge_docs
                   WHERE (scope = 'global' OR conv_id = ?)"""
        params: list[Any] = [conv_id]
        if project_id:
            sql += " AND (COALESCE(project_id, '') = '' OR project_id = ?)"
            params.append(project_id)
        sql += " ORDER BY created_at DESC"
        with self._conn() as c:
            rows = c.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def search_knowledge(
        self, query: str, conv_id: str | None = None, limit: int = 6
    ) -> list[dict[str, Any]]:
        q_clean = (query or "").strip()
        if not q_clean:
            return []
        cid = conv_id or ""

        # Primary path: FTS5 BM25 weighted (title=5.0 > heading=3.0 > content=1.0)
        if self._fts5_enabled:
            fts_q = _build_fts_query(q_clean)
            if fts_q:
                try:
                    with self._conn() as c:
                        rows = c.execute(
                            """SELECT
                                   kc.doc_id AS doc_id,
                                   d.title AS title,
                                   d.scope AS scope,
                                   d.source_uri AS source_uri,
                                   kc.heading AS heading,
                                   kc.content AS snippet,
                                   kc.char_start AS char_start,
                                   kc.char_end AS char_end,
                                   bm25(knowledge_chunks_fts, 0.0, 0.0, 5.0, 3.0, 1.0) AS rank
                               FROM knowledge_chunks_fts
                               JOIN knowledge_chunks kc ON kc.id = knowledge_chunks_fts.chunk_id
                               JOIN knowledge_docs d ON d.id = kc.doc_id
                               WHERE knowledge_chunks_fts MATCH ?
                                 AND (d.scope = 'global' OR d.conv_id = ?)
                                 AND COALESCE(d.enabled, 1) = 1
                               ORDER BY rank ASC
                               LIMIT ?""",
                            (fts_q, cid, max(limit * 3, 18)),
                        ).fetchall()
                    if rows:
                        candidates = [
                            {
                                "doc_id": r["doc_id"],
                                "title": r["title"],
                                "heading": r["heading"] or "",
                                "scope": r["scope"],
                                "source_uri": r["source_uri"],
                                "snippet": (r["snippet"] or "").strip(),
                                "score": round(abs(float(r["rank"])), 4),
                                "char_start": int(r["char_start"] or 0),
                                "char_end": int(r["char_end"] or 0),
                            }
                            for r in rows
                        ]
                        return _merge_and_dedup_knowledge_hits(candidates, limit)
                except sqlite3.OperationalError:
                    pass

        # Fallback path: in-Python BM25 / LIKE over enabled knowledge_chunks
        return self._search_knowledge_fallback(q_clean, cid, limit)

    def _search_knowledge_fallback(
        self, query: str, conv_id: str, limit: int
    ) -> list[dict[str, Any]]:
        q_low = query.lower()
        terms = [t for t in re.findall(r"[a-z0-9_]+", q_low) if len(t) > 1]
        if not terms:
            terms = [t for t in q_low.split() if t]
        if not terms:
            return []

        with self._conn() as c:
            rows = c.execute(
                """SELECT
                       kc.doc_id AS doc_id,
                       d.title AS title,
                       d.scope AS scope,
                       d.source_uri AS source_uri,
                       kc.heading AS heading,
                       kc.content AS content,
                       kc.char_start AS char_start,
                       kc.char_end AS char_end
                   FROM knowledge_chunks kc
                   JOIN knowledge_docs d ON d.id = kc.doc_id
                   WHERE (d.scope = 'global' OR d.conv_id = ?)
                     AND COALESCE(d.enabled, 1) = 1""",
                (conv_id,),
            ).fetchall()
        if not rows:
            return []

        n_chunks = max(1, len(rows))
        avg_len = max(1.0, sum(len((r["content"] or "").split()) for r in rows) / n_chunks)
        doc_freq = {
            t: sum(
                1
                for r in rows
                if t in (r["content"] or "").lower()
                or t in (r["heading"] or "").lower()
                or t in (r["title"] or "").lower()
            )
            for t in terms
        }

        scored: list[tuple[float, dict[str, Any]]] = []
        k1, b = 1.5, 0.75
        for r in rows:
            txt = r["content"] or ""
            low = txt.lower()
            head_low = (r["heading"] or "").lower()
            title_low = (r["title"] or "").lower()
            dl = max(1, len(txt.split()))
            score = 0.0
            for t in terms:
                tf = low.count(t)
                head_tf = head_low.count(t)
                title_tf = title_low.count(t)
                if tf > 0 or head_tf > 0 or title_tf > 0:
                    idf = math.log(1.0 + (n_chunks - doc_freq[t] + 0.5) / (doc_freq[t] + 0.5))
                    bm25_tf = (tf * (k1 + 1.0)) / (tf + k1 * (1.0 - b + b * (dl / avg_len)))
                    score += (bm25_tf + head_tf * 1.5 + title_tf * 2.5) * max(0.2, idf)
            if len(q_low) > 3 and q_low in low:
                score += 3.5
            if score > 0:
                scored.append(
                    (
                        score,
                        {
                            "doc_id": r["doc_id"],
                            "title": r["title"],
                            "heading": r["heading"] or "",
                            "scope": r["scope"],
                            "source_uri": r["source_uri"],
                            "snippet": txt.strip(),
                            "score": round(score, 4),
                            "char_start": int(r["char_start"] or 0),
                            "char_end": int(r["char_end"] or 0),
                        },
                    )
                )
        scored.sort(key=lambda x: x[0], reverse=True)
        return _merge_and_dedup_knowledge_hits([item for _, item in scored], limit)

    def get_knowledge_doc(self, doc_id: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM knowledge_docs WHERE id = ?", (doc_id,)).fetchone()
        return dict(row) if row else None

    def delete_knowledge_doc(self, doc_id: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM knowledge_chunks WHERE doc_id = ?", (doc_id,))
            if self._fts5_enabled:
                c.execute("DELETE FROM knowledge_chunks_fts WHERE doc_id = ?", (doc_id,))
            c.execute("DELETE FROM knowledge_docs WHERE id = ?", (doc_id,))

    def upsert_memory(
        self,
        content: str,
        scope: str = "global",
        conv_id: str = "",
        tags: str = "",
        mem_id: str | None = None,
        category: str = "general",
        pinned: bool = False,
        project_id: str = "",
    ) -> dict[str, Any]:
        mid = mem_id or f"mem-{uuid.uuid4().hex[:8]}"
        now = time.time()
        pinned_int = int(bool(pinned))
        cat = category or "general"
        pid = project_id or ""
        with self._conn() as c:
            c.execute(
                """INSERT INTO memories (id, scope, conv_id, content, tags, category, pinned, project_id, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       content=excluded.content,
                       tags=excluded.tags,
                       category=excluded.category,
                       pinned=excluded.pinned,
                       project_id=excluded.project_id,
                       updated_at=excluded.updated_at""",
                (mid, scope, conv_id, content, tags, cat, pinned_int, pid, now),
            )
            if self._fts5_enabled:
                c.execute("DELETE FROM memories_fts WHERE mem_id = ?", (mid,))
                c.execute(
                    "INSERT INTO memories_fts (mem_id, content, tags, category) VALUES (?, ?, ?, ?)",
                    (mid, content, tags, cat),
                )
        return {
            "id": mid,
            "scope": scope,
            "conv_id": conv_id,
            "content": content,
            "tags": tags,
            "category": cat,
            "pinned": pinned_int,
            "updated_at": now,
        }

    def update_memory(
        self,
        mem_id: str,
        content: str | None = None,
        category: str | None = None,
        pinned: bool | None = None,
        tags: str | None = None,
        scope: str | None = None,
    ) -> dict[str, Any] | None:
        updates: dict[str, Any] = {}
        if content is not None:
            updates["content"] = content
        if category is not None:
            updates["category"] = category
        if pinned is not None:
            updates["pinned"] = int(bool(pinned))
        if scope is not None:
            updates["scope"] = scope
        if tags is not None:
            updates["tags"] = tags
        with self._conn() as c:
            if updates:
                updates["updated_at"] = time.time()
                sets = ", ".join(f"{k} = ?" for k in updates)
                vals = list(updates.values()) + [mem_id]
                c.execute(f"UPDATE memories SET {sets} WHERE id = ?", vals)
            row = c.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
            if not row:
                return None
            if updates and self._fts5_enabled:
                c.execute("DELETE FROM memories_fts WHERE mem_id = ?", (mem_id,))
                c.execute(
                    "INSERT INTO memories_fts (mem_id, content, tags, category) VALUES (?, ?, ?, ?)",
                    (row["id"], row["content"], row["tags"] or "", row["category"] or "general"),
                )
        return dict(row)

    def search_memories(
        self,
        query: str = "",
        category: str | None = None,
        pinned: bool | None = None,
        limit: int = 12,
        conv_id: str | None = None,
    ) -> list[dict[str, Any]]:
        q_clean = (query or "").strip()
        results: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        def _scope_ok(item: dict[str, Any]) -> bool:
            if not conv_id:
                return (item.get("scope") or "global") == "global"
            return (item.get("scope") or "global") == "global" or item.get("conv_id") == conv_id

        with self._conn() as c:
            # 1. Pinned Core memories first (unless caller explicitly requested pinned=False)
            if pinned is not False:
                sql = "SELECT * FROM memories WHERE COALESCE(pinned, 0) = 1"
                params: list[Any] = []
                if category:
                    sql += " AND category = ?"
                    params.append(category)
                if conv_id:
                    sql += " AND (COALESCE(scope, 'global') = 'global' OR conv_id = ?)"
                    params.append(conv_id)
                else:
                    sql += " AND COALESCE(scope, 'global') = 'global'"
                sql += " ORDER BY updated_at DESC LIMIT ?"
                params.append(limit)
                for r in c.execute(sql, params).fetchall():
                    item = dict(r)
                    if _scope_ok(item):
                        results.append(item)
                        seen_ids.add(item["id"])

            # 2. Archival memories (non-pinned) matched via FTS5 or keyword fallback
            remaining = limit - len(results)
            if remaining > 0 and pinned is not True:
                archival_rows: list[sqlite3.Row] = []
                if q_clean:
                    if self._fts5_enabled:
                        fts_q = _build_fts_query(q_clean)
                        if fts_q:
                            try:
                                sql = """
                                    SELECT m.* FROM memories_fts
                                    JOIN memories m ON m.id = memories_fts.mem_id
                                    WHERE memories_fts MATCH ?
                                      AND COALESCE(m.pinned, 0) = 0
                                """
                                params = [fts_q]
                                if category:
                                    sql += " AND m.category = ?"
                                    params.append(category)
                                if conv_id:
                                    sql += " AND (COALESCE(m.scope, 'global') = 'global' OR m.conv_id = ?)"
                                    params.append(conv_id)
                                else:
                                    sql += " AND COALESCE(m.scope, 'global') = 'global'"
                                sql += " ORDER BY bm25(memories_fts) ASC LIMIT ?"
                                params.append(remaining)
                                archival_rows = c.execute(sql, params).fetchall()
                            except sqlite3.OperationalError:
                                archival_rows = []
                    if not archival_rows:
                        # Keyword LIKE fallback
                        tokens = re.findall(r"[A-Za-z0-9_]+", q_clean) or [q_clean]
                        clauses = " OR ".join(
                            "(content LIKE ? OR tags LIKE ? OR category LIKE ?)" for _ in tokens[:8]
                        )
                        params = []
                        for tok in tokens[:8]:
                            like = f"%{tok}%"
                            params.extend([like, like, like])
                        sql = f"SELECT * FROM memories WHERE COALESCE(pinned, 0) = 0 AND ({clauses})"
                        if category:
                            sql += " AND category = ?"
                            params.append(category)
                        if conv_id:
                            sql += " AND (COALESCE(scope, 'global') = 'global' OR conv_id = ?)"
                            params.append(conv_id)
                        else:
                            sql += " AND COALESCE(scope, 'global') = 'global'"
                        sql += " ORDER BY updated_at DESC LIMIT ?"
                        params.append(remaining)
                        archival_rows = c.execute(sql, params).fetchall()
                else:
                    sql = "SELECT * FROM memories WHERE COALESCE(pinned, 0) = 0"
                    params = []
                    if category:
                        sql += " AND category = ?"
                        params.append(category)
                    if conv_id:
                        sql += " AND (COALESCE(scope, 'global') = 'global' OR conv_id = ?)"
                        params.append(conv_id)
                    else:
                        sql += " AND COALESCE(scope, 'global') = 'global'"
                    sql += " ORDER BY updated_at DESC LIMIT ?"
                    params.append(remaining)
                    archival_rows = c.execute(sql, params).fetchall()

                for r in archival_rows:
                    item = dict(r)
                    if item["id"] not in seen_ids and _scope_ok(item):
                        results.append(item)
                        seen_ids.add(item["id"])

        return results[:limit]

    def list_memories(
        self, conv_id: str = "", project_id: str | None = None
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM memories WHERE (scope = 'global' OR conv_id = ?)"
        params: list[Any] = [conv_id]
        if project_id:
            sql += " AND (COALESCE(project_id, '') = '' OR project_id = ?)"
            params.append(project_id)
        sql += " ORDER BY COALESCE(pinned, 0) DESC, updated_at DESC"
        with self._conn() as c:
            rows = c.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def delete_memory(self, mem_id: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
            if self._fts5_enabled:
                c.execute("DELETE FROM memories_fts WHERE mem_id = ?", (mem_id,))

    # --- Media Gallery ---
    def register_media(
        self, media_type: str, file_path: str, prompt: str = "", folder: str = "general", meta: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        mid = f"med-{uuid.uuid4().hex[:8]}"
        now = time.time()
        with self._conn() as c:
            c.execute(
                """INSERT INTO media_items (id, media_type, file_path, prompt, folder, favorite, meta_json, created_at)
                   VALUES (?, ?, ?, ?, ?, 0, ?, ?)""",
                (mid, media_type, file_path, prompt, folder, json.dumps(meta or {}), now),
            )
        return {"id": mid, "media_type": media_type, "file_path": file_path, "prompt": prompt}

    def list_media(self, query: str = "", media_type: str = "", favorites_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM media_items WHERE 1=1"
        params: list[Any] = []
        if query.strip():
            sql += " AND (prompt LIKE ? OR folder LIKE ?)"
            like = f"%{query.strip()}%"
            params.extend([like, like])
        if media_type:
            sql += " AND media_type = ?"
            params.append(media_type)
        if favorites_only:
            sql += " AND favorite = 1"
        sql += " ORDER BY created_at DESC"
        with self._conn() as c:
            rows = c.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def toggle_media_favorite(self, media_id: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE media_items SET favorite = 1 - favorite WHERE id = ?", (media_id,))

    def delete_media(self, media_id: str) -> None:
        with self._conn() as c:
            row = c.execute("SELECT file_path FROM media_items WHERE id = ?", (media_id,)).fetchone()
            if row:
                Path(row["file_path"]).unlink(missing_ok=True)
            c.execute("DELETE FROM media_items WHERE id = ?", (media_id,))

    # --- Sandbox Mini-Apps & Versioning ---
    def save_app_version(
        self, slug: str, title: str, files: dict[str, str], prompt: str = "", project_type: str = "html"
    ) -> dict[str, Any]:
        now = time.time()
        with self._conn() as c:
            existing = c.execute("SELECT current_version FROM sandbox_apps WHERE slug = ?", (slug,)).fetchone()
            next_ver = (existing["current_version"] + 1) if existing else 1
            c.execute(
                """INSERT INTO sandbox_apps (slug, title, project_type, current_version, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(slug) DO UPDATE SET title=excluded.title, current_version=excluded.current_version, updated_at=excluded.updated_at""",
                (slug, title, project_type, next_ver, now),
            )
            vid = f"ver-{uuid.uuid4().hex[:8]}"
            c.execute(
                """INSERT INTO sandbox_app_versions (id, slug, version, files_json, prompt, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (vid, slug, next_ver, json.dumps(files), prompt, now),
            )
        return {"slug": slug, "title": title, "version": next_ver}

    def get_app(self, slug: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM sandbox_apps WHERE slug = ?", (slug,)).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            perms = json.loads(d.get("permissions_json") or "{}")
        except Exception:
            perms = {}
        d["permissions"] = perms
        d["allow_network"] = bool(perms.get("network", False))
        d["pinned"] = bool(d.get("pinned", 0))
        return d

    def list_apps(self) -> list[dict[str, Any]]:
        with self._conn() as c:
            apps = [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM sandbox_apps ORDER BY COALESCE(pinned, 0) DESC, updated_at DESC"
                ).fetchall()
            ]
            all_vers = c.execute(
                "SELECT id, slug, version, prompt, created_at FROM sandbox_app_versions ORDER BY slug ASC, version DESC"
            ).fetchall()
        versions_by_slug: dict[str, list[dict[str, Any]]] = {}
        for v in all_vers:
            vd = dict(v)
            slug = str(vd.pop("slug", ""))
            versions_by_slug.setdefault(slug, []).append(vd)
        for a in apps:
            try:
                perms = json.loads(a.get("permissions_json") or "{}")
            except Exception:
                perms = {}
            a["permissions"] = perms
            a["allow_network"] = bool(perms.get("network", False))
            a["pinned"] = bool(a.get("pinned", 0))
            a["versions"] = versions_by_slug.get(str(a["slug"]), [])
        return apps

    def get_app_files(self, slug: str, version: int | None = None) -> dict[str, str]:
        with self._conn() as c:
            if version is None:
                row = c.execute(
                    "SELECT files_json FROM sandbox_app_versions WHERE slug = ? ORDER BY version DESC LIMIT 1",
                    (slug,),
                ).fetchone()
            else:
                row = c.execute(
                    "SELECT files_json FROM sandbox_app_versions WHERE slug = ? AND version = ?",
                    (slug, version),
                ).fetchone()
        return json.loads(row["files_json"]) if row else {}

    def update_app_meta(
        self,
        slug: str,
        permissions: dict[str, Any] | None = None,
        published: bool | None = None,
        pinned: bool | None = None,
    ) -> None:
        with self._conn() as c:
            if permissions is not None:
                c.execute("UPDATE sandbox_apps SET permissions_json = ? WHERE slug = ?", (json.dumps(permissions), slug))
            if published is not None:
                c.execute("UPDATE sandbox_apps SET published = ? WHERE slug = ?", (int(bool(published)), slug))
            if pinned is not None:
                c.execute("UPDATE sandbox_apps SET pinned = ? WHERE slug = ?", (int(bool(pinned)), slug))

    # --- Workflows & Custom Tools ---
    def save_workflow(self, name: str, trigger_type: str, trigger_config: dict[str, Any], agent_specs: list[dict[str, Any]]) -> dict[str, Any]:
        wid = f"wf-{uuid.uuid4().hex[:8]}"
        with self._conn() as c:
            c.execute(
                "INSERT INTO workflows (id, name, trigger_type, trigger_config, agent_specs_json, enabled) VALUES (?, ?, ?, ?, ?, 1)",
                (wid, name, trigger_type, json.dumps(trigger_config), json.dumps(agent_specs)),
            )
        return {"id": wid, "name": name, "trigger_type": trigger_type}

    def list_workflows(self) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM workflows").fetchall()
        return [{**dict(r), "agent_specs": json.loads(r["agent_specs_json"])} for r in rows]

    def get_workflow(self, wf_id: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM workflows WHERE id = ?", (wf_id,)).fetchone()
        return {**dict(row), "agent_specs": json.loads(row["agent_specs_json"])} if row else None

    def delete_workflow(self, wf_id: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM workflows WHERE id = ?", (wf_id,))

    def mark_workflow_run(self, wf_id: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE workflows SET last_run = ? WHERE id = ?", (time.time(), wf_id))

    def save_custom_tool(self, name: str, description: str, parameters: dict[str, Any], command_template: str, requires_approval: bool = True) -> None:
        with self._conn() as c:
            c.execute(
                """INSERT INTO custom_tools (name, description, parameters_json, command_template, requires_approval)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET description=excluded.description, parameters_json=excluded.parameters_json,
                   command_template=excluded.command_template, requires_approval=excluded.requires_approval""",
                (name, description, json.dumps(parameters), command_template, int(requires_approval)),
            )

    def list_custom_tools(self) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM custom_tools ORDER BY name ASC").fetchall()
        return [{**dict(r), "parameters": json.loads(r["parameters_json"])} for r in rows]

    def delete_custom_tool(self, name: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM custom_tools WHERE name = ?", (name,))

    def _load_settings_cache_locked(self) -> dict[str, Any]:
        if self._settings_cache is None:
            with self._conn() as c:
                rows = c.execute("SELECT key, value_json FROM settings").fetchall()
            loaded: dict[str, Any] = dict(DEFAULT_COMPUTE_SETTINGS)
            for r in rows:
                try:
                    loaded[r["key"]] = json.loads(r["value_json"])
                except Exception:
                    loaded[r["key"]] = r["value_json"]
            loaded.update(LOCKED_COMPUTE_SETTINGS)
            self._settings_cache = loaded
        return self._settings_cache

    def get_all_settings(self) -> dict[str, Any]:
        with self._write_lock:
            result = dict(self._load_settings_cache_locked())
            result.update(LOCKED_COMPUTE_SETTINGS)
            return result

    def get_setting(self, key: str, default: Any = None) -> Any:
        if key in LOCKED_COMPUTE_SETTINGS:
            return LOCKED_COMPUTE_SETTINGS[key]
        with self._write_lock:
            cache = self._load_settings_cache_locked()
            if key in cache:
                return cache[key]
            return default

    def set_setting(self, key: str, value: Any) -> None:
        if key in LOCKED_COMPUTE_SETTINGS:
            value = LOCKED_COMPUTE_SETTINGS[key]
        with self._write_lock:
            with self._conn() as c:
                c.execute(
                    "INSERT INTO settings (key, value_json) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                    (key, json.dumps(value)),
                )
            if self._settings_cache is not None:
                self._settings_cache[key] = value
            if key == "system_prompt":
                self._system_prompt_cache = None

    def get_system_prompt(self) -> str:
        with self._write_lock:
            if self._system_prompt_cache is not None:
                return self._system_prompt_cache
            val = self.get_setting("system_prompt")
            resolved = val.strip() if isinstance(val, str) and val.strip() else DEFAULT_SYSTEM_PROMPT
            self._system_prompt_cache = resolved
            return resolved

    def set_system_prompt(self, prompt: str) -> str:
        cleaned = (prompt or "").strip() or DEFAULT_SYSTEM_PROMPT
        self.set_setting("system_prompt", cleaned)
        with self._write_lock:
            self._system_prompt_cache = cleaned
        return cleaned

    def reset_system_prompt(self) -> str:
        self.set_setting("system_prompt", DEFAULT_SYSTEM_PROMPT)
        with self._write_lock:
            self._system_prompt_cache = DEFAULT_SYSTEM_PROMPT
        return DEFAULT_SYSTEM_PROMPT

    def export_everything(self) -> dict[str, Any]:
        return {
            "projects": self.list_projects(),
            "conversations": [self.get_conversation(c["id"]) for c in self.list_conversations()],
            "memories": self.list_memories(),
            "knowledge_docs": self.list_knowledge_docs(),
            "media": self.list_media(),
            "apps": self.list_apps(),
            "workflows": self.list_workflows(),
            "custom_tools": self.list_custom_tools(),
            "settings": self.get_all_settings(),
        }

    # --- Prompt / Persona Library ---
    def list_prompts(self) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM prompt_library ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def save_prompt(
        self,
        name: str,
        system_prompt: str,
        role: str = "assistant",
        description: str = "",
        temperature: float = 0.7,
        thinking_mode: str = "standard",
    ) -> dict[str, Any]:
        pid = f"prm-{uuid.uuid4().hex[:8]}"
        now = time.time()
        with self._conn() as c:
            c.execute(
                "INSERT INTO prompt_library (id, name, system_prompt, role, description, temperature, thinking_mode, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, name, system_prompt, role, description, float(temperature), thinking_mode, now),
            )
        return {
            "id": pid,
            "name": name,
            "system_prompt": system_prompt,
            "role": role,
            "description": description,
            "temperature": float(temperature),
            "thinking_mode": thinking_mode,
            "created_at": now,
        }

    def update_prompt(
        self,
        prompt_id: str,
        name: str | None = None,
        system_prompt: str | None = None,
        description: str | None = None,
        temperature: float | None = None,
        thinking_mode: str | None = None,
    ) -> dict[str, Any] | None:
        updates: dict[str, Any] = {}
        if name is not None and name.strip():
            updates["name"] = name.strip()
        if system_prompt is not None and system_prompt.strip():
            updates["system_prompt"] = system_prompt.strip()
        if description is not None:
            updates["description"] = description.strip()
        if temperature is not None:
            updates["temperature"] = float(temperature)
        if thinking_mode is not None:
            updates["thinking_mode"] = thinking_mode
        if updates:
            sets = ", ".join(f"{k} = ?" for k in updates)
            vals = list(updates.values()) + [prompt_id]
            with self._conn() as c:
                c.execute(f"UPDATE prompt_library SET {sets} WHERE id = ?", vals)
        with self._conn() as c:
            row = c.execute("SELECT * FROM prompt_library WHERE id = ?", (prompt_id,)).fetchone()
        return dict(row) if row else None

    def delete_prompt(self, prompt_id: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM prompt_library WHERE id = ?", (prompt_id,))

    # --- Self-Code Patches & Rollback (L4) ---
    def save_patch(
        self, agent_id: str, target_path: str, diff_text: str, prev_content: str, new_content: str, status: str = "pending"
    ) -> dict[str, Any]:
        pid = f"patch-{uuid.uuid4().hex[:8]}"
        now = time.time()
        with self._conn() as c:
            c.execute(
                """INSERT INTO self_code_patches
                   (id, agent_id, target_path, diff_text, prev_content, new_content, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (pid, agent_id, target_path, diff_text, prev_content, new_content, status, now),
            )
        return {"id": pid, "agent_id": agent_id, "target_path": target_path, "status": status, "created_at": now}

    def update_patch_status(self, patch_id: str, status: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE self_code_patches SET status = ? WHERE id = ?", (status, patch_id))

    def list_patches(self) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT id, agent_id, target_path, diff_text, status, created_at FROM self_code_patches ORDER BY created_at DESC LIMIT 30"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_patch(self, patch_id: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM self_code_patches WHERE id = ?", (patch_id,)).fetchone()
        return dict(row) if row else None

    # --- Projects ---
    def list_projects(self) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
        return [dict(r) for r in rows]

    def get_project(self, pid: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
        return dict(row) if row else None

    def create_project(
        self,
        name: str,
        description: str = "",
        system_prompt: str = "",
        persona_id: str = "",
    ) -> dict[str, Any]:
        pid = f"proj-{uuid.uuid4().hex[:8]}"
        now = time.time()
        clean_name = (name or "").strip() or "Untitled Project"
        with self._conn() as c:
            c.execute(
                """INSERT INTO projects
                   (id, name, description, system_prompt, persona_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    pid,
                    clean_name,
                    (description or "").strip(),
                    (system_prompt or "").strip(),
                    (persona_id or "").strip(),
                    now,
                    now,
                ),
            )
        return self.get_project(pid)  # type: ignore[return-value]

    def update_project(
        self,
        pid: str,
        name: str | None = None,
        description: str | None = None,
        system_prompt: str | None = None,
        persona_id: str | None = None,
    ) -> dict[str, Any] | None:
        updates: dict[str, Any] = {}
        if name is not None and str(name).strip():
            updates["name"] = str(name).strip()
        if description is not None:
            updates["description"] = str(description).strip()
        if system_prompt is not None:
            updates["system_prompt"] = str(system_prompt).strip()
        if persona_id is not None:
            updates["persona_id"] = str(persona_id).strip()
        if updates:
            updates["updated_at"] = time.time()
            sets = ", ".join(f"{k} = ?" for k in updates)
            vals = list(updates.values()) + [pid]
            with self._conn() as c:
                c.execute(f"UPDATE projects SET {sets} WHERE id = ?", vals)
        return self.get_project(pid)

    def delete_project(self, pid: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE conversations SET project_id = '' WHERE project_id = ?", (pid,))
            c.execute("UPDATE knowledge_docs SET project_id = '' WHERE project_id = ?", (pid,))
            c.execute("UPDATE memories SET project_id = '' WHERE project_id = ?", (pid,))
            c.execute("UPDATE standby_agents SET project_id = '' WHERE project_id = ?", (pid,))
            c.execute("DELETE FROM projects WHERE id = ?", (pid,))

    # --- Standby / Retained Agents ---
    def list_standby_agents(self, project_id: str = "", conv_id: str = "") -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if conv_id:
            clauses.append("conv_id = ?")
            params.append(conv_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._conn() as c:
            rows = c.execute(
                f"SELECT * FROM standby_agents {where} ORDER BY updated_at DESC",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def get_standby_agent(self, agent_id: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM standby_agents WHERE id = ?", (agent_id,)).fetchone()
        return dict(row) if row else None

    def upsert_standby_agent(
        self,
        agent_id: str,
        name: str,
        role: str,
        objective: str = "",
        system_persona: str = "",
        model_id: str = "",
        retention_mode: str = "project",
        conv_id: str = "",
        project_id: str = "",
        last_summary: str = "",
        surface: str = "swarm",
    ) -> dict[str, Any]:
        now = time.time()
        clean_id = (agent_id or f"standby-{uuid.uuid4().hex[:8]}").strip()
        existing = self.get_standby_agent(clean_id)
        created_at = float(existing["created_at"]) if existing and existing.get("created_at") else now
        with self._conn() as c:
            c.execute(
                """INSERT INTO standby_agents
                   (id, name, role, objective, system_persona, model_id, retention_mode,
                    conv_id, project_id, last_summary, surface, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     name = excluded.name,
                     role = excluded.role,
                     objective = excluded.objective,
                     system_persona = excluded.system_persona,
                     model_id = excluded.model_id,
                     retention_mode = excluded.retention_mode,
                     conv_id = excluded.conv_id,
                     project_id = excluded.project_id,
                     last_summary = excluded.last_summary,
                     surface = excluded.surface,
                     updated_at = excluded.updated_at""",
                (
                    clean_id,
                    (name or "Standby Frog").strip(),
                    (role or "clone").strip(),
                    (objective or "").strip(),
                    (system_persona or "").strip(),
                    (model_id or "").strip(),
                    (retention_mode or "project").strip(),
                    (conv_id or "").strip(),
                    (project_id or "").strip(),
                    (last_summary or "").strip()[:1200],
                    (surface or "swarm").strip(),
                    created_at,
                    now,
                ),
            )
        return self.get_standby_agent(clean_id)  # type: ignore[return-value]

    def remove_standby_agent(self, agent_id: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM standby_agents WHERE id = ?", (agent_id,))
