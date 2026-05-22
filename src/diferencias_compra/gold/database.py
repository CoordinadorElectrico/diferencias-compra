from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id


BASE_COMPRA_REQUIRED_COLUMNS = [
    "periodo",
    "anio",
    "mes",
    "fuente_balance",
    "cuarto_hora",
    "fecha_medicion_raw",
    "fecha_medicion",
    "nombre_barra_retiro",
    "tension_retiro",
    "punto_retiro_armo",
    "sistema",
    "nudo_nacional",
    "nombre_barra_compra",
    "tension_compra",
    "nombre_barra_cmg",
    "clave",
    "descripcion",
    "nombre_corto_balance",
    "tipo_balance",
    "cmg_retiro_clp_kwh_raw",
    "cmg_compra_clp_kwh",
    "energia_retiro_kwh",
    "valor_retiro_clp",
    "factor_referenciacion",
    "energia_retiro_ref_kwh",
    "valor_retiro_ref_clp",
    "factor_perdida_energia",
    "energia_compra_nudo_kwh",
]

CONTRATOS_REQUIRED_COLUMNS = [
    "periodo",
    "anio",
    "mes",
    "distribuidora",
    "licitacion",
    "adjudicataria",
    "suministrador_actual_raw",
    "codigo_coordinado_suministrador",
    "razon_social_suministrador",
    "rut_suministrador",
    "nombre_corto_suministrador",
    "tipo_bloque",
    "bloque",
    "bloque2",
    "codigo_cne",
    "vigencia_inicio",
    "vigencia_fin",
    "energia_mensual_mwh",
    "grupo_balance",
    "nombre_corto_balance",
    "energia_total_grupo_balance_mwh",
    "prorrata_grupo_balance",
]

COBERTURA_REQUIRED_COLUMNS = [
    "periodo",
    "anio",
    "mes",
    "nombre_corto_balance",
    "estado_cobertura",
    "tiene_contratos",
    "tiene_base_compra",
    "contratos_registros",
    "contratos_distintos",
    "energia_contrato_mensual_mwh",
    "prorrata_suma",
    "base_compra_registros",
    "energia_retiro_ref_mwh",
    "energia_compra_nudo_mwh",
]


@dataclass(frozen=True)
class GoldCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class GoldDatabaseObject:
    schema_name: str
    object_name: str
    object_type: str
    description: str


