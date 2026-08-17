from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from diferencias_compra.historical.discovery import run_discovery

ROOT = Path(__file__).resolve().parents[2]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_discovery_is_non_invasive_deterministic_and_idempotent(
    tmp_path: Path,
) -> None:
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    source = evidence / "legacy.csv"
    source.write_text(
        "Fecha;Hora;Valor\n2024-06-01;1;10\n",
        encoding="utf-8",
    )
    output = tmp_path / "outputs"
    source_before = _sha256(source)
    regimes = ROOT / "config" / "regimes.yml"
    regimes_before = _sha256(regimes)

    first = run_discovery(
        periodo="202406",
        inputs=[evidence],
        root=ROOT,
        output_dir=output,
        max_scan_rows=0,
    )
    first_bytes = {name: path.read_bytes() for name, path in first.artifacts.items()}
    second = run_discovery(
        periodo="202406",
        inputs=[evidence],
        root=ROOT,
        output_dir=output,
        max_scan_rows=0,
    )

    assert set(second.unchanged) == set(first.artifacts)
    assert {
        name: path.read_bytes() for name, path in second.artifacts.items()
    } == first_bytes
    assert _sha256(source) == source_before
    assert _sha256(regimes) == regimes_before
    observer = first.payloads["inventory.json"]["observer"]
    assert observer["selection"]["regime_status"] == "discovery"
    assert observer["promotes_regime"] is False
    assert observer["calculation_performed"] is False


def test_discovery_writes_four_canonical_outputs(tmp_path: Path) -> None:
    source = tmp_path / "legacy.csv"
    source.write_text("Fecha;Valor\n2024-06-01;1\n", encoding="utf-8")

    result = run_discovery(
        periodo="202406",
        inputs=[source],
        root=ROOT,
        output_dir=tmp_path / "out",
        max_scan_rows=0,
    )

    assert set(result.artifacts) == {
        "inventory.json",
        "schema_fingerprints.json",
        "temporal_profile.json",
        "quality_summary.json",
    }
    temporal = json.loads(
        result.artifacts["temporal_profile.json"].read_text(encoding="utf-8")
    )
    assert temporal["files"][0]["temporal_columns"][0]["normalized_name"] == "fecha"


def test_git_provenance_is_captured_before_discovery_outputs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from diferencias_compra.historical import catalog as catalog_module

    source = tmp_path / "legacy.csv"
    source.write_text("A;B\n1;2\n", encoding="utf-8")
    output = tmp_path / "out"
    observed: list[bool] = []

    def fake_git_provenance(root: Path) -> dict[str, object]:
        del root
        observed.append(output.exists())
        return {
            "commit": "a" * 40,
            "branch": "feat/historical-discovery-v0.4.0",
            "dirty": False,
            "release_tag": None,
            "author": {"name": "Tester", "email": "tester@example.com"},
            "committer": {"name": "Tester", "email": "tester@example.com"},
            "captured_before_pipeline_outputs": True,
        }

    monkeypatch.setattr(
        catalog_module,
        "capture_git_provenance",
        fake_git_provenance,
    )

    run_discovery(
        periodo="202406",
        inputs=[source],
        root=ROOT,
        output_dir=output,
        max_scan_rows=0,
    )

    assert observed == [False]
