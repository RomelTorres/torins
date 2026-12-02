"""Turn the frames from apps/desktop/test/record.mjs into the README's animations (docs/media/):
animated WebP (full colour, small), or GIF with --gif.

    uv run --project packages/core python scripts/make_gifs.py FRAMES_DIR [scene ...] [--gif]

Per scene: which frames, how wide, how fast, and an optional crop (x0, y0, x1, y1 as fractions of
the frame). One shared palette per GIF (adaptive over sampled frames) keeps colours steady and the
file small.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "media"

SCENES = {
    # name: (step, width, ms per frame, crop or None, hold last frame ms)
    "orbit": (2, 720, 110, None, 0),
    "walk": (2, 720, 100, None, 1200),
    "photo": (2, 800, 160, None, 2500),
    "agent": (1, 900, 140, None, 4000),
    "adjust": (1, 900, 150, None, 1500),
    "plans": (1, 900, 110, None, 2000),
}
FIRST = {"agent": 75}  # the change lands within these; the rest is waiting


def redact_terminal(im: Image.Image) -> Image.Image:
    """Cover what an agent's terminal shows about the account: Claude Code's banner lines under its
    version (plan, folder) and its indented yellow notices (usage limits, with the reset time and
    time zone). The prompt, the answer and "auto mode" stay."""
    a = np.asarray(im).copy()
    W = a.shape[1]
    r, g, b = (a[..., k].astype(int) for k in range(3))
    dark = (r < 45) & (g < 45) & (b < 50)
    rows = np.where(dark[:, : W // 2].mean(axis=1) > 0.5)[0]
    if not len(rows):
        return im
    y0, y1 = rows.min(), rows.max()
    cols = np.where(dark[y0:y1].mean(axis=0) > 0.5)[0]
    x0, x1 = cols.min(), cols.max()
    bg = np.median(a[y0:y1, x0:x1][dark[y0:y1, x0:x1]], axis=0).astype(np.uint8)
    term = a[y0:y1, x0:x1]
    tr, tg, tb = (term[..., k].astype(int) for k in range(3))
    light = (tr + tg + tb) > 300
    # the banner: text lines beside the mascot (orange blocks at the far left)
    mascot = (tr > 190) & (tg > 80) & (tg < 150) & (tb < 110)
    mrows = np.where(mascot[:, : int(0.08 * (x1 - x0))].any(axis=1))[0]
    groups = _runs(mrows, 3)
    big = [
        g for g in groups if g[1] - g[0] > 40
    ]  # the mascot is tall; cursors and text are not
    if big:
        m0, m1 = big[0]
        mx = (
            _runs(np.where(mascot[m0 : m1 + 1].any(axis=0))[0], 6)[0][1] + 8
        )  # the mascot: the first run of orange columns
        span = m1 - m0
        lines = np.where(light[m0 : m1 + span // 2, mx:].any(axis=1))[0] + m0
        if len(lines):
            starts = [lines[0]] + [
                lines[i] for i in range(1, len(lines)) if lines[i] - lines[i - 1] > 3
            ]
            if len(starts) > 1:  # keep the first line (the version)
                term[starts[1] - 3 : m1 + span // 2, mx:] = bg
    # indented yellow notices
    yellow = (tr > 200) & (tg > 150) & (tb < 90)
    indent = int(0.09 * (x1 - x0))
    for a0, a1 in _runs(np.where(yellow.any(axis=1))[0], 3):  # each yellow text line
        if not yellow[
            a0 : a1 + 1, :indent
        ].any():  # indented: a notice, not "auto mode"
            term[max(0, a0 - 4) : a1 + 5, indent - 10 :] = bg
    a[y0:y1, x0:x1] = term
    return Image.fromarray(a)


def _runs(ys: np.ndarray, gap: int) -> list[tuple[int, int]]:
    """Consecutive values (gaps up to `gap`) as (first, last)."""
    out: list[tuple[int, int]] = []
    for y in ys:
        if out and y - out[-1][1] <= gap:
            out[-1] = (out[-1][0], int(y))
        else:
            out.append((int(y), int(y)))
    return out


def palette_from(frames: list[Image.Image]) -> Image.Image:
    """One adaptive palette for all frames: from a mosaic of a few of them."""
    pick = frames[:: max(1, len(frames) // 8)][:8]
    w, h = pick[0].size
    sheet = Image.new("RGB", (w, h * len(pick)))
    for i, f in enumerate(pick):
        sheet.paste(f, (0, h * i))
    return sheet.quantize(colors=255, method=Image.Quantize.MEDIANCUT)


def make(frames_dir: Path, name: str) -> Path | None:
    src = sorted((frames_dir / name).glob("*.png"))
    if not src:
        print(f"{name}: no frames")
        return None
    step, width, ms, crop, hold = SCENES[name]
    frames = []
    for p in src[: FIRST.get(name)][::step]:
        im = Image.open(p).convert("RGB")
        if name == "agent":
            im = redact_terminal(im)
        if crop:
            W, H = im.size
            im = im.crop(
                (int(crop[0] * W), int(crop[1] * H), int(crop[2] * W), int(crop[3] * H))
            )
        h = round(im.height * width / im.width)
        frames.append(im.resize((width, h), Image.Resampling.LANCZOS))
    if FORMAT == "webp":
        # animated WebP: full colour, several times smaller than a GIF; GitHub and browsers play it
        durations = [ms] * len(frames)
        durations[-1] += hold
        OUT.mkdir(parents=True, exist_ok=True)
        out = OUT / f"{name}.webp"
        frames[0].save(out, save_all=True, append_images=frames[1:], duration=durations, loop=0, quality=QUALITY, method=6)
        print(f"{out}: {len(frames)} frames, {out.stat().st_size / 1e6:.1f} MB")
        return out
    pal = palette_from(frames)
    # no dithering: dithered noise changes every frame and defeats GIF compression
    q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    durations = [ms] * len(q)
    durations[-1] += hold
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{name}.gif"
    q[0].save(
        out,
        save_all=True,
        append_images=q[1:],
        duration=durations,
        loop=0,
        optimize=True,
        disposal=1,
    )
    print(f"{out}: {len(q)} frames, {out.stat().st_size / 1e6:.1f} MB")
    return out


FORMAT = "webp"  # or "gif" (--gif)
QUALITY = 82


def main() -> int:
    global FORMAT
    args = [a for a in sys.argv[1:] if a != "--gif"]
    if "--gif" in sys.argv:
        FORMAT = "gif"
    if not args:
        print(__doc__)
        return 2
    frames_dir = Path(args[0])
    for name in args[1:] or [
        d.name for d in sorted(frames_dir.iterdir()) if d.name in SCENES
    ]:
        make(frames_dir, name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
