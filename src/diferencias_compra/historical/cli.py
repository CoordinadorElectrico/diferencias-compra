from __future__ import annotations

from pathlib import Path
from typing import Annotated, NoReturn

import click
import typer
from rich.console import Console
from rich.table import Table

from diferencias_compra.execution.models import RegimeError
from diferencias_compra.historical.adapters.cli import (
    register_pre_plabacom_15m_command,
    register_pre_plabacom_hourly_command,
)
from diferencias_compra.historical.calculation.cli import (
    register_pre_plabacom_15m_calculation_command,
)
from diferencias_compra.historical.catalog import HistoricalDiscoveryError
from diferencias_compra.historical.discovery import (
    SchemaComparisonError,
    compare_schema_files,
    run_discovery,
    run_fingerprint,
    run_inventory,
)
from diferencias_compra.historical.fingerprint import DEFAULT_MAX_SCAN_ROWS
from diferencias_compra.historical.hourly_calculation.cli import (
    register_pre_plabacom_hourly_calculation_command,
)

historical_app = typer.Typer(
    name="historico",
    help=(
        "Herramientas directas para descubrir, normalizar y calcular regímenes "
        "históricos; la ejecución integral productiva usa construir-periodo."
    ),
    no_args_is_help=True,
)

InputOption = Annotated[
    list[Path],
    typer.Option(
        "--input",
        "-i",
        help="Archivo o carpeta a observar. Puede repetirse.",
        exists=True,
        readable=True,
        resolve_path=True,
    ),
]


def _render_result(
    title: str,
    output_dir: Path,
    artifacts: dict[str, Path],
    unchanged: tuple[str, ...],
) -> None:
    console = Console()
    table = Table(title=title, show_header=True)
    table.add_column("Artefacto")
    table.add_column("Estado")
    table.add_column("Ruta")
    unchanged_set = set(unchanged)
    for name, path in artifacts.items():
        status = "sin cambios" if name in unchanged_set else "generado"
        table.add_row(name, status, str(path))
    console.print(table)
    console.print(f"[bold]Carpeta de salida:[/bold] {output_dir}")
    console.print("[green]No se modificaron los archivos observados.[/green]")


def _raise_discovery_error(exc: Exception) -> NoReturn:
    raise click.ClickException(str(exc)) from exc


@historical_app.command("inventariar")
def inventariar(
    periodo: Annotated[
        str,
        typer.Option("--periodo", "-p", help="Período en formato YYYYMM."),
    ],
    inputs: InputOption,
    root: Annotated[
        Path | None,
        typer.Option("--root", help="Raíz del proyecto; por defecto se detecta."),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "--output-dir",
            help="Carpeta de salida fuera de la evidencia observada.",
        ),
    ] = None,
    overwrite: Annotated[
        bool,
        typer.Option(
            "--overwrite",
            help="Reemplaza artefactos distintos tras revisión explícita.",
        ),
    ] = False,
) -> None:
    """Genera inventory.json con rutas, tamaños, formatos y SHA-256."""
    try:
        result = run_inventory(
            periodo=periodo,
            inputs=inputs,
            root=root,
            output_dir=output_dir,
            overwrite=overwrite,
        )
    except (HistoricalDiscoveryError, RegimeError, FileExistsError, OSError) as exc:
        _raise_discovery_error(exc)
    _render_result(
        "Inventario histórico",
        result.output_dir,
        result.artifacts,
        result.unchanged,
    )


