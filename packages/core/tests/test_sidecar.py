"""The JSON-RPC sidecar, driven as a real subprocess over stdio (as the desktop app does)."""

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


class Client:
    def __init__(self):
        self.p = subprocess.Popen(
            [sys.executable, "-m", "torins_core.sidecar"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8"
        )
        self.n = 0
        self.notes: list[dict] = []

    def call(self, method, **params):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        while True:
            msg = json.loads(self.p.stdout.readline())
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(msg["error"]["message"])
                return msg["result"]
            self.notes.append(msg)

    def wait_note(self, method, timeout=10, where=lambda p: True):
        end = time.time() + timeout
        while time.time() < end:
            for i, m in enumerate(self.notes):
                if m.get("method") == method and where(m["params"]):
                    return self.notes.pop(i)
            self.notes.append(json.loads(self.p.stdout.readline()))
        raise TimeoutError(method)

    def close(self):
        self.p.stdin.close()
        self.p.wait(5)


@pytest.fixture
def rpc():
    c = Client()
    yield c
    c.close()


def test_open_edit_undo_and_external_edits(rpc, tmp_path):
    assert "core" in rpc.call("ping")
    info = rpc.call("project.import", model_path=str(EXAMPLE), path=str(tmp_path / "Ex.house"))
    assert Path(info["glb"]).exists() and info["version"] == 1 and info["model"]["levels"]

    wall = info["model"]["levels"][0]["walls"][0]["id"]
    r = rpc.call("edit.run", tool="update_element", args={"element_id": wall, "fields": {"height": 3.1}})
    assert not r["is_error"] and r["build"]["version"] == 2 and r["build"]["ms"] < 1000
    assert rpc.wait_note("model.changed")["params"]["version"] == 2

    prev = rpc.call("model.preview", element_id=wall, fields={"height": 2.4})
    assert Path(prev["glb"]).name == "preview.glb" and prev["ms"] < 1000
    assert rpc.call("history.log")["entries"][0]["message"].startswith("update")  # preview commits nothing

    bad = rpc.call("edit.run", tool="update_element", args={"element_id": wall, "fields": {"thickness": -1}})
    assert bad["is_error"]
    assert rpc.call("history.undo")["build"]["version"] == 3
    log = rpc.call("history.log")
    assert log["can_redo"] and log["entries"][0]["message"].startswith("Undo:")

    # an outside edit (an agent or a text editor) is committed and rebuilt
    house = tmp_path / "Ex.house" / "house.json"
    m = json.loads(house.read_text(encoding="utf-8"))
    m["name"] = "Edited outside"
    house.write_text(json.dumps(m), encoding="utf-8")
    note = rpc.wait_note("model.changed", where=lambda p: p["message"] == "External edit")
    assert note["params"]["version"] == 4
    house.write_text("{ nope", encoding="utf-8")
    assert "invalid JSON" in rpc.wait_note("model.invalid")["params"]["message"]

    sel = rpc.call("select.enrich", selection={"kind": "floor", "id": "x", "point": [1, 1, 0], "normal": [0, 0, 1]})
    assert sel["level"] == "L0"

    with pytest.raises(RuntimeError, match="unknown method"):
        rpc.call("nope")
