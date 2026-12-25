"""The web server behind the chat and map page. Run: python -m tree_mcp web

It keeps the model's API key and the ArcGIS sign-in: the page gets neither. It starts the MCP server as its own
program and talks to it as an MCP client, runs the agent loop, passes its events to the page and reads the trees
for the page's map. When the reviewer names a web map of their own, the page's map reads its layers through
this server too, and only reads pass (webmap.py). It listens only on this computer and answers only its own
page: its requests carry a header that a page of another site cannot send. With the page key switched on in
the config, it answers only the page that was opened with the address it prints.
"""
import hmac
import json
import os
import secrets
import socket
import sys
import threading
import webbrowser
from contextlib import AsyncExitStack, aclosing, asynccontextmanager
from urllib.parse import parse_qsl, urlsplit

import uvicorn
from mcp import Client, StdioServerParameters
from mcp.types import Implementation
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import brain
from .agent import APP_TOOLS, Agent
from .arcgis import ArcGISError
from .config import ROOT
from .webmap import WebMap

PORT = 8787
PAGE = ROOT / "web" / "dist"  # the built page, made by: npm run build
OPENS_AFTER = 1  # seconds after the start at which the page is opened in the browser
# Sent with every answer: no guessing of file types, no framing by another page, no caching, and no referrer
# to the other sites the page loads from, such as the basemap.
HEADERS = [("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
           ("Content-Security-Policy", "frame-ancestors 'none'"), ("Cache-Control", "no-store")]


def mcp_server(config, token):
    """How to start the MCP server. It gets the sign-in to read with. It gets none of the keys in .env."""
    env = {"PYTHONPATH": str(ROOT), "TREE_AGENT_CONFIG": str(config.path)}
    if token:
        env["TREE_READ_TOKEN"] = token
    if os.environ.get("TREE_AGENT_DATA"):
        env["TREE_AGENT_DATA"] = os.environ["TREE_AGENT_DATA"]
    return StdioServerParameters(command=sys.executable, args=["-m", "tree_mcp", "server"], env=env)


def listed(tool, **more):
    """A tool as the page's window about MCP lists it: its name, what it does and what it takes."""
    return {"name": tool["name"], "description": tool["description"],
            "inputs": list(tool["parameters"].get("properties") or {}), **more}


def own_page(request):
    """Does this request come from the page this server serves? A browser names the page that asks: a page of
    another site, or of another program on this computer, is not this one. Used when the page key is off."""
    origin = request.headers.get("origin")
    if origin is None:  # a browser leaves it out of a plain read from the same address
        return request.headers.get("sec-fetch-site", "same-origin") == "same-origin"
    # The page's own address, or the address of the page while it is being built (npm run dev).
    return urlsplit(origin).netloc in (request.headers.get("host"), "127.0.0.1:5173", "localhost:5173")


def build_app(config, agent, key=None, webmap=None):
    # The page key is a lock the config switches on: with it, only a page opened with the address this server
    # prints is answered. Without it this computer is trusted, and a request only has to come from the
    # server's own page. key: for the tests, a key of their own.
    if key is None:
        key = secrets.token_urlsafe(16) if config.page_key else ""
    webmap = webmap or WebMap(config)
    # The page's map shows a key of its own in every address it asks for. It opens the map's layers and
    # nothing else: an address copied from the browser cannot answer a card.
    map_key = secrets.token_urlsafe(16)
    refusal_logged = False
    denied = set()  # addresses the page's map asked for and was refused, already in the log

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
            if not webmap.opened:  # run() opens it before the server starts, to say in the terminal how it went
                await run_in_threadpool(webmap.open, agent.token)
            yield

    def refuse(request, shown=None):
        """Answer only the page. With the page key: the one that knows the key from the printed address.
        Without it: the one this server serves, which shows the page's header. Returns the refusal, or None.
        shown: the key the request shows, when it is not in the X-Tree-Agent header."""
        nonlocal refusal_logged
        shown = request.headers.get("x-tree-agent", "") if shown is None else shown
        if hmac.compare_digest(shown.encode(), key.encode()) if key else bool(shown) and own_page(request):
            return None
        if not refusal_logged:  # only the first one is written down, so a flood of requests cannot fill the log
            refusal_logged = True
            agent.store.log("unknown", request.url.path, "denied", note="Later refusals in this run are not logged.")
        return JSONResponse({"error": "Open the page with the address printed in the server's terminal."}, 403)

    async def status(request):
        return refuse(request) or JSONResponse({
            "candidate_id": config.candidate_id,
            "maker": brain.maker_name(),
            "model": brain.model_name(),
            "fallback": brain.fallback_name(),  # the model that is asked when the first is busy, or ""
            "has_key": brain.has_key() or agent.model is not None,
            "mcp": {"connected": agent.mcp is not None, "error": agent.mcp_error,
                    "tools": [listed(tool, reads_only=tool["name"] in agent.reads_only)
                              for tool in agent.mcp_tools]},
            "app_tools": [listed(tool) for tool in APP_TOOLS],
            "reviewer": agent.reviewer,
            # None: the page shows its built-in map. door: where its map reads the web map's layers.
            "map": {**webmap.shown(), "door": f"/api/arcgis/{map_key}"} if webmap.shown() else None,
            "map_problem": webmap.problem,
        })

    async def own_map(request):
        """The reviewer's web map, as this server read it. The page builds its map from this description."""
        if not webmap.data:
            return refuse(request) or JSONResponse({"error": "No web map is set."}, 404)
        return refuse(request) or JSONResponse(webmap.data)

    async def arcgis(request):
        """The page's map reads the layers of the web map through here. The map component cannot add a
        header, so the map's key is in the address, and the address ArcGIS is asked for comes after the
        question mark. webmap.py decides what passes: the description of a layer, and query."""
        if not hmac.compare_digest(request.path_params["key"].encode(), map_key.encode()):
            return refuse(request, "")
        address = request.url.query
        try:
            params = parse_qsl(urlsplit(address).query, keep_blank_values=True)
            if request.method == "POST":
                sent = await request.body()
                if len(sent) > 1_000_000:
                    return JSONResponse({"error": {"code": 413, "message": "The request is too large."}}, 413)
                params += parse_qsl(sent.decode("utf-8", "replace"), keep_blank_values=True)
            code, kind, body = await run_in_threadpool(webmap.read, address, params, agent.token)
        except (PermissionError, ValueError) as problem:  # ValueError: an address that cannot be read at all
            where = address.split("?")[0][:300]
            if where not in denied and len(denied) < 200:  # each address once, and a flood cannot fill the log
                denied.add(where)
                agent.store.log("page", "map", "denied", address=where)
            said = str(problem) if isinstance(problem, PermissionError) else "This is not an address."
            return JSONResponse({"error": {"code": 403, "message": said, "details": []}}, 403)
        except ArcGISError as problem:
            return JSONResponse({"error": {"code": 502, "message": str(problem), "details": []}}, 502)
        return Response(body, code, media_type=kind)

    async def trees(request):
        """The trees for the page's map, read here. The ArcGIS sign-in never goes to the page."""
        refused = refuse(request)
        if refused:
            return refused
        try:
            return JSONResponse(await run_in_threadpool(agent.trees))  # a slow read does not hold up the chat
        except ArcGISError as problem:
            return JSONResponse({"error": str(problem)}, 502)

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
            # The answer is yes or no. Nothing else a page sends is read: what is saved is the proposal's value.
            return JSONResponse(agent.decide(request.path_params["id"], body.get("accept") is True))
        except (ValueError, ArcGISError) as problem:
            return JSONResponse({"error": str(problem)}, 400)

    routes = [Route("/api/status", status),
              Route("/api/trees", trees),
              Route("/api/webmap", own_map),
              Route("/api/arcgis/{key}", arcgis, methods=["GET", "POST"]),
              Route("/api/chat", chat, methods=["POST"]),
              Route("/api/approvals/{id}/decision", decision, methods=["POST"])]
    if PAGE.is_dir():
        routes.append(Mount("/", StaticFiles(directory=PAGE, html=True)))
    app = Starlette(routes=routes, lifespan=lifespan, middleware=[
        Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])])
    app.state.key = key
    return app


