"""Photo cameras from landmarks, and fitted to the photo's edges."""

import math
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parents[3] / "spec"))
import roof_gallery  # noqa: E402

from torins_core import geometry  # noqa: E402
from torins_core.extract import _project, _raster, camera_dict  # noqa: E402
from torins_core.photo_fit import landmarks, refine_with_visibility, resolve_points  # noqa: E402
from torins_core.project import Project  # noqa: E402

W, H = 1000, 750


def _look(pos, target, f):
    pos, target = np.array(pos, float), np.array(target, float)
    fwd = (target - pos) / np.linalg.norm(target - pos)
    right = np.cross(fwd, [0, 0, 1])
    right /= np.linalg.norm(right)
    R = np.stack([right, np.cross(fwd, right), fwd])
    rv, _ = cv2.Rodrigues(R)
    return camera_dict(f, W / 2, H / 2, rv.ravel(), -R @ pos, W, H, 0)


@pytest.fixture(scope="module")
def house(tmp_path_factory):
    p = roof_gallery.make(tmp_path_factory.mktemp("h"), "L", "hip")
    return Project(p)


def _photo(model, cam):
    """A shaded render with some noise: edges where a photo has them."""
    ids, nrm, _ = _raster(cam, geometry.build(model), 1.0, (H, W))
    light = np.array([0.4, -0.6, 0.7]) / np.linalg.norm([0.4, -0.6, 0.7])
    img = np.repeat((np.clip(nrm @ light, 0, 1) * 180 + 50)[..., None], 3, axis=2)
    img[ids < 0] = (230, 200, 160)
    return np.clip(img + np.random.default_rng(1).normal(0, 6, img.shape), 0, 255).astype(np.uint8)


def test_landmarks(house):
    ks = landmarks(house.house().model_dump(mode="json"))
    labels = [k["label"] for k in ks]
    assert sum("outside corner" in s and "floor" in s for s in labels) == 6  # an L has 6 outside corners
    assert any("window" in s and "top left" in s for s in labels)
    assert any("roof roof ridge end" in s for s in labels)
    assert all(k["id"] == f"K{i}" for i, k in enumerate(ks))
    # landmark numbers in calibrate_photo points
    pts = resolve_points(house.load(), [[10, 20, ks[3]["id"]], [1, 2, 3, 4, 5]])
    assert pts[0] == [10.0, 20.0, *ks[3]["xyz"]] and pts[1] == [1, 2, 3, 4, 5]
    with pytest.raises(Exception, match="no landmark"):
        resolve_points(house.load(), [[1, 2, "K9999"]])


def test_edge_fit_recovers_the_camera(house):
    m = house.house().model_dump(mode="json")
    true = _look([-9, -11, 1.7], [6, 5, 2.5], 820)
    img = _photo(m, true)
    rough = _look([-9.8, -10.4, 2.2], [6.6, 5.4, 2.2], 760)  # ~1 m and ~4 deg off, focal 7 % short
    new, before, after = refine_with_visibility(rough, img, m)
    assert after < before
    probe = np.array([k["xyz"] for k in landmarks(m)])
    err = np.linalg.norm(_project(new, probe)[0] - _project(true, probe)[0], axis=1)
    assert float(np.mean(err)) < 4, err
    # distance along the view and focal length trade off (a dolly-zoom); the picture is what matters
    assert math.dist(new["position"], true["position"]) < 1.0
