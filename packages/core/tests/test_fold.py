import json
from pathlib import Path

from torins_core.edit import EDIT_TOOLS
from torins_core.project import Project
from torins_core.sidecar import Sidecar
from torins_core.tools import run_tool

EX = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


def _sidecar(tmp_path):
    pj = Project.create(tmp_path / "T.house", json.loads(EX.read_text(encoding="utf-8")))
    sc = Sidecar.__new__(Sidecar)
    sc._project = lambda: pj
    sc._changed = lambda text: {"version": pj.version}
    return sc, pj


def test_one_adjustment_is_one_history_entry(tmp_path):
    sc, pj = _sidecar(tmp_path)
    n0 = len(pj.log(100))
    for h in (2.8, 2.9, 3.0):
        sc.rpc_edit_run("update_element", {"element_id": "w2a", "fields": {"height": h}}, group="inspector:w2a:height")
    log = pj.log(100)
    assert len(log) == n0 + 1
    assert pj.version == n0 + 1
    first = log[0]["message"] if isinstance(log[0], dict) else str(log[0])
    assert "→ 3" in first and "2.9 →" not in first
    pj.undo()
    assert pj.house().model_dump()["levels"][0]["walls"][0] is not None
    assert all(w.get("height") != 3.0 for lv in pj.load()["levels"] for w in lv["walls"] if w["id"] == "w2a")


def test_no_fold_across_another_writer(tmp_path):
    sc, pj = _sidecar(tmp_path)
    n0 = len(pj.log(100))
    sc.rpc_edit_run("update_element", {"element_id": "w2a", "fields": {"height": 2.8}}, group="inspector:w2a:height")
    other = Project(pj.root)  # e.g. the agents' MCP server
    assert not run_tool(EDIT_TOOLS, other, "update_element", {"element_id": "w2a", "fields": {"thickness": 0.33}}).is_error
    sc.rpc_edit_run("update_element", {"element_id": "w2a", "fields": {"height": 2.9}}, group="inspector:w2a:height")
    assert len(pj.log(100)) == n0 + 3