class GoldDatabaseBuilder:
    """
    Prepara la base DuckDB mensual de la capa gold.

    Esta etapa crea la base analítica mensual y registra las salidas silver
    como vistas consultables dentro de DuckDB.

    Entradas:
        data/silver/monthly/{anio}/{periodo}/base_compra_grupo_15min.parquet
        data/silver/monthly/{anio}/{periodo}/contratos_regulados_prorrata_mensual.parquet
        data/silver/monthly/{anio}/{periodo}/cobertura_contratos_balance.parquet

    Salida principal:
        warehouse/monthly/{anio}/{periodo}/diferencias_compra_{periodo}.duckdb

    Responsabilidad:
        - crear o regenerar la base DuckDB mensual;
        - validar insumos silver mínimos;
        - crear esquemas DuckDB;
        - registrar vistas sobre los Parquet silver;
        - crear tablas de metadata de ejecución;
        - validar que la base queda lista para el cálculo gold.

    Esta etapa NO calcula todavía la Diferencia por Compra.
    Esta etapa NO genera la tabla gold.fact_diferencias_compra_detalle.
    Esta etapa NO exporta resultados finales.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        overwrite: bool = False,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.root = self.cfg.root
        self.overwrite = overwrite

        self.checks: list[GoldCheck] = []

    def add_check(
        self,
        name: str,
        severity: str,
        status: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.checks.append(
            GoldCheck(
                name=name,
                severity=severity,
                status=status,
                message=message,
                details=details or {},
            )
        )

    def has_critical_errors(self) -> bool:
        return any(
            check.severity == "critical" and check.status == "fail"
            for check in self.checks
        )

    def relative_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / str(self.anio) / self.periodo / run_id

    def silver_dir(self) -> Path:
        return (
            self.root
            / "data"
            / "silver"
            / "monthly"
            / str(self.anio)
            / self.periodo
        )

    def database_dir(self) -> Path:
        return (
            self.root
            / "warehouse"
            / "monthly"
            / str(self.anio)
            / self.periodo
        )

    def database_path(self) -> Path:
        return self.database_dir() / f"diferencias_compra_{self.periodo}.duckdb"

    def input_paths(self) -> dict[str, Path]:
        base = self.silver_dir()

        return {
            "base_compra_grupo": base / "base_compra_grupo_15min.parquet",
            "contratos_regulados_prorrata_mensual": (
                base / "contratos_regulados_prorrata_mensual.parquet"
            ),
            "cobertura_contratos_balance": (
                base / "cobertura_contratos_balance.parquet"
            ),
        }

    def expected_database_objects(self) -> list[GoldDatabaseObject]:
        return [
            GoldDatabaseObject(
                schema_name="silver",
                object_name="base_compra_grupo_15min",
                object_type="VIEW",
                description="Vista sobre base silver de compra por grupo balance.",
            ),
            GoldDatabaseObject(
                schema_name="silver",
                object_name="contratos_regulados_prorrata_mensual",
                object_type="VIEW",
                description="Vista sobre contratos silver prorrateados.",
            ),
            GoldDatabaseObject(
                schema_name="silver",
                object_name="cobertura_contratos_balance",
                object_type="VIEW",
                description="Vista sobre control silver de cobertura contratos-balance.",
            ),
            GoldDatabaseObject(
                schema_name="meta",
                object_name="run_info",
                object_type="TABLE",
                description="Metadata de ejecución de la preparación gold.",
            ),
            GoldDatabaseObject(
                schema_name="meta",
                object_name="input_files",
                object_type="TABLE",
                description="Metadata de archivos silver registrados en DuckDB.",
            ),
        ]

    def escape_sql_string(self, value: str) -> str:
        return value.replace("'", "''")

    def parquet_sql_path(self, path: Path) -> str:
        return self.escape_sql_string(path.resolve().as_posix())

    def query_to_dicts(
        self,
        con: duckdb.DuckDBPyConnection,
        sql: str,
        parameters: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        cursor = con.execute(sql, parameters or [])
        columns = [description[0] for description in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def connect(self, database_path: Path) -> duckdb.DuckDBPyConnection:
        ensure_dir(database_path.parent)
        return duckdb.connect(str(database_path))

    def configure_connection(self, con: duckdb.DuckDBPyConnection) -> None:
        statements = [
            "SET preserve_insertion_order = false",
            "PRAGMA disable_progress_bar",
        ]

        applied: list[str] = []
        skipped: list[dict[str, str]] = []

        for statement in statements:
            try:
                con.execute(statement)
                applied.append(statement)
            except Exception as exc:
                skipped.append(
                    {
                        "statement": statement,
                        "reason": str(exc),
                    }
                )

        self.add_check(
            name="database.connection_config",
            severity="info",
            status="ok",
            message="Configuración de conexión DuckDB aplicada.",
            details={
                "applied": applied,
                "skipped": skipped,
            },
        )

    def validate_input_files(self, input_paths: dict[str, Path]) -> bool:
        ok = True

        for name, path in input_paths.items():
            if not path.exists():
                self.add_check(
                    name=f"{name}.existe",
                    severity="critical",
                    status="fail",
                    message=f"No existe archivo silver requerido: {path}",
                    details={"path": str(path)},
                )
                ok = False
                continue

            if not path.is_file():
                self.add_check(
                    name=f"{name}.tipo",
                    severity="critical",
                    status="fail",
                    message=f"La ruta no corresponde a un archivo: {path}",
                    details={"path": str(path)},
                )
                ok = False
                continue

            size = path.stat().st_size

            self.add_check(
                name=f"{name}.existe",
                severity="critical",
                status="ok",
                message=f"Archivo silver encontrado: {human_size(size)}",
                details={
                    "path": self.relative_path(path),
                    "size_bytes": size,
                    "size_human": human_size(size),
                },
            )

        return ok

    def validate_schema(
        self,
        file_path: Path,
        required_columns: list[str],
        check_prefix: str,
    ) -> bool:
        schema = pl.scan_parquet(file_path).collect_schema()
        available_columns = schema.names()

        missing = [
            column for column in required_columns if column not in available_columns
        ]

        if missing:
            self.add_check(
                name=f"{check_prefix}.columnas_obligatorias",
                severity="critical",
                status="fail",
                message="Faltan columnas obligatorias para gold.",
                details={
                    "missing": missing,
                    "available_columns": available_columns,
                    "path": self.relative_path(file_path),
                },
            )
            return False

        self.add_check(
            name=f"{check_prefix}.columnas_obligatorias",
            severity="critical",
            status="ok",
            message="Columnas obligatorias disponibles para gold.",
            details={
                "columns": available_columns,
                "path": self.relative_path(file_path),
            },
        )
        return True

    def validate_database_output_path(self, database_path: Path) -> bool:
        if database_path.exists() and not self.overwrite:
            self.add_check(
                name="database.sobrescritura",
                severity="critical",
                status="fail",
                message=(
                    "La base DuckDB gold ya existe. "
                    "Use --overwrite para regenerarla."
                ),
                details={"path": self.relative_path(database_path)},
            )
            return False

        self.add_check(
            name="database.salida_preparada",
            severity="critical",
            status="ok",
            message="Ruta de base DuckDB preparada.",
            details={
                "path": self.relative_path(database_path),
                "overwrite": self.overwrite,
            },
        )
        return True

    def remove_existing_database(self, database_path: Path) -> None:
        candidates = [
            database_path,
            database_path.with_suffix(database_path.suffix + ".wal"),
            database_path.with_suffix(database_path.suffix + ".tmp"),
        ]

        removed: list[str] = []

        for path in candidates:
            if path.exists():
                path.unlink()
                removed.append(str(path))

        if removed:
            self.add_check(
                name="database.limpieza_previa",
                severity="info",
                status="ok",
                message="Base DuckDB previa eliminada por overwrite.",
                details={"removed": removed},
            )

    def create_schemas(self, con: duckdb.DuckDBPyConnection) -> None:
        schemas = ["silver", "gold", "audit", "meta"]

        for schema in schemas:
            con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")

        self.add_check(
            name="database.schemas",
            severity="critical",
            status="ok",
            message="Esquemas DuckDB creados o verificados.",
            details={"schemas": schemas},
        )

    def create_silver_views(
        self,
        con: duckdb.DuckDBPyConnection,
        input_paths: dict[str, Path],
    ) -> None:
        view_specs = [
            (
                "silver",
                "base_compra_grupo_15min",
                input_paths["base_compra_grupo"],
            ),
            (
                "silver",
                "contratos_regulados_prorrata_mensual",
                input_paths["contratos_regulados_prorrata_mensual"],
            ),
            (
                "silver",
                "cobertura_contratos_balance",
                input_paths["cobertura_contratos_balance"],
            ),
        ]

        for schema_name, view_name, path in view_specs:
            parquet_path = self.parquet_sql_path(path)
            con.execute(
                f"""
                CREATE OR REPLACE VIEW {schema_name}.{view_name} AS
                SELECT *
                FROM read_parquet('{parquet_path}')
                """
            )

        self.add_check(
            name="database.silver_views",
            severity="critical",
            status="ok",
            message="Vistas DuckDB sobre salidas silver creadas correctamente.",
            details={
                "views": [
                    f"{schema_name}.{view_name}"
                    for schema_name, view_name, _ in view_specs
                ]
            },
        )

    def create_metadata_tables(
        self,
        con: duckdb.DuckDBPyConnection,
        input_paths: dict[str, Path],
        run_id: str,
        started_at: datetime,
    ) -> None:
        started_at_text = started_at.isoformat(timespec="seconds")
        root_text = self.escape_sql_string(str(self.root))
        database_text = self.escape_sql_string(str(self.database_path()))

        con.execute("DROP TABLE IF EXISTS meta.run_info")
        con.execute(
            f"""
            CREATE TABLE meta.run_info AS
            SELECT
                'diferencias-compra'::VARCHAR AS automatizacion,
                'gold_database'::VARCHAR AS etapa,
                '{self.periodo}'::VARCHAR AS periodo,
                {self.anio}::INTEGER AS anio,
                {self.mes}::INTEGER AS mes,
                '{self.escape_sql_string(run_id)}'::VARCHAR AS run_id,
                '{self.escape_sql_string(started_at_text)}'::VARCHAR AS created_at,
                '{root_text}'::VARCHAR AS root,
                '{database_text}'::VARCHAR AS database_path,
                {str(self.overwrite).lower()}::BOOLEAN AS overwrite
            """
        )

        rows_sql: list[str] = []

        for name, path in input_paths.items():
            source_path = self.escape_sql_string(str(path))
            rel_path = self.escape_sql_string(self.relative_path(path))
            size_bytes = path.stat().st_size if path.exists() else 0
            size_human = self.escape_sql_string(
                human_size(size_bytes) if path.exists() else "0 B"
            )
            rows_sql.append(
                "("
                f"'{self.escape_sql_string(name)}', "
                f"'{source_path}', "
                f"'{rel_path}', "
                f"{size_bytes}, "
                f"'{size_human}'"
                ")"
            )

        values_sql = ",\n".join(rows_sql)

        con.execute("DROP TABLE IF EXISTS meta.input_files")
        con.execute(
            f"""
            CREATE TABLE meta.input_files AS
            SELECT *
            FROM (
                VALUES
                {values_sql}
            ) AS t(
                input_name,
                source_path,
                relative_path,
                size_bytes,
                size_human
            )
            """
        )

        self.add_check(
            name="database.metadata",
            severity="critical",
            status="ok",
            message="Tablas de metadata creadas correctamente.",
            details={"tables": ["meta.run_info", "meta.input_files"]},
        )

    def validate_silver_views_content(self, con: duckdb.DuckDBPyConnection) -> None:
        row_counts = con.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM silver.base_compra_grupo_15min) AS base_compra_rows,
                (SELECT COUNT(*) FROM silver.contratos_regulados_prorrata_mensual) AS contratos_rows,
                (SELECT COUNT(*) FROM silver.cobertura_contratos_balance) AS cobertura_rows
            """
        ).fetchone()

        base_compra_rows = int(row_counts[0] or 0)
        contratos_rows = int(row_counts[1] or 0)
        cobertura_rows = int(row_counts[2] or 0)

        if base_compra_rows <= 0:
            self.add_check(
                name="database.base_compra_rows",
                severity="critical",
                status="fail",
                message="La vista silver.base_compra_grupo_15min no contiene registros.",
                details={"rows": base_compra_rows},
            )
        else:
            self.add_check(
                name="database.base_compra_rows",
                severity="critical",
                status="ok",
                message="La vista silver.base_compra_grupo_15min contiene registros.",
                details={"rows": base_compra_rows},
            )

        if contratos_rows <= 0:
            self.add_check(
                name="database.contratos_rows",
                severity="critical",
                status="fail",
                message=(
                    "La vista silver.contratos_regulados_prorrata_mensual "
                    "no contiene registros."
                ),
                details={"rows": contratos_rows},
            )
        else:
            self.add_check(
                name="database.contratos_rows",
                severity="critical",
                status="ok",
                message=(
                    "La vista silver.contratos_regulados_prorrata_mensual "
                    "contiene registros."
                ),
                details={"rows": contratos_rows},
            )

        if cobertura_rows <= 0:
            self.add_check(
                name="database.cobertura_rows",
                severity="critical",
                status="fail",
                message=(
                    "La vista silver.cobertura_contratos_balance no contiene registros."
                ),
                details={"rows": cobertura_rows},
            )
        else:
            self.add_check(
                name="database.cobertura_rows",
                severity="critical",
                status="ok",
                message="La vista silver.cobertura_contratos_balance contiene registros.",
                details={"rows": cobertura_rows},
            )

    def validate_period_consistency(self, con: duckdb.DuckDBPyConnection) -> None:
        checks = [
            (
                "silver.base_compra_grupo_15min",
                "base_compra_grupo_15min",
            ),
            (
                "silver.contratos_regulados_prorrata_mensual",
                "contratos_regulados_prorrata_mensual",
            ),
            (
                "silver.cobertura_contratos_balance",
                "cobertura_contratos_balance",
            ),
        ]

        inconsistencies: list[dict[str, Any]] = []

        for view_name, logical_name in checks:
            row = con.execute(
                f"""
                SELECT
                    COUNT(*) AS total_rows,
                    SUM(
                        CASE
                            WHEN CAST(periodo AS VARCHAR) <> '{self.periodo}'
                              OR CAST(anio AS INTEGER) <> {self.anio}
                              OR CAST(mes AS INTEGER) <> {self.mes}
                            THEN 1
                            ELSE 0
                        END
                    ) AS inconsistent_rows
                FROM {view_name}
                """
            ).fetchone()

            total_rows = int(row[0] or 0)
            inconsistent_rows = int(row[1] or 0)

            if inconsistent_rows > 0:
                inconsistencies.append(
                    {
                        "view": logical_name,
                        "total_rows": total_rows,
                        "inconsistent_rows": inconsistent_rows,
                    }
                )

        if inconsistencies:
            self.add_check(
                name="silver.periodo",
                severity="critical",
                status="fail",
                message=(
                    "Existen registros silver con período, año o mes distinto "
                    "al solicitado."
                ),
                details={
                    "expected": {
                        "periodo": self.periodo,
                        "anio": self.anio,
                        "mes": self.mes,
                    },
                    "inconsistencies": inconsistencies,
                },
            )
        else:
            self.add_check(
                name="silver.periodo",
                severity="critical",
                status="ok",
                message="Las vistas silver corresponden al período solicitado.",
                details={
                    "periodo": self.periodo,
                    "anio": self.anio,
                    "mes": self.mes,
                },
            )

    def validate_silver_readiness(self, con: duckdb.DuckDBPyConnection) -> None:
        coverage = con.execute(
            """
            SELECT
                estado_cobertura,
                COUNT(*) AS grupos
            FROM silver.cobertura_contratos_balance
            GROUP BY estado_cobertura
            ORDER BY estado_cobertura
            """
        ).fetchall()

        coverage_details = [
            {"estado_cobertura": row[0], "grupos": int(row[1])}
            for row in coverage
        ]

        not_ok = con.execute(
            """
            SELECT COUNT(*)
            FROM silver.cobertura_contratos_balance
            WHERE estado_cobertura <> 'ok'
               OR estado_cobertura IS NULL
            """
        ).fetchone()[0]

        if int(not_ok or 0) > 0:
            examples = self.query_to_dicts(
                con,
                """
                SELECT
                    nombre_corto_balance,
                    estado_cobertura,
                    contratos_registros,
                    base_compra_registros,
                    energia_contrato_mensual_mwh,
                    energia_retiro_ref_mwh,
                    energia_compra_nudo_mwh
                FROM silver.cobertura_contratos_balance
                WHERE estado_cobertura <> 'ok'
                   OR estado_cobertura IS NULL
                ORDER BY nombre_corto_balance
                LIMIT 100
                """,
            )

            self.add_check(
                name="silver.cobertura",
                severity="critical",
                status="fail",
                message=(
                    "Existen grupos sin cobertura completa entre contratos y base compra."
                ),
                details={
                    "not_ok_groups": int(not_ok or 0),
                    "coverage_summary": coverage_details,
                    "examples": examples,
                },
            )
        else:
            self.add_check(
                name="silver.cobertura",
                severity="critical",
                status="ok",
                message="Todos los grupos tienen cobertura completa para gold.",
                details={"coverage_summary": coverage_details},
            )

        invalid_prorrata = con.execute(
            """
            SELECT COUNT(*)
            FROM silver.cobertura_contratos_balance
            WHERE tiene_contratos
              AND (
                    prorrata_suma IS NULL
                 OR ABS(prorrata_suma - 1.0) > 1e-8
              )
            """
        ).fetchone()[0]

        if int(invalid_prorrata or 0) > 0:
            examples = self.query_to_dicts(
                con,
                """
                SELECT
                    nombre_corto_balance,
                    prorrata_suma,
                    contratos_registros,
                    contratos_distintos
                FROM silver.cobertura_contratos_balance
                WHERE tiene_contratos
                  AND (
                        prorrata_suma IS NULL
                     OR ABS(prorrata_suma - 1.0) > 1e-8
                  )
                ORDER BY nombre_corto_balance
                LIMIT 100
                """,
            )

            self.add_check(
                name="silver.prorrata",
                severity="critical",
                status="fail",
                message="Existen grupos con prorrata contractual distinta de 1.",
                details={
                    "groups": int(invalid_prorrata or 0),
                    "examples": examples,
                },
            )
        else:
            self.add_check(
                name="silver.prorrata",
                severity="critical",
                status="ok",
                message="Todos los grupos contractuales tienen prorrata igual a 1.",
                details={"tolerance": 1e-8},
            )

        nulls = con.execute(
            """
            SELECT
                SUM(
                    CASE
                        WHEN nombre_corto_balance IS NULL
                          OR TRIM(nombre_corto_balance) = ''
                        THEN 1 ELSE 0
                    END
                ) AS nombre_corto_balance_nulls,
                SUM(CASE WHEN cmg_compra_clp_kwh IS NULL THEN 1 ELSE 0 END) AS cmg_compra_nulls,
                SUM(CASE WHEN energia_retiro_ref_kwh IS NULL THEN 1 ELSE 0 END) AS energia_retiro_ref_nulls,
                SUM(CASE WHEN valor_retiro_ref_clp IS NULL THEN 1 ELSE 0 END) AS valor_retiro_ref_nulls,
                SUM(CASE WHEN energia_compra_nudo_kwh IS NULL THEN 1 ELSE 0 END) AS energia_compra_nudo_nulls
            FROM silver.base_compra_grupo_15min
            """
        ).fetchone()

        null_summary = {
            "nombre_corto_balance_nulls": int(nulls[0] or 0),
            "cmg_compra_nulls": int(nulls[1] or 0),
            "energia_retiro_ref_nulls": int(nulls[2] or 0),
            "valor_retiro_ref_nulls": int(nulls[3] or 0),
            "energia_compra_nudo_nulls": int(nulls[4] or 0),
        }

        if sum(null_summary.values()) > 0:
            self.add_check(
                name="silver.base_compra_nulos",
                severity="critical",
                status="fail",
                message="Existen campos nulos críticos en base_compra para gold.",
                details=null_summary,
            )
        else:
            self.add_check(
                name="silver.base_compra_nulos",
                severity="critical",
                status="ok",
                message="No existen nulos críticos en base_compra para gold.",
                details=null_summary,
            )

        contract_nulls = con.execute(
            """
            SELECT
                SUM(
                    CASE
                        WHEN nombre_corto_balance IS NULL
                          OR TRIM(nombre_corto_balance) = ''
                        THEN 1 ELSE 0
                    END
                ) AS nombre_corto_balance_nulls,
                SUM(
                    CASE
                        WHEN codigo_cne IS NULL
                          OR TRIM(CAST(codigo_cne AS VARCHAR)) = ''
                        THEN 1 ELSE 0
                    END
                ) AS codigo_cne_nulls,
                SUM(CASE WHEN prorrata_grupo_balance IS NULL THEN 1 ELSE 0 END) AS prorrata_nulls,
                SUM(CASE WHEN energia_mensual_mwh IS NULL THEN 1 ELSE 0 END) AS energia_mensual_nulls
            FROM silver.contratos_regulados_prorrata_mensual
            """
        ).fetchone()

        contract_null_summary = {
            "nombre_corto_balance_nulls": int(contract_nulls[0] or 0),
            "codigo_cne_nulls": int(contract_nulls[1] or 0),
            "prorrata_nulls": int(contract_nulls[2] or 0),
            "energia_mensual_nulls": int(contract_nulls[3] or 0),
        }

        if sum(contract_null_summary.values()) > 0:
            self.add_check(
                name="silver.contratos_nulos",
                severity="critical",
                status="fail",
                message="Existen campos nulos críticos en contratos para gold.",
                details=contract_null_summary,
            )
        else:
            self.add_check(
                name="silver.contratos_nulos",
                severity="critical",
                status="ok",
                message="No existen nulos críticos en contratos para gold.",
                details=contract_null_summary,
            )

        zero_energy_groups = con.execute(
            """
            SELECT COUNT(*)
            FROM silver.cobertura_contratos_balance
            WHERE tiene_base_compra
              AND COALESCE(energia_retiro_ref_mwh, 0) = 0
            """
        ).fetchone()[0]

        if int(zero_energy_groups or 0) > 0:
            examples = self.query_to_dicts(
                con,
                """
                SELECT
                    nombre_corto_balance,
                    estado_cobertura,
                    contratos_registros,
                    energia_contrato_mensual_mwh,
                    base_compra_registros,
                    energia_retiro_ref_mwh,
                    energia_compra_nudo_mwh
                FROM silver.cobertura_contratos_balance
                WHERE tiene_base_compra
                  AND COALESCE(energia_retiro_ref_mwh, 0) = 0
                ORDER BY nombre_corto_balance
                LIMIT 100
                """,
            )

            self.add_check(
                name="silver.energia_balance_cero",
                severity="warning",
                status="warn",
                message=(
                    "Existen grupos con base compra y energía referenciada igual a cero. "
                    "No bloquea gold, pero debe quedar observado."
                ),
                details={
                    "groups": int(zero_energy_groups or 0),
                    "examples": examples,
                },
            )
        else:
            self.add_check(
                name="silver.energia_balance_cero",
                severity="info",
                status="ok",
                message="No existen grupos con energía referenciada igual a cero.",
                details={"groups": 0},
            )

    def validate_database_objects(self, con: duckdb.DuckDBPyConnection) -> None:
        missing: list[dict[str, str]] = []
        found: list[dict[str, str]] = []

        for obj in self.expected_database_objects():
            count = con.execute(
                """
                SELECT COUNT(*)
                FROM information_schema.tables
                WHERE table_schema = ?
                  AND table_name = ?
                """,
                [obj.schema_name, obj.object_name],
            ).fetchone()[0]

            item = {
                "schema": obj.schema_name,
                "name": obj.object_name,
                "type": obj.object_type,
                "description": obj.description,
            }

            if int(count or 0) == 0:
                missing.append(item)
            else:
                found.append(item)

        if missing:
            self.add_check(
                name="database.objects",
                severity="critical",
                status="fail",
                message="Faltan objetos esperados en la base DuckDB.",
                details={"missing": missing, "found": found},
            )
        else:
            self.add_check(
                name="database.objects",
                severity="critical",
                status="ok",
                message="Todos los objetos esperados existen en la base DuckDB.",
                details={"objects": found},
            )

    def checkpoint_database(self, con: duckdb.DuckDBPyConnection) -> None:
        try:
            con.execute("CHECKPOINT")
            self.add_check(
                name="database.checkpoint",
                severity="info",
                status="ok",
                message="Checkpoint DuckDB ejecutado correctamente.",
                details={},
            )
        except Exception as exc:
            self.add_check(
                name="database.checkpoint",
                severity="warning",
                status="warn",
                message="No se pudo ejecutar CHECKPOINT DuckDB.",
                details={"reason": str(exc)},
            )

    def get_database_metadata(
        self,
        con: duckdb.DuckDBPyConnection,
        database_path: Path,
    ) -> dict[str, Any]:
        objects = self.query_to_dicts(
            con,
            """
            SELECT
                table_schema,
                table_name,
                table_type
            FROM information_schema.tables
            WHERE table_schema IN ('silver', 'gold', 'audit', 'meta')
            ORDER BY table_schema, table_name
            """,
        )

        return {
            "archivo": self.relative_path(database_path),
            "exists": database_path.exists(),
            "size_bytes": database_path.stat().st_size if database_path.exists() else 0,
            "size_human": (
                human_size(database_path.stat().st_size)
                if database_path.exists()
                else "0 B"
            ),
            "objects": objects,
        }

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)

        run_dir = self.run_dir(run_id)
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        input_paths = self.input_paths()
        database_path = self.database_path()
        output: dict[str, Any] | None = None

        inputs_ok = self.validate_input_files(input_paths)
        output_ok = self.validate_database_output_path(database_path)

        if inputs_ok:
            schema_checks = [
                self.validate_schema(
                    file_path=input_paths["base_compra_grupo"],
                    required_columns=BASE_COMPRA_REQUIRED_COLUMNS,
                    check_prefix="base_compra_grupo",
                ),
                self.validate_schema(
                    file_path=input_paths["contratos_regulados_prorrata_mensual"],
                    required_columns=CONTRATOS_REQUIRED_COLUMNS,
                    check_prefix="contratos_regulados_prorrata_mensual",
                ),
                self.validate_schema(
                    file_path=input_paths["cobertura_contratos_balance"],
                    required_columns=COBERTURA_REQUIRED_COLUMNS,
                    check_prefix="cobertura_contratos_balance",
                ),
            ]
        else:
            schema_checks = [False]

        if inputs_ok and output_ok and all(schema_checks):
            if self.overwrite:
                self.remove_existing_database(database_path)

            con: duckdb.DuckDBPyConnection | None = None

            try:
                con = self.connect(database_path)
                self.configure_connection(con)
                self.create_schemas(con)
                self.create_silver_views(con, input_paths)
                self.create_metadata_tables(con, input_paths, run_id, started_at)
                self.validate_silver_views_content(con)
                self.validate_period_consistency(con)
                self.validate_silver_readiness(con)
                self.validate_database_objects(con)
                self.checkpoint_database(con)

                output = self.get_database_metadata(con, database_path)

                if output["exists"]:
                    self.add_check(
                        name="database.archivo",
                        severity="critical",
                        status="ok",
                        message="Base DuckDB gold creada correctamente.",
                        details=output,
                    )
                else:
                    self.add_check(
                        name="database.archivo",
                        severity="critical",
                        status="fail",
                        message="No se encontró la base DuckDB después de crearla.",
                        details={"path": self.relative_path(database_path)},
                    )

            except Exception as exc:
                self.add_check(
                    name="gold_database.procesamiento",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo preparar la base DuckDB gold: {exc}",
                    details={
                        "periodo": self.periodo,
                        "anio": self.anio,
                        "mes": self.mes,
                        "database_path": str(database_path),
                    },
                )
            finally:
                if con is not None:
                    con.close()

        finished_at = datetime.now()

        critical_errors = sum(
            1
            for check in self.checks
            if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(1 for check in self.checks if check.severity == "warning")
        ok = sum(1 for check in self.checks if check.status == "ok")

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "gold_database",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "elapsed_seconds": round((finished_at - started_at).total_seconds(), 3),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "database": output,
            "inputs": {
                name: {
                    "archivo": self.relative_path(path),
                    "exists": path.exists(),
                    "size_bytes": path.stat().st_size if path.exists() else 0,
                    "size_human": (
                        human_size(path.stat().st_size) if path.exists() else "0 B"
                    ),
                }
                for name, path in input_paths.items()
            },
            "overwrite": self.overwrite,
            "summary": {
                "status": "fail" if critical_errors else "ok",
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "database_path": str(database_path),
            },
            "checks": [asdict(check) for check in self.checks],
        }

        manifest_path = manifest_dir / f"gold_database_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path = logs_dir / f"gold_database_{self.periodo}.log"
        log_path.write_text(_build_log_text(report), encoding="utf-8")

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
        }

        return report


