from __future__ import annotations

from pathlib import Path
from typing import Optional

import click
import typer
from rich.console import Console
from rich.table import Table

from diferencias_compra.audit.checks_inputs import inspect_inputs, render_report
from diferencias_compra.bronze.balance import (
    build_bronze_balance_valorizado,
    render_bronze_balance_report,
)
from diferencias_compra.bronze.builder import (
    build_bronze_periodo,
    render_bronze_periodo_report,
)
from diferencias_compra.bronze.cmg import (
    build_bronze_cmg,
    render_bronze_cmg_report,
)
from diferencias_compra.bronze.contract_mappings import (
    build_bronze_contract_mappings,
    render_bronze_contract_mappings_report,
)
from diferencias_compra.bronze.contratos import (
    build_bronze_contratos_regulados,
    render_bronze_contratos_report,
)
from diferencias_compra.bronze.factores_perdida import (
    build_bronze_factores_perdida,
    render_bronze_factores_perdida_report,
)
from diferencias_compra.bronze.factores_referenciacion import (
    build_bronze_factores_referenciacion,
    render_bronze_fr_report,
)
from diferencias_compra.bronze.mappings import (
    build_bronze_mappings,
    render_bronze_mappings_report,
)
from diferencias_compra.execution.dispatcher import (
    PipelineDispatchError,
    build_period,
    render_period_build_report,
)
from diferencias_compra.execution.historical import HistoricalPipelineError
from diferencias_compra.execution.models import RegimeError
from diferencias_compra.execution.resolver import resolve_regime
from diferencias_compra.gold.auditoria import (
    build_gold_auditoria,
    render_gold_auditoria_report,
)
from diferencias_compra.gold.builder import (
    build_gold_layer,
    render_gold_layer_report,
)
from diferencias_compra.gold.database import (
    build_gold_database,
    render_gold_database_report,
)
from diferencias_compra.gold.detalle_calculo import (
    build_gold_detalle_calculo,
    render_gold_detalle_calculo_report,
)
from diferencias_compra.gold.exports import (
    build_gold_exports,
    render_gold_exports_report,
)
from diferencias_compra.gold.views import (
    build_gold_views,
    render_gold_views_report,
)
from diferencias_compra.historical.cli import historical_app
from diferencias_compra.reporting.cli import app as reporting_app
from diferencias_compra.reports.builder import (
    build_reports_layer,
    render_reports_layer_report,
)
from diferencias_compra.review.package import (
    build_review_package,
    render_package_report,
)
from diferencias_compra.silver.balance_mapeado import (
    build_silver_balance_mapeado,
    render_silver_balance_mapeado_report,
)
from diferencias_compra.silver.base_compra import (
    build_silver_base_compra,
    render_silver_base_compra_report,
)
from diferencias_compra.silver.builder import (
    build_silver_periodo,
    render_silver_periodo_report,
)
from diferencias_compra.silver.cobertura_contratos_balance import (
    build_silver_cobertura_contratos_balance,
    render_silver_cobertura_contratos_balance_report,
)
from diferencias_compra.silver.contratos import (
    build_silver_contratos,
    render_silver_contratos_report,
)

app = typer.Typer(
    name="difcompra",
    help="CLI para la automatización del cálculo de Diferencias por Compra.",
    no_args_is_help=True,
)

app.add_typer(historical_app, name="historico")
app.add_typer(reporting_app, name="reportes")


@app.callback()
def main() -> None:
    """
    Automatización trazable y auditable del cálculo mensual de Diferencias por Compra.
    """
    return None


def _raise_if_report_failed(report: dict) -> None:
    """
    Finaliza la ejecución CLI con código 1 cuando un reporte de etapa declara error.

    Se usa en etapas nuevas para evitar repetir lógica de control y para soportar
    reportes que declaran falla mediante `summary.status` o mediante conteo de
    errores críticos.
    """
    summary = report.get("summary", {})
    status = summary.get("status")
    critical_errors = int(summary.get("critical_errors", 0) or 0)

    if status == "fail" or critical_errors > 0:
        raise typer.Exit(code=1)


