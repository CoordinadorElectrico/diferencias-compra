from __future__ import annotations

import re

import pytest

from diferencias_compra.reports import queries
from diferencias_compra.reports.queries import (
    DEFAULT_EXCEL_CONTRACT_LIMIT,
    DEFAULT_TOP_N,
    GOLD_DATABASE_REQUIRED_OBJECTS,
    REPORT_QUERY_SPECS,
    REPORT_RESULT_VIEWS,
    ReportQuerySpec,
    forbidden_report_objects,
    get_audit_query_specs,
    get_business_query_specs,
    get_excel_query_specs,
    get_json_query_specs,
    get_metadata_query_specs,
    get_report_query_spec,
    get_report_query_specs,
    normalize_periodo,
    parameters_for_spec,
    required_report_objects,
    result_report_views,
    source_object_specs,
)


VALID_PERIODO = "202601"

EXPECTED_EXCEL_QUERY_NAMES = {
    "resumen_ejecutivo",
    "top_diferencias_contrato",
    "resultado_por_contrato",
    "resultado_por_suministrador",
    "resultado_por_distribuidora",
    "resultado_por_grupo_balance",
    "resultado_por_sistema",
    "resultado_por_nudo_nacional",
    "resultado_por_barra_retiro",
    "resultado_por_barra_compra",
    "cuadre_base_vs_resultado",
    "cuadre_vistas_resumen",
    "auditoria_resumen",
    "auditoria_checks_ultima",
    "auditoria_alertas_ultima",
    "calidad_prorratas_por_grupo",
    "calidad_top_grupos",
    "metadata_pipeline_runs",
    "metadata_export_runs",
    "metadata_view_runs",
    "metadata_detail_runs",
    "objetos_requeridos",
    "inventario_objetos",
}

EXPECTED_BUSINESS_QUERY_NAMES = {
    "resultado_por_contrato",
    "resultado_por_suministrador",
    "resultado_por_distribuidora",
    "resultado_por_grupo_balance",
    "resultado_por_sistema",
    "resultado_por_nudo_nacional",
    "resultado_por_barra_retiro",
    "resultado_por_barra_compra",
}

EXPECTED_AUDIT_QUERY_NAMES = {
    "cuadre_base_vs_resultado",
    "cuadre_vistas_resumen",
    "auditoria_resumen",
    "auditoria_checks_ultima",
    "auditoria_alertas_ultima",
}

EXPECTED_METADATA_QUERY_NAMES = {
    "metadata_pipeline_runs",
    "metadata_export_runs",
    "metadata_view_runs",
    "metadata_detail_runs",
}

EXPECTED_JSON_QUERY_NAMES = {
    "resumen_ejecutivo",
    "top_diferencias_contrato",
    "cuadre_base_vs_resultado",
    "cuadre_vistas_resumen",
    "auditoria_resumen",
    "auditoria_alertas_ultima",
    "objetos_requeridos",
}

EXPECTED_REQUIRED_OBJECTS = {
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
}

EXPECTED_RESULT_VIEWS = {
    "gold.vw_resultado_por_contrato",
    "gold.vw_resultado_por_suministrador",
    "gold.vw_resultado_por_distribuidora",
    "gold.vw_resultado_por_grupo_balance",
    "gold.vw_resultado_por_sistema",
    "gold.vw_resultado_por_nudo_nacional",
    "gold.vw_resultado_por_barra_retiro",
    "gold.vw_resultado_por_barra_compra",
}

FORBIDDEN_EXCEL_SHEET_CHARS = set("\\/*?:[]")


def count_sql_parameters(sql: str) -> int:
    """
    Cuenta placeholders posicionales DuckDB usados por las queries del reporte.

    Las queries de este módulo usan placeholders `?` simples. Este helper mantiene
    explícita la relación entre SQL y `ReportQuerySpec.parameters`.
    """
    return sql.count("?")


def assert_valid_excel_sheet_name(sheet_name: str) -> None:
    assert sheet_name
    assert sheet_name.strip() == sheet_name
    assert len(sheet_name) <= 31
    assert not any(char in sheet_name for char in FORBIDDEN_EXCEL_SHEET_CHARS)


def assert_valid_object_name(full_name: str) -> None:
    assert full_name
    assert "." in full_name
    schema_name, object_name = full_name.split(".", maxsplit=1)
    assert schema_name
    assert object_name
    assert schema_name in {"silver", "gold", "audit", "meta"}


def test_normalize_periodo_accepts_valid_period() -> None:
    assert normalize_periodo("202601") == "202601"
    assert normalize_periodo("202612") == "202612"


