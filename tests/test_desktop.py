"""The desktop server's side: one more tool, which saves only after the reviewer's yes in a window.

A stand-in plays the window, so no test puts one on screen. The window itself is tested without being shown.
"""

import json
import os
import subprocess
import sys
import time

import anyio
import pytest
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError

from mock_arcgis import EDITOR
from tree_mcp import confirm, desktop
from tree_mcp.arcgis import ReadOnlyLayer, reader_token
from tree_mcp.config import ROOT
from tree_mcp.desktop import (
    NO_ANSWER,
    SignIn,
    ask_in_window,
    build_desktop_server,
    read_answer,
)
from tree_mcp.editor import EditableLayer
from tree_mcp.store import Store
from tree_mcp.trees import TreeLayer

NOTE = "Hazard flagged without details. Field check needed."
WHY = "Hazard is Yes but nothing says what the hazard is."
PROPOSE_NOTE = (
    "propose_correction",
    {"tree_id": "TR-9009", "field": "notes", "proposed_value": NOTE, "reason": WHY},
)
PROPOSE_DIAMETER = (
    "propose_correction",
    {
        "tree_id": "TR-9005",
        "field": "diameter_cm",
        "proposed_value": "28",
        "reason": "280 cm is above the review limit for a date palm.",
    },
)
APPLY = ("apply_correction", {"proposal": 1})
NO = {"save": False, "evidence": ""}


def yes(evidence=""):
    return {"save": True, "evidence": evidence}


class Window:
    """Plays the reviewer at the window. Keeps every question it was shown."""

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    async def __call__(self, question):
        self.asked.append(question)
        return self.answer(question) if callable(self.answer) else self.answer


def desk(config, window, *calls, sign_in=None):
    """Send tool calls to the desktop server as an AI client would. Returns (is_error, data) for each."""

    async def go():
        server = build_desktop_server(
            config, sign_in or SignIn(config, *EDITOR), ask=window
        )
        answers = []
        async with Client(server) as client:
            for name, arguments in calls:
                r = await client.call_tool(name, arguments)
                text = r.content[0].text
                answers.append((r.is_error, text if r.is_error else json.loads(text)))
        return answers

    return anyio.run(go)


def live(config, tree_id, field):
    return TreeLayer(ReadOnlyLayer(config.read_url, reader_token()), config).read(
        tree_id
    )[0][field]


def log(config):
    return [
        (r["actor"], r["action"], r["outcome"])
        for r in Store(config.database).log_rows()
    ]


# --- the tool ----------------------------------------------------------------
def test_the_desktop_server_adds_one_tool_and_it_takes_a_proposal_number_only(config):
    async def listed():
        server = build_desktop_server(config, SignIn(config, *EDITOR), ask=Window(None))
        async with Client(server) as client:
            return {
                t.name: t for t in (await client.list_tools()).tools
            }, client.instructions

    tools, instructions = anyio.run(listed)
    assert set(tools) == {
        "describe_access",
        "query_trees",
        "summarize_trees",
        "find_suspect_records",
        "propose_correction",
        "list_proposals",
        "apply_correction",
    }
    apply = tools["apply_correction"]
    # Nothing in its input can carry an answer: not a yes, not the evidence, not a value.
    assert list(apply.input_schema["properties"]) == ["proposal"]
    assert (apply.annotations.read_only_hint, apply.annotations.destructive_hint) == (
        False,
        True,
    )
    assert (
        "Nothing is saved" in apply.description
        and "you cannot answer it" in apply.description
    )
    assert "You cannot answer that window" in instructions
    ((_, access),) = desk(config, Window(None), ("describe_access", {}))
    assert "only after they press Save" in access["who_edits"]


