from __future__ import annotations

from pathlib import Path
from typing import Annotated, NoReturn

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from diferencias_compra.historical.hourly_calculation.models import (
    HourlyCalculationError,
    HourlyCalculationRequest,
)
from diferencias_compra.historical.hourly_calculation.pipeline import (
    calculate_pre_plabacom_hourly,
)


def _raise_error(exc: Exception) -> NoReturn:
    typer.echo(f"Error: {exc}", err=True)
    raise typer.Exit(code=1) from exc


def register_pre_plabacom_hourly_calculation_command(app: typer.Typer) -> None:
    @app.command("calcular-pre-horario")
    def calcular_pre_horario(
        periodo: Annotated[
            str,
            typer.Option(
                "--periodo",
                "-p",
                help="Período PRE-PLABACOM horario en formato YYYYMM.",
            ),
        ],
        normalized_dir: Annotated[
            Path,
            typer.Option(
                "--normalized-dir",
                help="Carpeta con Parquet y manifest del adapter horario.",
                exists=True,
                file_okay=False,
                readable=True,
                resolve_path=True,
            ),
        ],
        factor_perdida: Annotated[
            Path,
            typer.Option(
                "--factor-perdida",
                help="CSV mensual de factores de pérdida de energía.",
                exists=True,
                dir_okay=False,
                readable=True,
                resolve_path=True,
            ),
        ],
        shared_bronze_root: Annotated[
            Path,
            typer.Option(
                "--shared-bronze-root",
                help=(
                    "Raíz del repositorio que aporta configuración y Bronze "
                    "anual/semestral 2024."
                ),
                exists=True,
                file_okay=False,
                readable=True,
                resolve_path=True,
            ),
        ],
        workspace_root: Annotated[
            Path,
            typer.Option(
                "--workspace-root",
                help="Workspace externo aislado para cálculo, auditoría y Gold.",
                file_okay=False,
                resolve_path=True,
            ),
        ],
        official_result: Annotated[
            Path,
            typer.Option(
                "--official-result",
                help="Excel histórico oficial para conciliación.",
                exists=True,
                dir_okay=False,
                readable=True,
                resolve_path=True,
            ),
        ],
        validate_only: Annotated[
            bool,
            typer.Option(
                "--validate-only",
                help=(
                    "Ejecuta preflight, contratos y required-CMg; detiene antes "
                    "de base de compra, resultados y conciliación."
                ),
            ),
        ] = False,
        overwrite: Annotated[
            bool,
            typer.Option(
                "--overwrite",
                help="Regenera completamente el workspace horario indicado.",
            ),
        ] = False,
        hash_inputs: Annotated[
            bool,
            typer.Option(
                "--hash-inputs/--sin-hash-inputs",
                help=(
                    "Calcula SHA-256 de todos los inputs para una corrida "
                    "forense; los outputs siempre se hashean."
                ),
            ),
        ] = False,
        threads: Annotated[
            int,
            typer.Option(
                "--threads",
                min=1,
                max=8,
                help="Threads para DuckDB.",
            ),
        ] = 2,
        tolerancia_energia_kwh: Annotated[
            float,
            typer.Option("--tolerancia-energia-kwh", min=0.0),
        ] = 0.01,
        tolerancia_clp: Annotated[
            float,
            typer.Option("--tolerancia-clp", min=0.0),
        ] = 0.01,
        tolerancia_relativa: Annotated[
            float,
            typer.Option("--tolerancia-relativa", min=0.0),
        ] = 1e-10,
    ) -> None:
        """Calcula y concilia PRE-PLABACOM horario sin abrir Access."""
        try:
            result = calculate_pre_plabacom_hourly(
                HourlyCalculationRequest(
                    periodo=periodo,
                    normalized_dir=normalized_dir,
                    factor_loss_path=factor_perdida,
                    shared_root=shared_bronze_root,
                    workspace_root=workspace_root,
                    official_result_path=official_result,
                    overwrite=overwrite,
                    hash_inputs=hash_inputs,
                    validate_only=validate_only,
                    threads=threads,
                    energy_abs_tolerance_kwh=tolerancia_energia_kwh,
                    money_abs_tolerance_clp=tolerancia_clp,
                    relative_tolerance=tolerancia_relativa,
                )
            )
        except (
            HourlyCalculationError,
            OSError,
            RuntimeError,
            ValueError,
        ) as exc:
            _raise_error(exc)

        console = Console()
        summary = result.summary
        status = (
            "[green]OK[/green]"
            if summary["status"] == "ok"
            else "[red]FAIL[/red]"
        )
        console.print(
            Panel(
                "\n".join(
                    (
                        f"[bold]Período:[/bold] {result.periodo}",
                        f"[bold]Estado:[/bold] {status}",
                        f"[bold]Modo:[/bold] {summary['mode']}",
                        f"[bold]Duración:[/bold] {summary['elapsed_seconds']} s",
                        f"[bold]Manifest:[/bold] {result.manifest_path}",
                    )
                ),
                title="Cálculo PRE-PLABACOM horario",
            )
        )

        table = Table(show_header=True, header_style="bold")
        table.add_column("Orden", justify="right")
        table.add_column("Etapa")
        table.add_column("Estado")
        table.add_column("Segundos", justify="right")
        for stage in result.stages:
            table.add_row(
                str(stage.order),
                stage.name,
                stage.status,
                f"{stage.elapsed_seconds:.3f}",
            )
        console.print(table)

        if summary["status"] != "ok":
            raise typer.Exit(code=1)
