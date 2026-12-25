"""Settings. Reads config.toml, or the file named in the TREE_AGENT_CONFIG variable."""
import os
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Config:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("TREE_AGENT_CONFIG") or ROOT / "config.toml").resolve()
        if not self.path.exists():
            raise SystemExit(f"Config file not found: {self.path}. Copy config.example.toml to config.toml.")
        data = tomllib.loads(self.path.read_text(encoding="utf-8"))
        self.candidate_id = data["candidate_id"]
        self.timezone = data.get("timezone", "Africa/Cairo")
        self.portal = data.get("portal", "https://www.arcgis.com").rstrip("/")
        self.read_url = data["agent"]["read_url"].rstrip("/")
        self.edit_url = data.get("reviewer", {}).get("edit_url", "").rstrip("/")
        self.reviewer = data.get("reviewer", {}).get("name", "reviewer")  # the name the log gives to decisions
        self.fields = data["fields"]
        self.limits = data.get("review_limits_cm", {})
        self.study_area = data.get("study_area") or None
        # Optional: the item ID of the reviewer's own web map, which the page then shows in place of its built-in map.
        self.webmap = str(data.get("map", {}).get("webmap", "")).strip().lower()
        if self.webmap and not re.fullmatch(r"[0-9a-f]{32}", self.webmap):
            raise SystemExit(f"{self.path.name}: webmap under [map] is the item ID of a web map, "
                             "32 letters and digits.")
        # Optional: the page key. With it the server answers only a page opened with the address it prints.
        self.page_key = data.get("page", {}).get("key", False) is True
        # Each config gets its own database, so test data never mixes with real data.
        folder = Path(os.environ.get("TREE_AGENT_DATA") or ROOT / "data")
        self.database = folder / f"{self.path.stem}.db"
