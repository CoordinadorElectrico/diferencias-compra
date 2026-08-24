from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Any

from diferencias_compra.execution import metadata
from diferencias_compra.execution.metadata import ExecutionAuditStart


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_configuration_provenance_hashes_effective_files(tmp_path: Path) -> None:
    _write(tmp_path / "config/base.yml", "proceso: diferencias-compra\n")
    _write(
        tmp_path / "config/periods/202505.yml",
        'periodo: "202505"\nanio: 2025\nmes: 5\nsemestre: "2025S1"\n'
        'mappings:\n  barra: "config/mappings/barra.csv"\n',
    )
    _write(tmp_path / "config/calendars/2025.yml", "anio: 2025\n")
    _write(
        tmp_path / "config/annual/2025.yml",
        'anio: 2025\ninputs:\n  mappings_contratos:\n    empresas: "config/mappings/empresas.csv"\n',
    )
    _write(tmp_path / "config/semesters/2025S1.yml", 'semestre: "2025S1"\n')
    _write(tmp_path / "config/regimes.yml", "schema_version: 1\n")
    _write(tmp_path / "config/mappings/barra.csv", "a;b\n1;2\n")
    _write(tmp_path / "config/mappings/empresas.csv", "a;b\n3;4\n")

    result = metadata.capture_configuration_provenance("202505", tmp_path)

    paths = {item["path"] for item in result["files"]}
    assert "config/regimes.yml" in paths
    assert "config/periods/202505.yml" in paths
    assert "config/mappings/barra.csv" in paths
    assert "config/mappings/empresas.csv" in paths
    assert len(result["digest_sha256"]) == 64
    assert all(len(item["sha256"]) == 64 for item in result["files"])


def test_input_manifest_preserves_exact_sha256() -> None:
    digest = hashlib.sha256(b"input").hexdigest()
    report = {
        "files": [
            {
                "label": "cmg",
                "path": "data/raw/cmg.csv",
                "size_bytes": 5,
                "sha256": digest,
            }
        ]
    }

    manifest = metadata.build_input_manifest(report, hashes_requested=True)

    assert manifest["hashes_requested"] is True
    assert manifest["hashes_complete"] is True
    assert manifest["files"][0]["sha256"] == digest


def test_input_manifest_declares_when_hashes_were_not_requested() -> None:
    report = {
        "files": [
            {
                "label": "cmg",
                "path": "data/raw/cmg.csv",
                "size_bytes": 5,
            }
        ]
    }

    manifest = metadata.build_input_manifest(report, hashes_requested=False)

    assert manifest["hashes_requested"] is False
    assert manifest["hashes_complete"] is False
    assert "sha256" not in manifest["files"][0]


def test_git_provenance_allows_feature_commit_without_exact_release_tag(
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    def fake_run_git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        del root
        values = {
            ("rev-parse", "HEAD"): (0, "a" * 40 + "\n"),
            ("branch", "--show-current"): (0, "feature/provenance\n"),
            ("describe", "--tags", "--exact-match", "HEAD"): (128, ""),
            ("status", "--porcelain", "--untracked-files=normal"): (0, ""),
            ("show", "-s", "--format=%an%x00%ae%x00%cn%x00%ce", "HEAD"): (
                0,
                "Alvaro\x00alvaro@example.com\x00Alvaro\x00alvaro@example.com\n",
            ),
        }
        returncode, stdout = values[args]
        return subprocess.CompletedProcess(["git", *args], returncode, stdout, "")

    monkeypatch.setattr(metadata, "_run_git", fake_run_git)

    result = metadata.capture_git_provenance(tmp_path)

    assert result["commit"] == "a" * 40
    assert result["dirty"] is False
    assert result["release_tag"] is None
    assert result["branch"] == "feature/provenance"
    assert result["author"]["name"] == "Alvaro"
    assert result["captured_before_pipeline_outputs"] is True


def test_finalize_metadata_records_pipeline_selection_and_stage_states(
    tmp_path: Path,
) -> None:
    digest = "b" * 64
    started = ExecutionAuditStart(
        root=tmp_path,
        captured_at_utc="2026-08-16T12:00:00+00:00",
        selection={
            "regime_id": "plabacom_15m_v1",
            "source_family": "plabacom",
            "resolution_minutes": 15,
            "regime_status": "supported",
            "registry_schema_version": 1,
            "registry_path": "config/regimes.yml",
            "registry_sha256": "c" * 64,
        },
        software={"distribution": "diferencias-compra", "version": "0.4.0-dev"},
        git={"commit": "a" * 40, "dirty": False, "release_tag": None},
        configuration={"digest_sha256": "d" * 64, "files": []},
    )
    report = {
        "periodo": "202505",
        "pipeline_id": "current_plabacom_v1",
        "adapter_id": "plabacom_native_v1",
        "methodology_id": "diferencias_compra_current_v1",
        "baseline_reference": "plabacom-v0.3.1",
        "stages": [
            {
                "order": 1,
                "name": "inputs",
                "status": "ok",
                "critical_errors": 0,
                "warnings": 0,
            },
            {
                "order": 2,
                "name": "bronze",
                "status": "ok",
                "critical_errors": 0,
                "warnings": 0,
            },
        ],
        "stage_reports": {
            "inputs": {
                "files": [
                    {
                        "label": "cmg",
                        "path": "data/raw/cmg.csv",
                        "size_bytes": 10,
                        "sha256": digest,
                    }
                ]
            }
        },
    }

    provenance = metadata.finalize_execution_provenance(
        started=started,
        report=report,
        hashes_requested=True,
    )

    assert provenance["entrypoint"] == "dispatcher"
    assert provenance["selection"]["regime_id"] == "plabacom_15m_v1"
    assert provenance["pipeline"]["pipeline_id"] == "current_plabacom_v1"
    assert provenance["pipeline"]["adapter_id"] == "plabacom_native_v1"
    assert provenance["pipeline"]["methodology_id"] == "diferencias_compra_current_v1"
    assert provenance["pipeline"]["baseline_reference"] == "plabacom-v0.3.1"
    assert provenance["pipeline"]["stage_order"] == ["inputs", "bronze"]
    assert [stage["status"] for stage in provenance["stages"]] == ["ok", "ok"]
    assert provenance["inputs"]["files"][0]["sha256"] == digest
