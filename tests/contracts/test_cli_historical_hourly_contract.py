from __future__ import annotations

from typer.core import TyperCommand, TyperGroup, TyperOption
from typer.main import get_command

from diferencias_compra.cli import app


def _historical_group() -> TyperGroup:
    root = get_command(app)
    assert isinstance(root, TyperGroup)
    group = root.commands["historico"]
    assert isinstance(group, TyperGroup)
    return group


def _command() -> TyperCommand:
    command = _historical_group().commands["normalizar-pre-horario"]
    assert isinstance(command, TyperCommand)
    return command


def _options() -> dict[str, TyperOption]:
    result: dict[str, TyperOption] = {}
    for parameter in _command().params:
        if not isinstance(parameter, TyperOption):
            continue
        for option in (*parameter.opts, *parameter.secondary_opts):
            result[option] = parameter
    return result


def test_hourly_historical_adapter_command_is_registered() -> None:
    group = _historical_group()
    assert "normalizar-pre-horario" in group.commands
    assert "calcular-pre-horario" not in group.commands


def test_hourly_adapter_requires_explicit_sources_evidence_and_output() -> None:
    options = _options()

    assert options["--periodo"].required is True
    assert options["-p"] is options["--periodo"]
    assert options["--balance"].required is True
    assert options["--cmg"].required is True
    assert options["--temporal-observation"].required is True
    assert options["--output-dir"].required is True


def test_hourly_adapter_exposes_safe_operational_controls() -> None:
    options = _options()

    assert "--overwrite" in options
    assert "--hash-inputs" in options
    assert "--sin-hash-inputs" in options
    assert "--validate-only" in options
    assert "--threads" in options
    assert options["--threads"].default == 2
