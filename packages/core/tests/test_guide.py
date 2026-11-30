import json
from pathlib import Path

import pytest

from torins_core import guide
from torins_core.project import Project

EX = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


@pytest.fixture
def pj(tmp_path):
    return Project.create(tmp_path / "T.house", json.loads(EX.read_text(encoding="utf-8")))


def _step(r, key):
    return next(s for s in r["steps"] if s["key"] == key)


def test_empty_house_starts_with_plans(tmp_path):
    pj = Project.create(tmp_path / "Empty.house", name="Empty")
    r = guide.next_steps(pj)
    assert r["current"] == "plans" and not r["built"]


def test_built_house_skips_the_plan_steps(pj):
    r = guide.next_steps(pj)
    assert r["built"]
    for key in ("plans", "sort", "scale"):
        assert _step(r, key)["done"]
    assert r["current"] in ("roof", "photos", "furnish")
    assert _step(r, "furnish")["of"] == sum(len(lv.get("rooms", [])) for lv in pj.load()["levels"])
