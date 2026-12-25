"""The MCP server for a desktop AI client, such as Claude Desktop. Run: python -m tree_mcp desktop

It is the server of server.py with one more tool, apply_correction. That tool cannot save by itself. It opens a
window on the reviewer's screen (confirm.py, a program of its own) and waits. Only when the reviewer presses Save
there does it call editor.py, which runs the same checks as after a card in the web page.

The model cannot see the window or press its buttons, and it cannot pass the answer in: the tool takes a proposal
number and nothing else. A desktop client may also ask before it runs a tool. That is the client's own question,
which a person can switch off. The window is the server's, and nothing switches it off.

This server signs in to ArcGIS by itself, with the client ID and secret in .env, and renews the sign-in.
"""
import json
import os
import subprocess
import sys
import time
from typing import Annotated

import anyio
from dotenv import dotenv_values
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from .arcgis import ArcGISError, app_token
from .config import ROOT
from .editor import decide
from .server import build_server
from .store import Store
from .trees import NEEDS_EVIDENCE, shown

HOURS = 8    # how long one sign-in lasts. The server gets a new one by itself.
WAIT = 180   # seconds the window waits for the reviewer
WINDOW = [sys.executable, "-m", "tree_mcp.confirm"]
# The window is given no sign-in and no key: these are left out of what it inherits.
KEPT_BACK = ("TREE_READ_TOKEN", "ARCGIS_CLIENT_ID", "ARCGIS_CLIENT_SECRET", "GEMINI_API_KEY", "DEEPSEEK_API_KEY")
# What the tool tells a client about itself: it changes data outside this computer. A label, not the lock.
SAVES = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True)
NO_ANSWER = "The reviewer did not answer. Nothing was changed, and the proposal is still waiting."
NO_WINDOW = ("The confirmation window cannot open on this computer: it needs a screen and Python's tkinter. "
             "Nothing was changed, and the proposal is still waiting. It can be approved in the web page.")


def keys():
    """The ArcGIS client ID and secret, read from .env and from nowhere else. The other keys in that file are
    not taken into this program."""
    try:
        values = dotenv_values(ROOT / ".env")
    except ValueError:  # not UTF-8: Windows PowerShell's ">" writes UTF-16
        raise SystemExit("The .env file is not saved as UTF-8. Save it again as UTF-8.") from None
    return (values.get("ARCGIS_CLIENT_ID") or "").strip(), (values.get("ARCGIS_CLIENT_SECRET") or "").strip()


class SignIn:
    """The server's own ArcGIS sign-in: made at the first tool call, and made again shortly before it ends."""

    def __init__(self, config, client_id, secret):
        self.portal, self.client_id, self.secret = config.portal, client_id, secret
        self.token, self.ends = None, 0

    def __call__(self):
        if self.token and time.time() < self.ends - 300:
            return self.token
        if not (self.client_id and self.secret):
            raise ArcGISError("The .env file has no ARCGIS_CLIENT_ID and ARCGIS_CLIENT_SECRET. This server signs "
                              "in to ArcGIS with them.")
        try:
            self.token, self.ends = app_token(self.portal, self.client_id, self.secret, HOURS * 60)
        except ArcGISError as problem:
            # ArcGIS's own words go to the model and the log: neither key may ride along.
            said = str(problem).replace(self.secret, "(secret)").replace(self.client_id, "(client ID)")
            raise ArcGISError(f"The app could not sign in to ArcGIS. Check the client ID and secret in .env. "
                              f"({said})") from None
        return self.token


def read_answer(output, code):
    """What the window program said. Only a clear answer counts: anything else is no answer."""
    try:
        said = json.loads(output.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError, UnicodeDecodeError):
        return None
    if code != 0 or not isinstance(said, dict) or said.get("answer") not in ("save", "decline"):
        return None
    return {"save": said["answer"] == "save", "evidence": str(said.get("evidence") or "")[:300]}


