"""Extraction: read plans and photos into the house model. The agent drives these tools.

Plans (PDF or scans) become pages; each page is normalised (rotated upright, deskewed),
calibrated (px per metre from dimension lines) and given an origin and a level. From then on it
also exists as a standard sheet: the drawing in the house's own frame at 100 px per metre.
Photos get a camera from points whose 3D position is known (solvePnP with the focal length
searched), and then the model can be drawn on them, and pixels can be turned back into 3D points
(on a plane, on the model, or from two photos). The tools measure and check; the agent reads and
decides.

State lives in the house folder and in its history (one undo stack with the model):

    sources/plans/, sources/photos/   the originals (copied in by add_sources; committed)
    extraction/sources.json           documents, pages, photos, facts, calibrations, cameras (committed)
    extraction/pages/, norm/, std/    rasterised, normalised and standard plan pages
    extraction/photos/                JPEGs of photos a browser cannot show (HEIC, TIFF)
    .torins/views/                    images made for the agent (a cache: the newest 50)

The four extraction image folders are derived: git ignores them and refresh_derived makes them
again from the originals and the state. Each image has a ``.key`` file beside it that names the
inputs it was made from, so an image that no longer fits the state (after an undo) is noticed.

Page -> model coordinates: x_m = (px - origin_x) / px_per_m_x, y_m = -(py - origin_y) / px_per_m_y.
Standard sheet -> model:   x_m = (px - origin_x) / 100,        y_m = -(py - origin_y) / 100.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np

from torins_core.project import SOURCES, Project
from torins_core.tools import ToolError, ToolResult


class _LazyCv2:
    """cv2, imported on first use: photo and page work is rare, and importing OpenCV costs ~10 ms
    that the sidecar would otherwise pay at startup."""

    def __getattr__(self, name: str):
        import cv2

        return getattr(cv2, name)


cv2 = _LazyCv2()


HEIF_EXT = {".heic", ".heif"}
# file names that say "floor plan" (en/de/fr/es/it/nl): such an image is a plan, however colourful
PLAN_NAME = re.compile(r"(?i)(floor.?plan|grundriss|lageplan|schnitt|ansicht|plan.?de|plano|pianta|plattegrond|^plan\b|\bplan$)")
RASTER_EXT = {".png", ".tif", ".tiff", ".bmp", ".jpg", ".jpeg", ".webp", ".avif"} | HEIF_EXT
SOURCE_EXT = RASTER_EXT | {".pdf"}
SOURCE_KINDS = "PDF, PNG, JPEG, TIFF, BMP, WebP, HEIC"
NOT_IN_BROWSER = HEIF_EXT | {".tif", ".tiff"}  # Chromium cannot show these: such a photo gets a JPEG to display
DERIVED = ("pages", "norm", "std", "photos")
VIEWS_KEPT = 50
STD_PX_PER_M = 100
STD_MAX_PX = 64_000_000
PAGE_TYPES = ("floor_plan", "section", "elevation", "site_plan", "detail", "text", "other")
PHOTO_TYPES = ("facade", "aerial", "interior", "other")
FACINGS = ("N", "E", "S", "W")
CALIBRATION = ("px_per_m", "px_per_m_x", "px_per_m_y", "calibrations")


# --------------------------------------------------------------------------- workspace


class Sources:
    def __init__(self, pj: Project):
        self.pj = pj
        self.dir = pj.root / "extraction"
        self.views = pj.root / ".torins" / "views"
        for d in (*(self.dir / n for n in DERIVED), self.views, pj.root / "sources" / "plans", pj.root / "sources" / "photos"):
            d.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "sources.json"
        self.state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        for k in ("documents", "pages", "photos"):
            self.state.setdefault(k, [] if k == "documents" else {})
        # older state: documents were known by their place in the list, ids came from len()
        for i, d in enumerate(self.state["documents"]):
            d.setdefault("id", f"d{i}")
        used = {"doc": [int(d["id"][1:]) for d in self.state["documents"]] + [p["doc"] for p in self.state["pages"].values()]}
        used["photo"] = [int(k[2:]) for k in self.state["photos"] if k[2:].isdigit()]
        nxt = self.state.setdefault("next", {})
        for k, ids in used.items():
            nxt[k] = max(nxt.get(k, 0), 1 + max(ids, default=-1))

    def save(self, message: str | None = None, files: list[str] | None = None, baseline: bool = False) -> None:
        """Write the state. With a message it is also committed (one undo step; ``baseline``: recorded,
        but not a step), together with the originals in ``files`` that were added or deleted."""
        if message:  # a state that was never committed (an older project) must not become part of this step
            self.pj.commit_files("Record sources", [SOURCES], baseline=True)
        self.path.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
        if message:
            self.pj.commit_files(message, [SOURCES, *(files or [])], baseline=baseline)

    def take(self, kind: str) -> int:
        """The next free document or photo number; numbers are never given out twice."""
        n = self.state["next"][kind]
        self.state["next"][kind] = n + 1
        return n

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

    def document(self, n: int) -> dict:
        d = next((d for d in self.state["documents"] if d["id"] == f"d{n}"), None)
        if d is None:
            raise ToolError(f"unknown document d{n}")
        return d

    def source(self, sid: str) -> dict:
        d = self.state["pages"].get(sid) or self.state["photos"].get(sid)
        if d is None:
            ids = [*self.state["pages"], *self.state["photos"]]
            raise ToolError(f"unknown source {sid!r}; sources: {', '.join(ids) or 'none (add_sources first)'}")
        return d

    def norm_image(self, pid: str) -> np.ndarray:
        p = self.page(pid)
        _ensure_page(self, pid, std=False)
        img = cv2.imread(str(self.pj.root / (p.get("norm") or p["raw"])), cv2.IMREAD_GRAYSCALE)
        if img is None:
            raise ToolError(f"cannot read page {pid}")
        return img

    def photo_image(self, pid: str) -> np.ndarray:
        ph = self.photo(pid)
        _ensure_photo(self, pid)
        img = _read_image(self.pj.root / ph["file"])
        if img is None:
            raise ToolError(f"cannot read photo {pid}")
        return img

    def view(self, name: str, img: np.ndarray, jpeg: bool = False) -> Path:
        old = sorted((p for p in self.views.iterdir() if p.is_file()), key=lambda p: (_mtime(p), p.name))
        n = 1 + max((int(h) for h in (p.name.split("_")[0] for p in old) if h.isdigit()), default=0)
        path = self.views / f"{n:04d}_{name}.{'jpg' if jpeg else 'png'}"
        cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 88] if jpeg else [])
        for p in old[: max(0, len(old) + 1 - VIEWS_KEPT)]:
            p.unlink(missing_ok=True)
        return path


def _mtime(p: Path) -> int:
    try:
        return p.stat().st_mtime_ns
    except OSError:  # removed meanwhile by another process
        return 0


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


def _draw_grid_m(vis: np.ndarray, left_m: float, top_m: float, px_per_m: float, step: float | None = None) -> np.ndarray:
    """Grid lines with labels in model metres (x east, y north) on a standard sheet; the axes are thicker."""
    h, w = vis.shape[:2]
    step = step or next((s for s in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50) if s * px_per_m >= 60), 100)
    color = (255, 140, 0)
    k = math.ceil(left_m / step - 1e-9)
    while (X := int(round((k * step - left_m) * px_per_m))) < w:
        cv2.line(vis, (X, 0), (X, h), color, 1 if k else 2)
        cv2.putText(vis, f"{k * step:g}", (X + 2, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (200, 60, 0), 1, cv2.LINE_AA)
        k += 1
    k = math.floor(top_m / step + 1e-9)
    while (Y := int(round((top_m - k * step) * px_per_m))) < h:
        cv2.line(vis, (0, Y), (w, Y), color, 1 if k else 2)
        cv2.putText(vis, f"{k * step:g}", (2, Y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (200, 60, 0), 1, cv2.LINE_AA)
        k -= 1
    return vis


def _colour_mask(ws, page: str, box, colour: str, tol: float) -> np.ndarray:
    """255 where the page (in colour) is within tol (CIELAB distance) of colour, inside box."""
    img = _colour_page(ws, page)
    if colour.strip().lower() == "auto":
        colour = _wall_colour(img)
    c = colour.strip().lstrip("#")
    if len(c) != 6:
        raise ToolError(f"wall_color must be #rrggbb, got {colour!r}")
    x0, y0, x1, y1 = box
    lab = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2LAB).astype(np.float32)
    ref = cv2.cvtColor(np.array([[[int(c[4:6], 16), int(c[2:4], 16), int(c[0:2], 16)]]], np.uint8), cv2.COLOR_BGR2LAB).astype(np.float32)[
        0, 0
    ]
    # OpenCV's 8-bit Lab: L scaled to 0..255, a/b offset by 128; bring L back to 0..100
    d = np.sqrt(((lab[..., 0] - ref[0]) * 100 / 255) ** 2 + (lab[..., 1] - ref[1]) ** 2 + (lab[..., 2] - ref[2]) ** 2)
    return ((d <= tol) * 255).astype(np.uint8)


def _colour_page(ws, page: str) -> np.ndarray:
    """The page in colour, in the same frame as its (grey) normalized image: the original turned
    and deskewed the same way."""
    p = ws.page(page)
    img = cv2.imread(str(ws.pj.root / p["raw"]), cv2.IMREAD_COLOR)
    if img is None:
        raise ToolError(f"cannot read page {page} in colour")
    if p.get("norm"):
        img = _upright(img, p.get("rotate", 0), p.get("skew_deg", 0.0))
    ref = ws.norm_image(page).shape[:2]
    if img.shape[:2] != ref:  # the normalized page may be stored smaller than the original
        img = cv2.resize(img, (ref[1], ref[0]), interpolation=cv2.INTER_AREA)
    return img


def _auto_colour(ws, page: str, wall_color: str) -> tuple[str, str]:
    """The wall colour a tool should use, and a note for its answer. Empty wall_color on a page in
    colour (an estate-agent plan with furniture, plants and lawn) means "auto": the greyscale
    detector would take all of those for walls. wall_color="none" keeps greyscale."""
    w = wall_color.strip().lower()
    if w == "none":
        return "", ""
    if w and w != "auto":
        return wall_color, ""
    try:
        img = _colour_page(ws, page)
    except ToolError:
        return "", ""
    if not w:
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        ink = (hsv[..., 2] < 200) & (hsv[..., 2] > 25)  # what is drawn (not the paper, not black)
        coloured = ink & (hsv[..., 1] > 50)
        if coloured.mean() < 0.005 or coloured.sum() < 0.25 * max(1, ink.sum()):  # black and white: greyscale works
            return "", ""
    c = _wall_colour(img)
    why = "the page is in colour, so " if not w else ""
    return c, f"({why}walls are pixels near {c}, the most common dark colour: wall_color='{c}' to adjust, 'none' for greyscale)"


def _wall_colour(img: np.ndarray) -> str:
    """The walls' fill on a coloured plan: the most common dark colour (walls are the largest dark
    area; furniture, text and plants are smaller or lighter). #rrggbb."""
    q = (img // 16).reshape(-1, 3)
    dark = q[q.mean(axis=1) < 10]
    if not len(dark):
        return "#000000"
    vals, counts = np.unique(dark, axis=0, return_counts=True)
    b, g, r = (int(v) * 16 + 8 for v in vals[int(np.argmax(counts))])
    return f"#{r:02x}{g:02x}{b:02x}"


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


# --------------------------------------------------------------------------- files


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _pil_open(path: Path):
    from PIL import Image

    if path.suffix.lower() in HEIF_EXT:
        import pillow_heif

        pillow_heif.register_heif_opener()
    return Image.open(path)


def _read_image(path: Path) -> np.ndarray | None:
    """An image file as upright BGR pixels (None: unreadable). cv2.imread turns JPEG, PNG and WebP
    by their EXIF orientation itself; HEIC/HEIF and what cv2 cannot read go through Pillow."""
    if path.suffix.lower() not in HEIF_EXT:
        img = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if img is not None:
            return img
    try:
        from PIL import ImageOps

        with _pil_open(path) as im:
            return cv2.cvtColor(np.asarray(ImageOps.exif_transpose(im).convert("RGB")), cv2.COLOR_RGB2BGR)
    except (ImportError, OSError, ValueError, SyntaxError):
        return None


def _focal_35mm(path: Path) -> float | None:
    """The 35 mm-equivalent focal length a camera wrote into the file (EXIF FocalLengthIn35mmFilm)."""
    try:
        with _pil_open(path) as im:
            v = im.getexif().get_ifd(0x8769).get(0xA405)
        return float(v) if v and float(v) > 0 else None
    except (ImportError, OSError, ValueError, SyntaxError, TypeError):
        return None


def looks_like_plan(img: np.ndarray) -> bool:
    """A drawing rather than a photo of the house: mostly bright and flat paper, some dark ink,
    hardly any colour (measured against the paper, so yellowed sheets and warm light still count
    as paper)."""
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    img, _ = _fit(img, 800)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.int16)
    paper = float(np.median(gray))
    if paper < 140:
        return False
    on_paper = np.abs(gray - paper) <= 40
    ink = float((gray < paper - 70).mean())
    if on_paper.mean() < 0.6 or not 0.002 <= ink <= 0.35:
        return False
    # paper is flat; light walls, tiles and sky have shading (scans >= 0.8, phone photos of plans
    # about 0.5-0.6, a white-tiled bathroom 0.3)
    if float((np.abs(gray - paper) <= 15).mean()) < 0.45:
        return False
    balanced = img.astype(np.float32) * (paper / np.maximum(np.median(img[on_paper], axis=0), 1.0))
    return float((np.ptp(balanced, axis=2) > 50).mean()) < 0.15


