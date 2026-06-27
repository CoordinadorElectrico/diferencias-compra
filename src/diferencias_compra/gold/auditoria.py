from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime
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

AUDIT_SCHEMA = "audit"
AUDIT_TABLE_NAME = "audit_cuadres_gold"
AUDIT_TABLE = f"{AUDIT_SCHEMA}.{AUDIT_TABLE_NAME}"

AUDIT_SUMMARY_TABLE_NAME = "audit_resumen_gold"
AUDIT_SUMMARY_TABLE = f"{AUDIT_SCHEMA}.{AUDIT_SUMMARY_TABLE_NAME}"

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

SUMMARY_VIEWS = [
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
PRORRATA_ABS_TOLERANCE = 1e-8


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

CONTRACT_RESULT_REQUIRED_COLUMNS = [
    "periodo",
    "anio",
    "mes",
    "nombre_corto_balance",
    "grupo_balance",
    "distribuidora",
    "codigo_coordinado_suministrador",
    "razon_social_suministrador",
    "rut_suministrador",
    "nombre_corto_suministrador",
    "codigo_cne",
    "energia_mensual_mwh",
    "prorrata_grupo_balance",
    "energia_retiro_contrato_kwh",
    "valor_retiro_contrato_clp",
    "energia_compra_contrato_kwh",
    "valor_compra_contrato_clp",
    "diferencia_compra_clp",
]


@dataclass(frozen=True)
class GoldAuditCheck:
    name: str
    category: str
    severity: str
    status: str
    message: str
    metric_name: str | None
    expected_value: float | None
    actual_value: float | None
    difference_value: float | None
    tolerance_value: float | None
    unit: str | None
    details: dict[str, Any]


class GoldAuditoriaBuilder:
    """
    Ejecuta auditoría integral sobre la capa gold.

    Esta auditoría valida:

    - existencia de la base DuckDB mensual;
    - existencia de objetos silver, gold, meta y vistas analíticas;
    - columnas mínimas requeridas;
    - consistencia del período;
    - cobertura contratos-balance;
    - suma de prorratas por grupo balance;
    - conservación silver -> gold base;
    - conservación gold base -> resultado por contrato;
    - conservación resultado por contrato -> vistas resumen;
    - fórmulas principales;
    - nulos críticos;
    - valores atípicos relevantes.

    La auditoría escribe evidencia estructurada en:

        audit.audit_cuadres_gold
        audit.audit_resumen_gold

    Esta etapa no modifica cálculos.
    Esta etapa no exporta reportes finales.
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
        self.calendar_period = dict(self.cfg.calendar_period or {})

        self.checks: list[GoldAuditCheck] = []

    def progress(self, message: str) -> None:
        if self.verbose:
            timestamp = datetime.now().strftime("%H:%M:%S")
            print(f"[{timestamp}] {message}", flush=True)

    def add_check(
        self,
        name: str,
        category: str,
        severity: str,
        status: str,
        message: str,
        metric_name: str | None = None,
        expected_value: float | None = None,
        actual_value: float | None = None,
        difference_value: float | None = None,
        tolerance_value: float | None = None,
        unit: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.checks.append(
            GoldAuditCheck(
                name=name,
                category=category,
                severity=severity,
                status=status,
                message=message,
                metric_name=metric_name,
                expected_value=expected_value,
                actual_value=actual_value,
                difference_value=difference_value,
                tolerance_value=tolerance_value,
                unit=unit,
                details=details or {},
            )
        )

    def add_numeric_check(
        self,
        name: str,
        category: str,
        message_ok: str,
        message_fail: str,
        metric_name: str,
        expected_value: float,
        actual_value: float,
        abs_tolerance: float,
        rel_tolerance: float,
        unit: str,
        severity: str = "critical",
        details: dict[str, Any] | None = None,
    ) -> None:
        difference = actual_value - expected_value
        tolerance = max(abs_tolerance, abs(expected_value) * rel_tolerance)
        status = "ok" if abs(difference) <= tolerance else "fail"
        message = message_ok if status == "ok" else message_fail

        self.add_check(
            name=name,
            category=category,
            severity=severity,
            status=status,
            message=message,
            metric_name=metric_name,
            expected_value=float(expected_value),
            actual_value=float(actual_value),
            difference_value=float(difference),
            tolerance_value=float(tolerance),
            unit=unit,
            details=details,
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


    def calendar_summary(self) -> dict[str, Any]:
        validacion_cmg = self.calendar_period.get("validacion_cmg") or {}
        validacion_balance = self.calendar_period.get("validacion_balance") or {}

        return {
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "zona_horaria": self.calendar_period.get("zona_horaria"),
            "tipo_mes": self.calendar_period.get("tipo_mes", "normal"),
            "tipo_evento": self.calendar_period.get("tipo_evento"),
            "cuartos_base_sin_cambio_horario": self.calendar_period.get(
                "cuartos_base_sin_cambio_horario"
            ),
            "ajuste_cuartos_hora": self.calendar_period.get("ajuste_cuartos_hora"),
            "cuartos_hora_esperados": self.calendar_period.get("cuartos_hora_esperados"),
            "llave_temporal_operacional": self.calendar_period.get(
                "llave_temporal_operacional",
                "cuarto_hora",
            ),
            "cmg": {
                "hora_minima_valida": validacion_cmg.get("hora_minima_valida"),
                "hora_maxima_valida": validacion_cmg.get("hora_maxima_valida"),
                "permite_hora_25": validacion_cmg.get("permite_hora_25"),
                "intervalo_esperado_minutos": validacion_cmg.get(
                    "intervalo_esperado_minutos"
                ),
                "minutos_validos": validacion_cmg.get("minutos_validos"),
            },
            "balance": {
                "permite_fecha_medicion_duplicada": validacion_balance.get(
                    "permite_fecha_medicion_duplicada"
                ),
                "permite_hora_civil_duplicada": validacion_balance.get(
                    "permite_hora_civil_duplicada"
                ),
                "permite_hora_civil_saltada": validacion_balance.get(
                    "permite_hora_civil_saltada"
                ),
            },
        }

    def expected_quarters(self) -> int:
        value = self.calendar_period.get("cuartos_hora_esperados")
        if value is None:
            return 0
        return int(value)

    def validate_calendar_configuration(self) -> None:
        required = [
            "periodo",
            "anio",
            "mes",
            "tipo_mes",
            "cuartos_base_sin_cambio_horario",
            "ajuste_cuartos_hora",
            "cuartos_hora_esperados",
            "validacion_cmg",
            "validacion_balance",
        ]

        missing = [key for key in required if key not in self.calendar_period]

        if missing:
            self.add_check(
                name="calendario_operacional.configuracion",
                category="calendar",
                severity="critical",
                status="fail",
                message="Faltan claves obligatorias del calendario operacional.",
                details={
                    "missing": missing,
                    "periodo": self.periodo,
                    "calendar_period": self.calendar_period,
                },
            )
            return

        issues: list[dict[str, Any]] = []

        if str(self.calendar_period.get("periodo")) != self.periodo:
            issues.append(
                {
                    "error": "periodo_no_coincide",
                    "valor": self.calendar_period.get("periodo"),
                    "esperado": self.periodo,
                }
            )

        try:
            if int(self.calendar_period.get("anio")) != self.anio:
                issues.append(
                    {
                        "error": "anio_no_coincide",
                        "valor": self.calendar_period.get("anio"),
                        "esperado": self.anio,
                    }
                )
        except Exception:
            issues.append(
                {
                    "error": "anio_no_numerico",
                    "valor": self.calendar_period.get("anio"),
                }
            )

        try:
            if int(self.calendar_period.get("mes")) != self.mes:
                issues.append(
                    {
                        "error": "mes_no_coincide",
                        "valor": self.calendar_period.get("mes"),
                        "esperado": self.mes,
                    }
                )
        except Exception:
            issues.append(
                {
                    "error": "mes_no_numerico",
                    "valor": self.calendar_period.get("mes"),
                }
            )

        try:
            expected_quarters = self.expected_quarters()
        except Exception:
            expected_quarters = 0
            issues.append(
                {
                    "error": "cuartos_hora_esperados_no_numerico",
                    "valor": self.calendar_period.get("cuartos_hora_esperados"),
                }
            )

        if expected_quarters <= 0:
            issues.append(
                {
                    "error": "cuartos_hora_esperados_invalido",
                    "valor": expected_quarters,
                }
            )

        if not isinstance(self.calendar_period.get("validacion_cmg"), dict):
            issues.append(
                {
                    "error": "validacion_cmg_no_diccionario",
                    "valor": repr(self.calendar_period.get("validacion_cmg")),
                }
            )

        if not isinstance(self.calendar_period.get("validacion_balance"), dict):
            issues.append(
                {
                    "error": "validacion_balance_no_diccionario",
                    "valor": repr(self.calendar_period.get("validacion_balance")),
                }
            )

        if issues:
            self.add_check(
                name="calendario_operacional.configuracion",
                category="calendar",
                severity="critical",
                status="fail",
                message="La configuración de calendario operacional tiene inconsistencias.",
                details={
                    "issues": issues,
                    "calendar": self.calendar_summary(),
                },
            )
            return

        self.add_check(
            name="calendario_operacional.configuracion",
            category="calendar",
            severity="critical",
            status="ok",
            message="Calendario operacional resuelto correctamente para auditoría gold.",
            details={
                "calendar": self.calendar_summary(),
                "nota": (
                    "La auditoría gold valida cobertura por Cuarto de Hora contra "
                    "config/calendars/{anio}.yml. No usa fecha/hora civil como llave."
                ),
            },
        )

    def validate_temporal_coverage_object(
        self,
        con: duckdb.DuckDBPyConnection,
        sql_object: str,
        label: str,
    ) -> None:
        expected_quarters = self.expected_quarters()

        row = con.execute(
            f"""
            SELECT
                COUNT(*) AS total_rows,
                COUNT(DISTINCT CAST(cuarto_hora AS INTEGER)) AS cuartos_hora_distintos,
                MIN(CAST(cuarto_hora AS INTEGER)) AS cuarto_hora_min,
                MAX(CAST(cuarto_hora AS INTEGER)) AS cuarto_hora_max,
                SUM(CASE WHEN cuarto_hora IS NULL THEN 1 ELSE 0 END) AS cuarto_hora_nulo,
                SUM(
                    CASE
                        WHEN cuarto_hora IS NOT NULL
                         AND CAST(cuarto_hora AS INTEGER) < 1
                        THEN 1
                        ELSE 0
                    END
                ) AS cuarto_hora_menor_a_1,
                SUM(
                    CASE
                        WHEN cuarto_hora IS NOT NULL
                         AND CAST(cuarto_hora AS INTEGER) > ?
                        THEN 1
                        ELSE 0
                    END
                ) AS cuarto_hora_mayor_a_esperado
            FROM {sql_object}
            WHERE CAST(periodo AS VARCHAR) = ?
            """,
            [expected_quarters, self.periodo],
        ).fetchone()

        summary = {
            "object": sql_object,
            "label": label,
            "total_rows": int(row[0] or 0),
            "cuartos_hora_distintos": int(row[1] or 0),
            "cuarto_hora_min": int(row[2] or 0),
            "cuarto_hora_max": int(row[3] or 0),
            "cuarto_hora_nulo": int(row[4] or 0),
            "cuarto_hora_menor_a_1": int(row[5] or 0),
            "cuarto_hora_mayor_a_esperado": int(row[6] or 0),
            "cuartos_hora_esperados": expected_quarters,
            "calendar": self.calendar_summary(),
        }

        failures: list[dict[str, Any]] = []

        if summary["total_rows"] <= 0:
            failures.append({"error": "sin_registros_periodo"})

        if summary["cuarto_hora_nulo"] > 0:
            failures.append(
                {
                    "error": "cuarto_hora_nulo",
                    "rows": summary["cuarto_hora_nulo"],
                }
            )

        if summary["cuarto_hora_menor_a_1"] > 0:
            failures.append(
                {
                    "error": "cuarto_hora_menor_a_1",
                    "rows": summary["cuarto_hora_menor_a_1"],
                }
            )

        if summary["cuarto_hora_mayor_a_esperado"] > 0:
            failures.append(
                {
                    "error": "cuarto_hora_mayor_a_esperado",
                    "rows": summary["cuarto_hora_mayor_a_esperado"],
                    "cuartos_hora_esperados": expected_quarters,
                }
            )

        if summary["cuartos_hora_distintos"] != expected_quarters:
            failures.append(
                {
                    "error": "cantidad_cuartos_hora_no_coincide",
                    "valor": summary["cuartos_hora_distintos"],
                    "esperado": expected_quarters,
                }
            )

        if summary["cuarto_hora_min"] != 1:
            failures.append(
                {
                    "error": "cuarto_hora_min_no_es_1",
                    "valor": summary["cuarto_hora_min"],
                    "esperado": 1,
                }
            )

        if summary["cuarto_hora_max"] != expected_quarters:
            failures.append(
                {
                    "error": "cuarto_hora_max_no_coincide",
                    "valor": summary["cuarto_hora_max"],
                    "esperado": expected_quarters,
                }
            )

        missing_examples: list[dict[str, Any]] = []
        if failures and expected_quarters > 0:
            missing_examples = self.query_to_dicts(
                con,
                f"""
                WITH expected AS (
                    SELECT range AS cuarto_hora
                    FROM range(1, {expected_quarters + 1})
                ),
                observed AS (
                    SELECT DISTINCT CAST(cuarto_hora AS INTEGER) AS cuarto_hora
                    FROM {sql_object}
                    WHERE CAST(periodo AS VARCHAR) = ?
                      AND cuarto_hora IS NOT NULL
                )
                SELECT expected.cuarto_hora
                FROM expected
                LEFT JOIN observed
                    ON expected.cuarto_hora = observed.cuarto_hora
                WHERE observed.cuarto_hora IS NULL
                ORDER BY expected.cuarto_hora
                LIMIT 100
                """,
                [self.periodo],
            )

        if failures:
            self.add_check(
                name=f"{label}.cobertura_temporal",
                category="calendar",
                severity="critical",
                status="fail",
                message=(
                    f"{sql_object} no cumple la cobertura temporal esperada "
                    "según calendario operacional."
                ),
                metric_name="cuartos_hora_distintos",
                expected_value=float(expected_quarters),
                actual_value=float(summary["cuartos_hora_distintos"]),
                difference_value=float(summary["cuartos_hora_distintos"] - expected_quarters),
                tolerance_value=0.0,
                unit="quarters",
                details={
                    "summary": summary,
                    "failures": failures,
                    "missing_quarter_examples": missing_examples,
                    "nota": (
                        "La cobertura se valida por Cuarto de Hora. No se usa "
                        "Fecha_Medicion ni HORA civil como llave temporal."
                    ),
                },
            )
            return

        self.add_check(
            name=f"{label}.cobertura_temporal",
            category="calendar",
            severity="critical",
            status="ok",
            message=(
                f"{sql_object} cubre todos los cuartos de hora esperados "
                "según calendario operacional."
            ),
            metric_name="cuartos_hora_distintos",
            expected_value=float(expected_quarters),
            actual_value=float(summary["cuartos_hora_distintos"]),
            difference_value=0.0,
            tolerance_value=0.0,
            unit="quarters",
            details={
                "summary": summary,
                "nota": (
                    "Validación compatible con meses normales, retraso de reloj "
                    "(+4 cuartos) y adelanto de reloj (-4 cuartos)."
                ),
            },
        )

    def validate_temporal_coverage(self, con: duckdb.DuckDBPyConnection) -> None:
        self.validate_temporal_coverage_object(
            con=con,
            sql_object="silver.base_compra_grupo_15min",
            label="silver.base_compra",
        )
        self.validate_temporal_coverage_object(
            con=con,
            sql_object=BASE_FACT_TABLE,
            label="gold.base_fact",
        )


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
            category="database",
            severity="info",
            status="ok",
            message="Configuración de conexión DuckDB aplicada.",
            details={"applied": applied, "skipped": skipped},
        )

    def validate_database_file(self, database_path: Path) -> bool:
        if not database_path.exists():
            self.add_check(
                name="database.existe",
                category="database",
                severity="critical",
                status="fail",
                message=(
                    "No existe la base DuckDB mensual. "
                    "Ejecute primero gold.database, gold.detalle_calculo y gold.views."
                ),
                details={"path": str(database_path)},
            )
            return False

        if not database_path.is_file():
            self.add_check(
                name="database.tipo",
                category="database",
                severity="critical",
                status="fail",
                message="La ruta de DuckDB no corresponde a un archivo.",
                details={"path": str(database_path)},
            )
            return False

        size = database_path.stat().st_size

        self.add_check(
            name="database.existe",
            category="database",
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

    def create_audit_tables(self, con: duckdb.DuckDBPyConnection) -> None:
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {AUDIT_SCHEMA}")

        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {AUDIT_TABLE} (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                etapa VARCHAR,
                check_name VARCHAR,
                category VARCHAR,
                severity VARCHAR,
                status VARCHAR,
                message VARCHAR,
                metric_name VARCHAR,
                expected_value DOUBLE,
                actual_value DOUBLE,
                difference_value DOUBLE,
                tolerance_value DOUBLE,
                unit VARCHAR,
                details_json VARCHAR,
                created_at TIMESTAMP
            )
            """
        )

        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {AUDIT_SUMMARY_TABLE} (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                etapa VARCHAR,
                status VARCHAR,
                critical_errors INTEGER,
                warnings INTEGER,
                ok_checks INTEGER,
                total_checks INTEGER,
                database_path VARCHAR,
                created_at TIMESTAMP
            )
            """
        )

        self.add_check(
            name="audit.tables",
            category="audit",
            severity="info",
            status="ok",
            message="Tablas de auditoría creadas o verificadas.",
            details={
                "audit_table": AUDIT_TABLE,
                "summary_table": AUDIT_SUMMARY_TABLE,
            },
        )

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
        exists = self.object_exists(con, schema_name, object_name)

        self.add_check(
            name=f"{object_label}.existe",
            category="objects",
            severity="critical",
            status="ok" if exists else "fail",
            message=(
                f"Objeto requerido disponible: {schema_name}.{object_name}"
                if exists
                else f"No existe el objeto requerido: {schema_name}.{object_name}"
            ),
            details={"schema": schema_name, "object": object_name},
        )

        return exists

    def validate_required_objects(self, con: duckdb.DuckDBPyConnection) -> bool:
        required_objects = [
            ("silver", "base_compra_grupo_15min", "silver.base_compra_grupo_15min"),
            (
                "silver",
                "contratos_regulados_prorrata_mensual",
                "silver.contratos_regulados_prorrata_mensual",
            ),
            (
                "silver",
                "cobertura_contratos_balance",
                "silver.cobertura_contratos_balance",
            ),
            (BASE_FACT_SCHEMA, BASE_FACT_TABLE_NAME, BASE_FACT_TABLE),
            (DETAIL_VIEW_SCHEMA, DETAIL_VIEW_NAME, DETAIL_VIEW),
            ("meta", "run_info", "meta.run_info"),
            ("meta", "gold_detail_runs", "meta.gold_detail_runs"),
            ("meta", "gold_view_runs", "meta.gold_view_runs"),
        ]

        for view_name in RESULT_VIEWS:
            required_objects.append(
                (VIEW_SCHEMA, view_name, f"{VIEW_SCHEMA}.{view_name}")
            )

        checks = [
            self.validate_object_exists(con, schema, name, label)
            for schema, name, label in required_objects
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
                category="schema",
                severity="critical",
                status="fail",
                message="Faltan columnas obligatorias para auditoría gold.",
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
            category="schema",
            severity="critical",
            status="ok",
            message="Columnas obligatorias disponibles para auditoría gold.",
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
            self.validate_required_columns(
                con=con,
                schema_name="silver",
                object_name="cobertura_contratos_balance",
                required_columns=COBERTURA_REQUIRED_COLUMNS,
                check_prefix="silver.cobertura_contratos_balance",
            ),
            self.validate_required_columns(
                con=con,
                schema_name=VIEW_SCHEMA,
                object_name="vw_resultado_por_contrato",
                required_columns=CONTRACT_RESULT_REQUIRED_COLUMNS,
                check_prefix="gold.vw_resultado_por_contrato",
            ),
        ]

        return all(checks)

    def validate_period_consistency(self, con: duckdb.DuckDBPyConnection) -> None:
        objects = [
            (BASE_FACT_TABLE, "gold.base_fact"),
            ("silver.base_compra_grupo_15min", "silver.base_compra"),
            (
                "silver.contratos_regulados_prorrata_mensual",
                "silver.contratos",
            ),
            ("silver.cobertura_contratos_balance", "silver.cobertura"),
            ("gold.vw_resultado_por_contrato", "gold.resultado_contrato"),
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
                name="gold.periodo",
                category="consistency",
                severity="critical",
                status="fail",
                message="Existen registros fuera del período auditado.",
                details={
                    "expected": {
                        "periodo": self.periodo,
                        "anio": self.anio,
                        "mes": self.mes,
                    },
                    "inconsistencies": inconsistencies,
                },
            )
            return

        self.add_check(
            name="gold.periodo",
            category="consistency",
            severity="critical",
            status="ok",
            message="Todos los objetos auditados corresponden al período solicitado.",
            details={
                "periodo": self.periodo,
                "anio": self.anio,
                "mes": self.mes,
            },
        )

    def validate_no_massive_detail_materialization(self, con: duckdb.DuckDBPyConnection) -> None:
        legacy_exists = self.object_exists(
            con,
            "gold",
            "fact_diferencias_compra_detalle",
        )

        if legacy_exists:
            self.add_check(
                name="gold.detalle_masivo_materializado",
                category="architecture",
                severity="warning",
                status="warn",
                message=(
                    "Existe gold.fact_diferencias_compra_detalle. "
                    "Este objeto puede corresponder a una materialización masiva anterior."
                ),
                details={
                    "object": "gold.fact_diferencias_compra_detalle",
                    "recommendation": (
                        "Mantener detalle contractual 15-minuto como vista, "
                        "salvo que exista una necesidad explícita de materialización."
                    ),
                },
            )
            return

        self.add_check(
            name="gold.detalle_masivo_materializado",
            category="architecture",
            severity="info",
            status="ok",
            message="No existe materialización masiva del detalle contractual.",
            details={"object": "gold.fact_diferencias_compra_detalle"},
        )

    def validate_detail_view_compiles_only(self, con: duckdb.DuckDBPyConnection) -> None:
        try:
            con.execute(f"SELECT * FROM {DETAIL_VIEW} LIMIT 0").fetchall()
            self.add_check(
                name="gold.detalle_view.compilacion",
                category="architecture",
                severity="critical",
                status="ok",
                message=(
                    "La vista contractual 15-minuto compila correctamente. "
                    "No se contó ni se materializó para evitar evaluar cientos de millones de filas."
                ),
                details={
                    "view": DETAIL_VIEW,
                    "important_note": (
                        "No ejecutar SELECT COUNT(*) sobre esta vista salvo que sea estrictamente necesario."
                    ),
                },
            )
        except Exception as exc:
            self.add_check(
                name="gold.detalle_view.compilacion",
                category="architecture",
                severity="critical",
                status="fail",
                message="La vista contractual 15-minuto no compila correctamente.",
                details={"view": DETAIL_VIEW, "error": str(exc)},
            )

    def validate_row_counts(self, con: duckdb.DuckDBPyConnection) -> None:
        silver_rows = con.execute(
            "SELECT COUNT(*) FROM silver.base_compra_grupo_15min"
        ).fetchone()[0]

        gold_rows = con.execute(
            f"SELECT COUNT(*) FROM {BASE_FACT_TABLE}"
        ).fetchone()[0]

        self.add_numeric_check(
            name="gold.base_fact.row_count",
            category="row_count",
            message_ok="La tabla gold base conserva la cantidad de filas silver.",
            message_fail="La tabla gold base no conserva la cantidad de filas silver.",
            metric_name="rows",
            expected_value=float(silver_rows or 0),
            actual_value=float(gold_rows or 0),
            abs_tolerance=0.0,
            rel_tolerance=0.0,
            unit="rows",
        )

        contract_rows = con.execute(
            "SELECT COUNT(*) FROM silver.contratos_regulados_prorrata_mensual"
        ).fetchone()[0]

        result_contract_rows = con.execute(
            "SELECT COUNT(*) FROM gold.vw_resultado_por_contrato"
        ).fetchone()[0]

        self.add_numeric_check(
            name="gold.resultado_contrato.row_count",
            category="row_count",
            message_ok=(
                "La vista por contrato conserva la cantidad de registros contractuales."
            ),
            message_fail=(
                "La vista por contrato no conserva la cantidad de registros contractuales."
            ),
            metric_name="rows",
            expected_value=float(contract_rows or 0),
            actual_value=float(result_contract_rows or 0),
            abs_tolerance=0.0,
            rel_tolerance=0.0,
            unit="rows",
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
                category="coverage",
                severity="critical",
                status="fail",
                message="Existen grupos sin cobertura completa entre contratos y base.",
                metric_name="grupos_no_ok",
                expected_value=0.0,
                actual_value=float(not_ok or 0),
                difference_value=float(not_ok or 0),
                tolerance_value=0.0,
                unit="groups",
                details={"examples": examples},
            )
            return

        self.add_check(
            name="silver.cobertura",
            category="coverage",
            severity="critical",
            status="ok",
            message="Todos los grupos tienen cobertura completa entre contratos y base.",
            metric_name="grupos_no_ok",
            expected_value=0.0,
            actual_value=0.0,
            difference_value=0.0,
            tolerance_value=0.0,
            unit="groups",
            details={},
        )

    def validate_prorrata(self, con: duckdb.DuckDBPyConnection) -> None:
        invalid = self.query_to_dicts(
            con,
            f"""
            WITH prorratas AS (
                SELECT
                    periodo,
                    nombre_corto_balance,
                    COUNT(*) AS contratos,
                    SUM(prorrata_grupo_balance) AS prorrata_suma
                FROM silver.contratos_regulados_prorrata_mensual
                GROUP BY
                    periodo,
                    nombre_corto_balance
            )
            SELECT
                periodo,
                nombre_corto_balance,
                contratos,
                prorrata_suma,
                prorrata_suma - 1.0 AS diferencia
            FROM prorratas
            WHERE prorrata_suma IS NULL
               OR ABS(prorrata_suma - 1.0) > {PRORRATA_ABS_TOLERANCE}
            ORDER BY nombre_corto_balance
            LIMIT 100
            """,
        )

        if invalid:
            self.add_check(
                name="silver.prorrata",
                category="prorrata",
                severity="critical",
                status="fail",
                message="Existen grupos con prorrata contractual distinta de 1.",
                metric_name="grupos_prorrata_invalida",
                expected_value=0.0,
                actual_value=float(len(invalid)),
                difference_value=float(len(invalid)),
                tolerance_value=0.0,
                unit="groups",
                details={
                    "examples": invalid,
                    "tolerance": PRORRATA_ABS_TOLERANCE,
                },
            )
            return

        self.add_check(
            name="silver.prorrata",
            category="prorrata",
            severity="critical",
            status="ok",
            message="Todas las prorratas contractuales por grupo suman 1.",
            metric_name="grupos_prorrata_invalida",
            expected_value=0.0,
            actual_value=0.0,
            difference_value=0.0,
            tolerance_value=0.0,
            unit="groups",
            details={"tolerance": PRORRATA_ABS_TOLERANCE},
        )

    def validate_nulls(self, con: duckdb.DuckDBPyConnection) -> None:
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

        total = sum(summary.values())

        self.add_check(
            name="gold.base_fact.nulos_criticos",
            category="nulls",
            severity="critical",
            status="ok" if total == 0 else "fail",
            message=(
                "No existen nulos críticos en gold base."
                if total == 0
                else "Existen nulos críticos en gold base."
            ),
            metric_name="critical_nulls",
            expected_value=0.0,
            actual_value=float(total),
            difference_value=float(total),
            tolerance_value=0.0,
            unit="rows",
            details=summary,
        )

        row_contract = con.execute(
            """
            SELECT
                SUM(CASE WHEN codigo_cne IS NULL OR TRIM(codigo_cne) = '' THEN 1 ELSE 0 END) AS codigo_cne_nulls,
                SUM(CASE WHEN nombre_corto_balance IS NULL OR TRIM(nombre_corto_balance) = '' THEN 1 ELSE 0 END) AS nombre_corto_balance_nulls,
                SUM(CASE WHEN prorrata_grupo_balance IS NULL THEN 1 ELSE 0 END) AS prorrata_nulls,
                SUM(CASE WHEN diferencia_compra_clp IS NULL THEN 1 ELSE 0 END) AS diferencia_nulls
            FROM gold.vw_resultado_por_contrato
            """
        ).fetchone()

        contract_summary = {
            "codigo_cne_nulls": int(row_contract[0] or 0),
            "nombre_corto_balance_nulls": int(row_contract[1] or 0),
            "prorrata_nulls": int(row_contract[2] or 0),
            "diferencia_nulls": int(row_contract[3] or 0),
        }

        contract_total = sum(contract_summary.values())

        self.add_check(
            name="gold.resultado_contrato.nulos_criticos",
            category="nulls",
            severity="critical",
            status="ok" if contract_total == 0 else "fail",
            message=(
                "No existen nulos críticos en resultado por contrato."
                if contract_total == 0
                else "Existen nulos críticos en resultado por contrato."
            ),
            metric_name="critical_nulls",
            expected_value=0.0,
            actual_value=float(contract_total),
            difference_value=float(contract_total),
            tolerance_value=0.0,
            unit="rows",
            details=contract_summary,
        )

    def validate_base_formula(self, con: duckdb.DuckDBPyConnection) -> None:
        mismatches = con.execute(
            f"""
            SELECT COUNT(*)
            FROM {BASE_FACT_TABLE}
            WHERE ABS(
                    valor_compra_nudo_clp
                    - energia_compra_nudo_kwh * cmg_compra_clp_kwh
                  ) > GREATEST(
                    {VALUE_ABS_TOLERANCE_CLP},
                    ABS(energia_compra_nudo_kwh * cmg_compra_clp_kwh) * {REL_TOLERANCE}
                  )
            """
        ).fetchone()[0]

        self.add_check(
            name="gold.base_fact.formula_valor_compra",
            category="formula",
            severity="critical",
            status="ok" if int(mismatches or 0) == 0 else "fail",
            message=(
                "La fórmula valor_compra_nudo_clp es consistente."
                if int(mismatches or 0) == 0
                else "Existen registros con inconsistencia en valor_compra_nudo_clp."
            ),
            metric_name="formula_mismatches",
            expected_value=0.0,
            actual_value=float(mismatches or 0),
            difference_value=float(mismatches or 0),
            tolerance_value=0.0,
            unit="rows",
            details={
                "formula": "valor_compra_nudo_clp = energia_compra_nudo_kwh * cmg_compra_clp_kwh",
                "value_abs_tolerance_clp": VALUE_ABS_TOLERANCE_CLP,
                "relative_tolerance": REL_TOLERANCE,
            },
        )

    def validate_contract_formula(self, con: duckdb.DuckDBPyConnection) -> None:
        mismatches = con.execute(
            f"""
            SELECT COUNT(*)
            FROM gold.vw_resultado_por_contrato
            WHERE ABS(
                    diferencia_compra_clp
                    - (valor_retiro_contrato_clp - valor_compra_contrato_clp)
                  ) > GREATEST(
                    {VALUE_ABS_TOLERANCE_CLP},
                    ABS(valor_retiro_contrato_clp - valor_compra_contrato_clp) * {REL_TOLERANCE}
                  )
            """
        ).fetchone()[0]

        self.add_check(
            name="gold.resultado_contrato.formula_diferencia",
            category="formula",
            severity="critical",
            status="ok" if int(mismatches or 0) == 0 else "fail",
            message=(
                "La fórmula diferencia_compra_clp es consistente."
                if int(mismatches or 0) == 0
                else "Existen contratos con inconsistencia en diferencia_compra_clp."
            ),
            metric_name="formula_mismatches",
            expected_value=0.0,
            actual_value=float(mismatches or 0),
            difference_value=float(mismatches or 0),
            tolerance_value=0.0,
            unit="rows",
            details={
                "formula": "diferencia_compra_clp = valor_retiro_contrato_clp - valor_compra_contrato_clp",
                "value_abs_tolerance_clp": VALUE_ABS_TOLERANCE_CLP,
                "relative_tolerance": REL_TOLERANCE,
            },
        )

    def get_global_sums(
        self,
        con: duckdb.DuckDBPyConnection,
        sql_object: str,
        columns: dict[str, str],
    ) -> dict[str, float]:
        select_sql = ",\n".join(
            f"COALESCE(SUM({expression}), 0) AS {alias}"
            for alias, expression in columns.items()
        )

        row = con.execute(
            f"""
            SELECT
                {select_sql}
            FROM {sql_object}
            """
        ).fetchone()

        return {
            alias: float(row[index] or 0)
            for index, alias in enumerate(columns.keys())
        }

    def validate_silver_to_gold_base_conservation(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> None:
        silver = self.get_global_sums(
            con,
            "silver.base_compra_grupo_15min",
            {
                "energia_retiro_ref_kwh": "energia_retiro_ref_kwh",
                "valor_retiro_ref_clp": "valor_retiro_ref_clp",
                "energia_compra_nudo_kwh": "energia_compra_nudo_kwh",
                "valor_compra_nudo_clp": (
                    "energia_compra_nudo_kwh * cmg_compra_clp_kwh"
                ),
            },
        )

        gold = self.get_global_sums(
            con,
            BASE_FACT_TABLE,
            {
                "energia_retiro_ref_kwh": "energia_retiro_ref_kwh",
                "valor_retiro_ref_clp": "valor_retiro_ref_clp",
                "energia_compra_nudo_kwh": "energia_compra_nudo_kwh",
                "valor_compra_nudo_clp": "valor_compra_nudo_clp",
            },
        )

        self.add_numeric_check(
            name="cuadre.silver_gold.energia_retiro_ref",
            category="conservation",
            message_ok="Gold base conserva la energía de retiro referenciada desde silver.",
            message_fail="Gold base no conserva la energía de retiro referenciada desde silver.",
            metric_name="energia_retiro_ref_kwh",
            expected_value=silver["energia_retiro_ref_kwh"],
            actual_value=gold["energia_retiro_ref_kwh"],
            abs_tolerance=ENERGY_ABS_TOLERANCE_KWH,
            rel_tolerance=REL_TOLERANCE,
            unit="kWh",
        )

        self.add_numeric_check(
            name="cuadre.silver_gold.valor_retiro_ref",
            category="conservation",
            message_ok="Gold base conserva el valor de retiro referenciado desde silver.",
            message_fail="Gold base no conserva el valor de retiro referenciado desde silver.",
            metric_name="valor_retiro_ref_clp",
            expected_value=silver["valor_retiro_ref_clp"],
            actual_value=gold["valor_retiro_ref_clp"],
            abs_tolerance=VALUE_ABS_TOLERANCE_CLP,
            rel_tolerance=REL_TOLERANCE,
            unit="CLP",
        )

        self.add_numeric_check(
            name="cuadre.silver_gold.energia_compra_nudo",
            category="conservation",
            message_ok="Gold base conserva la energía de compra en nudo desde silver.",
            message_fail="Gold base no conserva la energía de compra en nudo desde silver.",
            metric_name="energia_compra_nudo_kwh",
            expected_value=silver["energia_compra_nudo_kwh"],
            actual_value=gold["energia_compra_nudo_kwh"],
            abs_tolerance=ENERGY_ABS_TOLERANCE_KWH,
            rel_tolerance=REL_TOLERANCE,
            unit="kWh",
        )

        self.add_numeric_check(
            name="cuadre.silver_gold.valor_compra_nudo",
            category="conservation",
            message_ok="Gold base conserva el valor de compra en nudo desde silver.",
            message_fail="Gold base no conserva el valor de compra en nudo desde silver.",
            metric_name="valor_compra_nudo_clp",
            expected_value=silver["valor_compra_nudo_clp"],
            actual_value=gold["valor_compra_nudo_clp"],
            abs_tolerance=VALUE_ABS_TOLERANCE_CLP,
            rel_tolerance=REL_TOLERANCE,
            unit="CLP",
        )

    def validate_group_conservation(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> None:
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
                GROUP BY
                    periodo,
                    nombre_corto_balance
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
                GROUP BY
                    periodo,
                    nombre_corto_balance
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

        self.add_check(
            name="cuadre.silver_gold.grupo_balance",
            category="conservation",
            severity="critical",
            status="ok" if not mismatches else "fail",
            message=(
                "Gold base conserva los totales silver por grupo balance."
                if not mismatches
                else "Gold base no conserva los totales silver por grupo balance."
            ),
            metric_name="group_mismatches",
            expected_value=0.0,
            actual_value=float(len(mismatches)),
            difference_value=float(len(mismatches)),
            tolerance_value=0.0,
            unit="groups",
            details={
                "examples": mismatches,
                "energy_abs_tolerance_kwh": ENERGY_ABS_TOLERANCE_KWH,
                "value_abs_tolerance_clp": VALUE_ABS_TOLERANCE_CLP,
                "relative_tolerance": REL_TOLERANCE,
            },
        )

    def validate_gold_base_to_contract_result_conservation(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> None:
        base = self.get_global_sums(
            con,
            BASE_FACT_TABLE,
            {
                "energia_retiro_ref_kwh": "energia_retiro_ref_kwh",
                "valor_retiro_ref_clp": "valor_retiro_ref_clp",
                "energia_compra_nudo_kwh": "energia_compra_nudo_kwh",
                "valor_compra_nudo_clp": "valor_compra_nudo_clp",
            },
        )

        contract = self.get_global_sums(
            con,
            "gold.vw_resultado_por_contrato",
            {
                "energia_retiro_ref_kwh": "energia_retiro_contrato_kwh",
                "valor_retiro_ref_clp": "valor_retiro_contrato_clp",
                "energia_compra_nudo_kwh": "energia_compra_contrato_kwh",
                "valor_compra_nudo_clp": "valor_compra_contrato_clp",
            },
        )

        self.add_numeric_check(
            name="cuadre.gold_contrato.energia_retiro",
            category="conservation",
            message_ok="Resultado por contrato conserva la energía de retiro de gold base.",
            message_fail="Resultado por contrato no conserva la energía de retiro de gold base.",
            metric_name="energia_retiro_contrato_kwh",
            expected_value=base["energia_retiro_ref_kwh"],
            actual_value=contract["energia_retiro_ref_kwh"],
            abs_tolerance=ENERGY_ABS_TOLERANCE_KWH,
            rel_tolerance=REL_TOLERANCE,
            unit="kWh",
        )

        self.add_numeric_check(
            name="cuadre.gold_contrato.valor_retiro",
            category="conservation",
            message_ok="Resultado por contrato conserva el valor de retiro de gold base.",
            message_fail="Resultado por contrato no conserva el valor de retiro de gold base.",
            metric_name="valor_retiro_contrato_clp",
            expected_value=base["valor_retiro_ref_clp"],
            actual_value=contract["valor_retiro_ref_clp"],
            abs_tolerance=VALUE_ABS_TOLERANCE_CLP,
            rel_tolerance=REL_TOLERANCE,
            unit="CLP",
        )

        self.add_numeric_check(
            name="cuadre.gold_contrato.energia_compra",
            category="conservation",
            message_ok="Resultado por contrato conserva la energía de compra de gold base.",
            message_fail="Resultado por contrato no conserva la energía de compra de gold base.",
            metric_name="energia_compra_contrato_kwh",
            expected_value=base["energia_compra_nudo_kwh"],
            actual_value=contract["energia_compra_nudo_kwh"],
            abs_tolerance=ENERGY_ABS_TOLERANCE_KWH,
            rel_tolerance=REL_TOLERANCE,
            unit="kWh",
        )

        self.add_numeric_check(
            name="cuadre.gold_contrato.valor_compra",
            category="conservation",
            message_ok="Resultado por contrato conserva el valor de compra de gold base.",
            message_fail="Resultado por contrato no conserva el valor de compra de gold base.",
            metric_name="valor_compra_contrato_clp",
            expected_value=base["valor_compra_nudo_clp"],
            actual_value=contract["valor_compra_nudo_clp"],
            abs_tolerance=VALUE_ABS_TOLERANCE_CLP,
            rel_tolerance=REL_TOLERANCE,
            unit="CLP",
        )

    def validate_summary_view_conservation(
        self,
        con: duckdb.DuckDBPyConnection,
        view_name: str,
    ) -> None:
        contract = self.get_global_sums(
            con,
            "gold.vw_resultado_por_contrato",
            {
                "energia_retiro_contrato_kwh": "energia_retiro_contrato_kwh",
                "valor_retiro_contrato_clp": "valor_retiro_contrato_clp",
                "energia_compra_contrato_kwh": "energia_compra_contrato_kwh",
                "valor_compra_contrato_clp": "valor_compra_contrato_clp",
                "diferencia_compra_clp": "diferencia_compra_clp",
            },
        )

        summary = self.get_global_sums(
            con,
            f"gold.{view_name}",
            {
                "energia_retiro_contrato_kwh": "energia_retiro_contrato_kwh",
                "valor_retiro_contrato_clp": "valor_retiro_contrato_clp",
                "energia_compra_contrato_kwh": "energia_compra_contrato_kwh",
                "valor_compra_contrato_clp": "valor_compra_contrato_clp",
                "diferencia_compra_clp": "diferencia_compra_clp",
            },
        )

        metrics = [
            (
                "energia_retiro_contrato_kwh",
                ENERGY_ABS_TOLERANCE_KWH,
                "kWh",
            ),
            (
                "valor_retiro_contrato_clp",
                VALUE_ABS_TOLERANCE_CLP,
                "CLP",
            ),
            (
                "energia_compra_contrato_kwh",
                ENERGY_ABS_TOLERANCE_KWH,
                "kWh",
            ),
            (
                "valor_compra_contrato_clp",
                VALUE_ABS_TOLERANCE_CLP,
                "CLP",
            ),
            (
                "diferencia_compra_clp",
                VALUE_ABS_TOLERANCE_CLP,
                "CLP",
            ),
        ]

        failures: list[dict[str, Any]] = []

        for metric_name, abs_tolerance, unit in metrics:
            expected = contract[metric_name]
            actual = summary[metric_name]
            difference = actual - expected
            tolerance = max(abs_tolerance, abs(expected) * REL_TOLERANCE)

            if abs(difference) > tolerance:
                failures.append(
                    {
                        "metric": metric_name,
                        "expected": expected,
                        "actual": actual,
                        "difference": difference,
                        "tolerance": tolerance,
                        "unit": unit,
                    }
                )

        self.add_check(
            name=f"cuadre.resumen.{view_name}",
            category="conservation",
            severity="critical",
            status="ok" if not failures else "fail",
            message=(
                f"La vista gold.{view_name} conserva los totales por contrato."
                if not failures
                else f"La vista gold.{view_name} no conserva los totales por contrato."
            ),
            metric_name="metric_failures",
            expected_value=0.0,
            actual_value=float(len(failures)),
            difference_value=float(len(failures)),
            tolerance_value=0.0,
            unit="metrics",
            details={
                "view": f"gold.{view_name}",
                "failures": failures,
                "relative_tolerance": REL_TOLERANCE,
            },
        )

    def validate_all_summary_views_conservation(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> None:
        for view_name in SUMMARY_VIEWS:
            self.validate_summary_view_conservation(con, view_name)

    def validate_views_not_empty(self, con: duckdb.DuckDBPyConnection) -> None:
        rows_summary: list[dict[str, Any]] = []
        empty_views: list[str] = []

        for view_name in RESULT_VIEWS:
            full_name = f"gold.{view_name}"
            rows = con.execute(f"SELECT COUNT(*) FROM {full_name}").fetchone()[0]
            rows_int = int(rows or 0)

            rows_summary.append({"view": full_name, "rows": rows_int})

            if rows_int <= 0:
                empty_views.append(full_name)

        self.add_check(
            name="gold.views.registros",
            category="views",
            severity="critical",
            status="ok" if not empty_views else "fail",
            message=(
                "Todas las vistas gold contienen registros."
                if not empty_views
                else "Una o más vistas gold no contienen registros."
            ),
            metric_name="empty_views",
            expected_value=0.0,
            actual_value=float(len(empty_views)),
            difference_value=float(len(empty_views)),
            tolerance_value=0.0,
            unit="views",
            details={
                "empty_views": empty_views,
                "rows_summary": rows_summary,
            },
        )

    def validate_atypical_values(self, con: duckdb.DuckDBPyConnection) -> None:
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

        total = sum(summary.values())

        self.add_check(
            name="gold.base_fact.valores_atipicos",
            category="warnings",
            severity="warning" if total > 0 else "info",
            status="warn" if total > 0 else "ok",
            message=(
                "Existen valores negativos o cero en variables relevantes."
                if total > 0
                else "No se detectaron valores negativos o cero en variables relevantes."
            ),
            metric_name="atypical_values",
            expected_value=0.0,
            actual_value=float(total),
            difference_value=float(total),
            tolerance_value=0.0,
            unit="rows",
            details=summary,
        )

    def validate_economic_summary(self, con: duckdb.DuckDBPyConnection) -> None:
        summary = self.query_to_dicts(
            con,
            """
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
            FROM gold.vw_resultado_por_contrato
            """,
        )

        data = summary[0] if summary else {}

        self.add_check(
            name="gold.resumen_economico",
            category="summary",
            severity="info",
            status="ok",
            message="Resumen económico gold calculado para trazabilidad.",
            details=data,
        )

    def store_audit_results(
        self,
        con: duckdb.DuckDBPyConnection,
        run_id: str,
        started_at: datetime,
        database_path: Path,
    ) -> None:
        created_at = started_at.strftime("%Y-%m-%d %H:%M:%S")

        if self.overwrite:
            con.execute(
                f"""
                DELETE FROM {AUDIT_TABLE}
                WHERE periodo = ?
                """,
                [self.periodo],
            )
            con.execute(
                f"""
                DELETE FROM {AUDIT_SUMMARY_TABLE}
                WHERE periodo = ?
                """,
                [self.periodo],
            )

        rows = []

        for check in self.checks:
            rows.append(
                [
                    run_id,
                    self.periodo,
                    self.anio,
                    self.mes,
                    "gold_auditoria",
                    check.name,
                    check.category,
                    check.severity,
                    check.status,
                    check.message,
                    check.metric_name,
                    check.expected_value,
                    check.actual_value,
                    check.difference_value,
                    check.tolerance_value,
                    check.unit,
                    json.dumps(check.details, ensure_ascii=False, default=str),
                    created_at,
                ]
            )

        con.executemany(
            f"""
            INSERT INTO {AUDIT_TABLE}
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

        critical_errors = sum(
            1
            for check in self.checks
            if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(
            1
            for check in self.checks
            if check.severity == "warning" or check.status == "warn"
        )
        ok_checks = sum(1 for check in self.checks if check.status == "ok")
        total_checks = len(self.checks)
        status = "fail" if critical_errors else "ok"

        con.execute(
            f"""
            INSERT INTO {AUDIT_SUMMARY_TABLE}
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                run_id,
                self.periodo,
                self.anio,
                self.mes,
                "gold_auditoria",
                status,
                critical_errors,
                warnings,
                ok_checks,
                total_checks,
                str(database_path),
                created_at,
            ],
        )

    def audit_metadata(
        self,
        con: duckdb.DuckDBPyConnection,
        database_path: Path,
        run_id: str,
    ) -> dict[str, Any]:
        audit_rows = con.execute(
            f"""
            SELECT COUNT(*)
            FROM {AUDIT_TABLE}
            WHERE run_id = ?
            """,
            [run_id],
        ).fetchone()[0]

        summary_rows = con.execute(
            f"""
            SELECT COUNT(*)
            FROM {AUDIT_SUMMARY_TABLE}
            WHERE run_id = ?
            """,
            [run_id],
        ).fetchone()[0]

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

        economic_summary = self.query_to_dicts(
            con,
            """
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
            FROM gold.vw_resultado_por_contrato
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
            "audit": {
                "audit_table": AUDIT_TABLE,
                "audit_rows": int(audit_rows or 0),
                "summary_table": AUDIT_SUMMARY_TABLE,
                "summary_rows": int(summary_rows or 0),
            },
            "economic_summary": economic_summary[0] if economic_summary else {},
            "objects": objects,
        }

    def checkpoint_database(self, con: duckdb.DuckDBPyConnection) -> None:
        try:
            con.execute("CHECKPOINT")
            self.add_check(
                name="database.checkpoint",
                category="database",
                severity="info",
                status="ok",
                message="Checkpoint DuckDB ejecutado correctamente.",
                details={},
            )
        except Exception as exc:
            self.add_check(
                name="database.checkpoint",
                category="database",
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

        self.progress("Iniciando auditoría gold...")
        database_ok = self.validate_database_file(database_path)

        if database_ok:
            con: duckdb.DuckDBPyConnection | None = None

            try:
                self.progress("Abriendo base DuckDB mensual...")
                con = self.connect(database_path)
                self.configure_connection(con)

                self.progress("Preparando tablas de auditoría...")
                self.create_audit_tables(con)

                self.progress("Validando calendario operacional...")
                self.validate_calendar_configuration()

                self.progress("Validando objetos requeridos...")
                self.validate_required_objects(con)

                if not self.has_critical_errors():
                    self.progress("Validando columnas requeridas...")
                    self.validate_all_required_columns(con)

                if not self.has_critical_errors():
                    self.progress("Validando consistencia de período...")
                    self.validate_period_consistency(con)

                if not self.has_critical_errors():
                    self.progress("Validando cobertura temporal gold...")
                    self.validate_temporal_coverage(con)

                if not self.has_critical_errors():
                    self.progress("Validando arquitectura gold...")
                    self.validate_no_massive_detail_materialization(con)
                    self.validate_detail_view_compiles_only(con)

                if not self.has_critical_errors():
                    self.progress("Validando conteos y cobertura...")
                    self.validate_row_counts(con)
                    self.validate_silver_coverage(con)
                    self.validate_prorrata(con)

                if not self.has_critical_errors():
                    self.progress("Validando nulos y fórmulas...")
                    self.validate_nulls(con)
                    self.validate_base_formula(con)
                    self.validate_contract_formula(con)

                if not self.has_critical_errors():
                    self.progress("Validando conservación silver -> gold...")
                    self.validate_silver_to_gold_base_conservation(con)
                    self.validate_group_conservation(con)

                if not self.has_critical_errors():
                    self.progress("Validando conservación gold -> contrato -> vistas resumen...")
                    self.validate_gold_base_to_contract_result_conservation(con)
                    self.validate_views_not_empty(con)
                    self.validate_all_summary_views_conservation(con)

                if not self.has_critical_errors():
                    self.progress("Validando advertencias y resumen económico...")
                    self.validate_atypical_values(con)
                    self.validate_economic_summary(con)

                self.progress("Guardando resultados de auditoría...")
                self.store_audit_results(
                    con=con,
                    run_id=run_id,
                    started_at=started_at,
                    database_path=database_path,
                )

                self.checkpoint_database(con)
                output = self.audit_metadata(con, database_path, run_id)

            except Exception as exc:
                self.add_check(
                    name="gold.auditoria.procesamiento",
                    category="processing",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo ejecutar la auditoría gold: {exc}",
                    details={
                        "periodo": self.periodo,
                        "anio": self.anio,
                        "mes": self.mes,
                        "database_path": str(database_path),
                    },
                )

                if con is not None:
                    try:
                        self.create_audit_tables(con)
                        self.store_audit_results(
                            con=con,
                            run_id=run_id,
                            started_at=started_at,
                            database_path=database_path,
                        )
                        self.checkpoint_database(con)
                        output = self.audit_metadata(con, database_path, run_id)
                    except Exception:
                        output = None

            finally:
                if con is not None:
                    con.close()

        finished_at = datetime.now()

        critical_errors = sum(
            1
            for check in self.checks
            if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(
            1
            for check in self.checks
            if check.severity == "warning" or check.status == "warn"
        )
        ok = sum(1 for check in self.checks if check.status == "ok")

        manifest_path = manifest_dir / f"gold_auditoria_{self.periodo}.json"
        log_path = logs_dir / f"gold_auditoria_{self.periodo}.log"

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "gold_auditoria",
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
            "audit_table": AUDIT_TABLE,
            "audit_summary_table": AUDIT_SUMMARY_TABLE,
            "calendar": self.calendar_summary(),
            "output": output,
            "overwrite": self.overwrite,
            "summary": {
                "status": "fail" if critical_errors else "ok",
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "database_path": str(database_path),
                "audit_table": AUDIT_TABLE,
                "audit_summary_table": AUDIT_SUMMARY_TABLE,
            },
            "checks": [asdict(check) for check in self.checks],
            "artifacts": {
                "manifest": str(manifest_path),
                "log": str(log_path),
            },
        }

        report_json = _json_safe(report)

        manifest_path.write_text(
            json.dumps(report_json, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        log_path.write_text(_build_log_text(report_json), encoding="utf-8")

        self.progress("Auditoría gold finalizada.")

        return report_json



def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value

    if isinstance(value, (datetime, date)):
        return value.isoformat()

    if isinstance(value, Path):
        return str(value)

    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}

    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]

    if isinstance(value, set):
        return sorted(_json_safe(item) for item in value)

    try:
        if hasattr(value, "item"):
            return _json_safe(value.item())
    except Exception:
        pass

    return str(value)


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
        f"Audit table: {report['summary']['audit_table']}",
        f"Audit summary table: {report['summary']['audit_summary_table']}",
        "",
        "Calendario operacional:",
        f"- tipo_mes: {report.get('calendar', {}).get('tipo_mes')}",
        f"- tipo_evento: {report.get('calendar', {}).get('tipo_evento')}",
        f"- zona_horaria: {report.get('calendar', {}).get('zona_horaria')}",
        f"- cuartos_base_sin_cambio_horario: {report.get('calendar', {}).get('cuartos_base_sin_cambio_horario')}",
        f"- ajuste_cuartos_hora: {report.get('calendar', {}).get('ajuste_cuartos_hora')}",
        f"- cuartos_hora_esperados: {report.get('calendar', {}).get('cuartos_hora_esperados')}",
        "",
        "Checks:",
    ]

    for check in report["checks"]:
        lines.append(
            f"- [{check['status'].upper()}] [{check['severity']}] "
            f"{check['name']}: {check['message']}"
        )

        if check.get("metric_name"):
            lines.append(
                "  "
                f"metric={check.get('metric_name')}; "
                f"expected={check.get('expected_value')}; "
                f"actual={check.get('actual_value')}; "
                f"diff={check.get('difference_value')}; "
                f"tolerance={check.get('tolerance_value')}; "
                f"unit={check.get('unit')}"
            )

    output = report.get("output")

    if output:
        lines.append("")
        lines.append("Output:")
        lines.append(
            f"- Database: {output['database']['archivo']} "
            f"({output['database']['size_human']})"
        )
        lines.append(f"- Audit table: {output['audit']['audit_table']}")
        lines.append(f"- Audit rows: {output['audit']['audit_rows']}")
        lines.append(f"- Summary table: {output['audit']['summary_table']}")
        lines.append(f"- Summary rows: {output['audit']['summary_rows']}")

        economic_summary = output.get("economic_summary", {})
        if economic_summary:
            lines.append("")
            lines.append("Economic summary:")
            for key, value in economic_summary.items():
                lines.append(f"- {key}: {value}")

    return "\n".join(lines) + "\n"


def build_gold_auditoria(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    verbose: bool = True,
) -> dict[str, Any]:
    builder = GoldAuditoriaBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        verbose=verbose,
    )
    return builder.run()


