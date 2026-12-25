"""A mock of the ArcGIS REST API, for the tests only. It is not part of the app.

It answers the addresses the app calls: the two ways to sign in (oauth2/token for the app, generateToken
for a person), community/self, which says whose token it is, and for a layer its description, query and
applyEdits. Both layers are private, as the real ones are:
every request to a layer needs a token. There is one web map, private too: its item and its description.
The trees are test data, with one planted problem for each rule the app checks.
"""
import json
import random
import re
import secrets
from datetime import date, datetime, time, timedelta, timezone

from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

# Two sets of app credentials, as an ArcGIS Online member would create them.
EDITOR = ("test-app", "test-secret")       # may read both layers and update the review view
READER = ("read-only-app", "test-secret")  # may read, but its credentials have no privilege to edit
PERSON = ("reviewer_2", "test-password")   # a member who signs in with a username and password, and may edit
OWN_ONLY = "trees_own"  # a second review view: there, editors may edit only the features they added themselves
WEBMAP = "0123456789abcdef0123456789abcdef"  # the item ID of the one web map
STYLE = {"drawingInfo": {"renderer": {"type": "simple"}}}  # the style kept on the tree layer's own item
PBF = b"\x0a\x04tree"                       # what query answers when asked for the binary format

SPECIES = {"ficus": "Ficus", "neem": "Neem", "acacia": "Acacia", "date_palm": "Date palm", "other": "Other"}
CONDITION = {"good": "Good", "fair": "Fair", "poor": "Poor", "dead": "Dead"}
SIZES = {"ficus": (35, 120), "neem": (15, 60), "acacia": (12, 50), "date_palm": (35, 60), "other": (10, 70)}
DISTRICTS = {"Sarayat": (31.256, 29.962), "Degla": (31.272, 29.958), "New Maadi": (31.287, 29.968),
             "Zahraa El Maadi": (31.310, 29.965)}


def milliseconds(day):
    return int(datetime.combine(day, time(10), timezone.utc).timestamp() * 1000)


def make_trees():
    """40 test trees. IDs start at TR-9001 so they never look like real survey records."""
    pick = random.Random(7)
    rows = []
    for n in range(1, 41):
        species, district = pick.choice(list(SPECIES)), pick.choice(list(DISTRICTS))
        x, y = DISTRICTS[district]
        rows.append({
            "OBJECTID": n, "tree_id": f"TR-{9000 + n}", "species": species,
            "diameter_cm": round(pick.uniform(*SIZES[species]), 1),
            "condition": pick.choices(list(CONDITION), [45, 30, 20, 0])[0], "hazard": "no", "district": district,
            "survey_date": milliseconds(date.today() - timedelta(days=pick.randint(1, 60))),
            "hazard_details": None, "notes": None, "Creator": "crew_member_1",
            "x": x + pick.uniform(-.006, .006), "y": y + pick.uniform(-.004, .004)})

    def plant(n, **changes):
        rows[n - 1].update(changes)
    plant(3, hazard="yes", hazard_details="Dead branch over the school gate")  # a hazard with details: no finding
    plant(5, species="date_palm", diameter_cm=280)                     # the example in the brief
    plant(9, species="neem", diameter_cm=41, hazard="yes")             # hazard with nothing written
    plant(14, hazard="no", hazard_details="Trunk split, leaning over the pavement")
    plant(18, survey_date=milliseconds(date.today() + timedelta(days=30)))
    plant(21, condition="dead", hazard="no")
    plant(24, tree_id="TR-9023")                                       # shares an ID with 23
    plant(28, condition=None)
    plant(36, x=31.0, y=30.2)                                          # far from Maadi
    return rows


