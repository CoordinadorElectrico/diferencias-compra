from __future__ import annotations

import csv
import math
import re
import zipfile
from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from diferencias_compra.historical.catalog import CatalogFile, canonical_sha256

CSV_SAMPLE_BYTES = 256 * 1024
CSV_ENCODINGS = ("utf-8-sig", "utf-8", "cp1252", "latin-1")
CSV_DELIMITERS = (";", ",", "\t", "|")
HEADER_SCAN_ROWS = 25
DEFAULT_MAX_SCAN_ROWS = 100_000
FORMULA_PREFIXES = ("=", "+", "-", "@")


def normalize_header(value: Any) -> str:
    text = "" if value is None else str(value)
    return re.sub(r"\s+", " ", text.strip()).casefold()


def duplicate_headers(headers: list[str]) -> list[dict[str, Any]]:
    positions: dict[str, list[int]] = {}
    for index, header in enumerate(headers, start=1):
        key = normalize_header(header)
        if key:
            positions.setdefault(key, []).append(index)
    return [
        {"normalized_name": key, "positions": value}
        for key, value in sorted(positions.items())
        if len(value) > 1
    ]


def detect_encoding(path: Path) -> tuple[str, str]:
    sample = path.read_bytes()[:CSV_SAMPLE_BYTES]
    if not sample:
        return "utf-8", "empty"
    for encoding in CSV_ENCODINGS:
        try:
            sample.decode(encoding, errors="strict")
        except UnicodeDecodeError:
            continue
        return encoding, "strict_decode"
    return "latin-1", "fallback"


def detect_delimiter(sample: str, suffix: str) -> tuple[str, str]:
    if suffix == ".tsv":
        return "\t", "suffix"
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters="".join(CSV_DELIMITERS))
        return dialect.delimiter, "sniffer"
    except csv.Error:
        counts = {delimiter: sample.count(delimiter) for delimiter in CSV_DELIMITERS}
        delimiter = max(counts, key=counts.get)
        if counts[delimiter] == 0:
            delimiter = ","
        return delimiter, "frequency_fallback"


def _parse_temporal(text: str) -> tuple[str, str] | None:
    normalized = text.strip()
    if not normalized:
        return None

    try:
        parsed_date = date.fromisoformat(normalized)
    except ValueError:
        pass
    else:
        return "date", parsed_date.isoformat()

    try:
        parsed_datetime = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        pass
    else:
        return "datetime", parsed_datetime.isoformat()

    for pattern in (
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%Y/%m/%d",
        "%d/%m/%Y %H:%M",
        "%d-%m-%Y %H:%M",
    ):
        try:
            parsed = datetime.strptime(normalized, pattern)
        except ValueError:
            continue
        if "%H" in pattern:
            return "datetime", parsed.isoformat()
        return "date", parsed.date().isoformat()
    return None


def classify_text_value(value: str) -> tuple[str, float | None, str | None]:
    text = value.strip()
    if not text:
        return "null", None, None
    lowered = text.casefold()
    if lowered in {"true", "false", "si", "sí", "no"}:
        return "boolean", None, None
    if re.fullmatch(r"[+-]?\d+", text):
        try:
            return "integer", float(int(text)), None
        except ValueError:
            pass

    numeric = text.replace(" ", "")
    if "," in numeric and "." not in numeric:
        numeric = numeric.replace(",", ".")
    try:
        number = float(numeric)
    except ValueError:
        number = math.nan
    if math.isfinite(number):
        return "number", number, None

    temporal = _parse_temporal(text)
    if temporal is not None:
        kind, normalized = temporal
        return kind, None, normalized
    return "string", None, None


def classify_excel_value(
    value: Any,
    data_type: str | None,
) -> tuple[str, float | None, str | None]:
    if value is None:
        return "null", None, None
    if data_type == "f":
        return "formula", None, None
    if isinstance(value, bool):
        return "boolean", None, None
    if isinstance(value, datetime):
        return "datetime", None, value.isoformat()
    if isinstance(value, date):
        return "date", None, value.isoformat()
    if isinstance(value, int):
        return "integer", float(value), None
    if isinstance(value, float):
        return "number", value, None
    return classify_text_value(str(value))


