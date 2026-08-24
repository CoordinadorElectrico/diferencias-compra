from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date, datetime
from importlib import metadata
from pathlib import Path
from typing import Any, Iterable

import duckdb
import pyarrow.parquet as pq
import yaml
from openpyxl import load_workbook

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.hashing import sha256_file


BASELINE_SCHEMA_VERSION = 1

BRONZE_FILES = {
    "balance_valorizado_regulado_15min": "balance_valorizado_regulado_15min.parquet",
    "cmg_15min": "cmg_15min.parquet",
    "factores_perdida_energia": "factores_perdida_energia.parquet",
}

SILVER_FILES = {
    "contratos_regulados_prorrata_mensual": "contratos_regulados_prorrata_mensual.parquet",
    "balance_regulado_mapeado_15min": "balance_regulado_mapeado_15min.parquet",
    "base_compra_grupo_15min": "base_compra_grupo_15min.parquet",
    "cobertura_contratos_balance": "cobertura_contratos_balance.parquet",
}

GOLD_OBJECTS = (
    "gold.fact_base_compra_valorizada_15min",
    "gold.vw_detalle_contrato_15min",
    "gold.vw_resultado_por_contrato",
    "gold.vw_resultado_por_suministrador",
    "gold.vw_resultado_por_distribuidora",
    "gold.vw_resultado_por_grupo_balance",
    "gold.vw_resultado_por_sistema",
    "gold.vw_resultado_por_nudo_nacional",
    "gold.vw_resultado_por_barra_retiro",
    "gold.vw_resultado_por_barra_compra",
    "audit.audit_cuadres_gold",
    "audit.audit_resumen_gold",
)

# La vista contractual 15-min puede representar cientos de millones de filas.
# Se captura su schema, pero deliberadamente no se ejecuta COUNT(*) global sobre ella.
SKIP_ROW_COUNT_OBJECTS = {
    "gold.vw_detalle_contrato_15min",
}

SUM_CANDIDATES = (
    "energia_mensual_mwh",
    "energia_retiro_kwh",
    "valor_retiro_clp",
    "energia_retiro_ref_kwh",
    "valor_retiro_ref_clp",
    "energia_compra_nudo_kwh",
    "valor_compra_nudo_clp",
    "energia_retiro_contrato_kwh",
    "valor_retiro_contrato_clp",
    "energia_compra_contrato_kwh",
    "valor_compra_contrato_clp",
    "diferencia_compra_clp",
)

DISTINCT_CANDIDATES = (
    "cuarto_hora",
    "nombre_barra_balance",
    "nombre_barra_cmg",
    "clave",
    "nombre_corto_balance",
    "grupo_balance",
    "codigo_cne",
    "distribuidora",
    "nombre_corto_suministrador",
    "codigo_coordinado_suministrador",
    "sistema",
    "nudo_nacional",
    "punto_retiro_armo",
)

VOLATILE_MANIFEST_KEYS = {
    "generated_at",
    "created_at",
    "updated_at",
    "loaded_at",
    "started_at",
    "finished_at",
    "timestamp",
    "run_id",
    "elapsed_seconds",
    "size_bytes",
    "size_human",
    "sha256",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Captura un baseline semántico del flujo PLABACOM existente. "
            "No ejecuta cálculos ni modifica outputs productivos."
        )
    )
    parser.add_argument(
        "--periodo",
        required=True,
        help="Período YYYYMM cuyos outputs existentes se capturarán.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Raíz del repositorio. Por defecto se resuelve desde el directorio actual.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help=(
            "JSON de salida. Por defecto: "
            "tests/regression/plabacom/baselines/{periodo}.json"
        ),
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Permite reemplazar explícitamente un baseline ya existente.",
    )
    return parser.parse_args()


