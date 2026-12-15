"""Cross-platform configuration, thermal/memory telemetry, OTA mapping, and LAN gating tests."""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from frogger_backend.agent.sandbox_tools import FroggerShellTool
from frogger_backend.core.config import load_config, reset_config_cache
from frogger_backend.core.events import EventBus
from frogger_backend.core.lan import LanAccessManager, LanGateMiddleware, is_loopback_host
from frogger_backend.core.store import FroggerStateStore
from frogger_backend.core.thermal import read_all_thermals, read_system_memory_gb
from frogger_backend.orchestrator.ota_updater import GitHubAndModelOtaUpdater


class TestCrossPlatformConfigAndTelemetry(unittest.TestCase):
    def tearDown(self) -> None:
        os.environ.pop("FROGGER_DATA_DIR", None)
        os.environ.pop("FROGGER_LLAMA_URL", None)
        reset_config_cache()

    def test_load_config_respects_env_and_desktop_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            os.environ["FROGGER_DATA_DIR"] = td
            os.environ["FROGGER_LLAMA_URL"] = "http://127.0.0.1:9090/"
            reset_config_cache()
            cfg = load_config()
            self.assertEqual(cfg.data_dir, Path(td))
            self.assertEqual(cfg.db_path, Path(td) / "frogger_state.db")
            self.assertEqual(cfg.models_dir, Path(td) / "models")
            self.assertEqual(cfg.llama_url, "http://127.0.0.1:9090")
            self.assertTrue(cfg.webapp_dir.is_dir())
            self.assertTrue(cfg.manifest_path.is_file())

    def test_memory_and_thermals_cross_platform(self) -> None:
        total_gb, used_gb, avail_gb = read_system_memory_gb()
        self.assertGreater(total_gb, 0.0)
        self.assertGreaterEqual(used_gb, 0.0)
        self.assertGreaterEqual(avail_gb, 0.0)

        thermals, peak_c = read_all_thermals(thermal_base_dir=Path("/nonexistent/thermal"))
        self.assertIsInstance(thermals, dict)
        self.assertGreater(peak_c, 0.0)

    def test_notebook_kernel_works_on_selector_loop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            os.environ["FROGGER_SANDBOX_DIR"] = td
            try:
                tool = FroggerShellTool()

                async def _run() -> str:
                    out = await tool.run_python_cell("x = 21 * 2\nprint(f'answer={x}')", session_id="t1")
                    await tool.reset_notebook_kernel("t1")
                    return out

                out = asyncio.run(_run())
                self.assertEqual(out, "answer=42")
            finally:
                os.environ.pop("FROGGER_SANDBOX_DIR", None)

    def test_ota_maps_linux_manifest_paths_to_models_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            models_dir = Path(td) / "models"
            manifest = Path(__file__).resolve().parents[1] / "config" / "models_manifest.json"
            updater = GitHubAndModelOtaUpdater(
                repo_dir=Path(__file__).resolve().parents[2],
                manifest_path=manifest,
                event_bus=EventBus(),
                models_dir=models_dir,
            )
            resolved = updater.resolve_model_path("qwen4-35b-a3b")
            if not Path("/data/models").is_dir():
                self.assertEqual(resolved, models_dir / "llm" / "Qwen4-35B-A3B-Q4_K_M.gguf")


