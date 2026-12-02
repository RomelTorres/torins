"""Real materials and skies: scanned PBR textures and HDRIs from Poly Haven and ambientCG (CC0).

An asset id is ``<source>:<id>`` (``polyhaven:red_brick_03``, ``ambientcg:Bricks059``). A house's
material names the id; the files live outside the house:

- the **starter set**, built into the app (``TORINS_STARTER``; in a checkout
  ``apps/desktop/resources/assets``, filled by ``scripts/fetch_starter.py``), read-only;
- the **cache**, shared by all houses (``TORINS_ASSETS``; default the user's cache folder), where
  anything else is downloaded on first use.

Each material is a folder ``materials/<source>/<id>/`` with ``color.jpg``, ``normal.jpg`` (OpenGL
convention), ``rough.jpg`` and ``meta.json`` (name, real size in metres, source page, licence,
authors). A sky is ``hdri/<source>/<id>.hdr`` with ``<id>.json``. 1K by default.

Poly Haven asks that the API is called with the application's own User-Agent and that users can
see where the assets come from (meta.json keeps the source page; the app credits it).
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from torins_core import __version__
from torins_core.tools import ToolError

UA = f"Torins/{__version__}"  # the app, nothing about the user
SOURCES = ("polyhaven", "ambientcg")
MAPS = ("color", "normal", "rough")

# The starter set: what a typical house needs, offline. kind: wall | brick | roof | floor | tile |
# wood | fabric | stone | ground. Chosen 2026-11-30 from Poly Haven (all CC0).
STARTER: dict[str, str] = {
    "polyhaven:white_plaster_02": "wall",
    "polyhaven:beige_wall_001": "wall",
    "polyhaven:grey_plaster": "wall",
    "polyhaven:concrete_wall_008": "wall",
    "polyhaven:red_brick_03": "brick",
    "polyhaven:brick_wall_02": "brick",
    "polyhaven:yellow_brick": "brick",
    "polyhaven:brown_brick_02": "brick",
    "polyhaven:clay_roof_tiles": "roof",
    "polyhaven:roof_tiles": "roof",
    "polyhaven:grey_roof_tiles": "roof",
    "polyhaven:roof_slates_02": "roof",
    "polyhaven:laminate_floor": "floor",
    "polyhaven:wood_floor": "floor",
    "polyhaven:herringbone_parquet": "floor",
    "polyhaven:rectangular_parquet": "floor",
    "polyhaven:floor_tiles_06": "tile",
    "polyhaven:floor_tiles_08": "tile",
    "polyhaven:long_white_tiles": "tile",
    "polyhaven:marble_01": "tile",
    "polyhaven:oak_veneer_01": "wood",
    "polyhaven:natural_walnut_veneer": "wood",
    "polyhaven:rough_linen": "fabric",
    "polyhaven:fabric_pattern_07": "fabric",
    "polyhaven:brown_leather": "fabric",
    "polyhaven:gravel_concrete": "stone",
    "polyhaven:grass_ground": "ground",
}
STARTER_SKIES: dict[str, str] = {
    "polyhaven:kloofendal_overcast_puresky": "overcast",
    "polyhaven:kloofendal_48d_partly_cloudy_puresky": "sunny",
    "polyhaven:qwantani_sunset_puresky": "evening",
}
DEFAULT_SKY = "polyhaven:kloofendal_48d_partly_cloudy_puresky"
# A paint is a colour over this, so painted walls are not flat plastic (its normal and roughness).
PAINT_BASE = "polyhaven:white_plaster_02"


# ------------------------------------------------------------------------------ where things are


def starter_dir() -> Path | None:
    env = os.environ.get("TORINS_STARTER")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for p in here.parents:
        cand = p / "apps" / "desktop" / "resources" / "assets"
        if cand.is_dir():
            return cand
    return None


def cache_dir() -> Path:
    env = os.environ.get("TORINS_ASSETS")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "torins" / "assets"


def parse(asset_id: str) -> tuple[str, str]:
    m = re.fullmatch(r"(polyhaven|ambientcg):([A-Za-z0-9_\-]+)", asset_id.strip())
    if not m:
        raise ToolError(f"{asset_id!r} is not an asset id like polyhaven:red_brick_03 or ambientcg:Bricks059")
    return m[1], m[2]


def _roots() -> list[Path]:
    return [p for p in (starter_dir(), cache_dir()) if p]


def material_dir(asset_id: str) -> Path | None:
    """The folder of a material that is here (starter set or cache), else None."""
    src, aid = parse(asset_id)
    for root in _roots():
        d = root / "materials" / src / aid
        if (d / "meta.json").exists() and all((d / f"{k}.jpg").exists() for k in MAPS):
            return d
    return None


def sky_file(asset_id: str) -> Path | None:
    src, aid = parse(asset_id)
    for root in _roots():
        f = root / "hdri" / src / f"{aid}.hdr"
        if f.exists():
            return f
    return None


def meta(asset_id: str) -> dict | None:
    d = material_dir(asset_id)
    return json.loads((d / "meta.json").read_text(encoding="utf-8")) if d else None


_avg_cache: dict[str, str] = {}


def average_color(d: Path) -> str:
    """The colour map's average as #rrggbb (sRGB): what match_color scales the texture to."""
    key = str(d)
    if key not in _avg_cache:
        import cv2

        img = cv2.imread(str(d / "color.jpg"))
        b, g, r = img.reshape(-1, 3).mean(axis=0) if img is not None else (128, 128, 128)
        _avg_cache[key] = f"#{int(round(r)):02x}{int(round(g)):02x}{int(round(b)):02x}"
    return _avg_cache[key]


