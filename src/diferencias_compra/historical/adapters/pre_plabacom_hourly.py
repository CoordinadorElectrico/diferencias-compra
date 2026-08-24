from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl
import yaml

from diferencias_compra.config import find_project_root
from diferencias_compra.execution.metadata import (
    capture_git_provenance,
    capture_software_provenance,
    sha256_file,
)
from diferencias_compra.execution.models import (
    RegimeStatus,
    ResolvedRegime,
    SourceFamily,
)
from diferencias_compra.historical.adapters.base import (
    AdapterArtifact,
    AdapterCheck,
    HistoricalAdapterError,
    assert_source_unchanged,
    checks_payload,
    file_observation,
    write_json_atomic,
)
from diferencias_compra.historical.catalog import validate_output_separation
from diferencias_compra.historical.contracts import HistoricalContractRegistry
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

PRE_PLABACOM_HOURLY_REGIME_ID = "pre_plabacom_hourly_v1"
PRE_PLABACOM_HOURLY_ADAPTER_ID = "pre_plabacom_hourly_adapter_v1"
PRE_PLABACOM_HOURLY_PIPELINE_ID = "pre_plabacom_hourly_calculation_v1"
PRE_PLABACOM_HOURLY_METHODOLOGY_ID = (
    "diferencias_compra_pre_plabacom_hourly_v1"
)
BALANCE_CONTRACT_ID = "pre_plabacom_hourly_balance_v1"
CMG_CONTRACT_ID = "pre_plabacom_hourly_cmg_v1"
CANONICAL_GRID_CONTRACT_ID = "canonical_hourly_temporal_grid_v1"
CANONICAL_BALANCE_CONTRACT_ID = "canonical_hourly_balance_v1"
CANONICAL_CMG_CONTRACT_ID = "canonical_hourly_cmg_lookup_v1"
NORMALIZATION_MANIFEST_SCHEMA_VERSION = 1
RESOLUTION_MINUTES = 60

_BALANCE_OUTPUT_COLUMNS = (
    "periodo",
    "intervalo_ordinal",
    "resolution_minutes",
    "energia_intervalo_kwh",
    "cmg_retiro_clp_kwh",
    "valor_intervalo_clp",
    "valor_recalculado_access_clp",
    "valor_delta_access_clp",
    "tipo_registro",
    "nombre_barra_fuente",
    "nombre_barra_balance",
    "tension_balance",
    "pnudo",
    "nro_med",
    "clave",
    "nro_lt",
    "clave_lt",
    "propietario",
    "descripcion",
    "medida_horaria_2_raw",
    "zona",
    "source_dimensions",
    "archivo_origen",
    "tabla_origen",
    "source_part",
    "fila_origen",
)

_CMG_OUTPUT_COLUMNS = (
    "periodo",
    "intervalo_ordinal",
    "resolution_minutes",
    "cmg_clp_kwh",
    "nombre_barra_cmg",
    "id_fechakey",
    "calendario_dia",
    "hora_civil",
    "lookup_dimensions",
    "archivo_origen",
    "tabla_origen",
    "fila_origen",
)

_GRID_OUTPUT_COLUMNS = (
    "periodo",
    "intervalo_ordinal",
    "duration_minutes",
    "civil_day_key",
    "civil_hour",
    "civil_timestamp_key",
)


@dataclass(frozen=True, slots=True)
class PrePlabacomHourlyRequest:
    resolved_regime: ResolvedRegime
    balance_paths: tuple[Path, ...]
    cmg_path: Path
    temporal_observation_path: Path
    output_dir: Path
    root: Path | None = None
    overwrite: bool = False
    compute_hash: bool = False
    validate_only: bool = False
    threads: int = 2


@dataclass(frozen=True, slots=True)
class PrePlabacomHourlyResult:
    periodo: str
    output_dir: Path
    manifest_path: Path
    artifacts: tuple[AdapterArtifact, ...]
    summary: dict[str, Any]
    checks: tuple[AdapterCheck, ...]


