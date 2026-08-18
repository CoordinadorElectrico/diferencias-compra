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
    aliases: tuple[str, ...] = ()

    @classmethod
    def from_mapping(cls, payload: dict[str, Any]) -> ContractField:
        name = str(payload.get("name", "")).strip()
        if not name:
            raise HistoricalContractError("Contract field without name.")

        semantic = str(payload.get("semantic", "")).strip()
        if not semantic:
            raise HistoricalContractError(
                f"Field {name!r} without semantic description."
            )

        aliases_raw = payload.get("aliases", [])
        if aliases_raw is None:
            aliases_raw = []
        if not isinstance(aliases_raw, list):
            raise HistoricalContractError(
                f"Field {name!r} aliases must be a list."
            )

        aliases = tuple(
            str(alias).strip()
            for alias in aliases_raw
            if str(alias).strip()
        )
        if len({alias.casefold() for alias in aliases}) != len(aliases):
            raise HistoricalContractError(
                f"Field {name!r} contains duplicate aliases."
            )
        if name.casefold() in {alias.casefold() for alias in aliases}:
            raise HistoricalContractError(
                f"Field {name!r} repeats its primary name as alias."
            )

        unit_raw = payload.get("unit")
        canonical_raw = payload.get("canonical_name")

        return cls(
            name=name,
            required=bool(payload.get("required", False)),
            unit=None if unit_raw is None else str(unit_raw),
            semantic=semantic,
            canonical_name=None if canonical_raw is None else str(canonical_raw),
            aliases=aliases,
        )

    @property
    def accepted_names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


