"""Tests for Frogger 1 Mago Studio (Low-VRAM ComfyUI, SQLite Focus-Lock & CPU Animatic Fallback)."""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from frogger_backend.agent.mago_studio import (
    LOW_VRAM_PROFILES,
    WORKFLOW_PRESETS,
    MagoProjectStore,
    MagoStudioService,
    compile_comfy_workflow,
    detect_low_vram_profile,
)
from frogger_backend.api.routes_mago import MagoRouterDeps, build_mago_router
from frogger_backend.core.events import EventBus
from frogger_backend.voice.audio_overview import resolve_ffmpeg_exe


def _make_test_app(
    tmp_path: Path,
    *,
    llm_call: Any = None,
) -> tuple[FastAPI, MagoProjectStore, MagoStudioService, EventBus]:
    store = MagoProjectStore(data_dir=tmp_path)
    bus = EventBus()
    service = MagoStudioService(store, data_dir=tmp_path, event_bus=bus)
    app = FastAPI()
    app.include_router(
        build_mago_router(
            MagoRouterDeps(
                service=service,
                store=store,
                event_bus=bus,
                media_root=service.media_root,
                llm_call=llm_call,
            )
        )
    )
    return app, store, service, bus


def test_low_vram_profile_detection_and_compilation(tmp_path: Path) -> None:
    """Verify hardware tier detection and non-mutating ComfyUI Low-VRAM compilation."""
    p_cpu = detect_low_vram_profile(vram_gb=0.0, ram_gb=8.0)
    assert p_cpu.name == "cpu_story_lite"
    assert p_cpu.resolution == "480x270"
    assert p_cpu.upscale_resolution == "1280x720"

    p_4g = detect_low_vram_profile(vram_gb=4.0, ram_gb=16.0)
    assert p_4g.name == "ultra_low_4gb"
    assert p_4g.gguf_quant == "Q3_K_S"
    assert p_4g.blocks_to_swap == 32
    assert p_4g.virtual_vram_gb == 6.0
    assert p_4g.teacache_thresh == 0.42
    assert p_4g.lightx2v_steps == 4
    assert p_4g.tiled_vae_size == 256
    assert p_4g.inter_shot_purge is True
    assert p_4g.cli_flags == ["--novram", "--cpu-vae", "--async-offload", "--cache-lru", "1"]

    p_8g = detect_low_vram_profile(vram_gb=8.0, ram_gb=32.0)
    assert p_8g.name == "low_8gb"
    assert p_8g.blocks_to_swap == 20
    assert "--lowvram" in p_8g.cli_flags

    p_12g = detect_low_vram_profile(vram_gb=12.0, ram_gb=32.0)
    assert p_12g.name == "mid_12gb"
    assert p_12g.blocks_to_swap == 10

    p_spark = detect_low_vram_profile(vram_gb=122.0, ram_gb=128.0)
    assert p_spark.name == "spark_high"
    assert p_spark.blocks_to_swap == 0
    assert "--highvram" in p_spark.cli_flags

    preset_snapshot = copy.deepcopy(WORKFLOW_PRESETS["wan22_lowvram_series"])
    prev_png = tmp_path / "prev_last.png"
    prev_png.write_bytes(b"png")

    compiled = compile_comfy_workflow(
        WORKFLOW_PRESETS["wan22_lowvram_series"],
        {
            "id": "shot_1",
            "prompt": "Rainy neon alley in Neo-Tokyo",
            "negative_prompt": "blurry",
            "seed": 777,
            "duration_sec": 2.0,
        },
        p_4g.to_dict(),
        prev_frame_path=prev_png,
    )

    # Preset defaults must remain untouched
    assert WORKFLOW_PRESETS["wan22_lowvram_series"] == preset_snapshot
    assert compiled["1"]["inputs"]["quant"] == "Q3_K_S"
    assert "Q3_K_S" in compiled["1"]["inputs"]["unet_name"]
    assert compiled["2"]["inputs"]["virtual_vram_gb"] == 6.0
    assert compiled["3"]["inputs"]["blocks_to_swap"] == 32
    assert compiled["3"]["inputs"]["offload_txt_emb"] is True
    assert compiled["3"]["inputs"]["offload_img_emb"] is True
    assert compiled["4"]["inputs"]["rel_l1_thresh"] == 0.42
    assert compiled["7"]["inputs"]["text"] == "Rainy neon alley in Neo-Tokyo"
    assert compiled["8"]["inputs"]["text"] == "blurry"
    assert compiled["9"]["inputs"]["width"] == 640
    assert compiled["9"]["inputs"]["height"] == 352  # 360 aligned to multiple of 16
    assert compiled["10"]["inputs"]["image"] == str(prev_png)
    assert compiled["11"]["inputs"]["seed"] == 777
    assert compiled["11"]["inputs"]["steps"] == 4
    assert compiled["13"]["inputs"]["tile_size"] == 256
    assert compiled["_compile_info"]["inter_shot_purge"] is True
    assert compiled["_compile_info"]["cli_flags"] == LOW_VRAM_PROFILES["ultra_low_4gb"].cli_flags