def _gpu_dir(d: Path) -> Path:
    """Where a material's KTX2 copies are: next to its maps, or for the built-in set (whose folder
    may be read-only) under the cache's gpu/ folder at the same path."""
    st = starter_dir()
    if st:
        try:
            return cache_dir() / "gpu" / d.resolve().relative_to(st.resolve())
        except ValueError:
            pass
    return d


def _gpu_maps(d: Path) -> dict | None:
    """The KTX2 copies of a material's maps (the desktop app makes them after the material's first
    use; Blender reads the JPGs)."""
    out = {}
    g = _gpu_dir(d)
    for k in MAPS:
        jpg, ktx = d / f"{k}.jpg", g / f"{k}.ktx2"
        if not ktx.is_file() or (jpg.is_file() and ktx.stat().st_mtime < jpg.stat().st_mtime):
            return None
        out[k] = str(ktx)
    return out


def local(asset_id: str) -> dict | None:
    """What the viewer and Blender need: the map files, the real size and the average colour."""
    d = material_dir(asset_id)
    if not d:
        return None
    m = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    return {
        "id": asset_id,
        "dir": str(d),
        "files": {k: str(d / f"{k}.jpg") for k in MAPS},
        # the same maps GPU-compressed (KTX2, Basis), for the viewer: when all are there and newer
        **({"gpu": gpu} if (gpu := _gpu_maps(d)) else {}),
        "size_m": m.get("size_m", [1.0, 1.0]),
        "avg": m.get("avg") or average_color(d),
        "name": m.get("name"),
        "credit": credit(m),
    }


def credit(m: dict) -> str:
    who = ", ".join(m.get("authors") or [])
    site = {"polyhaven": "Poly Haven", "ambientcg": "ambientCG"}.get(m.get("source", ""), m.get("source", ""))
    return f"{m.get('name', '')} by {who}, {site} (CC0)" if who else f"{m.get('name', '')}, {site} (CC0)"


# ------------------------------------------------------------------------------ downloading


def _get(url: str, timeout: float = 60) -> bytes:
    if os.environ.get("TORINS_OFFLINE"):
        raise OSError("downloads are off (TORINS_OFFLINE)")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (fixed https hosts)
        return r.read()


def _get_json(url: str) -> dict | list:
    return json.loads(_get(url, 30))


