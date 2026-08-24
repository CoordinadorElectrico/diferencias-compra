from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any


DEFAULT_PERIODS = ("202505", "202509", "202512", "202604", "202606")
MANIFEST_NAMES = {
    "bronze": "bronze_period_builder_{periodo}.json",
    "silver": "silver_periodo_{periodo}.json",
    "gold": "gold_builder_{periodo}.json",
    "reports": "reports_builder_{periodo}.json",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Captura tiempos informativos del baseline PLABACOM desde manifests existentes."
    )
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--periodo", action="append", dest="periodos")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("tests/regression/plabacom/performance_baseline.json"),
    )
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise RuntimeError(f"Manifest inválido: {path}")
    return payload


def latest_manifest(root: Path, periodo: str, filename: str) -> Path:
    year = periodo[:4]
    run_root = root / "runs" / year / periodo
    matches = list(run_root.glob(f"run_*/manifest/{filename}"))
    if not matches:
        raise FileNotFoundError(
            f"No se encontró manifest {filename} bajo {run_root}"
        )
    return max(matches, key=lambda path: path.stat().st_mtime_ns)


def relative(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def stage_payload(root: Path, periodo: str, stage: str, filename: str) -> dict[str, Any]:
    path = latest_manifest(root, periodo, filename.format(periodo=periodo))
    payload = load_json(path)
    result: dict[str, Any] = {
        "manifest": relative(root, path),
        "elapsed_seconds": payload.get("elapsed_seconds"),
    }
    stages = payload.get("stages") or payload.get("steps")
    if isinstance(stages, list):
        normalized = []
        for item in stages:
            if not isinstance(item, dict):
                continue
            normalized.append(
                {
                    "name": item.get("name") or item.get("stage"),
                    "status": item.get("status"),
                    "elapsed_seconds": item.get("elapsed_seconds"),
                }
            )
        if normalized:
            result["sub_stages"] = normalized
    return result


def main() -> int:
    args = parse_args()
    root = args.root.resolve()
    periodos = tuple(args.periodos or DEFAULT_PERIODS)
    output = args.output
    if not output.is_absolute():
        output = root / output
    output = output.resolve()

    if output.exists() and not args.overwrite:
        raise FileExistsError(
            f"El baseline de rendimiento ya existe: {output}. Use --overwrite solo tras revisión explícita."
        )

    result: dict[str, Any] = {
        "schema_version": 1,
        "captured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "blocking": False,
        "note": (
            "Referencia informativa. Los tiempos dependen del equipo y no son una puerta de merge por sí solos."
        ),
        "periods": {},
    }

    for periodo in periodos:
        period_payload: dict[str, Any] = {}
        for stage, filename in MANIFEST_NAMES.items():
            period_payload[stage] = stage_payload(root, periodo, stage, filename)
        result["periods"][periodo] = period_payload

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Baseline de rendimiento capturado: {relative(root, output)}")
    for periodo in periodos:
        values = result["periods"][periodo]
        print(
            periodo,
            " | ".join(
                f"{stage}={values[stage].get('elapsed_seconds')}s"
                for stage in MANIFEST_NAMES
            ),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
