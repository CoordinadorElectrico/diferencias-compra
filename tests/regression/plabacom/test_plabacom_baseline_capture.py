from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest


ROOT = Path(__file__).resolve().parents[3]
CAPTURE_SCRIPT = ROOT / "tests" / "regression" / "plabacom" / "capture_baseline.py"
COMPARE_SCRIPT = ROOT / "scripts" / "regression" / "compare_plabacom_baselines.py"
EXPECTED_V031_COMMIT = "b2a0b7ffd968b21b6bbe535b7729bc26ced7cc47"
EXPECTED_V031_TAG = "v0.3.1"


def _load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None

    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_capture_module() -> ModuleType:
    return _load_module(
        "difcompra_capture_baseline_test_target",
        CAPTURE_SCRIPT,
    )


def _load_compare_module() -> ModuleType:
    return _load_module(
        "difcompra_compare_baselines_test_target",
        COMPARE_SCRIPT,
    )


capture = _load_capture_module()
compare = _load_compare_module()


def _namespace(
    *,
    baseline_reference: str | None = None,
    expected_commit: str | None = None,
    expected_tag: str | None = None,
) -> argparse.Namespace:
    return argparse.Namespace(
        baseline_reference=baseline_reference,
        expected_commit=expected_commit,
        expected_tag=expected_tag,
    )


def _expectation():
    return capture.BaselineProvenanceExpectation(
        baseline_reference=EXPECTED_V031_TAG,
        expected_commit=EXPECTED_V031_COMMIT,
        expected_tag=EXPECTED_V031_TAG,
    )


def _complete_baseline() -> dict[str, object]:
    layer_payload = {
        "path": "data/layer/example.parquet",
        "schema": [
            {
                "name": "periodo",
                "type": "large_string",
                "nullable": True,
            }
        ],
        "metrics": {
            "row_count": 1,
        },
    }

    gold_objects = {
        name: {
            "schema": [
                {
                    "name": "periodo",
                    "type": "VARCHAR",
                    "nullable": True,
                    "ordinal_position": 1,
                }
            ],
            "metrics": {},
        }
        for name in capture.GOLD_OBJECTS
    }

    return {
        "baseline_schema_version": capture.BASELINE_SCHEMA_VERSION,
        "baseline_provenance": {
            "baseline_reference": EXPECTED_V031_TAG,
            "git_commit": EXPECTED_V031_COMMIT,
            "git_tag": EXPECTED_V031_TAG,
            "git_dirty": False,
        },
        "identity": {
            "periodo": "202601",
            "anio": 2026,
            "mes": 1,
            "semestre": "2026S1",
            "captured_at": "2026-08-24T11:00:00-04:00",
            "git_commit": EXPECTED_V031_COMMIT,
            "git_tag": EXPECTED_V031_TAG,
            "git_dirty": False,
            "package_version": "0.3.1",
            "python_version": "3.12.3",
        },
        "calendar": {
            "zona_horaria": "America/Santiago",
        },
        "inputs": [
            {
                "logical_name": "config.base",
                "path": "config/base.yml",
                "size_bytes": 1,
                "sha256": "a" * 64,
            }
        ],
        "bronze": {
            name: {
                "path": payload["path"],
                "schema": list(payload["schema"]),
                "metrics": dict(payload["metrics"]),
            }
            for name, payload in (
                (name, layer_payload)
                for name in capture.BRONZE_FILES
            )
        },
        "silver": {
            name: {
                "path": payload["path"],
                "schema": list(payload["schema"]),
                "metrics": dict(payload["metrics"]),
            }
            for name, payload in (
                (name, layer_payload)
                for name in capture.SILVER_FILES
            )
        },
        "gold": {
            "path": "warehouse/monthly/2026/202601/diferencias_compra_202601.duckdb",
            "size_bytes": 1,
            "objects": gold_objects,
        },
        "review_workbook": {
            "path": "publish/monthly/2026/202601/reporte_diferencias_compra_202601_revision.xlsx",
            "size_bytes": 1,
            "sheet_names": ["01_PORTADA"],
            "sheets": [
                {
                    "name": "01_PORTADA",
                    "max_row": 1,
                    "max_column": 1,
                    "zoom_scale": 100,
                    "show_grid_lines": False,
                    "merged_ranges": [],
                    "first_meaningful_row": None,
                }
            ],
        },
        "review_manifest": {
            "path": "publish/monthly/2026/202601/manifest_revision_202601.json",
            "normalized": {},
        },
        "informational_sizes_bytes": {
            "duckdb": 1,
        },
    }


@pytest.mark.parametrize(
    "periodo",
    ["202601", "202612"],
)
def test_validate_periodo_argument_accepts_valid_yyyymm(periodo: str) -> None:
    assert capture.validate_periodo_argument(periodo) == periodo


@pytest.mark.parametrize(
    "periodo",
    ["20261", "202600", "202613", "2026-01", "ABCDEF", ""],
)
def test_validate_periodo_argument_rejects_invalid_values(periodo: str) -> None:
    with pytest.raises(ValueError):
        capture.validate_periodo_argument(periodo)


