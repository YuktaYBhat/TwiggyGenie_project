"""Background task: advances active orders and pushes each change to the owner."""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from app.core.config import settings
from app.db.database import session_scope
from app.db.models import Order

from . import events, orders

log = logging.getLogger("twiggy.simulator")


def tick() -> list[tuple[int, dict]]:
    changed = []
    with session_scope() as db:
        active = select(Order).where(Order.status.notin_(("DELIVERED", "CANCELLED")))
        for order in db.scalars(active):
            if orders.advance_order(order):
                changed.append((order.user_id, orders.order_out(db, order).model_dump()))
    return changed


async def run() -> None:
    interval = min(2.0, max(settings.sim_stage_seconds / 2, 0.2))
    while True:
        try:
            for user_id, order in await asyncio.to_thread(tick):
                events.publish(user_id, {"type": "order_status", "order": order})
        except Exception:  # keep the loop alive through transient DB errors
            log.exception("simulator tick failed")
        await asyncio.sleep(interval)
