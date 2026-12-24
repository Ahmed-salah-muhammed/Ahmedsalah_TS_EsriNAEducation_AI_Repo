"""A mock of the ArcGIS REST API, for the tests only. It is not part of the app.

It answers the addresses the app calls: the two ways to sign in (oauth2/token for the app, generateToken
for a person), the layer description, query and applyEdits. Both layers are private, as the real ones are:
every request to a layer needs a token.
The trees are test data, with one planted problem for each rule the app checks.
"""
import json
import random
import re
import secrets
from datetime import date, datetime, time, timedelta, timezone

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

# Two sets of app credentials, as an ArcGIS Online member would create them.
EDITOR = ("test-app", "test-secret")       # may read both layers and update the review view
READER = ("read-only-app", "test-secret")  # may read, but its credentials have no privilege to edit
PERSON = ("reviewer_2", "test-password")   # a member who signs in with a username and password, and may edit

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
        if (form.get("username"), form.get("password")) != PERSON or form.get("client") != "referer":
            return error(400, "Unable to generate token.")
        token = secrets.token_hex(16)
        tokens[token] = PERSON[0]
        ends = datetime.now(timezone.utc) + timedelta(minutes=int(form["expiration"]))
        return JSONResponse({"token": token, "expires": int(ends.timestamp() * 1000), "ssl": False})

    async def who(request):
        form = await signed_in(request)
        return JSONResponse({"username": tokens[form["token"]]}) if form else error(498, "Invalid token.")

    async def signed_in(request):
        """The request's form when it carries a valid token. None otherwise: the layers are private."""
        form = await request.form()
        return form if form.get("token") in tokens else None

    async def describe(request):
        if await signed_in(request) is None:
            return error(499, "Token Required")
        editable = request.path_params["name"] == "trees"
        kinds = {"OBJECTID": "esriFieldTypeOID", "diameter_cm": "esriFieldTypeDouble",
                 "survey_date": "esriFieldTypeDate"}
        lists = {"species": domain(SPECIES), "condition": domain(CONDITION), "hazard": domain({"yes": "Yes", "no": "No"})}
        return JSONResponse({
            "name": request.path_params["name"], "objectIdField": "OBJECTID",
            "capabilities": "Create,Delete,Query,Update,Editing" if editable else "Query",
            "fields": [{"name": f, "type": kinds.get(f, "esriFieldTypeString"), "domain": lists.get(f)}
                       for f in trees[0] if f not in ("x", "y")]})

    async def query(request):
        form = await signed_in(request)
        if form is None:
            return error(499, "Token Required")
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
        if request.path_params["name"] != "trees":
            return error(400, "This operation is not supported.")
        if tokens[form["token"]] not in (EDITOR[0], PERSON[0]):
            return error(403, "You do not have permissions to access this resource or perform this operation.")
        results = []
        for update in json.loads(form["updates"]):
            attributes = update["attributes"]
            tree = next(t for t in trees if t["OBJECTID"] == attributes["OBJECTID"])
            tree.update(attributes)
            results.append({"objectId": tree["OBJECTID"], "success": True})
        return JSONResponse({"addResults": [], "updateResults": results, "deleteResults": []})

    layer = "/arcgis/rest/services/{name}/FeatureServer/0"
    return Starlette(routes=[Route(path, handler, methods=["POST"]) for path, handler in (
        ("/sharing/rest/oauth2/token", sign_in), ("/sharing/rest/generateToken", person_sign_in),
        ("/sharing/rest/community/self", who), (layer, describe), (layer + "/query", query),
        (layer + "/applyEdits", apply_edits))])