@app.command("resolver-regimen")
def resolver_regimen(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202505.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
) -> None:
    """Resuelve el régimen operacional aplicable sin ejecutar ningún cálculo."""
    try:
        resolved = resolve_regime(periodo=periodo, root=root)
    except RegimeError as exc:
        raise typer.BadParameter(str(exc), param_hint="--periodo") from exc

    definition = resolved.definition
    console = Console()
    table = Table(title="Régimen operacional", show_header=False)
    table.add_column("Campo", style="bold")
    table.add_column("Valor")
    table.add_row("Período", resolved.periodo)
    table.add_row("Régimen", resolved.regime_id)
    table.add_row("Fuente", resolved.source_family.value)
    table.add_row("Resolución", f"{resolved.resolution_minutes} min")
    table.add_row("Estado", resolved.status.value)
    table.add_row("Ejecutable", "sí" if resolved.executable else "no")
    table.add_row("Desde", definition.valid_from or "sin límite inferior")
    table.add_row("Hasta", definition.valid_to or "sin límite superior")
    console.print(table)

    if not resolved.executable:
        console.print(
            "[yellow]El régimen está registrado para descubrimiento y todavía no está "
            "habilitado para cálculo.[/yellow]"
        )


@app.command("construir-periodo")
def construir_periodo(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202505.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe salidas existentes de todas las etapas del período.",
    ),
    hash_archivos: bool = typer.Option(
        False,
        "--hash-archivos",
        help=(
            "Calcula SHA-256 de inputs pesados cuando la etapa lo soporte. "
            "Puede aumentar significativamente el tiempo de ejecución."
        ),
    ),
    continuar_si_falla: bool = typer.Option(
        False,
        "--continuar-si-falla",
        help=(
            "Continúa con capas posteriores aunque una capa anterior falle. "
            "Por defecto se detiene ante el primer fallo."
        ),
    ),
    normalized_dir: Optional[Path] = typer.Option(
        None,
        "--normalized-dir",
        help="Carpeta normalizada para un régimen histórico.",
    ),
    factor_perdida: Optional[Path] = typer.Option(
        None,
        "--factor-perdida",
        help="Factor de pérdida mensual para un régimen histórico.",
    ),
    official_result: Optional[Path] = typer.Option(
        None,
        "--official-result",
        help="Resultado histórico usado sólo como diagnóstico.",
    ),
    workspace_root: Optional[Path] = typer.Option(
        None,
        "--workspace-root",
        help="Workspace aislado para un régimen histórico.",
    ),
    threads: int = typer.Option(2, "--threads", min=1, max=8),
) -> None:
    """Construye integralmente un período mediante su régimen ejecutable."""
    try:
        kwargs = {
            "periodo": periodo,
            "root": root,
            "overwrite": overwrite,
            "compute_hash": hash_archivos,
            "fail_fast": not continuar_si_falla,
            "verbose": True,
        }
        if normalized_dir is not None:
            kwargs["normalized_dir"] = normalized_dir
        if factor_perdida is not None:
            kwargs["factor_loss_path"] = factor_perdida
        if official_result is not None:
            kwargs["official_result_path"] = official_result
        if workspace_root is not None:
            kwargs["workspace_root"] = workspace_root
        if threads != 2:
            kwargs["threads"] = threads
        report = build_period(**kwargs)
    except RegimeError as exc:
        raise typer.BadParameter(str(exc), param_hint="--periodo") from exc
    except (PipelineDispatchError, HistoricalPipelineError) as exc:
        raise click.ClickException(str(exc)) from exc

    render_period_build_report(report)

    if report["summary"]["status"] == "fail":
        raise typer.Exit(code=1)


@app.command("inspeccionar-entradas")
def inspeccionar_entradas(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    hash_archivos: bool = typer.Option(
        False,
        "--hash-archivos",
        help="Calcula SHA-256 de los archivos de entrada. Puede tardar en CSV de varios GB.",
    ),
) -> None:
    """
    Inspecciona existencia, estructura y consistencia básica de entradas del período mensual.
    """
    report = inspect_inputs(
        periodo=periodo,
        root=root,
        compute_hash=hash_archivos,
    )
    render_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-bronze-contract-mappings")
