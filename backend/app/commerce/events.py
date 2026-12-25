"""In-process pub/sub for pushing order updates to open browser tabs."""
from __future__ import annotations

import asyncio
from collections import defaultdict

_subscribers: dict[int, set[asyncio.Queue]] = defaultdict(set)


def subscribe(user_id: int) -> asyncio.Queue:
    queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    _subscribers[user_id].add(queue)
    return queue


def unsubscribe(user_id: int, queue: asyncio.Queue) -> None:
    _subscribers[user_id].discard(queue)


def publish(user_id: int, event: dict) -> None:
    for queue in list(_subscribers.get(user_id, ())):
        if not queue.full():
            queue.put_nowait(event)
