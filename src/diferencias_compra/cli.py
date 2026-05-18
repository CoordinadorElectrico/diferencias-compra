from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from diferencias_compra.audit.checks_inputs import inspect_inputs, render_report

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
    Inspecciona existencia, estructura y consistencia básica de entradas del período.
    """
    report = inspect_inputs(periodo=periodo, root=root, compute_hash=hash_archivos)
    render_report(report)

    if report["summary"]["critical_errors"] > 0:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()