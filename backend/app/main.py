"""Application entry point: REST + MCP + web app in one service.

    uvicorn app.main:app --port 8000
"""
from __future__ import annotations

import asyncio
import contextlib
import logging

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.routes import router
from app.auth.security import bearer_from_header, user_for_token
from app.commerce import simulator
from app.core.config import settings
from app.core.errors import CommerceError
from app.db.database import session_scope
from app.db.seed import seed
from app.mcp_server.server import build_mcp_app, mcp

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


class RequireBearerForMCP:
    """Reject /mcp requests without a valid token before the protocol layer sees them."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp" and scope["method"] != "OPTIONS":
            headers = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
            token = bearer_from_header(headers.get("authorization"))
            with session_scope() as db:
                allowed = bool(token and user_for_token(db, token))
            if not allowed:
                response = JSONResponse({"error": "UNAUTHORIZED: send a valid bearer token"}, 401,
                                        headers={"WWW-Authenticate": "Bearer"})
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    mcp_app = build_mcp_app()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        seed()
        async with mcp.session_manager.run():
            task = asyncio.create_task(simulator.run())
            try:
                yield
            finally:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title="Twiggy Commerce API", version="1.0.0", lifespan=lifespan)
    app.add_middleware(RequireBearerForMCP)

    @app.exception_handler(CommerceError)
    async def commerce_error(_request: Request, exc: CommerceError):
        return JSONResponse({"error": exc.code, "message": exc.message}, exc.status)

    app.include_router(router)
    app.router.routes.extend(mcp_app.routes)

    @app.get("/{path:path}", include_in_schema=False)
    def web(path: str):
        """Serve the built web app; unknown paths fall back to index.html."""
        root = settings.web_dist.resolve()
        target = (root / path).resolve()
        if path and target.is_file() and target.is_relative_to(root):
            return FileResponse(target)
        if (root / "index.html").exists() and not path.startswith("api/"):
            return FileResponse(root / "index.html")
        return JSONResponse({"error": "NOT_FOUND", "message": "No such page"}, 404)

    return app


app = create_app()
