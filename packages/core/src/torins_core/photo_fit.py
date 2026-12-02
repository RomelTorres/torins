"""Finding a photo's camera without typing 3D coordinates, and fitting it to the photo's edges.

photo_landmarks: numbered points of the model that are easy to see on photos (outside wall corners
at the ground and at the top, window and door corners on the outside faces, roof eave corners and
ridge ends). calibrate_photo accepts them by number ([u, v, "K12"]), so an agent only has to read
pixels, not work out coordinates.

refine_photo_camera: from a rough camera (a few landmarks clicked), adjust the camera so the
model's outline lands on the photo's edges: the model's edges are sampled as 3D points, the
photo's edges become a distance map (Canny + distance transform, blurred), and Gauss-Newton moves
the camera (rotation, position, focal length) to bring the samples onto edges. The clicked points
stay in the fit with a small weight so the camera cannot slide off along a repeated pattern.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from torins_core.project import Project
from torins_core.tools import ToolError, ToolResult


# --------------------------------------------------------------------------- landmarks
def landmarks(model: dict) -> list[dict]:
    """[{"id", "label", "xyz"}]: wall corners (outside faces) at the floor and the top, opening
    corners on outside walls, roof corners."""
    from torins_core import rooms as rm
    from torins_core.roofs import RoofError, faces

    out: list[dict] = []

    def add(prefix: str, label: str, xyz) -> None:
        out.append({"id": f"{prefix}{len(out)}", "label": label, "xyz": [round(float(v), 3) for v in xyz]})

    for lv in model.get("levels", []):
        walls = lv.get("walls", [])
        if not walls:
            continue
        z0 = float(lv.get("elevation", 0.0))
        h0 = float(lv.get("wall_height", 2.7))
        region = rm.wall_region(walls)
        outers = rm._polys(region)
        if not outers:
            continue
        filled = rm._union([rm._cs(p) for p in outers])
        for poly in outers:
            for x, y in poly:
                h = _height_at(walls, (x, y), h0)
                add("K", f"{lv['id']} outside corner ({x:.2f}, {y:.2f}) at the floor", (x, y, z0))
                add("K", f"{lv['id']} outside corner ({x:.2f}, {y:.2f}) at the wall top", (x, y, z0 + h))
        byid = {w["id"]: w for w in walls}
        for op in lv.get("openings", []):
            w = byid.get(op.get("wall_id"))
            if w is None:
                continue
            a, b = np.asarray(w["start"], float), np.asarray(w["end"], float)
            L = float(np.linalg.norm(b - a))
            if L < 1e-6:
                continue
            u = (b - a) / L
            n = np.array([-u[1], u[0]])
            t = float(w.get("thickness", 0.15)) / 2
            mid = a + u * float(op["offset"])
            side = None
            for s in (1, -1):  # the outside face: the side that is not inside the house
                probe = mid + n * s * (t + 0.15)
                if not _inside_cs(filled, probe):
                    side = s
            if side is None:
                continue  # an inside wall
            face = mid + n * side * t
            hw = float(op["width"]) / 2
            z_lo = z0 + float(op.get("sill_height", 0.0))
            z_hi = z_lo + float(op["height"])
            kind = op.get("type", "opening")
            for lab, d, z in (("bottom left", -hw, z_lo), ("bottom right", hw, z_lo), ("top right", hw, z_hi), ("top left", -hw, z_hi)):
                p = face + u * d * (-side)  # left/right as seen from outside
                add("K", f"{kind} {op['id']} {lab} (seen from outside)", (p[0], p[1], z))
    for rf in model.get("roofs", []):
        try:
            fs = faces(rf)
        except RoofError:
            continue
        zs = [p[2] for f in fs for p in f]
        lo, hi = min(zs), max(zs)
        seen = set()
        for f in fs:
            for p in f:
                key = (round(p[0], 2), round(p[1], 2), round(p[2], 2))
                if key in seen:
                    continue
                seen.add(key)
                what = "eave corner" if p[2] < lo + 0.02 else "ridge end" if p[2] > hi - 0.02 else "hip/valley point"
                if what == "hip/valley point":
                    continue
                add("K", f"roof {rf['id']} {what} ({p[0]:.2f}, {p[1]:.2f})", p)
    for i, k in enumerate(out):
        k["id"] = f"K{i}"
    return out


def _height_at(walls: list[dict], p, default: float) -> float:
    """The top of the wall whose centre line passes nearest p."""
    best, h = math.inf, default
    for w in walls:
        a, b = np.asarray(w["start"], float), np.asarray(w["end"], float)
        d = b - a
        t = 0.0 if not d.any() else float(np.clip((np.asarray(p) - a) @ d / (d @ d), 0, 1))
        dist = float(np.linalg.norm(a + d * t - p))
        if dist < best:
            best, h = dist, float(w.get("height") or default)
    return h


def _inside_cs(cs, p) -> bool:
    import manifold3d as m3

    tiny = m3.CrossSection.square((0.002, 0.002)).translate((float(p[0]) - 0.001, float(p[1]) - 0.001))
    return (cs ^ tiny).area() > 1e-8


def edge_samples(model: dict, step: float = 0.15) -> np.ndarray:
    """3D points along the model's main edges (outside corners, wall tops and bases, opening
    frames, roof edges), every ``step`` m."""
    from torins_core.roofs import RoofError, faces

    segs: list[tuple] = []
    ks = landmarks(model)
    by_label = {}
    for k in ks:
        by_label.setdefault(k["label"].split(" (")[0].rsplit(" ", 2)[0], []).append(k)
    # outside corners: pairs (floor, top) in order, and the outline at both heights
    corners = [k for k in ks if "outside corner" in k["label"]]
    floor = [k for k in corners if k["label"].endswith("at the floor")]
    top = [k for k in corners if k["label"].endswith("at the wall top")]
    for f, t in zip(floor, top, strict=False):
        segs.append((f["xyz"], t["xyz"]))
    for ring in (floor, top):
        for i in range(len(ring)):
            a, b = ring[i - 1], ring[i]
            if a["label"].split(" ")[0] == b["label"].split(" ")[0]:
                segs.append((a["xyz"], b["xyz"]))
    ops = [k for k in ks if "(seen from outside)" in k["label"]]
    for i in range(0, len(ops) - 3, 4):
        q = [ops[i + j]["xyz"] for j in range(4)]
        segs += [(q[j], q[(j + 1) % 4]) for j in range(4)]
    for rf in model.get("roofs", []):
        try:
            for f in faces(rf):
                segs += [(f[j - 1], f[j]) for j in range(len(f))]
        except RoofError:
            pass
    pts = []
    for a, b in segs:
        a, b = np.asarray(a, float), np.asarray(b, float)
        n = max(2, int(np.linalg.norm(b - a) / step) + 1)
        pts.append(a + (b - a) * np.linspace(0, 1, n)[:, None])
    return np.concatenate(pts) if pts else np.zeros((0, 3))


def visible_edges(cam: dict, parts, scale: float, max_points: int = 2500) -> np.ndarray:
    """3D points on the model's edges as the camera sees them (hidden lines removed): outlines
    between parts and creases within one, from a z-buffer render, lifted back to 3D by depth."""
    from torins_core.extract import _raster

    zb: list = []
    ids, nrm, keep = _raster(cam, parts, scale, None, zb)
    z = zb[0]
    H, W = ids.shape
    edge = np.zeros((H, W), dtype=bool)
    for dy, dx in ((0, 1), (1, 0)):
        a_id, b_id = ids[: H - dy, : W - dx], ids[dy:, dx:]
        crease = (nrm[: H - dy, : W - dx] * nrm[dy:, dx:]).sum(axis=2) < math.cos(math.radians(25))
        e = (a_id != b_id) | ((a_id >= 0) & crease)
        # put the edge on the nearer side (the outline belongs to the front part)
        near_a = z[: H - dy, : W - dx] <= z[dy:, dx:]
        edge[: H - dy, : W - dx] |= e & near_a & (a_id >= 0)
        edge[dy:, dx:] |= e & ~near_a & (b_id >= 0)
    edge[:2], edge[-2:], edge[:, :2], edge[:, -2:] = False, False, False, False
    ys, xs = np.nonzero(edge & np.isfinite(z))
    if len(ys) > max_points:
        pick = np.random.default_rng(0).choice(len(ys), max_points, replace=False)
        ys, xs = ys[pick], xs[pick]
    R, _ = cv2.Rodrigues(np.asarray(cam["rvec"], dtype=np.float64))
    t = np.asarray(cam["tvec"], dtype=np.float64)
    zc = z[ys, xs].astype(np.float64)
    u, v = (xs + 0.5) / scale, (ys + 0.5) / scale
    c = np.stack([(u - cam["cx"]) / cam["f"] * zc, (v - cam["cy"]) / cam["f"] * zc, zc], axis=1)
    return (c - t) @ R  # camera -> world


# --------------------------------------------------------------------------- the edge fit
def _distance_map(img: np.ndarray, max_px: float) -> np.ndarray:
    """Distance (px) to the nearest edge of the photo, capped and smoothed."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    g = cv2.GaussianBlur(g, (5, 5), 1.2)
    v = float(np.median(g))
    edges = cv2.Canny(g, int(max(10, 0.66 * v)), int(min(255, 1.33 * v + 20)))
    dt = cv2.distanceTransform(255 - edges, cv2.DIST_L2, 5)
    dt = np.minimum(dt, max_px).astype(np.float32)
    return cv2.GaussianBlur(dt, (0, 0), 1.0)


