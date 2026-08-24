from __future__ import annotations

from dataclasses import fields

import pytest

from diferencias_compra.historical.temporal import (
    CanonicalHourlyBalanceRecord,
    CanonicalHourlyCmgLookupRecord,
    HourlyClockEvent,
    HourlySourceDimension,
    HourlyTemporalError,
    HourlyTemporalEvidence,
    HourlyTemporalGridPolicy,
    HourlyTemporalInterval,
    HourlyTemporalKey,
)

SHA = "1" * 64


def _normal_intervals(
    *,
    periodo: str = "202406",
    count: int = 720,
) -> tuple[HourlyTemporalInterval, ...]:
    return tuple(
        HourlyTemporalInterval(
            key=HourlyTemporalKey(periodo, ordinal),
            civil_day_key=f"D{((ordinal - 1) // 24) + 1:02d}",
            civil_hour=((ordinal - 1) % 24) + 1,
            civil_timestamp_key=(
                f"D{((ordinal - 1) // 24) + 1:02d}-"
                f"H{((ordinal - 1) % 24) + 1:02d}"
            ),
        )
        for ordinal in range(1, count + 1)
    )


def _evidence(
    *,
    periodo: str = "202406",
    event_kind: HourlyClockEvent = HourlyClockEvent.NORMAL,
    count: int = 720,
    repeated: int = 0,
    hour_25: int = 0,
    omitted: tuple[str, ...] = (),
    zero_placeholders: tuple[int, ...] = (),
    energy_sum: float | None = None,
) -> HourlyTemporalEvidence:
    return HourlyTemporalEvidence(
        evidence_id=f"hourly-{periodo}",
        periodo=periodo,
        source_sha256=SHA,
        event_kind=event_kind,
        expected_interval_count=count,
        expected_first_ordinal=1,
        expected_last_ordinal=count,
        expected_repeated_civil_key_count=repeated,
        expected_hour_25_count=hour_25,
        expected_omitted_civil_keys=omitted,
        expected_zero_placeholder_ordinals=zero_placeholders,
        expected_energy_sum_kwh=energy_sum,
    )


def test_normal_month_preserves_720_hourly_intervals() -> None:
    intervals = _normal_intervals()

    report = HourlyTemporalGridPolicy().validate(
        intervals,
        evidence=_evidence(),
    )

    assert report.status == "PASS"
    assert report.resolution_minutes == 60
    assert report.interval_count == 720
    assert report.first_ordinal == 1
    assert report.last_ordinal == 720


def test_clock_back_preserves_721_intervals_and_hour_25() -> None:
    intervals = list(_normal_intervals(periodo="202404", count=720))
    intervals.append(
        HourlyTemporalInterval(
            key=HourlyTemporalKey("202404", 721),
            civil_day_key="D07",
            civil_hour=25,
            civil_timestamp_key="D07-H25",
        )
    )

    report = HourlyTemporalGridPolicy().validate(
        tuple(intervals),
        evidence=_evidence(
            periodo="202404",
            event_kind=HourlyClockEvent.CLOCK_BACK,
            count=721,
            hour_25=1,
        ),
    )

    assert report.interval_count == 721
    assert report.hour_25_count == 1
    assert report.omitted_civil_key_count == 0


def test_clock_back_can_preserve_an_observed_repeated_civil_key() -> None:
    intervals = list(_normal_intervals(periodo="202404", count=720))
    intervals.append(
        HourlyTemporalInterval(
            key=HourlyTemporalKey("202404", 721),
            civil_day_key="D07",
            civil_hour=1,
            civil_timestamp_key="D07-H01",
        )
    )

    report = HourlyTemporalGridPolicy().validate(
        tuple(intervals),
        evidence=_evidence(
            periodo="202404",
            event_kind=HourlyClockEvent.CLOCK_BACK,
            count=721,
            repeated=1,
        ),
    )

    assert report.repeated_civil_key_count == 1


def test_clock_forward_preserves_zero_placeholder_without_removing_hour() -> None:
    intervals = _normal_intervals(periodo="202309", count=720)
    placeholder = 49
    balance_records = tuple(
        CanonicalHourlyBalanceRecord(
            temporal_key=interval.key,
            energia_intervalo_kwh=0.0 if interval.key.intervalo_ordinal == placeholder else 1.0,
            cmg_retiro_clp_kwh=0.0 if interval.key.intervalo_ordinal == placeholder else 10.0,
            valor_intervalo_clp=0.0 if interval.key.intervalo_ordinal == placeholder else 10.0,
        )
        for interval in intervals
    )
    cmg_records = _cmg_partition(
        intervals,
        bar="BARRA_A",
        zero_ordinals=frozenset({placeholder}),
    )

    report = HourlyTemporalGridPolicy().validate(
        intervals,
        evidence=_evidence(
            periodo="202309",
            event_kind=HourlyClockEvent.CLOCK_FORWARD,
            count=720,
            zero_placeholders=(placeholder,),
        ),
        balance_records=balance_records,
        cmg_records=cmg_records,
        allowed_lookup_source_fields=frozenset({"nombre_barra"}),
    )

    assert report.interval_count == 720
    assert report.omitted_civil_key_count == 0
    assert report.zero_placeholder_count == 1
    assert report.input_record_count == report.output_record_count == 720

