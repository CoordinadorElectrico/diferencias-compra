from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from diferencias_compra.reporting.providers import provider_for_manifest

app = typer.Typer(
    name="reportes",
    help="Publica resultados desde manifests sin reabrir fuentes históricas.",
    no_args_is_help=True,
)


@app.command("generar")
def generar(
    manifest: Annotated[
        Path,
        typer.Option(
            "--manifest",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="Manifest del cálculo del período.",
        ),
    ],
    salida: Annotated[
        Path,
        typer.Option(
            "--salida",
            resolve_path=True,
            help="Workbook .xlsx de salida.",
        ),
    ],
    regimen: Annotated[
        str | None,
        typer.Option(
            "--regimen",
            help="Override: plabacom, pre_plabacom_15m o pre_plabacom_hourly.",
        ),
    ] = None,
) -> None:
    provider = provider_for_manifest(manifest, regimen)
    published = provider.publish(manifest, salida)
    typer.echo(f"Reporte publicado: {published}")
