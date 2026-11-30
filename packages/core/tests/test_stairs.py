import json
from pathlib import Path

import numpy as np
import pytest

from torins_core import geometry, stairs
from torins_core.edit import run_edit_tool
from torins_core.project import Project

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


def area(poly):
    p = np.asarray(poly)
    return abs(float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))) / 2


def straight():
    return {"id": "s", "path": [[0, 0], [4.2, 0]], "width": 1.0, "rise": 2.8, "steps": 16}


def u_stair(**kw):  # the measured reference stair: U with winders
    return {"id": "u", "path": [[5.9, 5.4], [6.5, 5.4], [6.5, 7.62], [5.5, 7.62]], "width": 1.0, "rise": 2.75, "steps": 15, **kw}


def test_straight_stair_is_rectangles():
    lay = stairs.layout(straight(), 0.0)
    assert len(lay.treads) == 15 and all(t.kind == "straight" for t in lay.treads)
    assert lay.going == pytest.approx(4.2 / 16) and lay.riser == pytest.approx(0.175)
    for t in lay.treads:
        assert area(t.polygon) == pytest.approx(lay.going * 1.0, rel=1e-6)
    assert lay.treads[-1].top == pytest.approx(2.8 - 0.175)


def test_u_stair_winders_fill_the_footprint():
    lay = stairs.layout(u_stair(), 0.0)
    kinds = [t.kind for t in lay.treads]
    assert kinds.count("straight") >= 2 and kinds.count("winder") >= 8
    # nosing lines move forward on both sides (no tread folds back on itself)
    assert all(b >= a - 1e-9 for a, b in zip(lay.left_at, lay.left_at[1:], strict=False))
    assert all(b >= a - 1e-9 for a, b in zip(lay.right_at, lay.right_at[1:], strict=False))
    # the treads tile the stair: total area = width x (walking line up to the last riser)
    total = sum(area(t.polygon) for t in lay.treads)
    assert total == pytest.approx(1.0 * lay.stations[-2], rel=0.03)
    # straight treads in the middle flight are perpendicular to it (rectangles of going x width)
    mid = [t for t in lay.treads if t.kind == "straight"]
    assert all(area(t.polygon) == pytest.approx(lay.going, rel=0.02) for t in mid)


def test_landing_turn():
    st = {"id": "l", "path": [[0, 0], [3.0, 0], [3.0, 3.0]], "width": 1.0, "rise": 2.8, "steps": 16, "turn": "landing"}
    lay = stairs.layout(st, 0.0)
    landings = [t for t in lay.treads if t.kind == "landing"]
    assert len(landings) == 1 and area(landings[0].polygon) == pytest.approx(1.0, rel=0.02)
    assert len(lay.stations) == 17 and lay.stations == sorted(lay.stations)


def test_checks_and_well(tmp_path):
    m = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    lv = m["levels"][0]
    upper = {
        "id": "UP",
        "name": "Upper",
        "elevation": 2.8,
        "wall_height": 2.5,
        "rooms": [{"id": "up", "name": "Up", "polygon": [[-1, -2], [6, -2], [6, 3], [-1, 3]]}],
    }
    m["levels"].append(upper)
    lv["stairs"] = [straight()]
    lv["wall_height"] = 2.55
    codes = {c["code"]: c["ok"] for c in stairs.checks(straight(), lv, m)}
    assert codes == {"riser": True, "going": True, "step_ratio": True, "headroom": False}
    pj = Project.create(tmp_path / "S.house", m)
    r = run_edit_tool(pj, "fit_stair_well", {"stair_id": "s"})
    assert not r.is_error, r.text
    m2 = pj.load()
    well = m2["levels"][-1]["floor_openings"][0]
    assert {c["code"]: c["ok"] for c in stairs.checks(straight(), m2["levels"][0], m2)}["headroom"]
    assert min(p[0] for p in well) > 0.5  # the low treads stay under the floor
    assert "riser" in run_edit_tool(pj, "check_stair", {"stair_id": "s"}).text
    assert run_edit_tool(pj, "check_stair", {"stair_id": "up"}).is_error
    # geometry: treads, stringers and a railing; the stair builds with the house
    parts = geometry.build(pj.house().model_dump(mode="json"))
    kinds = {(p.kind, p.id) for p in parts}
    assert ("stair", "s") in kinds and ("railing", "s") in kinds


def test_u_stair_builds():
    lv = {"id": "L0", "elevation": 0.0, "wall_height": 2.5}
    parts = geometry.stair_parts(u_stair(railing="left"), lv)
    assert parts[0].kind == "stair" and len(parts[0].triangles()) > 100
    z = parts[0].triangles()[:, :, 2]
    assert z.min() >= -1e-6 and z.max() <= 2.75 + 0.05
