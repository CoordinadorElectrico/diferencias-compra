from __future__ import annotations

from pathlib import Path
from typing import Annotated, NoReturn

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from diferencias_compra.historical.calculation.models import (
    HistoricalCalculationError,
    Pre15CalculationRequest,
)
from diferencias_compra.historical.calculation.pipeline import (
    calculate_pre_plabacom_15m,
)


def _raise_calculation_error(exc: Exception) -> NoReturn:
    typer.echo(f"Error: {exc}", err=True)
    raise typer.Exit(code=1) from exc


def register_pre_plabacom_15m_calculation_command(
    app: typer.Typer,
) -> None:
    @app.command("calcular-pre-15m")
    def calcular_pre_15m(
        periodo: Annotated[
            str,
            typer.Option(
                "--periodo",
                "-p",
                help="Período PRE-PLABACOM 15m en formato YYYYMM.",
            ),
        ],
        normalized_dir: Annotated[
            Path,
            typer.Option(
                "--normalized-dir",
                help="Carpeta con Parquet y manifest producidos por Fase 8.",
            ),
        ],
        factor_perdida: Annotated[
            Path,
            typer.Option(
                "--factor-perdida",
                help="CSV preparado de factor de pérdida del período.",
            ),
        ],
        shared_bronze_root: Annotated[
            Path,
            typer.Option(
                "--shared-bronze-root",
                help=(
                    "Raíz del repositorio que aporta config y bronze "
                    "anual/semestral compartido."
                ),
            ),
        ],
        workspace_root: Annotated[
            Path,
            typer.Option(
                "--workspace-root",
                help="Workspace aislado donde se ejecutarán silver y gold.",
            ),
        ],
        official_result: Annotated[
            Path,
            typer.Option(
                "--official-result",
                help="Excel histórico oficial usado para conciliación.",
            ),
        ],
        validate_only: Annotated[
            bool,
            typer.Option(
                "--validate-only",
                help="Detiene antes de base-compra/gold/comparación oficial.",
            ),
        ] = False,
        overwrite: Annotated[
            bool,
            typer.Option(
                "--overwrite",
                help="Regenera un workspace histórico ya marcado.",
            ),
        ] = False,
        hash_inputs: Annotated[
            bool,
            typer.Option(
                "--hash-inputs/--sin-hash-inputs",
                help=(
                    "Calcula SHA-256 de inputs pesados para corrida "
                    "de evidencia."
                ),
            ),
        ] = False,
        threads: Annotated[
            int,
            typer.Option(
                "--threads",
                min=1,
                help="Número de threads para DuckDB.",
            ),
        ] = 2,
        tolerancia_energia_kwh: Annotated[
            float,
            typer.Option(
                "--tolerancia-energia-kwh",
                min=0.0,
            ),
        ] = 0.01,
        tolerancia_clp: Annotated[
            float,
            typer.Option(
                "--tolerancia-clp",
                min=0.0,
            ),
        ] = 0.01,
        tolerancia_relativa: Annotated[
            float,
            typer.Option(
                "--tolerancia-relativa",
                min=0.0,
            ),
        ] = 1e-10,
    ) -> None:
        """Calcula y concilia PRE-PLABACOM 15m sin modificar PLABACOM."""
        try:
            result = calculate_pre_plabacom_15m(
                Pre15CalculationRequest(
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
            HistoricalCalculationError,
            OSError,
            RuntimeError,
            ValueError,
        ) as exc:
            _raise_calculation_error(exc)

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
                        (
                            "[bold]Duración:[/bold] "
                            f"{summary['elapsed_seconds']} s"
                        ),
                        (
                            "[bold]Manifest:[/bold] "
                            f"{result.manifest_path}"
                        ),
                    )
                ),
                title="Cálculo PRE-PLABACOM 15m",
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
