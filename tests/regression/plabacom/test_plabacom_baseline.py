from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest


PERIODS = ("202505", "202509", "202512", "202601", "202602", "202603", "202604", "202605", "202606")
PRIVATE_ENV = "DIFCOMPRA_RUN_PRIVATE_REGRESSION"
ROOT = Path(__file__).resolve().parents[3]
BASELINE_DIR = ROOT / "tests" / "regression" / "plabacom" / "baselines"
CAPTURE_SCRIPT = ROOT / "tests" / "regression" / "plabacom" / "capture_baseline.py"

VOLATILE_MANIFEST_KEYS = {
    "generated_at",
    "created_at",
    "updated_at",
    "loaded_at",
    "started_at",
    "finished_at",
    "timestamp",
    "run_id",
    "elapsed_seconds",
    "size_bytes",
    "size_human",
    "sha256",
}

pytestmark = [
    pytest.mark.private_regression,
    pytest.mark.skipif(
        os.getenv(PRIVATE_ENV) != "1",
        reason=(
            "Regresión PLABACOM privada deshabilitada. "
            f"Defina {PRIVATE_ENV}=1 para ejecutarla."
        ),
    ),
]


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    assert isinstance(payload, dict)
    return payload

def _normalize_manifest_contract(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _normalize_manifest_contract(item)
            for key, item in value.items()
            if key not in VOLATILE_MANIFEST_KEYS
        }

    if isinstance(value, list):
        return [
            _normalize_manifest_contract(item)
            for item in value
        ]

    return value


def _capture_current(periodo: str, output: Path) -> dict[str, Any]:
    result = subprocess.run(
        [
            sys.executable,
            str(CAPTURE_SCRIPT),
            "--periodo",
            periodo,
            "--output",
            str(output),
            "--overwrite",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"Falló la captura actual para {periodo}.\n"
        f"STDOUT:\n{result.stdout}\n"
        f"STDERR:\n{result.stderr}"
    )
    return _load_json(output)


def _abs_tol(path: str) -> float:
    key = path.lower()
    if "valor" in key or "diferencia" in key:
        return 0.01
    if "energia" in key:
        return 1e-6
    return 1e-9


def _assert_semantic_equal(expected: Any, actual: Any, path: str = "root") -> None:
    if isinstance(expected, dict):
        assert isinstance(actual, dict), f"Tipo distinto en {path}"
        assert set(actual) == set(expected), (
            f"Claves distintas en {path}. "
            f"Esperadas={sorted(expected)} actuales={sorted(actual)}"
        )
        for key in expected:
            _assert_semantic_equal(
                expected[key],
                actual[key],
                f"{path}.{key}",
            )
        return

    if isinstance(expected, list):
        assert isinstance(actual, list), f"Tipo distinto en {path}"
        assert len(actual) == len(expected), (
            f"Longitud distinta en {path}: "
            f"esperada={len(expected)} actual={len(actual)}"
        )
        for index, (expected_item, actual_item) in enumerate(
            zip(expected, actual, strict=True)
        ):
            _assert_semantic_equal(
                expected_item,
                actual_item,
                f"{path}[{index}]",
            )
        return

    if isinstance(expected, float):
        assert isinstance(actual, (int, float)), f"Tipo distinto en {path}"
        assert math.isclose(
            float(actual),
            expected,
            rel_tol=1e-9,
            abs_tol=_abs_tol(path),
        ), f"Valor distinto en {path}: esperado={expected!r} actual={actual!r}"
        return

    assert actual == expected, (
        f"Valor distinto en {path}: esperado={expected!r} actual={actual!r}"
    )


def _identity_contract(payload: dict[str, Any]) -> dict[str, Any]:
    identity = payload["identity"]
    return {
        "periodo": identity["periodo"],
        "anio": identity["anio"],
        "mes": identity["mes"],
        "semestre": identity["semestre"],
    }


def _layer_contract(payload: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, item in payload.items():
        result[name] = {
            "path": item["path"],
            "schema": item["schema"],
            "metrics": item["metrics"],
        }
    return result


def _gold_contract(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": payload["path"],
        "objects": payload["objects"],
    }


def _baseline_contract(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "baseline_schema_version": payload["baseline_schema_version"],
        "identity": _identity_contract(payload),
        "calendar": payload["calendar"],
        # Inputs se comparan exactamente, incluidos size_bytes y SHA-256.
        "inputs": payload["inputs"],
        # Los tamaños de artefactos procesados son informativos y no bloqueantes.
        "bronze": _layer_contract(payload["bronze"]),
        "silver": _layer_contract(payload["silver"]),
        "gold": _gold_contract(payload["gold"]),
	"review_manifest": _normalize_manifest_contract(
    		payload["review_manifest"]
	),
    }


@pytest.mark.parametrize("periodo", PERIODS)
def test_plabacom_current_outputs_match_frozen_baseline(
    periodo: str,
    tmp_path: Path,
) -> None:
    baseline_path = BASELINE_DIR / f"{periodo}.json"
    assert baseline_path.exists(), f"No existe golden baseline: {baseline_path}"
    assert CAPTURE_SCRIPT.exists(), f"No existe capturador: {CAPTURE_SCRIPT}"

    expected = _load_json(baseline_path)
    actual = _capture_current(periodo, tmp_path / f"{periodo}.json")

    _assert_semantic_equal(
        _baseline_contract(expected),
        _baseline_contract(actual),
        path=f"periodo[{periodo}]",
    )
