from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id


BASE_FACT_SCHEMA = "gold"
BASE_FACT_TABLE_NAME = "fact_base_compra_valorizada_15min"
BASE_FACT_TABLE = f"{BASE_FACT_SCHEMA}.{BASE_FACT_TABLE_NAME}"

DETAIL_VIEW_SCHEMA = "gold"
DETAIL_VIEW_NAME = "vw_detalle_contrato_15min"
DETAIL_VIEW = f"{DETAIL_VIEW_SCHEMA}.{DETAIL_VIEW_NAME}"

LEGACY_DETAIL_TABLE = "gold.fact_diferencias_compra_detalle"

EXPANSION_WARNING_THRESHOLD_ROWS = 100_000_000

ENERGY_ABS_TOLERANCE_KWH = 1e-6
VALUE_ABS_TOLERANCE_CLP = 0.01
REL_TOLERANCE = 1e-8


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
class GoldDetailCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


class GoldDetalleCalculoBuilder:
    """
    Construye la base canónica valorizada de la capa gold y una vista
    contractual no materializada.

    Diseño profesional adoptado:

    1. Se materializa:
        gold.fact_base_compra_valorizada_15min

       Esta tabla queda a nivel de grupo balance, punto de retiro,
       nudo nacional, barra CMg y cuarto de hora. No se expande por contrato.

    2. Se crea como vista:
        gold.vw_detalle_contrato_15min

       Esta vista aplica la prorrata contractual al consultar, pero no se
       materializa por defecto. Esto evita crear cientos de millones de filas
       innecesarias.

    3. Se estima la expansión contractual:
       Si el detalle por contrato sería demasiado grande, se deja advertencia
       técnica, pero no se bloquea el proceso.

    Esta etapa NO genera reportes finales.
    Esta etapa NO exporta Parquet/CSV/Excel.
    Esta etapa NO materializa por defecto el detalle contractual 15-minuto.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        overwrite: bool = False,
        verbose: bool = True,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.root = self.cfg.root
        self.overwrite = overwrite
        self.verbose = verbose

        self.checks: list[GoldDetailCheck] = []

    def progress(self, message: str) -> None:
        if self.verbose:
            timestamp = datetime.now().strftime("%H:%M:%S")
            print(f"[{timestamp}] {message}", flush=True)

    def add_check(
        self,
        name: str,
        severity: str,
        status: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.checks.append(
            GoldDetailCheck(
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

    def database_path(self) -> Path:
        return (
            self.root
            / "warehouse"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / f"diferencias_compra_{self.periodo}.duckdb"
        )

    def escape_sql_string(self, value: str) -> str:
        return value.replace("'", "''")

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
                skipped.append({"statement": statement, "reason": str(exc)})

        self.add_check(
            name="database.connection_config",
            severity="info",
            status="ok",
            message="Configuración de conexión DuckDB aplicada.",
            details={"applied": applied, "skipped": skipped},
        )

    def validate_database_file(self, database_path: Path) -> bool:
        if not database_path.exists():
            self.add_check(
                name="database.existe",
                severity="critical",
                status="fail",
                message=(
                    "No existe la base DuckDB mensual. "
                    "Ejecute primero gold.database."
                ),
                details={"path": str(database_path)},
            )
            return False

        if not database_path.is_file():
            self.add_check(
                name="database.tipo",
                severity="critical",
                status="fail",
                message="La ruta de DuckDB no corresponde a un archivo.",
                details={"path": str(database_path)},
            )
            return False

        size = database_path.stat().st_size

        self.add_check(
            name="database.existe",
            severity="critical",
            status="ok",
            message=f"Base DuckDB encontrada: {human_size(size)}",
            details={
                "path": self.relative_path(database_path),
                "size_bytes": size,
                "size_human": human_size(size),
            },
        )
        return True

    def get_columns(
        self,
        con: duckdb.DuckDBPyConnection,
        schema_name: str,
        object_name: str,
    ) -> list[str]:
        rows = con.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = ?
              AND table_name = ?
            ORDER BY ordinal_position
            """,
            [schema_name, object_name],
        ).fetchall()

        return [str(row[0]) for row in rows]

    def validate_object_exists(
        self,
        con: duckdb.DuckDBPyConnection,
        schema_name: str,
        object_name: str,
        object_label: str,
    ) -> bool:
        count = con.execute(
            """
            SELECT COUNT(*)
            FROM information_schema.tables
            WHERE table_schema = ?
              AND table_name = ?
            """,
            [schema_name, object_name],
        ).fetchone()[0]

        if int(count or 0) == 0:
            self.add_check(
                name=f"{object_label}.existe",
                severity="critical",
                status="fail",
                message=f"No existe el objeto requerido: {schema_name}.{object_name}",
                details={"schema": schema_name, "object": object_name},
            )
            return False

        self.add_check(
            name=f"{object_label}.existe",
            severity="critical",
            status="ok",
            message=f"Objeto requerido disponible: {schema_name}.{object_name}",
            details={"schema": schema_name, "object": object_name},
        )
        return True

    def validate_required_objects(self, con: duckdb.DuckDBPyConnection) -> bool:
        checks = [
            self.validate_object_exists(
                con,
                "silver",
                "base_compra_grupo_15min",
                "silver.base_compra_grupo_15min",
            ),
            self.validate_object_exists(
                con,
                "silver",
                "contratos_regulados_prorrata_mensual",
                "silver.contratos_regulados_prorrata_mensual",
            ),
            self.validate_object_exists(
                con,
                "silver",
                "cobertura_contratos_balance",
                "silver.cobertura_contratos_balance",
            ),
            self.validate_object_exists(con, "meta", "run_info", "meta.run_info"),
            self.validate_object_exists(con, "meta", "input_files", "meta.input_files"),
        ]

        return all(checks)

    def validate_required_columns(
        self,
        con: duckdb.DuckDBPyConnection,
        schema_name: str,
        object_name: str,
        required_columns: list[str],
        check_prefix: str,
    ) -> bool:
        available_columns = self.get_columns(con, schema_name, object_name)
        missing = [
            column for column in required_columns if column not in available_columns
        ]

        if missing:
            self.add_check(
                name=f"{check_prefix}.columnas_obligatorias",
                severity="critical",
                status="fail",
                message="Faltan columnas obligatorias para construir gold.",
                details={
                    "schema": schema_name,
                    "object": object_name,
                    "missing": missing,
                    "available_columns": available_columns,
                },
            )
            return False

        self.add_check(
            name=f"{check_prefix}.columnas_obligatorias",
            severity="critical",
            status="ok",
            message="Columnas obligatorias disponibles para construir gold.",
            details={
                "schema": schema_name,
                "object": object_name,
                "columns": available_columns,
            },
        )
        return True

    def validate_all_required_columns(self, con: duckdb.DuckDBPyConnection) -> bool:
        checks = [
            self.validate_required_columns(
                con=con,
                schema_name="silver",
                object_name="base_compra_grupo_15min",
                required_columns=BASE_COMPRA_REQUIRED_COLUMNS,
                check_prefix="silver.base_compra_grupo_15min",
            ),
            self.validate_required_columns(
                con=con,
                schema_name="silver",
                object_name="contratos_regulados_prorrata_mensual",
                required_columns=CONTRATOS_REQUIRED_COLUMNS,
                check_prefix="silver.contratos_regulados_prorrata_mensual",
            ),
            self.validate_required_columns(
                con=con,
                schema_name="silver",
                object_name="cobertura_contratos_balance",
                required_columns=COBERTURA_REQUIRED_COLUMNS,
                check_prefix="silver.cobertura_contratos_balance",
            ),
        ]

        return all(checks)

    def validate_period_consistency(self, con: duckdb.DuckDBPyConnection) -> None:
        views = [
            ("silver.base_compra_grupo_15min", "base_compra_grupo_15min"),
            (
                "silver.contratos_regulados_prorrata_mensual",
                "contratos_regulados_prorrata_mensual",
            ),
            ("silver.cobertura_contratos_balance", "cobertura_contratos_balance"),
        ]

        inconsistencies: list[dict[str, Any]] = []

        for view_name, label in views:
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
                        "view": label,
                        "total_rows": total_rows,
                        "inconsistent_rows": inconsistent_rows,
                    }
                )

        if inconsistencies:
            self.add_check(
                name="silver.periodo",
                severity="critical",
                status="fail",
                message="Existen registros silver fuera del período solicitado.",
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

    def validate_silver_coverage(self, con: duckdb.DuckDBPyConnection) -> None:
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
                    "Existen grupos sin cobertura completa. "
                    "No se debe construir gold."
                ),
                details={"not_ok_groups": int(not_ok or 0), "examples": examples},
            )
            return

        self.add_check(
            name="silver.cobertura",
            severity="critical",
            status="ok",
            message="Todos los grupos silver tienen cobertura completa.",
            details={},
        )

    def validate_output_policy(self, con: duckdb.DuckDBPyConnection) -> bool:
        objects_to_check = [
            (BASE_FACT_SCHEMA, BASE_FACT_TABLE_NAME, BASE_FACT_TABLE),
            (DETAIL_VIEW_SCHEMA, DETAIL_VIEW_NAME, DETAIL_VIEW),
        ]

        existing_objects: list[str] = []

        for schema_name, object_name, full_name in objects_to_check:
            count = con.execute(
                """
                SELECT COUNT(*)
                FROM information_schema.tables
                WHERE table_schema = ?
                  AND table_name = ?
                """,
                [schema_name, object_name],
            ).fetchone()[0]

            if int(count or 0) > 0:
                existing_objects.append(full_name)

        if existing_objects and not self.overwrite:
            self.add_check(
                name="gold.detalle.sobrescritura",
                severity="critical",
                status="fail",
                message=(
                    "Existen objetos gold previos. Use overwrite=True para regenerar."
                ),
                details={"existing_objects": existing_objects},
            )
            return False

        self.add_check(
            name="gold.detalle.salida_preparada",
            severity="critical",
            status="ok",
            message="Política de salida gold validada.",
            details={
                "base_fact_table": BASE_FACT_TABLE,
                "detail_view": DETAIL_VIEW,
                "existing_objects": existing_objects,
                "overwrite": self.overwrite,
            },
        )
        return True

    def optional_select_expr(
        self,
        available_columns: set[str],
        source_alias: str,
        column_name: str,
        output_name: str | None = None,
        sql_type: str = "VARCHAR",
        default_sql: str = "NULL",
        try_cast: bool = False,
    ) -> str:
        output = output_name or column_name

        if column_name in available_columns:
            if try_cast:
                return (
                    f"TRY_CAST({source_alias}.{column_name} AS {sql_type}) "
                    f"AS {output}"
                )

            return f"CAST({source_alias}.{column_name} AS {sql_type}) AS {output}"

        return f"CAST({default_sql} AS {sql_type}) AS {output}"

    def estimate_contractual_expansion(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> dict[str, Any]:
        total_rows = con.execute(
            """
            WITH base_rows AS (
                SELECT
                    periodo,
                    nombre_corto_balance,
                    COUNT(*) AS base_rows
                FROM silver.base_compra_grupo_15min
                GROUP BY periodo, nombre_corto_balance
            ),
            contract_rows AS (
                SELECT
                    periodo,
                    nombre_corto_balance,
                    COUNT(*) AS contract_rows
                FROM silver.contratos_regulados_prorrata_mensual
                GROUP BY periodo, nombre_corto_balance
            )
            SELECT COALESCE(SUM(base_rows.base_rows * contract_rows.contract_rows), 0)
            FROM base_rows
            INNER JOIN contract_rows
                ON base_rows.periodo = contract_rows.periodo
               AND base_rows.nombre_corto_balance = contract_rows.nombre_corto_balance
            """
        ).fetchone()[0]

        top_groups = self.query_to_dicts(
            con,
            """
            WITH base_rows AS (
                SELECT
                    periodo,
                    nombre_corto_balance,
                    COUNT(*) AS base_rows
                FROM silver.base_compra_grupo_15min
                GROUP BY periodo, nombre_corto_balance
            ),
            contract_rows AS (
                SELECT
                    periodo,
                    nombre_corto_balance,
                    COUNT(*) AS contract_rows
                FROM silver.contratos_regulados_prorrata_mensual
                GROUP BY periodo, nombre_corto_balance
            )
            SELECT
                base_rows.nombre_corto_balance,
                base_rows.base_rows,
                contract_rows.contract_rows,
                base_rows.base_rows * contract_rows.contract_rows AS expected_rows
            FROM base_rows
            INNER JOIN contract_rows
                ON base_rows.periodo = contract_rows.periodo
               AND base_rows.nombre_corto_balance = contract_rows.nombre_corto_balance
            ORDER BY expected_rows DESC
            LIMIT 20
            """,
        )

        base_rows_total = con.execute(
            """
            SELECT COUNT(*)
            FROM silver.base_compra_grupo_15min
            """
        ).fetchone()[0]

        contract_rows_total = con.execute(
            """
            SELECT COUNT(*)
            FROM silver.contratos_regulados_prorrata_mensual
            """
        ).fetchone()[0]

        estimate = {
            "base_rows_total": int(base_rows_total or 0),
            "contract_rows_total": int(contract_rows_total or 0),
            "estimated_contractual_detail_rows": int(total_rows or 0),
            "warning_threshold_rows": EXPANSION_WARNING_THRESHOLD_ROWS,
            "top_groups": top_groups,
        }

        if estimate["estimated_contractual_detail_rows"] > EXPANSION_WARNING_THRESHOLD_ROWS:
            self.add_check(
                name="gold.detalle.expansion_contractual",
                severity="warning",
                status="warn",
                message=(
                    "La expansión contractual 15-minuto estimada es muy grande. "
                    "No se materializará por defecto; quedará como vista."
                ),
                details=estimate,
            )
        else:
            self.add_check(
                name="gold.detalle.expansion_contractual",
                severity="info",
                status="ok",
                message="La expansión contractual estimada está bajo el umbral de advertencia.",
                details=estimate,
            )

        return estimate

    def build_base_fact_sql(
        self,
        con: duckdb.DuckDBPyConnection,
        run_id: str,
        loaded_at: datetime,
    ) -> str:
        base_columns = set(self.get_columns(con, "silver", "base_compra_grupo_15min"))

        loaded_at_sql = self.escape_sql_string(
            loaded_at.strftime("%Y-%m-%d %H:%M:%S")
        )
        run_id_sql = self.escape_sql_string(run_id)

        base_select_exprs = [
            "CAST(b.periodo AS VARCHAR) AS periodo",
            "CAST(b.anio AS INTEGER) AS anio",
            "CAST(b.mes AS INTEGER) AS mes",
            "CAST(b.fuente_balance AS VARCHAR) AS fuente_balance",
            "CAST(b.cuarto_hora AS INTEGER) AS cuarto_hora",
            "CAST(b.fecha_medicion_raw AS VARCHAR) AS fecha_medicion_raw",
            "TRY_CAST(b.fecha_medicion AS TIMESTAMP) AS fecha_medicion",
            "CAST(b.nombre_barra_retiro AS VARCHAR) AS nombre_barra_retiro",
            "CAST(b.tension_retiro AS DOUBLE) AS tension_retiro",
            "CAST(b.punto_retiro_armo AS VARCHAR) AS punto_retiro_armo",
            "CAST(b.sistema AS VARCHAR) AS sistema",
            "CAST(b.nudo_nacional AS VARCHAR) AS nudo_nacional",
            "CAST(b.nombre_barra_compra AS VARCHAR) AS nombre_barra_compra",
            "CAST(b.tension_compra AS DOUBLE) AS tension_compra",
            "CAST(b.nombre_barra_cmg AS VARCHAR) AS nombre_barra_cmg",
            "CAST(b.clave AS VARCHAR) AS clave",
            "CAST(b.descripcion AS VARCHAR) AS descripcion",
            "CAST(b.nombre_corto_balance AS VARCHAR) AS nombre_corto_balance",
            "CAST(b.tipo_balance AS VARCHAR) AS tipo_balance",
            self.optional_select_expr(
                base_columns,
                "b",
                "medida_3_raw",
                sql_type="DOUBLE",
            ),
            self.optional_select_expr(
                base_columns,
                "b",
                "valorizado_clp_raw",
                sql_type="DOUBLE",
            ),
            "CAST(b.cmg_retiro_clp_kwh_raw AS DOUBLE) AS cmg_retiro_clp_kwh_raw",
            "CAST(b.cmg_compra_clp_kwh AS DOUBLE) AS cmg_compra_clp_kwh",
            "CAST(b.energia_retiro_kwh AS DOUBLE) AS energia_retiro_kwh",
            "CAST(b.valor_retiro_clp AS DOUBLE) AS valor_retiro_clp",
            "CAST(b.factor_referenciacion AS DOUBLE) AS factor_referenciacion",
            "CAST(b.energia_retiro_ref_kwh AS DOUBLE) AS energia_retiro_ref_kwh",
            "CAST(b.valor_retiro_ref_clp AS DOUBLE) AS valor_retiro_ref_clp",
            "CAST(b.factor_perdida_energia AS DOUBLE) AS factor_perdida_energia",
            "CAST(b.energia_compra_nudo_kwh AS DOUBLE) AS energia_compra_nudo_kwh",
            (
                "CAST(b.energia_compra_nudo_kwh AS DOUBLE) "
                "* CAST(b.cmg_compra_clp_kwh AS DOUBLE) "
                "AS valor_compra_nudo_clp"
            ),
            self.optional_select_expr(
                base_columns,
                "b",
                "archivo_origen",
                sql_type="VARCHAR",
            ),
            self.optional_select_expr(
                base_columns,
                "b",
                "fila_origen",
                sql_type="BIGINT",
            ),
            self.optional_select_expr(
                base_columns,
                "b",
                "bronze_run_id",
                sql_type="VARCHAR",
            ),
            self.optional_select_expr(
                base_columns,
                "b",
                "bronze_loaded_at",
                sql_type="VARCHAR",
            ),
            self.optional_select_expr(
                base_columns,
                "b",
                "silver_run_id",
                sql_type="VARCHAR",
            ),
            self.optional_select_expr(
                base_columns,
                "b",
                "silver_loaded_at",
                sql_type="VARCHAR",
            ),
        ]

        base_select_sql = ",\n                ".join(base_select_exprs)

        return f"""
        CREATE TABLE {BASE_FACT_TABLE} AS
        SELECT
            CAST(ROW_NUMBER() OVER () AS BIGINT) AS gold_base_id,
            {base_select_sql},
            '{run_id_sql}'::VARCHAR AS gold_run_id,
            TIMESTAMP '{loaded_at_sql}' AS gold_loaded_at
        FROM silver.base_compra_grupo_15min AS b
        """

    def build_detail_view_sql(self) -> str:
        return f"""
        CREATE OR REPLACE VIEW {DETAIL_VIEW} AS
        SELECT
            b.gold_base_id,

            b.periodo,
            b.anio,
            b.mes,
            b.fuente_balance,
            b.cuarto_hora,
            b.fecha_medicion_raw,
            b.fecha_medicion,

            b.nombre_corto_balance,
            c.grupo_balance,

            c.distribuidora,
            c.licitacion,
            c.adjudicataria,
            c.suministrador_actual_raw,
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
            c.energia_mensual_mwh,
            c.energia_total_grupo_balance_mwh,
            c.prorrata_grupo_balance,

            b.nombre_barra_retiro,
            b.tension_retiro,
            b.punto_retiro_armo,
            b.sistema,
            b.nudo_nacional,
            b.nombre_barra_compra,
            b.tension_compra,
            b.nombre_barra_cmg,

            b.clave,
            b.descripcion,
            b.tipo_balance,

            b.medida_3_raw,
            b.valorizado_clp_raw,
            b.cmg_retiro_clp_kwh_raw,
            b.cmg_compra_clp_kwh,

            b.energia_retiro_kwh,
            b.valor_retiro_clp,
            b.factor_referenciacion,
            b.energia_retiro_ref_kwh,
            b.valor_retiro_ref_clp,
            b.factor_perdida_energia,
            b.energia_compra_nudo_kwh,
            b.valor_compra_nudo_clp,

            CAST(
                b.energia_retiro_ref_kwh * c.prorrata_grupo_balance
                AS DOUBLE
            ) AS energia_retiro_contrato_kwh,

            CAST(
                b.valor_retiro_ref_clp * c.prorrata_grupo_balance
                AS DOUBLE
            ) AS valor_retiro_contrato_clp,

            CAST(
                b.energia_compra_nudo_kwh * c.prorrata_grupo_balance
                AS DOUBLE
            ) AS energia_compra_contrato_kwh,

            CAST(
                b.valor_compra_nudo_clp * c.prorrata_grupo_balance
                AS DOUBLE
            ) AS valor_compra_contrato_clp,

            CAST(
                (
                    b.valor_retiro_ref_clp * c.prorrata_grupo_balance
                )
                -
                (
                    b.valor_compra_nudo_clp * c.prorrata_grupo_balance
                )
                AS DOUBLE
            ) AS diferencia_compra_clp,

            b.archivo_origen,
            b.fila_origen,
            b.bronze_run_id,
            b.bronze_loaded_at,
            b.silver_run_id,
            b.silver_loaded_at,
            b.gold_run_id,
            b.gold_loaded_at

        FROM {BASE_FACT_TABLE} AS b
        INNER JOIN silver.contratos_regulados_prorrata_mensual AS c
            ON b.periodo = CAST(c.periodo AS VARCHAR)
           AND b.nombre_corto_balance = CAST(c.nombre_corto_balance AS VARCHAR)
        """

    def create_base_fact_and_detail_view(
        self,
        con: duckdb.DuckDBPyConnection,
        run_id: str,
        loaded_at: datetime,
    ) -> None:
        if self.overwrite:
            self.progress("Eliminando objetos gold previos si existen...")
            con.execute(f"DROP VIEW IF EXISTS {DETAIL_VIEW}")
            con.execute(f"DROP TABLE IF EXISTS {BASE_FACT_TABLE}")
            con.execute(f"DROP TABLE IF EXISTS {LEGACY_DETAIL_TABLE}")
            con.execute("DROP TABLE IF EXISTS meta.gold_detail_runs")

        self.progress(
            f"Creando tabla materializada eficiente: {BASE_FACT_TABLE}..."
        )
        con.execute(self.build_base_fact_sql(con, run_id, loaded_at))

        base_rows = con.execute(
            f"SELECT COUNT(*) FROM {BASE_FACT_TABLE}"
        ).fetchone()[0]

        silver_rows = con.execute(
            "SELECT COUNT(*) FROM silver.base_compra_grupo_15min"
        ).fetchone()[0]

        base_rows_int = int(base_rows or 0)
        silver_rows_int = int(silver_rows or 0)

        if base_rows_int != silver_rows_int:
            self.add_check(
                name="gold.base_valorizada.row_count",
                severity="critical",
                status="fail",
                message="La tabla gold base valorizada no conserva la cantidad de filas silver.",
                details={
                    "gold_rows": base_rows_int,
                    "silver_rows": silver_rows_int,
                    "difference": base_rows_int - silver_rows_int,
                },
            )
            return

        self.add_check(
            name="gold.base_valorizada.row_count",
            severity="critical",
            status="ok",
            message="La tabla gold base valorizada conserva la cantidad de filas silver.",
            details={
                "gold_rows": base_rows_int,
                "silver_rows": silver_rows_int,
            },
        )

        self.progress(f"Creando vista contractual no materializada: {DETAIL_VIEW}...")
        con.execute(self.build_detail_view_sql())

        self.progress("Validando compilación de la vista contractual...")
        con.execute(f"SELECT * FROM {DETAIL_VIEW} LIMIT 0").fetchall()

        self.add_check(
            name="gold.detalle_view.compilacion",
            severity="critical",
            status="ok",
            message=(
                "La vista contractual 15-minuto fue creada y compila correctamente. "
                "No fue materializada."
            ),
            details={"view": DETAIL_VIEW},
        )

    def create_metadata_table(
        self,
        con: duckdb.DuckDBPyConnection,
        run_id: str,
        started_at: datetime,
        expansion_estimate: dict[str, Any],
    ) -> None:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS meta.gold_detail_runs (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                created_at TIMESTAMP,
                base_fact_table VARCHAR,
                base_fact_rows BIGINT,
                detail_view VARCHAR,
                estimated_contractual_detail_rows BIGINT,
                materialized_contractual_detail BOOLEAN,
                overwrite BOOLEAN
            )
            """
        )

        base_rows = con.execute(
            f"SELECT COUNT(*) FROM {BASE_FACT_TABLE}"
        ).fetchone()[0]

        con.execute(
            """
            INSERT INTO meta.gold_detail_runs
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                run_id,
                self.periodo,
                self.anio,
                self.mes,
                started_at.strftime("%Y-%m-%d %H:%M:%S"),
                BASE_FACT_TABLE,
                int(base_rows or 0),
                DETAIL_VIEW,
                int(expansion_estimate["estimated_contractual_detail_rows"]),
                False,
                self.overwrite,
            ],
        )

        self.add_check(
            name="gold.detalle.metadata",
            severity="info",
            status="ok",
            message="Metadata de ejecución gold detalle registrada.",
            details={
                "table": "meta.gold_detail_runs",
                "run_id": run_id,
                "base_fact_rows": int(base_rows or 0),
                "estimated_contractual_detail_rows": int(
                    expansion_estimate["estimated_contractual_detail_rows"]
                ),
                "materialized_contractual_detail": False,
            },
        )

    def validate_base_not_empty(self, con: duckdb.DuckDBPyConnection) -> None:
        rows = con.execute(f"SELECT COUNT(*) FROM {BASE_FACT_TABLE}").fetchone()[0]
        rows_int = int(rows or 0)

        if rows_int <= 0:
            self.add_check(
                name="gold.base_valorizada.registros",
                severity="critical",
                status="fail",
                message="La tabla gold base valorizada no contiene registros.",
                details={"rows": rows_int},
            )
            return

        self.add_check(
            name="gold.base_valorizada.registros",
            severity="critical",
            status="ok",
            message="La tabla gold base valorizada contiene registros.",
            details={"rows": rows_int},
        )

    def validate_base_nulls(self, con: duckdb.DuckDBPyConnection) -> None:
        row = con.execute(
            f"""
            SELECT
                SUM(CASE WHEN periodo IS NULL OR TRIM(periodo) = '' THEN 1 ELSE 0 END) AS periodo_nulls,
                SUM(CASE WHEN nombre_corto_balance IS NULL OR TRIM(nombre_corto_balance) = '' THEN 1 ELSE 0 END) AS nombre_corto_balance_nulls,
                SUM(CASE WHEN cmg_compra_clp_kwh IS NULL THEN 1 ELSE 0 END) AS cmg_compra_nulls,
                SUM(CASE WHEN energia_retiro_ref_kwh IS NULL THEN 1 ELSE 0 END) AS energia_retiro_ref_nulls,
                SUM(CASE WHEN valor_retiro_ref_clp IS NULL THEN 1 ELSE 0 END) AS valor_retiro_ref_nulls,
                SUM(CASE WHEN energia_compra_nudo_kwh IS NULL THEN 1 ELSE 0 END) AS energia_compra_nudo_nulls,
                SUM(CASE WHEN valor_compra_nudo_clp IS NULL THEN 1 ELSE 0 END) AS valor_compra_nudo_nulls
            FROM {BASE_FACT_TABLE}
            """
        ).fetchone()

        summary = {
            "periodo_nulls": int(row[0] or 0),
            "nombre_corto_balance_nulls": int(row[1] or 0),
            "cmg_compra_nulls": int(row[2] or 0),
            "energia_retiro_ref_nulls": int(row[3] or 0),
            "valor_retiro_ref_nulls": int(row[4] or 0),
            "energia_compra_nudo_nulls": int(row[5] or 0),
            "valor_compra_nudo_nulls": int(row[6] or 0),
        }

        if sum(summary.values()) > 0:
            self.add_check(
                name="gold.base_valorizada.nulos_criticos",
                severity="critical",
                status="fail",
                message="Existen nulos críticos en la tabla gold base valorizada.",
                details=summary,
            )
            return

        self.add_check(
            name="gold.base_valorizada.nulos_criticos",
            severity="critical",
            status="ok",
            message="No existen nulos críticos en la tabla gold base valorizada.",
            details=summary,
        )

    def validate_base_formula(self, con: duckdb.DuckDBPyConnection) -> None:
        row = con.execute(
            f"""
            SELECT
                SUM(
                    CASE
                        WHEN ABS(
                            valor_compra_nudo_clp
                            - energia_compra_nudo_kwh * cmg_compra_clp_kwh
                        ) > GREATEST(
                            {VALUE_ABS_TOLERANCE_CLP},
                            ABS(energia_compra_nudo_kwh * cmg_compra_clp_kwh) * {REL_TOLERANCE}
                        )
                        THEN 1 ELSE 0
                    END
                ) AS formula_mismatch
            FROM {BASE_FACT_TABLE}
            """
        ).fetchone()

        mismatches = int(row[0] or 0)

        if mismatches > 0:
            self.add_check(
                name="gold.base_valorizada.formula_valor_compra",
                severity="critical",
                status="fail",
                message="Existen registros que no respetan valor_compra_nudo_clp.",
                details={"mismatches": mismatches},
            )
            return

        self.add_check(
            name="gold.base_valorizada.formula_valor_compra",
            severity="critical",
            status="ok",
            message="La fórmula valor_compra_nudo_clp fue validada correctamente.",
            details={"mismatches": 0},
        )

    def validate_base_conservation(self, con: duckdb.DuckDBPyConnection) -> None:
        mismatches = self.query_to_dicts(
            con,
            f"""
            WITH silver_base AS (
                SELECT
                    periodo,
                    nombre_corto_balance,
                    SUM(energia_retiro_ref_kwh) AS silver_energia_retiro_ref_kwh,
                    SUM(valor_retiro_ref_clp) AS silver_valor_retiro_ref_clp,
                    SUM(energia_compra_nudo_kwh) AS silver_energia_compra_nudo_kwh,
                    SUM(energia_compra_nudo_kwh * cmg_compra_clp_kwh) AS silver_valor_compra_nudo_clp
                FROM silver.base_compra_grupo_15min
                GROUP BY periodo, nombre_corto_balance
            ),
            gold_base AS (
                SELECT
                    periodo,
                    nombre_corto_balance,
                    SUM(energia_retiro_ref_kwh) AS gold_energia_retiro_ref_kwh,
                    SUM(valor_retiro_ref_clp) AS gold_valor_retiro_ref_clp,
                    SUM(energia_compra_nudo_kwh) AS gold_energia_compra_nudo_kwh,
                    SUM(valor_compra_nudo_clp) AS gold_valor_compra_nudo_clp
                FROM {BASE_FACT_TABLE}
                GROUP BY periodo, nombre_corto_balance
            ),
            comparacion AS (
                SELECT
                    silver_base.periodo,
                    silver_base.nombre_corto_balance,

                    silver_base.silver_energia_retiro_ref_kwh,
                    gold_base.gold_energia_retiro_ref_kwh,
                    gold_base.gold_energia_retiro_ref_kwh
                        - silver_base.silver_energia_retiro_ref_kwh AS diff_energia_retiro_ref_kwh,

                    silver_base.silver_valor_retiro_ref_clp,
                    gold_base.gold_valor_retiro_ref_clp,
                    gold_base.gold_valor_retiro_ref_clp
                        - silver_base.silver_valor_retiro_ref_clp AS diff_valor_retiro_ref_clp,

                    silver_base.silver_energia_compra_nudo_kwh,
                    gold_base.gold_energia_compra_nudo_kwh,
                    gold_base.gold_energia_compra_nudo_kwh
                        - silver_base.silver_energia_compra_nudo_kwh AS diff_energia_compra_nudo_kwh,

                    silver_base.silver_valor_compra_nudo_clp,
                    gold_base.gold_valor_compra_nudo_clp,
                    gold_base.gold_valor_compra_nudo_clp
                        - silver_base.silver_valor_compra_nudo_clp AS diff_valor_compra_nudo_clp

                FROM silver_base
                INNER JOIN gold_base
                    ON silver_base.periodo = gold_base.periodo
                   AND silver_base.nombre_corto_balance = gold_base.nombre_corto_balance
            )
            SELECT *
            FROM comparacion
            WHERE ABS(diff_energia_retiro_ref_kwh) > GREATEST(
                    {ENERGY_ABS_TOLERANCE_KWH},
                    ABS(silver_energia_retiro_ref_kwh) * {REL_TOLERANCE}
                  )
               OR ABS(diff_valor_retiro_ref_clp) > GREATEST(
                    {VALUE_ABS_TOLERANCE_CLP},
                    ABS(silver_valor_retiro_ref_clp) * {REL_TOLERANCE}
                  )
               OR ABS(diff_energia_compra_nudo_kwh) > GREATEST(
                    {ENERGY_ABS_TOLERANCE_KWH},
                    ABS(silver_energia_compra_nudo_kwh) * {REL_TOLERANCE}
                  )
               OR ABS(diff_valor_compra_nudo_clp) > GREATEST(
                    {VALUE_ABS_TOLERANCE_CLP},
                    ABS(silver_valor_compra_nudo_clp) * {REL_TOLERANCE}
                  )
            ORDER BY nombre_corto_balance
            LIMIT 100
            """,
        )

        if mismatches:
            self.add_check(
                name="gold.base_valorizada.conservacion",
                severity="critical",
                status="fail",
                message="La tabla gold base valorizada no conserva los totales silver.",
                details={
                    "examples": mismatches,
                    "energy_abs_tolerance_kwh": ENERGY_ABS_TOLERANCE_KWH,
                    "value_abs_tolerance_clp": VALUE_ABS_TOLERANCE_CLP,
                    "relative_tolerance": REL_TOLERANCE,
                },
            )
            return

        self.add_check(
            name="gold.base_valorizada.conservacion",
            severity="critical",
            status="ok",
            message="La tabla gold base valorizada conserva los totales silver.",
            details={
                "energy_abs_tolerance_kwh": ENERGY_ABS_TOLERANCE_KWH,
                "value_abs_tolerance_clp": VALUE_ABS_TOLERANCE_CLP,
                "relative_tolerance": REL_TOLERANCE,
            },
        )

    def validate_detail_view_formulas_compile(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> None:
        con.execute(
            f"""
            SELECT
                energia_retiro_contrato_kwh,
                valor_retiro_contrato_clp,
                energia_compra_contrato_kwh,
                valor_compra_contrato_clp,
                diferencia_compra_clp
            FROM {DETAIL_VIEW}
            LIMIT 0
            """
        ).fetchall()

        self.add_check(
            name="gold.detalle_view.formulas_compile",
            severity="critical",
            status="ok",
            message="Las fórmulas de la vista contractual compilan correctamente.",
            details={"view": DETAIL_VIEW},
        )

    def validate_negative_or_zero_warnings(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> None:
        row = con.execute(
            f"""
            SELECT
                SUM(CASE WHEN energia_retiro_ref_kwh < 0 THEN 1 ELSE 0 END) AS energia_retiro_ref_negativa,
                SUM(CASE WHEN energia_compra_nudo_kwh < 0 THEN 1 ELSE 0 END) AS energia_compra_nudo_negativa,
                SUM(CASE WHEN cmg_compra_clp_kwh < 0 THEN 1 ELSE 0 END) AS cmg_compra_negativo,
                SUM(CASE WHEN energia_retiro_ref_kwh = 0 THEN 1 ELSE 0 END) AS energia_retiro_ref_cero,
                SUM(CASE WHEN energia_compra_nudo_kwh = 0 THEN 1 ELSE 0 END) AS energia_compra_nudo_cero
            FROM {BASE_FACT_TABLE}
            """
        ).fetchone()

        summary = {
            "energia_retiro_ref_negativa": int(row[0] or 0),
            "energia_compra_nudo_negativa": int(row[1] or 0),
            "cmg_compra_negativo": int(row[2] or 0),
            "energia_retiro_ref_cero": int(row[3] or 0),
            "energia_compra_nudo_cero": int(row[4] or 0),
        }

        if any(value > 0 for value in summary.values()):
            self.add_check(
                name="gold.base_valorizada.valores_atipicos",
                severity="warning",
                status="warn",
                message=(
                    "Existen valores negativos o cero en variables relevantes. "
                    "No bloquea el cálculo, pero debe revisarse."
                ),
                details=summary,
            )
            return

        self.add_check(
            name="gold.base_valorizada.valores_atipicos",
            severity="info",
            status="ok",
            message="No se detectaron valores negativos o cero en variables relevantes.",
            details=summary,
        )

    def validate_expected_objects(self, con: duckdb.DuckDBPyConnection) -> None:
        expected = [
            ("gold", BASE_FACT_TABLE_NAME),
            ("gold", DETAIL_VIEW_NAME),
            ("meta", "gold_detail_runs"),
        ]

        missing: list[dict[str, str]] = []
        found: list[dict[str, str]] = []

        for schema_name, object_name in expected:
            rows = self.query_to_dicts(
                con,
                """
                SELECT
                    table_schema,
                    table_name,
                    table_type
                FROM information_schema.tables
                WHERE table_schema = ?
                  AND table_name = ?
                """,
                [schema_name, object_name],
            )

            if rows:
                found.extend(rows)
            else:
                missing.append(
                    {
                        "table_schema": schema_name,
                        "table_name": object_name,
                    }
                )

        if missing:
            self.add_check(
                name="gold.objects",
                severity="critical",
                status="fail",
                message="Faltan objetos esperados de gold.",
                details={"missing": missing, "found": found},
            )
            return

        self.add_check(
            name="gold.objects",
            severity="critical",
            status="ok",
            message="Todos los objetos esperados de gold existen.",
            details={"objects": found},
        )

    def detail_metadata(
        self,
        con: duckdb.DuckDBPyConnection,
        database_path: Path,
        expansion_estimate: dict[str, Any],
    ) -> dict[str, Any]:
        base_rows = con.execute(
            f"SELECT COUNT(*) FROM {BASE_FACT_TABLE}"
        ).fetchone()[0]

        columns = self.query_to_dicts(
            con,
            """
            SELECT
                column_name,
                data_type,
                ordinal_position
            FROM information_schema.columns
            WHERE table_schema = ?
              AND table_name = ?
            ORDER BY ordinal_position
            """,
            [BASE_FACT_SCHEMA, BASE_FACT_TABLE_NAME],
        )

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

        summary = self.query_to_dicts(
            con,
            f"""
            SELECT
                COUNT(*) AS rows,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                COUNT(DISTINCT clave) AS claves_balance,
                COUNT(DISTINCT punto_retiro_armo) AS puntos_retiro_armo,
                COUNT(DISTINCT nudo_nacional) AS nudos_nacionales,
                COUNT(DISTINCT nombre_barra_cmg) AS barras_cmg,
                SUM(energia_retiro_ref_kwh) AS energia_retiro_ref_kwh,
                SUM(valor_retiro_ref_clp) AS valor_retiro_ref_clp,
                SUM(energia_compra_nudo_kwh) AS energia_compra_nudo_kwh,
                SUM(valor_compra_nudo_clp) AS valor_compra_nudo_clp
            FROM {BASE_FACT_TABLE}
            """,
        )

        return {
            "database": {
                "archivo": self.relative_path(database_path),
                "exists": database_path.exists(),
                "size_bytes": database_path.stat().st_size if database_path.exists() else 0,
                "size_human": (
                    human_size(database_path.stat().st_size)
                    if database_path.exists()
                    else "0 B"
                ),
            },
            "base_fact": {
                "schema": BASE_FACT_SCHEMA,
                "name": BASE_FACT_TABLE_NAME,
                "full_name": BASE_FACT_TABLE,
                "rows": int(base_rows or 0),
                "columns": columns,
                "summary": summary[0] if summary else {},
            },
            "detail_view": {
                "schema": DETAIL_VIEW_SCHEMA,
                "name": DETAIL_VIEW_NAME,
                "full_name": DETAIL_VIEW,
                "materialized": False,
                "estimated_rows": int(
                    expansion_estimate["estimated_contractual_detail_rows"]
                ),
            },
            "objects": objects,
            "expansion_estimate": expansion_estimate,
        }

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

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)

        run_dir = self.run_dir(run_id)
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        database_path = self.database_path()
        output: dict[str, Any] | None = None
        expansion_estimate: dict[str, Any] | None = None

        self.progress("Iniciando construcción gold detalle optimizada...")
        database_ok = self.validate_database_file(database_path)

        if database_ok:
            con: duckdb.DuckDBPyConnection | None = None

            try:
                self.progress("Abriendo base DuckDB mensual...")
                con = self.connect(database_path)
                self.configure_connection(con)

                self.progress("Validando objetos silver requeridos...")
                self.validate_required_objects(con)

                if not self.has_critical_errors():
                    self.progress("Validando columnas requeridas...")
                    self.validate_all_required_columns(con)

                if not self.has_critical_errors():
                    self.progress("Validando período y cobertura silver...")
                    self.validate_period_consistency(con)
                    self.validate_silver_coverage(con)

                if not self.has_critical_errors():
                    self.progress("Estimando expansión contractual 15-minuto...")
                    expansion_estimate = self.estimate_contractual_expansion(con)

                if not self.has_critical_errors():
                    self.progress("Validando política de salida gold...")
                    self.validate_output_policy(con)

                if not self.has_critical_errors() and expansion_estimate is not None:
                    self.create_base_fact_and_detail_view(
                        con=con,
                        run_id=run_id,
                        loaded_at=started_at,
                    )

                if not self.has_critical_errors() and expansion_estimate is not None:
                    self.progress("Registrando metadata y ejecutando validaciones gold...")
                    self.create_metadata_table(
                        con=con,
                        run_id=run_id,
                        started_at=started_at,
                        expansion_estimate=expansion_estimate,
                    )
                    self.validate_base_not_empty(con)
                    self.validate_base_nulls(con)
                    self.validate_base_formula(con)
                    self.validate_base_conservation(con)
                    self.validate_detail_view_formulas_compile(con)
                    self.validate_negative_or_zero_warnings(con)
                    self.validate_expected_objects(con)
                    self.checkpoint_database(con)
                    output = self.detail_metadata(
                        con=con,
                        database_path=database_path,
                        expansion_estimate=expansion_estimate,
                    )

            except Exception as exc:
                self.add_check(
                    name="gold.detalle.procesamiento",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo construir gold detalle optimizado: {exc}",
                    details={
                        "periodo": self.periodo,
                        "anio": self.anio,
                        "mes": self.mes,
                        "database_path": str(database_path),
                        "base_fact_table": BASE_FACT_TABLE,
                        "detail_view": DETAIL_VIEW,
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
            "etapa": "gold_detalle_calculo",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "elapsed_seconds": round((finished_at - started_at).total_seconds(), 3),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "database_path": str(database_path),
            "base_fact_table": BASE_FACT_TABLE,
            "detail_view": DETAIL_VIEW,
            "output": output,
            "overwrite": self.overwrite,
            "summary": {
                "status": "fail" if critical_errors else "ok",
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "database_path": str(database_path),
                "base_fact_table": BASE_FACT_TABLE,
                "detail_view": DETAIL_VIEW,
                "base_fact_rows": (
                    output["base_fact"]["rows"]
                    if output and output.get("base_fact")
                    else 0
                ),
                "estimated_contractual_detail_rows": (
                    output["detail_view"]["estimated_rows"]
                    if output and output.get("detail_view")
                    else 0
                ),
                "materialized_contractual_detail": False,
            },
            "checks": [asdict(check) for check in self.checks],
        }

        manifest_path = manifest_dir / f"gold_detalle_calculo_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path = logs_dir / f"gold_detalle_calculo_{self.periodo}.log"
        log_path.write_text(_build_log_text(report), encoding="utf-8")

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
        }

        self.progress("Construcción gold detalle optimizada finalizada.")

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
        f"Base fact table: {report['summary']['base_fact_table']}",
        f"Detail view: {report['summary']['detail_view']}",
        f"Base fact rows: {report['summary']['base_fact_rows']}",
        (
            "Estimated contractual detail rows: "
            f"{report['summary']['estimated_contractual_detail_rows']}"
        ),
        (
            "Materialized contractual detail: "
            f"{report['summary']['materialized_contractual_detail']}"
        ),
        "",
        "Checks:",
    ]

    for check in report["checks"]:
        lines.append(
            f"- [{check['status'].upper()}] [{check['severity']}] "
            f"{check['name']}: {check['message']}"
        )

    output = report.get("output")

    if output:
        lines.append("")
        lines.append("Output:")
        lines.append(f"- Base fact: {output['base_fact']['full_name']}")
        lines.append(f"- Base rows: {output['base_fact']['rows']}")
        lines.append(f"- Detail view: {output['detail_view']['full_name']}")
        lines.append(f"- Detail view materialized: {output['detail_view']['materialized']}")
        lines.append(f"- Detail estimated rows: {output['detail_view']['estimated_rows']}")
        lines.append(
            f"- Database: {output['database']['archivo']} "
            f"({output['database']['size_human']})"
        )

        summary = output["base_fact"].get("summary", {})
        if summary:
            lines.append("")
            lines.append("Base summary:")
            for key, value in summary.items():
                lines.append(f"- {key}: {value}")

    return "\n".join(lines) + "\n"