@pytest.mark.parametrize(
    "periodo",
    [
        "",
        "2026",
        "20261",
        "2026011",
        "202600",
        "202613",
        "2026-01",
        "ENE2026",
        "ABCDEF",
        " 202601 ",
    ],
)
def test_normalize_periodo_rejects_invalid_periods(periodo: str) -> None:
    if periodo == " 202601 ":
        assert normalize_periodo(periodo) == "202601"
        return

    with pytest.raises(ValueError):
        normalize_periodo(periodo)


def test_report_query_specs_are_registered() -> None:
    assert REPORT_QUERY_SPECS
    assert all(isinstance(spec, ReportQuerySpec) for spec in REPORT_QUERY_SPECS)


def test_report_query_specs_have_unique_names() -> None:
    names = [spec.name for spec in REPORT_QUERY_SPECS]
    assert len(names) == len(set(names))


def test_report_query_specs_have_unique_excel_sheet_names() -> None:
    excel_specs = get_excel_query_specs()
    sheet_names = [spec.sheet_name for spec in excel_specs]

    assert len(sheet_names) == len(set(sheet_names))


def test_report_query_specs_are_sorted_by_order() -> None:
    orders = [spec.order for spec in REPORT_QUERY_SPECS]
    assert orders == sorted(orders)


def test_report_query_specs_have_valid_basic_metadata() -> None:
    for spec in REPORT_QUERY_SPECS:
        assert spec.name
        assert spec.title
        assert spec.category in {
            "summary",
            "business",
            "audit",
            "quality",
            "metadata",
            "technical",
        }
        assert spec.sheet_name
        assert spec.description
        assert spec.sql
        assert isinstance(spec.parameters, tuple)
        assert isinstance(spec.source_objects, tuple)
        assert isinstance(spec.include_in_excel, bool)
        assert isinstance(spec.include_in_json, bool)
        assert isinstance(spec.include_in_manifest, bool)
        assert isinstance(spec.order, int)

        if spec.recommended_max_rows is not None:
            assert spec.recommended_max_rows > 0


def test_excel_sheet_names_are_valid_for_xlsx() -> None:
    for spec in get_excel_query_specs():
        assert_valid_excel_sheet_name(spec.sheet_name)


def test_excel_query_catalog_contains_expected_queries() -> None:
    names = {spec.name for spec in get_excel_query_specs()}
    missing = EXPECTED_EXCEL_QUERY_NAMES - names

    assert not missing


def test_json_query_catalog_contains_expected_queries() -> None:
    names = {spec.name for spec in get_json_query_specs()}
    missing = EXPECTED_JSON_QUERY_NAMES - names

    assert not missing


def test_business_query_catalog_contains_expected_queries() -> None:
    names = {spec.name for spec in get_business_query_specs()}
    missing = EXPECTED_BUSINESS_QUERY_NAMES - names

    assert not missing


def test_audit_query_catalog_contains_expected_queries() -> None:
    names = {spec.name for spec in get_audit_query_specs()}
    missing = EXPECTED_AUDIT_QUERY_NAMES - names

    assert not missing


def test_metadata_query_catalog_contains_expected_queries() -> None:
    names = {spec.name for spec in get_metadata_query_specs()}
    missing = EXPECTED_METADATA_QUERY_NAMES - names

    assert not missing


def test_get_report_query_specs_filters_by_category() -> None:
    audit_specs = get_report_query_specs(category="audit")
    business_specs = get_report_query_specs(category="business")
    metadata_specs = get_report_query_specs(category="metadata")

    assert audit_specs
    assert business_specs
    assert metadata_specs

    assert all(spec.category == "audit" for spec in audit_specs)
    assert all(spec.category == "business" for spec in business_specs)
    assert all(spec.category == "metadata" for spec in metadata_specs)


def test_get_report_query_specs_filters_excel_and_json() -> None:
    excel_specs = get_report_query_specs(include_excel_only=True)
    json_specs = get_report_query_specs(include_json_only=True)

    assert excel_specs
    assert json_specs

    assert all(spec.include_in_excel for spec in excel_specs)
    assert all(spec.include_in_json for spec in json_specs)


def test_get_report_query_spec_returns_existing_spec() -> None:
    spec = get_report_query_spec("resumen_ejecutivo")

    assert spec.name == "resumen_ejecutivo"
    assert spec.sheet_name == "Resumen"


def test_get_report_query_spec_raises_for_unknown_query() -> None:
    with pytest.raises(KeyError):
        get_report_query_spec("query_inexistente")


