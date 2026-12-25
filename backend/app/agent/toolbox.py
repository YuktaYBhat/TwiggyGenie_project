"""Genie's only door to Twiggy: a real MCP client talking to our own /mcp endpoint.

The session's safety constraints are added to every call here, in code, so a model
cannot forget or override them. place_order is never offered to the model.
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client

MODEL_TOOLS = ("search_restaurants", "get_menu", "add_to_cart", "view_cart",
               "track_order", "cancel_order")


class ToolResult:
    def __init__(self, ok: bool, data: dict, error: str = ""):
        self.ok, self.data, self.error = ok, data, error

    @property
    def code(self) -> str:
        head = self.error.split(":", 1)[0].split()
        return head[-1] if head else ""

    @property
    def message(self) -> str:
        return self.error.split(": ", 1)[-1]


class Toolbox:
    def __init__(self, client: Client, constraints: dict, emit, state: dict, quantity_known: bool):
        self.client, self.constraints, self.emit = client, constraints, emit
        self.state, self.quantity_known = state, quantity_known
        self.calls = 0
        self.cart_changed = False
        self.allow_cancel = False  # set only when the user's own message says "cancel"
        self.quantity_required = False

    def _guarded(self, name: str, args: dict) -> dict:
        c, args = self.constraints, dict(args)
        if name in ("search_restaurants", "get_menu", "add_to_cart", "preview_order"):
            if c.get("diet"):
                args["diet"] = c["diet"]
            if c.get("allergens"):
                args["exclude_allergens"] = sorted(
                    set(args.get("exclude_allergens") or []) | set(c["allergens"]))
        if c.get("max_total"):
            if name in ("add_to_cart", "preview_order"):
                args["max_total"] = c["max_total"]
            if name in ("search_restaurants", "get_menu"):
                args["max_price"] = min(args.get("max_price") or c["max_total"], c["max_total"])
        if c.get("max_eta") and name == "search_restaurants":
            args["max_eta_minutes"] = c["max_eta"]
        return args

    async def call(self, name: str, args: dict[str, Any] | None = None) -> ToolResult:
        args = self._guarded(name, args or {})
        self.calls += 1
        await self.emit({"type": "tool_call", "id": self.calls, "name": name, "args": args})
        started = time.perf_counter()
        if name == "add_to_cart" and args.get("quantity", 1) > 0 and not self.quantity_known:
            self.quantity_required = True
            self.state.setdefault("pending_quantity", {"args": args})
            result = ToolResult(False, {}, "QUANTITY_REQUIRED: Ask how many plates the user wants")
            await self.emit({
                "type": "tool_result", "id": self.calls, "name": name, "ok": False,
                "summary": "Waiting for plate count",
                "ms": round((time.perf_counter() - started) * 1000),
            })
            return result
        response = await self.client.call_tool(name, args)
        if response.is_error:
            text = " ".join(getattr(part, "text", "") for part in response.content)
            text = text.removeprefix(f"Error executing tool {name}: ")
            result = ToolResult(False, {}, text)
        else:
            result = ToolResult(True, response.structured_content or {})
            if name == "add_to_cart":
                self.cart_changed = True
        await self.emit({
            "type": "tool_result", "id": self.calls, "name": name, "ok": result.ok,
            "summary": summarise(name, result),
            "ms": round((time.perf_counter() - started) * 1000)})
        return result


def summarise(name: str, result: ToolResult) -> str:
    if not result.ok:
        return result.error[:200]
    data = result.data
    if name == "search_restaurants":
        return f"{data['total_matches']} matching restaurants"
    if name == "get_menu":
        return f"{len(data['dishes'])} safe dishes at {data['name']}"
    if name in ("add_to_cart", "view_cart"):
        return f"{len(data['items'])} line(s), ₹{data['total']}"
    if name == "preview_order":
        return f"Preview ₹{data['cart']['total']}"
    return f"{data.get('order_id', '')} {data.get('status', '')}".strip()


@asynccontextmanager
async def connect(app, token: str, constraints: dict, emit, state: dict, quantity_known: bool):
    """In-process HTTP to /mcp: same protocol and auth as an external client."""
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        headers={"Authorization": f"Bearer {token}"}, timeout=30,
    ) as http:
        async with Client(streamable_http_client("http://twiggy.internal/mcp", http_client=http)) as client:
            yield Toolbox(client, constraints, emit, state, quantity_known)
