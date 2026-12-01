"""Agent tools for real materials: find a scanned material, then use it in the house."""

from __future__ import annotations

import re

import numpy as np

from torins_core import assets
from torins_core.edit import _save, pretty
from torins_core.project import Project
from torins_core.tools import ToolError, ToolResult


def search_materials(pj: Project, query: str, kind: str = "", limit: int = 8) -> ToolResult:
    """Find real (photo-scanned, CC0) materials by words: "oak floor", "red brick", "grey roof
    tiles", "white plaster", "terrazzo". kind narrows it: wall | brick | roof | floor | tile | wood
    | fabric | stone | ground. The built-in ones come first (no download); the rest come from Poly
    Haven and ambientCG. Returns ids with their real size and a numbered picture of each; give the
    chosen id to use_material."""
    limit = max(1, min(int(limit), 12))
    hits = assets.search(query, kind, limit)
    if not hits:
        return ToolResult(f"no material matches {query!r}; try other words (brick, plaster, oak, tiles ...)")
    lines = []
    for i, h in enumerate(hits, 1):
        size = h.get("size_m")
        sz = f"{size[0]:g} x {size[1]:g} m" if size else "size unknown"
        lines.append(f"{i}. {h['id']}: {h['name']} ({sz}{', built in' if h['here'] else ', downloads on use'})")
    view = _sheet(pj, "materials", [h["id"] for h in hits])
    return ToolResult("\n".join(lines) + "\nPictures in the same order. Credit: Poly Haven / ambientCG (CC0).", images=[view])


