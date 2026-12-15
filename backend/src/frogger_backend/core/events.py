"""In-process async EventBus with bounded ring buffer, health stats, and error isolation."""

from __future__ import annotations

import asyncio
import time
from collections import Counter, deque
from collections.abc import AsyncIterator
from typing import Any

from frogger_backend.core.logging import get_logger

logger = get_logger("frogger.events")

DEFAULT_SUBSCRIBER_QUEUE_SIZE = 256
DEFAULT_RECENT_EVENTS_MAXLEN = 100


class EventBus:
    """In-process pub/sub event bus broadcasting telemetry to WebSocket clients and OLED daemon."""

    def __init__(
        self,
        *,
        recent_maxlen: int = DEFAULT_RECENT_EVENTS_MAXLEN,
        subscriber_queue_size: int = DEFAULT_SUBSCRIBER_QUEUE_SIZE,
    ) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._subscriber_queue_size: int = max(1, subscriber_queue_size)
        self.recent_events: deque[dict[str, Any]] = deque(maxlen=max(1, recent_maxlen))
        self.last_mascot_state: dict[str, Any] = {
            "activity": "idle",
            "variant": 0,
            "glance_at_user": False,
            "prop": "none",
        }
        self._published_total: int = 0
        self._dropped_total: int = 0
        self._delivery_errors: int = 0
        self._by_type: Counter[str] = Counter()
        self._last_event_ts: float | None = None
        self._last_event_type: str | None = None

    @property
    def subscriber_count(self) -> int:
        """Number of currently active subscribers."""
        return len(self._subscribers)

    async def publish(self, event_type: str, data: dict[str, Any]) -> None:
        """Broadcast an event to all subscribers with ring-buffer capture and error isolation."""
        now = time.time()
        safe_type = str(event_type or "unknown")
        safe_data: Any = data if isinstance(data, dict) else {"value": data}

        if safe_type == "mascot" and isinstance(safe_data, dict):
            self.last_mascot_state = {**self.last_mascot_state, **safe_data}

        packet: dict[str, Any] = {"type": safe_type, "data": safe_data}
        self.recent_events.append({"type": safe_type, "data": safe_data, "ts": now})
        self._published_total += 1
        self._by_type[safe_type] += 1
        self._last_event_ts = now
        self._last_event_type = safe_type

        for q in list(self._subscribers):
            try:
                if q.full():
                    try:
                        q.get_nowait()
                        self._dropped_total += 1
                    except asyncio.QueueEmpty:
                        pass
                q.put_nowait(packet)
            except Exception as exc:
                self._delivery_errors += 1
                logger.warning(
                    "event_delivery_failed",
                    event_type=safe_type,
                    error=str(exc),
                )

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        """Yield published event packets for a subscriber until cancelled."""
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._subscriber_queue_size)
        self._subscribers.add(q)
        try:
            while True:
                yield await q.get()
        finally:
            self._subscribers.discard(q)

    def stats(self) -> dict[str, Any]:
        """Return health & diagnostic metrics suitable for /api/v1/health."""
        return {
            "subscriber_count": self.subscriber_count,
            "published_total": self._published_total,
            "dropped_total": self._dropped_total,
            "delivery_errors": self._delivery_errors,
            "recent_count": len(self.recent_events),
            "recent_capacity": self.recent_events.maxlen,
            "last_event_ts": self._last_event_ts,
            "last_event_type": self._last_event_type,
            "by_type": dict(self._by_type),
            "last_mascot_state": dict(self.last_mascot_state),
        }
