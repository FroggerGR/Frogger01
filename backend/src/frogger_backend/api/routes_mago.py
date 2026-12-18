"""FastAPI router for Frogger 1 Mago Studio (AGPL-3.0 derivative of MagoStudio)."""

from __future__ import annotations

import mimetypes
import re
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from frogger_backend.agent.mago_studio import (
    DEFAULT_COMFY_URL,
    DEFAULT_NEGATIVE_PROMPT,
    LOW_VRAM_PROFILES,
    WORKFLOW_PRESETS,
    MagoProjectStore,
    MagoStudioService,
    compile_comfy_workflow,
    detect_low_vram_profile,
    get_low_vram_profile,
)
from frogger_backend.core.events import EventBus
from frogger_backend.core.system_advisor import detect_host_hardware
from frogger_backend.voice.audio_overview import resolve_ffmpeg_exe

_SAFE_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def _validate_project_id(project_id: str) -> str:
    clean = (project_id or "").strip()
    if not clean or not _SAFE_PROJECT_ID_RE.match(clean):
        raise HTTPException(status_code=400, detail="Invalid project_id")
    return clean


def _validate_media_filename(filename: str) -> str:
    clean = (filename or "").strip()
    if (
        not clean
        or ".." in clean
        or "/" in clean
        or "\\" in clean
        or not _SAFE_FILENAME_RE.match(clean)
    ):
        raise HTTPException(status_code=400, detail="Invalid media filename")
    return clean


@dataclass
class MagoRouterDeps:
    """Dependencies injected into `build_mago_router`."""

    service: MagoStudioService
    store: MagoProjectStore
    event_bus: EventBus | None = None
    media_root: Path | None = None
    llm_call: Callable[[str], str | Awaitable[str]] | None = None


class ComfyProbeRequest(BaseModel):
    comfy_url: str = DEFAULT_COMFY_URL


class MagoProjectCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    format_kind: str = "series"
    premise: str = ""
    visual_style: str = "cinematic noir"
    aspect_ratio: str = "16:9"
    fps: int = Field(default=24, ge=1, le=60)
    vram_profile: str = "auto"
    workflow_preset: str = "wan22_lowvram_series"
    comfy_url: str = DEFAULT_COMFY_URL
    workflow_overrides: dict[str, Any] = Field(default_factory=dict)


class MagoProjectUpdateRequest(BaseModel):
    title: str | None = None
    format_kind: str | None = None
    premise: str | None = None
    visual_style: str | None = None
    aspect_ratio: str | None = None
    fps: int | None = Field(default=None, ge=1, le=60)
    vram_profile: str | None = None
    workflow_preset: str | None = None
    comfy_url: str | None = None
    workflow_overrides: dict[str, Any] | None = None


class MagoCharacterCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    role: str = "lead"
    appearance: str = ""
    voice_id: str = ""
    seed: int = 101
    reference_image: str = ""


class MagoShotCreateRequest(BaseModel):
    prompt: str = Field(min_length=1)
    episode_id: str | None = None
    scene_number: int = Field(default=1, ge=1)
    shot_number: int | None = Field(default=None, ge=1)
    title: str = ""
    negative_prompt: str = DEFAULT_NEGATIVE_PROMPT
    dialogue: str = ""
    camera_motion: str = "slow_push_in"
    duration_sec: float = Field(default=2.0, ge=0.5, le=30.0)
    seed: int = 42
    character_ids: list[str] = Field(default_factory=list)
    workflow_preset: str = ""
    continuity_from_shot_id: str = ""


class MagoShotUpdateRequest(BaseModel):
    title: str | None = None
    prompt: str | None = None
    negative_prompt: str | None = None
    dialogue: str | None = None
    camera_motion: str | None = None
    duration_sec: float | None = Field(default=None, ge=0.5, le=30.0)
    seed: int | None = None
    workflow_preset: str | None = None
    continuity_from_shot_id: str | None = None