def _build_log_text(report: dict[str, Any]) -> str:
    lines = [
        f"Automatización: {report['automatizacion']}",
        f"Etapa: {report['etapa']}",
        f"Período: {report['periodo']}",
        f"Año: {report['anio']}",
        f"Mes: {report['mes']}",
        f"Run ID: {report['run_id']}",
        f"Estado: {report['summary']['status']}",
        f"Duración segundos: {report['elapsed_seconds']}",
        f"Errores críticos: {report['summary']['critical_errors']}",
        f"Advertencias: {report['summary']['warnings']}",
        f"Database path: {report['summary']['database_path']}",
        "",
        "Checks:",
    ]

    for check in report["checks"]:
        lines.append(
            f"- [{check['status'].upper()}] [{check['severity']}] "
            f"{check['name']}: {check['message']}"
        )

    if report.get("database"):
        database = report["database"]
        lines.append("")
        lines.append("Database:")
        lines.append(
            f"- {database['archivo']} "
            f"(exists={database['exists']}, size={database['size_human']})"
        )

        if database.get("objects"):
            lines.append("")
            lines.append("Objects:")
            for obj in database["objects"]:
                lines.append(
                    f"- {obj['table_schema']}.{obj['table_name']} "
                    f"({obj['table_type']})"
                )

    return "\n".join(lines) + "\n"


