"""The MCP server tells an agent that keeps looking and never builds to build."""

import json
from pathlib import Path

from torins_core.mcp_server import LOOKS_BEFORE_NUDGE, nudged
from torins_core.project import Project
from torins_core.tools import ToolResult

EX = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


def _project(tmp_path, walls: bool) -> Project:
    m = json.loads(EX.read_text())
    if not walls:
        for lv in m["levels"]:
            lv["walls"], lv["openings"], lv["rooms"], lv["stairs"], lv["furniture"] = [], [], [], [], []
        m["roofs"] = []
    return Project.create(tmp_path / "T.house", m)


def test_looking_without_building_gets_a_note(tmp_path):
    pj = _project(tmp_path, walls=False)
    run = nudged(lambda n, a: ToolResult("a crop of the page"), pj)
    texts = [run("view_page", {}).text for _ in range(LOOKS_BEFORE_NUDGE + 1)]
    assert not any("[torins]" in t for t in texts[:LOOKS_BEFORE_NUDGE])
    assert "build_from_plan" in texts[LOOKS_BEFORE_NUDGE]


def test_no_note_once_there_are_walls(tmp_path):
    pj = _project(tmp_path, walls=True)
    run = nudged(lambda n, a: ToolResult("ok"), pj)
    assert not any("[torins]" in run("view_page", {}).text for _ in range(LOOKS_BEFORE_NUDGE + 15))


def test_polishing_walls_without_a_roof_gets_a_note_even_while_editing(tmp_path):
    pj = _project(tmp_path, walls=True)
    m = pj.load()
    m["roofs"] = []
    pj.save(m, "no roof")
    k = {"n": 0}

    def edit(name, args):  # every call changes the model a little, as polishing does
        k["n"] += 1
        m = pj.load()
        m["levels"][0]["walls"][0]["height"] = 2.5 + k["n"] / 1000
        pj.save(m, f"nudge {k['n']}")
        return ToolResult("updated")

    run = nudged(edit, pj)
    texts = [run("update_element", {}).text for _ in range(LOOKS_BEFORE_NUDGE + 1)]
    assert "add_house_roof" in texts[LOOKS_BEFORE_NUDGE]


def test_finishing_without_looking_at_the_photos_gets_a_note_once(tmp_path):
    import numpy as np
    from PIL import Image

    from torins_core.extract import EXTRACT_TOOLS
    from torins_core.tools import run_tool

    pj = _project(tmp_path, walls=True)  # walls, rooms and a roof: the house stands
    photo = tmp_path / "front.jpg"
    Image.fromarray(np.full((60, 80, 3), 200, np.uint8)).save(photo)
    assert not run_tool(EXTRACT_TOOLS, pj, "add_sources", {"paths": [str(photo)]}).is_error
    run = nudged(lambda n, a: ToolResult("shown to the user"), pj)
    assert "1 photos you have not used" in run("say", {"message": "done"}).text
    assert "[torins]" not in run("say", {"message": "done"}).text  # once
    run_tool(EXTRACT_TOOLS, pj, "classify_source", {"source_id": "ph0", "type": "facade", "facing": "S"})
    assert "[torins]" not in nudged(lambda n, a: ToolResult("ok"), pj)("say", {"message": "done"}).text


def _with_photo(tmp_path, walls: bool):
    import numpy as np
    from PIL import Image

    from torins_core.extract import EXTRACT_TOOLS
    from torins_core.tools import run_tool

    pj = _project(tmp_path, walls=walls)
    photo = tmp_path / "front.jpg"
    Image.fromarray(np.full((60, 80, 3), 120, np.uint8)).save(photo)
    assert not run_tool(EXTRACT_TOOLS, pj, "add_sources", {"paths": [str(photo)]}).is_error
    return pj, lambda n, a: run_tool(EXTRACT_TOOLS, pj, n, a)


def test_the_first_walls_wait_until_the_photos_are_looked_at_and_the_house_described(tmp_path):
    pj, tool = _with_photo(tmp_path, walls=False)
    called = []
    run = nudged(lambda n, a: called.append(n) or ToolResult("built"), pj)
    res = run("build_from_plan", {})
    assert res.is_error and "ph0" in res.text and not called
    tool("classify_source", {"source_id": "ph0", "type": "facade", "facing": "S"})
    assert "shows=" in run("detect_walls", {}).text  # an outside photo needs what it shows
    tool("classify_source", {"source_id": "ph0", "type": "facade", "shows": "two storeys, gable roof, ridge east-west, red brick"})
    assert "describe_house" in run("detect_walls", {}).text and not called
    assert (
        tool("describe_house", {"description": "A detached two-storey brick house with a gable roof, ridge east-west, no garage."}).is_error
        is False
    )
    assert not run("build_from_plan", {}).is_error and called == ["build_from_plan"]


def test_a_house_without_photos_builds_at_once(tmp_path):
    pj = _project(tmp_path, walls=False)
    assert not nudged(lambda n, a: ToolResult("built"), pj)("build_from_plan", {}).is_error


def test_after_the_roof_the_photos_say_what_it_should_be(tmp_path):
    pj, tool = _with_photo(tmp_path, walls=True)
    tool("classify_source", {"source_id": "ph0", "type": "aerial", "shows": "hip roof with a cross gable to the south"})
    tool("describe_house", {"description": "A bungalow with a hip roof and a cross gable to the south, brick facade."})
    text = nudged(lambda n, a: ToolResult("roof added"), pj)("add_house_roof", {}).text
    assert "cross gable to the south" in text and "calibrate_photo" in text


def test_a_bare_shell_is_not_finished(tmp_path):
    from torins_core import edit

    pj = _project(tmp_path, walls=True)
    m = pj.load()
    m.pop("facade", None)
    for lv in m["levels"]:
        lv["furniture"] = []
        for w in lv["walls"]:
            w.pop("finish", None)
    pj.save(m, "bare")
    run = nudged(lambda n, a: ToolResult("said"), pj)
    t = run("say", {"message": "done"}).text
    assert "set_facade" in t and "furniture" in t and t.endswith("said")
    edit.set_facade(pj, "brick_red")
    t = run("set_notes", {"notes": []}).text
    assert "set_facade" not in t and "furniture" in t
    assert "[torins]" not in run("say", {"message": "done"}).text  # twice at most
