from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml

from diferencias_compra.execution.dispatcher import PipelineDispatcher
from diferencias_compra.execution.resolver import RegimeResolver


def test_v040_matrix_covers_boundaries_interiors_and_dst() -> None:
    payload = yaml.safe_load(
        Path("config/regression/v0.4.0-matrix.yml").read_text(encoding="utf-8")
    )
    cases = payload["cases"]
    assert {case["periodo"] for case in cases} == {
        "202404",
        "202406",
        "202407",
        "202504",
        "202505",
        "202604",
    }
    for regime in (
        "pre_plabacom_hourly_v1",
        "pre_plabacom_15m_v1",
        "plabacom_15m_v1",
    ):
        items = [case for case in cases if case["expected_regime"] == regime]
        roles = {role for item in items for role in item["role"]}
        assert "boundary" in roles
        assert "interior" in roles
        assert "dst" in roles
    required = [case for case in cases if case.get("dispatcher_required") is True]
    assert {case["expected_regime"] for case in required} == {
        "pre_plabacom_hourly_v1",
        "pre_plabacom_15m_v1",
        "plabacom_15m_v1",
    }


def test_all_v040_regimes_are_supported_and_registered_in_dispatcher() -> None:
    root = Path(__file__).resolve().parents[2]
    resolver = RegimeResolver.from_project(root)
    dispatcher = PipelineDispatcher.from_project(root)
    expected = {
        "202406": ("pre_plabacom_hourly_v1", 60),
        "202407": ("pre_plabacom_15m_v1", 15),
        "202505": ("plabacom_15m_v1", 15),
    }
    for period, (regime_id, resolution) in expected.items():
        resolved = resolver.resolve_for_execution(period)
        assert resolved.regime_id == regime_id
        assert resolved.resolution_minutes == resolution
        assert regime_id in dispatcher.pipelines


def test_regime_boundaries_live_only_in_registry() -> None:
    root = Path("src/diferencias_compra/historical/adapters")
    for path in root.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        for boundary in ("202406", "202407", "202504", "202505"):
            assert boundary not in source, f"{boundary} codificado en {path}"


def test_historical_temporal_imports_in_fresh_interpreter() -> None:
    root = Path(__file__).resolve().parents[2]
    code = (
        "from diferencias_compra.historical.temporal import "
        "CanonicalHourlyBalanceRecord; "
        "print(CanonicalHourlyBalanceRecord.__name__)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        "La API temporal histórica debe importar desde un intérprete fresco.\n"
        f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
