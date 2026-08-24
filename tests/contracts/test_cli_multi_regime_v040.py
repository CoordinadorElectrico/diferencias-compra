from __future__ import annotations

from typer.core import TyperCommand, TyperGroup, TyperOption
from typer.main import get_command
from typer.testing import CliRunner

from diferencias_compra import cli

RUNNER = CliRunner()


def test_reporting_command_is_registered() -> None:
    result = RUNNER.invoke(cli.app, ["reportes", "--help"])
    assert result.exit_code == 0
    assert "generar" in result.output


def test_construir_periodo_exposes_historical_input_options() -> None:
    root = get_command(cli.app)
    assert isinstance(root, TyperGroup)
    command = root.commands["construir-periodo"]
    assert isinstance(command, TyperCommand)

    options = {
        name
        for parameter in command.params
        if isinstance(parameter, TyperOption)
        for name in (*parameter.opts, *parameter.secondary_opts)
    }
    for option in (
        "--normalized-dir",
        "--factor-perdida",
        "--official-result",
        "--workspace-root",
    ):
        assert option in options