async def ask_in_window(question, wait=WAIT, command=None, grace=10):
    """Show the question in a window on this computer and wait for the reviewer.

    Returns {"save": True or False, "evidence": text}. Returns None when there is no answer: the window was
    closed or the time ran out. When the client gives up on the call, the window is closed too. The window
    closes itself after `wait` seconds, and `grace` seconds later this stops waiting.
    Raises ToolError when this computer cannot show the window at all.
    """
    kept = {name: value for name, value in os.environ.items() if name not in KEPT_BACK}
    try:
        # A program of its own: it has no part in the conversation, and it is given nothing but the question.
        # CREATE_NO_WINDOW keeps a black console window from opening beside it on Windows.
        window = subprocess.Popen(command or WINDOW, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, cwd=ROOT, env={**kept, "PYTHONPATH": str(ROOT)},
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as problem:
        raise ToolError(NO_WINDOW) from problem
    asked = json.dumps({**question, "wait": wait}).encode("utf-8")
    try:
        with anyio.move_on_after(wait + grace):
            output, _ = await anyio.to_thread.run_sync(window.communicate, asked, abandon_on_cancel=True)
            if window.returncode == 3:  # confirm.NO_WINDOW
                raise ToolError(NO_WINDOW)
            return read_answer(output, window.returncode)
        return None
    finally:
        if window.poll() is None:
            window.kill()


def build_desktop_server(config, sign_in, ask=ask_in_window):
    """The six tools of server.py and apply_correction. ask(question) shows the question to the reviewer."""
    mcp = build_server(config, sign_in, desktop=True)
    store = Store(config.database)
    asking = set()  # the proposal whose window is open now

    @mcp.tool(annotations=SAVES)
    async def apply_correction(
        proposal: Annotated[int, Field(description="The number that propose_correction gave")],
    ) -> dict:
        """Ask the reviewer to save one waiting proposal to the layer.

        A window opens on the reviewer's screen with the record, the change and your reason. Nothing is saved
        unless they press Save there, and you cannot answer it. Use it only after propose_correction gave you a
        proposal number, and only when the user asked to save or apply the change. It waits for the reviewer,
        for up to three minutes.
        """
        waiting = next((p for p in store.proposals("pending") if p["id"] == proposal), None)
        if waiting is None:
            raise ToolError("apply_correction needs the number of a proposal that is waiting. Check list_proposals.")
        if asking:
            raise ToolError("A window is already open on the reviewer's screen. Wait for their answer.")
        tree_id, field = waiting["tree_id"], waiting["field"]
        asking.add(proposal)
        store.log("agent", "apply_correction", "waiting", proposal=proposal, tree_id=tree_id, field=field,
                  asked_in="window")
        try:
            # The window is built from the proposal in the queue, not from what the model says now.
            answer = await ask({"proposal": proposal, "tree_id": tree_id, "field": field,
                                "current": shown(waiting["current_value"]), "proposed": waiting["proposed_value"],
                                "reason": waiting["reason"], "needs_evidence": field in NEEDS_EVIDENCE})
        except BaseException:  # the client gave up on the call, or the server is stopping
            store.log("agent", "apply_correction", "no answer", proposal=proposal)
            raise
        finally:
            asking.discard(proposal)
        if answer is None:
            store.log("agent", "apply_correction", "no answer", proposal=proposal)
            return {"proposal": proposal, "status": "pending", "message": NO_ANSWER}

        def answered():
            return decide(config, store, sign_in(), config.reviewer, waiting, answer["save"],
                          str(waiting["proposed_value"]), answer["evidence"])
        try:
            status, message = await anyio.to_thread.run_sync(answered)
        except (ValueError, ArcGISError) as problem:
            raise ToolError(f"Not saved. {problem} The proposal is still waiting.") from problem
        return {"proposal": proposal, "status": status, "message": message}

    return mcp


def run(config):
    if not config.edit_url:
        raise SystemExit("config.toml has no edit_url under [reviewer].")
    build_desktop_server(config, SignIn(config, *keys())).run()
