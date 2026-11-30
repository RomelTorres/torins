"""Fill the app's built-in starter set (apps/desktop/resources/assets) from Poly Haven.

    uv run --project packages/core python scripts/fetch_starter.py [--res 1k]

The files are not in git (about 50 MB); packaging (M8) and CI runs that need real textures call
this first. Already present assets are skipped.
"""

import argparse
import sys
from pathlib import Path

from torins_core import assets

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "apps" / "desktop" / "resources" / "assets"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--res", default="1k")
    a = ap.parse_args()
    DEST.mkdir(parents=True, exist_ok=True)
    bad = 0
    for aid in assets.STARTER:
        src, name = assets.parse(aid)
        if (DEST / "materials" / src / name / "meta.json").exists():
            continue
        try:
            assets.fetch(aid, a.res, root=DEST)
            print("material", aid)
        except Exception as e:  # keep going; report at the end
            bad += 1
            print("FAILED", aid, e, file=sys.stderr)
    for aid in assets.STARTER_SKIES:
        src, name = assets.parse(aid)
        if (DEST / "hdri" / src / f"{name}.hdr").exists():
            continue
        try:
            assets.fetch_sky(aid, a.res, root=DEST)
            print("sky", aid)
        except Exception as e:
            bad += 1
            print("FAILED", aid, e, file=sys.stderr)
    size = sum(f.stat().st_size for f in DEST.rglob("*") if f.is_file())
    print(f"{DEST.relative_to(ROOT)}: {size / 1e6:.1f} MB, {bad} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
