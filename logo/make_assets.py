"""Derived logo files from the master logo/torins.png (the mark and the word "Torins" on white).

    uv run --project packages/core python logo/make_assets.py

- logo/torins-lockup.png: mark and word, transparent background (README, docs)
- logo/torins-mark.png: the mark alone, transparent, square
- apps/desktop/resources/icon.png: the app icon, the mark on a white rounded square (shows on light
  and dark docks alike)
- apps/desktop/src/renderer/src/assets/mark.png: the mark for the app's title bar and Home

Near-white connected to the border becomes transparent (the house's cream front is warmer than
that, so it stays), with the anti-aliased edge turned into alpha against white.
"""

from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def transparent(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    whiteish = (img.min(axis=2) >= 246) & (img.max(axis=2).astype(int) - img.min(axis=2) <= 6)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(whiteish.astype(np.uint8), connectivity=4)
    border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    # and white enclosed by the word (the inside of the "o"); the mark's cream front has specks
    # of near-white, so enclosed white on the left (the mark) stays
    word = {i for i in range(1, n) if stats[i, cv2.CC_STAT_LEFT] > w * 0.4}
    bg = np.isin(lab, list(border | word)) & whiteish
    # the edge: pixels next to the background mix the colour with white; turn white into alpha
    ring = cv2.dilate(bg.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) & ~bg
    f = img.astype(np.float32) / 255
    a = np.ones((h, w), np.float32)
    a[bg] = 0
    a_ring = np.clip((1 - f[ring]).max(axis=1) / 0.85, 0, 1)
    a[ring] = a_ring
    out = f.copy()
    safe = np.maximum(a_ring, 1e-3)[:, None]
    out[ring] = np.clip((f[ring] - (1 - a_ring)[:, None]) / safe, 0, 1)
    rgba = np.dstack([out, a]) * 255
    return rgba.round().astype(np.uint8)


def bbox(rgba: np.ndarray, x0: int = 0, x1: int | None = None) -> tuple[int, int, int, int]:
    ys, xs = np.where(rgba[:, x0:x1, 3] > 8)
    return x0 + xs.min(), ys.min(), x0 + xs.max() + 1, ys.max() + 1


def pad_square(rgba: np.ndarray, margin: float) -> np.ndarray:
    h, w = rgba.shape[:2]
    s = int(max(h, w) * (1 + 2 * margin))
    out = np.zeros((s, s, 4), np.uint8)
    y, x = (s - h) // 2, (s - w) // 2
    out[y : y + h, x : x + w] = rgba
    return out


def over(rgba: np.ndarray, bg: np.ndarray) -> np.ndarray:
    a = rgba[..., 3:4].astype(np.float32) / 255
    rgb = rgba[..., :3].astype(np.float32) * a + bg[..., :3].astype(np.float32) * (1 - a)
    alpha = np.maximum(rgba[..., 3], bg[..., 3])
    return np.dstack([rgb.round().astype(np.uint8), alpha])


def rounded_tile(size: int, radius: float, color=(255, 255, 255)) -> np.ndarray:
    big = size * 4
    m = np.zeros((big, big), np.uint8)
    r = int(radius * big)
    cv2.rectangle(m, (r, 0), (big - r, big), 255, -1)
    cv2.rectangle(m, (0, r), (big, big - r), 255, -1)
    for cx, cy in ((r, r), (big - r, r), (r, big - r), (big - r, big - r)):
        cv2.circle(m, (cx, cy), r, 255, -1, cv2.LINE_AA)
    m = cv2.resize(m, (size, size), interpolation=cv2.INTER_AREA)
    tile = np.zeros((size, size, 4), np.uint8)
    tile[..., :3] = color[::-1]
    tile[..., 3] = m
    return tile


def save(path: Path, rgba: np.ndarray, size: int | None = None) -> None:
    if size:
        rgba = cv2.resize(rgba, (size, size), interpolation=cv2.INTER_AREA)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), rgba)
    print(path.relative_to(ROOT), rgba.shape[1], "x", rgba.shape[0])


def main() -> None:
    img = cv2.imread(str(HERE / "torins.png"))
    rgba = transparent(img)
    x0, y0, x1, y1 = bbox(rgba)
    save(HERE / "torins-lockup.png", rgba[y0 - 20 : y1 + 20, x0 - 20 : x1 + 20])
    # the mark: everything left of the gap before the word
    cols = (rgba[:, :, 3] > 8).any(axis=0)
    gap = next(x for x in range(int(img.shape[1] * 0.3), img.shape[1]) if not cols[x : x + 25].any())
    mx0, my0, mx1, my1 = bbox(rgba, 0, gap)
    mark = pad_square(rgba[my0:my1, mx0:mx1], 0.02)
    save(HERE / "torins-mark.png", mark, 1024)
    save(ROOT / "apps/desktop/src/renderer/src/assets/mark.png", mark, 128)
    icon = over(cv2.resize(pad_square(rgba[my0:my1, mx0:mx1], 0.14), (1024, 1024), interpolation=cv2.INTER_AREA), rounded_tile(1024, 0.22))
    save(ROOT / "apps/desktop/resources/icon.png", icon, 512)


if __name__ == "__main__":
    main()
