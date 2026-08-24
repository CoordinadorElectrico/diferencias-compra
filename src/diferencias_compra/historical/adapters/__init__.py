"""Adapters de fuentes históricas hacia contratos canónicos versionados."""

from diferencias_compra.historical.adapters.base import HistoricalAdapterError
from diferencias_compra.historical.adapters.pre_plabacom_15m import (
    PRE_PLABACOM_15M_ADAPTER_ID,
    PRE_PLABACOM_15M_METHODOLOGY_ID,
    PrePlabacom15mRequest,
    PrePlabacom15mResult,
    normalize_pre_plabacom_15m,
)
from diferencias_compra.historical.adapters.pre_plabacom_hourly import (
    PRE_PLABACOM_HOURLY_ADAPTER_ID,
    PRE_PLABACOM_HOURLY_METHODOLOGY_ID,
    PRE_PLABACOM_HOURLY_PIPELINE_ID,
    PRE_PLABACOM_HOURLY_REGIME_ID,
    PrePlabacomHourlyRequest,
    PrePlabacomHourlyResult,
    normalize_pre_plabacom_hourly,
)

__all__ = [
    "PRE_PLABACOM_15M_ADAPTER_ID",
    "PRE_PLABACOM_15M_METHODOLOGY_ID",
    "PRE_PLABACOM_HOURLY_ADAPTER_ID",
    "PRE_PLABACOM_HOURLY_METHODOLOGY_ID",
    "PRE_PLABACOM_HOURLY_PIPELINE_ID",
    "PRE_PLABACOM_HOURLY_REGIME_ID",
    "HistoricalAdapterError",
    "PrePlabacom15mRequest",
    "PrePlabacom15mResult",
    "PrePlabacomHourlyRequest",
    "PrePlabacomHourlyResult",
    "normalize_pre_plabacom_15m",
    "normalize_pre_plabacom_hourly",
]