def _sample(dt: np.ndarray, uv: np.ndarray, cap: float) -> np.ndarray:
    """Bilinear distance-map values at uv; points off the image count as the cap."""
    H, W = dt.shape
    x, y = uv[:, 0], uv[:, 1]
    ok = np.isfinite(x) & np.isfinite(y) & (x >= 0) & (y >= 0) & (x < W - 1) & (y < H - 1)
    out = np.full(len(uv), cap, dtype=np.float64)
    xs, ys = x[ok], y[ok]
    x0, y0 = np.floor(xs).astype(int), np.floor(ys).astype(int)
    fx, fy = xs - x0, ys - y0
    out[ok] = (
        dt[y0, x0] * (1 - fx) * (1 - fy) + dt[y0, x0 + 1] * fx * (1 - fy) + dt[y0 + 1, x0] * (1 - fx) * fy + dt[y0 + 1, x0 + 1] * fx * fy
    )
    return out


def fit_camera_to_edges(
    cam: dict, img: np.ndarray, pts3: np.ndarray, anchors: tuple[np.ndarray, np.ndarray] | None = None, fix_f: bool = False, iters: int = 40
) -> tuple[dict, float, float]:
    """Move the camera so the 3D edge samples land on the photo's edges. Coarse to fine (distance
    caps 40, 15, 6 px of a 1000 px image). Returns (camera, mean edge distance before, after) in
    px of the photo."""
    from torins_core.extract import camera_dict

    w, h = cam["width"], cam["height"]
    s = 1000.0 / max(w, h)
    small = cv2.resize(img, (int(round(w * s)), int(round(h * s))), interpolation=cv2.INTER_AREA)
    pts = np.ascontiguousarray(pts3, dtype=np.float64).reshape(-1, 1, 3)
    cx, cy = cam["cx"] * s, cam["cy"] * s
    p = np.concatenate([cam["rvec"], cam["tvec"], [math.log(cam["f"] * s)]])

    def proj(p, x):
        K = np.array([[math.exp(p[6]), 0, cx], [0, math.exp(p[6]), cy], [0, 0, 1]])
        uv, _ = cv2.projectPoints(x, p[:3], p[3:6], K, None)
        R, _ = cv2.Rodrigues(p[:3])
        z = (x.reshape(-1, 3) @ R.T + p[3:6])[:, 2]
        uv = uv.reshape(-1, 2)
        uv[z <= 0.05] = np.nan
        return uv

    def score(p, dt, cap):
        return float(np.mean(_sample(dt, proj(p, pts), cap)))

    a_px = a_xyz = None
    if anchors is not None and len(anchors[0]):
        a_px = np.asarray(anchors[0], float) * s
        a_xyz = np.ascontiguousarray(anchors[1], dtype=np.float64).reshape(-1, 1, 3)
    before = None
    for cap in (40.0, 15.0, 6.0):
        dt = _distance_map(small, cap)
        if before is None:
            before = score(p, _distance_map(small, 40.0), 40.0)
        wa = 0.3 * math.sqrt(len(pts) / max(1, len(a_px))) if a_px is not None else 0.0

        def resid(p, dt=dt, cap=cap, wa=wa):
            r = _sample(dt, proj(p, pts), cap)
            if a_px is not None:
                d = proj(p, a_xyz) - a_px
                d[~np.isfinite(d)] = cap
                r = np.concatenate([r, wa * np.minimum(np.abs(d.ravel()), 4 * cap)])
            return r

        lam = 1e-2
        r = resid(p)
        cost = float(r @ r)
        for _ in range(iters):
            J = np.empty((len(r), 7))
            for j in range(7):
                if fix_f and j == 6:
                    J[:, j] = 0
                    continue
                d = np.zeros(7)
                d[j] = (2e-3 if j < 3 else 2e-2 if j < 6 else 5e-3) * (cap / 15.0)
                J[:, j] = (resid(p + d) - resid(p - d)) / (2 * d[j])
            A, g = J.T @ J, J.T @ r
            improved = False
            for _ in range(8):
                step = np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-6), -g)
                r2 = resid(p + step)
                c2 = float(r2 @ r2)
                if c2 < cost:
                    p, r, lam, improved = p + step, r2, max(lam / 3, 1e-6), True
                    break
                lam *= 4
            if not improved:
                break
            if abs(cost - c2) < 1e-6 * cost:
                cost = c2
                break
            cost = c2
    after = score(p, _distance_map(small, 40.0), 40.0)
    f = math.exp(p[6]) / s
    return camera_dict(f, cam["cx"], cam["cy"], p[:3], p[3:6], w, h, cam.get("rms_px", 0.0)), before / s, after / s