def guess_kind(path: Path) -> str | None:
    """plan | photo for a file by what it holds, None when it cannot be read: a PDF is a plan, an
    image is judged by looks_like_plan (on a half-size read, which is all the rule needs)."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        return "plan"
    if ext not in RASTER_EXT:
        return None
    if PLAN_NAME.search(path.stem):  # a coloured estate-agent plan looks like a photo to looks_like_plan
        return "plan"
    img = cv2.imread(str(path), cv2.IMREAD_REDUCED_COLOR_2) if ext not in HEIF_EXT else None
    if img is None:
        img = _read_image(path)
    if img is None:
        return None
    return "plan" if looks_like_plan(img) else "photo"


def source_files(folder: Path, limit: int = 500) -> tuple[list[Path], bool]:
    """The plans and photos inside a folder: recursive, sorted, without hidden files and without
    other houses' folders. Returns (files, whether there were more than ``limit``)."""
    out: list[Path] = []
    for here, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not Path(here, d, "house.json").exists())
        for n in sorted(names):
            if not n.startswith(".") and Path(n).suffix.lower() in SOURCE_EXT:
                if len(out) >= limit:
                    return out, True
                out.append(Path(here, n))
    return out, False


def _store(pj: Project, src: Path, sha: str, folder: str) -> str:
    """Copy an original into the house folder. Another file of the same name is kept as "name (2).pdf"."""
    d = pj.root / "sources" / folder
    dest, n = d / src.name, 1
    while dest.exists() and _sha1(dest) != sha:
        n += 1
        dest = d / f"{src.stem} ({n}){src.suffix}"
    if not dest.exists():
        shutil.copy2(src, dest)
    return dest.relative_to(pj.root).as_posix()


def _original(ph: dict) -> str:
    return ph.get("original") or ph["file"]


def _known(ws: Sources) -> dict[str, str]:
    """sha1 of every original -> what it was added as. Fills in hashes that an older state lacks."""
    out = {}
    for d in ws.state["documents"]:
        f = ws.pj.root / d["file"]
        if "sha1" not in d and f.is_file():
            d["sha1"] = _sha1(f)
        if d.get("sha1"):
            out[d["sha1"]] = f"{d['id']}{'p1' if d.get('pages') == 1 else ''} ({f.name})"
    for pid, ph in ws.state["photos"].items():
        f = ws.pj.root / _original(ph)
        if "sha1" not in ph and f.is_file():
            ph["sha1"] = _sha1(f)
        if ph.get("sha1"):
            out[ph["sha1"]] = f"{pid} ({f.name})"
    return out


def _restore_original(pj: Project, rel: str) -> bool:
    """Bring back an original that was deleted (remove_source with delete_file, then undo) from the history."""
    for entry in pj.repo.get_walker(include=[pj.repo.head()]):
        blob = pj._blob(entry.commit.id, rel)
        if blob is not None:
            f = pj.root / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(blob)
            pj.commit_files(f"Restore {Path(rel).name}", [rel], baseline=True)
            return True
    return False


# --------------------------------------------------------------------------- derived images


def _key(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def _key_file(path: Path) -> Path:
    return path.with_name(path.name + ".key")


def _stamp(path: Path, key: str) -> None:
    _key_file(path).write_text(key, encoding="utf-8")


def _fresh(path: Path, key: str) -> bool:
    """The derived image is there and was made from the inputs ``key`` stands for. One without a
    stamp (from before there were stamps) is taken as it is."""
    if not path.exists():
        return False
    k = _key_file(path)
    if not k.exists():
        _stamp(path, key)
        return True
    return k.read_text(encoding="utf-8") == key


def _unlink(root: Path, *rels: str | None) -> None:
    for rel in rels:
        if rel:
            (root / rel).unlink(missing_ok=True)
            _key_file(root / rel).unlink(missing_ok=True)


def _raw_key(ws: Sources, p: dict) -> str:
    return _key(ws.document(p["doc"])["file"], p["index"], p.get("dpi"), p.get("rectify"))


def _norm_key(ws: Sources, p: dict) -> str:
    return _key(_raw_key(ws, p), p.get("rotate", 0), p.get("skew_deg", 0.0)) if p.get("norm") else _raw_key(ws, p)


def _std_key(ws: Sources, p: dict) -> str:
    return _key(_norm_key(ws, p), p["px_per_m_x"], p["px_per_m_y"], p["origin_px"], STD_PX_PER_M)


def _pdf_open(path: Path):
    """A PDF document (pypdfium2): len() pages, [i] a page."""
    import pypdfium2 as pdfium

    return pdfium.PdfDocument(path)


def _pdf_page(pg, dpi: int) -> np.ndarray:
    """A PDF page rasterised at dpi, as a BGR image."""
    bmp = pg.render(scale=dpi / 72, fill_color=(255, 255, 255, 255))  # pdfium's native order: BGR(x)
    a = bmp.to_numpy()
    if a.ndim == 2:
        return cv2.cvtColor(a, cv2.COLOR_GRAY2BGR)
    a = np.ascontiguousarray(a[..., :3])
    return a[..., ::-1].copy() if bmp.mode.startswith("RGB") else a


def _pdf_text(pg) -> str:
    tp = pg.get_textpage()
    try:
        return tp.get_text_range()
    finally:
        tp.close()


def _original_page(ws: Sources, pid: str, pdfs: dict | None = None) -> np.ndarray:
    """A page as its original gives it: the PDF page rasterised at the page's dpi, or the scan."""
    p = ws.page(pid)
    d = ws.document(p["doc"])
    src = ws.pj.root / d["file"]
    if not src.is_file():
        raise ToolError(f"the original {d['file']} of {pid} is missing")
    if src.suffix.lower() == ".pdf":
        pdfs = {} if pdfs is None else pdfs
        if d["file"] not in pdfs:
            pdfs[d["file"]] = _pdf_open(src)
        return _pdf_page(pdfs[d["file"]][p["index"] - 1], p.get("dpi") or 200)
    img = _read_image(src)
    if img is None:
        raise ToolError(f"cannot read {d['file']}")
    return img


def _order_quad(pts: np.ndarray) -> np.ndarray:
    """Four corners as top-left, top-right, bottom-right, bottom-left."""
    c = pts.mean(axis=0)
    pts = pts[np.argsort(np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0]))]  # clockwise on screen
    return np.roll(pts, -int(np.argmin(pts.sum(axis=1))), axis=0)


def _quad_h(corners, size) -> np.ndarray:
    """Homography that takes the quad's corners to the corners of a size[0] x size[1] image."""
    w, h = size
    return cv2.getPerspectiveTransform(
        np.array(corners, np.float32), np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], np.float32)
    )


def _write_raw(ws: Sources, pid: str, img: np.ndarray) -> np.ndarray:
    """Store a page's raster (rectified if the page asks for it; the unrectified one beside it)."""
    p, root = ws.page(pid), ws.pj.root
    rc = p.get("rectify")
    if rc:
        cv2.imwrite(str(root / rc["from"]), img)
        img = cv2.warpPerspective(
            img, _quad_h(rc["corners"], rc["size"]), tuple(rc["size"]), flags=cv2.INTER_LINEAR, borderValue=(255,) * 3
        )
    cv2.imwrite(str(root / p["raw"]), img)
    _stamp(root / p["raw"], _raw_key(ws, p))
    return img


# cv2.ROTATE_90_CLOCKWISE, ROTATE_180, ROTATE_90_COUNTERCLOCKWISE as numbers: naming them here would
# import OpenCV when this module loads, which the lazy cv2 above is there to avoid
ROTATIONS = {0: None, 90: 0, 180: 1, 270: 2}


def _skew_matrix(size: tuple[int, int], angle: float) -> np.ndarray:
    return cv2.getRotationMatrix2D((size[0] / 2, size[1] / 2), angle, 1.0)


def _upright(raw: np.ndarray, rotate: int, skew_deg: float) -> np.ndarray:
    img = raw if ROTATIONS[rotate] is None else cv2.rotate(raw, ROTATIONS[rotate])
    if abs(skew_deg) > 0.02:
        h, w = img.shape[:2]
        img = cv2.warpAffine(img, _skew_matrix((w, h), skew_deg), (w, h), flags=cv2.INTER_LINEAR, borderValue=255)
    return img


def _write_norm(ws: Sources, pid: str, raw: np.ndarray | None = None) -> None:
    p, root = ws.page(pid), ws.pj.root
    if raw is None:
        raw = cv2.imread(str(root / p["raw"]), cv2.IMREAD_GRAYSCALE)
    cv2.imwrite(str(root / p["norm"]), _upright(raw, p.get("rotate", 0), p.get("skew_deg", 0.0)))
    _stamp(root / p["norm"], _norm_key(ws, p))


