"""Run: python -m tree_mcp <command>

  web      signs in to ArcGIS, then starts the chat and map page
  log      prints the log and checks that no line was changed
  server   the MCP server (the web command starts it by itself)
  desktop  the MCP server for a desktop AI client such as Claude Desktop: the same tools, and one that saves
           a proposal after you confirm it in a window
"""
import csv
import getpass
import os
import shutil
import sys

from .arcgis import ArcGISError, ReadOnlyLayer, app_token, signed_in_user, user_token
from .config import ROOT, Config
from .store import Store

HOURS = 8  # how long the sign-in lasts. Start the server again for a new one.
# What is said when a package cannot be loaded. Nearly always the command was typed in a terminal where the
# project's environment is not active, so another Python answered, with other packages.
OUTSIDE = ("This Python cannot run the app: {problem}\n"
           "It is {python}, and a package is missing or too old there.\n"
           "Use the project's own environment. In this folder, run\n"
           "    .venv\\Scripts\\activate        (on macOS and Linux: source .venv/bin/activate)\n"
           "and then the command again. A new environment needs: pip install -r requirements.txt")


def sign_in(config):
    """Sign in to ArcGIS. Returns the token, the name for the log, and how the sign-in was made.

    With a client ID and secret in .env, the app signs in as itself. Without them, a person signs in here
    in the terminal: the password is used once and kept nowhere.
    """
    # Taken out of the environment as they are read, so no program this one starts can inherit them.
    client_id, secret = os.environ.pop("ARCGIS_CLIENT_ID", ""), os.environ.pop("ARCGIS_CLIENT_SECRET", "")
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
    if command not in ("web", "log", "server", "desktop"):
        raise SystemExit(__doc__)
    config = Config()

    if command == "server":
        from .server import build_server
        build_server(config).run()

    elif command == "desktop":
        from .desktop import run as run_desktop
        run_desktop(config)

    elif command == "web":
        from dotenv import load_dotenv

        from .trees import TreeLayer
        from .web import check_port, run
        check_port()
        if not config.edit_url:
            raise SystemExit("config.toml has no edit_url under [reviewer].")
        # The keys live in .env, which git ignores. Only this command reads it, and the keys come from nowhere
        # else: one left in the terminal is dropped first, so the key in use is the one written in the file.
        for name in ("GEMINI_API_KEY", "ARCGIS_CLIENT_ID", "ARCGIS_CLIENT_SECRET"):
            os.environ.pop(name, None)
        if not (ROOT / ".env").exists():
            print("There is no .env file. Copy .env.example to .env and fill it in.")
        try:
            load_dotenv(ROOT / ".env", override=True)
        except ValueError:  # not UTF-8: Windows PowerShell's ">" writes UTF-16
            raise SystemExit("The .env file is not saved as UTF-8. Save it again as UTF-8.") from None
        token, reviewer, how = sign_in(config)
        try:
            view = "read view (read_url)"
            layer = TreeLayer(ReadOnlyLayer(config.read_url, token), config)
            trees = len(layer.read())
            view = "review view (edit_url)"
            review = ReadOnlyLayer(config.edit_url, token).info()
        except ArcGISError as problem:
            raise SystemExit(f"Signed in {how}, but the {view} could not be read. {problem}\n"
                             "If ArcGIS asks for a token or refuses access: with a client ID and secret, give the "
                             "credentials item access to both views.") from None
        if layer.can_edit:
            raise SystemExit("Stopped: read_url accepts edits. Point it at a view with editing off.")
        print(f"Signed in to ArcGIS {how}. The read view has {trees} trees, and editing is off there.")
        if "Update" not in review.get("capabilities", ""):
            print("WARNING: the review view does not allow updates, so an approved change cannot be saved.")
        others = (review.get("ownershipBasedAccessControlForFeatures") or {}).get("allowOthersToUpdate")
        if others is False and how == "as the app":  # the app added none of the trees
            print("WARNING: the review view lets editors edit only the features they added themselves, so ArcGIS "
                  "will refuse the app's saves.\n         In ArcGIS Online, open the review view's Settings and, "
                  "under 'What features can editors edit', allow all features.\n         Or leave the two "
                  "ARCGIS_ lines in .env empty and sign in as yourself.")
        run(config, token, reviewer)

    elif command == "log":
        store = Store(config.database)
        rows = store.log_rows()
        target = config.database.with_suffix(".log.csv")
        with open(target, "w", newline="", encoding="utf-8-sig") as file:
            writer = csv.DictWriter(file, ["id", "at", "actor", "action", "outcome", "details", "previous_hash", "hash"])
            writer.writeheader()
            writer.writerows(rows)
        shown = rows[-25:]
        # A straight table: the name column fits the longest name, and no line is longer than the terminal.
        names = max((len(r["actor"]) for r in shown), default=0)
        room = max(shutil.get_terminal_size((160, 24)).columns - names - 62, 20)
        for r in shown:
            print(f"{r['id']:>4}  {r['at'][:19]}  {r['actor']:<{names}} {r['action']:<22} {r['outcome']:<8} "
                  f"{r['details'][:room]}")
        broken = store.broken_log_line()
        print(f"\n{len(rows)} lines. " + (f"LINE {broken} WAS CHANGED." if broken else "The log is intact.")
              + f" Full copy: {target}")
        if rows:  # someone who rewrites the whole file cannot also change a hash you noted elsewhere
            print(f"Newest hash: {rows[-1]['hash']}")


def start():
    """Run the command. A package this Python lacks, or a stopped sign-in, ends with a sentence and no traceback."""
    try:
        main()
    except ImportError as problem:
        raise SystemExit(OUTSIDE.format(problem=problem, python=sys.executable)) from None
    except (ArcGISError, KeyboardInterrupt) as problem:
        raise SystemExit(f"Stopped. {problem}") from None


if __name__ == "__main__":  # the tests import sign_in from this file, and that must start nothing
    start()