def build_app():
    trees, tokens = make_trees(), {}  # tokens: access token -> the client ID or the username it was given to
    referers = {}                     # a person's token -> the address it is tied to

    def error(code, message):
        return JSONResponse({"error": {"code": code, "message": message, "details": []}})

    def domain(values):
        return {"type": "codedValue", "codedValues": [{"code": c, "name": n} for c, n in values.items()]}

    async def sign_in(request):
        """The OAuth 2.0 client credentials grant: a client ID and secret in, an access token out."""
        form = await request.form()
        app = (form.get("client_id"), form.get("client_secret"))
        if form.get("grant_type") != "client_credentials" or app not in (EDITOR, READER):
            return error(400, "Invalid client_id or client_secret")
        token = secrets.token_hex(16)
        tokens[token] = app[0]
        return JSONResponse({"access_token": token, "expires_in": int(form.get("expiration", 120)) * 60})

    async def person_sign_in(request):
        """generateToken: a username and password in, a token out, tied to the referer that was named."""
        form = await request.form()
        known = (form.get("username"), form.get("password")) == PERSON
        # Esri: the referer "is required when client has been set as referer".
        if not known or form.get("client") != "referer" or not form.get("referer"):
            return error(400, "Unable to generate token.")
        token = secrets.token_hex(16)
        tokens[token], referers[token] = PERSON[0], form.get("referer")
        ends = datetime.now(timezone.utc) + timedelta(minutes=int(form["expiration"]))
        return JSONResponse({"token": token, "expires": int(ends.timestamp() * 1000), "ssl": False})

    async def who(request):
        form = await signed_in(request)
        return JSONResponse({"username": tokens[form["token"]]}) if form else error(498, "Invalid token.")

    async def signed_in(request):
        """The request's form when it carries a valid token. None otherwise: the layers are private.
        A person's token counts only in a request that names the address the token is tied to."""
        form = await request.form()
        token = form.get("token")
        tied_to = referers.get(token)
        if token not in tokens or (tied_to and request.headers.get("referer") != tied_to):
            return None
        return form

    async def describe(request):
        if await signed_in(request) is None:
            return error(499, "Token Required")
        editable = request.path_params["name"] in ("trees", OWN_ONLY)
        # A view for editors' own features says so in its description, as ArcGIS does.
        rule = {"ownershipBasedAccessControlForFeatures": {
            "allowOthersToQuery": True, "allowOthersToUpdate": False, "allowOthersToDelete": False}}
        kinds = {"OBJECTID": "esriFieldTypeOID", "diameter_cm": "esriFieldTypeDouble",
                 "survey_date": "esriFieldTypeDate"}
        lists = {"species": domain(SPECIES), "condition": domain(CONDITION), "hazard": domain({"yes": "Yes", "no": "No"})}
        return JSONResponse({
            **(rule if request.path_params["name"] == OWN_ONLY else {}),
            "name": request.path_params["name"], "objectIdField": "OBJECTID",
            "editingInfo": {"lastEditDate": 1766000000000},  # as ArcGIS sends it: it does not move in this mock
            "capabilities": "Create,Delete,Query,Update,Editing" if editable else "Query",
            "fields": [{"name": f, "type": kinds.get(f, "esriFieldTypeString"), "domain": lists.get(f)}
                       for f in trees[0] if f not in ("x", "y")]})

    async def query(request):
        form = await signed_in(request)
        if form is None:
            return error(499, "Token Required")
        if form.get("f") == "pbf":
            return Response(PBF, media_type="application/x-protobuf")
        match = re.fullmatch(r"1=1|tree_id='(TR-\d{4})'", form["where"])
        if not match:
            return error(400, "Cannot perform query. Invalid query parameters.")
        rows = [t for t in trees if not match[1] or t["tree_id"] == match[1]]
        start, size = int(form.get("resultOffset", 0)), 25  # small pages, so paging is really used
        names = form["outFields"].split(",")
        return JSONResponse({"exceededTransferLimit": start + size < len(rows), "features": [
            {"attributes": {n: t[n] for n in names}, "geometry": {"x": t["x"], "y": t["y"]}}
            for t in rows[start:start + size]]})

    async def apply_edits(request):
        form = await signed_in(request)
        if form is None:
            return error(499, "Token Required")
        if request.path_params["name"] not in ("trees", OWN_ONLY):
            return error(400, "This operation is not supported.")
        if tokens[form["token"]] not in (EDITOR[0], PERSON[0]):
            return error(403, "You do not have permissions to access this resource or perform this operation.")
        # The app added none of the trees. On the view for editors' own features, only the owner may edit them.
        refused = request.path_params["name"] == OWN_ONLY and tokens[form["token"]] != PERSON[0]
        results = []
        for update in json.loads(form["updates"]):
            attributes = update["attributes"]
            tree = next(t for t in trees if t["OBJECTID"] == attributes["OBJECTID"])
            if refused:
                results.append({"objectId": tree["OBJECTID"], "success": False, "error": {
                    "code": 1009, "description": "No permission to edit the specified feature."}})
                continue
            tree.update(attributes)
            results.append({"objectId": tree["OBJECTID"], "success": True})
        return JSONResponse({"addResults": [], "updateResults": results, "deleteResults": []})

    async def service(request):
        if await signed_in(request) is None:
            return error(499, "Token Required")
        return JSONResponse({"layers": [{"id": 0, "name": request.path_params["name"]}]})

    async def item(request):
        """The web map's item, or its description when the address ends in /data."""
        if await signed_in(request) is None:
            return error(403, "You do not have permissions to access this resource or perform this operation.")
        if request.path_params["id"] == "a" * 32 and request.url.path.endswith("/data"):
            return JSONResponse({"layers": [{"id": 0, "layerDefinition": STYLE}]})  # the tree layer's own item
        if request.path_params["id"] != WEBMAP:
            return error(400, "Item does not exist or is inaccessible.")
        if not request.url.path.endswith("/data"):
            return JSONResponse({"id": WEBMAP, "type": "Web Map", "title": "Maadi trees (test)"})
        # As Map Viewer saves it: the read view inside a group, a layer on another site, and a public basemap.
        services = f"{str(request.base_url).rstrip('/')}/arcgis/rest/services"
        return JSONResponse({
            "operationalLayers": [
                {"id": "survey", "layerType": "GroupLayer", "title": "Survey", "layers": [
                    {"id": "trees", "layerType": "ArcGISFeatureLayer", "title": "Trees", "itemId": "a" * 32,
                     "url": f"{services}/trees_view/FeatureServer/0", "popupInfo": {"title": "{tree_id}"}}]},
                {"id": "elsewhere", "layerType": "ArcGISFeatureLayer", "title": "On another site",
                 "itemId": "b" * 32, "url": "https://example.com/arcgis/rest/services/other/FeatureServer/0"}],
            "baseMap": {"title": "Topographic", "baseMapLayers": [
                {"id": "base", "layerType": "ArcGISTiledMapServiceLayer",
                 "url": "https://services.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer"}]},
            "spatialReference": {"wkid": 102100, "latestWkid": 3857}, "version": "2.31"})

    layer = "/arcgis/rest/services/{name}/FeatureServer/0"
    items = "/sharing/rest/content/items/{id}"
    return Starlette(routes=[Route(path, handler, methods=["POST"]) for path, handler in (
        ("/sharing/rest/oauth2/token", sign_in), ("/sharing/rest/generateToken", person_sign_in),
        ("/sharing/rest/community/self", who), (layer, describe), (layer + "/query", query),
        (layer + "/applyEdits", apply_edits), (layer[:-2], service), (items, item), (items + "/data", item))])
