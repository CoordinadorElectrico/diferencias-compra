from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from diferencias_compra.historical.adapters.base import HistoricalAdapterError
from diferencias_compra.historical.adapters.pre_plabacom_15m import (
    PRE_PLABACOM_15M_ADAPTER_ID,
    PRE_PLABACOM_15M_METHODOLOGY_ID,
    PrePlabacom15mRequest,
    normalize_pre_plabacom_15m,
)

ROOT = Path(__file__).resolve().parents[2]
BALANCE_HEADER = (
    "nro_med,nombre_barra,pnudo,clave,nro_lt,clave_LT,Cuarto de Hora,"
    "propietario,descripcion,MedidaHoraria2,MedidaHoraria,tipo1,"
    "CMG_PESO_KWH,VALORIZADO_PESOS,Zona"
)
CMG_HEADER = "FECHA;HORA;MINUTO;BARRA;CMg[USD/MWh];CMg[CLP/KWh];USD"
CMG_LEGACY_HEADER = "FECHA;HORA;MINUTO;BARRA;CMg[mills/kWh];CMg[$/KWh];USD"


def _write_sources(
    tmp_path: Path,
    *,
    temporal_keys: list[tuple[int, int, int]],
    cmg_value: float = 10.0,
    zero_energy: bool = False,
) -> tuple[Path, Path]:
    balance = tmp_path / "balance.csv"
    cmg = tmp_path / "cmg.csv"

    balance_rows = [BALANCE_HEADER]
    for interval, _ in enumerate(temporal_keys, start=1):
        energy_a = 0.0 if zero_energy else (-2.0 if interval % 2 else 3.0)
        energy_b = 0.0 if zero_energy else (1.5 if interval % 2 else -1.0)
        for key, bar, owner, energy in (
            ("RETIRO_A", "A.BLANCAS_____013", "OWNER_A", energy_a),
            ("RETIRO_B", "PANGUE________066", "OWNER_B", energy_b),
        ):
            value = energy * cmg_value
            balance_rows.append(
                ",".join(
                    (
                        str(interval),
                        bar,
                        "PN",
                        key,
                        "1",
                        "NO_ES_LT",
                        str(interval),
                        owner,
                        f"DESC_{key}",
                        str(energy),
                        str(energy),
                        "R",
                        str(cmg_value),
                        str(value),
                        "Z",
                    )
                )
            )

    # Registro no regulado: debe descartarse sin alterar el universo R.
    balance_rows.append(
        "999,A.BLANCAS_____013,PN,NO_R,1,NO_ES_LT,1,OTHER,DESC,1,1,G,10,10,Z"
    )
    balance.write_text("\n".join(balance_rows) + "\n", encoding="utf-8-sig")

    cmg_rows = [CMG_HEADER]
    for fecha, hora, minuto in temporal_keys:
        for bar in ("A.BLANCAS_____013", "PANGUE________066"):
            cmg_rows.append(
                f"{fecha};{hora};{minuto};{bar};100;{cmg_value};900"
            )
    cmg.write_text("\n".join(cmg_rows) + "\n", encoding="utf-8-sig")
    return balance, cmg


def _request(
    tmp_path: Path,
    balance: Path,
    cmg: Path,
    **kwargs: object,
) -> PrePlabacom15mRequest:
    return PrePlabacom15mRequest(
        periodo=str(kwargs.pop("periodo", "202504")),
        balance_path=balance,
        cmg_path=cmg,
        output_dir=tmp_path / "out",
        root=ROOT,
        overwrite=bool(kwargs.pop("overwrite", False)),
        compute_hash=bool(kwargs.pop("compute_hash", False)),
        validate_only=bool(kwargs.pop("validate_only", False)),
        threads=int(kwargs.pop("threads", 1)),
    )

def test_adapter_identity_is_stable() -> None:
    assert PRE_PLABACOM_15M_ADAPTER_ID == "pre_plabacom_15m_adapter_v1"
    assert PRE_PLABACOM_15M_METHODOLOGY_ID == "source_normalization_only_v1"