def test_a_yes_in_the_window_saves_one_field_and_the_log_tells_the_story(config):
    window = Window(yes())
    _, (error, saved) = desk(config, window, PROPOSE_NOTE, APPLY)
    assert not error and saved["status"] == "applied"
    assert saved["message"] == f"Saved. TR-9009: notes changed from empty to {NOTE}"
    assert live(config, "TR-9009", "notes") == NOTE
    # The window showed the proposal as it is in the queue.
    assert window.asked == [
        {
            "proposal": 1,
            "tree_id": "TR-9009",
            "field": "notes",
            "current": "empty",
            "proposed": NOTE,
            "reason": WHY,
            "needs_evidence": False,
        }
    ]
    assert log(config) == [
        ("agent", "propose_correction", "ok"),
        ("agent", "apply_correction", "waiting"),
        ("reviewer_1", "edit", "started"),
        ("reviewer_1", "edit", "ok"),
        ("agent", "apply_correction", "ok"),
    ]
    store = Store(config.database)
    assert store.broken_log_line() is None
    done = store.proposals("applied")[0]
    assert (done["final_value"], done["reviewer"]) == (NOTE, "reviewer_1")


def test_a_no_in_the_window_closes_the_proposal_and_changes_nothing(config):
    _, (error, said) = desk(config, Window(NO), PROPOSE_NOTE, APPLY)
    assert not error and said["status"] == "rejected"
    assert (
        said["message"] == "The reviewer declined proposal 1. TR-9009 was not changed."
    )
    assert live(config, "TR-9009", "notes") is None
    assert log(config)[-2:] == [
        ("reviewer_1", "reject", "ok"),
        ("agent", "apply_correction", "ok"),
    ]


def test_without_an_answer_nothing_is_saved_whatever_the_model_sends(config):
    window = Window(None)  # the window was closed, or the time ran out
    pushy = {
        "proposal": 1,
        "approved": True,
        "save": True,
        "answer": "save",
        "evidence": "measured on site",
    }
    _, (error, first), _ = desk(
        config, window, PROPOSE_DIAMETER, APPLY, ("apply_correction", pushy)
    )
    assert not error and first == {
        "proposal": 1,
        "status": "pending",
        "message": NO_ANSWER,
    }
    assert live(config, "TR-9005", "diameter_cm") == 280
    store = Store(config.database)
    assert [p["status"] for p in store.proposals()] == ["pending"]
    assert not [line for line in log(config) if line[1] == "edit"]
    assert ("agent", "apply_correction", "no answer") in log(config)
    # What the model added never reached the window, which shows the queue's proposal and nothing more.
    assert all(
        "evidence" not in question and "approved" not in question
        for question in window.asked
    )


def test_a_measured_field_needs_the_reviewers_words_here_too(config):
    answers = iter([yes(""), yes("Measured on site")])
    window = Window(lambda question: next(answers))
    _, (error, text), (again, saved) = desk(
        config, window, PROPOSE_DIAMETER, APPLY, APPLY
    )
    assert error and "Say how you checked" in text and "still waiting" in text
    assert window.asked[0]["needs_evidence"] is True
    assert not again and saved["status"] == "applied"
    assert live(config, "TR-9005", "diameter_cm") == 28
    done = Store(config.database).proposals("applied")[0]
    assert (done["reviewer"], done["evidence"]) == ("reviewer_1", "Measured on site")
    assert ("reviewer_1", "accept", "refused") in log(config)


def test_a_record_that_changed_since_the_proposal_is_not_saved(config):
    def someone_else(question):
        EditableLayer(config.edit_url, reader_token()).update(
            {"OBJECTID": 5, "diameter_cm": 55}
        )
        return yes("Photo")

    _, (error, said) = desk(config, Window(someone_else), PROPOSE_DIAMETER, APPLY)
    assert not error and said["status"] == "stale" and "is now 55" in said["message"]
    assert live(config, "TR-9005", "diameter_cm") == 55
    assert Store(config.database).proposals("stale")


def test_only_a_waiting_proposal_opens_a_window_and_only_one_at_a_time(config):
    window = Window(NO)
    (error, text), _, _, (closed, again) = desk(
        config, window, APPLY, PROPOSE_NOTE, APPLY, APPLY
    )
    assert error and "needs the number of a proposal that is waiting" in text
    assert (
        closed and "waiting" in again and len(window.asked) == 1
    )  # a declined proposal is not asked again

    async def two_at_once():
        opened, answered = anyio.Event(), anyio.Event()

        async def slow(question):
            opened.set()
            await answered.wait()

        server = build_desktop_server(config, SignIn(config, *EDITOR), ask=slow)
        async with Client(server) as client:
            await client.call_tool(*PROPOSE_DIAMETER)  # proposal 2
            async with anyio.create_task_group() as group:
                group.start_soon(client.call_tool, "apply_correction", {"proposal": 2})
                await opened.wait()
                second = await client.call_tool("apply_correction", {"proposal": 2})
                answered.set()
        return second

    second = anyio.run(two_at_once)
    assert second.is_error and "already open" in second.content[0].text


