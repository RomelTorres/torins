import json
import math
from pathlib import Path

import cv2
import numpy as np
import pytest

from torins_core.extract import EXTRACT_TOOLS, Sources, _project, camera_dict
from torins_core.project import Project
from torins_core.tools import run_tool


def image_pdf(png, dest, dpi: int) -> None:
    """A one-page PDF holding the PNG losslessly, at dpi (one image px per 1/dpi inch)."""
    from fpdf import FPDF

    h, w = cv2.imread(str(png)).shape[:2]
    pdf = FPDF(unit="pt")
    pdf.add_page(format=(w * 72 / dpi, h * 72 / dpi))
    pdf.image(str(png), 0, 0, w * 72 / dpi, h * 72 / dpi)
    pdf.output(str(dest))


EX = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


def run(pj, name, **args):
    r = run_tool(EXTRACT_TOOLS, pj, name, args)
    assert not r.is_error, r.text
    return r


@pytest.fixture
def pj(tmp_path):
    return Project.create(tmp_path / "T.house", json.loads(EX.read_text(encoding="utf-8")))


def corners(pj):
    """3D corners of the outer walls at the ground and at the wall top."""
    m = pj.load()
    lv = m["levels"][0]
    h = lv.get("wall_height", 2.6)
    pts = []
    for w in lv["walls"][:4]:
        for z in (0.0, h):
            pts.append([*w["start"], z])
    return np.array(pts, dtype=float)


def test_plan_page_scale_origin_and_overlay(pj, tmp_path):
    # a "scan": a 1:100 drawing at 100 px/m of the model's walls, as a PDF page
    m = pj.load()
    img = np.full((1200, 1600), 255, np.uint8)
    org = (200, 1000)
    for w in m["levels"][0]["walls"]:
        a = (int(org[0] + w["start"][0] * 100), int(org[1] - w["start"][1] * 100))
        b = (int(org[0] + w["end"][0] * 100), int(org[1] - w["end"][1] * 100))
        cv2.line(img, a, b, 0, max(2, int(w.get("thickness", 0.24) * 100)))
    png = tmp_path / "plan.png"
    cv2.imwrite(str(png), img)
    image_pdf(png, tmp_path / "plans.pdf", dpi=100)

    r = run(pj, "add_sources", paths=[str(tmp_path / "plans.pdf")])
    assert "d0p1" in r.text and r.images
    run(pj, "normalize_page", page="d0p1", deskew=False)
    r = run(pj, "calibrate_scale", page="d0p1", p1=[200, 1100], p2=[700, 1100], meters=5)
    run(pj, "calibrate_scale", page="d0p1", p1=[100, 1000], p2=[100, 600], meters=4)
    run(pj, "set_origin", page="d0p1", origin_px=org, level_id=m["levels"][0]["id"])
    assert "[2.000, 1.000]" in run(pj, "convert", page="d0p1", points_px=[[400, 900]]).text
    assert run(pj, "overlay_plan", page="d0p1").images
    assert "wall candidates" in run(pj, "detect_walls", page="d0p1").text
    assert "level" in run(pj, "list_sources").text


