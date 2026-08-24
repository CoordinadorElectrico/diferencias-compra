from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest


ROOT = Path(__file__).resolve().parents[3]
CAPTURE_SCRIPT = ROOT / "tests" / "regression" / "plabacom" / "capture_baseline.py"


def _load_capture_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "difcompra_capture_baseline_logical_path_test_target",
        CAPTURE_SCRIPT,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


capture = _load_capture_module()


def test_logical_input_path_preserves_worktree_relative_path(tmp_path: Path) -> None:
    root = tmp_path / "baseline-worktree"
    logical = root / "data" / "raw" / "monthly" / "2026" / "202604" / "input.csv"

    assert capture.logical_input_path(root, logical) == (
        "data/raw/monthly/2026/202604/input.csv"
    )


def test_add_file_fingerprint_keeps_logical_path_when_resolved_target_is_external(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "baseline-worktree"
    candidate = root / "data" / "raw" / "monthly" / "2026" / "202604" / "input.csv"
    external = tmp_path / "original-data" / "202604" / "input.csv"
    external.parent.mkdir(parents=True)
    external.write_text("contenido", encoding="utf-8")

    original_resolve = Path.resolve

    def fake_resolve(self: Path, *args, **kwargs):
        if self == candidate:
            return external
        return original_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    monkeypatch.setattr(capture, "sha256_file", lambda _: "a" * 64)

    result: list[dict[str, object]] = []
    capture.add_file_fingerprint(
        root=root,
        logical_name="period.inputs.balance_norte",
        path=candidate,
        result=result,
    )

    assert result[0]["path"] == "data/raw/monthly/2026/202604/input.csv"
    assert result[0]["size_bytes"] == len("contenido".encode("utf-8"))
    assert result[0]["sha256"] == "a" * 64
