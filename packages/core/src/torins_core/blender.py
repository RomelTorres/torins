"""Optional Blender: found like the agents (never bundled), used for final stills in Cycles.

find() says where Blender is (or None); still() renders the house from a camera with the same real
materials, sky and furniture models as the live view, and reports progress as it goes.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from torins_core import assets, geometry, glb
from torins_core.project import Project
from torins_core.tools import ToolError

SCRIPT = Path(__file__).with_name("blender_still.py")
BAKE_SCRIPT = Path(__file__).with_name("blender_bake.py")
SUN_DIR = (-12.0, -18.0, 25.0)  # the live view's sun (towards it), in plan coordinates

_found: dict | None = None


def _candidates() -> list[str]:
    out = [os.environ.get("TORINS_BLENDER", ""), shutil.which("blender") or ""]
    if sys.platform == "darwin":
        out.append("/Applications/Blender.app/Contents/MacOS/Blender")
    elif sys.platform == "win32":
        base = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Blender Foundation"
        out += [str(p) for p in sorted(base.glob("Blender*/blender.exe"), reverse=True)]
    else:
        out += ["/snap/bin/blender", "/usr/bin/blender", str(Path.home() / "Applications" / "blender" / "blender")]
    return [c for c in out if c]


def find(refresh: bool = False) -> dict | None:
    """{"path", "version"} of a Blender that runs, or None."""
    global _found
    if _found is not None and not refresh:
        return _found or None
    _found = {}
    for c in _candidates():
        if not Path(c).exists():
            continue
        try:
            r = subprocess.run([c, "--version"], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            continue
        m = re.search(r"Blender (\d+\.\d+(?:\.\d+)?)", r.stdout)
        if m:
            major = int(m[1].split(".")[0])
            if major >= 4:  # the scripts use 4.x node names
                _found = {"path": c, "version": m[1]}
                break
    return _found or None


def _spec(mid: str, m: dict, paint_base: dict | None) -> dict:
    spec = {k: m.get(k) for k in ("base_color", "roughness", "metallic", "transmission")}
    loc = assets.local(m["texture"]) if m.get("texture") else None
    if loc:
        size = (
            [m["texture_scale_m"], m["texture_scale_m"] * loc["size_m"][1] / loc["size_m"][0]]
            if m.get("texture_scale_m")
            else loc["size_m"]
        )
        factor = _linear(m.get("tint") or "#ffffff")
        if m.get("match_color") and loc.get("avg"):
            want, avg = _linear(m.get("base_color") or "#cccccc"), _linear(loc["avg"])
            factor = [w / max(a, 0.02) for w, a in zip(want, avg, strict=True)]
        spec["tex"] = {**loc["files"], "size": size, "factor": factor}
    elif paint_base and (mid.startswith("paint") or re.search(r"\bpaint\b", m.get("name") or "", re.I)):
        spec["paint_base"] = {**paint_base["files"], "size": paint_base["size_m"]}
    return spec


def _inside(model: dict, p: list[float]) -> bool:
    """Is the point inside a room (between its floor and the level's wall top)?"""
    x, y, z = p
    for lv in model["levels"]:
        e = lv.get("elevation") or 0
        if not e <= z <= e + (lv.get("wall_height") or 2.7):
            continue
        for r in lv.get("rooms", []):
            poly, n, inside = r["polygon"], len(r["polygon"]), False
            for i in range(n):
                (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
                if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                    inside = not inside
            if inside:
                return True
    return False


def _linear(hexc: str) -> list[float]:
    h = hexc.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i : i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return out


def job(pj: Project, camera: dict, width: int, height: int, samples: int, out: Path) -> dict:
    """Everything the Blender script needs (files fetched where missing, so it works offline)."""
    model = pj.house().model_dump(mode="json")
    work = pj.cache / "blender"
    work.mkdir(parents=True, exist_ok=True)
    g = glb.write(geometry.build(model), model["materials"], work / "house.glb", model.get("name") or pj.name)
    for m in model["materials"].values():
        if m.get("texture"):
            try:
                assets.ensure(m["texture"])
            except Exception:
                pass  # its plain colour, as in the live view
    paint = assets.local(assets.PAINT_BASE)
    furniture = []
    for lv in model["levels"]:
        for f in lv.get("furniture", []):
            if not f.get("asset"):
                continue
            try:
                assets.ensure_model(f["asset"])
            except Exception:
                continue
            loc = assets.model_local(f["asset"])
            if loc:
                x, y, z = f["position"]
                furniture.append(
                    {
                        "id": f["id"],
                        "gltf": loc["gltf"],
                        "position": [x, y, (lv.get("elevation") or 0) + z],
                        "rotation_deg": f.get("rotation_deg") or 0,
                        "size": f["size"],
                    }
                )
    try:
        sky = str(assets.ensure_sky(assets.DEFAULT_SKY))
    except Exception:
        sky = None
    return {
        "glb": str(g),
        "out": str(out),
        "width": int(width),
        "height": int(height),
        "samples": int(samples),
        "noise": 0.02,  # with the GPU denoiser: 128 samples look like 256 at half the time
        "camera": camera,
        "sky": sky,
        "sun_dir": list(SUN_DIR),
        "sun_strength": 3.0,
        "exposure": 2.5 if _inside(model, camera["position"]) else 0.0,  # as a photographer would indoors
        "materials": {mid: _spec(mid, m, paint) for mid, m in model["materials"].items()},
        "furniture": furniture,
    }


def still(
    pj: Project,
    camera: dict,
    width: int = 1920,
    height: int = 1080,
    samples: int = 128,
    progress: Callable[[int, str], None] = lambda pct, text: None,
) -> Path:
    """Render a Cycles still into the house's renders/ folder. camera: {"position", "target" (plan
    metres, z up), "fov_deg" (vertical)}. Raises ToolError when Blender is missing or fails."""
    b = find()
    if not b:
        raise ToolError("Blender is not installed (or not found): final renders need Blender 4 or newer")
    out = pj.root / "renders" / time.strftime("%Y-%m-%d %H.%M.%S.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    progress(1, "preparing")
    j = job(pj, camera, width, height, samples, out)
    jf = pj.cache / "blender" / "job.json"
    jf.write_text(json.dumps(j, indent=1), encoding="utf-8")
    cmd = [b["path"], "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(SCRIPT), "--", str(jf)]
    tail: list[str] = []
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace") as p:
        assert p.stdout is not None
        for line in p.stdout:
            tail = (tail + [line.rstrip()])[-30:]
            if line.startswith("TORINS progress"):
                _, _, pct, text = line.rstrip().split(" ", 3)
                progress(int(pct), text)
            elif m := re.search(r"Sample (\d+)/(\d+)", line):
                progress(10 + int(85 * int(m[1]) / max(int(m[2]), 1)), f"sample {m[1]} of {m[2]}")
    if p.returncode != 0 or not out.exists():
        raise ToolError("Blender could not render: " + " | ".join(t for t in tail if t)[-600:])
    progress(100, "done")
    return out


# ------------------------------------------------------------------------------ baked lighting


def model_hash(pj: Project) -> str:
    """The key of a bake: the model and the geometry code that builds it (a bake made by an older
    build of the same model has the old shapes in its GLB)."""
    import hashlib

    from torins_core.geometry import GEOMETRY_VERSION

    return hashlib.sha1(pj.path.read_bytes() + f"geometry {GEOMETRY_VERSION}".encode()).hexdigest()[:16]


def bake_dir(pj: Project) -> Path:
    return pj.cache / "bake"


def current_bake(pj: Project) -> dict | None:
    """The baked lighting for the house as it is now (a bake goes stale with any change)."""
    d = bake_dir(pj) / model_hash(pj)
    glb_, lm = d / "house.glb", d / "lightmap.hdr"
    return {"glb": str(glb_), "lightmap": str(lm), "hash": d.name} if glb_.exists() and lm.exists() else None


def _run(script: Path, jf: Path, progress: Callable[[int, str], None]) -> list[str]:
    b = find()
    if not b:
        raise ToolError("Blender is not installed (or not found): this needs Blender 4 or newer")
    cmd = [b["path"], "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(script), "--", str(jf)]
    tail: list[str] = []
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace") as p:
        assert p.stdout is not None
        for line in p.stdout:
            tail = (tail + [line.rstrip()])[-30:]
            if line.startswith("TORINS progress"):
                _, _, pct, text = line.rstrip().split(" ", 3)
                progress(int(pct), text)
    if p.returncode != 0:
        raise ToolError("Blender failed: " + " | ".join(t for t in tail if t)[-600:])
    return tail


def denoise_lightmap(path: Path, sigma: float = 3.0, margin: int = 4) -> None:
    """Smooth a baked lightmap's path-tracing noise island by island (no light bleeds between
    surfaces that only sit side by side in the atlas), then grow each island a few texels so
    filtering at its edges never reads the black between islands."""
    import cv2  # the core's OpenCV, not Blender's Python

    img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ToolError(f"could not read the lightmap {path.name}")
    covered = img.max(axis=2) > 0
    n, labels, stats, _ = cv2.connectedComponentsWithStats(covered.astype("uint8"), connectivity=4)
    out = img.copy()
    r = int(3 * sigma) + 1
    hgt, wid = covered.shape
    for i in range(1, n):
        x, y, w, h = stats[i, :4]
        x0, y0, x1, y1 = max(x - r, 0), max(y - r, 0), min(x + w + r, wid), min(y + h + r, hgt)
        m = (labels[y0:y1, x0:x1] == i).astype("float32")
        num = cv2.GaussianBlur(img[y0:y1, x0:x1] * m[..., None], (0, 0), sigma)
        den = cv2.GaussianBlur(m, (0, 0), sigma)
        sel = m > 0
        out[y0:y1, x0:x1][sel] = num[sel] / den[sel][:, None]
    have = covered.astype("float32")
    for _ in range(margin):  # each round fills the empty texels next to filled ones
        num = cv2.blur(out * have[..., None], (3, 3))
        den = cv2.blur(have, (3, 3))
        grow = (have == 0) & (den > 0)
        out[grow] = num[grow] / den[grow][:, None]
        have[grow] = 1
    cv2.imwrite(str(path), out)


def bake(pj: Project, size: int = 2048, samples: int = 256, progress: Callable[[int, str], None] = lambda pct, text: None) -> dict:
    """Bake the lighting of the house as it is now (sky light and the sun's bounce) for the live view."""
    h = model_hash(pj)
    work = bake_dir(pj)
    d = work / f".{h}.part"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    progress(1, "preparing")
    j = job(pj, {"position": [0, 0, 10], "target": [0, 0, 0], "fov_deg": 50}, 64, 64, samples, d / "unused.png")
    j["bake"] = {"glb": str(d / "house.glb"), "lightmap": str(d / "lightmap.hdr"), "size": int(size)}
    jf = d / "job.json"
    jf.write_text(json.dumps(j, indent=1), encoding="utf-8")
    try:
        _run(BAKE_SCRIPT, jf, progress)
        if not (d / "house.glb").exists() or not (d / "lightmap.hdr").exists():
            raise ToolError("Blender finished without writing the bake")
        progress(97, "smoothing")
        denoise_lightmap(d / "lightmap.hdr")
        if model_hash(pj) != h:
            raise ToolError("the house changed while baking; bake again")
        for old in work.iterdir():  # one bake is kept: the current one
            if old.name != d.name:
                shutil.rmtree(old, ignore_errors=True)
        final = work / h
        d.rename(final)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    progress(100, "done")
    out = current_bake(pj)
    assert out
    return out
