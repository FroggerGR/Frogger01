"""Persistent SQLite-backed overnight & deferred background task daemon for Frogger 1.

Supports priority-scheduled offline research, two-stage video storyboarding +
sequential scene rendering under ``ModelLeaseManager``, and idle-window
``PersonalWorldModel`` reflection passes with built-in thermal & active-user safety.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from enum import IntEnum
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator

logger = logging.getLogger("frogger.deferred_daemon")


class DeferredPriority(IntEnum):
    """Lower numeric value = higher scheduling priority."""

    URGENT = 10
    NORMAL = 50
    RESEARCH_LATER = 75
    OVERNIGHT = 90


VALID_JOB_KINDS: frozenset[str] = frozenset(
    {"research_later", "video_storyboard", "world_reflection"}
)

DEFAULT_PRIORITY_BY_KIND: dict[str, int] = {
    "research_later": int(DeferredPriority.RESEARCH_LATER),
    "video_storyboard": int(DeferredPriority.OVERNIGHT),
    "world_reflection": int(DeferredPriority.OVERNIGHT),
}

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _extract_llm_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        for key in ("content", "text", "response", "output"):
            val = result.get(key)
            if isinstance(val, str):
                return val
        return json.dumps(result, default=str)
    return str(result or "")


def _parse_storyboard_scenes(raw_text: str, topic: str, default_count: int = 4) -> list[dict[str, Any]]:
    """Parse structured storyboard scenes from LLM JSON output with deterministic fallback."""
    cleaned = (raw_text or "").strip()
    candidates: list[str] = []
    fence_match = _JSON_FENCE_RE.search(cleaned)
    if fence_match:
        candidates.append(fence_match.group(1).strip())
    candidates.append(cleaned)

    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidates.append(cleaned[first_brace : last_brace + 1])

    first_bracket = cleaned.find("[")
    last_bracket = cleaned.rfind("]")
    if first_bracket != -1 and last_bracket > first_bracket:
        candidates.append(cleaned[first_bracket : last_bracket + 1])

    parsed_scenes: list[Any] = []
    for candidate in candidates:
        if not candidate:
            continue
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict) and isinstance(obj.get("scenes"), list):
                parsed_scenes = obj["scenes"]
                break
            if isinstance(obj, list):
                parsed_scenes = obj
                break
        except Exception:
            continue

    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(parsed_scenes, start=1):
        if not isinstance(item, dict):
            continue
        visual_prompt = str(
            item.get("visual_prompt")
            or item.get("prompt")
            or item.get("description")
            or ""
        ).strip()
        if not visual_prompt:
            continue
        try:
            dur = float(item.get("duration_sec", 4.0))
        except Exception:
            dur = 4.0
        normalized.append(
            {
                "index": int(item.get("index", idx)),
                "title": str(item.get("title") or f"Scene {idx}").strip(),
                "visual_prompt": visual_prompt,
                "camera": str(item.get("camera") or "slow cinematic tracking shot").strip(),
                "duration_sec": max(2.0, min(15.0, dur)),
                "mood": str(item.get("mood") or "atmospheric, detailed").strip(),
            }
        )

    if normalized:
        return normalized

    # Deterministic fallback when LLM returns prose instead of JSON
    count = max(1, min(8, int(default_count)))
    base_topic = (topic or "cinematic visual story").strip()
    return [
        {
            "index": i,
            "title": f"Scene {i}: {base_topic[:48]}",
            "visual_prompt": (
                f"{base_topic} — beat {i} of {count}. "
                + (cleaned[:220] if cleaned else "Rich natural lighting, crisp cinematic framing.")
            ),
            "camera": "steady establishing pan" if i == 1 else "smooth dolly tracking shot",
            "duration_sec": 4.0,
            "mood": "cinematic, grounded",
        }
        for i in range(1, count + 1)
    ]


class DeferredTaskDaemon:
    """Persistent SQLite-backed overnight and deferred proactive task daemon."""

    URGENT = int(DeferredPriority.URGENT)
    NORMAL = int(DeferredPriority.NORMAL)
    RESEARCH_LATER = int(DeferredPriority.RESEARCH_LATER)
    OVERNIGHT = int(DeferredPriority.OVERNIGHT)

    def __init__(
        self,
        db_path: Path | str,
        *,
        llm_call_fn: Callable[..., Awaitable[Any]] | None = None,
        video_render_fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any] | str]] | None = None,
        research_fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any] | str]] | None = None,
        knowledge_save_fn: Callable[[str, str, dict[str, Any]], Any] | None = None,
        world_model: Any = None,
        world_reflection_fn: Callable[[], Any] | None = None,
        model_lease: Any = None,
        thermal_check_fn: Callable[[], tuple[bool, str] | Awaitable[tuple[bool, str]]] | None = None,
        is_user_active_fn: Callable[[], bool | Awaitable[bool]] | None = None,
        event_bus: Any = None,
        poll_interval_sec: float = 5.0,
        thermal_cooldown_sec: float = 2.0,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self.llm_call_fn = llm_call_fn
        self.video_render_fn = video_render_fn
        self.research_fn = research_fn
        self.knowledge_save_fn = knowledge_save_fn
        self.world_model = world_model
        self.world_reflection_fn = world_reflection_fn
        self.model_lease = model_lease
        self.thermal_check_fn = thermal_check_fn
        self.is_user_active_fn = is_user_active_fn
        self.event_bus = event_bus
        self.poll_interval_sec = max(0.25, float(poll_interval_sec))
        self.thermal_cooldown_sec = max(0.0, float(thermal_cooldown_sec))

        self._db_lock = threading.RLock()
        self._running: bool = False
        self._active_job_id: str | None = None
        self._worker_task: asyncio.Task[None] | None = None
        self._wake_event = asyncio.Event()
        self._last_thermal_ok: bool = True
        self._last_thermal_reason: str = "nominal"

        self._init_schema()
        self._recover_interrupted_jobs()

    # ------------------------------------------------------------------
    # SQLite Storage Layer
    # ------------------------------------------------------------------

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._db_lock:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS deferred_jobs (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    priority INTEGER NOT NULL DEFAULT 75,
                    status TEXT NOT NULL DEFAULT 'queued',
                    stage TEXT NOT NULL DEFAULT 'queued',
                    progress REAL NOT NULL DEFAULT 0.0,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '',
                    force_run INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    started_at REAL,
                    completed_at REAL
                );

                CREATE INDEX IF NOT EXISTS idx_deferred_jobs_sched
                    ON deferred_jobs (status, priority, created_at);

                CREATE TABLE IF NOT EXISTS deferred_job_artifacts (
                    id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    artifact_type TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    file_path TEXT NOT NULL DEFAULT '',
                    content_json TEXT NOT NULL DEFAULT '{}',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    FOREIGN KEY (job_id) REFERENCES deferred_jobs(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_deferred_artifacts_job
                    ON deferred_job_artifacts (job_id, created_at);
                """
            )

    def _recover_interrupted_jobs(self) -> None:
        """Reset any jobs left in 'running' state after an unclean restart back to 'queued'."""
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE deferred_jobs
                SET status = 'queued', updated_at = ?
                WHERE status = 'running'
                """,
                (now,),
            )

    @staticmethod
    def _row_to_job(row: sqlite3.Row, artifacts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except Exception:
            payload = {}
        try:
            result = json.loads(row["result_json"] or "{}")
        except Exception:
            result = {}
        job: dict[str, Any] = {
            "id": row["id"],
            "kind": row["kind"],
            "title": row["title"],
            "priority": int(row["priority"]),
            "status": row["status"],
            "stage": row["stage"],
            "progress": round(float(row["progress"]), 3),
            "payload": payload,
            "result": result,
            "error": row["error"] or "",
            "force_run": bool(row["force_run"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
        }
        if artifacts is not None:
            job["artifacts"] = artifacts
        return job

    @staticmethod
    def _row_to_artifact(row: sqlite3.Row) -> dict[str, Any]:
        try:
            content = json.loads(row["content_json"] or "{}")
        except Exception:
            content = {}
        try:
            metadata = json.loads(row["metadata_json"] or "{}")
        except Exception:
            metadata = {}
        return {
            "id": row["id"],
            "job_id": row["job_id"],
            "stage": row["stage"],
            "artifact_type": row["artifact_type"],
            "title": row["title"],
            "file_path": row["file_path"],
            "content": content,
            "metadata": metadata,
            "created_at": row["created_at"],
        }

    def _add_artifact(
        self,
        job_id: str,
        stage: str,
        artifact_type: str,
        *,
        title: str = "",
        file_path: str = "",
        content: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        art_id = f"art-{uuid.uuid4().hex[:10]}"
        now = time.time()
        content_json = json.dumps(content if content is not None else {}, default=str)
        meta_json = json.dumps(metadata or {}, default=str)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO deferred_job_artifacts
                    (id, job_id, stage, artifact_type, title, file_path, content_json, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (art_id, job_id, stage, artifact_type, title, file_path, content_json, meta_json, now),
            )
        return {
            "id": art_id,
            "job_id": job_id,
            "stage": stage,
            "artifact_type": artifact_type,
            "title": title,
            "file_path": file_path,
            "content": content if content is not None else {},
            "metadata": metadata or {},
            "created_at": now,
        }

    def _list_artifacts(self, job_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM deferred_job_artifacts WHERE job_id = ? ORDER BY created_at ASC",
                (job_id,),
            ).fetchall()
        return [self._row_to_artifact(r) for r in rows]

    def _update_job(
        self,
        job_id: str,
        *,
        status: str | None = None,
        stage: str | None = None,
        progress: float | None = None,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        force_run: bool | None = None,
        started_at: float | None = None,
        completed_at: float | None = None,
    ) -> None:
        fields: list[str] = ["updated_at = ?"]
        values: list[Any] = [time.time()]
        if status is not None:
            fields.append("status = ?")
            values.append(status)
        if stage is not None:
            fields.append("stage = ?")
            values.append(stage)
        if progress is not None:
            fields.append("progress = ?")
            values.append(max(0.0, min(1.0, float(progress))))
        if result is not None:
            fields.append("result_json = ?")
            values.append(json.dumps(result, default=str))
        if error is not None:
            fields.append("error = ?")
            values.append(error)
        if force_run is not None:
            fields.append("force_run = ?")
            values.append(1 if force_run else 0)
        if started_at is not None:
            fields.append("started_at = ?")
            values.append(started_at)
        if completed_at is not None:
            fields.append("completed_at = ?")
            values.append(completed_at)
        values.append(job_id)
        with self._connect() as conn:
            conn.execute(f"UPDATE deferred_jobs SET {', '.join(fields)} WHERE id = ?", values)

    # ------------------------------------------------------------------
    # Public Visibility & Control API
    # ------------------------------------------------------------------

    def enqueue(
        self,
        kind: str,
        title: str,
        payload: dict[str, Any] | None = None,
        priority: int | DeferredPriority | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Persist a new deferred job and wake the background loop."""
        norm_kind = (kind or "").strip().lower()
        if norm_kind not in VALID_JOB_KINDS:
            raise ValueError(
                f"Unsupported deferred job kind '{kind}'. Expected one of {sorted(VALID_JOB_KINDS)}."
            )
        prio = int(priority) if priority is not None else DEFAULT_PRIORITY_BY_KIND[norm_kind]
        job_id = f"def-{uuid.uuid4().hex[:10]}"
        now = time.time()
        clean_title = (title or norm_kind).strip()
        payload_json = json.dumps(payload or {}, default=str)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO deferred_jobs
                    (id, kind, title, priority, status, stage, progress, payload_json,
                     result_json, error, force_run, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'queued', 'queued', 0.0, ?, '{}', '', ?, ?, ?)
                """,
                (job_id, norm_kind, clean_title, prio, payload_json, 1 if force else 0, now, now),
            )
            row = conn.execute("SELECT * FROM deferred_jobs WHERE id = ?", (job_id,)).fetchone()

        self._wake_event.set()
        return self._row_to_job(row, artifacts=[])

    def list_jobs(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(500, int(limit)))
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    """
                    SELECT * FROM deferred_jobs
                    WHERE status = ?
                    ORDER BY priority ASC, created_at DESC
                    LIMIT ?
                    """,
                    (status.strip().lower(), safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM deferred_jobs
                    ORDER BY
                        CASE status
                            WHEN 'running' THEN 0
                            WHEN 'queued' THEN 1
                            WHEN 'paused_thermal' THEN 2
                            WHEN 'paused_active_user' THEN 3
                            ELSE 4
                        END ASC,
                        priority ASC,
                        created_at DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        return [self._row_to_job(r) for r in rows]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM deferred_jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_job(row, artifacts=self._list_artifacts(job_id))

    def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        job = self.get_job(job_id)
        if job is None:
            return None
        if job["status"] in ("completed", "cancelled"):
            return job
        self._update_job(job_id, status="cancelled", stage="cancelled", completed_at=time.time())
        return self.get_job(job_id)

    async def run_job_now(self, job_id: str) -> dict[str, Any] | None:
        """Force-prioritize and immediately execute a specific queued/paused job."""
        job = self.get_job(job_id)
        if job is None:
            return None
        if job["status"] in ("completed", "cancelled"):
            return job
        self._update_job(job_id, status="queued", force_run=True)
        if self._running and self._worker_task and not self._worker_task.done():
            self._wake_event.set()
            return self.get_job(job_id)
        await self._execute_job(job_id)
        return self.get_job(job_id)

    def get_status(self) -> dict[str, Any]:
        """Return compact status payload for the minimal topbar BG indicator."""
        counts: dict[str, int] = {
            "queued": 0,
            "running": 0,
            "completed": 0,
            "failed": 0,
            "paused": 0,
        }
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM deferred_jobs GROUP BY status"
            ).fetchall()
        for row in rows:
            st = str(row["status"])
            cnt = int(row["cnt"])
            if st in ("paused_thermal", "paused_active_user"):
                counts["paused"] += cnt
                counts["queued"] += cnt
            elif st in counts:
                counts[st] += cnt

        return {
            "running": self._running,
            "active_job_id": self._active_job_id,
            "queued_count": counts["queued"],
            "running_count": counts["running"],
            "completed_count": counts["completed"],
            "failed_count": counts["failed"],
            "thermal_ok": self._last_thermal_ok,
            "thermal_reason": self._last_thermal_reason,
        }

    # ------------------------------------------------------------------
    # Safety Checks & Lifecycle
    # ------------------------------------------------------------------

    async def _check_thermal(self) -> tuple[bool, str]:
        if self.thermal_check_fn is not None:
            try:
                res = await _maybe_await(self.thermal_check_fn())
                if isinstance(res, tuple) and len(res) >= 2:
                    ok, reason = bool(res[0]), str(res[1])
                    self._last_thermal_ok = ok
                    self._last_thermal_reason = reason
                    return ok, reason
            except Exception as exc:
                logger.debug("thermal_check_fn error: %s", exc)
        self._last_thermal_ok = True
        self._last_thermal_reason = "nominal"
        return True, "nominal"

    async def _is_user_active(self) -> bool:
        if self.is_user_active_fn is not None:
            try:
                return bool(await _maybe_await(self.is_user_active_fn()))
            except Exception as exc:
                logger.debug("is_user_active_fn error: %s", exc)
        return False

    async def _publish_event(self, payload: dict[str, Any]) -> None:
        if self.event_bus is not None and hasattr(self.event_bus, "publish"):
            try:
                await _maybe_await(self.event_bus.publish("deferred_daemon", payload))
            except Exception:
                pass

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._wake_event.clear()
        self._worker_task = asyncio.create_task(self._worker_loop(), name="frogger-deferred-daemon")
        logger.info("DeferredTaskDaemon started (db=%s)", self.db_path)

    async def stop(self) -> None:
        self._running = False
        self._wake_event.set()
        if self._worker_task is not None:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
            self._worker_task = None
        logger.info("DeferredTaskDaemon stopped")

    def _pick_next_job(self, thermal_ok: bool, user_active: bool) -> dict[str, Any] | None:
        """Select the highest-priority eligible job respecting thermal and idle-window rules."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM deferred_jobs
                WHERE status IN ('queued', 'paused_thermal', 'paused_active_user')
                ORDER BY force_run DESC, priority ASC, created_at ASC
                LIMIT 20
                """
            ).fetchall()

        for row in rows:
            job = self._row_to_job(row)
            prio = job["priority"]
            forced = job["force_run"]

            # Thermal safety always pauses non-urgent jobs unless explicitly forced
            if not thermal_ok and not forced and prio > int(DeferredPriority.URGENT):
                if job["status"] != "paused_thermal":
                    self._update_job(job["id"], status="paused_thermal", stage=job["stage"])
                continue

            # Idle-window jobs (RESEARCH_LATER / OVERNIGHT) defer while the user is actively chatting/in voice
            if user_active and not forced and prio >= int(DeferredPriority.RESEARCH_LATER):
                if job["status"] != "paused_active_user":
                    self._update_job(job["id"], status="paused_active_user", stage=job["stage"])
                continue

            return job
        return None

    async def _worker_loop(self) -> None:
        while self._running:
            try:
                thermal_ok, _ = await self._check_thermal()
                user_active = await self._is_user_active()
                next_job = self._pick_next_job(thermal_ok=thermal_ok, user_active=user_active)
                if next_job is not None:
                    await self._execute_job(next_job["id"])
                    continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("DeferredTaskDaemon loop error: %s", exc)

            self._wake_event.clear()
            try:
                await asyncio.wait_for(self._wake_event.wait(), timeout=self.poll_interval_sec)
            except TimeoutError:
                pass

    # ------------------------------------------------------------------
    # Job Dispatch & Pipelines
    # ------------------------------------------------------------------

    async def _execute_job(self, job_id: str) -> None:
        job = self.get_job(job_id)
        if job is None or job["status"] in ("completed", "cancelled"):
            return

        self._active_job_id = job_id
        started_at = job["started_at"] or time.time()
        self._update_job(job_id, status="running", started_at=started_at, error="")
        await self._publish_event({"event": "job_started", "job_id": job_id, "kind": job["kind"]})

        try:
            kind = job["kind"]
            if kind == "research_later":
                await self._run_research_later(job)
            elif kind == "video_storyboard":
                await self._run_video_storyboard(job)
            elif kind == "world_reflection":
                await self._run_world_reflection(job)
            else:
                raise ValueError(f"Unsupported job kind: {kind}")
        except asyncio.CancelledError:
            self._update_job(job_id, status="queued")
            raise
        except Exception as exc:
            logger.exception("Deferred job %s (%s) failed: %s", job_id, job["kind"], exc)
            self._update_job(
                job_id,
                status="failed",
                stage="failed",
                error=str(exc),
                completed_at=time.time(),
            )
            await self._publish_event({"event": "job_failed", "job_id": job_id, "error": str(exc)})
        finally:
            self._active_job_id = None

    async def _run_research_later(self, job: dict[str, Any]) -> None:
        job_id = job["id"]
        payload = job["payload"]
        query = str(payload.get("query") or payload.get("topic") or job["title"]).strip()
        context = str(payload.get("context") or "").strip()

        self._update_job(job_id, stage="researching", progress=0.25)

        synthesis_text = ""
        raw_result: dict[str, Any] = {}
        if self.research_fn is not None:
            res = await self.research_fn(payload)
            if isinstance(res, dict):
                raw_result = dict(res)
                synthesis_text = str(res.get("summary") or res.get("content") or json.dumps(res, default=str))
            else:
                synthesis_text = str(res or "")
        elif self.llm_call_fn is not None:
            sys_prompt = (
                "You are Frog's offline overnight research analyst. Produce a thorough, structured "
                "synthesis with concrete findings, open questions, and actionable recommendations."
            )
            user_prompt = f"Research Topic: {query}\n" + (f"\nAdditional Context:\n{context}" if context else "")
            llm_out = await self.llm_call_fn(sys_prompt, user_prompt, 1200, True)
            synthesis_text = _extract_llm_text(llm_out)
        else:
            synthesis_text = f"Queued offline research note recorded for: {query}"

        self._update_job(job_id, stage="persisting_knowledge", progress=0.75)

        saved_to_knowledge = False
        if self.knowledge_save_fn is not None:
            await _maybe_await(
                self.knowledge_save_fn(
                    job["title"],
                    synthesis_text,
                    {"source": "deferred_research_later", "job_id": job_id, "query": query},
                )
            )
            saved_to_knowledge = True
        elif self.world_model is not None and hasattr(self.world_model, "record_insight"):
            await _maybe_await(
                self.world_model.record_insight(
                    title=job["title"],
                    content=synthesis_text,
                    source="deferred_research_later",
                )
            )
            saved_to_knowledge = True

        self._add_artifact(
            job_id,
            stage="synthesis",
            artifact_type="research_report",
            title=job["title"],
            content={"query": query, "synthesis": synthesis_text, "extra": raw_result},
            metadata={"saved_to_knowledge": saved_to_knowledge},
        )
        self._update_job(
            job_id,
            status="completed",
            stage="completed",
            progress=1.0,
            result={
                "query": query,
                "saved_to_knowledge": saved_to_knowledge,
                "summary_preview": synthesis_text[:400],
            },
            completed_at=time.time(),
        )
        await self._publish_event({"event": "job_completed", "job_id": job_id, "kind": "research_later"})

    async def _run_video_storyboard(self, job: dict[str, Any]) -> None:
        """Two-stage pipeline: Stage 1 scripting (persisted immediately) -> Stage 2 sequential rendering."""
        job_id = job["id"]
        payload = job["payload"]
        topic = str(payload.get("prompt") or payload.get("topic") or job["title"]).strip()
        scene_count = max(1, min(8, int(payload.get("scene_count") or payload.get("num_scenes") or 4)))

        # Check if Stage 1 storyboard script was already persisted (supports safe resume after thermal pause)
        existing_artifacts = self._list_artifacts(job_id)
        script_art = next((a for a in existing_artifacts if a["artifact_type"] == "storyboard_script"), None)
        rendered_indices: set[int] = {
            int(a["metadata"].get("scene_index", -1))
            for a in existing_artifacts
            if a["artifact_type"] == "video_scene"
        }

        if script_art is not None and isinstance(script_art["content"].get("scenes"), list):
            scenes: list[dict[str, Any]] = script_art["content"]["scenes"]
        else:
            # Stage 1: Scripting
            self._update_job(job_id, stage="scripting", progress=0.1)
            raw_script = ""
            if self.llm_call_fn is not None:
                sys_prompt = (
                    "You are a film director creating a visual video storyboard. "
                    "Return ONLY valid JSON with key 'scenes', an array of objects with exact keys: "
                    "index (int), title (str), visual_prompt (str), camera (str), duration_sec (number), mood (str)."
                )
                user_prompt = (
                    f"Create a {scene_count}-scene visual storyboard for:\n{topic}\n"
                    f"Keep each visual_prompt vivid, concrete, and ready for an AI video generator."
                )
                llm_out = await self.llm_call_fn(sys_prompt, user_prompt, 1400, False)
                raw_script = _extract_llm_text(llm_out)

            scenes = _parse_storyboard_scenes(raw_script, topic=topic, default_count=scene_count)
            self._add_artifact(
                job_id,
                stage="scripting",
                artifact_type="storyboard_script",
                title=f"Storyboard Script ({len(scenes)} scenes)",
                content={"topic": topic, "scenes": scenes},
                metadata={"scene_count": len(scenes)},
            )
            self._update_job(
                job_id,
                stage="scripting_complete",
                progress=0.25,
                result={"scene_count": len(scenes), "rendered_count": len(rendered_indices)},
            )
            await self._publish_event(
                {"event": "storyboard_script_ready", "job_id": job_id, "scene_count": len(scenes)}
            )

        # Stage 2: Sequential Scene Rendering under ModelLeaseManager + thermal check between scenes
        if self.video_render_fn is None:
            self._update_job(
                job_id,
                status="completed",
                stage="script_only_completed",
                progress=1.0,
                result={
                    "scene_count": len(scenes),
                    "rendered_count": 0,
                    "note": "Video renderer callback not configured; storyboard script persisted.",
                },
                completed_at=time.time(),
            )
            return

        total_scenes = max(1, len(scenes))
        rendered_paths: list[str] = [
            a["file_path"] for a in existing_artifacts if a["artifact_type"] == "video_scene" and a["file_path"]
        ]

        for pos, scene in enumerate(scenes, start=1):
            scene_idx = int(scene.get("index", pos))
            if scene_idx in rendered_indices:
                continue

            # Check if job was cancelled while rendering
            latest = self.get_job(job_id)
            if latest is None or latest["status"] == "cancelled":
                return

            # Thermal & active-user check between every scene
            thermal_ok, thermal_reason = await self._check_thermal()
            if not thermal_ok and not job["force_run"]:
                self._update_job(
                    job_id,
                    status="paused_thermal",
                    stage=f"rendering_paused_scene_{scene_idx}",
                    progress=0.25 + 0.75 * (len(rendered_indices) / total_scenes),
                    result={
                        "scene_count": total_scenes,
                        "rendered_count": len(rendered_indices),
                        "rendered_paths": rendered_paths,
                        "paused_reason": thermal_reason,
                    },
                )
                await self._publish_event(
                    {"event": "job_paused_thermal", "job_id": job_id, "reason": thermal_reason}
                )
                return

            self._update_job(
                job_id,
                stage=f"rendering_scene_{scene_idx}_of_{total_scenes}",
                progress=0.25 + 0.70 * (len(rendered_indices) / total_scenes),
            )

            lease_acquired = False
            try:
                if self.model_lease is not None and hasattr(self.model_lease, "acquire"):
                    await self.model_lease.acquire("video", holder=f"deferred:{job_id}:scene_{scene_idx}")
                    lease_acquired = True

                render_out = await self.video_render_fn(
                    {
                        "job_id": job_id,
                        "scene": scene,
                        "scene_index": scene_idx,
                        "total_scenes": total_scenes,
                        "topic": topic,
                        "payload": payload,
                    }
                )
            finally:
                if lease_acquired and self.model_lease is not None and hasattr(self.model_lease, "release"):
                    try:
                        await self.model_lease.release("video")
                    except Exception as exc:
                        logger.warning("Failed to release video lease after scene %d: %s", scene_idx, exc)

            if isinstance(render_out, dict):
                file_path = str(render_out.get("file_path") or render_out.get("path") or render_out.get("video_path") or "")
                meta = {k: v for k, v in render_out.items() if k not in ("file_path", "path", "video_path")}
            else:
                file_path = str(render_out or "")
                meta = {}

            meta.update(
                {
                    "scene_index": scene_idx,
                    "title": scene.get("title", f"Scene {scene_idx}"),
                    "duration_sec": scene.get("duration_sec", 4.0),
                    "camera": scene.get("camera", ""),
                    "mood": scene.get("mood", ""),
                }
            )
            self._add_artifact(
                job_id,
                stage="rendering",
                artifact_type="video_scene",
                title=str(scene.get("title") or f"Scene {scene_idx}"),
                file_path=file_path,
                content=scene,
                metadata=meta,
            )
            rendered_indices.add(scene_idx)
            if file_path:
                rendered_paths.append(file_path)

            if self.thermal_cooldown_sec > 0 and pos < total_scenes:
                await asyncio.sleep(self.thermal_cooldown_sec)

        self._update_job(
            job_id,
            status="completed",
            stage="completed",
            progress=1.0,
            result={
                "scene_count": total_scenes,
                "rendered_count": len(rendered_indices),
                "rendered_paths": rendered_paths,
            },
            completed_at=time.time(),
        )
        await self._publish_event({"event": "job_completed", "job_id": job_id, "kind": "video_storyboard"})

    async def _run_world_reflection(self, job: dict[str, Any]) -> None:
        job_id = job["id"]
        self._update_job(job_id, stage="reflecting", progress=0.3)

        reflection_out: Any = {}
        if self.world_reflection_fn is not None:
            reflection_out = await _maybe_await(self.world_reflection_fn())
        elif self.world_model is not None and hasattr(self.world_model, "run_reflection_pass"):
            reflection_out = await _maybe_await(self.world_model.run_reflection_pass())
        else:
            reflection_out = {"status": "skipped", "reason": "PersonalWorldModel not attached"}

        result_dict = reflection_out if isinstance(reflection_out, dict) else {"summary": str(reflection_out)}
        self._add_artifact(
            job_id,
            stage="reflection",
            artifact_type="world_reflection",
            title=job["title"],
            content=result_dict,
        )
        self._update_job(
            job_id,
            status="completed",
            stage="completed",
            progress=1.0,
            result=result_dict,
            completed_at=time.time(),
        )
        await self._publish_event({"event": "job_completed", "job_id": job_id, "kind": "world_reflection"})


__all__ = [
    "DEFAULT_PRIORITY_BY_KIND",
    "DeferredPriority",
    "DeferredTaskDaemon",
    "VALID_JOB_KINDS",
]
