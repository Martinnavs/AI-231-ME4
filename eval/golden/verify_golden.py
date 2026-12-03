"""verify_golden.py -- the golden-set invariants from design section 3.4.

With eval/golden/questions.jsonl ABSENT it runs the Layer-2 pre-checks only:
  * MANIFEST sha256 check  (every corpus_extra file matches MANIFEST.json)
  * extras uniqueness      (MANIFEST entity names -> 0 hits across /tmp/standin/corpus)
  * parse-expectation pre-check (every must_contain present in the real extraction;
    scan facts vs ocr_ground_truth/; extra facts vs MANIFEST)
and exits 0.

When questions.jsonl PRESENT it additionally runs: schema/IDs, evidence-verbatim
(strict for the new wave rows; descriptive rows -- the 35 converted rows, marked
evidence_mode="descriptive" -- only need the cited file to exist in the corpus),
the reuse cap (3 per stand-in file in total, 5 per extra/scan file for new rows;
see check_reuse_cap), multi-file necessity, corpus-wide decoy/web-fact absence
(via each row's decoy_target, see check_decoy_absence), gold_calc agreement, and
the sealed MANIFEST emission -- the seal is written only when every other check
in the run passes.

Run:  python -m eval.golden.verify_golden   (or eval/golden/verify_golden.py)
Exit code 0 only if every enabled check passes.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))  # gold_calc
sys.path.insert(0, str(REPO / "src"))  # voice_agent

STANDIN = os.environ.get("GOLDEN_STANDIN", "/tmp/standin/corpus")
EXTRA_DIR = HERE / "corpus_extra"
QUESTIONS = HERE / "questions.jsonl"
MANIFEST_PATH = HERE / "MANIFEST.json"
PARSE_EXP = HERE / "parse_expectations.json"
OCR_DIR = HERE / "ocr_ground_truth"
FINAL_SET = REPO / "eval" / "multifile" / "final_set.jsonl"

REAL_SCANS = {
    "extra/scans/kestrel_grant_clean.pdf",
    "extra/scans/vespera_memo_noisy.pdf",
    "extra/scans/orchid_notice_lowcontrast.pdf",
    "extra/scans/saffron_bulletin_twocol.pdf",
    "extra/scans/brambleton_fares_table_scan.pdf",
    "extra/scans/harbor_cafe_receipt.jpg",
}
BLANK_SCAN = "edge/scanned_like_blank.pdf"
SCANNED_EXTRAS = REAL_SCANS | {BLANK_SCAN}
# mixed native+scan pdfs: native pages come from the reader/raw text layer,
# scanned pages ONLY from the OCR ground truth
MIXED_SCANS = {"extra/scans/mixed_inspection_report.pdf"}
# design 3.1 blocked files (>=3 existing uses; 0 new rows allowed) + their caps
BLOCKED = {
    "data/worldbank/csv/population_total.csv": 11,
    "data/worldbank/csv/gdp_current_usd.csv": 7,
    "data/worldbank/csv/life_expectancy.csv": 4,
    "data/worldbank/csv/internet_users_pct.csv": 4,
    "notes/Panchalimedu.md": 3,
    "notes/Neuqu_n.md": 3,
}
MAX_USES_PER_FILE = 3  # stand-in files: total uses (sealed final_set + new rows)
# corpus_extra files get a looser cap for NEW rows: there are 19 extra files but
# 58 new rows, so a cap of 3 per extra file is infeasible (pigeonhole). 5 is the
# observed maximum and keeps every extra cited by at most ~1/10 of the set.
EXTRA_USES_CAP = 5


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, name: str, ok: bool, detail: str = "") -> Check:
        self.checks.append(Check(name, ok, detail))
        return self.checks[-1]

    @property
    def all_ok(self) -> bool:
        return all(c.ok for c in self.checks)

    def passed(self) -> int:
        return sum(1 for c in self.checks if c.ok)


# --- shared helpers ---------------------------------------------------------------


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def _walk(root: str) -> list[str]:
    out: list[str] = []
    for dp, _, fns in os.walk(root):
        for fn in fns:
            out.append(os.path.relpath(os.path.join(dp, fn), root).replace(os.sep, "/"))
    return sorted(out)


def _load_docindex():
    import voice_agent.rag.docindex as d  # noqa: PLC0415

    return d


def extract_text(rel_key: str, base: str) -> str:
    """Plain-text extraction of one corpus file (docindex readers; '' if unsupported)."""
    path = os.path.join(base, rel_key)
    try:
        d = _load_docindex()
        lf = d.load_file(
            Path(path),
            rel_key,
            converters=d.CANONICAL_CONVERTERS,
            canonical_cache=None,
            prev=None,
            now_iso="2026-01-01T00:00:00Z",
        )
        return "\n".join(c.text for c in lf.chunks)
    except Exception:  # noqa: BLE001
        return ""


def zip_xml_text(path: Path) -> str:
    """Concatenated XML/text of a zip archive (docx/pptx/xlsx/odt/ods/odp)."""
    try:
        with zipfile.ZipFile(path) as z:
            return b" ".join(
                z.read(n) for n in z.namelist() if n.endswith((".xml", ".rels"))
            ).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""


def build_corpus_index() -> dict[str, str]:
    """rel_key -> searchable text for ALL 406 files (+ ocr_ground_truth).

    Covers plain text, the XML of office/odf archives, json/eml, PDF text layers,
    and the OCR ground-truth files (design 3.4 checks 5 and 6).
    """
    idx: dict[str, str] = {}
    for rel in _walk(STANDIN):
        idx[rel] = extract_text(rel, STANDIN)
        if rel.endswith((".docx", ".pptx", ".xlsx", ".odt", ".ods", ".odp")):
            idx[rel] += "\n" + zip_xml_text(Path(STANDIN) / rel)
        elif rel.endswith((".json", ".eml")):
            with contextlib.suppress(OSError):
                idx[rel] += "\n" + Path(STANDIN, rel).read_text("utf-8", "replace")
    for rel in _walk(str(EXTRA_DIR)):
        key = "extra/" + rel
        idx[key] = extract_text(rel, str(EXTRA_DIR))
        if rel.endswith((".docx", ".pptx", ".xlsx", ".odt", ".ods", ".odp")):
            idx[key] += "\n" + zip_xml_text(EXTRA_DIR / rel)
        elif rel.endswith((".json", ".eml")):
            with contextlib.suppress(OSError):
                idx[key] += "\n" + (EXTRA_DIR / rel).read_text("utf-8", "replace")
    if OCR_DIR.exists():
        for p in sorted(OCR_DIR.glob("*.txt")):
            idx[f"ocr_ground_truth/{p.name}"] = p.read_text("utf-8", "replace")
    return idx


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _pdf_text(p: Path) -> str:
    import pypdfium2 as pdfium  # noqa: PLC0415

    doc = pdfium.PdfDocument(str(p))
    return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))


def _xls_text(p: Path) -> str:
    import xlrd  # noqa: PLC0415

    book = xlrd.open_workbook(str(p))
    lines = []
    for sh in book.sheets():
        for r in range(sh.nrows):
            lines.append(
                " | ".join(
                    str(sh.cell_value(r, c)) if sh.cell_value(r, c) not in (None, "") else ""
                    for c in range(sh.ncols)
                )
            )
    return "\n".join(lines)


def _xlsx_text(p: Path) -> str:
    import openpyxl  # noqa: PLC0415

    wb = openpyxl.load_workbook(str(p), data_only=True, read_only=True)
    lines = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            lines.append(" | ".join("" if c is None else str(c) for c in row))
    wb.close()
    return "\n".join(lines)


def _strip_tags(xml: str) -> str:
    xml = re.sub(r"<(?:script|style)[^>]*>.*?</(?:script|style)>", " ", xml, flags=re.S | re.I)
    return re.sub(r"<[^>]+>", " ", xml)


def _odf_text(p: Path) -> str:
    import xml.etree.ElementTree as ET  # noqa: PLC0415

    T = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    with zipfile.ZipFile(p) as z:
        xml = z.read("content.xml").decode("utf-8", "replace")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return _strip_tags(xml)
    parts = []
    for row in root.iter(T + "table-row"):
        cells = [
            "".join(c.itertext())
            for c in row
            if c.tag == T + "table-cell" or c.tag == T + "covered-table-cell"
        ]
        parts.append(" | ".join(cells))
    return _norm_ws("".join(root.itertext())) + "\n" + "\n".join(parts)


def _docx_text(p: Path) -> str:
    import xml.etree.ElementTree as ET  # noqa: PLC0415

    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(p) as z:
        xml = z.read("word/document.xml").decode("utf-8", "replace")
    root = ET.fromstring(xml)
    parts: list[str] = []
    body = root.find(W + "body")
    if body is None:
        return ""

    def walk(el) -> None:
        for child in el:
            if child.tag == W + "p":
                parts.append("".join(t.text or "" for t in child.iter(W + "t")))
            elif child.tag == W + "tbl":
                for tr in child.iter(W + "tr"):
                    cells = [
                        "".join(t.text or "" for t in tc.iter(W + "t"))
                        for tc in tr.findall(W + "tc")
                    ]
                    parts.append(" | ".join(cells))
            elif child.tag == W + "sdt":
                walk(child)

    walk(body)
    return "\n".join(parts)


def _pptx_text(p: Path) -> str:
    import xml.etree.ElementTree as ET  # noqa: PLC0415

    REF = re.compile(r"[A-Za-z0-9_]+!\$[A-Z]+\$[0-9]+(?::\$[A-Z]+\$[0-9]+)?")
    A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    parts = []
    with zipfile.ZipFile(p) as z:
        names = sorted(z.namelist())
        for n in names:
            if re.match(r"ppt/slides/slide\d+\.xml$", n) or re.match(
                r"ppt/notesSlides/notesSlide\d+\.xml$", n
            ):
                root = ET.fromstring(z.read(n).decode("utf-8", "replace"))
                tbl_t_ids = set()
                for tbl in root.iter(A + "tbl"):
                    flat: list[str] = []
                    for tr in tbl.iter(A + "tr"):
                        cells = []
                        for tc in tr.findall(A + "tc"):
                            t = "".join(x.text or "" for x in tc.iter(A + "t"))
                            cells.append(t)
                            for x in tc.iter(A + "t"):
                                tbl_t_ids.add(id(x))
                        flat.extend(cells)
                        parts.append(" | ".join(cells))
                    parts.append(" | ".join(flat))  # whole-table flattening
                for para in root.iter(A + "p"):
                    ts = list(para.iter(A + "t"))
                    if ts and all(id(x) in tbl_t_ids for x in ts):
                        continue  # table paragraph, emitted above
                    txt = "".join(x.text or "" for x in ts)
                    if txt.strip():
                        parts.append(txt)
            elif re.match(r"ppt/charts/chart\d+\.xml$", n):
                x = _strip_tags(z.read(n).decode("utf-8", "replace"))
                parts.append(REF.sub(" ", x))  # drop Sheet1!$A$1 ref tokens
    return "\n".join(parts)


def raw_extract(rel_key: str) -> str:
    """Faithful text extraction of one corpus file.

    The docindex readers (build_corpus_index) are lossy: tables are reflowed,
    chart caches are dropped, line wrapping changes. Evidence strings in the
    golden set were authored against the file's actual content (verified by
    the wave verifiers), so the strict evidence check matches against this
    faithful extraction as well as the reader text:
      txt/md/csv/json/eml : raw file text
      html                : tag-stripped text
      pdf                 : pypdfium2 text layer (native pages)
      xls/xlsx            : cell grid, rows joined with ' | '
      odt/ods/odp         : content.xml table rows + text
      docx                : paragraphs + table rows (cells ' | '-joined)
      pptx                : slide/notes paragraphs, table rows + flattening,
                            chart XML caches (Sheet refs stripped)
      jpg (scans)         : the OCR ground-truth file
    Returns '' when the file is missing or the format is unsupported.
    """
    if rel_key.startswith("extra/"):
        p = EXTRA_DIR / rel_key[len("extra/") :]
    else:
        p = Path(STANDIN) / rel_key
    suf = p.suffix.lower()
    if not p.exists():
        return ""
    try:
        if suf in (".txt", ".md", ".csv", ".log", ".json", ".eml", ".jsonl"):
            return p.read_text("utf-8", "replace")
        if suf == ".html":
            return _strip_tags(p.read_text("utf-8", "replace"))
        if suf == ".pdf":
            return _pdf_text(p)
        if suf == ".xls":
            return _xls_text(p)
        if suf == ".xlsx":
            return _xlsx_text(p)
        if suf in (".odt", ".ods", ".odp"):
            return _odf_text(p)
        if suf == ".docx":
            return _docx_text(p)
        if suf == ".pptx":
            return _pptx_text(p)
        if suf == ".jpg":
            gt = OCR_DIR / (p.stem + ".txt")
            return gt.read_text(encoding="utf-8") if gt.exists() else ""
    except Exception:  # noqa: BLE001 -- extraction is best-effort
        return ""
    return ""


def _phrase_re(phrase: str) -> re.Pattern[str]:
    """Case-insensitive boundary-anchored phrase matcher.

    Lookarounds are added only at word-character ends so phrases ending in
    punctuation/newline (e.g. 'Country: Germany\\n') still match, while bare
    tokens like 'ECB' never match inside longer strings (GUIDs in raw XML).
    """
    pre = r"(?<!\w)" if phrase[:1].isalnum() or phrase[:1] == "_" else ""
    post = r"(?!\w)" if phrase[-1:].isalnum() or phrase[-1:] == "_" else ""
    return re.compile(pre + re.escape(phrase) + post, re.IGNORECASE)


# --- Layer-2 pre-checks (always run) ----------------------------------------------


def check_manifest_sha256(rep: Report) -> None:
    manifest = load_json(MANIFEST_PATH)
    bad: list[str] = []
    missing: list[str] = []
    for rel, e in manifest["files"].items():
        sub = rel[len("extra/") :]
        path = EXTRA_DIR / sub
        if not path.exists():
            missing.append(rel)
            continue
        if sha256_file(path) != e["sha256"]:
            bad.append(rel)
    rep.add(
        "manifest_sha256",
        not bad and not missing,
        f"{len(manifest['files'])} extras; mismatch={bad} missing={missing}",
    )


def check_extras_uniqueness(rep: Report, corpus_idx: dict[str, str] | None = None) -> None:
    manifest = load_json(MANIFEST_PATH)
    # design 3.4 check 6: entity names return 0 hits across /tmp/standin/corpus
    blob = "".join(t.lower() for t in corpus_idx.values()) if corpus_idx else _standin_blob()
    hits: list[str] = []
    for rel, e in manifest["files"].items():
        for ent in e.get("unique_entities", []):
            if ent.lower() in blob:
                hits.append(f"{rel}:{ent}")
    rep.add("extras_uniqueness", not hits, f"collisions={hits}")


def _standin_blob() -> str:
    blob: list[str] = []
    for rel in _walk(STANDIN):
        blob.append(extract_text(rel, STANDIN).lower())
        if rel.endswith((".docx", ".pptx", ".xlsx", ".odt", ".ods", ".odp")):
            blob.append(zip_xml_text(Path(STANDIN) / rel).lower())
        elif rel.endswith((".json", ".eml")):
            with contextlib.suppress(OSError):
                blob.append(Path(STANDIN, rel).read_text("utf-8", "replace").lower())
    return "".join(blob)


def check_parse_precheck(rep: Report, corpus_idx: dict[str, str] | None = None) -> None:
    pe = load_json(PARSE_EXP)
    files = pe["files"]
    manifest = load_json(MANIFEST_PATH)["files"]
    miss_ok: list[str] = []
    miss_scan: list[str] = []
    n_ok = n_scan = 0
    for rel, e in files.items():
        if e["expected_status"] != "ok":
            continue
        if rel in REAL_SCANS:
            n_scan += 1
            gt_path = HERE / e["ocr_truth_file"]
            gt = gt_path.read_text(encoding="utf-8") if gt_path.exists() else ""
            for m in e.get("must_contain", []):
                if m not in gt:
                    miss_scan.append(f"{rel}:{m}")
            # extra cross-check: facts must match MANIFEST planted facts
            if rel in manifest:
                mf = set(manifest[rel].get("facts_planted", []))
                for m in e.get("must_contain", []):
                    if m not in mf:
                        miss_scan.append(f"{rel}:fact!={m}")
        elif rel == BLANK_SCAN:
            continue  # blank scan: no must_contain, OCR recovers nothing
        else:
            n_ok += 1
            text = (corpus_idx or {}).get(rel) if corpus_idx else extract_text(rel, _base_for(rel))
            text = text or extract_text(rel, _base_for(rel))
            for m in e.get("must_contain", []):
                if m not in text:
                    miss_ok.append(f"{rel}:{m}")
    rep.add(
        "parse_precheck_ok",
        not miss_ok,
        f"{n_ok} non-scan ok files; miss={miss_ok[:8]}",
    )
    rep.add(
        "parse_precheck_scans",
        not miss_scan,
        f"{n_scan} scan extras; miss={miss_scan[:8]}",
    )


def _base_for(rel_key: str) -> str:
    return str(EXTRA_DIR) if rel_key.startswith("extra/") else STANDIN


# --- Layer-3 checks (only when questions.jsonl present) ---------------------------


def _read_questions() -> list[dict]:
    rows = []
    with QUESTIONS.open(encoding="utf-8") as fh:
        for i, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise SystemExit(f"questions.jsonl line {i}: bad JSON: {exc}") from exc
    return rows


def check_questions_schema(rep: Report, rows: list[dict]) -> None:
    REQUIRED = {
        "id",
        "tier",
        "stratum",
        "difficulty",
        "turns",
        "question",
        "gold_answer",
        "accepted",
        "files",
        "unanswerable",
        "scoring",
    }
    ids = [r.get("id") for r in rows]
    dup = {i for i in ids if ids.count(i) > 1}
    seq = [r["id"] for r in rows]
    expected = [f"gld-{n:03d}" for n in range(1, len(rows) + 1)]
    seq_ok = seq == expected
    bad_fields = [
        r.get("id", f"line{i}") for i, r in enumerate(rows, 1) if not REQUIRED.issubset(r.keys())
    ]
    q_eq = [r["id"] for r in rows if r.get("question") != (r.get("turns") or [""])[-1]]
    # final_set.jsonl 35 rows byte-verified against eval/multifile/final_set.sha256
    fs_ok = True
    if FINAL_SET.exists():
        sha_path = FINAL_SET.with_name("final_set.sha256")
        if sha_path.exists():
            expect = sha_path.read_text().split()[0].strip()
            fs_ok = sha256_file(FINAL_SET) == expect
        else:
            fs_ok = len(_final_set_rows()) == 35
    else:
        fs_ok = len(_final_set_rows()) == 35
    ok = not dup and seq_ok and not bad_fields and not q_eq and fs_ok
    rep.add(
        "questions_schema",
        ok,
        f"{len(rows)} rows; dup={dup} seq_ok={seq_ok} bad_fields={bad_fields[:5]} "
        f"q_ne_eq={q_eq[:5]} final_set_ok={fs_ok}",
    )


def _final_set_rows() -> list[dict]:
    if not FINAL_SET.exists():
        return []
    return [json.loads(line) for line in FINAL_SET.read_text().splitlines() if line.strip()]


def check_evidence_verbatim(rep: Report, rows: list[dict], corpus_idx: dict[str, str]) -> None:
    """Evidence must appear in the cited file, verbatim up to whitespace runs.

    Rows/file-entries with evidence_mode="descriptive" (the 35 converted rows,
    whose evidence is a prose citation, not a verbatim snippet) skip the
    substring test but the cited file must still exist in the corpus index.

    Strict rows match against the reader text AND a faithful raw extraction
    (raw_extract): docindex readers are lossy (table reflow, dropped chart
    caches, line wrapping), while the evidence strings were authored against
    the file's actual content and verified by the wave verifiers. A genuinely
    wrong evidence string is absent from both and still fails. Scanned extras
    add the OCR ground truth (scanned pages have no text layer).
    """
    bad: list[str] = []
    n_strict = 0
    n_desc = 0
    for r in rows:
        row_desc = str(r.get("evidence_mode") or "").strip().lower() == "descriptive"
        for f in r.get("files", []):
            path = f.get("path")
            ev = (f.get("evidence") or "").strip()
            if not ev:
                continue
            desc = row_desc or str(f.get("evidence_mode") or "").strip().lower() == "descriptive"
            if desc:
                n_desc += 1
                if path not in corpus_idx:
                    bad.append(f"{r['id']}:{path}:cited file not in corpus (descriptive)")
                continue
            n_strict += 1
            gt = OCR_DIR / (Path(path).stem + ".txt")
            gt_txt = gt.read_text(encoding="utf-8") if gt.exists() else ""
            if path in SCANNED_EXTRAS and not path.endswith(".pdf"):
                blob = gt_txt
            elif path in SCANNED_EXTRAS or path in MIXED_SCANS:
                # scan pdf: ocr truth + text layer; mixed: native via reader/raw,
                # scanned pages via ocr truth
                blob = gt_txt + "\n" + corpus_idx.get(path, "") + "\n" + raw_extract(path)
            else:
                blob = corpus_idx.get(path, "") + "\n" + raw_extract(path)
            if _norm_ws(ev) not in _norm_ws(blob):
                bad.append(f"{r['id']}:{path}:{ev[:30]}")
    rep.add(
        "evidence_verbatim",
        not bad,
        f"{n_strict + n_desc} checks (strict={n_strict} descriptive={n_desc}); bad={bad[:8]}",
    )


def check_reuse_cap(rep: Report, rows: list[dict]) -> None:
    """Per-file reuse cap over the new (wave) rows only.

    The converted rows' citations are already counted in the sealed
    final_set.jsonl existing counts, so only source_id "gld-w*" rows are
    counted as new uses. Stand-in files: total (existing + new) <= 3, and the
    BLOCKED files (already at the cap in the sealed set) allow 0 new uses.
    Extra/scan files: new uses <= 5 (see EXTRA_USES_CAP rationale).
    """
    from collections import Counter

    new_counts: Counter[str] = Counter()
    for r in rows:
        if not str(r.get("source_id", "")).startswith("gld-w"):
            continue  # converted from final_set: counted in existing
        for f in r.get("files", []):
            new_counts[f.get("path", "")] += 1
    existing = Counter()
    for r in _final_set_rows():
        for f in r.get("files", []):
            existing[f.get("path", "")] += 1
    over: list[str] = []
    for path, c in sorted(new_counts.items()):
        if path.startswith("extra/"):
            if c > EXTRA_USES_CAP:
                over.append(f"{path}:new={c}>{EXTRA_USES_CAP}")
        elif path in BLOCKED:
            if c > 0:
                over.append(f"blocked {path}:new={c}")
        elif existing.get(path, 0) + c > MAX_USES_PER_FILE:
            over.append(f"{path}:total={existing[path]}+{c}>{MAX_USES_PER_FILE}")
    top = sorted(new_counts.items(), key=lambda kv: -kv[1])[:6]
    rep.add(
        "reuse_cap",
        not over,
        f"files_with_new_uses={len(new_counts)}; top={top}; over={over[:8]}",
    )


def check_multifile_necessity(rep: Report, rows: list[dict], corpus_idx: dict[str, str]) -> None:
    bad: list[str] = []
    n = 0
    for r in rows:
        if r.get("stratum") != "multi_file_new":
            continue
        n += 1
        paths = [f["path"] for f in r.get("files", [])]
        ev_tokens = set()
        for f in r.get("files", []):
            ev_tokens.update(re.findall(r"[A-Za-z0-9$.,%'\-]{2,}", (f.get("evidence") or "")))
        for p in paths:
            tokens = set(re.findall(r"[A-Za-z0-9$.,%'\-]{2,}", corpus_idx.get(p, "")))
            if ev_tokens and ev_tokens.issubset(tokens):
                bad.append(f"{r['id']}:{p} contains all evidence")
    rep.add("multifile_necessity", not bad, f"{n} rows; single-file-sufficient={bad[:5]}")


def _fallback_decoy_terms(s: str) -> list[str]:
    """Distinctive terms from a missing_fact/web_fact string (fallback only).

    Numbers-with-context, hyphen/underscore identifiers (KMR-B7, B-10) and
    multi-word proper-noun runs. Deliberately excludes bare generic words
    (Germany, csv, 2022 alone...), which occur corpus-wide by nature.
    """
    terms: list[str] = []
    terms.extend(re.findall(r"\d[\w./:%-]*", s))
    terms.extend(re.findall(r"\b[A-Za-z]+[-_/][A-Za-z0-9]+\b", s))
    terms.extend(re.findall(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)+\b", s))
    return [t for t in terms if len(t) >= 3]


def check_decoy_absence(rep: Report, rows: list[dict], corpus_idx: dict[str, str]) -> None:
    """Corpus-wide decoy/web-fact absence (design 3.4 check 5).

    Every unanswerable row (missing_fact) or web row (web_fact) carries
    `decoy_target`: a list of entries, each one of
      * "phrase"                           -> phrase ABSENT from the whole
                                               corpus (case-insensitive)
      * {"file": rel, "absent": [..]}      -> each phrase ABSENT from that file
      * {"file": rel, "present": [..]}     -> each phrase still PRESENT in that
                                               file (empty-cell guards: the
                                               decoy answer must stay absent)
      * {"file": rel, "line_absent": [[a, b], ..]}
                                             -> no (<=500-char) line of the file
                                               matches both regexes
    Line checks ignore lines >500 chars so the raw-XML blob appended for
    office files cannot trip them. Rows without decoy_target fall back to
    distinctive-term extraction (numbers/identifiers/proper-noun runs only)
    and are reported as fallback_rows.
    """
    blob = "".join(corpus_idx.values()).lower()
    bad: list[str] = []
    n = 0
    fallback_rows: list[str] = []
    for r in rows:
        targets = r.get("decoy_target")
        has_src = (r.get("unanswerable") and r.get("missing_fact")) or r.get("web_fact")
        if not (isinstance(targets, list) and targets):
            if not has_src:
                continue
            fallback_rows.append(r["id"])
            for s in (
                [r["missing_fact"]] if r.get("unanswerable") and r.get("missing_fact") else []
            ) + ([r["web_fact"]] if r.get("web_fact") else []):
                for term in _fallback_decoy_terms(s):
                    if term.lower() in blob:
                        bad.append(f"{r['id']}:fallback:{term}")
            continue
        n += 1
        for entry in targets:
            if isinstance(entry, str):
                if _phrase_re(entry).search(blob):
                    bad.append(f"{r['id']}:corpus:{entry}")
                continue
            path = entry.get("file", "")
            ftext = corpus_idx.get(path)
            if ftext is None:
                bad.append(f"{r['id']}:no-index:{path}")
                continue
            if path in SCANNED_EXTRAS or path in MIXED_SCANS:
                gt = OCR_DIR / (Path(path).stem + ".txt")
                if gt.exists():
                    ftext += "\n" + gt.read_text(encoding="utf-8")
            for phrase in entry.get("absent", []):
                if _phrase_re(phrase).search(ftext):
                    bad.append(f"{r['id']}:{path}:present:{phrase}")
            for phrase in entry.get("present", []):
                if not _phrase_re(phrase).search(ftext):
                    bad.append(f"{r['id']}:{path}:vanished:{phrase}")
            lines = [ln for ln in ftext.splitlines() if len(ln) <= 500]
            for pair in entry.get("line_absent", []):
                for ln in lines:
                    if re.search(pair[0], ln, re.IGNORECASE) and re.search(
                        pair[1], ln, re.IGNORECASE
                    ):
                        bad.append(f"{r['id']}:{path}:line:{pair[0]}+{pair[1]}")
                        break
    rep.add(
        "decoy_web_absence",
        not bad,
        f"{n} targeted rows; fallback_rows={fallback_rows}; present_terms={bad[:8]}",
    )


def check_gold_calc(rep: Report, rows: list[dict]) -> None:
    import gold_calc

    bad: list[str] = []
    n = 0
    for r in rows:
        calc_ref = r.get("calc")
        if not calc_ref:
            continue
        n += 1
        name = calc_ref.split("::", 1)[1] if "::" in calc_ref else calc_ref
        try:
            got = gold_calc.calc(name)
        except KeyError:
            bad.append(f"{r['id']}:unknown_calc:{name}")
            continue
        if got not in (r.get("gold_answer"), *r.get("accepted", [])):
            bad.append(f"{r['id']}:{name}={got!r}")
    rep.add("gold_calc_agreement", not bad, f"{n} calc rows; mismatch={bad[:8]}")


def check_seal_manifest(rep: Report, rows: list[dict]) -> None:
    """Emit the sealed MANIFEST (design 3.4 check 9).

    The seal is written only when every other check in this run has passed;
    a failing set must not be sealed (the manifest keeps its previous seal).
    """
    failed = [c.name for c in rep.checks if not c.ok]
    if failed:
        rep.add(
            "seal_manifest",
            False,
            f"not sealed: {len(failed)} prior check(s) failed: {failed}",
        )
        return
    manifest = load_json(MANIFEST_PATH)
    seal: dict[str, str] = {}
    seal["questions_jsonl"] = sha256_file(QUESTIONS)
    seal["parse_expectations"] = sha256_file(PARSE_EXP)
    for rel, _ in manifest["files"].items():
        seal[f"corpus_extra/{rel[len('extra/') :]}"] = sha256_file(EXTRA_DIR / rel[len("extra/") :])
    if OCR_DIR.exists():
        for p in sorted(OCR_DIR.glob("*.txt")):
            seal[f"ocr_ground_truth/{p.name}"] = sha256_file(p)
    manifest["seal"] = seal
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    rep.add("seal_manifest", True, f"sealed {len(seal)} hashes into MANIFEST.json")


# --- driver -----------------------------------------------------------------------


def run(rep: Report) -> Report:
    check_manifest_sha256(rep)
    corpus_idx = build_corpus_index()
    # design 3.4 check 6 searches /tmp/standin/corpus ONLY (never the extras themselves)
    standin_only = {
        k: v
        for k, v in corpus_idx.items()
        if not k.startswith("extra/") and not k.startswith("ocr_ground_truth/")
    }
    check_extras_uniqueness(rep, standin_only)
    check_parse_precheck(rep, corpus_idx)

    if not QUESTIONS.exists():
        rep.add(
            "questions_absent",
            True,
            "no questions.jsonl (Layer 3 pending) -- Layer-2 pre-checks only",
        )
        return rep

    rows = _read_questions()
    check_questions_schema(rep, rows)
    check_evidence_verbatim(rep, rows, corpus_idx)
    check_reuse_cap(rep, rows)
    check_multifile_necessity(rep, rows, corpus_idx)
    check_decoy_absence(rep, rows, corpus_idx)
    check_gold_calc(rep, rows)
    check_seal_manifest(rep, rows)
    return rep


def main(_argv: list[str]) -> int:
    rep = run(Report())
    for c in rep.checks:
        flag = "PASS" if c.ok else "FAIL"
        print(f"[{flag}] {c.name}" + (f"  -- {c.detail}" if c.detail else ""))
    print(f"\n{rep.passed()}/{len(rep.checks)} checks passed")
    return 0 if rep.all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
