from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from diferencias_compra.historical.temporal import (
    CanonicalHourlyBalanceRecord,
    CanonicalHourlyCmgLookupRecord,
    HourlyClockEvent,
    HourlySourceDimension,
    HourlyTemporalEvidence,
    HourlyTemporalGridPolicy,
    HourlyTemporalInterval,
    HourlyTemporalKey,
)

ROOT = Path(__file__).resolve().parents[4]
CONFIG_PATH = (
    ROOT
    / "config"
    / "historical"
    / "temporal"
    / "hourly_evidence_v1.yml"
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def _load_config() -> dict[str, Any]:
    payload = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


@pytest.mark.private_hourly_temporal_regression
def test_real_hourly_temporal_evidence() -> None:
    if os.environ.get("DIFCOMPRA_RUN_PRIVATE_HOURLY_TEMPORAL_REGRESSION") != "1":
        pytest.skip("Regresión temporal horaria privada no habilitada.")

    phase10_raw = os.environ.get("DIFCOMPRA_PHASE10_EVIDENCE_ROOT", "").strip()
    assert phase10_raw, "Falta DIFCOMPRA_PHASE10_EVIDENCE_ROOT."
    phase10 = Path(phase10_raw).expanduser().resolve()
    evidence_path = phase10 / "evidence" / "hourly_temporal_evidence_v1.json"
    package_path = phase10 / "packages" / "phase10_hourly_temporal_evidence.zip"

    config = _load_config()
    evidence = _load_json(evidence_path)

    assert _sha256(package_path) == config["evidence_package_sha256"]
    assert evidence["evidence_id"] == config["evidence_id"]
    assert evidence["semantic_sha256"] == config["evidence_semantic_sha256"]
    assert evidence["software_commit"] == config["software_commit"]

    configured = {
        (case["period"], case["event_kind"]): case
        for case in config["cases"]
    }
    observed = {
        (case["period"], case["event_kind"]): case
        for case in evidence["cases"]
    }
    assert set(configured) == set(observed)
    assert {event for _period, event in observed} == {
        "normal",
        "clock_back",
        "clock_forward",
    }

    for identity, case in observed.items():
        expected = configured[identity]
        assert case["source_set_sha256"] == expected["source_set_sha256"]
        assert case["interval_count"] == expected["interval_count"]
        assert case["repeated_civil_key_count"] == expected[
            "repeated_civil_key_count"
        ]
        assert case["hour_25_count"] == expected["hour_25_count"]
        assert len(case["omitted_civil_keys"]) == expected[
            "omitted_civil_key_count"
        ]
        assert case["zero_placeholder_ordinals"] == expected[
            "zero_placeholder_ordinals"
        ]

        intervals = tuple(
            HourlyTemporalInterval(
                key=HourlyTemporalKey(
                    case["period"],
                    int(item["interval_ordinal"]),
                ),
                duration_minutes=60,
                civil_day_key=item.get("civil_day_key"),
                civil_hour=(
                    None if item.get("civil_hour") is None else int(item["civil_hour"])
                ),
                civil_timestamp_key=item.get("civil_timestamp_key"),
            )
            for item in case["intervals"]
        )

        temporal_evidence = HourlyTemporalEvidence(
            evidence_id=f"phase10-{case['period']}-{case['event_kind']}",
            periodo=case["period"],
            source_sha256=case["source_set_sha256"],
            event_kind=HourlyClockEvent(case["event_kind"]),
            expected_interval_count=int(case["interval_count"]),
            expected_first_ordinal=int(case["first_ordinal"]),
            expected_last_ordinal=int(case["last_ordinal"]),
            expected_repeated_civil_key_count=int(
                case["repeated_civil_key_count"]
            ),
            expected_hour_25_count=int(case["hour_25_count"]),
            expected_omitted_civil_keys=tuple(case["omitted_civil_keys"]),
            expected_zero_placeholder_ordinals=tuple(
                int(value) for value in case["zero_placeholder_ordinals"]
            ),
        )


        zero_placeholders = {
            int(value) for value in case["zero_placeholder_ordinals"]
        }
        balance_records = tuple(
            CanonicalHourlyBalanceRecord(
                temporal_key=interval.key,
                energia_intervalo_kwh=(
                    0.0
                    if interval.key.intervalo_ordinal in zero_placeholders
                    else 1.0
                ),
                cmg_retiro_clp_kwh=(
                    0.0
                    if interval.key.intervalo_ordinal in zero_placeholders
                    else 1.0
                ),
                valor_intervalo_clp=(
                    0.0
                    if interval.key.intervalo_ordinal in zero_placeholders
                    else 1.0
                ),
            )
            for interval in intervals
        )

        cmg_records: tuple[CanonicalHourlyCmgLookupRecord, ...] = ()
        allowed_fields = frozenset(case["lookup_dimension_source_fields"])
        representative = case.get("representative_complete_partition")
        if representative is not None and allowed_fields:
            source_field = sorted(allowed_fields)[0]
            dimension = HourlySourceDimension(
                name="observed_lookup_partition",
                source_field=source_field,
                value=str(representative),
            )
            cmg_records = tuple(
                CanonicalHourlyCmgLookupRecord(
                    temporal_key=interval.key,
                    cmg_clp_kwh=(
                        0.0
                        if interval.key.intervalo_ordinal in zero_placeholders
                        else 1.0
                    ),
                    lookup_dimensions=(dimension,),
                )
                for interval in intervals
            )

        report = HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=temporal_evidence,
            balance_records=balance_records,
            cmg_records=cmg_records,
            allowed_lookup_source_fields=allowed_fields,
        )
        assert report.status == "PASS"
        assert report.input_record_count == report.output_record_count
        assert report.resolution_minutes == 60

        energy_by_ordinal = case["energy_by_ordinal"]
        assert [int(item["interval_ordinal"]) for item in energy_by_ordinal] == list(
            range(1, int(case["interval_count"]) + 1)
        )
        observed_energy = math.fsum(
            float(item["regulated_energy_kwh"])
            for item in energy_by_ordinal
        )
        declared_energy = float(case["regulated_energy_sum_kwh"])
        assert math.isclose(
            observed_energy,
            declared_energy,
            rel_tol=1e-14,
            abs_tol=1e-6,
        )
        assert abs(observed_energy - declared_energy) <= float(
            case["energy_reconciliation_tolerance_kwh"]
        )
