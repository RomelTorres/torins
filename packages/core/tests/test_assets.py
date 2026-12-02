import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from torins_core import assets
from torins_core.glb import _world_uvs
from torins_core.material_tools import MATERIAL_TOOLS
from torins_core.project import Project
from torins_core.tools import ToolError, run_tool

EX = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


def fake_material(root: Path, aid: str, name: str, size=(1.0, 1.0), bgr=(40, 60, 160)):
    src, i = assets.parse(aid)
    d = root / "materials" / src / i
    d.mkdir(parents=True)
    for k in assets.MAPS:
        cv2.imwrite(str(d / f"{k}.jpg"), np.full((8, 8, 3), bgr, np.uint8))
    (d / "meta.json").write_text(
        json.dumps(
            {
                "id": aid,
                "source": src,
                "name": name,
                "size_m": list(size),
                "authors": ["Someone"],
                "tags": ["red", "brick"],
                "categories": ["wall"],
            }
        )
    )


@pytest.fixture
def offline(tmp_path, monkeypatch):
    """No starter set, an empty cache, and no network."""
    monkeypatch.setenv("TORINS_STARTER", str(tmp_path / "starter"))
    monkeypatch.setenv("TORINS_ASSETS", str(tmp_path / "cache"))

    def no_net(*a, **k):
        raise OSError("offline in tests")

    monkeypatch.setattr(assets, "_get", no_net)
    return tmp_path


def test_local_material_and_search_order(offline):
    fake_material(offline / "starter", "polyhaven:red_brick_03", "Red Brick 03")
    fake_material(offline / "cache", "polyhaven:old_brick", "Old Brick", (2.0, 2.0))
    loc = assets.local("polyhaven:red_brick_03")
    assert loc and loc["size_m"] == [1.0, 1.0] and Path(loc["files"]["color"]).exists()
    assert "Poly Haven (CC0)" in loc["credit"]
    hits = assets.search("red brick", online=False)
    assert hits[0]["id"] == "polyhaven:red_brick_03" and hits[0]["here"]  # the starter set first
    assert assets.local("polyhaven:nope") is None
    with pytest.raises(ToolError):
        assets.parse("http://evil/x")


def test_use_material_sets_texture_and_flat_colour(offline, tmp_path):
    fake_material(offline / "cache", "polyhaven:red_brick_03", "Red Brick 03", bgr=(40, 60, 160))
    pj = Project.create(tmp_path / "T.house", json.loads(EX.read_text(encoding="utf-8")))
    r = run_tool(MATERIAL_TOOLS, pj, "use_material", {"texture": "polyhaven:red_brick_03", "material_id": "brick_red"})
    assert not r.is_error, r.text
    m = pj.load()["materials"]["brick_red"]
    assert m["texture"] == "polyhaven:red_brick_03"
    r_, g_, b_ = (int(m["base_color"][i : i + 2], 16) for i in (1, 3, 5))
    assert abs(r_ - 160) <= 3 and abs(g_ - 60) <= 3 and abs(b_ - 40) <= 3  # the scan's average, as RGB
    pj.house()  # still valid
    # a material that is not here and cannot be downloaded: a clear error, nothing changed
    r = run_tool(MATERIAL_TOOLS, pj, "use_material", {"texture": "polyhaven:missing_thing"})
    assert r.is_error and "could not get" in r.text


def test_search_tool_shows_pictures(offline, tmp_path):
    fake_material(offline / "starter", "polyhaven:red_brick_03", "Red Brick 03")
    pj = Project.create(tmp_path / "T.house", json.loads(EX.read_text(encoding="utf-8")))
    r = run_tool(MATERIAL_TOOLS, pj, "search_materials", {"query": "brick"})
    assert not r.is_error and "polyhaven:red_brick_03" in r.text and r.images


def test_roof_uvs_run_along_the_eaves_at_true_length():
    # a roof face rising 3 m over 4 m towards +x (eaves along y): u along y, v up the slope
    tri = np.array([[[0, 0, 0], [0, 2, 0], [4, 0, 3]]], float)
    n = np.cross(tri[0, 1] - tri[0, 0], tri[0, 2] - tri[0, 0])
    n = n / np.linalg.norm(n)
    uv = _world_uvs(tri, n[None])[0]
    assert abs(abs(uv[1, 0] - uv[0, 0]) - 2.0) < 1e-9  # along the eaves
    assert abs(abs(uv[2, 1] - uv[0, 1]) - 5.0) < 1e-9  # the slope is 5 m long
    # a wall keeps along-wall / height
    wall = np.array([[[0, 0, 0], [3, 0, 0], [3, 0, 2.5]]], float)
    uvw = _world_uvs(wall, np.array([[0.0, -1.0, 0.0]]))[0]
    assert abs(uvw[2, 1] - 2.5) < 1e-9 and abs(abs(uvw[1, 0] - uvw[0, 0]) - 3) < 1e-9


