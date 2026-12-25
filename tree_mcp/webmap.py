"""The reviewer's own web map, for the page's map.

The page holds no ArcGIS sign-in. So this program reads the web map with the server's sign-in and hands the
page its description, and the page's map then asks for the private layers through read() below.
Two kinds of request are passed on to ArcGIS, and no other: the description of a layer that is in the web
map, and query on it. Another layer of the same service does not pass, and nothing that edits has an
address here. The sign-in goes to one place only: the organization's hosted services, where the read view
lives. The answer is data, JSON or the binary form of it: a web page from ArcGIS is never handed to the
browser under this app's own address.
"""
import json
import re
from urllib.parse import urlsplit

import requests

from .arcgis import REFERER, ArcGISError, post

# What the page's map can find and restyle in the web map, by its name in the brief.
DRAWN = ("tree_id", "species", "diameter_cm", "condition", "hazard", "district")
ITEM = re.compile(r"[0-9a-f]{32}")


def layers_in(data):
    """Every layer and table of a web map, also the ones inside groups."""
    waiting = [*(data.get("operationalLayers") or []), *(data.get("tables") or []),
               *((data.get("baseMap") or {}).get("baseMapLayers") or [])]
    while waiting:
        layer = waiting.pop()
        if isinstance(layer, dict):
            yield layer
            waiting += layer.get("layers") or []


def without_edit_dates(content):
    """A layer's description without its edit dates. The map component reads a layer again only when
    those dates have moved, and an edit that was saved through another view of the layer may not move them
    here. Without the dates it reads the trees again whenever the page asks it to."""
    try:
        described = json.loads(content)
    except ValueError:
        return content
    if isinstance(described, dict) and described.pop("editingInfo", None) is not None:
        return json.dumps(described).encode()
    return content


