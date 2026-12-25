"""The chat page's side: the agent loop, the approval card and the web server.

A stand-in plays the model, so the tests need no API key. The test itself plays the reviewer.
"""

import asyncio
import itertools
import json
import os
import re
import socket
import sys
import threading
import time

import anyio
import pytest
import requests
import uvicorn
from mcp import Client
from pydantic import TypeAdapter

from mock_arcgis import EDITOR, OWN_ONLY, PBF, PERSON, READER, STYLE, WEBMAP
from tree_mcp import __main__ as command
from tree_mcp import brain, colours
from tree_mcp.__main__ import sign_in
from tree_mcp.agent import Agent, Suggestion, short_question
from tree_mcp.arcgis import (
    ArcGISError,
    ReadOnlyLayer,
    app_token,
    post,
    reader_token,
    signed_in_user,
    user_token,
)
from tree_mcp.brain import Call, Reply
from tree_mcp.config import ROOT, Config
from tree_mcp.editor import EditableLayer
from tree_mcp.server import build_server
from tree_mcp.store import Store
from tree_mcp.trees import TreeLayer
from tree_mcp.web import HEADERS, build_app, check_port, mcp_server, run
from tree_mcp.webmap import WebMap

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


def test_an_empty_list_takes_the_highlight_off_the_map(config):
    script = Script(
        wants("show_on_map", tree_ids=[]),
        wants("show_on_map", tree_ids="TR-9005"),
        says("Cleared."),
    )
    agent, events = talk(config, script)
    assert of(events, "map") == [{"type": "map", "tree_ids": []}]
    cleared, refused = of(events, "tool_result")
    assert not cleared["failed"] and "no highlight" in cleared["text"]
    assert refused["failed"]  # what is not a list of IDs is refused as before
    assert log(agent)[-2:] == [
        ("agent", "show_on_map", "ok"),
        ("agent", "show_on_map", "refused"),
    ]


def test_mcp_switch_decides_which_tools_the_model_gets(config):
    on, off = Script(says("Hello.")), Script(says("MCP is off."))
    talk(config, on)
    talk(config, off, mcp=False)
    assert set(on.seen[0]["tools"]) == MCP_TOOLS | {
        "apply_correction",
        "show_on_map",
        "show_chart",
        "style_map",
    }
    assert off.seen[0]["tools"] == [] and "switched off" in off.seen[0]["instructions"]


def test_a_chart_is_counted_by_the_server_and_a_map_style_changes_only_the_page(config):
    script = Script(
        wants(
            "show_chart", group_by="district", conditions=["Poor"], title="Poor trees"
        ),
        wants("show_chart", group_by="height", title="By height"),
        wants("style_map", color_by="species", size_by_diameter=True),
        wants("style_map", color_by="rainbow"),
        wants("style_map", label_by="tree_id"),
        wants("style_map"),
        says("Done."),
    )
    agent, events = talk(config, script)
    (chart,) = of(
        events, "chart"
    )  # the chart the MCP server refused to count drew nothing
    counted = json.loads(of(events, "tool_result")[0]["text"])
    assert chart["title"] == "Poor trees"
    assert chart["counted"] == {"conditions": ["Poor"], "hazard": "all"}
    # The bars are the MCP server's counts, not numbers from the model.
    assert chart["rows"] == [
        {"label": g["district"], "value": g["matching"], "of": g["all_trees"]}
        for g in counted["groups"]
    ]
    trees = TreeLayer(ReadOnlyLayer(config.read_url, reader_token()), config).read()
    poor = sum(tree["condition"] == "Poor" for tree in trees)
    assert poor > 0 and sum(row["value"] for row in chart["rows"]) == poor
    # Only what the model named is in the event: the page keeps the rest of the style as it is.
    coloured, labelled = of(events, "style")
    assert (coloured["color_by"], coloured["size_by_diameter"]) == ("species", True)
    assert "label_by" not in coloured
    assert labelled == {"type": "style", "id": labelled["id"], "label_by": "tree_id"}
    # Colouring by a field comes with the colour of every value, decided by the server.
    assert [row["value"] for row in coloured["colors"]][:5] == [
        "Ficus",
        "Neem",
        "Acacia",
        "Date palm",
        "Other",
    ]
    assert [e["failed"] for e in of(events, "tool_result")] == [
        False,
        True,
        False,
        True,
        False,
        True,
    ]
    assert log(agent) == [
        ("reviewer_1", "ask", "ok"),
        ("agent", "summarize_trees", "ok"),
        ("agent", "show_chart", "ok"),
        ("agent", "summarize_trees", "error"),
        ("agent", "show_chart", "refused"),
        (
            "agent",
            "summarize_trees",
            "ok",
        ),  # the values of the field, and the trees of each
        ("agent", "style_map", "ok"),
        ("agent", "style_map", "refused"),
        ("agent", "style_map", "ok"),
        ("agent", "style_map", "refused"),
    ]


def test_the_map_takes_the_colours_the_user_named_and_the_chat_gets_the_list(config):
    named = [
        {"value": "good", "color": "Green"},
        {"value": "Poor", "color": "red"},
        {"value": "Fair", "color": "#00F"},
    ]
    script = Script(
        wants("style_map", color_by="condition", colors=named),
        wants(
            "style_map", color_by="condition", colors=[{"value": "Bad", "color": "red"}]
        ),
        wants(
            "style_map",
            color_by="condition",
            colors=[{"value": "Good", "color": "red; background: url(x)"}],
        ),
        wants("style_map", label_by="tree_id", colors=named),
        wants("style_map", color_by="condition"),
        wants("style_map", color_by="default"),
        says("Done."),
    )
    agent, events = talk(config, script)
    asked, usual, default = of(events, "style")
    trees = TreeLayer(ReadOnlyLayer(config.read_url, reader_token()), config).read()
    count = {
        name: sum(tree["condition"] == name for tree in trees)
        for name in ("Good", "Fair", "Poor", "Dead")
    }
    # The user's colours for the values they named, the usual colour for the rest, and the live counts.
    assert asked["colors"] == [
        {
            "value": "Good",
            "color": "#008a17",
            "name": "green",
            "trees": count["Good"],
            "asked": True,
        },
        {
            "value": "Fair",
            "color": "#0000ff",
            "name": "#0000ff",
            "trees": count["Fair"],
            "asked": True,
        },
        {
            "value": "Poor",
            "color": "#ec4647",
            "name": "red",
            "trees": count["Poor"],
            "asked": True,
        },
        {
            "value": "Dead",
            "color": "#4a4a4a",
            "name": "dark grey",
            "trees": count["Dead"],
            "asked": False,
        },
    ]
    assert sum(count.values()) > 0
    assert [(row["value"], row["name"]) for row in usual["colors"]] == [
        ("Good", "green"),
        ("Fair", "yellow"),
        ("Poor", "orange"),
        ("Dead", "dark grey"),
    ]
    assert "colors" not in default and default["color_by"] == "default"
    # Whatever the model writes, the page only ever gets a colour code.
    for event in (asked, usual):
        assert all(
            re.fullmatch("#[0-9a-f]{6}", row["color"]) for row in event["colors"]
        )
    results = of(events, "tool_result")
    assert [r["failed"] for r in results] == [False, True, True, True, False, False]
    # The model is told the same list, so its answer cannot name other colours.
    assert "Good green (as asked)" in results[0]["text"]
    assert "Dead dark grey." in results[0]["text"]
    assert "has no value 'Bad'" in results[1]["text"]
    assert "is not a colour this map knows" in results[2]["text"]
    assert "colors needs color_by" in results[3]["text"]
    lines = [r for r in agent.store.log_rows() if r["action"] == "style_map"]
    assert [r["outcome"] for r in lines] == [
        "ok",
        "refused",
        "refused",
        "refused",
        "ok",
        "ok",
    ]
    assert json.loads(lines[0]["details"])["colors"]["Poor"] == "#ec4647"


