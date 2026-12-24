"""The only code that changes the layer.

The chat page's server calls it in one place: after a person presses Approve on a card. The MCP server never
loads this file, so nothing the AI can call reaches it.
"""
import json

from .arcgis import ArcGISError, ReadOnlyLayer


class EditableLayer(ReadOnlyLayer):
    """The review view. Besides reading, it can send one kind of edit: an update to a record's attributes."""

    operations = ("", "query", "applyEdits")

    def update(self, attributes):
        answer = self.send("applyEdits", {"updates": json.dumps([{"attributes": attributes}]),
                                          "rollbackOnFailure": "true"})
        result = (answer.get("updateResults") or [{}])[0]
        if not result.get("success"):
            raise ArcGISError((result.get("error") or {}).get("description", "The layer refused the edit."))
