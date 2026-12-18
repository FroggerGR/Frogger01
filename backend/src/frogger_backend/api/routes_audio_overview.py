"""FastAPI router for Workstream H: Grounded Two-Host Audio Overviews."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from frogger_backend.core.events import EventBus
from frogger_backend.schemas.mascot import FrogActivity, FrogProp, MascotStateEvent
from frogger_backend.voice.audio_overview import (
    DEFAULT_HOST_A_VOICE,
    DEFAULT_HOST_B_VOICE,
    AudioOverviewBuilder,
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class AudioOverviewGenerateRequest(BaseModel):
    source_ids: list[str] = Field(default_factory=list)
    source_text: str = ""
    host_a_voice: str = DEFAULT_HOST_A_VOICE
    host_b_voice: str = DEFAULT_HOST_B_VOICE
    target_minutes: float = Field(default=2.0, ge=0.5, le=20.0)
    model_id: str = ""
    title: str = ""
    use_cloud: bool = False


def _validate_overview_id(overview_id: str) -> str:
    clean = (overview_id or "").strip()
    if not clean or clean in (".", "..") or not _SAFE_ID_RE.match(clean):
        raise HTTPException(status_code=400, detail="Invalid overview_id")
    return clean


def _collect_sources(
    store: Any,
    source_ids: list[str],
    source_text: str,
) -> tuple[str, list[dict[str, Any]], str]:
    """Assemble numbered source blocks and metadata from knowledge docs, chats, and raw text."""
    blocks: list[str] = []
    sources_meta: list[dict[str, Any]] = []
    inferred_title = ""

    for raw_id in source_ids:
        sid = str(raw_id or "").strip()
        if not sid or store is None:
            continue

        doc: dict[str, Any] | None = None
        if hasattr(store, "get_knowledge_doc"):
            try:
                doc = store.get_knowledge_doc(sid)
            except Exception:
                doc = None

        if isinstance(doc, dict) and str(doc.get("content") or "").strip():
            idx = len(blocks) + 1
            title = str(doc.get("title") or sid).strip()
            content = str(doc.get("content") or "").strip()
            if not inferred_title:
                inferred_title = title
            blocks.append(f"[{idx}] {title}:\n{content[:12000]}")
            sources_meta.append(
                {
                    "citation": f"[{idx}]",
                    "doc_id": sid,
                    "title": title,
                    "kind": "knowledge_doc",
                    "snippet": content[:300],
                }
            )
            continue

        conv: dict[str, Any] | None = None
        if hasattr(store, "get_conversation"):
            try:
                conv = store.get_conversation(sid)
            except Exception:
                conv = None

        if isinstance(conv, dict) and isinstance(conv.get("messages"), list):
            lines = [
                f"{str(m.get('role') or 'user').upper()}: {str(m.get('content') or '').strip()}"
                for m in conv["messages"]
                if str(m.get("content") or "").strip()
            ]
            if lines:
                idx = len(blocks) + 1
                title = str(conv.get("title") or sid).strip()
                joined = "\n".join(lines)[:12000]
                if not inferred_title:
                    inferred_title = title
                blocks.append(f"[{idx}] Chat '{title}':\n{joined}")
                sources_meta.append(
                    {
                        "citation": f"[{idx}]",
                        "doc_id": sid,
                        "title": title,
                        "kind": "conversation",
                        "snippet": joined[:300],
                    }
                )

    extra_text = (source_text or "").strip()
    if extra_text:
        idx = len(blocks) + 1
        blocks.append(f"[{idx}] Provided Source Notes:\n{extra_text[:12000]}")
        sources_meta.append(
            {
                "citation": f"[{idx}]",
                "doc_id": "inline_text",
                "title": "Provided Source Notes",
                "kind": "inline_text",
                "snippet": extra_text[:300],
            }
        )

    return "\n\n".join(blocks), sources_meta, inferred_title


def build_audio_overview_router(
    builder: AudioOverviewBuilder,
    store: Any,
    event_bus: EventBus,
    overviews_dir: Path | str,
) -> APIRouter:
    """Create the FastAPI APIRouter for Audio Overview generation and playback."""
    router = APIRouter(prefix="/api/v1", tags=["audio-overview"])
    base_dir = Path(overviews_dir)

    @router.post("/audio-overview/generate")
    async def generate_audio_overview(body: AudioOverviewGenerateRequest) -> dict[str, Any]:
        combined_text, sources_meta, inferred_title = _collect_sources(
            store,
            body.source_ids,
            body.source_text,
        )
        if not combined_text.strip():
            raise HTTPException(
                status_code=400,
                detail="Provide non-empty source_text or valid source_ids with content.",
            )

        title = body.title.strip() or (
            f"Overview: {inferred_title}" if inferred_title else "Audio Overview"
        )

        await event_bus.publish(
            "mascot",
            MascotStateEvent(
                activity=FrogActivity.WRITING,
                prop=FrogProp.BOOM_MIC.value,
                glance_at_user=True,
            ).model_dump(),
        )

        try:
            manifest = await builder.build(
                combined_text,
                title=title,
                sources=sources_meta,
                host_a_voice=body.host_a_voice.strip() or DEFAULT_HOST_A_VOICE,
                host_b_voice=body.host_b_voice.strip() or DEFAULT_HOST_B_VOICE,
                target_minutes=body.target_minutes,
                model_id=body.model_id.strip(),
                use_cloud=body.use_cloud,
            )
        except ValueError as exc:
            await event_bus.publish(
                "mascot",
                MascotStateEvent(
                    activity=FrogActivity.ERROR,
                    prop=FrogProp.WARNING_FLAG.value,
                    glance_at_user=True,
                ).model_dump(),
            )
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            await event_bus.publish(
                "mascot",
                MascotStateEvent(
                    activity=FrogActivity.ERROR,
                    prop=FrogProp.WARNING_FLAG.value,
                    glance_at_user=True,
                ).model_dump(),
            )
            raise HTTPException(status_code=503, detail=f"Audio overview generation failed: {exc}") from exc

        await event_bus.publish(
            "mascot",
            MascotStateEvent(
                activity=FrogActivity.SUCCESS,
                prop=FrogProp.BOOM_MIC.value,
                glance_at_user=True,
            ).model_dump(),
        )
        return manifest

    @router.get("/audio-overview")
    async def list_audio_overviews() -> list[dict[str, Any]]:
        if not base_dir.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for entry in base_dir.iterdir():
            if not entry.is_dir():
                continue
            manifest_path = entry / "manifest.json"
            if not manifest_path.is_file():
                continue
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            oid = str(data.get("overview_id") or entry.name)
            raw_turns = data.get("turns")
            turns: list[Any] = raw_turns if isinstance(raw_turns, list) else []
            raw_sources = data.get("sources")
            sources: list[Any] = raw_sources if isinstance(raw_sources, list) else []
            items.append(
                {
                    "overview_id": oid,
                    "title": str(data.get("title") or "Audio Overview"),
                    "created_at": float(data.get("created_at") or 0.0),
                    "duration_sec": float(data.get("duration_sec") or 0.0),
                    "audio_file": str(data.get("audio_file") or "overview.wav"),
                    "audio_format": str(data.get("audio_format") or "wav"),
                    "audio_url": str(data.get("audio_url") or f"/api/v1/audio-overview/{oid}/audio"),
                    "host_a_voice": str(data.get("host_a_voice") or DEFAULT_HOST_A_VOICE),
                    "host_b_voice": str(data.get("host_b_voice") or DEFAULT_HOST_B_VOICE),
                    "turn_count": len(turns),
                    "sources": sources,
                }
            )
        items.sort(key=lambda item: item["created_at"], reverse=True)
        return items

    @router.get("/audio-overview/{overview_id}")
    async def get_audio_overview_manifest(overview_id: str) -> dict[str, Any]:
        oid = _validate_overview_id(overview_id)
        manifest_path = base_dir / oid / "manifest.json"
        if not manifest_path.is_file():
            raise HTTPException(status_code=404, detail="Audio overview not found")
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Corrupt manifest.json: {exc}") from exc
        if not isinstance(data, dict):
            raise HTTPException(status_code=500, detail="Invalid manifest.json format")
        return data

    @router.get("/audio-overview/{overview_id}/audio")
    async def get_audio_overview_audio(overview_id: str) -> FileResponse:
        oid = _validate_overview_id(overview_id)
        ov_dir = base_dir / oid
        if not ov_dir.is_dir():
            raise HTTPException(status_code=404, detail="Audio overview not found")

        preferred: list[str] = []
        manifest_path = ov_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                af = str(manifest.get("audio_file") or "").strip()
                if af:
                    preferred.append(Path(af).name)
            except Exception:
                pass
        for cand_name in (*preferred, "overview.mp3", "overview.wav"):
            cand_path = ov_dir / cand_name
            if cand_path.is_file():
                media_type = "audio/mpeg" if cand_path.suffix.lower() == ".mp3" else "audio/wav"
                return FileResponse(cand_path, media_type=media_type, filename=cand_path.name)

        raise HTTPException(status_code=404, detail="Audio file not found for overview")

    return router
