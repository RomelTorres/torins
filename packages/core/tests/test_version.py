import json
from pathlib import Path

from torins_core.edit import EDIT_TOOLS
from torins_core.project import Project
from torins_core.tools import run_tool

EX = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


def test_version_counts_commits_from_other_writers(tmp_path):
    """The app's core and the agents' MCP server open the same house; both must see every commit."""
    a = Project.create(tmp_path / "T.house", json.loads(EX.read_text(encoding="utf-8")))
    b = Project(tmp_path / "T.house")
    v0 = a.version
    assert not run_tool(EDIT_TOOLS, b, "update_element", {"element_id": "w2a", "fields": {"thickness": 0.31}}).is_error
    assert not run_tool(EDIT_TOOLS, a, "update_element", {"element_id": "w2a", "fields": {"thickness": 0.32}}).is_error
    real = sum(1 for _ in a.repo.get_walker(include=[a.repo.head()]))
    assert a.version == b.version == real == v0 + 2
    a.undo()
    assert b.version == a.version == v0 + 3