def test_a_value_keeps_its_usual_colour_unless_the_user_gave_it_away():
    counts = {"Good": 3, "Fair": 2, "(empty)": 1}
    rows = {row["value"]: row for row in colours.chosen("condition", counts)}
    assert [rows[name]["name"] for name in rows] == [
        "green",
        "yellow",
        "orange",
        "dark grey",
    ]
    assert rows["Dead"]["trees"] == 0 and "(empty)" not in rows
    # Fair takes green: Good cannot stay green too, so it steps back to grey.
    moved = colours.chosen("condition", counts, [{"value": "Fair", "color": "green"}])
    assert [(row["value"], row["name"]) for row in moved][:2] == [
        ("Good", "grey"),
        ("Fair", "green"),
    ]
    # Other fields: five colours by name, then grey. "Other" is always grey.
    districts = colours.chosen("district", dict.fromkeys("GFEDCBA", 1))
    assert [row["name"] for row in districts] == [
        "blue",
        "teal",
        "amber",
        "green",
        "red",
        "grey",
        "grey",
    ]
    species = {
        row["value"]: row["name"] for row in colours.chosen("species", {"Other": 4})
    }
    assert species["Other"] == "grey" and species["Acacia"] == "blue"
    assert (
        colours.colour(" Dark-Gray ") == "#4a4a4a"
        and colours.colour("#ABC") == "#aabbcc"
    )
    for wrong in ("", None, "#12345", "chartreuse", "red;"):
        with pytest.raises(ValueError):
            colours.colour(wrong)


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
        wants("list_proposals"),
        says("It was declined."),
    )
    agent, events = talk(config, script, reviewer=reviewer)
    assert live(config, "TR-9005", "diameter_cm") == 280
    assert agent.store.proposals("rejected")[0]["reviewer"] == "reviewer_1"
    # The model reads the outcome in the answer to its proposal: it did not have to ask for the card.
    told = json.loads(script.seen[1]["history"][-1]["result"])
    assert (told["proposal"], told["status"]) == (1, "rejected")
    assert "declined" in told["note"]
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

    script = Script(propose_note(), says("Saved."))
    agent, events = talk(config, script, reviewer=reviewer)
    assert live(config, "TR-9009", "notes") == NOTE
    # One request from the model: the card comes with the proposal, and the answer holds the outcome.
    assert [e["type"] for e in events] == [
        "thought",
        "tool",
        "approval",
        "approval_closed",
        "tool_result",
        "text",
        "done",
    ]
    told = json.loads(of(events, "tool_result")[-1]["text"])
    assert told["status"] == "applied" and told["note"].startswith("Saved.")
    assert not of(events, "tool_result")[-1]["failed"]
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

    script = Script(propose_diameter(), says("Done."))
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

    script = Script(propose_diameter(), says("It had changed."))
    agent, _ = talk(config, script, reviewer=reviewer)
    assert live(config, "TR-9005", "diameter_cm") == 55 and agent.store.proposals(
        "stale"
    )


def test_a_save_arcgis_refuses_is_logged_and_nothing_changes(config):
    def reviewer(agent, card):
        assert agent.decide(card["id"], True, value=NOTE)["status"] == "failed"

    # These credentials may read the layers, but they were not given the privilege to edit.
    script = Script(propose_note(), says("It failed."))
    agent, events = talk(
        config,
        script,
        reviewer=reviewer,
        token=app_token(config.portal, *READER, 60)[0],
    )
    assert live(config, "TR-9009", "notes") is None and agent.store.proposals("pending")
    # The model is told that nothing was saved, why, and what the reviewer can do about it.
    told = json.loads(of(events, "tool_result")[-1]["text"])
    assert told["status"] == "pending"
    assert told["note"].startswith("Not saved. ArcGIS refused the change to TR-9009")
    assert "Features > Edit" in told["note"]
    assert told["note"].endswith("Proposal 1 is still waiting.")
    assert log(agent)[-1] == ("reviewer_1", "edit", "error")


def test_a_card_closes_when_the_page_goes_away(config):
    async def go():
        agent = make_agent(config, Script(propose_note()))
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
    # The card is closed, and the log says that the answer was stopped.
    assert log(agent)[-2:] == [
        ("agent", "apply_correction", "no answer"),
        ("reviewer_1", "ask", "stopped"),
    ]
    assert agent.approvals == {}
    assert agent.store.proposals("pending") and live(config, "TR-9009", "notes") is None


def test_a_card_nobody_answers_closes_and_changes_nothing(config, monkeypatch):
    monkeypatch.setattr("tree_mcp.agent.WAIT_SECONDS", 0.05)
    script = Script(propose_note(), says("Nobody answered."))
    agent, events = talk(config, script)
    assert "did not answer" in of(events, "approval_closed")[0]["message"]
    assert agent.store.proposals("pending") and log(agent)[-1] == (
        "agent",
        "apply_correction",
        "no answer",
    )
    # The log says that this card came with the proposal, not from a request for it.
    waiting = [r for r in agent.store.log_rows() if r["outcome"] == "waiting"]
    assert json.loads(waiting[0]["details"])["after"] == "propose_correction"


def approve_note(agent, card):
    assert card["proposal"]["id"] == 1
    assert agent.decide(card["id"], True, value=NOTE)["status"] == "applied"


def test_a_change_asked_for_again_gets_the_card_of_the_proposal_that_waits(
    config, monkeypatch
):
    monkeypatch.setattr("tree_mcp.agent.WAIT_SECONDS", 0.05)
    agent, _ = talk(config, Script(propose_note(), says("Nobody answered.")))
    assert [p["id"] for p in agent.store.proposals("pending")] == [1]

    # The same change once more: nothing is filed twice, and the waiting proposal is put on the card.
    agent, events = talk(
        config, Script(propose_note(), says("Saved.")), reviewer=approve_note
    )
    told = json.loads(of(events, "tool_result")[0]["text"])
    assert (told["proposal"], told["status"]) == (1, "applied")
    assert [p["id"] for p in agent.store.proposals()] == [1]
    assert live(config, "TR-9009", "notes") == NOTE


def test_apply_correction_puts_a_waiting_proposal_in_front_of_the_reviewer_again(
    config, monkeypatch
):
    monkeypatch.setattr("tree_mcp.agent.WAIT_SECONDS", 0.05)
    talk(config, Script(propose_note(), says("Nobody answered.")))

    script = Script(
        wants("apply_correction", proposal=1),
        wants("apply_correction", proposal=1),
        says("Saved."),
    )
    agent, events = talk(config, script, reviewer=approve_note)
    first, second = of(events, "tool_result")
    assert first["text"].startswith("Saved.") and not first["failed"]
    # One question for one proposal in one turn: the second request opens no card.
    assert second["failed"] and "already asked" in second["text"]
    assert len(of(events, "approval")) == 1
    assert live(config, "TR-9009", "notes") == NOTE


def test_the_reviewer_is_asked_once_in_a_turn_and_one_field_waits_once(config):
    def reviewer(agent, card):
        assert agent.decide(card["id"], True, value=NOTE)["status"] == "failed"

    # The save fails, and the model proposes the same again at once: the reviewer is not asked twice.
    script = Script(propose_note(), propose_note(), says("It failed."))
    agent, events = talk(
        config,
        script,
        reviewer=reviewer,
        token=app_token(config.portal, *READER, 60)[0],
    )
    assert len(of(events, "approval")) == 1
    first, second = of(events, "tool_result")
    assert json.loads(first["text"])["proposal"] == 1 and not first["failed"]
    assert second["failed"]
    assert (
        "already asked about notes of TR-9009 in this turn: Not saved."
        in second["text"]
    )
    assert ("agent", "propose_correction", "refused") in log(agent)

    # After a decline it is the same: the model cannot put the question again by filing a new proposal.
    def decline(agent, card):
        agent.decide(card["id"], False)

    script = Script(propose_diameter(), propose_diameter(), says("Declined."))
    agent, events = talk(config, script, reviewer=decline)
    assert len(of(events, "approval")) == 1 and of(events, "tool_result")[1]["failed"]
    assert [p["field"] for p in agent.store.proposals()] == ["notes", "diameter_cm"]

    # Another value for the same field is refused while the first proposal waits, and no card opens.
    other = wants(
        "propose_correction",
        tree_id="TR-9009",
        field="notes",
        proposed_value="Another note for this tree.",
        reason="A second thought about the same field.",
    )
    agent, events = talk(config, Script(other, says("No.")))
    (refused,) = of(events, "tool_result")
    assert refused["failed"] and "proposal 1 waiting for notes" in refused["text"]
    assert not of(events, "approval")
    assert [p["id"] for p in agent.store.proposals("pending")] == [1]


