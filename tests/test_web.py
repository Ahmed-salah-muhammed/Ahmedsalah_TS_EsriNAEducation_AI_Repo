"""The chat page's side: the agent loop, the approval card and the web server.

A stand-in plays the model, so the tests need no API key. The test itself plays the reviewer.
"""

import itertools
import json
import threading
import time

import anyio
import pytest
import requests
import uvicorn
from mcp import Client

from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tree_agent import brain
from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tree_agent.agent import Agent
from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tests.mock_arcgis import (
    EDITOR,
    PERSON,
    READER,
)
from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tree_agent.arcgis import (
    REFERER,
    ArcGISError,
    ReadOnlyLayer,
    app_token,
    reader_token,
    signed_in_user,
    user_token,
)
from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tree_agent.brain import Call, Reply
from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tree_agent.config import ROOT
from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tree_agent.editor import EditableLayer
from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tree_agent.server import build_server
from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tree_agent.trees import TreeLayer
from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tree_agent.web import (
    HEADERS,
    PORT,
    build_app,
    mcp_server,
)

NOTE = "Hazard flagged without details. Field check needed."
MCP_TOOLS = {
    "describe_access",
    "query_trees",
    "summarize_trees",
    "find_suspect_records",
    "propose_correction",
    "list_proposals",
}
numbers = itertools.count(1)


class Script:
    """Stands in for Gemini: gives the next prepared answer and remembers what it was sent."""

    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    async def reply(self, history, tools, instructions):
        self.seen.append(
            {
                "tools": [t["name"] for t in tools],
                "instructions": instructions,
                "history": list(history),
            }
        )
        return self.answers.pop(0)


def says(text):
    return Reply(
        steps=[{"type": "model_output", "content": [{"type": "text", "text": text}]}],
        text=text,
    )


def wants(name, **arguments):
    call = Call(f"call-{next(numbers)}", name, arguments)
    return Reply(
        steps=[
            {
                "type": "function_call",
                "id": call.id,
                "name": name,
                "arguments": arguments,
            }
        ],
        thoughts=[f"I need {name}."],
        calls=[call],
    )


def propose_note():
    return wants(
        "propose_correction",
        tree_id="TR-9009",
        field="notes",
        proposed_value=NOTE,
        reason="Hazard is Yes but nothing says what the hazard is.",
    )


def propose_diameter():
    return wants(
        "propose_correction",
        tree_id="TR-9005",
        field="diameter_cm",
        proposed_value="28",
        reason="280 cm is above the review limit for a date palm.",
    )


def make_agent(config, script, token=None, reviewer=None):
    """The agent as the web server builds it. With the app's sign-in, the config names the reviewer."""
    return Agent(config, model=script, token=token or reader_token(), reviewer=reviewer)


def talk(config, script, mcp=True, reviewer=None, token=None, name=None):
    """Ask one question with the MCP server connected. 'reviewer' is called when an approval card opens."""

    async def go():
        agent = make_agent(config, script, token, name)
        async with Client(build_server(config)) as client:
            await agent.use_mcp(client)
            events = []
            async for event in agent.ask("test", "Go.", mcp):
                events.append(event)
                if event["type"] == "approval" and reviewer:
                    reviewer(agent, event)
            return agent, events

    return anyio.run(go)


def live(config, tree_id, field):
    return TreeLayer(ReadOnlyLayer(config.read_url, reader_token()), config).read(
        tree_id
    )[0][field]


def of(events, kind):
    return [e for e in events if e["type"] == kind]


def log(agent):
    return [(r["actor"], r["action"], r["outcome"]) for r in agent.store.log_rows()]


# --- what the model may do --------------------------------------------------
def test_read_tools_run_without_asking(config):
    script = Script(
        wants("summarize_trees", group_by="district", conditions=["Poor"]),
        wants("show_on_map", tree_ids=["TR-9005", "nonsense"]),
        says("Degla has the most."),
    )
    agent, events = talk(config, script)
    assert [e["type"] for e in events] == [
        "thought",
        "tool",
        "tool_result",
        "thought",
        "tool",
        "map",
        "tool_result",
        "text",
        "done",
    ]
    assert json.loads(of(events, "tool_result")[0]["text"])["groups"]
    assert of(events, "map")[0]["tree_ids"] == ["TR-9005"]
    assert log(agent) == [
        ("reviewer_1", "ask", "ok"),
        ("agent", "summarize_trees", "ok"),
        ("agent", "show_on_map", "ok"),
    ]


