"""The torins MCP server (what every external agent talks to), the app bridge, and agent configs."""

import json
import sys
from pathlib import Path

import anyio
import pytest

from torins_core import agents, bridge
from torins_core.mcp_server import project_tools
from torins_core.project import Project

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


@pytest.fixture
def pj(tmp_path):
    return Project.import_model(EXAMPLE, tmp_path / "Ex.house")


def test_mcp_server_edits_with_the_selection(pj):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    wall = pj.load()["levels"][0]["walls"][0]
    room = pj.load()["levels"][0]["rooms"][0]["id"]
    bridge.write_state(pj.root, {"kind": "wall", "id": wall["id"], "level": "L0", "room": room, "face_room": room, "point": [1, 0.2, 1.2]})

    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "torins_core.mcp_server", str(pj.root)])
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            init = await s.initialize()
            assert "get_selection" in (init.instructions or "")
            names = {t.name for t in (await s.list_tools()).tools}
            assert names == set(project_tools())
            sel = await s.call_tool("get_selection", {})
            assert f"wall {wall['id']}" in sel.content[0].text and f"looks into room {room}" in sel.content[0].text
            assert not (await s.call_tool("upsert_material", {"material_id": "sage", "base_color": "#9fb59a"})).is_error
            r1 = await s.call_tool("set_wall_finish", {"wall_id": wall["id"], "side": room, "material_id": "sage"})
            assert not r1.is_error, r1.content[0].text
            assert not (await s.call_tool("show", {"element_id": wall["id"]})).is_error
            assert (await s.call_tool("show", {"element_id": "nope"})).is_error

    anyio.run(go)
    assert pj.log(1)[0]["message"].startswith("wall ")  # committed: undo works
    assert bridge.take_requests(pj.root) == [{"kind": "show", "id": wall["id"]}]
    assert bridge.take_requests(pj.root) == []


def test_selection_text_without_window(pj):
    from torins_core.context import get_selection

    assert get_selection(pj).text == "Nothing is selected in the Torins window."


def test_prepare_claude(pj):
    launch = agents.prepare("claude", pj.root)
    i = launch.args.index("--mcp-config")
    cfg = json.loads(Path(launch.args[i + 1]).read_text(encoding="utf-8"))
    server = cfg["mcpServers"]["torins"]
    assert server["args"][-1] == str(pj.root) and "torins_core.mcp_server" in server["args"]
    assert "mcp__torins" in launch.args and launch.cwd == str(pj.root)


def test_prepare_opencode(pj):
    launch = agents.prepare("opencode", pj.root)
    cfg = json.loads((pj.root / "opencode.json").read_text(encoding="utf-8"))
    assert cfg["mcp"]["servers"]["torins"]["type"] == "local"
    assert "get_selection" in (pj.root / "AGENTS.md").read_text(encoding="utf-8")
    assert {"AGENTS.md", "opencode.json", ".torins/"} <= set((pj.root / ".gitignore").read_text().splitlines())
    assert launch.args == [str(pj.root)]
    with pytest.raises(ValueError):
        agents.prepare("codex", pj.root)


def test_detect_lists_known_agents():
    ids = {a.id for a in agents.detect()}
    assert {"claude", "opencode", "codex"} <= ids