def test_sqlite_store_dirty_focus_lock_and_cascade(tmp_path: Path) -> None:
    """Verify SQLite persistence, dirty/mark_saved focus-lock transitions, and cascade delete."""
    store = MagoProjectStore(data_dir=tmp_path)
    try:
        proj = store.create_project(title="Chronicles of Neon", premise="A cyber detective tracks a ghost AI.")
        pid = proj["id"]
        assert proj["dirty"] is True
        assert proj["saved_at"] is None

        saved = store.mark_saved(pid)
        assert saved is not None
        assert saved["dirty"] is False
        assert saved["saved_at"] is not None

        # Adding a character flips dirty=True again
        char = store.add_character(pid, name="Kira", role="lead", appearance="silver coat")
        assert char["name"] == "Kira"
        after_char = store.get_project(pid)
        assert after_char is not None and after_char["dirty"] is True

        store.mark_saved(pid)
        shot = store.add_shot(pid, prompt="Wide shot of rainy rooftop", seed=99)
        assert shot["shot_number"] == 1
        after_shot = store.get_project(pid)
        assert after_shot is not None and after_shot["dirty"] is True

        store.mark_saved(pid)
        store.update_project(pid, visual_style="cyberpunk")
        after_upd = store.get_project(pid)
        assert after_upd is not None and after_upd["dirty"] is True

        bundle = store.get_project_bundle(pid)
        assert bundle is not None
        assert len(bundle["characters"]) == 1
        assert len(bundle["shots"]) == 1

        assert store.delete_project(pid) is True
        assert store.get_project(pid) is None
        assert store.get_shot(pid, shot["id"]) is None
    finally:
        store.close()


