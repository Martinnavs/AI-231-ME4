"""Tests for ticket 369 stdlib readers: .odt/.ods/.odp/.json/.eml.

Covers: planted facts present in extracted text, corrupt/hostile files
falling back softly (no exceptions, no crash), supported-types listing no
longer counting these as unsupported, and no behaviour change for existing
types.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from voice_agent.rag import convert, docindex, readers
from voice_agent.rag.convert import convert_with_direct

REPO_ROOT = Path(__file__).resolve().parents[1]
ALT_DIR = REPO_ROOT / "eval" / "golden" / "corpus_extra" / "alt"

_ODT_NS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"'
)


def _make_zip(members: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members:
            zf.writestr(name, data)
    return buf.getvalue()


def _odt_bytes(body_xml: str) -> bytes:
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document-content {_ODT_NS} office:version="1.2">'
        f"<office:body>{body_xml}</office:body>"
        "</office:document-content>"
    )
    return _make_zip(
        [
            ("mimetype", b"application/vnd.oasis.opendocument.text"),
            ("content.xml", content.encode()),
        ]
    )


def _ods_bytes(sheets: list[tuple[str, list[list[str]]]]) -> bytes:
    tables = []
    for name, rows in sheets:
        row_xml = "".join(
            "<table:table-row>"
            + "".join(
                f"<table:table-cell><text:p>{cell}</text:p></table:table-cell>" for cell in row
            )
            + "</table:table-row>"
            for row in rows
        )
        tables.append(f'<table:table table:name="{name}">{row_xml}</table:table>')
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document-content {_ODT_NS} office:version="1.2">'
        f"<office:body><office:spreadsheet>{''.join(tables)}</office:spreadsheet></office:body>"
        "</office:document-content>"
    )
    return _make_zip(
        [
            ("mimetype", b"application/vnd.oasis.opendocument.spreadsheet"),
            ("content.xml", content.encode()),
        ]
    )


def _odp_bytes(slides: list[tuple[str, list[str]]]) -> bytes:
    pages = []
    for name, lines in slides:
        body = "".join(f"<text:p>{line}</text:p>" for line in lines)
        pages.append(f'<draw:page draw:name="{name}">{body}</draw:page>')
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document-content {_ODT_NS} office:version="1.2">'
        f"<office:body><office:presentation>{''.join(pages)}</office:presentation></office:body>"
        "</office:document-content>"
    )
    return _make_zip(
        [
            ("mimetype", b"application/vnd.oasis.opendocument.presentation"),
            ("content.xml", content.encode()),
        ]
    )


# --- planted-fact extraction ---------------------------------------------------


def test_odt_paragraphs_headings_and_table_pipe_rows() -> None:
    raw = _odt_bytes(
        '<text:h text:outline-level="1">Falcon Base Roster</text:h>'
        "<text:p>Night watch starts at 02:45.</text:p>"
        "<text:table>"
        "<table:table-row><table:table-cell><text:p>Post</text:p></table:table-cell>"
        "<table:table-cell><text:p>Guard</text:p></table:table-cell></table:table-row>"
        "<table:table-row><table:table-cell><text:p>Gate A</text:p></table:table-cell>"
        "<table:table-cell><text:p>R. Okafor</text:p></table:table-cell></table:table-row>"
        "</text:table>"
    )
    res = convert_with_direct(raw, "odt")
    assert res.status == "ok"
    assert res.converter == "direct-odf-1.0"
    assert res.fallback is None
    assert "# Falcon Base Roster" in res.text
    assert "Night watch starts at 02:45." in res.text
    assert "| Post | Guard |" in res.text
    assert "| Gate A | R. Okafor |" in res.text


def test_ods_sheets_with_pipe_tables_postprocess_to_key_value() -> None:
    raw = _ods_bytes(
        [
            ("Duty", [["Role", "Shift"], ["Pilot", "04:00-12:00"]]),
            ("Fleet", [["Aircraft", "Tail"], ["C-27J", "N-772"]]),
        ]
    )
    res = convert_with_direct(raw, "ods")
    assert res.status == "ok"
    assert res.converter == "direct-odf-1.0"
    # post-processing turns each sheet into a rag:sheet marker + key: value lines
    assert "<!-- rag:sheet=Duty -->" in res.text
    assert "<!-- rag:sheet=Fleet -->" in res.text
    assert "Role: Pilot; Shift: 04:00-12:00" in res.text
    assert "Aircraft: C-27J; Tail: N-772" in res.text


def test_odp_slides_get_slide_locators() -> None:
    raw = _odp_bytes([("s1", ["Aurora Flight Plan", "Depart 06:10"]), ("s2", ["Arrive 09:30"])])
    res = convert_with_direct(raw, "odp")
    assert res.status == "ok"
    assert "<!-- rag:slide=1 -->" in res.text
    assert "<!-- rag:slide=2 -->" in res.text
    assert "Depart 06:10" in res.text
    assert "Arrive 09:30" in res.text


def test_json_flattens_nested_objects_and_wide_arrays() -> None:
    data = {
        "station": "Larkspur Outpost",
        "limits": {"wind_kmh": 60, "icing": False},
        "readings": [{"hour": 6, "temp": -4}, {"hour": 9, "temp": 1}] * 5,
    }
    res = convert_with_direct(json.dumps(data).encode(), "json")
    assert res.status == "ok"
    assert res.converter == "direct-json-1.0"
    assert "station: Larkspur Outpost" in res.text
    assert "limits.wind_kmh: 60" in res.text
    assert "limits.icing: false" in res.text
    # wide array flattened under [i] paths, one line per element
    assert "readings[0].hour: 6" in res.text
    assert "readings[9].temp: 1" in res.text
    # no single line swallows the whole array (chunkable)
    assert all(len(line) < 400 for line in res.text.splitlines())


def test_eml_headers_body_and_attachments() -> None:
    raw = (
        b"From: tower@larkspur.example\r\n"
        b"To: crews@larkspur.example\r\n"
        b"Date: 2026-11-02T05:00:00Z\r\n"
        b"Subject: Runway closure\r\n"
        b"MIME-Version: 1.0\r\n"
        b"Content-Type: multipart/mixed; boundary=bbb\r\n"
        b"\r\n"
        b"--bbb\r\n"
        b"Content-Type: text/plain\r\n"
        b"\r\n"
        b"Runway 9 closed for snow removal until 08:15.\r\n"
        b"--bbb\r\n"
        b"Content-Type: text/plain; name=roster.txt\r\n"
        b"Content-Disposition: attachment; filename=roster.txt\r\n"
        b"\r\n"
        b"alpha\r\n"
        b"--bbb--\r\n"
    )
    res = convert_with_direct(raw, "eml")
    assert res.status == "ok"
    assert res.converter == "direct-eml-1.0"
    assert "From: tower@larkspur.example" in res.text
    assert "Subject: Runway closure" in res.text
    assert "Runway 9 closed for snow removal until 08:15." in res.text
    assert "Attachments: roster.txt" in res.text
    # attachment content itself is not inlined as body
    assert res.text.count("alpha") <= 1


def test_eml_html_body_stripped_when_no_plain_part() -> None:
    raw = (
        b"Subject: Beacon\r\n"
        b"Content-Type: text/html\r\n"
        b"\r\n"
        b"<html><body><script>evil()</script><p>Beacon <b>green</b> at 03:20.</p></body></html>\r\n"
    )
    res = convert_with_direct(raw, "eml")
    assert res.status == "ok"
    assert "Beacon green at 03:20." in res.text
    assert "<b>" not in res.text
    assert "evil()" not in res.text


def test_golden_alt_fixtures_extract_planted_facts() -> None:
    cases = {
        "orchid_lab_schedule.odt": ["Autoclave run: 05:15"],
        "vespera_equipment.ods": ["Centrifuge-3", "4,200 rpm"],
        "kestrel_brief.odp": ["Dock C berth 12"],
        "saffron_alerts.json": ["Saffron Ridge Observatory"],
        "brambleton_dispatch.eml": ["Line 4 express suspended"],
    }
    for fname, needles in cases.items():
        raw = (ALT_DIR / fname).read_bytes()
        kind = fname.rsplit(".", 1)[1]
        res = convert_with_direct(raw, kind)
        assert res.status == "ok", (fname, res.error)
        for needle in needles:
            assert needle in res.text, (fname, needle)


# --- corrupt / hostile inputs fail soft -----------------------------------------


def _assert_soft(res: object) -> None:
    assert isinstance(res, convert.ConvertResult)
    assert res.status in {"unreadable", "too_large", "empty", "unsupported"}
    assert res.text == ""


def test_odt_corrupt_variants_fail_soft() -> None:
    _assert_soft(convert_with_direct(b"not a zip at all", "odt"))
    # missing content.xml
    _assert_soft(
        convert_with_direct(
            _make_zip([("mimetype", b"application/vnd.oasis.opendocument.text")]), "odt"
        )
    )
    # XML with forbidden DOCTYPE/ENTITY declaration
    hostile = (
        '<?xml version="1.0"?><!DOCTYPE office:document-content '
        f'[<!ENTITY xxe SYSTEM "file:///etc/passwd">]]><office:document-content {_ODT_NS}>'
        "<office:body><text:p>x</text:p></office:body></office:document-content>"
    ).encode()
    _assert_soft(convert_with_direct(_make_zip([("content.xml", hostile)]), "odt"))
    # truncated XML
    _assert_soft(
        convert_with_direct(_make_zip([("content.xml", b"<office:document-content")]), "odt")
    )


def test_odt_zip_bomb_and_depth_fail_soft(monkeypatch) -> None:
    # zip with more members than allowed
    many = [(f"m{i}.xml", b"<x/>") for i in range(1_100)]
    _assert_soft(convert_with_direct(_make_zip(many), "odt"))
    # XML nesting deeper than the cap
    deep = ("<text:p>" * 150) + "x" + ("</text:p>" * 150)
    raw = _odt_bytes(deep)
    _assert_soft(convert_with_direct(raw, "odt"))
    # content member over the byte cap
    monkeypatch.setattr(readers, "MAX_ODF_CONTENT_BYTES", 10)
    _assert_soft(convert_with_direct(_odt_bytes("<text:p>big</text:p>"), "odt"))


def test_ods_and_odp_corrupt_fail_soft() -> None:
    _assert_soft(convert_with_direct(b"\x50\x4b\x03\x04garbage", "ods"))
    _assert_soft(convert_with_direct(_make_zip([("content.xml", b"<broken")]), "odp"))


def test_json_corrupt_and_oversize_fail_soft(monkeypatch) -> None:
    _assert_soft(convert_with_direct(b"{not json", "json"))
    _assert_soft(convert_with_direct(b"", "json"))
    # deeply nested list -> RecursionError caught
    deep = b"[" * 50_000 + b"1" + b"]" * 50_000
    res = convert_with_direct(deep, "json")
    assert res.status == "unreadable"
    monkeypatch.setattr(readers, "MAX_JSON_BYTES", 3)
    _assert_soft(convert_with_direct(b'{"a": 1}', "json"))


def test_eml_corrupt_fails_soft() -> None:
    # binary garbage: stdlib email is lenient; must not raise and must not
    # surface a crash — either an ok-but-empty result or a soft status
    res = convert_with_direct(b"\x00\xff\xfebinary junk \x99" * 100, "eml")
    assert isinstance(res, convert.ConvertResult)
    assert res.status in {"ok", "empty", "unreadable", "too_large"}
    if res.status == "ok":
        assert "<" not in res.text


def test_reader_never_raises_on_arbitrary_bytes() -> None:
    payloads = [
        b"",
        b"\x00" * 64,
        b"PK\x03\x04" + b"\x00" * 100,
        b"<xml><unclosed",
        json.dumps({"k": "v" * 5_000}).encode(),
    ]
    reader_by_kind = {
        "odt": readers.read_odt,
        "ods": readers.read_ods,
        "odp": readers.read_odp,
        "json": readers.read_json_doc,
        "eml": readers.read_eml,
    }
    for kind, reader_fn in reader_by_kind.items():
        for payload in payloads:
            res = reader_fn(payload)
            assert isinstance(res, convert.ConvertResult), (kind, payload[:20])


# --- supported-types listing / status -------------------------------------------


def test_new_extensions_registered_as_supported() -> None:
    for ext in (".odt", ".ods", ".odp", ".json", ".eml"):
        assert ext in docindex.SUPPORTED_EXTENSIONS, ext
    for kind in ("odt", "ods", "odp", "json", "eml"):
        assert docindex.CANONICAL_CONVERTERS[kind] == "direct", kind
        assert "direct" in docindex._VALID_CONVERTERS_BY_FORMAT[kind]
        assert readers.converter_label(kind)  # non-empty label


def test_ingest_status_no_longer_unsupported_for_new_kinds(tmp_path: Path) -> None:
    (tmp_path / "note.odt").write_bytes(_odt_bytes("<text:p>indexed body</text:p>"))
    lf = docindex.load_file(
        tmp_path / "note.odt",
        "note.odt",
        converters=docindex.CANONICAL_CONVERTERS,
        canonical_cache=None,
        prev=None,
        now_iso="2026-01-01T00:00:00Z",
    )
    assert lf.status == "ok"
    assert any("indexed body" in c.text for c in lf.chunks)


def test_existing_types_unchanged(tmp_path: Path) -> None:
    (tmp_path / "plain.txt").write_text("hello world", encoding="utf-8")
    lf_txt = docindex.load_file(
        tmp_path / "plain.txt",
        "plain.txt",
        converters=docindex.CANONICAL_CONVERTERS,
        canonical_cache=None,
        prev=None,
        now_iso="2026-01-01T00:00:00Z",
    )
    assert lf_txt.status == "ok"

    (tmp_path / "mystery.xyz").write_text("???", encoding="utf-8")
    lf_xyz = docindex.load_file(
        tmp_path / "mystery.xyz",
        "mystery.xyz",
        converters=docindex.CANONICAL_CONVERTERS,
        canonical_cache=None,
        prev=None,
        now_iso="2026-01-01T00:00:00Z",
    )
    assert lf_xyz.status == "unsupported"
    assert "unsupported file extension" in (lf_xyz.error or "")


def test_cache_keys_valid_for_new_kinds() -> None:
    sha = docindex.hash_bytes(b"anything")
    keys = {
        kind: docindex._canonical_cache_key_for(sha, kind, "direct")
        for kind in ("odt", "ods", "odp", "json", "eml")
    }
    # no ValueError for the new kinds, stable hashes, distinct per kind,
    # and distinct from the xlsx key so caches never collide across formats
    assert all(isinstance(k, str) and len(k) == 64 for k in keys.values())
    assert len(set(keys.values())) == 5
    assert keys["odt"] != docindex._canonical_cache_key_for(sha, "xlsx", "direct")
    # same kind+version -> same key (deterministic)
    assert docindex._canonical_cache_key_for(sha, "eml", "direct") == keys["eml"]
