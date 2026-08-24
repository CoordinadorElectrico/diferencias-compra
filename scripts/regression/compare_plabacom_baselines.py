from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Sequence


VOLATILE_MANIFEST_KEYS = {
    "generated_at",
    "created_at",
    "updated_at",
    "loaded_at",
    "started_at",
    "finished_at",
    "timestamp",
    "run_id",
    "elapsed_seconds",
    "size_bytes",
    "size_human",
    "sha256",
}


class BaselineMismatchError(AssertionError):
    """Diferencia semántica entre dos baselines PLABACOM."""


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Compara dos baselines PLABACOM con el mismo contrato semántico "
            "utilizado por la regresión privada."
        )
    )
    parser.add_argument(
        "--expected",
        type=Path,
        required=True,
        help="Baseline esperado/golden.",
    )
    parser.add_argument(
        "--actual",
        type=Path,
        required=True,
        help="Baseline recién capturado que se desea validar.",
    )
    return parser.parse_args(argv)


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"No existe baseline: {path}")
    if not path.is_file():
        raise RuntimeError(f"La ruta de baseline no es un archivo: {path}")

    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    if not isinstance(payload, dict):
        raise RuntimeError(f"El baseline debe contener un objeto JSON raíz: {path}")

    return payload


def normalize_manifest_contract(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): normalize_manifest_contract(item)
            for key, item in value.items()
            if key not in VOLATILE_MANIFEST_KEYS
        }

    if isinstance(value, list):
        return [normalize_manifest_contract(item) for item in value]

    return value


def absolute_tolerance(path: str) -> float:
    key = path.lower()
    if "valor" in key or "diferencia" in key:
        return 0.01
    if "energia" in key:
        return 1e-6
    return 1e-9


def assert_semantic_equal(expected: Any, actual: Any, path: str = "root") -> None:
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            raise BaselineMismatchError(
                f"Tipo distinto en {path}: esperado=dict actual={type(actual).__name__}"
            )

        expected_keys = set(expected)
        actual_keys = set(actual)
        if actual_keys != expected_keys:
            missing = sorted(expected_keys - actual_keys)
            extra = sorted(actual_keys - expected_keys)
            raise BaselineMismatchError(
                f"Claves distintas en {path}. Faltantes={missing} adicionales={extra}"
            )

        for key in expected:
            assert_semantic_equal(
                expected[key],
                actual[key],
                f"{path}.{key}",
            )
        return

    if isinstance(expected, list):
        if not isinstance(actual, list):
            raise BaselineMismatchError(
                f"Tipo distinto en {path}: esperado=list actual={type(actual).__name__}"
            )
        if len(actual) != len(expected):
            raise BaselineMismatchError(
                f"Longitud distinta en {path}: "
                f"esperada={len(expected)} actual={len(actual)}"
            )

        for index, (expected_item, actual_item) in enumerate(
            zip(expected, actual, strict=True)
        ):
            assert_semantic_equal(
                expected_item,
                actual_item,
                f"{path}[{index}]",
            )
        return

    if isinstance(expected, float):
        if not isinstance(actual, (int, float)) or isinstance(actual, bool):
            raise BaselineMismatchError(
                f"Tipo distinto en {path}: "
                f"esperado=numérico actual={type(actual).__name__}"
            )

        if not math.isclose(
            float(actual),
            expected,
            rel_tol=1e-9,
            abs_tol=absolute_tolerance(path),
        ):
            raise BaselineMismatchError(
                f"Valor distinto en {path}: esperado={expected!r} actual={actual!r}"
            )
        return

    if actual != expected:
        raise BaselineMismatchError(
            f"Valor distinto en {path}: esperado={expected!r} actual={actual!r}"
        )


def identity_contract(payload: dict[str, Any]) -> dict[str, Any]:
    identity = payload["identity"]
    return {
        "periodo": identity["periodo"],
        "anio": identity["anio"],
        "mes": identity["mes"],
        "semestre": identity["semestre"],
    }


def layer_contract(payload: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, item in payload.items():
        result[name] = {
            "path": item["path"],
            "schema": item["schema"],
            "metrics": item["metrics"],
        }
    return result


def gold_contract(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": payload["path"],
        "objects": payload["objects"],
    }


def baseline_contract(payload: dict[str, Any]) -> dict[str, Any]:
    """
    Contrato semántico congelado de la regresión PLABACOM.

    Se excluyen deliberadamente identidad de build/captura, tamaños informativos
    y provenance autoritativa. Esos campos explican de dónde proviene un golden,
    pero no cambian el resultado funcional que debe preservar v0.4.0.
    """
    return {
        "baseline_schema_version": payload["baseline_schema_version"],
        "identity": identity_contract(payload),
        "calendar": payload["calendar"],
        # Inputs se comparan exactamente, incluidos size_bytes y SHA-256.
        "inputs": payload["inputs"],
        # Los tamaños de artefactos procesados son informativos y no bloqueantes.
        "bronze": layer_contract(payload["bronze"]),
        "silver": layer_contract(payload["silver"]),
        "gold": gold_contract(payload["gold"]),
        "review_manifest": normalize_manifest_contract(
            payload["review_manifest"]
        ),
    }


def compare_baselines(
    expected: dict[str, Any],
    actual: dict[str, Any],
    *,
    path: str = "baseline",
) -> None:
    assert_semantic_equal(
        baseline_contract(expected),
        baseline_contract(actual),
        path=path,
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)

    try:
        expected = load_json(args.expected)
        actual = load_json(args.actual)
        expected_period = str(expected.get("identity", {}).get("periodo", "unknown"))
        actual_period = str(actual.get("identity", {}).get("periodo", "unknown"))

        compare_baselines(
            expected,
            actual,
            path=f"periodo[{expected_period}]",
        )
    except (
        BaselineMismatchError,
        FileNotFoundError,
        json.JSONDecodeError,
        KeyError,
        RuntimeError,
        TypeError,
        ValueError,
    ) as exc:
        print("BASELINE COMPARISON: FAIL", file=sys.stderr)
        print(str(exc), file=sys.stderr)
        return 1

    print("BASELINE COMPARISON: PASS")
    print(f"Expected: {args.expected.resolve()}")
    print(f"Actual:   {args.actual.resolve()}")
    print(f"Periodo esperado: {expected_period}")
    print(f"Periodo actual:   {actual_period}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
