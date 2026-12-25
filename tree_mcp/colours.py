"""The colours of the map: what a colour name means, and which colour each value of a field gets.

The web server decides the colours, not the model and not the page. The page draws the map with the list made
here and shows the same list in the chat, and the model is told the same, so the three cannot disagree.
"""
import re

from .trees import CHOICES, _key

# What a colour name means on the map. Red, orange, yellow, green and blue were checked pair by pair with a
# palette validator: any two of them stay apart on a map, also for colour-blind readers.
NAMES = {
    "red": "#ec4647", "orange": "#f08a00", "yellow": "#f5d000", "green": "#008a17", "teal": "#00b894",
    "blue": "#257de0", "purple": "#7d4fd0", "pink": "#ee7fac", "brown": "#8b5a2b", "grey": "#8a8a8a",
    "black": "#1a1a1a", "white": "#ffffff", "amber": "#f2a600", "cyan": "#17b3d6", "magenta": "#d63fb0",
    "gold": "#d4a100", "lime": "#8ccf2f", "dark green": "#0b6623", "light green": "#7ccf7a",
    "dark blue": "#1c3f94", "light blue": "#6db8f2", "dark red": "#a3201d", "dark grey": "#4a4a4a",
    "light grey": "#c4c4c4",
}
ALSO = {"gray": "grey", "dark gray": "dark grey", "light gray": "light grey", "navy": "dark blue",
        "maroon": "dark red", "violet": "purple", "turquoise": "teal", "sky blue": "light blue"}
WORDS = {code: name for name, code in NAMES.items()}  # a colour's code -> the name people read
HEX = re.compile(r"#[0-9a-f]{6}")

# Without colours from the user: condition reads like a traffic light, a hazard stands out, and the other
# fields take five colours of which any two stay apart. A sixth group and "Other" are grey.
USUAL = {"condition": {"Good": "green", "Fair": "yellow", "Poor": "orange", "Dead": "dark grey"},
         "hazard": {"Yes": "red", "No": "grey"}}
FIVE = ["blue", "teal", "amber", "green", "red"]
SPARE = ["grey", "dark grey", "light grey"]  # for a value whose usual colour the user gave to another value
MOST = 12  # values of one field that get a row of their own


def _plain(word):
    return re.sub(r"[\s_-]+", " ", str(word or "").strip().lower())


def colour(word):
    """A colour as the model wrote it -> '#rrggbb'. ValueError when it is neither a known name nor a hex code."""
    text = _plain(word)
    short = re.fullmatch(r"#([0-9a-f])([0-9a-f])([0-9a-f])", text)
    if short:
        text = "#" + "".join(letter * 2 for letter in short.groups())
    if HEX.fullmatch(text):
        return text
    name = ALSO.get(text, text)
    if name in NAMES:
        return NAMES[name]
    raise ValueError(f"'{str(word or '')[:30]}' is not a colour this map knows. Use one of: {', '.join(NAMES)}, "
                     "or a hex code such as #1f77b4.")


def usual(field, names):
    """The colour each value has when the user named none: {value: '#rrggbb'}."""
    fixed = USUAL.get(field, {})
    free = iter(FIVE)
    colours = {}
    for name in sorted(names, key=_key):  # by name, so a value keeps its colour while the same values exist
        word = fixed.get(name) or ("grey" if field in USUAL or _key(name) == "other" else next(free, "grey"))
        colours[name] = NAMES[word]
    return colours


def chosen(field, counts, asked=None):
    """Every value of a field with the colour the map gives it.

    counts: {value: trees}, counted in the live layer. asked: [{"value": ..., "color": ...}] from the user,
    through the model. Returns [{"value", "color", "name", "trees", "asked"}], in the order of the legend.
    A value the user did not name keeps its usual colour, unless that colour went to another value.
    """
    names = list(CHOICES.get(field, []))  # the brief's order: Good, Fair, Poor, Dead
    names += sorted((name for name in counts if name not in names and name != "(empty)"), key=_key)
    names = names[:MOST]
    if asked is not None and not (isinstance(asked, list) and all(isinstance(a, dict) for a in asked)):
        raise ValueError('colors is a list such as [{"value": "Good", "color": "green"}].')
    picked = {}
    for each in asked or []:
        value = next((name for name in names if _key(name) == _key(each.get("value", ""))), None)
        if value is None:
            raise ValueError(f"{field} has no value '{str(each.get('value', ''))[:40]}'. "
                             f"Its values are: {', '.join(names)}.")
        picked[value] = colour(each.get("color"))
    colours = usual(field, names)
    taken = set(picked.values())
    rows = []
    for name in names:
        code = picked.get(name)
        if code is None:
            code = colours[name]
            if code in taken:  # the user gave this colour to another value
                code = next((NAMES[word] for word in SPARE if NAMES[word] not in taken), code)
        rows.append({"value": name, "color": code, "name": WORDS.get(code, code), "trees": counts.get(name, 0),
                     "asked": name in picked})
    return rows
