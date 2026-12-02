"""Parameters: sliders that move several fields of the model together."""

import json
from pathlib import Path

import pytest

from torins_core.edit import run_edit_tool
from torins_core.project import Project

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


@pytest.fixture
def pj(tmp_path):
    return Project.import_model(EXAMPLE, tmp_path / "Example.house")


def model(pj):
    return json.loads(pj.path.read_text(encoding="utf-8"))


def furniture(pj, i):
    return next(f for lv in model(pj)["levels"] for f in lv["furniture"] if f["id"] == i)


def test_one_slider_resizes_the_sofa_and_moves_the_bed_along(pj):
    r = run_edit_tool(pj, "add_parameter", {
        "name": "Sofa width", "min": 1.6, "max": 3.0,
        "targets": [{"element": "sofa", "field": "size.0"}, {"element": "bed1", "field": "position.0", "scale": 0.5}],
    })  # fmt: skip
    assert not r.is_error, r.text
    p = model(pj)["parameters"][0]
    assert p["id"] == "param_sofa_width" and p["value"] == 2.2 and p["unit"] == "m"
    assert furniture(pj, "sofa")["size"][0] == 2.2 and furniture(pj, "bed1")["position"][0] == 9.5  # nothing moved

    r = run_edit_tool(pj, "set_parameter", {"parameter_id": "param_sofa_width", "value": 2.6})
    assert not r.is_error, r.text
    assert furniture(pj, "sofa")["size"][0] == pytest.approx(2.6)
    assert furniture(pj, "bed1")["position"][0] == pytest.approx(9.7)
    assert pj.log(1)[0]["message"] == "Sofa width 2.20 m → 2.60 m"

    run_edit_tool(pj, "set_parameter", {"parameter_id": "param_sofa_width", "value": 9})  # clamped to max
    assert furniture(pj, "sofa")["size"][0] == pytest.approx(3.0)
    assert "Sofa width" in run_edit_tool(pj, "summary", {}).text

    pj.undo()
    assert furniture(pj, "sofa")["size"][0] == pytest.approx(2.6)


def test_bad_parameters_are_explained(pj):
    def err(args):
        r = run_edit_tool(pj, "add_parameter", {"name": "X", "min": 0.5, "max": 2, **args})
        assert r.is_error
        return r.text

    assert "no element" in err({"targets": [{"element": "nope", "field": "width"}]})
    assert "no field" in err({"targets": [{"element": "sofa", "field": "size.7"}]})
    assert "not a number" in err({"targets": [{"element": "sofa", "field": "description"}]})
    assert "outside" in err({"targets": [{"element": "sofa", "field": "size.0"}], "max": 1.5})
    assert "scale 0" in err({"targets": [{"element": "sofa", "field": "size.0", "scale": 0}]})


def test_a_removed_element_is_skipped(pj):
    run_edit_tool(pj, "add_parameter", {"name": "Bed width", "min": 0.9, "max": 2.0,
                                        "targets": [{"element": "bed1", "field": "size.0"}, {"element": "sofa", "field": "size.1"}]})  # fmt: skip
    run_edit_tool(pj, "remove_element", {"element_id": "sofa"})
    r = run_edit_tool(pj, "set_parameter", {"parameter_id": "param_bed_width", "value": 1.8})
    assert not r.is_error and "skipped: sofa" in r.text
    assert furniture(pj, "bed1")["size"][0] == pytest.approx(1.8)
    assert not run_edit_tool(pj, "remove_parameter", {"parameter_id": "param_bed_width"}).is_error
    assert model(pj)["parameters"] == []


def test_flipping_an_unset_door_turns_it_from_the_side_it_opens_to(pj):
    from torins_core.geometry import door_swing

    m = model(pj)
    lv, door = next((lv, o) for lv in m["levels"] for o in lv["openings"] if o["type"] == "door")
    wall = next(w for w in lv["walls"] if w["id"] == door["wall_id"])
    now = door_swing({**door, "swing": None}, wall, lv)[0]
    run_edit_tool(pj, "update_element", {"element_id": door["id"], "fields": {"swing": None}})
    assert not run_edit_tool(pj, "update_element", {"element_id": door["id"], "fields": {"swing": "flip"}}).is_error
    flipped = next(o for lv in model(pj)["levels"] for o in lv["openings"] if o["id"] == door["id"])
    assert flipped["swing"] == ("right" if now == "left" else "left")