def test_api_status_presets_forking_and_path_traversal(tmp_path: Path) -> None:
    """Test FastAPI endpoints for status, presets, workflow forking, and media path traversal."""
    app, store, service, _ = _make_test_app(tmp_path)
    try:
        with TestClient(app) as client:
            st = client.get("/api/v1/mago/status")
            assert st.status_code == 200
            st_json = st.json()
            assert st_json["license"] == "AGPL-3.0"
            assert "detected_profile" in st_json

            pr = client.get("/api/v1/mago/presets")
            assert pr.status_code == 200
            pr_json = pr.json()
            assert set(pr_json["workflow_presets"].keys()) == {
                "wan22_lowvram_series",
                "ltx25_heretic_av",
                "mago_transform_restyle",
                "cpu_story_lite",
            }

            created = client.post(
                "/api/v1/mago/projects",
                json={"title": "Fork Test Movie", "format_kind": "movie", "vram_profile": "low_8gb"},
            )
            assert created.status_code == 200
            pid = created.json()["project"]["id"]
            assert created.json()["project"]["dirty"] is True

            # Fork workflow with custom TeaCache threshold
            custom_wf = copy.deepcopy(WORKFLOW_PRESETS["wan22_lowvram_series"])
            custom_wf["4"]["inputs"]["rel_l1_thresh"] = 0.55
            forked = client.post(
                f"/api/v1/mago/projects/{pid}/workflows/fork",
                json={"fork_name": "turbo_fork", "workflow": custom_wf},
            )
            assert forked.status_code == 200
            assert forked.json()["fork_name"] == "turbo_fork"

            # Compile against forked workflow
            comp = client.post(
                f"/api/v1/mago/projects/{pid}/compile-workflow",
                json={
                    "workflow_preset": "turbo_fork",
                    "shot": {"id": "s_preview", "prompt": "Hero enters", "seed": 123},
                    "opt_overrides": {"blocks_to_swap": 24},
                },
            )
            assert comp.status_code == 200
            c_wf = comp.json()["compiled_workflow"]
            assert c_wf["3"]["inputs"]["blocks_to_swap"] == 24
            assert c_wf["4"]["inputs"]["rel_l1_thresh"] == 0.40  # overridden by low_8gb profile
            # Compile against inline edited workflow JSON
            inline_wf = copy.deepcopy(WORKFLOW_PRESETS["ltx25_heretic_av"])
            inline_wf["2"]["inputs"]["max_skip_steps"] = 5
            comp_inline = client.post(
                f"/api/v1/mago/projects/{pid}/compile-workflow",
                json={
                    "workflow_preset": "ltx25_heretic_av",
                    "workflow": inline_wf,
                    "shot": {"id": "s_inline", "prompt": "Inline test", "seed": 55},
                    "prev_frame_path": str(tmp_path / "prev_ltx.png"),
                },
            )
            assert comp_inline.status_code == 200
            c_inline = comp_inline.json()["compiled_workflow"]
            assert c_inline["2"]["inputs"]["max_skip_steps"] == 5
            assert c_inline["9"]["inputs"]["continuity_reference_image"] == ["8", 0]

            # Verify saving clears dirty flag
            saved = client.post(f"/api/v1/mago/projects/{pid}/save")
            assert saved.status_code == 200
            assert saved.json()["project"]["dirty"] is False

            # Path traversal checks on /mago/media
            pdir = service.project_media_dir(pid)
            sample_file = pdir / "frame_ok.png"
            sample_file.write_bytes(b"PNGDATA")

            assert client.get(f"/api/v1/mago/media/{pid}/..%2Fsecret.txt").status_code in (400, 403, 404)
            assert client.get(f"/api/v1/mago/media/{pid}/sub%5Cfile.png").status_code in (400, 403, 404)
            assert client.get("/api/v1/mago/media/bad..id/frame_ok.png").status_code in (400, 403, 404)
            assert client.get(f"/api/v1/mago/media/{pid}/missing.mp4").status_code == 404
            ok_resp = client.get(f"/api/v1/mago/media/{pid}/frame_ok.png")
            assert ok_resp.status_code == 200
            assert ok_resp.content == b"PNGDATA"
    finally:
        store.close()


