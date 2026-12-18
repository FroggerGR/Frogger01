"""Persistent Local Sites router for publishing and serving built sandbox apps."""

from __future__ import annotations

import mimetypes
import re
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

_SITE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")


def _validate_site_slug(slug: str) -> str:
    clean = (slug or "").strip()
    if not _SITE_SLUG_RE.match(clean):
        raise HTTPException(
            status_code=400,
            detail="Invalid site slug. Must match ^[a-z0-9][a-z0-9_-]{1,48}$.",
        )
    return clean


def build_sites_router(data_dir: Path, store: Any = None) -> APIRouter:
    """Create FastAPI router for publishing and serving persistent local sites."""
    router = APIRouter(tags=["frogger-sites"])
    base_data_dir = Path(data_dir)
    sites_root = base_data_dir / "sites"
    sandbox_apps_root = base_data_dir / "sandbox" / "apps"

    @router.post("/api/v1/sites/{slug}/publish")
    async def publish_site(slug: str) -> dict[str, Any]:
        safe_slug = _validate_site_slug(slug)
        src_root = sandbox_apps_root.resolve()
        src_dir = (sandbox_apps_root / safe_slug).resolve()
        if not src_dir.is_relative_to(src_root):
            raise HTTPException(status_code=403, detail="Invalid sandbox source path")

        dst_root = sites_root.resolve()
        dst_dir = (sites_root / safe_slug).resolve()
        if not dst_dir.is_relative_to(dst_root):
            raise HTTPException(status_code=403, detail="Invalid site destination path")

        if src_dir.is_dir():
            sites_root.mkdir(parents=True, exist_ok=True)
            if dst_dir.exists():
                shutil.rmtree(dst_dir)
            shutil.copytree(src_dir, dst_dir)
        elif store is not None and hasattr(store, "get_app_files"):
            files = store.get_app_files(safe_slug)
            if not isinstance(files, dict) or not files:
                raise HTTPException(status_code=404, detail=f"Sandbox app '{safe_slug}' not found")
            sites_root.mkdir(parents=True, exist_ok=True)
            if dst_dir.exists():
                shutil.rmtree(dst_dir)
            dst_dir.mkdir(parents=True, exist_ok=True)
            for rel_name, content in files.items():
                rel_clean = str(rel_name or "").strip().lstrip("/\\")
                if not rel_clean or ".." in Path(rel_clean).parts:
                    continue
                target = (dst_dir / rel_clean).resolve()
                if not target.is_relative_to(dst_dir):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(str(content), encoding="utf-8")
        else:
            raise HTTPException(status_code=404, detail=f"Sandbox app '{safe_slug}' not found")

        if store is not None and hasattr(store, "update_app_meta"):
            try:
                store.update_app_meta(safe_slug, published=True)
            except Exception:
                pass

        file_count = sum(1 for p in dst_dir.rglob("*") if p.is_file())
        return {
            "status": "published",
            "slug": safe_slug,
            "url": f"/sites/{safe_slug}/",
            "file_count": file_count,
        }

    @router.delete("/api/v1/sites/{slug}")
    async def delete_site(slug: str) -> dict[str, Any]:
        safe_slug = _validate_site_slug(slug)
        dst_root = sites_root.resolve()
        site_dir = (sites_root / safe_slug).resolve()
        if not site_dir.is_relative_to(dst_root):
            raise HTTPException(status_code=403, detail="Invalid site path")
        if not site_dir.exists():
            raise HTTPException(status_code=404, detail=f"Published site '{safe_slug}' not found")
        shutil.rmtree(site_dir)
        if store is not None and hasattr(store, "update_app_meta"):
            try:
                store.update_app_meta(safe_slug, published=False)
            except Exception:
                pass
        return {"status": "deleted", "slug": safe_slug}

    @router.get("/api/v1/sites")
    async def list_sites() -> dict[str, Any]:
        sites: list[dict[str, Any]] = []
        if sites_root.is_dir():
            for entry in sorted(sites_root.iterdir()):
                if not entry.is_dir() or not _SITE_SLUG_RE.match(entry.name):
                    continue
                slug = entry.name
                app_meta = store.get_app(slug) if (store is not None and hasattr(store, "get_app")) else None
                stat = entry.stat()
                files = [p for p in entry.rglob("*") if p.is_file()]
                sites.append(
                    {
                        "slug": slug,
                        "title": (app_meta.get("title") if isinstance(app_meta, dict) else None) or slug,
                        "description": (app_meta.get("description") if isinstance(app_meta, dict) else "") or "",
                        "url": f"/sites/{slug}/",
                        "has_index": (entry / "index.html").is_file(),
                        "file_count": len(files),
                        "updated_at": stat.st_mtime,
                    }
                )
        return {"sites": sites, "count": len(sites)}

    @router.get("/sites/{slug}")
    @router.get("/sites/{slug}/")
    @router.get("/sites/{slug}/{asset_path:path}")
    async def serve_site_asset(slug: str, asset_path: str = "index.html") -> FileResponse:
        safe_slug = _validate_site_slug(slug)
        sites_resolved = sites_root.resolve()
        site_root = (sites_root / safe_slug).resolve()
        if not site_root.is_relative_to(sites_resolved) or not site_root.is_dir():
            raise HTTPException(status_code=404, detail=f"Published site '{safe_slug}' not found")

        rel = (asset_path or "index.html").lstrip("/")
        if not rel:
            rel = "index.html"
        if ".." in Path(rel).parts:
            raise HTTPException(status_code=403, detail="Path traversal blocked")

        target = (site_root / rel).resolve()
        if not target.is_relative_to(site_root):
            raise HTTPException(status_code=403, detail="Path traversal blocked")
        if target.is_dir():
            target = (target / "index.html").resolve()
            if not target.is_relative_to(site_root):
                raise HTTPException(status_code=403, detail="Path traversal blocked")
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Site asset not found")

        media_type, _ = mimetypes.guess_type(str(target))
        return FileResponse(target, media_type=media_type or "application/octet-stream")

    return router
