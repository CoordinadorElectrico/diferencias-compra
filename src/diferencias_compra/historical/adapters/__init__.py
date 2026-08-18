"""Adapters de fuentes históricas hacia contratos canónicos versionados."""

from diferencias_compra.historical.adapters.base import HistoricalAdapterError
from diferencias_compra.historical.adapters.pre_plabacom_15m import (
    PRE_PLABACOM_15M_ADAPTER_ID,
    PRE_PLABACOM_15M_METHODOLOGY_ID,
    PrePlabacom15mRequest,
    PrePlabacom15mResult,
    normalize_pre_plabacom_15m,
)

__all__ = [
    "PRE_PLABACOM_15M_ADAPTER_ID",
    "PRE_PLABACOM_15M_METHODOLOGY_ID",
    "HistoricalAdapterError",
    "PrePlabacom15mRequest",
    "PrePlabacom15mResult",
    "normalize_pre_plabacom_15m",
]