def construir_bronze_contract_mappings(
    anio: int = typer.Option(
        ...,
        "--anio",
        "-a",
        help="Año de los diccionarios anuales de contratos. Ejemplo: 2026.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe los Parquet bronze de diccionarios de contratos si ya existen.",
    ),
    hash_archivos: bool = typer.Option(
        False,
        "--hash-archivos",
        help=(
            "Calcula SHA-256 de los CSV fuente de diccionarios. "
            "Para estos archivos livianos puede usarse en corridas oficiales."
        ),
    ),
) -> None:
    """
    Construye la capa bronze anual de diccionarios maestros de contratos.

    Incluye:
    - suministrador actual informado a suministrador estandarizado;
    - distribuidora de contrato a grupo balance base;
    - excepciones por distribuidora y licitación para grupo balance override.

    Esta etapa solo valida y persiste los diccionarios en Parquet.
    La aplicación de estos diccionarios sobre contratos corresponde a silver.
    """
    report = build_bronze_contract_mappings(
        anio=anio,
        root=root,
        overwrite=overwrite,
        compute_hash=hash_archivos,
    )
    render_bronze_contract_mappings_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-bronze-fr")
def construir_bronze_fr(
    semestre: str = typer.Option(
        ...,
        "--semestre",
        "-s",
        help="Semestre en formato YYYYSN. Ejemplo: 2026S1.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe el Parquet bronze si ya existe.",
    ),
) -> None:
    """
    Construye la capa bronze semestral de Factores de Referenciación.
    """
    report = build_bronze_factores_referenciacion(
        semestre=semestre,
        root=root,
        overwrite=overwrite,
    )
    render_bronze_fr_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-bronze-mappings")
def construir_bronze_mappings(
    semestre: str = typer.Option(
        ...,
        "--semestre",
        "-s",
        help="Semestre en formato YYYYSN. Ejemplo: 2026S1.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe los Parquet bronze de mappings si ya existen.",
    ),
) -> None:
    """
    Construye la capa bronze semestral de mappings operativos.
    """
    report = build_bronze_mappings(
        semestre=semestre,
        root=root,
        overwrite=overwrite,
    )
    render_bronze_mappings_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-bronze-contratos")
def construir_bronze_contratos(
    anio: int = typer.Option(
        ...,
        "--anio",
        "-a",
        help="Año del archivo anual de contratos regulados. Ejemplo: 2026.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe el Parquet bronze si ya existe.",
    ),
) -> None:
    """
    Construye la capa bronze anual de contratos regulados.
    """
    report = build_bronze_contratos_regulados(
        anio=anio,
        root=root,
        overwrite=overwrite,
    )
    render_bronze_contratos_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-bronze-fp")
def construir_bronze_fp(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe el Parquet bronze si ya existe.",
    ),
) -> None:
    """
    Construye la capa bronze mensual de factores de pérdida de energía.
    """
    report = build_bronze_factores_perdida(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    render_bronze_factores_perdida_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-bronze-cmg")
def construir_bronze_cmg(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe el Parquet bronze si ya existe.",
    ),
) -> None:
    """
    Construye la capa bronze mensual de costos marginales quinceminutales.
    """
    report = build_bronze_cmg(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    render_bronze_cmg_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-bronze-balance")
def construir_bronze_balance(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe el Parquet bronze si ya existe.",
    ),
    hash_archivos: bool = typer.Option(
        False,
        "--hash-archivos",
        help=(
            "Calcula SHA-256 de los CSV fuente. "
            "No se recomienda por defecto porque cada archivo puede pesar varios GB."
        ),
    ),
) -> None:
    """
    Construye la capa bronze mensual del balance valorizado regulado.
    """
    report = build_bronze_balance_valorizado(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        compute_hash=hash_archivos,
    )
    render_bronze_balance_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-bronze-periodo")
