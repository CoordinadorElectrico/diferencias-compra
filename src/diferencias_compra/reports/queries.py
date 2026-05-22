from __future__ import annotations

from dataclasses import dataclass
from textwrap import dedent
from typing import Any


GOLD_DATABASE_REQUIRED_OBJECTS = (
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
    "meta.run_info",
    "meta.gold_detail_runs",
    "meta.gold_view_runs",
    "meta.gold_export_runs",
    "meta.gold_pipeline_runs",
)

REPORT_RESULT_VIEWS = (
    "gold.vw_resultado_por_contrato",
    "gold.vw_resultado_por_suministrador",
    "gold.vw_resultado_por_distribuidora",
    "gold.vw_resultado_por_grupo_balance",
    "gold.vw_resultado_por_sistema",
    "gold.vw_resultado_por_nudo_nacional",
    "gold.vw_resultado_por_barra_retiro",
    "gold.vw_resultado_por_barra_compra",
)

FORBIDDEN_REPORT_OBJECTS = (
    "gold.vw_detalle_contrato_15min",
    "gold.fact_diferencias_compra_detalle",
)

ENERGY_ABS_TOLERANCE_KWH = 1e-6
VALUE_ABS_TOLERANCE_CLP = 0.01
REL_TOLERANCE = 1e-8

DEFAULT_TOP_N = 100
DEFAULT_EXCEL_CONTRACT_LIMIT = 5000


@dataclass(frozen=True)
class SourceObjectSpec:
    full_name: str
    required: bool
    description: str


@dataclass(frozen=True)
class ReportQuerySpec:
    name: str
    title: str
    category: str
    sheet_name: str
    description: str
    sql: str
    parameters: tuple[str, ...] = ()
    source_objects: tuple[str, ...] = ()
    include_in_excel: bool = True
    include_in_json: bool = False
    include_in_manifest: bool = True
    recommended_max_rows: int | None = None
    order: int = 0


def clean_sql(sql: str) -> str:
    return dedent(sql).strip()


def normalize_periodo(periodo: str) -> str:
    value = str(periodo).strip()

    if len(value) != 6 or not value.isdigit():
        raise ValueError(
            "El período debe tener formato YYYYMM. "
            f"Valor recibido: {periodo!r}."
        )

    month = int(value[4:6])

    if month < 1 or month > 12:
        raise ValueError(
            "El período tiene un mes inválido. "
            f"Valor recibido: {periodo!r}."
        )

    return value


def parameters_for_spec(
    spec: ReportQuerySpec,
    *,
    periodo: str,
) -> list[Any]:
    periodo_normalizado = normalize_periodo(periodo)
    values: list[Any] = []

    for parameter in spec.parameters:
        if parameter == "periodo":
            values.append(periodo_normalizado)
            continue

        raise ValueError(
            f"Parámetro no soportado en query spec {spec.name!r}: {parameter!r}."
        )

    return values


def source_object_specs() -> tuple[SourceObjectSpec, ...]:
    return (
        SourceObjectSpec(
            full_name="gold.fact_base_compra_valorizada_15min",
            required=True,
            description="Tabla gold base valorizada a nivel 15-minuto por grupo balance.",
        ),
        SourceObjectSpec(
            full_name="gold.vw_detalle_contrato_15min",
            required=True,
            description=(
                "Vista contractual 15-minuto no materializada. "
                "No debe exportarse ni contarse globalmente en reportes."
            ),
        ),
        SourceObjectSpec(
            full_name="gold.vw_resultado_por_contrato",
            required=True,
            description="Resultado económico agregado por contrato regulado.",
        ),
        SourceObjectSpec(
            full_name="gold.vw_resultado_por_suministrador",
            required=True,
            description="Resultado económico agregado por suministrador.",
        ),
        SourceObjectSpec(
            full_name="gold.vw_resultado_por_distribuidora",
            required=True,
            description="Resultado económico agregado por distribuidora.",
        ),
        SourceObjectSpec(
            full_name="gold.vw_resultado_por_grupo_balance",
            required=True,
            description="Resultado económico agregado por grupo balance.",
        ),
        SourceObjectSpec(
            full_name="gold.vw_resultado_por_sistema",
            required=True,
            description="Resultado económico agregado por sistema de referenciación.",
        ),
        SourceObjectSpec(
            full_name="gold.vw_resultado_por_nudo_nacional",
            required=True,
            description="Resultado económico agregado por nudo nacional.",
        ),
        SourceObjectSpec(
            full_name="gold.vw_resultado_por_barra_retiro",
            required=True,
            description="Resultado económico agregado por barra y punto de retiro.",
        ),
        SourceObjectSpec(
            full_name="gold.vw_resultado_por_barra_compra",
            required=True,
            description="Resultado económico agregado por barra CMg de compra.",
        ),
        SourceObjectSpec(
            full_name="audit.audit_cuadres_gold",
            required=True,
            description="Detalle de checks de auditoría gold.",
        ),
        SourceObjectSpec(
            full_name="audit.audit_resumen_gold",
            required=True,
            description="Resumen de auditoría gold.",
        ),
        SourceObjectSpec(
            full_name="meta.gold_pipeline_runs",
            required=True,
            description="Metadata de ejecuciones integrales de gold.",
        ),
        SourceObjectSpec(
            full_name="meta.gold_export_runs",
            required=True,
            description="Metadata de artefactos exportados desde gold.",
        ),
    )


