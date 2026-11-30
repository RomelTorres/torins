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
    d = sub.add_parser("dump-schema", help="write house.schema.json + default-materials.json")
    d.add_argument("out")
    d.set_defaults(fn=lambda a: [print(f) for f in dump_schema(Path(a.out))] and 0)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