def check_port():
    """Stop with a plain sentence when another program, such as an earlier start, holds the port."""
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", PORT))
        except OSError:
            raise SystemExit(f"Port {PORT} is in use. Is the server already running in another terminal?") from None


def open_page(address):
    """Open the page in the reviewer's browser, so nobody has to copy an address that ends in a key.
    Where there is no browser the server runs on: the address is in the terminal."""
    try:
        webbrowser.open(address)
    except Exception:
        pass


def run(config, token, reviewer):
    """Start the page's server with the ArcGIS sign-in made in __main__.py."""
    webmap = WebMap(config)
    webmap.open(token)
    if webmap.data:
        print(f"The page's map is your web map '{webmap.title}'. Its layers are read through this server.")
    elif webmap.problem:
        print(f"WARNING: {webmap.problem}\nThe page shows its built-in map instead.")
    app = build_app(config, Agent(config, token=token, reviewer=reviewer), webmap=webmap)
    # With the page key on, the address ends in #key. That part is not sent to any server: the page keeps it
    # and shows it on each request.
    port = PORT if PAGE.is_dir() else 5173
    other = f" ({brain.fallback_name()} when it is busy)" if brain.fallback_name() else ""
    address = f"http://127.0.0.1:{port}/" + (f"#{app.state.key}" if app.state.key else "")
    print(f"\nTree review assistant, model {brain.model_name()} of {brain.maker_name()}{other}."
          f"\nOpen   {address}")
    if not PAGE.is_dir():
        print("       (start the page first: cd web, then npm run dev)")
    elif app.state.key:
        # The key is new at every start. The page is opened from here, so nobody has to copy it.
        print("       (it opens in your browser by itself: the key after # is new at every start)")
        opener = threading.Timer(OPENS_AFTER, open_page, [address])
        opener.daemon = True
        opener.start()
    if not brain.has_key():
        print("The .env file has no GEMINI_API_KEY and no DEEPSEEK_API_KEY, so the assistant cannot answer yet.")
    print("Press Ctrl+C to stop.\n", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning", headers=HEADERS)