def test_mcp_switch_decides_which_tools_the_model_gets(config):
    on, off = Script(says("Hello.")), Script(says("MCP is off."))
    talk(config, on)
    talk(config, off, mcp=False)
    assert set(on.seen[0]["tools"]) == MCP_TOOLS | {"apply_correction", "show_on_map"}
    assert off.seen[0]["tools"] == [] and "switched off" in off.seen[0]["instructions"]


def test_a_tool_that_is_not_on_the_list_is_refused(config):
    agent, events = talk(
        config,
        Script(wants("apply_edits", tree_id="TR-9005", diameter_cm=28), says("No.")),
    )
    assert of(events, "tool_result")[0]["failed"]
    assert live(config, "TR-9005", "diameter_cm") == 280
    assert ("agent", "apply_edits", "refused") in log(agent)


def test_apply_needs_a_proposal_that_is_waiting(config):
    agent, events = talk(
        config, Script(wants("apply_correction", proposal=7), says("There is none."))
    )
    assert not of(events, "approval") and of(events, "tool_result")[0]["failed"]


def test_a_model_error_is_shown_and_the_half_turn_is_forgotten(config):
    class Broken:
        async def reply(self, *_):
            raise brain.BrainError("No API key.")

    agent, events = talk(config, Broken())
    assert (
        of(events, "error")[0]["message"] == "No API key." and agent.chats["test"] == []
    )


# --- the approval card ------------------------------------------------------
def test_decline_changes_nothing_and_the_model_is_told(config):
    def reviewer(agent, card):
        assert agent.decide(card["id"], False)["status"] == "rejected"
        with pytest.raises(ValueError, match="closed"):  # one card, one answer
            agent.decide(card["id"], True, evidence="Photo")

    script = Script(
        propose_diameter(),
        wants("apply_correction", proposal=1),
        wants("list_proposals"),
        says("It was declined."),
    )
    agent, events = talk(config, script, reviewer=reviewer)
    assert live(config, "TR-9005", "diameter_cm") == 280
    assert agent.store.proposals("rejected")[0]["reviewer"] == "reviewer_1"
    assert "declined" in script.seen[2]["history"][-1]["result"]
    queue = json.loads(of(events, "tool_result")[-1]["text"])["proposals"][0]
    assert (
        queue["status"] == "rejected" and "reviewer" not in queue
    )  # the agent is not told who decided
    assert log(agent)[-3:] == [
        ("agent", "apply_correction", "waiting"),
        ("reviewer_1", "reject", "ok"),
        ("agent", "list_proposals", "ok"),
    ]


def test_approve_saves_one_field_and_the_log_says_so(config):
    def reviewer(agent, card):
        assert card["proposal"]["tree_id"] == "TR-9009" and not card["needs_evidence"]
        assert (
            live(config, "TR-9009", "notes") is None
        )  # nothing is saved before the answer
        answer = agent.decide(card["id"], True, value=NOTE)
        assert answer["status"] == "applied" and answer["message"].startswith("Saved.")

    script = Script(
        propose_note(), wants("apply_correction", proposal=1), says("Saved.")
    )
    agent, events = talk(config, script, reviewer=reviewer)
    assert live(config, "TR-9009", "notes") == NOTE
    assert of(events, "tool_result")[-1]["text"].startswith("Saved.")
    done = agent.store.proposals("applied")[0]
    assert (done["final_value"], done["reviewer"]) == (NOTE, "reviewer_1")
    assert log(agent) == [
        ("reviewer_1", "ask", "ok"),
        ("agent", "propose_correction", "ok"),
        ("agent", "apply_correction", "waiting"),
        ("reviewer_1", "edit", "started"),
        ("reviewer_1", "edit", "ok"),
    ]
    assert agent.store.broken_log_line() is None


