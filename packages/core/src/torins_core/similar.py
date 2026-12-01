"""How alike two surfaces look: a patch of a photo against material thumbnails.

No learned model: colour (CIELAB mean and spread; the hue counts more than the brightness, which a
photo's light changes most) and pattern (gradient directions, rotation-invariant local binary patterns and edge density
at three scales, compared across neighbouring scales because a photo's scale is unknown). The two
are combined so that pattern leads: colour only decides between patterns about equally close.
"""

from __future__ import annotations

import numpy as np

SIZE = 128  # pixels the pattern is measured on
_UNIFORM = None  # LBP code -> bin, made on first use (rotation-invariant uniform: 0..8 set bits, 9 = the rest)


def _cv2():
    import cv2

    return cv2


def prepare(img: np.ndarray, sphere: bool = False) -> np.ndarray:
    """A BGR picture as a square SIZE x SIZE sample of the surface. sphere: a material rendered on a
    ball (Poly Haven's and ambientCG's thumbnails): only its middle, which faces the camera, is the surface."""
    cv2 = _cv2()
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    img = img[..., :3]
    h, w = img.shape[:2]
    if sphere:
        s = int(min(h, w) * 0.36)
        img = img[h // 2 - s // 2 : h // 2 + s // 2, w // 2 - s // 2 : w // 2 + s // 2]
    else:  # the largest centred square
        s = min(h, w)
        img = img[(h - s) // 2 : (h - s) // 2 + s, (w - s) // 2 : (w - s) // 2 + s]
    return cv2.resize(img, (SIZE, SIZE), interpolation=cv2.INTER_AREA)


def colour(img: np.ndarray) -> np.ndarray:
    """[L, a, b] mean and spread (CIELAB, L in 0..100)."""
    cv2 = _cv2()
    lab = cv2.cvtColor(img.astype(np.float32) / 255, cv2.COLOR_BGR2LAB).reshape(-1, 3)
    return np.concatenate([lab.mean(0), lab.std(0)])


def colour_distance(a: np.ndarray, b: np.ndarray) -> float:
    d = a - b
    # hue (a, b) fully, brightness at a third: the photo's light shifts it, match_color fixes it
    return float(np.sqrt((d[0] / 3) ** 2 + d[1] ** 2 + d[2] ** 2) + 0.5 * np.abs(d[3:]).sum() / 3)


def _uniform() -> np.ndarray:
    """Rotation-invariant uniform LBP ("riu2"): a uniform code (at most two 0/1 changes around the
    circle: an edge, a corner, a line end, a flat spot) counts by how many neighbours are brighter,
    which does not change when the surface is turned; every other code is noise and shares bin 9."""
    global _UNIFORM
    if _UNIFORM is None:
        table = np.full(256, 9, np.int64)
        for code in range(256):
            bits = [(code >> i) & 1 for i in range(8)]
            if sum(bits[i] != bits[(i + 1) % 8] for i in range(8)) <= 2:
                table[code] = sum(bits)
        _UNIFORM = table
    return _UNIFORM


def _level(g: np.ndarray) -> np.ndarray:
    cv2 = _cv2()
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    ang = np.mod(np.arctan2(gy, gx), np.pi)  # direction without sign
    hog = np.bincount(np.minimum((ang / np.pi * 8).astype(int), 7).ravel(), weights=mag.ravel(), minlength=8)
    hog = hog / max(hog.sum(), 1e-6)
    hog = np.roll(hog, -int(np.argmax(hog)))  # strongest direction first: a turned pattern still matches
    c = g[1:-1, 1:-1]
    code = np.zeros(c.shape, np.int64)
    for i, (dy, dx) in enumerate(((-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1))):
        # "as bright" within a hair: in flat areas neighbours are equal, and a platform's last-digit
        # rounding (ARM vs x86 in OpenCV's filters) must not flip them
        code |= (g[1 + dy : g.shape[0] - 1 + dy, 1 + dx : g.shape[1] - 1 + dx] >= c - 1e-3).astype(np.int64) << i
    lbp = np.bincount(_uniform()[code].ravel(), minlength=10).astype(np.float64)
    lbp /= lbp.sum()
    edges = np.array([(mag > 0.5).mean(), mag.mean() / 4])
    return np.concatenate([hog, lbp, edges])


def pattern(img: np.ndarray) -> list[np.ndarray]:
    """Pattern measures at three scales (full, half, quarter), on brightness normalised so that
    lighting and contrast do not count."""
    cv2 = _cv2()
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    g = (g - g.mean()) / max(float(g.std()), 1.0)
    out = []
    for _ in range(3):
        out.append(_level(g))
        g = cv2.pyrDown(g)
    return out


def pattern_distance(a: list[np.ndarray], b: list[np.ndarray]) -> float:
    """The best match over scale offsets of -1, 0, +1 levels (the photo's scale is unknown)."""
    best = np.inf
    for off in (-1, 0, 1):
        pairs = [(a[i], b[i + off]) for i in range(len(a)) if 0 <= i + off < len(b)]
        d = np.mean([np.abs(x - y).sum() for x, y in pairs])
        best = min(best, float(d) + 0.05 * abs(off))
    return best


def rank(target: np.ndarray, candidates: dict[str, np.ndarray], spheres: set[str] = frozenset()) -> list[dict]:
    """Candidates (id -> BGR picture) ordered by likeness to the target picture. Each: id, score
    (0..1, 1 = best of these), colour_rank, pattern_rank (1 = closest)."""
    t = prepare(target)
    tc, tp = colour(t), pattern(t)
    rows = []
    for cid, img in candidates.items():
        c = prepare(img, cid in spheres)
        rows.append((cid, colour_distance(tc, colour(c)), pattern_distance(tp, pattern(c))))
    if not rows:
        return []
    by_c = {r[0]: i + 1 for i, r in enumerate(sorted(rows, key=lambda r: r[1]))}
    by_p = {r[0]: i + 1 for i, r in enumerate(sorted(rows, key=lambda r: r[2]))}
    # relative to the best candidate, but never to less than a real pattern difference (0.25; the same
    # pattern measures ~0.02 apart, another scale of it ~0.8, another pattern ~3): otherwise two
    # near-identical candidates differ "100 %" by rounding noise and colour can no longer decide
    best_p = max(min(r[2] for r in rows), 0.25)
    # pattern: how much worse than the best candidate's; colour: a Lab distance capped at "clearly
    # different" (25), at half weight, so it decides between near-equal patterns but cannot outvote
    # a clearly better pattern (use_material's match_color fixes the colour, nothing fixes a pattern)
    total = {cid: (p / best_p - 1) + 0.5 * min(c / 25, 1) for cid, c, p in rows}
    worst = max(max(total.values()), 1e-6)
    out = [
        {"id": cid, "score": round(1 - total[cid] / worst, 3), "colour_rank": by_c[cid], "pattern_rank": by_p[cid]} for cid, _, _ in rows
    ]
    return sorted(out, key=lambda r: -r["score"])


def mean_hex(img: np.ndarray) -> str:
    """The picture's average colour as #rrggbb (for use_material's match_color)."""
    b, g, r = (int(round(v)) for v in img.reshape(-1, img.shape[-1])[:, :3].mean(0))
    return f"#{r:02x}{g:02x}{b:02x}"