def run_gold_auditoria(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    verbose: bool = True,
) -> dict[str, Any]:
    return build_gold_auditoria(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        verbose=verbose,
    )


def render_gold_auditoria_report(report: dict[str, Any]) -> None:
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

    calendar_details = report.get("calendar", {})

    panel_text = (
        f"[bold]Período:[/bold] {report['periodo']}\n"
        f"[bold]Año:[/bold] {report['anio']}\n"
        f"[bold]Mes:[/bold] {report['mes']}\n"
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status_render}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Checks OK:[/bold] {summary['ok']}\n"
        f"[bold]Total checks:[/bold] {summary['total_checks']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos\n"
        f"[bold]Tipo mes:[/bold] {calendar_details.get('tipo_mes')}\n"
        f"[bold]Cuartos esperados:[/bold] {calendar_details.get('cuartos_hora_esperados')}\n"
        f"[bold]Base DuckDB:[/bold] {summary['database_path']}\n"
        f"[bold]Tabla auditoría:[/bold] {summary['audit_table']}"
    )

    console.print(Panel(panel_text, title="Gold - Auditoría integral"))

    checks_table = Table(show_header=True, header_style="bold")
    checks_table.add_column("Estado", width=8)
    checks_table.add_column("Severidad", width=10)
    checks_table.add_column("Categoría", width=16)
    checks_table.add_column("Check", width=54)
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
            check["category"],
            check["name"],
            check["message"],
        )

    console.print(checks_table)

    output = report.get("output")

    if output:
        audit_table = Table(show_header=True, header_style="bold")
        audit_table.add_column("Objeto")
        audit_table.add_column("Filas", justify="right")

        audit_table.add_row(
            output["audit"]["audit_table"],
            str(output["audit"]["audit_rows"]),
        )
        audit_table.add_row(
            output["audit"]["summary_table"],
            str(output["audit"]["summary_rows"]),
        )

        console.print("")
        console.print(audit_table)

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