def test_measured_field_needs_evidence_and_the_reviewer_can_save_another_value(config):
    def reviewer(agent, card):
        assert card["needs_evidence"]
        with pytest.raises(ValueError, match="how you checked"):
            agent.decide(card["id"], True, value="28")
        with pytest.raises(
            ValueError, match="empty"
        ):  # an emptied box is not the agent's value
            agent.decide(card["id"], True, value=" ", evidence="Measured on site")
        assert (
            agent.decide(card["id"], True, value="46.5", evidence="Measured on site")[
                "status"
            ]
            == "applied"
        )

    script = Script(
        propose_diameter(), wants("apply_correction", proposal=1), says("Done.")
    )
    agent, _ = talk(config, script, reviewer=reviewer)
    assert live(config, "TR-9005", "diameter_cm") == 46.5
    done = agent.store.proposals("applied")[0]
    assert (done["proposed_value"], done["final_value"], done["evidence"]) == (
        28.0,
        46.5,
        "Measured on site",
    )


def test_record_changed_after_the_proposal_is_not_saved(config):
    def reviewer(agent, card):
        EditableLayer(config.edit_url, reader_token()).update(
            {"OBJECTID": 5, "diameter_cm": 55}
        )  # someone else
        assert (
            agent.decide(card["id"], True, value="28", evidence="Photo")["status"]
            == "stale"
        )

    script = Script(
        propose_diameter(),
        wants("apply_correction", proposal=1),
        says("It had changed."),
    )
    agent, _ = talk(config, script, reviewer=reviewer)
    assert live(config, "TR-9005", "diameter_cm") == 55 and agent.store.proposals(
        "stale"
    )


def test_a_save_arcgis_refuses_is_logged_and_nothing_changes(config):
    def reviewer(agent, card):
        assert agent.decide(card["id"], True, value=NOTE)["status"] == "failed"

    # These credentials may read the layers, but they were not given the privilege to edit.
    script = Script(
        propose_note(), wants("apply_correction", proposal=1), says("It failed.")
    )
    agent, events = talk(
        config,
        script,
        reviewer=reviewer,
        token=app_token(config.portal, *READER, 60)[0],
    )
    assert live(config, "TR-9009", "notes") is None and agent.store.proposals("pending")
    assert of(events, "tool_result")[-1]["failed"] and log(agent)[-1] == (
        "reviewer_1",
        "edit",
        "error",
    )


def test_a_card_closes_when_the_page_goes_away(config):
    async def go():
        agent = make_agent(
            config, Script(propose_note(), wants("apply_correction", proposal=1))
        )
        async with Client(build_server(config)) as client:
            await agent.use_mcp(client)
            stream = agent.ask("test", "Go.", True)
            async for event in stream:
                if event["type"] == "approval":
                    break
            await stream.aclose()
            with pytest.raises(ValueError, match="closed"):
                agent.decide(event["id"], True, value=NOTE)
        return agent

    agent = anyio.run(go)
    assert (
        log(agent)[-1] == ("agent", "apply_correction", "no answer")
        and agent.approvals == {}
    )
    assert agent.store.proposals("pending") and live(config, "TR-9009", "notes") is None


def test_a_card_nobody_answers_closes_and_changes_nothing(config, monkeypatch):
    monkeypatch.setattr("tree_agent.agent.WAIT_SECONDS", 0.05)
    script = Script(
        propose_note(), wants("apply_correction", proposal=1), says("Nobody answered.")
    )
    agent, events = talk(config, script)
    assert "did not answer" in of(events, "approval_closed")[0]["message"]
    assert agent.store.proposals("pending") and log(agent)[-1] == (
        "agent",
        "apply_correction",
        "no answer",
    )


# --- the locks still hold ---------------------------------------------------
def test_the_only_code_that_edits_is_editor_py():
    for name in ("agent", "brain", "web"):
        assert "applyEdits" not in (ROOT / "tree_agent" / f"{name}.py").read_text(
            encoding="utf-8"
        )
    assert "applyEdits" in (ROOT / "tree_agent" / "editor.py").read_text(
        encoding="utf-8"
    )


# --- the two ways to sign in, and the keys ----------------------------------
def test_the_app_signs_in_with_its_client_id_and_secret(config):
    token, ends = app_token(config.portal, *EDITOR, 60)
    assert token and 3500 < ends - time.time() <= 3600
    with pytest.raises(ArcGISError, match="Invalid client_id or client_secret"):
        app_token(config.portal, EDITOR[0], "wrong-secret", 60)


