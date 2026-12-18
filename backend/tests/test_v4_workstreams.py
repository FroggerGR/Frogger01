"""Unit and integration tests for Frogger 1 V4+ Workstreams A–L."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import tempfile
import unittest
import wave
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from frogger_backend.agent.debate_engine import (
    ReasoningEffort,
    resolve_effort_routing,
    review_worktree_diff_with_confidence,
)
from frogger_backend.agent.sandbox_tools import (
    cad_render,
    create_agent_worktree,
    game_scaffold,
    get_worktree_diff,
    office_export,
    probe_optional_binaries,
    render_motion_explainer,
)
from frogger_backend.api.routes_audio_overview import build_audio_overview_router
from frogger_backend.api.routes_sites import build_sites_router
from frogger_backend.api.routes_v4 import V4RouterDeps, build_v4_router
from frogger_backend.core.config import load_config, reset_config_cache
from frogger_backend.core.events import EventBus
from frogger_backend.core.lan import LanAccessManager, LanGateMiddleware
from frogger_backend.core.store import FroggerStateStore
from frogger_backend.core.system_advisor import analyze_host_models, resolve_preset_recommendations
from frogger_backend.orchestrator.computer_tools import VisualBrowserSession
from frogger_backend.orchestrator.mcp_bridge import McpBridge
from frogger_backend.orchestrator.ota_updater import GitHubAndModelOtaUpdater
from frogger_backend.orchestrator.runners.diffusion import DiffusionRunner
from frogger_backend.orchestrator.skill_loader import SkillRegistry
from frogger_backend.voice.audio_overview import AudioOverviewBuilder
from frogger_backend.voice.call_session import CallVisionGate


def _make_jpeg_b64(color: tuple[int, int, int]) -> str:
    img = Image.new("RGB", (64, 64), color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _make_wav_bytes(duration_sec: float = 0.25, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(rate * duration_sec))
    return buf.getvalue()


class TestWorkstreamACatalogAndAdvisor(unittest.TestCase):
    def test_unrestricted_manifest_and_spark_gating(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            os.environ["FROGGER_DATA_DIR"] = td
            reset_config_cache()
            try:
                cfg = load_config()
                manifest = json.loads(cfg.manifest_path.read_text(encoding="utf-8"))
                models = manifest.get("models", [])
                ids = {str(m.get("id")) for m in models}
                names = " ".join(str(m.get("name", "")).lower() for m in models)

                # Excluded models must never appear
                self.assertNotIn("flux2-dev", ids)
                self.assertNotIn("flux.2 [dev]", names)
                self.assertNotIn("minimax-h3", ids)
                self.assertNotIn("minimax h3", names)

                # Paired atomic bundles & Heretic encoders
                ltx = next(m for m in models if m["id"] == "ltx-2.5-heretic-bundle")
                self.assertTrue(ltx.get("hf_gated"))
                self.assertTrue(ltx.get("paired_assets"))
                self.assertTrue(ltx.get("unrestricted_method"))

                qimg = next(m for m in models if m["id"] == "qwen-image-2.1-heretic")
                self.assertTrue(qimg.get("paired_assets"))
                self.assertTrue(qimg.get("unrestricted_method"))

                updater = GitHubAndModelOtaUpdater(
                    repo_dir=Path(td),
                    manifest_path=cfg.manifest_path,
                    models_dir=cfg.models_dir,
                    event_bus=EventBus(),
                )
                inv = updater.get_inventory()

                # Edge 16GB / mobile profile locks Spark-class RED models
                edge = analyze_host_models(inv, profile="apple_16gb", models_dir=cfg.models_dir)
                by_id_edge = {m["id"]: m for m in edge["scored_models"]}
                self.assertEqual(by_id_edge["qwen35-122b-a10b-aggressive"]["gate_status"], "red")
                self.assertTrue(by_id_edge["qwen35-122b-a10b-aggressive"]["download_locked"])
                self.assertEqual(by_id_edge["qwen3.5-2b-abliterated"]["gate_status"], "green")

                # Spark 128GB profile forces llama_cpp for gpt-oss-120b on cuda_sm121
                spark = analyze_host_models(inv, profile="spark_128gb", models_dir=cfg.models_dir)
                self.assertEqual(spark["target_profile"]["host_tier"], "T4")
                by_id_spark = {m["id"]: m for m in spark["scored_models"]}
                self.assertEqual(
                    by_id_spark["gpt-oss-120b-abliterated"]["effective_runtime_backend"],
                    "llama_cpp",
                )

                preset = resolve_preset_recommendations(inv, spark["target_profile"], "spark_max_creator")
                self.assertTrue(preset.get("models"))
            finally:
                os.environ.pop("FROGGER_DATA_DIR", None)
                reset_config_cache()


class TestWorkstreamGCalledVision(unittest.TestCase):
    def test_frame_delta_gate_and_mmproj_injection(self) -> None:
        gate = CallVisionGate(delta_threshold=6.0, max_age_sec=12.0)
        black = _make_jpeg_b64((10, 10, 10))
        near_black = _make_jpeg_b64((11, 11, 11))
        bright = _make_jpeg_b64((230, 230, 230))

        acc1, _ = gate.ingest_frame(black, source="camera", now=100.0)
        acc2, _ = gate.ingest_frame(near_black, source="camera", now=101.0)
        acc3, _ = gate.ingest_frame(bright, source="screen", now=102.0)
        self.assertTrue(acc1)
        self.assertFalse(acc2)
        self.assertTrue(acc3)

        # No mmproj -> plain transcript only
        plain = gate.build_multimodal_user_content("What is on my screen?", mmproj_enabled=False, now=103.0)
        self.assertEqual(plain, "What is on my screen?")

        # mmproj enabled + fresh frame -> multimodal blocks
        mm = gate.build_multimodal_user_content("What is on my screen?", mmproj_enabled=True, now=103.0)
        self.assertIsInstance(mm, list)
        assert isinstance(mm, list)
        self.assertEqual(mm[1]["type"], "image_url")

        # Expired frame -> plain transcript
        stale = gate.build_multimodal_user_content("Later", mmproj_enabled=True, now=130.0)
        self.assertEqual(stale, "Later")


class TestWorkstreamHAudioOverview(unittest.TestCase):
    def test_audio_overview_generation_and_routes(self) -> None:
        async def _fake_tts(text: str, voice: str, out_path: Path) -> Path:
            out_path.write_bytes(_make_wav_bytes(0.2))
            return out_path

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "overviews"
            builder = AudioOverviewBuilder(
                llama_url="http://127.0.0.1:65599",
                tts_synth_fn=_fake_tts,
                out_dir=out_dir,
            )
            meta = asyncio.run(
                builder.generate(
                    source_text="[1] Frogger 1 uses local SQLite FTS5 and non-verbal frog rituals.",
                    target_minutes=1.0,
                    title="Pond Brief",
                )
            )
            self.assertTrue(meta["overview_id"].startswith("ov-"))
            self.assertGreater(meta["duration_sec"], 0.0)
            self.assertTrue((out_dir / meta["overview_id"] / meta["audio_file"]).is_file())
            self.assertTrue((out_dir / meta["overview_id"] / "manifest.json").is_file())

            mini = FastAPI()
            mini.include_router(build_audio_overview_router(builder, None, EventBus(), out_dir))
            client = TestClient(mini)
            listed = client.get("/api/v1/audio-overview").json()
            self.assertEqual(len(listed), 1)
            audio_resp = client.get(meta["audio_url"])
            self.assertEqual(audio_resp.status_code, 200)
            asyncio.run(builder.shutdown())


class TestWorkstreamISkillRegistryAndMcp(unittest.TestCase):
    def test_skill_registry_lazy_match_and_mcp_events(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            skills_root = Path(td) / "skills"
            sk_dir = skills_root / "pond-audit"
            sk_dir.mkdir(parents=True, exist_ok=True)
            (sk_dir / "SKILL.md").write_text(
                "---\nname: Pond Audit\ndescription: Audit local pond scripts\ntriggers: audit pond, check pond\n---\n\nRun strict checks on pond files.\n",
                encoding="utf-8",
            )
            reg = SkillRegistry(skills_root, include_system_skills=False)
            count = reg.scan()
            self.assertEqual(count, 1)
            idx = reg.list_index()
            self.assertEqual(idx[0]["slug"], "pond-audit")
            self.assertNotIn("body_markdown", idx[0])

            matched = reg.match_for_prompt("Please audit pond scripts cleanly")
            self.assertEqual(len(matched), 1)
            self.assertIn("Run strict checks", matched[0].body_markdown)

            explicit = reg.match_for_prompt("Run /skill:pond-audit now")
            self.assertEqual(len(explicit), 1)

            bus = EventBus()
            bridge = McpBridge(data_dir=Path(td), skill_registry=reg, event_bus=bus)
            ev = asyncio.run(bridge.handle_event("github", {"action": "opened"}))
            self.assertEqual(ev["source"], "github")
            self.assertEqual(ev["status"], "enqueued")


class TestWorkstreamJSitesAndTraversal(unittest.TestCase):
    def test_sites_publish_serve_and_traversal_protection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            app_dir = data_dir / "sandbox" / "apps" / "demo-site"
            app_dir.mkdir(parents=True, exist_ok=True)
            (app_dir / "index.html").write_text("<h1>Hello Frogger Site</h1>", encoding="utf-8")

            mini = FastAPI()
            mini.include_router(build_sites_router(data_dir))
            client = TestClient(mini)

            pub = client.post("/api/v1/sites/demo-site/publish")
            self.assertEqual(pub.status_code, 200)
            self.assertEqual(pub.json()["url"], "/sites/demo-site/")

            page = client.get("/sites/demo-site/")
            self.assertEqual(page.status_code, 200)
            self.assertIn("Hello Frogger Site", page.text)

            # Path traversal & invalid slugs must be rejected cleanly
            self.assertIn(client.post("/api/v1/sites/../etc/publish").status_code, (400, 404))
            self.assertIn(client.get("/sites/demo-site/../../secret.txt").status_code, (400, 403, 404))
            self.assertEqual(client.delete("/api/v1/sites/demo-site").status_code, 200)


class TestWorkstreamLEffortAndDiffReviewer(unittest.TestCase):
    def test_effort_routing_and_confidence_diff_review(self) -> None:
        low = resolve_effort_routing(ReasoningEffort.LOW, "active-m", "fast-m")
        self.assertEqual(low["model"], "fast-m")
        self.assertFalse(low["enable_thinking"])

        deep = resolve_effort_routing(ReasoningEffort.DEEP_THINK, "active-m", "fast-m")
        self.assertEqual(deep["parallel_branches"], 3)
        self.assertTrue(deep["debate_synthesize"])

        async def _fake_llm(_prompt: str) -> str:
            return json.dumps(
                [
                    {
                        "file": "a.py",
                        "line": 12,
                        "severity": "high",
                        "confidence": 88,
                        "title": "SQLi",
                        "description": "Unsanitized query",
                        "fix": "Use params",
                    },
                    {
                        "file": "b.py",
                        "line": 4,
                        "severity": "low",
                        "confidence": 35,
                        "title": "Minor nit",
                        "description": "Style",
                        "fix": "Ignore",
                    },
                ]
            )

        review_res = asyncio.run(
            review_worktree_diff_with_confidence("diff --git a/a.py b/a.py", _fake_llm, min_confidence=65)
        )
        findings = review_res["findings"]
        self.assertTrue(all(int(f["confidence"]) >= 65 for f in findings))
        self.assertTrue(any(f["title"] == "SQLi" for f in findings))


class TestWorkstreamsBCDEV4Integration(unittest.TestCase):
    def test_vpn_gating_browser_takeover_and_studio_fallbacks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            os.environ["FROGGER_DATA_DIR"] = td
            reset_config_cache()
            try:
                cfg = load_config()
                store = FroggerStateStore(db_path=cfg.db_path)
                mgr = LanAccessManager(store=store, config=cfg)
                mgr.configure(lan_enabled=True, require_pin=True)
                mgr.configure_vpn(enabled=False, provider="tailscale", require_pin=True)

                mini = FastAPI()
                mini.add_middleware(LanGateMiddleware, lan_manager=mgr)
                mini.include_router(build_v4_router(V4RouterDeps(data_dir=Path(td), store=store, lan_manager=mgr)))

                # Tailscale peer (100.64.x.x) blocked until vpn continuity is enabled
                ts_client = TestClient(mini, client=("100.64.0.12", 51000))
                self.assertEqual(ts_client.get("/api/v1/system/binaries").status_code, 403)

                mgr.configure_vpn(enabled=True, provider="tailscale", require_pin=True)
                self.assertEqual(ts_client.get("/api/v1/system/binaries").status_code, 401)
                tok = mgr.issue_session_token()
                authed = ts_client.get("/api/v1/system/binaries", headers={"Authorization": f"Bearer {tok}"})
                self.assertEqual(authed.status_code, 200)

                # Browser takeover gate + Studio graceful fallbacks
                sess = VisualBrowserSession(session_id="test", event_bus=EventBus())
                pause_res = asyncio.run(sess.request_human_takeover("2FA required", wait_for_resume=False))
                self.assertEqual(pause_res["status"], "awaiting_human_takeover")
                self.assertFalse(sess._agent_resume_gate.is_set())
                asyncio.run(sess.resume_from_human())
                self.assertTrue(sess._agent_resume_gate.is_set())

                bins = probe_optional_binaries()
                self.assertIn("git", bins)
                game_res = asyncio.run(
                    game_scaffold("pond-dash", "Pond Dash", engine="phaser3", sandbox_dir=Path(td) / "sandbox")
                )
                self.assertTrue((Path(td) / "sandbox" / "apps" / "pond-dash" / "index.html").is_file())
                self.assertEqual(game_res["engine"], "phaser3")

                motion_res = asyncio.run(
                    render_motion_explainer(
                        "pond-explainer",
                        engine="manim",
                        params={"title": "Test", "fps": 60},
                        media_dir=Path(td) / "motion",
                    )
                )
                self.assertIn(motion_res["status"], ("unavailable", "completed", "rendered"))

                cad_res = asyncio.run(cad_render("cube([1,1,1]);", slug="test-cube", out_dir=Path(td) / "cad_out"))
                self.assertIn(cad_res["status"], ("unavailable", "completed", "rendered"))
                off_res = asyncio.run(
                    office_export("report.docx", fmt="docx", content={"title": "Test", "body": "Hello"}, out_dir=Path(td) / "office_out")
                )
                self.assertIn(off_res["status"], ("unavailable", "completed", "exported"))

                runner = DiffusionRunner(
                    sd_binary=Path("sd-cli"),
                    flux_model=Path(td) / "f.bin",
                    flux_vae=Path(td) / "fv.bin",
                    flux_t5=Path(td) / "ft.bin",
                    wan_model=Path(td) / "w.bin",
                    wan_vae=Path(td) / "wv.bin",
                    out_dir=Path(td) / "media",
                )
                audio_res = asyncio.run(runner.generate_audio("calm pond rain", "ace-step-1.5"))
                self.assertEqual(audio_res["status"], "unavailable")

                # Git worktree isolation helper functions exist & validate cleanly
                self.assertTrue(callable(create_agent_worktree))
                self.assertTrue(callable(get_worktree_diff))
                store.close()
            finally:
                os.environ.pop("FROGGER_DATA_DIR", None)
                reset_config_cache()


class TestMountedAppV4Adapters(unittest.TestCase):
    def test_mounted_v4_studio_browser_worktree_and_mcp_routes(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as td:
            from frogger_backend.app import (
                _v4_audio_generator,
                _v4_cad_renderer,
                _v4_diff_reviewer,
                _v4_game_scaffolder,
                _v4_motion_renderer,
                _v4_office_exporter,
                _V4WorktreeAdapter,
                mcp_bridge,
                tool_registry,
                visual_browser_mgr,
            )

            mini = FastAPI()
            store = FroggerStateStore(db_path=Path(td) / "state.db")
            try:
                mini.include_router(
                    build_v4_router(
                        V4RouterDeps(
                            data_dir=Path(td),
                            sandbox_dir=Path(td) / "sandbox",
                            media_dir=Path(td) / "media",
                            store=store,
                            event_bus=EventBus(),
                            mcp_bridge=mcp_bridge,
                            tool_registry=tool_registry,
                            browser_manager=visual_browser_mgr,
                            worktree_manager=_V4WorktreeAdapter(Path(td) / "sandbox", Path(td)),
                            diff_reviewer=_v4_diff_reviewer,
                            cad_renderer=_v4_cad_renderer,
                            game_scaffolder=_v4_game_scaffolder,
                            office_exporter=_v4_office_exporter,
                            motion_renderer=_v4_motion_renderer,
                            audio_generator=_v4_audio_generator,
                        )
                    )
                )
                client = TestClient(mini)
                self.assertEqual(client.get("/api/v1/system/binaries").status_code, 200)
                self.assertEqual(client.get("/api/v1/system/vpn").status_code, 200)

                tk = client.post("/api/v1/browser/default/takeover", json={"reason": "Login check"})
                self.assertEqual(tk.status_code, 200)
                self.assertEqual(tk.json()["status"], "awaiting_human_takeover")
                vnc = client.get("/api/v1/browser/vnc/default")
                self.assertEqual(vnc.status_code, 200)
                res = client.post("/api/v1/browser/default/resume")
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.json()["status"], "resumed")

                cad = client.post("/api/v1/sandbox/cad/render", json={"slug": "test-box", "script": "cube([2,2,2]);"})
                self.assertEqual(cad.status_code, 200)
                self.assertIn(cad.json()["status"], ("unavailable", "completed", "rendered"))

                game = client.post("/api/v1/sandbox/game/scaffold", json={"slug": "v4-game", "engine": "phaser3"})
                self.assertEqual(game.status_code, 200)
                self.assertEqual(game.json()["engine"], "phaser3")

                office = client.post("/api/v1/sandbox/office/export", json={"slug": "v4-doc", "format": "docx", "content": "Hello"})
                self.assertEqual(office.status_code, 200)
                self.assertIn(office.json()["status"], ("unavailable", "completed", "exported"))

                motion = client.post("/api/v1/sandbox/motion/render", json={"slug": "v4-clip", "engine": "manim", "params": {"fps": 60}})
                self.assertEqual(motion.status_code, 200)
                self.assertIn(motion.json()["status"], ("unavailable", "completed", "rendered"))

                audio = client.post("/api/v1/media/audio", json={"mode": "music", "prompt": "pond rain"})
                self.assertEqual(audio.status_code, 200)
                self.assertIn(audio.json()["status"], ("unavailable", "completed", "degraded"))

                with patch("frogger_backend.app.LLAMA_URL", "http://127.0.0.1:65599"):
                    rev = client.post(
                        "/api/v1/sandbox/repos/v4-game/review/default",
                        json={"diff": "diff --git a/x.py b/x.py\n+print(1)\n", "min_confidence": 50},
                    )
                self.assertEqual(rev.status_code, 200)
                self.assertIn("findings", rev.json())

                mcp_missing = client.post("/api/v1/mcp/call", json={"name": "mcp.missing.tool"})
                self.assertEqual(mcp_missing.status_code, 404)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
