"""Projects (git history, undo/redo) and the edit tools."""

import json
import re
from pathlib import Path

import pytest

from torins_core.edit import EDIT_TOOLS, run_edit_tool
from torins_core.project import Project, ProjectError
from torins_core.tools import tool_specs

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


@pytest.fixture
def pj(tmp_path):
    return Project.import_model(EXAMPLE, tmp_path / "Example.house")


def model(pj):
    return json.loads(pj.path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- project and history


def test_create_layout_and_reopen(tmp_path):
    pj = Project.create(tmp_path / "Mine.house")
    for d in ("sources/plans", "sources/photos", "renders", ".torins", ".git"):
        assert (pj.root / d).is_dir()
    assert pj.name == "Mine" and pj.version == 1 and not pj.dirty()
    assert Project(pj.root).house().levels[0].id == "L0"
    with pytest.raises(ProjectError):
        Project.create(pj.root)
    with pytest.raises(ProjectError):
        Project(tmp_path)


def test_one_undo_stack_covers_sources_and_the_model(pj):
    src = pj.root / "extraction" / "sources.json"
    src.parent.mkdir()
    src.write_text('{"pages": {}}', encoding="utf-8")
    pj.adopt()  # an older project: recorded, but not an undo step
    assert pj.stacks() == ([], [])
    src.write_text('{"pages": {"d0p1": {}}}', encoding="utf-8")
    assert pj.commit_files("Add a plan", ["extraction/sources.json"])
    assert not pj.commit_files("Add a plan", ["extraction/sources.json"])  # nothing differs
    run_edit_tool(pj, "update_element", {"element_id": "w1a", "fields": {"height": 3.0}})
    assert pj.undo().endswith("height 2.7 → 3 m") and "d0p1" in src.read_text(encoding="utf-8")  # the model only
    assert pj.undo() == "Add a plan" and "d0p1" not in src.read_text(encoding="utf-8")
    assert pj.redo() == "Add a plan" and "d0p1" in src.read_text(encoding="utf-8")
    src.unlink()
    assert pj.commit_files("Remove sources", ["extraction/sources.json"])
    assert pj.undo() == "Remove sources" and src.exists()


def test_invalid_model_is_never_written(pj):
    before = pj.path.read_bytes()
    m = model(pj)
    m["levels"][0]["walls"][0]["thickness"] = -1
    with pytest.raises(ProjectError, match="invalid"):
        pj.save(m, "bad")
    assert pj.path.read_bytes() == before and pj.version == 1


def test_undo_redo_survive_reopening(pj):
    v0 = pj.path.read_bytes()
    run_edit_tool(pj, "upsert_material", {"material_id": "a", "base_color": "#111111"})
    v1 = pj.path.read_bytes()
    run_edit_tool(pj, "upsert_material", {"material_id": "b", "base_color": "#222222"})
    v2 = pj.path.read_bytes()
    assert "undid: New material: b" == run_edit_tool(pj, "undo", {}).text
    assert pj.path.read_bytes() == v1
    pj = Project(pj.root)  # stacks come from history
    run_edit_tool(pj, "undo", {})
    assert pj.path.read_bytes() == v0
    assert run_edit_tool(pj, "undo", {}).is_error  # project creation can't be undone
    run_edit_tool(pj, "redo", {})
    run_edit_tool(pj, "redo", {})
    assert pj.path.read_bytes() == v2
    assert run_edit_tool(pj, "redo", {}).is_error
    assert pj.version == 7  # forward only: 1 create + 2 edits + 2 undos + 2 redos
    assert [e["message"] for e in pj.log(2)] == ["Redo: New material: b", "Redo: New material: a"]


def test_new_change_clears_redo(pj):
    run_edit_tool(pj, "upsert_material", {"material_id": "a", "base_color": "#111111"})
    run_edit_tool(pj, "undo", {})
    run_edit_tool(pj, "upsert_material", {"material_id": "c", "base_color": "#333333"})
    assert run_edit_tool(pj, "redo", {}).is_error


def test_external_edits(pj):
    m = model(pj)
    m["name"] = "Renamed outside"
    pj.path.write_text(json.dumps(m), encoding="utf-8")
    assert pj.dirty() and pj.commit_external() and not pj.dirty()
    assert run_edit_tool(pj, "undo", {}).text == "undid: External edit"
    pj.path.write_text("{ broken", encoding="utf-8")
    with pytest.raises(ProjectError, match="invalid JSON"):
        pj.commit_external()


# ---------------------------------------------------------------- edit tools (ported from the prototype)


def test_summary_lists_rooms_and_materials(pj):
    r = run_edit_tool(pj, "summary", {})
    assert not r.is_error
    for room in model(pj)["levels"][0]["rooms"]:
        assert f"room {room['id']}" in r.text
    assert "paint_white" in r.text


def test_paint_room_covers_every_face_and_splits_shared_walls(pj):
    lv = model(pj)["levels"][0]
    room = lv["rooms"][0]["id"]
    assert not run_edit_tool(pj, "upsert_material", {"material_id": "sage", "base_color": "#9fb59a"}).is_error
    r = run_edit_tool(pj, "paint_room", {"room_id": room, "material_id": "sage"})
    assert not r.is_error, r.text
    d = json.loads(run_edit_tool(pj, "describe", {"element_id": room}).text)
    assert d["walls"] and all(w["finish"] == "sage" for w in d["walls"]), d["walls"]
    other = lv["rooms"][1]["id"]
    d2 = json.loads(run_edit_tool(pj, "describe", {"element_id": other}).text)
    assert all(w["finish"] != "sage" for w in d2["walls"])


def test_invalid_edits_are_rejected(pj):
    before = pj.path.read_text(encoding="utf-8")
    r = run_edit_tool(pj, "paint_room", {"room_id": model(pj)["levels"][0]["rooms"][0]["id"], "material_id": "nope"})
    assert r.is_error and "unknown material" in r.text
    r = run_edit_tool(pj, "update_element", {"element_id": model(pj)["levels"][0]["walls"][0]["id"], "fields": {"thickness": -1}})
    assert r.is_error and "invalid" in r.text
    assert pj.path.read_text(encoding="utf-8") == before


def test_add_furniture_backs_onto_nearest_wall_facing_the_room(pj):
    room = model(pj)["levels"][0]["rooms"][0]
    xs, ys = [p[0] for p in room["polygon"]], [p[1] for p in room["polygon"]]
    pt = [(min(xs) + max(xs)) / 2, max(ys) - 0.4]
    r = run_edit_tool(
        pj,
        "add_furniture",
        {
            "room_id": room["id"],
            "kind": "desk",
            "description": "oak desk",
            "size": [1.2, 0.6, 0.75],
            "material_id": "floor_oak",
            "position": pt,
        },
    )
    assert not r.is_error, r.text
    item = json.loads(r.text.split(": ", 1)[1])
    assert item["rotation_deg"] == 0.0
    assert abs(item["position"][1] - (max(ys) - 0.35)) < 0.02


def test_history_reads_like_sentences(pj):
    m = model(pj)
    lv = m["levels"][0]
    room = lv["rooms"][0]
    wall = next(w for w in lv["walls"] if room["id"] in __import__("torins_core.edit", fromlist=["x"]).wall_sides(lv, w).values())
    run_edit_tool(pj, "set_wall_finish", {"wall_id": wall["id"], "side": room["id"], "material_id": "brick_red"})
    e = pj.log(1)[0]
    assert e["message"].endswith(f"wall of {room['name']}: now brick red") and e["message"].split()[0] in ("North", "East", "South", "West")
    assert e["detail"].startswith(f"wall {wall['id']} ")  # the exact change stays available
    run_edit_tool(pj, "update_element", {"element_id": lv["openings"][0]["id"], "fields": {"width": 1.5, "height": 2.2}})
    assert re.fullmatch(r"(Window|Door|Opening) (in|between) .+: width [\d.]+ → 1.5 m, height [\d.]+ → 2.2 m", pj.log(1)[0]["message"])


def test_edit_tool_specs():
    specs = {s["name"]: s for s in tool_specs(EDIT_TOOLS)}
    assert set(specs) == set(EDIT_TOOLS)
    assert specs["update_element"]["input_schema"]["properties"]["fields"]["type"] == "object"
    assert specs["add_furniture"]["input_schema"]["properties"]["size"]["type"] == "array"


def test_no_op_edit_is_not_committed(tmp_path):
    import json as _json

    from torins_core.edit import run_edit_tool
    from torins_core.project import NoChange, Project

    ex = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"
    pj = Project.create(tmp_path / "N.house", _json.loads(ex.read_text(encoding="utf-8")))
    v = pj.version
    w4 = next(w for w in pj.load()["levels"][0]["walls"] if w["id"] == "w4")
    r = run_edit_tool(pj, "set_wall_finish", {"wall_id": "w4", "side": "left", "material_id": w4["finish"]["left"]})
    assert r.is_error and "nothing changed" in r.text
    assert pj.version == v
    try:
        pj.save(pj.load(), "same")
        raise AssertionError("no-op save committed")
    except NoChange:
        pass
