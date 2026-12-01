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


def match_material(pj: Project, photo: str, crop: list[float], query: str, kind: str = "", limit: int = 6) -> ToolResult:
    """Find the real materials that look most like a surface in a photo: crop [x0, y0, x1, y1] (photo
    pixels, as view_photo shows them) is a patch of only that surface (brick, render, roof tiles,
    paving; no window, sky or shadow edge in it), query says what it is ("brick", "white render",
    "grey concrete roof tiles"). Up to 36 candidates (built in, Poly Haven, ambientCG) are compared
    by colour and pattern; returns the best with a picture (the photo patch first, then the
    matches, numbered) and the patch's average colour: give the chosen id to use_material, with
    match_color set to that colour to take on the photo's exact shade."""
    from concurrent.futures import ThreadPoolExecutor

    import cv2

    from torins_core import similar
    from torins_core.extract import Sources, _crop_box

    if not query.strip():
        raise ToolError('say what the surface is, e.g. query="red brick"')
    img = Sources(pj).photo_image(photo)
    x0, y0, x1, y1 = _crop_box(img, crop)
    patch = img[y0:y1, x0:x1]
    if min(patch.shape[:2]) < 24:
        raise ToolError(f"the crop is {x1 - x0}x{y1 - y0} px: give a patch of at least 24x24 px of the surface")
    pool = assets.search(query, kind, 36, keep_score=True)
    if pool:  # only the ones that match the words about as well as the best: "red clay roof tiles"
        top = max(h["words"] for h in pool)  # should not bring in every red brick
        pool = [h for h in pool if h["words"] >= top * 0.75 - 1e-9]  # at most a quarter of the words missing
    if not pool:
        raise ToolError(f"no material matches {query!r}; try other words (brick, plaster, render, tiles, wood ...)")

    def thumb(h):
        data = assets.thumbnail(h["id"], 256)
        im = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
        return h["id"], im

    with ThreadPoolExecutor(8) as ex:
        pics = {cid: im for cid, im in ex.map(thumb, pool) if im is not None}
    if not pics:
        raise ToolError("could not get any material pictures (offline?); search_materials lists the built-in ones")
    # online thumbnails (Poly Haven and ambientCG) are the material on a ball; local ones are flat
    spheres = {cid for cid in pics if not assets.material_dir(cid)}
    ranked = similar.rank(patch, pics, spheres)[: max(1, min(int(limit), 12))]
    info = {h["id"]: h for h in pool}
    avg = similar.mean_hex(patch)
    lines = [f"Photo patch {photo} ({x0},{y0},{x1},{y1}), average colour {avg}. Closest first:"]
    for i, r in enumerate(ranked, 1):
        h = info[r["id"]]
        size = h.get("size_m")
        sz = f"{size[0]:g} x {size[1]:g} m" if size else "size unknown"
        lines.append(
            f"{i}. {r['id']}: {h['name']} ({sz}{', built in' if h['here'] else ', downloads on use'}; "
            f"colour {r['colour_rank']}, pattern {r['pattern_rank']} of {len(pics)})"
        )
    lines.append(
        f'Picture: the photo patch, then the matches in order. Use one with use_material(texture=..., match_color="{avg}"); '
        "check the pattern yourself: the ranking is by measurement, not by eye."
    )
    tiles = [similar.prepare(patch)] + [similar.prepare(pics[r["id"]], r["id"] in spheres) for r in ranked]
    cols = min(4, len(tiles))
    rows = (len(tiles) + cols - 1) // cols
    t = 192
    sheet = np.full((rows * (t + 20), cols * (t + 8), 3), 255, np.uint8)
    for i, tile in enumerate(tiles):
        y, x = (i // cols) * (t + 20), (i % cols) * (t + 8)
        sheet[y + 16 : y + 16 + t, x + 4 : x + 4 + t] = cv2.resize(tile, (t, t), interpolation=cv2.INTER_NEAREST)
        cv2.putText(sheet, "photo" if i == 0 else str(i), (x + 6, y + 13), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1)
    return ToolResult("\n".join(lines), images=[Sources(pj).view("match", sheet, jpeg=True)])


MATERIAL_TOOLS = {f.__name__: f for f in (search_materials, match_material, use_material, search_furniture, use_model)}
