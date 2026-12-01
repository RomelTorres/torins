import numpy as np
import pytest

from torins_core import similar


def _stripes(period: int, colour=(60, 70, 160), size=200, horizontal=True) -> np.ndarray:
    y = np.arange(size)[:, None] if horizontal else np.arange(size)[None, :]
    on = ((y // (period // 2)) % 2 == 0) * np.ones((size, size), bool)
    img = np.empty((size, size, 3), np.uint8)
    img[:] = colour
    img[~on] = (np.array(colour) * 0.6).astype(np.uint8)
    return img


def _checker(period: int, colour=(60, 70, 160), size=200) -> np.ndarray:
    yy, xx = np.mgrid[:size, :size]
    on = ((yy // (period // 2)) + (xx // (period // 2))) % 2 == 0
    img = np.empty((size, size, 3), np.uint8)
    img[:] = colour
    img[~on] = (np.array(colour) * 0.6).astype(np.uint8)
    return img


def test_pattern_beats_colour_and_scale():
    target = _stripes(16)  # red-brown horizontal courses
    cands = {
        "same_pattern_other_colour_scale": _stripes(24, colour=(120, 120, 120)),  # grey, coarser
        "checker_same_colour": _checker(16),
        "flat_same_colour": np.full((200, 200, 3), (60, 70, 160), np.uint8),
    }
    ranked = similar.rank(target, cands)
    assert ranked[0]["id"] == "same_pattern_other_colour_scale"
    assert ranked[0]["pattern_rank"] == 1
    assert {r["id"] for r in ranked} == set(cands)
    assert ranked[0]["score"] > ranked[1]["score"] and ranked[-1]["score"] == 0.0


def test_turned_pattern_still_matches():
    horizontal = similar.pattern(similar.prepare(_stripes(16)))
    vertical = similar.pattern(similar.prepare(_stripes(16, horizontal=False)))
    checker = similar.pattern(similar.prepare(_checker(16)))
    assert similar.pattern_distance(horizontal, vertical) < 0.5 * similar.pattern_distance(horizontal, checker)


def test_colour_decides_between_equal_patterns():
    target = _stripes(16, colour=(40, 60, 170))
    ranked = similar.rank(target, {"blue": _stripes(16, colour=(170, 60, 40)), "red": _stripes(16, colour=(45, 65, 165))})
    assert ranked[0]["id"] == "red"


def test_sphere_thumbnail_uses_its_middle():
    ball = np.zeros((256, 256, 3), np.uint8)  # black around, the surface in the middle
    yy, xx = np.mgrid[:256, :256]
    ball[(yy - 128) ** 2 + (xx - 128) ** 2 < 110**2] = (60, 70, 160)
    assert similar.prepare(ball, sphere=True).mean(axis=(0, 1)) == pytest.approx((60, 70, 160), abs=1)
    assert similar.mean_hex(np.full((4, 4, 3), (16, 32, 255), np.uint8)) == "#ff2010"


def test_match_material_needs_words(tmp_path):
    import json
    from pathlib import Path

    from torins_core.material_tools import MATERIAL_TOOLS
    from torins_core.project import Project
    from torins_core.tools import run_tool

    ex = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"
    pj = Project.create(tmp_path / "T.house", json.loads(ex.read_text(encoding="utf-8")))
    r = run_tool(MATERIAL_TOOLS, pj, "match_material", {"photo": "ph0", "crop": [0, 0, 50, 50], "query": " "})
    assert r.is_error and "query" in r.text
