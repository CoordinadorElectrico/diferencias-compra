from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class HistoricalContractError(ValueError):
    """Raised when a historical contract is invalid or cannot be loaded."""


@dataclass(frozen=True, slots=True)
class ContractField:
    name: str
    required: bool
    unit: str | None
    semantic: str
    canonical_name: str | None = None

    @classmethod
    def from_mapping(cls, payload: dict[str, Any]) -> ContractField:
        name = str(payload.get("name", "")).strip()
        if not name:
            raise HistoricalContractError("Contract field without name.")

        semantic = str(payload.get("semantic", "")).strip()
        if not semantic:
            raise HistoricalContractError(f"Field {name!r} without semantic description.")

        unit_raw = payload.get("unit")
        canonical_raw = payload.get("canonical_name")

        return cls(
            name=name,
            required=bool(payload.get("required", False)),
            unit=None if unit_raw is None else str(unit_raw),
            semantic=semantic,
            canonical_name=None if canonical_raw is None else str(canonical_raw),
        )


@dataclass(frozen=True, slots=True)
class ContractValidationReport:
    contract_id: str
    missing_required: tuple[str, ...]
    unknown_fields: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.missing_required and not self.unknown_fields


@dataclass(frozen=True, slots=True)
class HistoricalDataContract:
    schema_version: int
    contract_id: str
    kind: str
    role: str
    regime_id: str | None
    resolution_minutes: int | None
    exhaustive_source_schema: bool
    column_matching: str
    fields: tuple[ContractField, ...]
    key_roles: dict[str, tuple[str, ...]]
    provenance: dict[str, Any]
    valuation_rule: str | None
    compatibility: dict[str, Any]

    @classmethod
    def from_mapping(cls, payload: dict[str, Any]) -> HistoricalDataContract:
        if int(payload.get("schema_version", 0)) != 1:
            raise HistoricalContractError("Only historical schema_version=1 is supported.")

        contract_id = str(payload.get("contract_id", "")).strip()
        if not contract_id:
            raise HistoricalContractError("Contract without contract_id.")

        fields_payload = payload.get("fields")
        if not isinstance(fields_payload, list) or not fields_payload:
            raise HistoricalContractError(f"Contract {contract_id!r} has no fields.")

        fields = tuple(ContractField.from_mapping(item) for item in fields_payload)
        names = [field.name.casefold() for field in fields]
        if len(names) != len(set(names)):
            raise HistoricalContractError(f"Contract {contract_id!r} contains duplicate fields.")

        key_roles_payload = payload.get("key_roles", {})
        if not isinstance(key_roles_payload, dict):
            raise HistoricalContractError(f"Contract {contract_id!r} has invalid key_roles.")

        key_roles = {
            str(key): tuple(str(value) for value in values)
            for key, values in key_roles_payload.items()
        }

        column_matching = str(payload.get("column_matching", "exact"))
        if column_matching not in {"exact", "case_insensitive"}:
            raise HistoricalContractError(
                f"Contract {contract_id!r} uses unsupported column_matching={column_matching!r}."
            )

        provenance = payload.get("provenance", {})
        if not isinstance(provenance, dict) or not provenance:
            raise HistoricalContractError(f"Contract {contract_id!r} has no provenance.")

        compatibility = payload.get("compatibility", {})
        if not isinstance(compatibility, dict):
            raise HistoricalContractError(f"Contract {contract_id!r} has invalid compatibility.")

        regime_raw = payload.get("regime_id")
        resolution_raw = payload.get("resolution_minutes")
        valuation_raw = payload.get("valuation_rule")

        contract = cls(
            schema_version=1,
            contract_id=contract_id,
            kind=str(payload.get("kind", "")).strip(),
            role=str(payload.get("role", "")).strip(),
            regime_id=None if regime_raw is None else str(regime_raw),
            resolution_minutes=None if resolution_raw is None else int(resolution_raw),
            exhaustive_source_schema=bool(payload.get("exhaustive_source_schema", False)),
            column_matching=column_matching,
            fields=fields,
            key_roles=key_roles,
            provenance=provenance,
            valuation_rule=None if valuation_raw is None else str(valuation_raw),
            compatibility=compatibility,
        )
        contract._validate_invariants()
        return contract

    def _validate_invariants(self) -> None:
        if self.kind not in {"canonical", "source"}:
            raise HistoricalContractError(
                f"Contract {self.contract_id!r} has unsupported kind={self.kind!r}."
            )
        if not self.role:
            raise HistoricalContractError(f"Contract {self.contract_id!r} has no role.")
        if self.kind == "source":
            if not self.regime_id:
                raise HistoricalContractError(
                    f"Source contract {self.contract_id!r} has no regime_id."
                )
            if self.resolution_minutes not in {15, 60}:
                raise HistoricalContractError(
                    f"Source contract {self.contract_id!r} has invalid resolution_minutes."
                )

        field_names = {field.name.casefold() for field in self.fields}
        for role, fields in self.key_roles.items():
            if not role.strip():
                raise HistoricalContractError(
                    f"Contract {self.contract_id!r} contains an empty key role."
                )
            unknown = [field for field in fields if field.casefold() not in field_names]
            if unknown:
                raise HistoricalContractError(
                    f"Contract {self.contract_id!r} key role {role!r} references unknown "
                    f"fields: {unknown}."
                )

        evidence = self.provenance.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise HistoricalContractError(
                f"Contract {self.contract_id!r} provenance has no evidence list."
            )
        sha = str(self.provenance.get("evidence_package_sha256", ""))
        if len(sha) != 64 or any(ch not in "0123456789abcdef" for ch in sha.casefold()):
            raise HistoricalContractError(
                f"Contract {self.contract_id!r} has invalid evidence_package_sha256."
            )

    @property
    def required_field_names(self) -> tuple[str, ...]:
        return tuple(field.name for field in self.fields if field.required)

    @property
    def optional_field_names(self) -> tuple[str, ...]:
        return tuple(field.name for field in self.fields if not field.required)

    @property
    def canonical_mapping(self) -> dict[str, str]:
        return {
            field.name: field.canonical_name
            for field in self.fields
            if field.canonical_name is not None
        }

    def validate_columns(
        self,
        columns: list[str] | tuple[str, ...] | set[str],
        *,
        reject_unknown: bool | None = None,
    ) -> ContractValidationReport:
        reject = self.exhaustive_source_schema if reject_unknown is None else reject_unknown

        if self.column_matching == "case_insensitive":
            received = {column.casefold(): column for column in columns}
            missing = tuple(
                field.name
                for field in self.fields
                if field.required and field.name.casefold() not in received
            )
            known = {field.name.casefold() for field in self.fields}
            unknown = tuple(
                sorted(column for column in columns if column.casefold() not in known)
            )
        else:
            received_exact = set(columns)
            missing = tuple(
                field.name
                for field in self.fields
                if field.required and field.name not in received_exact
            )
            known_exact = {field.name for field in self.fields}
            unknown = tuple(sorted(received_exact - known_exact))

        if not reject:
            unknown = ()

        return ContractValidationReport(
            contract_id=self.contract_id,
            missing_required=missing,
            unknown_fields=unknown,
        )


