"""Judge adapter interface: evaluate(ads, island, brief) -> list[Reaction].

Every Reaction MUST carry judge=SOURCE_LABELS[kind] and the right `simulated` flag.
"""
from __future__ import annotations

from typing import Awaitable, Callable, Optional, Protocol

from backend.models import Ad, Brief, JudgeKind, Reaction

# Optional callback so judges can stream feed chatter to the UI:
# on_feed(ad_id, island, actor, action, text) -> awaitable
FeedCallback = Callable[[str, str, str, str, str], Awaitable[None]]


class Judge(Protocol):
    kind: JudgeKind
    label: str

    async def available(self) -> bool: ...

    async def evaluate(
        self,
        ads: list[Ad],
        island: str,
        brief: Brief,
        on_feed: Optional[FeedCallback] = None,
    ) -> list[Reaction]:
        """Return one aggregated Reaction per ad (score 0..1, metrics, a representative quote).
        Implementations may ALSO emit per-persona chatter via on_feed."""
        ...
