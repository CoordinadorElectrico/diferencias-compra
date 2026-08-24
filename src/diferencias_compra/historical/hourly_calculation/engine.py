from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import duckdb

from diferencias_compra.execution.metadata import (
    capture_git_provenance,
    capture_software_provenance,
)
from diferencias_compra.historical.hourly_calculation.models import (
    HOURLY_ADAPTER_ID,
    HOURLY_METHODOLOGY_ID,
    HOURLY_PIPELINE_ID,
    HOURLY_REGIME_ID,
    HOURLY_STAGE_ORDER,
    HourlyCalculationError,
    HourlyCalculationRequest,
)
from diferencias_compra.historical.hourly_calculation.utils import (
    ensure_file,
    ensure_period,
    load_yaml,
    read_semicolon_rows,
    resolve_project_path,
    sha256_file,
    sql_literal,
    utc_now,
    write_json,
)


@dataclass(frozen=True, slots=True)
class HourlyReferencePaths:
    normalization_manifest: Path
    temporal_grid: Path
    balance: Path
    cmg: Path
    contracts: Path
    supplier_mapping: Path
    factors_reference: Path
    balance_mapping: Path
    nudo_mapping: Path
    annual_config: Path
    semester_config: Path
    methodology: Path
    comparison_policy: Path


@dataclass(frozen=True, slots=True)
class HourlyOutputPaths:
    reports_dir: Path
    data_dir: Path
    warehouse_dir: Path
    factor_loss: Path
    contracts: Path
    contracts_report: Path
    required_cmg: Path
    missing_cmg: Path
    base_purchase: Path
    base_purchase_report: Path
    contract_results: Path
    supplier_results: Path
    contract_results_report: Path
    database: Path
    required_cmg_report: Path
    audit_report: Path
    official_comparison: Path
    calculation_manifest: Path


def output_paths(request: HourlyCalculationRequest) -> HourlyOutputPaths:
    year, _, _ = ensure_period(request.periodo)
    root = request.workspace_root
    reports = root / "historical_reports"
    data_dir = root / "data" / "hourly" / str(year) / request.periodo
    warehouse = root / "warehouse" / "monthly" / str(year) / request.periodo
    return HourlyOutputPaths(
        reports_dir=reports,
        data_dir=data_dir,
        warehouse_dir=warehouse,
        factor_loss=data_dir / "factor_loss_hourly.parquet",
        contracts=data_dir / "contracts_hourly_proration.parquet",
        contracts_report=(
            reports / f"contract_proration_coverage_{request.periodo}.json"
        ),
        required_cmg=reports / f"required_cmg_keys_{request.periodo}.parquet",
        missing_cmg=reports / f"missing_required_cmg_keys_{request.periodo}.parquet",
        base_purchase=data_dir / "base_purchase_hourly.parquet",
        base_purchase_report=(
            reports / f"base_purchase_coverage_{request.periodo}.json"
        ),
        contract_results=data_dir / "contract_results_hourly.parquet",
        supplier_results=data_dir / "supplier_results_hourly.parquet",
        contract_results_report=(
            reports / f"contract_results_coverage_{request.periodo}.json"
        ),
        database=warehouse / f"diferencias_compra_hourly_{request.periodo}.duckdb",
        required_cmg_report=reports / f"required_cmg_coverage_{request.periodo}.json",
        audit_report=reports / f"hourly_audit_{request.periodo}.json",
        official_comparison=reports / f"official_comparison_{request.periodo}.json",
        calculation_manifest=reports / f"calculation_manifest_{request.periodo}.json",
    )


def resolve_reference_paths(
    request: HourlyCalculationRequest,
) -> HourlyReferencePaths:
    year, _, semester = ensure_period(request.periodo)
    normalized = request.normalized_dir
    shared = request.shared_root

    annual_config = shared / "config" / "annual" / f"{year}.yml"
    semester_config = shared / "config" / "semesters" / f"{semester}.yml"
    annual = load_yaml(annual_config, f"configuración anual {year}")
    sem = load_yaml(semester_config, f"configuración semestral {semester}")

    try:
        contracts_rel = str(
            annual["outputs"]["bronze"]["contratos_regulados"]
        )
        supplier_rel = str(
            annual["inputs"]["mappings_contratos"]
            ["suministrador_actual_estandarizado"]
        )
        fr_rel = str(
            sem["outputs"]["bronze"]["factores_referenciacion"]
        )
        balance_mapping_rel = str(
            sem["outputs"]["bronze"]
            ["mapping_barra_balance_a_punto_retiro_armo"]
        )
        nudo_mapping_rel = str(
            sem["outputs"]["bronze"]["mapping_nudo_nacional_a_barra_cmg"]
        )
    except (KeyError, TypeError) as exc:
        raise HourlyCalculationError(
            "Las configuraciones 2024 no declaran las referencias hourly "
            "requeridas."
        ) from exc

    paths = HourlyReferencePaths(
        normalization_manifest=(
            normalized / f"normalization_manifest_{request.periodo}.json"
        ),
        temporal_grid=(
            normalized / f"hourly_temporal_grid_{request.periodo}.parquet"
        ),
        balance=(
            normalized
            / f"balance_pre_plabacom_hourly_{request.periodo}.parquet"
        ),
        cmg=(
            normalized / f"cmg_pre_plabacom_hourly_{request.periodo}.parquet"
        ),
        contracts=resolve_project_path(shared, contracts_rel),
        supplier_mapping=resolve_project_path(shared, supplier_rel),
        factors_reference=resolve_project_path(shared, fr_rel),
        balance_mapping=resolve_project_path(shared, balance_mapping_rel),
        nudo_mapping=resolve_project_path(shared, nudo_mapping_rel),
        annual_config=annual_config,
        semester_config=semester_config,
        methodology=(
            shared
            / "config"
            / "historical"
            / "methodologies"
            / "pre_plabacom_hourly_v1.yml"
        ),
        comparison_policy=(
            shared
            / "config"
            / "historical"
            / "comparisons"
            / "pre_plabacom_hourly_v1.yml"
        ),
    )

    for name, path in asdict(paths).items():
        ensure_file(Path(path), name.replace("_", " "))
    return paths


def load_normalization_manifest(
    request: HourlyCalculationRequest,
    path: Path,
) -> dict[str, Any]:
    ensure_file(path, "manifest de normalización horaria")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise HourlyCalculationError(
            f"Manifest de normalización inválido: {path}"
        )

    expected = {
        "adapter_id": HOURLY_ADAPTER_ID,
        "pipeline_id": HOURLY_PIPELINE_ID,
        "methodology_id": HOURLY_METHODOLOGY_ID,
        "periodo": request.periodo,
        "status": "ok",
    }
    mismatches = {
        key: {"observed": payload.get(key), "expected": value}
        for key, value in expected.items()
        if payload.get(key) != value
    }
    if mismatches:
        raise HourlyCalculationError(
            "El manifest horario no coincide con el contrato de Fase 11: "
            + repr(mismatches)
        )

    summary = payload.get("summary")
    if not isinstance(summary, dict):
        raise HourlyCalculationError("Manifest horario sin summary válido.")
    if summary.get("mode") != "normalize":
        raise HourlyCalculationError(
            "El cálculo requiere una normalización publicada, no validate-only."
        )
    if int(summary.get("critical_errors") or 0):
        raise HourlyCalculationError(
            "La normalización horaria contiene errores críticos."
        )
    if int(summary.get("valuation_mismatches") or 0):
        raise HourlyCalculationError(
            "La normalización horaria contiene diferencias contra ROUND Access."
        )
    if int(summary.get("interval_count") or 0) <= 0:
        raise HourlyCalculationError(
            "La normalización horaria no declara intervalos operacionales."
        )
    return payload


