"""What every test starts with: a fresh mock of ArcGIS on a free port, a config that points at it,
and the app's sign-in. No test touches the real layers, the real keys or the .env file.
"""

import threading
import time

import pytest
import uvicorn

from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tests.mock_arcgis import EDITOR, build_app
from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tree_agent.arcgis import app_token
from Ahmedsalah_TS_EsriNAEducation_AI_Repo.tree_agent.config import Config

CONFIG = """
candidate_id = "TEST"
timezone = "Africa/Cairo"
portal = "http://127.0.0.1:{port}"

[agent]
read_url = "http://127.0.0.1:{port}/arcgis/rest/services/trees_view/FeatureServer/0"

[reviewer]
name = "reviewer_1"
edit_url = "http://127.0.0.1:{port}/arcgis/rest/services/trees/FeatureServer/0"

[fields]
tree_id = "tree_id"
species = "species"
diameter_cm = "diameter_cm"
condition = "condition"
hazard = "hazard"
district = "district"
survey_date = "survey_date"
hazard_details = "hazard_details"
notes = "notes"

[review_limits_cm]
"Date palm" = 100
Neem = 90
Acacia = 80
Ficus = 200

[study_area]
min_lon = 31.22
min_lat = 29.92
max_lon = 31.36
max_lat = 30.01
"""


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("TREE_AGENT_DATA", str(tmp_path))
    server = uvicorn.Server(
        uvicorn.Config(build_app(), host="127.0.0.1", port=0, log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    path = tmp_path / "config.test.toml"
    path.write_text(CONFIG.replace("{port}", str(port)), encoding="utf-8")
    config = Config(path)
    # The layers are private. The app signs in as the web server does when it starts, and the MCP server
    # finds that sign-in where the web server puts it: in TREE_READ_TOKEN.
    monkeypatch.setenv("TREE_READ_TOKEN", app_token(config.portal, *EDITOR, 60)[0])
    yield config
    server.should_exit = True
    thread.join()
