"""The core as a long-lived process for the desktop app: JSON-RPC 2.0 over stdio, one JSON per line.

    python -m torins_core.sidecar

Requests -> responses ({"id", "result"} or {"id", "error": {"code", "message"}}). The sidecar
also sends notifications (no id):

    model.changed  {version, glb, ms, message, changed}   after a change is committed and built;
                                                  ``changed``: ids of added/changed elements
    app.show       {id}                           an agent asked to show an element (tool `show`)
    app.say        {text}                         an agent's one-line summary for the user (tool `say`)
    model.invalid  {message}                      house.json was edited outside and is invalid
    build.failed   {message}

stdout carries only protocol messages; logs go to stderr.

The watcher makes the file the source of truth: whoever changes house.json (this app, an agent
through MCP, a text editor), the change is committed to the history and rebuilt, and the app is
told.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys
import threading
import time
import traceback
from pathlib import Path

from torins_core import __version__ as core_version
from torins_core import agents, assets, blender, bridge, drawings, extract, geometry, glb, guide, imports, library, params, stairs
from torins_core.diff import changed_ids
from torins_core.edit import EDIT_TOOLS, _find, run_edit_tool
from torins_core.material_tools import MATERIAL_TOOLS
from torins_core.project import Project, ProjectError
from torins_core.schema import validate
from torins_core.select import enrich
from torins_core.tools import ToolError, run_tool


class RpcError(Exception):
    def __init__(self, message: str, code: int = -32000):
        super().__init__(message)
        self.code = code


class Sidecar:
    def __init__(self, out=None):
        self.out = out or sys.stdout
        self.lock = threading.RLock()
        self.write_lock = threading.Lock()
        self.pj: Project | None = None
        self.built_hash: str | None = None
        self.glb_path: Path | None = None
        self.last_build: dict = {}
        self.model: dict | None = None  # last good model: selection keeps working while the file is broken
        self.sources_mtime: int | None = None
        self.stop = threading.Event()
        threading.Thread(target=self._watch, daemon=True).start()

    # ------------------------------------------------------------------ transport
    def send(self, msg: dict) -> None:
        with self.write_lock:
            self.out.write(json.dumps(msg, separators=(",", ":")) + "\n")
            self.out.flush()

    def notify(self, method: str, params: dict) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def handle(self, line: str) -> None:
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            return self.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
        rid, method, params = req.get("id"), req.get("method", ""), req.get("params") or {}
        fn = getattr(self, "rpc_" + method.replace(".", "_"), None)
        try:
            if fn is None:
                raise RpcError(f"unknown method {method!r}", -32601)
            t0 = time.perf_counter()
            with self.lock:
                t1 = time.perf_counter()
                result = fn(**params)
            self._timed(method, t1 - t0, time.perf_counter() - t1)
            if rid is not None:
                self.send({"jsonrpc": "2.0", "id": rid, "result": result})
        except (RpcError, ProjectError, ValueError, OSError, TypeError) as e:
            if rid is not None:
                self.send({"jsonrpc": "2.0", "id": rid, "error": {"code": getattr(e, "code", -32000), "message": str(e)}})
        except Exception as e:  # a bug: report it, keep serving
            traceback.print_exc(file=sys.stderr)
            if rid is not None:
                self.send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}})

    def _timed(self, what: str, waited: float, ran: float) -> None:
        """Keep the slowest recent calls (debug.timings): what held the core up."""
        t = self.__dict__.setdefault("_timings", [])
        t.append((round(ran * 1000), round(waited * 1000), what))
        if len(t) > 400:
            del t[:200]

    def rpc_debug_timings(self) -> dict:
        t = self.__dict__.get("_timings", [])
        return {"slowest": sorted(t, reverse=True)[:12], "calls": len(t)}

    def serve(self, inp=None) -> None:
        for line in inp or sys.stdin:
            if line.strip():
                self.handle(line)
        self.stop.set()

    # ------------------------------------------------------------------ building
    def _project(self) -> Project:
        if self.pj is None:
            raise RpcError("no project open")
        return self.pj

    def _build(self, message: str = "") -> dict:
        """Build the GLB if house.json changed since the last build; returns build info."""
        pj = self._project()
        data = pj.path.read_bytes()
        h = hashlib.sha1(data).hexdigest()
        if h == self.built_hash and self.glb_path and self.glb_path.exists():
            return self.last_build
        t0 = time.perf_counter()
        model = pj.house().model_dump(mode="json")
        changed = changed_ids(self.model, model)
        self.model = model
        parts = geometry.build(model)
        out = glb.write(parts, model["materials"], pj.cache / "house.glb", model.get("name") or pj.name)
        self.built_hash, self.glb_path = h, out
        self.last_build = {"version": pj.version, "glb": str(out), "ms": round((time.perf_counter() - t0) * 1000, 1), "message": message}
        self.last_build["changed"] = changed
        return self.last_build

    def _changed(self, message: str) -> dict:
        info = self._build(message)
        self.notify("model.changed", info)
        return info

    def _watch(self) -> None:
        bad: str | None = None
        pending: str | None = None  # hash of an uncommitted outside edit, seen once
        while not self.stop.wait(0.3):
            t0 = time.perf_counter()
            try:
                with self.lock:
                    pj = self.pj
                    if pj is None or not pj.path.exists():
                        continue
                    st = self._sources_stamp()
                    if st != self.sources_mtime:  # an agent's extraction tool changed pages or photos
                        self.sources_mtime = st
                        self.notify("sources.changed", {})
                    for req in bridge.take_requests(pj.root):
                        if req.get("kind") == "show":
                            self.notify("app.show", {"id": req.get("id")})
                        elif req.get("kind") == "say":
                            self.notify("app.say", {"text": str(req.get("text", ""))})
                        elif req.get("kind") == "ask":
                            self.notify("app.ask", {"id": req.get("id"), "questions": req.get("questions", [])})
                        elif req.get("kind") == "ask_done":
                            self.notify("app.askDone", {"id": req.get("id")})
                    if pj.dirty():
                        # An agent's tool writes then commits; only commit edits that stay put for a poll.
                        h = hashlib.sha1(pj.path.read_bytes()).hexdigest()
                        if h != pending:
                            pending = h
                            continue
                        pending = None
                        try:
                            pj.commit_external()
                            bad = None
                            self._changed("External edit")
                        except (ProjectError, ValueError) as e:
                            if str(e) != bad:  # report each new problem once
                                bad = str(e)
                                self.notify("model.invalid", {"message": bad})
                    elif hashlib.sha1(pj.path.read_bytes()).hexdigest() != self.built_hash:
                        self._changed("")
            except Exception as e:
                traceback.print_exc(file=sys.stderr)
                self.notify("build.failed", {"message": f"{type(e).__name__}: {e}"})
            finally:
                if (dt := time.perf_counter() - t0) > 0.2:
                    self._timed("(watch)", 0.0, dt)

    def _sources_stamp(self) -> int:
        src = self._project().root / "extraction" / "sources.json"
        return src.stat().st_mtime_ns if src.exists() else 0

    def _info(self) -> dict:
        pj = self._project()
        self.sources_mtime = self._sources_stamp()
        return {"root": str(pj.root), "name": pj.name, "model": pj.house().model_dump(mode="json"), **self._build()}

    # ------------------------------------------------------------------ methods
    def rpc_ping(self) -> dict:
        return {"core": core_version, "python": sys.version.split()[0]}

    def _open(self, pj: Project) -> dict:
        self.pj, self.built_hash, self.model = pj, None, None
        bridge.write_state(pj.root, None)
        if pj.dirty():
            pj.commit_external()
        pj.adopt()
        return self._info()

    def rpc_project_open(self, path: str) -> dict:
        return self._open(Project(path))

    def rpc_project_create(self, path: str, name: str | None = None, model: dict | None = None) -> dict:
        return self._open(Project.create(path, model, name))

    def rpc_project_import(self, model_path: str, path: str) -> dict:
        return self._open(Project.import_model(model_path, path))

    def rpc_project_thumbnail(self, jpeg_base64: str) -> None:
        library.save_thumbnail(self._project().root, base64.b64decode(jpeg_base64))

    # ------------------------------------------------------------------ library (no house needs to be open)
    def rpc_library_list(self, folder: str | None = None, paths: list[str] | None = None) -> list[dict]:
        return library.list_houses(folder, paths)

    def rpc_library_create(self, folder: str, name: str, model_path: str | None = None, sample: bool = False) -> dict:
        return self._open(library.create(folder, name, library.SAMPLE if sample else model_path))

    def rpc_library_rename(self, path: str, name: str) -> dict:
        return {"name": library.rename(path, name)}

    def rpc_library_duplicate(self, path: str) -> dict:
        return {"path": str(library.duplicate(path))}

    def rpc_project_close(self) -> None:
        self.pj, self.built_hash, self.glb_path, self.model = None, None, None, None

    def rpc_model_get(self) -> dict:
        return self._project().house().model_dump(mode="json")

    def rpc_model_build(self) -> dict:
        return self._build()

    def rpc_model_preview(self, element_id: str, fields: dict) -> dict:
        """Build the model with ``fields`` changed, without saving or committing (live slider drags)."""
        pj = self._project()
        m = pj.load()
        try:
            _find(m, element_id)[1].update(fields)
        except ToolError as e:
            raise RpcError(str(e), -32602) from e
        t0 = time.perf_counter()
        model = validate(m).model_dump(mode="json")
        out = glb.write(geometry.build(model), model["materials"], pj.cache / "preview.glb", model.get("name") or pj.name)
        return {"glb": str(out), "model": model, "ms": round((time.perf_counter() - t0) * 1000, 1)}

    def rpc_model_preview_param(self, parameter_id: str, value: float) -> dict:
        """Build the model with a parameter (slider) at ``value``, without saving (live drags)."""
        pj = self._project()
        m = pj.load()
        try:
            params.apply(m, parameter_id, value)
        except ToolError as e:
            raise RpcError(str(e), -32602) from e
        t0 = time.perf_counter()
        model = validate(m).model_dump(mode="json")
        out = glb.write(geometry.build(model), model["materials"], pj.cache / "preview.glb", model.get("name") or pj.name)
        return {"glb": str(out), "model": model, "ms": round((time.perf_counter() - t0) * 1000, 1)}

    def rpc_edit_run(self, tool: str, args: dict | None = None, group: str = "") -> dict:
        """group: edits of one adjustment (a slider dragged or stepped on one element) share it, and
        follow-ups within a minute fold into its history entry, however slowly they arrive."""
        before = self._project().repo.head()
        out = self._edit_run(tool, args)
        last = getattr(self, "_group", None)
        if group and not out["is_error"]:
            pj = self._project()
            head = pj.repo.head()
            if head != before and last and last[0] == group and last[1] == before and time.monotonic() - last[2] < 60:
                a = pj.repo[before].message.decode("utf-8", "replace")
                b = pj.repo[head].message.decode("utf-8", "replace")
                first_a, first_b = a.split("\n", 1)[0], b.split("\n", 1)[0]
                if " → " in first_a and " → " in first_b:  # "height 2.70 → 2.75 m" + "2.75 → 2.80 m"
                    first_b = first_a.rsplit(" → ", 1)[0] + " → " + first_b.rsplit(" → ", 1)[1]
                if pj.fold(before, first_b + b[len(b.split("\n", 1)[0]) :]):
                    head = pj.repo.head()
            self._group = (group, head, time.monotonic())
        elif tool not in ("summary", "describe"):
            self._group = None
        if not out["is_error"] and tool not in ("summary", "describe"):
            out["build"] = self._changed(out["text"])  # after any fold: the version it reports is final
        return out

    def _edit_run(self, tool: str, args: dict | None) -> dict:
        if tool == "move_wall_point":
            r = run_tool(extract.EXTRACT_TOOLS, self._project(), tool, args or {})
        elif tool in MATERIAL_TOOLS:
            r = run_tool(MATERIAL_TOOLS, self._project(), tool, args or {})
        elif tool not in EDIT_TOOLS:
            raise RpcError(f"unknown tool {tool!r}", -32602)
        else:
            r = run_edit_tool(self._project(), tool, args or {})
        return {"text": r.text, "is_error": r.is_error}

    def rpc_history_undo(self) -> dict:
        msg = self._project().undo()
        return {"text": f"Undid: {msg}", "build": self._changed(f"Undid: {msg}")}

    def rpc_history_redo(self) -> dict:
        msg = self._project().redo()
        return {"text": f"Redid: {msg}", "build": self._changed(f"Redid: {msg}")}

    def rpc_history_show(self, sha: str) -> dict:
        """An earlier version of the model, built to look at; nothing is saved or changed."""
        pj = self._project()
        try:
            m = pj.model_at(sha)
        except ProjectError as e:
            raise RpcError(str(e), -32602) from e
        model = validate(m).model_dump(mode="json")
        out = glb.write(geometry.build(model), model["materials"], pj.cache / "history.glb", model.get("name") or pj.name)
        return {"glb": str(out), "model": model}

    def rpc_history_restore(self, sha: str) -> dict:
        pj = self._project()
        try:
            msg = pj.restore(sha)
        except ProjectError as e:
            raise RpcError(str(e), -32602) from e
        text = f"Back to the version “{msg}”"
        return {"text": text, "is_error": False, "build": self._changed(text)}

    def rpc_history_log(self, limit: int = 50) -> dict:
        pj = self._project()
        undo, redo = pj.stacks()
        return {"entries": pj.log(limit), "can_undo": bool(undo), "can_redo": bool(redo)}

    def rpc_select_enrich(self, selection: dict) -> dict:
        pj = self._project()
        sel = enrich(self.model or {"levels": []}, selection)
        bridge.write_state(pj.root, sel)  # agents read it with get_selection
        return sel

    def rpc_ask_answer(self, ask_id: str, answers: list, dismissed: bool = False) -> None:
        """The user's clicks on an ask_user card, for the agent's waiting tool call."""
        bridge.write_answer(self._project().root, ask_id, answers, dismissed)

    def rpc_select_clear(self) -> None:
        bridge.write_state(self._project().root, None)

    def rpc_markup_save(self, png_base64: str, marks: list[dict], note: str = "") -> dict:
        """Store a mark-up from the app. ``marks``: picks under the drawn strokes, one per sample
        point ({kind, id, level, point, normal, shape}); they are enriched (room, face) and grouped."""
        pj = self._project()
        groups: dict[str, dict] = {}
        for p in marks:
            if not p.get("id"):
                continue
            g = groups.get(p["id"])
            if g is None:
                e = enrich(self.model or {"levels": []}, p)
                g = groups[p["id"]] = {k: e[k] for k in ("kind", "id", "level", "shape") if e.get(k)}
                if e.get("point"):
                    g["point"] = [round(v, 2) for v in e["point"]]
                if e.get("room"):
                    name = f"{e.get('room_name') or e['room']} ({e['room']})"
                    g["face_room" if e.get("face_room") else "room"] = name
                g["hits"] = 0
            g["hits"] += 1
        elements = sorted(groups.values(), key=lambda g: -g["hits"])
        info = bridge.save_markup(pj.root, base64.b64decode(png_base64), elements, note)
        return {"number": info["number"], "image": info["image"], "elements": elements}

    def rpc_agents_list(self) -> list[dict]:
        return [a.__dict__ for a in agents.detect(self.pj.root if self.pj else None)]

    def rpc_agents_connect(self) -> dict:
        """What another agent app (Claude Desktop, Cursor, VS Code…) needs to use this house's
        tools: the MCP server entry for its settings, and the house folder."""
        root = self._project().root
        cmd = agents.mcp_command(root)
        entry = {"command": cmd[0], "args": cmd[1:]}
        return {"config": json.dumps({"mcpServers": {agents.SERVER_NAME: entry}}, indent=2), "folder": str(root)}

    def rpc_agents_prepare(self, agent: str, resume: bool = False) -> dict:
        return agents.launch_dict(agents.prepare(agent, self._project().root, resume))

    def rpc_stair_checks(self, stair_id: str) -> list[dict]:
        m = self.model or self._project().house().model_dump(mode="json")
        try:
            coll, st, lv = _find(m, stair_id)
        except ToolError as e:
            raise RpcError(str(e), -32602) from e
        if coll != "stairs":
            raise RpcError(f"{stair_id} is not a stair", -32602)
        return stairs.checks(st, lv, m)

    # ------------------------------------------------------------------ sources (extraction)
    def rpc_sources_list(self) -> dict:
        """Plan pages and photos with what the views need: image paths, page transforms, cameras."""
        ws = extract.Sources(self._project())
        root = self._project().root
        pages = []
        for pid, p in ws.state["pages"].items():
            pages.append({"id": pid, "image": str(root / (p.get("norm") or p["raw"])), "level": p.get("level"), "note": p.get("note", ""),
                          "px_per_m_x": p.get("px_per_m_x"), "px_per_m_y": p.get("px_per_m_y"), "origin_px": p.get("origin_px"),
                          "normalized": bool(p.get("norm"))})  # fmt: skip
        photos = []
        for pid, p in ws.state["photos"].items():
            photos.append({"id": pid, "image": str(root / p["file"]), "size": p["size"], "note": p.get("note", ""),
                           "camera": p.get("camera"), "points": p.get("points", [])})  # fmt: skip
        return {"pages": pages, "photos": photos}

    def rpc_sources_add(self, paths: list[str], kind: str = "auto") -> dict:
        """Add plans and photos; a sources.progress note after every file and PDF page."""

        def progress(done: int, total: int, name: str) -> None:
            self.notify("sources.progress", {"done": done, "total": total, "name": name})

        try:
            r = extract.add_sources_progress(self._project(), paths, kind, on_progress=progress)
        except ToolError as e:
            raise RpcError(str(e), -32602) from e
        if r.is_error:
            raise RpcError(r.text)
        return {"text": r.text}

    def rpc_sources_set_kind(self, source_id: str, kind: str) -> dict:
        return self._source_tool("set_source_kind", source_id=source_id, kind=kind)

    def rpc_sources_remove(self, source_id: str, delete_file: bool = False) -> dict:
        return self._source_tool("remove_source", source_id=source_id, delete_file=delete_file)

    def _source_tool(self, name: str, **args) -> dict:
        r = run_tool(extract.EXTRACT_TOOLS, self._project(), name, args)
        if r.is_error:
            raise RpcError(r.text.removeprefix("error: "), -32602)
        return {"text": r.text}

    # ------------------------------------------------------------------ real materials and skies
    def _fetch_later(self, kind: str, asset_id: str) -> None:
        """Download in the background (requests are handled one at a time); an assets.ready note
        says when it is there or why not."""
        with self.lock:
            busy = self.__dict__.setdefault("_fetching", set())
            if asset_id in busy:
                return
            busy.add(asset_id)

        def run() -> None:
            try:
                {"sky": assets.ensure_sky, "model": assets.ensure_model}.get(kind, assets.ensure)(asset_id)
                self.notify("assets.ready", {"id": asset_id, "kind": kind, "ok": True})
            except Exception as e:
                self.notify("assets.ready", {"id": asset_id, "kind": kind, "ok": False, "error": str(e)})
            finally:
                busy.discard(asset_id)

        threading.Thread(target=run, daemon=True).start()

    def rpc_assets_local(self, ids: list[str], fetch: bool = True) -> dict:
        """The map files of materials that are here; missing ones are fetched in the background."""
        out = {}
        for aid in ids:
            try:
                out[aid] = assets.local(aid)
            except Exception:
                out[aid] = None
                continue
            if out[aid] is None and fetch:
                self._fetch_later("material", aid)
        return out

    def rpc_assets_models(self, ids: list[str], fetch: bool = True) -> dict:
        """The glTF files of furniture models that are here; missing ones are fetched in the background."""
        out = {}
        for aid in ids:
            try:
                out[aid] = assets.model_local(aid)
            except Exception:
                out[aid] = None
                continue
            if out[aid] is None and fetch:
                self._fetch_later("model", aid)
        return out

    def rpc_assets_sky(self, sky_id: str | None = None, fetch: bool = True) -> dict:
        aid = sky_id or assets.DEFAULT_SKY
        f = assets.sky_file(aid)
        if f is None and fetch:
            self._fetch_later("sky", aid)
        return {
            "id": aid,
            "file": str(f) if f else None,
            "paint_base": assets.local(assets.PAINT_BASE),
            "skies": list(assets.STARTER_SKIES),
        }

    # ------------------------------------------------------------------ final renders (optional Blender)
    def rpc_render_blender(self, refresh: bool = False) -> dict | None:
        return blender.find(refresh)

    def rpc_render_still(self, camera: dict, width: int = 1920, height: int = 1080, samples: int = 128) -> dict:
        """Start a Cycles still in the background: render.progress notes, then render.done."""
        if getattr(self, "_rendering", False):
            raise RpcError("a render is already running", -32602)
        pj = self._project()
        self._rendering = True

        def run() -> None:
            try:
                out = blender.still(
                    pj, camera, width, height, samples, lambda pct, text: self.notify("render.progress", {"pct": pct, "text": text})
                )
                self.notify("render.done", {"ok": True, "file": str(out)})
            except Exception as e:
                self.notify("render.done", {"ok": False, "error": str(e)})
            finally:
                self._rendering = False

        threading.Thread(target=run, daemon=True).start()
        return {"started": True}

    def rpc_render_bake(self, size: int = 2048, samples: int = 256) -> dict:
        """Bake the lighting in the background: render.progress notes, then bake.done."""
        if getattr(self, "_rendering", False):
            raise RpcError("a render is already running", -32602)
        pj = self._project()
        self._rendering = True

        def run() -> None:
            try:
                out = blender.bake(pj, size, samples, lambda pct, text: self.notify("render.progress", {"pct": pct, "text": text}))
                self.notify("bake.done", {"ok": True, **out})
            except Exception as e:
                self.notify("bake.done", {"ok": False, "error": str(e)})
            finally:
                self._rendering = False

        threading.Thread(target=run, daemon=True).start()
        return {"started": True}

    def rpc_bake_current(self) -> dict | None:
        return blender.current_bake(self._project())

    def rpc_assets_dirs(self) -> dict:
        s = assets.starter_dir()
        return {"starter": str(s) if s else None, "cache": str(assets.cache_dir())}

    def rpc_house_next(self) -> dict:
        """What's next for this house: the guide's steps, from its state."""
        return guide.next_steps(self._project())

    # ------------------------------------------------------------------ drawings
    def rpc_drawings_list(self) -> dict:
        pj = self._project()
        return {"drawings": drawings.definitions(pj), "saved": drawings.load_defs(pj)["saved"]}

    def rpc_drawings_render(self, drawing_id: str) -> dict:
        """The SVG of a drawing (made from the current model; a kept copy as it was) and its facts."""
        pj = self._project()
        try:
            if drawing_id.startswith("kept-"):
                return {"svg": drawings.saved_svg(pj, drawing_id), "info": None}
            svg, info = drawings.render_id(pj, drawing_id)
        except ToolError as e:
            raise RpcError(str(e), -32602) from e
        return {"svg": svg, "info": info}

    def rpc_drawings_keep(self, drawing_id: str, title: str = "") -> dict:
        try:
            return drawings.keep(self._project(), drawing_id, title)
        except ToolError as e:
            raise RpcError(str(e), -32602) from e

    def rpc_drawings_export(self, ids: list[str], dest: str, format: str = "pdf") -> dict:
        try:
            return {"paths": [str(p) for p in drawings.export(self._project(), ids, dest, format)]}
        except ToolError as e:
            raise RpcError(str(e), -32602) from e

    # ------------------------------------------------------------------ import router, share
    def rpc_import_plan(self, paths: list[str]) -> list[dict]:
        """What each dropped / chosen path is (house, model, archive, plan, photo, folder, unsupported)."""
        return imports.plan(paths)

    def rpc_project_export(self, dest: str) -> dict:
        return {"path": str(imports.export_zip(self._project(), dest))}

    def rpc_library_import_zip(self, zip_path: str, folder: str) -> dict:
        Path(folder).expanduser().mkdir(parents=True, exist_ok=True)  # a fresh library folder
        try:
            root = imports.import_zip(zip_path, folder)
        except (ProjectError, ValueError) as e:
            raise RpcError(str(e), -32602) from e
        return self._open(Project(root))

    def rpc_photo_project(self, photo: str, opacity: float = 0.0) -> dict:
        """The model drawn on a calibrated photo (an image file in .torins/views)."""
        try:
            r = extract.project_model(self._project(), photo, opacity=opacity, max_size=1800, labels=True, grid=False)
        except ToolError as e:
            raise RpcError(str(e), -32602) from e
        return {"image": str(r.images[0])}

    def rpc_settings_get(self) -> dict:
        return agents.load_settings(self._project().root)

    def rpc_settings_set(self, changes: dict) -> dict:
        return agents.save_settings(self._project().root, changes)


def main() -> int:
    out = sys.stdout
    sys.stdout = sys.stderr  # stray prints must never corrupt the protocol
    try:
        Sidecar(out).serve()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