def test_director_swarm_fallback_and_llm_json(tmp_path: Path) -> None:
    """Verify Director Swarm handles both offline/malformed fallback and valid LLM JSON."""
    store = MagoProjectStore(data_dir=tmp_path)
    service = MagoStudioService(store, data_dir=tmp_path)
    try:
        proj = store.create_project(title="Orbital Dawn", format_kind="series")
        pid = proj["id"]

        # Malformed LLM output triggers deterministic fallback
        res_fb = asyncio.run(
            service.director_swarm_breakdown(
                pid,
                premise="An engineer repairs a solar array before an eclipse.",
                episode_count=1,
                scenes_per_episode=2,
                shots_per_scene=2,
                llm_call=lambda _prompt: "not valid json at all",
            )
        )
        assert res_fb["used_fallback"] is True
        assert res_fb["characters_created"] >= 2
        assert res_fb["episodes_created"] == 1
        assert res_fb["shots_created"] == 4

        shots = res_fb["project"]["shots"]
        assert shots[0]["continuity_from_shot_id"] == ""
        assert shots[1]["continuity_from_shot_id"] == shots[0]["id"]
        assert shots[2]["continuity_from_shot_id"] == shots[1]["id"]

        # Valid JSON LLM output populates custom cast & continuity shots
        async def valid_llm(_prompt: str) -> str:
            return """```json
            {
              "characters": [{"name": "Commander Sol", "role": "lead", "appearance": "white EVA suit"}],
              "episodes": [{
                "episode_number": 1,
                "title": "Eclipse Window",
                "synopsis": "Race against totality.",
                "scenes": [{
                  "scene_number": 1,
                  "shots": [
                    {"title": "Tether Walk", "prompt": "Astronaut floats along truss", "camera_motion": "slow_push_in", "duration_sec": 1.0},
                    {"title": "Mirror Flash", "prompt": "Sunlight glints off visor", "camera_motion": "dolly_out", "duration_sec": 1.0}
                  ]
                }]
              }]
            }
            ```"""

        res_llm = asyncio.run(
            service.director_swarm_breakdown(
                pid,
                premise="Solar eclipse repair",
                llm_call=valid_llm,
            )
        )
        assert res_llm["used_fallback"] is False
        assert res_llm["characters_created"] == 1
        assert res_llm["shots_created"] == 2
        assert res_llm["project"]["characters"][0]["name"] == "Commander Sol"
        assert res_llm["project"]["shots"][1]["continuity_from_shot_id"] == res_llm["project"]["shots"][0]["id"]
    finally:
        store.close()


def test_end_to_end_two_shot_cpu_render_and_transform(tmp_path: Path) -> None:
    """End-to-end 2-shot storyboard render, continuity handoff, master_cut.mp4 & clip transform."""
    app, store, service, bus = _make_test_app(tmp_path)
    try:
        with TestClient(app) as client:
            created = client.post(
                "/api/v1/mago/projects",
                json={
                    "title": "Mini Sci-Fi Pilot",
                    "format_kind": "series",
                    "premise": "A scout crosses a bioluminescent canyon.",
                    "visual_style": "cinematic noir",
                    "fps": 10,
                    "vram_profile": "cpu_story_lite",
                },
            )
            assert created.status_code == 200
            pid = created.json()["project"]["id"]

            sw = client.post(
                f"/api/v1/mago/projects/{pid}/director-swarm",
                json={"episode_count": 1, "scenes_per_episode": 1, "shots_per_scene": 2},
            )
            assert sw.status_code == 200
            shots = sw.json()["project"]["shots"]
            assert len(shots) == 2

            render_resp = client.post(
                f"/api/v1/mago/projects/{pid}/render",
                json={
                    "render_mode": "cpu_story_lite",
                    "opt_overrides": {"width": 320, "height": 180, "cpu_fps": 8, "duration_sec": 0.9},
                },
            )
            assert render_resp.status_code == 200
            rdata = render_resp.json()
            assert rdata["engine"] == "cpu_story_lite"
            assert rdata["clip_count"] == 2
            assert len(rdata["rendered_shots"]) == 2

            sh1, sh2 = rdata["rendered_shots"][0], rdata["rendered_shots"][1]
            assert Path(sh1["last_frame_path"]).is_file()
            assert Path(sh2["last_frame_path"]).is_file()
            # Shot 2 must receive Shot 1's last_frame.png for continuity
            assert sh2["continuity_used"] == sh1["last_frame_path"]

            ffmpeg_exe = resolve_ffmpeg_exe()
            if ffmpeg_exe:
                assert sh1["clip_filename"].endswith(".mp4")
                assert Path(sh1["clip_path"]).stat().st_size > 0
                master_path = Path(rdata["master_cut_path"])
                assert master_path.name == "master_cut.mp4"
                assert master_path.is_file() and master_path.stat().st_size > 0

                # Media endpoint serves master_cut.mp4 cleanly
                media_resp = client.get(rdata["master_cut_url"])
                assert media_resp.status_code == 200
                assert len(media_resp.content) == master_path.stat().st_size

                # Transform clip frame-range V2V restyle fallback
                xfm = client.post(
                    f"/api/v1/mago/projects/{pid}/transform",
                    json={
                        "shot_id": sh1["shot_id"],
                        "prompt": "cyberpunk neon relight",
                        "start_frame": 0,
                        "end_frame": 6,
                        "strength": 0.7,
                        "mode": "restyle",
                    },
                )
                assert xfm.status_code == 200
                xfm_data = xfm.json()
                assert Path(xfm_data["output_clip_path"]).is_file()
                assert Path(xfm_data["output_clip_path"]).stat().st_size > 0

            # Verify EventBus received mago_progress events
            mago_events = [e for e in bus.recent_events if e["type"] == "mago_progress"]
            assert any(e["data"].get("stage") == "render_complete" for e in mago_events)
    finally:
        store.close()


