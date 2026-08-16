from __future__ import annotations

from pathlib import Path

from typer.core import TyperCommand, TyperGroup, TyperOption
from typer.main import get_command
from typer.testing import CliRunner

from diferencias_compra.cli import app

ROOT = Path(__file__).resolve().parents[2]
RUNNER = CliRunner()
COMMAND_NAME = "resolver-regimen"


def _root_command() -> TyperGroup:
    root = get_command(app)

    assert isinstance(root, TyperGroup)

    return root


def _command() -> TyperCommand:
    root = _root_command()

    assert COMMAND_NAME in root.commands

    command = root.commands[COMMAND_NAME]

    assert isinstance(command, TyperCommand)

    return command


def _options() -> dict[str, TyperOption]:
    result: dict[str, TyperOption] = {}

    for parameter in _command().params:
        if not isinstance(parameter, TyperOption):
            continue

        for name in (
            *parameter.opts,
            *parameter.secondary_opts,
        ):
            result[name] = parameter

    return result


def test_resolver_regimen_command_is_registered() -> None:
    assert _command().name == COMMAND_NAME


def test_resolver_regimen_cli_contract() -> None:
    options = _options()

    assert "--periodo" in options
    assert "-p" in options
    assert options["--periodo"] is options["-p"]
    assert options["--periodo"].required is True

    assert "--root" in options
    assert options["--root"].required is False


def test_resolver_regimen_help_executes() -> None:
    result = RUNNER.invoke(app, [COMMAND_NAME, "--help"])

    assert result.exit_code == 0


def test_resolver_regimen_rejects_missing_period() -> None:
    result = RUNNER.invoke(app, [COMMAND_NAME])

    assert result.exit_code == 2


def test_resolver_regimen_reports_hourly_boundary() -> None:
    result = RUNNER.invoke(
        app,
        [COMMAND_NAME, "--periodo", "202406", "--root", str(ROOT)],
    )

    assert result.exit_code == 0
    assert "pre_plabacom_hourly_v1" in result.stdout
    assert "60" in result.stdout
    assert "discovery" in result.stdout


def test_resolver_regimen_reports_plabacom_boundary() -> None:
    result = RUNNER.invoke(
        app,
        [COMMAND_NAME, "--periodo", "202505", "--root", str(ROOT)],
    )

    assert result.exit_code == 0
    assert "plabacom_15m_v1" in result.stdout
    assert "15" in result.stdout
    assert "supported" in result.stdout


def test_resolver_regimen_rejects_invalid_period() -> None:
    result = RUNNER.invoke(
        app,
        [COMMAND_NAME, "--periodo", "202413", "--root", str(ROOT)],
    )

    assert result.exit_code == 2
