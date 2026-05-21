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

VIEW_SCHEMA = "gold"

RESULT_VIEWS = [
    "vw_resultado_por_contrato",
    "vw_resultado_por_suministrador",
    "vw_resultado_por_distribuidora",
    "vw_resultado_por_grupo_balance",
    "vw_resultado_por_sistema",
    "vw_resultado_por_nudo_nacional",
    "vw_resultado_por_barra_retiro",
    "vw_resultado_por_barra_compra",
]

ENERGY_ABS_TOLERANCE_KWH = 1e-6
VALUE_ABS_TOLERANCE_CLP = 0.01
REL_TOLERANCE = 1e-8


BASE_FACT_REQUIRED_COLUMNS = [
    "periodo",
    "anio",
    "mes",
    "fuente_balance",
    "cuarto_hora",
    "fecha_medicion",
    "nombre_corto_balance",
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
    "cmg_compra_clp_kwh",
    "energia_retiro_ref_kwh",
    "valor_retiro_ref_clp",
    "energia_compra_nudo_kwh",
    "valor_compra_nudo_clp",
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


@dataclass(frozen=True)
class GoldViewsCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class GoldViewSpec:
    schema_name: str
    view_name: str
    description: str


class GoldViewsBuilder:
    """
    Crea vistas analíticas de resultados sobre la capa gold.

    Diseño general:

    - La tabla materializada principal es:
        gold.fact_base_compra_valorizada_15min

    - El detalle contractual 15-minuto existe como vista:
        gold.vw_detalle_contrato_15min

      Esta vista no se materializa por defecto, porque puede representar cientos
      de millones de filas.

    - Las vistas de resultado se construyen agregando primero la base valorizada
      y aplicando la prorrata contractual sobre agregaciones controladas.

    Esta etapa no exporta Parquet, CSV ni Excel.
    Esta etapa no genera reportes finales.
    Esta etapa no materializa el detalle contractual masivo.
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

        self.checks: list[GoldViewsCheck] = []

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
            GoldViewsCheck(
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

    def view_specs(self) -> list[GoldViewSpec]:
        return [
            GoldViewSpec(
                schema_name=VIEW_SCHEMA,
                view_name="vw_resultado_por_contrato",
                description="Resultado económico agregado por contrato regulado.",
            ),
            GoldViewSpec(
                schema_name=VIEW_SCHEMA,
                view_name="vw_resultado_por_suministrador",
                description="Resultado económico agregado por suministrador.",
            ),
            GoldViewSpec(
                schema_name=VIEW_SCHEMA,
                view_name="vw_resultado_por_distribuidora",
                description="Resultado económico agregado por distribuidora.",
            ),
            GoldViewSpec(
                schema_name=VIEW_SCHEMA,
                view_name="vw_resultado_por_grupo_balance",
                description="Resultado económico agregado por grupo balance.",
            ),
            GoldViewSpec(
                schema_name=VIEW_SCHEMA,
                view_name="vw_resultado_por_sistema",
                description="Resultado económico agregado por sistema de referenciación.",
            ),
            GoldViewSpec(
                schema_name=VIEW_SCHEMA,
                view_name="vw_resultado_por_nudo_nacional",
                description="Resultado económico agregado por nudo nacional.",
            ),
            GoldViewSpec(
                schema_name=VIEW_SCHEMA,
                view_name="vw_resultado_por_barra_retiro",
                description="Resultado económico agregado por barra y punto de retiro.",
            ),
            GoldViewSpec(
                schema_name=VIEW_SCHEMA,
                view_name="vw_resultado_por_barra_compra",
                description="Resultado económico agregado por barra CMg de compra.",
            ),
        ]

    def validate_database_file(self, database_path: Path) -> bool:
        if not database_path.exists():
            self.add_check(
                name="database.existe",
                severity="critical",
                status="fail",
                message=(
                    "No existe la base DuckDB mensual. "
                    "Ejecute primero gold.database y gold.detalle_calculo."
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

    def object_exists(
        self,
        con: duckdb.DuckDBPyConnection,
        schema_name: str,
        object_name: str,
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

        return int(count or 0) > 0

    def validate_object_exists(
        self,
        con: duckdb.DuckDBPyConnection,
        schema_name: str,
        object_name: str,
        object_label: str,
    ) -> bool:
        if not self.object_exists(con, schema_name, object_name):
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
                BASE_FACT_SCHEMA,
                BASE_FACT_TABLE_NAME,
                BASE_FACT_TABLE,
            ),
            self.validate_object_exists(
                con,
                DETAIL_VIEW_SCHEMA,
                DETAIL_VIEW_NAME,
                DETAIL_VIEW,
            ),
            self.validate_object_exists(
                con,
                "silver",
                "contratos_regulados_prorrata_mensual",
                "silver.contratos_regulados_prorrata_mensual",
            ),
            self.validate_object_exists(
                con,
                "meta",
                "run_info",
                "meta.run_info",
            ),
            self.validate_object_exists(
                con,
                "meta",
                "gold_detail_runs",
                "meta.gold_detail_runs",
            ),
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
                message="Faltan columnas obligatorias para construir vistas gold.",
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
            message="Columnas obligatorias disponibles para construir vistas gold.",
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
                schema_name=BASE_FACT_SCHEMA,
                object_name=BASE_FACT_TABLE_NAME,
                required_columns=BASE_FACT_REQUIRED_COLUMNS,
                check_prefix=BASE_FACT_TABLE,
            ),
            self.validate_required_columns(
                con=con,
                schema_name="silver",
                object_name="contratos_regulados_prorrata_mensual",
                required_columns=CONTRATOS_REQUIRED_COLUMNS,
                check_prefix="silver.contratos_regulados_prorrata_mensual",
            ),
        ]

        return all(checks)

    def validate_period_consistency(self, con: duckdb.DuckDBPyConnection) -> None:
        objects = [
            (BASE_FACT_TABLE, "base_fact"),
            (
                "silver.contratos_regulados_prorrata_mensual",
                "contratos_regulados_prorrata_mensual",
            ),
        ]

        inconsistencies: list[dict[str, Any]] = []

        for object_name, label in objects:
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
                FROM {object_name}
                """
            ).fetchone()

            total_rows = int(row[0] or 0)
            inconsistent_rows = int(row[1] or 0)

            if inconsistent_rows > 0:
                inconsistencies.append(
                    {
                        "object": label,
                        "total_rows": total_rows,
                        "inconsistent_rows": inconsistent_rows,
                    }
                )

        if inconsistencies:
            self.add_check(
                name="gold.views.periodo",
                severity="critical",
                status="fail",
                message="Existen registros fuera del período solicitado.",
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
                name="gold.views.periodo",
                severity="critical",
                status="ok",
                message="Los objetos base corresponden al período solicitado.",
                details={
                    "periodo": self.periodo,
                    "anio": self.anio,
                    "mes": self.mes,
                },
            )

    def existing_result_views(self, con: duckdb.DuckDBPyConnection) -> list[str]:
        existing: list[str] = []

        for view_name in RESULT_VIEWS:
            if self.object_exists(con, VIEW_SCHEMA, view_name):
                existing.append(f"{VIEW_SCHEMA}.{view_name}")

        return existing

    def validate_output_policy(self, con: duckdb.DuckDBPyConnection) -> bool:
        existing = self.existing_result_views(con)

        if existing and not self.overwrite:
            self.add_check(
                name="gold.views.sobrescritura",
                severity="critical",
                status="fail",
                message=(
                    "Existen vistas gold previas. "
                    "Use overwrite=True para regenerarlas."
                ),
                details={"existing_views": existing},
            )
            return False

        self.add_check(
            name="gold.views.salida_preparada",
            severity="critical",
            status="ok",
            message="Política de salida de vistas gold validada.",
            details={
                "existing_views": existing,
                "overwrite": self.overwrite,
                "target_views": [f"{VIEW_SCHEMA}.{view}" for view in RESULT_VIEWS],
            },
        )
        return True

    def drop_result_views(self, con: duckdb.DuckDBPyConnection) -> None:
        for view_name in RESULT_VIEWS:
            full_name = f"{VIEW_SCHEMA}.{view_name}"
            con.execute(f"DROP VIEW IF EXISTS {full_name}")

        self.add_check(
            name="gold.views.limpieza_previa",
            severity="info",
            status="ok",
            message="Vistas gold previas eliminadas si existían.",
            details={"views": [f"{VIEW_SCHEMA}.{view}" for view in RESULT_VIEWS]},
        )

    def create_resultado_por_contrato_view(self, con: duckdb.DuckDBPyConnection) -> None:
        con.execute(
            f"""
            CREATE OR REPLACE VIEW {VIEW_SCHEMA}.vw_resultado_por_contrato AS
            WITH base_grupo AS (
                SELECT
                    periodo,
                    anio,
                    mes,
                    nombre_corto_balance,
                    COUNT(*) AS base_registros,
                    COUNT(DISTINCT clave) AS claves_balance,
                    COUNT(DISTINCT punto_retiro_armo) AS puntos_retiro_armo,
                    COUNT(DISTINCT sistema) AS sistemas,
                    COUNT(DISTINCT nudo_nacional) AS nudos_nacionales,
                    COUNT(DISTINCT nombre_barra_cmg) AS barras_cmg,
                    SUM(energia_retiro_ref_kwh) AS energia_retiro_ref_kwh,
                    SUM(valor_retiro_ref_clp) AS valor_retiro_ref_clp,
                    SUM(energia_compra_nudo_kwh) AS energia_compra_nudo_kwh,
                    SUM(valor_compra_nudo_clp) AS valor_compra_nudo_clp
                FROM {BASE_FACT_TABLE}
                GROUP BY
                    periodo,
                    anio,
                    mes,
                    nombre_corto_balance
            )
            SELECT
                b.periodo,
                b.anio,
                b.mes,

                b.nombre_corto_balance,
                CAST(c.grupo_balance AS VARCHAR) AS grupo_balance,

                CAST(c.distribuidora AS VARCHAR) AS distribuidora,
                CAST(c.licitacion AS VARCHAR) AS licitacion,
                CAST(c.adjudicataria AS VARCHAR) AS adjudicataria,
                CAST(c.suministrador_actual_raw AS VARCHAR) AS suministrador_actual_raw,
                CAST(c.codigo_coordinado_suministrador AS VARCHAR)
                    AS codigo_coordinado_suministrador,
                CAST(c.razon_social_suministrador AS VARCHAR)
                    AS razon_social_suministrador,
                CAST(c.rut_suministrador AS VARCHAR) AS rut_suministrador,
                CAST(c.nombre_corto_suministrador AS VARCHAR)
                    AS nombre_corto_suministrador,

                CAST(c.tipo_bloque AS VARCHAR) AS tipo_bloque,
                CAST(c.bloque AS VARCHAR) AS bloque,
                CAST(c.bloque2 AS VARCHAR) AS bloque2,
                CAST(c.codigo_cne AS VARCHAR) AS codigo_cne,
                TRY_CAST(c.vigencia_inicio AS DATE) AS vigencia_inicio,
                TRY_CAST(c.vigencia_fin AS DATE) AS vigencia_fin,

                CAST(c.energia_mensual_mwh AS DOUBLE) AS energia_mensual_mwh,
                CAST(c.energia_total_grupo_balance_mwh AS DOUBLE)
                    AS energia_total_grupo_balance_mwh,
                CAST(c.prorrata_grupo_balance AS DOUBLE) AS prorrata_grupo_balance,

                b.base_registros,
                b.claves_balance,
                b.puntos_retiro_armo,
                b.sistemas,
                b.nudos_nacionales,
                b.barras_cmg,

                b.energia_retiro_ref_kwh AS energia_retiro_grupo_kwh,
                b.valor_retiro_ref_clp AS valor_retiro_grupo_clp,
                b.energia_compra_nudo_kwh AS energia_compra_grupo_kwh,
                b.valor_compra_nudo_clp AS valor_compra_grupo_clp,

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
                ) AS diferencia_compra_clp

            FROM base_grupo AS b
            INNER JOIN silver.contratos_regulados_prorrata_mensual AS c
                ON b.periodo = CAST(c.periodo AS VARCHAR)
               AND b.nombre_corto_balance = CAST(c.nombre_corto_balance AS VARCHAR)
            """
        )

    def create_summary_views(self, con: duckdb.DuckDBPyConnection) -> None:
        con.execute(
            f"""
            CREATE OR REPLACE VIEW {VIEW_SCHEMA}.vw_resultado_por_suministrador AS
            SELECT
                periodo,
                anio,
                mes,
                codigo_coordinado_suministrador,
                razon_social_suministrador,
                rut_suministrador,
                nombre_corto_suministrador,
                COUNT(*) AS registros_contrato,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                SUM(energia_mensual_mwh) AS energia_mensual_mwh,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM {VIEW_SCHEMA}.vw_resultado_por_contrato
            GROUP BY
                periodo,
                anio,
                mes,
                codigo_coordinado_suministrador,
                razon_social_suministrador,
                rut_suministrador,
                nombre_corto_suministrador
            """
        )

        con.execute(
            f"""
            CREATE OR REPLACE VIEW {VIEW_SCHEMA}.vw_resultado_por_distribuidora AS
            SELECT
                periodo,
                anio,
                mes,
                distribuidora,
                COUNT(*) AS registros_contrato,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                SUM(energia_mensual_mwh) AS energia_mensual_mwh,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM {VIEW_SCHEMA}.vw_resultado_por_contrato
            GROUP BY
                periodo,
                anio,
                mes,
                distribuidora
            """
        )

        con.execute(
            f"""
            CREATE OR REPLACE VIEW {VIEW_SCHEMA}.vw_resultado_por_grupo_balance AS
            SELECT
                periodo,
                anio,
                mes,
                nombre_corto_balance,
                grupo_balance,
                COUNT(*) AS registros_contrato,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                MAX(base_registros) AS base_registros,
                MAX(claves_balance) AS claves_balance,
                MAX(puntos_retiro_armo) AS puntos_retiro_armo,
                MAX(sistemas) AS sistemas,
                MAX(nudos_nacionales) AS nudos_nacionales,
                MAX(barras_cmg) AS barras_cmg,
                SUM(energia_mensual_mwh) AS energia_mensual_mwh,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM {VIEW_SCHEMA}.vw_resultado_por_contrato
            GROUP BY
                periodo,
                anio,
                mes,
                nombre_corto_balance,
                grupo_balance
            """
        )

    def create_dimension_views(self, con: duckdb.DuckDBPyConnection) -> None:
        con.execute(
            f"""
            CREATE OR REPLACE VIEW {VIEW_SCHEMA}.vw_resultado_por_sistema AS
            WITH base_dim AS (
                SELECT
                    periodo,
                    anio,
                    mes,
                    nombre_corto_balance,
                    sistema,
                    COUNT(*) AS base_registros,
                    COUNT(DISTINCT clave) AS claves_balance,
                    COUNT(DISTINCT punto_retiro_armo) AS puntos_retiro_armo,
                    COUNT(DISTINCT nudo_nacional) AS nudos_nacionales,
                    COUNT(DISTINCT nombre_barra_cmg) AS barras_cmg,
                    SUM(energia_retiro_ref_kwh) AS energia_retiro_ref_kwh,
                    SUM(valor_retiro_ref_clp) AS valor_retiro_ref_clp,
                    SUM(energia_compra_nudo_kwh) AS energia_compra_nudo_kwh,
                    SUM(valor_compra_nudo_clp) AS valor_compra_nudo_clp
                FROM {BASE_FACT_TABLE}
                GROUP BY
                    periodo,
                    anio,
                    mes,
                    nombre_corto_balance,
                    sistema
            ),
            aplicado AS (
                SELECT
                    b.periodo,
                    b.anio,
                    b.mes,
                    b.sistema,
                    b.nombre_corto_balance,
                    c.codigo_cne,
                    c.codigo_coordinado_suministrador,
                    c.distribuidora,
                    b.base_registros,
                    b.claves_balance,
                    b.puntos_retiro_armo,
                    b.nudos_nacionales,
                    b.barras_cmg,
                    b.energia_retiro_ref_kwh * c.prorrata_grupo_balance
                        AS energia_retiro_contrato_kwh,
                    b.valor_retiro_ref_clp * c.prorrata_grupo_balance
                        AS valor_retiro_contrato_clp,
                    b.energia_compra_nudo_kwh * c.prorrata_grupo_balance
                        AS energia_compra_contrato_kwh,
                    b.valor_compra_nudo_clp * c.prorrata_grupo_balance
                        AS valor_compra_contrato_clp,
                    (
                        b.valor_retiro_ref_clp * c.prorrata_grupo_balance
                    )
                    -
                    (
                        b.valor_compra_nudo_clp * c.prorrata_grupo_balance
                    ) AS diferencia_compra_clp
                FROM base_dim AS b
                INNER JOIN silver.contratos_regulados_prorrata_mensual AS c
                    ON b.periodo = CAST(c.periodo AS VARCHAR)
                   AND b.nombre_corto_balance = CAST(c.nombre_corto_balance AS VARCHAR)
            )
            SELECT
                periodo,
                anio,
                mes,
                sistema,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                SUM(base_registros) AS base_registros_aplicados,
                SUM(claves_balance) AS claves_balance_aplicadas,
                SUM(puntos_retiro_armo) AS puntos_retiro_armo_aplicados,
                SUM(nudos_nacionales) AS nudos_nacionales_aplicados,
                SUM(barras_cmg) AS barras_cmg_aplicadas,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM aplicado
            GROUP BY
                periodo,
                anio,
                mes,
                sistema
            """
        )

        con.execute(
            f"""
            CREATE OR REPLACE VIEW {VIEW_SCHEMA}.vw_resultado_por_nudo_nacional AS
            WITH base_dim AS (
                SELECT
                    periodo,
                    anio,
                    mes,
                    nombre_corto_balance,
                    sistema,
                    nudo_nacional,
                    COUNT(*) AS base_registros,
                    COUNT(DISTINCT clave) AS claves_balance,
                    COUNT(DISTINCT punto_retiro_armo) AS puntos_retiro_armo,
                    COUNT(DISTINCT nombre_barra_cmg) AS barras_cmg,
                    SUM(energia_retiro_ref_kwh) AS energia_retiro_ref_kwh,
                    SUM(valor_retiro_ref_clp) AS valor_retiro_ref_clp,
                    SUM(energia_compra_nudo_kwh) AS energia_compra_nudo_kwh,
                    SUM(valor_compra_nudo_clp) AS valor_compra_nudo_clp
                FROM {BASE_FACT_TABLE}
                GROUP BY
                    periodo,
                    anio,
                    mes,
                    nombre_corto_balance,
                    sistema,
                    nudo_nacional
            ),
            aplicado AS (
                SELECT
                    b.periodo,
                    b.anio,
                    b.mes,
                    b.sistema,
                    b.nudo_nacional,
                    b.nombre_corto_balance,
                    c.codigo_cne,
                    c.codigo_coordinado_suministrador,
                    c.distribuidora,
                    b.base_registros,
                    b.claves_balance,
                    b.puntos_retiro_armo,
                    b.barras_cmg,
                    b.energia_retiro_ref_kwh * c.prorrata_grupo_balance
                        AS energia_retiro_contrato_kwh,
                    b.valor_retiro_ref_clp * c.prorrata_grupo_balance
                        AS valor_retiro_contrato_clp,
                    b.energia_compra_nudo_kwh * c.prorrata_grupo_balance
                        AS energia_compra_contrato_kwh,
                    b.valor_compra_nudo_clp * c.prorrata_grupo_balance
                        AS valor_compra_contrato_clp,
                    (
                        b.valor_retiro_ref_clp * c.prorrata_grupo_balance
                    )
                    -
                    (
                        b.valor_compra_nudo_clp * c.prorrata_grupo_balance
                    ) AS diferencia_compra_clp
                FROM base_dim AS b
                INNER JOIN silver.contratos_regulados_prorrata_mensual AS c
                    ON b.periodo = CAST(c.periodo AS VARCHAR)
                   AND b.nombre_corto_balance = CAST(c.nombre_corto_balance AS VARCHAR)
            )
            SELECT
                periodo,
                anio,
                mes,
                sistema,
                nudo_nacional,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                SUM(base_registros) AS base_registros_aplicados,
                SUM(claves_balance) AS claves_balance_aplicadas,
                SUM(puntos_retiro_armo) AS puntos_retiro_armo_aplicados,
                SUM(barras_cmg) AS barras_cmg_aplicadas,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM aplicado
            GROUP BY
                periodo,
                anio,
                mes,
                sistema,
                nudo_nacional
            """
        )

        con.execute(
            f"""
            CREATE OR REPLACE VIEW {VIEW_SCHEMA}.vw_resultado_por_barra_retiro AS
            WITH base_dim AS (
                SELECT
                    periodo,
                    anio,
                    mes,
                    nombre_corto_balance,
                    sistema,
                    nombre_barra_retiro,
                    tension_retiro,
                    punto_retiro_armo,
                    COUNT(*) AS base_registros,
                    COUNT(DISTINCT clave) AS claves_balance,
                    COUNT(DISTINCT nudo_nacional) AS nudos_nacionales,
                    COUNT(DISTINCT nombre_barra_cmg) AS barras_cmg,
                    SUM(energia_retiro_ref_kwh) AS energia_retiro_ref_kwh,
                    SUM(valor_retiro_ref_clp) AS valor_retiro_ref_clp,
                    SUM(energia_compra_nudo_kwh) AS energia_compra_nudo_kwh,
                    SUM(valor_compra_nudo_clp) AS valor_compra_nudo_clp
                FROM {BASE_FACT_TABLE}
                GROUP BY
                    periodo,
                    anio,
                    mes,
                    nombre_corto_balance,
                    sistema,
                    nombre_barra_retiro,
                    tension_retiro,
                    punto_retiro_armo
            ),
            aplicado AS (
                SELECT
                    b.periodo,
                    b.anio,
                    b.mes,
                    b.sistema,
                    b.nombre_barra_retiro,
                    b.tension_retiro,
                    b.punto_retiro_armo,
                    b.nombre_corto_balance,
                    c.codigo_cne,
                    c.codigo_coordinado_suministrador,
                    c.distribuidora,
                    b.base_registros,
                    b.claves_balance,
                    b.nudos_nacionales,
                    b.barras_cmg,
                    b.energia_retiro_ref_kwh * c.prorrata_grupo_balance
                        AS energia_retiro_contrato_kwh,
                    b.valor_retiro_ref_clp * c.prorrata_grupo_balance
                        AS valor_retiro_contrato_clp,
                    b.energia_compra_nudo_kwh * c.prorrata_grupo_balance
                        AS energia_compra_contrato_kwh,
                    b.valor_compra_nudo_clp * c.prorrata_grupo_balance
                        AS valor_compra_contrato_clp,
                    (
                        b.valor_retiro_ref_clp * c.prorrata_grupo_balance
                    )
                    -
                    (
                        b.valor_compra_nudo_clp * c.prorrata_grupo_balance
                    ) AS diferencia_compra_clp
                FROM base_dim AS b
                INNER JOIN silver.contratos_regulados_prorrata_mensual AS c
                    ON b.periodo = CAST(c.periodo AS VARCHAR)
                   AND b.nombre_corto_balance = CAST(c.nombre_corto_balance AS VARCHAR)
            )
            SELECT
                periodo,
                anio,
                mes,
                sistema,
                nombre_barra_retiro,
                tension_retiro,
                punto_retiro_armo,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                SUM(base_registros) AS base_registros_aplicados,
                SUM(claves_balance) AS claves_balance_aplicadas,
                SUM(nudos_nacionales) AS nudos_nacionales_aplicados,
                SUM(barras_cmg) AS barras_cmg_aplicadas,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM aplicado
            GROUP BY
                periodo,
                anio,
                mes,
                sistema,
                nombre_barra_retiro,
                tension_retiro,
                punto_retiro_armo
            """
        )

        con.execute(
            f"""
            CREATE OR REPLACE VIEW {VIEW_SCHEMA}.vw_resultado_por_barra_compra AS
            WITH base_dim AS (
                SELECT
                    periodo,
                    anio,
                    mes,
                    nombre_corto_balance,
                    sistema,
                    nudo_nacional,
                    nombre_barra_compra,
                    tension_compra,
                    nombre_barra_cmg,
                    COUNT(*) AS base_registros,
                    COUNT(DISTINCT clave) AS claves_balance,
                    COUNT(DISTINCT punto_retiro_armo) AS puntos_retiro_armo,
                    COUNT(DISTINCT nombre_barra_retiro) AS barras_retiro,
                    SUM(energia_retiro_ref_kwh) AS energia_retiro_ref_kwh,
                    SUM(valor_retiro_ref_clp) AS valor_retiro_ref_clp,
                    SUM(energia_compra_nudo_kwh) AS energia_compra_nudo_kwh,
                    SUM(valor_compra_nudo_clp) AS valor_compra_nudo_clp
                FROM {BASE_FACT_TABLE}
                GROUP BY
                    periodo,
                    anio,
                    mes,
                    nombre_corto_balance,
                    sistema,
                    nudo_nacional,
                    nombre_barra_compra,
                    tension_compra,
                    nombre_barra_cmg
            ),
            aplicado AS (
                SELECT
                    b.periodo,
                    b.anio,
                    b.mes,
                    b.sistema,
                    b.nudo_nacional,
                    b.nombre_barra_compra,
                    b.tension_compra,
                    b.nombre_barra_cmg,
                    b.nombre_corto_balance,
                    c.codigo_cne,
                    c.codigo_coordinado_suministrador,
                    c.distribuidora,
                    b.base_registros,
                    b.claves_balance,
                    b.puntos_retiro_armo,
                    b.barras_retiro,
                    b.energia_retiro_ref_kwh * c.prorrata_grupo_balance
                        AS energia_retiro_contrato_kwh,
                    b.valor_retiro_ref_clp * c.prorrata_grupo_balance
                        AS valor_retiro_contrato_clp,
                    b.energia_compra_nudo_kwh * c.prorrata_grupo_balance
                        AS energia_compra_contrato_kwh,
                    b.valor_compra_nudo_clp * c.prorrata_grupo_balance
                        AS valor_compra_contrato_clp,
                    (
                        b.valor_retiro_ref_clp * c.prorrata_grupo_balance
                    )
                    -
                    (
                        b.valor_compra_nudo_clp * c.prorrata_grupo_balance
                    ) AS diferencia_compra_clp
                FROM base_dim AS b
                INNER JOIN silver.contratos_regulados_prorrata_mensual AS c
                    ON b.periodo = CAST(c.periodo AS VARCHAR)
                   AND b.nombre_corto_balance = CAST(c.nombre_corto_balance AS VARCHAR)
            )
            SELECT
                periodo,
                anio,
                mes,
                sistema,
                nudo_nacional,
                nombre_barra_compra,
                tension_compra,
                nombre_barra_cmg,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                SUM(base_registros) AS base_registros_aplicados,
                SUM(claves_balance) AS claves_balance_aplicadas,
                SUM(puntos_retiro_armo) AS puntos_retiro_armo_aplicados,
                SUM(barras_retiro) AS barras_retiro_aplicadas,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM aplicado
            GROUP BY
                periodo,
                anio,
                mes,
                sistema,
                nudo_nacional,
                nombre_barra_compra,
                tension_compra,
                nombre_barra_cmg
            """
        )

    def create_views(self, con: duckdb.DuckDBPyConnection) -> None:
        if self.overwrite:
            self.progress("Eliminando vistas gold previas si existen...")
            self.drop_result_views(con)

        self.progress("Creando vista gold.vw_resultado_por_contrato...")
        self.create_resultado_por_contrato_view(con)

        self.progress("Creando vistas resumen por suministrador, distribuidora y grupo...")
        self.create_summary_views(con)

        self.progress("Creando vistas dimensionales por sistema, nudo y barras...")
        self.create_dimension_views(con)

        self.add_check(
            name="gold.views.creacion",
            severity="critical",
            status="ok",
            message="Vistas gold de resultados creadas correctamente.",
            details={"views": [f"{VIEW_SCHEMA}.{view}" for view in RESULT_VIEWS]},
        )

    def validate_view_compilation(self, con: duckdb.DuckDBPyConnection) -> None:
        failed: list[dict[str, str]] = []
        ok_views: list[str] = []

        for view_name in RESULT_VIEWS:
            full_name = f"{VIEW_SCHEMA}.{view_name}"

            try:
                con.execute(f"SELECT * FROM {full_name} LIMIT 0").fetchall()
                ok_views.append(full_name)
            except Exception as exc:
                failed.append({"view": full_name, "error": str(exc)})

        if failed:
            self.add_check(
                name="gold.views.compilacion",
                severity="critical",
                status="fail",
                message="Una o más vistas gold no compilan correctamente.",
                details={"failed": failed, "ok_views": ok_views},
            )
            return

        self.add_check(
            name="gold.views.compilacion",
            severity="critical",
            status="ok",
            message="Todas las vistas gold compilan correctamente.",
            details={"views": ok_views},
        )

    def validate_views_not_empty(self, con: duckdb.DuckDBPyConnection) -> None:
        summaries: list[dict[str, Any]] = []
        empty: list[str] = []

        for view_name in RESULT_VIEWS:
            full_name = f"{VIEW_SCHEMA}.{view_name}"
            count = con.execute(f"SELECT COUNT(*) FROM {full_name}").fetchone()[0]
            rows = int(count or 0)

            summaries.append({"view": full_name, "rows": rows})

            if rows <= 0:
                empty.append(full_name)

        if empty:
            self.add_check(
                name="gold.views.registros",
                severity="critical",
                status="fail",
                message="Una o más vistas gold no contienen registros.",
                details={"empty_views": empty, "summaries": summaries},
            )
            return

        self.add_check(
            name="gold.views.registros",
            severity="critical",
            status="ok",
            message="Todas las vistas gold contienen registros.",
            details={"summaries": summaries},
        )

    def validate_contract_result_conservation(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> None:
        row = con.execute(
            f"""
            WITH base AS (
                SELECT
                    SUM(energia_retiro_ref_kwh) AS base_energia_retiro_ref_kwh,
                    SUM(valor_retiro_ref_clp) AS base_valor_retiro_ref_clp,
                    SUM(energia_compra_nudo_kwh) AS base_energia_compra_nudo_kwh,
                    SUM(valor_compra_nudo_clp) AS base_valor_compra_nudo_clp
                FROM {BASE_FACT_TABLE}
            ),
            contratos AS (
                SELECT
                    SUM(energia_retiro_contrato_kwh) AS contrato_energia_retiro_kwh,
                    SUM(valor_retiro_contrato_clp) AS contrato_valor_retiro_clp,
                    SUM(energia_compra_contrato_kwh) AS contrato_energia_compra_kwh,
                    SUM(valor_compra_contrato_clp) AS contrato_valor_compra_clp
                FROM {VIEW_SCHEMA}.vw_resultado_por_contrato
            )
            SELECT
                base.base_energia_retiro_ref_kwh,
                contratos.contrato_energia_retiro_kwh,
                contratos.contrato_energia_retiro_kwh
                    - base.base_energia_retiro_ref_kwh AS diff_energia_retiro_kwh,

                base.base_valor_retiro_ref_clp,
                contratos.contrato_valor_retiro_clp,
                contratos.contrato_valor_retiro_clp
                    - base.base_valor_retiro_ref_clp AS diff_valor_retiro_clp,

                base.base_energia_compra_nudo_kwh,
                contratos.contrato_energia_compra_kwh,
                contratos.contrato_energia_compra_kwh
                    - base.base_energia_compra_nudo_kwh AS diff_energia_compra_kwh,

                base.base_valor_compra_nudo_clp,
                contratos.contrato_valor_compra_clp,
                contratos.contrato_valor_compra_clp
                    - base.base_valor_compra_nudo_clp AS diff_valor_compra_clp
            FROM base
            CROSS JOIN contratos
            """
        ).fetchone()

        ref_energia_retiro = float(row[0] or 0)
        diff_energia_retiro = float(row[2] or 0)

        ref_valor_retiro = float(row[3] or 0)
        diff_valor_retiro = float(row[5] or 0)

        ref_energia_compra = float(row[6] or 0)
        diff_energia_compra = float(row[8] or 0)

        ref_valor_compra = float(row[9] or 0)
        diff_valor_compra = float(row[11] or 0)

        tol_energia_retiro = max(
            ENERGY_ABS_TOLERANCE_KWH,
            abs(ref_energia_retiro) * REL_TOLERANCE,
        )
        tol_valor_retiro = max(
            VALUE_ABS_TOLERANCE_CLP,
            abs(ref_valor_retiro) * REL_TOLERANCE,
        )
        tol_energia_compra = max(
            ENERGY_ABS_TOLERANCE_KWH,
            abs(ref_energia_compra) * REL_TOLERANCE,
        )
        tol_valor_compra = max(
            VALUE_ABS_TOLERANCE_CLP,
            abs(ref_valor_compra) * REL_TOLERANCE,
        )

        details = {
            "base_energia_retiro_ref_kwh": ref_energia_retiro,
            "diff_energia_retiro_kwh": diff_energia_retiro,
            "tol_energia_retiro_kwh": tol_energia_retiro,
            "base_valor_retiro_ref_clp": ref_valor_retiro,
            "diff_valor_retiro_clp": diff_valor_retiro,
            "tol_valor_retiro_clp": tol_valor_retiro,
            "base_energia_compra_nudo_kwh": ref_energia_compra,
            "diff_energia_compra_kwh": diff_energia_compra,
            "tol_energia_compra_kwh": tol_energia_compra,
            "base_valor_compra_nudo_clp": ref_valor_compra,
            "diff_valor_compra_clp": diff_valor_compra,
            "tol_valor_compra_clp": tol_valor_compra,
            "energy_abs_tolerance_kwh": ENERGY_ABS_TOLERANCE_KWH,
            "value_abs_tolerance_clp": VALUE_ABS_TOLERANCE_CLP,
            "relative_tolerance": REL_TOLERANCE,
        }

        ok = (
            abs(diff_energia_retiro) <= tol_energia_retiro
            and abs(diff_valor_retiro) <= tol_valor_retiro
            and abs(diff_energia_compra) <= tol_energia_compra
            and abs(diff_valor_compra) <= tol_valor_compra
        )

        if not ok:
            self.add_check(
                name="gold.views.conservacion_contrato",
                severity="critical",
                status="fail",
                message=(
                    "La vista por contrato no conserva los totales de la base gold."
                ),
                details=details,
            )
            return

        self.add_check(
            name="gold.views.conservacion_contrato",
            severity="critical",
            status="ok",
            message="La vista por contrato conserva los totales de la base gold.",
            details=details,
        )

    def validate_summary_view_conservation(
        self,
        con: duckdb.DuckDBPyConnection,
        view_name: str,
        check_name: str,
    ) -> None:
        row = con.execute(
            f"""
            WITH contrato AS (
                SELECT
                    SUM(energia_retiro_contrato_kwh) AS energia_retiro,
                    SUM(valor_retiro_contrato_clp) AS valor_retiro,
                    SUM(energia_compra_contrato_kwh) AS energia_compra,
                    SUM(valor_compra_contrato_clp) AS valor_compra,
                    SUM(diferencia_compra_clp) AS diferencia
                FROM {VIEW_SCHEMA}.vw_resultado_por_contrato
            ),
            resumen AS (
                SELECT
                    SUM(energia_retiro_contrato_kwh) AS energia_retiro,
                    SUM(valor_retiro_contrato_clp) AS valor_retiro,
                    SUM(energia_compra_contrato_kwh) AS energia_compra,
                    SUM(valor_compra_contrato_clp) AS valor_compra,
                    SUM(diferencia_compra_clp) AS diferencia
                FROM {VIEW_SCHEMA}.{view_name}
            )
            SELECT
                contrato.energia_retiro AS ref_energia_retiro,
                resumen.energia_retiro AS resumen_energia_retiro,
                resumen.energia_retiro - contrato.energia_retiro AS diff_energia_retiro,

                contrato.valor_retiro AS ref_valor_retiro,
                resumen.valor_retiro AS resumen_valor_retiro,
                resumen.valor_retiro - contrato.valor_retiro AS diff_valor_retiro,

                contrato.energia_compra AS ref_energia_compra,
                resumen.energia_compra AS resumen_energia_compra,
                resumen.energia_compra - contrato.energia_compra AS diff_energia_compra,

                contrato.valor_compra AS ref_valor_compra,
                resumen.valor_compra AS resumen_valor_compra,
                resumen.valor_compra - contrato.valor_compra AS diff_valor_compra,

                contrato.diferencia AS ref_diferencia,
                resumen.diferencia AS resumen_diferencia,
                resumen.diferencia - contrato.diferencia AS diff_diferencia
            FROM contrato
            CROSS JOIN resumen
            """
        ).fetchone()

        ref_energia_retiro = float(row[0] or 0)
        resumen_energia_retiro = float(row[1] or 0)
        diff_energia_retiro = float(row[2] or 0)

        ref_valor_retiro = float(row[3] or 0)
        resumen_valor_retiro = float(row[4] or 0)
        diff_valor_retiro = float(row[5] or 0)

        ref_energia_compra = float(row[6] or 0)
        resumen_energia_compra = float(row[7] or 0)
        diff_energia_compra = float(row[8] or 0)

        ref_valor_compra = float(row[9] or 0)
        resumen_valor_compra = float(row[10] or 0)
        diff_valor_compra = float(row[11] or 0)

        ref_diferencia = float(row[12] or 0)
        resumen_diferencia = float(row[13] or 0)
        diff_diferencia = float(row[14] or 0)

        tol_energia_retiro = max(
            ENERGY_ABS_TOLERANCE_KWH,
            abs(ref_energia_retiro) * REL_TOLERANCE,
        )
        tol_valor_retiro = max(
            VALUE_ABS_TOLERANCE_CLP,
            abs(ref_valor_retiro) * REL_TOLERANCE,
        )
        tol_energia_compra = max(
            ENERGY_ABS_TOLERANCE_KWH,
            abs(ref_energia_compra) * REL_TOLERANCE,
        )
        tol_valor_compra = max(
            VALUE_ABS_TOLERANCE_CLP,
            abs(ref_valor_compra) * REL_TOLERANCE,
        )
        tol_diferencia = max(
            VALUE_ABS_TOLERANCE_CLP,
            abs(ref_diferencia) * REL_TOLERANCE,
        )

        details = {
            "view": f"{VIEW_SCHEMA}.{view_name}",
            "ref_energia_retiro": ref_energia_retiro,
            "resumen_energia_retiro": resumen_energia_retiro,
            "diff_energia_retiro": diff_energia_retiro,
            "tol_energia_retiro": tol_energia_retiro,
            "ref_valor_retiro": ref_valor_retiro,
            "resumen_valor_retiro": resumen_valor_retiro,
            "diff_valor_retiro": diff_valor_retiro,
            "tol_valor_retiro": tol_valor_retiro,
            "ref_energia_compra": ref_energia_compra,
            "resumen_energia_compra": resumen_energia_compra,
            "diff_energia_compra": diff_energia_compra,
            "tol_energia_compra": tol_energia_compra,
            "ref_valor_compra": ref_valor_compra,
            "resumen_valor_compra": resumen_valor_compra,
            "diff_valor_compra": diff_valor_compra,
            "tol_valor_compra": tol_valor_compra,
            "ref_diferencia": ref_diferencia,
            "resumen_diferencia": resumen_diferencia,
            "diff_diferencia": diff_diferencia,
            "tol_diferencia": tol_diferencia,
            "energy_abs_tolerance_kwh": ENERGY_ABS_TOLERANCE_KWH,
            "value_abs_tolerance_clp": VALUE_ABS_TOLERANCE_CLP,
            "relative_tolerance": REL_TOLERANCE,
        }

        ok = (
            abs(diff_energia_retiro) <= tol_energia_retiro
            and abs(diff_valor_retiro) <= tol_valor_retiro
            and abs(diff_energia_compra) <= tol_energia_compra
            and abs(diff_valor_compra) <= tol_valor_compra
            and abs(diff_diferencia) <= tol_diferencia
        )

        if not ok:
            self.add_check(
                name=check_name,
                severity="critical",
                status="fail",
                message="La vista resumen no conserva los totales por contrato.",
                details=details,
            )
            return

        self.add_check(
            name=check_name,
            severity="critical",
            status="ok",
            message="La vista resumen conserva los totales por contrato.",
            details=details,
        )

    def validate_summary_views_conservation(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> None:
        self.validate_summary_view_conservation(
            con,
            "vw_resultado_por_suministrador",
            "gold.views.conservacion_suministrador",
        )
        self.validate_summary_view_conservation(
            con,
            "vw_resultado_por_distribuidora",
            "gold.views.conservacion_distribuidora",
        )
        self.validate_summary_view_conservation(
            con,
            "vw_resultado_por_grupo_balance",
            "gold.views.conservacion_grupo_balance",
        )
        self.validate_summary_view_conservation(
            con,
            "vw_resultado_por_sistema",
            "gold.views.conservacion_sistema",
        )
        self.validate_summary_view_conservation(
            con,
            "vw_resultado_por_nudo_nacional",
            "gold.views.conservacion_nudo_nacional",
        )
        self.validate_summary_view_conservation(
            con,
            "vw_resultado_por_barra_retiro",
            "gold.views.conservacion_barra_retiro",
        )
        self.validate_summary_view_conservation(
            con,
            "vw_resultado_por_barra_compra",
            "gold.views.conservacion_barra_compra",
        )

    def validate_expected_views(self, con: duckdb.DuckDBPyConnection) -> None:
        found: list[dict[str, Any]] = []
        missing: list[dict[str, Any]] = []

        for spec in self.view_specs():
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
                [spec.schema_name, spec.view_name],
            )

            if rows:
                item = rows[0]
                item["description"] = spec.description
                found.append(item)
            else:
                missing.append(asdict(spec))

        if missing:
            self.add_check(
                name="gold.views.objetos",
                severity="critical",
                status="fail",
                message="Faltan vistas gold esperadas.",
                details={"missing": missing, "found": found},
            )
            return

        self.add_check(
            name="gold.views.objetos",
            severity="critical",
            status="ok",
            message="Todas las vistas gold esperadas existen.",
            details={"views": found},
        )

    def create_metadata_table(
        self,
        con: duckdb.DuckDBPyConnection,
        run_id: str,
        started_at: datetime,
    ) -> None:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS meta.gold_view_runs (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                created_at TIMESTAMP,
                views_count INTEGER,
                overwrite BOOLEAN
            )
            """
        )

        con.execute(
            """
            INSERT INTO meta.gold_view_runs
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                run_id,
                self.periodo,
                self.anio,
                self.mes,
                started_at.strftime("%Y-%m-%d %H:%M:%S"),
                len(RESULT_VIEWS),
                self.overwrite,
            ],
        )

        self.add_check(
            name="gold.views.metadata",
            severity="info",
            status="ok",
            message="Metadata de ejecución de vistas gold registrada.",
            details={
                "table": "meta.gold_view_runs",
                "run_id": run_id,
                "views_count": len(RESULT_VIEWS),
            },
        )

    def views_metadata(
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

        view_counts: list[dict[str, Any]] = []

        for view_name in RESULT_VIEWS:
            full_name = f"{VIEW_SCHEMA}.{view_name}"
            rows = con.execute(f"SELECT COUNT(*) FROM {full_name}").fetchone()[0]
            view_counts.append(
                {
                    "view": full_name,
                    "rows": int(rows or 0),
                }
            )

        economic_summary = self.query_to_dicts(
            con,
            f"""
            SELECT
                COUNT(*) AS contratos_resultado,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                SUM(energia_mensual_mwh) AS energia_mensual_mwh,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM {VIEW_SCHEMA}.vw_resultado_por_contrato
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
            "views": view_counts,
            "economic_summary": economic_summary[0] if economic_summary else {},
            "objects": objects,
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

        self.progress("Iniciando construcción de vistas gold...")
        database_ok = self.validate_database_file(database_path)

        if database_ok:
            con: duckdb.DuckDBPyConnection | None = None

            try:
                self.progress("Abriendo base DuckDB mensual...")
                con = self.connect(database_path)
                self.configure_connection(con)

                self.progress("Validando objetos requeridos...")
                self.validate_required_objects(con)

                if not self.has_critical_errors():
                    self.progress("Validando columnas requeridas...")
                    self.validate_all_required_columns(con)

                if not self.has_critical_errors():
                    self.progress("Validando consistencia de período...")
                    self.validate_period_consistency(con)

                if not self.has_critical_errors():
                    self.progress("Validando política de salida...")
                    self.validate_output_policy(con)

                if not self.has_critical_errors():
                    self.create_views(con)

                if not self.has_critical_errors():
                    self.progress("Validando compilación de vistas...")
                    self.validate_view_compilation(con)

                if not self.has_critical_errors():
                    self.progress("Validando que las vistas tengan registros...")
                    self.validate_views_not_empty(con)

                if not self.has_critical_errors():
                    self.progress("Validando conservación de resultados...")
                    self.validate_contract_result_conservation(con)
                    self.validate_summary_views_conservation(con)

                if not self.has_critical_errors():
                    self.progress("Registrando metadata de vistas...")
                    self.validate_expected_views(con)
                    self.create_metadata_table(con, run_id, started_at)
                    self.checkpoint_database(con)
                    output = self.views_metadata(con, database_path)

            except Exception as exc:
                self.add_check(
                    name="gold.views.procesamiento",
                    severity="critical",
                    status="fail",
                    message=f"No se pudieron construir las vistas gold: {exc}",
                    details={
                        "periodo": self.periodo,
                        "anio": self.anio,
                        "mes": self.mes,
                        "database_path": str(database_path),
                        "views": [f"{VIEW_SCHEMA}.{view}" for view in RESULT_VIEWS],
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
            "etapa": "gold_views",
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
            "views": [f"{VIEW_SCHEMA}.{view}" for view in RESULT_VIEWS],
            "output": output,
            "overwrite": self.overwrite,
            "summary": {
                "status": "fail" if critical_errors else "ok",
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "database_path": str(database_path),
                "views_count": len(RESULT_VIEWS),
            },
            "checks": [asdict(check) for check in self.checks],
        }

        manifest_path = manifest_dir / f"gold_views_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path = logs_dir / f"gold_views_{self.periodo}.log"
        log_path.write_text(_build_log_text(report), encoding="utf-8")

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
        }

        self.progress("Construcción de vistas gold finalizada.")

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
        f"Views count: {report['summary']['views_count']}",
        "",
        "Views:",
    ]

    for view in report["views"]:
        lines.append(f"- {view}")

    lines.append("")
    lines.append("Checks:")

    for check in report["checks"]:
        lines.append(
            f"- [{check['status'].upper()}] [{check['severity']}] "
            f"{check['name']}: {check['message']}"
        )

    output = report.get("output")

    if output:
        lines.append("")
        lines.append("Output:")
        lines.append(
            f"- Database: {output['database']['archivo']} "
            f"({output['database']['size_human']})"
        )

        lines.append("")
        lines.append("View rows:")
        for item in output.get("views", []):
            lines.append(f"- {item['view']}: {item['rows']}")

        summary = output.get("economic_summary", {})
        if summary:
            lines.append("")
            lines.append("Economic summary:")
            for key, value in summary.items():
                lines.append(f"- {key}: {value}")

    return "\n".join(lines) + "\n"


def build_gold_views(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    verbose: bool = True,
) -> dict[str, Any]:
    builder = GoldViewsBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        verbose=verbose,
    )
    return builder.run()


def render_gold_views_report(report: dict[str, Any]) -> None:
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
        f"[bold]Vistas:[/bold] {summary['views_count']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos\n"
        f"[bold]Base DuckDB:[/bold] {summary['database_path']}"
    )

    console.print(Panel(panel_text, title="Gold - Vistas analíticas"))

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
        views_table = Table(show_header=True, header_style="bold")
        views_table.add_column("Vista")
        views_table.add_column("Filas", justify="right")

        for item in output.get("views", []):
            views_table.add_row(item["view"], str(item["rows"]))

        console.print("")
        console.print(views_table)

        economic_summary = output.get("economic_summary", {})

        if economic_summary:
            summary_table = Table(show_header=True, header_style="bold")
            summary_table.add_column("Métrica")
            summary_table.add_column("Valor", justify="right")

            for key, value in economic_summary.items():
                summary_table.add_row(str(key), str(value))

            console.print("")
            console.print(summary_table)

    artifacts = report.get("artifacts", {})

    if artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts.get('log')}")