def _write_atomic(dest: Path, files: dict[str, bytes], meta_: dict) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=dest.parent, prefix=f".{dest.name}-"))
    try:
        for name, data in files.items():
            (tmp / name).write_bytes(data)
        (tmp / "meta.json").write_text(json.dumps(meta_, indent=1), encoding="utf-8")
        if dest.exists():
            shutil.rmtree(dest)
        tmp.rename(dest)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


def fetch(asset_id: str, res: str = "1k", root: Path | None = None) -> Path:
    """Download a material into the cache (or root). Returns its folder."""
    src, aid = parse(asset_id)
    dest = (root or cache_dir()) / "materials" / src / aid
    if src == "polyhaven":
        info = _get_json(f"https://api.polyhaven.com/info/{aid}")
        if not isinstance(info, dict) or info.get("type") != 1:
            raise ToolError(f"{asset_id} is not a Poly Haven texture")
        files = _get_json(f"https://api.polyhaven.com/files/{aid}")
        pick = {"color": "Diffuse", "normal": "nor_gl", "rough": "Rough"}
        data = {}
        if "Diffuse" not in files:  # colour variants (col_1, col_2 ...): the first one
            pick["color"] = next((k for k in sorted(files) if re.fullmatch(r"col_?\d+", k)), "Diffuse")
        for k, key in pick.items():
            try:
                url = files[key][res]["jpg"]["url"]
            except KeyError as e:
                raise ToolError(f"{asset_id} has no {key} map at {res}") from e
            data[f"{k}.jpg"] = _get(url)
        dims = info.get("dimensions") or [1000, 1000]
        m = {
            "id": asset_id,
            "source": "polyhaven",
            "name": info.get("name") or aid,
            "size_m": [round(dims[0] / 1000, 3), round(dims[1] / 1000, 3)],
            "url": f"https://polyhaven.com/a/{aid}",
            "license": "CC0",
            "authors": sorted(info.get("authors") or {}),
            "categories": info.get("categories", []),
            "tags": info.get("tags", []),
            "res": res,
            "fetched": int(time.time()),
        }
    else:
        z = zipfile.ZipFile(io.BytesIO(_get(f"https://ambientcg.com/get?file={aid}_{res.upper()}-JPG.zip", 120)))
        names = z.namelist()

        def one(suffix: str) -> bytes:
            hit = next((n for n in names if n.endswith(f"_{suffix}.jpg")), None)
            if not hit:
                raise ToolError(f"{asset_id} has no {suffix} map")
            return z.read(hit)

        data = {"color.jpg": one("Color"), "normal.jpg": one("NormalGL"), "rough.jpg": one("Roughness")}
        info = _ambientcg_info(aid)
        m = {
            "id": asset_id,
            "source": "ambientcg",
            "name": info.get("displayName") or aid,
            # ambientCG does not publish a real size; most of its surfaces are about 2 m across
            "size_m": [2.0, 2.0],
            "size_guessed": True,
            "url": f"https://ambientcg.com/view?id={aid}",
            "license": "CC0",
            "authors": [],
            "categories": [info.get("displayCategory", "")],
            "tags": info.get("tags", []),
            "res": res,
            "fetched": int(time.time()),
        }
    _write_atomic(dest, data, m)
    return dest


