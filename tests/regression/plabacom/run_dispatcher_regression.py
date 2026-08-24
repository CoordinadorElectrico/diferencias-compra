from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from diferencias_compra.execution.dispatcher import build_period

PERIODS = ("202505", "202509", "202512", "202601", "202602", "202603", "202604", "202605", "202606")
PRIVATE_ENV = "DIFCOMPRA_RUN_PRIVATE_REGRESSION"
ROOT = Path(__file__).resolve().parents[3]
BASELINE_DIR = ROOT / "tests" / "regression" / "plabacom" / "baselines"


def _run_git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def _assert_clean_worktree() -> None:
    result = _run_git("status", "--porcelain")
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "No fue posible consultar Git.")
    if result.stdout.strip():
        raise RuntimeError(
            "La regresión integral exige un working tree limpio.\n"
            f"Cambios detectados:\n{result.stdout}"
        )


def _assert_report_ok(periodo: str, report: dict[str, Any]) -> None:
    summary = report.get("summary", {})
    if summary.get("status") != "ok":
        raise RuntimeError(
            f"El dispatcher finalizó con error para {periodo}: {summary}"
        )


def _run_baseline_assertions() -> None:
    env = os.environ.copy()
    env[PRIVATE_ENV] = "1"
    command = [
        sys.executable,
        "-m",
        "pytest",
        "tests/regression/plabacom/test_plabacom_baseline.py",
        "tests/regression/plabacom/test_plabacom_workbook_contract.py",
        "-q",
        "-m",
        "private_regression",
    ]
    result = subprocess.run(command, cwd=ROOT, env=env, check=False)
    if result.returncode != 0:
        raise RuntimeError("La comparación contra el baseline PLABACOM falló.")


def _assert_golden_files_unchanged() -> None:
    relative_baseline_dir = BASELINE_DIR.relative_to(ROOT).as_posix()
    result = _run_git("diff", "--exit-code", "--", relative_baseline_dir)
    if result.returncode != 0:
        raise RuntimeError(
            "La regresión modificó golden baselines, lo que está prohibido."
        )


def main() -> int:
    _assert_clean_worktree()

    for periodo in PERIODS:
        print("=" * 80)
        print(f"DISPATCHER PLABACOM → BASELINE · {periodo}")
        print("=" * 80)
        report = build_period(
            periodo=periodo,
            root=ROOT,
            overwrite=True,
            compute_hash=True,
            fail_fast=True,
            verbose=True,
        )
        _assert_report_ok(periodo, report)

    _run_baseline_assertions()
    _assert_golden_files_unchanged()
    print("Regresión integral dispatcher → baseline PLABACOM: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