def _new_accumulator() -> dict[str, Any]:
    return {
        "counts": Counter(),
        "nonempty": 0,
        "min_numeric": None,
        "max_numeric": None,
        "min_temporal": None,
        "max_temporal": None,
        "min_length": None,
        "max_length": None,
    }


def _update_accumulator(
    accumulator: dict[str, Any],
    raw_value: Any,
    kind: str,
    numeric: float | None,
    temporal: str | None,
) -> None:
    accumulator["counts"][kind] += 1
    if kind == "null":
        return

    accumulator["nonempty"] += 1
    length = len(str(raw_value))
    accumulator["min_length"] = (
        length
        if accumulator["min_length"] is None
        else min(accumulator["min_length"], length)
    )
    accumulator["max_length"] = (
        length
        if accumulator["max_length"] is None
        else max(accumulator["max_length"], length)
    )

    if numeric is not None:
        accumulator["min_numeric"] = (
            numeric
            if accumulator["min_numeric"] is None
            else min(accumulator["min_numeric"], numeric)
        )
        accumulator["max_numeric"] = (
            numeric
            if accumulator["max_numeric"] is None
            else max(accumulator["max_numeric"], numeric)
        )

    if temporal is not None:
        accumulator["min_temporal"] = (
            temporal
            if accumulator["min_temporal"] is None
            else min(accumulator["min_temporal"], temporal)
        )
        accumulator["max_temporal"] = (
            temporal
            if accumulator["max_temporal"] is None
            else max(accumulator["max_temporal"], temporal)
        )


def _inferred_type(counts: Counter[str]) -> str:
    meaningful = {key for key, value in counts.items() if value > 0 and key != "null"}
    if not meaningful:
        return "null"
    if meaningful <= {"integer"}:
        return "integer"
    if meaningful <= {"integer", "number"}:
        return "number"
    if len(meaningful) == 1:
        return next(iter(meaningful))
    return "mixed"


def _finalize_accumulator(
    name: str,
    position: int,
    accumulator: dict[str, Any],
) -> dict[str, Any]:
    counts: Counter[str] = accumulator["counts"]
    return {
        "position": position,
        "name": name,
        "normalized_name": normalize_header(name),
        "inferred_type": _inferred_type(counts),
        "type_counts": dict(sorted(counts.items())),
        "nonempty": accumulator["nonempty"],
        "min_numeric": accumulator["min_numeric"],
        "max_numeric": accumulator["max_numeric"],
        "min_temporal": accumulator["min_temporal"],
        "max_temporal": accumulator["max_temporal"],
        "min_length": accumulator["min_length"],
        "max_length": accumulator["max_length"],
    }


def _formula_like(value: str) -> bool:
    stripped = value.lstrip()
    if not stripped or not stripped.startswith(FORMULA_PREFIXES):
        return False
    if stripped[0] in {"+", "-"}:
        kind, _, _ = classify_text_value(stripped)
        return kind not in {"integer", "number"}
    return True


