"""verify_golden.py -- the golden-set invariants from design section 3.4.

With eval/golden/questions.jsonl ABSENT it runs the Layer-2 pre-checks only:
  * MANIFEST sha256 check  (every corpus_extra file matches MANIFEST.json)
  * extras uniqueness      (MANIFEST entity names -> 0 hits across /tmp/standin/corpus)
  * parse-expectation pre-check (every must_contain present in the real extraction;
    scan facts vs ocr_ground_truth/; extra facts vs MANIFEST)
and exits 0.

When questions.jsonl PRESENT it additionally runs: schema/IDs, evidence-verbatim,
the 3-uses-per-file reuse cap (existing counts from eval/multifile/final_set.jsonl
`files` fields), multi-file necessity, corpus-wide decoy/web-fact absence, gold_calc
agreement, and the sealed MANIFEST emission.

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
# design 3.1 blocked files (>=3 existing uses; 0 new rows allowed) + their caps
BLOCKED = {
    "data/worldbank/csv/population_total.csv": 11,
    "data/worldbank/csv/gdp_current_usd.csv": 7,
    "data/worldbank/csv/life_expectancy.csv": 4,
    "data/worldbank/csv/internet_users_pct.csv": 4,
    "notes/Panchalimedu.md": 3,
    "notes/Neuqu_n.md": 3,
}
MAX_USES_PER_FILE = 3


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
    bad: list[str] = []
    n = 0
    for r in rows:
        for f in r.get("files", []):
            path = f.get("path")
            ev = (f.get("evidence") or "").strip()
            if not ev:
                continue
            n += 1
            if path in SCANNED_EXTRAS and not path.endswith(".pdf"):
                gt = OCR_DIR / (Path(path).stem + ".txt")
                blob = gt.read_text(encoding="utf-8") if gt.exists() else ""
            elif path in SCANNED_EXTRAS:  # mixed/scan pdf -> ocr ground truth
                gt = OCR_DIR / (Path(path).stem + ".txt")
                blob = (
                    (gt.read_text(encoding="utf-8") if gt.exists() else "")
                    + "\n"
                    + corpus_idx.get(path, "")
                )
            else:
                blob = corpus_idx.get(path, "")
            if ev not in blob:
                bad.append(f"{r['id']}:{path}:{ev[:30]}")
    rep.add("evidence_verbatim", not bad, f"{n} evidence checks; bad={bad[:8]}")


def check_reuse_cap(rep: Report, rows: list[dict]) -> None:
    from collections import Counter

    new_counts: Counter[str] = Counter()
    for r in rows:
        for f in r.get("files", []):
            new_counts[f.get("path", "")] += 1
    existing = Counter()
    for r in _final_set_rows():
        for f in r.get("files", []):
            existing[f.get("path", "")] += 1
    over: list[str] = []
    for path, c in new_counts.items():
        if c > MAX_USES_PER_FILE:
            over.append(f"{path}:new={c}")
    for path in BLOCKED:
        if new_counts.get(path, 0) > 0:
            over.append(f"blocked {path}:new={new_counts[path]}")
    for path, c in new_counts.items():
        if existing.get(path, 0) + c > MAX_USES_PER_FILE and path not in BLOCKED:
            over.append(f"{path}:total={existing[path]}+{c}")
    rep.add("reuse_cap", not over, f"over={over[:8]}")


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


def check_decoy_absence(rep: Report, rows: list[dict], corpus_idx: dict[str, str]) -> None:
    blob = "".join(corpus_idx.values()).lower()
    bad: list[str] = []
    n = 0
    for r in rows:
        targets = []
        if r.get("unanswerable"):
            mf = r.get("missing_fact")
            targets.extend(re.findall(r"[A-Za-z0-9\-]{3,}", mf or ""))
        if r.get("stratum") == "doc_plus_web_new" and r.get("web_fact"):
            targets.extend(re.findall(r"[A-Za-z0-9\-]{3,}", r["web_fact"]))
        if not targets:
            continue
        n += 1
        for t in targets:
            if t.lower() in blob:
                bad.append(f"{r['id']}:{t}")
    rep.add("decoy_web_absence", not bad, f"{n} rows; present_terms={bad[:8]}")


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
    """Emit the sealed MANIFEST (design 3.4 check 9)."""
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
