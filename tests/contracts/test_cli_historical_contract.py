from __future__ import annotations

from typer.core import TyperCommand, TyperGroup, TyperOption
from typer.main import get_command
from typer.testing import CliRunner

from diferencias_compra.cli import app

RUNNER = CliRunner()
COMMANDS = (
    "inventariar",
    "inspeccionar-estructura",
    "fingerprint",
    "comparar-schemas",
)


def _historical_group() -> TyperGroup:
    root = get_command(app)
    assert isinstance(root, TyperGroup)
    historical = root.commands["historico"]
    assert isinstance(historical, TyperGroup)
    return historical


def _command(name: str) -> TyperCommand:
    command = _historical_group().commands[name]
    assert isinstance(command, TyperCommand)
    return command


def _options(name: str) -> dict[str, TyperOption]:
    result: dict[str, TyperOption] = {}
    for parameter in _command(name).params:
        if not isinstance(parameter, TyperOption):
            continue
        for option_name in (*parameter.opts, *parameter.secondary_opts):
            result[option_name] = parameter
    return result


def test_historical_group_and_commands_are_registered() -> None:
    group = _historical_group()
    assert set(COMMANDS) <= set(group.commands)


def test_historical_help_executes() -> None:
    result = RUNNER.invoke(app, ["historico", "--help"])
    assert result.exit_code == 0


def test_inventory_contract_requires_period_and_input() -> None:
    options = _options("inventariar")
    assert options["--periodo"].required is True
    assert options["-p"] is options["--periodo"]
    assert options["--input"].required is True
    assert options["-i"] is options["--input"]
    assert "--output-dir" in options
    assert "--overwrite" in options


def test_structure_contract_exposes_scan_limit() -> None:
    options = _options("inspeccionar-estructura")
    assert options["--periodo"].required is True
    assert options["--input"].required is True
    assert "--max-scan-rows" in options


def test_schema_comparison_contract() -> None:
    options = _options("comparar-schemas")
    assert options["--left"].required is True
    assert options["--right"].required is True
    assert options["--output"].required is True
