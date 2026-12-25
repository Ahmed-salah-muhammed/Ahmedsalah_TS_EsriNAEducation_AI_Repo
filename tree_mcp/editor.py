"""The only code that changes the layer, and the checks that come before every save.

decide() runs in one situation: a person has answered. On a card in the web page, or in the window of the
desktop server (desktop.py). The MCP server that the web page starts never loads this file, so nothing the AI
can call there reaches it.
"""
import json
from datetime import datetime

from .arcgis import ArcGISError, ReadOnlyLayer, hide
from .trees import NEEDS_EVIDENCE, TreeLayer, clean_value, shown


# What the reviewer can do when ArcGIS does not let this sign-in edit. Found by ArcGIS's own words.
WAYS_OUT = (
    ("no permission to edit",
     "The usual reason: the review view lets editors edit only the features they added themselves. In ArcGIS "
     "Online, open the review view's Settings and, under 'What features can editors edit', allow all features. "
     "Or sign in as the layer's owner."),
    ("do not have permissions",
     "This sign-in may not edit the review view. Give the credentials item access to that view and the "
     "privilege Features > Edit, or sign in as the layer's owner."),
)


def way_out(said):
    """What to do about a refusal, as a sentence with a space after it. "" when ArcGIS's words are not known."""
    return next((f"{advice} " for words, advice in WAYS_OUT if words in said.lower()), "")


class EditableLayer(ReadOnlyLayer):
    """The review view. Besides reading, it can send one kind of edit: an update to a record's attributes."""

    operations = ("", "query", "applyEdits")

    def update(self, attributes):
        answer = self.send("applyEdits", {"updates": json.dumps([{"attributes": attributes}]),
                                          "rollbackOnFailure": "true"})
        result = (answer.get("updateResults") or [{}])[0]
        if not result.get("success"):
            said = (result.get("error") or {}).get("description", "The layer refused the edit.")
            raise ArcGISError(hide(str(said), self._token))


def read_view(config, token):
    """The read-only view, which the MCP server reads too. Stops if that address accepts edits."""
    layer = TreeLayer(ReadOnlyLayer(config.read_url, token), config)
    if layer.can_edit:
        raise ArcGISError("Stopped: the read layer accepts edits. Point read_url at a view with editing off.")
    return layer


def decide(config, store, token, who, proposal, accept, value="", evidence=""):
    """A person's answer to one waiting proposal. On a yes this saves one field of one record, then checks it.

    who: the name the log gives to the decision. proposal: the row from the queue. value: what to save, which
    the person may have corrected. evidence: how they checked.
    Returns (status, message), where status is rejected, stale, failed or applied.
    Raises ValueError or ArcGISError when the answer cannot be used as it is, for example when evidence is
    missing: nothing is saved, and the proposal goes on waiting.
    """
    evidence = evidence.strip()[:300]
    p = proposal
    number, tree_id, field = p["id"], p["tree_id"], p["field"]
    facts = {"proposal": number, "tree_id": tree_id, "field": field}

    if not accept:
        store.close_proposal(number, "rejected", None, who, evidence)
        store.log(who, "reject", "ok", **facts, evidence=evidence)
        return "rejected", f"The reviewer declined proposal {number}. {tree_id} was not changed."
    try:
        if field in NEEDS_EVIDENCE and len(evidence) < 5:
            raise ValueError("Say how you checked this, for example 'photo' or 'measured on site'.")
        layer = read_view(config, token)
        trees = layer.read()
        districts = sorted({t["district"] for t in trees if t["district"]})
        final = clean_value(field, value, districts, datetime.now(layer.zone).date())
        # Look again at the live record. Someone may have changed it since the agent read it.
        live = [t for t in trees if t["tree_id"] == tree_id]
        if len(live) != 1:
            raise ValueError(f"{len(live)} records have the ID {tree_id}. Fix that by hand first.")
        before = live[0][field]
        if before == p["current_value"] and final == before:
            raise ValueError(f"{field} is already {final}.")
    except (ValueError, ArcGISError) as problem:
        store.log(who, "accept", "refused", **facts, message=str(problem))
        raise
    if before != p["current_value"]:
        store.close_proposal(number, "stale", None, who, evidence)
        store.log(who, "accept", "stopped", **facts, live_value=before, expected=p["current_value"])
        return "stale", f"Not saved. {tree_id} changed after the agent read it: {field} is now {shown(before)}."

    # One record, one field. Then read the record again to be sure.
    object_id = live[0]["object_id"]
    facts |= {"before": before, "after": final}
    store.log(who, "edit", "started", **facts, agent_proposed=p["proposed_value"], evidence=evidence)
    try:
        EditableLayer(config.edit_url, token).update(
            {layer.oid: object_id, layer.columns[field]["name"]: layer.to_raw(field, final)})
    except (ArcGISError, ValueError) as problem:  # ArcGIS refused: nothing was saved, and the proposal waits on
        store.log(who, "edit", "error", **facts, message=str(problem))
        said = str(problem).strip()
        said += "" if said.endswith((".", "!", "?")) else "."
        return "failed", (f"Not saved. ArcGIS refused the change to {tree_id}: {said} {way_out(said)}"
                          f"Proposal {number} is still waiting.")
    try:
        now = [t[field] for t in read_view(config, token).read() if t["object_id"] == object_id]
        if now != [final]:
            raise ArcGISError(f"After the save the layer shows {shown(now[0]) if now else 'no record'}.")
    except (ArcGISError, ValueError) as problem:
        store.log(who, "edit", "error", **facts, message=str(problem))
        return "failed", f"Not saved, or not confirmed: {problem} Check {tree_id} in the review app."
    store.close_proposal(number, "applied", final, who, evidence)
    store.log(who, "edit", "ok", **facts)
    return "applied", f"Saved. {tree_id}: {field} changed from {shown(before)} to {final}"