@dataclass(frozen=True, slots=True)
class ContractValidationReport:
    contract_id: str
    missing_required: tuple[str, ...]
    unknown_fields: tuple[str, ...]
    ambiguous_fields: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return (
            not self.missing_required
            and not self.unknown_fields
            and not self.ambiguous_fields
        )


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
            raise HistoricalContractError(
                "Only historical schema_version=1 is supported."
            )

        contract_id = str(payload.get("contract_id", "")).strip()
        if not contract_id:
            raise HistoricalContractError("Contract without contract_id.")

        fields_payload = payload.get("fields")
        if not isinstance(fields_payload, list) or not fields_payload:
            raise HistoricalContractError(
                f"Contract {contract_id!r} has no fields."
            )

        fields = tuple(
            ContractField.from_mapping(item)
            for item in fields_payload
        )

        physical_names = [
            name.casefold()
            for field in fields
            for name in field.accepted_names
        ]
        if len(physical_names) != len(set(physical_names)):
            raise HistoricalContractError(
                f"Contract {contract_id!r} contains duplicate physical "
                "field names or aliases."
            )

        key_roles_payload = payload.get("key_roles", {})
        if not isinstance(key_roles_payload, dict):
            raise HistoricalContractError(
                f"Contract {contract_id!r} has invalid key_roles."
            )

        key_roles = {
            str(key): tuple(str(value) for value in values)
            for key, values in key_roles_payload.items()
        }

        column_matching = str(payload.get("column_matching", "exact"))
        if column_matching not in {"exact", "case_insensitive"}:
            raise HistoricalContractError(
                f"Contract {contract_id!r} uses unsupported "
                f"column_matching={column_matching!r}."
            )

        provenance = payload.get("provenance", {})
        if not isinstance(provenance, dict) or not provenance:
            raise HistoricalContractError(
                f"Contract {contract_id!r} has no provenance."
            )

        compatibility = payload.get("compatibility", {})
        if not isinstance(compatibility, dict):
            raise HistoricalContractError(
                f"Contract {contract_id!r} has invalid compatibility."
            )

        regime_raw = payload.get("regime_id")
        resolution_raw = payload.get("resolution_minutes")
        valuation_raw = payload.get("valuation_rule")

        contract = cls(
            schema_version=1,
            contract_id=contract_id,
            kind=str(payload.get("kind", "")).strip(),
            role=str(payload.get("role", "")).strip(),
            regime_id=None if regime_raw is None else str(regime_raw),
            resolution_minutes=(
                None if resolution_raw is None else int(resolution_raw)
            ),
            exhaustive_source_schema=bool(
                payload.get("exhaustive_source_schema", False)
            ),
            column_matching=column_matching,
            fields=fields,
            key_roles=key_roles,
            provenance=provenance,
            valuation_rule=(
                None if valuation_raw is None else str(valuation_raw)
            ),
            compatibility=compatibility,
        )
        contract._validate_invariants()
        return contract

    def _validate_invariants(self) -> None:
        if self.kind not in {"canonical", "source"}:
            raise HistoricalContractError(
                f"Contract {self.contract_id!r} has unsupported "
                f"kind={self.kind!r}."
            )
        if not self.role:
            raise HistoricalContractError(
                f"Contract {self.contract_id!r} has no role."
            )
        if self.kind == "source":
            if not self.regime_id:
                raise HistoricalContractError(
                    f"Source contract {self.contract_id!r} has no regime_id."
                )
            if self.resolution_minutes not in {15, 60}:
                raise HistoricalContractError(
                    f"Source contract {self.contract_id!r} has invalid "
                    "resolution_minutes."
                )

        field_names = {field.name.casefold() for field in self.fields}
        for role, fields in self.key_roles.items():
            if not role.strip():
                raise HistoricalContractError(
                    f"Contract {self.contract_id!r} contains an empty key role."
                )
            unknown = [
                field
                for field in fields
                if field.casefold() not in field_names
            ]
            if unknown:
                raise HistoricalContractError(
                    f"Contract {self.contract_id!r} key role {role!r} "
                    f"references unknown fields: {unknown}."
                )

        evidence = self.provenance.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise HistoricalContractError(
                f"Contract {self.contract_id!r} provenance has no "
                "evidence list."
            )

        sha = str(
            self.provenance.get("evidence_package_sha256", "")
        )
        if (
            len(sha) != 64
            or any(
                char not in "0123456789abcdef"
                for char in sha.casefold()
            )
        ):
            raise HistoricalContractError(
                f"Contract {self.contract_id!r} has invalid "
                "evidence_package_sha256."
            )

        supplemental = self.provenance.get("supplemental_evidence", [])
        if supplemental is None:
            supplemental = []
        if not isinstance(supplemental, list):
            raise HistoricalContractError(
                f"Contract {self.contract_id!r} has invalid "
                "supplemental_evidence."
            )

        for item in supplemental:
            if not isinstance(item, dict):
                raise HistoricalContractError(
                    f"Contract {self.contract_id!r} contains invalid "
                    "supplemental evidence."
                )
            artifact = str(item.get("artifact", "")).strip()
            digest = str(item.get("sha256", "")).strip()
            if not artifact:
                raise HistoricalContractError(
                    f"Contract {self.contract_id!r} supplemental evidence "
                    "has no artifact."
                )
            if (
                len(digest) != 64
                or any(
                    char not in "0123456789abcdef"
                    for char in digest.casefold()
                )
            ):
                raise HistoricalContractError(
                    f"Contract {self.contract_id!r} supplemental evidence "
                    f"{artifact!r} has invalid sha256."
                )

    def _matches(self, actual: str, expected: str) -> bool:
        if self.column_matching == "case_insensitive":
            return actual.casefold() == expected.casefold()
        return actual == expected

    @property
    def required_field_names(self) -> tuple[str, ...]:
        return tuple(
            field.name
            for field in self.fields
            if field.required
        )

    @property
    def optional_field_names(self) -> tuple[str, ...]:
        return tuple(
            field.name
            for field in self.fields
            if not field.required
        )

    @property
    def accepted_field_names(self) -> tuple[str, ...]:
        return tuple(
            name
            for field in self.fields
            for name in field.accepted_names
        )

    @property
    def canonical_mapping(self) -> dict[str, str]:
        return {
            field.name: field.canonical_name
            for field in self.fields
            if field.canonical_name is not None
        }

    def resolve_columns(
        self,
        columns: list[str] | tuple[str, ...] | set[str],
        *,
        required_only: bool = False,
    ) -> dict[str, str]:
        actual_columns = tuple(str(column) for column in columns)
        result: dict[str, str] = {}

        for field in self.fields:
            if required_only and not field.required:
                continue

            matches = [
                actual
                for actual in actual_columns
                if any(
                    self._matches(actual, accepted)
                    for accepted in field.accepted_names
                )
            ]

            if len(matches) > 1:
                raise HistoricalContractError(
                    f"Contract {self.contract_id!r} field {field.name!r} "
                    f"is ambiguous in source columns: {matches}."
                )
            if len(matches) == 1:
                result[field.name] = matches[0]
                continue
            if field.required:
                raise HistoricalContractError(
                    f"Contract {self.contract_id!r} is missing required "
                    f"field {field.name!r}; accepted physical names are "
                    f"{field.accepted_names}."
                )

        return result

    def validate_columns(
        self,
        columns: list[str] | tuple[str, ...] | set[str],
        *,
        reject_unknown: bool | None = None,
    ) -> ContractValidationReport:
        reject = (
            self.exhaustive_source_schema
            if reject_unknown is None
            else reject_unknown
        )
        actual_columns = tuple(str(column) for column in columns)

        missing: list[str] = []
        ambiguous: list[str] = []

        for field in self.fields:
            matches = [
                actual
                for actual in actual_columns
                if any(
                    self._matches(actual, accepted)
                    for accepted in field.accepted_names
                )
            ]
            if field.required and not matches:
                missing.append(field.name)
            if len(matches) > 1:
                ambiguous.append(
                    f"{field.name}: {', '.join(matches)}"
                )

        known = self.accepted_field_names
        unknown = tuple(
            sorted(
                column
                for column in actual_columns
                if not any(
                    self._matches(column, accepted)
                    for accepted in known
                )
            )
        )
        if not reject:
            unknown = ()

        return ContractValidationReport(
            contract_id=self.contract_id,
            missing_required=tuple(missing),
            unknown_fields=unknown,
            ambiguous_fields=tuple(ambiguous),
        )


