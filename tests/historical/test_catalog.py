from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from diferencias_compra.historical.catalog import (
    HistoricalDiscoveryError,
    build_catalog,
    inventory_payload,
    validate_output_separation,
)

ROOT = Path(__file__).resolve().parents[2]


def test_catalog_inventories_recursive_files_with_sha256(tmp_path: Path) -> None:
    source = tmp_path / "source"
    nested = source / "nested"
    nested.mkdir(parents=True)
    first = source / "a.csv"
    second = nested / "b.xlsx"
    first.write_bytes(b"A;B\n1;2\n")
    second.write_bytes(b"xlsx-placeholder")

    catalog = build_catalog(periodo="202406", paths=[source], root=ROOT)

    assert [item.logical_path for item in catalog.files] == [
        "a.csv",
        "nested/b.xlsx",
    ]
    assert catalog.files[0].sha256 == hashlib.sha256(first.read_bytes()).hexdigest()
    assert catalog.files[1].sha256 == hashlib.sha256(second.read_bytes()).hexdigest()


def test_inventory_resolves_discovery_without_promoting_regime(tmp_path: Path) -> None:
    source = tmp_path / "legacy.csv"
    source.write_text("A;B\n1;2\n", encoding="utf-8")

    catalog = build_catalog(periodo="202406", paths=[source], root=ROOT)
    inventory = inventory_payload(catalog)

    selection = inventory["observer"]["selection"]
    assert selection["regime_id"] == "pre_plabacom_hourly_v1"
    assert selection["regime_status"] == "discovery"
    assert selection["executable"] is False
    assert inventory["observer"]["promotes_regime"] is False
    assert inventory["observer"]["calculation_performed"] is False
    assert len(inventory["observer"]["registry"]["sha256"]) == 64


def test_output_cannot_be_inside_observed_directory(tmp_path: Path) -> None:
    source = tmp_path / "evidence"
    source.mkdir()

    with pytest.raises(HistoricalDiscoveryError, match="no puede quedar dentro"):
        validate_output_separation((source,), source / "discovery")


def test_duplicate_input_roots_are_deduplicated(tmp_path: Path) -> None:
    source = tmp_path / "input.csv"
    source.write_text("A\n1\n", encoding="utf-8")

    catalog = build_catalog(
        periodo="202406",
        paths=[source, source],
        root=ROOT,
    )

    assert len(catalog.source_roots) == 1
    assert len(catalog.files) == 1
