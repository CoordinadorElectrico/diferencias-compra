from __future__ import annotations

from pathlib import Path

import pytest

from diferencias_compra.execution.models import (
    RegimeConfigurationError,
    RegimeNotFoundError,
)
from diferencias_compra.execution.registry import RegimeRegistry

ROOT = Path(__file__).resolve().parents[2]


def test_project_registry_loads() -> None:
    registry = RegimeRegistry.load(ROOT)

    assert registry.schema_version == 1
    assert len(registry.regimes) == 3
    assert registry.require_contiguous_coverage is True


def test_registry_rejects_overlapping_ranges() -> None:
    data = {
        "schema_version": 1,
        "require_contiguous_coverage": False,
        "regimes": [
            {
                "regime_id": "a",
                "valid_from": None,
                "valid_to": "202406",
                "source_family": "pre_plabacom",
                "resolution_minutes": 60,
                "status": "discovery",
                "description": "A",
            },
            {
                "regime_id": "b",
                "valid_from": "202406",
                "valid_to": "202412",
                "source_family": "pre_plabacom",
                "resolution_minutes": 15,
                "status": "discovery",
                "description": "B",
            },
        ],
    }

    with pytest.raises(RegimeConfigurationError, match="Solapamiento"):
        RegimeRegistry.from_mapping(data)


def test_registry_rejects_gap_when_contiguous_coverage_is_required() -> None:
    data = {
        "schema_version": 1,
        "require_contiguous_coverage": True,
        "regimes": [
            {
                "regime_id": "a",
                "valid_from": None,
                "valid_to": "202406",
                "source_family": "pre_plabacom",
                "resolution_minutes": 60,
                "status": "discovery",
                "description": "A",
            },
            {
                "regime_id": "b",
                "valid_from": "202408",
                "valid_to": None,
                "source_family": "pre_plabacom",
                "resolution_minutes": 15,
                "status": "discovery",
                "description": "B",
            },
        ],
    }

    with pytest.raises(RegimeConfigurationError, match="Gap"):
        RegimeRegistry.from_mapping(data)


def test_registry_reports_uncovered_period_when_gaps_are_allowed() -> None:
    data = {
        "schema_version": 1,
        "require_contiguous_coverage": False,
        "regimes": [
            {
                "regime_id": "a",
                "valid_from": "202401",
                "valid_to": "202401",
                "source_family": "pre_plabacom",
                "resolution_minutes": 60,
                "status": "discovery",
                "description": "A",
            },
            {
                "regime_id": "b",
                "valid_from": "202403",
                "valid_to": "202403",
                "source_family": "pre_plabacom",
                "resolution_minutes": 15,
                "status": "discovery",
                "description": "B",
            },
        ],
    }
    registry = RegimeRegistry.from_mapping(data)

    with pytest.raises(RegimeNotFoundError, match="202402"):
        registry.resolve("202402")