def load_methodology(path: Path) -> dict[str, Any]:
    payload = load_yaml(path, "metodología PRE-PLABACOM horaria")
    expected = {
        "regime_id": HOURLY_REGIME_ID,
        "adapter_id": HOURLY_ADAPTER_ID,
        "pipeline_id": HOURLY_PIPELINE_ID,
        "methodology_id": HOURLY_METHODOLOGY_ID,
        "resolution_minutes": 60,
    }
    mismatches = {
        key: {"observed": payload.get(key), "expected": value}
        for key, value in expected.items()
        if payload.get(key) != value
    }
    if mismatches:
        raise HourlyCalculationError(
            "Identidad metodológica horaria inválida: " + repr(mismatches)
        )

    policies = payload.get("policies")
    if not isinstance(policies, dict):
        raise HourlyCalculationError("Metodología sin bloque policies.")
    if policies.get("balance_mapping_text_key") != "upper_strip_accents_trim":
        raise HourlyCalculationError(
            "Política de llave textual barra→retiro inválida; "
            "se requiere upper_strip_accents_trim."
        )

    contract_policy = payload.get("contract_policy")
    required_contract = {
        "policy_id": "source_resolved_contract_group_v1",
        "supplier_source_column": "suministrador_actual2",
        "group_source_column": "grupbalance",
        "source_group_evidence_column": "grupo",
        "cge_zone_source_column": "zona_cge",
        "reconversion_source_column": "reconversion",
        "balance_group_source_column": "propietario",
        "balance_group_resolution_policy": (
            "historical_owner_with_cge_reconversion_v1"
        ),
        "cge_reconversion_output_policy": (
            "cge_r_b_to_cge_r_distributor_v1"
        ),
        "modern_regimes_inherit_cge_zone": False,
    }
    if not isinstance(contract_policy, dict):
        raise HourlyCalculationError("Metodología sin contract_policy.")
    invalid = {
        key: {"observed": contract_policy.get(key), "expected": value}
        for key, value in required_contract.items()
        if contract_policy.get(key) != value
    }
    if invalid:
        raise HourlyCalculationError(
            "Política contractual horaria inválida: " + repr(invalid)
        )

    override = contract_policy.get("cge_reconversion_override")
    expected_override = {
        "owner": "COLBUN",
        "description": "RECONVERSION - CGE",
        "key_prefix": "RECONV_CGED",
        "zone": "SUR_DX",
        "target_group": "CGE_R_B",
    }
    if not isinstance(override, dict) or override != expected_override:
        raise HourlyCalculationError(
            "Override histórico CGE/Colbún inválido: "
            + repr({"observed": override, "expected": expected_override})
        )

    output_override = contract_policy.get("cge_reconversion_output")
    expected_output_override = {
        "source_group": "CGE_R_B",
        "source_distributor": "CGE DISTRIBUCION",
        "output_distributor": "CGE_R",
    }
    if (
        not isinstance(output_override, dict)
        or output_override != expected_output_override
    ):
        raise HourlyCalculationError(
            "Identidad de salida histórica CGE_R inválida: "
            + repr(
                {
                    "observed": output_override,
                    "expected": expected_output_override,
                }
            )
        )

    calculation = payload.get("calculation")
    if not isinstance(calculation, dict):
        raise HourlyCalculationError("Metodología sin bloque calculation.")
    if calculation.get("stage_order") != list(HOURLY_STAGE_ORDER):
        raise HourlyCalculationError(
            "stage_order horario no coincide con el contrato del pipeline."
        )

    comparison = payload.get("comparison")
    if not isinstance(comparison, dict):
        raise HourlyCalculationError("Metodología sin bloque comparison.")
    expected_comparison = {
        "policy_id": "pre_plabacom_hourly_official_reference_v1",
        "policy_file": "config/historical/comparisons/pre_plabacom_hourly_v1.yml",
        "reference_role": "diagnostic_only",
    }
    invalid_comparison = {
        key: {"observed": comparison.get(key), "expected": value}
        for key, value in expected_comparison.items()
        if comparison.get(key) != value
    }
    if invalid_comparison:
        raise HourlyCalculationError(
            "Política de comparación horaria inválida: "
            + repr(invalid_comparison)
        )
    return payload


def parquet_columns(connection: duckdb.DuckDBPyConnection, path: Path) -> set[str]:
    cursor = connection.execute(
        f"DESCRIBE SELECT * FROM read_parquet({sql_literal(path)})"
    )
    return {str(row[0]) for row in cursor.fetchall()}


def validate_parquet_columns(
    connection: duckdb.DuckDBPyConnection,
    path: Path,
    required: set[str],
    label: str,
) -> list[str]:
    columns = parquet_columns(connection, path)
    missing = sorted(required - columns)
    if missing:
        raise HourlyCalculationError(
            f"Faltan columnas en {label}: {missing}. Disponibles={sorted(columns)}"
        )
    return sorted(columns)


def _contract_proration_driver_month(periodo: str) -> int:
    """Return the calculation month used by the canonical contract proration."""
    _, calculation_month, _ = ensure_period(periodo)
    return calculation_month


def validate_reference_schemas(
    connection: duckdb.DuckDBPyConnection,
    paths: HourlyReferencePaths,
    periodo: str,
) -> dict[str, list[str]]:
    _, month, _ = ensure_period(periodo)
    energy_column = f"energia_mensual_{month:02d}_mwh"
    proration_month = _contract_proration_driver_month(periodo)
    proration_energy_column = f"energia_mensual_{proration_month:02d}_mwh"
    schemas = {
        "temporal_grid": validate_parquet_columns(
            connection,
            paths.temporal_grid,
            {"periodo", "intervalo_ordinal", "duration_minutes"},
            "grilla horaria",
        ),
        "balance": validate_parquet_columns(
            connection,
            paths.balance,
            {
                "periodo",
                "intervalo_ordinal",
                "resolution_minutes",
                "energia_intervalo_kwh",
                "cmg_retiro_clp_kwh",
                "valor_intervalo_clp",
                "tipo_registro",
                "nombre_barra_balance",
                "tension_balance",
                "propietario",
            },
            "balance horario normalizado",
        ),
        "cmg": validate_parquet_columns(
            connection,
            paths.cmg,
            {
                "periodo",
                "intervalo_ordinal",
                "cmg_clp_kwh",
                "nombre_barra_cmg",
            },
            "lookup CMg horario",
        ),
        "contracts": validate_parquet_columns(
            connection,
            paths.contracts,
            {
                "distribuidora",
                "licitacion",
                "codigo_cne",
                "suministrador_actual2",
                "grupbalance",
                "grupo",
                "zona_cge",
                "reconversion",
                energy_column,
                proration_energy_column,
            },
            "contratos bronze anuales",
        ),
        "fr": validate_parquet_columns(
            connection,
            paths.factors_reference,
            {
                "punto_retiro_armo",
                "sistema",
                "nudo_nacional",
                "factor_referenciacion",
            },
            "factores de referenciación",
        ),
        "balance_mapping": validate_parquet_columns(
            connection,
            paths.balance_mapping,
            {
                "nombre_barra_balance",
                "tension_balance",
                "punto_retiro_armo",
            },
            "mapping barra balance a punto de retiro",
        ),
        "nudo_mapping": validate_parquet_columns(
            connection,
            paths.nudo_mapping,
            {"nudo_nacional", "nombre_barra_cmg"},
            "mapping nudo a barra CMg",
        ),
    }
    return schemas