def fetch_sky(asset_id: str, res: str = "1k", root: Path | None = None) -> Path:
    src, aid = parse(asset_id)
    if src != "polyhaven":
        raise ToolError("skies come from Poly Haven")
    info = _get_json(f"https://api.polyhaven.com/info/{aid}")
    if not isinstance(info, dict) or info.get("type") != 0:
        raise ToolError(f"{asset_id} is not a Poly Haven HDRI")
    files = _get_json(f"https://api.polyhaven.com/files/{aid}")
    data = _get(files["hdri"][res]["hdr"]["url"], 120)
    d = (root or cache_dir()) / "hdri" / src
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{aid}.hdr").write_bytes(data)
    (d / f"{aid}.json").write_text(
        json.dumps(
            {
                "id": asset_id,
                "source": src,
                "name": info.get("name"),
                "url": f"https://polyhaven.com/a/{aid}",
                "license": "CC0",
                "authors": sorted(info.get("authors") or {}),
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    return d / f"{aid}.hdr"


def ensure(asset_id: str) -> Path:
    return material_dir(asset_id) or fetch(asset_id)


def ensure_sky(asset_id: str) -> Path:
    return sky_file(asset_id) or fetch_sky(asset_id)


# ------------------------------------------------------------------------------ searching

_CATALOG_TTL = 7 * 24 * 3600


def _catalog(src: str, t: str = "textures") -> dict:
    """Poly Haven's list of textures (or models), cached for a week (one request)."""
    f = cache_dir() / (f"catalog-{src}.json" if t == "textures" else f"catalog-{src}-{t}.json")
    if f.exists() and time.time() - f.stat().st_mtime < _CATALOG_TTL:
        return json.loads(f.read_text(encoding="utf-8"))
    data = _get_json(f"https://api.polyhaven.com/assets?t={t}")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data), encoding="utf-8")
    return data


def _ambientcg_info(aid: str) -> dict:
    try:
        r = _get_json(f"https://ambientcg.com/api/v2/full_json?id={urllib.parse.quote(aid)}&include=tagData,displayData")
        return (r.get("foundAssets") or [{}])[0]
    except Exception:
        return {}


def _words(s: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", s.lower()) if w}


def _score(q: set[str], name: str, tags: list[str]) -> float:
    hay = _words(name) | {w for t in tags for w in _words(t)}
    hits = sum(1 for w in q if w in hay or any(h.startswith(w) for h in hay))
    return hits / max(len(q), 1)


def search(query: str, kind: str = "", limit: int = 10, online: bool = True, keep_score: bool = False) -> list[dict]:
    """Materials matching the words: the starter set first, then what is cached, then Poly Haven and
    ambientCG online. Each: id, name, kind, size_m, here (no download needed), credit."""
    q = _words(query) | ({kind} if kind else set())
    seen: dict[str, dict] = {}

    def add(aid: str, name: str, tags: list[str], size, here: bool, source_rank: int, k: str = "") -> None:
        s = _score(q, f"{aid} {name}", tags)
        if s <= 0 or aid in seen:
            return
        seen[aid] = {
            "id": aid,
            "name": name,
            "kind": k,
            "size_m": size,
            "here": here,
            "score": s + (0.3 if here else 0) - 0.01 * source_rank,
            "words": s,  # how well the words match, without the built-in bonus
        }

    for aid, k in STARTER.items():
        m = meta(aid)
        add(
            aid,
            (m or {}).get("name") or aid.split(":")[1].replace("_", " "),
            [k, *(m or {}).get("tags", []), *(m or {}).get("categories", [])],
            (m or {}).get("size_m"),
            m is not None,
            0,
            k,
        )
    for root in _roots():
        for d in (root / "materials").glob("*/*/meta.json"):
            m = json.loads(d.read_text(encoding="utf-8"))
            add(m["id"], m.get("name", ""), m.get("tags", []) + m.get("categories", []), m.get("size_m"), True, 1)
    if online:  # always: a built-in material that merely matches the words is not always the best
        try:
            for aid, info in _catalog("polyhaven").items():
                dims = info.get("dimensions") or [1000, 1000]
                add(
                    f"polyhaven:{aid}",
                    info.get("name", aid),
                    info.get("tags", []) + info.get("categories", []),
                    [round(dims[0] / 1000, 3), round(dims[1] / 1000, 3)],
                    False,
                    2,
                )
        except Exception:
            pass
        try:
            r = _get_json(
                f"https://ambientcg.com/api/v2/full_json?type=Material&limit=30&q={urllib.parse.quote(query)}&include=tagData,displayData"
            )
            for a in r.get("foundAssets", []):
                add(
                    f"ambientcg:{a['assetId']}",
                    a.get("displayName", a["assetId"]),
                    a.get("tags", []) + [a.get("displayCategory", "")],
                    [2.0, 2.0],
                    False,
                    3,
                )
        except Exception:
            pass
    out = sorted(seen.values(), key=lambda x: -x["score"])[:limit]
    if not keep_score:
        for x in out:
            x.pop("score")
            x.pop("words")
    return out


def thumbnail(asset_id: str, size: int = 256) -> bytes | None:
    """A small picture of the material or model: from the local files, else the source's thumbnail."""
    md = model_dir(asset_id)
    if md and (md / "thumb.png").exists():
        return (md / "thumb.png").read_bytes()
    d = material_dir(asset_id)
    if d:
        import cv2

        img = cv2.imread(str(d / "color.jpg"))
        if img is not None:
            img = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
            return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()
    src, aid = parse(asset_id)
    f = cache_dir() / "thumbs" / src / f"{aid}-{size}"  # kept: matching and search sheets reuse them
    if f.exists():
        return f.read_bytes()
    try:
        if src == "polyhaven":
            data = _get(f"https://cdn.polyhaven.com/asset_img/thumbs/{aid}.png?width={size}&height={size}", 20)
        else:  # a rendered ball (similar.prepare takes its middle)
            data = _get(f"https://acg-media.struffelproductions.com/file/ambientCG-Web/media/thumbnail/256-JPG-242424/{aid}.jpg", 20)
    except Exception:
        return None
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)
    return data


# ------------------------------------------------------------------------------ furniture models
# Poly Haven models (CC0) as glTF with their textures: models/polyhaven/<id>/model.gltf + the files
# it refers to (at the same relative paths) + meta.json (real size w, d, h in metres) + thumb.png.

_REL = re.compile(r"^[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*\.(bin|jpg|jpeg|png|gltf)$")


def gltf_size(gl: dict) -> list[float] | None:
    """The model's real size [w, d, h] in metres from its geometry: the bounds of every mesh's
    positions through the node transforms (glTF is y up, front +z: w = x, d = z, h = y)."""
    import numpy as np

    def trs(n: dict):
        if "matrix" in n:
            return np.array(n["matrix"], float).reshape(4, 4).T
        t = np.eye(4)
        x, y, z, w = n.get("rotation", [0, 0, 0, 1])
        r = np.array(
            [
                [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
            ]
        )
        t[:3, :3] = r * np.array(n.get("scale", [1, 1, 1]))
        t[:3, 3] = n.get("translation", [0, 0, 0])
        return t

    nodes, meshes, acc = gl.get("nodes", []), gl.get("meshes", []), gl.get("accessors", [])
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)

    def walk(i: int, parent, depth: int = 0) -> None:
        nonlocal lo, hi
        if depth > 64:
            return
        n = nodes[i]
        m = parent @ trs(n)
        if "mesh" in n:
            for prim in meshes[n["mesh"]].get("primitives", []):
                a = acc[prim["attributes"]["POSITION"]]
                if "min" in a and "max" in a:
                    mn, mx = a["min"], a["max"]
                    corners = np.array([[x, y, z, 1] for x in (mn[0], mx[0]) for y in (mn[1], mx[1]) for z in (mn[2], mx[2])])
                    w = (m @ corners.T).T[:, :3]
                    lo, hi = np.minimum(lo, w.min(0)), np.maximum(hi, w.max(0))
        for c in n.get("children", []):
            walk(c, m, depth + 1)

    try:
        scene = gl.get("scenes", [{}])[gl.get("scene", 0)]
        for i in scene.get("nodes", []):
            walk(i, np.eye(4))
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    if not np.isfinite(lo).all():
        return None
    dx, dy, dz = hi - lo
    return [round(float(dx), 3), round(float(dz), 3), round(float(dy), 3)]


def model_dir(asset_id: str) -> Path | None:
    src, aid = parse(asset_id)
    for root in _roots():
        d = root / "models" / src / aid
        if (d / "meta.json").exists() and (d / "model.gltf").exists():
            return d
    return None


def model_local(asset_id: str) -> dict | None:
    """What the viewer needs to load a model: the glTF, the files it refers to, its real size."""
    d = model_dir(asset_id)
    if not d:
        return None
    m = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    return {
        "id": asset_id,
        "dir": str(d),
        "gltf": str(d / "model.gltf"),
        "files": {rel: str(d / rel) for rel in m.get("files", [])},
        "size_m": m.get("size_m"),
        "name": m.get("name"),
        "credit": credit(m),
    }


def fetch_model(asset_id: str, res: str = "1k", root: Path | None = None) -> Path:
    src, aid = parse(asset_id)
    if src != "polyhaven":
        raise ToolError("furniture models come from Poly Haven (polyhaven:<id>)")
    info = _get_json(f"https://api.polyhaven.com/info/{aid}")
    if not isinstance(info, dict) or info.get("type") != 2:
        raise ToolError(f"{asset_id} is not a Poly Haven model")
    files = _get_json(f"https://api.polyhaven.com/files/{aid}")
    try:
        g = files["gltf"][res]["gltf"]
    except KeyError as e:
        raise ToolError(f"{asset_id} has no glTF at {res}") from e
    data = {"model.gltf": _get(g["url"], 120)}
    gl = json.loads(data["model.gltf"])
    used = {b.get("uri") for b in gl.get("buffers", [])} | {i.get("uri") for i in gl.get("images", [])}
    for rel, f in (g.get("include") or {}).items():
        if not _REL.match(rel) or ".." in rel.split("/"):
            raise ToolError(f"{asset_id} refers to a file that is not safe: {rel!r}")
        if rel in used:
            data[rel] = _get(f["url"], 120)
    try:
        data["thumb.png"] = _get(f"https://cdn.polyhaven.com/asset_img/thumbs/{aid}.png?width=256&height=256", 20)
    except Exception:
        pass
    m = {
        "id": asset_id,
        "source": "polyhaven",
        "name": info.get("name") or aid,
        "size_m": gltf_size(gl),  # measured: the published dimensions are in mixed axis orders
        "files": sorted(k for k in data if k not in ("model.gltf", "thumb.png")),
        "url": f"https://polyhaven.com/a/{aid}",
        "license": "CC0",
        "authors": sorted(info.get("authors") or {}),
        "categories": info.get("categories", []),
        "tags": info.get("tags", []),
        "res": res,
        "fetched": int(time.time()),
    }
    dest = (root or cache_dir()) / "models" / src / aid
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=dest.parent, prefix=f".{aid}-"))
    try:
        for rel, b in data.items():
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp / rel).write_bytes(b)
        (tmp / "meta.json").write_text(json.dumps(m, indent=1), encoding="utf-8")
        if dest.exists():
            shutil.rmtree(dest)
        tmp.rename(dest)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    return dest