def sql_objects_inventory() -> str:
    return clean_sql(
        """
        SELECT
            table_schema,
            table_name,
            table_type
        FROM information_schema.tables
        WHERE table_schema IN ('silver', 'gold', 'audit', 'meta')
        ORDER BY
            table_schema,
            table_name
        """
    )


def sql_required_objects_status() -> str:
    values = ",\n".join(
        f"('{object_name.split('.')[0]}', '{object_name.split('.')[1]}', '{object_name}')"
        for object_name in GOLD_DATABASE_REQUIRED_OBJECTS
    )

    return clean_sql(
        f"""
        WITH required_objects(schema_name, object_name, full_name) AS (
            VALUES
            {values}
        ),
        existing_objects AS (
            SELECT
                table_schema,
                table_name,
                table_type
            FROM information_schema.tables
            WHERE table_schema IN ('silver', 'gold', 'audit', 'meta')
        )
        SELECT
            required_objects.full_name,
            required_objects.schema_name,
            required_objects.object_name,
            existing_objects.table_type,
            CASE
                WHEN existing_objects.table_name IS NULL THEN 'missing'
                ELSE 'ok'
            END AS status
        FROM required_objects
        LEFT JOIN existing_objects
            ON required_objects.schema_name = existing_objects.table_schema
           AND required_objects.object_name = existing_objects.table_name
        ORDER BY
            required_objects.schema_name,
            required_objects.object_name
        """
    )


def sql_columns_inventory() -> str:
    important_objects = ", ".join(
        f"'{object_name.split('.')[1]}'"
        for object_name in GOLD_DATABASE_REQUIRED_OBJECTS
    )

    return clean_sql(
        f"""
        SELECT
            table_schema,
            table_name,
            ordinal_position,
            column_name,
            data_type
        FROM information_schema.columns
        WHERE table_schema IN ('gold', 'audit', 'meta')
          AND table_name IN ({important_objects})
        ORDER BY
            table_schema,
            table_name,
            ordinal_position
        """
    )


def sql_resumen_ejecutivo() -> str:
    return clean_sql(
        """
        WITH resultado AS (
            SELECT
                CAST(periodo AS VARCHAR) AS periodo,
                MIN(CAST(anio AS INTEGER)) AS anio,
                MIN(CAST(mes AS INTEGER)) AS mes,
                COUNT(*) AS registros_contrato,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                SUM(energia_mensual_mwh) AS energia_mensual_mwh,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp,
                CASE
                    WHEN SUM(valor_compra_contrato_clp) = 0 THEN NULL
                    ELSE
                        SUM(diferencia_compra_clp)
                        / ABS(SUM(valor_compra_contrato_clp))
                END AS diferencia_sobre_compra_ratio
            FROM gold.vw_resultado_por_contrato
            WHERE CAST(periodo AS VARCHAR) = ?
            GROUP BY
                CAST(periodo AS VARCHAR)
        ),
        ultima_auditoria AS (
            SELECT
                run_id AS audit_run_id,
                status AS audit_status,
                critical_errors AS audit_critical_errors,
                warnings AS audit_warnings,
                ok_checks AS audit_ok_checks,
                total_checks AS audit_total_checks,
                created_at AS audit_created_at
            FROM audit.audit_resumen_gold
            WHERE CAST(periodo AS VARCHAR) = ?
            ORDER BY
                created_at DESC
            LIMIT 1
        ),
        ultimo_pipeline AS (
            SELECT
                run_id AS pipeline_run_id,
                status AS pipeline_status,
                stages_count AS pipeline_stages_count,
                failed_stages AS pipeline_failed_stages,
                skipped_stages AS pipeline_skipped_stages,
                critical_errors AS pipeline_critical_errors,
                warnings AS pipeline_warnings,
                elapsed_seconds AS pipeline_elapsed_seconds,
                created_at AS pipeline_created_at
            FROM meta.gold_pipeline_runs
            WHERE CAST(periodo AS VARCHAR) = ?
            ORDER BY
                created_at DESC
            LIMIT 1
        )
        SELECT
            resultado.*,
            ultima_auditoria.audit_run_id,
            ultima_auditoria.audit_status,
            ultima_auditoria.audit_critical_errors,
            ultima_auditoria.audit_warnings,
            ultima_auditoria.audit_ok_checks,
            ultima_auditoria.audit_total_checks,
            ultima_auditoria.audit_created_at,
            ultimo_pipeline.pipeline_run_id,
            ultimo_pipeline.pipeline_status,
            ultimo_pipeline.pipeline_stages_count,
            ultimo_pipeline.pipeline_failed_stages,
            ultimo_pipeline.pipeline_skipped_stages,
            ultimo_pipeline.pipeline_critical_errors,
            ultimo_pipeline.pipeline_warnings,
            ultimo_pipeline.pipeline_elapsed_seconds,
            ultimo_pipeline.pipeline_created_at,
            CAST(CURRENT_TIMESTAMP AS VARCHAR) AS report_generated_at
        FROM resultado
        LEFT JOIN ultima_auditoria ON TRUE
        LEFT JOIN ultimo_pipeline ON TRUE
        """
    )


