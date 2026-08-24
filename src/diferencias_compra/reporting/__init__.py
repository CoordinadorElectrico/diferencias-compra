"""Reporting multi-régimen resuelto desde manifests de cálculo."""

from diferencias_compra.reporting.providers import (
    CurrentResultProvider,
    Historical15mResultProvider,
    HistoricalHourlyResultProvider,
    ResultProviderError,
    provider_for_manifest,
)

__all__ = [
    "CurrentResultProvider",
    "Historical15mResultProvider",
    "HistoricalHourlyResultProvider",
    "ResultProviderError",
    "provider_for_manifest",
]