def construir_bronze_periodo(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe los Parquet bronze existentes.",
    ),
    hash_archivos: bool = typer.Option(
        False,
        "--hash-archivos",
        help=(
            "Calcula SHA-256 de archivos fuente pesados cuando el builder lo soporte. "
            "No se recomienda por defecto para archivos de varios GB."
        ),
    ),
    continuar_si_falla: bool = typer.Option(
        False,
        "--continuar-si-falla",
        help=(
            "Continúa ejecutando los siguientes pasos aunque un paso anterior falle. "
            "Por defecto se detiene ante el primer error crítico."
        ),
    ),
) -> None:
    """
    Ejecuta el orquestador completo de la capa bronze para un período mensual.

    Orden de ejecución esperado:
    1. diccionarios anuales de contratos;
    2. contratos regulados anuales;
    3. factores de referenciación semestrales;
    4. mappings semestrales;
    5. factores de pérdida mensuales;
    6. costos marginales mensuales;
    7. balance valorizado regulado mensual.
    """
    report = build_bronze_periodo(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        compute_hash=hash_archivos,
        fail_fast=not continuar_si_falla,
    )
    render_bronze_periodo_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-silver-contratos")
def construir_silver_contratos(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe el Parquet silver de contratos si ya existe.",
    ),
) -> None:
    """
    Construye la capa silver mensual de contratos regulados.

    Esta etapa:
    - selecciona la energía mensual del período;
    - conserva solo contratos con energía mensual positiva;
    - homologa el suministrador actual informado;
    - asigna grupo balance base por distribuidora;
    - aplica override por distribuidora y licitación cuando corresponde;
    - construye grupo_balance y nombre_corto_balance;
    - calcula la prorrata contractual por grupo_balance.

    Esta etapa no calcula Diferencias por Compra finales.
    """
    report = build_silver_contratos(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    render_silver_contratos_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-silver-balance")
def construir_silver_balance(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe el Parquet silver de balance mapeado si ya existe.",
    ),
) -> None:
    """
    Construye la capa silver mensual del balance valorizado regulado mapeado.

    Esta etapa:
    - toma el balance valorizado regulado de bronze;
    - cruza barra/tensión de retiro con punto_retiro_armo;
    - normaliza el signo de energía y valorización de retiro;
    - conserva trazabilidad de balance y mapping.

    Esta etapa no aplica FR, FP, CMg de compra ni contratos.
    """
    report = build_silver_balance_mapeado(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    render_silver_balance_mapeado_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-silver-base-compra")
def construir_silver_base_compra(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe el Parquet silver de base de compra si ya existe.",
    ),
) -> None:
    """
    Construye la base silver mensual de compra por grupo balance.

    Esta etapa:
    - toma el balance regulado mapeado;
    - aplica factores de referenciación;
    - aplica factores de pérdida;
    - mapea nudo nacional a barra CMg;
    - incorpora CMg de compra;
    - construye energia_compra_nudo_kwh.

    Esta etapa no aplica prorrata contractual ni calcula Diferencias por Compra finales.
    """
    report = build_silver_base_compra(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    render_silver_base_compra_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-silver-cobertura")
def construir_silver_cobertura(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe el Parquet silver de cobertura si ya existe.",
    ),
) -> None:
    """
    Construye el control silver de cobertura entre contratos y base de compra.

    Esta etapa:
    - compara contratos_regulados_prorrata_mensual contra base_compra_grupo_15min;
    - verifica cobertura por nombre_corto_balance;
    - detecta grupos con contratos sin balance;
    - detecta grupos con balance sin contratos;
    - valida suma de prorratas contractuales por grupo.

    Esta etapa no calcula Diferencias por Compra finales.
    """
    report = build_silver_cobertura_contratos_balance(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    render_silver_cobertura_contratos_balance_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


@app.command("construir-silver-periodo")
def construir_silver_periodo(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe las salidas silver existentes.",
    ),
    continuar_si_falla: bool = typer.Option(
        False,
        "--continuar-si-falla",
        help=(
            "Continúa ejecutando los siguientes pasos aunque un paso anterior falle. "
            "Por defecto se detiene ante el primer error crítico."
        ),
    ),
) -> None:
    """
    Ejecuta el orquestador completo de la capa silver para un período mensual.

    Orden de ejecución:
    1. contratos regulados prorrateados;
    2. balance regulado mapeado;
    3. base de compra por grupo balance;
    4. cobertura contratos-balance.

    Esta etapa deja silver lista para iniciar gold.
    """
    report = build_silver_periodo(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        fail_fast=not continuar_si_falla,
    )
    render_silver_periodo_report(report)

    if (
        report["summary"]["critical_errors"] > 0
        or report["summary"]["failed_steps"] > 0
        or report["summary"]["missing_outputs"] > 0
    ):
        raise typer.Exit(code=1)


