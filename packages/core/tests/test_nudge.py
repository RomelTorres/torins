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
