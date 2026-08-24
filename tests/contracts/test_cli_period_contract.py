from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.core import TyperCommand, TyperGroup, TyperOption
from typer.main import get_command
from typer.testing import CliRunner

from diferencias_compra import cli

RUNNER = CliRunner()
COMMAND_NAME = "construir-periodo"
ROOT = Path(__file__).resolve().parents[2]


def _root_command() -> TyperGroup:
    root = get_command(cli.app)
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
        for name in (*parameter.opts, *parameter.secondary_opts):
            result[name] = parameter
    return result


def _report(status: str = "ok") -> dict[str, Any]:
    return {
        "periodo": "202505",
        "pipeline_id": "current_plabacom_v1",
        "regime": {
            "regime_id": "plabacom_15m_v1",
            "resolution_minutes": 15,
        },
        "summary": {
            "status": status,
            "successful_stages": 6 if status == "ok" else 5,
            "failed_stages": 0 if status == "ok" else 1,
            "skipped_stages": 0,
            "elapsed_seconds": 0.1,
        },
        "stages": [],
    }


def test_construir_periodo_command_is_registered() -> None:
    assert _command().name == COMMAND_NAME


def test_construir_periodo_cli_contract() -> None:
    options = _options()

    assert "--periodo" in options
    assert "-p" in options
    assert options["--periodo"] is options["-p"]
    assert options["--periodo"].required is True

    for optional in (
        "--root",
        "--overwrite",
        "--hash-archivos",
        "--continuar-si-falla",
    ):
        assert optional in options
        assert options[optional].required is False


def test_construir_periodo_help_executes() -> None:
    result = RUNNER.invoke(cli.app, [COMMAND_NAME, "--help"])

    assert result.exit_code == 0


def test_construir_periodo_delegates_cli_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    def fake_build_period(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return _report()

    monkeypatch.setattr(cli, "build_period", fake_build_period)
    result = RUNNER.invoke(
        cli.app,
        [
            COMMAND_NAME,
            "--periodo",
            "202505",
            "--root",
            str(ROOT),
            "--overwrite",
            "--hash-archivos",
            "--continuar-si-falla",
        ],
    )

    assert result.exit_code == 0
    assert calls == [
        {
            "periodo": "202505",
            "root": ROOT,
            "overwrite": True,
            "compute_hash": True,
            "fail_fast": False,
            "verbose": True,
        }
    ]


def test_construir_periodo_returns_exit_code_one_on_pipeline_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli, "build_period", lambda **_: _report("fail"))

    result = RUNNER.invoke(cli.app, [COMMAND_NAME, "--periodo", "202505"])

    assert result.exit_code == 1


@pytest.mark.parametrize("periodo", ("202406", "202407", "202504"))
def test_construir_periodo_historical_requires_execution_inputs(
    periodo: str,
) -> None:
    result = RUNNER.invoke(
        cli.app,
        [COMMAND_NAME, "--periodo", periodo, "--root", str(ROOT)],
    )

    assert result.exit_code == 1
    diagnostic = result.output
    if result.exception is not None:
        diagnostic = f"{diagnostic}\n{result.exception}"
    for option in (
        "--normalized-dir",
        "--factor-perdida",
        "--official-result",
        "--workspace-root",
    ):
        assert option in diagnostic
