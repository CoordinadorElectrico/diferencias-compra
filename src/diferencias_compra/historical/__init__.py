"""Descubrimiento no invasivo de antecedentes históricos."""

from diferencias_compra.historical.catalog import (
    HISTORICAL_DISCOVERY_SCHEMA_VERSION,
    HistoricalDiscoveryError,
    build_catalog,
    inventory_payload,
)
from diferencias_compra.historical.discovery import (
    DiscoveryResult,
    SchemaComparisonError,
    compare_schema_files,
    compare_schema_payloads,
    run_discovery,
    run_fingerprint,
    run_inventory,
)

__all__ = [
    "HISTORICAL_DISCOVERY_SCHEMA_VERSION",
    "DiscoveryResult",
    "HistoricalDiscoveryError",
    "SchemaComparisonError",
    "build_catalog",
    "compare_schema_files",
    "compare_schema_payloads",
    "inventory_payload",
    "run_discovery",
    "run_fingerprint",
    "run_inventory",
]
