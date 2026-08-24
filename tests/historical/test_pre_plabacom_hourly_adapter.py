from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from diferencias_compra.execution.models import (
    RegimeDefinition,
    RegimeStatus,
    ResolvedRegime,
    SourceFamily,
)
from diferencias_compra.historical.adapters import pre_plabacom_hourly as adapter
from diferencias_compra.historical.adapters.base import HistoricalAdapterError

ROOT = Path(__file__).resolve().parents[2]
BALANCE_COLUMNS = [
    "nro_med",
    "nombre_barra",
    "pnudo",
    "clave",
    "nro_lt",
    "clave_LT",
    "Hora_Mensual",
    "propietario",
    "descripcion",
    "MedidaHoraria2",
    "MedidaHoraria",
    "tipo1",
    "CMG_PESO_KWH",
    "VALORIZADO_PESOS",
    "Zona",
]
CMG_COLUMNS = [
    "ID_Fechakey",
    "CalendarioDia",
    "Hora",
    "Hora_Mensual",
    "nombre_barra",
    "CMG_PESO_KWH",
]


def _resolved(periodo: str = "202405") -> ResolvedRegime:
    return ResolvedRegime(
        periodo=periodo,
        definition=RegimeDefinition(
            regime_id=adapter.PRE_PLABACOM_HOURLY_REGIME_ID,
            valid_from=None,
            valid_to=None,
            source_family=SourceFamily.PRE_PLABACOM,
            resolution_minutes=60,
            status=RegimeStatus.SUPPORTED,
            description="PRE-PLABACOM horario para test.",
        ),
    )


