from __future__ import annotations

import hashlib
import json
from pathlib import Path

from diferencias_compra.review import package as package_module
from diferencias_compra.review.package import attach_execution_provenance_to_package


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_attach_execution_provenance_is_additive_and_refreshes_checksums(
    tmp_path: Path,
) -> None:
    package_dir = tmp_path / "publish/monthly/2025/202505"
    package_dir.mkdir(parents=True)

    report_path = package_dir / "reporte_diferencias_compra_202505_revision.xlsx"
    manifest_path = package_dir / "manifest_revision_202505.json"
    checksums_path = package_dir / "checksums_sha256_202505.txt"
    readme_path = package_dir / "README_revision_202505.txt"

    report_path.write_bytes(b"xlsx")
    readme_path.write_text("readme\n", encoding="utf-8")
    original_manifest = {
        "package": {"periodo": "202505", "status": "ok"},
        "report_summary": {"status": "ok", "rows": 10},
        "execution_provenance": {
            "entrypoint": "direct_legacy",
            "complete": False,
        },
    }
    manifest_path.write_text(
        json.dumps(original_manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    checksums_path.write_text("old\n", encoding="utf-8")

    package_report = {
        "summary": {
            "manifest_path": str(manifest_path.relative_to(tmp_path)),
            "checksums_path": str(checksums_path.relative_to(tmp_path)),
            "report_path": str(report_path.relative_to(tmp_path)),
            "readme_path": str(readme_path.relative_to(tmp_path)),
        },
        "artifacts": [
            {
                "logical_name": "manifest",
                "size_bytes": 0,
                "size_human": "0 B",
                "sha256": "old",
            },
            {
                "logical_name": "checksums",
                "size_bytes": 0,
                "size_human": "0 B",
                "sha256": "old",
            },
        ],
    }
    provenance = {
        "schema_version": 1,
        "entrypoint": "dispatcher",
        "complete": True,
        "git": {"commit": "a" * 40, "dirty": False},
    }

    attach_execution_provenance_to_package(
        package_report,
        provenance,
        root=tmp_path,
    )

    updated = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert updated["package"] == original_manifest["package"]
    assert updated["report_summary"] == original_manifest["report_summary"]
    assert updated["execution_provenance"] == provenance

    checksum_text = checksums_path.read_text(encoding="utf-8")
    assert _sha256(manifest_path) in checksum_text
    assert _sha256(report_path) in checksum_text
    assert _sha256(readme_path) in checksum_text

    artifacts = {item["logical_name"]: item for item in package_report["artifacts"]}
    assert artifacts["manifest"]["sha256"] == _sha256(manifest_path)
    assert artifacts["checksums"]["sha256"] == _sha256(checksums_path)


def test_direct_legacy_marker_is_explicitly_incomplete() -> None:
    marker = package_module._direct_legacy_execution_marker()

    assert marker["entrypoint"] == "direct_legacy"
    assert marker["complete"] is False
