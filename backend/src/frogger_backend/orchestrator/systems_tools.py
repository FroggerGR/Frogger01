"""Low-friction, small-agent-safe tool registrations for Frogger 1 Phase 2 systems.

Registers 10 strongly typed tools onto UniversalToolRegistry:
  World Model (L0): wm_read, wm_upsert, wm_link, wm_resolve_loop, wm_history
  Graph Memory (L0): gm_search, gm_upsert_node, gm_link_nodes
  Overnight / Deferred Daemon (L1/L0): queue_deferred_job, list_deferred_jobs
"""

from __future__ import annotations

import json
from typing import Any

from frogger_backend.core.graph_memory import GraphMemoryStore
from frogger_backend.core.world_model import PersonalWorldModel, RevisionConflictError
from frogger_backend.orchestrator.deferred_daemon import DeferredPriority, DeferredTaskDaemon
from frogger_backend.orchestrator.tool_registry import (
    ExecutionMode,
    ToolContext,
    ToolResult,
    ToolSpec,
    UniversalToolRegistry,
)


def register_phase2_tools(
    registry: UniversalToolRegistry,
    *,
    world_model: PersonalWorldModel,
    graph_memory: GraphMemoryStore,
    deferred_daemon: DeferredTaskDaemon,
) -> None:
    """Register all World Model, Graph Memory, and Deferred Queue tools cleanly."""

    def _ok(name: str, summary: str, data: Any, *, call_id: str = "sys") -> ToolResult:
        payload_dict = data if isinstance(data, dict) else {"result": data}
        return ToolResult(
            call_id=call_id,
            tool=name,
            status="completed",
            summary=summary,
            llm_content=json.dumps(payload_dict, default=str)[:12000],
            data=payload_dict,
        )

    def _err(name: str, msg: str, *, status: str = "error", call_id: str = "sys") -> ToolResult:
        return ToolResult(
            call_id=call_id,
            tool=name,
            status=status,
            summary=msg,
            llm_content=f"Error: {msg}",
            data={"error": msg},
        )

    # 1. wm_read (Core L0 — always visible even to small/context-limited agents)
    async def _wm_read(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        ctx_data = world_model.read_context(
            query=str(args.get("query") or ""),
            kind=args.get("kind") or None,
            limit=max(1, min(int(args.get("limit", 10)), 25)),
            include_open_loops=bool(args.get("include_open_loops", True)),
        )
        return _ok("wm_read", f"World Model context: {len(ctx_data.get('entities', []))} entities, {len(ctx_data.get('open_loops', []))} open loops.", ctx_data)

    registry.register(
        ToolSpec(
            name="wm_read",
            description="Read structured facts, projects, preferences, concepts, and open loops from the user's Personal World Model.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional search terms to focus the World Model slice."},
                    "kind": {"type": "string", "description": "Optional entity kind filter (person, project, preference, goal, concept, device, place, artifact, open_loop, fact)."},
                    "limit": {"type": "integer", "description": "Max entities to return (default 10)."},
                    "include_open_loops": {"type": "boolean", "description": "Include active open loops (default true)."},
                },
            },
            risk_tier="L0",
            execution_mode=ExecutionMode.INLINE_AUTO,
            core=True,
            handler=_wm_read,
        )
    )

    # 2. wm_upsert (Core L0 — idempotent, revision-safe upsert)
    async def _wm_upsert(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        name = str(args.get("name") or "").strip()
        kind = str(args.get("kind") or "concept").strip()
        if not name:
            return _err("wm_upsert", "Missing required 'name' argument.")
        try:
            ent = world_model.upsert_entity(
                name=name,
                kind=kind,
                summary=str(args.get("summary") or ""),
                attributes=args.get("attributes") if isinstance(args.get("attributes"), dict) else None,
                confidence=float(args.get("confidence", 0.8)),
                salience=float(args.get("salience", 0.65)),
                actor=f"agent:{ctx.surface}",
                source_ref=str(ctx.conv_id or ctx.surface),
                expected_revision=args.get("expected_revision"),
                note=str(args.get("note") or ""),
            )
            return _ok("wm_upsert", f"Saved World Model {ent.kind.value} '{ent.name}' (rev {ent.revision}).", ent.model_dump())
        except RevisionConflictError as exc:
            return _err("wm_upsert", f"Revision conflict: {exc}")
        except Exception as exc:
            return _err("wm_upsert", str(exc))

    registry.register(
        ToolSpec(
            name="wm_upsert",
            description="Create or safely update an entity in the Personal World Model (idempotent by kind + name, with versioned history).",
            parameters_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Canonical entity name."},
                    "kind": {"type": "string", "description": "Entity kind: person, project, preference, goal, concept, device, place, artifact, open_loop, fact."},
                    "summary": {"type": "string", "description": "Concise 1-2 sentence summary."},
                    "attributes": {"type": "object", "description": "Optional structured key-value attributes to merge."},
                    "confidence": {"type": "number", "description": "Confidence 0.0-1.0 (default 0.8)."},
                    "salience": {"type": "number", "description": "Importance/salience 0.0-1.0 (default 0.65)."},
                    "expected_revision": {"type": "integer", "description": "Optional optimistic concurrency revision check."},
                    "note": {"type": "string", "description": "Short reason for this update."},
                },
                "required": ["name", "kind"],
            },
            risk_tier="L0",
            execution_mode=ExecutionMode.INLINE_AUTO,
            core=True,
            handler=_wm_upsert,
        )
    )

    # 3. wm_link (Deferred L0)
    async def _wm_link(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        src = str(args.get("source") or "").strip()
        dst = str(args.get("target") or "").strip()
        rel = str(args.get("rel_type") or "related_to").strip()
        if not src or not dst:
            return _err("wm_link", "Both 'source' and 'target' (entity ID or name) are required.")
        try:
            r = world_model.link_entities(
                source=src,
                target=dst,
                rel_type=rel,
                weight=float(args.get("weight", 0.8)),
                evidence=str(args.get("evidence") or ""),
                actor=f"agent:{ctx.surface}",
            )
            return _ok("wm_link", f"Linked {src} -[{rel}]-> {dst}.", r.model_dump())
        except Exception as exc:
            return _err("wm_link", str(exc))

    registry.register(
        ToolSpec(
            name="wm_link",
            description="Create or strengthen a typed relationship between two entities in the Personal World Model.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": "Source entity ID or name."},
                    "target": {"type": "string", "description": "Target entity ID or name."},
                    "rel_type": {"type": "string", "description": "Relationship label (e.g., uses, blocks, owns, prefers, part_of, relates_to)."},
                    "weight": {"type": "number", "description": "Strength 0.0-1.0."},
                    "evidence": {"type": "string", "description": "Short rationale/evidence."},
                },
                "required": ["source", "target", "rel_type"],
            },
            risk_tier="L0",
            execution_mode=ExecutionMode.INLINE_AUTO,
            core=False,
            handler=_wm_link,
        )
    )

    # 4. wm_resolve_loop (Deferred L0)
    async def _wm_resolve_loop(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        loop_id = str(args.get("loop_id") or "").strip()
        if not loop_id:
            return _err("wm_resolve_loop", "Missing 'loop_id'.")
        try:
            lp = world_model.resolve_open_loop(loop_id, resolution=str(args.get("resolution") or "Resolved"), actor=f"agent:{ctx.surface}")
            return _ok("wm_resolve_loop", f"Resolved open loop '{lp.title}'.", lp.model_dump())
        except Exception as exc:
            return _err("wm_resolve_loop", str(exc))

    registry.register(
        ToolSpec(
            name="wm_resolve_loop",
            description="Mark an active Open Loop in the Personal World Model as resolved.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "loop_id": {"type": "string", "description": "Open loop ID from wm_read."},
                    "resolution": {"type": "string", "description": "Brief summary of how it was resolved."},
                },
                "required": ["loop_id"],
            },
            risk_tier="L0",
            execution_mode=ExecutionMode.INLINE_AUTO,
            core=False,
            handler=_wm_resolve_loop,
        )
    )

    # 5. wm_history (Deferred L0)
    async def _wm_history(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        hist = world_model.get_history(entity_id=args.get("entity_id") or None, limit=int(args.get("limit", 20)))
        return _ok("wm_history", f"Retrieved {len(hist)} World Model revision records.", {"history": hist})

    registry.register(
        ToolSpec(
            name="wm_history",
            description="Inspect versioned revision history of changes to the Personal World Model.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "entity_id": {"type": "string", "description": "Optional entity ID filter."},
                    "limit": {"type": "integer", "description": "Max history rows (default 20)."},
                },
            },
            risk_tier="L0",
            execution_mode=ExecutionMode.INLINE_AUTO,
            core=False,
            handler=_wm_history,
        )
    )

    # 6–8. Graph Memory Tools (L0)
    async def _gm_search(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        hits = graph_memory.hybrid_search(
            str(args.get("query") or ""),
            limit=max(1, min(int(args.get("limit", 8)), 25)),
            hops=max(0, min(int(args.get("hops", 1)), 2)),
            project_id=args.get("project_id") or None,
        )
        return _ok("gm_search", f"Hybrid graph search returned {len(hits)} ranked nodes.", {"hits": hits})

    registry.register(
        ToolSpec(
            name="gm_search",
            description="Hybrid BM25 + graph-hop + recency search across Hierarchical Graph Memory.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                    "hops": {"type": "integer", "description": "Graph expansion hops (0-2, default 1)."},
                    "project_id": {"type": "string"},
                },
                "required": ["query"],
            },
            risk_tier="L0",
            execution_mode=ExecutionMode.INLINE_AUTO,
            core=False,
            handler=_gm_search,
        )
    )

    async def _gm_upsert_node(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        title = str(args.get("title") or "").strip()
        if not title:
            return _err("gm_upsert_node", "Missing 'title'.")
        node = graph_memory.upsert_node(
            title=title,
            content=str(args.get("content") or ""),
            level=int(args.get("level", 0)),
            topic=str(args.get("topic") or ""),
            importance=float(args.get("importance", 0.65)),
            source_ref=str(ctx.conv_id or ctx.surface),
        )
        return _ok("gm_upsert_node", f"Saved graph memory node '{title}' (level {node.get('level', 0)}).", node)

    registry.register(
        ToolSpec(
            name="gm_upsert_node",
            description="Create or update a node in Hierarchical Graph Memory (level 0 atomic, level 1 topic summary, level 2 domain overview).",
            parameters_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                    "level": {"type": "integer"},
                    "topic": {"type": "string"},
                    "importance": {"type": "number"},
                },
                "required": ["title"],
            },
            risk_tier="L0",
            execution_mode=ExecutionMode.INLINE_AUTO,
            core=False,
            handler=_gm_upsert_node,
        )
    )

    async def _gm_link_nodes(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        src = str(args.get("source_id") or "").strip()
        dst = str(args.get("target_id") or "").strip()
        if not src or not dst:
            return _err("gm_link_nodes", "Both 'source_id' and 'target_id' are required.")
        edge = graph_memory.link_nodes(src, dst, str(args.get("edge_type") or "related_to"), weight=float(args.get("weight", 0.8)))
        return _ok("gm_link_nodes", f"Linked graph nodes {src} -> {dst}.", edge)

    registry.register(
        ToolSpec(
            name="gm_link_nodes",
            description="Link two nodes in Hierarchical Graph Memory with a typed edge.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "source_id": {"type": "string"},
                    "target_id": {"type": "string"},
                    "edge_type": {"type": "string"},
                    "weight": {"type": "number"},
                },
                "required": ["source_id", "target_id"],
            },
            risk_tier="L0",
            execution_mode=ExecutionMode.INLINE_AUTO,
            core=False,
            handler=_gm_link_nodes,
        )
    )

    # 9–10. Overnight / Deferred Daemon Tools (L1 / L0)
    async def _queue_deferred_job(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        if args.get("user_requested") is not True:
            return _err(
                "queue_deferred_job",
                "Deferred/later scheduling must be explicitly chosen by the user (`user_requested=true`), not decided automatically. Execute the task now instead.",
                status="rejected",
            )
        kind = str(args.get("kind") or "research_later").strip()
        if kind == "deep_research":
            kind = "research_later"
        title = str(args.get("title") or "").strip()
        if not title:
            return _err("queue_deferred_job", "Missing 'title'.")
        prio_map = {
            "urgent": DeferredPriority.URGENT,
            "normal": DeferredPriority.NORMAL,
            "research_later": DeferredPriority.RESEARCH_LATER,
            "overnight": DeferredPriority.OVERNIGHT,
        }
        prio = prio_map.get(str(args.get("priority") or "research_later").lower(), DeferredPriority.RESEARCH_LATER)
        payload = dict(args.get("payload") or {}) if isinstance(args.get("payload"), dict) else {}
        if "prompt" in args:
            prompt_val = str(args["prompt"])
            payload.setdefault("prompt", prompt_val)
            payload.setdefault("topic", prompt_val)
            payload.setdefault("query", prompt_val)
        if "scene_count" in args and "scene_count" not in payload:
            payload["scene_count"] = int(args["scene_count"])
        job = deferred_daemon.enqueue(kind=kind, title=title, payload=payload, priority=prio)
        return _ok("queue_deferred_job", f"Queued deferred {kind} job '{title}' (priority={prio.name}).", job)

    registry.register(
        ToolSpec(
            name="queue_deferred_job",
            description=(
                "Queue a task or research job to run later ONLY when the user explicitly chooses 'do later' / "
                "'research later' / 'overnight'. Never decide automatically to defer work; execute immediately unless asked."
            ),
            parameters_schema={
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["research_later", "video_storyboard", "world_reflection"]},
                    "title": {"type": "string"},
                    "priority": {"type": "string", "enum": ["urgent", "normal", "research_later", "overnight"]},
                    "prompt": {"type": "string", "description": "Research topic or video concept for scene scripting."},
                    "scene_count": {"type": "integer", "description": "Number of video scenes to script & render (for video_storyboard)."},
                    "user_requested": {"type": "boolean", "description": "Must be true and set ONLY when the user explicitly asked to do/research this later or overnight."},
                    "payload": {"type": "object"},
                },
                "required": ["kind", "title", "user_requested"],
            },
            risk_tier="L1",
            execution_mode=ExecutionMode.INLINE_AUTO,
            core=False,
            handler=_queue_deferred_job,
        )
    )

    async def _list_deferred_jobs(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        jobs = deferred_daemon.list_jobs(status=args.get("status") or None, limit=int(args.get("limit", 25)))
        return _ok("list_deferred_jobs", f"Found {len(jobs)} deferred/overnight jobs.", {"jobs": jobs, "status": deferred_daemon.get_status()})

    registry.register(
        ToolSpec(
            name="list_deferred_jobs",
            description="List queued, running, completed, or failed overnight/deferred jobs and daemon thermal status.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "status": {"type": "string"},
                    "limit": {"type": "integer"},
                },
            },
            risk_tier="L0",
            execution_mode=ExecutionMode.INLINE_AUTO,
            core=False,
            handler=_list_deferred_jobs,
        )
    )
