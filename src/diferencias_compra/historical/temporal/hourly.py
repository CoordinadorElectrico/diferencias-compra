from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict
from typing import Any

from diferencias_compra.historical.temporal.models import (
    CanonicalHourlyBalanceRecord,
    CanonicalHourlyCmgLookupRecord,
    HourlyClockEvent,
    HourlySourceDimension,
    HourlyTemporalCheck,
    HourlyTemporalError,
    HourlyTemporalEvidence,
    HourlyTemporalGridReport,
    HourlyTemporalInterval,
    HourlyTemporalKey,
)


class HourlyTemporalGridPolicy:
    """Valida grillas horarias observadas sin remuestrear ni inferir fronteras."""

    RESOLUTION_MINUTES = 60

    def validate(
        self,
        intervals: tuple[HourlyTemporalInterval, ...],
        *,
        evidence: HourlyTemporalEvidence,
        balance_records: tuple[CanonicalHourlyBalanceRecord, ...] = (),
        cmg_records: tuple[CanonicalHourlyCmgLookupRecord, ...] = (),
        allowed_lookup_source_fields: frozenset[str] = frozenset(),
    ) -> HourlyTemporalGridReport:
        if not intervals:
            raise HourlyTemporalError("La grilla horaria no contiene intervalos.")

        checks: list[HourlyTemporalCheck] = []
        keys = tuple(interval.key for interval in intervals)
        periodos = {key.periodo for key in keys}
        if periodos != {evidence.periodo}:
            raise HourlyTemporalError(
                "La grilla debe contener un único período igual al de la evidencia; "
                f"observados={sorted(periodos)}, evidencia={evidence.periodo}."
            )
        checks.append(
            HourlyTemporalCheck(
                name="temporal.periodo",
                status="PASS",
                message="Todos los intervalos pertenecen al período observado.",
                details={"periodo": evidence.periodo},
            )
        )

        ordinals = tuple(key.intervalo_ordinal for key in keys)
        expected_ordinals = tuple(
            range(
                evidence.expected_first_ordinal,
                evidence.expected_last_ordinal + 1,
            )
        )
        if len(ordinals) != len(set(ordinals)):
            duplicates = sorted(
                ordinal
                for ordinal, count in Counter(ordinals).items()
                if count > 1
            )
            raise HourlyTemporalError(
                f"Existen ordinales horarios duplicados: {duplicates[:20]}."
            )
        if ordinals != tuple(sorted(ordinals)):
            raise HourlyTemporalError(
                "Los intervalos horarios deben llegar en orden operacional ascendente."
            )
        if ordinals != expected_ordinals:
            missing = sorted(set(expected_ordinals) - set(ordinals))
            extra = sorted(set(ordinals) - set(expected_ordinals))
            raise HourlyTemporalError(
                "La cobertura ordinal no coincide con la evidencia: "
                f"missing={missing[:20]}, extra={extra[:20]}."
            )
        if len(intervals) != evidence.expected_interval_count:
            raise HourlyTemporalError(
                "Cantidad de intervalos distinta de la evidencia: "
                f"observada={len(intervals)}, "
                f"esperada={evidence.expected_interval_count}."
            )
        checks.append(
            HourlyTemporalCheck(
                name="temporal.ordinales",
                status="PASS",
                message="Ordinales únicos, ordenados y contiguos.",
                details={
                    "first": ordinals[0],
                    "last": ordinals[-1],
                    "count": len(ordinals),
                },
            )
        )

        invalid_durations = [
            interval.key.intervalo_ordinal
            for interval in intervals
            if interval.duration_minutes != self.RESOLUTION_MINUTES
        ]
        if invalid_durations:
            raise HourlyTemporalError(
                "Existen intervalos cuya duración no es 60 minutos: "
                f"{invalid_durations[:20]}."
            )
        checks.append(
            HourlyTemporalCheck(
                name="temporal.duracion",
                status="PASS",
                message="Todos los intervalos conservan resolución horaria auténtica.",
                details={"resolution_minutes": self.RESOLUTION_MINUTES},
            )
        )

        repeated_count, hour_25_count, observed_civil_keys = self._civil_profile(
            intervals
        )
        omitted = tuple(evidence.expected_omitted_civil_keys)
        zero_placeholders = tuple(evidence.expected_zero_placeholder_ordinals)
        observed_omitted = tuple(
            key for key in omitted if key not in observed_civil_keys
        )
        unexpectedly_present = tuple(
            key for key in omitted if key in observed_civil_keys
        )
        if repeated_count != evidence.expected_repeated_civil_key_count:
            raise HourlyTemporalError(
                "Cantidad de claves civiles repetidas distinta de la evidencia: "
                f"observada={repeated_count}, "
                f"esperada={evidence.expected_repeated_civil_key_count}."
            )
        if hour_25_count != evidence.expected_hour_25_count:
            raise HourlyTemporalError(
                "Cantidad de intervalos Hora=25 distinta de la evidencia: "
                f"observada={hour_25_count}, "
                f"esperada={evidence.expected_hour_25_count}."
            )
        if unexpectedly_present:
            raise HourlyTemporalError(
                "La grilla contiene claves civiles que la evidencia declara omitidas: "
                f"{unexpectedly_present}."
            )
        if observed_omitted != omitted:
            raise HourlyTemporalError(
                "No fue posible comprobar todas las omisiones civiles declaradas."
            )
        self._validate_event_semantics(
            evidence=evidence,
            repeated_count=repeated_count,
            hour_25_count=hour_25_count,
            omitted_count=len(omitted),
            zero_placeholder_count=len(zero_placeholders),
        )
        checks.append(
            HourlyTemporalCheck(
                name="temporal.calendario_civil",
                status="PASS",
                message=(
                    "La evidencia civil y los placeholders operacionales se "
                    "preservan sin convertirse en llave económica."
                ),
                details={
                    "event_kind": evidence.event_kind.value,
                    "repeated_civil_key_count": repeated_count,
                    "hour_25_count": hour_25_count,
                    "omitted_civil_keys": list(omitted),
                    "zero_placeholder_ordinals": list(zero_placeholders),
                },
            )
        )

        grid_keys = set(keys)
        energy_sum = self._validate_balance(
            balance_records,
            grid_keys=grid_keys,
            evidence=evidence,
        )
        if balance_records:
            checks.append(
                HourlyTemporalCheck(
                    name="balance.cobertura_y_energia",
                    status="PASS",
                    message=(
                        "El balance cubre la grilla y conserva la energía horaria "
                        "observada."
                    ),
                    details={
                        "records": len(balance_records),
                        "energy_sum_kwh": energy_sum,
                    },
                )
            )

        cmg_partition_count = self._validate_cmg(
            cmg_records,
            grid_keys=grid_keys,
            allowed_lookup_source_fields=allowed_lookup_source_fields,
        )
        self._validate_zero_placeholders(
            balance_records=balance_records,
            cmg_records=cmg_records,
            evidence=evidence,
        )
        if zero_placeholders:
            checks.append(
                HourlyTemporalCheck(
                    name="temporal.clock_forward_placeholder",
                    status="PASS",
                    message=(
                        "El adelanto de reloj conserva el ordinal observado "
                        "como placeholder económico cero."
                    ),
                    details={"ordinals": list(zero_placeholders)},
                )
            )
        if cmg_records:
            checks.append(
                HourlyTemporalCheck(
                    name="cmg.lookup_cobertura",
                    status="PASS",
                    message=(
                        "Cada partición CMg observada contiene una única fila por "
                        "intervalo horario."
                    ),
                    details={
                        "records": len(cmg_records),
                        "partitions": cmg_partition_count,
                    },
                )
            )

        checks.append(
            HourlyTemporalCheck(
                name="temporal.sin_remuestreo",
                status="PASS",
                message=(
                    "La política valida la grilla sin agregar, interpolar ni crear "
                    "intervalos."
                ),
                details={
                    "input_record_count": len(intervals),
                    "output_record_count": len(intervals),
                },
            )
        )

        return HourlyTemporalGridReport(
            status="PASS",
            periodo=evidence.periodo,
            event_kind=evidence.event_kind.value,
            resolution_minutes=self.RESOLUTION_MINUTES,
            interval_count=len(intervals),
            first_ordinal=ordinals[0],
            last_ordinal=ordinals[-1],
            repeated_civil_key_count=repeated_count,
            hour_25_count=hour_25_count,
            omitted_civil_key_count=len(omitted),
            zero_placeholder_count=len(zero_placeholders),
            balance_record_count=len(balance_records),
            cmg_record_count=len(cmg_records),
            cmg_partition_count=cmg_partition_count,
            input_record_count=len(intervals),
            output_record_count=len(intervals),
            energy_sum_kwh=energy_sum,
            checks=tuple(checks),
        )

    @staticmethod
    def report_payload(report: HourlyTemporalGridReport) -> dict[str, Any]:
        """Serializa el informe sin incorporar datos fuente."""
        return asdict(report)

    @staticmethod
    def _civil_profile(
        intervals: tuple[HourlyTemporalInterval, ...],
    ) -> tuple[int, int, set[str]]:
        civil_keys = [
            interval.civil_timestamp_key
            for interval in intervals
            if interval.civil_timestamp_key is not None
        ]
        repeated_count = sum(
            count - 1
            for count in Counter(civil_keys).values()
            if count > 1
        )
        hour_25_count = sum(interval.civil_hour == 25 for interval in intervals)
        return repeated_count, hour_25_count, set(civil_keys)

    @staticmethod
    def _validate_event_semantics(
        *,
        evidence: HourlyTemporalEvidence,
        repeated_count: int,
        hour_25_count: int,
        omitted_count: int,
        zero_placeholder_count: int,
    ) -> None:
        if evidence.event_kind is HourlyClockEvent.NORMAL:
            if repeated_count or hour_25_count or omitted_count or zero_placeholder_count:
                raise HourlyTemporalError(
                    "Un mes normal no puede declarar eventos DST ni placeholders."
                )
            return
        if evidence.event_kind is HourlyClockEvent.CLOCK_BACK:
            if repeated_count + hour_25_count == 0:
                raise HourlyTemporalError(
                    "El retraso de reloj debe conservar una repetición observada "
                    "o una Hora=25."
                )
            if omitted_count:
                raise HourlyTemporalError(
                    "El retraso de reloj no puede declararse como omisión civil."
                )
            if zero_placeholder_count:
                raise HourlyTemporalError(
                    "El retraso de reloj no usa placeholders de adelanto."
                )
            return
        if evidence.event_kind is HourlyClockEvent.CLOCK_FORWARD:
            if omitted_count:
                raise HourlyTemporalError(
                    "El régimen horario histórico no elimina el ordinal del adelanto; "
                    "lo conserva como placeholder cero."
                )
            if zero_placeholder_count == 0:
                raise HourlyTemporalError(
                    "El adelanto de reloj requiere al menos un placeholder cero "
                    "respaldado por evidencia."
                )
            if repeated_count or hour_25_count:
                raise HourlyTemporalError(
                    "El adelanto de reloj no puede contener repeticiones ni Hora=25."
                )

    @staticmethod
    def _validate_balance(
        records: tuple[CanonicalHourlyBalanceRecord, ...],
        *,
        grid_keys: set[HourlyTemporalKey],
        evidence: HourlyTemporalEvidence,
    ) -> float | None:
        if not records:
            if evidence.expected_energy_sum_kwh is not None:
                raise HourlyTemporalError(
                    "La evidencia exige conservación de energía, pero no se "
                    "proporcionaron registros de balance."
                )
            return None

        observed_keys = {record.temporal_key for record in records}
        missing = sorted(
            grid_keys - observed_keys,
            key=lambda key: key.intervalo_ordinal,
        )
        extra = sorted(
            observed_keys - grid_keys,
            key=lambda key: (key.periodo, key.intervalo_ordinal),
        )
        if missing or extra:
            raise HourlyTemporalError(
                "La cobertura temporal del balance no coincide con la grilla: "
                f"missing={[key.intervalo_ordinal for key in missing[:20]]}, "
                f"extra={[(key.periodo, key.intervalo_ordinal) for key in extra[:20]]}."
            )

        energy_sum = sum(float(record.energia_intervalo_kwh) for record in records)
        if evidence.expected_energy_sum_kwh is not None:
            delta = abs(energy_sum - float(evidence.expected_energy_sum_kwh))
            if delta > evidence.energy_abs_tolerance_kwh:
                raise HourlyTemporalError(
                    "La energía horaria no se conservó respecto de la evidencia: "
                    f"observada={energy_sum}, "
                    f"esperada={evidence.expected_energy_sum_kwh}, delta={delta}."
                )
        return energy_sum

    @staticmethod
    def _validate_zero_placeholders(
        *,
        balance_records: tuple[CanonicalHourlyBalanceRecord, ...],
        cmg_records: tuple[CanonicalHourlyCmgLookupRecord, ...],
        evidence: HourlyTemporalEvidence,
    ) -> None:
        ordinals = tuple(evidence.expected_zero_placeholder_ordinals)
        if not ordinals:
            return
        if not balance_records or not cmg_records:
            raise HourlyTemporalError(
                "La evidencia de placeholder cero requiere balance y lookup CMg."
            )

        tolerance = 1e-12
        for ordinal in ordinals:
            balance_rows = [
                record
                for record in balance_records
                if record.temporal_key.periodo == evidence.periodo
                and record.temporal_key.intervalo_ordinal == ordinal
            ]
            if not balance_rows:
                raise HourlyTemporalError(
                    f"Falta balance para placeholder horario ordinal={ordinal}."
                )
            invalid_balance = [
                record
                for record in balance_rows
                if abs(float(record.energia_intervalo_kwh)) > tolerance
                or abs(float(record.cmg_retiro_clp_kwh)) > tolerance
                or abs(float(record.valor_intervalo_clp)) > tolerance
            ]
            if invalid_balance:
                raise HourlyTemporalError(
                    "El placeholder de adelanto debe conservar energía, CMg de "
                    f"retiro y valorización en cero; ordinal={ordinal}."
                )

            cmg_rows = [
                record
                for record in cmg_records
                if record.temporal_key.periodo == evidence.periodo
                and record.temporal_key.intervalo_ordinal == ordinal
            ]
            if not cmg_rows:
                raise HourlyTemporalError(
                    f"Falta lookup CMg para placeholder horario ordinal={ordinal}."
                )
            if any(abs(float(record.cmg_clp_kwh)) > tolerance for record in cmg_rows):
                raise HourlyTemporalError(
                    "El placeholder de adelanto debe conservar CMg de compra en "
                    f"cero; ordinal={ordinal}."
                )

    @staticmethod
    def _dimension_partition(
        dimensions: tuple[HourlySourceDimension, ...],
        *,
        allowed_lookup_source_fields: frozenset[str],
    ) -> tuple[tuple[str, str, str], ...]:
        names = [dimension.name.casefold() for dimension in dimensions]
        if len(names) != len(set(names)):
            raise HourlyTemporalError(
                "Una partición CMg contiene nombres de dimensión duplicados."
            )
        for dimension in dimensions:
            if dimension.source_field not in allowed_lookup_source_fields:
                raise HourlyTemporalError(
                    "La dimensión CMg no está respaldada por el contrato Access: "
                    f"name={dimension.name!r}, "
                    f"source_field={dimension.source_field!r}."
                )
        return tuple(
            sorted(
                (
                    dimension.name,
                    dimension.source_field,
                    dimension.value,
                )
                for dimension in dimensions
            )
        )

    def _validate_cmg(
        self,
        records: tuple[CanonicalHourlyCmgLookupRecord, ...],
        *,
        grid_keys: set[HourlyTemporalKey],
        allowed_lookup_source_fields: frozenset[str],
    ) -> int:
        if not records:
            return 0
        if not allowed_lookup_source_fields:
            raise HourlyTemporalError(
                "Se proporcionó lookup CMg sin declarar campos Access permitidos."
            )

        partitions: dict[
            tuple[tuple[str, str, str], ...],
            list[HourlyTemporalKey],
        ] = defaultdict(list)
        for record in records:
            partition = self._dimension_partition(
                record.lookup_dimensions,
                allowed_lookup_source_fields=allowed_lookup_source_fields,
            )
            partitions[partition].append(record.temporal_key)

        for partition, keys in partitions.items():
            duplicates = sorted(
                key.intervalo_ordinal
                for key, count in Counter(keys).items()
                if count > 1
            )
            if duplicates:
                raise HourlyTemporalError(
                    "El lookup CMg contiene llaves duplicadas dentro de una "
                    f"partición: partition={partition}, duplicates={duplicates[:20]}."
                )
            observed = set(keys)
            missing = sorted(
                grid_keys - observed,
                key=lambda key: key.intervalo_ordinal,
            )
            extra = sorted(
                observed - grid_keys,
                key=lambda key: (key.periodo, key.intervalo_ordinal),
            )
            if missing or extra:
                raise HourlyTemporalError(
                    "La cobertura CMg no coincide con la grilla para la partición "
                    f"{partition}: "
                    f"missing={[key.intervalo_ordinal for key in missing[:20]]}, "
                    f"extra={[(key.periodo, key.intervalo_ordinal) for key in extra[:20]]}."
                )

        return len(partitions)