def sql_resultado_por_contrato() -> str:
    return clean_sql(
        """
        SELECT
            periodo,
            anio,
            mes,
            nombre_corto_balance,
            grupo_balance,
            distribuidora,
            licitacion,
            adjudicataria,
            suministrador_actual_raw,
            codigo_coordinado_suministrador,
            razon_social_suministrador,
            rut_suministrador,
            nombre_corto_suministrador,
            tipo_bloque,
            bloque,
            bloque2,
            codigo_cne,
            vigencia_inicio,
            vigencia_fin,
            energia_mensual_mwh,
            energia_total_grupo_balance_mwh,
            prorrata_grupo_balance,
            base_registros,
            claves_balance,
            puntos_retiro_armo,
            sistemas,
            nudos_nacionales,
            barras_cmg,
            energia_retiro_grupo_kwh,
            valor_retiro_grupo_clp,
            energia_compra_grupo_kwh,
            valor_compra_grupo_clp,
            energia_retiro_contrato_kwh,
            valor_retiro_contrato_clp,
            energia_compra_contrato_kwh,
            valor_compra_contrato_clp,
            diferencia_compra_clp
        FROM gold.vw_resultado_por_contrato
        WHERE CAST(periodo AS VARCHAR) = ?
        ORDER BY
            ABS(diferencia_compra_clp) DESC,
            nombre_corto_balance,
            codigo_cne
        """
    )


def sql_top_diferencias_contrato(limit: int = DEFAULT_TOP_N) -> str:
    return clean_sql(
        f"""
        SELECT
            periodo,
            anio,
            mes,
            codigo_cne,
            distribuidora,
            licitacion,
            adjudicataria,
            codigo_coordinado_suministrador,
            razon_social_suministrador,
            rut_suministrador,
            nombre_corto_suministrador,
            nombre_corto_balance,
            grupo_balance,
            bloque,
            bloque2,
            prorrata_grupo_balance,
            energia_mensual_mwh,
            energia_retiro_contrato_kwh,
            valor_retiro_contrato_clp,
            energia_compra_contrato_kwh,
            valor_compra_contrato_clp,
            diferencia_compra_clp
        FROM gold.vw_resultado_por_contrato
        WHERE CAST(periodo AS VARCHAR) = ?
        ORDER BY
            ABS(diferencia_compra_clp) DESC,
            codigo_cne
        LIMIT {int(limit)}
        """
    )


def sql_generic_result_view(view_name: str) -> str:
    return clean_sql(
        f"""
        SELECT *
        FROM {view_name}
        WHERE CAST(periodo AS VARCHAR) = ?
        ORDER BY
            ABS(diferencia_compra_clp) DESC
        """
    )


def sql_auditoria_resumen() -> str:
    return clean_sql(
        """
        SELECT
            run_id,
            periodo,
            anio,
            mes,
            etapa,
            status,
            critical_errors,
            warnings,
            ok_checks,
            total_checks,
            database_path,
            created_at
        FROM audit.audit_resumen_gold
        WHERE CAST(periodo AS VARCHAR) = ?
        ORDER BY
            created_at DESC
        """
    )


def sql_auditoria_checks_ultima() -> str:
    return clean_sql(
        """
        WITH ultima_auditoria AS (
            SELECT
                run_id
            FROM audit.audit_resumen_gold
            WHERE CAST(periodo AS VARCHAR) = ?
            ORDER BY
                created_at DESC
            LIMIT 1
        )
        SELECT
            checks.run_id,
            checks.periodo,
            checks.anio,
            checks.mes,
            checks.etapa,
            checks.check_name,
            checks.category,
            checks.severity,
            checks.status,
            checks.message,
            checks.metric_name,
            checks.expected_value,
            checks.actual_value,
            checks.difference_value,
            checks.tolerance_value,
            checks.unit,
            checks.details_json,
            checks.created_at
        FROM audit.audit_cuadres_gold AS checks
        INNER JOIN ultima_auditoria
            ON checks.run_id = ultima_auditoria.run_id
        ORDER BY
            CASE
                WHEN checks.status = 'fail' THEN 1
                WHEN checks.status = 'warn' THEN 2
                ELSE 3
            END,
            checks.category,
            checks.check_name
        """
    )


def sql_auditoria_alertas_ultima() -> str:
    return clean_sql(
        """
        WITH ultima_auditoria AS (
            SELECT
                run_id
            FROM audit.audit_resumen_gold
            WHERE CAST(periodo AS VARCHAR) = ?
            ORDER BY
                created_at DESC
            LIMIT 1
        )
        SELECT
            checks.run_id,
            checks.periodo,
            checks.check_name,
            checks.category,
            checks.severity,
            checks.status,
            checks.message,
            checks.metric_name,
            checks.expected_value,
            checks.actual_value,
            checks.difference_value,
            checks.tolerance_value,
            checks.unit,
            checks.details_json,
            checks.created_at
        FROM audit.audit_cuadres_gold AS checks
        INNER JOIN ultima_auditoria
            ON checks.run_id = ultima_auditoria.run_id
        WHERE checks.status IN ('fail', 'warn')
           OR checks.severity IN ('critical', 'warning')
        ORDER BY
            CASE
                WHEN checks.status = 'fail' THEN 1
                WHEN checks.status = 'warn' THEN 2
                ELSE 3
            END,
            checks.category,
            checks.check_name
        """
    )


def sql_metadata_pipeline_runs() -> str:
    return clean_sql(
        """
        SELECT
            run_id,
            periodo,
            anio,
            mes,
            created_at,
            finished_at,
            status,
            stages_count,
            failed_stages,
            skipped_stages,
            critical_errors,
            warnings,
            elapsed_seconds,
            overwrite,
            run_database,
            run_detalle,
            run_views,
            run_auditoria,
            run_exports,
            export_csv,
            export_parquet,
            export_excel,
            database_path,
            export_dir,
            manifest_path,
            log_path
        FROM meta.gold_pipeline_runs
        WHERE CAST(periodo AS VARCHAR) = ?
        ORDER BY
            created_at DESC
        """
    )


