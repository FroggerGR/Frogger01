"""Lazy-loading Agent Skill Package registry (SKILL.md + YAML frontmatter + extra files)."""

from __future__ import annotations

import importlib
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from frogger_backend.core.config import load_config
from frogger_backend.core.logging import get_logger

yaml: Any = importlib.import_module("yaml")
logger = get_logger("frogger.skills")

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_EXPLICIT_SKILL_RE = re.compile(r"(?:^|\s)/skill:([a-zA-Z0-9._-]+)", re.IGNORECASE)
_MAX_EXTRA_FILES = 32
_MAX_EXTRA_FILE_BYTES = 65_536
_SKIP_DIRS = frozenset({"__pycache__", ".git", ".venv", "node_modules"})


def _normalize_str_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",")]
        return [p for p in parts if p]
    if isinstance(raw, (list, tuple, set)):
        out: list[str] = []
        for item in raw:
            s = str(item or "").strip()
            if s and s not in out:
                out.append(s)
        return out
    s = str(raw).strip()
    return [s] if s else []


def _parse_frontmatter_header_only(skill_md_path: Path) -> dict[str, Any]:
    """Read only the YAML frontmatter header from SKILL.md without loading the full body."""
    try:
        with skill_md_path.open("r", encoding="utf-8", errors="replace") as fh:
            first_line = fh.readline()
            if first_line.lstrip("\ufeff").strip() != "---":
                return {}
            yaml_lines: list[str] = []
            for idx, line in enumerate(fh):
                if idx > 200:
                    break
                if line.strip() == "---":
                    break
                yaml_lines.append(line)
            else:
                return {}
        parsed = yaml.safe_load("".join(yaml_lines))
        return parsed if isinstance(parsed, dict) else {}
    except Exception as exc:
        logger.debug("skill_frontmatter_read_failed", path=str(skill_md_path), error=str(exc))
        return {}


def _split_frontmatter_and_body(raw_text: str) -> tuple[dict[str, Any], str]:
    text = raw_text.lstrip("\ufeff")
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, text.strip()
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text.strip()
    fm_text = "".join(lines[1:end_idx])
    body = "".join(lines[end_idx + 1 :]).strip()
    try:
        parsed = yaml.safe_load(fm_text)
        meta = parsed if isinstance(parsed, dict) else {}
    except Exception:
        meta = {}
    return meta, body


@dataclass
class SkillPackage:
    """Full skill definition loaded on demand from SKILL.md or MCP."""

    slug: str
    name: str
    description: str
    triggers: list[str] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=list)
    source: str = "local"
    body_markdown: str = ""
    extra_files: dict[str, str] = field(default_factory=dict)
    skill_dir: Path | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_index_dict(self) -> dict[str, Any]:
        """Return only lightweight index metadata for lazy discovery."""
        return {
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "triggers": list(self.triggers),
            "source": self.source,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "triggers": list(self.triggers),
            "allowed_tools": list(self.allowed_tools),
            "source": self.source,
            "body_markdown": self.body_markdown,
            "extra_files": dict(self.extra_files),
            "metadata": dict(self.metadata),
        }


@dataclass
class _SkillIndexRecord:
    slug: str
    name: str
    description: str
    triggers: list[str]
    allowed_tools: list[str]
    source: str
    skill_md_path: Path | None = None
    skill_dir: Path | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_index_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "triggers": list(self.triggers),
            "source": self.source,
        }


