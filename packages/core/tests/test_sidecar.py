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
    assert rpc.call("history.log")["entries"][0]["detail"].startswith("update")  # preview commits nothing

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


def test_markup_save_and_get_markup_tool(rpc, tmp_path):
    import base64

    from torins_core.context import get_markup
    from torins_core.project import Project

    rpc.call("project.import", model_path=str(EXAMPLE), path=str(tmp_path / "M.house"))
    png = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
    # three samples on w4 from the living side, one on the ground, one on the sky (no id)
    marks = [{"kind": "wall", "id": "w4", "level": "L0", "point": [0.1, 4.0, 1.2], "normal": [1, 0, 0], "shape": "pen"}] * 3
    marks += [{"kind": "ground", "id": "ground", "point": [-3, 4, 0], "normal": [0, 0, 1]}, {"kind": None, "id": None}]
    r = rpc.call("markup.save", png_base64=png, marks=marks, note="this one")
    assert r["number"] == 1 and [e["id"] for e in r["elements"]] == ["w4", "ground"]
    assert r["elements"][0]["hits"] == 3 and "face_room" in r["elements"][0]
    assert rpc.call("markup.save", png_base64=png, marks=[])["number"] == 2

    pj = Project(tmp_path / "M.house")
    res = get_markup(pj, 1)
    assert "wall w4, face in" in res.text and "this one" in res.text and len(res.images) == 1
    assert "not on any element" in get_markup(pj).text  # latest = 2


def test_sources_rpcs_and_move_corner(rpc, tmp_path):
    import cv2
    import numpy as np

    from torins_core.extract import EXTRACT_TOOLS
    from torins_core.project import Project
    from torins_core.tools import run_tool

    info = rpc.call("project.import", model_path=str(EXAMPLE), path=str(tmp_path / "S.house"))
    img = tmp_path / "front.jpg"
    cv2.imwrite(str(img), np.full((600, 800, 3), 120, np.uint8))
    assert "ph0" in rpc.call("sources.add", paths=[str(img)])["text"]
    s = rpc.call("sources.list")
    assert s["photos"][0]["id"] == "ph0" and s["photos"][0]["camera"] is None and Path(s["photos"][0]["image"]).exists()
    with pytest.raises(RuntimeError, match="calibrate_photo"):
        rpc.call("photo.project", photo="ph0")
    # an agent calibrates it (through the tools); the app is told and can draw the model on it
    pj = Project(tmp_path / "S.house")
    lv = info["model"]["levels"][0]
    pts = [[100 + 60 * i, 400 - 30 * (i % 2), *w["start"], 0.0] for i, w in enumerate(lv["walls"][:4])]
    pts += [[120 + 60 * i, 200, *w["start"], 2.5] for i, w in enumerate(lv["walls"][:4])]
    run_tool(EXTRACT_TOOLS, pj, "calibrate_photo", {"photo": "ph0", "points": pts})
    rpc.wait_note("sources.changed")
    assert Path(rpc.call("photo.project", photo="ph0")["image"]).exists()
    # the plan overlay's corner drag
    w = lv["walls"][0]
    r = rpc.call(
        "edit.run", tool="move_wall_point", args={"level_id": lv["id"], "from_xy": w["end"], "to_xy": [w["end"][0] + 0.1, w["end"][1]]}
    )
    assert not r["is_error"] and r["build"]["changed"], r


def test_library_cards_new_rename_duplicate(tmp_path):
    from torins_core import library
    from torins_core.project import Project

    lib = tmp_path / "Torins"
    a = library.create(lib, "Mine", library.SAMPLE)
    b = library.create(lib, "Mine")  # same name: a second folder, nothing overwritten
    assert a.root.name == "Mine.house" and b.root.name == "Mine (2).house"
    (lib / "Broken.house").mkdir()
    cards = {Path(c["path"]).name: c for c in library.list_houses(lib, [str(tmp_path / "gone.house")])}
    assert cards["Mine.house"]["rooms"] > 0 and cards["Mine.house"]["area_m2"] > 20 and not cards["Mine.house"]["problem"]
    assert cards["Broken.house"]["problem"] and cards["gone.house"]["problem"] == "This folder is gone."
    library.rename(a.root, "Lake house")
    copy = library.duplicate(a.root)
    assert Project(a.root).name == "Lake house" and Project(a.root).load()["name"] == "Lake house"
    assert copy.name == "Lake house copy.house" and Project(copy).name == "Lake house copy" and Project(copy).version > 1
    library.save_thumbnail(a.root, b"\xff\xd8jpeg")
    assert library.card(a.root)["thumb"].startswith("data:image/jpeg;base64,")


def test_drop_router_progress_kind_remove_and_share(rpc, tmp_path):
    import cv2
    import numpy as np

    rpc.call("project.import", model_path=str(EXAMPLE), path=str(tmp_path / "D.house"))
    photo = tmp_path / "in" / "front.jpg"
    photo.parent.mkdir()
    cv2.imwrite(str(photo), np.random.default_rng(1).integers(0, 255, (400, 600, 3), np.uint8))
    (tmp_path / "notes.txt").write_text("x")
    plan = {
        Path(i["path"]).name: i
        for i in rpc.call("import.plan", paths=[str(photo.parent), str(tmp_path / "notes.txt"), str(tmp_path / "D.house")])
    }
    assert plan["in"]["as"] == "folder" and plan["in"]["files"] == [str(photo)]
    assert plan["notes.txt"]["as"] == "unsupported" and plan["D.house"]["as"] == "house"
    # adding reports progress; the same file again adds nothing
    rpc.call("sources.add", paths=[str(photo)])
    assert rpc.wait_note("sources.progress")["params"]["done"] >= 1
    rpc.call("sources.add", paths=[str(photo)])
    assert [p["id"] for p in rpc.call("sources.list")["photos"]] == ["ph0"]
    # it was a plan after all, then it goes
    new_id = rpc.call("sources.set_kind", source_id="ph0", kind="plan")["text"]
    pages = rpc.call("sources.list")["pages"]
    assert len(pages) == 1 and pages[0]["id"] in new_id and not rpc.call("sources.list")["photos"]
    rpc.call("sources.remove", source_id=pages[0]["id"])
    assert not rpc.call("sources.list")["pages"]
    with pytest.raises(RuntimeError):
        rpc.call("sources.remove", source_id="ph9")
    # share as a zip, and back in as a new house
    (tmp_path / "out").mkdir()
    z = rpc.call("project.export", dest=str(tmp_path / "out"))["path"]  # a folder: <Name>.house.zip inside
    assert z.endswith(".house.zip") and Path(z).exists()
    info = rpc.call("library.import_zip", zip_path=z, folder=str(tmp_path / "lib"))
    assert Path(info["root"]).parent == tmp_path / "lib" and info["model"]["levels"]