def test_a_person_can_sign_in_instead_and_the_log_holds_their_name(config):
    token, ends = user_token(config.portal, *PERSON, 60)
    name = signed_in_user(config.portal, token)
    assert name == "reviewer_2" and 3500 < ends - time.time() <= 3600

    def reviewer(agent, card):
        assert agent.decide(card["id"], True, value=NOTE)["status"] == "applied"

    script = Script(
        propose_note(), wants("apply_correction", proposal=1), says("Saved.")
    )
    agent, _ = talk(config, script, reviewer=reviewer, token=token, name=name)
    assert live(config, "TR-9009", "notes") == NOTE
    assert agent.store.proposals("applied")[0]["reviewer"] == "reviewer_2"
    assert log(agent)[-1] == ("reviewer_2", "edit", "ok")
    with pytest.raises(ArcGISError, match="Unable to generate token"):
        user_token(config.portal, PERSON[0], "wrong-password", 60)


def test_a_persons_sign_in_is_tied_to_the_page_address():
    assert (
        REFERER == f"http://127.0.0.1:{PORT}"
    )  # so the page can draw the map with that sign-in


def test_the_keys_file_is_never_committed():
    assert ".env" in (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        assert (
            not line.strip() or line.startswith("#") or line.endswith("=")
        ), "the example holds names, not values"


def test_the_mcp_server_is_started_without_the_keys(config, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "a-key")
    monkeypatch.setenv("ARCGIS_CLIENT_SECRET", "a-secret")
    given = mcp_server(config, "the-token").env
    assert set(given) == {
        "PYTHONPATH",
        "TREE_AGENT_CONFIG",
        "TREE_AGENT_DATA",
        "TREE_READ_TOKEN",
    }
    assert "a-key" not in given.values() and "a-secret" not in given.values()


# --- the model's side -------------------------------------------------------
def test_tool_schemas_are_made_plain_for_the_model():
    schema = {
        "type": "object",
        "required": ["title"],
        "properties": {
            "district": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "default": None,
                "title": "District",
            },
            "title": {"type": "string"},
        },
    }
    assert brain.simple_schema(schema) == {
        "type": "object",
        "required": ["title"],
        "properties": {"district": {"type": "string"}, "title": {"type": "string"}},
    }


def test_the_brain_sends_gemini_the_whole_conversation_and_asks_it_to_store_nothing(
    monkeypatch,
):
    interactions = pytest.importorskip("google.genai.interactions")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    for name in ("GOOGLE_API_KEY", "GEMINI_MODEL", "GEMINI_THINKING"):
        monkeypatch.delenv(name, raising=False)
    sent, answers = {}, [
        [{"type": "model_output", "content": [{"type": "text", "text": "Hi."}]}],
        [],
    ]

    class Interactions:  # stands where the SDK sends the request, so nothing leaves the computer
        async def create(self, **request):
            sent.update(request)
            return interactions.Interaction.model_validate(
                {"id": "i", "status": "completed", "steps": answers.pop(0)}
            )

    gemini = brain.GeminiBrain()
    gemini.client = type(
        "Client", (), {"aio": type("Aio", (), {"interactions": Interactions()})()}
    )()
    history = [brain.user_step("Hello")]
    tools = [
        brain.tool_spec(
            "describe_access",
            "Say what you can do.",
            {"type": "object", "properties": {}},
        )
    ]
    assert anyio.run(gemini.reply, history, tools, "Be brief.").text == "Hi."
    assert sent == {
        "model": "gemini-4-hydrogen",
        "input": history,
        "system_instruction": "Be brief.",
        "store": False,
        "generation_config": {"thinking_summaries": "auto"},
        "tools": [
            {
                "type": "function",
                "name": "describe_access",
                "description": "Say what you can do.",
                "parameters": {"type": "object"},
            }
        ],
    }
    with pytest.raises(
        brain.BrainError, match="no answer"
    ):  # an empty answer is an error, not silence
        anyio.run(gemini.reply, history, tools, "Be brief.")