class DirectorSwarmRequest(BaseModel):
    premise: str = ""
    format_kind: str | None = None
    episode_count: int = Field(default=1, ge=1, le=12)
    scenes_per_episode: int = Field(default=2, ge=1, le=8)
    shots_per_scene: int = Field(default=2, ge=1, le=8)
    replace_existing: bool = True


class WorkflowForkRequest(BaseModel):
    fork_name: str = Field(min_length=1, max_length=80)
    base_preset: str = "wan22_lowvram_series"
    workflow: dict[str, Any] | None = None


class CompileWorkflowRequest(BaseModel):
    workflow_preset: str = ""
    workflow: dict[str, Any] | None = None
    shot_id: str | None = None
    shot: dict[str, Any] | None = None
    opt_overrides: dict[str, Any] = Field(default_factory=dict)
    prev_frame_path: str | None = None


class RenderProjectRequest(BaseModel):
    render_mode: str = "auto"
    opt_overrides: dict[str, Any] = Field(default_factory=dict)
    shot_ids: list[str] | None = None


class TransformClipRequest(BaseModel):
    shot_id: str = Field(min_length=1)
    prompt: str = Field(min_length=1)
    start_frame: int = Field(default=0, ge=0)
    end_frame: int = Field(default=48, ge=1)
    strength: float = Field(default=0.65, ge=0.05, le=1.0)
    mode: str = "restyle"