def test_a_view_for_editors_own_features_is_explained_and_the_owner_can_save(
    config, tmp_path, monkeypatch, capsys
):
    # The same setup, with a review view that lets editors edit only the features they added themselves.
    path = tmp_path / "config.own.toml"
    settings = config.path.read_text(encoding="utf-8")
    path.write_text(
        settings.replace("services/trees/", f"services/{OWN_ONLY}/"), encoding="utf-8"
    )
    strict = Config(path)

    def reviewer(agent, card):
        answer = agent.decide(card["id"], True, value=NOTE)
        assert answer["status"] == "failed"
        # ArcGIS's own words, then what to do about them.
        assert "No permission to edit the specified feature." in answer["message"]
        assert "'What features can editors edit'" in answer["message"]
        assert answer["message"].endswith("Proposal 1 is still waiting.")

    agent, _ = talk(
        strict, Script(propose_note(), says("It failed.")), reviewer=reviewer
    )
    assert live(strict, "TR-9009", "notes") is None and agent.store.proposals("pending")

    # The layer's owner may edit whatever the view says: the same proposal again, and now it is saved.
    person = user_token(strict.portal, *PERSON, 60)[0]
    talk(
        strict,
        Script(propose_note(), says("Saved.")),
        reviewer=approve_note,
        token=person,
    )
    assert live(strict, "TR-9009", "notes") == NOTE

    # The web command says it when it starts with the app's sign-in, before anyone tries to save.
    start_web(monkeypatch, strict.path, tmp_path, PAIR)
    assert "edit only the features they added themselves" in capsys.readouterr().out
    start_web(monkeypatch, config.path, tmp_path, PAIR)
    assert "edit only the features" not in capsys.readouterr().out


# --- the locks still hold ---------------------------------------------------
def test_the_only_code_that_edits_is_editor_py():
    for name in ("agent", "brain", "web", "webmap", "colours", "desktop", "confirm"):
        assert "applyEdits" not in (ROOT / "tree_mcp" / f"{name}.py").read_text(
            encoding="utf-8"
        )
    assert "applyEdits" in (ROOT / "tree_mcp" / "editor.py").read_text(encoding="utf-8")
    for file in (ROOT / "web" / "src").iterdir():  # the page has none either
        assert "applyEdits" not in file.read_text(encoding="utf-8"), file.name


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

    script = Script(propose_note(), says("Saved."))
    agent, _ = talk(config, script, reviewer=reviewer, token=token, name=name)
    assert live(config, "TR-9009", "notes") == NOTE
    assert agent.store.proposals("applied")[0]["reviewer"] == "reviewer_2"
    assert log(agent)[-1] == ("reviewer_2", "edit", "ok")
    with pytest.raises(ArcGISError, match="Unable to generate token"):
        user_token(config.portal, PERSON[0], "wrong-password", 60)


def test_a_persons_sign_in_works_only_from_the_address_it_is_tied_to(config):
    token = user_token(config.portal, *PERSON, 60)[0]
    # The app names that address on every request, so its own reads work.
    assert ReadOnlyLayer(config.read_url, token).info()["name"] == "trees_view"
    # The same token in a request that does not name the address is refused.
    elsewhere = requests.post(
        config.read_url, data={"f": "json", "token": token}, timeout=30
    )
    assert elsewhere.json()["error"]["message"] == "Token Required"


def test_the_web_command_signs_in_as_the_app_when_env_holds_the_pair(
    config, monkeypatch
):
    monkeypatch.setenv("ARCGIS_CLIENT_ID", EDITOR[0])
    monkeypatch.setenv("ARCGIS_CLIENT_SECRET", EDITOR[1])
    token, name, how = sign_in(config)
    # No person signed in, so the config names the reviewer.
    assert (name, how) == ("reviewer_1", "as the app")
    assert ReadOnlyLayer(config.read_url, token).info()["name"] == "trees_view"
    # The pair is taken out of the environment: nothing started later inherits it.
    assert "ARCGIS_CLIENT_ID" not in os.environ
    assert "ARCGIS_CLIENT_SECRET" not in os.environ

    monkeypatch.setenv("ARCGIS_CLIENT_ID", EDITOR[0])  # half a pair
    with pytest.raises(SystemExit, match="only one of"):
        sign_in(config)
    monkeypatch.setenv("ARCGIS_CLIENT_ID", EDITOR[0])
    monkeypatch.setenv("ARCGIS_CLIENT_SECRET", "wrong-secret")
    with pytest.raises(SystemExit, match="could not sign in"):
        sign_in(config)


def test_without_the_pair_a_person_signs_in_and_arcgis_confirms_the_name(
    config, monkeypatch
):
    monkeypatch.delenv("ARCGIS_CLIENT_ID", raising=False)
    monkeypatch.delenv("ARCGIS_CLIENT_SECRET", raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: PERSON[0])
    monkeypatch.setattr("getpass.getpass", lambda prompt: PERSON[1])
    asked = []

    def confirm(portal, token):
        asked.append(token)
        return signed_in_user(portal, token)

    monkeypatch.setattr(command, "signed_in_user", confirm)
    token, name, how = sign_in(config)
    assert (name, how) == ("reviewer_2", "as reviewer_2")
    # The name in the log is the one ArcGIS gave, not the one typed.
    assert asked == [token]
    assert ReadOnlyLayer(config.read_url, token).info()["name"] == "trees_view"


KEYS = (
    "GEMINI_API_KEY",
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_URL",  # no key, but it says where a key is sent
    "ARCGIS_CLIENT_ID",
    "ARCGIS_CLIENT_SECRET",
)
PAIR = f"ARCGIS_CLIENT_ID={EDITOR[0]}\nARCGIS_CLIENT_SECRET={EDITOR[1]}\n"


def start_web(monkeypatch, settings, folder, env=None, terminal=()):
    """Run the web command in a folder of its own. Returns what the server would start with."""
    for name in KEYS:  # taken out here, and put back by monkeypatch after the test
        monkeypatch.delenv(name, raising=False)
    for name, value in terminal:
        monkeypatch.setenv(name, value)
    if env is not None:
        (folder / ".env").write_bytes(env if isinstance(env, bytes) else env.encode())
    monkeypatch.setenv("TREE_AGENT_CONFIG", str(settings))
    monkeypatch.setattr(command, "ROOT", folder)
    monkeypatch.setattr(sys, "argv", ["tree_mcp", "web"])
    started = []
    monkeypatch.setattr("tree_mcp.web.run", lambda *given: started.append(given))
    monkeypatch.setattr("tree_mcp.web.check_port", lambda: None)
    command.main()
    return started


def nobody(prompt):
    raise EOFError


def test_the_keys_come_from_the_env_file_and_from_nowhere_else(
    config, monkeypatch, tmp_path, capsys
):
    left = [(name, "left-in-the-terminal") for name in KEYS]
    env = "GEMINI_API_KEY=\n" + PAIR
    ((_, token, reviewer),) = start_web(monkeypatch, config.path, tmp_path, env, left)
    assert reviewer == "reviewer_1" and not brain.has_key()
    assert (
        "DEEPSEEK_URL" not in os.environ
    )  # the terminal cannot say where a key is sent
    assert ReadOnlyLayer(config.read_url, token).info()["name"] == "trees_view"

    # A line that is commented out does not let a pair from the terminal in: a person is asked.
    monkeypatch.setattr("builtins.input", nobody)
    good = [("ARCGIS_CLIENT_ID", EDITOR[0]), ("ARCGIS_CLIENT_SECRET", EDITOR[1])]
    hidden = "".join(f"# {line}\n" for line in PAIR.splitlines())
    with pytest.raises(SystemExit, match="Nobody can type"):
        start_web(monkeypatch, config.path, tmp_path, hidden, good)
    # Nor does a missing file.
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SystemExit, match="Nobody can type"):
        start_web(monkeypatch, config.path, empty, None, good)
    assert "There is no .env file" in capsys.readouterr().out


def test_a_start_that_cannot_work_is_said_in_a_sentence(config, monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match="not saved as UTF-8"):
        start_web(monkeypatch, config.path, tmp_path, PAIR.encode("utf-16"))

    lines = config.path.read_text(encoding="utf-8").splitlines()
    short = tmp_path / "short.toml"
    kept = [line for line in lines if not line.startswith("edit_url")]
    short.write_text("\n".join(kept), encoding="utf-8")
    with pytest.raises(SystemExit, match="no edit_url"):
        start_web(monkeypatch, short, tmp_path, PAIR)

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        monkeypatch.setattr("tree_mcp.web.PORT", taken.getsockname()[1])
        with pytest.raises(SystemExit, match="is in use"):
            check_port()
    check_port()  # free again: nothing is said


def keyed(config):
    """The same settings, with the page key switched on."""
    path = config.path.with_name("config.keyed.toml")
    settings = config.path.read_text(encoding="utf-8")
    path.write_text(
        settings.replace("[fields]", "[page]\nkey = true\n\n[fields]"), encoding="utf-8"
    )
    return Config(path)


