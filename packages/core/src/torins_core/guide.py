"""What's next for a house: the steps from plans on the desktop to a furnished model, worked out
from the house's state. Facts only (done, how many of how many, the ids involved): the app turns
them into words and into requests for the user's agent."""

from __future__ import annotations

from torins_core.project import Project

PLAN_TYPES = ("floor_plan",)


def _is_floor_plan(p: dict) -> bool:
    return p.get("type") in PLAN_TYPES or (p.get("type") is None and bool(p.get("level")))


def _sources(pj: Project) -> dict:
    from torins_core.extract import Sources

    try:
        return Sources(pj).state
    except Exception:
        return {"pages": {}, "photos": {}}


def next_steps(pj: Project) -> dict:
    model = pj.house().model_dump(mode="json")
    st = _sources(pj)
    pages, photos = st.get("pages", {}), st.get("photos", {})
    levels = model.get("levels", [])
    with_walls = [lv for lv in levels if lv.get("walls")]
    plans = {pid: p for pid, p in pages.items() if _is_floor_plan(p)}
    sorted_ = [pid for pid, p in pages.items() if p.get("type") or p.get("level") or p.get("note")]
    sorted_ += [ph for ph, p in photos.items() if p.get("type")]
    sources = [*pages, *photos]
    scaled = [pid for pid, p in plans.items() if p.get("px_per_m") and p.get("origin_px")]
    wall_levels = {lv["id"] for lv in with_walls}
    plan_levels = {p["level"] for p in plans.values() if p.get("level")}
    rooms = [r for lv in levels for r in lv.get("rooms", [])]
    furnished_rooms = {f.get("room_id") for lv in levels for f in lv.get("furniture", []) if f.get("room_id")}
    stairs = sum(len(lv.get("stairs", [])) for lv in levels)
    calibrated = [ph for ph, p in photos.items() if p.get("camera")]
    built = bool(with_walls)

    steps = [
        {"key": "plans", "done": bool(pages) or built, "have": len(pages), "ids": []},
        {
            "key": "sort",
            "done": built or (bool(pages) and len(sorted_) == len(sources) and (not photos or bool(st.get("house")))),
            "have": len(sorted_),
            "of": len(sources),
            "ids": [p for p in sources if p not in sorted_],
        },
        {
            "key": "scale",
            "done": built or (bool(plans) and len(scaled) == len(plans)),
            "have": len(scaled),
            "of": len(plans),
            "ids": [p for p in plans if p not in scaled],
        },
        {
            "key": "walls",
            "done": built and plan_levels <= wall_levels,
            "have": len(wall_levels),
            "of": max(len(plan_levels | wall_levels), 1),
            "ids": sorted(plan_levels - wall_levels),
        },
        {
            "key": "roof",
            "done": bool(model.get("roofs")) and (len(with_walls) < 2 or stairs > 0),
            "have": len(model.get("roofs", [])),
            "stairs": stairs,
            "needs_stairs": len(with_walls) >= 2,
            "ids": [],
        },
        {
            "key": "photos",
            "done": bool(calibrated),
            "have": len(calibrated),
            "of": len(photos),
            "ids": [p for p in photos if p not in calibrated],
        },
        {
            "key": "furnish",
            "done": bool(rooms) and len(furnished_rooms) >= len(rooms) / 2,
            "have": len(furnished_rooms & {r["id"] for r in rooms}),
            "of": len(rooms),
            "ids": [r["id"] for r in rooms if r["id"] not in furnished_rooms][:8],
        },
    ]
    current = next((s["key"] for s in steps if not s["done"]), None)
    return {"steps": steps, "current": current, "built": built, "pages": len(pages), "photos": len(photos)}