class SkillRegistry:
    """Lazy-loading registry scanning skills_root/*/SKILL.md plus optional /data/skills and MCP skills."""

    def __init__(self, skills_root: Path | None = None, *, include_system_skills: bool = True) -> None:
        if skills_root is None:
            skills_root = load_config().data_dir / "skills"
        self.skills_root = Path(skills_root)
        self.include_system_skills = include_system_skills
        self._lock = threading.RLock()
        self._index: dict[str, _SkillIndexRecord] = {}
        self._mcp_skills: dict[str, SkillPackage] = {}
        self.scan()

    def _scan_dir(self, root: Path, *, source: str) -> None:
        if not root.is_dir():
            return
        for entry in sorted(root.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            skill_md = entry / "SKILL.md"
            if not skill_md.is_file():
                continue
            slug = entry.name.strip().lower()
            if not _SLUG_RE.match(slug):
                continue
            fm = _parse_frontmatter_header_only(skill_md)
            name = str(fm.get("name") or slug).strip()
            description = str(fm.get("description") or "").strip()
            triggers = _normalize_str_list(fm.get("triggers"))
            allowed_tools = _normalize_str_list(fm.get("allowed_tools"))
            extra_meta = {
                k: v
                for k, v in fm.items()
                if k not in {"name", "description", "triggers", "allowed_tools"}
            }
            self._index[slug] = _SkillIndexRecord(
                slug=slug,
                name=name,
                description=description,
                triggers=triggers,
                allowed_tools=allowed_tools,
                source=source,
                skill_md_path=skill_md,
                skill_dir=entry,
                metadata=extra_meta,
            )

    def scan(self) -> int:
        """Scan filesystem skill directories for frontmatter index entries (lazy body loading)."""
        with self._lock:
            # Preserve MCP-registered skills across filesystem rescans
            mcp_records = {
                slug: rec for slug, rec in self._index.items() if rec.source.startswith("mcp:")
            }
            self._index = dict(mcp_records)

            if self.include_system_skills:
                sys_skills = Path("/data/skills")
                try:
                    if sys_skills.is_dir() and sys_skills.resolve() != self.skills_root.resolve():
                        self._scan_dir(sys_skills, source="system")
                except OSError:
                    pass

            self._scan_dir(self.skills_root, source="local")
            return len(self._index)

    def list_index(self) -> list[dict[str, Any]]:
        """Return lightweight index tuples/dicts: (slug, name, description, triggers, source)."""
        with self._lock:
            return [self._index[k].to_index_dict() for k in sorted(self._index)]

    def _load_extra_files(self, skill_dir: Path) -> dict[str, str]:
        extras: dict[str, str] = {}
        if not skill_dir.is_dir():
            return extras
        root_resolved = skill_dir.resolve()
        for path in sorted(skill_dir.rglob("*")):
            if len(extras) >= _MAX_EXTRA_FILES:
                break
            if not path.is_file():
                continue
            if any(part in _SKIP_DIRS or part.startswith(".") for part in path.relative_to(skill_dir).parts):
                continue
            if path.name == "SKILL.md":
                continue
            try:
                resolved = path.resolve()
                if not resolved.is_relative_to(root_resolved):
                    continue
                if resolved.stat().st_size > _MAX_EXTRA_FILE_BYTES:
                    continue
                raw_bytes = resolved.read_bytes()
                if b"\x00" in raw_bytes[:1024]:
                    continue
                rel_key = path.relative_to(skill_dir).as_posix()
                extras[rel_key] = raw_bytes.decode("utf-8", errors="replace")
            except Exception:
                continue
        return extras

    def get_skill(self, slug: str) -> SkillPackage | None:
        """Lazily load and return the full SkillPackage (body_markdown + extra_files) for slug."""
        key = (slug or "").strip().lower()
        with self._lock:
            if key in self._mcp_skills:
                return self._mcp_skills[key]
            rec = self._index.get(key)
            if rec is None:
                return None
            skill_md = rec.skill_md_path
            skill_dir = rec.skill_dir

        if skill_md is None or not skill_md.is_file():
            return None
        raw = skill_md.read_text(encoding="utf-8", errors="replace")
        fm, body = _split_frontmatter_and_body(raw)
        extras = self._load_extra_files(skill_dir) if skill_dir is not None else {}
        return SkillPackage(
            slug=rec.slug,
            name=str(fm.get("name") or rec.name).strip(),
            description=str(fm.get("description") or rec.description).strip(),
            triggers=_normalize_str_list(fm.get("triggers")) or list(rec.triggers),
            allowed_tools=_normalize_str_list(fm.get("allowed_tools")) or list(rec.allowed_tools),
            source=rec.source,
            body_markdown=body,
            extra_files=extras,
            skill_dir=skill_dir,
            metadata=dict(rec.metadata),
        )

    def match_for_prompt(self, prompt: str, max_skills: int = 2) -> list[SkillPackage]:
        """Match `/skill:<slug>` invocations or trigger phrases and load matching SkillPackages."""
        if not prompt or max_skills <= 0:
            return []
        prompt_lower = prompt.lower()
        explicit_slugs = {m.group(1).strip().lower() for m in _EXPLICIT_SKILL_RE.finditer(prompt)}

        scored: list[tuple[int, str]] = []
        with self._lock:
            records = list(self._index.values())

        for rec in records:
            score = 0
            if rec.slug in explicit_slugs:
                score = 1000
            else:
                # Also match short tail slug if MCP slug is e.g. mcp.<server>.<short>
                short_tail = rec.slug.rsplit(".", 1)[-1]
                if short_tail in explicit_slugs:
                    score = 950
            if score == 0:
                best_trig = 0
                for trig in rec.triggers:
                    t_clean = trig.strip().lower()
                    if t_clean and t_clean in prompt_lower:
                        best_trig = max(best_trig, 100 + len(t_clean))
                score = best_trig
            if score > 0:
                scored.append((score, rec.slug))

        scored.sort(key=lambda item: (-item[0], item[1]))
        matched: list[SkillPackage] = []
        for _, slug in scored[:max_skills]:
            pkg = self.get_skill(slug)
            if pkg is not None:
                matched.append(pkg)
        return matched

    def register_mcp_skill(
        self,
        server_id: str,
        slug: str,
        name: str,
        description: str = "",
        *,
        triggers: list[str] | None = None,
        allowed_tools: list[str] | None = None,
        body_markdown: str = "",
        extra_files: dict[str, str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> SkillPackage:
        """Register or update an MCP-provided prompt/skill:// resource in the skill index."""
        clean_server = re.sub(r"[^a-z0-9_-]", "-", (server_id or "mcp").strip().lower()).strip("-") or "mcp"
        raw_slug = re.sub(r"[^a-z0-9._-]", "-", (slug or name or "skill").strip().lower()).strip(".-") or "skill"
        full_slug = raw_slug if raw_slug.startswith(f"mcp.{clean_server}.") else f"mcp.{clean_server}.{raw_slug}"
        source = f"mcp:{clean_server}"
        pkg = SkillPackage(
            slug=full_slug,
            name=(name or raw_slug).strip(),
            description=(description or "").strip(),
            triggers=_normalize_str_list(triggers),
            allowed_tools=_normalize_str_list(allowed_tools),
            source=source,
            body_markdown=body_markdown,
            extra_files=dict(extra_files or {}),
            skill_dir=None,
            metadata=dict(metadata or {}),
        )
        with self._lock:
            self._mcp_skills[full_slug] = pkg
            self._index[full_slug] = _SkillIndexRecord(
                slug=full_slug,
                name=pkg.name,
                description=pkg.description,
                triggers=list(pkg.triggers),
                allowed_tools=list(pkg.allowed_tools),
                source=source,
                metadata=dict(pkg.metadata),
            )
        return pkg

    def unregister_mcp_server(self, server_id: str) -> int:
        """Remove all skills registered by a given MCP server ID."""
        clean_server = re.sub(r"[^a-z0-9_-]", "-", (server_id or "mcp").strip().lower()).strip("-") or "mcp"
        source_tag = f"mcp:{clean_server}"
        removed = 0
        with self._lock:
            to_delete = [slug for slug, rec in self._index.items() if rec.source == source_tag]
            for slug in to_delete:
                self._index.pop(slug, None)
                self._mcp_skills.pop(slug, None)
                removed += 1
        return removed

    def save_skill(
        self,
        slug: str,
        *,
        name: str = "",
        description: str = "",
        triggers: list[str] | None = None,
        allowed_tools: list[str] | None = None,
        body_markdown: str = "",
        extra_files: dict[str, str] | None = None,
    ) -> SkillPackage:
        """Persist a skill package as skills_root/<slug>/SKILL.md + optional extra files."""
        clean_slug = (slug or "").strip().lower()
        if not _SLUG_RE.match(clean_slug):
            raise ValueError(
                f"Invalid skill slug '{slug}'. Must match ^[a-z0-9][a-z0-9_-]{{0,63}}$."
            )

        self.skills_root.mkdir(parents=True, exist_ok=True)
        skill_dir = (self.skills_root / clean_slug).resolve()
        if not skill_dir.is_relative_to(self.skills_root.resolve()):
            raise ValueError("Invalid skill directory path")
        skill_dir.mkdir(parents=True, exist_ok=True)

        norm_name = (name or clean_slug).strip()
        norm_desc = (description or "").strip()
        norm_triggers = _normalize_str_list(triggers)
        norm_tools = _normalize_str_list(allowed_tools)

        frontmatter: dict[str, Any] = {
            "name": norm_name,
            "description": norm_desc,
            "triggers": norm_triggers,
            "allowed_tools": norm_tools,
        }
        fm_yaml = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).strip()
        body = (body_markdown or "").strip()
        skill_md_content = f"---\n{fm_yaml}\n---\n\n{body}\n" if body else f"---\n{fm_yaml}\n---\n"
        skill_md_path = skill_dir / "SKILL.md"
        skill_md_path.write_text(skill_md_content, encoding="utf-8")

        written_extras: dict[str, str] = {}
        if extra_files:
            for rel_path, content in extra_files.items():
                rel_clean = str(rel_path or "").strip().lstrip("/\\")
                if not rel_clean or rel_clean == "SKILL.md" or ".." in Path(rel_clean).parts:
                    continue
                target = (skill_dir / rel_clean).resolve()
                if not target.is_relative_to(skill_dir):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                text_val = str(content)
                target.write_text(text_val, encoding="utf-8")
                written_extras[Path(rel_clean).as_posix()] = text_val

        with self._lock:
            self._index[clean_slug] = _SkillIndexRecord(
                slug=clean_slug,
                name=norm_name,
                description=norm_desc,
                triggers=norm_triggers,
                allowed_tools=norm_tools,
                source="local",
                skill_md_path=skill_md_path,
                skill_dir=skill_dir,
            )

        return SkillPackage(
            slug=clean_slug,
            name=norm_name,
            description=norm_desc,
            triggers=norm_triggers,
            allowed_tools=norm_tools,
            source="local",
            body_markdown=body,
            extra_files=written_extras or self._load_extra_files(skill_dir),
            skill_dir=skill_dir,
        )