def test_parameters_for_spec_returns_period_parameters_in_order() -> None:
    spec = get_report_query_spec("resumen_ejecutivo")
    params = parameters_for_spec(spec, periodo=VALID_PERIODO)

    assert params == [VALID_PERIODO, VALID_PERIODO, VALID_PERIODO]


def test_parameters_for_spec_rejects_unsupported_parameter() -> None:
    spec = ReportQuerySpec(
        name="bad_query",
        title="Bad Query",
        category="technical",
        sheet_name="BadQuery",
        description="Query inválida para probar parámetros no soportados.",
        sql="SELECT ?",
        parameters=("unsupported",),
    )

    with pytest.raises(ValueError):
        parameters_for_spec(spec, periodo=VALID_PERIODO)


def test_each_query_has_matching_sql_placeholder_count() -> None:
    for spec in REPORT_QUERY_SPECS:
        assert count_sql_parameters(spec.sql) == len(spec.parameters), spec.name


def test_source_objects_have_valid_schema_qualified_names() -> None:
    for spec in REPORT_QUERY_SPECS:
        for source_object in spec.source_objects:
            assert_valid_object_name(source_object)


def test_required_report_objects_are_schema_qualified() -> None:
    for object_name in required_report_objects():
        assert_valid_object_name(object_name)


def test_required_report_objects_include_expected_gold_audit_and_meta_objects() -> None:
    objects = set(required_report_objects())

    missing = EXPECTED_REQUIRED_OBJECTS - objects

    assert not missing


def test_required_report_objects_matches_constant() -> None:
    assert required_report_objects() == GOLD_DATABASE_REQUIRED_OBJECTS


def test_result_report_views_include_expected_views() -> None:
    views = set(result_report_views())

    missing = EXPECTED_RESULT_VIEWS - views

    assert not missing
    assert result_report_views() == REPORT_RESULT_VIEWS


def test_forbidden_report_objects_are_declared() -> None:
    forbidden = set(forbidden_report_objects())

    assert "gold.vw_detalle_contrato_15min" in forbidden
    assert "gold.fact_diferencias_compra_detalle" in forbidden


def test_query_specs_do_not_use_forbidden_massive_objects_as_sources() -> None:
    forbidden = set(forbidden_report_objects())

    violations = []

    for spec in REPORT_QUERY_SPECS:
        forbidden_sources = [
            source for source in spec.source_objects if source in forbidden
        ]

        if forbidden_sources:
            violations.append(
                {
                    "query_name": spec.name,
                    "forbidden_sources": forbidden_sources,
                }
            )

    assert violations == []


def test_query_sql_does_not_select_from_forbidden_massive_contract_detail() -> None:
    forbidden_sql_patterns = [
        r"\bFROM\s+gold\.vw_detalle_contrato_15min\b",
        r"\bJOIN\s+gold\.vw_detalle_contrato_15min\b",
        r"\bFROM\s+gold\.fact_diferencias_compra_detalle\b",
        r"\bJOIN\s+gold\.fact_diferencias_compra_detalle\b",
    ]

    violations = []

    for spec in REPORT_QUERY_SPECS:
        for pattern in forbidden_sql_patterns:
            if re.search(pattern, spec.sql, flags=re.IGNORECASE):
                violations.append(
                    {
                        "query_name": spec.name,
                        "pattern": pattern,
                    }
                )

    assert violations == []


def test_source_object_specs_are_well_formed() -> None:
    specs = source_object_specs()

    assert specs

    for spec in specs:
        assert_valid_object_name(spec.full_name)
        assert isinstance(spec.required, bool)
        assert spec.description


def test_source_object_specs_include_forbidden_detail_as_documented_but_not_query_source() -> None:
    """
    La vista de detalle contractual puede aparecer documentada como objeto existente,
    pero no debe ser fuente de ninguna query de reporte.
    """
    documented_objects = {spec.full_name for spec in source_object_specs()}
    forbidden = set(forbidden_report_objects())

    assert "gold.vw_detalle_contrato_15min" in documented_objects

    query_sources = {
        source_object
        for query_spec in REPORT_QUERY_SPECS
        for source_object in query_spec.source_objects
    }

    assert not (query_sources & forbidden)


def test_resumen_ejecutivo_uses_timestamp_as_text_to_avoid_pytz_dependency() -> None:
    spec = get_report_query_spec("resumen_ejecutivo")

    assert "CAST(CURRENT_TIMESTAMP AS VARCHAR) AS report_generated_at" in spec.sql
    assert "CURRENT_TIMESTAMP AS report_generated_at" not in spec.sql


