from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import polars as pl

from diferencias_compra.historical.calculation.models import (
    HistoricalCalculationError,
)

OVERLAY_RELATIVE_DIR = Path(
    "config/historical/mappings/pre_plabacom_15m"
)
REQUIRED_COLUMNS = (
    "nombre_barra_balance",
    "tension_balance",
    "punto_retiro_armo",
)


def _bar_key_expr(column: str) -> pl.Expr:
    return (
        pl.col(column)
        .cast(pl.Utf8, strict=False)
        .fill_null("")
        .str.strip_chars()
        .str.replace_all(r"\s+", " ")
        .str.to_uppercase()
    )


def _tension_key_expr(column: str) -> pl.Expr:
    return (
        pl.col(column)
        .cast(pl.Utf8, strict=False)
        .fill_null("")
        .str.strip_chars()
        .str.replace_all(",", ".")
        .str.replace_all(r"\.0$", "")
    )


def _normalize_point(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).casefold()


def _overlay_path(workspace_root: Path, semester: str) -> Path:
    return (
        workspace_root
        / OVERLAY_RELATIVE_DIR
        / f"{semester}_barra_balance_a_punto_retiro_armo.csv"
    )


def apply_balance_mapping_overlay(
    workspace_root: Path,
    *,
    semester: str,
) -> dict[str, Any]:
    overlay_path = _overlay_path(workspace_root, semester)
    target_path = (
        workspace_root
        / "data"
        / "bronze"
        / "semestral"
        / semester
        / "mapping_barra_balance_a_punto_retiro_armo.parquet"
    )
    fr_path = (
        workspace_root
        / "data"
        / "bronze"
        / "semestral"
        / semester
        / "factores_referenciacion_long.parquet"
    )

    if not overlay_path.is_file():
        return {
            "status": "not_configured",
            "semester": semester,
            "overlay": str(overlay_path),
            "target": str(target_path),
            "rows_added": 0,
        }
    if not target_path.is_file():
        raise HistoricalCalculationError(
            "No existe mapping bronze base para aplicar overlay histórico: "
            f"{target_path}"
        )
    if not fr_path.is_file():
        raise HistoricalCalculationError(
            "No existen factores de referenciación para validar overlay histórico: "
            f"{fr_path}"
        )

    overlay = pl.read_csv(
        overlay_path,
        separator=";",
        encoding="utf8",
        infer_schema_length=100,
    )
    missing_columns = [
        column for column in REQUIRED_COLUMNS if column not in overlay.columns
    ]
    if missing_columns:
        raise HistoricalCalculationError(
            "Overlay histórico de mapping incompleto. "
            f"Faltan columnas: {missing_columns}."
        )
    if overlay.height == 0:
        raise HistoricalCalculationError(
            f"Overlay histórico de mapping vacío: {overlay_path}"
        )

    overlay = overlay.select(list(REQUIRED_COLUMNS)).with_columns(
        _bar_key_expr("nombre_barra_balance").alias("_bar_key"),
        _tension_key_expr("tension_balance").alias("_tension_key"),
        pl.col("punto_retiro_armo")
        .cast(pl.Utf8, strict=False)
        .fill_null("")
        .str.strip_chars(),
    )
    empty = overlay.filter(
        (pl.col("_bar_key") == "")
        | (pl.col("_tension_key") == "")
        | (pl.col("punto_retiro_armo") == "")
    )
    if empty.height:
        raise HistoricalCalculationError(
            "Overlay histórico contiene campos obligatorios vacíos: "
            f"{empty.to_dicts()}"
        )

    duplicates = (
        overlay.group_by(["_bar_key", "_tension_key"])
        .agg(pl.len().alias("rows"))
        .filter(pl.col("rows") > 1)
    )
    if duplicates.height:
        raise HistoricalCalculationError(
            "Overlay histórico contiene llaves barra/tensión duplicadas: "
            f"{duplicates.to_dicts()}"
        )

    base = pl.read_parquet(target_path)
    base_keys = base.with_columns(
        _bar_key_expr("nombre_barra_balance").alias("_bar_key"),
        _tension_key_expr("tension_balance").alias("_tension_key"),
    ).select(["_bar_key", "_tension_key", "punto_retiro_armo"])

    conflicts = overlay.join(
        base_keys,
        on=["_bar_key", "_tension_key"],
        how="inner",
        suffix="_base",
    ).filter(
        pl.col("punto_retiro_armo").str.strip_chars().str.to_lowercase()
        != pl.col("punto_retiro_armo_base")
        .cast(pl.Utf8, strict=False)
        .fill_null("")
        .str.strip_chars()
        .str.to_lowercase()
    )
    if conflicts.height:
        raise HistoricalCalculationError(
            "Overlay histórico contradice una llave ya definida en el mapping "
            f"compartido: {conflicts.to_dicts()}"
        )

    already_present = overlay.join(
        base_keys,
        on=["_bar_key", "_tension_key"],
        how="semi",
    )
    additions = overlay.join(
        base_keys,
        on=["_bar_key", "_tension_key"],
        how="anti",
    )

    fr_points = {
        _normalize_point(str(value))
        for value in (
            pl.read_parquet(fr_path)
            .select("punto_retiro_armo")
            .drop_nulls()
            .unique()
            .to_series()
            .to_list()
        )
    }
    invalid_points = sorted(
        {
            str(value)
            for value in additions["punto_retiro_armo"].to_list()
            if _normalize_point(str(value)) not in fr_points
        }
    )
    if invalid_points:
        raise HistoricalCalculationError(
            "Overlay histórico referencia puntos de retiro inexistentes en FR "
            f"{semester}: {invalid_points}"
        )

    if additions.height:
        metadata_rows = []
        relative_overlay = overlay_path.relative_to(workspace_root).as_posix()
        for index, row in enumerate(additions.to_dicts(), start=2):
            metadata_rows.append(
                {
                    "semestre": semester,
                    "nombre_barra_balance": row["nombre_barra_balance"],
                    "tension_balance": row["tension_balance"],
                    "punto_retiro_armo": row["punto_retiro_armo"],
                    "archivo_origen": relative_overlay,
                    "fila_origen": index,
                    "run_id": "pre_plabacom_15m_mapping_overlay_v1",
                    "loaded_at": None,
                }
            )
        additions_frame = pl.DataFrame(metadata_rows)
        for column, dtype in base.schema.items():
            if column not in additions_frame.columns:
                additions_frame = additions_frame.with_columns(
                    pl.lit(None).cast(dtype).alias(column)
                )
            else:
                additions_frame = additions_frame.with_columns(
                    pl.col(column).cast(dtype, strict=False)
                )
        additions_frame = additions_frame.select(base.columns)
        merged = pl.concat([base, additions_frame], how="vertical")

        temp_path = target_path.with_suffix(".overlay.tmp.parquet")
        merged.write_parquet(temp_path, compression="zstd")
        temp_path.replace(target_path)
    else:
        merged = base

    return {
        "status": "applied",
        "semester": semester,
        "overlay": str(overlay_path),
        "target": str(target_path),
        "base_rows": base.height,
        "overlay_rows": overlay.height,
        "rows_already_present": already_present.height,
        "rows_added": additions.height,
        "final_rows": merged.height,
        "keys_added": additions.select(
            [
                "nombre_barra_balance",
                "tension_balance",
                "punto_retiro_armo",
            ]
        ).to_dicts(),
    }