def _flatten(gray: np.ndarray) -> np.ndarray:
    """Paper to white: divide by the local paper brightness (a max filter on a small copy takes the
    ink out), then lift what is nearly white to white."""
    h, w = gray.shape
    k = max(1, round(max(h, w) / 400))
    small = cv2.resize(gray, (max(1, w // k), max(1, h // k)), interpolation=cv2.INTER_AREA)
    bg = cv2.GaussianBlur(cv2.dilate(small, np.ones((15, 15), np.uint8)), (0, 0), 6)
    bg = np.maximum(bg, 0.6 * float(np.median(bg))).astype(np.uint8)  # a large black area is ink, not dark paper
    flat = cv2.divide(gray, cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR), scale=255)
    return cv2.LUT(flat, np.clip(np.arange(256) * (255 / 230), 0, 255).astype(np.uint8))


def _write_std(ws: Sources, pid: str) -> dict:
    """Resample the normalised page into the house frame (see standardize_page) and record it."""
    p, root = ws.page(pid), ws.pj.root
    flat = _flatten(ws.norm_image(pid))
    sx, sy = p["px_per_m_x"] / STD_PX_PER_M, p["px_per_m_y"] / STD_PX_PER_M  # page px per sheet px
    if min(sx, sy) <= 0:
        raise ToolError("the scale is not positive")
    ox, oy = p["origin_px"]
    ink = flat < 170
    cols, rows = np.nonzero(ink.sum(axis=0) >= 3)[0], np.nonzero(ink.sum(axis=1) >= 3)[0]  # lines count, specks do not
    h, w = flat.shape
    x0, x1, y0, y1 = (int(v) for v in ((cols[0], cols[-1], rows[0], rows[-1]) if len(cols) and len(rows) else (0, w - 1, 0, h - 1)))
    # the sheet in whole pixels of the house frame (100 px per metre from the origin), so that levels stack exactly
    X0, X1 = math.floor((x0 - ox) / sx) - STD_PX_PER_M, math.ceil((x1 - ox) / sx) + STD_PX_PER_M
    Y0, Y1 = math.floor((y0 - oy) / sy) - STD_PX_PER_M, math.ceil((y1 - oy) / sy) + STD_PX_PER_M
    W, H = X1 - X0 + 1, Y1 - Y0 + 1
    if W * H > STD_MAX_PX:
        raise ToolError(
            f"the drawing would cover {W / STD_PX_PER_M:.0f} x {H / STD_PX_PER_M:.0f} m, too much for a sheet at "
            f"{STD_PX_PER_M} px per metre (a misread scale? site plans stay as they are)"
        )
    if max(sx, sy) > 1.6:  # shrinking: soften first so thin lines survive
        flat = cv2.GaussianBlur(flat, (0, 0), sigmaX=0.35 * sx, sigmaY=0.35 * sy)
    to_page = np.array([[sx, 0, ox + X0 * sx], [0, sy, oy + Y0 * sy]], dtype=np.float64)
    out = cv2.warpAffine(flat, to_page, (W, H), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderValue=255)
    rel = f"extraction/std/{pid}.png"
    key = _std_key(ws, p)
    cv2.imwrite(str(root / rel), out)
    _stamp(root / rel, key)
    p["std"] = {"file": rel, "px_per_m": STD_PX_PER_M, "origin_px": [-X0, -Y0], "size": [W, H], "key": key}
    return p["std"]


def _drop_std(ws: Sources, p: dict) -> None:
    std = p.pop("std", None)
    if std:
        _unlink(ws.pj.root, std["file"])


def _auto_std(ws: Sources, pid: str) -> str:
    """Keep the standard sheet in step with its page: made again when the page has a scale and an
    origin, removed when not. Returns a line for the tool's answer."""
    p = ws.page(pid)
    if "px_per_m" not in p or "origin_px" not in p:
        _drop_std(ws, p)
        return ""
    try:
        std = _write_std(ws, pid)
    except ToolError as e:
        _drop_std(ws, p)
        return f"\n  no standard sheet: {e}"
    return f"\n  standard sheet made: {std['size'][0]}x{std['size'][1]} px at {STD_PX_PER_M} px per metre (view_page with standard=true)"


def _ensure_page(ws: Sources, pid: str, pdfs: dict | None = None, std: bool = True) -> list[str]:
    """Bring a page's derived images in line with the state. Returns the ones that were made again."""
    p, root = ws.page(pid), ws.pj.root
    made = []
    rc = p.get("rectify")
    if not _fresh(root / p["raw"], _raw_key(ws, p)) or (rc and not (root / rc["from"]).exists()):
        _write_raw(ws, pid, _original_page(ws, pid, pdfs))
        made.append(p["raw"])
    if p.get("norm") and not _fresh(root / p["norm"], _norm_key(ws, p)):
        _write_norm(ws, pid)
        made.append(p["norm"])
    if not std:
        return made
    if "px_per_m" not in p or "origin_px" not in p:
        _drop_std(ws, p)
    elif not (p.get("std") and _fresh(root / p["std"]["file"], _std_key(ws, p))):
        try:
            made.append(_write_std(ws, pid)["file"])
        except ToolError:
            _drop_std(ws, p)
    return made


def _write_display(ws: Sources, pid: str, img: np.ndarray) -> None:
    ph = ws.photo(pid)
    f = ws.pj.root / ph["file"]
    cv2.imwrite(str(f), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    _stamp(f, _key(_original(ph)))


def _ensure_photo(ws: Sources, pid: str) -> list[str]:
    """Make the JPEG of a photo whose original a browser cannot show, if it is missing or stale."""
    ph = ws.photo(pid)
    if ph["file"] == _original(ph) or _fresh(ws.pj.root / ph["file"], _key(_original(ph))):
        return []
    img = _read_image(ws.pj.root / _original(ph))
    if img is None:
        raise ToolError(f"cannot read the original {_original(ph)} of {pid}" + _heif_hint(Path(_original(ph))))
    _write_display(ws, pid, img)
    return [ph["file"]]


def _heif_hint(path: Path) -> str:
    if path.suffix.lower() not in HEIF_EXT:
        return ""
    try:
        import pillow_heif  # noqa: F401
    except ImportError:
        return " (HEIC needs the pillow-heif package, which is not installed)"
    return ""


def refresh_derived(pj: Project) -> list[str]:
    """Make every derived image that is missing or no longer fits the state: page rasters from the
    PDFs and scans, normalised pages, standard sheets, JPEGs of HEIC photos. Images that belong to
    nothing any more are deleted. Returns the project-relative paths of what was made. Call it when
    a project opens and after undo / redo."""
    ws = Sources(pj)
    before = json.dumps(ws.state, sort_keys=True)
    for rel in {d["file"] for d in ws.state["documents"]} | {_original(ph) for ph in ws.state["photos"].values()}:
        if not (pj.root / rel).is_file():
            _restore_original(pj, rel)
    made: list[str] = []
    pdfs: dict = {}
    for pid in ws.state["pages"]:
        try:
            made += _ensure_page(ws, pid, pdfs)
        except ToolError:
            pass  # the original is gone: the page stays in the list without its image
    for pid in ws.state["photos"]:
        try:
            made += _ensure_photo(ws, pid)
        except ToolError:
            pass
    keep = set()
    for p in ws.state["pages"].values():
        keep |= {p["raw"], p.get("norm"), (p.get("std") or {}).get("file"), (p.get("rectify") or {}).get("from")}
    keep |= {ph["file"] for ph in ws.state["photos"].values()}
    keep |= {f"{rel}.key" for rel in keep if rel}
    recent = time.time_ns() - 60 * 10**9  # another process may be adding sources right now
    for name in DERIVED:
        for f in (ws.dir / name).iterdir():
            if f.is_file() and f.relative_to(pj.root).as_posix() not in keep and _mtime(f) < recent:
                f.unlink(missing_ok=True)
    if json.dumps(ws.state, sort_keys=True) != before:
        ws.save("Standard sheets", baseline=True)
    return made


# --------------------------------------------------------------------------- sources


def _new_photo(ws: Sources, rel: str, sha: str, img: np.ndarray) -> str:
    pid = f"ph{ws.take('photo')}"
    ph = {"file": rel, "original": rel, "sha1": sha, "size": [img.shape[1], img.shape[0]], "points": []}
    f35 = _focal_35mm(ws.pj.root / rel)
    if f35:
        ph["focal_35mm"] = f35
    ws.state["photos"][pid] = ph
    if Path(rel).suffix.lower() in NOT_IN_BROWSER:
        ph["file"] = f"extraction/photos/{pid}.jpg"
        _write_display(ws, pid, img)
    return pid


def _new_scan(ws: Sources, rel: str, sha: str, img: np.ndarray) -> str:
    di = ws.take("doc")
    pid = f"d{di}p1"
    ws.state["documents"].append({"id": f"d{di}", "file": rel, "sha1": sha, "pages": 1, "text_layer": False})
    ws.state["pages"][pid] = {"doc": di, "index": 1, "raw": f"extraction/pages/{pid}.png", "dpi": None}
    _write_raw(ws, pid, img)
    return pid


def _pdf_units(path: Path) -> int:
    try:
        doc = _pdf_open(path)
        try:
            return max(1, len(doc))
        finally:
            doc.close()
    except Exception:
        return 1


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def add_sources_progress(
    pj: Project, paths: list[str], kind: str = "auto", dpi: int = 200, on_progress: Callable[[int, int, str], None] | None = None
) -> ToolResult:
    """add_sources that reports how far it is: on_progress(done, total, name) is called after every
    file and every PDF page (total = files + PDF pages)."""
    if kind not in ("auto", "plan", "photo"):
        raise ToolError("kind is auto, plan or photo")
    files: list[Path] = []
    for raw in paths:
        src = Path(raw).expanduser()
        if src.is_dir():
            files += source_files(src)[0]
        elif src.is_file():
            files.append(src)
        else:
            raise ToolError(f"no file {raw}")
    ws = Sources(pj)
    known = _known(ws)
    units = [_pdf_units(f) if f.suffix.lower() == ".pdf" else 1 for f in files]
    total, done = sum(units), 0

    def step(name: str, n: int = 1) -> None:
        nonlocal done
        done += n
        if on_progress and n:
            on_progress(done, total, name)

    lines, problems, sheets, originals = [], [], [], []
    plans = photos = 0
    for src, n_units in zip(files, units, strict=True):
        name, ext, left = src.name, src.suffix.lower(), n_units
        try:
            if ext not in SOURCE_EXT:
                raise ToolError(f"not a plan or photo ({SOURCE_KINDS})")
            sha = _sha1(src)
            if sha in known:
                lines.append(f"{name}: already added as {known[sha]}")
                continue
            k = kind if kind != "auto" else guess_kind(src)
            if ext == ".pdf":
                if k == "photo":
                    raise ToolError("a PDF cannot be a photo")
                try:
                    doc = _pdf_open(src)
                except Exception as e:
                    locked = "password" in str(e).lower()
                    raise ToolError("the PDF is locked with a password" if locked else f"cannot open the PDF ({e})") from e
                n_pages = len(doc)
                if not n_pages:
                    raise ToolError("the PDF has no pages")
                rel = _store(pj, src, sha, "plans")
                di = ws.take("doc")
                text_layer = any(_pdf_text(pg).strip() for pg in doc)
                ws.state["documents"].append({"id": f"d{di}", "file": rel, "sha1": sha, "pages": n_pages, "text_layer": text_layer})
                for i, pg in enumerate(doc):
                    pid = f"d{di}p{i + 1}"
                    ws.state["pages"][pid] = {"doc": di, "index": i + 1, "raw": f"extraction/pages/{pid}.png", "dpi": dpi}
                    sheets.append((pid, _fit(_write_raw(ws, pid, _pdf_page(pg, dpi)), 320)[0]))
                    step(f"{name} page {i + 1}")
                    left -= 1
                lines.append(f"d{di}: {src.name} - {_count(n_pages, 'page')} (d{di}p1 ... d{di}p{n_pages})")
                known[sha] = f"d{di} ({name})"
                plans += 1
            else:
                img = _read_image(src)
                if img is None or k is None:
                    raise ToolError("cannot be read as an image" + _heif_hint(src))
                rel = _store(pj, src, sha, "plans" if k == "plan" else "photos")
                if k == "photo":
                    pid = _new_photo(ws, rel, sha, img)
                    f35 = ws.photo(pid).get("focal_35mm")
                    lines.append(
                        f"{pid}: photo {name} {img.shape[1]}x{img.shape[0]}" + (f", {f35:g} mm lens (35 mm equiv.)" if f35 else "")
                    )
                    photos += 1
                else:
                    pid = _new_scan(ws, rel, sha, img)
                    lines.append(f"{pid}: plan {name} - scan {img.shape[1]}x{img.shape[0]}")
                    plans += 1
                sheets.append((pid, _fit(img, 320)[0]))
                known[sha] = f"{pid} ({name})"
            originals.append(rel)
        except ToolError as e:
            problems.append(f"{name}: not added, {e}")
        finally:
            step(name, left)
    if not (plans or photos or lines) and problems:
        raise ToolError("\n".join(problems))
    if plans or photos:
        what = [_count(plans, "plan")] * bool(plans) + [_count(photos, "photo")] * bool(photos)
        ws.save("Add " + " and ".join(what), files=originals)
        lines.append("Ids are on the contact sheets. Next: classify_source each one; view_page / view_photo to look closer.")
    imgs = [ws.view("sheet", _sheet(sheets[i : i + 12]), jpeg=True) for i in range(0, len(sheets), 12)]
    return ToolResult("\n".join(lines + problems) or "nothing to add", imgs)


def add_sources(pj: Project, paths: list[str], kind: str = "auto", dpi: int = 200) -> ToolResult:
    """Add plans and photos of the house (files, or folders of them): PDFs and scans become plan
    pages (d0p1, d0p2 ...), photos get ids ph0, ph1 ... kind: auto (a PDF is a plan; an image is a
    plan when it looks like paper and ink, else a photo) | plan | photo; set_source_kind corrects it
    later. The files are copied into the house folder. A file that is already there is skipped and
    named; a different file of the same name is kept as "name (2)". Returns contact sheets with the ids."""
    return add_sources_progress(pj, paths, kind, dpi)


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


def _facts(d: dict) -> list[str]:
    bits = [d["type"].replace("_", " ")] if d.get("type") else []
    if d.get("facing"):
        bits.append(f"facing {d['facing']}")
    if d.get("title"):
        bits.append(f'"{d["title"]}"')
    if d.get("scale"):
        bits.append(d["scale"])
    if d.get("shows"):
        bits.append(f"shows: {d['shows']}")
    return bits


def list_sources(pj: Project) -> ToolResult:
    """The plan pages and photos of this house and how far each one is: what it is (type, facing,
    title, printed scale), page orientation, scale, origin, level and standard sheet; photo lens,
    camera (position, error) and its points."""
    ws = Sources(pj)
    out = [f"The house (describe_house): {ws.state['house']}", ""] if ws.state.get("house") else []
    for pid, p in ws.state["pages"].items():
        bits = [f"{pid}:", *(_facts(p) or ["NOT SORTED"])]
        bits.append(f"normalised (rot {p['rotate']}, skew {p['skew_deg']:+.2f})" if p.get("norm") else "raw")
        if p.get("rectify"):
            bits.append("rectified")
        if p.get("px_per_m"):
            bits.append(f"{p['px_per_m_x']:.2f}/{p['px_per_m_y']:.2f} px/m")
        if p.get("origin_px"):
            bits.append(f"origin {p['origin_px']}")
        if p.get("level"):
            bits.append(f"level {p['level']}")
        if p.get("std"):
            bits.append("standard sheet")
        if p.get("note"):
            bits.append(f"- {p['note']}")
        out.append(" ".join(bits))
    for pid, p in ws.state["photos"].items():
        cam = p.get("camera")
        bits = [f"{pid}: {Path(_original(p)).name} {p['size'][0]}x{p['size'][1]}", *(_facts(p) or ["NOT LOOKED AT"])]
        if p.get("focal_35mm"):
            bits.append(f"{p['focal_35mm']:g} mm lens")
        bits.append(f"{len(p['points'])} points")
        s = ", ".join(bits)
        if cam:
            s += f", camera at {[round(v, 2) for v in cam['position']]} hfov {cam['hfov_deg']:.0f} deg, error {cam['rms_px']:.1f} px"
        if p.get("note"):
            s += f" - {p['note']}"
        out.append(s)
    gaps = survey_gaps(ws)
    if gaps["unsorted"]:
        out.append(f"\nNot sorted yet: {', '.join(gaps['unsorted'])}. view_page / view_photo each, then classify_source.")
    elif out and not ws.state.get("house"):
        out.append("\nNEXT: describe_house from what the plans and photos show.")
    return ToolResult("\n".join(out) or "no sources yet: add_sources with the plan PDFs and photos")


OUTSIDE_PHOTOS = ("facade", "aerial")


def survey_gaps(ws: Sources) -> dict:
    """What the survey before the build still lacks: sources nobody sorted (photos never looked
    at), outside and inside photos without what they show, the house description."""
    pages, photos = ws.state.get("pages", {}), ws.state.get("photos", {})
    return {
        "unsorted": [k for k, p in pages.items() if not (p.get("type") or p.get("level"))]
        + [k for k, p in photos.items() if not p.get("type")],
        "unread": [k for k, p in photos.items() if p.get("type") in (*OUTSIDE_PHOTOS, "interior") and not p.get("shows")],
        "outside": [k for k, p in photos.items() if p.get("type") in OUTSIDE_PHOTOS],
        "described": bool(ws.state.get("house")),
    }


def describe_house(pj: Project, description: str) -> ToolResult:
    """Write down the house as the plans AND the photos show it, before building it: what kind of
    house (detached, semi-detached and which half, terraced), storeys and basement, the roof of each
    part (shape, ridge direction, cross gables, hips, dormers, pitch), garage and its roof, porch,
    canopy, terrace, balcony, facade and roof materials, window style; and what the sources leave
    open. Built from classify_source's shows= of every photo and from the plans; the roof and photo
    checks are held against it. Write it again when you learn better.
    Say where each dormer, roof window and balcony is, over which rooms, and why: the interior
    photos (a dormer niche in a photo of an attic room means a dormer over that room; the user's
    photos are of the user's part) and what it sits next to outside (the gable beside it, the window
    under it). Distances read from a camera fit are the weakest evidence. A semi-detached or
    terraced house: the user's part in full, the neighbours' as a shell (outer walls, the roof
    continued), with nothing on it (no dormers, roof windows, panels or finishes of its own)."""
    text = " ".join(description.split())
    if len(text) < 40:
        raise ToolError("describe the house in a few sentences: kind of house, storeys, each roof, garage, materials")
    ws = Sources(pj)
    gaps = survey_gaps(ws)
    ws.state["house"] = text
    ws.save("Describe the house")
    out = ["Noted. The build is held against this description."]
    if gaps["unsorted"] or gaps["unread"]:
        out.append(
            "Not looked at yet: "
            + ", ".join(gaps["unsorted"] + gaps["unread"])
            + ". Look at them (view_photo / view_page) and classify_source with shows=, then describe_house again."
        )
    else:
        out.append("NEXT: ask_user, once, only what neither the plans nor the photos settle; then the scale and the walls.")
    return ToolResult("\n".join(out))


def note_source(pj: Project, source_id: str, note: str) -> ToolResult:
    """Remember something about a page or photo in free words (e.g. "dimensions hard to read in the
    north-east corner"). What it is goes into classify_source."""
    ws = Sources(pj)
    ws.source(source_id)["note"] = note
    ws.save(f"Note on {source_id}")
    return ToolResult(f"{source_id}: {note}")


def classify_source(
    pj: Project, source_id: str, type: str, level_id: str = "", facing: str = "", title: str = "", scale: str = "", shows: str = ""
) -> ToolResult:
    """Record what a page or photo is, as facts the app and the other tools use.
    Pages: type floor_plan | section | elevation | site_plan | detail | text | other; level_id: the
    level a floor plan draws; facing N | E | S | W: the side of the house an elevation shows;
    title and scale as printed on the sheet (scale like "1:100").
    Photos: type facade | aerial | interior | other; facing: the side of the house a facade photo
    shows; title: a few words. Photos have no level or scale.
    shows (photos, and pages that show the outside): what it tells about the house, in a sentence or
    two, looked at closely: the roof (shape, which way the ridges run, gables, hips, dormers,
    roughly how steep), storeys, facade and roof materials, windows, porch, canopy, terrace,
    garage. An interior photo: which room (the plan's name), its ceiling (flat, sloped: under the
    roof), a dormer niche or a roof window and which way it looks, what the windows look out on, the
    furniture. The build is planned from these (describe_house), so look before you write.
    A field left empty stays as it is; "-" clears it."""
    ws = Sources(pj)
    d = ws.source(source_id)
    is_page = source_id in ws.state["pages"]
    kinds = PAGE_TYPES if is_page else PHOTO_TYPES
    t = type.strip().lower().replace(" ", "_").replace("-", "_")
    if t not in kinds:
        raise ToolError(f"the type of a {'plan page' if is_page else 'photo'} is one of: {', '.join(kinds)}")
    face, sc, level = facing.strip().upper(), scale.strip(), level_id.strip()
    if face not in ("", "-", *FACINGS):
        raise ToolError("facing is N, E, S or W")
    if not is_page and (level or sc):
        raise ToolError("a photo has no level or scale")
    if sc not in ("", "-"):
        m = re.fullmatch(r"(?:M\.?\s*)?1\s*[:/]\s*([1-9]\d*)", sc, re.IGNORECASE)
        if not m:
            raise ToolError('scale is the printed one, like "1:100"')
        sc = f"1:{m[1]}"
    d["type"] = t
    for key, val in (("level", level), ("facing", face), ("title", title.strip()), ("scale", sc), ("shows", shows.strip())):
        if val == "-":
            d.pop(key, None)
        elif val:
            d[key] = val
    what = " ".join(x for x in (t.replace("_", " "), d.get("level") if is_page else None, d.get("facing")) if x)
    ws.save(f"Sort {source_id}: {what}")
    facts = _facts(d) + ([f"level {d['level']}"] if d.get("level") else [])
    text = f"{source_id}: {', '.join(facts)}"
    if not is_page and t in OUTSIDE_PHOTOS and not d.get("shows"):
        text += "\nThis photo shows the outside: add shows= (the roof, storeys, materials ...) so the build can use it."
    elif not is_page and t == "interior" and not d.get("shows"):
        text += "\nAdd shows= (which room, sloped ceiling, a dormer niche or roof window, the view, the furniture): it places dormers."
    left = survey_gaps(ws)
    if left["unsorted"]:
        text += f"\nStill to sort: {', '.join(left['unsorted'][:12])}{' ...' if len(left['unsorted']) > 12 else ''}"
    elif not ws.state.get("house"):
        text += "\nAll sources sorted. NEXT: describe_house from what the plans and photos show, then build."
    return ToolResult(text)


def set_source_kind(pj: Project, source_id: str, kind: str) -> ToolResult:
    """Correct what a file was taken for: kind "plan" turns a photo (ph3) into a plan page, kind
    "photo" turns a plan page that is a single image (not a PDF page) into a photo. The source gets
    a new id, which is returned; its calibration is dropped, its note and title are kept."""
    ws = Sources(pj)
    if kind not in ("plan", "photo"):
        raise ToolError("kind is plan or photo")
    old = ws.source(source_id)
    root = pj.root
    if (kind == "plan") == (source_id in ws.state["pages"]):
        return ToolResult(f"{source_id} is already a {kind}")
    doc = ws.document(old["doc"]) if kind == "photo" else None
    rel = doc["file"] if doc else _original(old)
    if rel.lower().endswith(".pdf"):
        raise ToolError("a PDF page cannot become a photo")
    img = _read_image(root / rel)
    if img is None:
        raise ToolError(f"cannot read {rel}" + _heif_hint(Path(rel)))
    sha = (doc or old).get("sha1") or _sha1(root / rel)
    if kind == "plan":
        del ws.state["photos"][source_id]
        if old["file"] != rel:
            _unlink(root, old["file"])
        new_id = _new_scan(ws, rel, sha, img)
    else:
        del ws.state["pages"][source_id]
        ws.state["documents"].remove(doc)
        _unlink(root, old["raw"], old.get("norm"), (old.get("std") or {}).get("file"), (old.get("rectify") or {}).get("from"))
        new_id = _new_photo(ws, rel, sha, img)
    ws.source(new_id).update({k: old[k] for k in ("note", "title") if old.get(k)})
    ws.save(f"Make {source_id} a {kind}: {new_id}")
    return ToolResult(f"{source_id} is now the {'plan page' if kind == 'plan' else 'photo'} {new_id} ({source_id} no longer exists)")


def remove_source(pj: Project, source_id: str, delete_file: bool = False) -> ToolResult:
    """Take a plan page (d0p3), a photo (ph1) or a whole document with all its pages (d0) out of the
    house. Its id is not used again. The original file stays in the house folder unless delete_file;
    a PDF stays as long as other pages of it are in use."""
    ws = Sources(pj)
    root = pj.root
    pages, photos, docs = ws.state["pages"], ws.state["photos"], ws.state["documents"]
    doc = next((d for d in docs if d["id"] == source_id), None)
    if source_id in photos:
        ph = photos.pop(source_id)
        if ph["file"] != _original(ph):
            _unlink(root, ph["file"])
        what, files = f"photo {source_id}", [_original(ph)]
    elif source_id in pages or doc:
        gone = [source_id] if source_id in pages else [k for k, p in pages.items() if f"d{p['doc']}" == source_id]
        doc = doc or ws.document(pages[source_id]["doc"])
        for k in gone:
            p = pages.pop(k)
            _unlink(root, p["raw"], p.get("norm"), (p.get("std") or {}).get("file"), (p.get("rectify") or {}).get("from"))
        files = []
        if not any(f"d{p['doc']}" == doc["id"] for p in pages.values()):
            docs.remove(doc)
            files = [doc["file"]]
        what = f"plan {source_id}" if len(gone) == 1 else f"plans {source_id} ({_count(len(gone), 'page')})"
    else:
        ids = [*(d["id"] for d in docs), *pages, *photos]
        raise ToolError(f"unknown source {source_id!r}; sources: {', '.join(ids) or 'none'}")
    in_use = {d["file"] for d in docs} | {_original(ph) for ph in photos.values()}
    deleted = [f for f in files if delete_file and f not in in_use]
    for f in deleted:
        (root / f).unlink(missing_ok=True)
    ws.save(f"Remove {what}", files=deleted)
    if deleted:
        tail = f"; deleted {deleted[0]}"
    elif files:
        tail = f"; the original {files[0]} stays in the house folder"
    else:
        tail = f"; {doc['file']} stays, its other pages are in use"
    return ToolResult(f"removed {what}{tail}")


# --------------------------------------------------------------------------- pages


def view_page(
    pj: Project,
    page: str,
    crop: list[float] | None = None,
    max_size: int = 1400,
    grid: bool = True,
    grid_step: int | None = None,
    standard: bool = False,
) -> ToolResult:
    """Look at a plan page (normalised if done) or a crop [x0, y0, x1, y1] of it, with a grid whose
    labels are page pixels so you can read positions off it. standard: look at the page's standard
    sheet instead (the drawing in the house frame, 100 px per metre); crop, grid labels and
    grid_step are then in model METRES (x east, y north), so walls can be read off directly."""
    ws = Sources(pj)
    if standard:
        return _view_standard(ws, page, crop, max_size, grid, grid_step)
    img = ws.norm_image(page)
    x0, y0, x1, y1 = _crop_box(img, crop)
    vis, s = _fit(cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_GRAY2BGR), max_size, zoom=bool(crop))
    if grid:
        vis = _draw_grid(vis, x0, y0, s, grid_step)
    path = ws.view(f"{page}", vis)
    return ToolResult(
        f"{page} crop=({x0},{y0},{x1},{y1}) of {img.shape[1]}x{img.shape[0]} shown at {s:.2f}x; grid labels are page px", [path]
    )


def _view_standard(ws: Sources, page: str, crop, max_size: int, grid: bool, grid_step: int | None) -> ToolResult:
    p = ws.page(page)
    had = p.get("std")
    _ensure_page(ws, page)
    std = p.get("std")
    if std != had:  # an older project: the sheet was made just now
        ws.save(f"Standard sheet of {page}", baseline=True)
    img = cv2.imread(str(ws.pj.root / std["file"]), cv2.IMREAD_GRAYSCALE) if std else None
    if img is None:
        raise ToolError(f"{page} has no standard sheet: it needs calibrate_scale and set_origin first")
    s, (ox, oy) = std["px_per_m"], std["origin_px"]
    if crop and len(crop) != 4:
        raise ToolError("crop is [x0, y0, x1, y1] in metres")
    box = [ox + crop[0] * s, oy - crop[1] * s, ox + crop[2] * s, oy - crop[3] * s] if crop else None
    x0, y0, x1, y1 = _crop_box(img, box)
    vis, f = _fit(cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_GRAY2BGR), max_size, zoom=bool(crop))
    if grid:
        vis = _draw_grid_m(vis, (x0 - ox) / s, (oy - y0) / s, s * f, grid_step)
    path = ws.view(f"{page}_std", vis)
    return ToolResult(
        f"{page} standard sheet: x {(x0 - ox) / s:.2f} .. {(x1 - ox) / s:.2f} m, y {(oy - y1) / s:.2f} .. {(oy - y0) / s:.2f} m, "
        f"shown at {s * f:.0f} px per metre; grid labels are model metres (x east, y north)",
        [path],
    )


def normalize_page(pj: Project, page: str, rotate: int = 0, deskew: bool = True, skew_deg: float | None = None) -> ToolResult:
    """Turn a page upright (rotate 0/90/180/270 clockwise) and remove scan skew. Give all levels the
    same orientation. Resets the page's scale and origin."""
    ws = Sources(pj)
    p = ws.page(page)
    if rotate not in ROTATIONS:
        raise ToolError("rotate must be 0, 90, 180 or 270")
    _ensure_page(ws, page, std=False)
    raw = cv2.imread(str(pj.root / p["raw"]), cv2.IMREAD_GRAYSCALE)
    if raw is None:
        raise ToolError(f"cannot read page {page}")
    angle = 0.0
    if deskew:
        angle = round(float(_estimate_skew(_upright(raw, rotate, 0.0)) if skew_deg is None else skew_deg), 3)
    p.update(norm=f"extraction/norm/{page}.png", rotate=rotate, skew_deg=angle)
    _write_norm(ws, page, raw)
    for k in (*CALIBRATION, "origin_px"):
        p.pop(k, None)
    _drop_std(ws, p)
    ws.save(f"Turn {page} upright")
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
            # none agree within 2 % (e.g. two that differ by 5 %: each is 2.5 % off their median):
            # take the median, and the per-calibration lines below flag the disagreement
            scales[ax] = float(np.mean(good)) if good else med
    scales.setdefault("x", scales.get("y"))
    scales.setdefault("y", scales.get("x"))
    p["px_per_m_x"], p["px_per_m_y"] = scales["x"], scales["y"]
    p["px_per_m"] = (scales["x"] + scales["y"]) / 2
    sheet = _auto_std(ws, page)
    ws.save(f"Scale of {page}")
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
    return ToolResult("\n".join(lines) + sheet)


def clear_calibrations(pj: Project, page: str) -> ToolResult:
    """Forget a page's scale calibrations (to start over after a misread)."""
    ws = Sources(pj)
    p = ws.page(page)
    for k in CALIBRATION:
        p.pop(k, None)
    _drop_std(ws, p)
    ws.save(f"Clear the scale of {page}")
    return ToolResult(f"{page}: calibrations cleared")


def set_origin(pj: Project, page: str, origin_px: list[float], level_id: str | None = None) -> ToolResult:
    """Which page pixel is model (0, 0), and which level the page draws. Use the same physical point
    on every level (e.g. an outer corner that exists on all floors) so the levels stack. With a
    scale and an origin the page also gets its standard sheet (see standardize_page)."""
    ws = Sources(pj)
    p = ws.page(page)
    if len(origin_px) < 2:
        raise ToolError("origin_px is [x, y] in page px")
    p["origin_px"] = [float(v) for v in origin_px[:2]]
    if level_id:
        p["level"] = level_id
    sheet = _auto_std(ws, page)
    ws.save(f"Origin of {page}")
    known = [lv["id"] for lv in pj.load().get("levels", [])]
    note = f" (no such level yet: build_from_plan makes it; levels now: {known})" if level_id and level_id not in known else ""
    if p.get("px_per_m"):
        found = (pj.cache / "detected" / f"{page}.json").exists()
        note += (
            f"\nNEXT: {'' if found else f'detect_walls(page={page!r}), then '}build_from_plan(page={page!r}, walls='detected',"
            " openings='detected') builds the walls, doors and windows in one call."
        )
    return ToolResult(f"{page}: origin {p['origin_px']}" + (f", level {level_id}" if level_id else "") + note + sheet)


def standardize_page(pj: Project, page: str) -> ToolResult:
    """Make the standard sheet of a page that has a scale and an origin: the drawing resampled into
    the house frame, exactly 100 px per metre in both axes (a scan's stretch along one axis is
    gone), up = model +y, cropped to the ink plus 1 m, the paper flattened to white. All levels then
    share one pixel grid and positions read in metres: view_page with standard=true. It runs by
    itself whenever the page's scale, origin or orientation changes; call it only to make the
    sheet again."""
    ws = Sources(pj)
    _to_model(ws.page(page), (0, 0))
    std = _write_std(ws, page)
    ws.save(f"Standard sheet of {page}", baseline=True)
    res = view_page(pj, page, max_size=1100, standard=True)
    res.text = f"{page}: {std['file']}, {std['size'][0]}x{std['size'][1]} px, model (0, 0) at px {std['origin_px']}.\n" + res.text
    return res


def _page_to_raw(p: dict, pts: np.ndarray, raw_size: tuple[int, int]) -> np.ndarray:
    """Points on the normalised page back onto the raw page (undo deskew, then the quarter turns)."""
    if not p.get("norm"):
        return pts
    w, h = raw_size
    rot = p.get("rotate", 0)
    size = (h, w) if rot in (90, 270) else (w, h)
    if abs(p.get("skew_deg", 0.0)) > 0.02:
        pts = cv2.transform(pts.reshape(-1, 1, 2), cv2.invertAffineTransform(_skew_matrix(size, p["skew_deg"]))).reshape(-1, 2)
    u, v = pts[:, 0], pts[:, 1]
    x, y = {0: (u, v), 90: (v, h - 1 - u), 180: (w - 1 - u, h - 1 - v), 270: (w - 1 - v, u)}[rot]
    return np.stack([x, y], axis=1)


def rectify_page(pj: Project, page: str, corners_px: list[list[float]]) -> ToolResult:
    """Remove perspective from a phone photo of a paper plan: give the four corners of the sheet in
    page px as view_page shows them, in any order. The page is replaced by the straightened sheet
    (the picture as it was is kept beside it), and its orientation, scale and origin are reset:
    normalize_page and calibrate_scale along both axes come next. corners_px [] puts the picture
    back as it was."""
    ws = Sources(pj)
    p = ws.page(page)
    root = pj.root
    old = p.get("rectify")
    if corners_px:
        pts = np.array(corners_px, dtype=np.float64)
        if pts.shape != (4, 2):
            raise ToolError("corners_px is four points [[x, y], ...]")
        _ensure_page(ws, page, std=False)
        raw = cv2.imread(str(root / p["raw"]), cv2.IMREAD_GRAYSCALE)
        if raw is None:
            raise ToolError(f"cannot read page {page}")
        pts = _page_to_raw(p, pts, (raw.shape[1], raw.shape[0]))
        if old:  # corners read on an already rectified page: back onto the picture as it was
            pts = cv2.perspectiveTransform(pts.reshape(-1, 1, 2), np.linalg.inv(_quad_h(old["corners"], old["size"]))).reshape(-1, 2)
        q = _order_quad(pts)
        w = int(round(max(math.dist(q[0], q[1]), math.dist(q[3], q[2]))))
        h = int(round(max(math.dist(q[0], q[3]), math.dist(q[1], q[2]))))
        if min(w, h) < 50 or not cv2.isContourConvex(q.astype(np.float32).reshape(-1, 1, 2)):
            raise ToolError("the four corners must form a convex quadrilateral at least 50 px wide and high")
        p["rectify"] = {
            "corners": [[round(float(x), 2), round(float(y), 2)] for x, y in q],
            "size": [w, h],
            "from": f"extraction/pages/{page}_orig.png",
        }
    elif old:
        del p["rectify"]
    else:
        return ToolResult(f"{page} is not rectified")
    _unlink(root, p.pop("norm", None), old["from"] if old and not corners_px else None)
    for k in ("rotate", "skew_deg", "origin_px", *CALIBRATION):
        p.pop(k, None)
    _drop_std(ws, p)
    _write_raw(ws, page, _original_page(ws, page))
    ws.save(f"Straighten {page}" if corners_px else f"Unstraighten {page}")
    res = view_page(pj, page, max_size=1100)
    done = f"straightened to {p['rectify']['size'][0]}x{p['rectify']['size'][1]} px" if corners_px else "the picture as it was"
    res.text = f"{page}: {done}; orientation, scale and origin were reset.\n" + res.text
    return res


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


def profile(
    pj: Project, page: str, p1: list[float], p2: list[float], width_px: int = 3, wall_color: str = "", color_tolerance: float = 18
) -> ToolResult:
    """Ink along a line: where it crosses walls and lines, and how wide each crossing is, in px and
    metres. Good for exact wall faces and thickness, or opening edges along a wall: run it along
    a wall's middle and the gaps are its doors and windows. Coloured plans: wall_color (#rrggbb or
    "auto") counts only wall-coloured pixels as wall (W) and reports blue glass (G) too."""
    ws = Sources(pj)
    n = int(math.dist(p1, p2))
    if n < 2:
        raise ToolError("line too short")
    wall_color, _note = _auto_colour(ws, page, wall_color)
    if wall_color:
        return _colour_profile(ws, page, p1, p2, n, width_px, wall_color, color_tolerance)
    bw = _binarize(ws.norm_image(page))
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


def _colour_profile(ws, page: str, p1, p2, n: int, width_px: int, wall_color: str, tol: float) -> ToolResult:
    p = ws.page(page)
    img = _colour_page(ws, page)
    h, w = img.shape[:2]
    wall = _colour_mask(ws, page, (0, 0, w, h), wall_color, tol) > 0
    b, g, r = (img[..., k].astype(int) for k in range(3))
    glass = (b > r + 8) & (b > 130) & (g > 100) & ~wall
    xs, ys = np.linspace(p1[0], p2[0], n), np.linspace(p1[1], p2[1], n)
    dx, dy = (p2[0] - p1[0]) / n, (p2[1] - p1[1]) / n
    vw, vg = np.zeros(n), np.zeros(n)
    for o in range(-(width_px // 2), width_px // 2 + 1):
        xi = np.clip((xs - dy * o).round().astype(int), 0, w - 1)
        yi = np.clip((ys + dx * o).round().astype(int), 0, h - 1)
        vw += wall[yi, xi]
        vg += glass[yi, xi]
    cls = np.where(vw > width_px / 2, "W", np.where(vg > width_px / 2, "G", "."))
    s = p.get("px_per_m")
    horiz = abs(p2[1] - p1[1]) < abs(p2[0] - p1[0])
    runs, i = [], 0
    while i < n:
        j = i
        while j < n and cls[j] == cls[i]:
            j += 1
        a, e = (xs[i], xs[j - 1]) if horiz else (ys[i], ys[j - 1])
        runs.append(f"{cls[i]} {a:.0f}..{e:.0f} ({j - i}px" + (f"={(j - i) / s:.2f}m" if s else "") + ")")
        i = j
    head = f"along {p1} -> {p2}, {'x' if horiz else 'y'} positions; W wall ({wall_color}), G glass, . other:"
    return ToolResult(head + "\n  " + "  ".join(runs))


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
    wall_color: str = "",
    color_tolerance: float = 18,
) -> ToolResult:
    """Wall candidates on a page: straight axis-aligned bands with their thickness, diagonal strokes,
    and gaps between collinear pieces (candidate doors and windows). Thin linework (dimensions,
    text, furniture) is removed by an opening of side min_thickness_px. For walls drawn as two thin
    outlines with a hollow middle, set fill_gap_px a little above the thickest wall. Page px.
    Coloured plans (estate-agent plans with furniture, plants, lawn): give wall_color, the walls'
    colour as #rrggbb, or "auto" for the most common dark colour), and only pixels within
    color_tolerance (CIELAB) of it count as wall, so dark furniture and plants drop out. A page in
    colour gets "auto" by default; wall_color="none" forces the greyscale detector."""
    ws = Sources(pj)
    img = ws.norm_image(page)
    x0, y0, x1, y1 = _crop_box(img, crop)
    wall_color, colour_note = _auto_colour(ws, page, wall_color)
    if wall_color:
        bw = _colour_mask(ws, page, (x0, y0, x1, y1), wall_color, color_tolerance)
    else:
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
    # The line that keeps one direction's walls must be longer than a wall is thick, or it fits
    # across the other direction's walls too and a whole outline stays one piece: the typical
    # thickness is twice the distance to the edge along the bands' middles.
    first = solid_for("h")
    dist = cv2.distanceTransform(first, cv2.DIST_L2, 5)
    ridge = (dist >= cv2.dilate(dist, np.ones((3, 3), np.uint8))) & (dist > 1)
    typical = 2 * float(np.median(dist[ridge])) if ridge.any() else 0.0
    Lr = max(L, int(1.6 * typical) + 1)
    for orient in ("h", "v"):
        sol = first if orient == "h" else solid_for(orient)
        solid_any |= sol
        runs = cv2.morphologyEx(sol, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (Lr, 1) if orient == "h" else (1, Lr)))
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
    rows = [
        f"{len(out)} wall candidates (page px; o = h/v/d; a -> b along the centre line; t = thickness):"
        + (f" {colour_note}" if colour_note else "")
    ]
    for i, s_ in enumerate(out):
        a_, b_ = ([round(float(v), 1) for v in s_[k]] for k in ("a", "b"))
        rows.append(f"  [{i}] {s_['o']} {a_} -> {b_} t={s_['t']}{m(s_['t']) if s_['t'] else ''} len={s_['len']}{m(s_['len'])}")
    rows.append(f"{len(gaps)} gaps between collinear pieces (candidate openings, orange):")
    for j, gp in enumerate(gaps):
        rows.append(
            f"  g{j} {gp['o']} at {round(gp['c'], 1)} from {round(gp['s'], 1)} to {round(gp['e'], 1)} width {gp['e'] - gp['s']:.0f}px{m(gp['e'] - gp['s'])}"
        )
    rows.append("Check gaps visually: a door shows a swing arc, a window thin parallel sill lines.")
    keep = [s_ for s_ in out if s_["o"] in ("h", "v")]
    try:
        f = pj.cache / "detected" / f"{page}.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"page": page, "walls": out, "gaps": gaps}, default=float), encoding="utf-8")
        ready = ws.page(page).get("px_per_m") and "origin_px" in ws.page(page)
        rows.insert(
            1,
            f"NEXT: {'' if ready else 'calibrate_scale and set_origin on this page, then '}"
            f"build_from_plan(page='{page}', walls='detected', openings='detected') builds these {len(keep)} walls and the"
            " gaps as doors and windows in one call; then overlay_plan and fix what is off. Do not copy the rows by hand.",
        )
    except (OSError, TypeError, ValueError):
        pass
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

    notes = _fit_rooms_in(model)
    notes += _scale_doubts(model)
    try:
        house = pj.save(model, message)
    except NoChange:
        return ToolResult("nothing changed")
    except (ProjectError, ValueError) as e:
        return ToolResult(f"model NOT saved, fix these:\n{e}", is_error=True)
    lines = ["saved"] + [f"  {lv.id}: {len(lv.walls)} walls, {len(lv.openings)} openings, {len(lv.rooms)} rooms" for lv in house.levels]
    if notes:
        lines += ["checks (rooms are fitted to the space their walls enclose):"] + notes
    return ToolResult("\n".join(lines))


def _poly_area(poly) -> float:
    return abs(sum(poly[i - 1][0] * poly[i][1] - poly[i][0] * poly[i - 1][1] for i in range(len(poly)))) / 2


def _fit_rooms_in(model: dict, level_id: str | None = None) -> list[str]:
    """Snap every room polygon of the model (or one level) to the space its walls enclose, in place.
    Returns one line per room that changed noticeably (area before -> after)."""
    from torins_core.rooms import fit, unclaimed

    notes = []
    for lv in model.get("levels", []):
        if level_id and lv.get("id") != level_id:
            continue
        try:
            fitted = fit(lv)
        except Exception:  # a broken wall set: leave the rooms as drawn
            continue
        for r in lv.get("rooms", []):
            f = fitted.get(r["id"])
            if not f or f["how"] == "kept":
                continue
            a0, a1 = _poly_area(r["polygon"]), _poly_area(f["polygon"])
            r["polygon"] = f["polygon"]
            if abs(a1 - a0) > max(0.3, 0.05 * a1):
                share = " (shares its space with another room: clipped to it)" if f["how"] == "clipped" else ""
                notes.append(f"  {r['id']} {r.get('name', '')!r}: {a0:.1f} -> {a1:.1f} m2{share}")
        empty = unclaimed(lv, fitted)
        if empty:
            notes.append(
                f"  {lv.get('id')}: enclosed space(s) with no room: {', '.join(f'{a} m2' for a in empty)} (a room not drawn, or a wall in the wrong place?)"
            )
    return notes


def _scale_doubts(model: dict) -> list[str]:
    """Signs that a plan's scale is off (plans without dimensions are scaled by assumption): doors
    are 0.75-1.1 m wide almost everywhere, walls 0.1-0.5 m thick, a storey 2.3-3.2 m high."""
    import statistics

    out = []
    doors = [o["width"] for lv in model.get("levels", []) for o in lv.get("openings", []) if o.get("type") == "door"]
    if len(doors) >= 3:
        d = statistics.median(doors)
        if not 0.7 <= d <= 1.15:
            out.append(
                f"  SCALE? the median door is {d:.2f} m wide (usually 0.80-1.01 m): if the plan has no dimensions, re-scale by {0.885 / d:.2f}"
            )
    walls = [w["thickness"] for lv in model.get("levels", []) for w in lv.get("walls", []) if w.get("thickness")]
    if len(walls) >= 4:
        t = statistics.median(walls)
        if not 0.08 <= t <= 0.55:
            out.append(f"  SCALE? the median wall is {t:.2f} m thick (usually 0.11-0.40 m)")
    return out


def fit_rooms(pj: Project, level_id: str = "") -> ToolResult:
    """Snap room polygons to the walls: each room becomes the space its walls enclose (rooms
    sharing one open space are clipped to it; terraces and rooms in no enclosed space stay as
    drawn). write_model does this by itself; use this after moving walls by other means."""
    from torins_core.edit import _save

    m = pj.load()
    notes = _fit_rooms_in(m, level_id or None)
    if not notes:
        return ToolResult("every room already fits its walls")
    _save(pj, m, "Fit rooms to the walls")
    return ToolResult("fitted:\n" + "\n".join(notes))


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


POOR_FIT = 0.8  # % of the photo's long side: above it a camera misplaces roofs and heights


def wall_tops(model: dict) -> float:
    """The top of the highest outside wall below the roofs (the eaves, roughly), above the ground."""
    tops = [lv["elevation"] + lv.get("wall_height", 2.5) for lv in model.get("levels", []) if lv.get("walls")]
    eaves = [rf.get("eave_z") for rf in model.get("roofs", []) if rf.get("kind") in ("gable", "hip", "shed") and rf.get("eave_z")]
    return float(min(eaves)) if eaves else float(max(tops)) if tops else 0.0


def fit_warnings(ph: dict, cam: dict, eaves: float = 0.0) -> list[str]:
    """Why a photo's camera should not be trusted yet, as lines for the agent. eaves: the top of
    the highest outside wall (a drone looks down from above it)."""
    out = []
    pct = cam["rms_px"] / max(ph["size"]) * 100
    if pct > POOR_FIT:
        out.append(
            f"  POOR FIT ({pct:.1f}% of the photo, aim under {POOR_FIT}%): do not place roofs, dormers or heights from this camera yet."
            " Check the flagged points (a corner of the neighbour's half, a mirrored facade, a hedge instead of the wall);"
            " every height you guessed (window heads, a door as 2.1 m, eaves) goes in free_z; add plan corners at the floor"
            " far apart (both ends of the house), calibrate again."
        )
    z = float(cam["position"][2])
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, float(cam.get("forward", (0, 0, -1))[2])))))
    if ph.get("type") == "aerial" and (z < max(4.0, eaves + 1.0) or pitch > 2):
        out.append(
            f"  IMPLAUSIBLE CAMERA: {z:.1f} m above the ground, looking {abs(pitch):.0f} deg {'down' if pitch < 0 else 'up'}, for an"
            f" aerial photo, which looks down from above the eaves ({eaves:.1f} m). Guessed heights bend it: put every point whose"
            " height is not a floor or a plan fact in free_z, add floor corners at both ends of the house, calibrate again."
            " Do not place anything from this photo until then."
        )
    elif z < 0.3:
        out.append(f"  IMPLAUSIBLE CAMERA: {z:.1f} m above the ground; a photo is taken from about 1.6 m or higher. Fix the landmarks.")
    return out