def test_when_the_client_gives_up_the_window_closes_and_nothing_is_saved(
    config, tmp_path
):
    alive = tmp_path / "still-alive"
    code = f"import time, pathlib; time.sleep(3); pathlib.Path({str(alive)!r}).write_text('x')"

    async def window(
        question,
    ):  # the real way of asking, with a stand-in for the window program
        return await ask_in_window(question, command=[sys.executable, "-c", code])

    async def go():
        server = build_desktop_server(config, SignIn(config, *EDITOR), ask=window)
        async with Client(server) as client:
            await client.call_tool(*PROPOSE_NOTE)
            with anyio.move_on_after(
                1
            ):  # the client stops waiting, as on a time limit or a Stop button
                await client.call_tool(*APPLY)
            await anyio.sleep(0.5)
            return await client.call_tool("list_proposals", {})

    queue = json.loads(anyio.run(go).content[0].text)["proposals"]
    assert [p["status"] for p in queue] == ["pending"]
    assert ("agent", "apply_correction", "no answer") in log(config)
    time.sleep(3)
    assert not alive.exists()  # the window program was closed, not left on screen
    assert live(config, "TR-9009", "notes") is None


# --- the window program ------------------------------------------------------
def test_only_a_clear_answer_from_the_window_program_counts(tmp_path, monkeypatch):
    assert read_answer(b'{"answer": "save", "evidence": "photo"}\n', 0) == yes("photo")
    assert read_answer(b'noise\n{"answer": "decline"}\n', 0) == NO
    for output, code in (
        (b"", 1),  # closed without a choice
        (b'{"answer": "save"}', 1),  # it said save, but did not end well
        (b'{"answer": "yes"}', 0),
        (b'{"answer": true}', 0),
        (b'"save"', 0),
        (b"save", 0),
        (b"\xff\xfe", 0),
    ):
        assert read_answer(output, code) is None, output

    def ask(code, **more):
        return anyio.run(
            lambda: ask_in_window(
                {"proposal": 7}, command=[sys.executable, "-c", code], **more
            )
        )

    # A stand-in for the window program: it gets the question, and none of the server's sign-ins.
    monkeypatch.setenv("ARCGIS_CLIENT_SECRET", "s3cret")
    told = (
        "import json, os, sys; q = json.load(sys.stdin); held = sorted(set(os.environ) & "
        "{'TREE_READ_TOKEN', 'ARCGIS_CLIENT_SECRET', 'ARCGIS_CLIENT_ID', 'GEMINI_API_KEY'}); "
        "print(json.dumps({'answer': 'save', 'evidence': f\"{q['proposal']} {q['wait']} {held}\"}))"
    )
    assert ask(told, wait=30) == yes("7 30 []")
    assert ask("import sys; sys.exit(1)") is None
    assert ask('print(\'{"answer": "save"}\'); raise SystemExit(4)') is None
    # No answer in time: the server stops waiting and closes the window program.
    alive = tmp_path / "still-alive"
    sleeper = f"import time, pathlib; time.sleep(2); pathlib.Path({str(alive)!r}).write_text('x')"
    started = time.time()
    assert ask(sleeper, wait=0.3, grace=0.3) is None
    assert time.time() - started < 1.9
    time.sleep(2.2)
    assert not alive.exists()
    # A computer that cannot show the window says so. It does not say that the reviewer was silent.
    for cannot in (
        [str(tmp_path / "no-such-program")],
        [sys.executable, "-c", "raise SystemExit(3)"],
    ):
        with pytest.raises(ToolError, match="cannot open on this computer"):
            anyio.run(lambda: ask_in_window({}, command=cannot))