class HistoricalContractRegistry:
    def __init__(
        self,
        contracts: dict[str, HistoricalDataContract],
    ) -> None:
        if not contracts:
            raise HistoricalContractError(
                "Historical contract registry is empty."
            )
        self._contracts = dict(contracts)
        self._validate_cross_contracts()

    @classmethod
    def from_project(
        cls,
        root: Path,
    ) -> HistoricalContractRegistry:
        schema_dir = root / "config" / "historical" / "schemas"
        if not schema_dir.is_dir():
            raise HistoricalContractError(
                f"Historical schema directory not found: {schema_dir}"
            )

        contracts: dict[str, HistoricalDataContract] = {}
        for path in sorted(schema_dir.glob("*.yml")):
            payload = yaml.safe_load(
                path.read_text(encoding="utf-8")
            )
            if not isinstance(payload, dict):
                raise HistoricalContractError(
                    f"Invalid YAML root in {path}."
                )
            contract = HistoricalDataContract.from_mapping(payload)
            if contract.contract_id in contracts:
                raise HistoricalContractError(
                    "Duplicate historical contract_id="
                    f"{contract.contract_id!r}."
                )
            contracts[contract.contract_id] = contract

        return cls(contracts)

    def _validate_cross_contracts(self) -> None:
        canonical = self.get("canonical_interval_v1")
        canonical_names = {
            field.name
            for field in canonical.fields
        }

        for contract in self._contracts.values():
            if contract.kind != "source":
                continue
            unknown_targets = sorted(
                set(contract.canonical_mapping.values())
                - canonical_names
            )
            if unknown_targets:
                raise HistoricalContractError(
                    f"Contract {contract.contract_id!r} maps to unknown "
                    f"canonical fields: {unknown_targets}."
                )

    def get(self, contract_id: str) -> HistoricalDataContract:
        try:
            return self._contracts[contract_id]
        except KeyError as exc:
            raise HistoricalContractError(
                f"Unknown historical contract_id={contract_id!r}."
            ) from exc

    def all(self) -> tuple[HistoricalDataContract, ...]:
        return tuple(
            self._contracts[key]
            for key in sorted(self._contracts)
        )
