"""Which elements a change touched, so the app can highlight what an agent just did."""

from __future__ import annotations

LEVEL_COLLS = ("walls", "openings", "rooms", "furniture", "stairs")
TOP_COLLS = ("roofs", "panels")


def elements(model: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for lv in model.get("levels", []):
        for coll in LEVEL_COLLS:
            for e in lv.get(coll, []):
                out[e["id"]] = e
    for coll in TOP_COLLS:
        for e in model.get(coll, []):
            out[e["id"]] = e
    return out


def _uses(value, mats: set[str]) -> bool:
    if isinstance(value, str):
        return value in mats
    if isinstance(value, dict):
        return any(_uses(v, mats) for v in value.values())
    if isinstance(value, list):
        return any(_uses(v, mats) for v in value)
    return False


def changed_ids(old: dict | None, new: dict) -> list[str]:
    """Ids of elements that were added or changed (directly, or by a change to a material they use).
    Removed elements are not listed (there is nothing left to show)."""
    if old is None:
        return []
    a, b = elements(old), elements(new)
    out = {i for i, e in b.items() if a.get(i) != e}
    om, nm = old.get("materials", {}), new.get("materials", {})
    mats = {k for k, v in nm.items() if om.get(k) != v and k in om}  # edited materials (new ones show up via their users)
    if mats:
        out |= {i for i, e in b.items() if _uses(e, mats)}
    return sorted(out)
