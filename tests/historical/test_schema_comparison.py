from __future__ import annotations

from typing import Any

from diferencias_compra.historical.discovery import compare_schema_payloads


def _payload(periodo: str, columns: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "artifact_type": "historical_schema_fingerprints",
        "periodo": periodo,
        "semantic_sha256": periodo,
        "files": [
            {
                "logical_path": "balance.csv",
                "status": "ok",
                "structure": {
                    "format": "delimited_text",
                    "schema_sha256": "-".join(name for name, _ in columns),
                    "columns": [
                        {
                            "position": index,
                            "name": name,
                            "normalized_name": name.casefold(),
                            "inferred_type": kind,
                        }
                        for index, (name, kind) in enumerate(columns, start=1)
                    ],
                },
            }
        ],
    }


def test_compare_schema_payloads_identifies_change() -> None:
    left = _payload("202406", [("Fecha", "date"), ("Valor", "number")])
    right = _payload("202407", [("Fecha", "date"), ("Energia", "number")])

    result = compare_schema_payloads(left, right)

    assert result["summary"]["paired_files"] == 1
    assert result["summary"]["changed_schemas"] == 1
    comparison = result["comparisons"][0]
    assert comparison["schema_equal"] is False
    assert comparison["left_structure"]["columns"][1]["name"] == "Valor"
    assert comparison["right_structure"]["columns"][1]["name"] == "Energia"


def test_single_file_payloads_are_compared_even_when_names_differ() -> None:
    left = _payload("202406", [("Fecha", "date"), ("Valor", "number")])
    right = _payload("202407", [("Fecha", "date"), ("Valor", "number")])
    right["files"][0]["logical_path"] = "balance_nuevo.csv"

    result = compare_schema_payloads(left, right)

    assert result["summary"]["paired_files"] == 1
    comparison = result["comparisons"][0]
    assert comparison["left_logical_path"] == "balance.csv"
    assert comparison["right_logical_path"] == "balance_nuevo.csv"
