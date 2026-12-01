"""Looking at an earlier version of the model, and going back to it."""

import json
from pathlib import Path

import pytest

from torins_core.project import Project, ProjectError

EX = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"


def _house(tmp_path) -> tuple[Project, str]:
    pj = Project.create(tmp_path / "H.house", json.loads(EX.read_text()))
    first = pj.log(1)[0]["sha"]
    m = pj.load()
    m["levels"][0]["walls"][0]["height"] = 3.33
    pj.save(m, "Made the first wall taller")
    return pj, first


def test_an_earlier_version_can_be_looked_at_without_changing_anything(tmp_path):
    pj, first = _house(tmp_path)
    head = pj.repo.head()
    assert pj.model_at(first)["levels"][0]["walls"][0].get("height") != 3.33
    assert pj.repo.head() == head
    assert pj.load()["levels"][0]["walls"][0]["height"] == 3.33


def test_restoring_adds_a_change_that_undo_takes_back(tmp_path):
    pj, first = _house(tmp_path)
    pj.restore(first)
    assert pj.load()["levels"][0]["walls"][0].get("height") != 3.33
    assert pj.log(1)[0]["message"].startswith("Back to the version")
    pj.undo()
    assert pj.load()["levels"][0]["walls"][0]["height"] == 3.33
    with pytest.raises(ProjectError):
        pj.model_at("0000000")