@app.command("construir-gold-database")
def construir_gold_database(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe la base DuckDB mensual gold si corresponde.",
    ),
) -> None:
    """
    Crea la base DuckDB mensual de gold y registra vistas silver, metadata y checks base.

    Esta etapa crea la estructura analítica del mes:

    - warehouse/monthly/{anio}/{periodo}/diferencias_compra_{periodo}.duckdb;
    - esquemas silver, gold, audit y meta;
    - vistas silver sobre Parquet;
    - metadata de archivos de entrada;
    - validaciones iniciales de disponibilidad y consistencia.

    Esta etapa no calcula resultados finales.
    """
    report = build_gold_database(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    render_gold_database_report(report)
    _raise_if_report_failed(report)


@app.command("construir-gold-detalle")
def construir_gold_detalle(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe la tabla gold base valorizada y la vista contractual si ya existen.",
    ),
) -> None:
    """
    Construye la base gold valorizada y la vista contractual no materializada.

    Esta etapa:

    - materializa gold.fact_base_compra_valorizada_15min;
    - calcula valor_compra_nudo_clp;
    - crea gold.vw_detalle_contrato_15min como vista, no como tabla;
    - estima la expansión contractual 15-minuto;
    - evita materializar por defecto cientos de millones de filas.

    Esta etapa es la base del cálculo económico final.
    """
    report = build_gold_detalle_calculo(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        verbose=True,
    )
    render_gold_detalle_calculo_report(report)
    _raise_if_report_failed(report)


@app.command("construir-gold-views")
def construir_gold_views(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe las vistas gold analíticas si ya existen.",
    ),
) -> None:
    """
    Construye las vistas analíticas agregadas de la capa gold.

    Crea, entre otras:

    - gold.vw_resultado_por_contrato;
    - gold.vw_resultado_por_suministrador;
    - gold.vw_resultado_por_distribuidora;
    - gold.vw_resultado_por_grupo_balance;
    - gold.vw_resultado_por_sistema;
    - gold.vw_resultado_por_nudo_nacional;
    - gold.vw_resultado_por_barra_retiro;
    - gold.vw_resultado_por_barra_compra.

    No materializa el detalle contractual 15-minuto masivo.
    """
    report = build_gold_views(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        verbose=True,
    )
    render_gold_views_report(report)
    _raise_if_report_failed(report)


@app.command("construir-gold-auditoria")
def construir_gold_auditoria(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe registros previos de auditoría gold para el período.",
    ),
) -> None:
    """
    Ejecuta la auditoría integral de la capa gold.

    Valida:

    - existencia de objetos silver, gold, audit y meta;
    - consistencia del período;
    - cobertura contratos-balance;
    - suma de prorratas;
    - fórmulas principales;
    - conservación silver -> gold;
    - conservación gold -> contrato;
    - conservación contrato -> vistas resumen;
    - nulos críticos y valores atípicos.

    Registra resultados en:

    - audit.audit_cuadres_gold;
    - audit.audit_resumen_gold.
    """
    report = build_gold_auditoria(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        verbose=True,
    )
    render_gold_auditoria_report(report)
    _raise_if_report_failed(report)