def _relative_or_absolute(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _norm_path(path: Path | str) -> str:
    return os.path.normcase(str(Path(path).expanduser().resolve()))


def _resource_script() -> Path:
    path = Path(__file__).resolve().parent / "resources" / (
        "export_pre_plabacom_hourly.ps1"
    )
    if not path.is_file():
        raise HistoricalAdapterError(
            "No se encontró el exportador Access empaquetado: " f"{path}"
        )
    return path


def _prepare_output_paths(
    request: PrePlabacomHourlyRequest,
) -> tuple[Path, Path, Path, Path]:
    output_dir = request.output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    periodo = request.resolved_regime.periodo
    grid = output_dir / f"hourly_temporal_grid_{periodo}.parquet"
    balance = output_dir / f"balance_pre_plabacom_hourly_{periodo}.parquet"
    cmg = output_dir / f"cmg_pre_plabacom_hourly_{periodo}.parquet"
    manifest = output_dir / f"normalization_manifest_{periodo}.json"

    protected = (manifest,) if request.validate_only else (grid, balance, cmg, manifest)
    existing = [path for path in protected if path.exists()]
    if existing and not request.overwrite:
        rendered = ", ".join(str(path) for path in existing)
        raise FileExistsError(
            "Ya existen artefactos horarios. Use --overwrite tras revisión: "
            + rendered
        )

    if request.overwrite:
        for path in existing:
            path.unlink()

    return grid, balance, cmg, manifest


def _cleanup_stale_temporary_directories(output_dir: Path, periodo: str) -> int:
    removed = 0
    for path in output_dir.glob(f".pre_hourly_{periodo}_*"):
        if not path.is_dir():
            continue
        shutil.rmtree(path)
        removed += 1
    return removed


def _validate_request(request: PrePlabacomHourlyRequest, root: Path) -> None:
    resolved = request.resolved_regime
    if resolved.regime_id != PRE_PLABACOM_HOURLY_REGIME_ID:
        raise HistoricalAdapterError(
            "El adapter horario recibió un régimen incompatible: "
            f"{resolved.regime_id!r}."
        )
    if resolved.source_family is not SourceFamily.PRE_PLABACOM:
        raise HistoricalAdapterError(
            "La familia de fuente resuelta no es PRE-PLABACOM."
        )
    if resolved.resolution_minutes != RESOLUTION_MINUTES:
        raise HistoricalAdapterError(
            "El régimen resuelto no tiene resolución auténtica de 60 minutos."
        )
    if resolved.status is not RegimeStatus.SUPPORTED:
        raise HistoricalAdapterError(
            "El régimen PRE-PLABACOM horario debe estar habilitado como supported."
        )
    if request.threads < 1 or request.threads > 8:
        raise HistoricalAdapterError("threads debe estar entre 1 y 8.")
    if len(request.balance_paths) != 2:
        raise HistoricalAdapterError(
            "La evidencia PRE-PLABACOM horaria exige exactamente dos Access "
            "de balance."
        )

    inputs = (
        *request.balance_paths,
        request.cmg_path,
        request.temporal_observation_path,
    )
    for path in inputs:
        if not path.expanduser().resolve().is_file():
            raise HistoricalAdapterError(f"No existe input requerido: {path}")

    output_dir = request.output_dir.expanduser().resolve()
    source_paths = [path.expanduser().resolve() for path in inputs]
    validate_output_separation(source_paths, output_dir)


def _load_methodology(root: Path) -> dict[str, Any]:
    path = (
        root
        / "config"
        / "historical"
        / "methodologies"
        / "pre_plabacom_hourly_v1.yml"
    )
    if not path.is_file():
        raise HistoricalAdapterError(f"No existe metodología horaria: {path}")

    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise HistoricalAdapterError(f"Metodología horaria inválida: {path}")

    expected = {
        "regime_id": PRE_PLABACOM_HOURLY_REGIME_ID,
        "adapter_id": PRE_PLABACOM_HOURLY_ADAPTER_ID,
        "pipeline_id": PRE_PLABACOM_HOURLY_PIPELINE_ID,
        "methodology_id": PRE_PLABACOM_HOURLY_METHODOLOGY_ID,
        "resolution_minutes": RESOLUTION_MINUTES,
    }
    mismatches = {
        key: {"observed": payload.get(key), "expected": value}
        for key, value in expected.items()
        if payload.get(key) != value
    }
    if mismatches:
        raise HistoricalAdapterError(
            "Identidad metodológica horaria inválida: " + repr(mismatches)
        )

    policies = payload.get("policies")
    if not isinstance(policies, dict):
        raise HistoricalAdapterError(
            "La metodología horaria debe declarar un bloque policies."
        )
    required_policies = {
        "temporal_identity": "periodo_plus_hora_mensual",
        "balance_bar_identity": "nombre_barra_suffix_voltage",
        "pnudo_policy": "optional_evidence_not_key",
        "valuation_policy": "access_round_source_preserved_v1",
        "cmg_lookup_dimension": "nombre_barra",
        "resampling_policy": "forbidden",
        "source_access_mode": "read_only",
        "balance_row_policy": "regulated_only",
        "clock_forward_policy": "preserve_zero_placeholder",
    }
    invalid_policies = {
        key: {"observed": policies.get(key), "expected": value}
        for key, value in required_policies.items()
        if policies.get(key) != value
    }
    if invalid_policies:
        raise HistoricalAdapterError(
            "Políticas horarias inválidas: " + repr(invalid_policies)
        )

    contract_policy = payload.get("contract_policy")
    if not isinstance(contract_policy, dict):
        raise HistoricalAdapterError(
            "La metodología horaria debe declarar contract_policy."
        )
    required_contract_policy = {
        "policy_id": "source_resolved_contract_group_v1",
        "supplier_source_column": "suministrador_actual2",
        "group_source_column": "grupbalance",
        "cge_zone_source_column": "zona_cge",
        "reconversion_source_column": "reconversion",
        "modern_regimes_inherit_cge_zone": False,
    }
    invalid_contract_policy = {
        key: {"observed": contract_policy.get(key), "expected": value}
        for key, value in required_contract_policy.items()
        if contract_policy.get(key) != value
    }
    if invalid_contract_policy:
        raise HistoricalAdapterError(
            "Política contractual horaria inválida: "
            + repr(invalid_contract_policy)
        )

    implementation = payload.get("implementation")
    if not isinstance(implementation, dict):
        raise HistoricalAdapterError(
            "La metodología horaria debe declarar implementation."
        )
    required_implementation = {
        "revision": 2,
        "access_export_engine": "compiled_csharp_stream_v2",
        "validate_only_scope": "metadata_and_frozen_evidence",
        "normalize_scope": "full_row_level",
        "output_hash_policy": "always",
        "input_hash_policy": (
            "frozen_observation_default_strict_rehash_optional"
        ),
        "progress_every_rows": 250000,
        "stale_temporary_cleanup": True,
    }
    invalid_implementation = {
        key: {"observed": implementation.get(key), "expected": value}
        for key, value in required_implementation.items()
        if implementation.get(key) != value
    }
    if invalid_implementation:
        raise HistoricalAdapterError(
            "Implementación horaria inválida: "
            + repr(invalid_implementation)
        )

    return {
        "path": _relative_or_absolute(root, path),
        "sha256": sha256_file(path),
        "payload": payload,
    }


def _contracts(root: Path) -> dict[str, Any]:
    registry = HistoricalContractRegistry.from_project(root)
    contracts = {
        contract_id: registry.get(contract_id)
        for contract_id in (
            BALANCE_CONTRACT_ID,
            CMG_CONTRACT_ID,
            CANONICAL_GRID_CONTRACT_ID,
            CANONICAL_BALANCE_CONTRACT_ID,
            CANONICAL_CMG_CONTRACT_ID,
        )
    }

    source_balance = contracts[BALANCE_CONTRACT_ID]
    source_cmg = contracts[CMG_CONTRACT_ID]
    if source_balance.regime_id != PRE_PLABACOM_HOURLY_REGIME_ID:
        raise HistoricalAdapterError(
            "El contrato de balance horario no pertenece al régimen esperado."
        )
    if source_cmg.regime_id != PRE_PLABACOM_HOURLY_REGIME_ID:
        raise HistoricalAdapterError(
            "El contrato CMg horario no pertenece al régimen esperado."
        )

    return {
        contract_id: {
            "contract": contract,
            "evidence": {
                "contract_id": contract.contract_id,
                "role": contract.role,
                "regime_id": contract.regime_id,
                "resolution_minutes": contract.resolution_minutes,
                "required_fields": list(contract.required_field_names),
                "optional_fields": list(contract.optional_field_names),
                "key_roles": {
                    key: list(values) for key, values in contract.key_roles.items()
                },
                "provenance": contract.provenance,
            },
        }
        for contract_id, contract in contracts.items()
    }


def _load_observation(path: Path, periodo: str) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise HistoricalAdapterError(f"Observation JSON inválido: {path}")

    required_identity = {
        "schema_version": 1,
        "artifact_type": "hourly_temporal_observation",
        "status": "PASS",
        "period": periodo,
        "resolution_minutes": RESOLUTION_MINUTES,
    }
    invalid = {
        key: {"observed": payload.get(key), "expected": expected}
        for key, expected in required_identity.items()
        if payload.get(key) != expected
    }
    if invalid:
        raise HistoricalAdapterError(
            "La evidencia temporal no coincide con el request: " + repr(invalid)
        )

    try:
        HourlyClockEvent(str(payload["event_kind"]))
    except (KeyError, ValueError) as exc:
        raise HistoricalAdapterError(
            f"event_kind inválido en evidencia temporal: {path}"
        ) from exc

    for key in ("sources", "balance", "cmg", "temporal", "source_set_sha256"):
        if key not in payload:
            raise HistoricalAdapterError(
                f"La evidencia temporal no contiene {key!r}: {path}"
            )

    if not isinstance(payload["sources"], list) or not payload["sources"]:
        raise HistoricalAdapterError("La evidencia temporal no contiene sources válidos.")
    if not isinstance(payload["temporal"], dict):
        raise HistoricalAdapterError("El bloque temporal de la evidencia es inválido.")
    if not isinstance(payload["balance"], dict):
        raise HistoricalAdapterError("El bloque balance de la evidencia es inválido.")
    if not isinstance(payload["cmg"], dict):
        raise HistoricalAdapterError("El bloque cmg de la evidencia es inválido.")

    digest = str(payload["source_set_sha256"]).strip().casefold()
    if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
        raise HistoricalAdapterError("source_set_sha256 inválido en evidencia temporal.")

    return payload


def _source_records(
    observation: dict[str, Any],
    request: PrePlabacomHourlyRequest,
    contracts: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    source_items = observation["sources"]
    balance_sources = [item for item in source_items if item.get("role") == "balance"]
    cmg_sources = [item for item in source_items if item.get("role") == "cmg"]

    if len(balance_sources) != 2 or len(cmg_sources) != 1:
        raise HistoricalAdapterError(
            "La evidencia debe contener dos fuentes balance y una fuente CMg."
        )

    requested_balance = sorted(_norm_path(path) for path in request.balance_paths)
    observed_balance = sorted(_norm_path(item["path"]) for item in balance_sources)
    if requested_balance != observed_balance:
        raise HistoricalAdapterError(
            "Los Access de balance no coinciden con la evidencia temporal: "
            f"request={requested_balance}, evidence={observed_balance}."
        )
    if _norm_path(request.cmg_path) != _norm_path(cmg_sources[0]["path"]):
        raise HistoricalAdapterError(
            "El Access CMg no coincide con la evidencia temporal."
        )

    for item in balance_sources:
        _validate_observed_source_columns(
            item,
            contracts[BALANCE_CONTRACT_ID]["contract"],
            required_observed_fields=("nombre_barra",),
        )
    _validate_observed_source_columns(
        cmg_sources[0],
        contracts[CMG_CONTRACT_ID]["contract"],
        required_observed_fields=("nombre_barra",),
    )

    return sorted(balance_sources, key=lambda item: _norm_path(item["path"])), cmg_sources[0]


def _validate_observed_source_columns(
    item: dict[str, Any],
    contract: Any,
    *,
    required_observed_fields: tuple[str, ...] = (),
) -> None:
    columns_raw = item.get("columns")
    if not isinstance(columns_raw, list):
        raise HistoricalAdapterError(
            f"Fuente sin metadata de columnas: {item.get('path')}"
        )
    columns = tuple(
        str(column.get("name", ""))
        for column in columns_raw
        if isinstance(column, dict)
    )
    report = contract.validate_columns(columns)
    if not report.ok:
        raise HistoricalAdapterError(
            f"Contrato {contract.contract_id!r} inválido en {item.get('path')}: "
            f"missing={report.missing_required}, ambiguous={report.ambiguous_fields}."
        )
    observed_casefold = {column.casefold() for column in columns}
    missing_observed = [
        field
        for field in required_observed_fields
        if field.casefold() not in observed_casefold
    ]
    if missing_observed:
        raise HistoricalAdapterError(
            "La metodología horaria requiere dimensiones Access observadas "
            f"ausentes en {item.get('path')}: {missing_observed}."
        )
    if not str(item.get("selected_table", "")).strip():
        raise HistoricalAdapterError(
            f"Fuente sin selected_table: {item.get('path')}"
        )


def _source_set_sha256(sources: list[dict[str, Any]]) -> str:
    lines = [
        f"{item['role']}|{item['sha256']}|{item['selected_table']}"
        for item in sorted(
            sources,
            key=lambda value: (
                str(value["role"]),
                _norm_path(value["path"]),
                str(value["selected_table"]),
            ),
        )
    ]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _input_observations(
    sources: list[dict[str, Any]],
    *,
    compute_hash: bool,
    expected_source_set_sha256: str,
) -> dict[str, dict[str, Any]]:
    observations: dict[str, dict[str, Any]] = {}
    hashed_sources: list[dict[str, Any]] = []

    for item in sources:
        path = Path(item["path"]).resolve()
        observation = file_observation(path, compute_hash=compute_hash)
        observation.update(
            {
                "role": item["role"],
                "selected_table": item["selected_table"],
                "evidence_sha256": item.get("sha256"),
                "provider": item.get("provider"),
            }
        )
        observations[_norm_path(path)] = observation

        if compute_hash:
            if observation["sha256"] != item.get("sha256"):
                raise HistoricalAdapterError(
                    "El SHA-256 actual no coincide con la evidencia temporal: "
                    f"{path}."
                )
            hashed_sources.append(
                {
                    "role": item["role"],
                    "path": str(path),
                    "selected_table": item["selected_table"],
                    "sha256": observation["sha256"],
                }
            )

    if compute_hash:
        observed_set = _source_set_sha256(hashed_sources)
        if observed_set != expected_source_set_sha256:
            raise HistoricalAdapterError(
                "El source_set_sha256 actual no coincide con la evidencia: "
                f"actual={observed_set}, expected={expected_source_set_sha256}."
            )

    return observations


def export_access_source(
    *,
    input_path: Path,
    table_name: str,
    role: str,
    output_tsv: Path,
    metadata_json: Path,
) -> dict[str, Any]:
    script = _resource_script()
    executable = shutil.which("powershell") or "powershell"
    command = [
        executable,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-InputPath",
        str(input_path.resolve()),
        "-TableName",
        table_name,
        "-Role",
        role,
        "-OutputTsv",
        str(output_tsv.resolve()),
        "-MetadataJson",
        str(metadata_json.resolve()),
    ]
    label = f"{role}:{input_path.name}:{table_name}"
    started = time.perf_counter()
    print(f"[hourly-access] START {label}", flush=True)

    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    output_lines: list[str] = []
    assert process.stdout is not None
    for raw_line in process.stdout:
        line = raw_line.rstrip()
        if not line:
            continue
        output_lines.append(line)
        print(f"[hourly-access] {label} | {line}", flush=True)

    return_code = process.wait()
    elapsed = time.perf_counter() - started
    if return_code != 0:
        detail = "\n".join(output_lines[-50:])
        raise HistoricalAdapterError(
            "Falló la exportación Access read-only. "
            f"role={role}, input={input_path}, table={table_name}, "
            f"elapsed_seconds={elapsed:.3f}. {detail}"
        )
    if not output_tsv.is_file() or not metadata_json.is_file():
        raise HistoricalAdapterError(
            "El exportador Access no generó TSV y metadata completos."
        )

    payload = json.loads(metadata_json.read_text(encoding="utf-8-sig"))
    if int(payload.get("row_count", -1)) < 1:
        raise HistoricalAdapterError(
            f"La tabla Access exportada no contiene filas: {input_path}::{table_name}"
        )
    payload["python_elapsed_seconds"] = elapsed
    payload.setdefault("export_engine", "compiled_csharp_stream_v2")
    print(
        f"[hourly-access] DONE {label} rows={payload['row_count']} "
        f"elapsed_seconds={elapsed:.3f}",
        flush=True,
    )
    return payload


def _raw_scan(path: Path) -> pl.LazyFrame:
    return pl.scan_csv(
        path,
        separator="\t",
        has_header=True,
        quote_char='"',
        null_values=[""],
        infer_schema=False,
        low_memory=True,
    )


def _clean_text(column: str) -> pl.Expr:
    return pl.col(column).cast(pl.Utf8, strict=False).str.strip_chars()


def _balance_lazy(
    raw_path: Path,
    *,
    periodo: str,
    source_path: Path,
    table_name: str,
    source_part: int,
) -> pl.LazyFrame:
    bar = _clean_text("nombre_barra")
    bar_name = bar.str.extract(r"^(.+?)[_\s]+([0-9]{3})$", 1)
    tension = bar.str.extract(r"^(.+?)[_\s]+([0-9]{3})$", 2)

    return (
        _raw_scan(raw_path)
        .with_columns(
            [
                pl.lit(periodo).alias("periodo"),
                pl.col("Hora_Mensual").cast(pl.Int64, strict=False).alias(
                    "intervalo_ordinal"
                ),
                pl.lit(RESOLUTION_MINUTES).cast(pl.Int32).alias(
                    "resolution_minutes"
                ),
                pl.col("MedidaHoraria").cast(pl.Float64, strict=False).alias(
                    "energia_intervalo_kwh"
                ),
                pl.col("CMG_PESO_KWH").cast(pl.Float64, strict=False).alias(
                    "cmg_retiro_clp_kwh"
                ),
                pl.col("VALORIZADO_PESOS").cast(pl.Float64, strict=False).alias(
                    "valor_intervalo_clp"
                ),
                pl.col("__VALORIZADO_RECALC_ACCESS")
                .cast(pl.Float64, strict=False)
                .alias("valor_recalculado_access_clp"),
                _clean_text("tipo1").str.to_uppercase().alias("tipo_registro"),
                bar.alias("nombre_barra_fuente"),
                bar_name.str.strip_chars().alias("nombre_barra_balance"),
                tension.cast(pl.Int32, strict=False).alias("tension_balance"),
                _clean_text("pnudo").alias("pnudo"),
                _clean_text("nro_med").alias("nro_med"),
                _clean_text("clave").alias("clave"),
                _clean_text("nro_lt").alias("nro_lt"),
                _clean_text("clave_LT").alias("clave_lt"),
                _clean_text("propietario").alias("propietario"),
                _clean_text("descripcion").alias("descripcion"),
                _clean_text("MedidaHoraria2").alias("medida_horaria_2_raw"),
                _clean_text("Zona").alias("zona"),
                pl.lit(str(source_path.resolve())).alias("archivo_origen"),
                pl.lit(table_name).alias("tabla_origen"),
                pl.lit(source_part).cast(pl.Int32).alias("source_part"),
                pl.col("__source_row_number")
                .cast(pl.Int64, strict=False)
                .alias("fila_origen"),
            ]
        )
        .with_columns(
            [
                (
                    pl.col("valor_intervalo_clp")
                    - pl.col("valor_recalculado_access_clp")
                ).alias("valor_delta_access_clp"),
                pl.struct(
                    [
                        pl.col("nombre_barra_fuente").alias("nombre_barra"),
                        pl.col("nombre_barra_balance"),
                        pl.col("tension_balance"),
                        pl.col("pnudo"),
                        pl.col("nro_med"),
                        pl.col("clave"),
                        pl.col("nro_lt"),
                        pl.col("clave_lt"),
                        pl.col("propietario"),
                        pl.col("descripcion"),
                        pl.col("zona"),
                    ]
                ).alias("source_dimensions"),
            ]
        )
        .select(list(_BALANCE_OUTPUT_COLUMNS))
    )


def _cmg_lazy(
    raw_path: Path,
    *,
    periodo: str,
    source_path: Path,
    table_name: str,
) -> pl.LazyFrame:
    return (
        _raw_scan(raw_path)
        .with_columns(
            [
                pl.lit(periodo).alias("periodo"),
                pl.col("Hora_Mensual").cast(pl.Int64, strict=False).alias(
                    "intervalo_ordinal"
                ),
                pl.lit(RESOLUTION_MINUTES).cast(pl.Int32).alias(
                    "resolution_minutes"
                ),
                pl.col("CMG_PESO_KWH").cast(pl.Float64, strict=False).alias(
                    "cmg_clp_kwh"
                ),
                _clean_text("nombre_barra").alias("nombre_barra_cmg"),
                _clean_text("ID_Fechakey").alias("id_fechakey"),
                _clean_text("CalendarioDia").alias("calendario_dia"),
                pl.col("Hora").cast(pl.Int32, strict=False).alias("hora_civil"),
                pl.lit(str(source_path.resolve())).alias("archivo_origen"),
                pl.lit(table_name).alias("tabla_origen"),
                pl.col("__source_row_number")
                .cast(pl.Int64, strict=False)
                .alias("fila_origen"),
            ]
        )
        .with_columns(
            pl.struct(
                [pl.col("nombre_barra_cmg").alias("nombre_barra")]
            ).alias("lookup_dimensions")
        )
        .select(list(_CMG_OUTPUT_COLUMNS))
    )


def _grid_frame(observation: dict[str, Any]) -> pl.DataFrame:
    intervals = observation["temporal"].get("intervals")
    if not isinstance(intervals, list) or not intervals:
        raise HistoricalAdapterError(
            "La evidencia temporal no contiene intervalos observados."
        )

    rows = [
        {
            "periodo": str(observation["period"]),
            "intervalo_ordinal": int(item["interval_ordinal"]),
            "duration_minutes": RESOLUTION_MINUTES,
            "civil_day_key": item.get("civil_day_key"),
            "civil_hour": (
                None if item.get("civil_hour") is None else int(item["civil_hour"])
            ),
            "civil_timestamp_key": item.get("civil_timestamp_key"),
        }
        for item in intervals
    ]
    frame = pl.DataFrame(rows, infer_schema_length=None).sort("intervalo_ordinal")
    if tuple(frame.columns) != _GRID_OUTPUT_COLUMNS:
        frame = frame.select(list(_GRID_OUTPUT_COLUMNS))
    return frame


def _sink_parquet(frame: pl.LazyFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.sink_parquet(
        path,
        compression="zstd",
        statistics=True,
        maintain_order=True,
    )


def _one_row(frame: pl.LazyFrame) -> dict[str, Any]:
    rows = frame.collect().to_dicts()
    if len(rows) != 1:
        raise HistoricalAdapterError(
            f"Se esperaba una fila de diagnóstico y se obtuvieron {len(rows)}."
        )
    return rows[0]


def _zero_placeholder_ordinals(
    *,
    event_kind: HourlyClockEvent,
    balance_path: Path,
    cmg_path: Path,
) -> tuple[int, ...]:
    if event_kind is not HourlyClockEvent.CLOCK_FORWARD:
        return ()

    balance = (
        pl.scan_parquet(balance_path)
        .filter(pl.col("tipo_registro") == "R")
        .group_by("intervalo_ordinal")
        .agg(
            [
                pl.col("energia_intervalo_kwh").abs().max().alias("energy_abs_max"),
                pl.col("cmg_retiro_clp_kwh").abs().max().alias("ret_cmg_abs_max"),
                pl.col("valor_intervalo_clp").abs().max().alias("value_abs_max"),
            ]
        )
    )
    cmg = pl.scan_parquet(cmg_path).group_by("intervalo_ordinal").agg(
        pl.col("cmg_clp_kwh").abs().max().alias("buy_cmg_abs_max")
    )
    tolerance = 1e-12
    rows = (
        balance.join(cmg, on="intervalo_ordinal", how="inner")
        .filter(
            (pl.col("energy_abs_max") <= tolerance)
            & (pl.col("ret_cmg_abs_max") <= tolerance)
            & (pl.col("value_abs_max") <= tolerance)
            & (pl.col("buy_cmg_abs_max") <= tolerance)
        )
        .select("intervalo_ordinal")
        .sort("intervalo_ordinal")
        .collect()
    )
    result = tuple(int(value) for value in rows["intervalo_ordinal"].to_list())
    if not result:
        raise HistoricalAdapterError(
            "El adelanto de reloj no contiene un placeholder económico cero."
        )
    return result


def _temporal_validation(
    *,
    observation: dict[str, Any],
    grid_path: Path,
    balance_path: Path,
    cmg_path: Path,
) -> tuple[dict[str, Any], tuple[int, ...]]:
    event_kind = HourlyClockEvent(str(observation["event_kind"]))
    temporal = observation["temporal"]
    balance_observation = observation["balance"]
    cmg_observation = observation["cmg"]

    grid = pl.read_parquet(grid_path).sort("intervalo_ordinal")
    intervals = tuple(
        HourlyTemporalInterval(
            key=HourlyTemporalKey(
                str(row["periodo"]),
                int(row["intervalo_ordinal"]),
            ),
            duration_minutes=int(row["duration_minutes"]),
            civil_day_key=row.get("civil_day_key"),
            civil_hour=(
                None if row.get("civil_hour") is None else int(row["civil_hour"])
            ),
            civil_timestamp_key=row.get("civil_timestamp_key"),
        )
        for row in grid.to_dicts()
    )

    balance_agg = (
        pl.scan_parquet(balance_path)
        .filter(pl.col("tipo_registro") == "R")
        .group_by("intervalo_ordinal")
        .agg(
            [
                pl.col("energia_intervalo_kwh").sum().alias("energy_sum"),
                pl.col("cmg_retiro_clp_kwh").abs().max().alias("cmg_abs_max"),
                pl.col("valor_intervalo_clp").abs().max().alias("value_abs_max"),
            ]
        )
        .sort("intervalo_ordinal")
        .collect()
    )
    balance_records = tuple(
        CanonicalHourlyBalanceRecord(
            temporal_key=HourlyTemporalKey(
                str(observation["period"]),
                int(row["intervalo_ordinal"]),
            ),
            energia_intervalo_kwh=float(row["energy_sum"]),
            cmg_retiro_clp_kwh=float(row["cmg_abs_max"]),
            valor_intervalo_clp=float(row["value_abs_max"]),
        )
        for row in balance_agg.to_dicts()
    )

    partition_profiles = cmg_observation.get("partition_profiles", [])
    representative = next(
        (
            str(item.get("partition_value"))
            for item in partition_profiles
            if int(item.get("row_count", 0)) == int(temporal["interval_count"])
            and int(item.get("ordinal_min", 0)) == int(temporal["first_ordinal"])
            and int(item.get("ordinal_max", 0)) == int(temporal["last_ordinal"])
        ),
        None,
    )
    if not representative:
        raise HistoricalAdapterError(
            "No existe una partición CMg completa para validar la grilla horaria."
        )

    representative_cmg = (
        pl.scan_parquet(cmg_path)
        .filter(pl.col("nombre_barra_cmg") == representative)
        .select(["intervalo_ordinal", "cmg_clp_kwh"])
        .sort("intervalo_ordinal")
        .collect()
    )
    dimension = HourlySourceDimension(
        name="barra_cmg",
        source_field="nombre_barra",
        value=representative,
    )
    cmg_records = tuple(
        CanonicalHourlyCmgLookupRecord(
            temporal_key=HourlyTemporalKey(
                str(observation["period"]),
                int(row["intervalo_ordinal"]),
            ),
            cmg_clp_kwh=float(row["cmg_clp_kwh"]),
            lookup_dimensions=(dimension,),
        )
        for row in representative_cmg.to_dicts()
    )

    placeholders = _zero_placeholder_ordinals(
        event_kind=event_kind,
        balance_path=balance_path,
        cmg_path=cmg_path,
    )
    expected_energy = float(balance_observation["regulated_energy_sum_kwh"])
    evidence = HourlyTemporalEvidence(
        evidence_id=(
            f"phase11-{observation['period']}-{observation['event_kind']}"
        ),
        periodo=str(observation["period"]),
        source_sha256=str(observation["source_set_sha256"]),
        event_kind=event_kind,
        expected_interval_count=int(temporal["interval_count"]),
        expected_first_ordinal=int(temporal["first_ordinal"]),
        expected_last_ordinal=int(temporal["last_ordinal"]),
        expected_repeated_civil_key_count=int(
            temporal.get("repeated_civil_key_count", 0)
        ),
        expected_hour_25_count=int(temporal.get("hour_25_count", 0)),
        expected_omitted_civil_keys=(
            ()
            if event_kind is HourlyClockEvent.CLOCK_FORWARD
            else tuple(str(value) for value in temporal.get("omitted_civil_keys", []))
        ),
        expected_zero_placeholder_ordinals=placeholders,
        expected_energy_sum_kwh=expected_energy,
        energy_abs_tolerance_kwh=max(0.01, abs(expected_energy) * 1e-14),
    )
    report = HourlyTemporalGridPolicy().validate(
        intervals,
        evidence=evidence,
        balance_records=balance_records,
        cmg_records=cmg_records,
        allowed_lookup_source_fields=frozenset(
            str(value)
            for value in cmg_observation.get(
                "lookup_dimension_source_fields", ["nombre_barra"]
            )
        ),
    )
    return HourlyTemporalGridPolicy.report_payload(report), placeholders


def _validate_only_diagnostics_from_observation(
    observation: dict[str, Any],
) -> tuple[dict[str, Any], list[AdapterCheck]]:
    temporal = observation["temporal"]
    balance = observation["balance"]
    cmg = observation["cmg"]
    interval_count = int(temporal["interval_count"])
    first_ordinal = int(temporal["first_ordinal"])
    last_ordinal = int(temporal["last_ordinal"])
    profiles = list(cmg.get("partition_profiles", []))
    cmg_rows = sum(int(item.get("row_count", 0)) for item in profiles)
    complete = sum(
        int(item.get("row_count", 0)) == interval_count
        and int(item.get("ordinal_min", 0)) == first_ordinal
        and int(item.get("ordinal_max", 0)) == last_ordinal
        for item in profiles
    )
    incomplete = len(profiles) - complete

    placeholders: list[int] = []
    if str(observation["event_kind"]) == HourlyClockEvent.CLOCK_FORWARD.value:
        for item in balance.get("energy_by_ordinal", []):
            energy = float(item.get("regulated_energy_kwh", 0.0))
            value = float(item.get("regulated_value_clp", 0.0))
            if abs(energy) <= 1e-12 and abs(value) <= 1e-12:
                placeholders.append(int(item["interval_ordinal"]))

    checks = [
        AdapterCheck(
            name="hourly.preflight.frozen_temporal_evidence",
            severity="critical",
            status="ok",
            message=(
                "La evidencia temporal congelada, los contratos de schema y las "
                "rutas Access son coherentes con el régimen horario."
            ),
            details={
                "source_set_sha256": observation["source_set_sha256"],
                "event_kind": observation["event_kind"],
                "interval_count": interval_count,
            },
        ),
        AdapterCheck(
            name="hourly.preflight.row_level_validation",
            severity="info",
            status="ok",
            message=(
                "validate-only no exporta millones de filas; la validación fila a "
                "fila se ejecuta una sola vez durante normalize."
            ),
            details={"scope": "metadata_and_frozen_evidence"},
        ),
    ]
    return (
        {
            "grid": {
                "rows": interval_count,
                "unique_ordinals": interval_count,
                "min_ordinal": first_ordinal,
                "max_ordinal": last_ordinal,
            },
            "balance": {
                "rows": int(balance["regulated_rows"]),
                "regulated_rows": int(balance["regulated_rows"]),
                "energy_sum_kwh": float(balance["regulated_energy_sum_kwh"]),
                "value_sum_clp": float(balance["regulated_value_sum_clp"]),
                "validation_scope": "frozen_temporal_evidence",
            },
            "valuation": {
                "mismatches": None,
                "validation_scope": "deferred_to_normalize",
            },
            "cmg": {
                "rows": cmg_rows,
                "partitions": int(cmg.get("partition_count", len(profiles))),
                "complete_partitions": complete,
                "incomplete_partitions": incomplete,
                "duplicate_keys": int(cmg.get("duplicate_lookup_key_count", 0)),
                "validation_scope": "frozen_temporal_evidence",
            },
            "temporal_report": {
                "status": "PASS",
                "event_kind": observation["event_kind"],
                "interval_count": interval_count,
                "input_record_count": interval_count,
                "output_record_count": interval_count,
                "validation_scope": "frozen_temporal_evidence",
            },
            "zero_placeholder_ordinals": placeholders,
        },
        checks,
    )


def _diagnostics(
    *,
    observation: dict[str, Any],
    grid_path: Path,
    balance_path: Path,
    cmg_path: Path,
    export_metadata: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[AdapterCheck]]:
    checks: list[AdapterCheck] = []
    interval_count = int(observation["temporal"]["interval_count"])
    first_ordinal = int(observation["temporal"]["first_ordinal"])
    last_ordinal = int(observation["temporal"]["last_ordinal"])

    grid = pl.scan_parquet(grid_path)
    balance = pl.scan_parquet(balance_path)
    cmg = pl.scan_parquet(cmg_path)

    grid_summary = _one_row(
        grid.select(
            [
                pl.len().alias("rows"),
                pl.col("intervalo_ordinal").n_unique().alias("unique_ordinals"),
                pl.col("intervalo_ordinal").min().alias("min_ordinal"),
                pl.col("intervalo_ordinal").max().alias("max_ordinal"),
            ]
        )
    )
    if grid_summary != {
        "rows": interval_count,
        "unique_ordinals": interval_count,
        "min_ordinal": first_ordinal,
        "max_ordinal": last_ordinal,
    }:
        raise HistoricalAdapterError(
            "La grilla normalizada no coincide con la evidencia: "
            + repr(grid_summary)
        )
    checks.append(
        AdapterCheck(
            name="hourly.grid.coverage",
            severity="critical",
            status="ok",
            message="Grilla horaria única, ordenada y contigua.",
            details=grid_summary,
        )
    )

    balance_summary = _one_row(
        balance.select(
            [
                pl.len().alias("rows"),
                (pl.col("tipo_registro") == "R").sum().alias("regulated_rows"),
                pl.col("intervalo_ordinal").n_unique().alias("unique_ordinals"),
                pl.col("intervalo_ordinal").is_null().sum().alias("null_ordinals"),
                pl.col("energia_intervalo_kwh").is_null().sum().alias(
                    "null_energy"
                ),
                pl.col("cmg_retiro_clp_kwh").is_null().sum().alias("null_cmg"),
                pl.col("valor_intervalo_clp").is_null().sum().alias("null_value"),
                pl.col("nombre_barra_balance").is_null().sum().alias(
                    "bar_parse_failures"
                ),
                pl.col("tension_balance").is_null().sum().alias(
                    "tension_parse_failures"
                ),
                (pl.col("pnudo").is_not_null() & (pl.col("pnudo") != ""))
                .sum()
                .alias("pnudo_informed_rows"),
                pl.col("energia_intervalo_kwh").sum().alias("energy_sum_kwh"),
                pl.col("valor_intervalo_clp").sum().alias("value_sum_clp"),
            ]
        )
    )
    if any(
        int(balance_summary[key]) > 0
        for key in (
            "null_ordinals",
            "null_energy",
            "null_cmg",
            "null_value",
            "bar_parse_failures",
            "tension_parse_failures",
        )
    ):
        raise HistoricalAdapterError(
            "El balance horario normalizado contiene nulos o barras inválidas: "
            + repr(balance_summary)
        )

    exported_balance_rows = sum(
        int(item["row_count"]) for item in export_metadata if item["role"] == "balance"
    )
    if int(balance_summary["rows"]) != exported_balance_rows:
        raise HistoricalAdapterError(
            "La normalización no preservó todas las filas reguladas de balance: "
            f"normalized={balance_summary['rows']}, exported={exported_balance_rows}."
        )
    if int(balance_summary["regulated_rows"]) != int(balance_summary["rows"]):
        raise HistoricalAdapterError(
            "El exportador horario incorporó registros no regulados al balance "
            "canónico."
        )

    expected_regulated_rows = int(observation["balance"]["regulated_rows"])
    if int(balance_summary["rows"]) != expected_regulated_rows:
        raise HistoricalAdapterError(
            "La cantidad de retiros regulados no coincide con la evidencia: "
            f"normalized={balance_summary['rows']}, "
            f"evidence={expected_regulated_rows}."
        )

    expected_energy = float(observation["balance"]["regulated_energy_sum_kwh"])
    energy_delta = abs(float(balance_summary["energy_sum_kwh"]) - expected_energy)
    energy_tolerance = max(0.01, abs(expected_energy) * 1e-14)
    if energy_delta > energy_tolerance:
        raise HistoricalAdapterError(
            "La energía regulada no coincide con la evidencia Access: "
            f"delta={energy_delta}, tolerance={energy_tolerance}."
        )

    expected_value = float(observation["balance"]["regulated_value_sum_clp"])
    value_delta = abs(float(balance_summary["value_sum_clp"]) - expected_value)
    value_tolerance = max(0.01, abs(expected_value) * 1e-14)
    if value_delta > value_tolerance:
        raise HistoricalAdapterError(
            "La valorización regulada no coincide con la evidencia Access: "
            f"delta={value_delta}, tolerance={value_tolerance}."
        )

    checks.append(
        AdapterCheck(
            name="hourly.balance.pnudo_evidence",
            severity="info",
            status="ok",
            message=(
                "pnudo se preserva como evidencia opcional y no participa en "
                "la llave barra/tensión."
            ),
            details={
                "informed_rows": int(balance_summary["pnudo_informed_rows"]),
                "total_rows": int(balance_summary["rows"]),
                "key_source": "nombre_barra_suffix_voltage",
            },
        )
    )
    checks.append(
        AdapterCheck(
            name="hourly.balance.schema_and_rows",
            severity="critical",
            status="ok",
            message="Balance horario preservado sin remuestreo ni pérdida de filas.",
            details=balance_summary,
        )
    )

    valuation = _one_row(
        balance.filter(pl.col("tipo_registro") == "R").select(
            [
                pl.len().alias("regulated_rows"),
                pl.col("valor_recalculado_access_clp")
                .is_null()
                .sum()
                .alias("null_recalculated"),
                (pl.col("valor_delta_access_clp").abs() > 1e-9)
                .sum()
                .alias("mismatches"),
                pl.col("valor_delta_access_clp").abs().max().alias("max_abs_delta"),
            ]
        )
    )
    if int(valuation["null_recalculated"]) or int(valuation["mismatches"]):
        raise HistoricalAdapterError(
            "La regla Access ROUND no concilia con VALORIZADO_PESOS: "
            + repr(valuation)
        )
    checks.append(
        AdapterCheck(
            name="hourly.balance.access_round",
            severity="critical",
            status="ok",
            message=(
                "VALORIZADO_PESOS concilia con ROUND(MedidaHoraria * "
                "CMG_PESO_KWH, 0) evaluado por Access."
            ),
            details=valuation,
        )
    )

    cmg_summary = _one_row(
        cmg.select(
            [
                pl.len().alias("rows"),
                pl.col("nombre_barra_cmg").n_unique().alias("partitions"),
                pl.col("intervalo_ordinal").n_unique().alias("unique_ordinals"),
                pl.col("intervalo_ordinal").is_null().sum().alias("null_ordinals"),
                pl.col("cmg_clp_kwh").is_null().sum().alias("null_cmg"),
                pl.col("nombre_barra_cmg").is_null().sum().alias("null_bar"),
            ]
        )
    )
    if any(int(cmg_summary[key]) > 0 for key in ("null_ordinals", "null_cmg", "null_bar")):
        raise HistoricalAdapterError(
            "El lookup CMg horario contiene campos requeridos nulos: "
            + repr(cmg_summary)
        )

    exported_cmg_rows = sum(
        int(item["row_count"]) for item in export_metadata if item["role"] == "cmg"
    )
    if int(cmg_summary["rows"]) != exported_cmg_rows:
        raise HistoricalAdapterError(
            "La normalización no preservó todas las filas CMg: "
            f"normalized={cmg_summary['rows']}, exported={exported_cmg_rows}."
        )

    expected_cmg_rows = sum(
        int(item.get("row_count", 0))
        for item in observation["cmg"].get("partition_profiles", [])
    )
    if expected_cmg_rows and int(cmg_summary["rows"]) != expected_cmg_rows:
        raise HistoricalAdapterError(
            "La cantidad de filas CMg no coincide con la evidencia temporal: "
            f"normalized={cmg_summary['rows']}, evidence={expected_cmg_rows}."
        )

    duplicate_keys = _one_row(
        cmg.group_by(["nombre_barra_cmg", "intervalo_ordinal"])
        .len()
        .filter(pl.col("len") > 1)
        .select(pl.len().alias("duplicates"))
    )
    if int(duplicate_keys["duplicates"]):
        raise HistoricalAdapterError(
            "El lookup CMg contiene llaves duplicadas: " + repr(duplicate_keys)
        )

    partition_profiles = (
        cmg.group_by("nombre_barra_cmg")
        .agg(
            [
                pl.len().alias("rows"),
                pl.col("intervalo_ordinal").n_unique().alias("unique_ordinals"),
                pl.col("intervalo_ordinal").min().alias("min_ordinal"),
                pl.col("intervalo_ordinal").max().alias("max_ordinal"),
            ]
        )
        .collect()
    )
    complete = partition_profiles.filter(
        (pl.col("unique_ordinals") == interval_count)
        & (pl.col("min_ordinal") == first_ordinal)
        & (pl.col("max_ordinal") == last_ordinal)
    ).height
    incomplete = partition_profiles.height - complete
    checks.append(
        AdapterCheck(
            name="hourly.cmg.lookup",
            severity="warning" if incomplete else "critical",
            status="warn" if incomplete else "ok",
            message=(
                "Lookup CMg preservado; particiones incompletas se mantienen "
                "como evidencia y serán acotadas por required-CMg."
                if incomplete
                else "Lookup CMg sin duplicados y con cobertura completa por barra."
            ),
            details={
                **cmg_summary,
                "duplicate_keys": int(duplicate_keys["duplicates"]),
                "complete_partitions": complete,
                "incomplete_partitions": incomplete,
            },
        )
    )

    temporal_report, placeholders = _temporal_validation(
        observation=observation,
        grid_path=grid_path,
        balance_path=balance_path,
        cmg_path=cmg_path,
    )
    checks.append(
        AdapterCheck(
            name="hourly.temporal.policy",
            severity="critical",
            status="ok",
            message="HourlyTemporalGridPolicy validó la grilla observada.",
            details={
                "event_kind": temporal_report["event_kind"],
                "interval_count": temporal_report["interval_count"],
                "zero_placeholder_ordinals": list(placeholders),
            },
        )
    )

    return (
        {
            "grid": grid_summary,
            "balance": balance_summary,
            "valuation": valuation,
            "cmg": {
                **cmg_summary,
                "duplicate_keys": int(duplicate_keys["duplicates"]),
                "complete_partitions": complete,
                "incomplete_partitions": incomplete,
            },
            "temporal_report": temporal_report,
            "zero_placeholder_ordinals": list(placeholders),
        },
        checks,
    )


def _artifact(
    role: str,
    path: Path,
    *,
    row_count: int,
) -> AdapterArtifact:
    return AdapterArtifact(
        role=role,
        path=path,
        row_count=row_count,
        sha256=sha256_file(path),
    )


def normalize_pre_plabacom_hourly(
    request: PrePlabacomHourlyRequest,
) -> PrePlabacomHourlyResult:
    root = find_project_root(request.root)
    _validate_request(request, root)
    grid_output, balance_output, cmg_output, manifest_path = _prepare_output_paths(
        request
    )
    periodo = request.resolved_regime.periodo
    output_dir = request.output_dir.expanduser().resolve()
    started_at = datetime.now(UTC).isoformat(timespec="microseconds")
    started_perf = time.perf_counter()
    stage_timings: dict[str, float] = {}
    checks: list[AdapterCheck] = []
    artifacts: tuple[AdapterArtifact, ...] = ()
    summary: dict[str, Any] = {
        "status": "fail",
        "mode": "validate_only" if request.validate_only else "normalize",
        "periodo": periodo,
        "critical_errors": 1,
        "warnings": 0,
    }
    manifest: dict[str, Any] = {
        "schema_version": NORMALIZATION_MANIFEST_SCHEMA_VERSION,
        "adapter_id": PRE_PLABACOM_HOURLY_ADAPTER_ID,
        "pipeline_id": PRE_PLABACOM_HOURLY_PIPELINE_ID,
        "methodology_id": PRE_PLABACOM_HOURLY_METHODOLOGY_ID,
        "periodo": periodo,
        "started_at_utc": started_at,
    }

    source_before: dict[str, dict[str, Any]] = {}
    temporal_observation_before: dict[str, Any] | None = None
    try:
        stage_started = time.perf_counter()
        methodology = _load_methodology(root)
        contracts = _contracts(root)
        temporal_observation_path = (
            request.temporal_observation_path.expanduser().resolve()
        )
        temporal_observation_before = file_observation(
            temporal_observation_path,
            compute_hash=True,
        )
        observation = _load_observation(temporal_observation_path, periodo)
        balance_sources, cmg_source = _source_records(
            observation,
            request,
            contracts,
        )
        all_sources = [*balance_sources, cmg_source]
        source_before = _input_observations(
            all_sources,
            compute_hash=request.compute_hash,
            expected_source_set_sha256=str(observation["source_set_sha256"]),
        )
        stage_timings["preflight_and_input_hashes"] = (
            time.perf_counter() - stage_started
        )

        stale_removed = 0
        if request.overwrite:
            stale_removed = _cleanup_stale_temporary_directories(
                output_dir,
                periodo,
            )

        export_metadata: list[dict[str, Any]] = []
        if request.validate_only:
            validate_only_started = time.perf_counter()
            diagnostics, checks = _validate_only_diagnostics_from_observation(
                observation
            )
            stage_timings["validate_only_preflight"] = (
                time.perf_counter() - validate_only_started
            )
        else:
            with tempfile.TemporaryDirectory(
                prefix=f".pre_hourly_{periodo}_",
                dir=output_dir,
            ) as temporary_raw:
                temporary = Path(temporary_raw)
                export_jobs: list[dict[str, Any]] = []
                for index, source in enumerate(balance_sources, start=1):
                    export_jobs.append(
                        {
                            "key": f"balance_{index}",
                            "index": index,
                            "source": source,
                            "role": "balance",
                            "tsv": temporary / f"balance_part_{index}.tsv",
                            "metadata": temporary / f"balance_part_{index}.json",
                        }
                    )
                export_jobs.append(
                    {
                        "key": "cmg",
                        "index": 0,
                        "source": cmg_source,
                        "role": "cmg",
                        "tsv": temporary / "cmg.tsv",
                        "metadata": temporary / "cmg.json",
                    }
                )

                export_results: dict[str, dict[str, Any]] = {}
                export_started = time.perf_counter()
                print(
                    "[hourly-adapter] Exportando Access con "
                    f"compiled_csharp_stream_v2; jobs={len(export_jobs)}, "
                    f"threads={min(request.threads, len(export_jobs))}",
                    flush=True,
                )
                with ThreadPoolExecutor(
                    max_workers=min(request.threads, len(export_jobs))
                ) as executor:
                    future_to_job = {
                        executor.submit(
                            export_access_source,
                            input_path=Path(job["source"]["path"]),
                            table_name=str(job["source"]["selected_table"]),
                            role=str(job["role"]),
                            output_tsv=Path(job["tsv"]),
                            metadata_json=Path(job["metadata"]),
                        ): job
                        for job in export_jobs
                    }
                    for future in as_completed(future_to_job):
                        job = future_to_job[future]
                        export_results[str(job["key"])] = future.result()
                stage_timings["access_export"] = time.perf_counter() - export_started

                export_metadata = [
                    export_results[str(job["key"])]
                    for job in sorted(
                        export_jobs,
                        key=lambda item: (str(item["role"]), int(item["index"])),
                    )
                ]
                balance_lazies = [
                    _balance_lazy(
                        Path(job["tsv"]),
                        periodo=periodo,
                        source_path=Path(job["source"]["path"]),
                        table_name=str(job["source"]["selected_table"]),
                        source_part=int(job["index"]),
                    )
                    for job in export_jobs
                    if job["role"] == "balance"
                ]
                cmg_job = next(job for job in export_jobs if job["role"] == "cmg")
                cmg_raw = Path(cmg_job["tsv"])

                temp_grid = temporary / "hourly_temporal_grid.parquet"
                temp_balance = temporary / "balance_pre_plabacom_hourly.parquet"
                temp_cmg = temporary / "cmg_pre_plabacom_hourly.parquet"

                parquet_started = time.perf_counter()
                print("[hourly-adapter] Construyendo Parquet canónicos...", flush=True)
                _grid_frame(observation).write_parquet(
                    temp_grid,
                    compression="zstd",
                    statistics=True,
                )
                _sink_parquet(
                    pl.concat(balance_lazies, how="vertical_relaxed"),
                    temp_balance,
                )
                _sink_parquet(
                    _cmg_lazy(
                        cmg_raw,
                        periodo=periodo,
                        source_path=Path(cmg_source["path"]),
                        table_name=str(cmg_source["selected_table"]),
                    ),
                    temp_cmg,
                )
                stage_timings["parquet_materialization"] = (
                    time.perf_counter() - parquet_started
                )

                diagnostics_started = time.perf_counter()
                print("[hourly-adapter] Ejecutando diagnósticos...", flush=True)
                diagnostics, checks = _diagnostics(
                    observation=observation,
                    grid_path=temp_grid,
                    balance_path=temp_balance,
                    cmg_path=temp_cmg,
                    export_metadata=export_metadata,
                )
                stage_timings["diagnostics"] = time.perf_counter() - diagnostics_started

                publish_started = time.perf_counter()
                if not request.validate_only:
                    shutil.move(temp_grid, grid_output)
                    shutil.move(temp_balance, balance_output)
                    shutil.move(temp_cmg, cmg_output)

                    artifacts = (
                        _artifact(
                            "hourly_temporal_grid",
                            grid_output,
                            row_count=int(diagnostics["grid"]["rows"]),
                        ),
                        _artifact(
                            "hourly_balance",
                            balance_output,
                            row_count=int(diagnostics["balance"]["rows"]),
                        ),
                        _artifact(
                            "hourly_cmg_lookup",
                            cmg_output,
                            row_count=int(diagnostics["cmg"]["rows"]),
                        ),
                    )
                stage_timings["publish_and_output_hashes"] = (
                    time.perf_counter() - publish_started
                )

        for item in all_sources:
            path = Path(item["path"]).resolve()
            assert_source_unchanged(path, source_before[_norm_path(path)])
        assert temporal_observation_before is not None
        assert_source_unchanged(
            temporal_observation_path,
            temporal_observation_before,
        )

        warning_count = sum(check.status == "warn" for check in checks)
        summary = {
            "status": "ok",
            "mode": "validate_only" if request.validate_only else "normalize",
            "periodo": periodo,
            "critical_errors": 0,
            "warnings": warning_count,
            "interval_count": int(diagnostics["grid"]["rows"]),
            "balance_normalized_rows": int(diagnostics["balance"]["rows"]),
            "regulated_balance_rows": int(
                diagnostics["balance"]["regulated_rows"]
            ),
            "cmg_normalized_rows": int(diagnostics["cmg"]["rows"]),
            "cmg_partition_count": int(diagnostics["cmg"]["partitions"]),
            "cmg_complete_partitions": int(
                diagnostics["cmg"]["complete_partitions"]
            ),
            "cmg_incomplete_partitions": int(
                diagnostics["cmg"]["incomplete_partitions"]
            ),
            "event_kind": str(observation["event_kind"]),
            "hour_25_count": int(observation["temporal"].get("hour_25_count", 0)),
            "zero_placeholder_ordinals": diagnostics[
                "zero_placeholder_ordinals"
            ],
            "valuation_mismatches": diagnostics["valuation"]["mismatches"],
            "validation_scope": (
                "metadata_and_frozen_evidence"
                if request.validate_only
                else "full_row_level"
            ),
            "export_engine": (
                "none_validate_only"
                if request.validate_only
                else "compiled_csharp_stream_v2"
            ),
            "input_hash_mode": (
                "strict_rehash" if request.compute_hash else "frozen_observation"
            ),
            "output_hashes": not request.validate_only,
            "stale_temporary_directories_removed": stale_removed,
            "stage_timings_seconds": {
                key: round(value, 6) for key, value in stage_timings.items()
            },
            "elapsed_seconds": round(time.perf_counter() - started_perf, 6),
        }
        manifest.update(
            {
                "status": "ok",
                "finished_at_utc": datetime.now(UTC).isoformat(
                    timespec="microseconds"
                ),
                "summary": summary,
                "selection": {
                    "periodo": periodo,
                    "regime_id": request.resolved_regime.regime_id,
                    "source_family": request.resolved_regime.source_family.value,
                    "resolution_minutes": request.resolved_regime.resolution_minutes,
                    "regime_status": request.resolved_regime.status.value,
                },
                "methodology": methodology,
                "contracts": {
                    key: value["evidence"] for key, value in contracts.items()
                },
                "temporal_observation": {
                    **temporal_observation_before,
                    "source_set_sha256": observation["source_set_sha256"],
                    "event_kind": observation["event_kind"],
                },
                "inputs": list(source_before.values()),
                "export_metadata": export_metadata,
                "diagnostics": diagnostics,
                "checks": checks_payload(checks),
                "artifacts": [
                    {
                        **asdict(artifact),
                        "path": str(artifact.path),
                    }
                    for artifact in artifacts
                ],
                "provenance": {
                    "software": capture_software_provenance(root),
                    "git": capture_git_provenance(root),
                    "root": str(root),
                    "hash_inputs": request.compute_hash,
                    "input_hash_mode": (
                        "strict_rehash"
                        if request.compute_hash
                        else "frozen_observation"
                    ),
                    "output_hashes": not request.validate_only,
                    "access_export_engine": (
                        "none_validate_only"
                        if request.validate_only
                        else "compiled_csharp_stream_v2"
                    ),
                    "stage_timings_seconds": {
                        key: round(value, 6) for key, value in stage_timings.items()
                    },
                    "no_resampling": True,
                },
            }
        )
    except Exception as exc:
        summary["error"] = str(exc)
        manifest.update(
            {
                "status": "fail",
                "finished_at_utc": datetime.now(UTC).isoformat(
                    timespec="microseconds"
                ),
                "summary": summary,
                "checks": checks_payload(checks),
                "provenance": {
                    "software": capture_software_provenance(root),
                    "git": capture_git_provenance(root),
                    "root": str(root),
                    "hash_inputs": request.compute_hash,
                    "input_hash_mode": (
                        "strict_rehash"
                        if request.compute_hash
                        else "frozen_observation"
                    ),
                    "output_hashes": not request.validate_only,
                    "access_export_engine": (
                        "none_validate_only"
                        if request.validate_only
                        else "compiled_csharp_stream_v2"
                    ),
                    "stage_timings_seconds": {
                        key: round(value, 6) for key, value in stage_timings.items()
                    },
                    "no_resampling": True,
                },
            }
        )
        write_json_atomic(manifest_path, manifest)
        raise

    write_json_atomic(manifest_path, manifest)
    return PrePlabacomHourlyResult(
        periodo=periodo,
        output_dir=output_dir,
        manifest_path=manifest_path,
        artifacts=artifacts,
        summary=summary,
        checks=tuple(checks),
    )
