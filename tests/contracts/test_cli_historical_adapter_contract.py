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


def _adapter_command() -> TyperCommand:
    command = _historical_group().commands["normalizar-pre-15m"]
    assert isinstance(command, TyperCommand)
    return command


def _options() -> dict[str, TyperOption]:
    result: dict[str, TyperOption] = {}
    for parameter in _adapter_command().params:
        if not isinstance(parameter, TyperOption):
            continue
        for option in (*parameter.opts, *parameter.secondary_opts):
            result[option] = parameter
    return result


def test_historical_adapter_command_is_registered() -> None:
    assert "normalizar-pre-15m" in _historical_group().commands


def test_historical_adapter_contract_requires_explicit_inputs_and_output() -> None:
    options = _options()
    assert options["--periodo"].required is True
    assert options["-p"] is options["--periodo"]
    assert options["--balance"].required is True
    assert options["--cmg"].required is True
    assert options["--output-dir"].required is True


def test_historical_adapter_contract_exposes_safe_operational_options() -> None:
    options = _options()
    assert "--overwrite" in options
    assert "--hash-inputs" in options
    assert "--sin-hash-inputs" in options
    assert "--validate-only" in options
    assert "--threads" in options
    assert options["--threads"].default == 2

def test_adapter_error_uses_supported_typer_exit(
    capsys,
) -> None:
    import pytest
    import typer

    from diferencias_compra.historical.adapters.cli import (
        _raise_adapter_error,
    )

    with pytest.raises(typer.Exit) as exc_info:
        _raise_adapter_error(RuntimeError("fallo controlado"))

    assert exc_info.value.exit_code == 1
    captured = capsys.readouterr()
    assert "Error: fallo controlado" in captured.err