class TestLanAccessAndPairing(unittest.TestCase):
    def test_loopback_detection_and_pin_pairing(self) -> None:
        self.assertTrue(is_loopback_host("127.0.0.1"))
        self.assertTrue(is_loopback_host("::1"))
        self.assertTrue(is_loopback_host("::ffff:127.0.0.1"))
        self.assertFalse(is_loopback_host("192.168.1.42"))

        with tempfile.TemporaryDirectory() as td:
            os.environ["FROGGER_DATA_DIR"] = td
            reset_config_cache()
            cfg = load_config()
            store = FroggerStateStore(db_path=cfg.db_path)
            try:
                mgr = LanAccessManager(store=store, config=cfg)
                mgr.configure(lan_enabled=False, require_pin=True)
                allowed, code, _ = mgr.is_request_authorized("192.168.1.50", cookie_token=None, bearer=None)
                self.assertFalse(allowed)
                self.assertEqual(code, 403)

                mgr.configure(lan_enabled=True, require_pin=True)
                allowed, code, _ = mgr.is_request_authorized("192.168.1.50", cookie_token=None, bearer=None)
                self.assertFalse(allowed)
                self.assertEqual(code, 401)

                pin = mgr.get_pin()
                self.assertEqual(len(pin), 6)
                self.assertTrue(mgr.verify_pin(pin))
                tok = mgr.issue_session_token()
                allowed, code, _ = mgr.is_request_authorized("192.168.1.50", cookie_token=tok, bearer=None)
                self.assertTrue(allowed)
                self.assertEqual(code, 200)
            finally:
                store.close()
                os.environ.pop("FROGGER_DATA_DIR", None)
                reset_config_cache()

    def test_lan_gate_middleware_blocks_remote_until_paired(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            os.environ["FROGGER_DATA_DIR"] = td
            reset_config_cache()
            cfg = load_config()
            store = FroggerStateStore(db_path=cfg.db_path)
            try:
                mgr = LanAccessManager(store=store, config=cfg)
                mgr.configure(lan_enabled=False, require_pin=True)

                mini_app = FastAPI()
                mini_app.add_middleware(LanGateMiddleware, lan_manager=mgr)

                @mini_app.get("/api/v1/ping")
                async def ping() -> dict[str, bool]:
                    return {"ok": True}

                remote_client = TestClient(mini_app, client=("192.168.1.77", 50000))
                self.assertEqual(remote_client.get("/api/v1/ping").status_code, 403)

                mgr.configure(lan_enabled=True, require_pin=True)
                self.assertEqual(remote_client.get("/api/v1/ping").status_code, 401)

                tok = mgr.issue_session_token()
                authed = remote_client.get(
                    "/api/v1/ping",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                self.assertEqual(authed.status_code, 200)
                self.assertTrue(authed.json()["ok"])
                mgr.stop_mdns()
            finally:
                store.close()
                os.environ.pop("FROGGER_DATA_DIR", None)
                reset_config_cache()


class TestComputerTools(unittest.IsolatedAsyncioTestCase):
    async def test_full_auto_and_read_only_computer_tools(self) -> None:
        from frogger_backend.agent.sandbox_tools import FroggerShellTool
        from frogger_backend.core.config import load_config, reset_config_cache
        from frogger_backend.core.store import FroggerStateStore
        from frogger_backend.orchestrator.computer_tools import register_computer_tools
        from frogger_backend.orchestrator.tool_registry import ToolContext, UniversalToolRegistry

        with tempfile.TemporaryDirectory() as td:
            os.environ["FROGGER_DATA_DIR"] = td
            reset_config_cache()
            cfg = load_config()
            store = FroggerStateStore(db_path=cfg.db_path)
            try:
                registry = UniversalToolRegistry()
                shell = FroggerShellTool()
                register_computer_tools(registry, store=store, shell_tool=shell)

                ctx = ToolContext(surface="chat", conv_id="conv-test")
                target_file = Path(td) / "demo_note.txt"

                w_res = await registry.execute(
                    "c1",
                    "fs_write_file",
                    {"path": str(target_file), "content": "alpha\nbeta\ngamma\n"},
                    ctx,
                )
                self.assertEqual(w_res.status, "completed")
                self.assertTrue(target_file.exists())

                e_res = await registry.execute(
                    "c2",
                    "fs_edit_file",
                    {"path": str(target_file), "target": "beta", "replacement": "BETA_UPDATED"},
                    ctx,
                )
                self.assertEqual(e_res.status, "completed")

                r_res = await registry.execute("c3", "fs_read_file", {"path": str(target_file)}, ctx)
                self.assertEqual(r_res.status, "completed")
                self.assertIn("BETA_UPDATED", r_res.llm_content)

                s_res = await registry.execute(
                    "c4",
                    "fs_search_text",
                    {"query": "BETA_UPDATED", "root_dir": td},
                    ctx,
                )
                self.assertEqual(s_res.status, "completed")
                self.assertIn("demo_note.txt", s_res.llm_content)

                l_res = await registry.execute("c5", "fs_list_dir", {"path": td}, ctx)
                self.assertEqual(l_res.status, "completed")
                self.assertIn("demo_note.txt", l_res.llm_content)

                sh_res = await registry.execute("c6", "host_shell", {"command": "echo frogger_ok", "cwd": td}, ctx)
                self.assertEqual(sh_res.status, "completed")
                self.assertIn("frogger_ok", sh_res.llm_content)

                # Switch to read_only -> writes & shell blocked, reads still work
                store.set_setting("computer_access_mode", "read_only")
                blocked_w = await registry.execute(
                    "c7",
                    "fs_write_file",
                    {"path": str(target_file), "content": "overwrite"},
                    ctx,
                )
                self.assertEqual(blocked_w.status, "rejected")

                blocked_sh = await registry.execute("c8", "host_shell", {"command": "echo nope", "cwd": td}, ctx)
                self.assertEqual(blocked_sh.status, "rejected")

                still_r = await registry.execute("c9", "fs_read_file", {"path": str(target_file)}, ctx)
                self.assertEqual(still_r.status, "completed")

                # Switch back to full_auto and test delete
                store.set_setting("computer_access_mode", "full_auto")
                d_res = await registry.execute("c10", "fs_delete_path", {"path": str(target_file)}, ctx)
                self.assertEqual(d_res.status, "completed")
                self.assertFalse(target_file.exists())
            finally:
                store.close()
                os.environ.pop("FROGGER_DATA_DIR", None)
                reset_config_cache()


class TestSystemAdvisorAndModels(unittest.IsolatedAsyncioTestCase):
    async def test_desktop_and_mobile_model_recommendations(self) -> None:
        from frogger_backend.core.config import load_config, reset_config_cache
        from frogger_backend.core.system_advisor import analyze_host_models
        from frogger_backend.orchestrator.ota_updater import EventBus, GitHubAndModelOtaUpdater

        with tempfile.TemporaryDirectory() as td:
            os.environ["FROGGER_DATA_DIR"] = td
            reset_config_cache()
            try:
                cfg = load_config()
                updater = GitHubAndModelOtaUpdater(
                    repo_dir=Path(td),
                    manifest_path=cfg.manifest_path,
                    models_dir=cfg.models_dir,
                    event_bus=EventBus(),
                )
                inv = updater.get_inventory()
                ids = {m["id"] for m in inv}
                for expected_id in (
                    "gemma-4-26b-a4b-qat-q4_0-abliterated",
                    "qwen3.6-35b-a3b-abliterated-mtp",
                    "qwen4-35b-a3b-unbound-q3km",
                    "qwen4-35b-a3b",
                    "qwen3.5-4b-abliterated",
                    "gemma-4-e4b-qat-q4_0-abliterated",
                    "gemma-4-e2b-qat-q4_0-abliterated",
                    "qwen3.5-2b-abliterated",
                ):
                    self.assertIn(expected_id, ids)

                # Desktop 12GB VRAM + 32GB RAM profile
                desktop = analyze_host_models(inv, profile="desktop_12gb_32gb", models_dir=cfg.models_dir)
                self.assertFalse(desktop["target_profile"]["is_mobile"])
                d_recs = desktop["recommendations"]
                self.assertEqual(d_recs["best_overall"]["id"], "gemma-4-26b-a4b-qat-q4_0-abliterated")
                self.assertEqual(d_recs["best_coding"]["id"], "qwen3.6-35b-a3b-abliterated-mtp")
                self.assertEqual(d_recs["mobile_smartest"]["id"], "qwen3.5-4b-abliterated")
                self.assertIn(d_recs["mobile_voice"]["id"], ("gemma-4-e4b-qat-q4_0-abliterated", "gemma-4-e2b-qat-q4_0-abliterated"))

                by_id_desktop = {m["id"]: m for m in desktop["scored_models"]}
                self.assertIn("-ot per_layer_token_embd=CPU", by_id_desktop["qwen4-35b-a3b-unbound-q3km"]["recommended_cli"])
                self.assertEqual(by_id_desktop["qwen4-35b-a3b"]["fit_tier"], "too_large")

                # 12GB Samsung Phone profile (~7.5GB usable after OS reserve)
                mobile12 = analyze_host_models(inv, profile="mobile_12gb", models_dir=cfg.models_dir)
                self.assertTrue(mobile12["target_profile"]["is_mobile"])
                m_recs = mobile12["recommendations"]
                self.assertEqual(m_recs["best_overall"]["id"], "qwen3.5-4b-abliterated")
                self.assertEqual(m_recs["best_coding"]["id"], "qwen3.5-4b-abliterated")
                self.assertIn(m_recs["best_voice"]["id"], ("gemma-4-e4b-qat-q4_0-abliterated", "gemma-4-e2b-qat-q4_0-abliterated"))
                by_id_m12 = {m["id"]: m for m in mobile12["scored_models"]}
                self.assertEqual(by_id_m12["gemma-4-26b-a4b-qat-q4_0-abliterated"]["fit_tier"], "too_large")
                self.assertEqual(by_id_m12["qwen3.5-4b-abliterated"]["fit_tier"], "optimal")

                # 8GB Edge Phone profile (~3.4GB usable) -> Qwen3.5-2B optimal, E2B/Qwen3.5-4B tight, E4B too_large
                mobile8 = analyze_host_models(inv, profile="mobile_8gb", models_dir=cfg.models_dir)
                by_id_m8 = {m["id"]: m for m in mobile8["scored_models"]}
                self.assertEqual(by_id_m8["qwen3.5-2b-abliterated"]["fit_tier"], "optimal")
                self.assertEqual(by_id_m8["gemma-4-e2b-qat-q4_0-abliterated"]["fit_tier"], "tight")
                self.assertEqual(by_id_m8["gemma-4-e4b-qat-q4_0-abliterated"]["fit_tier"], "too_large")

                # Repo catalog entries must not corrupt local .gguf files if download_model is invoked
                qwen35 = next(m for m in inv if m["id"] == "qwen3.5-4b-abliterated")
                with self.assertRaises(ValueError):
                    await updater.download_model(qwen35)

                # Host-aware auto-download selects the single best-fit LLM + lightweight voice models,
                # leaving other LLMs and heavy image/video models as optional manual downloads.
                auto_picks = updater.select_auto_download_models()
                auto_ids = {m["id"] for m in auto_picks}
                auto_llms = [m for m in auto_picks if m.get("role") == "llm"]
                self.assertLessEqual(len(auto_llms), 1)
                self.assertNotIn("flux2-klein-4b", auto_ids)
                self.assertNotIn("wan22-a14b-high", auto_ids)
                self.assertNotIn("wan22-a14b-low", auto_ids)
            finally:
                os.environ.pop("FROGGER_DATA_DIR", None)
                reset_config_cache()


if __name__ == "__main__":
    unittest.main()