def test_the_page_opens_at_the_port_and_gets_a_key_only_when_the_config_asks(
    config, monkeypatch, capsys
):
    opened = []
    monkeypatch.setattr("tree_mcp.web.webbrowser.open", opened.append)
    # In place of the server: long enough for the page to be opened.
    monkeypatch.setattr("tree_mcp.web.uvicorn.run", lambda *_, **__: time.sleep(0.3))
    monkeypatch.setattr("tree_mcp.web.OPENS_AFTER", 0)
    monkeypatch.setattr(
        "tree_mcp.web.PAGE", ROOT / "tree_mcp"
    )  # a folder that is there

    # As it comes: the address is the port and nothing more, and the reviewer opens it.
    run(config, reader_token(), "reviewer_1")
    assert "Open   http://127.0.0.1:8787/\n" in capsys.readouterr().out and not opened

    # With the page key on: the address ends in a key that is new at every start, and the page opens by itself.
    run(keyed(config), reader_token(), "reviewer_1")
    said = capsys.readouterr().out
    (address,) = opened
    assert re.fullmatch(r"http://127\.0\.0\.1:8787/#[\w-]{16,}", address)
    assert address in said and "opens in your browser" in said
    run(keyed(config), reader_token(), "reviewer_1")
    assert len(opened) == 2 and opened[1] != address

    # Without the built page there is nothing to open yet, and a missing browser does not stop the server.
    monkeypatch.setattr("tree_mcp.web.PAGE", ROOT / "no-such-folder")
    run(keyed(config), reader_token(), "reviewer_1")
    assert len(opened) == 2 and "npm run dev" in capsys.readouterr().out

    def no_browser(address):
        raise OSError("no browser here")

    monkeypatch.setattr("tree_mcp.web.webbrowser.open", no_browser)
    monkeypatch.setattr("tree_mcp.web.PAGE", ROOT / "tree_mcp")
    run(keyed(config), reader_token(), "reviewer_1")


def test_the_gemini_key_is_named_and_the_terminal_cannot_move_the_address(
    monkeypatch,
):
    genai = pytest.importorskip("google.genai")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "another-key")
    assert not brain.has_key()
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    given = {}
    monkeypatch.setattr(genai, "Client", lambda **named: given.update(named))
    brain.GeminiBrain()
    assert (
        set(given) == {"api_key", "http_options"}
        and given["api_key"] == "not-a-real-key"
    )
    # The only option: each request is sent once. No address is named, so Google's own is used.
    options = given["http_options"]
    assert options.retry_options.attempts == 1 and options.base_url is None
    assert "GOOGLE_GEMINI_BASE_URL" not in os.environ
    assert "GOOGLE_GENAI_USE_VERTEXAI" not in os.environ


def test_an_arcgis_error_never_passes_the_sign_in_on(monkeypatch):
    class Answer:
        def raise_for_status(self):
            pass

        def json(self):
            said = {"code": 498, "message": "Invalid token: s3cret"}
            return {"error": {**said, "details": ["token=s3cret"]}}

    monkeypatch.setattr("tree_mcp.arcgis.requests.post", lambda *a, **named: Answer())
    with pytest.raises(ArcGISError) as told:
        post("https://example.com/layer", {}, "s3cret")
    cut = "ArcGIS error 498: Invalid token: (sign-in) token=(sign-in)"
    assert str(told.value) == cut

    refusal = {"updateResults": [{"error": {"description": "No: s3cret"}}]}
    monkeypatch.setattr(EditableLayer, "send", lambda *given: refusal)
    with pytest.raises(ArcGISError) as told:
        EditableLayer("https://example.com/layer", "s3cret").update({"OBJECTID": 1})
    assert str(told.value) == "No: (sign-in)"


def test_a_log_word_from_outside_cannot_carry_control_characters(tmp_path):
    store = Store(tmp_path / "log.db")
    store.log("agent", "x\x1b[2J\x1b[1;1Hfake\nline", "ok")
    assert store.log_rows()[0]["action"] == "x?[2J?[1;1Hfake?line"
    assert not store.broken_log_line()


def test_the_keys_file_is_never_committed():
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    assert ".env" in ignored
    assert "*.zip" in ignored  # an archive of the folder would carry .env inside it
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        assert (
            not line.strip() or line.startswith("#") or line.endswith("=")
        ), "the example holds names, not values"