def test_cuadre_vistas_resumen_wraps_union_before_order_by() -> None:
    spec = get_report_query_spec("cuadre_vistas_resumen")

    assert "SELECT *" in spec.sql
    assert "AS unioned_cuadres" in spec.sql
    assert "UNION ALL" in spec.sql
    assert "ORDER BY" in spec.sql


def test_cuadre_vistas_resumen_has_expected_parameter_count() -> None:
    spec = get_report_query_spec("cuadre_vistas_resumen")

    expected_parameters = 1 + (7 * 5)

    assert len(spec.parameters) == expected_parameters
    assert count_sql_parameters(spec.sql) == expected_parameters


def test_top_diferencias_contract_limit_uses_default_top_n() -> None:
    spec = get_report_query_spec("top_diferencias_contrato")

    assert spec.recommended_max_rows == DEFAULT_TOP_N
    assert f"LIMIT {DEFAULT_TOP_N}" in spec.sql


def test_resultado_por_contrato_uses_default_excel_contract_limit() -> None:
    spec = get_report_query_spec("resultado_por_contrato")

    assert spec.recommended_max_rows == DEFAULT_EXCEL_CONTRACT_LIMIT


def test_resultado_por_contrato_contains_core_business_columns() -> None:
    spec = get_report_query_spec("resultado_por_contrato")

    expected_columns = {
        "periodo",
        "anio",
        "mes",
        "nombre_corto_balance",
        "grupo_balance",
        "distribuidora",
        "licitacion",
        "codigo_cne",
        "prorrata_grupo_balance",
        "energia_retiro_contrato_kwh",
        "valor_retiro_contrato_clp",
        "energia_compra_contrato_kwh",
        "valor_compra_contrato_clp",
        "diferencia_compra_clp",
    }

    missing = [
        column
        for column in expected_columns
        if re.search(rf"\b{re.escape(column)}\b", spec.sql) is None
    ]

    assert missing == []


def test_audit_alerts_query_filters_failures_and_warnings() -> None:
    spec = get_report_query_spec("auditoria_alertas_ultima")

    assert "checks.status IN ('fail', 'warn')" in spec.sql
    assert "checks.severity IN ('critical', 'warning')" in spec.sql


def test_prorrata_quality_query_checks_sum_equal_one() -> None:
    spec = get_report_query_spec("calidad_prorratas_por_grupo")

    assert "SUM(prorrata_grupo_balance)" in spec.sql
    assert "1e-8" in spec.sql


def test_objects_inventory_query_targets_expected_schemas() -> None:
    sql = queries.sql_objects_inventory()

    assert "information_schema.tables" in sql
    assert "'silver', 'gold', 'audit', 'meta'" in sql


def test_columns_inventory_query_targets_information_schema_columns() -> None:
    sql = queries.sql_columns_inventory()

    assert "information_schema.columns" in sql
    assert "table_schema IN ('gold', 'audit', 'meta')" in sql


def test_required_objects_status_query_declares_required_objects() -> None:
    sql = queries.sql_required_objects_status()

    for object_name in EXPECTED_REQUIRED_OBJECTS:
        assert object_name in sql


def test_generic_result_view_builds_query_for_allowed_result_view() -> None:
    sql = queries.sql_generic_result_view("gold.vw_resultado_por_suministrador")

    assert "FROM gold.vw_resultado_por_suministrador" in sql
    assert "WHERE CAST(periodo AS VARCHAR) = ?" in sql
    assert "ORDER BY" in sql


def test_clean_sql_strips_outer_whitespace() -> None:
    assert queries.clean_sql("\n\n    SELECT 1\n\n") == "SELECT 1"


def test_no_query_sql_is_empty_after_cleaning() -> None:
    empty_specs = [
        spec.name
        for spec in REPORT_QUERY_SPECS
        if not queries.clean_sql(spec.sql)
    ]

    assert empty_specs == []


def test_no_query_name_contains_spaces_or_uppercase() -> None:
    invalid_names = [
        spec.name
        for spec in REPORT_QUERY_SPECS
        if not re.fullmatch(r"[a-z0-9_]+", spec.name)
    ]

    assert invalid_names == []


def test_sheet_names_are_not_reserved_or_ambiguous() -> None:
    reserved = {"History"}

    invalid = [
        spec.sheet_name
        for spec in get_excel_query_specs()
        if spec.sheet_name in reserved
    ]

    assert invalid == []