def test_comfyui_inter_shot_purge_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify ComfyUI render path invokes inter-shot `/free` VRAM purge between shots."""
    store = MagoProjectStore(data_dir=tmp_path)
    service = MagoStudioService(store, data_dir=tmp_path)
    try:
        proj = store.create_project(title="Comfy Purge Test", vram_profile="ultra_low_4gb")
        pid = proj["id"]
        s1 = store.add_shot(pid, prompt="Shot one", duration_sec=1.0, seed=11)
        s2 = store.add_shot(pid, prompt="Shot two", duration_sec=1.0, seed=22, continuity_from_shot_id=s1["id"])

        free_calls: list[str] = []
        compiled_prompts: list[dict[str, Any]] = []

        async def fake_probe(url: str | None = None) -> dict[str, Any]:
            return {"connected": True, "comfy_url": url or "http://127.0.0.1:8188", "vram_gb": 4.0, "device_name": "MockGPU", "error": ""}

        async def fake_execute(*, comfy_url: str, compiled_wf: dict[str, Any], shot_id: str, out_dir: Path, prev_frame_path: Path | None = None) -> tuple[Path, Path]:
            compiled_prompts.append(compiled_wf)
            clip = out_dir / f"{shot_id}.mp4"
            last = out_dir / f"{shot_id}_last_frame.png"
            clip.write_bytes(b"MP4MOCK")
            last.write_bytes(b"PNGMOCK")
            return clip, last

        async def fake_free(url: str) -> bool:
            free_calls.append(url)
            return True

        monkeypatch.setattr(service, "probe_comfyui", fake_probe)
        monkeypatch.setattr(service, "_execute_comfy_shot", fake_execute)
        monkeypatch.setattr(service, "_free_comfy_vram", fake_free)

        res = asyncio.run(service.render_project(pid, render_mode="comfyui"))
        assert res["engine"] == "comfyui"
        assert res["inter_shot_purges"] == 2
        assert len(free_calls) == 2
        assert len(compiled_prompts) == 2
        assert compiled_prompts[0]["3"]["inputs"]["blocks_to_swap"] == 32
        assert compiled_prompts[1]["10"]["inputs"]["image"].endswith(f"{s1['id']}_last_frame.png")
        assert s2["id"] == res["rendered_shots"][1]["shot_id"]

        # Partial re-render of shot 2 alone must resolve continuity from shot 1's stored last_frame_path
        res_s2_only = asyncio.run(service.render_project(pid, render_mode="comfyui", shot_ids=[s2["id"]]))
        assert res_s2_only["rendered_shots"][0]["continuity_used"].endswith(f"{s1['id']}_last_frame.png")
    finally:
        store.close()