def test_share_carries_downloaded_materials(offline, tmp_path, monkeypatch):
    from torins_core.imports import export_zip, import_zip

    fake_material(offline / "cache", "polyhaven:old_brick", "Old Brick")
    fake_material(offline / "starter", "polyhaven:red_brick_03", "Red Brick 03")
    m = json.loads(EX.read_text(encoding="utf-8"))
    m.setdefault("materials", {})["old"] = {"name": "Old", "base_color": "#884433", "texture": "polyhaven:old_brick"}
    m["materials"]["red"] = {"name": "Red", "base_color": "#884433", "texture": "polyhaven:red_brick_03"}
    pj = Project.create(tmp_path / "T.house", m)
    z = export_zip(pj, tmp_path)
    import zipfile

    names = zipfile.ZipFile(z).namelist()
    assert "T.house/assets/materials/polyhaven/old_brick/color.jpg" in names
    assert not any("red_brick_03" in n for n in names)  # built in: not copied
    # someone else, with an empty cache, opens it
    monkeypatch.setenv("TORINS_ASSETS", str(tmp_path / "other-cache"))
    (tmp_path / "in").mkdir()
    root = import_zip(z, tmp_path / "in")
    assert assets.local("polyhaven:old_brick") is not None
    assert not (root / "assets").exists()


def fake_model(root: Path, aid: str, name: str = "Chair"):
    """A tiny glTF: one triangle spanning 0.5 x 0.8 (y up) x 0.4 m, scaled 2x by its node."""
    src, i = assets.parse(aid)
    d = root / "models" / src / i
    d.mkdir(parents=True)
    gl = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "scale": [2, 2, 2]}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "accessors": [{"count": 3, "componentType": 5126, "type": "VEC3", "min": [0, 0, 0], "max": [0.25, 0.4, 0.2]}],
    }
    (d / "model.gltf").write_text(json.dumps(gl))
    (d / "model.bin").write_bytes(b"\0" * 36)
    (d / "meta.json").write_text(
        json.dumps(
            {
                "id": aid,
                "name": name,
                "size_m": assets.gltf_size(gl),
                "files": ["model.bin"],
                "authors": ["Someone"],
                "tags": ["chair"],
                "categories": ["furniture"],
            }
        )
    )


def test_gltf_size_and_use_model(offline, tmp_path, monkeypatch):
    fake_model(offline / "cache", "polyhaven:test_chair")
    assert assets.model_local("polyhaven:test_chair")["size_m"] == [0.5, 0.4, 0.8]  # w, d, h
    assert assets.search_models("chair", online=False)[0]["id"] == "polyhaven:test_chair"
    pj = Project.create(tmp_path / "T.house", json.loads(EX.read_text(encoding="utf-8")))
    r = run_tool(MATERIAL_TOOLS, pj, "use_model", {"furniture_id": "sofa", "model": "polyhaven:test_chair"})
    assert not r.is_error, r.text
    f = next(f for lv in pj.load()["levels"] for f in lv.get("furniture", []) if f["id"] == "sofa")
    assert f["asset"] == "polyhaven:test_chair" and f["size"] == [0.5, 0.4, 0.8]
    pj.house()
    r = run_tool(MATERIAL_TOOLS, pj, "use_model", {"furniture_id": "nope", "model": "polyhaven:test_chair"})
    assert r.is_error and "unknown_furniture" in r.text
    # shared with someone who does not have it
    from torins_core.imports import export_zip, import_zip

    z = export_zip(pj, tmp_path)
    monkeypatch.setenv("TORINS_ASSETS", str(tmp_path / "other"))
    (tmp_path / "in").mkdir()
    import_zip(z, tmp_path / "in")
    assert assets.model_local("polyhaven:test_chair") is not None