def test_the_mcp_server_is_started_without_the_keys(config, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "a-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "a-key")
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
    sent = {}
    answers = [[start(0, type="model_output"), delta(0, type="text", text="Hi.")], []]

    async def create(**request):
        sent.update(request)
        return Stream(answers.pop(0))

    gemini = gemini_with(create, monkeypatch)
    # Google's SDK is told to send each request once: the tries are made in brain.py, where the page hears of them.
    sdk = brain.GeminiBrain().client.aio.interactions.sdk_configuration
    assert sdk.retry_config.max_retries == 0
    history = [brain.user_step("Hello")]
    tools = [
        brain.tool_spec(
            "describe_access",
            "Say what you can do.",
            {"type": "object", "properties": {}},
        )
    ]

    async def ask():
        return [piece async for piece in gemini.stream(history, tools, "Be brief.")]

    *_, (_, reply) = anyio.run(ask)
    assert (reply.text, reply.model, reply.tries) == ("Hi.", "gemini-3.5-flash-lite", 1)
    assert sent == {
        "stream": True,
        "model": "gemini-3.5-flash-lite",
        "input": history,
        "system_instruction": "Be brief.",
        "store": False,
        # Quick by default: left to itself the model can think for minutes.
        "generation_config": {"thinking_summaries": "auto", "thinking_level": "low"},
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
        anyio.run(ask)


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


class Stream:
    """Stands where the SDK's stream of events is: the events as the SDK's own classes read them."""

    def __init__(self, events):
        interactions = pytest.importorskip("google.genai.interactions")
        read = TypeAdapter(interactions.InteractionSSEEvent).validate_python
        self.events = [read(event) for event in events]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *problem):
        return None

    async def __aiter__(self):
        for event in self.events:
            yield event


def delta(index, **words):
    return {"event_type": "step.delta", "index": index, "delta": words}


def start(index, **step):
    return {"event_type": "step.start", "index": index, "step": step}


STREAMED = [
    {
        "event_type": "interaction.created",
        "interaction": {"id": "i", "status": "in_progress"},
    },
    start(0, type="thought"),
    delta(0, type="thought_summary", content={"type": "text", "text": "Look at "}),
    delta(0, type="thought_summary", content={"type": "text", "text": "Degla."}),
    delta(0, type="thought_signature", signature="c2ln"),
    {"event_type": "step.stop", "index": 0},
    start(1, type="function_call", id="f1", name="query_trees", arguments={}),
    delta(1, type="arguments_delta", arguments='{"district": '),
    delta(1, type="arguments_delta", arguments='"Degla"}'),
    {"event_type": "step.stop", "index": 1},
    start(2, type="model_output"),
    delta(2, type="text", text="Chec"),
    delta(2, type="text", text="king."),
    {"event_type": "step.stop", "index": 2},
    {
        "event_type": "interaction.completed",
        "interaction": {"id": "i", "status": "requires_action"},
    },
]


def gemini_with(create, monkeypatch):
    """The brain with the place where the SDK sends its request replaced, so nothing leaves the computer."""
    pytest.importorskip("google.genai.interactions")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    left = "GOOGLE_API_KEY DEEPSEEK_API_KEY GEMINI_MODEL GEMINI_FALLBACK_MODEL"
    for name in (left + " GEMINI_THINKING").split():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(brain, "PAUSES", (0, 0, 0))  # tries follow without a wait
    gemini = brain.GeminiBrain()
    interactions = type("Interactions", (), {"create": staticmethod(create)})()
    gemini.client = type(
        "Client", (), {"aio": type("Aio", (), {"interactions": interactions})()}
    )()
    return gemini


def pieces_of(gemini):
    async def go():
        return [
            piece
            async for piece in gemini.stream(
                [brain.user_step("Hello")], [], "Be brief."
            )
        ]

    return anyio.run(go)


def test_the_brain_passes_the_words_on_while_gemini_writes_them(monkeypatch):
    sent = []

    async def create(**request):
        sent.append(request)
        return Stream(STREAMED)

    *pieces, (last, reply) = pieces_of(gemini_with(create, monkeypatch))
    assert sent[0]["stream"] is True and sent[0]["store"] is False
    assert pieces == [
        ("thought", "Look at "),
        ("thought", "Degla."),
        ("text", "Chec"),
        ("text", "king."),
    ]
    assert last == "reply" and reply.text == "Checking."
    assert reply.thoughts == ["Look at Degla."]
    call = reply.calls[0]
    assert (call.id, call.name, call.arguments) == (
        "f1",
        "query_trees",
        {"district": "Degla"},
    )
    # What goes back to the model next time: the three steps, with the thought's signature.
    assert [step["type"] for step in reply.steps] == [
        "thought",
        "function_call",
        "model_output",
    ]
    assert reply.steps[0]["signature"] == "c2ln"
    assert reply.steps[2]["content"] == [{"type": "text", "text": "Checking."}]


def test_a_stream_that_cannot_be_read_is_asked_again_in_one_piece(monkeypatch):
    interactions = pytest.importorskip("google.genai.interactions")
    asked = []

    async def create(**request):
        asked.append(request.get("stream", False))
        if request.get("stream"):
            raise RuntimeError("no stream today")
        steps = [  # Google repeats the question in front of its answer
            brain.user_step("Hello"),
            {"type": "model_output", "content": [{"type": "text", "text": "Hi."}]},
        ]
        return interactions.Interaction.model_validate(
            {"id": "i", "status": "completed", "steps": steps}
        )

    gemini = gemini_with(create, monkeypatch)
    again, text, (last, reply) = pieces_of(gemini)
    assert (again, text, last, reply.text) == (
        ("again", ""),
        ("text", "Hi."),
        "reply",
        "Hi.",
    )
    # Only the model's own steps are kept: the question is in the conversation already.
    assert [step["type"] for step in reply.steps] == ["model_output"]
    pieces_of(gemini)  # the next answer does not try the stream again
    assert asked == [True, False, False]


class Refusal(Exception):
    """What the SDK raises when Google answers with an error: it carries the HTTP status."""

    def __init__(self, status_code, retry_after=None):
        super().__init__(f"Error code: {status_code}")
        self.status_code = status_code
        headers = {"retry-after": retry_after} if retry_after else {}
        self.response = type("Response", (), {"headers": headers})()


FIRST, SECOND = (
    "gemini-3.5-flash-lite",
    "gemini-4-hydrogen",
)  # the model, and the one behind it


def test_a_busy_model_is_said_and_the_other_model_is_asked(monkeypatch):
    asked = []

    async def create(**request):
        asked.append(request["model"])
        if request["model"] == FIRST:
            raise Refusal(503)
        return Stream(STREAMED)

    gemini = gemini_with(create, monkeypatch)
    again, wait, *_, (_, reply) = pieces_of(gemini)
    assert again == ("again", "")
    assert wait == ("wait", f"{FIRST} is busy (503). Trying {SECOND}.")
    assert (reply.model, reply.tries, reply.text) == (SECOND, 2, "Checking.")
    # The busy model is left alone for a minute, so the next answer does not wait for it.
    *_, (_, reply) = pieces_of(gemini)
    assert reply.tries == 1 and asked == [FIRST, SECOND, SECOND]


def test_a_model_that_stays_silent_counts_as_busy(monkeypatch):
    async def create(**request):
        if request["model"] == FIRST:
            await asyncio.sleep(30)
        return Stream(STREAMED)

    monkeypatch.setattr(brain, "FIRST_WAIT", 0.05)
    _, wait, *_, (_, reply) = pieces_of(gemini_with(create, monkeypatch))
    assert (
        wait[1]
        == f"{FIRST} is busy (no answer began in 0.05 seconds). Trying {SECOND}."
    )
    assert reply.model == SECOND


def test_a_model_the_key_cannot_use_is_not_asked_again(monkeypatch):
    asked = []

    async def create(**request):
        asked.append(request["model"])
        if request["model"] == FIRST or len(asked) > 3:
            raise Refusal(404)
        return Stream(STREAMED)

    gemini = gemini_with(create, monkeypatch)
    _, wait, *_, (_, reply) = pieces_of(gemini)
    assert wait[1] == f"{FIRST} cannot be used (404). Trying {SECOND}."
    assert reply.model == SECOND
    pieces_of(gemini)
    assert asked == [FIRST, SECOND, SECOND]
    # When no model is left the page gets Google's own words, and the next question starts afresh.
    with pytest.raises(
        brain.BrainError, match=r"cannot be used \(404\). Refusal: Error code: 404"
    ):
        pieces_of(gemini)
    assert gemini.unusable == {}


def test_a_request_that_is_refused_does_not_take_the_model_away(monkeypatch):
    asked = []

    async def create(**request):
        asked.append(request["model"])
        if len(asked) == 1:
            raise Refusal(400)  # this one request is refused: the other model is asked
        return Stream(STREAMED)

    gemini = gemini_with(create, monkeypatch)
    pieces_of(gemini)
    pieces_of(gemini)  # the next question goes to the first model again
    assert asked == [FIRST, SECOND, FIRST] and gemini.unusable == {}


def test_after_three_tries_the_page_is_told_in_googles_words(monkeypatch):
    asked = []

    async def create(**request):
        asked.append(request["model"])
        raise Refusal(429, retry_after="0.01")

    with pytest.raises(
        brain.BrainError, match=r"is busy \(429\). Refusal: Error code: 429"
    ):
        pieces_of(gemini_with(create, monkeypatch))
    assert asked == [FIRST, SECOND, FIRST]


def test_a_long_answer_that_comes_in_hops_is_put_together(monkeypatch):
    def hop(words, status):
        return [
            {
                "event_type": "interaction.created",
                "interaction": {"id": "i", "status": "in_progress"},
            },
            start(0, type="model_output"),
            delta(0, type="text", text=words),
            {"event_type": "step.stop", "index": 0},
            {
                "event_type": "interaction.completed",
                "interaction": {"id": "i", "status": status},
            },
        ]

    async def create(**request):
        return Stream(hop("One, ", "requires_continuation") + hop("two.", "completed"))

    *pieces, (_, reply) = pieces_of(gemini_with(create, monkeypatch))
    assert pieces == [("text", "One, "), ("text", "two.")] and reply.text == "One, two."
    assert [step["type"] for step in reply.steps] == ["model_output", "model_output"]


# --- the second maker: DeepSeek ----------------------------------------------
def deepseek_with(handler, monkeypatch):
    """The DeepSeek brain with a stand-in where the network is, so nothing leaves the computer."""
    httpx2 = pytest.importorskip("httpx2")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "not-a-real-key")
    for name in "DEEPSEEK_MODEL DEEPSEEK_FALLBACK_MODEL DEEPSEEK_THINKING".split():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(brain, "PAUSES", (0, 0, 0))
    return brain.DeepSeekBrain(transport=httpx2.MockTransport(handler))


def chunk(finish=None, **delta):
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def sse(*chunks):
    """A stream as DeepSeek sends it: a keep-alive line while it waits, one event per chunk, and [DONE] last."""
    lines = [
        ": keep-alive",
        *(f"data: {json.dumps(each)}" for each in chunks),
        "data: [DONE]",
    ]
    return "\n\n".join(lines).encode() + b"\n\n"


def test_the_env_file_decides_which_maker_is_asked(monkeypatch):
    names = "GEMINI_API_KEY DEEPSEEK_API_KEY GEMINI_MODEL GEMINI_FALLBACK_MODEL DEEPSEEK_MODEL DEEPSEEK_FALLBACK_MODEL"
    for name in names.split():
        monkeypatch.delenv(name, raising=False)
    assert not brain.has_key() and brain.maker() == "gemini"
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    assert (brain.model_name(), brain.fallback_name()) == (FIRST, SECOND)
    monkeypatch.setenv(
        "DEEPSEEK_API_KEY", "not-a-real-key"
    )  # with both keys, DeepSeek is asked
    assert (brain.maker(), brain.model_name(), brain.fallback_name()) == (
        "deepseek",
        "deepseek-flash",
        "",
    )
    assert isinstance(brain.make(), brain.DeepSeekBrain)
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-v4-pro")
    monkeypatch.setenv("DEEPSEEK_FALLBACK_MODEL", "deepseek-flash")
    assert (brain.model_name(), brain.fallback_name()) == (
        "deepseek-v4-pro",
        "deepseek-flash",
    )