def sql_metadata_export_runs() -> str:
    return clean_sql(
        """
        SELECT
            run_id,
            periodo,
            anio,
            mes,
            created_at,
            export_dir,
            artifact_logical_name,
            source_object,
            format,
            path,
            rows,
            size_bytes,
            description,
            overwrite
        FROM meta.gold_export_runs
        WHERE CAST(periodo AS VARCHAR) = ?
        ORDER BY
            created_at DESC,
            format,
            artifact_logical_name,
            path
        """
    )


def sql_metadata_view_runs() -> str:
    return clean_sql(
        """
        SELECT
            run_id,
            periodo,
            anio,
            mes,
            created_at,
            views_count,
            overwrite
        FROM meta.gold_view_runs
        WHERE CAST(periodo AS VARCHAR) = ?
        ORDER BY
            created_at DESC
        """
    )


def sql_metadata_detail_runs() -> str:
    return clean_sql(
        """
        SELECT *
        FROM meta.gold_detail_runs
        WHERE CAST(periodo AS VARCHAR) = ?
        ORDER BY
            created_at DESC
        """
    )


def sql_cuadre_base_vs_resultado() -> str:
    return clean_sql(
        f"""
        WITH base AS (
            SELECT
                SUM(energia_retiro_ref_kwh) AS energia_retiro_kwh,
                SUM(valor_retiro_ref_clp) AS valor_retiro_clp,
                SUM(energia_compra_nudo_kwh) AS energia_compra_kwh,
                SUM(valor_compra_nudo_clp) AS valor_compra_clp
            FROM gold.fact_base_compra_valorizada_15min
            WHERE CAST(periodo AS VARCHAR) = ?
        ),
        resultado AS (
            SELECT
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_clp
            FROM gold.vw_resultado_por_contrato
            WHERE CAST(periodo AS VARCHAR) = ?
        )
        SELECT
            'energia_retiro_kwh' AS metric_name,
            base.energia_retiro_kwh AS base_value,
            resultado.energia_retiro_kwh AS result_value,
            resultado.energia_retiro_kwh - base.energia_retiro_kwh AS difference_value,
            GREATEST(
                {ENERGY_ABS_TOLERANCE_KWH},
                ABS(base.energia_retiro_kwh) * {REL_TOLERANCE}
            ) AS tolerance_value,
            'kWh' AS unit,
            CASE
                WHEN ABS(resultado.energia_retiro_kwh - base.energia_retiro_kwh)
                     <= GREATEST({ENERGY_ABS_TOLERANCE_KWH}, ABS(base.energia_retiro_kwh) * {REL_TOLERANCE})
                THEN 'ok'
                ELSE 'fail'
            END AS status
        FROM base
        CROSS JOIN resultado

        UNION ALL

        SELECT
            'valor_retiro_clp' AS metric_name,
            base.valor_retiro_clp AS base_value,
            resultado.valor_retiro_clp AS result_value,
            resultado.valor_retiro_clp - base.valor_retiro_clp AS difference_value,
            GREATEST(
                {VALUE_ABS_TOLERANCE_CLP},
                ABS(base.valor_retiro_clp) * {REL_TOLERANCE}
            ) AS tolerance_value,
            'CLP' AS unit,
            CASE
                WHEN ABS(resultado.valor_retiro_clp - base.valor_retiro_clp)
                     <= GREATEST({VALUE_ABS_TOLERANCE_CLP}, ABS(base.valor_retiro_clp) * {REL_TOLERANCE})
                THEN 'ok'
                ELSE 'fail'
            END AS status
        FROM base
        CROSS JOIN resultado

        UNION ALL

        SELECT
            'energia_compra_kwh' AS metric_name,
            base.energia_compra_kwh AS base_value,
            resultado.energia_compra_kwh AS result_value,
            resultado.energia_compra_kwh - base.energia_compra_kwh AS difference_value,
            GREATEST(
                {ENERGY_ABS_TOLERANCE_KWH},
                ABS(base.energia_compra_kwh) * {REL_TOLERANCE}
            ) AS tolerance_value,
            'kWh' AS unit,
            CASE
                WHEN ABS(resultado.energia_compra_kwh - base.energia_compra_kwh)
                     <= GREATEST({ENERGY_ABS_TOLERANCE_KWH}, ABS(base.energia_compra_kwh) * {REL_TOLERANCE})
                THEN 'ok'
                ELSE 'fail'
            END AS status
        FROM base
        CROSS JOIN resultado

        UNION ALL

        SELECT
            'valor_compra_clp' AS metric_name,
            base.valor_compra_clp AS base_value,
            resultado.valor_compra_clp AS result_value,
            resultado.valor_compra_clp - base.valor_compra_clp AS difference_value,
            GREATEST(
                {VALUE_ABS_TOLERANCE_CLP},
                ABS(base.valor_compra_clp) * {REL_TOLERANCE}
            ) AS tolerance_value,
            'CLP' AS unit,
            CASE
                WHEN ABS(resultado.valor_compra_clp - base.valor_compra_clp)
                     <= GREATEST({VALUE_ABS_TOLERANCE_CLP}, ABS(base.valor_compra_clp) * {REL_TOLERANCE})
                THEN 'ok'
                ELSE 'fail'
            END AS status
        FROM base
        CROSS JOIN resultado
        """
    )

