"""Tests for the shared OCR service protocol module (ticket 310, S-0).

Covers: every recorded fixture parses and round-trips; unknown keys, wrong types, and
length mismatches (lines vs confidences vs boxes) are rejected; ``options_hash`` is
stable and order-independent; confidences stay in 0..1; and the module imports with
ONLY the Python standard library (proven twice: a subprocess import with every
non-stdlib import blocked, plus an AST scan of its import statements).
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from voice_agent.rag import ocr_protocol as op

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "ocr_service_v1"
MODULE_PATH = REPO_ROOT / "src" / "voice_agent" / "rag" / "ocr_protocol.py"

HEALTH_FIXTURE = "health_ok"
OCR_FIXTURES = ("ocr_tess_ok", "ocr_rapid_boxes_ok")
ERROR_FIXTURES: tuple[tuple[str, str], ...] = (
    ("err_400", "bad_options"),
    ("err_401", "unauthorized"),
    ("err_413", "image_too_large"),
    ("err_422", "unknown_engine"),
    ("err_429", "queue_full"),
    ("err_503", "engine_unavailable"),
    ("err_504", "engine_timeout"),
)
ALL_FIXTURES = (HEALTH_FIXTURE, *OCR_FIXTURES, *(name for name, _ in ERROR_FIXTURES))


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text())


def _fields(cls: type) -> frozenset[str]:
    return frozenset(field.name for field in dataclasses.fields(cls))


def _mutate(name: str, **changes: Any) -> dict[str, Any]:
    data = copy.deepcopy(_load(name))
    data.update(changes)
    return data


# ------------------------------------------------------------------- fixtures


def test_fixture_directory_has_exactly_the_contracted_cases() -> None:
    names = {path.stem for path in FIXTURE_DIR.glob("*.json")}
    assert names == set(ALL_FIXTURES)


def test_fixture_keysets_match_contract() -> None:
    assert set(_load(HEALTH_FIXTURE)) == _fields(op.HealthResponse)
    for name in OCR_FIXTURES:
        assert set(_load(name)) == _fields(op.OcrResponse)
    for name, _ in ERROR_FIXTURES:
        assert set(_load(name)) == _fields(op.ErrorResponse)


@pytest.mark.parametrize("name", (HEALTH_FIXTURE, *OCR_FIXTURES))
def test_success_fixture_parses_and_roundtrips(name: str) -> None:
    parsed = (
        op.parse_health(_load(name))
        if name == HEALTH_FIXTURE
        else op.parse_ocr_response(_load(name))
    )
    reparsed = (
        op.parse_health(parsed.to_json())
        if name == HEALTH_FIXTURE
        else op.parse_ocr_response(parsed.to_json())
    )
    assert reparsed == parsed


@pytest.mark.parametrize(("name", "code"), ERROR_FIXTURES)
def test_error_fixture_parses_and_roundtrips(name: str, code: str) -> None:
    err = op.parse_error(_load(name))
    assert err.error == code
    assert op.parse_error(err.to_json()) == err


def test_error_fixtures_retry_after_semantics() -> None:
    for name, _ in ERROR_FIXTURES:
        err = op.parse_error(_load(name))
        if name in ("err_429", "err_503"):
            assert err.retry_after_s is not None and 0 < err.retry_after_s <= op.MAX_RETRY_AFTER_S
        else:
            assert err.retry_after_s is None


@pytest.mark.parametrize("name", OCR_FIXTURES)
def test_ocr_fixture_invariants(name: str) -> None:
    resp = op.parse_ocr_response(_load(name))
    assert len(resp.lines) == len(resp.confidences) == len(resp.boxes)
    assert resp.engine_version.startswith(f"{resp.engine}-")
    assert all(0.0 <= c <= 1.0 for c in resp.confidences)
    assert 0.0 <= resp.mean_confidence <= 1.0
    for x0, y0, x1, y1 in resp.boxes:
        assert 0 <= x0 < x1 <= resp.width
        assert 0 <= y0 < y1 <= resp.height
    assert 1 <= resp.width <= op.MAX_SIDE_PX
    assert 1 <= resp.height <= op.MAX_SIDE_PX
    assert resp.width * resp.height <= op.MAX_PIXELS


def test_health_fixture_matches_pinned_constants() -> None:
    health = op.parse_health(_load(HEALTH_FIXTURE))
    assert (health.physical_cores, health.logical_cpus) == (4, 8)
    assert health.core_budget == op.CORE_BUDGET
    assert health.max_image_bytes == op.MAX_IMAGE_BYTES
    assert health.max_side_px == op.MAX_SIDE_PX
    assert health.max_pixels == op.MAX_PIXELS
    assert health.max_queued == op.MAX_QUEUED
    assert health.max_queue_wait_s == op.MAX_QUEUE_WAIT_S
    assert set(health.engines) == set(op.ENGINES)
    assert health.engines["tesseract"].core_cost == 1
    assert health.engines["rapidocr"].core_cost == 2
    # each engine alone may saturate the budget (4*1 and 2*2), never exceed it
    for eh in health.engines.values():
        assert eh.slots * eh.core_cost <= health.core_budget


# ------------------------------------------------------------ rejection rules


def test_unknown_keys_rejected() -> None:
    health = _mutate(HEALTH_FIXTURE, bogus=True)
    with pytest.raises(op.ProtocolError):
        op.parse_health(health)

    ocr = _mutate("ocr_tess_ok", return_boxes=True)  # the draft's deleted knob
    with pytest.raises(op.ProtocolError):
        op.parse_ocr_response(ocr)

    err = _mutate("err_400", status=400)
    with pytest.raises(op.ProtocolError):
        op.parse_error(err)

    with pytest.raises(op.ProtocolError):
        op.parse_options({"psm": 3, "bogus": 1})


@pytest.mark.parametrize(
    ("name", "changes", "parse"),
    [
        ("ocr_tess_ok", {"confidences": ["high"]}, op.parse_ocr_response),
        ("ocr_tess_ok", {"lines": "not a list"}, op.parse_ocr_response),
        ("ocr_tess_ok", {"boxes": [[1, 2, 3]]}, op.parse_ocr_response),
        ("ocr_tess_ok", {"boxes": [[1.5, 2, 3, 4]]}, op.parse_ocr_response),
        ("ocr_tess_ok", {"engine": "gemini"}, op.parse_ocr_response),
        ("ocr_tess_ok", {"engine_version": "5.5.4"}, op.parse_ocr_response),
        ("ocr_tess_ok", {"image_sha256": "xyz"}, op.parse_ocr_response),
        ("ocr_tess_ok", {"mean_confidence": 1.2}, op.parse_ocr_response),
        ("health_ok", {"ok": "true"}, op.parse_health),
        ("health_ok", {"physical_cores": "4"}, op.parse_health),
        ("health_ok", {"uptime_s": -1}, op.parse_health),
        ("health_ok", {"engines": {"tesseract": {"available": True}}}, op.parse_health),
        ("err_400", {"detail": 42}, op.parse_error),
        ("err_400", {"error": "made_up_code"}, op.parse_error),
        ("err_400", {"retry_after_s": "soon"}, op.parse_error),
        ("err_400", {"retry_after_s": 0}, op.parse_error),
        ("err_400", {"retry_after_s": 3600}, op.parse_error),
    ],
)
def test_wrong_types_and_values_rejected(
    name: str, changes: dict[str, Any], parse: Callable[[dict[str, Any]], object]
) -> None:
    with pytest.raises(op.ProtocolError):
        parse(_mutate(name, **changes))


def test_error_missing_retry_after_s_rejected() -> None:
    data = _load("err_400")
    del data["retry_after_s"]
    with pytest.raises(op.ProtocolError):
        op.parse_error(data)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d.__setitem__("confidences", d["confidences"][:-1]),
        lambda d: d.__setitem__("confidences", d["confidences"] + [0.9]),
        lambda d: d.__setitem__("boxes", d["boxes"][:-1]),
        lambda d: d.__setitem__("boxes", d["boxes"] + [[1, 2, 3, 4]]),
    ],
)
def test_length_mismatches_rejected(mutation: Callable[[dict[str, Any]], None]) -> None:
    data = _load("ocr_tess_ok")
    mutation(data)
    with pytest.raises(op.ProtocolError):
        op.parse_ocr_response(data)


def test_engine_version_must_be_composite_and_matching() -> None:
    data = _mutate("ocr_tess_ok", engine_version="5.5.4")  # bare version: the draft's shape
    with pytest.raises(op.ProtocolError):
        op.parse_ocr_response(data)
    data = _mutate(
        "ocr_tess_ok",
        engine_version="rapidocr-3.10.0/PP-OCRv6_det_small+rec_small-e5f6a7b8",
    )
    with pytest.raises(op.ProtocolError):  # rapidocr's version on a tesseract response
        op.parse_ocr_response(data)


def test_image_bounds_enforced() -> None:
    with pytest.raises(op.ProtocolError):
        op.parse_ocr_response(_mutate("ocr_tess_ok", width=6001))
    data = _mutate("ocr_tess_ok", width=6000, height=6000)  # 36 Mpx > 25 Mpx cap
    with pytest.raises(op.ProtocolError):
        op.parse_ocr_response(data)


def test_health_constant_drift_rejected() -> None:
    with pytest.raises(op.ProtocolError):
        op.parse_health(_mutate(HEALTH_FIXTURE, max_pixels=30_000_000))
    with pytest.raises(op.ProtocolError):
        op.parse_health(_mutate(HEALTH_FIXTURE, version="1.0"))
    data = _load(HEALTH_FIXTURE)
    del data["logical_cpus"]
    with pytest.raises(op.ProtocolError):
        op.parse_health(data)
    with pytest.raises(op.ProtocolError):
        op.parse_health(_mutate(HEALTH_FIXTURE, logical_cpus=2))  # < physical_cores


# -------------------------------------------------------------------- options


def test_options_defaults() -> None:
    opts = op.parse_options(None)
    assert opts == op.OcrOptions()
    assert opts.psm == 3
    assert opts.dpi_hint == 200
    assert opts.limit_side_len == 960
    assert opts.limit_type == "max"
    assert opts.lang == "eng"


def test_options_json_roundtrip() -> None:
    opts = op.OcrOptions(psm=6, dpi_hint=300, limit_side_len=736, limit_type="min")
    assert op.parse_options(opts.to_json()) == opts


@pytest.mark.parametrize(
    "payload",
    [
        {"psm": 14},
        {"psm": -1},
        {"psm": "3"},
        {"psm": True},
        {"dpi_hint": 71},
        {"dpi_hint": 601},
        {"limit_side_len": 255},
        {"limit_side_len": 4097},
        {"limit_type": "avg"},
        {"lang": "ENG"},
        {"lang": "eng; rm -rf /"},
        {"lang": "eng\n"},
        {"lang": "fra"},  # matches the regex but is not in LANG_ALLOWLIST
        {"lang": "eng+fra"},  # matches the regex but is not in LANG_ALLOWLIST
        {"bogus": 1},
    ],
)
def test_options_validation_rejects(payload: dict[str, Any]) -> None:
    with pytest.raises(op.ProtocolError):
        op.parse_options(payload)


def test_options_direct_construction_validates() -> None:
    with pytest.raises(op.ProtocolError):
        op.OcrOptions(psm=99)
    with pytest.raises(op.ProtocolError):
        op.OcrOptions(lang="fra")


def test_options_hash_stable_and_order_independent() -> None:
    direct = op.options_hash(op.OcrOptions())
    assert op.options_hash(op.OcrOptions()) == direct
    shuffled = json.dumps(
        {"lang": "eng", "limit_type": "max", "psm": 3, "limit_side_len": 960, "dpi_hint": 200}
    )
    assert op.options_hash(op.parse_options(shuffled)) == direct
    assert op.options_hash(op.parse_options(None)) == direct


def test_options_hash_changes_with_options() -> None:
    base = op.options_hash(op.OcrOptions())
    assert op.options_hash(op.OcrOptions(psm=4)) != base
    assert op.options_hash(op.OcrOptions(dpi_hint=150)) != base
    assert op.options_hash(op.OcrOptions(limit_type="min")) != base


# ----------------------------------------------------------------- confidence


@pytest.mark.parametrize("conf", [-0.001, 1.001, "high", True])
def test_confidence_out_of_range_rejected(conf: Any) -> None:
    data = _load("ocr_tess_ok")
    data["confidences"] = [conf] * 3
    with pytest.raises(op.ProtocolError):
        op.parse_ocr_response(data)


def test_confidence_bounds_accepted() -> None:
    data = _load("ocr_tess_ok")
    data["confidences"] = [0.0, 1.0, 0.5]
    resp = op.parse_ocr_response(data)
    assert resp.confidences == (0.0, 1.0, 0.5)


# -------------------------------------------------------------- stdlib-only


_STDLIB_PROBE = """
import builtins
import importlib.util
import sys

