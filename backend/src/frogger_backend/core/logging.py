"""Zero-dependency structured key=value logging for Frogger 1 backend."""

from __future__ import annotations

import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any

_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_./:@+-]+$")
_STRUCTURED_ATTR = "_frogger_fields"
_STANDARD_LOG_KWARGS = frozenset({"exc_info", "stack_info", "stacklevel", "extra"})


def _format_value(value: Any) -> str:
    """Format a structured field value cleanly for key=value logs."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.4g}"
    text = str(value).replace("\r", "\\r").replace("\n", "\\n")
    if not text:
        return '""'
    if _SAFE_TOKEN_RE.match(text):
        return text
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


class StructuredFormatter(logging.Formatter):
    """Formats log records as single-line key=value structured entries."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.%fZ"
        )
        msg = record.getMessage()
        parts: list[str] = [
            f"ts={ts}",
            f"level={record.levelname}",
            f"logger={record.name}",
            f"msg={_format_value(msg)}",
        ]
        fields = getattr(record, _STRUCTURED_ATTR, None)
        if isinstance(fields, dict):
            for key in sorted(fields.keys()):
                clean_key = re.sub(r"[^A-Za-z0-9_.-]", "_", str(key))
                parts.append(f"{clean_key}={_format_value(fields[key])}")
        line = " ".join(parts)
        if record.exc_info:
            exc_text = self.formatException(record.exc_info)
            line = f"{line}\n{exc_text}"
        if record.stack_info:
            line = f"{line}\n{self.formatStack(record.stack_info)}"
        return line


class StructuredLogger:
    """Lightweight logger wrapper supporting both printf args and key=value fields."""

    def __init__(self, logger: logging.Logger, bound_fields: dict[str, Any] | None = None) -> None:
        self._logger = logger
        self._bound_fields: dict[str, Any] = dict(bound_fields or {})

    @property
    def name(self) -> str:
        return self._logger.name

    @property
    def level(self) -> int:
        return self._logger.level

    def bind(self, **fields: Any) -> StructuredLogger:
        """Return a child logger with additional permanently bound key=value fields."""
        merged = {**self._bound_fields, **fields}
        return StructuredLogger(self._logger, merged)

    def _emit(self, level: int, msg: Any, *args: Any, **kwargs: Any) -> None:
        if not self._logger.isEnabledFor(level):
            return
        std_kwargs: dict[str, Any] = {}
        fields: dict[str, Any] = dict(self._bound_fields)
        for k, v in kwargs.items():
            if k in _STANDARD_LOG_KWARGS:
                std_kwargs[k] = v
            else:
                fields[k] = v
        extra = dict(std_kwargs.get("extra") or {})
        existing = extra.get(_STRUCTURED_ATTR)
        if isinstance(existing, dict):
            fields = {**existing, **fields}
        extra[_STRUCTURED_ATTR] = fields
        std_kwargs["extra"] = extra
        self._logger.log(level, msg, *args, **std_kwargs)

    def debug(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._emit(logging.DEBUG, msg, *args, **kwargs)

    def info(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._emit(logging.INFO, msg, *args, **kwargs)

    def warning(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._emit(logging.WARNING, msg, *args, **kwargs)

    def error(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._emit(logging.ERROR, msg, *args, **kwargs)

    def critical(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._emit(logging.CRITICAL, msg, *args, **kwargs)

    def exception(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("exc_info", True)
        self._emit(logging.ERROR, msg, *args, **kwargs)


def _resolve_level(level: str | int) -> int:
    if isinstance(level, int):
        return level
    candidate = getattr(logging, str(level).strip().upper(), None)
    return candidate if isinstance(candidate, int) else logging.INFO


def configure_logging(level: str = "INFO", *, force: bool = True) -> None:
    """Configure root & frogger loggers with structured key=value output to stderr."""
    numeric_level = _resolve_level(level)
    root = logging.getLogger()
    root.setLevel(numeric_level)

    if force:
        for handler in list(root.handlers):
            root.removeHandler(handler)

    if not root.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setLevel(numeric_level)
        handler.setFormatter(StructuredFormatter())
        root.addHandler(handler)
    else:
        for handler in root.handlers:
            handler.setLevel(numeric_level)
            handler.setFormatter(StructuredFormatter())


def get_logger(name: str, **bound_fields: Any) -> StructuredLogger:
    """Return a StructuredLogger for the given module or component name."""
    return StructuredLogger(logging.getLogger(name), bound_fields=bound_fields)