def build_gold_database(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    builder = GoldDatabaseBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    return builder.run()


def render_gold_database_report(report: dict[str, Any]) -> None:
    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
    except ImportError:
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return

    console = Console()
    summary = report["summary"]

    status_render = (
        "[green]OK[/green]" if summary["status"] == "ok" else "[red]FAIL[/red]"
    )

    panel_text = (
        f"[bold]Período:[/bold] {report['periodo']}\n"
        f"[bold]Año:[/bold] {report['anio']}\n"
        f"[bold]Mes:[/bold] {report['mes']}\n"
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status_render}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos\n"
        f"[bold]Base DuckDB:[/bold] {summary['database_path']}"
    )

    console.print(Panel(panel_text, title="Gold - DuckDB mensual"))

    checks_table = Table(show_header=True, header_style="bold")
    checks_table.add_column("Estado", width=8)
    checks_table.add_column("Severidad", width=10)
    checks_table.add_column("Check", width=60)
    checks_table.add_column("Mensaje")

    for check in report["checks"]:
        if check["status"] == "ok":
            status_text = "[green]OK[/green]"
        elif check["status"] == "warn":
            status_text = "[yellow]WARN[/yellow]"
        else:
            status_text = "[red]FAIL[/red]"

        checks_table.add_row(
            status_text,
            check["severity"],
            check["name"],
            check["message"],
        )

    console.print(checks_table)

    database = report.get("database")

    if database:
        console.print("")

        db_table = Table(show_header=True, header_style="bold")
        db_table.add_column("Existe", width=8)
        db_table.add_column("Tamaño", justify="right")
        db_table.add_column("Archivo")

        db_table.add_row(
            "Sí" if database["exists"] else "No",
            database["size_human"],
            database["archivo"],
        )

        console.print(db_table)

        objects = database.get("objects") or []

        if objects:
            objects_table = Table(show_header=True, header_style="bold")
            objects_table.add_column("Schema", width=12)
            objects_table.add_column("Objeto", width=48)
            objects_table.add_column("Tipo", width=16)

            for obj in objects:
                objects_table.add_row(
                    str(obj["table_schema"]),
                    str(obj["table_name"]),
                    str(obj["table_type"]),
                )

            console.print("")
            console.print(objects_table)

    artifacts = report.get("artifacts", {})

    if artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts.get('log')}")