def sql_cuadre_vistas_resumen() -> str:
    summary_views = (
        "gold.vw_resultado_por_suministrador",
        "gold.vw_resultado_por_distribuidora",
        "gold.vw_resultado_por_grupo_balance",
        "gold.vw_resultado_por_sistema",
        "gold.vw_resultado_por_nudo_nacional",
        "gold.vw_resultado_por_barra_retiro",
        "gold.vw_resultado_por_barra_compra",
    )

    branches: list[str] = []

    for view_name in summary_views:
        branches.append(
            f"""
            SELECT
                '{view_name}' AS view_name,
                'energia_retiro_contrato_kwh' AS metric_name,
                contrato.energia_retiro_contrato_kwh AS contrato_value,
                resumen.energia_retiro_contrato_kwh AS resumen_value,
                resumen.energia_retiro_contrato_kwh
                    - contrato.energia_retiro_contrato_kwh AS difference_value,
                GREATEST(
                    {ENERGY_ABS_TOLERANCE_KWH},
                    ABS(contrato.energia_retiro_contrato_kwh) * {REL_TOLERANCE}
                ) AS tolerance_value,
                'kWh' AS unit,
                CASE
                    WHEN ABS(resumen.energia_retiro_contrato_kwh - contrato.energia_retiro_contrato_kwh)
                         <= GREATEST({ENERGY_ABS_TOLERANCE_KWH}, ABS(contrato.energia_retiro_contrato_kwh) * {REL_TOLERANCE})
                    THEN 'ok'
                    ELSE 'fail'
                END AS status
            FROM contrato
            CROSS JOIN (
                SELECT
                    SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                    SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                    SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                    SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                    SUM(diferencia_compra_clp) AS diferencia_compra_clp
                FROM {view_name}
                WHERE CAST(periodo AS VARCHAR) = ?
            ) AS resumen

            UNION ALL

            SELECT
                '{view_name}' AS view_name,
                'valor_retiro_contrato_clp' AS metric_name,
                contrato.valor_retiro_contrato_clp AS contrato_value,
                resumen.valor_retiro_contrato_clp AS resumen_value,
                resumen.valor_retiro_contrato_clp
                    - contrato.valor_retiro_contrato_clp AS difference_value,
                GREATEST(
                    {VALUE_ABS_TOLERANCE_CLP},
                    ABS(contrato.valor_retiro_contrato_clp) * {REL_TOLERANCE}
                ) AS tolerance_value,
                'CLP' AS unit,
                CASE
                    WHEN ABS(resumen.valor_retiro_contrato_clp - contrato.valor_retiro_contrato_clp)
                         <= GREATEST({VALUE_ABS_TOLERANCE_CLP}, ABS(contrato.valor_retiro_contrato_clp) * {REL_TOLERANCE})
                    THEN 'ok'
                    ELSE 'fail'
                END AS status
            FROM contrato
            CROSS JOIN (
                SELECT
                    SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                    SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                    SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                    SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                    SUM(diferencia_compra_clp) AS diferencia_compra_clp
                FROM {view_name}
                WHERE CAST(periodo AS VARCHAR) = ?
            ) AS resumen

            UNION ALL

            SELECT
                '{view_name}' AS view_name,
                'energia_compra_contrato_kwh' AS metric_name,
                contrato.energia_compra_contrato_kwh AS contrato_value,
                resumen.energia_compra_contrato_kwh AS resumen_value,
                resumen.energia_compra_contrato_kwh
                    - contrato.energia_compra_contrato_kwh AS difference_value,
                GREATEST(
                    {ENERGY_ABS_TOLERANCE_KWH},
                    ABS(contrato.energia_compra_contrato_kwh) * {REL_TOLERANCE}
                ) AS tolerance_value,
                'kWh' AS unit,
                CASE
                    WHEN ABS(resumen.energia_compra_contrato_kwh - contrato.energia_compra_contrato_kwh)
                         <= GREATEST({ENERGY_ABS_TOLERANCE_KWH}, ABS(contrato.energia_compra_contrato_kwh) * {REL_TOLERANCE})
                    THEN 'ok'
                    ELSE 'fail'
                END AS status
            FROM contrato
            CROSS JOIN (
                SELECT
                    SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                    SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                    SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                    SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                    SUM(diferencia_compra_clp) AS diferencia_compra_clp
                FROM {view_name}
                WHERE CAST(periodo AS VARCHAR) = ?
            ) AS resumen

            UNION ALL

            SELECT
                '{view_name}' AS view_name,
                'valor_compra_contrato_clp' AS metric_name,
                contrato.valor_compra_contrato_clp AS contrato_value,
                resumen.valor_compra_contrato_clp AS resumen_value,
                resumen.valor_compra_contrato_clp
                    - contrato.valor_compra_contrato_clp AS difference_value,
                GREATEST(
                    {VALUE_ABS_TOLERANCE_CLP},
                    ABS(contrato.valor_compra_contrato_clp) * {REL_TOLERANCE}
                ) AS tolerance_value,
                'CLP' AS unit,
                CASE
                    WHEN ABS(resumen.valor_compra_contrato_clp - contrato.valor_compra_contrato_clp)
                         <= GREATEST({VALUE_ABS_TOLERANCE_CLP}, ABS(contrato.valor_compra_contrato_clp) * {REL_TOLERANCE})
                    THEN 'ok'
                    ELSE 'fail'
                END AS status
            FROM contrato
            CROSS JOIN (
                SELECT
                    SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                    SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                    SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                    SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                    SUM(diferencia_compra_clp) AS diferencia_compra_clp
                FROM {view_name}
                WHERE CAST(periodo AS VARCHAR) = ?
            ) AS resumen

            UNION ALL

            SELECT
                '{view_name}' AS view_name,
                'diferencia_compra_clp' AS metric_name,
                contrato.diferencia_compra_clp AS contrato_value,
                resumen.diferencia_compra_clp AS resumen_value,
                resumen.diferencia_compra_clp
                    - contrato.diferencia_compra_clp AS difference_value,
                GREATEST(
                    {VALUE_ABS_TOLERANCE_CLP},
                    ABS(contrato.diferencia_compra_clp) * {REL_TOLERANCE}
                ) AS tolerance_value,
                'CLP' AS unit,
                CASE
                    WHEN ABS(resumen.diferencia_compra_clp - contrato.diferencia_compra_clp)
                         <= GREATEST({VALUE_ABS_TOLERANCE_CLP}, ABS(contrato.diferencia_compra_clp) * {REL_TOLERANCE})
                    THEN 'ok'
                    ELSE 'fail'
                END AS status
            FROM contrato
            CROSS JOIN (
                SELECT
                    SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                    SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                    SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                    SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                    SUM(diferencia_compra_clp) AS diferencia_compra_clp
                FROM {view_name}
                WHERE CAST(periodo AS VARCHAR) = ?
            ) AS resumen
            """
        )

    union_sql = "\nUNION ALL\n".join(clean_sql(branch) for branch in branches)

    return clean_sql(
        f"""
        WITH contrato AS (
            SELECT
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            WHERE CAST(periodo AS VARCHAR) = ?
        )
        SELECT *
        FROM (
            {union_sql}
        ) AS unioned_cuadres
        ORDER BY
            CASE
                WHEN status = 'fail' THEN 1
                ELSE 2
            END,
            view_name,
            metric_name
        """
    )


