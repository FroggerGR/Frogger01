"""Continuous Personal World Model (SQLite WAL + FTS5 + 3D spatial layout) for Frogger 1."""

from __future__ import annotations

import difflib
import json
import math
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from typing import Any, Iterator

from pydantic import BaseModel, Field

from frogger_backend.core.config import get_config
from frogger_backend.core.logging import get_logger

logger = get_logger("frogger.world_model")

# --- Constants (zero magic numbers) ---
SQLITE_BUSY_TIMEOUT_MS = 5000
GOLDEN_ANGLE_RAD = math.pi * (3.0 - math.sqrt(5.0))
CLUSTER_RING_RADIUS = 14.0
SPIRAL_RADIAL_STEP = 1.65
SPIRAL_VERTICAL_STEP = 0.55
MIN_CONFIDENCE = 0.0
MAX_CONFIDENCE = 1.0
DEFAULT_CONFIDENCE = 0.8
DEFAULT_SALIENCE = 0.6
MIN_SALIENCE_FLOOR = 0.15
STALE_DECAY_DAYS = 7.0
STALE_DECAY_FACTOR = 0.92
OVERDUE_LOOP_DAYS = 7.0
NEAR_DUPLICATE_SIMILARITY = 0.88
BASE_NODE_RADIUS = 0.45
SALIENCE_RADIUS_SCALE = 0.85
ROOT_DEVICE_NAME = "Frogger 1 Appliance"
ROOT_DEVICE_SUMMARY = (
    "Offline-first pocket AI appliance running local LLMs, NPU audio, and personal world memory."
)
VALID_PRIORITIES = frozenset({"low", "normal", "high", "urgent"})
VALID_ENTITY_STATUSES = frozenset({"active", "archived", "merged"})


class RevisionConflictError(ValueError):
    """Raised when an entity update's expected_revision does not match the stored revision."""

    def __init__(self, entity_id: str, expected: int, actual: int) -> None:
        self.entity_id = entity_id
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"Revision conflict for entity '{entity_id}': expected {expected}, found {actual}"
        )


class EntityKind(str, Enum):
    """Canonical entity categories in the Personal World Model."""

    person = "person"
    project = "project"
    preference = "preference"
    goal = "goal"
    concept = "concept"
    device = "device"
    place = "place"
    artifact = "artifact"
    open_loop = "open_loop"
    fact = "fact"


# Deterministic cluster layout metadata: (color_hex, label, base_centroid_xyz)
ENTITY_KIND_LAYOUT: dict[EntityKind, dict[str, Any]] = {
    EntityKind.device: {
        "color": "#2dd4bf",
        "role": "teal",
        "label": "Devices",
        "centroid": (0.0, 0.0, 0.0),
    },
    EntityKind.person: {
        "color": "#38bdf8",
        "role": "sky",
        "label": "People",
        "centroid": (CLUSTER_RING_RADIUS, 2.2, 0.0),
    },
    EntityKind.project: {
        "color": "#4ade80",
        "role": "emerald",
        "label": "Projects",
        "centroid": (
            CLUSTER_RING_RADIUS * math.cos(math.radians(40)),
            1.2,
            CLUSTER_RING_RADIUS * math.sin(math.radians(40)),
        ),
    },
    EntityKind.goal: {
        "color": "#fbbf24",
        "role": "amber",
        "label": "Goals",
        "centroid": (
            CLUSTER_RING_RADIUS * math.cos(math.radians(80)),
            3.4,
            CLUSTER_RING_RADIUS * math.sin(math.radians(80)),
        ),
    },
    EntityKind.preference: {
        "color": "#f472b6",
        "role": "pink",
        "label": "Preferences",
        "centroid": (
            CLUSTER_RING_RADIUS * math.cos(math.radians(120)),
            -1.4,
            CLUSTER_RING_RADIUS * math.sin(math.radians(120)),
        ),
    },
    EntityKind.concept: {
        "color": "#a78bfa",
        "role": "violet",
        "label": "Concepts",
        "centroid": (
            CLUSTER_RING_RADIUS * math.cos(math.radians(160)),
            2.6,
            CLUSTER_RING_RADIUS * math.sin(math.radians(160)),
        ),
    },
    EntityKind.place: {
        "color": "#fb923c",
        "role": "orange",
        "label": "Places",
        "centroid": (
            CLUSTER_RING_RADIUS * math.cos(math.radians(200)),
            -2.2,
            CLUSTER_RING_RADIUS * math.sin(math.radians(200)),
        ),
    },
    EntityKind.artifact: {
        "color": "#60a5fa",
        "role": "blue",
        "label": "Artifacts",
        "centroid": (
            CLUSTER_RING_RADIUS * math.cos(math.radians(240)),
            0.8,
            CLUSTER_RING_RADIUS * math.sin(math.radians(240)),
        ),
    },
    EntityKind.open_loop: {
        "color": "#f87171",
        "role": "rose",
        "label": "Open Loops",
        "centroid": (
            CLUSTER_RING_RADIUS * math.cos(math.radians(280)),
            -0.8,
            CLUSTER_RING_RADIUS * math.sin(math.radians(280)),
        ),
    },
    EntityKind.fact: {
        "color": "#94a3b8",
        "role": "slate",
        "label": "Facts",
        "centroid": (
            CLUSTER_RING_RADIUS * math.cos(math.radians(320)),
            -2.6,
            CLUSTER_RING_RADIUS * math.sin(math.radians(320)),
        ),
    },
}


class WorldEntity(BaseModel):
    """Pydantic model representing a persistent entity in the Personal World Model."""

    id: str
    kind: EntityKind
    name: str
    summary: str = ""
    attributes: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(default=DEFAULT_CONFIDENCE, ge=MIN_CONFIDENCE, le=MAX_CONFIDENCE)
    salience: float = Field(default=DEFAULT_SALIENCE, ge=MIN_CONFIDENCE, le=MAX_CONFIDENCE)
    revision: int = Field(default=1, ge=1)
    status: str = "active"
    source_ref: str = ""
    pos_x: float = 0.0
    pos_y: float = 0.0
    pos_z: float = 0.0
    created_at: float
    updated_at: float


class WorldRelation(BaseModel):
    """Pydantic model representing a directed semantic relation between two entities."""

    id: str
    source_id: str
    target_id: str
    rel_type: str
    weight: float = Field(default=0.8, ge=0.0, le=1.0)
    evidence: str = ""
    revision: int = Field(default=1, ge=1)
    created_at: float
    updated_at: float


class OpenLoop(BaseModel):
    """Pydantic model representing an unresolved commitment, question, or follow-up."""

    id: str
    title: str
    details: str = ""
    priority: str = "normal"
    status: str = "open"
    entity_id: str | None = None
    due_hint: str = ""
    created_at: float
    updated_at: float
    resolved_at: float | None = None