def test_the_brain_reads_the_steps_gemini_sends():
    interactions = pytest.importorskip("google.genai.interactions")
    answer = interactions.Interaction.model_validate(
        {
            "id": "i1",
            "status": "requires_action",
            "steps": [
                {
                    "type": "thought",
                    "signature": "c2ln",
                    "summary": [{"type": "text", "text": "Look at Degla."}],
                },
                {
                    "type": "function_call",
                    "id": "f1",
                    "name": "query_trees",
                    "arguments": {"district": "Degla"},
                },
                {
                    "type": "model_output",
                    "content": [{"type": "text", "text": "Checking."}],
                },
            ],
        }
    )
    reply = brain.read_reply(answer.steps)
    assert reply.thoughts == ["Look at Degla."] and reply.text == "Checking."
    assert (reply.calls[0].id, reply.calls[0].name, reply.calls[0].arguments) == (
        "f1",
        "query_trees",
        {"district": "Degla"},
    )
    # The steps go back to the model unchanged, with the thought's signature.
    assert [s["type"] for s in reply.steps] == [
        "thought",
        "function_call",
        "model_output",
    ]
    assert reply.steps[0]["signature"] == "c2ln"


# --- through the web server, with the MCP server as its own program ---------
@pytest.fixture
def site(config):
    script = Script()
    agent = make_agent(config, script)
    app = build_app(config, agent, key="the-key")
    server = uvicorn.Server(
        uvicorn.Config(
            app, host="127.0.0.1", port=0, log_level="error", headers=HEADERS
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}", script, agent
    server.should_exit = True
    thread.join()


OURS = {"X-Tree-Agent": "the-key"}


def test_only_the_page_with_the_key_is_answered(site):
    url, _, agent = site
    guess = {"X-Tree-Agent": "1"}
    assert requests.get(f"{url}/api/status", timeout=30).status_code == 403
    assert (
        requests.post(
            f"{url}/api/chat", json={"message": "Hi"}, headers=guess, timeout=30
        ).status_code
        == 403
    )
    assert (
        requests.post(
            f"{url}/api/approvals/x/decision", json={"accept": True}, timeout=30
        ).status_code
        == 403
    )
    assert log(agent) == [
        ("unknown", "/api/status", "denied")
    ]  # the first refusal only: a flood cannot fill the log
    closed = requests.post(
        f"{url}/api/approvals/x/decision",
        json={"accept": True},
        headers=OURS,
        timeout=30,
    )
    assert closed.status_code == 400 and "closed" in closed.json()["error"]
    page = requests.get(f"{url}/api/status", headers=OURS, timeout=30)
    assert page.headers["Content-Security-Policy"] == "frame-ancestors 'none'"
    assert (
        page.json()["reviewer"] == "reviewer_1"
        and page.json()["layer_token"] == agent.token
    )


def test_the_whole_round_through_the_web_server(site, config):
    url, script, agent = site
    assert requests.get(f"{url}/api/status", headers=OURS, timeout=30).json()["mcp"][
        "connected"
    ]
    assert {t["name"] for t in agent.mcp_tools} == MCP_TOOLS

    script.answers += [
        propose_note(),
        wants("apply_correction", proposal=1),
        says("Saved."),
    ]
    question = {"chat": "a", "message": "Fix TR-9009.", "mcp": True}
    stream = requests.post(
        f"{url}/api/chat", json=question, headers=OURS, stream=True, timeout=60
    )
    kinds = []
    for line in stream.iter_lines(decode_unicode=True):
        if not line.startswith("data: "):
            continue
        event = json.loads(line[6:])
        kinds.append(event["type"])
        if event["type"] == "approval":
            answer = requests.post(
                f"{url}/api/approvals/{event['id']}/decision",
                json={"accept": True, "value": NOTE},
                headers=OURS,
                timeout=30,
            ).json()
            assert answer["status"] == "applied"
    assert kinds == [
        "thought",
        "tool",
        "tool_result",
        "thought",
        "tool",
        "approval",
        "approval_closed",
        "tool_result",
        "text",
        "done",
    ]
    assert live(config, "TR-9009", "notes") == NOTE
    assert agent.store.broken_log_line() is None
