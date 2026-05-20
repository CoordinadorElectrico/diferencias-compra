from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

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
from diferencias_compra.silver.contratos import (
    build_silver_contratos,
    render_silver_contratos_report,
)
from diferencias_compra.silver.balance_mapeado import (
    build_silver_balance_mapeado,
    render_silver_balance_mapeado_report,
)
from diferencias_compra.silver.base_compra import (
    build_silver_base_compra,
    render_silver_base_compra_report,
)
from diferencias_compra.silver.cobertura_contratos_balance import (
    build_silver_cobertura_contratos_balance,
    render_silver_cobertura_contratos_balance_report,
)
from diferencias_compra.silver.builder import (
    build_silver_periodo,
    render_silver_periodo_report,
)

app = typer.Typer(
    name="difcompra",
    help="CLI para la automatización del cálculo de Diferencias por Compra.",
    no_args_is_help=True,
)


@app.callback()
def main() -> None:
    """
    Automatización trazable y auditable del cálculo mensual de Diferencias por Compra.
    """
    return None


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

if __name__ == "__main__":
    app()