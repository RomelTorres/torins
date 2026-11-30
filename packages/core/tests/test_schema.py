"""Schema v2: shared fixtures (the same ones the TypeScript validator runs), migration, generated files."""

import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from torins_core.cli import dump_schema, main
from torins_core.schema import validate

ROOT = Path(__file__).resolve().parents[3]
FIX = ROOT / "spec" / "fixtures"
GENERATED = ROOT / "packages" / "schema" / "generated"


def error_codes(data: dict) -> list[str]:
    """Error codes the Python validator reports: 'structure' for shape errors, else the [code] tags."""
    try:
        validate(data)
    except ValidationError as e:
        codes = re.findall(r"\[([a-z_]+)\]", str(e))
        return sorted(set(codes)) if codes else ["structure"]
    except ValueError as e:
        if "schema v" in str(e):
            return ["structure"]
        raise
    return []


@pytest.mark.parametrize("path", sorted((FIX / "valid").glob("*.json")), ids=lambda p: p.stem)
def test_valid_fixture(path):
    assert error_codes(json.loads(path.read_text(encoding="utf-8"))) == []


@pytest.mark.parametrize("path", sorted((FIX / "invalid").glob("*.json")), ids=lambda p: p.stem)
def test_invalid_fixture(path):
    case = json.loads(path.read_text(encoding="utf-8"))
    assert error_codes(case["model"]) == sorted(case["expect"])


def test_v1_models_migrate():
    d = json.loads((ROOT / "examples" / "simple_house.json").read_text(encoding="utf-8"))
    d["schema_version"] = 1
    assert validate(d).schema_version == 2


def test_cli_validate(capsys):
    assert main(["validate", str(ROOT / "examples" / "simple_house.json")]) == 0
    assert "ok (v2" in capsys.readouterr().out


def test_generated_schema_is_current(tmp_path):
    """packages/schema/generated is committed; regenerate with `torins-core dump-schema` when the model changes."""
    for f in dump_schema(tmp_path):
        committed = GENERATED / f.name
        assert committed.exists() and committed.read_text(encoding="utf-8") == f.read_text(encoding="utf-8"), (
            f"{f.name} is stale: run torins-core dump-schema"
        )
