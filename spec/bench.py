"""Benchmark the whole Torins suite: core builds, sidecar round-trips, MCP tools, optionally Blender.

    uv run --project packages/core python spec/bench.py [--repeat 15] [--profile] [--blender]

Models: examples/simple_house.json and a deterministic three-level stress house (21 walls,
openings, two stairs with winders, a gable and a shed roof, 18 furniture items).

Numbers to watch:
  - core geometry + glb for the stress house: budget < 300 ms (plan, section 5)
  - sidecar model.preview: drives live slider drags; should stay far below 100 ms
  - sidecar edit round-trip: an agent edit (validate, build, commit, notify)
  - cold start: process spawn to first answered ping
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "packages" / "core" / "src"))


def median(xs: list[float]) -> float:
    return round(statistics.median(xs), 1)


# ---------------------------------------------------------------------------- models


def stress_house() -> dict:
    """Three 12 x 8 levels, internal walls, openings, rooms, two stairs, roofs, furniture."""
    walls, openings, rooms, furniture = [], [], [], []
    for lid, name in [("L0", "Ground"), ("L1", "First"), ("L2", "Top")]:
        p = f"{lid}"
        walls += [
            {
                "id": f"{p}ws",
                "start": [0, 0],
                "end": [12, 0],
                "thickness": 0.3,
                "finish": {"left": "paint_white", "right": "plaster_exterior"},
            },
            {
                "id": f"{p}we",
                "start": [12, 0],
                "end": [12, 8],
                "thickness": 0.3,
                "finish": {"left": "paint_white", "right": "plaster_exterior"},
            },
            {
                "id": f"{p}wn",
                "start": [12, 8],
                "end": [0, 8],
                "thickness": 0.3,
                "finish": {"left": "paint_white", "right": "plaster_exterior"},
            },
            {
                "id": f"{p}ww",
                "start": [0, 8],
                "end": [0, 0],
                "thickness": 0.3,
                "finish": {"left": "paint_white", "right": "plaster_exterior"},
            },
            {"id": f"{p}m1", "start": [4, 0], "end": [4, 4], "thickness": 0.2, "finish": {"left": "paint_white", "right": "paint_white"}},
            {"id": f"{p}m2", "start": [4, 4], "end": [8, 4], "thickness": 0.2},
            {"id": f"{p}m3", "start": [8, 4], "end": [8, 8], "thickness": 0.2},
        ]
        openings += [
            {"id": f"{p}door", "wall_id": f"{p}ws", "type": "door", "offset": 1.0, "width": 0.9, "height": 2.1},
            {"id": f"{p}win1", "wall_id": f"{p}we", "type": "window", "offset": 2.0, "width": 1.4, "height": 1.2, "sill_height": 0.9},
            {"id": f"{p}win2", "wall_id": f"{p}wn", "type": "window", "offset": 2.0, "width": 1.4, "height": 1.2, "sill_height": 0.9},
            {"id": f"{p}win3", "wall_id": f"{p}wn", "type": "window", "offset": 6.0, "width": 2.0, "height": 1.4, "sill_height": 0.8},
        ]
        rooms += [
            {"id": f"{p}a", "name": f"{name} A", "polygon": [[0, 0], [4, 0], [4, 4], [0, 4]]},
            {"id": f"{p}b", "name": f"{name} B", "polygon": [[4, 0], [12, 0], [12, 4], [4, 4]]},
            {"id": f"{p}c", "name": f"{name} C", "polygon": [[0, 4], [8, 4], [8, 8], [0, 8]]},
            {"id": f"{p}d", "name": f"{name} D", "polygon": [[8, 4], [12, 4], [12, 8], [8, 8]]},
        ]
        kinds = [
            ("table", 2, 2, [1.4, 0.8, 0.75]),
            ("chair", 3, 3, [0.45, 0.45, 0.9]),
            ("bed", 10, 6, [1.6, 2.1, 0.5]),
            ("wardrobe", 10, 7, [0.6, 1.6, 2.2]),
            ("sofa", 2, 6, [1.8, 0.9, 0.8]),
            ("desk", 9, 1, [1.2, 0.6, 0.74]),
        ]
        for k, (kind, x, y, size) in enumerate(kinds):
            room = f"{p}a" if x < 4 and y < 4 else (f"{p}b" if y < 4 else (f"{p}c" if x < 8 else f"{p}d"))
            furniture.append(
                {
                    "id": f"{p}{kind}{k}",
                    "room_id": room,
                    "kind": kind,
                    "description": f"{kind} in {name}",
                    "position": [x, y, 0.0],
                    "rotation_deg": (90 * k) % 360,
                    "size": size,
                }
            )
    return {
        "schema_version": 2,
        "name": "Stress house",
        "materials": {"paint_white": {"name": "White paint", "base_color": "#f5f2ea", "roughness": 0.85}},
        "levels": [
            {
                "id": "L0",
                "name": "Ground",
                "elevation": 0.0,
                "wall_height": 2.7,
                "walls": walls[0:7],
                "openings": openings[0:4],
                "rooms": rooms[0:4],
                "furniture": furniture[0:6],
                "stairs": [
                    {
                        "id": "s01",
                        "path": [[1.5, 1.0], [1.5, 7.0]],
                        "width": 0.9,
                        "rise": 2.7,
                        "steps": 15,
                        "style": "open",
                        "railing": "both",
                    }
                ],
            },
            {
                "id": "L1",
                "name": "First",
                "elevation": 2.7,
                "wall_height": 2.7,
                "walls": walls[7:14],
                "openings": openings[4:8],
                "rooms": rooms[4:8],
                "furniture": furniture[6:12],
                "stairs": [
                    {
                        "id": "s12",
                        "path": [[1.5, 7.0], [1.5, 1.0], [6.0, 1.0]],
                        "width": 0.9,
                        "rise": 2.7,
                        "steps": 15,
                        "style": "solid",
                        "railing": "right",
                        "turn": "winders",
                    }
                ],
            },
            {
                "id": "L2",
                "name": "Top",
                "elevation": 5.4,
                "wall_height": 2.7,
                "walls": walls[14:21],
                "openings": openings[8:12],
                "rooms": rooms[8:12],
                "furniture": furniture[12:18],
            },
        ],
        "roofs": [
            {
                "id": "r-top",
                "kind": "gable",
                "outline": [[-0.4, -0.4], [12.4, -0.4], [12.4, 8.4], [-0.4, 8.4]],
                "eave_z": 8.1,
                "ridge_z": 10.2,
                "ridge_at": 4.0,
            },
            {"id": "r-shed", "kind": "shed", "outline": [[4, 4], [8, 4], [8, 8.4], [4, 8.4]], "eave_z": 8.0, "eave_z2": 8.9},
        ],
    }


def models() -> list[tuple[str, dict]]:
    simple = json.loads((ROOT / "examples" / "simple_house.json").read_text(encoding="utf-8"))
    return [("simple", simple), ("stress (3-level)", stress_house())]


# ---------------------------------------------------------------------------- core


def bench_core(repeat: int, profile: bool = False) -> None:
    from torins_core.cli import build_glb

    print(f"\n== core build ({repeat} repeats, medians in ms) ==")
    for name, house in models():
        with tempfile.TemporaryDirectory() as td:
            hp = Path(td) / "h.json"
            hp.write_text(json.dumps(house), encoding="utf-8")
            out = Path(td) / "h.glb"
            if profile and "stress" in name:
                import cProfile
                import pstats

                pr = cProfile.Profile()
                pr.enable()
                build_glb(hp, out)
                pr.disable()
                st = pstats.Stats(pr)
                print(f"  profile ({name}):")
                st.sort_stats("cumulative").print_stats(14)
                continue
            validate, geometry_ms, glb_ms, total = [], [], [], []
            for _ in range(repeat):
                out.unlink(missing_ok=True)
                _, t = build_glb(hp, out)
                validate.append(t["validate"])
                geometry_ms.append(t["geometry"])
                glb_ms.append(t["glb"])
                total.append(t["total"])
            print(
                f"  {name:16s} validate {median(validate):7.1f}  geometry {median(geometry_ms):7.1f}  glb {median(glb_ms):7.1f}  total {median(total):7.1f}"
            )


# ---------------------------------------------------------------------------- sidecar


class Client:
    def __init__(self, popen: subprocess.Popen):
        self.p = popen

    def call(self, method: str, **params) -> tuple[float, dict]:
        t0 = time.perf_counter()
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": method, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            msg = json.loads(line)
            if msg.get("id") == method:
                ms = (time.perf_counter() - t0) * 1000
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return ms, msg["result"]

    def close(self) -> None:
        self.p.terminate()
        self.p.wait(timeout=10)


def bench_sidecar(repeat: int) -> None:
    print(f"\n== sidecar round-trips ({repeat} repeats, medians in ms) ==")
    with tempfile.TemporaryDirectory() as td:
        model_path = Path(td) / "stress.json"
        model_path.write_text(json.dumps(stress_house()), encoding="utf-8")
        proj = Path(td) / "Bench.house"
        p = subprocess.Popen(
            [sys.executable, "-m", "torins_core.sidecar"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            cwd=str(ROOT / "packages" / "core"),
        )
        c = Client(p)
        try:
            ms, _ = c.call("ping")
            print(f"  cold start + ping            {ms:7.1f}")
            ms, _ = c.call("project_import", model_path=str(model_path), path=str(proj))
            print(f"  project_import (3-level)     {ms:7.1f}")
            for label, method, kwargs in [
                ("model_get", "model_get", {}),
                ("model_preview (wall thick)", "model_preview", {"element_id": "L0ws", "fields": {"thickness": 0.35}}),
                ("edit paint_room", "edit_run", {"tool": "paint_room", "args": {"room_id": "L0a", "material_id": "brick_red"}}),
                (
                    "select_enrich",
                    "select_enrich",
                    {"selection": {"kind": "wall", "id": "L0ws", "level": "L0", "point": [1.5, 0.15, 1.3], "normal": [0, 1, 0]}},
                ),
                ("stair_checks", "stair_checks", {"stair_id": "s01"}),
                ("history_undo", "history_undo", {}),
                ("history_redo", "history_redo", {}),
            ]:
                ms, res = c.call(method, **kwargs)
                if isinstance(res, dict) and res.get("is_error"):
                    raise RuntimeError(f"{method}: {res.get('text')}")
                print(f"  {label:26s} {ms:7.1f}")
            prev, edits, pings = [], [], []
            for i in range(repeat):
                ms, _ = c.call("model_preview", element_id="L0we", fields={"thickness": round(0.3 + 0.005 * (i % 5), 3)})
                prev.append(ms)
                ms, res = c.call(
                    "edit_run",
                    tool="update_element",
                    args={"element_id": "L0we", "fields": {"thickness": round(0.3 + 0.01 * ((i % 5) + 1), 3)}},
                )
                if res.get("is_error"):
                    raise RuntimeError(f"edit_run: {res.get('text')}")
                edits.append(ms)
                ms, _ = c.call("ping")
                pings.append(ms)
            print(f"  model_preview x{repeat}         {median(prev):7.1f}  (max {max(prev):.1f})")
            print(f"  edit update_element x{repeat}   {median(edits):7.1f}  (max {max(edits):.1f})")
            print(f"  ping x{repeat}                  {median(pings):7.1f}  (max {max(pings):.1f})")
        finally:
            c.close()


# ---------------------------------------------------------------------------- mcp tools


def bench_mcp(repeat: int) -> None:
    from torins_core import bridge
    from torins_core.mcp_server import project_tools
    from torins_core.project import Project
    from torins_core.tools import run_tool

    tools = project_tools()
    print(f"\n== MCP tools ({repeat} repeats, medians in ms; {len(tools)} tools registered) ==")
    with tempfile.TemporaryDirectory() as td:
        pj = Project.import_model(str(ROOT / "examples" / "simple_house.json"), str(Path(td) / "Mcp.house"))
        pj.adopt()
        sel = {"kind": "wall", "id": "w2a", "level": "L0", "point": [6.0, 0.15, 1.3], "normal": [0, 1, 0]}
        bridge.write_state(pj.root, sel)
        cases = [
            ("summary", lambda i: {}),
            ("describe", lambda i: {"element_id": "w2a"}),
            ("get_selection", lambda i: {}),
            ("update_element", lambda i: {"element_id": "w2a", "fields": {"thickness": round(0.28 + 0.01 * (i % 5), 3)}}),
            ("undo", lambda i: {}),
        ]
        for name, args_for in cases:
            if name not in tools:
                continue
            xs = []
            for i in range(repeat):
                args = args_for(i)
                t0 = time.perf_counter()
                r = run_tool(tools, pj, name, args)
                assert not r.is_error, (name, r.text)
                xs.append((time.perf_counter() - t0) * 1000)
            print(f"  {name:16s} {median(xs):7.1f}  (max {max(xs):.1f})")


# ---------------------------------------------------------------------------- blender


def bench_blender() -> None:
    from torins_core import blender
    from torins_core.project import Project

    b = blender.find()
    if not b:
        print("\n== blender: not installed, skipped ==")
        return
    with tempfile.TemporaryDirectory() as td:
        pj = Project.import_model(str(ROOT / "examples" / "simple_house.json"), str(Path(td) / "Bl.house"))
        pj.adopt()
        t0 = time.perf_counter()
        out = blender.still(pj, {"position": [0, 0, 10], "target": [0, 0, 0], "fov_deg": 50}, 64, 64, 8)
        still_s = time.perf_counter() - t0
        t0 = time.perf_counter()
        bk = blender.bake(pj, 512, 16)
        bake_s = time.perf_counter() - t0
        print(f"\n== blender {b['version']} ({b['path']}) ==")
        print(f"  still 64x64 x8 samples     {still_s:7.2f} s  -> {Path(out).name}")
        print(f"  bake 512 x16 samples       {bake_s:7.2f} s  -> {bk['hash']}")


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--repeat", type=int, default=15)
    a.add_argument("--profile", action="store_true", help="cProfile the stress-house core build")
    a.add_argument("--blender", action="store_true", help="also time Blender still and bake")
    a = a.parse_args()
    t0 = time.perf_counter()
    bench_core(a.repeat, a.profile)
    bench_sidecar(a.repeat)
    bench_mcp(a.repeat)
    if a.blender:
        bench_blender()
    print(f"\nbench total: {time.perf_counter() - t0:.1f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
