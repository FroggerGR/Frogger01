"""Comprehensive Test Agent verification suite for Frogger 1 Phase 1 & Phase 2 systems.

Covers:
  1. Continuous Personal World Model (CRUD, optimistic concurrency, 3D scene, open loops, reflection)
  2. Hierarchical + Graph Memory (hybrid BM25 + graph hops, World Model sync)
  3. Zhouyi Z3 NPU Accelerator / Verifier (decision scoring, speculative draft verification)
  4. Overnight / Deferred Task Daemon (priority queue, 2-stage video storyboard, thermal gating)
  5. Think Hard Internal Debate Engine (budget-aware Propose -> Critique -> Verify)
  6. Non-Verbal Frog & OLED 256x128 Parity (all 35 activities, 38 props, zero talking-mouth check)
  7. End-to-End FastAPI endpoints & UniversalToolRegistry Phase 2 tool registration
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from frogger_backend.agent.debate_engine import DebateBudget, ThinkHardDebateEngine
from frogger_backend.core.graph_memory import GraphMemoryStore
from frogger_backend.core.world_model import EntityKind, PersonalWorldModel, RevisionConflictError
from frogger_backend.orchestrator.deferred_daemon import DeferredPriority, DeferredTaskDaemon
from frogger_backend.orchestrator.runners.npu_accelerator import NpuAcceleratorRunner
from frogger_backend.schemas.mascot import FrogActivity, FrogProp

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestPersonalWorldModel(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.wm = PersonalWorldModel(db_path=Path(self._tmp.name) / "wm.db")
        self.wm.ensure_initial_seed()

    def tearDown(self) -> None:
        self.wm.close()
        self._tmp.cleanup()

    def test_upsert_conflict_and_history(self) -> None:
        e1 = self.wm.upsert_entity(
            name="Frogger 1 Appliance",
            kind=EntityKind.project,
            summary="Offline pocket AI workstation on Orange Pi 6 Plus.",
            salience=0.92,
            actor="test",
        )
        self.assertEqual(e1.revision, 1)

        # Updating with matching expected_version succeeds and bumps version
        e2 = self.wm.upsert_entity(
            name="Frogger 1 Appliance",
            kind=EntityKind.project,
            summary="Offline pocket AI workstation with 3D World Model.",
            expected_revision=1,
            actor="test",
        )
        self.assertEqual(e2.id, e1.id)
        self.assertEqual(e2.revision, 2)

        # Stale expected_version raises RevisionConflictError
        with self.assertRaises(RevisionConflictError):
            self.wm.upsert_entity(
                name="Frogger 1 Appliance",
                kind=EntityKind.project,
                summary="Stale write",
                expected_revision=1,
                actor="test",
            )

        hist = self.wm.get_history(e1.id)
        self.assertGreaterEqual(len(hist), 2)

    def test_relations_open_loops_3d_scene_and_reflection(self) -> None:
        p = self.wm.upsert_entity(name="LoRa Mesh Node", kind=EntityKind.project, summary="Off-grid mesh")
        t = self.wm.upsert_entity(name="Zhouyi Z3 NPU", kind=EntityKind.device, summary="Local NPU accelerator")
        rel = self.wm.link_entities(p.id, t.id, "uses", weight=0.9)
        self.assertEqual(rel.source_id, p.id)

        loop = self.wm.add_open_loop(title="Benchmark INT8 verifier latency", entity_id=t.id, priority="high")
        self.assertEqual(loop.status, "open")

        scene = self.wm.get_3d_scene()
        self.assertGreaterEqual(len(scene.nodes), 2)
        self.assertGreaterEqual(len(scene.edges), 1)
        self.assertGreaterEqual(len(scene.open_loops), 1)
        # Every node has finite 3D coordinates
        for node in scene.nodes:
            self.assertIsInstance(node.x, float)
            self.assertIsInstance(node.y, float)
            self.assertIsInstance(node.z, float)

        resolved = self.wm.resolve_open_loop(loop.id, resolution="Verified <12ms")
        self.assertEqual(resolved.status, "resolved")

        report = self.wm.run_reflection_pass()
        self.assertIn("entities_touched", report)


class TestGraphMemory(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.wm = PersonalWorldModel(db_path=Path(self._tmp.name) / "wm.db")
        self.gm = GraphMemoryStore(db_path=Path(self._tmp.name) / "gm.db")

    def tearDown(self) -> None:
        self.gm.close()
        self.wm.close()
        self._tmp.cleanup()

    def test_hybrid_search_and_world_sync(self) -> None:
        a = self.wm.upsert_entity(name="Orange Pi 6 Plus", kind=EntityKind.device, summary="32GB LPDDR5 ARM board")
        b = self.wm.upsert_entity(name="SSD1322 OLED", kind=EntityKind.device, summary="256x128 monochrome mascot display")
        self.wm.link_entities(a.id, b.id, "drives_display")

        stats = self.gm.sync_from_world_model(self.wm)
        self.assertGreaterEqual(stats["nodes_synced"], 2)
        self.assertGreaterEqual(stats["edges_synced"], 1)

        hits = self.gm.hybrid_search("Orange Pi display", limit=5, hops=2)
        self.assertTrue(len(hits) >= 1)
        titles = [h["title"] for h in hits]
        self.assertTrue(any("Orange Pi" in t or "SSD1322" in t for t in titles))


class TestNpuAcceleratorAndDebate(unittest.TestCase):
    def test_npu_scoring_and_speculative_verification(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as td:
                runner = NpuAcceleratorRunner(model_dir=Path(td))
                await runner.start()
                health = await runner.health()
                self.assertIn("backend_mode", health)

                safe_score = await runner.score_agent_decision(
                    objective="Read active projects",
                    proposed_action="wm_read(query=projects)",
                    tool_name="wm_read",
                    risk_tier="L0",
                )
                self.assertLess(safe_score.risk_score, 0.72)

                risky_score = await runner.score_agent_decision(
                    objective="Clean temp directory",
                    proposed_action="shell_exec(rm -rf /tmp/test)",
                    tool_name="shell_exec",
                    risk_tier="L3",
                )
                self.assertGreaterEqual(risky_score.risk_score, 0.5)

                verdict = await runner.verify_speculative_draft(
                    prompt_tail="Explain offline-first SQLite FTS5 indexing.",
                    draft_tokens=["SQLite", "FTS5", "provides", "fast", "local", "indexing."],
                )
                self.assertGreater(verdict.acceptance_rate, 0.0)
                await runner.stop()

        asyncio.run(_run())

    def test_think_hard_debate_budget(self) -> None:
        async def _fake_llm(system_prompt, user_prompt, max_tokens=512, enable_thinking=True):
            role_hint = str(system_prompt) + ' ' + str(user_prompt)
            if "critique" in role_hint.lower() or "adversarial" in role_hint.lower():
                return "Critique: Consider thermal ceilings and deterministic SQLite WAL locks."
            if "synthesize" in role_hint.lower() or "final" in role_hint.lower():
                return "Final synthesis: Use SQLite WAL + 68C thermal ceiling for safe overnight runs."
            return "Proposal: Run deferred jobs during idle windows with priority ordering."

        async def _run() -> None:
            engine = ThinkHardDebateEngine(_fake_llm)
            report = await engine.run_debate(
                topic="How should Frogger schedule overnight video jobs safely?",
                budget=DebateBudget(max_rounds=1, max_total_tokens=1024, max_wall_sec=10.0),
            )
            self.assertTrue(len(report.consensus) > 10)
            self.assertGreaterEqual(len(report.rounds), 1)

        asyncio.run(_run())


class TestDeferredTaskDaemon(unittest.TestCase):
    def test_two_stage_video_storyboard_and_thermal_gate(self) -> None:
        async def _fake_llm(system_prompt, user_prompt, max_tokens=512, enable_thinking=True):
            return (
                '[{"scene_number": 1, "title": "Misty Pond Dawn", '
                '"visual_prompt": "Wide shot of glowing moss pond at dawn", "duration_sec": 4}, '
                '{"scene_number": 2, "title": "Froggy Wakes", '
                '"visual_prompt": "Close-up of pixel frog stretching on lily pad", "duration_sec": 4}]'
            )

        rendered_scenes: list[dict] = []

        async def _fake_video(scene: dict):
            rendered_scenes.append(scene)
            return {"video_path": f"/data/media/scene_{len(rendered_scenes)}.mp4", "ok": True}

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as td:
                daemon = DeferredTaskDaemon(
                    db_path=Path(td) / "deferred.db",
                    llm_call_fn=_fake_llm,
                    video_render_fn=_fake_video,
                    thermal_check_fn=lambda: (True, "nominal 45C"),
                )
                job = daemon.enqueue(
                    kind="video_storyboard",
                    title="Pond Sunrise Film",
                    priority=DeferredPriority.OVERNIGHT,
                    payload={"prompt": "A serene sunrise over Froggy's pond", "num_scenes": 2},
                )
                self.assertEqual(job["status"], "queued")

                done = await daemon.run_job_now(job["id"])
                assert done is not None
                self.assertEqual(done["status"], "completed")
                self.assertEqual(len(rendered_scenes), 2)

                # Verify cancel path on a research_later job
                j2 = daemon.enqueue(
                    kind="research_later",
                    title="Later research",
                    priority=DeferredPriority.RESEARCH_LATER,
                    payload={"topic": "LoRa antenna gain"},
                )
                cancelled = daemon.cancel_job(j2["id"])
                self.assertTrue(cancelled)

        asyncio.run(_run())


class TestNonVerbalFrogAndOledParity(unittest.TestCase):
    def test_all_35_activities_and_38_props_render_on_oled(self) -> None:
        self.assertGreaterEqual(len(list(FrogActivity)), 35)
        self.assertGreaterEqual(len(list(FrogProp)), 38)

        oled_path = REPO_ROOT / "os" / "oled_boot" / "oled_mascot.py"
        spec = importlib.util.spec_from_file_location("oled_mascot_test", oled_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        # Render every activity and every prop on 256x128 canvas
        for act in FrogActivity:
            img = mod.render_frog_frame(state={"activity": act.value, "prop": "none"}, tick=3)
            self.assertEqual(img.size, (256, 128))

        for prop in FrogProp:
            img = mod.render_frog_frame(state={"activity": "idle", "prop": prop.value}, tick=5)
            self.assertEqual(img.size, (256, 128))

    def test_strict_no_talking_mouth_invariant(self) -> None:
        js_text = (REPO_ROOT / "ui" / "stitch_export" / "assets" / "frogger_call_and_agents.js").read_text(encoding="utf-8")
        css_text = (REPO_ROOT / "ui" / "stitch_export" / "assets" / "frogger_studio.css").read_text(encoding="utf-8")
        oled_text = (REPO_ROOT / "os" / "oled_boot" / "oled_mascot.py").read_text(encoding="utf-8")

        # Ensure no speaking mouth / lip-flap classes or animations exist
        for forbidden in ["frog-mouth-talk", "mouth-speak", "lip-flap", "draw_talking_mouth"]:
            self.assertNotIn(forbidden, js_text)
            self.assertNotIn(forbidden, css_text)
            self.assertNotIn(forbidden, oled_text)


class TestFastApiSystemsIntegration(unittest.TestCase):
    def test_phase2_routes_and_tools(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            os.environ["FROGGER_DATA_DIR"] = td
            from frogger_backend.app import app, tool_registry

            tool_names = {t.name for t in tool_registry.list_tools()}
            for expected_tool in [
                "wm_read",
                "wm_upsert",
                "wm_link",
                "wm_resolve_loop",
                "wm_history",
                "gm_search",
                "gm_upsert_node",
                "gm_link_nodes",
                "queue_deferred_job",
                "list_deferred_jobs",
            ]:
                self.assertIn(expected_tool, tool_names)

            with TestClient(app) as client:
                self.assertEqual(client.get("/api/v1/health").status_code, 200)
                self.assertEqual(client.get("/api/v1/world/3d").status_code, 200)
                self.assertEqual(client.get("/api/v1/system/background").status_code, 200)
                self.assertEqual(client.get("/api/v1/npu/health").status_code, 200)

                r_ent = client.post(
                    "/api/v1/world/entities",
                    json={"name": "MeshCore Repeater", "kind": "project", "summary": "Solar LoRa repeater"},
                )
                self.assertEqual(r_ent.status_code, 200)

                r_ref = client.post("/api/v1/world/reflect")
                self.assertEqual(r_ref.status_code, 200)

                r_job = client.post(
                    "/api/v1/deferred/jobs",
                    json={
                        "job_type": "deep_research",
                        "priority": "research_later",
                        "title": "Solar LoRa Power Budget",
                        "payload": {"topic": "Solar LoRa power budget"},
                    },
                )
                self.assertEqual(r_job.status_code, 200)

                with patch("frogger_backend.app.LLAMA_URL", "http://127.0.0.1:65599"):
                    r_deb = client.post(
                        "/api/v1/debate/think_hard",
                        json={"topic": "Best local quantization for 32GB LPDDR5", "max_rounds": 1},
                    )
                self.assertEqual(r_deb.status_code, 200)

                r_lan = client.get("/api/v1/system/lan")
                self.assertEqual(r_lan.status_code, 200)
                self.assertIn("pin", r_lan.json())
                self.assertIn("urls", r_lan.json())

                r_pair = client.post("/api/v1/system/lan/pair", json={"pin": r_lan.json()["pin"]})
                self.assertEqual(r_pair.status_code, 200)
                self.assertTrue(r_pair.json()["paired"])

                r_tel = client.get("/api/v1/system/telemetry")
                self.assertEqual(r_tel.status_code, 200)
                self.assertIn("computer_access_mode", r_tel.json())
                self.assertIn("hardware", r_tel.json())
                self.assertIn("model_advisor", r_tel.json())

                r_adv = client.get("/api/v1/system/advisor?profile=mobile_12gb")
                self.assertEqual(r_adv.status_code, 200)
                adv_json = r_adv.json()
                self.assertEqual(adv_json["target_profile"]["id"], "mobile_12gb")
                self.assertIn("best_overall", adv_json["recommendations"])

                r_sel = client.post(
                    "/api/v1/system/advisor/select",
                    json={"model_id": "gemma-4-26b-a4b-qat-q4_0-abliterated", "target": "desktop", "profile": "auto"},
                )
                self.assertEqual(r_sel.status_code, 200)
                self.assertEqual(r_sel.json()["active_llm_model"], "gemma-4-26b-a4b-qat-q4_0-abliterated")

                r_ca = client.get("/api/v1/system/computer-access")
                self.assertEqual(r_ca.status_code, 200)
                orig_mode = r_ca.json()["mode"]
                self.assertIn(orig_mode, r_ca.json()["valid_modes"])

                r_ca_set = client.post("/api/v1/system/computer-access", json={"mode": "ask_writes"})
                self.assertEqual(r_ca_set.status_code, 200)
                self.assertEqual(r_ca_set.json()["mode"], "ask_writes")
                client.post("/api/v1/system/computer-access", json={"mode": orig_mode})

                r_tools = client.get("/api/v1/tools/registry")
                self.assertEqual(r_tools.status_code, 200)
                tool_names = {t["name"] for t in r_tools.json()}
                for expected in (
                    "fs_read_file",
                    "fs_list_dir",
                    "fs_search_text",
                    "fs_write_file",
                    "fs_edit_file",
                    "fs_delete_path",
                    "host_shell",
                ):
                    self.assertIn(expected, tool_names)

                # Deferred jobs must NOT be exposed in core-only schemas or auto-queued
                core_schema_names = {s["function"]["name"] for s in tool_registry.openai_schemas("chat", include_deferred=False)}
                self.assertNotIn("queue_deferred_job", core_schema_names)

                import asyncio

                from frogger_backend.orchestrator.tool_registry import ToolContext

                ctx = ToolContext(surface="chat", conv_id="test-sys")
                wm_res = asyncio.run(tool_registry.execute("s1", "wm_read", {"query": "MeshCore"}, ctx))
                self.assertEqual(wm_res.status, "completed")

                auto_defer = asyncio.run(
                    tool_registry.execute(
                        "s2",
                        "queue_deferred_job",
                        {"kind": "research_later", "title": "Auto Defer", "user_requested": False},
                        ctx,
                    )
                )
                self.assertEqual(auto_defer.status, "rejected")

                explicit_defer = asyncio.run(
                    tool_registry.execute(
                        "s3",
                        "queue_deferred_job",
                        {"kind": "research_later", "title": "User Requested Later", "prompt": "Solar mesh study", "user_requested": True},
                        ctx,
                    )
                )
                self.assertEqual(explicit_defer.status, "completed")
                self.assertEqual(explicit_defer.data.get("payload", {}).get("topic"), "Solar mesh study")

                r_nb_draft = client.post("/api/v1/lab/notebook/draft", json={"idea": "sine wave table"})
                self.assertEqual(r_nb_draft.status_code, 200)
                self.assertIn("code", r_nb_draft.json())

                r_job_alias = client.post(
                    "/api/v1/deferred/jobs",
                    json={"job_type": "deep_research", "priority": "research_later", "title": "Explicit Later Study"},
                )
                self.assertEqual(r_job_alias.status_code, 200)
                self.assertEqual(r_job_alias.json()["kind"], "research_later")

                # Standby agent lifecycle: create standby -> appear in metrics -> retain -> dismiss
                r_sb = client.post(
                    "/api/v1/swarm/standby",
                    json={
                        "role": "coder",
                        "name": "Groyper-Dev",
                        "objective": "Standby on Project X",
                        "retention_mode": "project",
                        "project_id": "proj-demo",
                    },
                )
                self.assertEqual(r_sb.status_code, 200)
                sb_id = r_sb.json()["agent"]["id"]
                metrics_sb = client.get("/api/v1/swarm/metrics").json()
                self.assertTrue(any(a["id"] == sb_id for a in metrics_sb.get("standby_agents", [])))

                r_ret = client.post(
                    f"/api/v1/swarm/agents/{sb_id}/retain",
                    json={"retention_mode": "chat", "conv_id": "conv-demo"},
                )
                self.assertEqual(r_ret.status_code, 200)
                self.assertEqual(r_ret.json()["agent"]["retention_mode"], "chat")

                r_dis = client.post(f"/api/v1/swarm/agents/{sb_id}/dismiss")
                self.assertEqual(r_dis.status_code, 200)
                metrics_after = client.get("/api/v1/swarm/metrics").json()
                self.assertFalse(any(a["id"] == sb_id for a in metrics_after.get("standby_agents", [])))

                # Dynamic tool worker spawn & despawn tracking
                from frogger_backend.app import swarm_orchestrator

                async def _check_tool_worker() -> None:
                    async with swarm_orchestrator.track_tool_worker(
                        "deep_research",
                        {"topic": "MeshCore antennas"},
                        surface="chat",
                        conv_id="conv-demo",
                    ) as wid:
                        active_ids = {a["id"]: a for a in swarm_orchestrator.get_metrics()["active_agents"]}
                        self.assertIn(wid, active_ids)
                        self.assertEqual(active_ids[wid]["role"], "researcher")
                        self.assertEqual(active_ids[wid]["activity_phase"], "researching")
                        self.assertEqual(active_ids[wid]["current_tool"], "deep_research")
                    after_ids = {a["id"] for a in swarm_orchestrator.get_metrics()["active_agents"]}
                    self.assertNotIn(wid, after_ids)

                asyncio.run(_check_tool_worker())


if __name__ == "__main__":
    unittest.main()