class HistoricalContractRegistry:
    def __init__(self, contracts: dict[str, HistoricalDataContract]) -> None:
        if not contracts:
            raise HistoricalContractError("Historical contract registry is empty.")
        self._contracts = dict(contracts)
        self._validate_cross_contracts()

    @classmethod
    def from_project(cls, root: Path) -> HistoricalContractRegistry:
        schema_dir = root / "config" / "historical" / "schemas"
        if not schema_dir.is_dir():
            raise HistoricalContractError(f"Historical schema directory not found: {schema_dir}")

        contracts: dict[str, HistoricalDataContract] = {}
        for path in sorted(schema_dir.glob("*.yml")):
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise HistoricalContractError(f"Invalid YAML root in {path}.")
            contract = HistoricalDataContract.from_mapping(payload)
            if contract.contract_id in contracts:
                raise HistoricalContractError(
                    f"Duplicate historical contract_id={contract.contract_id!r}."
                )
            contracts[contract.contract_id] = contract

        return cls(contracts)

    def _validate_cross_contracts(self) -> None:
        canonical = self.get("canonical_interval_v1")
        canonical_names = {field.name for field in canonical.fields}

        for contract in self._contracts.values():
            if contract.kind != "source":
                continue
            unknown_targets = sorted(set(contract.canonical_mapping.values()) - canonical_names)
            if unknown_targets:
                raise HistoricalContractError(
                    f"Contract {contract.contract_id!r} maps to unknown canonical fields: "
                    f"{unknown_targets}."
                )

    def get(self, contract_id: str) -> HistoricalDataContract:
        try:
            return self._contracts[contract_id]
        except KeyError as exc:
            raise HistoricalContractError(
                f"Unknown historical contract_id={contract_id!r}."
            ) from exc

    def all(self) -> tuple[HistoricalDataContract, ...]:
        return tuple(self._contracts[key] for key in sorted(self._contracts))
