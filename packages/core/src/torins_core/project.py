"""A Torins project: a folder holding one house, its sources and its history.

    My House.house/
      house.json          the model (source of truth)
      project.json        name, created, format version
      sources/plans/      floor plans (PDF, scans)
      sources/photos/     photos of the real house
      renders/            stills
      extraction/         sources.json (pages, photos, calibrations) + derived images
      drawings/           drawings.json (sheet definitions) + kept copies
      .torins/            caches (GLB builds); not in history
      .git/               history: one commit per change

History is git (via dulwich, so no git install is needed), and it only moves forward: every
validated change is a commit, and undo / redo are commits too ("never silently overwrite"). The
undo and redo stacks are rebuilt by replaying the commit trailers, so they survive restarts.
One undo stack covers the model, the sources state and the drawing definitions (``TRACKED``):
undo reverts whichever of them the last change touched. Originals in ``sources/`` are committed
when added; derived images are ignored and rebuilt.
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
SOURCES = "extraction/sources.json"
DRAWINGS = "drawings/drawings.json"
TRACKED = (MODEL, SOURCES, DRAWINGS)  # what undo / redo restore
UNDO, REDO, BASELINE, DETAIL = "Torins-Undo", "Torins-Redo", "Torins-Baseline", "Torins-Detail"
IGNORES = [".torins/", "extraction/pages/", "extraction/norm/", "extraction/std/", "extraction/photos/"]
GITIGNORE = "\n".join(IGNORES) + "\n"

Blobs = dict[str, bytes | None]


class ProjectError(Exception):
    pass


class NoChange(ProjectError):
    """The save would not change the model (e.g. the wall already has that finish)."""


@dataclass
class Change:
    sha: str
    message: str
    before: Blobs  # the tracked files before / after this change
    after: Blobs


def _new_name(path: Path) -> str:
    return path.name.removesuffix(".house") or "House"


class Project:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.path = self.root / MODEL
        if not self.path.exists() or not (self.root / ".git").exists():
            raise ProjectError(f"{self.root} is not a Torins project (no {MODEL} or history)")
        self.repo = Repo(str(self.root))
        self._version: tuple[bytes, int] | None = None  # (HEAD, commit count) of the last count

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

    def commit_files(self, message: str, paths: list[str], baseline: bool = False) -> bool:
        """Commit other project files (relative paths: sources.json, originals, drawings ...).
        Missing paths are removed from the history. Returns False when nothing differs from the
        last commit. ``baseline`` records a state without making it an undo step."""
        changed = [p for p in paths if self._differs(p)]
        if not changed:
            return False
        self._commit(f"{message}\n\n{BASELINE}: 1" if baseline else message, changed)
        return True

    def adopt(self) -> None:
        """Bring an older project up to date: ignore derived images, and record sources and
        drawing definitions that were never committed (not an undo step)."""
        gi = self.root / ".gitignore"
        have = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
        missing = [p for p in IGNORES if p not in have]
        if missing:
            gi.write_text("\n".join(have + missing) + "\n", encoding="utf-8")
        self.commit_files("Record sources", [".gitignore", SOURCES, DRAWINGS], baseline=True)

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
        # cached by HEAD: the agents' MCP server commits from another process, so a counter kept
        # by this object alone would fall behind; reading HEAD is cheap, walking the history is not
        head = self.repo.head()
        if self._version is None or self._version[0] != head:
            self._version = (head, sum(1 for _ in self.repo.get_walker(include=[head])))
        return self._version[1]

    def log(self, limit: int = 50) -> list[dict]:
        out = []
        for entry in self.repo.get_walker(include=[self.repo.head()], max_entries=limit):
            c = entry.commit
            lines = c.message.decode("utf-8", "replace").strip().split("\n")
            detail = next((ln[len(DETAIL) + 2 :] for ln in lines if ln.startswith(f"{DETAIL}: ")), "")
            out.append({"sha": c.id.decode()[:10], "message": lines[0], "detail": detail, "time": c.commit_time})
        return out

    def stacks(self) -> tuple[list[Change], list[Change]]:
        """(undo stack, redo stack), oldest first, rebuilt from the history."""
        commits = [e.commit for e in self.repo.get_walker(include=[self.repo.head()])][::-1]  # oldest first
        undo: list[Change] = []
        redo: list[Change] = []
        prev_c = None  # the previous commit, whose blobs are this one's parent blobs
        prev_b: Blobs | None = None
        for c in commits:
            if not c.parents:
                prev_c, prev_b = c, self._blobs(c.id)
                continue  # project creation
            msg = c.message.decode("utf-8", "replace")
            if f"\n{BASELINE}:" in msg:
                prev_c, prev_b = c, self._blobs(c.id)
                continue
            before = prev_b if (prev_c is not None and prev_c.id == c.parents[0]) else self._blobs(c.parents[0])
            after = self._blobs(c.id)
            prev_c, prev_b = c, after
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
        self._restore(ch.before, ch.after, f"Undo: {ch.message}\n\n{UNDO}: {ch.sha}")
        return ch.message

    def redo(self) -> str:
        _, redo = self.stacks()
        if not redo:
            raise ProjectError("nothing to redo")
        ch = redo[-1]
        self._restore(ch.after, ch.before, f"Redo: {ch.message}\n\n{REDO}: {ch.sha}")
        return ch.message

    def _commit_id(self, sha: str) -> bytes:
        """The full id of a version in this house's history, from its id or the start of it."""
        sha = sha.strip().lower()
        if len(sha) >= 4:
            for e in self.repo.get_walker(include=[self.repo.head()]):
                if e.commit.id.decode().startswith(sha):
                    return e.commit.id
        raise ProjectError(f"no version {sha!r} in this house's history")

    def model_at(self, sha: str) -> dict:
        """The model as it was at a version of the history (to look at it, not to edit it)."""
        blob = self._blob(self._commit_id(sha))
        if blob is None:
            raise ProjectError("that version has no model")
        return json.loads(blob)

    def restore(self, sha: str) -> str:
        """Make the model what it was at a version, as a new change: nothing in between is lost
        (it stays in the history, and undo takes the restore back). Plans, photos and drawings
        stay as they are now. Returns the restored version's message."""
        cid = self._commit_id(sha)
        blob = self._blob(cid)
        if blob is None:
            raise ProjectError("that version has no model")
        message = self.repo[cid].message.decode("utf-8", "replace").strip().split("\n")[0]
        if blob == self._blob(self.repo.head()):
            raise ProjectError("the model is already like that")
        self.path.write_bytes(blob)
        self._commit(f"Back to the version “{message}”", [MODEL])
        return message

    def fold(self, into: bytes, message: str) -> bool:
        """Make the last commit part of the one before it (``into``): one commit with the newer
        files and ``message``. Only when HEAD sits directly on ``into`` and ``into`` is an ordinary
        change; anything else (another writer committed in between) leaves the history as it is."""
        from dulwich.objects import Commit

        head = self.repo.head()
        last, prev = self.repo[head], self.repo[into]
        if last.parents != [into] or len(prev.parents) != 1:
            return False
        c = Commit()
        c.tree, c.parents = last.tree, prev.parents
        c.author, c.committer = last.author, last.committer
        c.author_time = c.commit_time = last.commit_time
        c.author_timezone = c.commit_timezone = last.commit_timezone
        c.encoding = last.encoding
        c.message = message.encode("utf-8")
        self.repo.object_store.add_object(c)
        if not self.repo.refs.set_if_equals(b"HEAD", head, c.id):
            return False
        count = self._version[1] if self._version and self._version[0] == head else None
        self._version = (c.id, count - 1) if count else None
        return True

    # ------------------------------------------------------------------ internals
    def _restore(self, want: Blobs, other: Blobs, message: str) -> None:
        """Put back the files that the change touched (those that differ between its two sides)."""
        touched = {rel: blob for rel, blob in want.items() if blob != other.get(rel)}
        if MODEL in touched and touched[MODEL] is None:
            raise ProjectError("that version has no model")
        for rel, blob in touched.items():
            f = self.root / rel
            if blob is None:
                f.unlink(missing_ok=True)
            else:
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(blob)
        self._commit(message, [p for p in TRACKED if self._differs(p)])

    def _blob(self, commit_sha: bytes, rel: str = MODEL) -> bytes | None:
        try:
            tree = self.repo[commit_sha].tree
            _, sha = tree_lookup_path(self.repo.get_object, tree, rel.encode())
            return self.repo[sha].data
        except KeyError:
            return None

    def _blobs(self, commit_sha: bytes) -> Blobs:
        return {rel: self._blob(commit_sha, rel) for rel in TRACKED}

    def _differs(self, rel: str) -> bool:
        """The file differs from the last commit (changed, new, or deleted)."""
        f = self.root / rel
        return (f.read_bytes() if f.is_file() else None) != self._blob(self.repo.head(), rel)

    def _commit(self, message: str, paths: list[str]) -> None:
        present = [p for p in paths if (self.root / p).exists()]
        gone = [p for p in paths if p not in present]
        if present:
            porcelain.add(self.repo, [str(self.root / p) for p in present])
        if gone:
            porcelain.remove(self.repo, [str(self.root / p) for p in gone], cached=True)
        before = self._version
        new = porcelain.commit(self.repo, message=message.encode("utf-8"), author=IDENTITY, committer=IDENTITY)
        if before is not None and self.repo[new].parents == [before[0]]:
            self._version = (new, before[1] + 1)  # one more on top of the counted HEAD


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