def _write_tsv(path: Path, columns: list[str], rows: list[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(
            handle,
            delimiter="\t",
            quotechar='"',
            quoting=csv.QUOTE_ALL,
        )
        writer.writerow(columns)
        writer.writerows(rows)


def _source(path: Path, *, role: str, table: str) -> dict[str, Any]:
    columns = BALANCE_COLUMNS if role == "balance" else CMG_COLUMNS
    return {
        "role": role,
        "path": str(path.resolve()),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "provider": "Microsoft.ACE.OLEDB.16.0",
        "selected_table": table,
        "columns": [{"name": name} for name in columns],
    }


def _case(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    periodo: str = "202405",
    event_kind: str = "normal",
    placeholder: int | None = None,
    validate_only: bool = False,
    overwrite: bool = False,
    expect_export: bool | None = None,
) -> tuple[adapter.PrePlabacomHourlyResult, tuple[Path, Path, Path]]:
    balance_1 = tmp_path / "balance_part_1.accdb"
    balance_2 = tmp_path / "balance_part_2.accdb"
    cmg = tmp_path / "cmg.accdb"
    for index, path in enumerate((balance_1, balance_2, cmg), start=1):
        path.write_bytes(f"source-{index}".encode())

    count = 4
    energies = {
        ordinal: 0.0 if ordinal == placeholder else -float(ordinal)
        for ordinal in range(1, count + 1)
    }
    retirement_cmg = {
        ordinal: 0.0 if ordinal == placeholder else 10.0
        for ordinal in range(1, count + 1)
    }
    purchase_cmg = {
        ordinal: 0.0 if ordinal == placeholder else 20.0
        for ordinal in range(1, count + 1)
    }

    source_1 = _source(balance_1, role="balance", table="BALANCE_1")
    source_2 = _source(balance_2, role="balance", table="BALANCE_2")
    source_cmg = _source(cmg, role="cmg", table="CMG")

    observation = {
        "schema_version": 1,
        "artifact_type": "hourly_temporal_observation",
        "status": "PASS",
        "period": periodo,
        "event_kind": event_kind,
        "resolution_minutes": 60,
        "source_set_sha256": "f" * 64,
        "sources": [source_1, source_2, source_cmg],
        "balance": {
            "source_count": 2,
            "ordinal_min": 1,
            "ordinal_max": count,
            "ordinal_count": count,
            "regulated_rows": count,
            "regulated_energy_sum_kwh": sum(energies.values()),
            "regulated_value_sum_clp": sum(
                energies[value] * retirement_cmg[value]
                for value in energies
            ),
        },
        "cmg": {
            "ordinal_min": 1,
            "ordinal_max": count,
            "ordinal_count": count,
            "lookup_dimension_source_fields": ["nombre_barra"],
            "partition_count": 1,
            "duplicate_lookup_key_count": 0,
            "partition_profiles": [
                {
                    "partition_value": "A.JAHUEL______220",
                    "ordinal_min": 1,
                    "ordinal_max": count,
                    "row_count": count,
                }
            ],
        },
        "temporal": {
            "interval_count": count,
            "first_ordinal": 1,
            "last_ordinal": count,
            "repeated_civil_key_count": 0,
            "hour_25_count": 0,
            "omitted_civil_keys": [],
            "unexpected_civil_keys": [],
            "intervals": [
                {
                    "interval_ordinal": ordinal,
                    "civil_day_key": f"{periodo[:4]}-{periodo[4:]}-01",
                    "civil_hour": ordinal,
                    "civil_timestamp_key": (
                        f"{periodo[:4]}-{periodo[4:]}-01|H{ordinal:02d}"
                    ),
                }
                for ordinal in range(1, count + 1)
            ],
        },
    }
    observation_path = tmp_path / f"hourly_temporal_observation_{periodo}.json"
    observation_path.write_text(json.dumps(observation), encoding="utf-8")

    export_calls: list[str] = []

    def fake_export_access_source(
        *,
        input_path: Path,
        table_name: str,
        role: str,
        output_tsv: Path,
        metadata_json: Path,
    ) -> dict[str, Any]:
        export_calls.append(role)
        if role == "balance":
            ordinals = (1, 2) if input_path == balance_1 else (3, 4)
            columns = [
                "__source_row_number",
                *BALANCE_COLUMNS,
                "__VALORIZADO_RECALC_ACCESS",
            ]
            rows = []
            for row_number, ordinal in enumerate(ordinals, start=1):
                value = energies[ordinal] * retirement_cmg[ordinal]
                rows.append(
                    [
                        row_number,
                        "1",
                        "A.BLANCAS_____013",
                        "",
                        f"CLAVE_{ordinal}",
                        "1",
                        "LT_1",
                        ordinal,
                        "PROPIETARIO",
                        "RETIRO REGULADO",
                        str(energies[ordinal]),
                        energies[ordinal],
                        "R",
                        retirement_cmg[ordinal],
                        value,
                        "CENTRO",
                        value,
                    ]
                )
        else:
            columns = ["__source_row_number", *CMG_COLUMNS]
            rows = [
                [
                    ordinal,
                    periodo,
                    1,
                    ordinal,
                    ordinal,
                    "A.JAHUEL______220",
                    purchase_cmg[ordinal],
                ]
                for ordinal in range(1, count + 1)
            ]

        _write_tsv(output_tsv, columns, rows)
        metadata = {
            "schema_version": 1,
            "role": role,
            "input_path": str(input_path),
            "table": table_name,
            "provider": "TEST",
            "row_count": len(rows),
            "output_tsv": str(output_tsv),
        }
        metadata_json.write_text(json.dumps(metadata), encoding="utf-8")
        return metadata

    monkeypatch.setattr(adapter, "export_access_source", fake_export_access_source)

    request = adapter.PrePlabacomHourlyRequest(
        resolved_regime=_resolved(periodo),
        balance_paths=(balance_1, balance_2),
        cmg_path=cmg,
        temporal_observation_path=observation_path,
        output_dir=tmp_path / "out",
        root=ROOT,
        overwrite=overwrite,
        validate_only=validate_only,
    )
    result = adapter.normalize_pre_plabacom_hourly(request)
    if expect_export is not None:
        assert bool(export_calls) is expect_export
    return result, (balance_1, balance_2, cmg)


def test_hourly_adapter_normalizes_native_60_minute_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, _ = _case(tmp_path, monkeypatch, expect_export=True)

    assert result.summary["status"] == "ok"
    assert result.summary["interval_count"] == 4
    assert result.summary["balance_normalized_rows"] == 4
    assert result.summary["regulated_balance_rows"] == 4
    assert result.summary["cmg_normalized_rows"] == 4
    assert result.summary["event_kind"] == "normal"
    assert result.summary["export_engine"] == "compiled_csharp_stream_v2"
    assert result.summary["validation_scope"] == "full_row_level"
    assert result.summary["output_hashes"] is True
    assert result.summary["elapsed_seconds"] >= 0
    assert result.summary["stage_timings_seconds"]["access_export"] >= 0
    assert all(
        artifact.sha256 is not None and len(artifact.sha256) == 64
        for artifact in result.artifacts
    )

    balance = pl.read_parquet(
        tmp_path / "out" / "balance_pre_plabacom_hourly_202405.parquet"
    )
    cmg = pl.read_parquet(
        tmp_path / "out" / "cmg_pre_plabacom_hourly_202405.parquet"
    )
    grid = pl.read_parquet(tmp_path / "out" / "hourly_temporal_grid_202405.parquet")

    assert balance.height == 4
    assert balance["tipo_registro"].unique().to_list() == ["R"]
    assert balance["nombre_barra_balance"].unique().to_list() == ["A.BLANCAS"]
    assert balance["tension_balance"].unique().to_list() == [13]
    assert balance["pnudo"].null_count() == 4
    assert cmg.height == 4
    assert cmg["nombre_barra_cmg"].unique().to_list() == ["A.JAHUEL______220"]
    assert grid["intervalo_ordinal"].to_list() == [1, 2, 3, 4]
    assert grid["duration_minutes"].unique().to_list() == [60]

    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["adapter_id"] == adapter.PRE_PLABACOM_HOURLY_ADAPTER_ID
    assert manifest["selection"]["regime_status"] == "supported"
    assert manifest["provenance"]["no_resampling"] is True


def test_validate_only_does_not_publish_or_delete_existing_parquets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _case(tmp_path, monkeypatch)
    balance_output = (
        tmp_path / "out" / "balance_pre_plabacom_hourly_202405.parquet"
    )
    before = balance_output.read_bytes()

    result, _ = _case(
        tmp_path,
        monkeypatch,
        validate_only=True,
        overwrite=True,
        expect_export=False,
    )

    assert result.summary["mode"] == "validate_only"
    assert result.summary["validation_scope"] == (
        "metadata_and_frozen_evidence"
    )
    assert result.summary["export_engine"] == "none_validate_only"
    assert result.summary["valuation_mismatches"] is None
    assert result.artifacts == ()
    assert balance_output.read_bytes() == before


def test_clock_forward_preserves_zero_placeholder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, _ = _case(
        tmp_path,
        monkeypatch,
        periodo="202309",
        event_kind="clock_forward",
        placeholder=2,
    )

    assert result.summary["zero_placeholder_ordinals"] == [2]
    temporal = json.loads(result.manifest_path.read_text(encoding="utf-8"))[
        "diagnostics"
    ]["temporal_report"]
    assert temporal["zero_placeholder_count"] == 1
    assert temporal["input_record_count"] == temporal["output_record_count"] == 4


def test_hourly_adapter_does_not_modify_access_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, paths = _case(tmp_path, monkeypatch, validate_only=True)

    assert result.summary["status"] == "ok"
    assert [path.read_bytes() for path in paths] == [
        b"source-1",
        b"source-2",
        b"source-3",
    ]


def test_hourly_adapter_rejects_other_regime(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.accdb"
    source.write_bytes(b"source")
    observation = tmp_path / "observation.json"
    observation.write_text("{}", encoding="utf-8")
    wrong = ResolvedRegime(
        periodo="202405",
        definition=RegimeDefinition(
            regime_id="pre_plabacom_15m_v1",
            valid_from=None,
            valid_to=None,
            source_family=SourceFamily.PRE_PLABACOM,
            resolution_minutes=15,
            status=RegimeStatus.SUPPORTED,
            description="Régimen incompatible.",
        ),
    )

    with pytest.raises(HistoricalAdapterError, match="régimen incompatible"):
        adapter.normalize_pre_plabacom_hourly(
            adapter.PrePlabacomHourlyRequest(
                resolved_regime=wrong,
                balance_paths=(source, source),
                cmg_path=source,
                temporal_observation_path=observation,
                output_dir=tmp_path / "out",
                root=ROOT,
            )
        )


def test_overwrite_cleans_stale_hourly_temporary_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stale = tmp_path / "out" / ".pre_hourly_202405_interrupted"
    stale.mkdir(parents=True)
    (stale / "partial.tsv").write_text("partial", encoding="utf-8")

    result, _ = _case(
        tmp_path,
        monkeypatch,
        overwrite=True,
    )

    assert result.summary["status"] == "ok"
    assert result.summary["stale_temporary_directories_removed"] == 1
    assert not stale.exists()