@app.command("construir-gold-exports")
def construir_gold_exports(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe los artefactos gold exportados para el período.",
    ),
    export_csv: bool = typer.Option(
        True,
        "--csv/--sin-csv",
        help="Exporta o no exporta archivos CSV con separador ';'.",
    ),
    export_parquet: bool = typer.Option(
        True,
        "--parquet/--sin-parquet",
        help="Exporta o no exporta archivos Parquet.",
    ),
    export_excel: bool = typer.Option(
        True,
        "--excel/--sin-excel",
        help="Exporta o no exporta el Excel ejecutivo de resumen.",
    ),
) -> None:
    """
    Exporta resultados controlados de la capa gold.

    Exporta vistas agregadas y auditorías en:

    - data/gold/monthly/{anio}/{periodo}/exports/

    Por decisión de arquitectura, no exporta ni materializa:

    - gold.vw_detalle_contrato_15min;
    - gold.fact_diferencias_compra_detalle.

    El detalle contractual 15-minuto debe consultarse desde DuckDB o exportarse
    mediante un flujo específico, explícito y filtrado.
    """
    report = build_gold_exports(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        export_csv=export_csv,
        export_parquet=export_parquet,
        export_excel=export_excel,
        verbose=True,
    )
    render_gold_exports_report(report)
    _raise_if_report_failed(report)


@app.command("construir-gold")
def construir_gold(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe objetos y artefactos gold existentes.",
    ),
    ejecutar_database: bool = typer.Option(
        True,
        "--database/--sin-database",
        help="Ejecuta u omite la etapa gold.database.",
    ),
    ejecutar_detalle: bool = typer.Option(
        True,
        "--detalle/--sin-detalle",
        help="Ejecuta u omite la etapa gold.detalle_calculo.",
    ),
    ejecutar_views: bool = typer.Option(
        True,
        "--views/--sin-views",
        help="Ejecuta u omite la etapa gold.views.",
    ),
    ejecutar_auditoria: bool = typer.Option(
        True,
        "--auditoria/--sin-auditoria",
        help="Ejecuta u omite la etapa gold.auditoria.",
    ),
    ejecutar_exports: bool = typer.Option(
        True,
        "--exports/--sin-exports",
        help="Ejecuta u omite la etapa gold.exports.",
    ),
    export_csv: bool = typer.Option(
        True,
        "--csv/--sin-csv",
        help="Exporta o no exporta archivos CSV.",
    ),
    export_parquet: bool = typer.Option(
        True,
        "--parquet/--sin-parquet",
        help="Exporta o no exporta archivos Parquet.",
    ),
    export_excel: bool = typer.Option(
        True,
        "--excel/--sin-excel",
        help="Exporta o no exporta el Excel ejecutivo.",
    ),
    continuar_si_falla: bool = typer.Option(
        False,
        "--continuar-si-falla",
        help=(
            "Continúa ejecutando las siguientes etapas aunque una etapa anterior falle. "
            "Por defecto se detiene ante el primer error crítico."
        ),
    ),
) -> None:
    """
    Ejecuta el pipeline integral de la capa gold para un período mensual.

    Orden de ejecución:

    1. gold.database;
    2. gold.detalle_calculo;
    3. gold.views;
    4. gold.auditoria;
    5. gold.exports.

    Este comando es la forma oficial de construir gold desde la CLI.
    """
    report = build_gold_layer(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        run_database=ejecutar_database,
        run_detalle=ejecutar_detalle,
        run_views=ejecutar_views,
        run_auditoria=ejecutar_auditoria,
        run_exports=ejecutar_exports,
        export_csv=export_csv,
        export_parquet=export_parquet,
        export_excel=export_excel,
        stop_on_failure=not continuar_si_falla,
        verbose=True,
    )
    render_gold_layer_report(report)
    _raise_if_report_failed(report)