def sql_calidad_top_grupos() -> str:
    return clean_sql(
        """
        SELECT
            periodo,
            anio,
            mes,
            nombre_corto_balance,
            grupo_balance,
            registros_contrato,
            contratos_codigo_cne,
            suministradores,
            distribuidoras,
            base_registros,
            claves_balance,
            puntos_retiro_armo,
            sistemas,
            nudos_nacionales,
            barras_cmg,
            energia_retiro_contrato_kwh,
            valor_retiro_contrato_clp,
            energia_compra_contrato_kwh,
            valor_compra_contrato_clp,
            diferencia_compra_clp
        FROM gold.vw_resultado_por_grupo_balance
        WHERE CAST(periodo AS VARCHAR) = ?
        ORDER BY
            ABS(diferencia_compra_clp) DESC,
            nombre_corto_balance
        """
    )


def sql_calidad_prorratas_por_grupo() -> str:
    return clean_sql(
        """
        SELECT
            CAST(periodo AS VARCHAR) AS periodo,
            nombre_corto_balance,
            COUNT(*) AS contratos,
            SUM(prorrata_grupo_balance) AS prorrata_suma,
            SUM(prorrata_grupo_balance) - 1.0 AS diferencia_prorrata,
            CASE
                WHEN ABS(SUM(prorrata_grupo_balance) - 1.0) <= 1e-8
                THEN 'ok'
                ELSE 'fail'
            END AS status
        FROM gold.vw_resultado_por_contrato
        WHERE CAST(periodo AS VARCHAR) = ?
        GROUP BY
            CAST(periodo AS VARCHAR),
            nombre_corto_balance
        ORDER BY
            CASE
                WHEN ABS(SUM(prorrata_grupo_balance) - 1.0) <= 1e-8
                THEN 2
                ELSE 1
            END,
            ABS(SUM(prorrata_grupo_balance) - 1.0) DESC,
            nombre_corto_balance
        """
    )