def test_deepseek_is_asked_in_its_own_shape_and_its_stream_is_read(monkeypatch):
    httpx2 = pytest.importorskip("httpx2")
    asked = []
    call = {
        "index": 0,
        "id": "f1",
        "type": "function",
        "function": {"name": "query_trees", "arguments": ""},
    }

    def answer(request):
        asked.append(request)
        return httpx2.Response(
            200,
            content=sse(
                chunk(role="assistant", content=""),
                chunk(reasoning_content="Look at "),
                chunk(reasoning_content="Degla."),
                chunk(content="Chec"),
                chunk(content="king."),
                chunk(tool_calls=[call]),
                chunk(
                    tool_calls=[
                        {"index": 0, "function": {"arguments": '{"district": '}}
                    ]
                ),
                chunk(tool_calls=[{"index": 0, "function": {"arguments": '"Degla"}'}}]),
                chunk(finish="tool_calls", content=""),
            ),
        )

    deepseek = deepseek_with(answer, monkeypatch)
    history = [
        brain.user_step("Hello"),
        {"type": "thought", "summary": [{"type": "text", "text": "I need the tool."}]},
        {
            "type": "function_call",
            "id": "f0",
            "name": "describe_access",
            "arguments": {},
        },
        brain.result_step(
            Call("f0", "describe_access", {}), '{"can_write": "proposals"}'
        ),
    ]
    schema = {"type": "object", "properties": {"district": {"type": "string"}}}
    tools = [brain.tool_spec("query_trees", "Find tree records.", schema)]

    async def ask():
        return [piece async for piece in deepseek.stream(history, tools, "Be brief.")]

    *pieces, (_, reply) = anyio.run(ask)
    assert pieces == [
        ("thought", "Look at "),
        ("thought", "Degla."),
        ("text", "Chec"),
        ("text", "king."),
    ]
    assert (reply.text, reply.thoughts, reply.model) == (
        "Checking.",
        ["Look at Degla."],
        "deepseek-flash",
    )
    assert (reply.calls[0].id, reply.calls[0].name, reply.calls[0].arguments) == (
        "f1",
        "query_trees",
        {"district": "Degla"},
    )
    # What is kept for the next request: the thought, the text and the call, in the app's own shape.
    assert [step["type"] for step in reply.steps] == [
        "thought",
        "model_output",
        "function_call",
    ]

    request = asked[0]
    assert str(request.url) == "https://api.deepseek.com/chat/completions"
    assert request.headers["Authorization"] == "Bearer not-a-real-key"
    earlier = {
        "id": "f0",
        "type": "function",
        "function": {"name": "describe_access", "arguments": "{}"},
    }
    assert json.loads(request.content) == {
        "model": "deepseek-flash",
        "stream": True,
        "reasoning_effort": "low",
        "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "Hello"},
            # The thought goes back with the call it led to: DeepSeek refuses a conversation that leaves it out.
            {
                "role": "assistant",
                "content": "",
                "reasoning_content": "I need the tool.",
                "tool_calls": [earlier],
            },
            {
                "role": "tool",
                "tool_call_id": "f0",
                "content": '{"can_write": "proposals"}',
            },
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "query_trees",
                    "description": "Find tree records.",
                    "parameters": schema,
                },
            }
        ],
    }


def test_deepseek_says_when_it_is_busy_and_when_the_key_or_the_balance_is_refused(
    monkeypatch,
):
    httpx2 = pytest.importorskip("httpx2")
    no = {"error": {"message": "No."}}
    answers = [
        httpx2.Response(503, json=no),
        httpx2.Response(200, content=sse(chunk(content="Hi."))),
    ]
    _, wait, *_, (_, reply) = pieces_of(
        deepseek_with(lambda request: answers.pop(0), monkeypatch)
    )
    assert wait == ("wait", "deepseek-flash is busy (503). Trying again.")
    assert (reply.text, reply.tries) == ("Hi.", 2)
    # A key from another platform that speaks the same way goes to the address named beside it: https only.
    seen = []

    def elsewhere(request):
        seen.append(str(request.url))
        return httpx2.Response(200, content=sse(chunk(content="Hi.")))

    monkeypatch.setenv("DEEPSEEK_URL", "https://example.invalid/v1/chat/completions")
    pieces_of(deepseek_with(elsewhere, monkeypatch))
    assert seen == ["https://example.invalid/v1/chat/completions"]
    monkeypatch.setenv("DEEPSEEK_URL", "http://example.invalid/v1/chat/completions")
    with pytest.raises(brain.BrainError, match="must start with https"):
        deepseek_with(elsewhere, monkeypatch)
    monkeypatch.delenv("DEEPSEEK_URL")
    for status, words in (
        (401, "API key was not accepted, or this app was not"),
        (402, r"cannot be used \(402\)"),
    ):
        refused = deepseek_with(
            lambda request, status=status: httpx2.Response(status, json=no), monkeypatch
        )
        with pytest.raises(brain.BrainError, match=words):
            pieces_of(refused)


class Hesitant(Script):
    """A stand-in whose first model was busy: it says so, as brain.py does, and then answers."""

    async def stream(self, history, tools, instructions):
        reply = await self.reply(history, tools, instructions)
        yield "text", "Hel"
        yield "again", ""
        yield "wait", "model-a is busy (503). Trying model-b."
        yield "text", reply.text
        reply.model, reply.tries, reply.seconds = "model-b", 2, 1.5
        yield "reply", reply


def test_a_busy_model_is_shown_and_each_answer_is_a_line_in_the_log(config):
    agent, events = talk(config, Hesitant(says("Hello.")))
    assert [(e["type"], e.get("text")) for e in events if "part" in e] == [
        ("text", "Hel"),
        ("again", None),
        ("wait", "model-a is busy (503). Trying model-b."),
        ("text", "Hello."),
    ]
    assert log(agent) == [
        ("reviewer_1", "ask", "ok"),
        ("agent", "model", "busy"),
        ("agent", "model", "ok"),
    ]
    answered = json.loads(agent.store.log_rows()[-1]["details"])
    assert answered == {"model": "model-b", "tries": 2, "seconds": 1.5}


class Writer(Script):
    """A stand-in that writes its answer in pieces, as the real model does."""

    async def stream(self, history, tools, instructions):
        reply = await self.reply(history, tools, instructions)
        for thought in reply.thoughts:
            yield "thought", thought
        if reply.text == "Twice.":  # a stream that broke off after its first words
            yield "text", "Tw"
            yield "again", ""
        for word in filter(None, reply.text.split(" ")):
            yield "text", word
        yield "reply", reply


def test_the_page_gets_the_answer_in_pieces_and_knows_which_part_they_belong_to(config):
    script = Writer(wants("describe_access"), says("Twice."), says("Unused."))
    agent, events = talk(config, script)
    shown = [(e["type"], e.get("part"), e.get("text")) for e in events if "part" in e]
    assert shown == [
        ("thought", 1, "I need describe_access."),
        ("text", 2, "Tw"),
        ("again", 2, None),
        ("text", 2, "Twice."),
    ]
    assert events[-1] == {"type": "done"}


# --- the question for the next turn -----------------------------------------
class Pieces(Script):
    """A stand-in that writes its answer a few letters at a time, so a tag is cut in two."""

    def __init__(self, size, *answers):
        super().__init__(*answers)
        self.size = size

    async def stream(self, history, tools, instructions):
        reply = await self.reply(history, tools, instructions)
        for start in range(0, len(reply.text), self.size):
            yield "text", reply.text[start : start + self.size]
        yield "reply", reply


class Twice(Script):
    """A stand-in whose first try broke off in the middle of a suggested question."""

    async def stream(self, history, tools, instructions):
        reply = await self.reply(history, tools, instructions)
        yield "text", "Hello.<next>Old"
        yield "again", ""
        yield "text", reply.text
        yield "reply", reply


def in_pieces(text, size):
    """What is shown of an answer that comes in pieces of this size, and the question taken out of it."""
    offered = Suggestion()
    shown = [offered.read(text[at : at + size]) for at in range(0, len(text), size)]
    return "".join(shown) + offered.end(), offered.question