def test_authoritative_mode_is_optional() -> None:
    assert capture.resolve_authoritative_expectation(_namespace()) is None


def test_authoritative_mode_requires_all_three_arguments() -> None:
    args = _namespace(
        baseline_reference=EXPECTED_V031_TAG,
        expected_commit=EXPECTED_V031_COMMIT,
    )

    with pytest.raises(ValueError, match="requiere los tres argumentos"):
        capture.resolve_authoritative_expectation(args)


def test_authoritative_mode_requires_full_commit_sha() -> None:
    args = _namespace(
        baseline_reference=EXPECTED_V031_TAG,
        expected_commit="b2a0b7f",
        expected_tag=EXPECTED_V031_TAG,
    )

    with pytest.raises(ValueError, match="40 caracteres"):
        capture.resolve_authoritative_expectation(args)


def test_capture_git_state_accepts_clean_expected_commit_and_tag(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    responses = {
        ("rev-parse", "HEAD"): EXPECTED_V031_COMMIT,
        ("status", "--porcelain=v1", "--untracked-files=all"): "",
        ("describe", "--tags", "--exact-match", "HEAD"): EXPECTED_V031_TAG,
        ("rev-list", "-n", "1", EXPECTED_V031_TAG): EXPECTED_V031_COMMIT,
    }

    def fake_run_git_required(root: Path, *args: str) -> str:
        assert root == tmp_path
        return responses[args]

    monkeypatch.setattr(capture, "run_git_required", fake_run_git_required)

    state = capture.capture_git_state(tmp_path, _expectation())

    assert state.commit == EXPECTED_V031_COMMIT
    assert state.tag == EXPECTED_V031_TAG
    assert state.dirty is False


def test_capture_git_state_rejects_dirty_worktree(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    responses = {
        ("rev-parse", "HEAD"): EXPECTED_V031_COMMIT,
        ("status", "--porcelain=v1", "--untracked-files=all"): " M README.md",
        ("describe", "--tags", "--exact-match", "HEAD"): EXPECTED_V031_TAG,
        ("rev-list", "-n", "1", EXPECTED_V031_TAG): EXPECTED_V031_COMMIT,
    }

    monkeypatch.setattr(
        capture,
        "run_git_required",
        lambda root, *args: responses[args],
    )

    with pytest.raises(RuntimeError, match="worktree Git limpio"):
        capture.capture_git_state(tmp_path, _expectation())


def test_capture_git_state_rejects_wrong_commit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    other_commit = "c" * 40
    responses = {
        ("rev-parse", "HEAD"): other_commit,
        ("status", "--porcelain=v1", "--untracked-files=all"): "",
        ("describe", "--tags", "--exact-match", "HEAD"): EXPECTED_V031_TAG,
        ("rev-list", "-n", "1", EXPECTED_V031_TAG): EXPECTED_V031_COMMIT,
    }

    monkeypatch.setattr(
        capture,
        "run_git_required",
        lambda root, *args: responses[args],
    )

    with pytest.raises(RuntimeError, match="HEAD no coincide"):
        capture.capture_git_state(tmp_path, _expectation())


def test_validate_baseline_complete_accepts_authoritative_payload() -> None:
    baseline = _complete_baseline()

    capture.validate_baseline_complete(
        baseline,
        expectation=_expectation(),
    )


def test_validate_baseline_complete_rejects_missing_input_hash() -> None:
    baseline = _complete_baseline()
    baseline["inputs"][0]["sha256"] = ""

    with pytest.raises(RuntimeError, match="SHA-256 válido"):
        capture.validate_baseline_complete(
            baseline,
            expectation=_expectation(),
        )


def test_validate_baseline_complete_rejects_missing_authoritative_provenance() -> None:
    baseline = _complete_baseline()
    baseline.pop("baseline_provenance")

    with pytest.raises(RuntimeError, match="baseline_provenance"):
        capture.validate_baseline_complete(
            baseline,
            expectation=_expectation(),
        )


def test_semantic_comparison_ignores_capture_provenance() -> None:
    expected = _complete_baseline()
    actual = _complete_baseline()

    actual["identity"]["git_commit"] = "d" * 40
    actual["identity"]["git_tag"] = None
    actual["identity"]["captured_at"] = "2099-01-01T00:00:00+00:00"
    actual["baseline_provenance"] = {
        "baseline_reference": "another-reference",
        "git_commit": "d" * 40,
        "git_tag": "another-tag",
        "git_dirty": False,
    }

    compare.compare_baselines(expected, actual)


def test_semantic_comparison_rejects_business_metric_change() -> None:
    expected = _complete_baseline()
    actual = _complete_baseline()

    actual["bronze"]["cmg_15min"]["metrics"]["row_count"] = 2

    with pytest.raises(compare.BaselineMismatchError, match="row_count"):
        compare.compare_baselines(expected, actual)
