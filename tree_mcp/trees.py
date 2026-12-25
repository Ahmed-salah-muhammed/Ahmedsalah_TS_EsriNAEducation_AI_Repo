"""Turns raw layer records into plain tree records, using the rules in the brief's data dictionary."""
import re
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from .arcgis import ArcGISError

TREE_ID = re.compile(r"TR-\d{4}")
CHOICES = {
    "species": ["Ficus", "Neem", "Acacia", "Date palm", "Other"],
    "condition": ["Good", "Fair", "Poor", "Dead"],
    "hazard": ["Yes", "No"],
}
REQUIRED_FIELDS = ("tree_id", "species", "diameter_cm", "condition", "hazard", "district", "survey_date")
OPTIONAL_FIELDS = ("hazard_details", "notes")
# The agent cannot judge these from the record. The reviewer is told to look at the tree before they answer.
CHECK_FIRST = {"diameter_cm", "species", "condition", "hazard"}
TEXT_LIMIT = 255
EDIT_WORDS = {"create", "update", "delete", "editing"}


def _key(text):
    return str(text).strip().lower().replace("_", " ")


class TreeLayer:
    """Reads trees from a layer. Survey123 may store 'date_palm'; this gives back 'Date palm'."""

    def __init__(self, layer, config):
        self.layer = layer
        self.zone = ZoneInfo(config.timezone)
        info = layer.info()
        self.can_edit = bool(EDIT_WORDS & {w.strip().lower() for w in info.get("capabilities", "").split(",")})
        self.oid = info.get("objectIdField") or next(
            f["name"] for f in info["fields"] if f["type"] == "esriFieldTypeOID")

        in_layer = {f["name"].lower(): f for f in info["fields"]}
        self.columns = {}  # name in the brief -> field description in the layer
        for name in REQUIRED_FIELDS + OPTIONAL_FIELDS:
            field = in_layer.get(config.fields.get(name, name).lower())
            if field:
                self.columns[name] = field
            elif name in REQUIRED_FIELDS:
                raise ArcGISError(f"The layer has no field for '{name}'. Check [fields] in the config.")

    def read(self, tree_id=None):
        """Return trees fresh from the layer. Nothing is cached. Only the mapped fields are requested."""
        where = "1=1"
        if tree_id is not None:
            if not TREE_ID.fullmatch(tree_id):
                raise ValueError("A tree ID looks like TR-0001.")
            where = f"{self.columns['tree_id']['name']}='{tree_id}'"
        names = [self.oid] + [f["name"] for f in self.columns.values()]
        return [self._tree(f) for f in self.layer.query(where, names, self.oid)]

    def _tree(self, feature):
        raw = feature["attributes"]
        tree = {name: self.to_label(name, raw.get(f["name"])) for name, f in self.columns.items()}
        point = feature.get("geometry") or {}
        x, y = point.get("x"), point.get("y")
        tree["lon"], tree["lat"] = (round(x, 6), round(y, 6)) if x is not None and y is not None else (None, None)
        tree["object_id"] = raw[self.oid]
        return tree

    def _codes(self, name):
        domain = self.columns[name].get("domain") or {}
        return domain.get("codedValues") or []

    def to_label(self, name, raw):
        """Layer value -> the value people read."""
        if raw is None or raw == "":
            return None
        if name == "survey_date":
            if isinstance(raw, (int, float)):  # milliseconds since 1970, UTC
                return datetime.fromtimestamp(raw / 1000, timezone.utc).astimezone(self.zone).date().isoformat()
            return str(raw)[:10]
        if name == "diameter_cm":
            return float(raw)
        label = next((c["name"] for c in self._codes(name) if c["code"] == raw), raw)
        return next((c for c in CHOICES.get(name, []) if _key(c) == _key(label)), str(label).strip())

    def to_raw(self, name, value):
        """The value people read -> what the layer stores. Stops instead of guessing."""
        if name == "survey_date":
            if self.columns[name]["type"] == "esriFieldTypeDateOnly":
                return value
            noon = datetime.combine(date.fromisoformat(value), time(12), self.zone)
            return int(noon.timestamp() * 1000)
        column = self.columns[name]
        if name == "diameter_cm":
            if "Integer" in column["type"]:
                if value != int(value):
                    raise ValueError("The layer stores diameter_cm as a whole number.")
                return int(value)
            return value
        if name not in (*CHOICES, "district"):
            if len(value) > (column.get("length") or TEXT_LIMIT):
                raise ValueError(f"The layer allows {column['length']} characters for {name}.")
            return value
        for code in self._codes(name):
            if _key(value) in (_key(code["name"]), _key(code["code"])):
                return code["code"]
        # No list on the field: reuse the exact spelling already stored in the layer.
        for feature in self.layer.query("1=1", [self.oid, column["name"]], self.oid):
            raw = feature["attributes"].get(column["name"])
            if raw is not None and self.to_label(name, raw) == value:
                return raw
        raise ValueError(f"No record in the layer uses '{value}' for {name}, so its stored spelling is unknown.")


def shown(value):
    """A value as a message shows it: an empty field reads 'empty'."""
    return "empty" if value is None else value


def clean_value(name, value, districts, today):
    """Check a proposed value against the data dictionary. Returns it in standard form or raises ValueError."""
    value = str(value).strip()
    if not value:
        raise ValueError("The value is empty.")
    if name in CHOICES or name == "district":
        allowed = CHOICES.get(name, districts)
        match = next((c for c in allowed if _key(c) == _key(value)), None)
        if match is None:
            raise ValueError(f"{name} must be one of: {', '.join(allowed)}.")
        return match
    if name == "diameter_cm":
        try:
            number = float(value)
        except ValueError:
            raise ValueError("diameter_cm must be a number.") from None
        if not 0 <= number <= 300:  # also stops 'nan'
            raise ValueError("diameter_cm must be between 0 and 300.")
        return number
    if name == "survey_date":
        try:
            day = date.fromisoformat(value)
        except ValueError:
            raise ValueError("survey_date must look like 2026-12-31.") from None
        if day > today:
            raise ValueError("survey_date cannot be in the future.")
        return day.isoformat()
    if len(value) > TEXT_LIMIT:
        raise ValueError(f"Text is limited to {TEXT_LIMIT} characters.")
    return value