def calibrate_photo(
    pj: Project,
    photo: str,
    points: list[list[float]],
    labels: list[str] | None = None,
    free_z: list[int] | None = None,
    focal_35mm: float | None = None,
) -> ToolResult:
    """Find the camera of a photo from points you can see in it and whose 3D position you know:
    each point is [u, v, "K12"] (a landmark from photo_landmarks: the easy way) or [u, v, x, y, z]
    = photo pixel and model metres (x east, y north, z up; e.g. a wall corner at the ground, the
    top corner of a window, the eaves end of a gable wall). Then refine_photo_camera. Use at
    least 6, spread over the photo and NOT all in one plane (two facades, or ground + heights).
    The focal length is found too. free_z: indices of points whose plan position you know but not
    their height (a window head, an eave or ridge end): the z you give is a first guess, and the
    solved heights are reported, so a calibration can measure heights too (at least 2 points of known
    height, e.g. door thresholds at the floor, fix the datum). focal_35mm: the lens's 35 mm-equivalent
    focal length if known (phones ~26, drones ~24); it makes few or flat points far more stable. When
    you give none, the one the camera wrote into the file is used if there is one (list_sources shows
    it; wrong for a cropped picture); 0 searches for it instead. Replaces the photo's points; prints
    each point's error so you can fix a misread one, and returns the model drawn on the photo."""
    ws = Sources(pj)
    ph = ws.photo(photo)
    from_file = focal_35mm is None and bool(ph.get("focal_35mm"))
    if from_file:
        focal_35mm = ph["focal_35mm"]
    if len(points) < 4:
        raise ToolError("need at least 4 points (6+ recommended)")
    from torins_core.photo_fit import resolve_points

    points = resolve_points(pj.load(), points)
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
    if f_fixed:
        cam["focal_known"] = True  # refine_photo_camera keeps it
    ph["camera"] = cam
    ws.save(f"Camera of {photo}")
    diag = max(ph["size"])
    lines = [f"{photo}: camera at {[round(v, 2) for v in cam['position']]} (x, y, z m), hfov {cam['hfov_deg']:.1f} deg "
             f"({f_to_35mm(cam['f'], ph['size']):.0f} mm equiv.{', from the file' if from_file else ', fixed' if f_fixed else ''}), "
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
    lines += fit_warnings(ph, cam, wall_tops(pj.load()))
    res2 = project_model(pj, photo)
    return ToolResult("\n".join(lines) + "\n" + res2.text, res2.images)


def _raster(
    cam: dict, parts, scale: float, shape: tuple[int, int] | None = None, depth_out: list | None = None
) -> tuple[np.ndarray, np.ndarray, list]:
    """Z-buffer render of the model's parts with a photo's camera: (part index per pixel or -1,
    face normal per pixel, part list). scale = output px per photo px. A list given as depth_out
    receives the depth buffer (camera z per pixel)."""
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
    if depth_out is not None:
        depth_out.append(zbuf)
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
    parts = geometry.build(pj.house().model_dump(mode="json"))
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
    for part in geometry.build(pj.house().model_dump(mode="json")):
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


def rectify_facade(pj: Project, photo: str, wall_id: str, px_per_m: int = 100, margin: float = 1.0, top: float | None = None) -> ToolResult:
    """A wall straightened out of a calibrated photo: the photo warped onto the wall's outer face,
    as an orthographic view at px_per_m pixels per metre, with a grid in metres (horizontal: from
    the wall's left end as seen from outside; vertical: heights above ±0). Read opening edges,
    sills, heads, eaves and gable tops off it in metres, without a section drawing. Only what lies
    in the wall's plane is true to scale: things in front of it (a canopy, a tree) are smeared.
    margin: metres shown beyond the wall's ends; top: the highest point shown (default: the
    wall's top plus 2 m, for the roof above it)."""
    from torins_core.edit import _find

    if not 20 <= px_per_m <= 200:
        raise ToolError("px_per_m is 20 to 200")
    ws = Sources(pj)
    cam = _need_camera(ws, photo)
    model = pj.house().model_dump(mode="json")
    coll, w, lv = _find(model, wall_id)
    if coll != "walls":
        raise ToolError(f"{wall_id} is not a wall")
    a, b = np.asarray(w["start"], float), np.asarray(w["end"], float)
    L = float(np.linalg.norm(b - a))
    d2 = (b - a) / L
    n = np.array([-d2[1], d2[0], 0.0])
    mid = np.array([*(a + b) / 2, 0.0])
    if n @ (np.asarray(cam["position"]) - mid) < 0:
        n = -n  # the face the camera sees
    right = np.cross([0.0, 0.0, 1.0], n)  # screen right for a viewer looking at that face
    d3 = np.array([d2[0], d2[1], 0.0])
    left_end = a if right @ d3 > 0 else b
    z0 = min(lv["elevation"], float(model.get("ground_elevation") or 0.0)) - 0.3
    z_top = lv["elevation"] + (w.get("height") or lv["wall_height"])
    z1 = float(top) if top is not None else z_top + 2.0
    if z1 <= z0 + 0.5:
        raise ToolError("top must lie above the wall's foot")
    W = int(round((L + 2 * margin) * px_per_m))
    H = int(round((z1 - z0) * px_per_m))
    if W * H > 40_000_000:
        raise ToolError("that is too large; lower px_per_m")
    us = (np.arange(W) + 0.5) / px_per_m - margin  # metres from the left end
    zs = z1 - (np.arange(H) + 0.5) / px_per_m
    U, Z = np.meshgrid(us, zs)
    origin = np.array([left_end[0], left_end[1], 0.0]) + n * w["thickness"] / 2
    pts = origin + U[..., None] * right + Z[..., None] * np.array([0.0, 0.0, 1.0])
    uv, depth = _project(cam, pts.reshape(-1, 3))
    mx = uv[:, 0].reshape(H, W).astype(np.float32)
    my = uv[:, 1].reshape(H, W).astype(np.float32)
    bad = (depth.reshape(H, W) <= 0) | ~np.isfinite(mx) | ~np.isfinite(my)
    mx[bad], my[bad] = -1, -1
    img = ws.photo_image(photo)
    out = cv2.remap(img, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(90, 90, 90))
    rel = f"extraction/facades/{photo}_{wall_id}.png"
    (pj.root / rel).parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(pj.root / rel), out)
    ph = ws.state["photos"][photo]
    ph.setdefault("facades", {})[wall_id] = {"file": rel, "px_per_m": px_per_m, "left_m": -margin, "top_z": z1, "size": [W, H]}
    ws.save(f"Facade of {wall_id} from {photo}", baseline=True)
    # the view for the agent: a grid in metres, the wall's ends and its top
    vis = out.copy()
    step = 0.5 if px_per_m >= 60 else 1.0
    for k in range(int(math.ceil((-margin) / step)), int((L + margin) / step) + 1):
        x = int(round((k * step + margin) * px_per_m))
        major = abs(k * step - round(k * step)) < 1e-6
        cv2.line(vis, (x, 0), (x, H - 1), (255, 140, 0), 2 if major else 1)
        if major:
            cv2.putText(vis, f"{k * step:g}", (x + 3, H - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 140, 0), 2)
    for k in range(int(math.ceil(z0 / step)), int(z1 / step) + 1):
        y = int(round((z1 - k * step) * px_per_m))
        major = abs(k * step - round(k * step)) < 1e-6
        cv2.line(vis, (0, y), (W - 1, y), (255, 140, 0), 2 if major else 1)
        if major:
            cv2.putText(vis, f"z {k * step:+g}", (4, y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 140, 0), 2)
    for x_m in (0.0, L):
        x = int(round((x_m + margin) * px_per_m))
        cv2.line(vis, (x, 0), (x, H - 1), (0, 0, 255), 2)
    yt = int(round((z1 - z_top) * px_per_m))
    cv2.line(vis, (0, yt), (W - 1, yt), (0, 0, 255), 1)
    view = ws.view(f"{photo}_{wall_id}_facade", _fit(vis, 1600)[0] if max(W, H) > 1600 else vis, jpeg=True)
    side = "start" if left_end is a else "end"
    text = (
        f"{wall_id} seen in {photo}, straightened: {W}x{H} px at {px_per_m} px/m ({rel}). Pixel (x, y) is "
        f"{1 / px_per_m:g} m: along the wall = x/{px_per_m} - {margin:g} m from its left end (its {side}), "
        f"height z = {z1:.2f} - y/{px_per_m} m. Red: the wall's ends and its modelled top (z {z_top:.2f}). "
        "Only things in the wall's plane are to scale."
    )
    return ToolResult(text, images=[view])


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
LOOK AT EVERYTHING FIRST, THEN BUILD. The photos show what plans leave out (the roof above all),
so the house is understood from all its sources before the first wall; then it is built in one go
and checked against the photos at each stage. Look at pages and photos with view_page /
view_photo (they read every format, AVIF and HEIC too; crop= zooms in), not by opening the files;
everything needed is in these tools, so do not write image-analysis or conversion scripts,
install packages or look for source code. model_schema lists the model's fields.