def test_photo_calibration_recovers_the_camera(pj, tmp_path):
    xyz = corners(pj)
    xyz = np.vstack([xyz, xyz.mean(axis=0) + [0, 0, 1.5]])  # one more off the walls' planes
    # a known camera: 26 mm-ish, standing south-west of the house at eye height
    W, H, f = 1600, 1200, 1300.0
    pos = np.array([-6.0, -9.0, 1.6])
    target = xyz.mean(axis=0)
    fwd = (target - pos) / np.linalg.norm(target - pos)
    right = np.cross(fwd, [0, 0, 1.0])
    right /= np.linalg.norm(right)
    down = np.cross(fwd, right)
    R = np.stack([right, down, fwd])
    rv, _ = cv2.Rodrigues(R)
    cam = camera_dict(f, W / 2, H / 2, rv.ravel(), -R @ pos, W, H, 0)
    uv, z = _project(cam, xyz)
    assert (z > 0).all() and (uv[:, 0] > 0).all() and (uv[:, 0] < W).all()
    photo = tmp_path / "front.jpg"
    cv2.imwrite(str(photo), np.full((H, W, 3), 128, np.uint8))
    run(pj, "add_sources", paths=[str(photo)])
    pts = [[*q, *p] for q, p in zip((uv + np.random.default_rng(1).normal(0, 0.7, uv.shape)).tolist(), xyz.tolist(), strict=True)]
    r = run(pj, "calibrate_photo", photo="ph0", points=pts)
    got = Sources(pj).photo("ph0")["camera"]
    assert got["f"] == pytest.approx(f, rel=0.03), r.text
    assert np.linalg.norm(np.array(got["position"]) - pos) < 0.15
    assert got["rms_px"] < 2
    assert r.images  # the model drawn on the photo

    # a pixel back to 3D: the first corner at the ground, on the ground plane and on the model
    r = run(pj, "locate_on_photo", photo="ph0", points_px=[uv[0].tolist()], plane="z=0")
    p = json.loads(r.text.split("-> ")[1].split(" on")[0])
    assert math.dist(p, xyz[0]) < 0.1, r.text
    target_px = _project(cam, np.array([[2.0, 0.0, 1.0]]))[0][0]  # on the south wall's outside face?
    assert "misses" not in run(pj, "locate_on_photo", photo="ph0", points_px=[target_px.tolist()], plane="model").text

    # two photos: triangulate
    pos2 = np.array([9.0, -8.0, 2.0])
    fwd2 = (target - pos2) / np.linalg.norm(target - pos2)
    right2 = np.cross(fwd2, [0, 0, 1.0])
    right2 /= np.linalg.norm(right2)
    R2 = np.stack([right2, np.cross(fwd2, right2), fwd2])
    rv2, _ = cv2.Rodrigues(R2)
    cam2 = camera_dict(f, W / 2, H / 2, rv2.ravel(), -R2 @ pos2, W, H, 0)
    uv2, _ = _project(cam2, xyz)
    cv2.imwrite(str(tmp_path / "side.jpg"), np.full((H, W, 3), 110, np.uint8))  # another picture: the same one again is skipped
    run(pj, "add_sources", paths=[str(tmp_path / "side.jpg")])
    run(pj, "calibrate_photo", photo="ph1", points=[[*q, *p] for q, p in zip(uv2.tolist(), xyz.tolist(), strict=True)])
    r = run(pj, "triangulate", photo_a="ph0", px_a=uv[5].tolist(), photo_b="ph1", px_b=uv2[5].tolist())
    p = json.loads(r.text.split("point ")[1].split(" (")[0])
    assert math.dist(p, xyz[5]) < 0.1, r.text


def test_move_wall_point_keeps_walls_joined(pj):
    lv = pj.load()["levels"][0]
    w = lv["walls"][0]
    corner = w["end"]
    run(pj, "move_wall_point", level_id=lv["id"], from_xy=corner, to_xy=[corner[0] + 0.2, corner[1]])
    lv2 = pj.load()["levels"][0]
    ends = [tuple(x[k]) for x in lv2["walls"] for k in ("start", "end")]
    assert ends.count((round(corner[0] + 0.2, 4), corner[1])) >= 2


