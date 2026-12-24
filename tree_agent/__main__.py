"""Run: python -m tree_agent <command>

  web     signs in to ArcGIS, then starts the chat and map page
  log     prints the log and checks that no line was changed
  server  the MCP server (the web command starts it by itself)
"""
import csv
import getpass
import os
import sys

from .arcgis import ArcGISError, ReadOnlyLayer, app_token, signed_in_user, user_token
from .config import ROOT, Config
from .store import Store

HOURS = 8  # how long the sign-in lasts. Start the server again for a new one.


def sign_in(config):
    """Sign in to ArcGIS. Returns the token, the name for the log, and how the sign-in was made.

    With a client ID and secret in .env, the app signs in as itself. Without them, a person signs in here
    in the terminal: the password is used once and kept nowhere.
    """
    client_id, secret = os.environ.get("ARCGIS_CLIENT_ID"), os.environ.get("ARCGIS_CLIENT_SECRET")
    if bool(client_id) != bool(secret):
        raise SystemExit("The .env file has only one of ARCGIS_CLIENT_ID and ARCGIS_CLIENT_SECRET. Fill in both, "
                         "or leave both empty to sign in with your own account.")
    if client_id and secret:
        try:
            return app_token(config.portal, client_id, secret, HOURS * 60)[0], config.reviewer, "as the app"
        except ArcGISError as problem:
            raise SystemExit(f"The app could not sign in. Check the client ID and secret in .env. ({problem})") from None
    print("No ARCGIS_CLIENT_ID and ARCGIS_CLIENT_SECRET in .env, so sign in with your own ArcGIS account.")
    try:
        username = input("ArcGIS username: ").strip()
        password = getpass.getpass("Password: ")
    except EOFError:  # started where nobody can type
        raise SystemExit("\nNobody can type a sign-in here. Put the client ID and secret in .env.") from None
    token = user_token(config.portal, username, password, HOURS * 60)[0]
    name = signed_in_user(config.portal, token)
    return token, name, f"as {name}"


def main():
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command not in ("web", "log", "server"):
        raise SystemExit(__doc__)
    config = Config()

    if command == "server":
        from .server import build_server
        build_server(config).run()

    elif command == "web":
        from dotenv import load_dotenv

        from .trees import TreeLayer
        from .web import run
        load_dotenv(ROOT / ".env")  # the keys live in .env, which git ignores. Only this command reads it.
        token, reviewer, how = sign_in(config)
        try:
            layer = TreeLayer(ReadOnlyLayer(config.read_url, token), config)
            trees = len(layer.read())
            review = ReadOnlyLayer(config.edit_url, token).info()
        except ArcGISError as problem:
            raise SystemExit(f"Signed in {how}, but the two views could not be opened. With a client ID and secret, "
                             f"give the credentials item access to both views. ({problem})") from None
        if layer.can_edit:
            raise SystemExit("Stopped: read_url accepts edits. Point it at a view with editing off.")
        print(f"Signed in to ArcGIS {how}. The read view has {trees} trees, and editing is off there.")
        if "Update" not in review.get("capabilities", ""):
            print("WARNING: the review view does not allow updates, so an approved change cannot be saved.")
        run(config, token, reviewer)

    elif command == "log":
        store = Store(config.database)
        rows = store.log_rows()
        target = config.database.with_suffix(".log.csv")
        with open(target, "w", newline="", encoding="utf-8-sig") as file:
            writer = csv.DictWriter(file, ["id", "at", "actor", "action", "outcome", "details", "previous_hash", "hash"])
            writer.writeheader()
            writer.writerows(rows)
        for r in rows[-25:]:
            print(f"{r['id']:>4}  {r['at'][:19]}  {r['actor']:<12} {r['action']:<22} {r['outcome']:<8} {r['details'][:90]}")
        broken = store.broken_log_line()
        print(f"\n{len(rows)} lines. " + (f"LINE {broken} WAS CHANGED." if broken else "The log is intact.")
              + f" Full copy: {target}")
        if rows:  # someone who rewrites the whole file cannot also change a hash you noted elsewhere
            print(f"Newest hash: {rows[-1]['hash']}")


try:
    main()
except (ArcGISError, KeyboardInterrupt) as problem:
    raise SystemExit(f"Stopped. {problem}") from None
