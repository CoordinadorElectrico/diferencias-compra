from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, datetime
from importlib import metadata
from pathlib import Path
from typing import Any, Iterable, Sequence

import duckdb
import pyarrow.parquet as pq
import yaml
from openpyxl import load_workbook

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.hashing import sha256_file


BASELINE_SCHEMA_VERSION = 1

PERIODO_PATTERN = re.compile(r"^\d{6}$")
GIT_COMMIT_PATTERN = re.compile(r"^[0-9a-fA-F]{40}$")
SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")


@dataclass(frozen=True, slots=True)
class BaselineProvenanceExpectation:
    baseline_reference: str
    expected_commit: str
    expected_tag: str


@dataclass(frozen=True, slots=True)
class GitState:
    commit: str | None
    tag: str | None
    dirty: bool | None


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


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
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
    parser.add_argument(
        "--baseline-reference",
        default=None,
        help=(
            "Referencia autoritativa del golden, por ejemplo v0.3.1. "
            "Debe utilizarse junto con --expected-commit y --expected-tag."
        ),
    )
    parser.add_argument(
        "--expected-commit",
        default=None,
        help=(
            "SHA Git completo de 40 caracteres que debe coincidir exactamente con HEAD. "
            "Debe utilizarse junto con --baseline-reference y --expected-tag."
        ),
    )
    parser.add_argument(
        "--expected-tag",
        default=None,
        help=(
            "Tag Git exacto que debe apuntar a HEAD. "
            "Debe utilizarse junto con --baseline-reference y --expected-commit."
        ),
    )
    return parser.parse_args(argv)


def validate_periodo_argument(periodo: str) -> str:
    normalized = str(periodo).strip()
    if not PERIODO_PATTERN.fullmatch(normalized):
        raise ValueError(
            f"El período debe tener formato YYYYMM. Valor recibido: {periodo!r}"
        )

    month = int(normalized[4:6])
    if month < 1 or month > 12:
        raise ValueError(
            f"El mes del período debe estar entre 01 y 12. Valor recibido: {periodo!r}"
        )

    return normalized


def resolve_authoritative_expectation(
    args: argparse.Namespace,
) -> BaselineProvenanceExpectation | None:
    values = {
        "--baseline-reference": args.baseline_reference,
        "--expected-commit": args.expected_commit,
        "--expected-tag": args.expected_tag,
    }
    present = {name for name, value in values.items() if value is not None}

    if not present:
        return None

    if len(present) != len(values):
        missing = sorted(set(values) - present)
        raise ValueError(
            "La captura autoritativa requiere los tres argumentos: "
            "--baseline-reference, --expected-commit y --expected-tag. "
            f"Faltan: {', '.join(missing)}"
        )

    baseline_reference = str(args.baseline_reference).strip()
    expected_commit = str(args.expected_commit).strip().lower()
    expected_tag = str(args.expected_tag).strip()

    if not baseline_reference:
        raise ValueError("--baseline-reference no puede estar vacío.")
    if not expected_tag:
        raise ValueError("--expected-tag no puede estar vacío.")
    if not GIT_COMMIT_PATTERN.fullmatch(expected_commit):
        raise ValueError(
            "--expected-commit debe ser un SHA Git completo de 40 caracteres hexadecimales."
        )

    return BaselineProvenanceExpectation(
        baseline_reference=baseline_reference,
        expected_commit=expected_commit,
        expected_tag=expected_tag,
    )


def run_git(root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.CalledProcessError):
        return None

    return result.stdout.strip()


