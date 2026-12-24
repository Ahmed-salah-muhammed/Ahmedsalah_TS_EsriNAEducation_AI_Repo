"""The web server behind the chat and map page. Run: python -m tree_agent web

It keeps the model's API key and the ArcGIS sign-in, starts the MCP server as its own program and
talks to it as an MCP client, runs the agent loop and passes its events to the page. It listens only on this
computer, and it answers only the page that was opened with the address it prints.
"""
import hmac
import json
import os
import secrets
import sys
from contextlib import AsyncExitStack, aclosing, asynccontextmanager

import uvicorn
from mcp import Client, StdioServerParameters
from mcp.types import Implementation
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import brain
from .agent import Agent
from .arcgis import ArcGISError
from .config import ROOT

PORT = 8787  # must match REFERER in arcgis.py
PAGE = ROOT / "web" / "dist"  # the built page, made by: npm run build
# Sent with every answer: no guessing of file types, no framing by another page, no caching. Other sites get only the
# page's origin as referrer. ArcGIS needs it: a person's sign-in is tied to that origin.
HEADERS = [("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "strict-origin-when-cross-origin"),
           ("Content-Security-Policy", "frame-ancestors 'none'"), ("Cache-Control", "no-store")]


def mcp_server(config, token):
    """How to start the MCP server. It gets the sign-in to read with. It gets none of the keys in .env."""
    env = {"PYTHONPATH": str(ROOT), "TREE_AGENT_CONFIG": str(config.path)}
    if token:
        env["TREE_READ_TOKEN"] = token
    if os.environ.get("TREE_AGENT_DATA"):
        env["TREE_AGENT_DATA"] = os.environ["TREE_AGENT_DATA"]
    return StdioServerParameters(command=sys.executable, args=["-m", "tree_agent", "server"], env=env)


def build_app(config, agent, key=None):
    key = key or secrets.token_urlsafe(16)
    refusal_logged = False

    @asynccontextmanager
    async def lifespan(app):
        """Keep one MCP connection open for as long as the server runs."""
        async with AsyncExitStack() as stack:
            try:
                me = Implementation(name="tree-agent-web", version="1")
                client = await stack.enter_async_context(Client(mcp_server(config, agent.token), client_info=me))
                await agent.use_mcp(client)
            except Exception as problem:  # the page shows this next to the MCP switch
                first = problem.exceptions[0] if isinstance(problem, ExceptionGroup) else problem
                agent.mcp_error = f"{type(first).__name__}: {first}"
            yield

    def refuse(request):
        """Answer only the page that knows the key from the printed address. Returns the refusal, or None."""
        nonlocal refusal_logged
        if hmac.compare_digest(request.headers.get("x-tree-agent", "").encode(), key.encode()):
            return None
        if not refusal_logged:  # only the first one is written down, so a flood of requests cannot fill the log
            refusal_logged = True
            agent.store.log("unknown", request.url.path, "denied", note="Later refusals in this run are not logged.")
        return JSONResponse({"error": "Open the page with the address printed in the server's terminal."}, 403)

    async def status(request):
        return refuse(request) or JSONResponse({
            "candidate_id": config.candidate_id,
            "model": brain.model_name(),
            "has_key": brain.has_key() or agent.model is not None,
            "mcp": {"connected": agent.mcp is not None, "error": agent.mcp_error},
            "reviewer": agent.reviewer,
            "review_layer": config.edit_url,
            # The layers are private, so the map draws the review view with the server's sign-in.
            # The page has no code that edits.
            "layer_token": agent.token,
            "fields": config.fields,  # name in the brief -> name in the layer
        })

    async def chat(request):
        refused = refuse(request)
        if refused:
            return refused
        body = await request.json()
        text = str(body.get("message") or "").strip()
        if not text or len(text) > 4000:
            return JSONResponse({"error": "Type a question of up to 4000 characters."}, 400)

        async def events():
            asked = agent.ask(str(body.get("chat") or "main"), text, bool(body.get("mcp")))
            async with aclosing(asked):  # when the page goes away, the loop is told at once
                async for event in asked:
                    yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    async def decision(request):
        """Approve or decline a card. On Approve, the server saves the one field and checks it."""
        refused = refuse(request)
        if refused:
            return refused
        body = await request.json()
        try:
            return JSONResponse(agent.decide(request.path_params["id"], body.get("accept") is True,
                                             str(body.get("value") or ""), str(body.get("evidence") or "")))
        except (ValueError, ArcGISError) as problem:
            return JSONResponse({"error": str(problem)}, 400)

    routes = [Route("/api/status", status),
              Route("/api/chat", chat, methods=["POST"]),
              Route("/api/approvals/{id}/decision", decision, methods=["POST"])]
    if PAGE.is_dir():
        routes.append(Mount("/", StaticFiles(directory=PAGE, html=True)))
    app = Starlette(routes=routes, lifespan=lifespan, middleware=[
        Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])])
    app.state.key = key
    return app


def run(config, token, reviewer):
    """Start the page's server with the ArcGIS sign-in made in __main__.py."""
    app = build_app(config, Agent(config, token=token, reviewer=reviewer))
    # The key after # is not sent to any server. The page keeps it and shows it on each request.
    port = PORT if PAGE.is_dir() else 5173
    print(f"\nTree review assistant, model {brain.model_name()}."
          f"\nOpen   http://127.0.0.1:{port}/#{app.state.key}")
    if not PAGE.is_dir():
        print("       (start the page first: cd web, then npm run dev)")
    if not brain.has_key():
        print("GEMINI_API_KEY is missing from the .env file, so the assistant cannot answer yet.")
    print("Press Ctrl+C to stop.\n", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning", headers=HEADERS)