def test_the_suggested_question_is_taken_out_wherever_the_pieces_are_cut():
    answer = "Degla has 3 poor trees: a < b.\n\n<next>Show them on the map</next>\n"
    for size in range(1, len(answer) + 1):
        assert in_pieces(answer, size) == (
            "Degla has 3 poor trees: a < b.\n\n\n",
            "Show them on the map",
        )
    # Capitals in the tag, a tag that is never closed, and two tags: the last one counts.
    assert in_pieces("Yes.<NEXT>And the dead ones?</Next>", 4) == (
        "Yes.",
        "And the dead ones?",
    )
    assert in_pieces("Yes.\n<next>And the dead ones?", 5) == (
        "Yes.\n",
        "And the dead ones?",
    )
    assert in_pieces("<next>One?</next>Yes.<next>Two?</next>", 3) == ("Yes.", "Two?")
    # Ordinary text is shown whole, also when it ends like the start of the tag.
    for text in ("5 < 8 and <b>bold</b>", "ends with <ne", "<", ""):
        assert in_pieces(text, 2) == (text, "")
    # What is not a short question stays in the answer: nothing the model wrote is lost.
    long = "word " * 40
    assert in_pieces(f"Yes.<next>{long}</next>", 7) == (f"Yes.{long}", "")
    assert in_pieces(f"Yes.<next>{long}", 7) == (f"Yes.{long}", "")
    assert in_pieces("Yes.<next> </next>", 7) == ("Yes. ", "")
    # An offer from the model is no question of the user's: it stays in the answer, as the model's own words.
    offer = "Would you like me to chart them?"
    assert in_pieces(f"Yes.\n\n<next>{offer}</next>", 6) == (f"Yes.\n\n{offer}", "")


def test_a_suggested_question_is_one_plain_line():
    assert short_question("  **Which trees\nare dead?** ") == "Which trees are dead?"
    # A character that turns the writing direction, a bell and a tab do not reach the question box.
    assert short_question("Show\u202e them\x07 on\tthe map") == "Show them on the map"
    arabic = "وريني الأشجار دي على الخريطة؟"
    assert short_question(arabic) == arabic
    assert short_question("ok") == "" and short_question("x" * 141) == ""
    # The box holds the user's words: an offer from the model is not put there.
    for offer in (
        "Would you like to check the rest of the suspect records?",
        "Should we propose correcting the hazard for TR-0003?",
        "هل تريد عرض الشجرة TR-0003 على الخريطة؟",
    ):
        assert short_question(offer) == ""
    for own in ("Show these trees on the map", "Can I export this table?"):
        assert short_question(own) == own
    assert short_question("x" * 140) == "x" * 140


def test_the_page_is_offered_the_models_next_question_and_the_answer_does_not_show_it(
    config,
):
    script = Pieces(
        5,
        wants("describe_access"),
        says("I can read 40 trees.\n\n<next>Which records look wrong?</next>"),
    )
    agent, events = talk(config, script)
    assert "".join(e["text"] for e in of(events, "text")) == "I can read 40 trees.\n\n"
    assert events[-2:] == [
        {"type": "suggestion", "text": "Which records look wrong?"},
        {"type": "done"},
    ]
    assert log(agent)[-1] == ("agent", "suggest", "ok")
    said = json.loads(agent.store.log_rows()[-1]["details"])
    assert said == {"question": "Which records look wrong?"}
    # The model is asked for it, in the user's voice, and next time it reads its own answer as it wrote it.
    assert "<next>" in script.seen[0]["instructions"]
    assert "never an offer" in script.seen[0]["instructions"]
    assert "Propose only a change the user asked for" in script.seen[0]["instructions"]
    assert "<next>Which records" in agent.chats["test"][-1]["content"][0]["text"]


def test_a_question_is_offered_only_after_a_final_answer_with_the_tools_on(config):
    # With MCP off the model is not asked for one, and one it writes anyway is not offered.
    off = Script(says("MCP is off.<next>Which trees are dead?</next>"))
    _, events = talk(config, off, mcp=False)
    assert [(e["type"], e.get("text")) for e in events] == [
        ("text", "MCP is off."),
        ("done", None),
    ]
    assert "<next>" not in off.seen[0]["instructions"]

    # One written beside a tool call is not the last word of the answer.
    early = wants("describe_access")
    early.text = "Let me look.<next>Not this one</next>"
    words = {"type": "model_output", "content": [{"type": "text", "text": early.text}]}
    early.steps.insert(0, words)
    agent, events = talk(config, Script(early, says("Done.")))
    assert [e["text"] for e in of(events, "text")] == ["Let me look.", "Done."]
    assert not of(events, "suggestion") and ("agent", "suggest", "ok") not in log(agent)

    # A try that was dropped does not count: the question comes from the answer that was kept.
    _, events = talk(config, Twice(says("Hello.<next>New one?</next>")))
    assert [(e["type"], e.get("text")) for e in events] == [
        ("text", "Hello."),
        ("again", None),
        ("text", "Hello."),
        ("suggestion", "New one?"),
        ("done", None),
    ]


# --- through the web server, with the MCP server as its own program ---------
def served(config, key="the-key"):
    """Start the web server for one test. Gives its address, the stand-in model and the agent.
    key: the page key. None leaves it to the config, as the web command does."""
    script = Script()
    agent = make_agent(config, script)
    app = build_app(config, agent, key=key)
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


@pytest.fixture
def site(config):
    yield from served(config)


def with_map(config, item=WEBMAP, tree_id="tree_id"):
    """The same settings, with a web map named in them."""
    text = config.path.read_text(encoding="utf-8")
    text = text.replace('tree_id = "tree_id"', f'tree_id = "{tree_id}"')
    config.path.write_text(
        text.replace("[fields]", f'[map]\nwebmap = "{item}"\n\n[fields]'),
        encoding="utf-8",
    )
    return Config(config.path)


@pytest.fixture
def map_site(config):
    yield from served(with_map(config))


OURS = {"X-Tree-Agent": "the-key"}


@pytest.fixture
def open_site(config):
    """The server as it comes, without the page key: this computer is trusted."""
    yield from served(config, key=None)


def test_without_the_page_key_the_server_answers_its_own_page_and_no_other_site(
    open_site,
):
    url, _, agent = open_site
    page = {"X-Tree-Agent": "page"}
    assert requests.get(f"{url}/api/status", headers=page, timeout=30).ok
    # As a browser sends it from the page itself: with the address the page was opened at.
    own = {**page, "Origin": url, "Sec-Fetch-Site": "same-origin"}
    closed = requests.post(
        f"{url}/api/approvals/x/decision", json={}, headers=own, timeout=30
    )
    assert closed.status_code == 400 and "closed" in closed.json()["error"]
    # A page of another site cannot send the header, and the address it comes from gives it away.
    for sent in (
        {},
        {**page, "Origin": "https://example.com"},
        {**page, "Origin": "http://127.0.0.1:3000"},  # another program's page here
        {**page, "Origin": "null"},
        {**page, "Sec-Fetch-Site": "cross-site"},
    ):
        asked = requests.get(f"{url}/api/status", headers=sent, timeout=30)
        assert asked.status_code == 403, sent
        told = requests.post(
            f"{url}/api/chat", json={"message": "Hi"}, headers=sent, timeout=30
        )
        assert told.status_code == 403, sent
    # The page that is being built reaches the server from its own address.
    dev = {**page, "Origin": "http://127.0.0.1:5173"}
    assert requests.get(f"{url}/api/status", headers=dev, timeout=30).ok
    assert log(agent) == [("unknown", "/api/status", "denied")]


def test_only_the_page_with_the_key_is_answered(site):
    url, _, agent = site
    guess = {"X-Tree-Agent": "1"}
    assert requests.get(f"{url}/api/status", timeout=30).status_code == 403
    assert (
        requests.get(f"{url}/api/trees", headers=guess, timeout=30).status_code == 403
    )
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
    # No address of this page goes to the other sites it loads from, such as the basemap.
    assert ("Referrer-Policy", "no-referrer") in HEADERS
    assert page.headers["Referrer-Policy"] == "no-referrer"
    assert page.json()["reviewer"] == "reviewer_1"
    # The ArcGIS sign-in stays in the server: the page is never sent it.
    assert agent.token and agent.token not in page.text


def test_the_page_is_told_which_tools_the_model_has(site):
    url, _, agent = site
    answer = requests.get(f"{url}/api/status", headers=OURS, timeout=30)
    status = answer.json()
    tools = {tool["name"]: tool for tool in status["mcp"]["tools"]}
    assert set(tools) == MCP_TOOLS
    # The MCP server says of each tool whether it only reads, and the page shows that.
    assert [name for name, tool in tools.items() if not tool["reads_only"]] == [
        "propose_correction"
    ]
    assert tools["propose_correction"]["inputs"] == [
        "tree_id",
        "field",
        "proposed_value",
        "reason",
    ]
    assert "does NOT change the layer" in tools["propose_correction"]["description"]
    assert tools["find_suspect_records"]["inputs"] == []
    assert [(tool["name"], tool["inputs"]) for tool in status["app_tools"]] == [
        ("apply_correction", ["proposal"]),
        ("show_on_map", ["tree_ids"]),
        ("show_chart", ["group_by", "conditions", "hazard", "title"]),
        ("style_map", ["color_by", "colors", "size_by_diameter", "label_by"]),
    ]
    assert agent.token not in answer.text


