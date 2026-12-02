"""ask_user: questions with clickable answers in the Torins window."""

import threading
import time

import pytest

from torins_core import bridge, context
from torins_core.project import Project
from torins_core.tools import run_tool

QS = [
    {"question": "How many storeys?", "options": ["One", "Two"], "recommended": 0},
    {"question": "Roof shape?", "options": ["Gable", "Hip", "Flat"], "recommended": 1},
]


@pytest.fixture
def pj(tmp_path):
    return Project.create(tmp_path / "Q.house")


def window(pj, answer):
    """A fake window: takes the request like the sidecar, then clicks."""

    def run():
        for _ in range(100):
            reqs = bridge.take_requests(pj.root)
            if reqs:
                assert reqs[0]["kind"] == "ask" and reqs[0]["questions"][1]["recommended"] == 1
                time.sleep(0.2)
                answer(reqs[0]["id"])
                return
            time.sleep(0.05)

    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th


def ask(pj, qs=QS):
    return run_tool(context.CONTEXT_TOOLS, pj, "ask_user", {"questions": qs})


def test_the_answers_come_back_to_the_agent(pj):
    window(pj, lambda i: bridge.write_answer(pj.root, i, ["Two", "a mansard roof"]))
    r = ask(pj)
    assert not r.is_error
    assert "How many storeys? → Two" in r.text and "in their own words: a mansard roof" in r.text


def test_closed_without_answers(pj):
    window(pj, lambda i: bridge.write_answer(pj.root, i, [], dismissed=True))
    assert "recommended" in ask(pj).text


def test_no_window_open(pj, monkeypatch):
    monkeypatch.setattr(context, "ASK_PICKUP", 0.3)
    r = ask(pj)
    assert "not open" in r.text and not list((pj.root / ".torins" / "requests").glob("*.json"))


def test_bad_questions(pj):
    assert ask(pj, []).is_error
    assert "2 to 4 options" in ask(pj, [{"question": "Q?", "options": ["only one"]}]).text


def test_options_as_objects_with_the_pick_in_the_label(pj):
    seen = {}

    def run():
        for _ in range(100):
            reqs = bridge.take_requests(pj.root)
            if reqs:
                seen["req"] = reqs[0]
                bridge.write_answer(pj.root, reqs[0]["id"], [None])
                return
            time.sleep(0.05)

    threading.Thread(target=run, daemon=True).start()
    r = ask(
        pj,
        [
            {
                "question": "Roof?",
                "options": [
                    {"label": "Gable", "description": "two slopes"},
                    {"label": "Hip roof (recommended)", "description": "four slopes"},
                ],
            }
        ],
    )
    q = seen["req"]["questions"][0]
    assert q["options"] == ["Hip roof", "Gable"][::-1] and q["recommended"] == 1 and q["notes"] == ["two slopes", "four slopes"]
    assert "use your recommendation" in r.text