def validate_input_integrity(
    connection: duckdb.DuckDBPyConnection,
    *,
    periodo: str,
    normalization_manifest: dict[str, Any],
) -> dict[str, Any]:
    summary = normalization_manifest.get("summary", {})
    if not isinstance(summary, dict):
        raise HourlyCalculationError("Manifest horario sin summary válido.")

    grid = connection.execute(
        """
        SELECT
            COUNT(*) AS rows,
            COUNT(DISTINCT intervalo_ordinal) AS unique_intervals,
            MIN(intervalo_ordinal) AS min_interval,
            MAX(intervalo_ordinal) AS max_interval,
            COUNT(DISTINCT CAST(periodo AS VARCHAR)) AS periods,
            SUM(CASE WHEN CAST(duration_minutes AS INTEGER) <> 60 THEN 1 ELSE 0 END)
                AS invalid_duration
        FROM input_grid
        """
    ).fetchone()
    balance = connection.execute(
        """
        SELECT
            COUNT(*) AS rows,
            COUNT(DISTINCT intervalo_ordinal) AS unique_intervals,
            COUNT(DISTINCT CAST(periodo AS VARCHAR)) AS periods,
            SUM(CASE WHEN CAST(resolution_minutes AS INTEGER) <> 60 THEN 1 ELSE 0 END)
                AS invalid_resolution,
            SUM(CASE WHEN UPPER(TRIM(CAST(tipo_registro AS VARCHAR))) <> 'R'
                     THEN 1 ELSE 0 END) AS non_regulated_rows
        FROM input_balance
        """
    ).fetchone()
    cmg = connection.execute(
        """
        SELECT
            COUNT(*) AS rows,
            COUNT(DISTINCT intervalo_ordinal) AS unique_intervals,
            COUNT(DISTINCT UPPER(TRIM(CAST(nombre_barra_cmg AS VARCHAR))))
                AS partitions,
            COUNT(DISTINCT CAST(periodo AS VARCHAR)) AS periods,
            SUM(CASE WHEN CAST(resolution_minutes AS INTEGER) <> 60 THEN 1 ELSE 0 END)
                AS invalid_resolution
        FROM input_cmg
        """
    ).fetchone()
    duplicate_cmg_keys = int(
        connection.execute(
            """
            SELECT COUNT(*)
            FROM (
                SELECT
                    CAST(periodo AS VARCHAR),
                    CAST(intervalo_ordinal AS BIGINT),
                    UPPER(TRIM(CAST(nombre_barra_cmg AS VARCHAR))),
                    COUNT(*) AS rows
                FROM input_cmg
                GROUP BY 1, 2, 3
                HAVING COUNT(*) > 1
            )
            """
        ).fetchone()[0]
        or 0
    )

    details = {
        "grid": {
            "rows": int(grid[0] or 0),
            "unique_intervals": int(grid[1] or 0),
            "min_interval": int(grid[2] or 0),
            "max_interval": int(grid[3] or 0),
            "periods": int(grid[4] or 0),
            "invalid_duration_rows": int(grid[5] or 0),
        },
        "balance": {
            "rows": int(balance[0] or 0),
            "unique_intervals": int(balance[1] or 0),
            "periods": int(balance[2] or 0),
            "invalid_resolution_rows": int(balance[3] or 0),
            "non_regulated_rows": int(balance[4] or 0),
        },
        "cmg": {
            "rows": int(cmg[0] or 0),
            "unique_intervals": int(cmg[1] or 0),
            "partitions": int(cmg[2] or 0),
            "periods": int(cmg[3] or 0),
            "invalid_resolution_rows": int(cmg[4] or 0),
            "duplicate_lookup_keys": duplicate_cmg_keys,
        },
    }

    expected = {
        "interval_count": details["grid"]["rows"],
        "regulated_balance_rows": details["balance"]["rows"],
        "cmg_normalized_rows": details["cmg"]["rows"],
        "cmg_partition_count": details["cmg"]["partitions"],
    }
    manifest_mismatches = {
        key: {"manifest": int(summary[key]), "observed": observed}
        for key, observed in expected.items()
        if key in summary and int(summary[key]) != observed
    }
    structural_errors = {
        "grid_duplicate_ordinals": (
            details["grid"]["rows"] - details["grid"]["unique_intervals"]
        ),
        "grid_periods": details["grid"]["periods"] - 1,
        "grid_invalid_duration": details["grid"]["invalid_duration_rows"],
        "balance_periods": details["balance"]["periods"] - 1,
        "balance_invalid_resolution": details["balance"][
            "invalid_resolution_rows"
        ],
        "balance_non_regulated": details["balance"]["non_regulated_rows"],
        "cmg_periods": details["cmg"]["periods"] - 1,
        "cmg_invalid_resolution": details["cmg"]["invalid_resolution_rows"],
        "cmg_duplicate_lookup_keys": duplicate_cmg_keys,
    }
    structural_errors = {
        key: value for key, value in structural_errors.items() if value != 0
    }

    observed_periods = {
        str(row[0])
        for source in ("input_grid", "input_balance", "input_cmg")
        for row in connection.execute(
            f"SELECT DISTINCT CAST(periodo AS VARCHAR) FROM {source}"
        ).fetchall()
    }
    if observed_periods != {periodo}:
        structural_errors["observed_periods"] = sorted(observed_periods)

    if manifest_mismatches or structural_errors:
        raise HourlyCalculationError(
            "Los Parquet horarios no coinciden con el manifest normalizado: "
            f"manifest_mismatches={manifest_mismatches!r}, "
            f"structural_errors={structural_errors!r}."
        )

    return {
        "summary": {
            "status": "ok",
            "critical_errors": 0,
            "warnings": 0,
            "records": 3,
        },
        "details": details,
        "manifest_mismatches": manifest_mismatches,
        "structural_errors": structural_errors,
    }


def create_database(path: Path, *, threads: int) -> duckdb.DuckDBPyConnection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(path))
    connection.execute(f"PRAGMA threads={max(1, int(threads))}")
    connection.execute("PRAGMA enable_progress_bar=false")
    connection.execute("CREATE SCHEMA IF NOT EXISTS hourly_silver")
    connection.execute("CREATE SCHEMA IF NOT EXISTS hourly_gold")
    connection.execute("CREATE SCHEMA IF NOT EXISTS gold")
    return connection


def register_parquet_views(
    connection: duckdb.DuckDBPyConnection,
    paths: HourlyReferencePaths,
) -> None:
    mapping = {
        "input_grid": paths.temporal_grid,
        "input_balance": paths.balance,
        "input_cmg": paths.cmg,
        "input_contracts": paths.contracts,
        "input_fr": paths.factors_reference,
        "input_balance_mapping": paths.balance_mapping,
        "input_nudo_mapping": paths.nudo_mapping,
    }
    for view, path in mapping.items():
        connection.execute(
            f"CREATE OR REPLACE TEMP VIEW {view} AS "
            f"SELECT * FROM read_parquet({sql_literal(path)})"
        )


def load_factor_loss_rows(path: Path, periodo: str) -> list[tuple[str, str, float]]:
    rows = read_semicolon_rows(path)
    if not rows:
        raise HourlyCalculationError(f"CSV de factores de pérdida vacío: {path}")
    expected = {"periodo", "sistema", "factor_perdida_energia"}
    missing = expected - set(rows[0])
    if missing:
        raise HourlyCalculationError(
            f"Faltan columnas en factores de pérdida: {sorted(missing)}"
        )

    result: list[tuple[str, str, float]] = []
    seen: set[str] = set()
    for row in rows:
        row_period = str(row.get("periodo") or "").strip()
        system = str(row.get("sistema") or "").strip().upper()
        raw_factor = str(row.get("factor_perdida_energia") or "").strip()
        if not row_period and not system and not raw_factor:
            continue
        if row_period != periodo:
            raise HourlyCalculationError(
                f"Factor de pérdida de período {row_period!r}; esperado={periodo}."
            )
        if system not in set("ABCDEF"):
            raise HourlyCalculationError(
                f"Sistema inválido en factores de pérdida: {system!r}."
            )
        if system in seen:
            raise HourlyCalculationError(
                f"Sistema duplicado en factores de pérdida: {system}."
            )
        try:
            factor = float(raw_factor.replace(",", "."))
        except ValueError as exc:
            raise HourlyCalculationError(
                f"Factor de pérdida no numérico para sistema {system}: {raw_factor!r}."
            ) from exc
        if factor <= 0:
            raise HourlyCalculationError(
                f"Factor de pérdida no positivo para sistema {system}: {factor}."
            )
        seen.add(system)
        result.append((periodo, system, factor))

    if seen != set("ABCDEF"):
        raise HourlyCalculationError(
            f"Cobertura de factores de pérdida incompleta: {sorted(seen)}."
        )
    return result


