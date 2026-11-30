"""What did the user click? Adds level / room context to a selection from the viewer.

A selection is {kind, id, level?, point: [x, y, z], normal: [x, y, z]} in model coordinates. The
room is found by probing 15 cm off the surface along its normal, so clicking a wall gives the
room on that side, and ``face_room`` says which room that wall face belongs to.
"""

from __future__ import annotations

from torins_core.edit import _inside, label, wall_sides


def enrich(model: dict, sel: dict) -> dict:
    if not sel:
        return sel
    sel = dict(sel)
    lv = next((lv for lv in model["levels"] if lv["id"] == sel.get("level")), None)
    pt, nrm = sel.get("point"), sel.get("normal") or [0, 0, 0]
    if lv is None and pt:  # roofs, ground, panels: the level by height
        cands = [lv for lv in model["levels"] if lv.get("elevation", 0) <= pt[2] + 0.05]
        lv = max(cands, key=lambda lv: lv.get("elevation", 0)) if cands else None
    if lv is None or not pt:
        return _named(model, sel)
    sel.setdefault("level", lv["id"])
    probe = (pt[0] + nrm[0] * 0.15, pt[1] + nrm[1] * 0.15)
    room = next((r for r in lv.get("rooms", []) if _inside(probe, r["polygon"])), None)
    if room:
        sel["room"], sel["room_name"] = room["id"], room.get("name")
    if sel.get("kind") == "wall":
        w = next((w for w in lv.get("walls", []) if w["id"] == sel.get("id")), None)
        if w and room and room["id"] in wall_sides(lv, w).values():
            sel["face_room"] = room["id"]
    return _named(model, sel)


def _named(model: dict, sel: dict) -> dict:
    """``label``: what a person would call it ("North wall of Living room")."""
    if sel.get("id") and sel.get("kind") != "ground":
        sel["label"] = label(model, sel["id"], sel.get("face_room"))
    return sel
