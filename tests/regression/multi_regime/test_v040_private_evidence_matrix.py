from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml


def _walk_sha(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).casefold() == "sha256":
                yield child
            yield from _walk_sha(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_sha(child)


@pytest.mark.private_regression
def test_v040_private_dispatcher_matrix() -> None:
    raw = os.environ.get("DIFCOMPRA_PHASE13_EVIDENCE_MATRIX")
    if not raw:
        pytest.skip("Matriz privada de dispatcher no configurada.")
    private = json.loads(Path(raw).read_text(encoding="utf-8"))
    public = yaml.safe_load(
        Path("config/regression/v0.4.0-matrix.yml").read_text(encoding="utf-8")
    )
    required = {
        case["id"]: case
        for case in public["cases"]
        if case.get("dispatcher_required") is True
    }
    observed = {case["id"]: case for case in private["cases"]}
    assert set(required) <= set(observed)
    for case_id, contract in required.items():
        case = observed[case_id]
        assert case["execution_entrypoint"] == "construir-periodo"
        assert case["regime_id"] == contract["expected_regime"]
        assert int(case["resolution_minutes"]) == contract["resolution_minutes"]
        manifest = json.loads(Path(case["manifest"]).read_text(encoding="utf-8"))
        hashes = [value for value in _walk_sha(manifest) if isinstance(value, str)]
        assert hashes
        assert all(len(value) == 64 for value in hashes)
        if contract["expected_regime"] == "pre_plabacom_hourly_v1":
            required_cmg = json.loads(
                Path(case["required_cmg_report"]).read_text(encoding="utf-8")
            )
            missing = required_cmg.get("missing_required_key_count")
            if missing is None:
                checks = required_cmg.get("checks", required_cmg)
                missing = checks.get("missing_required_cmg_keys", 0)
            assert int(missing or 0) == 0