def test_free_heights_are_solved(pj, tmp_path):
    xyz = corners(pj)
    extra = np.array([[xyz[0][0], xyz[0][1], 4.1], [xyz[2][0], xyz[2][1], 3.3]])  # e.g. a ridge end and an eave end
    allp = np.vstack([xyz, extra])
    W, H, f = 1600, 1200, 1250.0
    pos = np.array([-7.0, -8.0, 2.5])
    fwd = (allp.mean(axis=0) - pos) / np.linalg.norm(allp.mean(axis=0) - pos)
    right = np.cross(fwd, [0, 0, 1.0])
    right /= np.linalg.norm(right)
    R = np.stack([right, np.cross(fwd, right), fwd])
    rv, _ = cv2.Rodrigues(R)
    cam = camera_dict(f, W / 2, H / 2, rv.ravel(), -R @ pos, W, H, 0)
    uv, _ = _project(cam, allp)
    cv2.imwrite(str(tmp_path / "a.jpg"), np.full((H, W, 3), 128, np.uint8))
    run(pj, "add_sources", paths=[str(tmp_path / "a.jpg")])
    guess = allp.copy()
    guess[-2:, 2] = [3.0, 3.0]  # wrong guesses
    pts = [[*q, *p] for q, p in zip(uv.tolist(), guess.tolist(), strict=True)]
    r = run(pj, "calibrate_photo", photo="ph0", points=pts, free_z=[len(pts) - 2, len(pts) - 1])
    got = Sources(pj).photo("ph0")["points"]
    assert got[-2]["xyz"][2] == pytest.approx(4.1, abs=0.02), r.text
    assert got[-1]["xyz"][2] == pytest.approx(3.3, abs=0.02), r.text
    # optional fields left out (as agents write them): the photo tools fill in the defaults
    m = pj.load()
    for lv in m["levels"]:
        lv.pop("wall_height", None)
    run(pj, "write_model", model=m, message="levels without wall_height")
    assert run(pj, "project_model", photo="ph0").images
    assert "misses" not in run(pj, "locate_on_photo", photo="ph0", points_px=[uv[0].tolist()], plane="model").text


def test_rectify_facade_puts_wall_points_at_their_metres(pj, tmp_path):
    lv = pj.load()["levels"][0]
    w = max(lv["walls"], key=lambda w: math.dist(w["start"], w["end"]))
    a, b = np.array(w["start"], float), np.array(w["end"], float)
    L = float(np.linalg.norm(b - a))
    d = (b - a) / L
    n = np.array([-d[1], d[0]])
    mid = (a + b) / 2
    # a camera 9 m in front of the wall's middle, at eye height, looking at it
    pos = np.array([*(mid + n * 9.0), 1.6])
    xyz = corners(pj)
    if np.mean([(p[:2] - mid) @ n for p in xyz]) > 0:  # the camera must be outside
        pos = np.array([*(mid - n * 9.0), 1.6])
    target = np.array([*mid, 1.3])
    fwd = (target - pos) / np.linalg.norm(target - pos)
    right = np.cross(fwd, [0, 0, 1.0])
    right /= np.linalg.norm(right)
    R = np.stack([right, np.cross(fwd, right), fwd])
    rv, _ = cv2.Rodrigues(R)
    W, H, f = 1600, 1200, 1100.0
    cam = camera_dict(f, W / 2, H / 2, rv.ravel(), -R @ pos, W, H, 0)
    face = np.array([*(mid + (pos[:2] - mid) / np.linalg.norm(pos[:2] - mid) * w["thickness"] / 2), 1.3])
    dot, _ = _project(cam, face[None])
    img = np.full((H, W, 3), 100, np.uint8)
    cv2.circle(img, tuple(int(round(v)) for v in dot[0]), 6, (255, 255, 255), -1)
    cv2.imwrite(str(tmp_path / "front.jpg"), img)
    run(pj, "add_sources", paths=[str(tmp_path / "front.jpg")])
    uv, _ = _project(cam, xyz)
    run(pj, "calibrate_photo", photo="ph0", points=[[*q, *p] for q, p in zip(uv.tolist(), xyz.tolist(), strict=True)])
    r = run(pj, "rectify_facade", photo="ph0", wall_id=w["id"], px_per_m=100, margin=1.0, top=4.0)
    out = cv2.imread(str(pj.root / Sources(pj).photo("ph0")["facades"][w["id"]]["file"]))
    ys, xs = np.where(out[..., 0] > 200)
    along, z = xs.mean() / 100 - 1.0, 4.0 - ys.mean() / 100
    assert along == pytest.approx(L / 2, abs=0.03), r.text
    assert z == pytest.approx(1.3, abs=0.03), r.text
