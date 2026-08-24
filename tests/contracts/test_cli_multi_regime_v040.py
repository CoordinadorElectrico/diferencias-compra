from __future__ import annotations

from typer.testing import CliRunner

from diferencias_compra import cli

RUNNER = CliRunner()


def test_reporting_command_is_registered() -> None:
    result = RUNNER.invoke(cli.app, ["reportes", "--help"])
    assert result.exit_code == 0
    assert "generar" in result.output


def test_construir_periodo_exposes_historical_input_options() -> None:
    result = RUNNER.invoke(cli.app, ["construir-periodo", "--help"])
    assert result.exit_code == 0
    for option in (
        "--normalized-dir",
        "--factor-perdida",
        "--official-result",
        "--workspace-root",
    ):
        assert option in result.output
