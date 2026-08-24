from __future__ import annotations

from pathlib import Path
from typing import Annotated, NoReturn

import typer
from rich.console import Console
from rich.table import Table

from diferencias_compra.execution.models import RegimeError
from diferencias_compra.execution.resolver import resolve_regime
from diferencias_compra.historical.adapters.base import HistoricalAdapterError
from diferencias_compra.historical.adapters.pre_plabacom_15m import (
    PrePlabacom15mRequest,
    normalize_pre_plabacom_15m,
)
from diferencias_compra.historical.adapters.pre_plabacom_hourly import (
    PrePlabacomHourlyRequest,
    normalize_pre_plabacom_hourly,
)
from diferencias_compra.historical.contracts import HistoricalContractError


def _raise_adapter_error(exc: Exception) -> NoReturn:
    typer.echo(f"Error: {exc}", err=True)
    raise typer.Exit(code=1) from exc


def register_pre_plabacom_15m_command(app: typer.Typer) -> None:
    @app.command("normalizar-pre-15m")
    def normalizar_pre_15m(
        periodo: Annotated[
            str,
            typer.Option("--periodo", "-p", help="Período PRE-PLABACOM YYYYMM."),
        ],
        balance: Annotated[
            Path,
            typer.Option(
                "--balance",
                help="CSV histórico de balance valorizado PRE-PLABACOM 15m.",
                exists=True,
                dir_okay=False,
                readable=True,
                resolve_path=True,
            ),
        ],
        cmg: Annotated[
            Path,
            typer.Option(
                "--cmg",
                help="CSV histórico de costos marginales PRE-PLABACOM 15m.",
                exists=True,
                dir_okay=False,
                readable=True,
                resolve_path=True,
            ),
        ],
        output_dir: Annotated[
            Path,
            typer.Option(
                "--output-dir",
                help="Carpeta externa para Parquet y manifest de normalización.",
                file_okay=False,
                resolve_path=True,
            ),
        ],
        root: Annotated[
            Path | None,
            typer.Option("--root", help="Raíz del proyecto; se detecta por defecto."),
        ] = None,
        overwrite: Annotated[
            bool,
            typer.Option(
                "--overwrite",
                help="Reemplaza artefactos existentes tras revisión explícita.",
            ),
        ] = False,
        hash_inputs: Annotated[
            bool,
            typer.Option(
                "--hash-inputs/--sin-hash-inputs",
                help="Calcula SHA-256 de inputs y outputs; puede tardar en archivos grandes.",
            ),
        ] = False,
        validate_only: Annotated[
            bool,
            typer.Option(
                "--validate-only",
                help="Ejecuta validaciones sin escribir los dos Parquet normalizados.",
            ),
        ] = False,
        threads: Annotated[
            int,
            typer.Option(
                "--threads",
                min=1,
                max=8,
                help="Hilos DuckDB; 2 reduce picos de memoria en Windows.",
            ),
        ] = 2,
    ) -> None:
        """Normaliza PRE-PLABACOM 15m sin calcular Diferencias por Compra."""
        try:
            result = normalize_pre_plabacom_15m(
                PrePlabacom15mRequest(
                    periodo=periodo,
                    balance_path=balance,
                    cmg_path=cmg,
                    output_dir=output_dir,
                    root=root,
                    overwrite=overwrite,
                    compute_hash=hash_inputs,
                    validate_only=validate_only,
                    threads=threads,
                )
            )
        except (
            FileExistsError,
            HistoricalAdapterError,
            HistoricalContractError,
            RegimeError,
            OSError,
            RuntimeError,
        ) as exc:
            _raise_adapter_error(exc)

        console = Console()
        summary = result.summary
        table = Table(title="Normalización PRE-PLABACOM 15m", show_header=False)
        table.add_column("Campo", style="bold")
        table.add_column("Valor")
        for label, key in (
            ("Período", "periodo"),
            ("Modo", "mode"),
            ("Estado", "status"),
            ("Advertencias", "warnings"),
            ("Intervalos", "interval_count"),
            ("Balance R", "balance_normalized_rows"),
            ("Filas CMg", "cmg_normalized_rows"),
            ("Barras CMg", "cmg_bar_count"),
            ("Intervalos HORA=25", "hour_25_intervals"),
            ("Filas CMg cero", "zero_cmg_rows"),
        ):
            value = result.periodo if key == "periodo" else summary.get(key)
            table.add_row(label, str(value))
        console.print(table)
        console.print(f"[bold]Manifest:[/bold] {result.manifest_path}")
        console.print("[green]No se calcularon Diferencias por Compra.[/green]")


