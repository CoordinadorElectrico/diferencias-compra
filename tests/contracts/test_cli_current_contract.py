from __future__ import annotations

import pytest
from typer.core import TyperCommand, TyperGroup, TyperOption
from typer.main import get_command
from typer.testing import CliRunner

from diferencias_compra.cli import app

runner = CliRunner()


CURRENT_COMMANDS = (
    "inspeccionar-entradas",
    "construir-bronze-contract-mappings",
    "construir-bronze-fr",
    "construir-bronze-mappings",
    "construir-bronze-contratos",
    "construir-bronze-fp",
    "construir-bronze-cmg",
    "construir-bronze-balance",
    "construir-bronze-periodo",
    "construir-silver-contratos",
    "construir-silver-balance",
    "construir-silver-base-compra",
    "construir-silver-cobertura",
    "construir-silver-periodo",
    "construir-gold-database",
    "construir-gold-detalle",
    "construir-gold-views",
    "construir-gold-auditoria",
    "construir-gold-exports",
    "construir-gold",
    "construir-reportes",
    "construir-paquete-revision",
)


REQUIRED_SELECTOR_BY_COMMAND = {
    "inspeccionar-entradas": ("--periodo", "-p"),
    "construir-bronze-contract-mappings": ("--anio", "-a"),
    "construir-bronze-fr": ("--semestre", "-s"),
    "construir-bronze-mappings": ("--semestre", "-s"),
    "construir-bronze-contratos": ("--anio", "-a"),
    "construir-bronze-fp": ("--periodo", "-p"),
    "construir-bronze-cmg": ("--periodo", "-p"),
    "construir-bronze-balance": ("--periodo", "-p"),
    "construir-bronze-periodo": ("--periodo", "-p"),
    "construir-silver-contratos": ("--periodo", "-p"),
    "construir-silver-balance": ("--periodo", "-p"),
    "construir-silver-base-compra": ("--periodo", "-p"),
    "construir-silver-cobertura": ("--periodo", "-p"),
    "construir-silver-periodo": ("--periodo", "-p"),
    "construir-gold-database": ("--periodo", "-p"),
    "construir-gold-detalle": ("--periodo", "-p"),
    "construir-gold-views": ("--periodo", "-p"),
    "construir-gold-auditoria": ("--periodo", "-p"),
    "construir-gold-exports": ("--periodo", "-p"),
    "construir-gold": ("--periodo", "-p"),
    "construir-reportes": ("--periodo", "-p"),
    "construir-paquete-revision": ("--periodo", "-p"),
}


KEY_COMMAND_OPTIONS = {
    "inspeccionar-entradas": (
        "--periodo",
        "-p",
        "--root",
        "--hash-archivos",
    ),
    "construir-bronze-periodo": (
        "--periodo",
        "-p",
        "--root",
        "--overwrite",
        "--hash-archivos",
        "--continuar-si-falla",
    ),
    "construir-silver-periodo": (
        "--periodo",
        "-p",
        "--root",
        "--overwrite",
        "--continuar-si-falla",
    ),
    "construir-gold": (
        "--periodo",
        "-p",
        "--root",
        "--overwrite",
        "--database",
        "--sin-database",
        "--detalle",
        "--sin-detalle",
        "--views",
        "--sin-views",
        "--auditoria",
        "--sin-auditoria",
        "--exports",
        "--sin-exports",
        "--csv",
        "--sin-csv",
        "--parquet",
        "--sin-parquet",
        "--excel",
        "--sin-excel",
        "--continuar-si-falla",
    ),
    "construir-reportes": (
        "--periodo",
        "-p",
        "--root",
        "--output-path",
        "--overwrite",
        "--excel",
        "--sin-excel",
        "--auditoria",
        "--sin-auditoria",
        "--limitar-excel",
        "--sin-limitar-excel",
        "--fallar-con-warnings-gold",
        "--politica-hojas-estricta",
        "--politica-hojas-flexible",
        "--hojas-tecnicas",
        "--sin-hojas-tecnicas",
        "--continuar-si-falla",
    ),
    "construir-paquete-revision": (
        "--periodo",
        "-p",
        "--root",
        "--output-dir",
        "--overwrite",
        "--quiet",
    ),
}


MAIN_PERIOD_COMMANDS = (
    "inspeccionar-entradas",
    "construir-bronze-periodo",
    "construir-silver-periodo",
    "construir-gold",
    "construir-reportes",
    "construir-paquete-revision",
)


def _root_command() -> TyperGroup:
    command = get_command(app)

    assert isinstance(command, TyperGroup)

    return command


def _command(name: str) -> TyperCommand:
    root = _root_command()

    assert name in root.commands, (
        f"El comando CLI vigente {name!r} ya no está registrado."
    )

    command = root.commands[name]

    assert isinstance(command, TyperCommand)

    return command


def _options(command_name: str) -> dict[str, TyperOption]:
    command = _command(command_name)
    result: dict[str, TyperOption] = {}

    for parameter in command.params:
        if not isinstance(parameter, TyperOption):
            continue

        for option_name in (
            *parameter.opts,
            *parameter.secondary_opts,
        ):
            result[option_name] = parameter

    return result


def _assert_options_exist(
    command_name: str,
    expected_options: tuple[str, ...],
) -> None:
    available = _options(command_name)

    missing = [
        option
        for option in expected_options
        if option not in available
    ]

    assert not missing, (
        f"El comando {command_name!r} perdió opciones del contrato vigente.\n"
        f"Faltantes: {missing}\n"
        f"Disponibles: {sorted(available)}"
    )


def test_cli_root_help_is_available() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "Diferencias por Compra" in result.stdout


@pytest.mark.parametrize("command_name", CURRENT_COMMANDS)
def test_cli_current_command_is_registered(command_name: str) -> None:
    root = _root_command()

    assert command_name in root.commands


@pytest.mark.parametrize("command_name", CURRENT_COMMANDS)
def test_cli_current_command_help_executes(command_name: str) -> None:
    result = runner.invoke(app, [command_name, "--help"])

    assert result.exit_code == 0


@pytest.mark.parametrize(
    ("command_name", "selector_names"),
    REQUIRED_SELECTOR_BY_COMMAND.items(),
)
def test_cli_required_selector_contract(
    command_name: str,
    selector_names: tuple[str, str],
) -> None:
    available = _options(command_name)

    long_name, short_name = selector_names

    assert long_name in available
    assert short_name in available

    option = available[long_name]

    assert option is available[short_name]
    assert option.required is True


@pytest.mark.parametrize(
    ("command_name", "expected_options"),
    KEY_COMMAND_OPTIONS.items(),
)
def test_cli_key_command_options_contract(
    command_name: str,
    expected_options: tuple[str, ...],
) -> None:
    _assert_options_exist(
        command_name,
        expected_options,
    )


@pytest.mark.parametrize("command_name", MAIN_PERIOD_COMMANDS)
def test_cli_main_period_commands_reject_missing_period(
    command_name: str,
) -> None:
    result = runner.invoke(app, [command_name])

    assert result.exit_code == 2
