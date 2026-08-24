from __future__ import annotations

from typer.core import TyperCommand, TyperGroup, TyperOption
from typer.main import get_command

from diferencias_compra.cli import app


def _find_command(root: TyperGroup, *path: str) -> TyperCommand:
    current: TyperCommand | TyperGroup = root
    for name in path:
        assert isinstance(current, TyperGroup)
        current = current.commands[name]
    assert isinstance(current, TyperCommand)
    return current


def test_historical_calculation_cli_contract() -> None:
    root = get_command(app)
    assert isinstance(root, TyperGroup)
    historical = root.commands["historico"]
    assert isinstance(historical, TyperGroup)
    help_text = (historical.help or "").casefold()
    assert "calcular" in help_text
    assert "no calculan diferencias por compra" not in help_text

    command = _find_command(root, "historico", "calcular-pre-15m")
    options = {
        parameter.name
        for parameter in command.params
        if isinstance(parameter, TyperOption)
    }
    assert {
        "periodo",
        "normalized_dir",
        "factor_perdida",
        "shared_bronze_root",
        "workspace_root",
        "official_result",
        "validate_only",
        "overwrite",
        "hash_inputs",
        "threads",
    } <= options
