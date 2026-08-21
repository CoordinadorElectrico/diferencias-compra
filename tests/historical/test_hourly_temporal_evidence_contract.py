from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG = (
    ROOT
    / "config"
    / "historical"
    / "temporal"
    / "hourly_evidence_v1.yml"
)


def test_hourly_temporal_evidence_contract_is_frozen() -> None:
    payload = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))

    assert payload["schema_version"] == 1
    assert payload["evidence_id"] == "hourly_temporal_evidence_v1"
    assert payload["resolution_minutes"] == 60
    assert len(payload["evidence_package_sha256"]) == 64
    int(payload["evidence_package_sha256"], 16)
    assert len(payload["evidence_semantic_sha256"]) == 64
    int(payload["evidence_semantic_sha256"], 16)
    assert len(payload["software_commit"]) == 40

    cases = payload["cases"]
    assert len(cases) == 3
    assert {case["event_kind"] for case in cases} == {
        "normal",
        "clock_back",
        "clock_forward",
    }
    for case in cases:
        assert len(case["source_set_sha256"]) == 64
        int(case["source_set_sha256"], 16)
        assert case["interval_count"] > 0
        assert case["omitted_civil_key_count"] >= 0
        assert case["zero_placeholder_count"] >= 0
        if case["event_kind"] == "clock_forward":
            assert case["omitted_civil_key_count"] == 0
            assert case["zero_placeholder_count"] > 0