def test_normalization_writes_canonical_parquets_and_manifest(tmp_path: Path) -> None:
    keys = [(20250401, 1, minute) for minute in (0, 15, 30, 45)]
    balance, cmg = _write_sources(tmp_path, temporal_keys=keys)

    result = normalize_pre_plabacom_15m(_request(tmp_path, balance, cmg))

    assert result.summary["status"] == "ok"
    assert result.summary["mode"] == "normalize"
    assert result.summary["interval_count"] == 4
    assert result.summary["balance_normalized_rows"] == 8
    assert result.summary["cmg_normalized_rows"] == 8

    balance_output = tmp_path / "out" / "balance_pre_plabacom_15m_202504.parquet"
    cmg_output = tmp_path / "out" / "cmg_pre_plabacom_15m_202504.parquet"
    assert balance_output.is_file()
    assert cmg_output.is_file()
    assert result.manifest_path.is_file()

    connection = duckdb.connect(":memory:")
    try:
        balance_rows = connection.execute(
            "SELECT periodo, intervalo_operacional, resolution_minutes, "
            "energia_intervalo_kwh, valor_intervalo_clp, nombre_barra_balance, "
            "tension_balance FROM read_parquet(?) ORDER BY intervalo_operacional, clave",
            [str(balance_output)],
        ).fetchall()
        cmg_rows = connection.execute(
            "SELECT periodo, intervalo_operacional, resolution_minutes, "
            "nombre_barra_cmg, nombre_barra, tension, cmg_intervalo_clp_kwh "
            "FROM read_parquet(?) ORDER BY intervalo_operacional, nombre_barra_cmg",
            [str(cmg_output)],
        ).fetchall()
    finally:
        connection.close()

    assert len(balance_rows) == 8
    assert {row[0] for row in balance_rows} == {"202504"}
    assert {row[2] for row in balance_rows} == {15}
    assert {row[5:] for row in balance_rows} == {
        ("A.BLANCAS", 13),
        ("PANGUE", 66),
    }
    assert len(cmg_rows) == 8
    assert {row[4:6] for row in cmg_rows} == {
        ("A.BLANCAS", 13),
        ("PANGUE", 66),
    }

    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["adapter"]["adapter_id"] == PRE_PLABACOM_15M_ADAPTER_ID
    assert manifest["adapter"]["calculation_performed"] is False
    assert manifest["adapter"]["source_values_preserved"] is True
    assert manifest["selection"]["regime_id"] == "pre_plabacom_15m_v1"
    assert manifest["selection"]["regime_status"] == "discovery"
    assert manifest["temporal"]["identity"] == [
        "periodo",
        "intervalo_operacional",
    ]


def test_balance_csv_preserves_quoted_field_with_embedded_comma(
    tmp_path: Path,
) -> None:
    keys = [(20250401, 1, minute) for minute in (0, 15, 30, 45)]
    balance, cmg = _write_sources(tmp_path, temporal_keys=keys)
    text = balance.read_text(encoding="utf-8-sig")
    balance.write_text(
        text.replace(
            "DESC_RETIRO_A",
            '"EMILIO SILVA, HIJOS S.A."',
            1,
        ),
        encoding="utf-8-sig",
    )

    result = normalize_pre_plabacom_15m(
        _request(
            tmp_path,
            balance,
            cmg,
            validate_only=True,
        )
    )

    assert result.summary["status"] == "ok"
    assert result.summary["balance_source_rows"] == 9
    assert result.summary["balance_normalized_rows"] == 8

def test_signs_and_source_values_are_preserved(tmp_path: Path) -> None:
    keys = [(20250401, 1, minute) for minute in (0, 15, 30, 45)]
    balance, cmg = _write_sources(tmp_path, temporal_keys=keys)
    normalize_pre_plabacom_15m(_request(tmp_path, balance, cmg))

    output = tmp_path / "out" / "balance_pre_plabacom_15m_202504.parquet"
    connection = duckdb.connect(":memory:")
    try:
        summary = connection.execute(
            "SELECT "
            "SUM(CASE WHEN energia_intervalo_kwh < 0 THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN energia_intervalo_kwh = 0 THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN energia_intervalo_kwh > 0 THEN 1 ELSE 0 END), "
            "SUM(energia_intervalo_kwh), SUM(valor_intervalo_clp) "
            "FROM read_parquet(?)",
            [str(output)],
        ).fetchone()
    finally:
        connection.close()

    assert summary == (4, 0, 4, 3.0, 30.0)

