"""Modular FastAPI router for Frogger 1 Phase 2 systems.

Exposes:
  - /api/v1/world/*      (Continuous Personal World Model + 3D spatial scene)
  - /api/v1/graph/*      (Hierarchical + Graph Memory hybrid retrieval)
  - /api/v1/deferred/*   (Overnight / Deferred Proactive Research & Video Daemon)
  - /api/v1/npu/*        (Zhouyi Z3 NPU Accelerator / Verifier telemetry & scoring)
  - /api/v1/debate/think_hard (Budget-aware Think Hard Debate Engine)
  - /api/v1/system/background (Minimal background-activity status for UI pill)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from frogger_backend.agent.debate_engine import DebateBudget, ThinkHardDebateEngine
from frogger_backend.core.events import EventBus
from frogger_backend.core.graph_memory import GraphMemoryStore
from frogger_backend.core.thermal import PowerThermalController
from frogger_backend.core.world_model import PersonalWorldModel, RevisionConflictError
from frogger_backend.orchestrator.deferred_daemon import DeferredPriority, DeferredTaskDaemon
from frogger_backend.orchestrator.runners.npu_accelerator import NpuAcceleratorRunner


def build_systems_router(
    *,
    world_model: PersonalWorldModel,
    graph_memory: GraphMemoryStore,
    deferred_daemon: DeferredTaskDaemon,
    npu_accelerator: NpuAcceleratorRunner,
    debate_engine: ThinkHardDebateEngine,
    power_controller: PowerThermalController,
    event_bus: EventBus,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["frogger-systems"])

    # ------------------------------------------------------------------
    # 1. Continuous Personal World Model & 3D Navigable Space
    # ------------------------------------------------------------------
    @router.get("/world/3d")
    async def get_world_3d(
        kind: str | None = Query(default=None),
        search: str = Query(default=""),
        include_resolved: bool = Query(default=False),
    ) -> dict[str, Any]:
        snap = world_model.get_3d_scene(
            kind_filter=kind or None,
            search=search,
            include_resolved=include_resolved,
        )
        return snap.model_dump()

    @router.get("/world/context")
    async def get_world_context(
        query: str = Query(default=""),
        kind: str | None = Query(default=None),
        limit: int = Query(default=12, ge=1, le=50),
    ) -> dict[str, Any]:
        return world_model.read_context(query=query, kind=kind or None, limit=limit)

    @router.get("/world/entities")
    async def list_world_entities(
        kind: str | None = Query(default=None),
        status: str = Query(default="active"),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        return [e.model_dump() for e in world_model.list_entities(kind=kind or None, status=status, limit=limit)]

    @router.post("/world/entities")
    async def upsert_world_entity(body: dict[str, Any]) -> dict[str, Any]:
        name = str(body.get("name") or "").strip()
        kind = str(body.get("kind") or "concept").strip()
        if not name:
            raise HTTPException(status_code=400, detail="Entity 'name' is required")
        try:
            ent = world_model.upsert_entity(
                name=name,
                kind=kind,
                summary=str(body.get("summary") or ""),
                attributes=body.get("attributes") if isinstance(body.get("attributes"), dict) else None,
                confidence=float(body.get("confidence", 0.8)),
                salience=float(body.get("salience", 0.65)),
                actor=str(body.get("actor") or "user"),
                source_ref=str(body.get("source_ref") or "ui"),
                expected_revision=body.get("expected_revision"),
                note=str(body.get("note") or ""),
                status=str(body.get("status") or "active"),
            )
        except RevisionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await event_bus.publish("mascot", {"activity": "world_mapping", "prop": "globe_3d", "glance_at_user": True})
        return ent.model_dump()

    @router.post("/world/relations")
    async def link_world_entities(body: dict[str, Any]) -> dict[str, Any]:
        source = str(body.get("source") or "").strip()
        target = str(body.get("target") or "").strip()
        rel_type = str(body.get("rel_type") or "related_to").strip()
        if not source or not target:
            raise HTTPException(status_code=400, detail="Both 'source' and 'target' are required")
        try:
            rel = world_model.link_entities(
                source=source,
                target=target,
                rel_type=rel_type,
                weight=float(body.get("weight", 0.8)),
                evidence=str(body.get("evidence") or ""),
                actor=str(body.get("actor") or "user"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await event_bus.publish("mascot", {"activity": "eureka", "prop": "constellation", "glance_at_user": True})
        return rel.model_dump()

    @router.get("/world/loops")
    async def list_world_loops(include_resolved: bool = Query(default=False)) -> list[dict[str, Any]]:
        return [lp.model_dump() for lp in world_model.list_open_loops(include_resolved=include_resolved)]

    @router.post("/world/loops")
    async def create_world_loop(body: dict[str, Any]) -> dict[str, Any]:
        title = str(body.get("title") or "").strip()
        if not title:
            raise HTTPException(status_code=400, detail="Open loop 'title' is required")
        lp = world_model.add_open_loop(
            title=title,
            details=str(body.get("details") or ""),
            priority=str(body.get("priority") or "normal"),
            entity_id=body.get("entity_id"),
            due_hint=str(body.get("due_hint") or ""),
            actor=str(body.get("actor") or "user"),
        )
        return lp.model_dump()

    @router.post("/world/loops/{loop_id}/resolve")
    async def resolve_world_loop(loop_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = body or {}
        try:
            lp = world_model.resolve_open_loop(
                loop_id=loop_id,
                resolution=str(payload.get("resolution") or "Resolved"),
                actor=str(payload.get("actor") or "user"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await event_bus.publish("mascot", {"activity": "celebrating", "prop": "checkmark", "glance_at_user": True})
        return lp.model_dump()

    @router.get("/world/history")
    async def get_world_history(
        entity_id: str | None = Query(default=None),
        limit: int = Query(default=30, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        return world_model.get_history(entity_id=entity_id or None, limit=limit)

    @router.post("/world/reflect")
    async def run_world_reflection() -> dict[str, Any]:
        await event_bus.publish("mascot", {"activity": "world_mapping", "prop": "globe_3d", "glance_at_user": False})
        res = world_model.run_reflection_pass(actor="manual_reflect")
        sync_res = graph_memory.sync_from_world_model(world_model)
        await event_bus.publish("mascot", {"activity": "success", "prop": "constellation", "glance_at_user": True})
        return {"reflection": res, "graph_sync": sync_res}

    # ------------------------------------------------------------------
    # 2. Hierarchical + Graph Memory
    # ------------------------------------------------------------------
    @router.get("/graph/search")
    async def search_graph_memory(
        q: str = Query(default=""),
        limit: int = Query(default=8, ge=1, le=40),
        hops: int = Query(default=1, ge=0, le=2),
        project_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        hits = graph_memory.hybrid_search(q, limit=limit, hops=hops, project_id=project_id or None)
        return {"query": q, "hits": hits}

    @router.post("/graph/nodes")
    async def upsert_graph_node(body: dict[str, Any]) -> dict[str, Any]:
        title = str(body.get("title") or "").strip()
        if not title:
            raise HTTPException(status_code=400, detail="Node 'title' is required")
        return graph_memory.upsert_node(
            title=title,
            content=str(body.get("content") or ""),
            node_id=body.get("node_id"),
            level=int(body.get("level", 0)),
            topic=str(body.get("topic") or ""),
            project_id=body.get("project_id"),
            importance=float(body.get("importance", 0.6)),
            metadata=body.get("metadata") if isinstance(body.get("metadata"), dict) else None,
            source_ref=str(body.get("source_ref") or "api"),
        )

    @router.post("/graph/edges")
    async def link_graph_nodes(body: dict[str, Any]) -> dict[str, Any]:
        src = str(body.get("source_id") or "").strip()
        dst = str(body.get("target_id") or "").strip()
        if not src or not dst:
            raise HTTPException(status_code=400, detail="Both 'source_id' and 'target_id' are required")
        return graph_memory.link_nodes(
            src,
            dst,
            str(body.get("edge_type") or "related_to"),
            weight=float(body.get("weight", 0.8)),
            evidence=str(body.get("evidence") or ""),
        )

    @router.post("/graph/sync")
    async def sync_graph_from_world() -> dict[str, Any]:
        return graph_memory.sync_from_world_model(world_model)

    # ------------------------------------------------------------------
    # 3. Overnight / Deferred Proactive Research & Media Daemon
    # ------------------------------------------------------------------
    @router.get("/deferred/status")
    async def get_deferred_status() -> dict[str, Any]:
        return deferred_daemon.get_status()

    @router.get("/deferred/jobs")
    async def list_deferred_jobs(
        status: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        return deferred_daemon.list_jobs(status=status or None, limit=limit)

    @router.get("/deferred/jobs/{job_id}")
    async def get_deferred_job(job_id: str) -> dict[str, Any]:
        job = deferred_daemon.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Deferred job not found")
        return job

    @router.post("/deferred/jobs")
    async def enqueue_deferred_job(body: dict[str, Any]) -> dict[str, Any]:
        kind = str(body.get("kind") or body.get("job_type") or "research_later").strip()
        if kind == "deep_research":
            kind = "research_later"
        title = str(body.get("title") or "").strip()
        if not title:
            raise HTTPException(status_code=400, detail="Job 'title' is required")
        prio_raw = body.get("priority", "research_later")
        prio_map = {
            "urgent": DeferredPriority.URGENT,
            "normal": DeferredPriority.NORMAL,
            "research_later": DeferredPriority.RESEARCH_LATER,
            "overnight": DeferredPriority.OVERNIGHT,
        }
        priority: int | DeferredPriority = prio_map.get(str(prio_raw).lower(), DeferredPriority.RESEARCH_LATER)
        if isinstance(prio_raw, int):
            priority = prio_raw
        job = deferred_daemon.enqueue(
            kind=kind,
            title=title,
            payload=body.get("payload") if isinstance(body.get("payload"), dict) else {},
            priority=priority,
            force=bool(body.get("force", False)),
        )
        await event_bus.publish("mascot", {"activity": "overnight", "prop": "hourglass", "glance_at_user": True})
        return job

    @router.post("/deferred/jobs/{job_id}/run")
    async def run_deferred_job_now(job_id: str) -> dict[str, Any]:
        res = await deferred_daemon.run_job_now(job_id)
        if not res:
            raise HTTPException(status_code=404, detail="Deferred job not found")
        return res

    @router.post("/deferred/jobs/{job_id}/cancel")
    async def cancel_deferred_job(job_id: str) -> dict[str, Any]:
        res = deferred_daemon.cancel_job(job_id)
        if not res:
            raise HTTPException(status_code=404, detail="Deferred job not found")
        return res

    # ------------------------------------------------------------------
    # 4. NPU Accelerator & Think Hard Debate Engine
    # ------------------------------------------------------------------
    @router.get("/npu/health")
    async def get_npu_health() -> dict[str, Any]:
        return await npu_accelerator.health()

    @router.post("/npu/verify_decision")
    async def verify_agent_decision(body: dict[str, Any]) -> dict[str, Any]:
        score = await npu_accelerator.score_agent_decision(
            objective=str(body.get("objective") or ""),
            proposed_action=str(body.get("proposed_action") or ""),
            tool_name=str(body.get("tool_name") or ""),
            risk_tier=str(body.get("risk_tier") or "L1"),
        )
        return score.to_dict() if hasattr(score, "to_dict") else vars(score)

    @router.post("/debate/think_hard")
    async def run_think_hard_debate(body: dict[str, Any]) -> dict[str, Any]:
        topic = str(body.get("topic") or "").strip()
        if not topic:
            raise HTTPException(status_code=400, detail="Debate 'topic' is required")
        budget = DebateBudget(
            max_rounds=max(1, min(int(body.get("rounds", 2)), 4)),
            max_total_tokens=int(body.get("max_total_tokens", 2400)),
            max_wall_sec=float(body.get("max_wall_sec", 90.0)),
        )
        await event_bus.publish("mascot", {"activity": "debating", "prop": "scales", "glance_at_user": False})
        report = await debate_engine.run_debate(
            topic=topic,
            context=str(body.get("context") or ""),
            budget=budget,
            enable_thinking=bool(body.get("enable_thinking", True)),
            risk_tier=str(body.get("risk_tier") or "L0"),
        )
        await event_bus.publish("mascot", {"activity": "eureka", "prop": "lightbulb", "glance_at_user": True})
        return report.to_dict()

    # ------------------------------------------------------------------
    # 5. Minimal Background Activity Status (for whisper-quiet UI pill)
    # ------------------------------------------------------------------
    @router.get("/system/background")
    async def get_background_status() -> dict[str, Any]:
        d_stat = deferred_daemon.get_status()
        npu_stat = await npu_accelerator.health()
        wm_snap = world_model.get_3d_scene()
        thermal_ok, thermal_reason = power_controller.is_safe_for_background()
        running_n = int(d_stat.get("running_count", 0))
        queued_n = int(d_stat.get("queued_count", 0))
        if running_n > 0:
            label = f"BG: Running ({running_n})"
        elif queued_n > 0:
            label = f"BG: {queued_n} queued"
        else:
            label = f"World: {len(wm_snap.nodes)} nodes"
        return {
            "active_label": label,
            "world_entities": len(wm_snap.nodes),
            "world_relations": len(wm_snap.edges),
            "open_loops": len(wm_snap.open_loops),
            "deferred_queued": queued_n,
            "deferred_running": running_n,
            "deferred_completed": int(d_stat.get("completed_count", 0)),
            "deferred_failed": int(d_stat.get("failed_count", 0)),
            "npu_mode": npu_stat.get("backend_mode", "heuristic_fallback"),
            "thermal_ok": thermal_ok,
            "thermal_reason": thermal_reason,
            "thermal_temp_c": power_controller.current_temp_c,
        }

    return router