def build_report_query_specs() -> tuple[ReportQuerySpec, ...]:
    specs: list[ReportQuerySpec] = [
        ReportQuerySpec(
            name="resumen_ejecutivo",
            title="Resumen ejecutivo",
            category="summary",
            sheet_name="Resumen",
            description="Resumen económico, estado de auditoría y estado del pipeline gold.",
            sql=sql_resumen_ejecutivo(),
            parameters=("periodo", "periodo", "periodo"),
            source_objects=(
                "gold.vw_resultado_por_contrato",
                "audit.audit_resumen_gold",
                "meta.gold_pipeline_runs",
            ),
            include_in_excel=True,
            include_in_json=True,
            order=10,
        ),
        ReportQuerySpec(
            name="top_diferencias_contrato",
            title="Top diferencias por contrato",
            category="summary",
            sheet_name="TopContratos",
            description="Contratos con mayor diferencia absoluta de compra.",
            sql=sql_top_diferencias_contrato(DEFAULT_TOP_N),
            parameters=("periodo",),
            source_objects=("gold.vw_resultado_por_contrato",),
            include_in_excel=True,
            include_in_json=True,
            recommended_max_rows=DEFAULT_TOP_N,
            order=20,
        ),
        ReportQuerySpec(
            name="resultado_por_contrato",
            title="Resultado por contrato",
            category="business",
            sheet_name="Contratos",
            description="Resultado económico agregado por contrato regulado.",
            sql=sql_resultado_por_contrato(),
            parameters=("periodo",),
            source_objects=("gold.vw_resultado_por_contrato",),
            include_in_excel=True,
            recommended_max_rows=DEFAULT_EXCEL_CONTRACT_LIMIT,
            order=100,
        ),
        ReportQuerySpec(
            name="resultado_por_suministrador",
            title="Resultado por suministrador",
            category="business",
            sheet_name="Suministradores",
            description="Resultado económico agregado por suministrador.",
            sql=sql_generic_result_view("gold.vw_resultado_por_suministrador"),
            parameters=("periodo",),
            source_objects=("gold.vw_resultado_por_suministrador",),
            include_in_excel=True,
            order=110,
        ),
        ReportQuerySpec(
            name="resultado_por_distribuidora",
            title="Resultado por distribuidora",
            category="business",
            sheet_name="Distribuidoras",
            description="Resultado económico agregado por distribuidora.",
            sql=sql_generic_result_view("gold.vw_resultado_por_distribuidora"),
            parameters=("periodo",),
            source_objects=("gold.vw_resultado_por_distribuidora",),
            include_in_excel=True,
            order=120,
        ),
        ReportQuerySpec(
            name="resultado_por_grupo_balance",
            title="Resultado por grupo balance",
            category="business",
            sheet_name="GrupoBalance",
            description="Resultado económico agregado por grupo balance.",
            sql=sql_generic_result_view("gold.vw_resultado_por_grupo_balance"),
            parameters=("periodo",),
            source_objects=("gold.vw_resultado_por_grupo_balance",),
            include_in_excel=True,
            order=130,
        ),
        ReportQuerySpec(
            name="resultado_por_sistema",
            title="Resultado por sistema",
            category="business",
            sheet_name="Sistema",
            description="Resultado económico agregado por sistema de referenciación.",
            sql=sql_generic_result_view("gold.vw_resultado_por_sistema"),
            parameters=("periodo",),
            source_objects=("gold.vw_resultado_por_sistema",),
            include_in_excel=True,
            order=140,
        ),
        ReportQuerySpec(
            name="resultado_por_nudo_nacional",
            title="Resultado por nudo nacional",
            category="business",
            sheet_name="NudoNacional",
            description="Resultado económico agregado por nudo nacional.",
            sql=sql_generic_result_view("gold.vw_resultado_por_nudo_nacional"),
            parameters=("periodo",),
            source_objects=("gold.vw_resultado_por_nudo_nacional",),
            include_in_excel=True,
            order=150,
        ),
        ReportQuerySpec(
            name="resultado_por_barra_retiro",
            title="Resultado por barra retiro",
            category="business",
            sheet_name="BarraRetiro",
            description="Resultado económico agregado por barra y punto de retiro.",
            sql=sql_generic_result_view("gold.vw_resultado_por_barra_retiro"),
            parameters=("periodo",),
            source_objects=("gold.vw_resultado_por_barra_retiro",),
            include_in_excel=True,
            order=160,
        ),
        ReportQuerySpec(
            name="resultado_por_barra_compra",
            title="Resultado por barra compra",
            category="business",
            sheet_name="BarraCompra",
            description="Resultado económico agregado por barra CMg de compra.",
            sql=sql_generic_result_view("gold.vw_resultado_por_barra_compra"),
            parameters=("periodo",),
            source_objects=("gold.vw_resultado_por_barra_compra",),
            include_in_excel=True,
            order=170,
        ),
        ReportQuerySpec(
            name="cuadre_base_vs_resultado",
            title="Cuadre base vs resultado",
            category="audit",
            sheet_name="CuadreBase",
            description="Cuadre global entre gold base y resultado contractual agregado.",
            sql=sql_cuadre_base_vs_resultado(),
            parameters=("periodo", "periodo"),
            source_objects=(
                "gold.fact_base_compra_valorizada_15min",
                "gold.vw_resultado_por_contrato",
            ),
            include_in_excel=True,
            include_in_json=True,
            order=300,
        ),
        ReportQuerySpec(
            name="cuadre_vistas_resumen",
            title="Cuadre vistas resumen",
            category="audit",
            sheet_name="CuadreVistas",
            description="Cuadre entre resultado por contrato y vistas resumen gold.",
            sql=sql_cuadre_vistas_resumen(),
            parameters=("periodo",) + ("periodo",) * (7 * 5),
            source_objects=REPORT_RESULT_VIEWS,
            include_in_excel=True,
            include_in_json=True,
            order=310,
        ),
        ReportQuerySpec(
            name="auditoria_resumen",
            title="Auditoría resumen",
            category="audit",
            sheet_name="AuditResumen",
            description="Historial de resúmenes de auditoría gold para el período.",
            sql=sql_auditoria_resumen(),
            parameters=("periodo",),
            source_objects=("audit.audit_resumen_gold",),
            include_in_excel=True,
            include_in_json=True,
            order=320,
        ),
        ReportQuerySpec(
            name="auditoria_checks_ultima",
            title="Auditoría checks última",
            category="audit",
            sheet_name="AuditChecks",
            description="Checks de la última auditoría gold registrada.",
            sql=sql_auditoria_checks_ultima(),
            parameters=("periodo",),
            source_objects=("audit.audit_cuadres_gold", "audit.audit_resumen_gold"),
            include_in_excel=True,
            order=330,
        ),
        ReportQuerySpec(
            name="auditoria_alertas_ultima",
            title="Auditoría alertas última",
            category="audit",
            sheet_name="AuditAlertas",
            description="Errores y advertencias relevantes de la última auditoría gold.",
            sql=sql_auditoria_alertas_ultima(),
            parameters=("periodo",),
            source_objects=("audit.audit_cuadres_gold", "audit.audit_resumen_gold"),
            include_in_excel=True,
            include_in_json=True,
            order=340,
        ),
        ReportQuerySpec(
            name="calidad_prorratas_por_grupo",
            title="Calidad prorratas por grupo",
            category="quality",
            sheet_name="Prorratas",
            description="Control de suma de prorratas por nombre_corto_balance.",
            sql=sql_calidad_prorratas_por_grupo(),
            parameters=("periodo",),
            source_objects=("gold.vw_resultado_por_contrato",),
            include_in_excel=True,
            order=400,
        ),
        ReportQuerySpec(
            name="calidad_top_grupos",
            title="Calidad top grupos",
            category="quality",
            sheet_name="TopGrupos",
            description="Grupos balance ordenados por diferencia absoluta.",
            sql=sql_calidad_top_grupos(),
            parameters=("periodo",),
            source_objects=("gold.vw_resultado_por_grupo_balance",),
            include_in_excel=True,
            order=410,
        ),
        ReportQuerySpec(
            name="metadata_pipeline_runs",
            title="Metadata pipeline runs",
            category="metadata",
            sheet_name="MetaPipeline",
            description="Ejecuciones integrales de la capa gold.",
            sql=sql_metadata_pipeline_runs(),
            parameters=("periodo",),
            source_objects=("meta.gold_pipeline_runs",),
            include_in_excel=True,
            order=500,
        ),
        ReportQuerySpec(
            name="metadata_export_runs",
            title="Metadata export runs",
            category="metadata",
            sheet_name="MetaExports",
            description="Artefactos exportados desde la capa gold.",
            sql=sql_metadata_export_runs(),
            parameters=("periodo",),
            source_objects=("meta.gold_export_runs",),
            include_in_excel=True,
            order=510,
        ),
        ReportQuerySpec(
            name="metadata_view_runs",
            title="Metadata view runs",
            category="metadata",
            sheet_name="MetaViews",
            description="Ejecuciones de creación de vistas gold.",
            sql=sql_metadata_view_runs(),
            parameters=("periodo",),
            source_objects=("meta.gold_view_runs",),
            include_in_excel=True,
            order=520,
        ),
        ReportQuerySpec(
            name="metadata_detail_runs",
            title="Metadata detail runs",
            category="metadata",
            sheet_name="MetaDetalle",
            description="Ejecuciones de cálculo base gold.",
            sql=sql_metadata_detail_runs(),
            parameters=("periodo",),
            source_objects=("meta.gold_detail_runs",),
            include_in_excel=True,
            order=530,
        ),
        ReportQuerySpec(
            name="objetos_requeridos",
            title="Objetos requeridos",
            category="technical",
            sheet_name="ObjetosReq",
            description="Estado de existencia de objetos requeridos para reportes.",
            sql=sql_required_objects_status(),
            parameters=(),
            source_objects=(),
            include_in_excel=True,
            include_in_json=True,
            order=900,
        ),
        ReportQuerySpec(
            name="inventario_objetos",
            title="Inventario objetos",
            category="technical",
            sheet_name="ObjetosDB",
            description="Inventario de objetos DuckDB en esquemas silver, gold, audit y meta.",
            sql=sql_objects_inventory(),
            parameters=(),
            source_objects=(),
            include_in_excel=True,
            order=910,
        ),
        ReportQuerySpec(
            name="inventario_columnas",
            title="Inventario columnas",
            category="technical",
            sheet_name="ColumnasDB",
            description="Inventario de columnas de objetos clave.",
            sql=sql_columns_inventory(),
            parameters=(),
            source_objects=(),
            include_in_excel=False,
            include_in_json=False,
            order=920,
        ),
    ]

    return tuple(sorted(specs, key=lambda item: item.order))


