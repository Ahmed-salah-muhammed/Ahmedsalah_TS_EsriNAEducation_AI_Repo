"""Rules that find records which look wrong. Plain code, so the same data always gives the same answer."""
from collections import Counter

from .trees import CHOICES, TREE_ID


def find_suspects(trees, limits, today, study_area=None):
    """Return one finding per problem. 'suggestion' is filled only when the fix needs no measuring."""
    found = []
    id_counts = Counter(t["tree_id"] for t in trees)

    def add(tree, rule, field, problem, next_step, suggestion=None):
        found.append({"tree_id": tree["tree_id"], "object_id": tree["object_id"], "rule": rule, "field": field,
                      "current": tree.get(field), "problem": problem, "next_step": next_step,
                      "suggestion": suggestion})

    for t in trees:
        if not TREE_ID.fullmatch(t["tree_id"] or ""):
            add(t, "id_format", "tree_id", "The ID is not in the form TR-0001.", "Fix by hand in the review app.")
        elif id_counts[t["tree_id"]] > 1:
            add(t, "id_duplicate", "tree_id", f"{id_counts[t['tree_id']]} records share this ID.",
                "Fix by hand in the review app.")

        size, limit = t["diameter_cm"], limits.get(t["species"])
        if size is not None and not 0 <= size <= 300:
            add(t, "diameter_range", "diameter_cm", f"{size:g} cm is outside 0 to 300.", "Measure again.")
        elif size is not None and limit and size > limit:
            hint = f" If a decimal point was missed it would be {size / 10:g} cm." if size / 10 >= 5 else ""
            add(t, "diameter_species", "diameter_cm",
                f"{size:g} cm is above the {limit:g} cm review limit for {t['species']}.{hint}",
                "Check the photo or measure again.")

        for field in ("species", "condition", "hazard"):
            if t[field] not in CHOICES[field]:
                problem = f"{field} is empty." if t[field] is None else f"'{t[field]}' is not in the {field} list."
                add(t, "choice", field, problem, "Ask the crew or check the photo.")

        text = t.get("hazard_details") or t.get("notes")
        if t["hazard"] == "Yes" and not text:
            add(t, "hazard_no_notes", "notes", "Hazard is Yes but nothing says what the hazard is.",
                "Propose the suggested note, then send a crew.",
                {"field": "notes", "value": "Hazard flagged without details. Field check needed."})
        if t["hazard"] == "No" and t.get("hazard_details"):
            add(t, "hazard_mismatch", "hazard", "Hazard is No but hazard details are filled in.",
                "Read the details, then decide.", {"field": "hazard", "value": "Yes"})
        if t["condition"] == "Dead" and t["hazard"] == "No":
            add(t, "dead_no_hazard", "hazard", "The tree is dead but not flagged as a hazard.",
                "Ask a person to confirm.")

        if t["survey_date"] is None:
            add(t, "date_missing", "survey_date", "survey_date is empty.", "Ask the crew.")
        elif t["survey_date"] > today.isoformat():
            add(t, "date_future", "survey_date", "survey_date is in the future.", "Ask the crew.")

        if t["lon"] is None:
            add(t, "location", "location", "The record has no point.", "Fix by hand in the review app.")
        elif study_area and not (study_area["min_lon"] <= t["lon"] <= study_area["max_lon"]
                                 and study_area["min_lat"] <= t["lat"] <= study_area["max_lat"]):
            add(t, "location", "location", f"The point ({t['lat']}, {t['lon']}) is outside the study area.",
                "Fix by hand in the review app.")
    return found