@app.command("construir-reportes")
def construir_reportes(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202601.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del desarrollo. Por defecto se detecta desde el directorio actual.",
    ),
    output_path: Optional[Path] = typer.Option(
        None,
        "--output-path",
        help=(
            "Ruta opcional del Excel final. "
            "Si se omite, se usa reports/monthly/{anio}/{periodo}/."
        ),
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe el reporte Excel y metadata si ya existen.",
    ),
    ejecutar_excel: bool = typer.Option(
        True,
        "--excel/--sin-excel",
        help="Ejecuta u omite la generación del Excel de reportes.",
    ),
    ejecutar_auditoria: bool = typer.Option(
        True,
        "--auditoria/--sin-auditoria",
        help="Ejecuta u omite la auditoría del Excel de reportes.",
    ),
    limitar_excel: bool = typer.Option(
        True,
        "--limitar-excel/--sin-limitar-excel",
        help=(
            "Aplica límites de filas recomendados para mantener el Excel manejable. "
            "No afecta los resultados gold ni los exports CSV/Parquet."
        ),
    ),
    fallar_con_warnings_gold: bool = typer.Option(
        False,
        "--fallar-con-warnings-gold",
        help=(
            "Hace fallar el reporte si la auditoría gold tiene advertencias. "
            "Por defecto solo falla ante errores críticos."
        ),
    ),
    politica_hojas_estricta: bool = typer.Option(
        True,
        "--politica-hojas-estricta/--politica-hojas-flexible",
        help="Controla si la auditoría falla cuando falta una hoja esperada.",
    ),
    hojas_tecnicas: bool = typer.Option(
        True,
        "--hojas-tecnicas/--sin-hojas-tecnicas",
        help="Incluye u omite hojas técnicas de inventario y control.",
    ),
    continuar_si_falla: bool = typer.Option(
        False,
        "--continuar-si-falla",
        help=(
            "Continúa ejecutando las siguientes etapas aunque una etapa anterior falle. "
            "Por defecto se detiene ante el primer error crítico."
        ),
    ),
) -> None:
    """
    Construye el reporte formal de Diferencias por Compra desde la capa gold.

    Esta etapa:

    - no recalcula gold;
    - no modifica resultados económicos;
    - genera el Excel formal en reports/monthly/{anio}/{periodo}/;
    - audita que el Excel pueda abrirse correctamente;
    - valida hojas esperadas, metadata y consistencia básica;
    - registra manifest, log y metadata del pipeline reports.

    Requiere que la capa gold esté previamente construida y auditada.
    """
    report = build_reports_layer(
        periodo=periodo,
        root=root,
        output_path=output_path,
        overwrite=overwrite,
        run_excel=ejecutar_excel,
        run_auditoria=ejecutar_auditoria,
        enforce_excel_limits=limitar_excel,
        fail_on_gold_warnings=fallar_con_warnings_gold,
        strict_sheet_policy=politica_hojas_estricta,
        include_technical_sheets=hojas_tecnicas,
        stop_on_failure=not continuar_si_falla,
        verbose=True,
    )
    render_reports_layer_report(report)
    _raise_if_report_failed(report)

@app.command("construir-paquete-revision")
def construir_paquete_revision(
    periodo: str = typer.Option(
        ...,
        "--periodo",
        "-p",
        help="Período mensual en formato YYYYMM. Ejemplo: 202506.",
    ),
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="Ruta raíz del proyecto. Si se omite, se usa la raíz detectada.",
    ),
    output_dir: Optional[Path] = typer.Option(
        None,
        "--output-dir",
        help="Carpeta opcional de salida del paquete de revisión.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Sobrescribe los archivos del paquete si ya existen.",
    ),
    quiet: bool = typer.Option(
        False,
        "--quiet",
        help="Reduce mensajes de progreso.",
    ),
) -> None:
    """
    Construye el paquete mensual subible de revisión.

    El paquete incluye:
    - Excel de revisión.
    - Manifest JSON.
    - Checksums SHA-256.
    - README del paquete.

    No copia la DuckDB interna mensual ni artefactos masivos.
    """
    report = build_review_package(
        periodo=periodo,
        root=root,
        output_dir=output_dir,
        overwrite=overwrite,
        verbose=not quiet,
    )

    render_package_report(report)

    if report["summary"]["status"] == "fail":
        raise typer.Exit(code=1)

if __name__ == "__main__":
    app()