REPORT_QUERY_SPECS = build_report_query_specs()


def get_report_query_specs(
    *,
    include_excel_only: bool = False,
    include_json_only: bool = False,
    category: str | None = None,
) -> tuple[ReportQuerySpec, ...]:
    specs = REPORT_QUERY_SPECS

    if include_excel_only:
        specs = tuple(spec for spec in specs if spec.include_in_excel)

    if include_json_only:
        specs = tuple(spec for spec in specs if spec.include_in_json)

    if category is not None:
        specs = tuple(spec for spec in specs if spec.category == category)

    return specs


def get_report_query_spec(name: str) -> ReportQuerySpec:
    for spec in REPORT_QUERY_SPECS:
        if spec.name == name:
            return spec

    available = ", ".join(spec.name for spec in REPORT_QUERY_SPECS)

    raise KeyError(
        f"No existe una query de reporte con nombre {name!r}. "
        f"Queries disponibles: {available}."
    )


def get_excel_query_specs() -> tuple[ReportQuerySpec, ...]:
    return get_report_query_specs(include_excel_only=True)


def get_json_query_specs() -> tuple[ReportQuerySpec, ...]:
    return get_report_query_specs(include_json_only=True)


def get_audit_query_specs() -> tuple[ReportQuerySpec, ...]:
    return get_report_query_specs(category="audit")


def get_business_query_specs() -> tuple[ReportQuerySpec, ...]:
    return get_report_query_specs(category="business")


def get_metadata_query_specs() -> tuple[ReportQuerySpec, ...]:
    return get_report_query_specs(category="metadata")


def forbidden_report_objects() -> tuple[str, ...]:
    return FORBIDDEN_REPORT_OBJECTS


def required_report_objects() -> tuple[str, ...]:
    return GOLD_DATABASE_REQUIRED_OBJECTS


def result_report_views() -> tuple[str, ...]:
    return REPORT_RESULT_VIEWS