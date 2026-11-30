"""What comes into the app from outside: one router for drops and dialogs, and houses as zip files.

``plan(paths)`` says for every dropped or chosen path what it is (a house folder, a house model,
a house zip, a plan, a photo, a folder of plans and photos, or something Torins cannot use, and
why); the app shows that and then acts on it. ``export_zip`` / ``import_zip`` carry a whole house
with its history from one machine to another.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from torins_core import extract
from torins_core.agents import PROJECT_IGNORES
from torins_core.project import DRAWINGS, IGNORES, MODEL, SOURCES, Project, ProjectError

FOLDER_LIMIT = 500
# not part of a shared house: caches, derived images, agent config (it names programs to run), git hooks (they run)
LEFT_OUT = [*IGNORES, *PROJECT_IGNORES, ".git/hooks/"]
STORED = extract.SOURCE_EXT | {".zip", ".glb"}  # compressed already
GIT_CONFIG = f"[core]\n\trepositoryformatversion = 0\n\tfilemode = {'false' if os.name == 'nt' else 'true'}\n\tbare = false\n\tlogallrefupdates = true\n"


def is_house(path: Path) -> bool:
    return (path / MODEL).is_file() and (path / ".git").exists()


def _left_out(rel: str) -> bool:
    """rel is a project-relative path; a folder is written with a slash at its end."""
    return any(rel.startswith(p) if p.endswith("/") else rel == p for p in LEFT_OUT)


def _zip_house(names: list[str]) -> str | None:
    """Where the house sits in a zip: "" (house.json at the top), "Top/" (inside the one top folder), None (no house)."""
    names = [n.replace("\\", "/") for n in names]
    if MODEL in names:
        return ""
    tops = {n.split("/", 1)[0] for n in names if n.strip("/")}
    if len(tops) == 1 and f"{next(iter(tops))}/{MODEL}" in names:
        return f"{next(iter(tops))}/"
    return None


def _one(path: Path) -> dict:
    out = {"path": str(path)}

    def no(why: str) -> dict:
        return {**out, "as": "unsupported", "why": why}

    if not path.exists():
        return no("there is no such file or folder")
    if path.is_dir():
        if is_house(path):
            return {**out, "as": "house", "why": "a Torins house folder"}
        if (path / MODEL).is_file():
            return no(f"a folder with a {MODEL} but without its history; drop the {MODEL} itself to make a new house from it")
        files, more = extract.source_files(path, FOLDER_LIMIT)
        if not files:
            return no(f"a folder without plans or photos in it ({extract.SOURCE_KINDS})")
        why = f"a folder with {len(files)} plans and photos" + (f" (only the first {FOLDER_LIMIT} are taken)" if more else "")
        return {**out, "as": "folder", "why": why, "files": [str(f) for f in files], "truncated": more}
    ext = path.suffix.lower()
    if ext == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return no("a JSON file that cannot be read")
        if isinstance(data, dict) and isinstance(data.get("levels"), list):
            return {**out, "as": "model", "why": f"a house model with {len(data['levels'])} levels"}
        return no("a JSON file, but not a house model (it has no levels)")
    if ext == ".zip":
        try:
            with zipfile.ZipFile(path) as z:
                found = _zip_house(z.namelist())
        except (OSError, zipfile.BadZipFile):
            return no("a zip file that cannot be opened")
        if found is None:
            return no(f"a zip file without a house in it (no {MODEL} at its top)")
        return {**out, "as": "archive", "why": "a house packed as a zip file"}
    if ext in extract.SOURCE_EXT:
        kind = extract.guess_kind(path)
        if kind is None:
            return no("an image that cannot be read" + extract._heif_hint(path))
        why = (
            "a PDF, taken as plans" if ext == ".pdf" else "looks like a drawing: paper and ink" if kind == "plan" else "looks like a photo"
        )
        return {**out, "as": kind, "why": why}
    return no(
        f"Torins takes plans and photos ({extract.SOURCE_KINDS}), house folders, a {MODEL} and house zip files, "
        f"not {ext or 'this kind of'} files"
    )


def plan(paths: list[str]) -> list[dict]:
    """What each path is and what would happen with it: {"path", "as", "why"} with "as" one of
    house | model | archive | plan | photo | folder | unsupported. A folder also lists its plans
    and photos in "files" (recursive, at most 500, "truncated" tells if there were more)."""
    return [_one(Path(p).expanduser()) for p in paths]


def export_zip(pj: Project, dest: str | Path) -> Path:
    """Write the house as one zip file (``<Name>.house.zip`` inside dest when dest is a folder):
    the model, the originals, the sources state, drawings and the history (.git); not the caches,
    the derived images (they are made again on import) or the agent config files."""
    dest = Path(dest).expanduser().resolve()
    top = pj.root.name if pj.root.name.endswith(".house") else f"{pj.root.name}.house"
    if dest.is_dir():
        dest = dest / f"{top}.zip"
    part = dest.with_name(dest.name + ".part")
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            for here, dirs, names in os.walk(pj.root):
                rel_dir = Path(here).relative_to(pj.root).as_posix()
                rel_dir = "" if rel_dir == "." else rel_dir + "/"
                dirs[:] = sorted(d for d in dirs if not _left_out(f"{rel_dir}{d}/") and not Path(here, d).is_symlink())
                for n in sorted(names):
                    f = Path(here, n)
                    if _left_out(rel_dir + n) or f.is_symlink() or not f.is_file() or f in (dest, part):
                        continue
                    stored = f.suffix.lower() in STORED or rel_dir.startswith(".git/objects/")
                    z.write(f, f"{top}/{rel_dir}{n}", compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
            # the real materials it uses that are not built in, so it looks the same offline
            for f, arc in _material_files(pj):
                z.write(f, f"{top}/{arc}", compress_type=zipfile.ZIP_STORED)
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)
    return dest


_ASSET = re.compile(r"^assets/materials/(polyhaven|ambientcg)/([A-Za-z0-9_\-]+)/(color\.jpg|normal\.jpg|rough\.jpg|meta\.json)$")


def _material_files(pj: Project) -> list[tuple[Path, str]]:
    from torins_core import assets

    try:
        ids = {m.get("texture") for m in (pj.load().get("materials") or {}).values()} - {None}
    except Exception:
        return []
    starter = assets.starter_dir()
    out = []
    for aid in sorted(ids):
        try:
            d = assets.material_dir(aid)
        except Exception:
            continue
        if not d or (starter and d.is_relative_to(starter)):
            continue
        src, i = assets.parse(aid)
        out += [
            (d / n, f"assets/materials/{src}/{i}/{n}") for n in ("color.jpg", "normal.jpg", "rough.jpg", "meta.json") if (d / n).is_file()
        ]
    # furniture models
    try:
        models = {f.get("asset") for lv in pj.load().get("levels", []) for f in lv.get("furniture", [])} - {None}
    except Exception:
        models = set()
    for aid in sorted(models):
        try:
            d = assets.model_dir(aid)
        except Exception:
            continue
        if not d or (starter and d.is_relative_to(starter)):
            continue
        src, i = assets.parse(aid)
        for f in sorted(d.rglob("*")):
            if f.is_file() and not f.is_symlink():
                out.append((f, f"assets/models/{src}/{i}/{f.relative_to(d).as_posix()}"))
    return out


_MODEL = re.compile(r"^assets/models/(polyhaven)/([A-Za-z0-9_\-]+)/((?:[A-Za-z0-9_\-]+/)*[A-Za-z0-9_\-]+\.(?:gltf|bin|jpg|jpeg|png|json))$")


def _install_materials(z: zipfile.ZipFile, items: list[tuple[zipfile.ZipInfo, str]]) -> None:
    """Materials and models that came in a shared house go to the shared cache (never over one
    already there)."""
    from torins_core import assets

    models: dict[tuple[str, str], list] = {}
    for info, rel in items:
        m = _MODEL.match(rel)
        if m and info.file_size < 128 * 2**20:
            models.setdefault((m[1], m[2]), []).append((info, m[3]))
    for (src, i), files in models.items():
        d = assets.cache_dir() / "models" / src / i
        names = {n for _, n in files}
        if not {"model.gltf", "meta.json"} <= names or (d / "meta.json").exists() or len(files) > 200:
            continue
        tmp = d.with_name(f".{i}.part")
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            for info, n in files:
                f = (tmp / n).resolve()
                if not f.is_relative_to(tmp.resolve()):
                    raise ValueError(n)
                f.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as a, open(f, "wb") as b:
                    shutil.copyfileobj(a, b)
            json.loads((tmp / "meta.json").read_text(encoding="utf-8"))
            tmp.rename(d)
        except (OSError, ValueError):
            shutil.rmtree(tmp, ignore_errors=True)

    groups: dict[tuple[str, str], list] = {}
    for info, rel in items:
        m = _ASSET.match(rel)
        if m and info.file_size < 64 * 2**20:
            groups.setdefault((m[1], m[2]), []).append((info, m[3]))
    for (src, i), files in groups.items():
        d = assets.cache_dir() / "materials" / src / i
        if {n for _, n in files} != {"color.jpg", "normal.jpg", "rough.jpg", "meta.json"} or (d / "meta.json").exists():
            continue
        tmp = d.with_name(f".{i}.part")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        for info, n in files:
            with z.open(info) as a, open(tmp / n, "wb") as b:
                shutil.copyfileobj(a, b)
        try:
            json.loads((tmp / "meta.json").read_text(encoding="utf-8"))
            tmp.rename(d)
        except (OSError, ValueError):
            shutil.rmtree(tmp, ignore_errors=True)


def _free_root(dest_dir: Path, name: str) -> Path:
    root, n = dest_dir / f"{name}.house", 1
    while root.exists():
        n += 1
        root = dest_dir / f"{name} ({n}).house"
    return root


def import_zip(zip_path: str | Path, dest_dir: str | Path) -> Path:
    """Unpack a house zip into ``<dest_dir>/<Name>.house`` (" (2)" ... when that exists) and return
    the house folder. Nothing is written when the zip holds no house or a path in it points outside
    the folder. Agent config files and git hooks in the zip are not unpacked (they could run
    programs); derived images come back with extract.refresh_derived."""
    zip_path, dest_dir = Path(zip_path).expanduser(), Path(dest_dir).expanduser().resolve()
    try:
        z = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as e:
        raise ProjectError(f"{zip_path.name} is not a zip file that can be opened") from e
    with z:
        prefix = _zip_house(z.namelist())
        if prefix is None:
            raise ProjectError(f"{zip_path.name} has no house in it (no {MODEL} at its top)")
        members, shared = [], []
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            parts = PurePosixPath(name).parts
            if name.startswith("/") or ".." in parts or any(":" in p for p in parts[:1]):
                raise ProjectError(f"{zip_path.name} is not safe to unpack: {info.filename!r} points outside the house folder")
            rel = name[len(prefix) :] if name.startswith(prefix) else None
            if rel and rel.startswith("assets/"):
                shared.append((info, rel))  # into the material cache, not the house
            elif rel and not info.is_dir() and not _left_out(rel) and rel != ".git/config":
                members.append((info, rel))
        if sum(info.file_size for info, _ in members) > shutil.disk_usage(dest_dir).free:
            raise ProjectError(f"not enough room on the disk to unpack {zip_path.name}")
        name = (prefix.strip("/") or zip_path.name.removesuffix(".zip")).removesuffix(".house") or "House"
        tmp = Path(tempfile.mkdtemp(prefix=".importing-", dir=dest_dir))
        try:
            for info, rel in members:
                f = (tmp / rel).resolve()
                if not f.is_relative_to(tmp):
                    raise ProjectError(f"{zip_path.name} is not safe to unpack: {info.filename!r} points outside the house folder")
                f.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(f, "wb") as out:
                    shutil.copyfileobj(src, out)
            if (tmp / ".git").is_dir():
                (tmp / ".git" / "config").write_text(GIT_CONFIG, encoding="utf-8")
            else:
                _start_history(tmp, name)
            Project(tmp)
            _install_materials(z, shared)
            root = _free_root(dest_dir, name)
            tmp.rename(root)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
    return root


def _start_history(root: Path, name: str) -> None:
    """A house that was zipped without its .git: make it a project with what it holds as the first state."""
    model_file = root / MODEL
    try:
        model = json.loads(model_file.read_text(encoding="utf-8"))
        meta = json.loads((root / "project.json").read_text(encoding="utf-8")) if (root / "project.json").exists() else {}
    except (OSError, ValueError) as e:
        raise ProjectError(f"the {MODEL} in the zip cannot be read") from e
    model_file.unlink()
    pj = Project.create(root, model, name=meta.get("name") or name)
    originals = [f.relative_to(root).as_posix() for f in extract.source_files(root / "sources", 100_000)[0]]
    pj.commit_files("Import", [SOURCES, DRAWINGS, *originals], baseline=True)