@historical_app.command("inspeccionar-estructura")
def inspeccionar_estructura(
    periodo: Annotated[
        str,
        typer.Option("--periodo", "-p", help="Período en formato YYYYMM."),
    ],
    inputs: InputOption,
    root: Annotated[
        Path | None,
        typer.Option("--root", help="Raíz del proyecto; por defecto se detecta."),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "--output-dir",
            help="Carpeta de salida fuera de la evidencia observada.",
        ),
    ] = None,
    max_scan_rows: Annotated[
        int,
        typer.Option(
            "--max-scan-rows",
            min=0,
            help=(
                "Máximo de filas por tabla u hoja. Use 0 para inspección completa."
            ),
        ),
    ] = DEFAULT_MAX_SCAN_ROWS,
    overwrite: Annotated[
        bool,
        typer.Option(
            "--overwrite",
            help="Reemplaza artefactos distintos tras revisión explícita.",
        ),
    ] = False,
) -> None:
    """Genera inventario, schemas, perfil temporal y resumen de calidad."""
    try:
        result = run_discovery(
            periodo=periodo,
            inputs=inputs,
            root=root,
            output_dir=output_dir,
            overwrite=overwrite,
            max_scan_rows=max_scan_rows,
        )
    except (HistoricalDiscoveryError, RegimeError, FileExistsError, OSError) as exc:
        _raise_discovery_error(exc)
    _render_result(
        "Inspección estructural histórica",
        result.output_dir,
        result.artifacts,
        result.unchanged,
    )


@historical_app.command("fingerprint")
def fingerprint(
    periodo: Annotated[
        str,
        typer.Option("--periodo", "-p", help="Período en formato YYYYMM."),
    ],
    inputs: InputOption,
    root: Annotated[
        Path | None,
        typer.Option("--root", help="Raíz del proyecto; por defecto se detecta."),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "--output-dir",
            help="Carpeta de salida fuera de la evidencia observada.",
        ),
    ] = None,
    max_scan_rows: Annotated[
        int,
        typer.Option(
            "--max-scan-rows",
            min=0,
            help="Máximo de filas por tabla u hoja; 0 inspecciona todo.",
        ),
    ] = DEFAULT_MAX_SCAN_ROWS,
    overwrite: Annotated[
        bool,
        typer.Option(
            "--overwrite",
            help="Reemplaza artefactos distintos tras revisión explícita.",
        ),
    ] = False,
) -> None:
    """Genera hashes de contenido y fingerprints estructurales."""
    try:
        result = run_fingerprint(
            periodo=periodo,
            inputs=inputs,
            root=root,
            output_dir=output_dir,
            overwrite=overwrite,
            max_scan_rows=max_scan_rows,
        )
    except (HistoricalDiscoveryError, RegimeError, FileExistsError, OSError) as exc:
        _raise_discovery_error(exc)
    _render_result(
        "Fingerprint histórico",
        result.output_dir,
        result.artifacts,
        result.unchanged,
    )


@historical_app.command("comparar-schemas")
def comparar_schemas(
    left: Annotated[
        Path,
        typer.Option(
            "--left",
            help="schema_fingerprints.json de referencia izquierda.",
            exists=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
        ),
    ],
    right: Annotated[
        Path,
        typer.Option(
            "--right",
            help="schema_fingerprints.json de referencia derecha.",
            exists=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
        ),
    ],
    output: Annotated[
        Path,
        typer.Option(
            "--output",
            help="Ruta del schema_comparison.json resultante.",
            dir_okay=False,
            resolve_path=True,
        ),
    ],
    overwrite: Annotated[
        bool,
        typer.Option(
            "--overwrite",
            help="Reemplaza la comparación tras revisión explícita.",
        ),
    ] = False,
) -> None:
    """Compara dos fingerprints estructurales ya capturados."""
    try:
        path, unchanged, payload = compare_schema_files(
            left_path=left,
            right_path=right,
            output_path=output,
            overwrite=overwrite,
        )
    except (SchemaComparisonError, FileExistsError, OSError) as exc:
        _raise_discovery_error(exc)

    console = Console()
    summary = payload["summary"]
    table = Table(title="Comparación de schemas", show_header=False)
    table.add_column("Métrica", style="bold")
    table.add_column("Valor")
    for key in (
        "paired_files",
        "left_only_files",
        "right_only_files",
        "equal_schemas",
        "changed_schemas",
    ):
        table.add_row(key, str(summary[key]))
    console.print(table)
    console.print(f"[bold]Estado:[/bold] {'sin cambios' if unchanged else 'generado'}")
    console.print(f"[bold]Salida:[/bold] {path}")


register_pre_plabacom_15m_command(historical_app)
register_pre_plabacom_hourly_command(historical_app)

register_pre_plabacom_15m_calculation_command(historical_app)
register_pre_plabacom_hourly_calculation_command(historical_app)
