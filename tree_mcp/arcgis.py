"""Talks to the ArcGIS REST API. The class here can only read."""
import os
import time
from urllib.parse import urlparse

import requests

# A person's sign-in is tied to this address: ArcGIS accepts that token only from a request that names the
# address as its referer, and post() names it on every request. The app's own sign-in is not tied to an address.
REFERER = "http://127.0.0.1:8787"


class ArcGISError(Exception):
    """ArcGIS answered with an error."""


def hide(text, token):
    """ArcGIS's own words go on to the page, the model and the log. If they ever repeat the sign-in, it is cut."""
    return text.replace(token, "(sign-in)") if token else text


def post(url, params, token=None):
    """POST to ArcGIS and return the JSON. The token goes in the body, never in the URL."""
    parts = urlparse(url)
    if parts.scheme != "https" and parts.hostname not in ("127.0.0.1", "localhost"):
        raise ArcGISError("Only https addresses are allowed.")
    body = {"f": "json", **params}
    if token:
        body["token"] = token
    try:
        # No redirects: a redirect could carry the token to another site.
        answer = requests.post(url, data=body, headers={"Referer": REFERER}, timeout=30, allow_redirects=False)
        answer.raise_for_status()
        data = answer.json()
    except (requests.RequestException, ValueError) as problem:
        raise ArcGISError(f"Could not read from {parts.hostname}: {type(problem).__name__}") from problem
    # ArcGIS reports many errors inside a normal HTTP 200 answer.
    if "error" in data:
        error = data["error"]
        # ArcGIS often repeats its message in the details: it is said once.
        detail = " ".join(str(d) for d in error.get("details") or [] if str(d) != error.get("message"))
        said = f"ArcGIS error {error.get('code')}: {error.get('message', '')} {detail}".strip()
        raise ArcGISError(hide(said, token))
    return data


class ReadOnlyLayer:
    """One feature layer. The only operations it will send are the layer description and query."""

    operations = ("", "query")

    def __init__(self, url, token=None):
        self.url = url
        self._token = token

    def send(self, operation, params):
        if operation not in self.operations:
            raise PermissionError(f"'{operation}' is not allowed here.")
        return post(f"{self.url}/{operation}".rstrip("/"), params, self._token)

    def info(self):
        return self.send("", {})

    def query(self, where, out_fields, order_by):
        """Return every matching feature, page by page."""
        features = []
        while True:
            page = self.send("query", {
                "where": where,
                "outFields": ",".join(out_fields),
                "orderByFields": order_by,
                "returnGeometry": "true",
                "outSR": 4326,
                "resultOffset": len(features),
            })
            features += page["features"]
            if not page.get("exceededTransferLimit") or not page["features"]:
                return features


def app_token(portal, client_id, client_secret, minutes):
    """Sign in as the app: trade the client ID and secret of an ArcGIS OAuth credentials item for an access token.

    Returns the token and the time it ends, in seconds since 1970. No person and no password is involved.
    What the token may open and change is set on the credentials item in ArcGIS Online.
    """
    data = post(f"{portal}/sharing/rest/oauth2/token", {
        "client_id": client_id, "client_secret": client_secret,
        "grant_type": "client_credentials", "expiration": minutes,
    })
    return data["access_token"], time.time() + data["expires_in"]


def user_token(portal, username, password, minutes):
    """Sign in as a person. The password is used for this one request and kept nowhere."""
    data = post(f"{portal}/sharing/rest/generateToken", {
        "username": username, "password": password,
        "client": "referer", "referer": REFERER, "expiration": minutes,
    })
    return data["token"], data["expires"] / 1000


def signed_in_user(portal, token):
    """Ask the portal whose token this is, so the log holds a name that ArcGIS checked."""
    return post(f"{portal}/sharing/rest/community/self", {}, token)["username"]


def reader_token():
    """The MCP server's sign-in. The chat page's server hands it over in TREE_READ_TOKEN. None means anonymous."""
    return os.environ.get("TREE_READ_TOKEN") or None