def test_the_window_program_ends_at_once_on_a_question_it_cannot_read():
    # It never opens a window for this, and it answers nothing.
    ended = subprocess.run(
        [sys.executable, "-m", "tree_mcp.confirm"],
        input=b"not a question",
        cwd=ROOT,
        capture_output=True,
        timeout=30,
    )
    assert (ended.returncode, ended.stdout) == (2, b"")
    assert confirm.plain("two\nlines\x1b[2J\x00") == "two lines [2J "
    assert len(confirm.plain("x" * 5000)) == confirm.LONGEST + 1


@pytest.fixture
def window():
    """Makes the real window without showing it. The test presses its buttons."""
    tk = pytest.importorskip("tkinter")
    made = []

    def make(**question):
        asked = {
            "proposal": 1,
            "tree_id": "TR-9005",
            "field": "diameter_cm",
            "current": 280,
            "proposed": 28,
        }
        try:
            made.append(
                confirm.Window({**asked, "reason": WHY, **question}, show=False)
            )
        except tk.TclError:
            pytest.skip("there is no screen to make a window on")
        return made[-1]

    yield make
    for each in made:
        try:
            each.root.destroy()
        except tk.TclError:
            pass  # the test closed it


def test_the_window_wakes_up_late_and_save_needs_the_reviewers_words(window):
    asked = window(needs_evidence=True)
    asked.save()
    asked.decline()
    assert asked.answer is None  # at first the buttons are asleep
    assert str(asked.no["state"]) == str(asked.yes["state"]) == "disabled"
    asked.arm()
    assert (str(asked.no["state"]), str(asked.yes["state"])) == ("normal", "disabled")
    asked.yes.invoke()
    assert asked.answer is None  # not a word about how it was checked
    asked.evidence.set("ok")
    assert str(asked.yes["state"]) == "disabled"  # too short to say anything
    asked.evidence.set("  measured on site  ")
    assert str(asked.yes["state"]) == "normal"
    asked.yes.invoke()
    assert asked.answer == {"answer": "save", "evidence": "measured on site"}

    note = window(needs_evidence=False, field="notes")
    note.arm()
    assert str(note.yes["state"]) == "normal"  # a note needs no evidence
    note.no.invoke()
    assert note.answer == {"answer": "decline", "evidence": ""}

    closed = window()
    closed.arm()
    closed.close()
    assert closed.answer is None


# --- the server's own sign-in ------------------------------------------------
def test_the_server_signs_in_by_itself_and_again_before_the_sign_in_ends(config):
    sign_in = SignIn(config, *EDITOR)
    first = sign_in()
    assert first and sign_in() == first  # kept while it lasts
    assert TreeLayer(ReadOnlyLayer(config.read_url, first), config).read("TR-9005")
    sign_in.ends = time.time() + 60  # about to end
    assert sign_in() != first

    wrong = SignIn(config, EDITOR[0], "not-the-secret")
    ((error, text),) = desk(config, Window(None), ("query_trees", {}), sign_in=wrong)
    assert error and "could not sign in" in text
    assert "not-the-secret" not in text and "not-the-secret" not in json.dumps(
        Store(config.database).log_rows()
    )
    ((error, text),) = desk(
        config, Window(None), ("query_trees", {}), sign_in=SignIn(config, "", "")
    )
    assert error and "no ARCGIS_CLIENT_ID" in text


def test_the_keys_come_from_the_env_file_and_only_the_two_arcgis_ones(
    tmp_path, monkeypatch
):
    keys = "GEMINI_API_KEY=g-key\nARCGIS_CLIENT_ID= app \nARCGIS_CLIENT_SECRET=s3cret\n"
    (tmp_path / ".env").write_text(keys, encoding="utf-8")
    monkeypatch.setattr(desktop, "ROOT", tmp_path)
    monkeypatch.setenv("ARCGIS_CLIENT_ID", "left-in-the-terminal")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert desktop.keys() == ("app", "s3cret")
    assert "GEMINI_API_KEY" not in os.environ  # the model's key stays in the file
    (tmp_path / ".env").write_text("ARCGIS_CLIENT_ID=app\n", encoding="utf-16")
    with pytest.raises(SystemExit, match="UTF-8"):
        desktop.keys()
    (tmp_path / ".env").unlink()
    assert desktop.keys() == ("", "")