class WebMap:
    """What the page may read of one web map. Opened once, when the server starts."""

    def __init__(self, config):
        self.item = config.webmap  # the item ID, or "" for the built-in map
        self.portal = config.portal
        self.wanted = {name: config.fields.get(name, name).lower() for name in DRAWN}
        # For https://host/ORG/arcgis/rest/services/NAME/FeatureServer/0 this is https://host/ORG/arcgis/rest/services/
        start, found, _ = config.read_url.partition("/rest/services/")
        self.home = start + found if found else None
        self.layers = set()  # the layers the page may read: each one's address, such as .../FeatureServer/0
        self.data = None     # the web map's description, as the page gets it
        self.title = ""
        self.trees = None    # the layer that holds the trees: {"url", "fields": name in the brief -> field}
        self.problem = ""    # why the web map is not shown
        self.opened = False

    def open(self, token):
        """Read the web map and note which layers the page may read. It never stops the server: a web map
        that cannot be used leaves a sentence in self.problem, and the page shows its built-in map."""
        self.opened = True
        if not self.item:
            return
        unread = ""  # what ArcGIS said about a layer it would not describe
        try:
            about = post(f"{self.portal}/sharing/rest/content/items/{self.item}", {}, token)
            if about.get("type") != "Web Map":
                raise ArcGISError(f"The item is a {about.get('type') or 'thing of another kind'}, not a web map.")
            data = post(f"{self.portal}/sharing/rest/content/items/{self.item}/data", {}, token)
            for layer in layers_in(data):
                address = str(layer.get("url") or "").split("?")[0].rstrip("/")
                ours = self.home and re.fullmatch(
                    re.escape(self.home) + r"(?:(?!\.)[\w.-]+/){1,2}FeatureServer/([0-9]+)", address, re.ASCII)
                if not ours:
                    continue  # the page asks for this layer itself, without a sign-in: it works if it is public
                self.layers.add(address)
                # The layer's item is private, so the page cannot ask the portal for it. A style that is kept
                # on that item, and not in the web map, is fetched here in its place.
                item = str(layer.pop("itemId", ""))
                if "layerDefinition" not in layer and ITEM.fullmatch(item):
                    layer.update(self.kept_on_item(item, int(ours[1]), token))
                if not self.trees:
                    try:
                        fields = post(address, {}, token).get("fields") or []
                    except ArcGISError as problem:  # this layer will not draw, and another may hold the trees
                        unread = f" One layer could not be read: {problem}"
                        continue
                    named = {field["name"].lower(): field["name"] for field in fields}
                    if self.wanted["tree_id"] in named:
                        self.trees = {"url": address, "fields": {
                            name: named[field] for name, field in self.wanted.items() if field in named}}
            if not self.trees:
                raise ArcGISError(f"None of its layers on {urlsplit(self.home or self.portal).hostname} "
                                  f"has the field {self.wanted['tree_id']}.{unread}")
        except (ArcGISError, KeyError, TypeError, AttributeError) as problem:
            words = problem if isinstance(problem, ArcGISError) else "Its description could not be read."
            self.problem = (f"The web map {self.item} cannot be shown. {words} With a client ID and secret, give "
                            "the credentials item access to the web map and to the layers in it.")
            self.layers.clear()
            self.trees = None
            return
        self.title, self.data = str(about.get("title") or ""), data

    def kept_on_item(self, item, index, token):
        """The style a layer's own item keeps for it: {"layerDefinition": ...}, or nothing."""
        try:
            kept = post(f"{self.portal}/sharing/rest/content/items/{item}/data", {}, token).get("layers") or []
        except ArcGISError:  # an item without a style of its own answers with nothing
            return {}
        for layer in kept:
            if isinstance(layer, dict) and layer.get("id") == index and isinstance(layer.get("layerDefinition"), dict):
                return {"layerDefinition": layer["layerDefinition"]}
        return {}

    def shown(self):
        """What the page needs to show the web map, or None for the built-in map."""
        if not self.data:
            return None
        return {"title": self.title, "through": sorted(self.layers), "trees": self.trees["url"],
                "fields": self.trees["fields"]}

    def target(self, address):
        """The address to ask ArcGIS, when the page may read it: a layer of the web map, or query on it.
        None for anything else."""
        try:
            parts = urlsplit(address)
        except ValueError:
            return None
        plain = f"{parts.scheme}://{parts.netloc}{parts.path}".rstrip("/")
        return plain if plain.removesuffix("/query") in self.layers else None

    def read(self, address, params, token):
        """Ask ArcGIS for one address the page may read. params: (name, value) pairs from the page.
        Returns the status, the content type and the body. The sign-in is added here and cut from the answer."""
        target = self.target(address)
        if target is None:
            raise PermissionError("Only the layers of the web map can be read here, and only read.")
        # Not the page's own sign-in, if it sent one, and no wrapping of the answer in a script.
        body = {name: value for name, value in params if name.lower() not in ("token", "callback")}
        form = body.setdefault("f", "json")  # without it ArcGIS answers with a web page
        if form not in ("json", "pbf"):
            raise PermissionError("Only data is passed on here: f=json or f=pbf.")
        if token:
            body["token"] = token
        try:
            # The sign-in goes in the body, never in the address. No redirects: one could carry it to another site.
            answer = requests.post(target, data=body, headers={"Referer": REFERER}, timeout=30, allow_redirects=False)
        except requests.RequestException as problem:
            raise ArcGISError(f"Could not read from {urlsplit(target).hostname}: {type(problem).__name__}") from problem
        content = answer.content.replace(token.encode(), b"(sign-in)") if token else answer.content
        # The browser is told what the answer is here, not by ArcGIS: an error to a pbf request comes as JSON.
        binary = form == "pbf" and "json" not in answer.headers.get("Content-Type", "").lower()
        if not binary and not target.endswith("/query"):
            content = without_edit_dates(content)
        return answer.status_code, "application/x-protobuf" if binary else "application/json", content