def test_blender_job_without_blender(offline, tmp_path):
    from torins_core import blender

    fake_material(offline / "starter", "polyhaven:white_plaster_02", "Plaster", bgr=(128, 128, 128))
    fake_model(offline / "cache", "polyhaven:test_chair")
    m = json.loads(EX.read_text(encoding="utf-8"))
    m.setdefault("materials", {})["render"] = {
        "name": "Render",
        "base_color": "#f2efe8",
        "texture": "polyhaven:white_plaster_02",
        "match_color": True,
    }
    pj = Project.create(tmp_path / "T.house", m)
    run_tool(MATERIAL_TOOLS, pj, "use_model", {"furniture_id": "sofa", "model": "polyhaven:test_chair"})
    cam_in = {"position": [3.0, 5.0, 1.6], "target": [4.0, 6.0, 1.2], "fov_deg": 60}
    j = blender.job(pj, cam_in, 640, 400, 16, tmp_path / "out.png")
    assert Path(j["glb"]).exists() and j["exposure"] > 0  # inside the living room: exposed like a photo indoors
    tex = j["materials"]["render"]["tex"]
    assert tex["factor"][0] > 1.5 and Path(tex["color"]).exists()  # grey scan brought up to the off-white
    assert [f["id"] for f in j["furniture"]] == ["sofa"] and j["furniture"][0]["size"] == [0.5, 0.4, 0.8]
    j = blender.job(pj, {"position": [-9.0, -11.0, 9.0], "target": [5.0, 4.0, 1.5], "fov_deg": 40}, 640, 400, 16, tmp_path / "o.png")
    assert j["exposure"] == 0


def test_denoise_lightmap_keeps_islands_apart(tmp_path):
    import cv2
    import numpy as np

    from torins_core.blender import denoise_lightmap

    rng = np.random.default_rng(1)
    img = np.zeros((64, 64, 3), np.float32)
    img[4:30, 4:60] = 0.2 + rng.normal(0, 0.05, (26, 56, 3))  # a dim island, noisy
    img[34:60, 4:60] = 2.0  # a bright one, 4 texels away in the atlas
    f = tmp_path / "lm.hdr"
    cv2.imwrite(str(f), img)
    denoise_lightmap(f, sigma=2.0, margin=2)
    out = cv2.imread(str(f), cv2.IMREAD_UNCHANGED)
    dim = out[4:30, 4:60]
    assert dim.max() < 0.35  # no light from the bright island
    assert dim.std() < 0.025  # smoother than the 0.05 noise
    assert np.allclose(out[34:60, 4:60], 2.0, rtol=0.02)
    assert out[31, 30].max() > 0  # the gap filled from both sides


def test_avif_photos_are_read(tmp_path):
    """AVIF (phones and websites save it): OpenCV cannot read it, Pillow can."""
    import numpy as np
    from PIL import Image

    from torins_core.extract import RASTER_EXT, _read_image, guess_kind

    f = tmp_path / "front.avif"
    try:
        Image.fromarray(np.full((40, 60, 3), (200, 120, 40), np.uint8)).save(f)
    except (KeyError, OSError):
        import pytest

        pytest.skip("this Pillow cannot write AVIF")
    assert ".avif" in RASTER_EXT
    img = _read_image(f)
    assert img is not None and img.shape == (40, 60, 3)
    assert abs(int(img[..., 2].mean()) - 200) < 12  # BGR: red in the last channel
    assert guess_kind(f) == "photo"


def test_gpu_maps_are_listed_only_when_all_are_there_and_newer(offline):
    import os

    fake_material(offline / "cache", "polyhaven:old_brick", "Old Brick")
    d = offline / "cache" / "materials" / "polyhaven" / "old_brick"
    assert "gpu" not in assets.local("polyhaven:old_brick")
    for k in ("color", "normal"):
        (d / f"{k}.ktx2").write_bytes(b"x")
    assert "gpu" not in assets.local("polyhaven:old_brick")  # one is missing
    (d / "rough.ktx2").write_bytes(b"x")
    gpu = assets.local("polyhaven:old_brick")["gpu"]
    assert set(gpu) == {"color", "normal", "rough"} and gpu["color"].endswith("color.ktx2")
    t = (d / "color.ktx2").stat().st_mtime
    os.utime(d / "color.jpg", (t + 10, t + 10))  # the map changed after it was compressed
    assert "gpu" not in assets.local("polyhaven:old_brick")


def test_gpu_maps_of_the_built_in_set_live_in_the_cache(offline):
    fake_material(offline / "starter", "polyhaven:red_brick_03", "Red Brick 03")
    g = offline / "cache" / "gpu" / "materials" / "polyhaven" / "red_brick_03"
    g.mkdir(parents=True)
    for k in assets.MAPS:
        (g / f"{k}.ktx2").write_bytes(b"x")
    assert assets.local("polyhaven:red_brick_03")["gpu"]["normal"] == str(g / "normal.ktx2")
