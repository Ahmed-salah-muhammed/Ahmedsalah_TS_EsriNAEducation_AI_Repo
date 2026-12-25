"""The agent's side, tested through a real MCP client."""

import json
import subprocess
import sys

import anyio
import pytest
from mcp import Client

from tree_mcp.arcgis import (
    ArcGISError,
    ReadOnlyLayer,
    reader_token,
)
from tree_mcp.config import ROOT
from tree_mcp.server import build_server
from tree_mcp.store import Store
from tree_mcp.trees import TreeLayer


def call(config, *calls):
    """Send tool calls as an AI client would. Returns (is_error, data) for each."""

    async def go():
        answers = []
        async with Client(build_server(config)) as client:
            for name, arguments in calls:
                r = await client.call_tool(name, arguments)
                text = r.content[0].text
                answers.append((r.is_error, text if r.is_error else json.loads(text)))
        return answers

    return anyio.run(go)


def test_tools_offer_no_way_to_edit(config):
    async def names():
        async with Client(build_server(config)) as client:
            return {t.name for t in (await client.list_tools()).tools}

    assert anyio.run(names) == {
        "describe_access",
        "query_trees",
        "summarize_trees",
        "find_suspect_records",
        "propose_correction",
        "list_proposals",
    }


def test_each_tool_says_whether_it_only_reads(config):
    async def said():
        async with Client(build_server(config)) as client:
            return {
                t.name: t.annotations.read_only_hint
                for t in (await client.list_tools()).tools
            }

    # One tool writes, and only to the local queue. The rest only read.
    assert [name for name, reads in anyio.run(said).items() if not reads] == [
        "propose_correction"
    ]


def test_most_poor_trees_question_has_live_numbers_and_ids(config):
    (_, answer), (_, everything) = call(
        config,
        ("summarize_trees", {"group_by": "district", "conditions": ["Poor"]}),
        ("query_trees", {}),
    )
    assert (
        sum(g["all_trees"] for g in answer["groups"])
        == everything["total_matching"]
        == 40
    )
    for group in answer["groups"]:
        expected = [
            t["tree_id"]
            for t in everything["trees"]
            if t["district"] == group["district"] and t["condition"] == "Poor"
        ]
        assert group["tree_ids"] == expected and group["matching"] == len(expected)
    counts = [g["matching"] for g in answer["groups"]]
    assert counts == sorted(counts, reverse=True)


def test_every_planted_problem_is_found_and_nothing_else(config):
    ((_, answer),) = call(config, ("find_suspect_records", {}))
    assert {(f["tree_id"], f["rule"]) for f in answer["findings"]} == {
        ("TR-9005", "diameter_species"),
        ("TR-9009", "hazard_no_notes"),
        ("TR-9014", "hazard_mismatch"),
        ("TR-9018", "date_future"),
        ("TR-9021", "dead_no_hazard"),
        ("TR-9023", "id_duplicate"),
        ("TR-9028", "choice"),
        ("TR-9036", "location"),
    }


def test_proposal_waits_and_layer_stays_the_same(config):
    (error, proposal), (_, after) = call(
        config,
        (
            "propose_correction",
            {
                "tree_id": "TR-9005",
                "field": "diameter_cm",
                "proposed_value": "28",
                "reason": "280 cm is above the review limit for a date palm.",
            },
        ),
        ("query_trees", {"tree_ids": ["TR-9005"]}),
    )
    assert not error and proposal["status"] == "pending"
    assert after["trees"][0]["diameter_cm"] == 280


@pytest.mark.parametrize(
    "change, message",
    [
        ({"proposed_value": "999"}, "between 0 and 300"),
        ({"proposed_value": "nan"}, "between 0 and 300"),
        ({"proposed_value": "280"}, "already"),
        ({"field": "condition", "proposed_value": "Excellent"}, "must be one of"),
        ({"field": "survey_date", "proposed_value": "2999-01-01"}, "future"),
        ({"field": "district", "proposed_value": "Zamalek"}, "must be one of"),
        ({"field": "tree_id", "proposed_value": "TR-0001"}, "validation error"),
        ({"tree_id": "TR-9023"}, "2 records"),
        ({"tree_id": "x' OR '1'='1"}, "0 records"),
    ],
)
def test_bad_proposals_are_refused(config, change, message):
    proposal = {
        "tree_id": "TR-9005",
        "field": "diameter_cm",
        "proposed_value": "28",
        "reason": "Looks like a missed decimal point.",
    }
    ((error, text),) = call(config, ("propose_correction", proposal | change))
    assert error and message in text
    assert Store(config.database).proposals() == []


def test_every_call_is_logged_even_to_a_tool_that_does_not_exist(config):
    call(
        config,
        ("query_trees", {"district": "Degla"}),
        ("apply_edits", {"tree_id": "TR-9005"}),
    )
    store = Store(config.database)
    assert [(r["action"], r["outcome"]) for r in store.log_rows()] == [
        ("query_trees", "ok"),
        ("apply_edits", "error"),
    ]
    assert "Degla" in store.log_rows()[0]["details"]
    assert store.broken_log_line() is None


def test_agent_stops_if_its_address_accepts_edits(config):
    config.read_url = config.edit_url
    ((error, text),) = call(config, ("query_trees", {}))
    assert error and "accepts edits" in text


def test_reader_refuses_to_send_an_edit(config):
    with pytest.raises(PermissionError):
        ReadOnlyLayer(config.read_url).send("applyEdits", {})


def test_a_private_layer_is_not_read_without_the_sign_in(config):
    with pytest.raises(ArcGISError, match="Token Required"):
        ReadOnlyLayer(config.read_url).info()


def test_fields_outside_the_list_are_never_read(config):
    tree = TreeLayer(ReadOnlyLayer(config.read_url, reader_token()), config).read(
        "TR-9005"
    )[0]
    assert "Creator" not in tree and tree["species"] == "Date palm"


def test_server_process_does_not_load_the_edit_code():
    code = "import sys, tree_mcp.server; print(bool({'tree_mcp.editor', 'tree_mcp.desktop'} & set(sys.modules)))"
    assert (
        subprocess.run(
            [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True
        ).stdout.strip()
        == "False"
    )
    for name in ("server", "arcgis", "trees", "checks", "store"):
        assert "applyEdits" not in (ROOT / "tree_mcp" / f"{name}.py").read_text(
            encoding="utf-8"
        )


def test_server_starts_over_stdio_as_the_web_server_starts_it(config, tmp_path):
    from mcp import StdioServerParameters

    async def go():
        server = StdioServerParameters(
            command=sys.executable,
            args=["-m", "tree_mcp", "server"],
            env={
                "PYTHONPATH": str(ROOT),
                "TREE_AGENT_CONFIG": str(config.path),
                "TREE_AGENT_DATA": str(tmp_path),
                "TREE_READ_TOKEN": reader_token(),
            },
        )
        async with Client(server) as client:
            return await client.call_tool("describe_access", {})

    assert json.loads(anyio.run(go).content[0].text)["records_in_layer"] == 40