def build_gold_detalle_calculo(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    verbose: bool = True,
) -> dict[str, Any]:
    builder = GoldDetalleCalculoBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        verbose=verbose,
    )
    return builder.run()


def render_gold_detalle_calculo_report(report: dict[str, Any]) -> None:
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
        f"[bold]Tabla base:[/bold] {report['base_fact_table']}\n"
        f"[bold]Vista contractual:[/bold] {report['detail_view']}\n"
        f"[bold]Filas base:[/bold] {summary['base_fact_rows']}\n"
        f"[bold]Filas contractuales estimadas:[/bold] {summary['estimated_contractual_detail_rows']}\n"
        f"[bold]Detalle contractual materializado:[/bold] {summary['materialized_contractual_detail']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos\n"
        f"[bold]Base DuckDB:[/bold] {summary['database_path']}"
    )

    console.print(Panel(panel_text, title="Gold - Detalle de cálculo optimizado"))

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

    output = report.get("output")

    if output:
        base_summary = output["base_fact"].get("summary", {})

        if base_summary:
            console.print("")

            summary_table = Table(show_header=True, header_style="bold")
            summary_table.add_column("Métrica")
            summary_table.add_column("Valor", justify="right")

            for key, value in base_summary.items():
                summary_table.add_row(str(key), str(value))

            console.print(summary_table)

        console.print("")

        db_table = Table(show_header=True, header_style="bold")
        db_table.add_column("Objeto")
        db_table.add_column("Tipo")
        db_table.add_column("Filas", justify="right")
        db_table.add_column("Materializado")
        db_table.add_column("Base DuckDB")

        db_table.add_row(
            output["base_fact"]["full_name"],
            "TABLE",
            str(output["base_fact"]["rows"]),
            "Sí",
            output["database"]["archivo"],
        )

        db_table.add_row(
            output["detail_view"]["full_name"],
            "VIEW",
            str(output["detail_view"]["estimated_rows"]),
            "No",
            output["database"]["archivo"],
        )

        console.print(db_table)

    artifacts = report.get("artifacts", {})

    if artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts.get('log')}")