def test_hourly_key_rejects_zero_ordinal() -> None:
    with pytest.raises(HourlyTemporalError, match="comenzar en 1"):
        HourlyTemporalKey("202406", 0)


def test_hourly_key_rejects_invalid_period() -> None:
    with pytest.raises(HourlyTemporalError, match="YYYYMM"):
        HourlyTemporalKey("2024-06", 1)


def test_duplicate_ordinal_fails() -> None:
    intervals = (
        HourlyTemporalInterval(HourlyTemporalKey("202406", 1)),
        HourlyTemporalInterval(HourlyTemporalKey("202406", 1)),
    )

    with pytest.raises(HourlyTemporalError, match="duplicados"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(count=2),
        )


def test_missing_ordinal_fails() -> None:
    intervals = (
        HourlyTemporalInterval(HourlyTemporalKey("202406", 1)),
        HourlyTemporalInterval(HourlyTemporalKey("202406", 3)),
    )

    with pytest.raises(HourlyTemporalError, match="cobertura ordinal"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(count=3),
        )


def test_out_of_order_input_fails() -> None:
    intervals = (
        HourlyTemporalInterval(HourlyTemporalKey("202406", 2)),
        HourlyTemporalInterval(HourlyTemporalKey("202406", 1)),
    )

    with pytest.raises(HourlyTemporalError, match="orden operacional"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(count=2),
        )


def test_duration_must_be_exactly_60_minutes() -> None:
    intervals = (
        HourlyTemporalInterval(
            HourlyTemporalKey("202406", 1),
            duration_minutes=15,
        ),
    )

    with pytest.raises(HourlyTemporalError, match="60 minutos"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(count=1),
        )


def test_mixed_periods_fail() -> None:
    intervals = (
        HourlyTemporalInterval(HourlyTemporalKey("202405", 1)),
        HourlyTemporalInterval(HourlyTemporalKey("202406", 2)),
    )

    with pytest.raises(HourlyTemporalError, match="único período"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(count=2),
        )


def test_repeated_hour_count_must_match_real_evidence() -> None:
    intervals = _normal_intervals(periodo="202404", count=721)

    with pytest.raises(HourlyTemporalError, match="repetidas"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(
                periodo="202404",
                event_kind=HourlyClockEvent.CLOCK_BACK,
                count=721,
                repeated=1,
            ),
        )


def test_clock_forward_rejects_removed_interval_representation() -> None:
    intervals = _normal_intervals(periodo="202309", count=719)

    with pytest.raises(HourlyTemporalError, match="placeholder cero"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(
                periodo="202309",
                event_kind=HourlyClockEvent.CLOCK_FORWARD,
                count=719,
            ),
        )


def test_clock_forward_placeholder_must_be_zero() -> None:
    intervals = _normal_intervals(periodo="202309", count=2)
    balance_records = tuple(
        CanonicalHourlyBalanceRecord(
            temporal_key=interval.key,
            energia_intervalo_kwh=1.0,
            cmg_retiro_clp_kwh=1.0,
            valor_intervalo_clp=1.0,
        )
        for interval in intervals
    )
    cmg_records = _cmg_partition(
        intervals,
        bar="BARRA_A",
        zero_ordinals=frozenset({1}),
    )

    with pytest.raises(HourlyTemporalError, match="debe conservar energía"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(
                periodo="202309",
                event_kind=HourlyClockEvent.CLOCK_FORWARD,
                count=2,
                zero_placeholders=(1,),
            ),
            balance_records=balance_records,
            cmg_records=cmg_records,
            allowed_lookup_source_fields=frozenset({"nombre_barra"}),
        )

def test_balance_coverage_and_energy_are_preserved() -> None:
    intervals = _normal_intervals(count=3)
    records = tuple(
        CanonicalHourlyBalanceRecord(
            temporal_key=interval.key,
            energia_intervalo_kwh=float(interval.key.intervalo_ordinal),
            cmg_retiro_clp_kwh=10.0,
            valor_intervalo_clp=100.0,
        )
        for interval in intervals
    )

    report = HourlyTemporalGridPolicy().validate(
        intervals,
        evidence=_evidence(count=3, energy_sum=6.0),
        balance_records=records,
    )

    assert report.balance_record_count == 3
    assert report.energy_sum_kwh == 6.0


def test_balance_missing_interval_fails() -> None:
    intervals = _normal_intervals(count=3)
    records = (
        CanonicalHourlyBalanceRecord(
            temporal_key=intervals[0].key,
            energia_intervalo_kwh=1.0,
            cmg_retiro_clp_kwh=10.0,
            valor_intervalo_clp=10.0,
        ),
    )

    with pytest.raises(HourlyTemporalError, match="cobertura temporal del balance"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(count=3),
            balance_records=records,
        )


