"""The library: the user's houses, as cards for the home screen.

A library is a folder that holds ``*.house`` projects; houses that live elsewhere are passed in
by path (the app remembers them). Nothing here needs a house to be open.
"""

from __future__ import annotations

import base64
import json
import re
import shutil
from pathlib import Path

from torins_core.edit import _area_centroid
from torins_core.project import META, MODEL, Project, ProjectError, _write_json

THUMB = ".torins/thumb.jpg"
SAMPLE = Path(__file__).resolve().parent / "data" / "sample_house.json"  # the showcase (spec/showcase.py), shipped in the package


def card(root: str | Path) -> dict:
    """What the home screen shows for one house. A folder that doesn't open gets ``problem``."""
    root = Path(root)
    out: dict = {"path": str(root), "name": root.name.removesuffix(".house"), "problem": None}
    try:
        pj = Project(root)
        m = pj.load()
        levels = [lv for lv in m.get("levels", []) if lv.get("rooms") or lv.get("walls")]
        rooms = [r for lv in levels for r in lv.get("rooms", [])]
        out.update(
            name=pj.name,
            modified=pj.repo[pj.repo.head()].commit_time,
            levels=len(levels),
            rooms=len(rooms),
            area_m2=round(sum(_area_centroid(r["polygon"])[0] for r in rooms if not r.get("outdoor")), 1),
        )
        try:
            src = json.loads((root / "extraction" / "sources.json").read_text(encoding="utf-8"))
            out.update(pages=len(src.get("pages", {})), photos=len(src.get("photos", {})))
        except (OSError, json.JSONDecodeError):
            out.update(pages=0, photos=0)
        thumb = root / THUMB
        if thumb.is_file():
            out["thumb"] = "data:image/jpeg;base64," + base64.b64encode(thumb.read_bytes()).decode()
    except (ProjectError, OSError, KeyError, ValueError, TypeError) as e:
        if not root.exists():
            out["problem"] = "This folder is gone."
        elif not (root / MODEL).is_file():
            out["problem"] = "This folder is not a house: it has no house.json."
        else:
            out["problem"] = f"This house can't be opened: {e}"
    return out


def list_houses(folder: str | Path | None, paths: list[str] | None = None) -> list[dict]:
    """Cards for every ``*.house`` in ``folder`` plus the given houses elsewhere, newest first."""
    roots: dict[Path, None] = {}
    if folder and Path(folder).is_dir():
        for p in sorted(Path(folder).iterdir()):
            if p.is_dir() and (p.suffix == ".house" or (p / MODEL).is_file()):
                roots[p.resolve()] = None
    for p in paths or []:
        roots[Path(p).resolve()] = None
    cards = [card(r) for r in roots]
    return sorted(cards, key=lambda c: -(c.get("modified") or 0))


def _safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", name).strip(" .")[:80] or "House"


def free_path(folder: str | Path, name: str) -> Path:
    """``folder/Name.house``, or ``Name (2).house`` ... if that is taken."""
    folder, base = Path(folder), _safe(name)
    p, n = folder / f"{base}.house", 2
    while p.exists():
        p, n = folder / f"{base} ({n}).house", n + 1
    return p


def create(folder: str | Path, name: str, model_path: str | Path | None = None) -> Project:
    """A new house in the library, empty or from a house.json (the name wins over the model's)."""
    Path(folder).mkdir(parents=True, exist_ok=True)
    model = json.loads(Path(model_path).read_text(encoding="utf-8")) if model_path else None
    name = name.strip() or (model or {}).get("name") or "My house"
    if model is not None:
        model["name"] = name
    return Project.create(free_path(folder, name), model, name)


def rename(root: str | Path, name: str) -> str:
    """Change a house's name (the folder keeps its name, so nothing that points at it breaks)."""
    name = name.strip()
    if not name:
        raise ProjectError("a house needs a name")
    pj = Project(root)
    try:
        meta = json.loads((pj.root / META).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        meta = {}
    _write_json(pj.root / META, {**meta, "name": name})
    m = pj.load()
    if m.get("name") != name:
        m["name"] = name
        _write_json(pj.path, m)
    pj.commit_files(f"Renamed to {name}", [META, MODEL])
    return name


def duplicate(root: str | Path) -> Path:
    """A copy next to the original, history included: "Name copy"."""
    src = Project(root)
    name = f"{src.name} copy"
    dest = free_path(src.root.parent, name)
    shutil.copytree(src.root, dest, ignore=shutil.ignore_patterns("requests", "markups", "agents", "app.json"))
    rename(dest, dest.name.removesuffix(".house"))
    return dest


def save_thumbnail(root: str | Path, jpeg: bytes) -> None:
    p = Path(root) / THUMB
    p.parent.mkdir(exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(jpeg)
    tmp.replace(p)