def build_mago_router(deps: MagoRouterDeps) -> APIRouter:
    """Create the FastAPI APIRouter for Frogger 1 Mago Studio."""
    router = APIRouter(prefix="/api/v1", tags=["mago-studio"])
    store = deps.store
    service = deps.service
    media_root = Path(deps.media_root) if deps.media_root is not None else service.media_root

    @router.get("/mago/status")
    async def mago_status(
        probe: bool = Query(default=False),
        comfy_url: str = Query(default=""),
    ) -> dict[str, Any]:
        hw = detect_host_hardware()
        detected = detect_low_vram_profile(
            vram_gb=float(hw.get("vram_gb") or 0.0),
            ram_gb=float(hw.get("ram_total_gb") or 8.0),
        )
        ffmpeg_exe = resolve_ffmpeg_exe()
        comfy_probe: dict[str, Any] | None = None
        if probe:
            comfy_probe = await service.probe_comfyui(comfy_url or service.default_comfy_url)

        return {
            "studio": "frogger_mago_studio",
            "license": "AGPL-3.0",
            "upstream": "MagoStudio/MagoStudio",
            "detected_profile": detected.to_dict(),
            "hardware": {
                "gpu_name": hw.get("gpu_name", "CPU"),
                "vram_gb": float(hw.get("vram_gb") or 0.0),
                "ram_total_gb": float(hw.get("ram_total_gb") or 0.0),
                "backend": hw.get("backend", "cpu"),
            },
            "ffmpeg_available": bool(ffmpeg_exe),
            "ffmpeg_path": ffmpeg_exe or "",
            "default_comfy_url": service.default_comfy_url,
            "comfy_probe": comfy_probe,
            "projects_count": len(store.list_projects()),
        }

    @router.get("/mago/presets")
    async def mago_presets() -> dict[str, Any]:
        return {
            "vram_profiles": {k: v.to_dict() for k, v in LOW_VRAM_PROFILES.items()},
            "workflow_presets": WORKFLOW_PRESETS,
        }

    @router.post("/mago/comfy/probe")
    async def mago_probe_comfy(body: ComfyProbeRequest) -> dict[str, Any]:
        return await service.probe_comfyui(body.comfy_url)

    @router.get("/mago/projects")
    async def list_mago_projects() -> dict[str, Any]:
        projects = store.list_projects()
        return {"projects": projects, "count": len(projects)}

    @router.post("/mago/projects")
    async def create_mago_project(body: MagoProjectCreateRequest) -> dict[str, Any]:
        try:
            proj = store.create_project(
                title=body.title,
                format_kind=body.format_kind,
                premise=body.premise,
                visual_style=body.visual_style,
                aspect_ratio=body.aspect_ratio,
                fps=body.fps,
                vram_profile=body.vram_profile,
                workflow_preset=body.workflow_preset,
                comfy_url=body.comfy_url,
                workflow_overrides=body.workflow_overrides,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        bundle = store.get_project_bundle(proj["id"])
        return {"project": bundle}

    @router.get("/mago/projects/{project_id}")
    async def get_mago_project(project_id: str) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        bundle = store.get_project_bundle(pid)
        if bundle is None:
            raise HTTPException(status_code=404, detail=f"Mago project '{pid}' not found")
        return {"project": bundle}

    @router.put("/mago/projects/{project_id}")
    async def update_mago_project(project_id: str, body: MagoProjectUpdateRequest) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        updated = store.update_project(pid, **body.model_dump(exclude_none=True))
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Mago project '{pid}' not found")
        return {"project": store.get_project_bundle(pid)}

    @router.post("/mago/projects/{project_id}/save")
    async def save_mago_project(project_id: str) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        saved = store.mark_saved(pid)
        if saved is None:
            raise HTTPException(status_code=404, detail=f"Mago project '{pid}' not found")
        return {"status": "saved", "project": store.get_project_bundle(pid)}

    @router.delete("/mago/projects/{project_id}")
    async def delete_mago_project(project_id: str) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        deleted = store.delete_project(pid)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Mago project '{pid}' not found")
        pdir = (media_root / pid).resolve()
        if pdir.is_relative_to(media_root.resolve()) and pdir.is_dir():
            shutil.rmtree(pdir, ignore_errors=True)
        return {"status": "deleted", "project_id": pid}

    @router.post("/mago/projects/{project_id}/characters")
    async def add_mago_character(project_id: str, body: MagoCharacterCreateRequest) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        try:
            char = store.add_character(
                pid,
                name=body.name,
                role=body.role,
                appearance=body.appearance,
                voice_id=body.voice_id,
                seed=body.seed,
                reference_image=body.reference_image,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"character": char, "project": store.get_project_bundle(pid)}

    @router.post("/mago/projects/{project_id}/shots")
    async def add_mago_shot(project_id: str, body: MagoShotCreateRequest) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        try:
            shot = store.add_shot(
                pid,
                prompt=body.prompt,
                episode_id=body.episode_id,
                scene_number=body.scene_number,
                shot_number=body.shot_number,
                title=body.title,
                negative_prompt=body.negative_prompt,
                dialogue=body.dialogue,
                camera_motion=body.camera_motion,
                duration_sec=body.duration_sec,
                seed=body.seed,
                character_ids=body.character_ids,
                workflow_preset=body.workflow_preset,
                continuity_from_shot_id=body.continuity_from_shot_id,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"shot": shot, "project": store.get_project_bundle(pid)}

    @router.put("/mago/projects/{project_id}/shots/{shot_id}")
    async def update_mago_shot(
        project_id: str,
        shot_id: str,
        body: MagoShotUpdateRequest,
    ) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        updates = body.model_dump(exclude_none=True)
        shot = store.update_shot(pid, shot_id, **updates)
        if shot is None:
            raise HTTPException(status_code=404, detail=f"Shot '{shot_id}' not found in project '{pid}'")
        return {"shot": shot, "project": store.get_project_bundle(pid)}

    @router.post("/mago/projects/{project_id}/director-swarm")
    async def run_director_swarm(project_id: str, body: DirectorSwarmRequest) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        try:
            return await service.director_swarm_breakdown(
                pid,
                premise=body.premise,
                format_kind=body.format_kind,
                episode_count=body.episode_count,
                scenes_per_episode=body.scenes_per_episode,
                shots_per_scene=body.shots_per_scene,
                llm_call=deps.llm_call,
                replace_existing=body.replace_existing,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/mago/projects/{project_id}/workflows/fork")
    async def fork_project_workflow(project_id: str, body: WorkflowForkRequest) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        base = body.workflow
        if base is None:
            preset = WORKFLOW_PRESETS.get(body.base_preset)
            if preset is None:
                raise HTTPException(status_code=400, detail=f"Unknown base_preset '{body.base_preset}'")
            base = preset
        result = store.fork_workflow(pid, body.fork_name, base)
        if result is None:
            raise HTTPException(status_code=404, detail=f"Mago project '{pid}' not found")
        return {**result, "project": store.get_project_bundle(pid)}

    @router.post("/mago/projects/{project_id}/compile-workflow")
    async def compile_project_workflow(project_id: str, body: CompileWorkflowRequest) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        proj = store.get_project_bundle(pid)
        if proj is None:
            raise HTTPException(status_code=404, detail=f"Mago project '{pid}' not found")

        shot_data: dict[str, Any]
        if body.shot_id:
            found = store.get_shot(pid, body.shot_id)
            if found is None:
                raise HTTPException(status_code=404, detail=f"Shot '{body.shot_id}' not found")
            shot_data = found
        elif body.shot is not None:
            shot_data = dict(body.shot)
        elif proj.get("shots"):
            shot_data = proj["shots"][0]
        else:
            shot_data = {"id": "preview", "prompt": proj.get("premise") or proj.get("title") or "", "seed": 42}

        preset_key = body.workflow_preset or str(shot_data.get("workflow_preset") or proj.get("workflow_preset") or "wan22_lowvram_series")
        forked = proj.get("forked_workflows") or {}
        if body.workflow is not None:
            base_wf = body.workflow
        elif preset_key in forked:
            base_wf = forked[preset_key]
        elif preset_key in WORKFLOW_PRESETS:
            base_wf = WORKFLOW_PRESETS[preset_key]
        else:
            raise HTTPException(status_code=400, detail=f"Unknown workflow preset '{preset_key}'")

        prof_key = str(body.opt_overrides.get("vram_profile") or proj.get("vram_profile") or "auto")
        profile = detect_low_vram_profile() if prof_key == "auto" else get_low_vram_profile(prof_key)
        merged_overrides = {
            **profile.to_dict(),
            **(proj.get("workflow_overrides") or {}),
            **body.opt_overrides,
        }
        prev_path = body.prev_frame_path or None
        compiled = compile_comfy_workflow(base_wf, shot_data, merged_overrides, prev_frame_path=prev_path)
        return {
            "project_id": pid,
            "workflow_preset": preset_key,
            "profile": profile.to_dict(),
            "compiled_workflow": compiled,
        }

    @router.post("/mago/projects/{project_id}/render")
    async def render_mago_project(project_id: str, body: RenderProjectRequest) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        try:
            return await service.render_project(
                pid,
                render_mode=body.render_mode,
                opt_overrides=body.opt_overrides,
                shot_ids=body.shot_ids,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @router.post("/mago/projects/{project_id}/transform")
    async def transform_mago_clip(project_id: str, body: TransformClipRequest) -> dict[str, Any]:
        pid = _validate_project_id(project_id)
        try:
            return await service.transform_clip(
                pid,
                body.shot_id,
                prompt=body.prompt,
                start_frame=body.start_frame,
                end_frame=body.end_frame,
                strength=body.strength,
                mode=body.mode,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/mago/media/{project_id}/{filename}")
    async def serve_mago_media(project_id: str, filename: str) -> FileResponse:
        pid = _validate_project_id(project_id)
        fname = _validate_media_filename(filename)

        root_resolved = media_root.resolve()
        proj_dir = (media_root / pid).resolve()
        if not proj_dir.is_relative_to(root_resolved):
            raise HTTPException(status_code=403, detail="Forbidden project media path")

        target = (proj_dir / fname).resolve()
        if not target.is_relative_to(proj_dir):
            raise HTTPException(status_code=403, detail="Path traversal rejected")
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"Media file '{fname}' not found")

        media_type, _ = mimetypes.guess_type(str(target))
        if not media_type:
            media_type = "video/mp4" if target.suffix.lower() == ".mp4" else "application/octet-stream"
        return FileResponse(path=str(target), media_type=media_type, filename=fname)

    return router
