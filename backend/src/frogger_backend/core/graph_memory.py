"""Hierarchical + Graph Memory (SQLite WAL + FTS5 + hybrid BM25/graph/recency retrieval)."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator

from frogger_backend.core.config import get_config
from frogger_backend.core.logging import get_logger

if TYPE_CHECKING:
    from frogger_backend.core.world_model import PersonalWorldModel

logger = get_logger("frogger.graph_memory")

# --- Constants (zero magic numbers) ---
SQLITE_BUSY_TIMEOUT_MS = 5000
LEVEL_ATOMIC = 0
LEVEL_CLUSTER = 1
LEVEL_DOMAIN = 2
VALID_LEVELS = frozenset({LEVEL_ATOMIC, LEVEL_CLUSTER, LEVEL_DOMAIN})

DEFAULT_IMPORTANCE = 0.6
DEFAULT_EDGE_WEIGHT = 0.8
MAX_SEARCH_HOPS = 2

# Hybrid scoring weights (sum cleanly to calibrated composite score)
WEIGHT_BM25 = 0.55
WEIGHT_GRAPH = 0.25
WEIGHT_RECENCY = 0.12
WEIGHT_IMPORTANCE = 0.08
RECENCY_HALF_LIFE_DAYS = 14.0
HOP_DECAY_FACTOR = 0.55
SUMMARY_MAX_MEMBERS = 16


def _build_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]+", query or "")
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens[:24])


def _clamp_unit(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _normalize_edge_type(edge_type: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_]+", "_", (edge_type or "related_to").strip().lower()).strip("_")
    return cleaned or "related_to"


def _recency_score(updated_at: float, now: float) -> float:
    age_days = max(0.0, (now - updated_at) / 86400.0)
    return math.exp(-math.log(2.0) * (age_days / RECENCY_HALF_LIFE_DAYS))


class GraphMemoryStore:
    """Multi-level hierarchical + graph memory sharing Frogger's SQLite WAL database."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        resolved = Path(db_path) if db_path is not None else get_config().db_path
        self.db_path: Path = resolved
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._write_lock = threading.RLock()
        self._conns: list[sqlite3.Connection] = []
        self._fts5_enabled: bool = False
        self._init_schema()

    def _get_connection(self) -> sqlite3.Connection:
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS};")
            conn.execute("PRAGMA foreign_keys=ON;")
            self._local.conn = conn
            with self._write_lock:
                self._conns.append(conn)
        return conn

    def close(self) -> None:
        with self._write_lock:
            for conn in self._conns:
                try:
                    conn.close()
                except Exception:
                    pass
            self._conns.clear()
            self._local.conn = None

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self._get_connection()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def _init_schema(self) -> None:
        with self._tx() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS gm_nodes (
                    id TEXT PRIMARY KEY,
                    level INTEGER NOT NULL DEFAULT 0,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    topic TEXT NOT NULL DEFAULT '',
                    project_id TEXT,
                    importance REAL NOT NULL DEFAULT 0.6,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    source_ref TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_gm_nodes_level_topic
                    ON gm_nodes(level, topic);
                CREATE INDEX IF NOT EXISTS idx_gm_nodes_project
                    ON gm_nodes(project_id);

                CREATE TABLE IF NOT EXISTS gm_edges (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    edge_type TEXT NOT NULL DEFAULT 'related_to',
                    weight REAL NOT NULL DEFAULT 0.8,
                    evidence TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_gm_edges_source
                    ON gm_edges(source_id);
                CREATE INDEX IF NOT EXISTS idx_gm_edges_target
                    ON gm_edges(target_id);

                CREATE TABLE IF NOT EXISTS gm_summaries (
                    id TEXT PRIMARY KEY,
                    level INTEGER NOT NULL DEFAULT 1,
                    cluster_key TEXT NOT NULL,
                    node_id TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    member_count INTEGER NOT NULL DEFAULT 0,
                    project_id TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_gm_summaries_cluster
                    ON gm_summaries(level, cluster_key, COALESCE(project_id, ''));
                """
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS gm_nodes_fts USING fts5(
                        node_id UNINDEXED,
                        title,
                        content,
                        topic,
                        metadata_json
                    );
                    """
                )
                self._fts5_enabled = True
            except sqlite3.OperationalError as exc:
                self._fts5_enabled = False
                logger.warning("gm_fts5_unavailable", error=str(exc))

    def _sync_node_fts(self, conn: sqlite3.Connection, row: dict[str, Any]) -> None:
        if not self._fts5_enabled:
            return
        conn.execute("DELETE FROM gm_nodes_fts WHERE node_id = ?", (row["id"],))
        conn.execute(
            """
            INSERT INTO gm_nodes_fts(node_id, title, content, topic, metadata_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                row["id"],
                row["title"],
                row["content"],
                row["topic"],
                row["metadata_json"],
            ),
        )

    @staticmethod
    def _row_to_node(row: sqlite3.Row) -> dict[str, Any]:
        try:
            meta = json.loads(row["metadata_json"] or "{}")
            if not isinstance(meta, dict):
                meta = {}
        except Exception:
            meta = {}
        return {
            "id": str(row["id"]),
            "level": int(row["level"]),
            "title": str(row["title"]),
            "content": str(row["content"]),
            "topic": str(row["topic"]),
            "project_id": row["project_id"],
            "importance": float(row["importance"]),
            "metadata": meta,
            "source_ref": str(row["source_ref"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    @staticmethod
    def _row_to_edge(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "source_id": str(row["source_id"]),
            "target_id": str(row["target_id"]),
            "edge_type": str(row["edge_type"]),
            "weight": float(row["weight"]),
            "evidence": str(row["evidence"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def upsert_node(
        self,
        title: str,
        content: str = "",
        *,
        node_id: str | None = None,
        level: int = LEVEL_ATOMIC,
        topic: str = "",
        project_id: str | None = None,
        importance: float = DEFAULT_IMPORTANCE,
        metadata: dict[str, Any] | None = None,
        source_ref: str = "",
    ) -> dict[str, Any]:
        """Insert or update a hierarchical memory node and sync FTS5."""
        clean_title = re.sub(r"\s+", " ", (title or "").strip())
        if not clean_title:
            raise ValueError("Node title must be non-empty")
        lvl = int(level) if int(level) in VALID_LEVELS else LEVEL_ATOMIC
        imp = round(_clamp_unit(importance), 4)
        now = time.time()

        with self._tx() as conn:
            existing: sqlite3.Row | None = None
            if node_id:
                existing = conn.execute(
                    "SELECT * FROM gm_nodes WHERE id = ?", (node_id,)
                ).fetchone()
            elif source_ref:
                existing = conn.execute(
                    "SELECT * FROM gm_nodes WHERE source_ref = ? AND level = ?",
                    (source_ref, lvl),
                ).fetchone()

            if existing is not None:
                try:
                    prev_meta = json.loads(existing["metadata_json"] or "{}")
                except Exception:
                    prev_meta = {}
                merged_meta = {**prev_meta, **(metadata or {})}
                meta_json = json.dumps(merged_meta, ensure_ascii=False)
                new_content = content.strip() if content and content.strip() else existing["content"]
                new_topic = topic.strip() if topic and topic.strip() else existing["topic"]
                new_project = project_id if project_id is not None else existing["project_id"]
                new_imp = round(max(float(existing["importance"]), imp), 4)

                conn.execute(
                    """
                    UPDATE gm_nodes
                    SET level = ?, title = ?, content = ?, topic = ?, project_id = ?,
                        importance = ?, metadata_json = ?, source_ref = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        lvl,
                        clean_title,
                        new_content,
                        new_topic,
                        new_project,
                        new_imp,
                        meta_json,
                        source_ref or existing["source_ref"],
                        now,
                        existing["id"],
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM gm_nodes WHERE id = ?", (existing["id"],)
                ).fetchone()
                assert row is not None
                self._sync_node_fts(conn, dict(row))
                return self._row_to_node(row)

            nid = node_id or f"gm_{uuid.uuid4().hex[:12]}"
            meta_json = json.dumps(dict(metadata or {}), ensure_ascii=False)
            conn.execute(
                """
                INSERT INTO gm_nodes(
                    id, level, title, content, topic, project_id, importance,
                    metadata_json, source_ref, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    nid,
                    lvl,
                    clean_title,
                    content.strip(),
                    topic.strip(),
                    project_id,
                    imp,
                    meta_json,
                    source_ref.strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM gm_nodes WHERE id = ?", (nid,)).fetchone()
            assert row is not None
            self._sync_node_fts(conn, dict(row))
            return self._row_to_node(row)

    def link_nodes(
        self,
        source_id: str,
        target_id: str,
        edge_type: str = "related_to",
        *,
        weight: float = DEFAULT_EDGE_WEIGHT,
        evidence: str = "",
    ) -> dict[str, Any]:
        """Create or reinforce a directed edge between two graph memory nodes."""
        if not source_id or not target_id or source_id == target_id:
            raise ValueError("source_id and target_id must be distinct non-empty IDs")
        norm_type = _normalize_edge_type(edge_type)
        w = round(_clamp_unit(weight), 4)
        now = time.time()

        with self._tx() as conn:
            existing = conn.execute(
                """
                SELECT * FROM gm_edges
                WHERE source_id = ? AND target_id = ? AND edge_type = ?
                """,
                (source_id, target_id, norm_type),
            ).fetchone()
            if existing is not None:
                new_w = round(max(float(existing["weight"]), w), 4)
                new_ev = evidence.strip() if evidence and evidence.strip() else existing["evidence"]
                conn.execute(
                    """
                    UPDATE gm_edges SET weight = ?, evidence = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_w, new_ev, now, existing["id"]),
                )
                row = conn.execute(
                    "SELECT * FROM gm_edges WHERE id = ?", (existing["id"],)
                ).fetchone()
                assert row is not None
                return self._row_to_edge(row)

            eid = f"gme_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO gm_edges(
                    id, source_id, target_id, edge_type, weight, evidence, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (eid, source_id, target_id, norm_type, w, evidence.strip(), now, now),
            )
            row = conn.execute("SELECT * FROM gm_edges WHERE id = ?", (eid,)).fetchone()
            assert row is not None
            return self._row_to_edge(row)

    def summarize_cluster(
        self,
        cluster_key: str,
        *,
        level: int = LEVEL_CLUSTER,
        project_id: str | None = None,
        summary_text: str | None = None,
    ) -> dict[str, Any]:
        """Build or refresh a level-1 topic cluster summary or level-2 domain overview."""
        clean_key = (cluster_key or "").strip()
        if not clean_key:
            raise ValueError("cluster_key must be non-empty")
        target_level = LEVEL_DOMAIN if int(level) >= LEVEL_DOMAIN else LEVEL_CLUSTER
        child_level = target_level - 1
        now = time.time()

        conn = self._get_connection()
        if target_level == LEVEL_CLUSTER:
            sql = "SELECT * FROM gm_nodes WHERE level = ? AND topic = ?"
            params: list[Any] = [child_level, clean_key]
        else:
            sql = "SELECT * FROM gm_nodes WHERE level = ?"
            params = [child_level]
        if project_id is not None:
            sql += " AND project_id = ?"
            params.append(project_id)
        sql += " ORDER BY importance DESC, updated_at DESC LIMIT ?"
        params.append(SUMMARY_MAX_MEMBERS)

        members = conn.execute(sql, params).fetchall()
        member_count = len(members)

        if summary_text and summary_text.strip():
            built_summary = summary_text.strip()
        elif members:
            snippets = [
                f"{r['title']}: {str(r['content'])[:110]}" if r["content"] else str(r["title"])
                for r in members[:8]
            ]
            built_summary = (
                f"Cluster '{clean_key}' ({member_count} items): " + "; ".join(snippets)
            )
        else:
            built_summary = f"Cluster '{clean_key}' (no items yet)."

        summary_node_id = f"gm_sum_l{target_level}_{re.sub(r'[^a-z0-9_]+', '_', clean_key.lower())}"
        if project_id:
            summary_node_id = f"{summary_node_id}_{re.sub(r'[^a-z0-9_]+', '_', project_id.lower())}"

        summary_node = self.upsert_node(
            title=f"[L{target_level} Summary] {clean_key}",
            content=built_summary,
            node_id=summary_node_id,
            level=target_level,
            topic=clean_key,
            project_id=project_id,
            importance=0.85 if target_level == LEVEL_DOMAIN else 0.75,
            metadata={"cluster_key": clean_key, "member_count": member_count},
            source_ref=f"summary:l{target_level}:{clean_key}",
        )

        for m in members:
            self.link_nodes(
                str(m["id"]),
                summary_node["id"],
                "belongs_to",
                weight=0.75,
                evidence=f"Summarized into L{target_level} cluster '{clean_key}'",
            )

        with self._tx() as wconn:
            sum_id = f"sum_{uuid.uuid4().hex[:12]}"
            wconn.execute(
                """
                INSERT INTO gm_summaries(
                    id, level, cluster_key, node_id, summary, member_count,
                    project_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(level, cluster_key, COALESCE(project_id, ''))
                DO UPDATE SET
                    node_id = excluded.node_id,
                    summary = excluded.summary,
                    member_count = excluded.member_count,
                    updated_at = excluded.updated_at
                """,
                (
                    sum_id,
                    target_level,
                    clean_key,
                    summary_node["id"],
                    built_summary,
                    member_count,
                    project_id,
                    now,
                    now,
                ),
            )

        return {
            "level": target_level,
            "cluster_key": clean_key,
            "node_id": summary_node["id"],
            "summary": built_summary,
            "member_count": member_count,
            "project_id": project_id,
            "updated_at": now,
        }

    def hybrid_search(
        self,
        query: str,
        limit: int = 8,
        hops: int = 1,
        project_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Hybrid retrieval combining FTS5 BM25 + 1-2 hop graph expansion + recency & importance."""
        conn = self._get_connection()
        now = time.time()
        max_results = max(1, int(limit))
        hop_depth = max(0, min(MAX_SEARCH_HOPS, int(hops)))

        # 1. Lexical seed retrieval (FTS5 BM25 or LIKE fallback)
        bm25_scores: dict[str, float] = {}
        node_cache: dict[str, dict[str, Any]] = {}
        fts_q = _build_fts_query(query)

        if fts_q and self._fts5_enabled:
            try:
                sql = """
                    SELECT n.*, bm25(gm_nodes_fts) AS raw_bm25
                    FROM gm_nodes_fts f
                    JOIN gm_nodes n ON n.id = f.node_id
                    WHERE gm_nodes_fts MATCH ?
                """
                params: list[Any] = [fts_q]
                if project_id is not None:
                    sql += " AND (n.project_id = ? OR n.project_id IS NULL)"
                    params.append(project_id)
                sql += " ORDER BY raw_bm25 ASC LIMIT ?"
                params.append(max_results * 3)
                rows = conn.execute(sql, params).fetchall()
                for r in rows:
                    nid = str(r["id"])
                    node_cache[nid] = self._row_to_node(r)
                    # SQLite bm25() returns smaller/more-negative values for better matches
                    raw = float(r["raw_bm25"])
                    bm25_scores[nid] = 1.0 / (1.0 + math.exp(raw))
            except sqlite3.OperationalError:
                pass

        if not bm25_scores and query.strip():
            like = f"%{query.strip()}%"
            sql = """
                SELECT * FROM gm_nodes
                WHERE (title LIKE ? OR content LIKE ? OR topic LIKE ?)
            """
            params = [like, like, like]
            if project_id is not None:
                sql += " AND (project_id = ? OR project_id IS NULL)"
                params.append(project_id)
            sql += " ORDER BY importance DESC, updated_at DESC LIMIT ?"
            params.append(max_results * 2)
            for idx, r in enumerate(conn.execute(sql, params).fetchall()):
                nid = str(r["id"])
                node_cache[nid] = self._row_to_node(r)
                bm25_scores[nid] = round(1.0 / (1.0 + 0.15 * idx), 4)

        # If query is empty, pull top recent/important nodes as seeds
        if not bm25_scores and not query.strip():
            sql = "SELECT * FROM gm_nodes"
            params = []
            if project_id is not None:
                sql += " WHERE (project_id = ? OR project_id IS NULL)"
                params.append(project_id)
            sql += " ORDER BY importance DESC, updated_at DESC LIMIT ?"
            params.append(max_results * 2)
            for r in conn.execute(sql, params).fetchall():
                nid = str(r["id"])
                node_cache[nid] = self._row_to_node(r)
                bm25_scores[nid] = 0.0

        # 2. Multi-hop graph neighborhood expansion
        graph_boost: dict[str, float] = {nid: 0.0 for nid in bm25_scores}
        frontier: dict[str, float] = {
            nid: max(score, 0.25) for nid, score in bm25_scores.items()
        }

        for hop in range(1, hop_depth + 1):
            if not frontier:
                break
            decay = HOP_DECAY_FACTOR ** hop
            frontier_ids = list(frontier.keys())
            placeholders = ",".join("?" for _ in frontier_ids)
            edge_rows = conn.execute(
                f"""
                SELECT * FROM gm_edges
                WHERE source_id IN ({placeholders}) OR target_id IN ({placeholders})
                """,
                [*frontier_ids, *frontier_ids],
            ).fetchall()

            next_frontier: dict[str, float] = {}
            for er in edge_rows:
                s_id = str(er["source_id"])
                t_id = str(er["target_id"])
                w = float(er["weight"])
                if s_id in frontier:
                    contrib = frontier[s_id] * w * decay
                    graph_boost[t_id] = min(1.0, graph_boost.get(t_id, 0.0) + contrib)
                    if contrib > next_frontier.get(t_id, 0.0):
                        next_frontier[t_id] = contrib
                if t_id in frontier:
                    contrib = frontier[t_id] * w * decay
                    graph_boost[s_id] = min(1.0, graph_boost.get(s_id, 0.0) + contrib)
                    if contrib > next_frontier.get(s_id, 0.0):
                        next_frontier[s_id] = contrib
            frontier = next_frontier

        # Fetch any newly discovered neighbor nodes
        missing_ids = [nid for nid in graph_boost if nid not in node_cache]
        if missing_ids:
            placeholders = ",".join("?" for _ in missing_ids)
            for r in conn.execute(
                f"SELECT * FROM gm_nodes WHERE id IN ({placeholders})", missing_ids
            ).fetchall():
                if project_id is not None and r["project_id"] not in (None, project_id):
                    continue
                node_cache[str(r["id"])] = self._row_to_node(r)

        # 3. Combine scores with transparent breakdown
        ranked: list[dict[str, Any]] = []
        for nid, node in node_cache.items():
            s_bm25 = round(bm25_scores.get(nid, 0.0), 4)
            s_graph = round(min(1.0, graph_boost.get(nid, 0.0)), 4)
            s_recency = round(_recency_score(node["updated_at"], now), 4)
            s_imp = round(_clamp_unit(node["importance"]), 4)
            total = round(
                (WEIGHT_BM25 * s_bm25)
                + (WEIGHT_GRAPH * s_graph)
                + (WEIGHT_RECENCY * s_recency)
                + (WEIGHT_IMPORTANCE * s_imp),
                4,
            )
            ranked.append(
                {
                    **node,
                    "scores": {
                        "bm25": s_bm25,
                        "graph_boost": s_graph,
                        "recency": s_recency,
                        "importance": s_imp,
                        "total": total,
                    },
                }
            )

        ranked.sort(key=lambda item: item["scores"]["total"], reverse=True)
        return ranked[:max_results]

    def sync_from_world_model(self, world_model: PersonalWorldModel) -> dict[str, Any]:
        """Idempotently sync entities, relations, and open loops from PersonalWorldModel."""
        entities = world_model.list_entities(status="active", limit=1000)
        nodes_synced = 0
        edges_synced = 0
        topics_seen: set[str] = set()

        for ent in entities:
            proj_id = ent.attributes.get("project_id") if isinstance(ent.attributes, dict) else None
            self.upsert_node(
                title=ent.name,
                content=ent.summary,
                node_id=f"wm_{ent.id}",
                level=LEVEL_ATOMIC,
                topic=ent.kind.value,
                project_id=str(proj_id) if proj_id else None,
                importance=ent.salience,
                metadata={
                    "wm_entity_id": ent.id,
                    "kind": ent.kind.value,
                    "confidence": ent.confidence,
                    "revision": ent.revision,
                },
                source_ref=f"wm_entity:{ent.id}",
            )
            nodes_synced += 1
            topics_seen.add(ent.kind.value)

        # Mirror active relations
        scene = world_model.get_3d_scene(include_resolved=False)
        for edge in scene.edges:
            self.link_nodes(
                f"wm_{edge.source_id}",
                f"wm_{edge.target_id}",
                edge.rel_type,
                weight=edge.weight,
                evidence=edge.evidence,
            )
            edges_synced += 1

        # Mirror open loops as high-salience atomic nodes
        for lp in scene.open_loops:
            if lp.status != "open":
                continue
            lp_node = self.upsert_node(
                title=lp.title,
                content=lp.details or f"Open loop ({lp.priority})",
                node_id=f"wm_{lp.id}",
                level=LEVEL_ATOMIC,
                topic="open_loop",
                importance=0.85 if lp.priority in ("high", "urgent") else 0.7,
                metadata={"wm_loop_id": lp.id, "priority": lp.priority, "due_hint": lp.due_hint},
                source_ref=f"wm_loop:{lp.id}",
            )
            nodes_synced += 1
            topics_seen.add("open_loop")
            if lp.entity_id:
                self.link_nodes(
                    lp_node["id"],
                    f"wm_{lp.entity_id}",
                    "open_loop_for",
                    weight=0.85,
                    evidence=lp.title,
                )
                edges_synced += 1

        # Refresh L1 cluster summaries & L2 domain overview
        summaries_updated = 0
        for topic in sorted(topics_seen):
            self.summarize_cluster(topic, level=LEVEL_CLUSTER)
            summaries_updated += 1
        if topics_seen:
            self.summarize_cluster("personal_world", level=LEVEL_DOMAIN)
            summaries_updated += 1

        logger.info(
            "graph_memory_synced_from_world_model",
            nodes_synced=nodes_synced,
            edges_synced=edges_synced,
            summaries_updated=summaries_updated,
        )
        return {
            "nodes_synced": nodes_synced,
            "edges_synced": edges_synced,
            "summaries_updated": summaries_updated,
        }