def run_git_required(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        raise RuntimeError(
            "Git no está disponible y no puede validarse una captura autoritativa."
        ) from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise RuntimeError(
            f"Falló la validación Git autoritativa: git {' '.join(args)}. "
            f"Detalle: {detail or 'sin detalle'}"
        ) from exc

    return result.stdout.strip()


def capture_git_state(
    root: Path,
    expectation: BaselineProvenanceExpectation | None,
) -> GitState:
    if expectation is None:
        commit = run_git(root, "rev-parse", "HEAD")
        tag = run_git(root, "describe", "--tags", "--exact-match", "HEAD")
        status = run_git(root, "status", "--porcelain=v1", "--untracked-files=all")
        return GitState(
            commit=commit or None,
            tag=tag or None,
            dirty=None if status is None else bool(status),
        )

    commit = run_git_required(root, "rev-parse", "HEAD").lower()
    status = run_git_required(
        root,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
    )
    tag = run_git_required(root, "describe", "--tags", "--exact-match", "HEAD")
    tagged_commit = run_git_required(
        root,
        "rev-list",
        "-n",
        "1",
        expectation.expected_tag,
    ).lower()

    if status:
        preview = "\n".join(status.splitlines()[:20])
        raise RuntimeError(
            "La captura autoritativa exige un worktree Git limpio. "
            f"Cambios detectados:\n{preview}"
        )

    if commit != expectation.expected_commit:
        raise RuntimeError(
            "HEAD no coincide con el commit autoritativo esperado. "
            f"Esperado={expectation.expected_commit} actual={commit}"
        )

    if tag != expectation.expected_tag:
        raise RuntimeError(
            "HEAD no tiene el tag autoritativo exacto esperado. "
            f"Esperado={expectation.expected_tag!r} actual={tag!r}"
        )

    if tagged_commit != expectation.expected_commit:
        raise RuntimeError(
            "El tag autoritativo no apunta al commit esperado. "
            f"Tag={expectation.expected_tag!r} "
            f"esperado={expectation.expected_commit} actual={tagged_commit}"
        )

    return GitState(
        commit=commit,
        tag=tag,
        dirty=False,
    )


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


def logical_input_path(root: Path, path: Path) -> str:
    """Devuelve la ruta lógica configurada sin resolver junctions/symlinks."""
    candidate = path if path.is_absolute() else root / path
    try:
        return candidate.absolute().relative_to(root.absolute()).as_posix()
    except ValueError:
        return str(candidate.absolute())


def add_file_fingerprint(
    *,
    root: Path,
    logical_name: str,
    path: Path,
    result: list[dict[str, Any]],
    required: bool = True,
) -> None:
    candidate = path if path.is_absolute() else root / path
    resolved = candidate.resolve()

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
            "path": logical_input_path(root, candidate),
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
            path=path,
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
            configured = Path(value)
            candidate = configured if configured.is_absolute() else root / configured
            resolved = candidate.resolve()

            if resolved in seen:
                continue

            add_file_fingerprint(
                root=root,
                logical_name=f"{document_name}.{key_path}",
                path=candidate,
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


def validate_baseline_complete(
    baseline: dict[str, Any],
    *,
    expectation: BaselineProvenanceExpectation | None,
) -> None:
    required_top_level = {
        "baseline_schema_version",
        "identity",
        "calendar",
        "inputs",
        "bronze",
        "silver",
        "gold",
        "review_workbook",
        "review_manifest",
        "informational_sizes_bytes",
    }
    missing_top_level = sorted(required_top_level - set(baseline))
    if missing_top_level:
        raise RuntimeError(
            "Baseline incompleto. Faltan bloques: " + ", ".join(missing_top_level)
        )

    identity = baseline["identity"]
    if not isinstance(identity, dict):
        raise RuntimeError("Baseline incompleto: identity debe ser un objeto.")

    validate_periodo_argument(str(identity.get("periodo", "")))

    inputs = baseline["inputs"]
    if not isinstance(inputs, list) or not inputs:
        raise RuntimeError("Baseline incompleto: no se identificaron inputs.")

    for index, item in enumerate(inputs):
        if not isinstance(item, dict):
            raise RuntimeError(f"Baseline incompleto: inputs[{index}] no es un objeto.")

        logical_name = str(item.get("logical_name", "")).strip()
        path = str(item.get("path", "")).strip()
        sha256 = str(item.get("sha256", "")).strip().lower()
        size_bytes = item.get("size_bytes")

        if not logical_name or not path:
            raise RuntimeError(
                f"Baseline incompleto: inputs[{index}] no tiene logical_name/path válidos."
            )
        if not SHA256_PATTERN.fullmatch(sha256):
            raise RuntimeError(
                f"Baseline incompleto: input {logical_name!r} no tiene SHA-256 válido."
            )
        if not isinstance(size_bytes, int) or size_bytes < 0:
            raise RuntimeError(
                f"Baseline incompleto: input {logical_name!r} no tiene size_bytes válido."
            )

    for layer_name, expected_files in (
        ("bronze", BRONZE_FILES),
        ("silver", SILVER_FILES),
    ):
        layer = baseline[layer_name]
        if not isinstance(layer, dict):
            raise RuntimeError(f"Baseline incompleto: {layer_name} debe ser un objeto.")

        missing = sorted(set(expected_files) - set(layer))
        if missing:
            raise RuntimeError(
                f"Baseline incompleto: faltan outputs {layer_name}: {', '.join(missing)}"
            )

        for logical_name in expected_files:
            payload = layer[logical_name]
            if not isinstance(payload, dict):
                raise RuntimeError(
                    f"Baseline incompleto: {layer_name}.{logical_name} debe ser un objeto."
                )
            if not str(payload.get("path", "")).strip():
                raise RuntimeError(
                    f"Baseline incompleto: {layer_name}.{logical_name} no tiene path."
                )
            schema = payload.get("schema")
            metrics = payload.get("metrics")
            if not isinstance(schema, list) or not schema:
                raise RuntimeError(
                    f"Baseline incompleto: {layer_name}.{logical_name} no tiene schema."
                )
            if not isinstance(metrics, dict):
                raise RuntimeError(
                    f"Baseline incompleto: {layer_name}.{logical_name} no tiene metrics."
                )
            row_count = metrics.get("row_count")
            if not isinstance(row_count, int) or row_count <= 0:
                raise RuntimeError(
                    f"Baseline incompleto: {layer_name}.{logical_name} tiene row_count inválido."
                )

    gold = baseline["gold"]
    if not isinstance(gold, dict) or not str(gold.get("path", "")).strip():
        raise RuntimeError("Baseline incompleto: gold no tiene path válido.")

    gold_objects = gold.get("objects")
    if not isinstance(gold_objects, dict):
        raise RuntimeError("Baseline incompleto: gold.objects debe ser un objeto.")

    missing_gold = sorted(set(GOLD_OBJECTS) - set(gold_objects))
    if missing_gold:
        raise RuntimeError(
            "Baseline incompleto: faltan objetos Gold/Audit: " + ", ".join(missing_gold)
        )

    for full_name in GOLD_OBJECTS:
        payload = gold_objects[full_name]
        if not isinstance(payload, dict):
            raise RuntimeError(
                f"Baseline incompleto: gold.objects[{full_name!r}] debe ser un objeto."
            )
        if not isinstance(payload.get("schema"), list) or not payload["schema"]:
            raise RuntimeError(
                f"Baseline incompleto: {full_name} no tiene schema."
            )
        if not isinstance(payload.get("metrics"), dict):
            raise RuntimeError(
                f"Baseline incompleto: {full_name} no tiene metrics."
            )

    workbook = baseline["review_workbook"]
    if not isinstance(workbook, dict) or not str(workbook.get("path", "")).strip():
        raise RuntimeError("Baseline incompleto: review_workbook no tiene path válido.")
    sheet_names = workbook.get("sheet_names")
    sheets = workbook.get("sheets")
    if not isinstance(sheet_names, list) or not sheet_names:
        raise RuntimeError("Baseline incompleto: review_workbook no tiene hojas.")
    if not isinstance(sheets, list) or len(sheets) != len(sheet_names):
        raise RuntimeError(
            "Baseline incompleto: review_workbook.sheets no coincide con sheet_names."
        )

    review_manifest = baseline["review_manifest"]
    if not isinstance(review_manifest, dict):
        raise RuntimeError("Baseline incompleto: review_manifest debe ser un objeto.")
    if not str(review_manifest.get("path", "")).strip():
        raise RuntimeError("Baseline incompleto: review_manifest no tiene path válido.")
    if not isinstance(review_manifest.get("normalized"), dict):
        raise RuntimeError(
            "Baseline incompleto: review_manifest.normalized debe ser un objeto."
        )

    if expectation is None:
        return

    provenance = baseline.get("baseline_provenance")
    if not isinstance(provenance, dict):
        raise RuntimeError(
            "Baseline autoritativo incompleto: falta baseline_provenance."
        )

    expected_provenance = {
        "baseline_reference": expectation.baseline_reference,
        "git_commit": expectation.expected_commit,
        "git_tag": expectation.expected_tag,
        "git_dirty": False,
    }
    if provenance != expected_provenance:
        raise RuntimeError(
            "Baseline autoritativo incompleto: baseline_provenance no coincide "
            f"con la referencia esperada. Esperado={expected_provenance!r} "
            f"actual={provenance!r}"
        )


def build_baseline(
    cfg: ProjectConfig,
    *,
    expectation: BaselineProvenanceExpectation | None = None,
) -> dict[str, Any]:
    root = cfg.root
    git_state = capture_git_state(root, expectation)

    layers = capture_parquet_layers(cfg)

    baseline: dict[str, Any] = {
        "baseline_schema_version": BASELINE_SCHEMA_VERSION,
        "identity": {
            "periodo": cfg.periodo,
            "anio": cfg.anio,
            "mes": cfg.mes,
            "semestre": cfg.semestre,
            "captured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "git_commit": git_state.commit,
            "git_tag": git_state.tag,
            "git_dirty": git_state.dirty,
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

    if expectation is not None:
        baseline["baseline_provenance"] = {
            "baseline_reference": expectation.baseline_reference,
            "git_commit": expectation.expected_commit,
            "git_tag": expectation.expected_tag,
            "git_dirty": False,
        }

    return baseline


def main() -> int:
    args = parse_args()
    periodo = validate_periodo_argument(args.periodo)
    expectation = resolve_authoritative_expectation(args)
    cfg = load_project_config(periodo=periodo, root=args.root)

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

    baseline = build_baseline(cfg, expectation=expectation)
    validate_baseline_complete(baseline, expectation=expectation)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(json_safe(baseline), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    print(f"Baseline capturado: {relative_path(cfg.root, output_path)}")
    print(f"Periodo: {cfg.periodo}")
    print(f"Git commit: {baseline['identity']['git_commit']}")
    print(f"Git tag: {baseline['identity']['git_tag']}")
    print(f"Git dirty: {baseline['identity']['git_dirty']}")
    if expectation is not None:
        print(f"Baseline reference: {expectation.baseline_reference}")
        print("Captura autoritativa: PASS")
    print(f"Inputs identificados: {len(baseline['inputs'])}")
    print("El capturador no ejecutó cálculos ni modificó outputs productivos.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