def test_legacy_cmg_aliases_are_resolved_from_contract(tmp_path: Path) -> None:
    keys = [(20240901, 1, minute) for minute in (0, 15, 30, 45)]
    balance, cmg = _write_sources(tmp_path, temporal_keys=keys)
    cmg.write_text(
        cmg.read_text(encoding="utf-8-sig").replace(
            CMG_HEADER,
            CMG_LEGACY_HEADER,
            1,
        ),
        encoding="utf-8-sig",
    )

    result = normalize_pre_plabacom_15m(
        _request(
            tmp_path,
            balance,
            cmg,
            periodo="202409",
            validate_only=True,
        )
    )

    assert result.summary["status"] == "ok"
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    resolved = manifest["contracts"]["pre_plabacom_15m_cmg_v1"][
        "resolved_source_fields"
    ]
    assert resolved["CMG[CLP/KWh]"] == "CMg[$/KWh]"


def test_delay_clock_preserves_hour_25_and_operational_order(tmp_path: Path) -> None:
    keys = [
        *((20250405, 24, minute) for minute in (0, 15, 30, 45)),
        *((20250405, 25, minute) for minute in (0, 15, 30, 45)),
    ]
    balance, cmg = _write_sources(tmp_path, temporal_keys=keys)

    result = normalize_pre_plabacom_15m(
        _request(tmp_path, balance, cmg, validate_only=True)
    )

    assert result.summary["mode"] == "validate_only"
    assert result.summary["interval_count"] == 8
    assert result.summary["hour_25_intervals"] == 4
    assert not (tmp_path / "out" / "balance_pre_plabacom_15m_202504.parquet").exists()


def test_partial_cmg_bar_coverage_is_preserved_as_warning(
    tmp_path: Path,
) -> None:
    keys = [(20240901, 1, minute) for minute in (0, 15, 30, 45)]
    balance, cmg = _write_sources(tmp_path, temporal_keys=keys)

    lines = cmg.read_text(encoding="utf-8-sig").splitlines()
    removed = False
    output_lines: list[str] = []
    for line in lines:
        if (
            not removed
            and line != CMG_HEADER
            and ";PANGUE________066;" in line
        ):
            removed = True
            continue
        output_lines.append(line)

    assert removed
    cmg.write_text(
        "\n".join(output_lines) + "\n",
        encoding="utf-8-sig",
    )

    result = normalize_pre_plabacom_15m(
        _request(
            tmp_path,
            balance,
            cmg,
            periodo="202409",
            validate_only=True,
        )
    )

    assert result.summary["status"] == "ok"
    assert result.summary["critical_errors"] == 0
    assert result.summary["warnings"] == 1
    assert result.summary["cmg_normalized_rows"] == 7
    assert result.summary["cmg_bar_count"] == 2
    assert result.summary["cmg_complete_bars"] == 1
    assert result.summary["cmg_incomplete_bars"] == 1
    assert result.summary["cmg_missing_bar_interval_pairs"] == 1

    coverage = next(
        check
        for check in result.checks
        if check.name == "pre15.cmg.coverage"
    )
    assert coverage.severity == "warning"
    assert coverage.status == "warn"
    assert (
        coverage.details["policy"]
        == "preserve_source_non_rectangular_coverage"
    )

    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["summary"]["warnings"] == 1
    assert (
        manifest["normalized_diagnostics"]["cmg"]["row_count"]
        == manifest["source_diagnostics"]["cmg"]["source_rows"]
    )

