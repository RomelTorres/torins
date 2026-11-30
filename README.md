# Torins

A desktop home studio. Drop in your floor plans and photos, and an agent you choose (Claude
Code, OpenCode, Codex, or the built-in one) builds a 3D model of your house with you. Walk
through it and change it by chat: "paint this wall sage green", "add an oak desk here".

Torins doesn't build its own agent. It hosts the agents you already use and gives them good
tools (an MCP server plus a live link to the app). Everything stays on your machine. The full
plan is in [docs/plan.md](docs/plan.md).

## Layout

| Path | What |
|---|---|
| `packages/core` | Python core (`torins-core`): the house model schema v2 and its validation. Extraction, edit tools, MCP server and geometry come next. |
| `packages/schema` | `@torins/schema`: TypeScript types generated from the core's JSON Schema, plus a validator that gives exactly the same answers. |
| `spec/fixtures` | Shared valid and invalid models; each invalid one names the error codes both validators must report. |
| `apps/desktop` | The Electron app (from M1). |
| `examples` | Sample houses. |

## Develop

Requires Node ≥ 22 and [uv](https://docs.astral.sh/uv/). Works on Linux, macOS and Windows.

```bash
npm install
(cd packages/core && uv sync)

# after changing packages/core/src/torins_core/schema.py:
(cd packages/core && uv run torins-core dump-schema ../schema/generated)
npm run gen                      # regenerate packages/schema/src/house.ts
python3 spec/make_fixtures.py    # after changing spec/make_fixtures.py

# test everything
(cd packages/core && uv run pytest -q && uv run ruff check .)
npm run typecheck && npm test
```

## Status

- [x] M0: monorepo, schema v2 (provenance, migration from v1, stable error codes), shared
      fixtures, generated TS types, CI on Linux/macOS/Windows
- [ ] M1: projects and viewer
- [ ] M2: MCP server and terminal agents (Claude Code, OpenCode)
- [ ] M3: chat for ACP agents (then Codex)

## License

MIT
