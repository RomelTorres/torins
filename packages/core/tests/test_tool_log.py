import json

from torins_core.mcp_server import _short, logged
from torins_core.tools import ToolResult


def test_tool_calls_are_logged(tmp_path):
    f = tmp_path / ".torins" / "agent-tools.jsonl"
    run = logged(lambda n, a: ToolResult(text="did " + n, is_error=n == "bad"), f)
    run("add_wall", {"start": [0, 0], "end": [4, 0], "note": "x" * 1000})
    run("bad", {})
    rows = [json.loads(line) for line in f.read_text().splitlines()]
    assert [r["tool"] for r in rows] == ["add_wall", "bad"]
    assert rows[0]["args"]["start"] == [0, 0] and "1000 chars" in rows[0]["args"]["note"]
    assert rows[0]["error"] is False and rows[1]["error"] is True
    assert rows[0]["text"] == "did add_wall" and rows[0]["ms"] >= 0


def test_short_keeps_structure():
    assert _short({"a": [1, 2], "b": "ok"}) == {"a": [1, 2], "b": "ok"}
