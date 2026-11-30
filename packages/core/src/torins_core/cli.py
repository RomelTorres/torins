"""torins-core command line.

torins-core validate house.json [...]
torins-core dump-schema OUT_DIR
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from torins_core.schema import DEFAULT_MATERIALS, SCHEMA_VERSION, House, load


def cmd_validate(a: argparse.Namespace) -> int:
    bad = 0
    for path in a.files:
        try:
            house = load(path)
        except (ValidationError, ValueError, OSError, json.JSONDecodeError) as e:
            print(f"{path}: INVALID\n{e}", file=sys.stderr)
            bad += 1
            continue
        counts = ", ".join(f"{lv.id}: {len(lv.walls)} walls/{len(lv.openings)} openings/{len(lv.rooms)} rooms" for lv in house.levels)
        print(f"{path}: ok (v{SCHEMA_VERSION}; {counts})")
    return 1 if bad else 0


def build_glb(house_path: str | Path, out: str | Path) -> tuple[Path, dict]:
    """Validate a model and write its GLB. Returns the path and timings (ms)."""
    import time

    from torins_core import geometry, glb

    t0 = time.perf_counter()
    house = load(str(house_path))
    data = house.model_dump(mode="json")
    t1 = time.perf_counter()
    parts = geometry.build(data)
    t2 = time.perf_counter()
    path = glb.write(parts, data["materials"], out, data.get("name") or "House")
    t3 = time.perf_counter()
    ms = lambda a, b: round((b - a) * 1000, 1)
    return path, {"validate": ms(t0, t1), "geometry": ms(t1, t2), "glb": ms(t2, t3), "total": ms(t0, t3), "parts": len(parts)}


def cmd_build(a: argparse.Namespace) -> int:
    path, t = build_glb(a.house, a.output)
    print(f"{path}: {t['parts']} parts in {t['total']} ms (validate {t['validate']}, geometry {t['geometry']}, glb {t['glb']})")
    return 0


def cmd_new_project(a: argparse.Namespace) -> int:
    from torins_core.project import Project

    pj = Project.import_model(a.model, a.path) if a.model else Project.create(a.path)
    print(f"{pj.root}: {pj.name}")
    return 0


def dump_schema(out: Path) -> list[Path]:
    """Write the JSON Schema and default materials that the TypeScript package is generated from."""
    out.mkdir(parents=True, exist_ok=True)
    schema = House.model_json_schema()
    schema["$id"] = f"https://torins.dev/schema/house-v{SCHEMA_VERSION}.json"
    files = {
        out / "house.schema.json": schema,
        out / "default-materials.json": {k: v.model_dump(mode="json") for k, v in DEFAULT_MATERIALS.items()},
    }
    for path, data in files.items():
        path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return list(files)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="torins-core")
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="validate house models (v1 files are migrated)")
    v.add_argument("files", nargs="+")
    v.set_defaults(fn=cmd_validate)
    b = sub.add_parser("build", help="build a house model into a GLB (no Blender needed)")
    b.add_argument("house")
    b.add_argument("-o", "--output", required=True)
    b.set_defaults(fn=cmd_build)
    n = sub.add_parser("new-project", help="create a .house project folder (optionally from a house.json)")
    n.add_argument("path")
    n.add_argument("--from", dest="model")
    n.set_defaults(fn=cmd_new_project)
    d = sub.add_parser("dump-schema", help="write house.schema.json + default-materials.json")
    d.add_argument("out")
    d.set_defaults(fn=lambda a: [print(f) for f in dump_schema(Path(a.out))] and 0)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