def _sheet(pj: Project, name: str, ids: list[str]):
    """One numbered picture of the hits (in order), for the agent to look at."""
    import cv2  # only when an agent searches: OpenCV costs the core ~13 ms at startup

    thumbs = []
    for aid in ids:
        data = assets.thumbnail(aid, 192)
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
        thumbs.append(cv2.resize(img, (192, 192)) if img is not None else np.full((192, 192, 3), 200, np.uint8))
    cols = min(4, len(thumbs))
    rows = (len(thumbs) + cols - 1) // cols
    sheet = np.full((rows * 212, cols * 200, 3), 255, np.uint8)
    for i, t in enumerate(thumbs):
        y, x = (i // cols) * 212, (i % cols) * 200
        sheet[y + 16 : y + 208, x + 4 : x + 196] = t
        cv2.putText(sheet, str(i + 1), (x + 6, y + 13), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1)
    from torins_core.extract import Sources

    return Sources(pj).view(name, sheet, jpeg=True)


def use_material(
    pj: Project,
    texture: str,
    material_id: str = "",
    name: str = "",
    tint: str = "#ffffff",
    scale_m: float | None = None,
    roughness: float | None = None,
    match_color: str = "",
) -> ToolResult:
    """Add a real material to the house (or change one): texture is an id from search_materials
    (polyhaven:<id> or ambientcg:<id>). material_id names it in the house (default from the
    texture; an existing id, e.g. floor_oak, is changed in place, so everything using it changes);
    tint multiplies its colour (#ffffff = as scanned); scale_m overrides its real size (metres per
    repeat); roughness only for its flat fallback colour. match_color "#rrggbb" keeps the scanned
    surface but scales it to that average colour (a white render, a green lawn, plaster in a paint
    colour); empty = the scan's own colours. Then paint_room / set_wall_finish /
    update_element(material=...) apply it."""
    src, aid = assets.parse(texture)
    try:
        d = assets.ensure(texture)
    except ToolError:
        raise
    except Exception as e:  # offline, or the source is down
        raise ToolError(f"could not get {texture}: {e}. The built-in materials work offline (search_materials shows them first).") from e
    import cv2

    meta = assets.meta(texture) or {}
    mid = material_id.strip() or f"{src}_{aid}".lower()
    img = cv2.imread(str(d / "color.jpg"))
    avg = img.reshape(-1, 3).mean(axis=0) if img is not None else np.array([200, 200, 200])
    t = tint.lstrip("#")
    tint_rgb = np.array([int(t[i : i + 2], 16) for i in (4, 2, 0)]) / 255 if len(t) == 6 else np.ones(3)
    flat = "#" + "".join(f"{int(round(c)):02x}" for c in (avg * tint_rgb)[::-1])  # BGR -> RGB
    mc = match_color.strip().lower()
    if mc and not re.fullmatch(r"#[0-9a-f]{6}", mc):
        raise ToolError('match_color is a colour like "#f2efe8"')
    m = pj.load()
    mats = m.setdefault("materials", {})
    existed = mid in mats
    spec = dict(mats.get(mid, {}))
    spec.update(
        {
            "name": name or meta.get("name") or pretty(mid),
            "base_color": mc or flat,
            "texture": texture,
            "match_color": bool(mc),
            "tint": "#" + t.lower() if len(t) == 6 else "#ffffff",
        }
    )
    spec.setdefault("roughness", 0.6)
    if roughness is not None:
        spec["roughness"] = float(roughness)
    if scale_m:
        spec["texture_scale_m"] = float(scale_m)
    else:
        spec.pop("texture_scale_m", None)
    mats[mid] = spec
    _save(
        pj,
        m,
        f"{'Changed' if existed else 'New'} material: {spec['name']}",
        f"{'update' if existed else 'add'} material {mid} texture {texture}",
    )
    size = meta.get("size_m") or [1, 1]
    return ToolResult(f"{mid}: {spec['name']} ({texture}, {scale_m or size[0]:g} m per repeat). Credit: {assets.credit(meta)}")


def search_furniture(pj: Project, query: str, limit: int = 8) -> ToolResult:
    """Find real 3D furniture models (photo-scanned or modelled, CC0, from Poly Haven) by words:
    "armchair", "wooden table", "sofa", "bed", "bookshelf", "lamp", "plant". Returns ids with their
    real size (w x d x h m) and a numbered picture of each; give the chosen id to use_model."""
    hits = assets.search_models(query, max(1, min(int(limit), 12)))
    if not hits:
        return ToolResult(f"no model matches {query!r}; try other words (chair, table, sofa, shelf, plant ...)")
    lines = []
    for i, h in enumerate(hits, 1):
        sz = " x ".join(f"{v:g}" for v in h["size_m"]) + " m" if h.get("size_m") else "size unknown"
        lines.append(f"{i}. {h['id']}: {h['name']} ({sz}{', here' if h['here'] else ', downloads on use'})")
    view = _sheet(pj, "furniture", [h["id"] for h in hits])
    return ToolResult("\n".join(lines) + "\nPictures in the same order. Credit: Poly Haven (CC0).", images=[view])


def use_model(pj: Project, furniture_id: str, model: str, real_size: bool = True) -> ToolResult:
    """Show a piece of furniture (from add_furniture) as a real 3D model: model is an id from
    search_furniture. real_size=True sets the furniture's size to the model's real size (its place
    and turn stay); False squeezes the model into the furniture's current size. model="" goes back
    to the plain shape."""
    m = pj.load()
    item = next((f for lv in m.get("levels", []) for f in lv.get("furniture", []) if f.get("id") == furniture_id), None)
    if item is None:
        raise ToolError(f"[unknown_furniture] no furniture {furniture_id!r}; get_model lists them")
    if not model:
        item["asset"] = None
        _save(pj, m, f"Plain shape for {item.get('description') or furniture_id}", f"update furniture {furniture_id} asset none")
        return ToolResult(f"{furniture_id}: plain shape again")
    assets.parse(model)
    try:
        assets.ensure_model(model)
    except ToolError:
        raise
    except Exception as e:
        raise ToolError(f"could not get {model}: {e}") from e
    info = assets.model_local(model) or {}
    item["asset"] = model
    size = info.get("size_m")
    if real_size and size and len(size) == 3 and all(v > 0 for v in size):
        item["size"] = [float(v) for v in size]
    _save(
        pj,
        m,
        f"{info.get('name') or model} for {item.get('description') or furniture_id}",
        f"update furniture {furniture_id} asset {model}",
    )
    sz = " x ".join(f"{v:g}" for v in item["size"])
    return ToolResult(f"{furniture_id}: {info.get('name') or model}, {sz} m. Credit: {info.get('credit', 'Poly Haven (CC0)')}")


MATERIAL_TOOLS = {f.__name__: f for f in (search_materials, use_material, search_furniture, use_model)}