def run_git(root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None

    value = result.stdout.strip()
    return value or None


def package_version() -> str | None:
    try:
        return metadata.version("diferencias-compra")
    except metadata.PackageNotFoundError:
        try:
            from diferencias_compra import __version__
        except (ImportError, AttributeError):
            return None
        return str(__version__)


def relative_path(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(item) for item in value]
    return str(value)


def load_yaml_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise RuntimeError(f"El YAML debe contener un objeto raíz: {path}")
    return data


def iter_path_values(value: Any, key_path: tuple[str, ...] = ()) -> Iterable[tuple[str, str]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from iter_path_values(item, (*key_path, str(key)))
        return

    if isinstance(value, list):
        for index, item in enumerate(value):
            yield from iter_path_values(item, (*key_path, str(index)))
        return

    if not isinstance(value, str):
        return

    # Solo se consideran valores que parezcan rutas a archivos.
    suffix = Path(value).suffix.lower()
    if suffix not in {".csv", ".xlsx", ".xls", ".xlsm", ".yml", ".yaml", ".parquet"}:
        return

    yield ".".join(key_path), value


def add_file_fingerprint(
    *,
    root: Path,
    logical_name: str,
    path: Path,
    result: list[dict[str, Any]],
    required: bool = True,
) -> None:
    resolved = path if path.is_absolute() else root / path
    resolved = resolved.resolve()

    if not resolved.exists():
        if required:
            raise FileNotFoundError(f"No existe el input requerido {logical_name}: {resolved}")
        return

    if not resolved.is_file():
        if required:
            raise RuntimeError(f"El input {logical_name} no es un archivo: {resolved}")
        return

    result.append(
        {
            "logical_name": logical_name,
            "path": relative_path(root, resolved),
            "size_bytes": resolved.stat().st_size,
            "sha256": sha256_file(resolved),
        }
    )


def collect_inputs(cfg: ProjectConfig) -> list[dict[str, Any]]:
    root = cfg.root
    result: list[dict[str, Any]] = []
    seen: set[Path] = set()

    config_paths = {
        "config.base": root / "config" / "base.yml",
        "config.period": root / "config" / "periods" / f"{cfg.periodo}.yml",
        "config.calendar": root / "config" / "calendars" / f"{cfg.anio}.yml",
        "config.annual": root / "config" / "annual" / f"{cfg.anio}.yml",
        "config.semester": root / "config" / "semesters" / f"{cfg.semestre}.yml",
    }

    for logical_name, path in config_paths.items():
        resolved = path.resolve()
        if resolved in seen:
            continue
        add_file_fingerprint(
            root=root,
            logical_name=logical_name,
            path=resolved,
            result=result,
            required=True,
        )
        seen.add(resolved)

    config_documents = {
        "period": cfg.period,
        "annual": load_yaml_file(config_paths["config.annual"]),
        "semester": load_yaml_file(config_paths["config.semester"]),
    }

    for document_name, document in config_documents.items():
        # No se recorren outputs: el baseline de inputs debe identificar solo fuentes/config.
        filtered = {
            key: value
            for key, value in document.items()
            if key in {"inputs", "mappings"}
        }
        for key_path, value in iter_path_values(filtered):
            resolved = Path(value)
            if not resolved.is_absolute():
                resolved = (root / resolved).resolve()
            else:
                resolved = resolved.resolve()

            if resolved in seen:
                continue

            add_file_fingerprint(
                root=root,
                logical_name=f"{document_name}.{key_path}",
                path=resolved,
                result=result,
                required=True,
            )
            seen.add(resolved)

    return sorted(result, key=lambda item: (item["logical_name"], item["path"]))


def arrow_schema_payload(path: Path) -> list[dict[str, str]]:
    parquet_file = pq.ParquetFile(path)
    schema = parquet_file.schema_arrow
    return [
        {
            "name": field.name,
            "type": str(field.type),
            "nullable": field.nullable,
        }
        for field in schema
    ]


def parquet_row_count(path: Path) -> int:
    parquet_file = pq.ParquetFile(path)
    metadata_value = parquet_file.metadata
    if metadata_value is None:
        return 0
    return int(metadata_value.num_rows)


def quote_sql_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def parquet_columns(path: Path) -> list[str]:
    return [field["name"] for field in arrow_schema_payload(path)]


def capture_relation_metrics(
    con: duckdb.DuckDBPyConnection,
    relation_sql: str,
    columns: Iterable[str],
    *,
    include_row_count: bool = True,
) -> dict[str, Any]:
    available = set(columns)
    result: dict[str, Any] = {}

    if include_row_count:
        result["row_count"] = int(
            con.execute(f"SELECT COUNT(*) FROM {relation_sql}").fetchone()[0]
        )

    sum_columns = [column for column in SUM_CANDIDATES if column in available]
    if sum_columns:
        expressions = [
            f"SUM(TRY_CAST({quote_sql_identifier(column)} AS DOUBLE)) AS {quote_sql_identifier(column)}"
            for column in sum_columns
        ]
        row = con.execute(
            f"SELECT {', '.join(expressions)} FROM {relation_sql}"
        ).fetchone()
        result["sums"] = {
            column: (None if value is None else float(value))
            for column, value in zip(sum_columns, row, strict=True)
        }

    distinct_columns = [column for column in DISTINCT_CANDIDATES if column in available]
    if distinct_columns:
        expressions = [
            f"COUNT(DISTINCT {quote_sql_identifier(column)}) AS {quote_sql_identifier(column)}"
            for column in distinct_columns
        ]
        row = con.execute(
            f"SELECT {', '.join(expressions)} FROM {relation_sql}"
        ).fetchone()
        result["distinct_counts"] = {
            column: int(value)
            for column, value in zip(distinct_columns, row, strict=True)
        }

    return result


def capture_parquet(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"No existe Parquet esperado: {path}")

    columns = parquet_columns(path)
    escaped = str(path.resolve()).replace("'", "''")
    con = duckdb.connect(database=":memory:")
    try:
        metrics = capture_relation_metrics(
            con,
            f"read_parquet('{escaped}')",
            columns,
            include_row_count=False,
        )
    finally:
        con.close()

    metrics["row_count"] = parquet_row_count(path)

    return {
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "schema": arrow_schema_payload(path),
        "metrics": metrics,
    }


def capture_parquet_layers(cfg: ProjectConfig) -> dict[str, Any]:
    root = cfg.root
    bronze_dir = root / "data" / "bronze" / "monthly" / str(cfg.anio) / cfg.periodo
    silver_dir = root / "data" / "silver" / "monthly" / str(cfg.anio) / cfg.periodo

    bronze = {
        logical_name: capture_parquet(bronze_dir / filename)
        for logical_name, filename in BRONZE_FILES.items()
    }
    silver = {
        logical_name: capture_parquet(silver_dir / filename)
        for logical_name, filename in SILVER_FILES.items()
    }

    for layer in (bronze, silver):
        for payload in layer.values():
            payload["path"] = relative_path(root, Path(payload["path"]))

    return {
        "bronze": bronze,
        "silver": silver,
    }


def object_schema(
    con: duckdb.DuckDBPyConnection,
    schema_name: str,
    object_name: str,
) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT
            column_name,
            data_type,
            is_nullable,
            ordinal_position
        FROM information_schema.columns
        WHERE table_schema = ?
          AND table_name = ?
        ORDER BY ordinal_position
        """,
        [schema_name, object_name],
    ).fetchall()

    return [
        {
            "name": str(column_name),
            "type": str(data_type),
            "nullable": str(is_nullable).upper() == "YES",
            "ordinal_position": int(ordinal_position),
        }
        for column_name, data_type, is_nullable, ordinal_position in rows
    ]


def capture_duckdb(cfg: ProjectConfig) -> dict[str, Any]:
    root = cfg.root
    database_path = (
        root
        / "warehouse"
        / "monthly"
        / str(cfg.anio)
        / cfg.periodo
        / f"diferencias_compra_{cfg.periodo}.duckdb"
    )

    if not database_path.exists():
        raise FileNotFoundError(f"No existe DuckDB mensual: {database_path}")

    result: dict[str, Any] = {
        "path": relative_path(root, database_path),
        "size_bytes": database_path.stat().st_size,
        "objects": {},
    }

    con = duckdb.connect(str(database_path), read_only=True)
    try:
        for full_name in GOLD_OBJECTS:
            schema_name, object_name = full_name.split(".", maxsplit=1)
            schema_payload = object_schema(con, schema_name, object_name)
            if not schema_payload:
                raise RuntimeError(
                    f"No existe el objeto esperado en DuckDB: {full_name}"
                )

            columns = [item["name"] for item in schema_payload]
            metrics = capture_relation_metrics(
                con,
                full_name,
                columns,
                include_row_count=full_name not in SKIP_ROW_COUNT_OBJECTS,
            )

            result["objects"][full_name] = {
                "schema": schema_payload,
                "metrics": metrics,
            }
    finally:
        con.close()

    return result


def excel_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, float):
        return float(value)
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


def first_meaningful_row(ws: Any, max_scan_rows: int = 20) -> dict[str, Any] | None:
    upper_row = min(ws.max_row or 0, max_scan_rows)
    upper_col = min(ws.max_column or 0, 50)

    for row_index in range(1, upper_row + 1):
        values = [
            excel_value(ws.cell(row=row_index, column=column_index).value)
            for column_index in range(1, upper_col + 1)
        ]
        non_empty = [value for value in values if value not in (None, "")]
        if len(non_empty) >= 2:
            return {
                "row": row_index,
                "values": values,
            }

    return None


def capture_workbook(cfg: ProjectConfig) -> dict[str, Any]:
    root = cfg.root
    workbook_path = (
        root
        / "publish"
        / "monthly"
        / str(cfg.anio)
        / cfg.periodo
        / f"reporte_diferencias_compra_{cfg.periodo}_revision.xlsx"
    )

    if not workbook_path.exists():
        raise FileNotFoundError(f"No existe workbook de revisión: {workbook_path}")

    workbook = load_workbook(
        workbook_path,
        read_only=False,
        data_only=False,
    )
    try:
        sheets: list[dict[str, Any]] = []
        for ws in workbook.worksheets:
            sheets.append(
                {
                    "name": ws.title,
                    "max_row": int(ws.max_row),
                    "max_column": int(ws.max_column),
                    "zoom_scale": ws.sheet_view.zoomScale,
                    "show_grid_lines": ws.sheet_view.showGridLines,
                    "merged_ranges": sorted(str(value) for value in ws.merged_cells.ranges),
                    "first_meaningful_row": first_meaningful_row(ws),
                }
            )
    finally:
        workbook.close()

    return {
        "path": relative_path(root, workbook_path),
        "size_bytes": workbook_path.stat().st_size,
        "sheet_names": [item["name"] for item in sheets],
        "sheets": sheets,
    }


def normalize_manifest(value: Any) -> Any:
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if key in VOLATILE_MANIFEST_KEYS:
                continue
            result[str(key)] = normalize_manifest(item)
        return result

    if isinstance(value, list):
        return [normalize_manifest(item) for item in value]

    return json_safe(value)


def capture_manifest(cfg: ProjectConfig) -> dict[str, Any]:
    root = cfg.root
    path = (
        root
        / "publish"
        / "monthly"
        / str(cfg.anio)
        / cfg.periodo
        / f"manifest_revision_{cfg.periodo}.json"
    )

    if not path.exists():
        raise FileNotFoundError(f"No existe manifest de revisión: {path}")

    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    # Fase 0 congela la semántica productiva v0.3.1. La provenance de v0.4.0
    # es un bloque aditivo validado por tests propios y no debe invalidar esos golden.
    if isinstance(payload, dict):
        payload.pop("execution_provenance", None)

    return {
        "path": relative_path(root, path),
        "normalized": normalize_manifest(payload),
    }


def capture_artifact_sizes(cfg: ProjectConfig) -> dict[str, int]:
    root = cfg.root
    candidates = {
        "duckdb": (
            root
            / "warehouse"
            / "monthly"
            / str(cfg.anio)
            / cfg.periodo
            / f"diferencias_compra_{cfg.periodo}.duckdb"
        ),
        "review_xlsx": (
            root
            / "publish"
            / "monthly"
            / str(cfg.anio)
            / cfg.periodo
            / f"reporte_diferencias_compra_{cfg.periodo}_revision.xlsx"
        ),
        "review_manifest": (
            root
            / "publish"
            / "monthly"
            / str(cfg.anio)
            / cfg.periodo
            / f"manifest_revision_{cfg.periodo}.json"
        ),
    }

    return {
        logical_name: path.stat().st_size
        for logical_name, path in candidates.items()
        if path.exists()
    }


def build_baseline(cfg: ProjectConfig) -> dict[str, Any]:
    root = cfg.root
    git_commit = run_git(root, "rev-parse", "HEAD")
    git_tag = run_git(root, "describe", "--tags", "--exact-match")
    git_status = run_git(root, "status", "--porcelain")

    layers = capture_parquet_layers(cfg)

    return {
        "baseline_schema_version": BASELINE_SCHEMA_VERSION,
        "identity": {
            "periodo": cfg.periodo,
            "anio": cfg.anio,
            "mes": cfg.mes,
            "semestre": cfg.semestre,
            "captured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "git_commit": git_commit,
            "git_tag": git_tag,
            "git_dirty": bool(git_status),
            "package_version": package_version(),
            "python_version": sys.version.split()[0],
        },
        "calendar": {
            "zona_horaria": cfg.calendar_period.get("zona_horaria"),
            "tipo_mes": cfg.calendar_period.get("tipo_mes"),
            "tipo_evento": cfg.calendar_period.get("tipo_evento"),
            "cuartos_base_sin_cambio_horario": cfg.calendar_period.get(
                "cuartos_base_sin_cambio_horario"
            ),
            "ajuste_cuartos_hora": cfg.calendar_period.get("ajuste_cuartos_hora"),
            "cuartos_hora_esperados": cfg.calendar_period.get("cuartos_hora_esperados"),
            "llave_temporal_operacional": cfg.calendar_period.get(
                "llave_temporal_operacional"
            ),
        },
        "inputs": collect_inputs(cfg),
        "bronze": layers["bronze"],
        "silver": layers["silver"],
        "gold": capture_duckdb(cfg),
        "review_workbook": capture_workbook(cfg),
        "review_manifest": capture_manifest(cfg),
        "informational_sizes_bytes": capture_artifact_sizes(cfg),
    }


def main() -> int:
    args = parse_args()
    cfg = load_project_config(periodo=args.periodo, root=args.root)

    output_path = args.output
    if output_path is None:
        output_path = (
            cfg.root
            / "tests"
            / "regression"
            / "plabacom"
            / "baselines"
            / f"{cfg.periodo}.json"
        )
    elif not output_path.is_absolute():
        output_path = cfg.root / output_path

    output_path = output_path.resolve()

    if output_path.exists() and not args.overwrite:
        raise FileExistsError(
            f"El baseline ya existe y no se sobrescribirá automáticamente: {output_path}. "
            "Use --overwrite solo después de una revisión explícita."
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)

    baseline = build_baseline(cfg)
    output_path.write_text(
        json.dumps(json_safe(baseline), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    print(f"Baseline capturado: {relative_path(cfg.root, output_path)}")
    print(f"Periodo: {cfg.periodo}")
    print(f"Git commit: {baseline['identity']['git_commit']}")
    print(f"Git tag: {baseline['identity']['git_tag']}")
    print(f"Git dirty: {baseline['identity']['git_dirty']}")
    print(f"Inputs identificados: {len(baseline['inputs'])}")
    print("El capturador no ejecutó cálculos ni modificó outputs productivos.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