mod_path = sys.argv[1]
spec = importlib.util.spec_from_file_location("ocr_protocol_under_test", mod_path)
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)

real_import = builtins.__import__

def guarded(name, globals=None, locals=None, fromlist=(), level=0):
    top = name.split(".")[0]
    if level == 0 and top not in sys.stdlib_module_names:
        raise ImportError("non-stdlib import blocked: " + name)
    return real_import(name, globals, locals, fromlist, level)

sys.modules["ocr_protocol_under_test"] = module
builtins.__import__ = guarded
try:
    spec.loader.exec_module(module)
finally:
    builtins.__import__ = real_import
    sys.modules.pop("ocr_protocol_under_test", None)

assert module.PROTOCOL_VERSION == "1.1"
assert module.PORT_OCR == 8797
assert module.MAX_IMAGE_BYTES == 12 * 1024 * 1024
assert module.MAX_SIDE_PX == 6000
assert module.MAX_PIXELS == 25_000_000
assert set(module.ENGINES) == {"tesseract", "rapidocr"}
assert module.LANG_ALLOWLIST == frozenset({"eng"})
default_hash = module.options_hash(module.parse_options(None))
shuffled = '{"lang": "eng", "limit_type": "max", "psm": 3, "limit_side_len": 960, "dpi_hint": 200}'
assert module.options_hash(module.parse_options(shuffled)) == default_hash
print("STDLIB-ONLY-OK")
"""


def test_module_imports_with_only_stdlib_in_subprocess() -> None:
    result = subprocess.run(
        [sys.executable, "-c", _STDLIB_PROBE, str(MODULE_PATH)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "STDLIB-ONLY-OK" in result.stdout


def test_module_sources_only_import_stdlib() -> None:
    tree = ast.parse(MODULE_PATH.read_text())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.add(node.module.split(".")[0])
    non_stdlib = {name for name in imported if name not in sys.stdlib_module_names}
    assert not non_stdlib, f"non-stdlib imports in ocr_protocol: {sorted(non_stdlib)}"