class WorldUpsertRequest(BaseModel):
    """Validated request payload for upserting an entity into the World Model."""

    name: str = Field(..., min_length=1, max_length=240)
    kind: EntityKind = EntityKind.concept
    summary: str = ""
    attributes: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(default=DEFAULT_CONFIDENCE, ge=MIN_CONFIDENCE, le=MAX_CONFIDENCE)
    salience: float = Field(default=DEFAULT_SALIENCE, ge=MIN_CONFIDENCE, le=MAX_CONFIDENCE)
    actor: str = "agent"
    source_ref: str = ""
    expected_revision: int | None = None
    note: str = ""


class Scene3DNode(BaseModel):
    """3D viewer node representation."""

    id: str
    kind: EntityKind
    name: str
    summary: str
    attributes: dict[str, Any] = Field(default_factory=dict)
    confidence: float
    salience: float
    revision: int
    status: str
    x: float
    y: float
    z: float
    color: str
    color_role: str
    radius: float
    degree: int = 0
    updated_at: float


class Scene3DEdge(BaseModel):
    """3D viewer edge representation."""

    id: str
    source_id: str
    target_id: str
    rel_type: str
    weight: float
    evidence: str = ""


class Scene3DCluster(BaseModel):
    """3D cluster centroid summary by EntityKind."""

    kind: EntityKind
    label: str
    color: str
    color_role: str
    count: int
    x: float
    y: float
    z: float


class WorldSnapshot3D(BaseModel):
    """Complete payload for the 3D navigable Personal World Model viewer."""

    nodes: list[Scene3DNode] = Field(default_factory=list)
    edges: list[Scene3DEdge] = Field(default_factory=list)
    open_loops: list[OpenLoop] = Field(default_factory=list)
    clusters: list[Scene3DCluster] = Field(default_factory=list)
    stats: dict[str, Any] = Field(default_factory=dict)


def _normalize_name(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip()).lower()


def _normalize_rel_type(rel_type: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_]+", "_", (rel_type or "related_to").strip().lower()).strip("_")
    return cleaned or "related_to"


def _clamp_unit(value: float) -> float:
    return max(MIN_CONFIDENCE, min(MAX_CONFIDENCE, float(value)))


def _build_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]+", query or "")
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens[:24])


def _coerce_kind(kind: EntityKind | str) -> EntityKind:
    if isinstance(kind, EntityKind):
        return kind
    try:
        return EntityKind(str(kind).strip().lower())
    except ValueError:
        return EntityKind.concept


def _compute_3d_position(kind: EntityKind, index_in_kind: int) -> tuple[float, float, float]:
    """Deterministic 3D position clustered by EntityKind + golden-angle spiral."""
    layout = ENTITY_KIND_LAYOUT[kind]
    cx, cy, cz = layout["centroid"]
    if index_in_kind <= 0:
        return round(cx, 3), round(cy, 3), round(cz, 3)

    theta = index_in_kind * GOLDEN_ANGLE_RAD
    radius = SPIRAL_RADIAL_STEP * math.sqrt(float(index_in_kind))
    # Alternate gentle elevation above/below cluster plane for rich 3D depth
    elevation = math.sin(index_in_kind * 1.15) * SPIRAL_VERTICAL_STEP * math.sqrt(
        float(index_in_kind)
    )
    x = cx + radius * math.cos(theta)
    y = cy + elevation
    z = cz + radius * math.sin(theta)
    return round(x, 3), round(y, 3), round(z, 3)


def _merge_attributes(existing: dict[str, Any], incoming: dict[str, Any] | None) -> dict[str, Any]:
    """Safely merge incoming attributes into existing without clobbering with None."""
    merged = dict(existing)
    if not incoming:
        return merged
    for key, val in incoming.items():
        if val is None:
            continue
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **val}
        else:
            merged[key] = val
    return merged


