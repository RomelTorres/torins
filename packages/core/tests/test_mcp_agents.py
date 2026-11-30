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
    assert pj.log(1)[0]["detail"].startswith("wall ")  # committed: undo works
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
    assert launch.args == ["--standalone", str(pj.root)]  # a private server: its MCP servers end with the terminal
    with pytest.raises(ValueError):
        agents.prepare("aider", pj.root)


def test_detect_lists_known_agents():
    ids = {a.id for a in agents.detect()}
    assert {"claude", "opencode", "codex"} <= ids


def test_say_tool_and_settings(tmp_path):

    from torins_core.context import say

    pj = Project.create(tmp_path / "S.house", json.loads(EXAMPLE.read_text(encoding="utf-8")))
    assert say(pj, "  The wall is   green. ").text == "shown to the user"
    assert bridge.take_requests(pj.root) == [{"kind": "say", "text": "The wall is green."}]

    assert agents.load_settings(pj.root) == {"default_agent": "", "preapprove_tools": True}
    agents.save_settings(pj.root, {"preapprove_tools": False, "default_agent": "opencode"})
    launch = agents.prepare("claude", pj.root)
    assert "--allowedTools" not in launch.args and "--continue" not in launch.args
    agents.prepare("opencode", pj.root)
    oc = json.loads((pj.root / "opencode.json").read_text())
    assert "permissions" not in oc
    try:
        agents.save_settings(pj.root, {"colour": "red"})
        raise AssertionError("unknown setting accepted")
    except ValueError:
        pass


def test_resume_only_after_a_first_start(tmp_path):

    pj = Project.create(tmp_path / "R.house", json.loads(EXAMPLE.read_text(encoding="utf-8")))
    assert "--continue" not in agents.prepare("claude", pj.root, resume=True).args  # nothing to resume yet
    assert "--continue" in agents.prepare("claude", pj.root, resume=True).args
    info = {a.id: a for a in agents.detect(pj.root)}
    assert info["claude"].can_resume and not info["opencode"].can_resume
    oc = agents.prepare("opencode", pj.root, resume=True)
    assert "--continue" not in oc.args
    codex = agents.prepare("codex", pj.root)
    assert any(a.startswith("mcp_servers.torins.command=") for a in codex.args)
    agents.prepare("gemini", pj.root)
    g = json.loads((pj.root / ".gemini" / "settings.json").read_text())
    assert g["mcpServers"]["torins"]["args"][-1] == str(pj.root)
    assert ".gemini/" in (pj.root / ".gitignore").read_text()


def test_changed_ids():
    from torins_core.diff import changed_ids

    old = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    new = json.loads(json.dumps(old))
    w = new["levels"][0]["walls"][0]
    w["height"] = 3.1
    assert changed_ids(old, new) == [w["id"]]
    assert changed_ids(None, new) == []
    mat = w.get("material") or next(iter(old["materials"]))
    new2 = json.loads(json.dumps(old))
    new2["materials"][mat] = {**new2["materials"][mat], "base_color": "#00ff00"}
    assert len(changed_ids(old, new2)) >= 1
