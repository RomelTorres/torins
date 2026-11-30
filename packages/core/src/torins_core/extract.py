"""Extraction: read plans and photos into the house model. The agent drives these tools.

Plans (PDF or scans) become pages; each page is normalised (rotated upright, deskewed),
calibrated (px per metre from dimension lines) and given an origin and a level. Photos get a
camera from points whose 3D position is known (solvePnP with the focal length searched), and then
the model can be drawn on them, and pixels can be turned back into 3D points (on a plane, on the
model, or from two photos). The tools measure and check; the agent reads and decides.

State lives in the house folder, outside the model history:

    sources/plans/, sources/photos/   the originals (copied in by add_sources)
    extraction/sources.json           pages, photos, calibrations, cameras
    extraction/pages/, norm/          rasterised and normalised plan pages
    .torins/views/                    images made for the agent (a cache)

Page -> model coordinates: x_m = (px - origin_x) / px_per_m_x, y_m = -(py - origin_y) / px_per_m_y.
"""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import cv2
import numpy as np

from torins_core.project import Project
from torins_core.tools import ToolError, ToolResult

PLAN_EXT = {".pdf", ".png", ".tif", ".tiff", ".bmp"}
PHOTO_EXT = {".jpg", ".jpeg", ".heic", ".webp"}


# --------------------------------------------------------------------------- workspace


class Sources:
    def __init__(self, pj: Project):
        self.pj = pj
        self.dir = pj.root / "extraction"
        self.views = pj.root / ".torins" / "views"
        for d in (self.dir / "pages", self.dir / "norm", self.views, pj.root / "sources" / "plans", pj.root / "sources" / "photos"):
            d.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "sources.json"
        self.state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        for k in ("documents", "pages", "photos"):
            self.state.setdefault(k, [] if k == "documents" else {})

    def save(self) -> None:
        self.path.write_text(json.dumps(self.state, indent=1), encoding="utf-8")

    def page(self, pid: str) -> dict:
        p = self.state["pages"].get(pid)
        if p is None:
            raise ToolError(f"unknown page {pid!r}; pages: {', '.join(sorted(self.state['pages'])) or 'none (add_sources first)'}")
        return p

    def photo(self, pid: str) -> dict:
        p = self.state["photos"].get(pid)
        if p is None:
            raise ToolError(f"unknown photo {pid!r}; photos: {', '.join(sorted(self.state['photos'])) or 'none (add_sources first)'}")
        return p

    def norm_image(self, pid: str) -> np.ndarray:
        p = self.page(pid)
        img = cv2.imread(str(self.pj.root / (p.get("norm") or p["raw"])), cv2.IMREAD_GRAYSCALE)
        if img is None:
            raise ToolError(f"cannot read page {pid}")
        return img

    def photo_image(self, pid: str) -> np.ndarray:
        img = cv2.imread(str(self.pj.root / self.photo(pid)["file"]))
        if img is None:
            raise ToolError(f"cannot read photo {pid}")
        return img

    def view(self, name: str, img: np.ndarray, jpeg: bool = False) -> Path:
        n = 1 + max((int(p.name[:4]) for p in self.views.glob("*") if p.name[:4].isdigit()), default=0)
        path = self.views / f"{n:04d}_{name}.{'jpg' if jpeg else 'png'}"
        cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 88] if jpeg else [])
        return path


def _fit(img: np.ndarray, max_size: int, zoom: bool = False) -> tuple[np.ndarray, float]:
    """Scale down to max_size; with zoom, small crops are also scaled up (at most 4x) to read pixels."""
    s = min(4.0 if zoom else 1.0, max_size / max(img.shape[:2]))
    if s != 1.0:
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    return img, s


def _crop_box(img: np.ndarray, crop) -> tuple[int, int, int, int]:
    h, w = img.shape[:2]
    if not crop:
        return 0, 0, w, h
    if len(crop) != 4:
        raise ToolError("crop is [x0, y0, x1, y1] in pixels")
    x0, y0, x1, y1 = (int(round(v)) for v in crop)
    x0, x1 = sorted((max(0, x0), min(w, x1)))
    y0, y1 = sorted((max(0, y0), min(h, y1)))
    if x1 - x0 < 4 or y1 - y0 < 4:
        raise ToolError(f"crop {crop} is empty inside a {w}x{h} image")
    return x0, y0, x1, y1