class PersonalWorldModel:
    """SQLite-backed continuous Personal World Model with revisions, FTS5, and 3D layout."""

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
                CREATE TABLE IF NOT EXISTS wm_entities (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    name TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    attributes_json TEXT NOT NULL DEFAULT '{}',
                    confidence REAL NOT NULL DEFAULT 0.8,
                    salience REAL NOT NULL DEFAULT 0.6,
                    revision INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'active',
                    source_ref TEXT NOT NULL DEFAULT '',
                    pos_x REAL NOT NULL DEFAULT 0.0,
                    pos_y REAL NOT NULL DEFAULT 0.0,
                    pos_z REAL NOT NULL DEFAULT 0.0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_wm_entities_kind_status
                    ON wm_entities(kind, status);
                CREATE INDEX IF NOT EXISTS idx_wm_entities_updated
                    ON wm_entities(updated_at DESC);

                CREATE TABLE IF NOT EXISTS wm_relations (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    rel_type TEXT NOT NULL,
                    weight REAL NOT NULL DEFAULT 0.8,
                    evidence TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_wm_relations_source
                    ON wm_relations(source_id);
                CREATE INDEX IF NOT EXISTS idx_wm_relations_target
                    ON wm_relations(target_id);

                CREATE TABLE IF NOT EXISTS wm_open_loops (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '',
                    priority TEXT NOT NULL DEFAULT 'normal',
                    status TEXT NOT NULL DEFAULT 'open',
                    entity_id TEXT,
                    due_hint TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    resolved_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_wm_open_loops_status
                    ON wm_open_loops(status, priority);

                CREATE TABLE IF NOT EXISTS wm_revisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    actor TEXT NOT NULL,
                    op TEXT NOT NULL,
                    before_json TEXT NOT NULL DEFAULT '{}',
                    after_json TEXT NOT NULL DEFAULT '{}',
                    note TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_wm_revisions_entity
                    ON wm_revisions(entity_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS wm_reflections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    summary TEXT NOT NULL,
                    entities_touched INTEGER NOT NULL DEFAULT 0,
                    conflicts_resolved INTEGER NOT NULL DEFAULT 0,
                    loops_flagged INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                """
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS wm_entities_fts USING fts5(
                        entity_id UNINDEXED,
                        name,
                        summary,
                        kind,
                        attributes_json
                    );
                    """
                )
                self._fts5_enabled = True
            except sqlite3.OperationalError as exc:
                self._fts5_enabled = False
                logger.warning("wm_fts5_unavailable", error=str(exc))

    def _sync_entity_fts(self, conn: sqlite3.Connection, row: dict[str, Any]) -> None:
        if not self._fts5_enabled:
            return
        conn.execute("DELETE FROM wm_entities_fts WHERE entity_id = ?", (row["id"],))
        if row.get("status", "active") == "active":
            conn.execute(
                """
                INSERT INTO wm_entities_fts(entity_id, name, summary, kind, attributes_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    row["id"],
                    row["name"],
                    row["summary"],
                    row["kind"],
                    row["attributes_json"],
                ),
            )

    def _record_revision(
        self,
        conn: sqlite3.Connection,
        *,
        entity_id: str,
        revision: int,
        actor: str,
        op: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        note: str = "",
        created_at: float | None = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO wm_revisions(
                entity_id, revision, actor, op, before_json, after_json, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entity_id,
                int(revision),
                str(actor or "agent"),
                str(op),
                json.dumps(before or {}, ensure_ascii=False),
                json.dumps(after or {}, ensure_ascii=False),
                str(note or ""),
                created_at if created_at is not None else time.time(),
            ),
        )

    @staticmethod
    def _row_to_entity(row: sqlite3.Row) -> WorldEntity:
        try:
            attrs = json.loads(row["attributes_json"] or "{}")
            if not isinstance(attrs, dict):
                attrs = {}
        except Exception:
            attrs = {}
        return WorldEntity(
            id=row["id"],
            kind=_coerce_kind(row["kind"]),
            name=row["name"],
            summary=row["summary"],
            attributes=attrs,
            confidence=float(row["confidence"]),
            salience=float(row["salience"]),
            revision=int(row["revision"]),
            status=row["status"],
            source_ref=row["source_ref"],
            pos_x=float(row["pos_x"]),
            pos_y=float(row["pos_y"]),
            pos_z=float(row["pos_z"]),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

    @staticmethod
    def _row_to_relation(row: sqlite3.Row) -> WorldRelation:
        return WorldRelation(
            id=row["id"],
            source_id=row["source_id"],
            target_id=row["target_id"],
            rel_type=row["rel_type"],
            weight=float(row["weight"]),
            evidence=row["evidence"],
            revision=int(row["revision"]),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

    @staticmethod
    def _row_to_open_loop(row: sqlite3.Row) -> OpenLoop:
        return OpenLoop(
            id=row["id"],
            title=row["title"],
            details=row["details"],
            priority=row["priority"],
            status=row["status"],
            entity_id=row["entity_id"],
            due_hint=row["due_hint"],
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
            resolved_at=float(row["resolved_at"]) if row["resolved_at"] is not None else None,
        )

    def ensure_initial_seed(self) -> WorldEntity | None:
        """Seed 1 root node (Frogger 1 Appliance) if wm_entities is completely empty."""
        conn = self._get_connection()
        row = conn.execute("SELECT COUNT(*) AS cnt FROM wm_entities").fetchone()
        if row and int(row["cnt"]) > 0:
            return None
        return self.upsert_entity(
            name=ROOT_DEVICE_NAME,
            kind=EntityKind.device,
            summary=ROOT_DEVICE_SUMMARY,
            attributes={"role": "root_appliance", "offline_first": True},
            confidence=1.0,
            salience=0.95,
            actor="system_seed",
            source_ref="system:initial_seed",
            note="Initial root seed for 3D Personal World Model",
        )

    def _find_by_kind_and_name(
        self, conn: sqlite3.Connection, kind: EntityKind, name: str
    ) -> sqlite3.Row | None:
        norm = _normalize_name(name)
        rows = conn.execute(
            "SELECT * FROM wm_entities WHERE kind = ? AND status = 'active'",
            (kind.value,),
        ).fetchall()
        for r in rows:
            if _normalize_name(r["name"]) == norm:
                return r
        return None

    def _resolve_entity_row(self, conn: sqlite3.Connection, ref: str) -> sqlite3.Row | None:
        cleaned = (ref or "").strip()
        if not cleaned:
            return None
        by_id = conn.execute("SELECT * FROM wm_entities WHERE id = ?", (cleaned,)).fetchone()
        if by_id is not None:
            return by_id
        norm = _normalize_name(cleaned)
        rows = conn.execute(
            "SELECT * FROM wm_entities WHERE status = 'active' ORDER BY salience DESC, updated_at DESC"
        ).fetchall()
        for r in rows:
            if _normalize_name(r["name"]) == norm:
                return r
        return None

    def get_entity(self, entity_ref: str) -> WorldEntity | None:
        """Fetch an entity by ID or case-insensitive name."""
        conn = self._get_connection()
        row = self._resolve_entity_row(conn, entity_ref)
        return self._row_to_entity(row) if row is not None else None

    def list_entities(
        self,
        *,
        kind: EntityKind | str | None = None,
        status: str = "active",
        limit: int = 100,
    ) -> list[WorldEntity]:
        """List entities filtered by optional kind and status, ordered by salience."""
        conn = self._get_connection()
        clauses: list[str] = []
        params: list[Any] = []
        if kind is not None:
            clauses.append("kind = ?")
            params.append(_coerce_kind(kind).value)
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(limit)))
        rows = conn.execute(
            f"SELECT * FROM wm_entities {where} ORDER BY salience DESC, updated_at DESC LIMIT ?",
            params,
        ).fetchall()
        return [self._row_to_entity(r) for r in rows]

    def upsert_entity(
        self,
        name: str,
        kind: EntityKind | str,
        summary: str = "",
        attributes: dict[str, Any] | None = None,
        confidence: float = DEFAULT_CONFIDENCE,
        salience: float = DEFAULT_SALIENCE,
        actor: str = "agent",
        source_ref: str = "",
        expected_revision: int | None = None,
        note: str = "",
        status: str = "active",
    ) -> WorldEntity:
        """Idempotently create or update an entity by (kind, normalized_name) with revision audit."""
        clean_name = re.sub(r"\s+", " ", (name or "").strip())
        if not clean_name:
            raise ValueError("Entity name must be non-empty")
        entity_kind = _coerce_kind(kind)
        clean_status = status if status in VALID_ENTITY_STATUSES else "active"
        conf = _clamp_unit(confidence)
        sal = _clamp_unit(salience)
        now = time.time()

        with self._tx() as conn:
            existing = self._find_by_kind_and_name(conn, entity_kind, clean_name)
            if existing is not None:
                cur_rev = int(existing["revision"])
                if expected_revision is not None and cur_rev != int(expected_revision):
                    raise RevisionConflictError(existing["id"], int(expected_revision), cur_rev)

                before_model = self._row_to_entity(existing).model_dump(mode="json")
                merged_attrs = _merge_attributes(before_model["attributes"], attributes)
                new_summary = summary.strip() if summary and summary.strip() else existing["summary"]
                new_source = source_ref.strip() if source_ref and source_ref.strip() else existing["source_ref"]
                # Keep the higher of existing/incoming confidence & salience on reinforcement
                new_conf = round(max(float(existing["confidence"]), conf), 4)
                new_sal = round(max(float(existing["salience"]), sal), 4)
                new_rev = cur_rev + 1
                attrs_json = json.dumps(merged_attrs, ensure_ascii=False)

                preserved_name = (
                    existing["name"]
                    if (clean_name.islower() and not str(existing["name"]).islower())
                    else clean_name
                )
                conn.execute(
                    """
                    UPDATE wm_entities
                    SET name = ?, summary = ?, attributes_json = ?, confidence = ?,
                        salience = ?, revision = ?, status = ?, source_ref = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        preserved_name,
                        new_summary,
                        attrs_json,
                        new_conf,
                        new_sal,
                        new_rev,
                        clean_status,
                        new_source,
                        now,
                        existing["id"],
                    ),
                )
                updated_row = conn.execute(
                    "SELECT * FROM wm_entities WHERE id = ?", (existing["id"],)
                ).fetchone()
                assert updated_row is not None
                self._sync_entity_fts(conn, dict(updated_row))
                entity = self._row_to_entity(updated_row)
                self._record_revision(
                    conn,
                    entity_id=entity.id,
                    revision=entity.revision,
                    actor=actor,
                    op="update",
                    before=before_model,
                    after=entity.model_dump(mode="json"),
                    note=note,
                    created_at=now,
                )
                return entity

            # Creating a new entity
            if expected_revision is not None and expected_revision != 0:
                raise RevisionConflictError(clean_name, int(expected_revision), 0)

            count_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM wm_entities WHERE kind = ? AND status = 'active'",
                (entity_kind.value,),
            ).fetchone()
            slot_idx = int(count_row["cnt"]) if count_row else 0
            pos_x, pos_y, pos_z = _compute_3d_position(entity_kind, slot_idx)

            entity_id = f"ent_{uuid.uuid4().hex[:12]}"
            attrs_json = json.dumps(dict(attributes or {}), ensure_ascii=False)
            conn.execute(
                """
                INSERT INTO wm_entities(
                    id, kind, name, summary, attributes_json, confidence, salience,
                    revision, status, source_ref, pos_x, pos_y, pos_z, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entity_id,
                    entity_kind.value,
                    clean_name,
                    summary.strip(),
                    attrs_json,
                    round(conf, 4),
                    round(sal, 4),
                    clean_status,
                    source_ref.strip(),
                    pos_x,
                    pos_y,
                    pos_z,
                    now,
                    now,
                ),
            )
            inserted_row = conn.execute(
                "SELECT * FROM wm_entities WHERE id = ?", (entity_id,)
            ).fetchone()
            assert inserted_row is not None
            self._sync_entity_fts(conn, dict(inserted_row))
            entity = self._row_to_entity(inserted_row)
            self._record_revision(
                conn,
                entity_id=entity.id,
                revision=1,
                actor=actor,
                op="create",
                before=None,
                after=entity.model_dump(mode="json"),
                note=note,
                created_at=now,
            )
            return entity

    def link_entities(
        self,
        source: str,
        target: str,
        rel_type: str,
        weight: float = 0.8,
        evidence: str = "",
        actor: str = "agent",
    ) -> WorldRelation:
        """Create or reinforce a directed relation between two entities (by ID or name)."""
        norm_rel = _normalize_rel_type(rel_type)
        clamped_weight = _clamp_unit(weight)
        now = time.time()

        with self._tx() as conn:
            src_row = self._resolve_entity_row(conn, source)
            if src_row is None:
                raise KeyError(f"Source entity not found: {source!r}")
            tgt_row = self._resolve_entity_row(conn, target)
            if tgt_row is None:
                raise KeyError(f"Target entity not found: {target!r}")

            src_id = str(src_row["id"])
            tgt_id = str(tgt_row["id"])
            existing = conn.execute(
                """
                SELECT * FROM wm_relations
                WHERE source_id = ? AND target_id = ? AND rel_type = ?
                """,
                (src_id, tgt_id, norm_rel),
            ).fetchone()

            if existing is not None:
                before = self._row_to_relation(existing).model_dump(mode="json")
                new_rev = int(existing["revision"]) + 1
                new_weight = round(max(float(existing["weight"]), clamped_weight), 4)
                new_ev = evidence.strip() if evidence and evidence.strip() else existing["evidence"]
                conn.execute(
                    """
                    UPDATE wm_relations
                    SET weight = ?, evidence = ?, revision = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_weight, new_ev, new_rev, now, existing["id"]),
                )
                row = conn.execute(
                    "SELECT * FROM wm_relations WHERE id = ?", (existing["id"],)
                ).fetchone()
                assert row is not None
                rel = self._row_to_relation(row)
                self._record_revision(
                    conn,
                    entity_id=src_id,
                    revision=new_rev,
                    actor=actor,
                    op="link_update",
                    before=before,
                    after=rel.model_dump(mode="json"),
                    note=f"{norm_rel} -> {tgt_id}",
                    created_at=now,
                )
                return rel

            rel_id = f"rel_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO wm_relations(
                    id, source_id, target_id, rel_type, weight, evidence,
                    revision, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (rel_id, src_id, tgt_id, norm_rel, round(clamped_weight, 4), evidence.strip(), now, now),
            )
            row = conn.execute("SELECT * FROM wm_relations WHERE id = ?", (rel_id,)).fetchone()
            assert row is not None
            rel = self._row_to_relation(row)
            self._record_revision(
                conn,
                entity_id=src_id,
                revision=1,
                actor=actor,
                op="link_create",
                before=None,
                after=rel.model_dump(mode="json"),
                note=f"{norm_rel} -> {tgt_id}",
                created_at=now,
            )
            return rel

    def add_open_loop(
        self,
        title: str,
        details: str = "",
        priority: str = "normal",
        entity_id: str | None = None,
        due_hint: str = "",
        actor: str = "agent",
    ) -> OpenLoop:
        """Create (or deduplicate an existing open) open loop for follow-up tracking."""
        clean_title = re.sub(r"\s+", " ", (title or "").strip())
        if not clean_title:
            raise ValueError("Open loop title must be non-empty")
        clean_prio = (priority or "normal").strip().lower()
        if clean_prio not in VALID_PRIORITIES:
            clean_prio = "normal"
        now = time.time()

        with self._tx() as conn:
            resolved_entity_id: str | None = None
            if entity_id:
                ent = self._resolve_entity_row(conn, entity_id)
                resolved_entity_id = str(ent["id"]) if ent is not None else entity_id

            # Idempotency: if an open loop with the same normalized title exists, update it
            norm_title = _normalize_name(clean_title)
            open_rows = conn.execute(
                "SELECT * FROM wm_open_loops WHERE status = 'open'"
            ).fetchall()
            for r in open_rows:
                if _normalize_name(r["title"]) == norm_title:
                    before = self._row_to_open_loop(r).model_dump(mode="json")
                    new_details = details.strip() if details.strip() else r["details"]
                    new_due = due_hint.strip() if due_hint.strip() else r["due_hint"]
                    new_ent = resolved_entity_id or r["entity_id"]
                    conn.execute(
                        """
                        UPDATE wm_open_loops
                        SET details = ?, priority = ?, entity_id = ?, due_hint = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (new_details, clean_prio, new_ent, new_due, now, r["id"]),
                    )
                    updated = conn.execute(
                        "SELECT * FROM wm_open_loops WHERE id = ?", (r["id"],)
                    ).fetchone()
                    assert updated is not None
                    loop = self._row_to_open_loop(updated)
                    self._record_revision(
                        conn,
                        entity_id=loop.entity_id or loop.id,
                        revision=1,
                        actor=actor,
                        op="open_loop_update",
                        before=before,
                        after=loop.model_dump(mode="json"),
                        note=clean_title,
                        created_at=now,
                    )
                    return loop

            loop_id = f"loop_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO wm_open_loops(
                    id, title, details, priority, status, entity_id, due_hint,
                    created_at, updated_at, resolved_at
                ) VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?, NULL)
                """,
                (
                    loop_id,
                    clean_title,
                    details.strip(),
                    clean_prio,
                    resolved_entity_id,
                    due_hint.strip(),
                    now,
                    now,
                ),
            )
            inserted = conn.execute(
                "SELECT * FROM wm_open_loops WHERE id = ?", (loop_id,)
            ).fetchone()
            assert inserted is not None
            loop = self._row_to_open_loop(inserted)
            self._record_revision(
                conn,
                entity_id=loop.entity_id or loop.id,
                revision=1,
                actor=actor,
                op="open_loop_create",
                before=None,
                after=loop.model_dump(mode="json"),
                note=clean_title,
                created_at=now,
            )
            return loop

    def resolve_open_loop(
        self,
        loop_id: str,
        resolution: str = "",
        actor: str = "agent",
    ) -> OpenLoop:
        """Mark an open loop as resolved and log the audit revision."""
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM wm_open_loops WHERE id = ?", (loop_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"Open loop not found: {loop_id!r}")
            before = self._row_to_open_loop(row).model_dump(mode="json")
            details = str(row["details"] or "")
            if resolution and resolution.strip():
                suffix = f"Resolution: {resolution.strip()}"
                details = f"{details}\n{suffix}".strip() if details else suffix

            conn.execute(
                """
                UPDATE wm_open_loops
                SET status = 'resolved', details = ?, updated_at = ?, resolved_at = ?
                WHERE id = ?
                """,
                (details, now, now, loop_id),
            )
            updated = conn.execute(
                "SELECT * FROM wm_open_loops WHERE id = ?", (loop_id,)
            ).fetchone()
            assert updated is not None
            loop = self._row_to_open_loop(updated)
            self._record_revision(
                conn,
                entity_id=loop.entity_id or loop.id,
                revision=1,
                actor=actor,
                op="open_loop_resolve",
                before=before,
                after=loop.model_dump(mode="json"),
                note=resolution.strip() or "resolved",
                created_at=now,
            )
            return loop

    def list_open_loops(
        self, *, include_resolved: bool = False, limit: int = 50
    ) -> list[OpenLoop]:
        conn = self._get_connection()
        where = "" if include_resolved else "WHERE status = 'open'"
        rows = conn.execute(
            f"""
            SELECT * FROM wm_open_loops
            {where}
            ORDER BY
                CASE priority
                    WHEN 'urgent' THEN 0
                    WHEN 'high' THEN 1
                    WHEN 'normal' THEN 2
                    ELSE 3
                END,
                updated_at DESC
            LIMIT ?
            """,
            (max(1, int(limit)),),
        ).fetchall()
        return [self._row_to_open_loop(r) for r in rows]

    def read_context(
        self,
        query: str = "",
        kind: EntityKind | str | None = None,
        limit: int = 12,
        include_open_loops: bool = True,
    ) -> dict[str, Any]:
        """Return a compact, token-efficient context snapshot tailored for local LLMs & agents."""
        conn = self._get_connection()
        max_items = max(1, int(limit))
        kind_val = _coerce_kind(kind).value if kind is not None else None
        entities: list[WorldEntity] = []
        seen_ids: set[str] = set()

        fts_q = _build_fts_query(query)
        if fts_q and self._fts5_enabled:
            try:
                sql = """
                    SELECT e.*
                    FROM wm_entities_fts f
                    JOIN wm_entities e ON e.id = f.entity_id
                    WHERE wm_entities_fts MATCH ? AND e.status = 'active'
                """
                params: list[Any] = [fts_q]
                if kind_val:
                    sql += " AND e.kind = ?"
                    params.append(kind_val)
                sql += " ORDER BY bm25(wm_entities_fts), e.salience DESC LIMIT ?"
                params.append(max_items)
                for row in conn.execute(sql, params).fetchall():
                    ent = self._row_to_entity(row)
                    entities.append(ent)
                    seen_ids.add(ent.id)
            except sqlite3.OperationalError:
                pass
        elif query.strip():
            like = f"%{query.strip()}%"
            sql = """
                SELECT * FROM wm_entities
                WHERE status = 'active' AND (name LIKE ? OR summary LIKE ? OR attributes_json LIKE ?)
            """
            params = [like, like, like]
            if kind_val:
                sql += " AND kind = ?"
                params.append(kind_val)
            sql += " ORDER BY salience DESC, updated_at DESC LIMIT ?"
            params.append(max_items)
            for row in conn.execute(sql, params).fetchall():
                ent = self._row_to_entity(row)
                entities.append(ent)
                seen_ids.add(ent.id)

        # Backfill with highest-salience entities if query returned fewer than limit
        if len(entities) < max_items:
            rem = max_items - len(entities)
            sql = "SELECT * FROM wm_entities WHERE status = 'active'"
            params = []
            if kind_val:
                sql += " AND kind = ?"
                params.append(kind_val)
            sql += " ORDER BY salience DESC, updated_at DESC LIMIT ?"
            params.append(rem + len(seen_ids))
            for row in conn.execute(sql, params).fetchall():
                if row["id"] in seen_ids:
                    continue
                ent = self._row_to_entity(row)
                entities.append(ent)
                seen_ids.add(ent.id)
                if len(entities) >= max_items:
                    break

        relations: list[WorldRelation] = []
        if seen_ids:
            placeholders = ",".join("?" for _ in seen_ids)
            id_list = list(seen_ids)
            rel_rows = conn.execute(
                f"""
                SELECT * FROM wm_relations
                WHERE source_id IN ({placeholders}) OR target_id IN ({placeholders})
                ORDER BY weight DESC, updated_at DESC
                LIMIT ?
                """,
                [*id_list, *id_list, max_items * 2],
            ).fetchall()
            relations = [self._row_to_relation(r) for r in rel_rows]

        open_loops: list[OpenLoop] = (
            self.list_open_loops(include_resolved=False, limit=8) if include_open_loops else []
        )

        # Build compact, token-efficient prompt text
        name_by_id = {e.id: e.name for e in entities}
        lines: list[str] = ["[Personal World Model]"]
        for e in entities:
            summary_part = f": {e.summary[:140]}" if e.summary else ""
            lines.append(f"- ({e.kind.value}) {e.name}{summary_part}")
        if relations:
            lines.append("Links:")
            for r in relations[:10]:
                s_name = name_by_id.get(r.source_id, r.source_id)
                t_name = name_by_id.get(r.target_id, r.target_id)
                lines.append(f"- {s_name} --{r.rel_type}--> {t_name}")
        if open_loops:
            lines.append("Open Loops:")
            for lp in open_loops:
                due = f" [due: {lp.due_hint}]" if lp.due_hint else ""
                lines.append(f"- [{lp.priority}] {lp.title}{due}")

        return {
            "prompt_text": "\n".join(lines),
            "entities": [e.model_dump(mode="json") for e in entities],
            "relations": [r.model_dump(mode="json") for r in relations],
            "open_loops": [lp.model_dump(mode="json") for lp in open_loops],
            "stats": {
                "entity_count": len(entities),
                "relation_count": len(relations),
                "open_loop_count": len(open_loops),
            },
        }

    def get_history(self, entity_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        """Return versioned audit trail entries from wm_revisions."""
        conn = self._get_connection()
        lim = max(1, int(limit))
        if entity_id:
            rows = conn.execute(
                """
                SELECT * FROM wm_revisions
                WHERE entity_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (entity_id, lim),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM wm_revisions ORDER BY id DESC LIMIT ?", (lim,)
            ).fetchall()

        history: list[dict[str, Any]] = []
        for r in rows:
            try:
                before = json.loads(r["before_json"] or "{}")
            except Exception:
                before = {}
            try:
                after = json.loads(r["after_json"] or "{}")
            except Exception:
                after = {}
            history.append(
                {
                    "id": int(r["id"]),
                    "entity_id": r["entity_id"],
                    "revision": int(r["revision"]),
                    "actor": r["actor"],
                    "op": r["op"],
                    "before": before,
                    "after": after,
                    "note": r["note"],
                    "created_at": float(r["created_at"]),
                }
            )
        return history

    def get_3d_scene(
        self,
        kind_filter: EntityKind | str | list[EntityKind | str] | None = None,
        search: str = "",
        include_resolved: bool = False,
    ) -> WorldSnapshot3D:
        """Build the complete 3D navigable scene payload with nodes, edges, clusters, and stats."""
        conn = self._get_connection()

        allowed_kinds: set[str] | None = None
        if kind_filter is not None:
            if isinstance(kind_filter, (list, tuple, set)):
                allowed_kinds = {_coerce_kind(k).value for k in kind_filter}
            else:
                allowed_kinds = {_coerce_kind(kind_filter).value}

        matched_ids: set[str] | None = None
        if search and search.strip():
            fts_q = _build_fts_query(search)
            matched_ids = set()
            if fts_q and self._fts5_enabled:
                try:
                    for r in conn.execute(
                        "SELECT entity_id FROM wm_entities_fts WHERE wm_entities_fts MATCH ?",
                        (fts_q,),
                    ).fetchall():
                        matched_ids.add(str(r["entity_id"]))
                except sqlite3.OperationalError:
                    matched_ids = None
            if matched_ids is None:
                like = f"%{search.strip()}%"
                matched_ids = {
                    str(r["id"])
                    for r in conn.execute(
                        "SELECT id FROM wm_entities WHERE name LIKE ? OR summary LIKE ?",
                        (like, like),
                    ).fetchall()
                }

        rows = conn.execute(
            "SELECT * FROM wm_entities WHERE status = 'active' ORDER BY salience DESC, updated_at DESC"
        ).fetchall()

        entities: list[WorldEntity] = []
        for r in rows:
            ent = self._row_to_entity(r)
            if allowed_kinds is not None and ent.kind.value not in allowed_kinds:
                continue
            if matched_ids is not None and ent.id not in matched_ids:
                continue
            entities.append(ent)

        node_ids = {e.id for e in entities}
        rel_rows = conn.execute("SELECT * FROM wm_relations").fetchall()
        edges: list[Scene3DEdge] = []
        degree_map: dict[str, int] = {eid: 0 for eid in node_ids}
        for r in rel_rows:
            sid, tid = str(r["source_id"]), str(r["target_id"])
            if sid in node_ids and tid in node_ids:
                degree_map[sid] = degree_map.get(sid, 0) + 1
                degree_map[tid] = degree_map.get(tid, 0) + 1
                edges.append(
                    Scene3DEdge(
                        id=str(r["id"]),
                        source_id=sid,
                        target_id=tid,
                        rel_type=str(r["rel_type"]),
                        weight=float(r["weight"]),
                        evidence=str(r["evidence"] or ""),
                    )
                )

        nodes: list[Scene3DNode] = []
        cluster_buckets: dict[EntityKind, list[WorldEntity]] = {}
        for e in entities:
            layout = ENTITY_KIND_LAYOUT[e.kind]
            radius = round(BASE_NODE_RADIUS + (e.salience * SALIENCE_RADIUS_SCALE), 3)
            nodes.append(
                Scene3DNode(
                    id=e.id,
                    kind=e.kind,
                    name=e.name,
                    summary=e.summary,
                    attributes=e.attributes,
                    confidence=e.confidence,
                    salience=e.salience,
                    revision=e.revision,
                    status=e.status,
                    x=e.pos_x,
                    y=e.pos_y,
                    z=e.pos_z,
                    color=layout["color"],
                    color_role=layout["role"],
                    radius=radius,
                    degree=degree_map.get(e.id, 0),
                    updated_at=e.updated_at,
                )
            )
            cluster_buckets.setdefault(e.kind, []).append(e)

        clusters: list[Scene3DCluster] = []
        for k, members in cluster_buckets.items():
            layout = ENTITY_KIND_LAYOUT[k]
            n = len(members)
            avg_x = round(sum(m.pos_x for m in members) / n, 3)
            avg_y = round(sum(m.pos_y for m in members) / n, 3)
            avg_z = round(sum(m.pos_z for m in members) / n, 3)
            clusters.append(
                Scene3DCluster(
                    kind=k,
                    label=layout["label"],
                    color=layout["color"],
                    color_role=layout["role"],
                    count=n,
                    x=avg_x,
                    y=avg_y,
                    z=avg_z,
                )
            )

        open_loops = self.list_open_loops(include_resolved=include_resolved, limit=100)
        refl_row = conn.execute(
            "SELECT created_at, summary FROM wm_reflections ORDER BY id DESC LIMIT 1"
        ).fetchone()

        stats: dict[str, Any] = {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "cluster_count": len(clusters),
            "open_loop_count": sum(1 for lp in open_loops if lp.status == "open"),
            "total_loop_count": len(open_loops),
            "by_kind": {c.kind.value: c.count for c in clusters},
            "last_reflection_at": float(refl_row["created_at"]) if refl_row else None,
            "last_reflection_summary": str(refl_row["summary"]) if refl_row else "",
        }
        return WorldSnapshot3D(
            nodes=nodes,
            edges=edges,
            open_loops=open_loops,
            clusters=clusters,
            stats=stats,
        )

    def run_reflection_pass(self, actor: str = "reflection_daemon") -> dict[str, Any]:
        """Safe maintenance pass: dedup near-identical entities, decay stale salience,
        flag overdue/orphan open loops, rebalance 3D clusters, and log a reflection."""
        now = time.time()
        entities_touched = 0
        conflicts_resolved = 0
        loops_flagged = 0

        with self._tx() as conn:
            active_rows = conn.execute(
                "SELECT * FROM wm_entities WHERE status = 'active' ORDER BY salience DESC, created_at ASC"
            ).fetchall()

            # 1. Deduplicate near-identical entities within the same kind
            by_kind: dict[str, list[sqlite3.Row]] = {}
            for r in active_rows:
                by_kind.setdefault(str(r["kind"]), []).append(r)

            merged_ids: set[str] = set()
            for kind_str, group in by_kind.items():
                canonicals: list[sqlite3.Row] = []
                for candidate in group:
                    cand_norm = _normalize_name(candidate["name"])
                    matched_canon: sqlite3.Row | None = None
                    for canon in canonicals:
                        canon_norm = _normalize_name(canon["name"])
                        sim = difflib.SequenceMatcher(None, cand_norm, canon_norm).ratio()
                        if sim >= NEAR_DUPLICATE_SIMILARITY:
                            matched_canon = canon
                            break
                    if matched_canon is None:
                        canonicals.append(candidate)
                        continue

                    # Merge candidate into matched_canon
                    canon_id = str(matched_canon["id"])
                    dup_id = str(candidate["id"])
                    merged_ids.add(dup_id)

                    try:
                        canon_attrs = json.loads(matched_canon["attributes_json"] or "{}")
                    except Exception:
                        canon_attrs = {}
                    try:
                        dup_attrs = json.loads(candidate["attributes_json"] or "{}")
                    except Exception:
                        dup_attrs = {}
                    combined_attrs = _merge_attributes(canon_attrs, dup_attrs)
                    aliases = list(combined_attrs.get("aliases") or [])
                    if candidate["name"] not in aliases and candidate["name"] != matched_canon["name"]:
                        aliases.append(candidate["name"])
                    if aliases:
                        combined_attrs["aliases"] = aliases

                    canon_summary = matched_canon["summary"] or candidate["summary"]
                    new_rev = int(matched_canon["revision"]) + 1
                    conn.execute(
                        """
                        UPDATE wm_entities
                        SET summary = ?, attributes_json = ?, revision = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            canon_summary,
                            json.dumps(combined_attrs, ensure_ascii=False),
                            new_rev,
                            now,
                            canon_id,
                        ),
                    )
                    conn.execute(
                        "UPDATE wm_entities SET status = 'merged', updated_at = ? WHERE id = ?",
                        (now, dup_id),
                    )
                    conn.execute(
                        "UPDATE wm_relations SET source_id = ? WHERE source_id = ?",
                        (canon_id, dup_id),
                    )
                    conn.execute(
                        "UPDATE wm_relations SET target_id = ? WHERE target_id = ?",
                        (canon_id, dup_id),
                    )
                    conn.execute(
                        "DELETE FROM wm_relations WHERE source_id = target_id"
                    )
                    conn.execute(
                        "UPDATE wm_open_loops SET entity_id = ? WHERE entity_id = ?",
                        (canon_id, dup_id),
                    )
                    if self._fts5_enabled:
                        conn.execute("DELETE FROM wm_entities_fts WHERE entity_id = ?", (dup_id,))

                    self._record_revision(
                        conn,
                        entity_id=canon_id,
                        revision=new_rev,
                        actor=actor,
                        op="merge_duplicate",
                        before={"duplicate_id": dup_id, "duplicate_name": candidate["name"]},
                        after={"canonical_id": canon_id, "canonical_name": matched_canon["name"]},
                        note="Merged near-duplicate during reflection pass",
                        created_at=now,
                    )
                    conflicts_resolved += 1
                    entities_touched += 1

            # 2. Gentle salience decay for stale entities (> STALE_DECAY_DAYS untouched)
            stale_cutoff = now - (STALE_DECAY_DAYS * 86400.0)
            surviving = conn.execute(
                "SELECT * FROM wm_entities WHERE status = 'active' ORDER BY kind, salience DESC, created_at ASC"
            ).fetchall()

            kind_counters: dict[EntityKind, int] = {}
            for r in surviving:
                ent_id = str(r["id"])
                ent_kind = _coerce_kind(r["kind"])
                slot = kind_counters.get(ent_kind, 0)
                kind_counters[ent_kind] = slot + 1

                new_x, new_y, new_z = _compute_3d_position(ent_kind, slot)
                new_salience = float(r["salience"])
                if float(r["updated_at"]) < stale_cutoff and r["name"] != ROOT_DEVICE_NAME:
                    new_salience = round(
                        max(MIN_SALIENCE_FLOOR, new_salience * STALE_DECAY_FACTOR), 4
                    )

                pos_changed = (
                    abs(float(r["pos_x"]) - new_x) > 0.01
                    or abs(float(r["pos_y"]) - new_y) > 0.01
                    or abs(float(r["pos_z"]) - new_z) > 0.01
                )
                sal_changed = abs(float(r["salience"]) - new_salience) > 1e-4

                if pos_changed or sal_changed:
                    conn.execute(
                        """
                        UPDATE wm_entities
                        SET salience = ?, pos_x = ?, pos_y = ?, pos_z = ?
                        WHERE id = ?
                        """,
                        (new_salience, new_x, new_y, new_z, ent_id),
                    )
                    entities_touched += 1

            # 3. Flag overdue or orphan open loops
            overdue_cutoff = now - (OVERDUE_LOOP_DAYS * 86400.0)
            active_id_set = {str(r["id"]) for r in surviving}
            open_loops = conn.execute(
                "SELECT * FROM wm_open_loops WHERE status = 'open'"
            ).fetchall()
            for lp in open_loops:
                is_overdue = float(lp["updated_at"]) < overdue_cutoff
                is_orphan = bool(lp["entity_id"]) and str(lp["entity_id"]) not in active_id_set
                if is_overdue or is_orphan:
                    loops_flagged += 1
                    tag = "[flagged: overdue]" if is_overdue else "[flagged: orphan_entity]"
                    details = str(lp["details"] or "")
                    if tag not in details:
                        updated_details = f"{details} {tag}".strip()
                        conn.execute(
                            "UPDATE wm_open_loops SET details = ?, updated_at = ? WHERE id = ?",
                            (updated_details, now, lp["id"]),
                        )

            summary = (
                f"Reflection pass complete: {entities_touched} entities updated, "
                f"{conflicts_resolved} duplicates merged, {loops_flagged} open loops flagged."
            )
            conn.execute(
                """
                INSERT INTO wm_reflections(
                    summary, entities_touched, conflicts_resolved, loops_flagged, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (summary, entities_touched, conflicts_resolved, loops_flagged, now),
            )

        logger.info(
            "world_model_reflection_complete",
            entities_touched=entities_touched,
            conflicts_resolved=conflicts_resolved,
            loops_flagged=loops_flagged,
        )
        return {
            "summary": summary,
            "entities_touched": entities_touched,
            "conflicts_resolved": conflicts_resolved,
            "loops_flagged": loops_flagged,
            "created_at": now,
        }

    # --- Intertie ingestion helpers ---

    def ingest_chat_turn(
        self, conv_id: str, user_msg: str, assistant_msg: str
    ) -> dict[str, Any]:
        """Lightweight deterministic extraction from a chat turn into the World Model."""
        text = (user_msg or "").strip()
        if not text:
            return {"entities": [], "open_loops": []}

        created_entities: list[str] = []
        created_loops: list[str] = []
        source_ref = f"chat:{conv_id}"

        # Preference patterns
        pref_matches = re.findall(
            r"\b(?:i prefer|i like|my favorite is|always use|remember that i)\s+([^.!?\n]{4,120})",
            text,
            flags=re.IGNORECASE,
        )
        for snippet in pref_matches[:2]:
            clean = snippet.strip(" ,;:-")
            if len(clean) >= 4:
                ent = self.upsert_entity(
                    name=clean[:80],
                    kind=EntityKind.preference,
                    summary=f"User preference noted in conversation {conv_id}: {clean}",
                    attributes={"conversation_id": conv_id},
                    confidence=0.75,
                    salience=0.65,
                    actor="chat_ingestor",
                    source_ref=source_ref,
                )
                created_entities.append(ent.id)

        # Goal patterns
        goal_matches = re.findall(
            r"\b(?:my goal is to|i want to build|i'm working on|i am working on)\s+([^.!?\n]{4,120})",
            text,
            flags=re.IGNORECASE,
        )
        for snippet in goal_matches[:2]:
            clean = snippet.strip(" ,;:-")
            if len(clean) >= 4:
                ent = self.upsert_entity(
                    name=clean[:80],
                    kind=EntityKind.goal,
                    summary=f"Goal mentioned in conversation {conv_id}: {clean}",
                    attributes={"conversation_id": conv_id},
                    confidence=0.75,
                    salience=0.72,
                    actor="chat_ingestor",
                    source_ref=source_ref,
                )
                created_entities.append(ent.id)

        # Open loop patterns
        loop_matches = re.findall(
            r"\b(?:todo:|remind me to|need to follow up on|don't forget to)\s*([^.!?\n]{4,120})",
            text,
            flags=re.IGNORECASE,
        )
        for snippet in loop_matches[:2]:
            clean = snippet.strip(" ,;:-")
            if len(clean) >= 4:
                lp = self.add_open_loop(
                    title=clean[:120],
                    details=f"Captured from conversation {conv_id}",
                    priority="normal",
                    actor="chat_ingestor",
                )
                created_loops.append(lp.id)

        return {"entities": created_entities, "open_loops": created_loops}

    def ingest_project(self, project_dict: dict[str, Any]) -> WorldEntity:
        """Ingest a Frogger workspace project dict into the World Model."""
        proj_id = str(project_dict.get("id") or project_dict.get("project_id") or "")
        name = str(project_dict.get("name") or project_dict.get("title") or "Untitled Project")
        summary = str(project_dict.get("description") or project_dict.get("instructions") or "")[:400]
        attrs = {
            "project_id": proj_id,
            "color": project_dict.get("color"),
            "icon": project_dict.get("icon"),
        }
        return self.upsert_entity(
            name=name,
            kind=EntityKind.project,
            summary=summary,
            attributes=attrs,
            confidence=0.95,
            salience=0.82,
            actor="project_ingestor",
            source_ref=f"project:{proj_id}" if proj_id else "project",
        )

    def ingest_knowledge_doc(self, doc_id: str, title: str, summary: str) -> WorldEntity:
        """Ingest a RAG/Knowledge document as an artifact entity."""
        return self.upsert_entity(
            name=title or f"Document {doc_id}",
            kind=EntityKind.artifact,
            summary=(summary or "")[:400],
            attributes={"doc_id": doc_id, "artifact_type": "knowledge_doc"},
            confidence=0.9,
            salience=0.65,
            actor="knowledge_ingestor",
            source_ref=f"doc:{doc_id}",
        )

    def ingest_build_app(self, slug: str, name: str, description: str) -> WorldEntity:
        """Ingest a built sandbox mini-app and link it to the Frogger 1 Appliance root."""
        app_entity = self.upsert_entity(
            name=name or slug,
            kind=EntityKind.artifact,
            summary=(description or "")[:400],
            attributes={"app_slug": slug, "artifact_type": "mini_app"},
            confidence=0.95,
            salience=0.75,
            actor="builder_ingestor",
            source_ref=f"app:{slug}",
        )
        root = self.get_entity(ROOT_DEVICE_NAME)
        if root is not None:
            self.link_entities(
                app_entity.id,
                root.id,
                "hosted_on",
                weight=0.9,
                evidence=f"Mini-app '{slug}' built on Frogger 1",
                actor="builder_ingestor",
            )
        return app_entity

    def ingest_agent_trajectory(
        self, agent_name: str, role: str, objective: str, output: str
    ) -> WorldEntity:
        """Record a completed agent trajectory as a traceable concept/artifact entity."""
        clean_obj = re.sub(r"\s+", " ", (objective or "").strip())
        title = f"{agent_name}: {clean_obj[:72]}" if clean_obj else f"Agent Run ({agent_name})"
        summary = (output or "").strip()[:360]
        return self.upsert_entity(
            name=title,
            kind=EntityKind.concept,
            summary=summary,
            attributes={
                "agent_name": agent_name,
                "role": role,
                "objective": clean_obj[:240],
                "record_type": "agent_trajectory",
            },
            confidence=0.8,
            salience=0.58,
            actor=f"agent:{agent_name}",
            source_ref=f"trajectory:{agent_name}",
        )