def refine_with_visibility(
    cam: dict, img: np.ndarray, model: dict, anchors=None, fix_f: bool = False, rounds: int = 3
) -> tuple[dict, float, float]:
    """Alternate: the edges the current camera sees (hidden lines removed), then the edge fit."""
    from torins_core import geometry

    parts = geometry.build(model)
    scale = 500.0 / max(cam["width"], cam["height"])
    first = None
    cur = cam
    after = None
    for _ in range(rounds):
        pts = visible_edges(cur, parts, scale)
        if len(pts) < 30:
            raise ToolError("the model shows too few edges from this camera")
        new, b, a = fit_camera_to_edges(cur, img, pts, anchors, fix_f=fix_f)
        first = b if first is None else first
        if a >= b - 0.05:
            break
        cur, after = new, a
    return cur, first, after if after is not None else first


# --------------------------------------------------------------------------- tools
def photo_landmarks(pj: Project, photo: str = "", near: list[float] | None = None) -> ToolResult:
    """Numbered points of the model that photos show well: outside wall corners at the floor and
    at the wall top, window and door corners on the outside faces (left/right as seen from
    outside), roof eave corners and ridge ends. Use them in calibrate_photo as [u, v, "K12"]
    instead of typing coordinates (mix freely with [u, v, x, y, z]). With photo (calibrated or
    not): a plan sketch with the numbers, and for a calibrated photo the points drawn where the
    camera puts them. near = [x, y]: list the 40 closest to that plan point first."""
    from torins_core.extract import Sources, _project

    m = pj.load()
    ks = landmarks(m)
    if not ks:
        raise ToolError("the model has no walls yet")
    order = ks
    if near:
        order = sorted(ks, key=lambda k: math.dist(k["xyz"][:2], near[:2]))[:40]
    lines = [f"{len(ks)} landmarks (id: what, x y z m):"] + [f"  {k['id']}: {k['label']}  {k['xyz']}" for k in order]
    images = []
    views = pj.root / ".torins" / "views"
    views.mkdir(parents=True, exist_ok=True)
    images.append(_plan_sketch(ks, views / "landmarks-plan.png"))
    if photo:
        ws = Sources(pj)
        ph = ws.photo(photo)
        if ph.get("camera"):
            img = ws.photo_image(photo)
            sc = min(1.0, 1400 / max(img.shape[:2]))
            vis = cv2.resize(img, None, fx=sc, fy=sc) if sc < 1 else img.copy()
            uv, z = _project(ph["camera"], np.array([k["xyz"] for k in ks]))
            for k, (u, v), d in zip(ks, uv * sc, z, strict=True):
                if d > 0 and 0 <= u < vis.shape[1] and 0 <= v < vis.shape[0]:
                    cv2.circle(vis, (int(u), int(v)), 4, (0, 0, 255), -1)
                    cv2.putText(vis, k["id"], (int(u) + 5, int(v) - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3)
                    cv2.putText(vis, k["id"], (int(u) + 5, int(v) - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
            f = views / f"landmarks-{photo}.jpg"
            cv2.imwrite(str(f), vis, [cv2.IMWRITE_JPEG_QUALITY, 85])
            images.append(f)
            lines.append(f"(the landmarks on {photo} where its current camera puts them: red dots)")
    return ToolResult("\n".join(lines), images)


def _plan_sketch(ks: list[dict], path) -> object:
    """A plan view with the landmarks' numbers (floor corners, openings, roof)."""
    xy = np.array([k["xyz"][:2] for k in ks])
    lo, hi = xy.min(axis=0) - 1, xy.max(axis=0) + 1
    s = 900 / max(hi - lo)
    W, H = int((hi[0] - lo[0]) * s), int((hi[1] - lo[1]) * s)
    img = np.full((H + 20, W + 20, 3), 255, np.uint8)

    def P(p):
        return int(10 + (p[0] - lo[0]) * s), int(10 + (hi[1] - p[1]) * s)

    done = set()
    for k in ks:
        if k["label"].endswith("wall top"):
            continue  # same plan point as the floor corner
        q = P(k["xyz"])
        col = (0, 120, 255) if k["label"].startswith("roof") else (0, 160, 0) if "outside)" in k["label"] else (200, 0, 0)
        cv2.circle(img, q, 3, col, -1)
        key = (q[0] // 6, q[1] // 6)
        if key in done:
            continue
        done.add(key)
        top = next((t["id"] for t in ks if t["label"].endswith("wall top") and t["xyz"][:2] == k["xyz"][:2]), None)
        text = k["id"] + (f"/{top}" if top and k["label"].endswith("floor") else "")
        cv2.putText(img, text, (q[0] + 4, q[1] - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.38, col, 1)
    cv2.putText(
        img,
        "blue: wall corner floor/top  green: window/door corners  orange: roof   (north up)",
        (10, H + 14),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.4,
        (0, 0, 0),
        1,
    )
    cv2.imwrite(str(path), img)
    return path


def resolve_points(model: dict, points: list) -> list[list[float]]:
    """calibrate_photo points: [u, v, x, y, z] or [u, v, "K12"] (a landmark) -> [u, v, x, y, z]."""
    ks = None
    out = []
    for i, p in enumerate(points):
        if len(p) == 3 and isinstance(p[2], str):
            ks = ks or {k["id"]: k for k in landmarks(model)}
            k = ks.get(p[2].strip().upper())
            if k is None:
                raise ToolError(f"point {i}: no landmark {p[2]!r} (photo_landmarks lists them)")
            out.append([float(p[0]), float(p[1]), *k["xyz"]])
        elif len(p) == 5:
            out.append([float(v) for v in p])
        else:
            raise ToolError(f'point {i}: give [u, v, x, y, z] or [u, v, "K12"]')
    return out


def refine_photo_camera(pj: Project, photo: str, fix_focal: bool = False) -> ToolResult:
    """Fine-tune a photo's camera so the model's edges (outside corners, wall tops and bases,
    window and door frames, roof edges) fall on the photo's edges. Needs a rough camera first
    (calibrate_photo with 4-6 landmarks is enough). Keeps the result only if it fits better; the
    clicked points still count, a little. Then check with project_model. The focal length stays
    as it is when it came from the file or from focal_35mm; fix_focal keeps it in any case."""
    from torins_core.extract import Sources, _need_camera, project_model

    ws = Sources(pj)
    cam = _need_camera(ws, photo)
    m = pj.load()
    img = ws.photo_image(photo)
    ph = ws.photo(photo)
    anchors = None
    if ph.get("points"):
        anchors = (np.array([q["px"] for q in ph["points"]]), np.array([q["xyz"] for q in ph["points"]]))
    fix_focal = fix_focal or bool(cam.get("focal_known"))  # from the file or the agent: a fact, not a guess
    new, before, after = refine_with_visibility(cam, img, m, anchors, fix_f=fix_focal)
    if cam.get("focal_known"):
        new["focal_known"] = True
    moved = math.dist(new["position"], cam["position"])
    low = 4.0 if ph.get("type") == "aerial" else 0.3
    if float(new["position"][2]) < low <= float(cam["position"][2]):
        return ToolResult(f"{photo}: the edge fit put the camera {new['position'][2]:.1f} m above the ground, which cannot be; camera kept")
    if after >= before - 0.05:
        return ToolResult(f"{photo}: no better fit found (mean distance of model edges to photo edges {before:.1f} px); camera kept")
    ph["camera"] = new
    ws.save(f"Camera of {photo} fitted to its edges")
    res = project_model(pj, photo)
    return ToolResult(
        f"{photo}: camera fitted to the photo's edges: mean distance of model edges to photo edges {before:.1f} -> {after:.1f} px; "
        f"camera moved {moved:.2f} m, hfov {cam['hfov_deg']:.1f} -> {new['hfov_deg']:.1f} deg. Check the overlay: if the "
        f"outline sits on the wrong edges (a hedge, a shadow), calibrate again with more landmarks.\n" + res.text,
        res.images,
    )