def _nice_step(span_px: float, target_lines: int = 10) -> int:
    raw = span_px / target_lines
    for s in (10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if s >= raw:
            return s
    return 1000


def _draw_grid(vis: np.ndarray, x0: int, y0: int, scale: float, step: int | None = None) -> np.ndarray:
    """Grid lines with labels in source pixels, so positions can be read off the image."""
    h, w = vis.shape[:2]
    step = step or _nice_step(max(w, h) / scale)
    color = (255, 140, 0)
    gx = (x0 // step + 1) * step
    while (gx - x0) * scale < w:
        X = int((gx - x0) * scale)
        cv2.line(vis, (X, 0), (X, h), color, 1)
        cv2.putText(vis, str(gx), (X + 2, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (200, 60, 0), 1, cv2.LINE_AA)
        gx += step
    gy = (y0 // step + 1) * step
    while (gy - y0) * scale < h:
        Y = int((gy - y0) * scale)
        cv2.line(vis, (0, Y), (w, Y), color, 1)
        cv2.putText(vis, str(gy), (2, Y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (200, 60, 0), 1, cv2.LINE_AA)
        gy += step
    return vis


def _binarize(gray: np.ndarray) -> np.ndarray:
    g = cv2.GaussianBlur(gray, (3, 3), 0)
    _, bw = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    return bw


def _estimate_skew(gray: np.ndarray) -> float:
    bw = _binarize(gray)
    h, w = bw.shape
    lines = cv2.HoughLinesP(bw, 1, np.pi / 1800, threshold=200, minLineLength=min(h, w) // 6, maxLineGap=5)
    if lines is None:
        return 0.0
    devs = []
    for x1, y1, x2, y2 in lines.reshape(-1, 4):
        d = ((math.degrees(math.atan2(y2 - y1, x2 - x1)) + 45) % 90) - 45
        if abs(d) < 5:
            devs.append(d)
    return float(np.median(devs)) if devs else 0.0


# --------------------------------------------------------------------------- sources


def add_sources(pj: Project, paths: list[str], kind: str = "auto", dpi: int = 200) -> ToolResult:
    """Add plans and photos of the house: PDFs and scans become plan pages (d0p1, d0p2 ...), photos
    get ids ph0, ph1 ... kind: auto (PDF/PNG/TIFF = plan, JPEG = photo) | plan | photo. The files
    are copied into the house folder. Returns contact sheets with the ids."""
    ws = Sources(pj)
    lines, sheets = [], []
    for raw in paths:
        src = Path(raw).expanduser()
        if not src.is_file():
            raise ToolError(f"no file {raw}")
        ext = src.suffix.lower()
        k = kind if kind != "auto" else ("photo" if ext in PHOTO_EXT else "plan")
        if k not in ("plan", "photo"):
            raise ToolError("kind is auto, plan or photo")
        dest = pj.root / "sources" / ("plans" if k == "plan" else "photos") / src.name
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        rel = str(dest.relative_to(pj.root))
        if k == "photo":
            img = cv2.imread(str(dest))
            if img is None:
                raise ToolError(f"cannot read {src.name} as an image")
            pid = f"ph{len(ws.state['photos'])}"
            ws.state["photos"][pid] = {"file": rel, "size": [img.shape[1], img.shape[0]], "points": []}
            lines.append(f"{pid}: photo {src.name} {img.shape[1]}x{img.shape[0]}")
            sheets.append((pid, img))
            continue
        di = len(ws.state["documents"])
        thumbs = []
        if ext == ".pdf":
            import pymupdf

            doc = pymupdf.open(dest)
            ws.state["documents"].append({"file": rel, "pages": doc.page_count, "text_layer": any(pg.get_text().strip() for pg in doc)})
            for i, pg in enumerate(doc):
                pid = f"d{di}p{i + 1}"
                out = f"extraction/pages/{pid}.png"
                pg.get_pixmap(dpi=dpi).save(str(pj.root / out))
                ws.state["pages"][pid] = {"doc": di, "index": i + 1, "raw": out, "dpi": dpi}
                thumbs.append((pid, cv2.imread(str(pj.root / out))))
            lines.append(f"doc{di}: {src.name} - {doc.page_count} pages (d{di}p1 ... d{di}p{doc.page_count})")
        else:
            img = cv2.imread(str(dest))
            if img is None:
                raise ToolError(f"cannot read {src.name}")
            pid = f"d{di}p1"
            out = f"extraction/pages/{pid}.png"
            cv2.imwrite(str(pj.root / out), img)
            ws.state["documents"].append({"file": rel, "pages": 1, "text_layer": False})
            ws.state["pages"][pid] = {"doc": di, "index": 1, "raw": out, "dpi": None}
            thumbs.append((pid, img))
            lines.append(f"doc{di}: {src.name} - scan ({pid})")
        sheets += thumbs
    ws.save()
    imgs = []
    for i in range(0, len(sheets), 12):
        imgs.append(ws.view("sheet", _sheet(sheets[i : i + 12]), jpeg=True))
    lines.append("Ids are on the contact sheets. Next: view_page / view_photo to look closer.")
    return ToolResult("\n".join(lines), imgs)


def _sheet(items: list[tuple[str, np.ndarray]]) -> np.ndarray:
    cells = []
    for pid, img in items:
        t, _ = _fit(img, 320)
        t = cv2.copyMakeBorder(t, 0, 330 - t.shape[0], 0, 330 - t.shape[1], cv2.BORDER_CONSTANT, value=(200, 200, 200))
        cv2.putText(t, pid, (6, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 255), 2)
        cells.append(t)
    while len(cells) % 4:
        cells.append(np.full_like(cells[0], 255))
    return np.vstack([np.hstack(cells[i : i + 4]) for i in range(0, len(cells), 4)])


def list_sources(pj: Project) -> ToolResult:
    """The plan pages and photos of this house and how far each one is: page orientation, scale,
    origin and level; photo camera (focal length, error) and its points."""
    ws = Sources(pj)
    out = []
    for pid, p in ws.state["pages"].items():
        bits = [f"{pid}:"]
        bits.append(f"normalised (rot {p['rotate']}, skew {p['skew_deg']:+.2f})" if p.get("norm") else "raw")
        if p.get("px_per_m"):
            bits.append(f"{p['px_per_m_x']:.2f}/{p['px_per_m_y']:.2f} px/m")
        if p.get("origin_px"):
            bits.append(f"origin {p['origin_px']}")
        if p.get("level"):
            bits.append(f"level {p['level']}")
        if p.get("note"):
            bits.append(f"- {p['note']}")
        out.append(" ".join(bits))
    for pid, p in ws.state["photos"].items():
        cam = p.get("camera")
        s = f"{pid}: {Path(p['file']).name} {p['size'][0]}x{p['size'][1]}, {len(p['points'])} points"
        if cam:
            s += f", camera at {[round(v, 2) for v in cam['position']]} hfov {cam['hfov_deg']:.0f} deg, error {cam['rms_px']:.1f} px"
        out.append(s)
    return ToolResult("\n".join(out) or "no sources yet: add_sources with the plan PDFs and photos")


def note_source(pj: Project, source_id: str, note: str) -> ToolResult:
    """Remember what a page or photo shows (e.g. "EG floor plan", "front facade from the street")."""
    ws = Sources(pj)
    d = ws.state["pages"].get(source_id) or ws.state["photos"].get(source_id)
    if d is None:
        raise ToolError(f"unknown source {source_id!r}")
    d["note"] = note
    ws.save()
    return ToolResult(f"{source_id}: {note}")


# --------------------------------------------------------------------------- pages


def view_page(
    pj: Project, page: str, crop: list[float] | None = None, max_size: int = 1400, grid: bool = True, grid_step: int | None = None
) -> ToolResult:
    """Look at a plan page (normalised if done) or a crop [x0, y0, x1, y1] of it, with a grid whose
    labels are page pixels so you can read positions off it."""
    ws = Sources(pj)
    img = ws.norm_image(page)
    x0, y0, x1, y1 = _crop_box(img, crop)
    vis, s = _fit(cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_GRAY2BGR), max_size, zoom=bool(crop))
    if grid:
        vis = _draw_grid(vis, x0, y0, s, grid_step)
    path = ws.view(f"{page}", vis)
    return ToolResult(
        f"{page} crop=({x0},{y0},{x1},{y1}) of {img.shape[1]}x{img.shape[0]} shown at {s:.2f}x; grid labels are page px", [path]
    )


def normalize_page(pj: Project, page: str, rotate: int = 0, deskew: bool = True, skew_deg: float | None = None) -> ToolResult:
    """Turn a page upright (rotate 0/90/180/270 clockwise) and remove scan skew. Give all levels the
    same orientation. Resets the page's scale and origin."""
    ws = Sources(pj)
    p = ws.page(page)
    raw = cv2.imread(str(pj.root / p["raw"]), cv2.IMREAD_GRAYSCALE)
    rot = {0: None, 90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}
    if rotate not in rot:
        raise ToolError("rotate must be 0, 90, 180 or 270")
    img = raw if rot[rotate] is None else cv2.rotate(raw, rot[rotate])
    angle = 0.0
    if deskew:
        angle = _estimate_skew(img) if skew_deg is None else skew_deg
        if abs(angle) > 0.02:
            h, w = img.shape
            img = cv2.warpAffine(img, cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0), (w, h), flags=cv2.INTER_LINEAR, borderValue=255)
    rel = f"extraction/norm/{page}.png"
    cv2.imwrite(str(pj.root / rel), img)
    p.update(norm=rel, rotate=rotate, skew_deg=round(angle, 3))
    for k in ("px_per_m", "px_per_m_x", "px_per_m_y", "origin_px", "calibrations"):
        p.pop(k, None)
    ws.save()
    res = view_page(pj, page, max_size=1100)
    res.text = f"{page}: rotated {rotate} deg, deskewed {angle:+.2f} deg.\n" + res.text
    return res


def calibrate_scale(pj: Project, page: str, p1: list[float], p2: list[float], meters: float, label: str = "") -> ToolResult:
    """Add a known distance on a page (a dimension line between its tick marks, e.g. 3,51⁵ = 3.515 m).
    Calibrations along x and y are kept apart (scans are often stretched along one axis); their
    spread shows a misread number."""
    ws = Sources(pj)
    p = ws.page(page)
    d = math.dist(p1, p2)
    if d < 5 or meters <= 0:
        raise ToolError("points too close or a non-positive length")
    cal = p.setdefault("calibrations", [])
    dx, dy = abs(p2[0] - p1[0]), abs(p2[1] - p1[1])
    axis = "x" if dx >= 3 * dy else "y" if dy >= 3 * dx else "xy"
    cal.append({"p1": p1, "p2": p2, "meters": meters, "px": d, "px_per_m": d / meters, "label": label, "axis": axis})
    scales = {}
    for ax in ("x", "y"):
        group = [c for c in cal if c["axis"] in (ax, "xy")]
        if group:
            med = float(np.median([c["px_per_m"] for c in group]))
            good = [c["px_per_m"] for c in group if abs(c["px_per_m"] - med) / med < 0.02]
            scales[ax] = float(np.mean(good))
    scales.setdefault("x", scales.get("y"))
    scales.setdefault("y", scales.get("x"))
    p["px_per_m_x"], p["px_per_m_y"] = scales["x"], scales["y"]
    p["px_per_m"] = (scales["x"] + scales["y"]) / 2
    ws.save()
    lines = [f"{page}: px_per_m x={scales['x']:.2f} y={scales['y']:.2f} (stretch {(scales['y'] / scales['x'] - 1) * 100:+.1f}%)"]
    for i, c in enumerate(cal):
        ref = scales["x"] if c["axis"] == "x" else scales["y"] if c["axis"] == "y" else p["px_per_m"]
        dev = (c["px_per_m"] - ref) / ref * 100
        flag = "   <-- OUTLIER (misread number or wrong ticks?)" if abs(dev) > 2 else ""
        lines.append(
            f"  [{i}] {c['axis']} {c['label']}: {c['meters']} m = {c['px']:.1f} px -> {c['px_per_m']:.2f} px/m ({dev:+.1f}%){flag}"
        )
    if p.get("dpi"):
        lines.append(f"  drawing scale about 1:{p['dpi'] / 0.0254 / p['px_per_m']:.0f}")
    if len({c["axis"] for c in cal}) < 2:
        lines.append("  tip: add one along the other axis too")
    return ToolResult("\n".join(lines))


def clear_calibrations(pj: Project, page: str) -> ToolResult:
    """Forget a page's scale calibrations (to start over after a misread)."""
    ws = Sources(pj)
    p = ws.page(page)
    for k in ("calibrations", "px_per_m", "px_per_m_x", "px_per_m_y"):
        p.pop(k, None)
    ws.save()
    return ToolResult(f"{page}: calibrations cleared")


def set_origin(pj: Project, page: str, origin_px: list[float], level_id: str | None = None) -> ToolResult:
    """Which page pixel is model (0, 0), and which level the page draws. Use the same physical point
    on every level (e.g. an outer corner that exists on all floors) so the levels stack."""
    ws = Sources(pj)
    p = ws.page(page)
    p["origin_px"] = [float(v) for v in origin_px[:2]]
    if level_id:
        p["level"] = level_id
    ws.save()
    return ToolResult(f"{page}: origin {p['origin_px']}" + (f", level {level_id}" if level_id else ""))


def _to_model(p: dict, pt) -> tuple[float, float]:
    if "px_per_m" not in p or "origin_px" not in p:
        raise ToolError("the page needs calibrate_scale and set_origin first")
    ox, oy = p["origin_px"]
    return ((pt[0] - ox) / p["px_per_m_x"], -(pt[1] - oy) / p["px_per_m_y"])


def _to_page(p: dict, pt) -> tuple[float, float]:
    if "px_per_m" not in p or "origin_px" not in p:
        raise ToolError("the page needs calibrate_scale and set_origin first")
    ox, oy = p["origin_px"]
    return (ox + pt[0] * p["px_per_m_x"], oy - pt[1] * p["px_per_m_y"])


def convert(pj: Project, page: str, points_px: list[list[float]] | None = None, points_m: list[list[float]] | None = None) -> ToolResult:
    """Convert page pixels to model metres (points_px) and back (points_m)."""
    p = Sources(pj).page(page)
    out = []
    for pt in points_px or []:
        x, y = _to_model(p, pt)
        out.append(f"px {pt} -> m [{x:.3f}, {y:.3f}]")
    for pt in points_m or []:
        x, y = _to_page(p, pt)
        out.append(f"m {pt} -> px [{x:.1f}, {y:.1f}]")
    return ToolResult("\n".join(out) or "nothing to convert")


def measure(pj: Project, page: str, points: list[list[float]]) -> ToolResult:
    """Lengths along a polyline of page points, in px and (when calibrated) metres."""
    p = Sources(pj).page(page)
    sx, sy = p.get("px_per_m_x"), p.get("px_per_m_y")
    out, total = [], 0.0
    for a, b in zip(points, points[1:], strict=False):
        d = math.dist(a, b)
        m = math.hypot((b[0] - a[0]) / sx, (b[1] - a[1]) / sy) if sx else None
        total += m or 0
        out.append(f"{a} -> {b}: {d:.1f} px" + (f" = {m:.3f} m" if m is not None else ""))
    if len(points) > 2 and sx:
        out.append(f"total {total:.3f} m")
    return ToolResult("\n".join(out))


def profile(pj: Project, page: str, p1: list[float], p2: list[float], width_px: int = 3) -> ToolResult:
    """Ink along a line: where it crosses walls and lines, and how wide each crossing is. Good for
    exact wall faces and thickness, or opening edges along a wall."""
    ws = Sources(pj)
    bw = _binarize(ws.norm_image(page))
    n = int(math.dist(p1, p2))
    if n < 2:
        raise ToolError("line too short")
    xs, ys = np.linspace(p1[0], p2[0], n), np.linspace(p1[1], p2[1], n)
    dx, dy = (p2[0] - p1[0]) / n, (p2[1] - p1[1]) / n
    vals = np.zeros(n)
    for o in range(-(width_px // 2), width_px // 2 + 1):
        xi = np.clip((xs - dy * o).round().astype(int), 0, bw.shape[1] - 1)
        yi = np.clip((ys + dx * o).round().astype(int), 0, bw.shape[0] - 1)
        vals += bw[yi, xi] > 0
    on = vals > width_px / 2
    runs, i = [], 0
    while i < n:
        if on[i]:
            j = i
            while j < n and on[j]:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1
    s = ws.page(page).get("px_per_m")
    horiz, vert = abs(p2[1] - p1[1]) < 1e-6, abs(p2[0] - p1[0]) < 1e-6

    def pos(k):
        k = min(k, n - 1)
        return f"x={xs[k]:.0f}" if horiz else f"y={ys[k]:.0f}" if vert else f"({xs[k]:.0f},{ys[k]:.0f})"

    rows = [f"{len(runs)} ink runs along {p1} -> {p2} (start..end, width):"]
    rows.append(
        "  " + "  ".join(f"{pos(a)}..{pos(b).split('=')[-1]}({b - a}" + (f"={(b - a) / s:.2f}m" if s else "") + ")" for a, b in runs)
    )
    return ToolResult("\n".join(rows))


def detect_walls(
    pj: Project,
    page: str,
    crop: list[float] | None = None,
    min_thickness_px: float = 5,
    max_thickness_px: float = 60,
    min_length_px: float = 25,
    fill_gap_px: float = 0,
    merge_gap_px: float = 6,
    max_size: int = 1400,
) -> ToolResult:
    """Wall candidates on a page: straight axis-aligned bands with their thickness, diagonal strokes,
    and gaps between collinear pieces (candidate doors and windows). Thin linework (dimensions,
    text, furniture) is removed by an opening of side min_thickness_px. For walls drawn as two thin
    outlines with a hollow middle, set fill_gap_px a little above the thickest wall. Page px."""
    ws = Sources(pj)
    img = ws.norm_image(page)
    x0, y0, x1, y1 = _crop_box(img, crop)
    bw = _binarize(img[y0:y1, x0:x1])
    k, L, g = max(2, int(round(min_thickness_px))), int(min_length_px), int(round(fill_gap_px))

    def solid_for(orient: str) -> np.ndarray:
        src = bw
        if g > 0:
            src = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, g) if orient == "h" else (g, 1)))
        sol = cv2.morphologyEx(src, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
        too_thick = (cv2.distanceTransform(sol, cv2.DIST_L2, 5) > max_thickness_px / 2).astype(np.uint8) * 255
        if too_thick.any():
            m = int(max_thickness_px)
            sol = cv2.bitwise_and(sol, cv2.bitwise_not(cv2.dilate(too_thick, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (m, m)))))
        return sol

    raw: list[dict] = []
    solid_any = np.zeros_like(bw)
    for orient in ("h", "v"):
        sol = solid_for(orient)
        solid_any |= sol
        runs = cv2.morphologyEx(sol, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (L, 1) if orient == "h" else (1, L)))
        n, lab, stats, _ = cv2.connectedComponentsWithStats(runs, 8)
        for i in range(1, n):
            x, y, w, h, _a = stats[i]
            length, thick = (w, h) if orient == "h" else (h, w)
            if length < L or thick < k:
                continue
            mask = lab[y : y + h, x : x + w] == i
            sec = mask.sum(axis=0 if orient == "h" else 1)
            t = float(np.median(sec[sec > 0]))
            if orient == "h":
                rows = np.nonzero(mask.any(axis=1))[0]
                raw.append({"o": "h", "c": y + (rows[0] + rows[-1] + 1) / 2 + y0, "s": x + x0, "e": x + w + x0, "t": t})
            else:
                cols = np.nonzero(mask.any(axis=0))[0]
                raw.append({"o": "v", "c": x + (cols[0] + cols[-1] + 1) / 2 + x0, "s": y + y0, "e": y + h + y0, "t": t})

    segs: list[dict] = []
    gaps: list[dict] = []
    for orient in ("h", "v"):
        lines: list[list[dict]] = []
        for r in sorted((r for r in raw if r["o"] == orient), key=lambda r: r["c"]):
            for line in lines:
                a = line[0]
                if abs(a["c"] - r["c"]) <= max(3.0, min(a["t"], r["t"]) / 3) and abs(a["t"] - r["t"]) <= max(
                    4.0, 0.35 * max(a["t"], r["t"])
                ):
                    line.append(r)
                    break
            else:
                lines.append([r])
        for line in lines:
            line.sort(key=lambda r: r["s"])
            cur = dict(line[0])
            for r in line[1:]:
                gap = r["s"] - cur["e"]
                if gap <= merge_gap_px:
                    tot = (cur["e"] - cur["s"]) + (r["e"] - r["s"])
                    cur["c"] = (cur["c"] * (cur["e"] - cur["s"]) + r["c"] * (r["e"] - r["s"])) / tot
                    cur["e"] = max(cur["e"], r["e"])
                else:
                    if gap <= max_thickness_px * 10:
                        gaps.append({"o": orient, "c": (cur["c"] + r["c"]) / 2, "s": cur["e"], "e": r["s"]})
                    segs.append(cur)
                    cur = dict(r)
            segs.append(cur)

    def ends(r):
        if r["o"] == "h":
            return [round(r["s"], 1), round(r["c"], 1)], [round(r["e"], 1), round(r["c"], 1)]
        return [round(r["c"], 1), round(r["s"], 1)], [round(r["c"], 1), round(r["e"], 1)]

    out = []
    for r in sorted(segs, key=lambda r: (r["o"], r["c"], r["s"])):
        a, b = ends(r)
        out.append({"o": r["o"], "a": a, "b": b, "t": round(r["t"], 1), "len": int(r["e"] - r["s"])})
    axis = np.zeros_like(bw)
    for s_ in out:
        cv2.line(axis, (int(s_["a"][0] - x0), int(s_["a"][1] - y0)), (int(s_["b"][0] - x0), int(s_["b"][1] - y0)), 255, int(s_["t"]) + 6)
    rest = cv2.bitwise_and(solid_any, cv2.bitwise_not(axis))
    diag: list[dict] = []
    hl = cv2.HoughLinesP(rest, 1, np.pi / 360, threshold=int(L * 0.6), minLineLength=L, maxLineGap=4)
    for xa, ya, xb, yb in hl.reshape(-1, 4) if hl is not None else []:
        ang = abs(math.degrees(math.atan2(yb - ya, xb - xa))) % 180
        if 15 < ang < 75 or 105 < ang < 165:
            d = {
                "o": "d",
                "a": [int(xa + x0), int(ya + y0)],
                "b": [int(xb + x0), int(yb + y0)],
                "t": None,
                "len": int(math.dist((xa, ya), (xb, yb))),
            }
            if not any(
                math.dist(d["a"], o["a"]) + math.dist(d["b"], o["b"]) < 30 or math.dist(d["a"], o["b"]) + math.dist(d["b"], o["a"]) < 30
                for o in diag
            ):
                diag.append(d)
    out += sorted(diag, key=lambda s: -s["len"])

    vis = (cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_GRAY2BGR) * 0.45 + 140).astype(np.uint8)
    colors = {"h": (0, 0, 230), "v": (0, 150, 0), "d": (230, 0, 180)}
    band = vis.copy()
    for s_ in out:
        if s_["t"]:
            cv2.line(
                band,
                (int(s_["a"][0] - x0), int(s_["a"][1] - y0)),
                (int(s_["b"][0] - x0), int(s_["b"][1] - y0)),
                colors[s_["o"]],
                max(1, int(s_["t"])),
            )
    vis = cv2.addWeighted(band, 0.35, vis, 0.65, 0)
    for i, s_ in enumerate(out):
        a, b = (int(s_["a"][0] - x0), int(s_["a"][1] - y0)), (int(s_["b"][0] - x0), int(s_["b"][1] - y0))
        cv2.line(vis, a, b, colors[s_["o"]], 1)
        cv2.putText(
            vis, str(i), ((a[0] + b[0]) // 2 + 3, (a[1] + b[1]) // 2 - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.45, colors[s_["o"]], 1, cv2.LINE_AA
        )
    for j, gp in enumerate(gaps):
        if gp["o"] == "h":
            pa, pb = (int(gp["s"] - x0), int(gp["c"] - y0)), (int(gp["e"] - x0), int(gp["c"] - y0))
        else:
            pa, pb = (int(gp["c"] - x0), int(gp["s"] - y0)), (int(gp["c"] - x0), int(gp["e"] - y0))
        cv2.line(vis, pa, pb, (0, 160, 255), 3)
        cv2.putText(
            vis,
            f"g{j}",
            ((pa[0] + pb[0]) // 2 + 4, (pa[1] + pb[1]) // 2 + 12),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (0, 120, 230),
            1,
            cv2.LINE_AA,
        )
    vis, sc = _fit(vis, max_size)
    path = ws.view(f"{page}_walls", _draw_grid(vis, x0, y0, sc))

    s = ws.page(page).get("px_per_m")
    m = (lambda v: f" = {v / s:.3f} m") if s else (lambda v: "")
    rows = [f"{len(out)} wall candidates (page px; o = h/v/d; a -> b along the centre line; t = thickness):"]
    for i, s_ in enumerate(out):
        rows.append(f"  [{i}] {s_['o']} {s_['a']} -> {s_['b']} t={s_['t']}{m(s_['t']) if s_['t'] else ''} len={s_['len']}{m(s_['len'])}")
    rows.append(f"{len(gaps)} gaps between collinear pieces (candidate openings, orange):")
    for j, gp in enumerate(gaps):
        rows.append(
            f"  g{j} {gp['o']} at {round(gp['c'], 1)} from {round(gp['s'], 1)} to {round(gp['e'], 1)} width {gp['e'] - gp['s']:.0f}px{m(gp['e'] - gp['s'])}"
        )
    rows.append("Check gaps visually: a door shows a swing arc, a window thin parallel sill lines.")
    return ToolResult("\n".join(rows), [path])


def overlay_plan(
    pj: Project, page: str, level_id: str | None = None, crop: list[float] | None = None, max_size: int = 1400, labels: bool = True
) -> ToolResult:
    """The current model drawn over a plan page, to check that it sits on the drawn walls: walls as
    red bands at their thickness, windows blue, doors green, rooms purple, the origin as an orange
    cross. The user sees the same overlay live in the Sources view."""
    ws = Sources(pj)
    m = pj.load()
    p = ws.page(page)
    level_id = level_id or p.get("level")
    lv = next((x for x in m["levels"] if x["id"] == level_id), None)
    if lv is None:
        raise ToolError(f"level {level_id!r} is not in the model (levels: {[x['id'] for x in m['levels']]}); set_origin with level_id")
    img = ws.norm_image(page)
    vis = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    layer = vis.copy()
    s = p["px_per_m"]
    P = lambda pt: tuple(int(round(v)) for v in _to_page(p, pt))
    walls = {w["id"]: w for w in lv.get("walls", [])}
    for w in walls.values():
        cv2.line(layer, P(w["start"]), P(w["end"]), (0, 0, 255), max(1, int(w.get("thickness", 0.24) * s)))
    for o in lv.get("openings", []):
        w = walls.get(o["wall_id"])
        if not w:
            continue
        a, b = np.asarray(w["start"], float), np.asarray(w["end"], float)
        d = (b - a) / (np.linalg.norm(b - a) or 1)
        col = (255, 120, 0) if o.get("type") == "window" else (0, 170, 0)
        cv2.line(
            layer,
            P(a + d * (o["offset"] - o["width"] / 2)),
            P(a + d * (o["offset"] + o["width"] / 2)),
            col,
            max(2, int(w.get("thickness", 0.24) * s * 0.8)),
        )
    vis = cv2.addWeighted(layer, 0.45, vis, 0.55, 0)
    for r in lv.get("rooms", []):
        pts = np.array([P(pt) for pt in r["polygon"]], np.int32)
        cv2.polylines(vis, [pts], True, (160, 0, 160), 1, cv2.LINE_AA)
        if labels:
            c = pts.mean(axis=0).astype(int)
            cv2.putText(vis, r["id"], (int(c[0]) - 20, int(c[1])), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (160, 0, 160), 1, cv2.LINE_AA)
    if labels:
        for w in walls.values():
            mid = P(np.add(w["start"], w["end"]) / 2)
            cv2.putText(vis, w["id"], (mid[0] + 2, mid[1] - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 180), 1, cv2.LINE_AA)
    cv2.drawMarker(vis, tuple(int(v) for v in p["origin_px"]), (0, 140, 255), cv2.MARKER_CROSS, 30, 2)
    x0, y0, x1, y1 = _crop_box(vis, crop)
    sub, sc = _fit(vis[y0:y1, x0:x1], max_size)
    path = ws.view(f"{page}_overlay", _draw_grid(sub, x0, y0, sc))
    return ToolResult(f"level {level_id} over {page} (red walls, blue windows, green doors, purple rooms, orange cross = origin)", [path])


def write_model(pj: Project, model: dict, message: str = "extraction") -> ToolResult:
    """Replace the whole house model (all levels, walls, openings, rooms, roofs ...) with a complete
    JSON model, e.g. a first extraction. It is validated; errors come back to fix. One undoable
    change. For small fixes use update_element instead."""
    from torins_core.project import NoChange, ProjectError

    try:
        house = pj.save(model, message)
    except NoChange:
        return ToolResult("nothing changed")
    except (ProjectError, ValueError) as e:
        return ToolResult(f"model NOT saved, fix these:\n{e}", is_error=True)
    lines = ["saved"] + [f"  {lv.id}: {len(lv.walls)} walls, {len(lv.openings)} openings, {len(lv.rooms)} rooms" for lv in house.levels]
    return ToolResult("\n".join(lines))


def read_model(pj: Project) -> ToolResult:
    """The whole house model as JSON (to edit and write back with write_model)."""
    return ToolResult(json.dumps(pj.load(), ensure_ascii=False))


def move_wall_point(pj: Project, level_id: str, from_xy: list[float], to_xy: list[float], tolerance: float = 0.05) -> ToolResult:
    """Move a wall corner: every wall end and room corner of the level within ``tolerance`` m of
    from_xy moves to to_xy, so joined walls and rooms stay joined. Openings keep their offsets."""
    from torins_core.edit import _save

    m = pj.load()
    lv = next((x for x in m["levels"] if x["id"] == level_id), None)
    if lv is None:
        raise ToolError(f"no level {level_id!r}")
    to = [round(float(to_xy[0]), 4), round(float(to_xy[1]), 4)]
    moved = []
    for w in lv.get("walls", []):
        for k in ("start", "end"):
            if math.dist(w[k], from_xy[:2]) <= tolerance:
                w[k] = list(to)
                moved.append(f"{w['id']}.{k}")
    for r in lv.get("rooms", []):
        for i, q in enumerate(r["polygon"]):
            if math.dist(q, from_xy[:2]) <= tolerance:
                r["polygon"][i] = list(to)
                moved.append(f"{r['id']}[{i}]")
    if not moved:
        raise ToolError(f"no wall end or room corner within {tolerance} m of {from_xy} on {level_id}")
    _save(pj, m, f"move corner {from_xy} -> {to} on {level_id}")
    return ToolResult(f"moved {', '.join(moved)} to {to}")


# --------------------------------------------------------------------------- photos: camera


def _K(cam: dict) -> np.ndarray:
    return np.array([[cam["f"], 0, cam["cx"]], [0, cam["f"], cam["cy"]], [0, 0, 1]], dtype=np.float64)


def f_from_35mm(mm: float, size) -> float:
    """Focal length in px from a 35 mm-equivalent focal length (defined on the 43.3 mm diagonal)."""
    return mm * math.hypot(*size) / math.hypot(36, 24)


def f_to_35mm(f: float, size) -> float:
    return f * math.hypot(36, 24) / math.hypot(*size)


def solve_camera(px: np.ndarray, xyz: np.ndarray, size: tuple[int, int], f_fixed: float | None = None) -> dict:
    """Pinhole camera (square pixels, centred principal point, no distortion) from 2D-3D points;
    the focal length is searched (golden section on log f) for the least reprojection error."""
    w, h = size
    cx, cy = w / 2, h / 2
    px = np.ascontiguousarray(px, dtype=np.float64).reshape(-1, 1, 2)
    xyz = np.ascontiguousarray(xyz, dtype=np.float64).reshape(-1, 1, 3)

    def fit(f: float):
        K = np.array([[f, 0, cx], [0, f, cy], [0, 0, 1]], dtype=np.float64)
        best = None
        for flag in (cv2.SOLVEPNP_SQPNP, cv2.SOLVEPNP_EPNP, cv2.SOLVEPNP_ITERATIVE):
            try:
                ok, rv, tv = cv2.solvePnP(xyz, px, K, None, flags=flag)
            except cv2.error:
                continue
            if not ok:
                continue
            rv, tv = cv2.solvePnPRefineLM(xyz, px, K, None, rv, tv)
            proj, _ = cv2.projectPoints(xyz, rv, tv, K, None)
            R, _ = cv2.Rodrigues(rv)
            depth = (xyz.reshape(-1, 3) @ R.T + tv.reshape(1, 3))[:, 2]
            err = float(np.sqrt(np.mean(np.sum((proj - px) ** 2, axis=2)))) + (1e6 if (depth <= 0).any() else 0)
            if best is None or err < best[0]:
                best = (err, rv, tv)
        return best or (1e9, None, None)

    if f_fixed:
        err, rv, tv = fit(f_fixed)
        if rv is None:
            raise ToolError("no camera fits these points (check that pixels and 3D points match)")
        return camera_dict(f_fixed, cx, cy, rv, tv, w, h, err)
    lo, hi = math.log(0.3 * max(w, h)), math.log(4.0 * max(w, h))
    grid = np.linspace(lo, hi, 24)
    errs = [fit(math.exp(g))[0] for g in grid]
    i = int(np.argmin(errs))
    a, b = grid[max(0, i - 1)], grid[min(len(grid) - 1, i + 1)]
    gr = (math.sqrt(5) - 1) / 2
    c, d = b - gr * (b - a), a + gr * (b - a)
    fc, fd = fit(math.exp(c))[0], fit(math.exp(d))[0]
    for _ in range(30):
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - gr * (b - a)
            fc = fit(math.exp(c))[0]
        else:
            a, c, fc = c, d, fd
            d = a + gr * (b - a)
            fd = fit(math.exp(d))[0]
    f = math.exp((a + b) / 2)
    err, rv, tv = fit(f)
    if rv is None:
        raise ToolError("no camera fits these points (check that pixels and 3D points match)")
    return camera_dict(f, cx, cy, rv, tv, w, h, err)


def refine_free_z(
    px: np.ndarray, xyz: np.ndarray, free: list[int], cam: dict, iters: int = 60, fix_f: bool = False
) -> tuple[dict, np.ndarray]:
    """Levenberg-Marquardt over the camera (rotation, position, focal) and the heights of the
    points in ``free`` (their plan x, y known, z not). Returns (camera, xyz with solved z)."""
    px = np.asarray(px, dtype=np.float64)
    xyz = np.array(xyz, dtype=np.float64)
    w, h, cx, cy = cam["width"], cam["height"], cam["cx"], cam["cy"]

    def unpack(p):
        q = xyz.copy()
        q[free, 2] = p[7:]
        return p[:3], p[3:6], cam["f"] if fix_f else math.exp(p[6]), q

    def resid(p):
        rv, tv, f, q = unpack(p)
        K = np.array([[f, 0, cx], [0, f, cy], [0, 0, 1]], dtype=np.float64)
        proj, _ = cv2.projectPoints(q.reshape(-1, 1, 3), rv, tv, K, None)
        return (proj.reshape(-1, 2) - px).ravel()

    p = np.concatenate([cam["rvec"], cam["tvec"], [math.log(cam["f"])], xyz[free, 2]])
    lam, r = 1e-3, resid(p)
    cost = float(r @ r)
    for _ in range(iters):
        J = np.empty((len(r), len(p)))
        for j in range(len(p)):
            if fix_f and j == 6:
                J[:, j] = 0
                continue
            d = np.zeros_like(p)
            d[j] = 1e-6 * max(1.0, abs(p[j]))
            J[:, j] = (resid(p + d) - r) / d[j]
        A, g = J.T @ J, J.T @ r
        improved = False
        for _ in range(10):
            step = np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-9), -g)
            r2 = resid(p + step)
            c2 = float(r2 @ r2)
            if c2 < cost:
                p, r, lam, improved = p + step, r2, lam / 3, True
                break
            lam *= 4
        if not improved or abs(cost - c2) < 1e-10 * max(cost, 1):
            cost = min(cost, c2)
            break
        cost = c2
    rv, tv, f, q = unpack(p)
    err = math.sqrt(cost / max(1, len(px)))
    return camera_dict(f, cx, cy, rv, tv, w, h, err), q


def camera_dict(f, cx, cy, rv, tv, w, h, err) -> dict:
    R, _ = cv2.Rodrigues(np.asarray(rv, dtype=np.float64))
    t = np.asarray(tv, dtype=np.float64).reshape(3)
    pos = -R.T @ t
    fwd = R.T @ np.array([0, 0, 1.0])  # camera looks along +z (OpenCV)
    up = R.T @ np.array([0, -1.0, 0])  # image y points down
    return {
        "f": float(f), "cx": float(cx), "cy": float(cy), "width": int(w), "height": int(h),
        "rvec": [float(v) for v in np.asarray(rv).reshape(3)], "tvec": [float(v) for v in t],
        "position": [float(v) for v in pos], "forward": [float(v) for v in fwd], "up": [float(v) for v in up],
        "hfov_deg": math.degrees(2 * math.atan(w / 2 / f)), "vfov_deg": math.degrees(2 * math.atan(h / 2 / f)),
        "rms_px": float(err),
    }  # fmt: skip


def _project(cam: dict, xyz: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(pixels (n, 2), depth (n,)) of world points."""
    R, _ = cv2.Rodrigues(np.asarray(cam["rvec"], dtype=np.float64))
    c = np.asarray(xyz, dtype=np.float64).reshape(-1, 3) @ R.T + np.asarray(cam["tvec"])
    z = c[:, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        u = cam["f"] * c[:, 0] / z + cam["cx"]
        v = cam["f"] * c[:, 1] / z + cam["cy"]
    return np.stack([u, v], axis=1), z


def _ray(cam: dict, uv) -> tuple[np.ndarray, np.ndarray]:
    """(origin, unit direction) in world coordinates of the ray through pixel uv."""
    R, _ = cv2.Rodrigues(np.asarray(cam["rvec"], dtype=np.float64))
    d = R.T @ np.array([(uv[0] - cam["cx"]) / cam["f"], (uv[1] - cam["cy"]) / cam["f"], 1.0])
    return np.asarray(cam["position"]), d / np.linalg.norm(d)


def _need_camera(ws: Sources, photo: str) -> dict:
    cam = ws.photo(photo).get("camera")
    if not cam:
        raise ToolError(f"{photo} has no camera yet: calibrate_photo first")
    return cam


def view_photo(pj: Project, photo: str, crop: list[float] | None = None, max_size: int = 1400, grid: bool = True) -> ToolResult:
    """Look at a photo or a crop [x0, y0, x1, y1] of it, with a grid labelled in photo pixels (to
    read the pixel positions of corners for calibrate_photo and locate_on_photo)."""
    ws = Sources(pj)
    img = ws.photo_image(photo)
    x0, y0, x1, y1 = _crop_box(img, crop)
    vis, s = _fit(img[y0:y1, x0:x1].copy(), max_size, zoom=bool(crop))
    if grid:
        vis = _draw_grid(vis, x0, y0, s)
    path = ws.view(photo, vis, jpeg=True)
    return ToolResult(
        f"{photo} crop=({x0},{y0},{x1},{y1}) of {img.shape[1]}x{img.shape[0]} shown at {s:.2f}x; grid labels are photo px", [path]
    )


def calibrate_photo(
    pj: Project,
    photo: str,
    points: list[list[float]],
    labels: list[str] | None = None,
    free_z: list[int] | None = None,
    focal_35mm: float | None = None,
) -> ToolResult:
    """Find the camera of a photo from points you can see in it and whose 3D position you know:
    each point is [u, v, x, y, z] = photo pixel and model metres (x east, y north, z up; e.g. a
    wall corner at the ground, the top corner of a window, the eaves end of a gable wall). Use at
    least 6, spread over the photo and NOT all in one plane (two facades, or ground + heights).
    The focal length is found too. free_z: indices of points whose plan position you know but not
    their height (a window head, an eave or ridge end): the z you give is a first guess, and the
    solved heights are reported, so a calibration can measure heights too (at least 2 points of known
    height, e.g. door thresholds at the floor, fix the datum). focal_35mm: the lens's 35 mm-equivalent
    focal length if known (phones ~26, drones ~24); it makes few or flat points far more stable. Replaces the photo's points; prints each point's error so you can fix
    a misread one, and returns the model drawn on the photo."""
    ws = Sources(pj)
    ph = ws.photo(photo)
    if len(points) < 4:
        raise ToolError("need at least 4 points (6+ recommended)")
    arr = np.asarray(points, dtype=np.float64)
    if arr.shape[1] != 5:
        raise ToolError("each point is [u, v, x, y, z]")
    labels = list(labels or [])
    labels += [f"p{i}" for i in range(len(labels), len(arr))]
    xyz = arr[:, 2:]
    planar = np.linalg.svd(xyz - xyz.mean(axis=0), compute_uv=False)[2] < 0.05 * max(1e-6, float(np.ptp(xyz, axis=0).max()))
    free = sorted({int(i) for i in free_z or []})
    if any(i < 0 or i >= len(arr) for i in free):
        raise ToolError(f"free_z indices must be 0..{len(arr) - 1}")
    fixed = [i for i in range(len(arr)) if i not in free]
    if free and (len(fixed) < 2 or 2 * len(arr) < (6 if focal_35mm else 7) + len(free) + 3):
        raise ToolError(
            "with free_z: need at least 2 points of known height, and more points overall (2 per point must exceed 10 + the free ones)"
        )
    f_fixed = f_from_35mm(focal_35mm, ph["size"]) if focal_35mm else None
    cam = solve_camera(arr[:, :2], xyz, tuple(ph["size"]), f_fixed)
    if free:
        cam, xyz = refine_free_z(arr[:, :2], xyz, free, cam, fix_f=bool(f_fixed))
        arr[:, 2:] = xyz
    proj, _ = _project(cam, xyz)
    res = np.linalg.norm(proj - arr[:, :2], axis=1)
    ph["points"] = [{"px": [float(a), float(b)], "xyz": [float(c) for c in r[2:]], "label": lab, "error_px": round(float(e), 1)}
                    for (a, b, *_), r, lab, e in zip(arr.tolist(), arr, labels, res, strict=True)]  # fmt: skip
    ph["camera"] = cam
    ws.save()
    diag = max(ph["size"])
    lines = [f"{photo}: camera at {[round(v, 2) for v in cam['position']]} (x, y, z m), hfov {cam['hfov_deg']:.1f} deg "
             f"({f_to_35mm(cam['f'], ph['size']):.0f} mm equiv.{', fixed' if f_fixed else ''}), "
             f"error {cam['rms_px']:.1f} px rms ({cam['rms_px'] / diag * 100:.2f}% of the photo)"]  # fmt: skip
    med = float(np.median(res))
    for i, (p, e) in enumerate(zip(ph["points"], res, strict=True)):
        flag = "   <-- check this one" if e > max(3 * med, 0.006 * diag) else ""
        solved = f" (z solved: {p['xyz'][2]:.3f})" if i in free else ""
        if i in free:
            p["z_solved"] = True
        lines.append(f"  [{i}] {p['label']}: px {p['px']} xyz {[round(v, 3) for v in p['xyz']]}{solved} error {e:.1f} px{flag}")
    if planar:
        lines.append("  warning: the points are nearly in one plane, so the focal length is weakly determined; add points off that plane")
    res2 = project_model(pj, photo)
    return ToolResult("\n".join(lines) + "\n" + res2.text, res2.images)


def _raster(cam: dict, parts, scale: float, shape: tuple[int, int] | None = None) -> tuple[np.ndarray, np.ndarray, list]:
    """Z-buffer render of the model's parts with a photo's camera: (part index per pixel or -1,
    face normal per pixel, part list). scale = output px per photo px."""
    H, W = shape or (int(cam["height"] * scale), int(cam["width"] * scale))
    zbuf = np.full((H, W), np.inf, dtype=np.float32)
    ids = np.full((H, W), -1, dtype=np.int32)
    nrm = np.zeros((H, W, 3), dtype=np.float32)
    keep = [p for p in parts if p.kind != "ground"]
    ground = next((p for p in parts if p.kind == "ground"), None)
    if ground is not None and len(ground.triangles()):
        # the ground as an infinite plane (its mesh is too coarse to clip): hides the basement
        gz = float(ground.triangles()[:, :, 2].max())
        R, _ = cv2.Rodrigues(np.asarray(cam["rvec"], dtype=np.float64))
        cz = float(cam["position"][2])
        if cz > gz:
            xs, ys = np.meshgrid((np.arange(W) + 0.5) / scale, (np.arange(H) + 0.5) / scale)
            dz = R.T[2, 0] * (xs - cam["cx"]) / cam["f"] + R.T[2, 1] * (ys - cam["cy"]) / cam["f"] + R.T[2, 2]
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (gz - cz) / dz
            zbuf[:] = np.where(t > 0, t, np.inf).astype(np.float32)
    for pi, part in enumerate(keep):
        tris = part.triangles()
        if not len(tris):
            continue
        uv, z = _project(cam, tris.reshape(-1, 3))
        uv, z = uv.reshape(-1, 3, 2) * scale, z.reshape(-1, 3)
        n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
        for t in np.nonzero((z > 0.1).all(axis=1))[0]:
            p = uv[t]
            xmin, xmax = max(0, int(np.floor(p[:, 0].min()))), min(W - 1, int(np.ceil(p[:, 0].max())))
            ymin, ymax = max(0, int(np.floor(p[:, 1].min()))), min(H - 1, int(np.ceil(p[:, 1].max())))
            if xmin > xmax or ymin > ymax:
                continue
            (x0, y0), (x1, y1), (x2, y2) = p
            den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(den) < 1e-9:
                continue
            xs, ys = np.meshgrid(np.arange(xmin, xmax + 1) + 0.5, np.arange(ymin, ymax + 1) + 0.5)
            a = ((y1 - y2) * (xs - x2) + (x2 - x1) * (ys - y2)) / den
            b = ((y2 - y0) * (xs - x2) + (x0 - x2) * (ys - y2)) / den
            c = 1 - a - b
            inside = (a >= -1e-4) & (b >= -1e-4) & (c >= -1e-4)
            if not inside.any():
                continue
            iz = a / z[t, 0] + b / z[t, 1] + c / z[t, 2]  # 1/z is linear in screen space
            depth = np.where(inside, 1 / np.maximum(iz, 1e-9), np.inf).astype(np.float32)
            sub = zbuf[ymin : ymax + 1, xmin : xmax + 1]
            win = depth < sub
            sub[win] = depth[win]
            ids[ymin : ymax + 1, xmin : xmax + 1][win] = pi
            nrm[ymin : ymax + 1, xmin : xmax + 1][win] = n[t]
    return ids, nrm, keep


KIND_BGR = {"roof": (0, 140, 255), "wall": (255, 220, 0), "window": (80, 255, 80), "door": (80, 255, 80), "panel": (255, 0, 255)}


def project_model(
    pj: Project,
    photo: str,
    opacity: float = 0.0,
    crop: list[float] | None = None,
    max_size: int = 1400,
    labels: bool = True,
    grid: bool = True,
) -> ToolResult:
    """The model drawn on a calibrated photo with hidden lines removed: outlines and creases of
    roofs (orange), walls (cyan), windows and doors (green), with the calibration points (green
    circle = clicked, red = where the model puts it). opacity > 0 also fills the model faces.
    Where outlines miss the photo's edges, the model (or a calibration point) is off."""
    from torins_core import geometry

    ws = Sources(pj)
    cam = _need_camera(ws, photo)
    img = ws.photo_image(photo)
    scale = min(1.0, max_size / max(img.shape[:2]))
    if scale < 1:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    parts = geometry.build(pj.load())
    ids, nrm, keep = _raster(cam, parts, scale, img.shape[:2])
    H, W = ids.shape
    edge = np.zeros((H, W), dtype=bool)
    for dy, dx in ((0, 1), (1, 0)):
        a_id, b_id = ids[: H - dy, : W - dx], ids[dy:, dx:]
        a_n, b_n = nrm[: H - dy, : W - dx], nrm[dy:, dx:]
        crease = (a_n * b_n).sum(axis=2) < math.cos(math.radians(25))
        e = (a_id != b_id) | ((a_id >= 0) & crease)
        edge[: H - dy, : W - dx] |= e
    vis = img.copy()
    kinds = np.array([p.kind for p in keep] + ["none"])
    if opacity > 0:
        fill = vis.copy()
        for k, col in KIND_BGR.items():
            fill[(ids >= 0) & (kinds[ids] == k)] = col
        vis = cv2.addWeighted(fill, opacity, vis, 1 - opacity, 0)
    edge = cv2.dilate(edge.astype(np.uint8), np.ones((2, 2), np.uint8)).astype(bool)
    owner = ids.copy()
    owner[owner < 0] = np.roll(ids, 1, axis=1)[owner < 0]
    for k in ("wall", "panel", "window", "door", "roof"):
        col = KIND_BGR[k]
        vis[edge & (owner >= 0) & (kinds[owner] == k)] = col
    vis[edge & ((owner < 0) | ~np.isin(kinds[owner], list(KIND_BGR)))] = (255, 255, 255)
    for p in ws.photo(photo).get("points", []):
        a = tuple(int(round(v * scale)) for v in p["px"])
        b = tuple(int(round(v * scale)) for v in _project(cam, np.array([p["xyz"]]))[0][0])
        cv2.line(vis, a, b, (0, 0, 255), 2)
        cv2.circle(vis, a, 6, (0, 255, 0), 2)
        cv2.circle(vis, b, 3, (0, 0, 255), -1)
        if labels:
            cv2.putText(vis, p["label"], (a[0] + 8, a[1] - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1, cv2.LINE_AA)
    x0, y0, x1, y1 = _crop_box(vis, [v * scale for v in crop] if crop else None)
    sub = vis[y0:y1, x0:x1]
    path = ws.view(f"{photo}_model", _draw_grid(sub, int(x0 / scale), int(y0 / scale), scale) if grid else sub, jpeg=True)
    return ToolResult(f"model on {photo} (orange roofs, cyan walls, green openings; grid labels are photo px)", [path])


PLANE_HELP = "plane: 'x=1.5' | 'y=-0.3' | 'z=0' | 'wall:ID' (the wall's face towards the camera) | 'model' (the first model surface hit)"


def _plane(pj: Project, plane: str, cam: dict) -> tuple[np.ndarray, float, str] | None:
    """(normal, offset, description) for n·p = d, or None for 'model'."""
    plane = plane.strip()
    if plane == "model":
        return None
    if plane[:2] in ("x=", "y=", "z="):
        n = np.zeros(3)
        n["xyz".index(plane[0])] = 1
        return n, float(plane[2:]), plane
    if plane.startswith("wall:"):
        from torins_core.edit import _find

        coll, w, _lv = _find(pj.load(), plane[5:])
        if coll != "walls":
            raise ToolError(f"{plane[5:]} is not a wall")
        a, b = np.asarray(w["start"], float), np.asarray(w["end"], float)
        d = (b - a) / np.linalg.norm(b - a)
        n = np.array([-d[1], d[0], 0.0])
        t = w.get("thickness", 0.24) / 2
        mid = np.array([*(a + b) / 2, 0.0])
        if n @ (np.asarray(cam["position"]) - mid) < 0:
            n = -n
        return n, float(n @ mid + t), f"{plane} face"
    raise ToolError(PLANE_HELP)


def _hit_model(pj: Project, o: np.ndarray, d: np.ndarray) -> tuple[np.ndarray, str] | None:
    from torins_core import geometry

    best = None
    for part in geometry.build(pj.load()):
        if part.kind == "ground":
            continue
        tris = part.triangles()
        if not len(tris):
            continue
        v0, e1, e2 = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
        pv = np.cross(d, e2)
        det = (e1 * pv).sum(1)
        ok = np.abs(det) > 1e-9
        inv = np.where(ok, 1 / np.where(ok, det, 1), 0)
        tv = o - v0
        u = (tv * pv).sum(1) * inv
        qv = np.cross(tv, e1)
        v = (qv @ d) * inv
        t = (e2 * qv).sum(1) * inv
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0.05)
        if hit.any():
            tt = float(t[hit].min())
            if best is None or tt < best[0]:
                best = (tt, part.name)
    return (o + d * best[0], best[1]) if best else None


def locate_on_photo(pj: Project, photo: str, points_px: list[list[float]], plane: str = "model") -> ToolResult:
    """3D positions of photo pixels on a calibrated photo: the ray through each pixel meets a plane.
    plane: 'x=1.5' | 'y=-0.3' | 'z=0' | 'wall:ID' (that wall's face towards the camera) | 'model'
    (the first model surface the ray hits; also tells which element). E.g. the ridge end of a gable
    on the gable wall's plane gives the ridge height. Use two photos and triangulate when there is
    no known plane."""
    ws = Sources(pj)
    cam = _need_camera(ws, photo)
    pl = _plane(pj, plane, cam)
    out = []
    for uv in points_px:
        o, d = _ray(cam, uv)
        if pl is None:
            hit = _hit_model(pj, o, d)
            out.append(f"px {uv} -> {[round(float(v), 3) for v in hit[0]]} on {hit[1]}" if hit else f"px {uv} -> misses the model")
            continue
        n, off, desc = pl
        den = float(n @ d)
        if abs(den) < 1e-9:
            out.append(f"px {uv} -> parallel to {desc}")
            continue
        t = (off - float(n @ o)) / den
        if t <= 0:
            out.append(f"px {uv} -> {desc} is behind the camera")
            continue
        out.append(f"px {uv} -> {[round(float(v), 3) for v in o + d * t]} on {desc} ({t:.1f} m away)")
    return ToolResult("\n".join(out))


def triangulate(pj: Project, photo_a: str, px_a: list[float], photo_b: str, px_b: list[float]) -> ToolResult:
    """The 3D point seen at px_a in one calibrated photo and px_b in another (the closest point of
    the two rays), and how far apart the rays pass (a large gap = not the same point, or a poor
    calibration)."""
    ws = Sources(pj)
    oa, da = _ray(_need_camera(ws, photo_a), px_a)
    ob, db = _ray(_need_camera(ws, photo_b), px_b)
    w0 = oa - ob
    a, b, c, d, e = da @ da, da @ db, db @ db, da @ w0, db @ w0
    den = a * c - b * b
    if den < 1e-9:
        raise ToolError("the two rays are parallel")
    s, t = (b * e - c * d) / den, (a * e - b * d) / den
    pa, pb = oa + da * s, ob + db * t
    angle = math.degrees(math.acos(min(1.0, abs(float(da @ db)))))
    mid = (pa + pb) / 2
    return ToolResult(f"point {[round(float(v), 3) for v in mid]} (rays {np.linalg.norm(pa - pb):.3f} m apart, {angle:.0f} deg between them"
                      + ("; a small angle makes depth uncertain" if angle < 8 else "") + ")")  # fmt: skip


GUIDE = """\
Extracting a house from its plans and photos (all local; the files stay in the house folder).

1. add_sources with the plan PDFs/scans and the photos; look at the contact sheets. note_source
   what each page/photo shows: which pages are floor plans of which level (KG/Keller = basement,
   EG = ground, OG/DG = upper/attic), sections (Schnitt) with heights, area lists.
2. normalize_page each floor plan so all levels share one orientation (same facade the same way).
3. calibrate_scale with dimension lines along both axes (the dimensions are the truth; German
   plans write 3,51⁵ = 3.515 m, 36⁵ = 0.365 m). The scale should be a standard one (1:50, 1:100).
4. set_origin on every level page at the same physical corner, with its level_id.
5. Read walls: view_page crops (grid = page px), profile across walls for faces and thickness,
   detect_walls for candidates, convert px -> m. Exterior 36.5/30/24 cm, interior 17.5/11.5 cm.
6. write_model with the complete model (walls as centre lines + thickness, openings on walls,
   rooms as polygons; levels share one frame). Check every level with overlay_plan and fix what
   does not sit on the ink (update_element, move_wall_point). The user sees the overlay live
   and can drag wall corners there too.
7. Heights from sections; roofs with add_roof; stairs with add_stair + fit_stair_well.
8. Photos: calibrate_photo with 6+ points of known 3D position (ground corners at z=0, eaves
   and window corners whose heights you know), not all in one plane. Check project_model: the
   outlines should sit on the photo's edges. Then measure what plans don't show with
   locate_on_photo (e.g. the ridge on the gable wall plane) or triangulate between two photos,
   and fit roof parameters (update_element ridge_z / eave_z / pitch_deg). Re-calibrate after
   big changes, then check again.
9. Record assumptions (source / confidence fields, meta.notes) and say what is uncertain."""


def extraction_guide(pj: Project) -> ToolResult:
    """How to extract a house from plans and photos with these tools, step by step. Read it before
    starting an extraction or photo fit."""
    return ToolResult(GUIDE)


EXTRACT_TOOLS = {
    f.__name__: f
    for f in (
        extraction_guide,
        add_sources,
        list_sources,
        note_source,
        view_page,
        normalize_page,
        calibrate_scale,
        clear_calibrations,
        set_origin,
        convert,
        measure,
        profile,
        detect_walls,
        overlay_plan,
        write_model,
        read_model,
        move_wall_point,
        view_photo,
        calibrate_photo,
        project_model,
        locate_on_photo,
        triangulate,
    )
}
