"""Agent tools: plain Python functions whose signatures and docstrings become tool schemas.

The same functions serve every agent: the built-in one (Claude API tool use) and external agents
(Claude Code, OpenCode, Codex ...) through the MCP server. A tool takes its context (a Project)
as the first argument and returns a ToolResult; ToolError becomes an error result the agent can
read and recover from.
"""

from __future__ import annotations

import inspect
import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ToolResult:
    text: str
    images: list[Path] = field(default_factory=list)
    is_error: bool = False


class ToolError(Exception):
    pass


def run_tool(tools: dict, ctx, name: str, args: dict) -> ToolResult:
    fn = tools.get(name)
    if fn is None:
        return ToolResult(f"unknown tool {name!r}", is_error=True)
    sig = inspect.signature(fn)
    args = dict(args)
    for k, v in args.items():  # a list or object sent as JSON text (some clients and models do)
        p = sig.parameters.get(k)
        ann = str(p.annotation) if p else ""
        if isinstance(v, str) and (ann.startswith("list") or ann.startswith("dict")) and v.strip()[:1] in ("[", "{"):
            try:
                args[k] = json.loads(v)
            except ValueError:
                pass
    try:
        sig.bind(ctx, **args)
    except TypeError as e:
        import difflib

        params = list(sig.parameters)[1:]
        hints = []
        for a in args:
            if a not in params:
                close = difflib.get_close_matches(a, params, n=1, cutoff=0.5)
                hints.append(f"{a!r}: did you mean {close[0]}?" if close else f"{a!r} is not a parameter")
        required = [k for k in params if sig.parameters[k].default is inspect.Parameter.empty]
        return ToolResult(
            f"bad arguments for {name}: {e}. {' '.join(hints)} accepted: {', '.join(params)} (required: {', '.join(required) or 'none'})",
            is_error=True,
        )
    try:
        return fn(ctx, **args)
    except ToolError as e:
        return ToolResult(f"error: {e}", is_error=True)


def tool_specs(tools: dict) -> list[dict]:
    """Tool definitions from the tool functions' signatures and docstrings (first parameter = context)."""
    type_map = {"str": "string", "int": "integer", "float": "number", "bool": "boolean", "dict": "object"}
    specs = []
    for name, fn in tools.items():
        sig = inspect.signature(fn)
        props, required = {}, []
        for pname, p in list(sig.parameters.items())[1:]:  # skip ws
            ann = str(p.annotation)
            if "list[list" in ann:
                schema = {"type": "array", "items": {"type": "array", "items": {"type": "number"}}}
            elif "list[int]" in ann:
                schema = {"type": "array", "items": {"type": "integer"}}
            elif "list[float]" in ann:
                schema = {"type": "array", "items": {"type": "number"}}
            elif "list[str]" in ann:
                schema = {"type": "array", "items": {"type": "string"}}
            else:
                kinds = [k.strip() for k in ann.split("|") if k.strip() != "None"]
                if kinds and kinds[0].startswith("list") and "str" in kinds:
                    schema = {"anyOf": [{"type": "array"}, {"type": "string"}]}
                elif kinds and kinds[0].startswith("list[dict"):
                    schema = {"type": "array", "items": {"type": "object"}}
                elif kinds and kinds[0].startswith("list"):
                    schema = {"type": "array"}
                else:
                    schema = {"type": type_map.get(kinds[0] if kinds else "", "string")}
            if name == "write_model" and pname == "model":
                schema = {"type": "object", "description": "Complete house model (see `housegen schema`)."}
            props[pname] = schema
            if p.default is inspect.Parameter.empty:
                required.append(pname)
        specs.append(
            {
                "name": name,
                "description": inspect.cleandoc(fn.__doc__ or name),
                "input_schema": {"type": "object", "properties": props, "required": required},
            }
        )
    return specs