def test_energy_conservation_uses_evidence_tolerance() -> None:
    intervals = _normal_intervals(count=1)
    records = (
        CanonicalHourlyBalanceRecord(
            temporal_key=intervals[0].key,
            energia_intervalo_kwh=10.02,
            cmg_retiro_clp_kwh=10.0,
            valor_intervalo_clp=100.0,
        ),
    )

    with pytest.raises(HourlyTemporalError, match="no se conservó"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=HourlyTemporalEvidence(
                evidence_id="energy-check",
                periodo="202406",
                source_sha256=SHA,
                event_kind=HourlyClockEvent.NORMAL,
                expected_interval_count=1,
                expected_first_ordinal=1,
                expected_last_ordinal=1,
                expected_energy_sum_kwh=10.0,
                energy_abs_tolerance_kwh=0.01,
            ),
            balance_records=records,
        )


def _cmg_partition(
    intervals: tuple[HourlyTemporalInterval, ...],
    *,
    bar: str,
    source_field: str = "nombre_barra",
    zero_ordinals: frozenset[int] = frozenset(),
) -> tuple[CanonicalHourlyCmgLookupRecord, ...]:
    dimension = HourlySourceDimension(
        name="barra_cmg",
        source_field=source_field,
        value=bar,
    )
    return tuple(
        CanonicalHourlyCmgLookupRecord(
            temporal_key=interval.key,
            cmg_clp_kwh=(
                0.0
                if interval.key.intervalo_ordinal in zero_ordinals
                else 20.0
            ),
            lookup_dimensions=(dimension,),
        )
        for interval in intervals
    )


def test_cmg_lookup_partitions_have_complete_hourly_coverage() -> None:
    intervals = _normal_intervals(count=3)
    records = (
        *_cmg_partition(intervals, bar="BARRA_A"),
        *_cmg_partition(intervals, bar="BARRA_B"),
    )

    report = HourlyTemporalGridPolicy().validate(
        intervals,
        evidence=_evidence(count=3),
        cmg_records=records,
        allowed_lookup_source_fields=frozenset({"nombre_barra"}),
    )

    assert report.cmg_record_count == 6
    assert report.cmg_partition_count == 2


def test_cmg_lookup_rejects_invented_dimension() -> None:
    intervals = _normal_intervals(count=1)
    records = _cmg_partition(
        intervals,
        bar="BARRA_A",
        source_field="barra_inventada",
    )

    with pytest.raises(HourlyTemporalError, match="respaldada"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(count=1),
            cmg_records=records,
            allowed_lookup_source_fields=frozenset({"nombre_barra"}),
        )


def test_cmg_lookup_rejects_duplicate_key_in_partition() -> None:
    intervals = _normal_intervals(count=1)
    row = _cmg_partition(intervals, bar="BARRA_A")[0]

    with pytest.raises(HourlyTemporalError, match="duplicadas"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(count=1),
            cmg_records=(row, row),
            allowed_lookup_source_fields=frozenset({"nombre_barra"}),
        )


def test_cmg_lookup_rejects_missing_interval() -> None:
    intervals = _normal_intervals(count=2)
    records = _cmg_partition(intervals[:1], bar="BARRA_A")

    with pytest.raises(HourlyTemporalError, match="cobertura CMg"):
        HourlyTemporalGridPolicy().validate(
            intervals,
            evidence=_evidence(count=2),
            cmg_records=records,
            allowed_lookup_source_fields=frozenset({"nombre_barra"}),
        )


def test_cmg_lookup_contract_has_no_energy_or_value_fields() -> None:
    names = {field.name for field in fields(CanonicalHourlyCmgLookupRecord)}

    assert names == {
        "temporal_key",
        "cmg_clp_kwh",
        "lookup_dimensions",
    }
    assert "energia_intervalo_kwh" not in names
    assert "valor_intervalo_clp" not in names


def test_balance_and_cmg_roles_are_not_conflated() -> None:
    balance_names = {field.name for field in fields(CanonicalHourlyBalanceRecord)}
    cmg_names = {field.name for field in fields(CanonicalHourlyCmgLookupRecord)}

    assert "energia_intervalo_kwh" in balance_names
    assert "valor_intervalo_clp" in balance_names
    assert "energia_intervalo_kwh" not in cmg_names
    assert "valor_intervalo_clp" not in cmg_names


def test_policy_does_not_return_transformed_intervals() -> None:
    report = HourlyTemporalGridPolicy().validate(
        _normal_intervals(count=2),
        evidence=_evidence(count=2),
    )

    assert report.input_record_count == 2
    assert report.output_record_count == 2
    assert not hasattr(report, "intervals")


def test_report_payload_is_serializable_metadata() -> None:
    report = HourlyTemporalGridPolicy().validate(
        _normal_intervals(count=1),
        evidence=_evidence(count=1),
    )

    payload = HourlyTemporalGridPolicy.report_payload(report)

    assert payload["status"] == "PASS"
    assert payload["resolution_minutes"] == 60
    assert payload["checks"]