def test_zero_intervals_are_preserved_for_advance_clock_evidence(tmp_path: Path) -> None:
    keys = [(20240901, 1, minute) for minute in (0, 15, 30, 45)]
    balance, cmg = _write_sources(
        tmp_path,
        temporal_keys=keys,
        cmg_value=0.0,
        zero_energy=True,
    )

    result = normalize_pre_plabacom_15m(
        _request(tmp_path, balance, cmg, periodo="202409", validate_only=True)
    )

    assert result.summary["interval_count"] == 4
    assert result.summary["zero_cmg_rows"] == 8
    assert result.summary["all_zero_balance_intervals"] == 4
    assert result.summary["all_zero_cmg_intervals"] == 4
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["temporal"]["zero_values_preserved"] is True


@pytest.mark.parametrize("periodo", ["202406", "202505"])
def test_adapter_rejects_periods_from_other_regimes(
    tmp_path: Path,
    periodo: str,
) -> None:
    keys = [(20250401, 1, minute) for minute in (0, 15, 30, 45)]
    balance, cmg = _write_sources(tmp_path, temporal_keys=keys)

    with pytest.raises(HistoricalAdapterError, match="régimen incompatible"):
        normalize_pre_plabacom_15m(
            _request(tmp_path, balance, cmg, periodo=periodo, validate_only=True)
        )

def test_missing_required_source_column_has_clear_error(tmp_path: Path) -> None:
    keys = [(20250401, 1, minute) for minute in (0, 15, 30, 45)]
    balance, cmg = _write_sources(tmp_path, temporal_keys=keys)
    text = balance.read_text(encoding="utf-8-sig")
    balance.write_text(text.replace("MedidaHoraria,", ""), encoding="utf-8-sig")

    with pytest.raises(HistoricalAdapterError, match="MedidaHoraria"):
        normalize_pre_plabacom_15m(
            _request(tmp_path, balance, cmg, validate_only=True)
        )

def test_invalid_legacy_bar_is_rejected(tmp_path: Path) -> None:
    keys = [(20250401, 1, minute) for minute in (0, 15, 30, 45)]
    balance, cmg = _write_sources(tmp_path, temporal_keys=keys)
    text = balance.read_text(encoding="utf-8-sig")
    balance.write_text(
        text.replace("A.BLANCAS_____013", "INVALID_BAR"),
        encoding="utf-8-sig",
    )

    with pytest.raises(HistoricalAdapterError, match=r"pre15\.balance\.bar"):
        normalize_pre_plabacom_15m(
            _request(tmp_path, balance, cmg, validate_only=True)
        )

def test_outputs_are_protected_without_overwrite(tmp_path: Path) -> None:
    keys = [(20250401, 1, minute) for minute in (0, 15, 30, 45)]
    balance, cmg = _write_sources(tmp_path, temporal_keys=keys)
    normalize_pre_plabacom_15m(_request(tmp_path, balance, cmg))

    with pytest.raises(FileExistsError):
        normalize_pre_plabacom_15m(_request(tmp_path, balance, cmg))

    result = normalize_pre_plabacom_15m(
        _request(tmp_path, balance, cmg, overwrite=True)
    )
    assert result.summary["status"] == "ok"

def test_inputs_are_not_modified(tmp_path: Path) -> None:
    keys = [(20250401, 1, minute) for minute in (0, 15, 30, 45)]
    balance, cmg = _write_sources(tmp_path, temporal_keys=keys)
    balance_before = balance.read_bytes()
    cmg_before = cmg.read_bytes()

    normalize_pre_plabacom_15m(
        _request(tmp_path, balance, cmg, validate_only=True, compute_hash=True)
    )

    assert balance.read_bytes() == balance_before
    assert cmg.read_bytes() == cmg_before
    manifest = json.loads(
        (tmp_path / "out" / "normalization_manifest_202504.json").read_text(
            encoding="utf-8"
        )
    )
    assert len(manifest["inputs"]["balance"]["sha256"]) == 64
    assert len(manifest["inputs"]["cmg"]["sha256"]) == 64

def test_production_adapter_contains_no_regime_boundary_literals() -> None:
    module_path = (
        ROOT
        / "src"
        / "diferencias_compra"
        / "historical"
        / "adapters"
        / "pre_plabacom_15m.py"
    )
    text = module_path.read_text(encoding="utf-8")
    for forbidden in ("202406", "202407", "202504", "202505"):
        assert forbidden not in text
