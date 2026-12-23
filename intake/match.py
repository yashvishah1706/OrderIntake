"""Maps what the customer wrote to an ERP part. Only exact numbers and reviewer-taught names are trusted."""
import re
from difflib import SequenceMatcher


def key(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def match(item: str, catalog: dict, aliases: dict):
    """catalog: part -> (description, price). Returns (part or None, how)."""
    words = item.split()
    by_key = {key(p): p for p in catalog}
    found = {by_key[key(w)] for w in words if key(w) in by_key}
    if len(found) == 1:
        return found.pop(), "part number"
    if len(found) > 1:
        return None, "two part numbers"
    if key(item) in aliases:
        return aliases[key(item)], "learned name"
    scored = sorted(((SequenceMatcher(None, key(item), key(desc)).ratio(), part) for part, (desc, _) in catalog.items()), reverse=True)
    if scored and scored[0][0] >= 0.6:
        return scored[0][1], "guess"
    return None, "unknown"