def inspect_csv(path: Path, suffix: str, max_scan_rows: int) -> dict[str, Any]:
    encoding, encoding_method = detect_encoding(path)
    sample = path.read_bytes()[:CSV_SAMPLE_BYTES].decode(encoding, errors="replace")
    delimiter, delimiter_method = detect_delimiter(sample, suffix)

    headers: list[str] = []
    accumulators: list[dict[str, Any]] = []
    row_count = 0
    empty_rows = 0
    ragged_rows = 0
    formula_like_cells = 0
    scan_complete = True

    with path.open("r", encoding=encoding, errors="strict", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        try:
            raw_headers = next(reader)
        except StopIteration:
            raw_headers = []

        headers = [str(value) for value in raw_headers]
        accumulators = [_new_accumulator() for _ in headers]

        for row in reader:
            row_count += 1
            if max_scan_rows > 0 and row_count > max_scan_rows:
                row_count -= 1
                scan_complete = False
                break
            if not any(str(value).strip() for value in row):
                empty_rows += 1
            if len(row) != len(headers):
                ragged_rows += 1
            if len(row) > len(accumulators):
                accumulators.extend(
                    _new_accumulator() for _ in range(len(row) - len(accumulators))
                )

            padded_row = [*row, *("" for _ in range(len(accumulators) - len(row)))]
            for index, value in enumerate(padded_row):
                if _formula_like(value):
                    formula_like_cells += 1
                kind, numeric, temporal = classify_text_value(value)
                _update_accumulator(
                    accumulators[index],
                    value,
                    kind,
                    numeric,
                    temporal,
                )

    effective_headers = headers.copy()
    while len(effective_headers) < len(accumulators):
        effective_headers.append(f"__extra_column_{len(effective_headers) + 1}")

    columns = [
        _finalize_accumulator(name, index, accumulator)
        for index, (name, accumulator) in enumerate(
            zip(effective_headers, accumulators, strict=True),
            start=1,
        )
    ]
    structure = {
        "format": "delimited_text",
        "encoding": encoding,
        "encoding_detection": encoding_method,
        "delimiter": delimiter,
        "delimiter_detection": delimiter_method,
        "header_row": 1 if headers else None,
        "headers": effective_headers,
        "duplicate_headers": duplicate_headers(effective_headers),
        "column_count": len(effective_headers),
        "row_count_scanned": row_count,
        "scan_complete": scan_complete,
        "empty_rows": empty_rows,
        "ragged_rows": ragged_rows,
        "formula_like_cells": formula_like_cells,
        "columns": columns,
    }
    structure["schema_sha256"] = canonical_sha256(
        {
            "format": structure["format"],
            "encoding": structure["encoding"],
            "delimiter": structure["delimiter"],
            "headers": structure["headers"],
            "columns": [
                {
                    "position": item["position"],
                    "normalized_name": item["normalized_name"],
                    "inferred_type": item["inferred_type"],
                }
                for item in columns
            ],
        }
    )
    return structure


def _header_candidate(
    rows: list[list[Any]],
) -> tuple[int | None, list[str], list[dict[str, Any]]]:
    candidates: list[tuple[tuple[int, int, int], int, list[str]]] = []
    for row_number, row in enumerate(rows, start=1):
        rendered = ["" if value is None else str(value).strip() for value in row]
        nonempty = sum(bool(value) for value in rendered)
        text_cells = sum(
            bool(value) and not value.replace(".", "", 1).isdigit()
            for value in rendered
        )
        unique = len({value.casefold() for value in rendered if value})
        if nonempty > 0:
            candidates.append(((nonempty, text_cells, unique), row_number, rendered))

    if not candidates:
        return None, [], []

    _, row_number, headers = max(candidates, key=lambda item: (item[0], -item[1]))
    candidate_payload = [
        {
            "row": number,
            "nonempty": score[0],
            "text_cells": score[1],
            "unique_nonempty": score[2],
        }
        for score, number, _ in candidates
    ]
    return row_number, headers, candidate_payload


def inspect_xlsx(path: Path, max_scan_rows: int) -> dict[str, Any]:
    workbook = load_workbook(
        filename=path,
        read_only=True,
        data_only=False,
        keep_links=False,
    )
    sheets: list[dict[str, Any]] = []
    try:
        for worksheet in workbook.worksheets:
            preview_rows = [
                list(row)
                for row in worksheet.iter_rows(
                    min_row=1,
                    max_row=HEADER_SCAN_ROWS,
                    values_only=True,
                )
            ]
            header_row, headers, header_candidates = _header_candidate(preview_rows)
            column_count = max(len(headers), int(worksheet.max_column or 0))
            headers.extend("" for _ in range(column_count - len(headers)))
            accumulators = [_new_accumulator() for _ in range(column_count)]
            formula_cells = 0
            nonempty_rows = 0
            scanned_rows = 0
            scan_complete = True

            start_row = (header_row or 0) + 1
            for row in worksheet.iter_rows(min_row=max(start_row, 1)):
                scanned_rows += 1
                if max_scan_rows > 0 and scanned_rows > max_scan_rows:
                    scanned_rows -= 1
                    scan_complete = False
                    break
                row_has_value = False
                for index, cell in enumerate(row):
                    if index >= len(accumulators):
                        accumulators.append(_new_accumulator())
                        headers.append("")
                    if cell.value is not None:
                        row_has_value = True
                    kind, numeric, temporal = classify_excel_value(
                        cell.value,
                        cell.data_type,
                    )
                    if kind == "formula":
                        formula_cells += 1
                    _update_accumulator(
                        accumulators[index],
                        cell.value,
                        kind,
                        numeric,
                        temporal,
                    )
                if row_has_value:
                    nonempty_rows += 1

            columns = [
                _finalize_accumulator(name, index, accumulator)
                for index, (name, accumulator) in enumerate(
                    zip(headers, accumulators, strict=True),
                    start=1,
                )
            ]
            sheet = {
                "title": worksheet.title,
                "state": worksheet.sheet_state,
                "max_row_declared": int(worksheet.max_row or 0),
                "max_column_declared": int(worksheet.max_column or 0),
                "header_row_candidate": header_row,
                "header_candidates": header_candidates,
                "headers": headers,
                "duplicate_headers": duplicate_headers(headers),
                "column_count": len(headers),
                "row_count_scanned": scanned_rows,
                "nonempty_rows_scanned": nonempty_rows,
                "scan_complete": scan_complete,
                "formula_cells": formula_cells,
                "columns": columns,
            }
            sheet["schema_sha256"] = canonical_sha256(
                {
                    "title": sheet["title"],
                    "header_row_candidate": header_row,
                    "headers": headers,
                    "columns": [
                        {
                            "position": item["position"],
                            "normalized_name": item["normalized_name"],
                            "inferred_type": item["inferred_type"],
                        }
                        for item in columns
                    ],
                }
            )
            sheets.append(sheet)
    finally:
        workbook.close()

    structure = {
        "format": "xlsx_workbook",
        "sheet_count": len(sheets),
        "sheets": sheets,
    }
    structure["schema_sha256"] = canonical_sha256(
        [
            {
                "title": sheet["title"],
                "schema_sha256": sheet["schema_sha256"],
            }
            for sheet in sheets
        ]
    )
    return structure


def inspect_catalog_file(
    item: CatalogFile,
    max_scan_rows: int = DEFAULT_MAX_SCAN_ROWS,
) -> dict[str, Any]:
    base = {
        "source_id": item.source_id,
        "logical_path": item.logical_path,
        "suffix": item.suffix,
        "size_bytes": item.size_bytes,
        "content_sha256": item.sha256,
        "supported": item.supported,
        "empty": item.empty,
    }
    if item.empty:
        return {**base, "status": "empty", "structure": None}
    if not item.supported:
        return {**base, "status": "unsupported", "structure": None}

    try:
        if item.suffix in {".csv", ".txt", ".tsv"}:
            structure = inspect_csv(item.path, item.suffix, max_scan_rows)
        elif item.suffix in {".xlsx", ".xlsm"}:
            structure = inspect_xlsx(item.path, max_scan_rows)
        else:
            return {**base, "status": "unsupported", "structure": None}
    except (
        OSError,
        UnicodeError,
        csv.Error,
        ValueError,
        KeyError,
        zipfile.BadZipFile,
        InvalidFileException,
    ) as exc:
        return {
            **base,
            "status": "error",
            "error_type": type(exc).__name__,
            "error": str(exc),
            "structure": None,
        }

    return {**base, "status": "ok", "structure": structure}


def inspect_files(
    files: Iterable[CatalogFile],
    max_scan_rows: int = DEFAULT_MAX_SCAN_ROWS,
) -> list[dict[str, Any]]:
    return [
        inspect_catalog_file(item, max_scan_rows=max_scan_rows)
        for item in files
    ]