def create_factor_loss_table(
    connection: duckdb.DuckDBPyConnection,
    rows: list[tuple[str, str, float]],
    output: Path,
) -> dict[str, Any]:
    connection.execute("DROP TABLE IF EXISTS hourly_silver.factor_loss")
    connection.execute(
        """
        CREATE TABLE hourly_silver.factor_loss (
            periodo VARCHAR NOT NULL,
            sistema VARCHAR NOT NULL,
            factor_perdida_energia DOUBLE NOT NULL
        )
        """
    )
    connection.executemany(
        "INSERT INTO hourly_silver.factor_loss VALUES (?, ?, ?)",
        rows,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    connection.execute(
        f"COPY hourly_silver.factor_loss TO {sql_literal(output)} "
        "(FORMAT PARQUET, COMPRESSION ZSTD)"
    )
    return {
        "summary": {
            "status": "ok",
            "critical_errors": 0,
            "warnings": 0,
            "records": len(rows),
        },
        "path": str(output),
        "systems": sorted(row[1] for row in rows),
    }


def load_supplier_rows(path: Path, year: int) -> list[tuple[Any, ...]]:
    rows = read_semicolon_rows(path)
    required = {
        "anio",
        "suministrador_actual_informado",
        "codigo_coordinado",
        "razon_social",
        "RUT",
        "nombre_corto",
    }
    if not rows:
        raise HourlyCalculationError(f"Maestro de suministradores vacío: {path}")
    missing = required - set(rows[0])
    if missing:
        raise HourlyCalculationError(
            f"Faltan columnas en maestro de suministradores: {sorted(missing)}"
        )

    result: list[tuple[Any, ...]] = []
    seen: set[str] = set()
    for row in rows:
        raw_year = str(row.get("anio") or "").strip()
        supplier = str(row.get("suministrador_actual_informado") or "").strip()
        code = str(row.get("codigo_coordinado") or "").strip()
        legal = str(row.get("razon_social") or "").strip()
        rut = str(row.get("RUT") or "").strip()
        short = str(row.get("nombre_corto") or "").strip()
        note = str(row.get("observacion") or "").strip()
        if int(raw_year or 0) != year:
            raise HourlyCalculationError(
                f"Maestro de suministradores contiene año {raw_year!r}; esperado={year}."
            )
        if not all((supplier, code, legal, rut, short)):
            raise HourlyCalculationError(
                f"Fila incompleta en maestro de suministradores: {row!r}."
            )
        key = supplier.upper()
        if key in seen:
            raise HourlyCalculationError(
                f"Suministrador duplicado en maestro 2024: {supplier!r}."
            )
        if not code.isdigit():
            raise HourlyCalculationError(
                f"Código coordinado no numérico para {supplier}: {code!r}."
            )
        seen.add(key)
        result.append((year, supplier, int(code), legal, rut, short, note))
    return result


def create_supplier_table(
    connection: duckdb.DuckDBPyConnection,
    rows: list[tuple[Any, ...]],
) -> None:
    connection.execute("DROP TABLE IF EXISTS input_supplier_mapping")
    connection.execute(
        """
        CREATE TEMP TABLE input_supplier_mapping (
            anio INTEGER,
            suministrador_actual_informado VARCHAR,
            codigo_coordinado BIGINT,
            razon_social VARCHAR,
            rut VARCHAR,
            nombre_corto VARCHAR,
            observacion VARCHAR
        )
        """
    )
    connection.executemany(
        "INSERT INTO input_supplier_mapping VALUES (?, ?, ?, ?, ?, ?, ?)",
        rows,
    )


def input_provenance(
    request: HourlyCalculationRequest,
    paths: HourlyReferencePaths,
) -> dict[str, Any]:
    file_paths = {
        **{name: Path(value) for name, value in asdict(paths).items()},
        "factor_loss": request.factor_loss_path,
        "official_result": request.official_result_path,
    }
    files = []
    for name, path in file_paths.items():
        stat = path.stat()
        files.append(
            {
                "role": name,
                "path": str(path),
                "size_bytes": stat.st_size,
                "sha256": sha256_file(path) if request.hash_inputs else None,
            }
        )
    return {
        "hash_inputs": request.hash_inputs,
        "files": files,
        "git": capture_git_provenance(request.shared_root),
        "software": capture_software_provenance(request.shared_root),
        "captured_at_utc": utc_now().isoformat(timespec="microseconds"),
    }


def _scalar(connection: duckdb.DuckDBPyConnection, sql: str) -> Any:
    row = connection.execute(sql).fetchone()
    return None if row is None else row[0]


def build_contracts(
    connection: duckdb.DuckDBPyConnection,
    *,
    periodo: str,
    supplier_rows: list[tuple[Any, ...]],
    output: Path,
    report_output: Path,
    prorrata_tolerance: float = 1e-10,
) -> dict[str, Any]:
    year, month, _ = ensure_period(periodo)
    energy_column = f"energia_mensual_{month:02d}_mwh"
    proration_month = _contract_proration_driver_month(periodo)
    proration_energy_column = f"energia_mensual_{proration_month:02d}_mwh"
    create_supplier_table(connection, supplier_rows)

    connection.execute("DROP TABLE IF EXISTS hourly_silver.contracts")
    connection.execute(
        f"""
        CREATE TABLE hourly_silver.contracts AS
        WITH active AS (
            SELECT
                '{periodo}'::VARCHAR AS periodo,
                {year}::INTEGER AS anio,
                {month}::INTEGER AS mes,
                TRIM(CAST(distribuidora AS VARCHAR)) AS distribuidora,
                TRIM(CAST(licitacion AS VARCHAR)) AS licitacion,
                TRIM(CAST(adjudicataria AS VARCHAR)) AS adjudicataria,
                TRIM(CAST(suministrador_actual AS VARCHAR))
                    AS suministrador_actual_fuente,
                TRIM(CAST(suministrador_actual2 AS VARCHAR))
                    AS suministrador_actual_efectivo,
                TRIM(CAST(tipo_bloque AS VARCHAR)) AS tipo_bloque,
                TRIM(CAST(bloque AS VARCHAR)) AS bloque,
                TRIM(CAST(bloque2 AS VARCHAR)) AS bloque2,
                TRIM(CAST(codigo_cne AS VARCHAR)) AS codigo_cne,
                TRIM(CAST(vigencia_inicio AS VARCHAR)) AS vigencia_inicio,
                TRIM(CAST(vigencia_fin AS VARCHAR)) AS vigencia_fin,
                TRIM(CAST(zona_cge AS VARCHAR)) AS zona_cge,
                TRIM(CAST(reconversion AS VARCHAR)) AS reconversion,
                TRIM(CAST(grupo AS VARCHAR)) AS grupo_fuente,
                TRIM(CAST(grupbalance AS VARCHAR)) AS grupbalance,
                UPPER(TRIM(CAST(grupbalance AS VARCHAR))) AS grupo_balance_key,
                CAST({energy_column} AS DOUBLE) AS energia_mensual_mwh,
                COALESCE(CAST({proration_energy_column} AS DOUBLE), 0.0) AS energia_prorrata_mwh,
                CAST(fila_origen AS BIGINT) AS fila_origen,
                CAST(archivo_origen AS VARCHAR) AS archivo_origen
            FROM input_contracts
            WHERE CAST({energy_column} AS DOUBLE) > 0
        ),
        enriched AS (
            SELECT
                a.*,
                s.codigo_coordinado AS codigo_coordinado_suministrador,
                s.razon_social AS razon_social_suministrador,
                s.rut AS rut_suministrador,
                s.nombre_corto AS nombre_corto_suministrador
            FROM active AS a
            LEFT JOIN input_supplier_mapping AS s
              ON UPPER(TRIM(a.suministrador_actual_efectivo))
               = UPPER(TRIM(s.suministrador_actual_informado))
        ),
        totals AS (
            SELECT
                grupo_balance_key,
                SUM(energia_prorrata_mwh) AS energia_total_grupo_balance_mwh
            FROM enriched
            GROUP BY grupo_balance_key
        )
        SELECT
            e.*,
            t.energia_total_grupo_balance_mwh,
            COALESCE(
                e.energia_prorrata_mwh
                    / NULLIF(t.energia_total_grupo_balance_mwh, 0.0),
                0.0
            ) AS prorrata_grupo_balance
        FROM enriched AS e
        INNER JOIN totals AS t USING (grupo_balance_key)
        """
    )

    records = int(_scalar(connection, "SELECT COUNT(*) FROM hourly_silver.contracts") or 0)
    empty_supplier = int(
        _scalar(
            connection,
            """
            SELECT COUNT(*) FROM hourly_silver.contracts
            WHERE suministrador_actual_efectivo IS NULL
               OR TRIM(suministrador_actual_efectivo) IN ('', '0')
            """,
        )
        or 0
    )
    empty_group = int(
        _scalar(
            connection,
            """
            SELECT COUNT(*) FROM hourly_silver.contracts
            WHERE grupo_balance_key IS NULL OR TRIM(grupo_balance_key) = ''
            """,
        )
        or 0
    )
    unmatched_supplier = int(
        _scalar(
            connection,
            """
            SELECT COUNT(*) FROM hourly_silver.contracts
            WHERE codigo_coordinado_suministrador IS NULL
               OR nombre_corto_suministrador IS NULL
            """,
        )
        or 0
    )
    null_prorrata = int(
        _scalar(
            connection,
            """
            SELECT COUNT(*) FROM hourly_silver.contracts
            WHERE prorrata_grupo_balance IS NULL
               OR NOT isfinite(prorrata_grupo_balance)
            """,
        )
        or 0
    )
    invalid_prorrata = int(
        _scalar(
            connection,
            f"""
            SELECT COUNT(*)
            FROM (
                SELECT
                    grupo_balance_key,
                    SUM(prorrata_grupo_balance) AS prorrata_suma
                FROM hourly_silver.contracts
                GROUP BY grupo_balance_key
            )
            WHERE ABS(prorrata_suma - 1.0) > {float(prorrata_tolerance)}
            """,
        )
        or 0
    )
    duplicate_identity = int(
        _scalar(
            connection,
            """
            SELECT COUNT(*)
            FROM (
                SELECT
                    suministrador_actual_efectivo,
                    COUNT(DISTINCT CAST(codigo_coordinado_suministrador AS VARCHAR)
                        || '|' || razon_social_suministrador
                        || '|' || rut_suministrador
                        || '|' || nombre_corto_suministrador) AS identities
                FROM hourly_silver.contracts
                GROUP BY suministrador_actual_efectivo
            )
            WHERE identities <> 1
            """,
        )
        or 0
    )

    critical = sum(
        int(value > 0)
        for value in (
            empty_supplier,
            empty_group,
            unmatched_supplier,
            null_prorrata,
            invalid_prorrata,
            duplicate_identity,
        )
    )
    if records < 1:
        critical += 1

    output.parent.mkdir(parents=True, exist_ok=True)
    connection.execute(
        f"COPY hourly_silver.contracts TO {sql_literal(output)} "
        "(FORMAT PARQUET, COMPRESSION ZSTD)"
    )

    report = {
        "summary": {
            "status": "ok" if critical == 0 else "fail",
            "critical_errors": critical,
            "warnings": 0,
            "records": records,
        },
        "path": str(output),
        "report_path": str(report_output),
        "checks": {
            "empty_effective_supplier_rows": empty_supplier,
            "empty_group_rows": empty_group,
            "unmatched_supplier_rows": unmatched_supplier,
            "null_or_nonfinite_prorrata_rows": null_prorrata,
            "invalid_prorrata_groups": invalid_prorrata,
            "ambiguous_supplier_identities": duplicate_identity,
        },
        "policy": {
            "supplier_source": "suministrador_actual2",
            "group_source": "grupbalance",
            "cge_zone_source": "zona_cge",
            "reconversion_source": "reconversion",
            "eligibility_energy_month": month,
            "proration_driver_month": proration_month,
            "proration_driver_column": proration_energy_column,
        },
    }
    write_json(report_output, report)
    if critical:
        samples = connection.execute(
            """
            SELECT
                distribuidora,
                licitacion,
                suministrador_actual_efectivo,
                grupbalance,
                codigo_cne,
                energia_mensual_mwh
            FROM hourly_silver.contracts
            WHERE codigo_coordinado_suministrador IS NULL
               OR grupo_balance_key IS NULL
               OR TRIM(grupo_balance_key) = ''
            LIMIT 30
            """
        ).fetchall()
        raise HourlyCalculationError(
            "La construcción contractual horaria no pasó: "
            f"checks={report['checks']!r}, samples={samples!r}."
        )
    return report


def _balance_group_key_sql(alias: str = "b") -> str:
    return (
        "CASE "
        f"WHEN UPPER(strip_accents(TRIM(CAST({alias}.propietario AS VARCHAR)))) = 'COLBUN' "
        f"AND UPPER(strip_accents(TRIM(CAST({alias}.descripcion AS VARCHAR)))) = 'RECONVERSION - CGE' "
        f"AND UPPER(strip_accents(TRIM(CAST({alias}.clave AS VARCHAR)))) LIKE 'RECONV_CGED%' "
        f"AND UPPER(strip_accents(TRIM(CAST({alias}.zona AS VARCHAR)))) = 'SUR_DX' "
        "THEN 'CGE_R_B' "
        f"ELSE UPPER(TRIM(CAST({alias}.propietario AS VARCHAR))) END"
    )


def build_base_purchase(
    connection: duckdb.DuckDBPyConnection,
    *,
    periodo: str,
    output: Path,
    report_output: Path,
    energy_tolerance_kwh: float,
) -> dict[str, Any]:
    year, month, _ = ensure_period(periodo)
    connection.execute("DROP TABLE IF EXISTS hourly_silver.base_purchase_candidate")
    connection.execute(
        f"""
        CREATE TABLE hourly_silver.base_purchase_candidate AS
        SELECT
            CAST(b.periodo AS VARCHAR) AS periodo,
            {year}::INTEGER AS anio,
            {month}::INTEGER AS mes,
            CAST(b.intervalo_ordinal AS BIGINT) AS intervalo_ordinal,
            CAST(b.resolution_minutes AS INTEGER) AS resolution_minutes,
            CAST(b.nombre_barra_balance AS VARCHAR) AS nombre_barra_retiro,
            CAST(b.tension_balance AS DOUBLE) AS tension_retiro,
            CAST(b.nombre_barra_fuente AS VARCHAR) AS nombre_barra_fuente,
            CAST(b.propietario AS VARCHAR) AS propietario,
            {_balance_group_key_sql("b")} AS grupo_balance_key,
            CAST(b.clave AS VARCHAR) AS clave,
            CAST(b.descripcion AS VARCHAR) AS descripcion,
            CAST(b.zona AS VARCHAR) AS zona_balance,
            CAST(m.punto_retiro_armo AS VARCHAR) AS punto_retiro_armo,
            CAST(f.sistema AS VARCHAR) AS sistema,
            UPPER(TRIM(CAST(f.sistema AS VARCHAR))) AS sistema_key,
            CAST(f.nudo_nacional AS VARCHAR) AS nudo_nacional,
            CAST(f.factor_referenciacion AS DOUBLE) AS factor_referenciacion,
            CAST(fp.factor_perdida_energia AS DOUBLE) AS factor_perdida_energia,
            CAST(n.nombre_barra_cmg AS VARCHAR) AS nombre_barra_cmg,
            CAST(c.cmg_clp_kwh AS DOUBLE) AS cmg_compra_clp_kwh_raw,
            CASE
                WHEN c.cmg_clp_kwh IS NULL
                 AND ABS(
                    CAST(b.energia_intervalo_kwh AS DOUBLE)
                    * CAST(f.factor_referenciacion AS DOUBLE)
                 ) <= {float(energy_tolerance_kwh)}
                THEN 0.0
                ELSE CAST(c.cmg_clp_kwh AS DOUBLE)
            END AS cmg_compra_clp_kwh,
            CAST(b.cmg_retiro_clp_kwh AS DOUBLE) AS cmg_retiro_clp_kwh,
            -1.0 * CAST(b.energia_intervalo_kwh AS DOUBLE)
                AS energia_retiro_kwh,
            -1.0 * CAST(b.valor_intervalo_clp AS DOUBLE)
                AS valor_retiro_clp,
            (-1.0 * CAST(b.energia_intervalo_kwh AS DOUBLE))
                * CAST(f.factor_referenciacion AS DOUBLE)
                AS energia_retiro_ref_kwh,
            (-1.0 * CAST(b.valor_intervalo_clp AS DOUBLE))
                * CAST(f.factor_referenciacion AS DOUBLE)
                AS valor_retiro_ref_clp,
            (-1.0 * CAST(b.energia_intervalo_kwh AS DOUBLE))
                * CAST(f.factor_referenciacion AS DOUBLE)
                * CAST(fp.factor_perdida_energia AS DOUBLE)
                AS energia_compra_nudo_kwh,
            (-1.0 * CAST(b.energia_intervalo_kwh AS DOUBLE))
                * CAST(f.factor_referenciacion AS DOUBLE)
                * CAST(fp.factor_perdida_energia AS DOUBLE)
                * CASE
                    WHEN c.cmg_clp_kwh IS NULL
                     AND ABS(
                        CAST(b.energia_intervalo_kwh AS DOUBLE)
                        * CAST(f.factor_referenciacion AS DOUBLE)
                     ) <= {float(energy_tolerance_kwh)}
                    THEN 0.0
                    ELSE CAST(c.cmg_clp_kwh AS DOUBLE)
                  END
                AS valor_compra_nudo_clp,
            CAST(b.archivo_origen AS VARCHAR) AS archivo_origen,
            CAST(b.tabla_origen AS VARCHAR) AS tabla_origen,
            CAST(b.fila_origen AS BIGINT) AS fila_origen
        FROM input_balance AS b
        LEFT JOIN input_balance_mapping AS m
          ON UPPER(strip_accents(TRIM(CAST(b.nombre_barra_balance AS VARCHAR))))
           = UPPER(strip_accents(TRIM(CAST(m.nombre_barra_balance AS VARCHAR))))
         AND CAST(b.tension_balance AS DOUBLE)
           = CAST(m.tension_balance AS DOUBLE)
        LEFT JOIN input_fr AS f
          ON UPPER(TRIM(CAST(m.punto_retiro_armo AS VARCHAR)))
           = UPPER(TRIM(CAST(f.punto_retiro_armo AS VARCHAR)))
        LEFT JOIN hourly_silver.factor_loss AS fp
          ON CAST(b.periodo AS VARCHAR) = CAST(fp.periodo AS VARCHAR)
         AND UPPER(TRIM(CAST(f.sistema AS VARCHAR)))
           = UPPER(TRIM(CAST(fp.sistema AS VARCHAR)))
        LEFT JOIN input_nudo_mapping AS n
          ON UPPER(TRIM(CAST(f.nudo_nacional AS VARCHAR)))
           = UPPER(TRIM(CAST(n.nudo_nacional AS VARCHAR)))
        LEFT JOIN input_cmg AS c
          ON CAST(b.periodo AS VARCHAR) = CAST(c.periodo AS VARCHAR)
         AND CAST(b.intervalo_ordinal AS BIGINT)
           = CAST(c.intervalo_ordinal AS BIGINT)
         AND UPPER(TRIM(CAST(n.nombre_barra_cmg AS VARCHAR)))
           = UPPER(TRIM(CAST(c.nombre_barra_cmg AS VARCHAR)))
        WHERE UPPER(TRIM(CAST(b.tipo_registro AS VARCHAR))) = 'R'
        """
    )

    nulls = connection.execute(
        f"""
        SELECT
            SUM(CASE WHEN punto_retiro_armo IS NULL THEN 1 ELSE 0 END),
            SUM(CASE WHEN factor_referenciacion IS NULL THEN 1 ELSE 0 END),
            SUM(CASE WHEN factor_perdida_energia IS NULL THEN 1 ELSE 0 END),
            SUM(CASE WHEN nombre_barra_cmg IS NULL THEN 1 ELSE 0 END),
            SUM(
                CASE
                    WHEN cmg_compra_clp_kwh_raw IS NULL
                     AND ABS(energia_retiro_ref_kwh) > {float(energy_tolerance_kwh)}
                    THEN 1
                    ELSE 0
                END
            ),
            SUM(CASE WHEN grupo_balance_key IS NULL OR TRIM(grupo_balance_key) = ''
                     THEN 1 ELSE 0 END),
            COUNT(*)
        FROM hourly_silver.base_purchase_candidate
        """
    ).fetchone()
    names = (
        "missing_balance_mapping",
        "missing_fr",
        "missing_factor_loss",
        "missing_nudo_mapping",
        "missing_required_cmg",
        "empty_balance_group",
        "records",
    )
    details = {
        name: int(value or 0) for name, value in zip(names, nulls, strict=True)
    }
    critical = sum(
        int(details[name] > 0)
        for name in names[:-1]
    )
    if details["records"] < 1:
        critical += 1

    coverage_report = {
        "schema_version": 1,
        "artifact_type": "pre_plabacom_hourly_base_purchase_coverage",
        "periodo": periodo,
        "status": "PASS" if critical == 0 else "FAIL",
        "summary": {
            "status": "ok" if critical == 0 else "fail",
            "critical_errors": critical,
            "warnings": 0,
            "records": details["records"],
        },
        "reference_nulls": details,
    }
    write_json(report_output, coverage_report)
    if critical:
        raise HourlyCalculationError(
            "La base de compra horaria contiene referencias críticas nulas. "
            f"Revise {report_output}."
        )

    connection.execute("DROP TABLE IF EXISTS hourly_silver.base_purchase")
    connection.execute(
        """
        CREATE TABLE hourly_silver.base_purchase AS
        SELECT * FROM hourly_silver.base_purchase_candidate
        """
    )
    connection.execute(
        "DROP TABLE hourly_silver.base_purchase_candidate"
    )

    output.parent.mkdir(parents=True, exist_ok=True)
    connection.execute(
        f"COPY hourly_silver.base_purchase TO {sql_literal(output)} "
        "(FORMAT PARQUET, COMPRESSION ZSTD)"
    )

    totals = connection.execute(
        """
        SELECT
            SUM(energia_retiro_kwh),
            SUM(valor_retiro_clp),
            SUM(energia_retiro_ref_kwh),
            SUM(valor_retiro_ref_clp),
            SUM(energia_compra_nudo_kwh),
            SUM(valor_compra_nudo_clp),
            COUNT(DISTINCT grupo_balance_key),
            COUNT(DISTINCT sistema),
            COUNT(DISTINCT intervalo_ordinal)
        FROM hourly_silver.base_purchase
        """
    ).fetchone()
    return {
        "summary": {
            "status": "ok",
            "critical_errors": 0,
            "warnings": 0,
            "records": details["records"],
        },
        "path": str(output),
        "report_path": str(report_output),
        "reference_nulls": details,
        "totals": {
            "energia_retiro_kwh": float(totals[0] or 0.0),
            "valor_retiro_clp": float(totals[1] or 0.0),
            "energia_retiro_ref_kwh": float(totals[2] or 0.0),
            "valor_retiro_ref_clp": float(totals[3] or 0.0),
            "energia_compra_nudo_kwh": float(totals[4] or 0.0),
            "valor_compra_nudo_clp": float(totals[5] or 0.0),
            "groups": int(totals[6] or 0),
            "systems": int(totals[7] or 0),
            "intervals": int(totals[8] or 0),
        },
        "valuation_policy": "access_round_source_preserved_v1",
    }


def _contract_output_distributor_sql(alias: str = "c") -> str:
    return (
        "CASE "
        f"WHEN UPPER(TRIM(CAST({alias}.grupo_balance_key AS VARCHAR))) "
        "= 'CGE_R_B' "
        f"AND UPPER(TRIM(CAST({alias}.distribuidora AS VARCHAR))) "
        "= 'CGE DISTRIBUCION' "
        "THEN 'CGE_R' "
        f"ELSE TRIM(CAST({alias}.distribuidora AS VARCHAR)) END"
    )


def _create_direct_supplier_allocations(
    connection: duckdb.DuckDBPyConnection,
    *,
    periodo: str,
    allocations: list[dict[str, Any]] | None,
) -> int:
    connection.execute("DROP TABLE IF EXISTS input_direct_supplier_allocations")
    connection.execute(
        """
        CREATE TEMP TABLE input_direct_supplier_allocations (
            policy_id VARCHAR,
            periodo VARCHAR,
            source_owner VARCHAR,
            source_description VARCHAR,
            source_key VARCHAR,
            output_distributor VARCHAR,
            supplier VARCHAR,
            synthetic_codigo_cne VARCHAR
        )
        """
    )
    rows: list[tuple[str, ...]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for raw in allocations or []:
        periods = {str(item).strip() for item in raw.get("periods", [])}
        if periodo not in periods:
            continue
        required = (
            "policy_id",
            "source_owner",
            "source_description",
            "source_key",
            "output_distributor",
            "supplier",
            "synthetic_codigo_cne",
        )
        values = {name: str(raw.get(name, "")).strip() for name in required}
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise HourlyCalculationError(
                "Asignación directa histórica incompleta: "
                f"missing={missing!r}, row={raw!r}."
            )
        identity = (
            periodo,
            values["source_owner"].upper(),
            values["source_description"].upper(),
            values["source_key"].upper(),
        )
        if identity in seen:
            raise HourlyCalculationError(
                "Asignación directa histórica duplicada para la misma firma: "
                f"{identity!r}."
            )
        seen.add(identity)
        rows.append(
            (
                values["policy_id"],
                periodo,
                values["source_owner"],
                values["source_description"],
                values["source_key"],
                values["output_distributor"],
                values["supplier"],
                values["synthetic_codigo_cne"],
            )
        )
    if rows:
        connection.executemany(
            "INSERT INTO input_direct_supplier_allocations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
    return len(rows)


def build_contract_results(
    connection: duckdb.DuckDBPyConnection,
    *,
    periodo: str,
    contract_output: Path,
    supplier_output: Path,
    report_output: Path,
    energy_tolerance_kwh: float,
    money_tolerance_clp: float,
    direct_supplier_allocations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    direct_policy_count = _create_direct_supplier_allocations(
        connection,
        periodo=periodo,
        allocations=direct_supplier_allocations,
    )
    direct_match_sql = """
        b.periodo = a.periodo
        AND UPPER(strip_accents(TRIM(CAST(b.propietario AS VARCHAR))))
            = UPPER(strip_accents(TRIM(a.source_owner)))
        AND UPPER(strip_accents(TRIM(CAST(b.descripcion AS VARCHAR))))
            = UPPER(strip_accents(TRIM(a.source_description)))
        AND UPPER(strip_accents(TRIM(CAST(b.clave AS VARCHAR))))
            = UPPER(strip_accents(TRIM(a.source_key)))
    """

    connection.execute("DROP TABLE IF EXISTS hourly_silver.direct_supplier_base")
    connection.execute(
        f"""
        CREATE TABLE hourly_silver.direct_supplier_base AS
        SELECT
            b.periodo,
            a.policy_id,
            a.output_distributor,
            a.supplier,
            a.synthetic_codigo_cne,
            UPPER(TRIM(CAST(b.propietario AS VARCHAR))) AS source_owner,
            CAST(b.sistema AS VARCHAR) AS sistema,
            COUNT(*) AS source_rows,
            SUM(b.energia_retiro_ref_kwh) AS energia_retiro_ref_kwh,
            SUM(b.valor_retiro_ref_clp) AS valor_retiro_ref_clp,
            SUM(b.energia_compra_nudo_kwh) AS energia_compra_nudo_kwh,
            SUM(b.valor_compra_nudo_clp) AS valor_compra_nudo_clp
        FROM hourly_silver.base_purchase AS b
        INNER JOIN input_direct_supplier_allocations AS a
          ON {direct_match_sql}
        GROUP BY
            b.periodo, a.policy_id, a.output_distributor, a.supplier,
            a.synthetic_codigo_cne,
            UPPER(TRIM(CAST(b.propietario AS VARCHAR))), b.sistema
        """
    )

    connection.execute("DROP TABLE IF EXISTS hourly_silver.base_group_system_regular")
    connection.execute(
        f"""
        CREATE TABLE hourly_silver.base_group_system_regular AS
        SELECT
            b.periodo,
            b.grupo_balance_key,
            b.sistema,
            SUM(b.energia_retiro_ref_kwh) AS energia_retiro_ref_kwh,
            SUM(b.valor_retiro_ref_clp) AS valor_retiro_ref_clp,
            SUM(b.energia_compra_nudo_kwh) AS energia_compra_nudo_kwh,
            SUM(b.valor_compra_nudo_clp) AS valor_compra_nudo_clp
        FROM hourly_silver.base_purchase AS b
        LEFT JOIN input_direct_supplier_allocations AS a
          ON {direct_match_sql}
        WHERE a.policy_id IS NULL
        GROUP BY b.periodo, b.grupo_balance_key, b.sistema
        """
    )

    connection.execute("DROP TABLE IF EXISTS hourly_silver.base_group_system")
    connection.execute(
        """
        CREATE TABLE hourly_silver.base_group_system AS
        SELECT
            periodo,
            grupo_balance_key,
            sistema,
            SUM(energia_retiro_ref_kwh) AS energia_retiro_ref_kwh,
            SUM(valor_retiro_ref_clp) AS valor_retiro_ref_clp,
            SUM(energia_compra_nudo_kwh) AS energia_compra_nudo_kwh,
            SUM(valor_compra_nudo_clp) AS valor_compra_nudo_clp
        FROM hourly_silver.base_purchase
        GROUP BY periodo, grupo_balance_key, sistema
        """
    )

    direct_matched_policies = int(
        _scalar(
            connection,
            "SELECT COUNT(DISTINCT policy_id) FROM hourly_silver.direct_supplier_base",
        )
        or 0
    )
    direct_missing_supplier = int(
        _scalar(
            connection,
            """
            SELECT COUNT(*)
            FROM hourly_silver.direct_supplier_base AS d
            LEFT JOIN input_supplier_mapping AS s
              ON UPPER(TRIM(d.supplier))
               = UPPER(TRIM(s.suministrador_actual_informado))
            WHERE s.codigo_coordinado IS NULL OR s.nombre_corto IS NULL
            """,
        )
        or 0
    )
    unmatched_direct_policies = max(
        0, direct_policy_count - direct_matched_policies
    )

    base_without_contract = connection.execute(
        f"""
        SELECT COUNT(*)
        FROM hourly_silver.base_group_system_regular AS b
        LEFT JOIN (
            SELECT DISTINCT grupo_balance_key
            FROM hourly_silver.contracts
        ) AS c USING (grupo_balance_key)
        WHERE c.grupo_balance_key IS NULL
          AND (
              ABS(b.energia_retiro_ref_kwh) > {float(energy_tolerance_kwh)}
              OR ABS(b.energia_compra_nudo_kwh) > {float(energy_tolerance_kwh)}
              OR ABS(b.valor_retiro_ref_clp) > {float(money_tolerance_clp)}
              OR ABS(b.valor_compra_nudo_clp) > {float(money_tolerance_clp)}
          )
        """
    ).fetchone()[0]
    contracts_without_base = connection.execute(
        """
        SELECT COUNT(*)
        FROM (
            SELECT DISTINCT grupo_balance_key
            FROM hourly_silver.contracts
        ) AS c
        LEFT JOIN (
            SELECT DISTINCT grupo_balance_key
            FROM hourly_silver.base_group_system_regular
        ) AS b USING (grupo_balance_key)
        WHERE b.grupo_balance_key IS NULL
        """
    ).fetchone()[0]

    base_without_contract_samples = connection.execute(
        """
        SELECT b.*
        FROM hourly_silver.base_group_system_regular AS b
        LEFT JOIN (
            SELECT DISTINCT grupo_balance_key
            FROM hourly_silver.contracts
        ) AS c USING (grupo_balance_key)
        WHERE c.grupo_balance_key IS NULL
        ORDER BY ABS(b.valor_compra_nudo_clp) DESC
        LIMIT 30
        """
    ).fetchall()
    coverage_report = {
        "schema_version": 1,
        "artifact_type": "pre_plabacom_hourly_contract_results_coverage",
        "status": (
            "PASS"
            if int(base_without_contract or 0) == 0
            and direct_missing_supplier == 0
            and unmatched_direct_policies == 0
            else "FAIL"
        ),
        "summary": {
            "status": (
                "ok"
                if int(base_without_contract or 0) == 0
                and direct_missing_supplier == 0
                and unmatched_direct_policies == 0
                else "fail"
            ),
            "critical_errors": sum(
                (
                    int(int(base_without_contract or 0) > 0),
                    int(direct_missing_supplier > 0),
                    int(unmatched_direct_policies > 0),
                )
            ),
            "warnings": int(int(contracts_without_base or 0) > 0),
            "records": 0,
        },
        "coverage": {
            "base_groups_without_active_contract": int(
                base_without_contract or 0
            ),
            "contract_groups_without_base": int(contracts_without_base or 0),
            "direct_supplier_policy_count": direct_policy_count,
            "direct_supplier_matched_policies": direct_matched_policies,
            "direct_supplier_unmatched_policies": unmatched_direct_policies,
            "direct_supplier_missing_supplier_identity": direct_missing_supplier,
        },
        "direct_supplier_policy": (
            "exact_source_signature_to_supplier_prorrata_one_v1"
        ),
        "base_groups_without_contract_sample": base_without_contract_samples,
        "direct_supplier_sample": connection.execute(
            """
            SELECT
                policy_id, output_distributor, supplier, synthetic_codigo_cne,
                sistema, source_rows, energia_retiro_ref_kwh,
                valor_retiro_ref_clp, energia_compra_nudo_kwh,
                valor_compra_nudo_clp
            FROM hourly_silver.direct_supplier_base
            ORDER BY policy_id, sistema
            LIMIT 30
            """
        ).fetchall(),
    }
    write_json(report_output, coverage_report)
    if coverage_report["summary"]["critical_errors"]:
        raise HourlyCalculationError(
            "La cobertura contractual horaria no pasó. "
            f"Revise {report_output}."
        )

    connection.execute("DROP TABLE IF EXISTS hourly_gold.contract_results")
    connection.execute(
        f"""
        CREATE TABLE hourly_gold.contract_results AS
        SELECT
            c.periodo,
            c.anio,
            c.mes,
            c.distribuidora AS distribuidora_fuente,
            {_contract_output_distributor_sql("c")} AS distribuidora,
            c.licitacion,
            c.adjudicataria,
            c.suministrador_actual_fuente,
            c.suministrador_actual_efectivo,
            c.codigo_coordinado_suministrador,
            c.razon_social_suministrador,
            c.rut_suministrador,
            c.nombre_corto_suministrador,
            c.tipo_bloque,
            c.bloque,
            c.bloque2,
            c.codigo_cne,
            c.vigencia_inicio,
            c.vigencia_fin,
            c.zona_cge,
            c.reconversion,
            c.grupo_fuente,
            c.grupbalance,
            c.grupo_balance_key,
            b.sistema,
            SUM(b.energia_retiro_ref_kwh * c.prorrata_grupo_balance)
                AS energia_retiro_contrato_kwh,
            SUM(b.valor_retiro_ref_clp * c.prorrata_grupo_balance)
                AS valor_retiro_contrato_clp,
            SUM(b.energia_compra_nudo_kwh * c.prorrata_grupo_balance)
                AS energia_compra_contrato_kwh,
            SUM(b.valor_compra_nudo_clp * c.prorrata_grupo_balance)
                AS valor_compra_contrato_clp,
            SUM(
                (b.valor_retiro_ref_clp - b.valor_compra_nudo_clp)
                * c.prorrata_grupo_balance
            ) AS diferencia_compra_clp,
            SUM(c.energia_mensual_mwh) AS energia_mensual_mwh,
            MAX(c.energia_total_grupo_balance_mwh)
                AS energia_total_grupo_balance_mwh,
            SUM(c.prorrata_grupo_balance) AS prorrata_fuente_agregada
        FROM hourly_silver.base_group_system_regular AS b
        INNER JOIN hourly_silver.contracts AS c
          ON b.periodo = c.periodo
         AND b.grupo_balance_key = c.grupo_balance_key
        GROUP BY
            c.periodo,
            c.anio,
            c.mes,
            c.distribuidora,
            {_contract_output_distributor_sql("c")},
            c.licitacion,
            c.adjudicataria,
            c.suministrador_actual_fuente,
            c.suministrador_actual_efectivo,
            c.codigo_coordinado_suministrador,
            c.razon_social_suministrador,
            c.rut_suministrador,
            c.nombre_corto_suministrador,
            c.tipo_bloque,
            c.bloque,
            c.bloque2,
            c.codigo_cne,
            c.vigencia_inicio,
            c.vigencia_fin,
            c.zona_cge,
            c.reconversion,
            c.grupo_fuente,
            c.grupbalance,
            c.grupo_balance_key,
            b.sistema
        """
    )

    if direct_policy_count:
        connection.execute(
            """
            INSERT INTO hourly_gold.contract_results
            SELECT
                d.periodo,
                CAST(SUBSTR(d.periodo, 1, 4) AS INTEGER) AS anio,
                CAST(SUBSTR(d.periodo, 5, 2) AS INTEGER) AS mes,
                d.output_distributor AS distribuidora_fuente,
                d.output_distributor AS distribuidora,
                'HISTORICAL_DIRECT' AS licitacion,
                d.supplier AS adjudicataria,
                d.source_owner AS suministrador_actual_fuente,
                d.supplier AS suministrador_actual_efectivo,
                s.codigo_coordinado AS codigo_coordinado_suministrador,
                s.razon_social AS razon_social_suministrador,
                s.rut AS rut_suministrador,
                s.nombre_corto AS nombre_corto_suministrador,
                'DIRECT' AS tipo_bloque,
                'DIRECT' AS bloque,
                'DIRECT' AS bloque2,
                d.synthetic_codigo_cne AS codigo_cne,
                '' AS vigencia_inicio,
                '' AS vigencia_fin,
                '' AS zona_cge,
                '' AS reconversion,
                'DIRECT_SUPPLIER' AS grupo_fuente,
                'DIRECT_SUPPLIER' AS grupbalance,
                'DIRECT::' || d.synthetic_codigo_cne AS grupo_balance_key,
                d.sistema,
                d.energia_retiro_ref_kwh AS energia_retiro_contrato_kwh,
                d.valor_retiro_ref_clp AS valor_retiro_contrato_clp,
                d.energia_compra_nudo_kwh AS energia_compra_contrato_kwh,
                d.valor_compra_nudo_clp AS valor_compra_contrato_clp,
                d.valor_retiro_ref_clp - d.valor_compra_nudo_clp
                    AS diferencia_compra_clp,
                d.energia_retiro_ref_kwh / 1000.0 AS energia_mensual_mwh,
                d.energia_retiro_ref_kwh / 1000.0
                    AS energia_total_grupo_balance_mwh,
                1.0 AS prorrata_fuente_agregada
            FROM hourly_silver.direct_supplier_base AS d
            INNER JOIN input_supplier_mapping AS s
              ON UPPER(TRIM(d.supplier))
               = UPPER(TRIM(s.suministrador_actual_informado))
            """
        )

    connection.execute("DROP TABLE IF EXISTS hourly_gold.supplier_results")
    connection.execute(
        """
        CREATE TABLE hourly_gold.supplier_results AS
        SELECT
            periodo,
            distribuidora,
            nombre_corto_suministrador,
            SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
            SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
            SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
            SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
            SUM(diferencia_compra_clp) AS diferencia_compra_clp
        FROM hourly_gold.contract_results
        GROUP BY periodo, distribuidora, nombre_corto_suministrador
        """
    )

    connection.execute(
        """
        CREATE OR REPLACE VIEW gold.vw_resultados_contrato_hourly AS
        SELECT * FROM hourly_gold.contract_results
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE VIEW gold.vw_resultados_suministrador_hourly AS
        SELECT * FROM hourly_gold.supplier_results
        """
    )

    contract_output.parent.mkdir(parents=True, exist_ok=True)
    supplier_output.parent.mkdir(parents=True, exist_ok=True)
    connection.execute(
        f"COPY hourly_gold.contract_results TO {sql_literal(contract_output)} "
        "(FORMAT PARQUET, COMPRESSION ZSTD)"
    )
    connection.execute(
        f"COPY hourly_gold.supplier_results TO {sql_literal(supplier_output)} "
        "(FORMAT PARQUET, COMPRESSION ZSTD)"
    )

    contract_rows = int(
        _scalar(connection, "SELECT COUNT(*) FROM hourly_gold.contract_results") or 0
    )
    supplier_rows = int(
        _scalar(connection, "SELECT COUNT(*) FROM hourly_gold.supplier_results") or 0
    )
    coverage_report["summary"]["records"] = contract_rows
    coverage_report["contract_rows"] = contract_rows
    coverage_report["supplier_rows"] = supplier_rows
    write_json(report_output, coverage_report)
    if contract_rows < 1 or supplier_rows < 1:
        raise HourlyCalculationError(
            "El cálculo contractual horario no generó resultados. "
            f"Revise {report_output}."
        )

    return {
        "summary": {
            "status": "ok",
            "critical_errors": 0,
            "warnings": 1 if int(contracts_without_base or 0) else 0,
            "records": contract_rows,
        },
        "contract_results_path": str(contract_output),
        "supplier_results_path": str(supplier_output),
        "report_path": str(report_output),
        "contract_rows": contract_rows,
        "supplier_rows": supplier_rows,
        "coverage": {
            "base_groups_without_active_contract": int(base_without_contract or 0),
            "contract_groups_without_base": int(contracts_without_base or 0),
            "direct_supplier_policy_count": direct_policy_count,
            "direct_supplier_matched_policies": direct_matched_policies,
            "direct_supplier_unmatched_policies": unmatched_direct_policies,
            "direct_supplier_missing_supplier_identity": direct_missing_supplier,
        },
    }
