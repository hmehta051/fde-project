"""In-memory conversation store.

Keyed by ``(student_id, conversation_id)`` where ``student_id`` comes from the verified session, so
a conversation id reused by (or guessed for) another student can never expose someone else's turns.
"""

from __future__ import annotations

import asyncio
import time
import weakref
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

Key = tuple[int, str]


@dataclass(frozen=True)
class Turn:
    user: str
    reply: str
    action: str


class ConversationStore:
    def __init__(
        self,
        *,
        max_turns: int = 12,
        ttl_seconds: float = 7200.0,
        max_conversations: int = 5000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_turns = max_turns
        self._ttl = ttl_seconds
        self._max_conversations = max_conversations
        self._clock = clock
        self._items: OrderedDict[Key, tuple[float, list[Turn]]] = OrderedDict()
        self._locks: weakref.WeakValueDictionary[Key, asyncio.Lock] = weakref.WeakValueDictionary()

    def __len__(self) -> int:
        return len(self._items)

    def history(self, key: Key) -> list[Turn]:
        entry = self._items.get(key)
        if entry is None:
            return []
        touched, turns = entry
        if self._clock() - touched > self._ttl:
            del self._items[key]
            return []
        return list(turns)

    def record(self, key: Key, turn: Turn) -> None:
        now = self._clock()
        turns = self.history(key)
        turns.append(turn)
        self._items[key] = (now, turns[-self._max_turns :])
        self._items.move_to_end(key)
        while len(self._items) > self._max_conversations:
            self._items.popitem(last=False)

    @asynccontextmanager
    async def lock(self, key: Key) -> AsyncIterator[None]:
        """Serialise concurrent requests that belong to the same conversation."""
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        async with lock:
            yield
