"""scripts/bench_ocr_service.py (ticket 313 / OCR S-3).

Covers, all free and offline:
  1. the timing/stats aggregation (p50/p90, eff s/page, error accounting);
  2. the 4,000-page projection arithmetic (two-stage routing, missing rates,
     the configurable RapidOCR share);
  3. the tesseract TSV line counter (the contract's grouping rule);
  4. engine detection + graceful skips: no tesseract (binary or tesserocr),
     no rapidocr, no vcgencmd, no LAN token, no server;
  5. the Markdown/CSV rendering (host/engine/dpi labels, skipped rows, and
     the guarantee that the LAN token never appears in any output);
  6. the built-in synthetic PDF (valid enough for pypdfium2 to render).

The lan-e2e happy path replays the S-0 fixtures
(tests/fixtures/ocr_service_v1/*.json) through an injected HTTP function -
no network, no server.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

_REPO = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "bench_ocr_service", _REPO / "scripts" / "bench_ocr_service.py"
)
assert _SPEC and _SPEC.loader
bos = importlib.util.module_from_spec(_SPEC)
sys.modules["bench_ocr_service"] = bos
_SPEC.loader.exec_module(bos)

from voice_agent.rag import ocr_protocol  # noqa: E402

FIXTURES = _REPO / "tests" / "fixtures" / "ocr_service_v1"


def _fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _ok_rec(latency: float, service: float | None = None) -> dict[str, Any]:
    return {
        "ok": True,
        "latency_s": latency,
        "service_s": service if service is not None else latency,
    }


# --- 1. timing / stats aggregation -------------------------------------------
def test_p50_p90_basic() -> None:
    assert bos.p50([]) is None
    assert bos.p90([]) is None
    assert bos.p50([7.0]) == 7.0
    assert bos.p90([7.0]) == 7.0  # < 10 values: max by convention
    assert bos.p50([1.0, 2.0, 3.0, 4.0]) == 2.5
    assert bos.p90([1.0, 2.0, 3.0]) == 3.0


def test_p90_matches_quantiles_with_ten_plus_values() -> None:
    import statistics

    values = [float(i) for i in range(1, 41)]
    assert bos.p90(values) == statistics.quantiles(values, n=10)[8]


def test_aggregate_records() -> None:
    import statistics

    records = [_ok_rec(i * 0.1) for i in range(1, 11)]
    records.append({"ok": False, "error": "boom"})
    records.append({"ok": False, "error": "boom2"})
    agg = bos.aggregate_records(records, wall_s=30.0)
    assert agg["n_pages"] == 12
    assert agg["n_ok"] == 10
    assert agg["n_errors"] == 2
    assert agg["wall_s"] == 30.0
    assert agg["eff_s_per_page"] == 3.0  # wall / ok pages
    values = [i * 0.1 for i in range(1, 11)]
    assert agg["latency_p50_s"] == pytest.approx(statistics.median(values))
    assert agg["latency_p90_s"] == pytest.approx(statistics.quantiles(values, n=10)[8])
    assert agg["service_p50_s"] == pytest.approx(statistics.median(values))
    empty = bos.aggregate_records([{"ok": False}], wall_s=5.0)
    assert empty["eff_s_per_page"] is None and empty["latency_p50_s"] is None


def test_aggregate_records_empty() -> None:
    agg = bos.aggregate_records([], wall_s=0.0)
    assert agg["n_pages"] == 0 and agg["eff_s_per_page"] is None


# --- 2. projection arithmetic -------------------------------------------------
def test_project_pages_two_stage() -> None:
    p = bos.project_pages(0.5, 1.5)
    assert p["n_pages"] == 4000 and p["rapid_share"] == pytest.approx(0.30)
    assert p["tess_only_min"] == pytest.approx(4000 * 0.5 / 60.0, abs=0.05)  # 33.3
    # 4000 x 0.5 + 4000 x 0.3 x 1.5 = 2000 + 1800 = 3800 s = 63.3 min
    assert p["two_stage_min"] == pytest.approx(63.33, abs=0.05)
    assert p["both_engines_100_min"] == pytest.approx(4000 * 2.0 / 60.0, abs=0.05)  # 133.3
    assert p["rapid_share_only_min"] == pytest.approx(4000 * 0.3 * 1.5 / 60.0, abs=0.05)  # 30.0


def test_project_pages_missing_rates_are_none_not_guessed() -> None:
    p = bos.project_pages(None, 1.5)
    assert p["tess_only_min"] is None
    assert p["two_stage_min"] is None  # stage 1 rate missing
    assert p["both_engines_100_min"] is None
    assert p["rapid_share_only_min"] == pytest.approx(30.0, abs=0.05)  # still estimable
    # share 0: the RapidOCR part is zero, so nothing has to be guessed
    q = bos.project_pages(0.5, None, rapid_share=0.0)
    assert q["two_stage_min"] == pytest.approx(q["tess_only_min"])
    # share > 0 with no measured RapidOCR rate: two-stage is NOT guessed
    r = bos.project_pages(0.5, None)
    assert r["two_stage_min"] is None


def test_project_pages_share_and_size() -> None:
    p = bos.project_pages(1.0, 2.0, n_pages=100, rapid_share=0.0)
    assert p["two_stage_min"] == pytest.approx(100 * 1.0 / 60.0, abs=0.05)
    q = bos.project_pages(1.0, 2.0, n_pages=100, rapid_share=0.25)
    assert q["two_stage_min"] == pytest.approx(100 * (1.0 + 0.25 * 2.0) / 60.0, abs=0.05)
    # share clamped to [0, 1]
    r = bos.project_pages(1.0, 2.0, n_pages=10, rapid_share=1.7)
    assert r["rapid_share"] == 1.0


# --- 3. tesseract TSV line count (the contract's grouping rule) ---------------
def test_count_tsv_lines_contract_rule() -> None:
    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t0\t0\t10\t10\t96\ta\n"
        "5\t1\t1\t1\t1\t2\t12\t0\t10\t10\t-1\t\n"  # conf -1: structural, dropped
        "5\t1\t1\t1\t1\t3\t24\t0\t10\t10\t90\t   \n"  # empty text: dropped
        "4\t1\t1\t1\t1\t0\t0\t0\t20\t10\t-1\t\n"  # level 4: not a word
        "5\t1\t1\t1\t2\t1\t0\t20\t10\t10\t90\tb\n"
        "5\t1\t1\t2\t3\t1\t0\t40\t10\t10\t88\tc\n"
    )
    assert bos.count_tsv_lines(tsv) == 3
    assert bos.count_tsv_lines("") == 0
    assert bos.count_tsv_lines("level\tonly-header") == 0
    assert bos.count_tsv_lines("no\thdr\n5\t1\t1\t1\t1\t1\t0\t0\t10\t10\t90\tx") == 0  # bad header


# --- 4. engine detection + graceful skips -------------------------------------
def test_detect_engines_all_missing() -> None:
    eng = bos.detect_engines(which=lambda name: None, find_spec=lambda name: None)
    assert eng["tesseract"]["available"] is False
    assert "tesseract" in eng["tesseract"]["reason"] and "tesserocr" in eng["tesseract"]["reason"]
    assert eng["rapidocr"]["available"] is False
    assert eng["pdfium"]["available"] is False


def test_detect_engines_binary_preferred_over_tesserocr() -> None:
    class _Spec:  # any truthy spec object
        pass

    eng = bos.detect_engines(
        which=lambda name: "/usr/bin/tesseract" if name == "tesseract" else None,
        find_spec=lambda name: _Spec() if name == "tesserocr" else None,
    )
    assert eng["tesseract"] == {"available": True, "kind": "binary", "version": None}


def test_detect_engines_tesserocr_fallback() -> None:
    class _Spec:
        pass

    eng = bos.detect_engines(
        which=lambda name: None,
        find_spec=lambda name: _Spec() if name in ("tesserocr", "rapidocr") else None,
    )
    assert eng["tesseract"]["kind"] == "tesserocr"
    assert eng["rapidocr"]["available"] is True


def test_ocr_stage_skips_gracefully() -> None:
    engines = bos.detect_engines(which=lambda n: None, find_spec=lambda n: None)
    records = bos.run_ocr_stage(
        {150: {"p1": b"png"}}, engines, (150,), (1,), 1, 960, 2, progress=False
    )
    by_engine = {r["engine"]: r for r in records}
    assert by_engine["tesseract"]["skipped"].startswith("tesseract unavailable:")
    assert by_engine["rapidocr"]["skipped"].startswith("rapidocr unavailable:")


def test_worker_init_consumes_detect_engines_kinds(monkeypatch) -> None:
    """REGRESSION: _ocr_init must recognize the kind strings that
    detect_engines actually emits (rapidocr's kind is 'module', not
    'rapidocr'). A string that falls through both branches silently leaves
    _OCR_ENGINE=None and every task dies with 'NoneType' not callable."""
    import types

    class _Spec:  # any truthy spec object
        pass

    engines = bos.detect_engines(
        which=lambda name: None,
        find_spec=lambda name: _Spec() if name in ("tesserocr", "rapidocr") else None,
    )

    class _FakeEngine:
        def __call__(self, png):  # noqa: ANN001 - stub
            return ("txts", [])

    class _FakeAPI:
        def __init__(self) -> None:
            self.vars: dict[str, str] = {}

        def SetPageSegMode(self, mode) -> None:  # noqa: ANN001 - stub
            self.vars["mode"] = repr(mode)

        def SetVariable(self, key: str, value: str) -> None:
            self.vars[key] = value

    fake_rapid = types.ModuleType("rapidocr")
    fake_rapid.RapidOCR = lambda params=None: _FakeEngine()
    fake_tess = types.ModuleType("tesserocr")
    fake_tess.PyTessBaseAPI = _FakeAPI
    fake_tess.PSM_AUTO = 3
    monkeypatch.setitem(sys.modules, "rapidocr", fake_rapid)
    monkeypatch.setitem(sys.modules, "tesserocr", fake_tess)
    monkeypatch.setattr(bos, "_OCR_ENGINE", None)
    monkeypatch.setattr(bos, "_WORKER_INIT_ERROR", None)

    bos._ocr_init(engines["rapidocr"]["kind"], 150, 960, 2)
    assert bos._WORKER_INIT_ERROR is None
    assert bos._OCR_ENGINE is not None, "rapidocr kind was not recognized by _ocr_init"

    bos._ocr_init(engines["tesseract"]["kind"], 150, 960, 2)
    assert bos._WORKER_INIT_ERROR is None
    assert bos._OCR_ENGINE is not None, "tesserocr kind was not recognized by _ocr_init"


def test_worker_init_failure_is_recorded_and_tasks_fail_fast(monkeypatch) -> None:
    """A failed initializer must never crash-loop the pool: the error is
    recorded and every task fails fast with a readable message."""
    import types

    bad = types.ModuleType("rapidocr")

    def _boom(params=None):  # noqa: ANN001 - stub
        raise RuntimeError("model load failed")

    bad.RapidOCR = _boom
    monkeypatch.setitem(sys.modules, "rapidocr", bad)
    monkeypatch.setattr(bos, "_OCR_ENGINE", None)
    monkeypatch.setattr(bos, "_WORKER_INIT_ERROR", None)

    bos._ocr_init("module", 150, 960, 2)
    assert bos._WORKER_INIT_ERROR is not None
    rec = bos._ocr_task(
        {"engine": "rapidocr", "kind": "module", "dpi": 150, "png": b"x", "page_id": "p"}
    )
    assert rec["ok"] is False
    assert "worker init failed" in rec["error"]
    assert "model load failed" in rec["error"]


def test_render_init_stamps_ready_anchor(monkeypatch) -> None:
    monkeypatch.setattr(bos, "_WORKER_READY_TS", 0.0)
    monkeypatch.setattr(bos, "_WORKER_INIT_ERROR", None)
    bos._render_init()
    assert bos._WORKER_READY_TS > 0.0
    assert bos._WORKER_INIT_ERROR is None


def test_render_stage_skips_without_pdfium() -> None:
    records = bos.run_render_stage([("/nonexistent.pdf", 1)], (150,), (1,), (1,), False)
    assert records[0]["skipped"].startswith("pypdfium2 not importable")
    records = bos.run_render_stage([], (150,), (1,), (1,), True)
    assert records[0]["skipped"].startswith("no PDF pages available")


def test_read_vcgencmd_throttled_missing_and_broken(tmp_path: Path) -> None:
    assert bos.read_vcgencmd_throttled(None) is None  # no binary (this host)
    assert bos.read_vcgencmd_throttled("/nonexistent/vcgencmd") is None  # broken -> None
    fake = tmp_path / "vcgencmd"
    fake.write_text("#!/bin/sh\necho 0x5\n")
    fake.chmod(0o755)
    assert bos.read_vcgencmd_throttled(str(fake)) == 0x5


# --- 5. token handling + lan-e2e skips ----------------------------------------
def test_resolve_token_precedence(tmp_path: Path) -> None:
    token_file = tmp_path / ".config" / "lan_speech_token"
    token_file.parent.mkdir(parents=True)
    token_file.write_text("file-token\n")
    assert (
        bos.resolve_token(env={"LAN_OCR_TOKEN": "ovr", "LAN_SPEECH_TOKEN": "speech"}, home=tmp_path)
        == "ovr"
    )
    assert bos.resolve_token(env={"LAN_SPEECH_TOKEN": "speech"}, home=tmp_path) == "speech"
    assert bos.resolve_token(env={}, home=tmp_path) == "file-token"
    assert bos.resolve_token(env={}, home=tmp_path / "missing") is None
    token_file.write_text("   \n")
    assert bos.resolve_token(env={}, home=tmp_path) is None


def test_lan_e2e_skip_no_token() -> None:
    rec = bos.run_lan_e2e([("p1", b"png", 150)], "http://127.0.0.1:8797", None, "tesseract", 4)
    assert rec["skipped"] is not None
    assert "token" in rec["skipped"]
    assert "LAN_OCR_TOKEN" in rec["skipped"] and "lan_speech_token" in rec["skipped"]
    assert rec["url"] == "http://127.0.0.1:8797"


def test_lan_e2e_skip_no_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bos.time, "sleep", lambda s: None)
    token = "unit-test-token-do-not-print"
    rec = bos.run_lan_e2e([("p1", b"png", 150)], "http://127.0.0.1:9", token, "tesseract", 4)
    assert rec["skipped"] is not None
    assert "cannot reach" in rec["skipped"]
    dumped = json.dumps(rec)
    assert token not in dumped  # the token is never printed or written


# --- the lan-e2e happy path: replay the S-0 fixtures over injected HTTP -------
def test_lan_e2e_replays_fixtures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bos.time, "sleep", lambda s: None)
    seen: list[dict[str, Any]] = []

    def fake_http(
        method: str,
        url: str,
        token: str | None,
        body: bytes | None,
        extra_headers: dict[str, str] | None,
        timeout: float,
    ) -> tuple[int, bytes, float]:
        seen.append({"method": method, "url": url, "token": token, "headers": extra_headers or {}})
        if method == "GET":
            return 200, _fixture("health_ok.json"), 0.001
        assert method == "POST" and url.endswith("/v1/ocr?engine=tesseract")
        return 200, _fixture("ocr_tess_ok.json"), 0.05

    rec = bos.run_lan_e2e(
        [("p1", b"png-bytes", 150), ("p2", b"png-bytes-2", 150)],
        "http://169.254.10.2:8797",
        "fixture-token",
        "tesseract",
        2,
        http_request=fake_http,
    )
    assert rec["skipped"] is None
    assert rec["protocol_version"] == ocr_protocol.PROTOCOL_VERSION
    assert rec["n_pages"] == 2 and rec["n_ok"] == 2 and rec["n_errors"] == 0
    assert rec["http_429"] == 0
    assert rec["queued_ms_p50"] == 12.0 and rec["server_ms_p50"] == 1432.0
    assert rec["server_engines"]["tesseract"].startswith("tesseract-")
    assert rec["net_rtt_ms"] == pytest.approx(1.0, abs=0.05)
    # the options header is the ocr_protocol canonical options JSON (dpi 150)
    opts = json.loads(seen[1]["headers"]["X-OCR-Options"])
    assert opts == ocr_protocol.OcrOptions(dpi_hint=150).to_dict()
    assert seen[0]["token"] == "fixture-token"
    assert "fixture-token" not in json.dumps(rec)  # never in the report


def test_lan_e2e_counts_429(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bos.time, "sleep", lambda s: None)

    def fake_http(
        method: str,
        url: str,
        token: str | None,
        body: bytes | None,
        extra_headers: dict[str, str] | None,
        timeout: float,
    ) -> tuple[int, bytes, float]:
        if method == "GET":
            return 200, _fixture("health_ok.json"), 0.001
        return 429, _fixture("err_429.json"), 0.01

    rec = bos.run_lan_e2e(
        [("p1", b"png", 150)], "http://127.0.0.1:8797", "t", "tesseract", 1, http_request=fake_http
    )
    assert rec["skipped"] is None
    assert rec["n_ok"] == 0 and rec["n_errors"] == 1
    assert rec["http_429"] == 1
    assert rec["errors"] == {"queue_full": 1}


def test_lan_e2e_rejects_bad_engine() -> None:
    rec = bos.run_lan_e2e([], "http://127.0.0.1:8797", "t", "gemini", 1)
    assert "not in the contract's ENGINES" in rec["skipped"]


# --- 6. Markdown / CSV rendering ----------------------------------------------
def _meta() -> dict[str, Any]:
    return {
        "generated": "2026-12-01T12:00:00+0800",
        "elapsed_s": 1.0,
        "mode": "all",
        "synthetic": True,
        "pages_file": "<synthetic built-in set>",
        "n_pages": 8,
        "png_dir": "/unused",
        "corpus_dir": "/unused",
        "host": {
            "hostname": "testhost",
            "os": "Linux 6.8 (x86_64)",
            "cpu_model": "Test CPU 9000",
            "logical_cpus": 8,
            "python": "3.12.9",
            "protocol_version": ocr_protocol.PROTOCOL_VERSION,
        },
        "engines": {
            "tesseract": {"available": False, "kind": None, "version": None, "reason": "none"},
            "rapidocr": {"available": True, "kind": "module", "version": "3.10.0"},
            "pdfium": {"available": True, "version": "5.15.2"},
            "pillow": "13.0.0",
        },
    }


def test_render_markdown_labels_and_skips() -> None:
    meta = _meta()
    stages: dict[str, Any] = {
        "render": [{"skipped": "pypdfium2 not importable - stage A (page render) needs it"}],
        "ocr": [
            {
                "stage": "ocr",
                "engine": "rapidocr",
                "kind": "module",
                "dpi": 150,
                "workers": 2,
                "n_ok": 8,
                "n_errors": 0,
                "wall_s": 4.0,
                "latency_p50_s": 0.4,
                "latency_p90_s": 0.6,
                "service_p50_s": 0.4,
                "service_p90_s": 0.6,
                "eff_s_per_page": 0.5,
                "peak_rss_mb": 300.0,
                "temp_c_max": 45.5,
                "throttled": None,
            },
            {
                "stage": "ocr",
                "engine": "tesseract",
                "kind": None,
                "dpi": None,
                "workers": None,
                "skipped": "tesseract unavailable: no tesseract binary and no tesserocr module",
            },
        ],
        "projection": bos.project_pages(None, 0.5),
    }
    md = bos.render_markdown(meta, stages)
    assert "Test CPU 9000" in md  # host label
    assert "3.12.9" in md  # python label
    assert "3.10.0" in md  # engine version label
    assert "SKIPPED" in md and "tesseract unavailable" in md
    assert "pypdfium2 not importable" in md
    assert "| dpi |" in md  # dpi-labelled stage B table
    assert "two-stage" in md
    assert "n/a" in md  # the unmeasured tesseract scenarios
    assert "secret-token" not in md


def test_records_to_csv() -> None:
    recs = [
        {"dpi": 150, "compress_level": 1, "n_ok": 10, "png_kb_p50": None, "note": "a,b"},
        {"dpi": 200, "compress_level": 6, "n_ok": 9, "png_kb_p50": 512.0, "note": 'q"z'},
    ]
    csv_text = bos.records_to_csv(recs, ["dpi", "compress_level", "n_ok", "png_kb_p50", "note"])
    lines = csv_text.splitlines()
    assert lines[0] == "dpi,compress_level,n_ok,png_kb_p50,note"
    assert lines[1] == '150,1,10,,"a,b"'
    assert lines[2] == '200,6,9,512.0,"q""z"'


# --- 7. the built-in synthetic PDF ---------------------------------------------
def test_build_synthetic_pdf_structure() -> None:
    pdf = bos.build_synthetic_pdf(3, lines_per_page=10)
    assert pdf.startswith(b"%PDF-1.4")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert pdf.count(b"\nendobj\n") == 3 + 2 * 3  # 3 fixed + 2 objects per page
    assert b"/Count 3" in pdf


def test_build_synthetic_pdf_renders() -> None:
    pytest.importorskip("pypdfium2")
    pdf = bos.build_synthetic_pdf(2, lines_per_page=20)
    import tempfile

    import pypdfium2 as pdfium

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as fh:
        fh.write(pdf)
        path = fh.name
    try:
        doc = pdfium.PdfDocument(path)
        assert len(doc) == 2
        img = doc[1].render(scale=150 / 72.0).to_pil()
        assert img.width > 1000 and img.height > 1000
        doc.close()
    finally:
        Path(path).unlink(missing_ok=True)


# --- 8. synthetic rows match the ocr_pages.jsonl row schema --------------------
def test_synthetic_rows_schema() -> None:
    rows = bos.synthetic_rows(4)
    assert len(rows) == 4
    for i, row in enumerate(rows):
        assert row["id"] == f"syn-p{i + 1:03d}"
        assert row["page"] == i + 1
        assert row["doc_id"] == "__bench_synthetic__.pdf"
        for key in ("subset", "transform", "truth_source", "must_contain", "table_rows"):
            assert key in row


def test_stage_a_targets_drops_rows_without_pdf(tmp_path: Path) -> None:
    rows = [
        {"id": "a", "doc_id": "a.pdf", "page": 1},
        {"id": "b", "doc_id": "missing.pdf", "page": 1},
        {"id": "c", "doc_id": "c.pdf", "page": 2, "png": "synthetic/c.png"},
    ]
    (tmp_path / "a.pdf").write_bytes(b"%PDF")
    targets = bos.stage_a_targets(rows, tmp_path, None)
    assert targets == [(str(tmp_path / "a.pdf"), 1)]