1. SURVEY. add_sources with the plan PDFs/scans and the photos (a file that is already there is
   skipped); look at the contact sheets. Then view and classify_source EVERY page and photo:
   pages as floor_plan (with its level_id: KG/Keller = basement, EG = ground, OG/DG =
   upper/attic), section (Schnitt, with heights), elevation (Ansicht, with the facing N/E/S/W),
   site_plan, detail, text (area lists) or other (copies too), with the printed title and scale;
   photos as facade (with the facing), aerial, interior or other. For every outside photo (and
   elevation) write shows=: the roof of each part (shape, ridge direction, cross gables, hips,
   dormers, roughly how steep), storeys, materials, porch, canopy, terrace, garage. Aerial and
   corner photos say most about the roof: look at them closely (crop=). Interior photos get shows=
   too: the room, a sloped ceiling, a dormer niche or roof window, the view, the furniture (they
   tell which dormers are over the user's rooms). note_source is for free
   remarks; a file taken for the wrong thing: set_source_kind; one that does not belong:
   remove_source. The wall and roof tools wait until this is done.
2. describe_house: the house as plans and photos show it together, in a few sentences (kind of
   house and which part of it, storeys, each roof, garage, materials, what is unclear), with each
   dormer over the rooms it lights and the evidence (interior photos, what is beside it outside).
   A neighbour's half or a joined house: a shell only (outer walls, the roof), nothing more. Then,
   once, ask_user only what neither the plans nor the photos settle and that changes the model
   a lot, each with your recommendation, and go on: do not wait to know everything.
3. A phone photo of a paper plan: rectify_page with the sheet's four corners first. Then
   normalize_page each floor plan so all levels share one orientation (same facade the same way).
4. calibrate_scale with dimension lines along both axes (the dimensions are the truth; German
   plans write 3,51⁵ = 3.515 m, 36⁵ = 0.365 m). The scale should be a standard one (1:50, 1:100).
   NO DIMENSIONS (estate-agent plans, sketches): assume one, at once, and move on. Measure an
   interior door opening on view_page (calibrate_scale across it, 0.885 m), or a bed's length
   (2.00 m), a bathtub (1.70 m), a garage's width (3.0 m). Check with a second object; then write
   the model. write_model warns when door widths or wall thicknesses say the scale is off, and
   note the assumption (meta.notes). A coloured plan may arrive as a photo: set_source_kind.
5. set_origin on every level page at the same physical corner, with its level_id. The page then
   has a standard sheet (made by itself, kept in step with scale and origin): the drawing in the
   house frame at 100 px per metre, the same grid for all levels. view_page with standard=true
   shows it with a grid in metres, a quick check that the levels sit on each other.
6. Walls, quickest route first: detect_walls(page), then build_from_plan(page, walls="detected",
   openings="detected") builds its candidates at once (ends joined, thickness from the plan; the
   gaps as windows where glass is drawn in an outside wall, else doors); overlay_plan, then
   remove_element what is not a wall (furniture drawn in the wall colour), update_elements the
   openings of the wrong kind, and add what is missing.
   To read walls yourself: view_page crops (grid = page px), profile across walls for faces and
   thickness and along a wall's middle for its doors and windows (the gaps), then
   build_from_plan with the walls and openings as you read them, in page px (centre-line ends,
   opening centres or edges): it converts to metres, closes corners, finds each opening's wall
   and offset. No arithmetic by hand.
   Exterior 36.5/30/24 cm, interior 17.5/11.5 cm. A coloured plan (furniture, plants, lawn drawn
   in): detect_walls and profile with wall_color="auto" (or the walls' #rrggbb) so only the wall
   fill counts (profile also marks blue glass).
7. Rooms: add_rooms(page, rooms=[{"name", "at": [x, y]}]) makes every enclosed space a room,
   named by a point inside it (its label on the plan); a terrace or balcony goes in with
   write_model (outdoor: true). A space that should be two rooms, or two that should be one, is a
   wall missing or too many. Check every level with overlay_plan and fix what does not sit on the
   ink (update_element, move_wall_point). The user sees the overlay live and can drag corners.
8. Fit a camera to one or two outside photos now, with the walls standing (aerial and corner
   photos first): photo_landmarks numbers the model's corners (walls at floor and top, window and
   door corners); calibrate_photo with 5-8 of them as [u, v, "K12"], spread over two facades (the
   focal length comes from the file when the camera wrote it), then refine_photo_camera. Check
   project_model: the walls should sit on the photo's walls. Only corners at a floor and plan
   corners are exact: every height you guess (a window head, a door taken as 2.1 m, an eave) goes
   in free_z, or it bends the camera. A drone photo looks down from above the eaves. Along a
   facade seen at a slant a few pixels are metres: place things along it (a dormer, a chimney)
   from the photo that sees that side most squarely, and by what is beside them (the gable's
   verge, the window below, the chimney), not from a slanting view's numbers. Heights from
   sections, or from the photo (locate_on_photo on a wall plane, triangulate between two photos).
9. The roof, as described and photographed: add_house_roof puts one roof over the house from its
   walls, any right-angled shape (L, T, U): kind hip (Walmdach), gable (Satteldach, gable walls
   raised), shed (Pultdach) or flat; exclude_rooms for a part with its own roof (a garage, a
   cross gable: then a second add_house_roof with only_rooms, or add_roof over one rectangle),
   cover_rooms for a covered terrace; each dormer with add_dormer (front, cheeks, its roof,
   windows, the hole in the main roof: one step) over the rooms your survey put it over (its
   windows in those rooms' outer wall line), a roof window add_skylight. Right after each
   roof, project_model on the fitted photos and fix ridge_z / eave_z / pitch_deg / overhang until
   it sits on the photo's roof. Stairs with add_stair + fit_stair_well. Floor above the garden:
   set_ground, then add_entrance_steps. Missed bits: add_wall, add_openings (at plan metres),
   add_pillar, add_skylight. Many at once: add_furniture_list, update_elements (e.g. all window
   frames: kind="windows").
10. Then the rest from the photos: the facade in one step (set_facade: brick_red, plaster_exterior
   or match_material), single walls that differ (set_wall_finish), roof material, windows and
   doors as built, porch, balcony, chimney and canopy, interior finishes from the interior photos.
   No furniture unless the user asks for it: rooms stay empty to walk through.
   Re-calibrate after big changes. Record assumptions (source / confidence fields, set_notes) and
   say what is uncertain."""


def extraction_guide(pj: Project) -> ToolResult:
    """How to extract a house from plans and photos with these tools, step by step. Read it before
    starting an extraction or photo fit."""
    return ToolResult(GUIDE)


from torins_core.photo_fit import photo_landmarks, refine_photo_camera  # noqa: E402
from torins_core.plan_build import PLAN_TOOLS  # noqa: E402

EXTRACT_TOOLS = {
    f.__name__: f
    for f in (
        photo_landmarks,
        refine_photo_camera,
        extraction_guide,
        add_sources,
        list_sources,
        classify_source,
        describe_house,
        note_source,
        set_source_kind,
        remove_source,
        view_page,
        rectify_page,
        normalize_page,
        calibrate_scale,
        clear_calibrations,
        set_origin,
        standardize_page,
        convert,
        measure,
        profile,
        detect_walls,
        overlay_plan,
        write_model,
        read_model,
        fit_rooms,
        move_wall_point,
        view_photo,
        calibrate_photo,
        project_model,
        locate_on_photo,
        triangulate,
        rectify_facade,
    )
} | PLAN_TOOLS