# --- the reviewer's own web map ---------------------------------------------
def test_the_page_reads_the_web_map_through_the_server_and_only_reads(map_site, config):
    url, _, agent = map_site
    layer, service = config.read_url, config.read_url.rsplit("/", 1)[0]
    status = requests.get(f"{url}/api/status", headers=OURS, timeout=30).json()
    # The map has a key of its own: it opens the web map's layers, and it cannot answer a card.
    door = url + status["map"].pop("door")
    assert door.startswith(f"{url}/api/arcgis/") and not door.endswith("the-key")
    assert status["map_problem"] == "" and status["map"] == {
        "title": "Maadi trees (test)",
        "through": [layer],
        "trees": layer,
        "fields": {
            name: name
            for name in "tree_id species diameter_cm condition hazard district".split()
        },
    }
    described = requests.get(f"{url}/api/webmap", headers=OURS, timeout=30).json()
    inside = described["operationalLayers"][0]["layers"][0]
    # The private layer lost its item ID: the page has no reason to ask the portal for that item.
    assert inside["url"] == layer and "itemId" not in inside
    # The style that item keeps for the layer comes with the description instead.
    assert inside["layerDefinition"] == STYLE
    assert described["operationalLayers"][1][
        "itemId"
    ]  # a layer on another site is left as it was

    # The page's map shows its key in the address. The description of a layer of the web map and query pass.
    about = requests.get(f"{door}?{layer}?f=json", timeout=30)
    assert about.json()["objectIdField"] == "OBJECTID"
    # The edit dates are left out: with them the map would not read the trees again after a save.
    assert (
        "editingInfo" in post(layer, {}, agent.token)
        and "editingInfo" not in about.json()
    )
    # The answer is always data: without f, ArcGIS would send a web page, so JSON is asked for.
    plain = requests.get(f"{door}?{layer}?callback=run", timeout=30)
    assert plain.json()["objectIdField"] == "OBJECTID"
    assert plain.headers["Content-Type"] == "application/json"
    # A sign-in the page sends is dropped: ArcGIS gets the server's.
    asked = requests.get(
        f"{door}?{layer}/query?where=1%3D1&outFields=tree_id&f=json&token=from-the-page",
        timeout=30,
    )
    assert len(asked.json()["features"]) == 25
    long = requests.post(
        f"{door}?{layer}/query",
        data={
            "where": "tree_id='TR-9005'",
            "outFields": "tree_id,diameter_cm",
            "f": "json",
        },
        timeout=30,
    )
    assert long.json()["features"][0]["attributes"] == {
        "tree_id": "TR-9005",
        "diameter_cm": 280,
    }
    binary = requests.get(
        f"{door}?{layer}/query?where=1%3D1&outFields=tree_id&f=pbf", timeout=30
    )
    assert (
        binary.content == PBF
        and binary.headers["Content-Type"] == "application/x-protobuf"
    )
    for answer in (about, asked, long):
        assert agent.token not in answer.text  # the sign-in stays in the server

    # Nothing else passes: no edit, no other layer of the service, not the review view, no other site,
    # no other key, no way around.
    edit = {
        "updates": json.dumps([{"attributes": {"OBJECTID": 5, "diameter_cm": 28}}]),
        "f": "json",
    }
    refused = [
        requests.post(f"{door}?{layer}/applyEdits", data=edit, timeout=30),
        requests.post(f"{door}?{config.edit_url}/applyEdits", data=edit, timeout=30),
        requests.get(f"{door}?{config.edit_url}?f=json", timeout=30),
        requests.get(f"{door}?{layer}/query/../applyEdits?f=json", timeout=30),
        requests.get(f"{door}?{layer}?f=html", timeout=30),
        requests.get(f"{door}?{service}?f=json", timeout=30),
        requests.get(f"{door}?{service}/1?f=json", timeout=30),
        requests.get(f"{door}?{service}/٠/query?where=1%3D1&f=json", timeout=30),
        requests.get(f"{door}?https://[", timeout=30),
        requests.get(f"{url}/api/arcgis/the-key?{layer}?f=json", timeout=30),
        requests.get(f"{door}?{layer.replace('://', '://x@')}?f=json", timeout=30),
        requests.get(
            f"{door}?https://example.com/arcgis/rest/services/other/FeatureServer/0",
            timeout=30,
        ),
        requests.get(
            f"{door}?{config.portal}/sharing/rest/community/self?f=json", timeout=30
        ),
        requests.get(f"{url}/api/arcgis/a-guess?{layer}?f=json", timeout=30),
        requests.get(f"{url}/api/webmap", timeout=30),
    ]
    assert [answer.status_code for answer in refused] == [403] * 15
    assert live(config, "TR-9005", "diameter_cm") == 280
    assert ("page", "map", "denied") in log(agent)


def test_a_web_map_that_cannot_be_used_is_said_and_the_built_in_map_stays(
    config, tmp_path
):
    token = reader_token()
    unknown = WebMap(with_map(config, "f" * 32))
    unknown.open(token)
    assert unknown.shown() is None and "does not exist" in unknown.problem
    assert "cannot be shown" in unknown.problem and token not in unknown.problem
    with pytest.raises(PermissionError):  # and nothing is read through it
        unknown.read(config.read_url, [], token)

    fresh = tmp_path / "other.toml"
    fresh.write_text(
        config.path.read_text(encoding="utf-8").replace(
            f'webmap = "{"f" * 32}"', f'webmap = "{WEBMAP}"'
        )
    )
    private = WebMap(Config(fresh))
    private.open(None)  # nobody signed in: the web map is private
    assert private.shown() is None and "permissions" in private.problem

    fresh.write_text(
        fresh.read_text().replace('tree_id = "tree_id"', 'tree_id = "no_such_field"')
    )
    other = WebMap(Config(fresh))
    other.open(token)
    assert other.shown() is None and "has the field no_such_field" in other.problem

    fresh.write_text(fresh.read_text().replace(WEBMAP, "not-an-item-id"))
    with pytest.raises(SystemExit, match="32 letters and digits"):
        Config(fresh)

    none = WebMap(config)  # the settings these tests started with name no web map
    none.open(token)
    assert none.shown() is None and none.problem == ""


def test_the_map_gets_its_trees_from_the_server_and_never_the_sign_in(site):
    url, _, agent = site
    answer = requests.get(f"{url}/api/trees", headers=OURS, timeout=30)
    trees = answer.json()
    assert len(trees) == 40 and agent.token not in answer.text
    palm = next(tree for tree in trees if tree["tree_id"] == "TR-9005")
    assert (palm["species"], palm["diameter_cm"]) == ("Date palm", 280.0)
    assert palm["object_id"] == 5 and 31 < palm["lon"] < 32 and 29 < palm["lat"] < 31
    # Only the mapped fields and the point. Nothing else from the layer, such as who made the record.
    mapped = "tree_id species diameter_cm condition hazard district survey_date hazard_details notes"
    assert set(palm) == {*mapped.split(), "lon", "lat", "object_id"}

    agent.token = "ended"  # ArcGIS now refuses the server, and the page is told why
    refused = requests.get(f"{url}/api/trees", headers=OURS, timeout=30)
    assert refused.status_code == 502 and "Token Required" in refused.json()["error"]


def test_the_map_gets_no_trees_when_the_read_address_accepts_edits(site, config):
    url, _, agent = site
    agent.config.read_url = config.edit_url
    refused = requests.get(f"{url}/api/trees", headers=OURS, timeout=30)
    assert refused.status_code == 502 and "accepts edits" in refused.json()["error"]


def test_the_whole_round_through_the_web_server(site, config):
    url, script, agent = site
    assert requests.get(f"{url}/api/status", headers=OURS, timeout=30).json()["mcp"][
        "connected"
    ]
    assert {t["name"] for t in agent.mcp_tools} == MCP_TOOLS

    script.answers += [
        propose_note(),
        says("Saved.\n\n<next>Which trees are dead?</next>"),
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
        "approval",
        "approval_closed",
        "tool_result",
        "text",
        "suggestion",
        "done",
    ]
    assert live(config, "TR-9009", "notes") == NOTE
    assert agent.store.broken_log_line() is None
    # The map's next read shows the saved value.
    trees = requests.get(f"{url}/api/trees", headers=OURS, timeout=30).json()
    assert next(t for t in trees if t["tree_id"] == "TR-9009")["notes"] == NOTE