def ensure_model(asset_id: str) -> Path:
    return model_dir(asset_id) or fetch_model(asset_id)


def search_models(query: str, limit: int = 8, online: bool = True) -> list[dict]:
    """Furniture and other models matching the words: downloaded ones first, then Poly Haven."""
    q = _words(query)
    seen: dict[str, dict] = {}

    def add(aid: str, name: str, tags: list[str], size, here: bool, rank: int) -> None:
        s = _score(q, f"{aid} {name}", tags)
        if s > 0 and aid not in seen:
            seen[aid] = {"id": aid, "name": name, "size_m": size, "here": here, "score": s + (0.3 if here else 0) - 0.01 * rank}

    for root in _roots():
        for f in (root / "models").glob("*/*/meta.json"):
            m = json.loads(f.read_text(encoding="utf-8"))
            add(m["id"], m.get("name", ""), m.get("tags", []) + m.get("categories", []), m.get("size_m"), True, 0)
    if online:
        try:
            for aid, info in _catalog("polyhaven", "models").items():
                dims = info.get("dimensions") or []
                size = [round(v / 1000, 3) for v in dims[:3]] if len(dims) >= 3 else None
                add(f"polyhaven:{aid}", info.get("name", aid), info.get("tags", []) + info.get("categories", []), size, False, 1)
        except Exception:
            pass
    out = sorted(seen.values(), key=lambda x: -x["score"])[:limit]
    for x in out:
        x.pop("score")
    return out
