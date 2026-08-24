from __future__ import annotations

from pathlib import Path

import pytest

from diferencias_compra.execution.models import (
    RegimeStatus,
    SourceFamily,
)
from diferencias_compra.execution.resolver import RegimeResolver

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def resolver() -> RegimeResolver:
    return RegimeResolver.from_project(ROOT)


@pytest.mark.parametrize(
    ("periodo", "regime_id", "source_family", "resolution_minutes", "status"),
    (
        (
            "202406",
            "pre_plabacom_hourly_v1",
            SourceFamily.PRE_PLABACOM,
            60,
            RegimeStatus.SUPPORTED,
        ),
        (
            "202407",
            "pre_plabacom_15m_v1",
            SourceFamily.PRE_PLABACOM,
            15,
            RegimeStatus.SUPPORTED,
        ),
        (
            "202504",
            "pre_plabacom_15m_v1",
            SourceFamily.PRE_PLABACOM,
            15,
            RegimeStatus.SUPPORTED,
        ),
        (
            "202505",
            "plabacom_15m_v1",
            SourceFamily.PLABACOM,
            15,
            RegimeStatus.SUPPORTED,
        ),
    ),
)
def test_boundary_regime_resolution(
    resolver: RegimeResolver,
    periodo: str,
    regime_id: str,
    source_family: SourceFamily,
    resolution_minutes: int,
    status: RegimeStatus,
) -> None:
    resolved = resolver.resolve(periodo)

    assert resolved.periodo == periodo
    assert resolved.regime_id == regime_id
    assert resolved.source_family is source_family
    assert resolved.resolution_minutes == resolution_minutes
    assert resolved.status is status


@pytest.mark.parametrize(
    ("periodo", "regime_id"),
    (
        ("202402", "pre_plabacom_hourly_v1"),
        ("202410", "pre_plabacom_15m_v1"),
        ("202601", "plabacom_15m_v1"),
    ),
)
def test_interior_months_resolve_to_expected_regime(
    resolver: RegimeResolver,
    periodo: str,
    regime_id: str,
) -> None:
    assert resolver.resolve(periodo).regime_id == regime_id


def test_plabacom_regime_is_executable(resolver: RegimeResolver) -> None:
    resolved = resolver.resolve_for_execution("202505")

    assert resolved.executable is True
    assert resolved.regime_id == "plabacom_15m_v1"


@pytest.mark.parametrize(
    ("periodo", "regime_id"),
    (
        ("202406", "pre_plabacom_hourly_v1"),
        ("202407", "pre_plabacom_15m_v1"),
        ("202504", "pre_plabacom_15m_v1"),
    ),
)
def test_historical_regimes_are_executable(
    resolver: RegimeResolver,
    periodo: str,
    regime_id: str,
) -> None:
    resolved = resolver.resolve_for_execution(periodo)
    assert resolved.executable is True
    assert resolved.regime_id == regime_id