def register_pre_plabacom_hourly_command(app: typer.Typer) -> None:
    @app.command("normalizar-pre-horario")
    def normalizar_pre_horario(
        periodo: Annotated[
            str,
            typer.Option(
                "--periodo",
                "-p",
                help="Período PRE-PLABACOM horario en formato YYYYMM.",
            ),
        ],
        balance: Annotated[
            list[Path],
            typer.Option(
                "--balance",
                help=(
                    "Access de balance valorizado horario. Debe repetirse "
                    "exactamente dos veces."
                ),
                exists=True,
                dir_okay=False,
                readable=True,
                resolve_path=True,
            ),
        ],
        cmg: Annotated[
            Path,
            typer.Option(
                "--cmg",
                help="Access de costos marginales PRE-PLABACOM horario.",
                exists=True,
                dir_okay=False,
                readable=True,
                resolve_path=True,
            ),
        ],
        temporal_observation: Annotated[
            Path,
            typer.Option(
                "--temporal-observation",
                help=(
                    "hourly_temporal_observation_YYYYMM.json generado por "
                    "el probe Access validado."
                ),
                exists=True,
                dir_okay=False,
                readable=True,
                resolve_path=True,
            ),
        ],
        output_dir: Annotated[
            Path,
            typer.Option(
                "--output-dir",
                help="Carpeta externa para Parquet y manifest de normalización.",
                file_okay=False,
                resolve_path=True,
            ),
        ],
        root: Annotated[
            Path | None,
            typer.Option("--root", help="Raíz del proyecto; se detecta por defecto."),
        ] = None,
        overwrite: Annotated[
            bool,
            typer.Option(
                "--overwrite",
                help="Reemplaza artefactos existentes tras revisión explícita.",
            ),
        ] = False,
        hash_inputs: Annotated[
            bool,
            typer.Option(
                "--hash-inputs/--sin-hash-inputs",
                help=(
                    "Recalcula SHA-256 de los Access contra la evidencia. "
                    "Úselo solo para una corrida forense; los outputs siempre "
                    "se hashean."
                ),
            ),
        ] = False,
        validate_only: Annotated[
            bool,
            typer.Option(
                "--validate-only",
                help=(
                    "Preflight rápido de rutas, contratos y evidencia temporal "
                    "congelada; no exporta filas ni publica Parquet."
                ),
            ),
        ] = False,
        threads: Annotated[
            int,
            typer.Option(
                "--threads",
                min=1,
                max=8,
                help="Exportaciones Access en paralelo; 2 reduce picos en Windows.",
            ),
        ] = 2,
    ) -> None:
        """Normaliza PRE-PLABACOM horario sin calcular Diferencias por Compra."""
        try:
            resolved = resolve_regime(periodo, root)
            result = normalize_pre_plabacom_hourly(
                PrePlabacomHourlyRequest(
                    resolved_regime=resolved,
                    balance_paths=tuple(balance),
                    cmg_path=cmg,
                    temporal_observation_path=temporal_observation,
                    output_dir=output_dir,
                    root=root,
                    overwrite=overwrite,
                    compute_hash=hash_inputs,
                    validate_only=validate_only,
                    threads=threads,
                )
            )
        except (
            FileExistsError,
            HistoricalAdapterError,
            HistoricalContractError,
            RegimeError,
            OSError,
            RuntimeError,
        ) as exc:
            _raise_adapter_error(exc)

        console = Console()
        summary = result.summary
        table = Table(title="Normalización PRE-PLABACOM horaria", show_header=False)
        table.add_column("Campo", style="bold")
        table.add_column("Valor")
        for label, key in (
            ("Período", "periodo"),
            ("Modo", "mode"),
            ("Estado", "status"),
            ("Evento temporal", "event_kind"),
            ("Intervalos", "interval_count"),
            ("Retiros regulados", "regulated_balance_rows"),
            ("Filas CMg", "cmg_normalized_rows"),
            ("Barras CMg", "cmg_partition_count"),
            ("Barras CMg incompletas", "cmg_incomplete_partitions"),
            ("Hora 25", "hour_25_count"),
            ("Placeholders cero", "zero_placeholder_ordinals"),
            ("Advertencias", "warnings"),
            ("Motor Access", "export_engine"),
            ("Duración (s)", "elapsed_seconds"),
        ):
            value = result.periodo if key == "periodo" else summary.get(key)
            table.add_row(label, str(value))
        console.print(table)
        console.print(f"[bold]Manifest:[/bold] {result.manifest_path}")
        console.print("[green]No se calcularon Diferencias por Compra.[/green]")
