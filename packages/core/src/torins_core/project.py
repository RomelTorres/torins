"""A Torins project: a folder holding one house, its sources and its history.

    My House.house/
      house.json          the model (source of truth)
      project.json        name, created, format version
      sources/plans/      floor plans (PDF, scans)
      sources/photos/     photos of the real house
      renders/            stills
      .torins/            caches (GLB builds); not in history
      .git/               history: one commit per change

History is git (via dulwich, so no git install is needed), and it only moves forward: every
validated change is a commit, and undo / redo are commits too ("never silently overwrite"). The
undo and redo stacks are rebuilt by replaying the commit trailers, so they survive restarts.
Changes made outside Torins (an editor, an agent writing the file) are committed as
"external edit" by ``commit_external`` when they are valid.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from dulwich import porcelain
from dulwich.object_store import tree_lookup_path
from dulwich.repo import Repo
from pydantic import ValidationError

from torins_core.schema import House, validate

MODEL = "house.json"
META = "project.json"
FORMAT = 1
IDENTITY = b"Torins <torins@localhost>"
UNDO, REDO = "Torins-Undo", "Torins-Redo"
GITIGNORE = ".torins/\n"


class ProjectError(Exception):
    pass


class NoChange(ProjectError):
    """The save would not change the model (e.g. the wall already has that finish)."""


@dataclass
class Change:
    sha: str
    message: str
    before: bytes | None  # house.json blob before / after this change
    after: bytes | None


def _new_name(path: Path) -> str:
    return path.name.removesuffix(".house") or "House"


class Project:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.path = self.root / MODEL
        if not self.path.exists() or not (self.root / ".git").exists():
            raise ProjectError(f"{self.root} is not a Torins project (no {MODEL} or history)")
        self.repo = Repo(str(self.root))

    # ------------------------------------------------------------------ create / open
    @classmethod
    def create(cls, root: str | Path, model: dict | None = None, name: str | None = None) -> Project:
        """Create a project folder; ``model`` defaults to an empty one-level house."""
        root = Path(root).resolve()
        if (root / MODEL).exists():
            raise ProjectError(f"{root} already holds a house")
        name = name or (model or {}).get("name") or _new_name(root)
        model = dict(model or {"name": name, "levels": [{"id": "L0", "name": "Ground floor"}]})
        model.setdefault("name", name)
        house = _check(model)
        for d in ("sources/plans", "sources/photos", "renders", ".torins"):
            (root / d).mkdir(parents=True, exist_ok=True)
        _write_json(root / MODEL, _canonical(model, house))
        _write_json(root / META, {"name": name, "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "torins_format": FORMAT})
        (root / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
        porcelain.init(str(root))
        pj = cls(root)
        pj._commit("Create project", [MODEL, META, ".gitignore"])
        return pj

    @classmethod
    def import_model(cls, model_path: str | Path, root: str | Path) -> Project:
        """New project from an existing house.json (e.g. one made by the housegen prototype)."""
        data = json.loads(Path(model_path).read_text(encoding="utf-8"))
        return cls.create(root, data)

    @property
    def name(self) -> str:
        try:
            return json.loads((self.root / META).read_text(encoding="utf-8"))["name"]
        except (OSError, KeyError, json.JSONDecodeError):
            return _new_name(self.root)

    @property
    def cache(self) -> Path:
        d = self.root / ".torins"
        d.mkdir(exist_ok=True)
        return d

    # ------------------------------------------------------------------ model
    def load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise ProjectError(f"invalid JSON in {MODEL}: {e}") from e

    def house(self) -> House:
        return validate(self.load())

    def save(self, model: dict, what: str, author: str | None = None) -> House:
        """Validate and write the model, then commit. Raises ProjectError if it is invalid and
        NoChange if it equals the committed model (nothing is written or committed)."""
        house = _check(model)
        if _dumps(_canonical(model, house)) == self._blob(self.repo.head()) and not self.dirty():
            raise NoChange("nothing changed: the house already looks like that")
        _write_json(self.path, _canonical(model, house))
        self._commit(what if not author else f"{what}\n\nTorins-Author: {author}", [MODEL])
        return house

    def dirty(self) -> bool:
        """house.json differs from the last commit (edited outside Torins)."""
        return self.path.read_bytes() != self._blob(self.repo.head())

    def commit_external(self) -> bool:
        """Commit an outside edit if the file is valid. Returns True if committed; raises if invalid."""
        if not self.dirty():
            return False
        _check(self.load())
        self._commit("External edit", [MODEL])
        return True

    # ------------------------------------------------------------------ history
    @property
    def version(self) -> int:
        """Number of commits: grows with every change, undo and redo."""
        return sum(1 for _ in self.repo.get_walker(include=[self.repo.head()]))

    def log(self, limit: int = 50) -> list[dict]:
        out = []
        for entry in self.repo.get_walker(include=[self.repo.head()], max_entries=limit):
            c = entry.commit
            out.append(
                {"sha": c.id.decode()[:10], "message": c.message.decode("utf-8", "replace").strip().split("\n")[0], "time": c.commit_time}
            )
        return out

    def stacks(self) -> tuple[list[Change], list[Change]]:
        """(undo stack, redo stack), oldest first, rebuilt from the history."""
        commits = [e.commit for e in self.repo.get_walker(include=[self.repo.head()])][::-1]  # oldest first
        undo: list[Change] = []
        redo: list[Change] = []
        for c in commits:
            if not c.parents:
                continue  # project creation
            msg = c.message.decode("utf-8", "replace")
            before, after = self._blob(c.parents[0]), self._blob(c.id)
            if f"\n{UNDO}:" in msg:
                if undo:
                    redo.append(undo.pop())
            elif f"\n{REDO}:" in msg:
                if redo:
                    undo.append(redo.pop())
            elif before != after:
                undo.append(Change(c.id.decode(), msg.strip().split("\n")[0], before, after))
                redo.clear()
        return undo, redo

    def undo(self) -> str:
        undo, _ = self.stacks()
        if not undo:
            raise ProjectError("nothing to undo")
        ch = undo[-1]
        self._restore(ch.before, f"Undo: {ch.message}\n\n{UNDO}: {ch.sha}")
        return ch.message

    def redo(self) -> str:
        _, redo = self.stacks()
        if not redo:
            raise ProjectError("nothing to redo")
        ch = redo[-1]
        self._restore(ch.after, f"Redo: {ch.message}\n\n{REDO}: {ch.sha}")
        return ch.message

    # ------------------------------------------------------------------ internals
    def _restore(self, blob: bytes | None, message: str) -> None:
        if blob is None:
            raise ProjectError("that version has no model")
        self.path.write_bytes(blob)
        self._commit(message, [MODEL])

    def _blob(self, commit_sha: bytes) -> bytes | None:
        try:
            tree = self.repo[commit_sha].tree
            _, sha = tree_lookup_path(self.repo.get_object, tree, MODEL.encode())
            return self.repo[sha].data
        except KeyError:
            return None

    def _commit(self, message: str, paths: list[str]) -> None:
        porcelain.add(self.repo, [str(self.root / p) for p in paths])
        porcelain.commit(self.repo, message=message.encode("utf-8"), author=IDENTITY, committer=IDENTITY)


def _check(model: dict) -> House:
    try:
        return validate(json.loads(json.dumps(model)))  # validate a copy: migration must not alter the caller's dict
    except (ValidationError, ValueError) as e:
        raise ProjectError(f"rejected, the model would be invalid: {e}") from e


def _canonical(model: dict, house: House) -> dict:
    out = dict(model)
    out["schema_version"] = house.schema_version
    return out


def _dumps(data: dict) -> bytes:
    return (json.dumps(data, indent=1, ensure_ascii=False) + "\n").encode("utf-8")


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_bytes(_dumps(data))
    tmp.replace(path)
