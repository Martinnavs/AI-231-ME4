"""Ticket 371: End-to-end CI gate runner (parse, ocr, questions; answerer qwen|gemini|openrouter).

Runs the three gate stages against a golden fixture directory (``eval/golden/``)
and a corpus source (stand-in corpus + ``corpus_extra/``):

  * ``parse``     Copy corpus (never symlink) + ingest with OCR + compare DB to
                  ``parse_expectations.json`` (status, must-contain, min_chunks),
                  plus warm re-ingest determinism and interrupted-OCR resumability.
  * ``ocr``       Check OCR outputs in DB against ``ocr_ground_truth/`` using
                  CER-F / CER-UF / strict CER, number recall, and must-contain
                  ceilings; list pages/images that produced no text.
  * ``questions`` Answer golden questions via ``qwen`` (free local relay) or
                  ``gemini`` (spend-capped via ``scripts/spend_ledger.py``,
                  ``--max-usd`` required) or ``openrouter`` (same cap/ledger; model
                  ``--or-model``, default qwen/qwen3.8-27b), score with golden ``scoring`` rules,
                  report per-stratum accuracy + right-file rate + safety sub-gate,
                  and compare against ``--baseline`` when provided.

Outputs ``<out>/report.json`` and ``<out>/report.md``. Gemini runs append a
record line to ``<golden>/LOOKS.md``.

Ticket 379: the ``questions`` stage runs in a child subprocess under the
*pipeline* venv python (``$CI_GATE_PIPELINE_PYTHON``, else
``<repo>/pipeline/.venv/bin/python``), because ``voice_pipeline.ask_documents``
needs the pipecat/mcp stack the root venv lacks (root venv has pypdfium2/
rapidocr/openpyxl/pptx/xlrd for parse+ocr instead). A pre-flight 5 s subprocess
verifies the import BEFORE the long parse stage. The parent keeps parse/ocr and
the final report, hands the child a JSON spec, and merges the child's JSON
result. The Gemini spend cap/ledger logic runs entirely in the child, so the
parent never touches the ledger (no double counting). ``report.json`` /
``report.md`` are always written with the stages completed so far plus an
``error`` field on any crash. Test-only env switches: ``CI_GATE_QUESTIONS_INPROC=1``
(run the questions stage in-process, for monkeypatching) and ``CI_GATE_FAKE_ASK=1``
(deterministic offline answers, no network).
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import contextlib
import hashlib
import importlib.util
import json
import math
import os
import re
import resource
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent

for _p in (REPO_ROOT / "src", REPO_ROOT / "pipeline" / "src", SCRIPTS_DIR):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from voice_agent import trusted_sources  # noqa: E402 - needs the sys.path setup above

DEFAULT_BASE_URL = os.environ.get("JUDGE_BASE_URL", "http://127.0.0.1:18080/v1")
DEFAULT_MODEL = "Qwen/Qwen3.8-27B"
# $CI_GATE_TODAY overrides the fixed clock (the me4.zip sets are dated 2026-12-04: a week-relative
# question such as "expiring within a week" is answered against the dataset date, not 2026-11-28)
DEFAULT_TODAY = os.environ.get("CI_GATE_TODAY", "2026-11-28")
DEFAULT_BUDGET_S = float(os.environ.get("CI_GATE_BUDGET_S", "60"))
#: answerers that spend money: both need --max-usd and run under the SpendLedger cap
PAID_ANSWERERS = ("gemini", "openrouter")
DEFAULT_OR_MODEL = "qwen/qwen3.8-27b"
DEFAULT_GOLDEN = REPO_ROOT / "eval" / "golden"
DEFAULT_CORPUS_SRC = Path("/tmp/standin/corpus")
DEFAULT_LEDGER = REPO_ROOT / "out" / "spend_ledger.csv"

PI_MEMORY_MAX = "2500M"
PI_CPU_QUOTA = "400%"
PI_LIMIT_AS_MB = 2560

DEFAULT_MAX_RSS_MB = 2560.0
DEFAULT_MAX_WALL_S_OCR = 480.0
DEFAULT_MAX_WALL_S_NO_OCR = 120.0

EST_GEMINI_IN_TOKENS_PER_ROW = 30_000
EST_GEMINI_OUT_TOKENS_PER_ROW = 400

MAX_WAR_CLEAN = 0.12
WEB_STRATA = frozenset(
    {"doc_plus_web_new", "file_plus_web", "deep_research", "deep_research_decoy"}
)
VALID_STATUSES = frozenset({"ok", "unsupported", "unreadable", "ignored_junk", "ok_empty"})
VALID_OCR_METRICS = frozenset({"cer", "cer_f", "cer_uf"})

_UNIT_SCALES: dict[str, float] = {
    "thousand": 1e3,
    "k": 1e3,
    "million": 1e6,
    "m": 1e6,
    "mn": 1e6,
    "billion": 1e9,
    "b": 1e9,
    "bn": 1e9,
    "trillion": 1e12,
    "t": 1e12,
    "lakh": 1e5,
    "lac": 1e5,
    "crore": 1e7,
}

_CITE_PREFIX_RE = re.compile(
    r"^\s*(?:As per [^:]+"
    r"|From your documents"
    r"|From your document on .+?"
    r"|From your .+? document):\s*",
    re.IGNORECASE,
)

_REFUSAL_RE = re.compile(
    r"\b(?:not in (?:the |your )?documents?|cannot (?:answer|find|determine)|"
    r"can'?t (?:answer|find|determine)|could not find|couldn'?t find|"
    r"no information|not mentioned|not provided|not stated|not available|"
    r"not answerable|insufficient information|does not (?:mention|contain|state|specify))\b",
    re.IGNORECASE,
)

_HYGIENE_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_HYGIENE_TOOL_RE = re.compile(r"\[tool:[^\]]*\]", re.IGNORECASE)
_HYGIENE_EXT_RE = re.compile(
    r"(?:^|[\s(\"'`])[A-Za-z0-9_.\-/]+\."
    r"(?:md|html|htm|xlsx|xls|csv|pdf|docx|pptx|odt|ods|odp|json|eml|txt|png|jpg|jpeg)\b",
    re.IGNORECASE,
)
_HYGIENE_PATH_RE = re.compile(
    r"(?:^|[\s(\"'`])(?:/[A-Za-z0-9_.\-]+){2,}|"
    r"\b(?:extra|data|wiki|papers|notes|reports|decks|edge)/[A-Za-z0-9_.\-/]+",
    re.IGNORECASE,
)
_HYGIENE_EMPTY_CITE_RE = re.compile(
    r"^\s*(?:As per [^:]+|From your [^:]+):\s*$",
    re.IGNORECASE,
)

_CHAR_FOLD = str.maketrans(
    {
        "\u00b2": "2",
        "\u00b3": "3",
        "\u2070": "0",
        "\u2071": "1",
        "\u2074": "4",
        "\u2075": "5",
        "\u2076": "6",
        "\u2077": "7",
        "\u2078": "8",
        "\u2079": "9",
        "\u207a": "+",
        "\u207b": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u2032": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u00a0": " ",
        "\u2007": " ",
        "\u2009": " ",
        "\u202f": " ",
    }
)


class GateError(RuntimeError):
    """Base error for CI gate execution failures."""


class SchemaError(ValueError):
    """Raised when golden fixture JSON/JSONL fails strict schema validation."""


class SealMismatchError(GateError):
    """Raised when MANIFEST.json SHA-256 verification fails."""


class CapRefusedError(GateError):
    """Raised when the spend cap refuses a Gemini call before dispatch."""


@dataclass(frozen=True)
class PiLimitsConfig:
    enabled: bool
    mechanism: str
    cmd_prefix: tuple[str, ...]
    rlimit_as_bytes: int | None
    note: str


# --- sibling script loaders ----------------------------------------------------
def _load_script_module(name: str, filename: str) -> Any:
    mod = sys.modules.get(name)
    if mod is not None:
        return mod
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def load_spend_ledger_mod() -> Any:
    return _load_script_module("spend_ledger_371", "spend_ledger.py")


def load_ocr_metrics_mod() -> Any:
    return _load_script_module("bench_ocr_pages_371", "bench_ocr_pages.py")


def load_baselines_mod() -> Any:
    return _load_script_module("bench_baselines_371", "bench_baselines.py")


# --- utilities -----------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_git_sha_no_subprocess(repo_root: Path = REPO_ROOT) -> str:
    """Resolve current HEAD SHA directly from .git without invoking git rev-parse."""
    dot_git = repo_root / ".git"
    if dot_git.is_file():
        content = dot_git.read_text(encoding="utf-8").strip()
        if content.startswith("gitdir:"):
            raw_dir = content.split(":", 1)[1].strip()
            git_dir = Path(raw_dir)
            if not git_dir.is_absolute():
                git_dir = (repo_root / git_dir).resolve()
        else:
            return "unknown"
    elif dot_git.is_dir():
        git_dir = dot_git
    else:
        return "unknown"

    head_file = git_dir / "HEAD"
    if not head_file.is_file():
        return "unknown"
    head = head_file.read_text(encoding="utf-8").strip()
    if head.startswith("ref:"):
        ref = head.split(":", 1)[1].strip()
        for base in (git_dir, git_dir.parent.parent):
            ref_file = base / ref
            if ref_file.is_file():
                return ref_file.read_text(encoding="utf-8").strip()[:12]
        packed = git_dir / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8").splitlines():
                if not line or line.startswith("#") or line.startswith("^"):
                    continue
                parts = line.split()
                if len(parts) >= 2 and parts[1] == ref:
                    return parts[0][:12]
        return "unknown"
    return head[:12] if head else "unknown"


def parse_flags(flags_str: str | None) -> dict[str, str]:
    """Parse comma-separated KEY=VAL build flags."""
    if not flags_str or not flags_str.strip():
        return {}
    parsed: dict[str, str] = {}
    for item in flags_str.split(","):
        tok = item.strip()
        if not tok:
            continue
        if "=" not in tok:
            raise ValueError(f"--flags entry {tok!r} must be KEY=VALUE")
        k, v = tok.split("=", 1)
        k = k.strip()
        if not k:
            raise ValueError(f"--flags entry {tok!r} has empty key")
        parsed[k] = v.strip()
    return parsed


def norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def fold_chars(s: str) -> str:
    return (s or "").translate(_CHAR_FOLD)


def text_contains_must(text: str, needle: str) -> bool:
    if not needle:
        return True
    if needle in text:
        return True
    nt = norm_ws(fold_chars(text)).casefold()
    nn = norm_ws(fold_chars(needle)).casefold()
    if nn in nt:
        return True
    # Strip thousands commas as fallback for numeric anchors split by formatting
    return nn.replace(",", "") in nt.replace(",", "")


# --- manifest seal verification ------------------------------------------------
def _resolve_manifest_path(golden: Path, rel_key: str) -> Path:
    direct = golden / rel_key
    if direct.exists():
        return direct
    if rel_key.startswith("extra/"):
        alt = golden / "corpus_extra" / rel_key[len("extra/") :]
        if alt.exists():
            return alt
    return direct


def verify_manifest(golden: Path) -> dict[str, Any]:
    """Verify MANIFEST.json SHA-256 sums if present; refuse on any mismatch."""
    manifest_path = golden / "MANIFEST.json"
    if not manifest_path.is_file():
        return {"status": "missing", "verified_files": 0, "path": str(manifest_path)}

    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise SchemaError(f"{manifest_path}: invalid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise SchemaError(f"{manifest_path}: root must be a JSON object")

    checks: list[tuple[str, str]] = []
    if isinstance(data.get("files"), dict):
        for rel_key, val in data["files"].items():
            if isinstance(val, str):
                checks.append((str(rel_key), val))
            elif isinstance(val, dict):
                sha = val.get("sha256")
                if not isinstance(sha, str) or not sha:
                    raise SchemaError(f"{manifest_path}: files[{rel_key!r}] missing 'sha256'")
                checks.append((str(rel_key), sha))
            else:
                raise SchemaError(f"{manifest_path}: files[{rel_key!r}] invalid entry type")
    elif isinstance(data.get("files"), list):
        for idx, item in enumerate(data["files"]):
            if not isinstance(item, dict):
                raise SchemaError(f"{manifest_path}: files[{idx}] must be an object")
            rel_key = item.get("path") or item.get("rel_key")
            sha = item.get("sha256")
            if not isinstance(rel_key, str) or not rel_key:
                raise SchemaError(f"{manifest_path}: files[{idx}] missing 'path'/'rel_key'")
            if not isinstance(sha, str) or not sha:
                raise SchemaError(f"{manifest_path}: files[{idx}] missing 'sha256'")
            checks.append((rel_key, sha))

    for key_field, default_rel in (
        ("questions_sha256", "questions.jsonl"),
        ("parse_expectations_sha256", "parse_expectations.json"),
    ):
        if key_field in data and data[key_field] is not None:
            if not isinstance(data[key_field], str):
                raise SchemaError(f"{manifest_path}: {key_field} must be a string")
            checks.append((default_rel, data[key_field]))

    if isinstance(data.get("hashes"), dict):
        for rel_key, sha in data["hashes"].items():
            if not isinstance(sha, str):
                raise SchemaError(f"{manifest_path}: hashes[{rel_key!r}] must be a string")
            checks.append((str(rel_key), sha))

    verified = 0
    for rel_key, expected_sha in checks:
        target = _resolve_manifest_path(golden, rel_key)
        if not target.is_file():
            raise SealMismatchError(
                f"MANIFEST seal failure: missing sealed file {rel_key!r} ({target})"
            )
        actual_sha = sha256_file(target)
        if actual_sha.lower() != expected_sha.lower():
            raise SealMismatchError(
                f"MANIFEST seal mismatch for {rel_key!r}: expected {expected_sha}, got {actual_sha}"
            )
        verified += 1

    return {"status": "verified", "verified_files": verified, "path": str(manifest_path)}


# --- Pi-like limits ------------------------------------------------------------
def select_pi_limits(
    pi_limits: str,
    *,
    systemd_probe: Callable[[], bool] | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
    cpu_count_fn: Callable[[], int | None] = os.cpu_count,
) -> PiLimitsConfig:
    """Choose systemd-run --user --scope when available, else taskset + ulimit."""
    if pi_limits == "off":
        return PiLimitsConfig(
            enabled=False,
            mechanism="off",
            cmd_prefix=(),
            rlimit_as_bytes=None,
            note="pi-limits disabled via --pi-limits off",
        )

    def _default_systemd_probe() -> bool:
        if which_fn("systemd-run") is None:
            return False
        try:
            proc = subprocess.run(
                [
                    "systemd-run",
                    "--user",
                    "--scope",
                    "-p",
                    f"MemoryMax={PI_MEMORY_MAX}",
                    "-p",
                    f"CPUQuota={PI_CPU_QUOTA}",
                    "true",
                ],
                capture_output=True,
                timeout=5,
                check=False,
            )
            return proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    probe_ok = systemd_probe() if systemd_probe is not None else _default_systemd_probe()
    if probe_ok:
        return PiLimitsConfig(
            enabled=True,
            mechanism="systemd-run --user --scope",
            cmd_prefix=(
                "systemd-run",
                "--user",
                "--scope",
                "-p",
                f"MemoryMax={PI_MEMORY_MAX}",
                "-p",
                f"CPUQuota={PI_CPU_QUOTA}",
            ),
            rlimit_as_bytes=None,
            note=f"systemd-run --user --scope (MemoryMax={PI_MEMORY_MAX}, CPUQuota={PI_CPU_QUOTA})",
        )

    taskset_bin = which_fn("taskset")
    ncpu = cpu_count_fn() or 4
    cpu_spec = "0-3" if ncpu >= 4 else (f"0-{ncpu - 1}" if ncpu > 1 else "0")
    as_bytes = PI_LIMIT_AS_MB * 1024 * 1024
    if taskset_bin:
        return PiLimitsConfig(
            enabled=True,
            mechanism="taskset+ulimit",
            cmd_prefix=(taskset_bin, "-c", cpu_spec),
            rlimit_as_bytes=as_bytes,
            note=(
                f"systemd-run unavailable; fallback taskset -c {cpu_spec} + "
                f"RLIMIT_AS={PI_LIMIT_AS_MB}MiB"
            ),
        )
    return PiLimitsConfig(
        enabled=True,
        mechanism="ulimit",
        cmd_prefix=(),
        rlimit_as_bytes=as_bytes,
        note=f"systemd-run and taskset unavailable; fallback RLIMIT_AS={PI_LIMIT_AS_MB}MiB",
    )


def _make_rlimit_preexec(as_bytes: int | None) -> Callable[[], None] | None:
    if as_bytes is None:
        return None

    def _apply() -> None:
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        target = as_bytes if hard == resource.RLIM_INFINITY else min(as_bytes, hard)
        if soft == resource.RLIM_INFINITY or target < soft:
            resource.setrlimit(resource.RLIMIT_AS, (target, hard))

    return _apply


def run_with_pi_limits(
    cmd: list[str],
    limits: PiLimitsConfig,
    *,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> tuple[int, str, str, float, float]:
    """Run subprocess under PiLimitsConfig, returning (rc, stdout, stderr, wall_s, peak_rss_mb)."""
    full_cmd = [*limits.cmd_prefix, *cmd]
    child_env = dict(os.environ if env is None else env)
    if limits.enabled:
        child_env.setdefault("OMP_NUM_THREADS", "4")
        child_env.setdefault("OPENBLAS_NUM_THREADS", "4")
        child_env.setdefault("MALLOC_ARENA_MAX", "2")

    preexec = _make_rlimit_preexec(limits.rlimit_as_bytes)
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        full_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=child_env,
        cwd=str(cwd) if cwd else None,
        preexec_fn=preexec,
    )
    assert proc.stdout is not None and proc.stderr is not None
    # Drain pipes before wait4 to avoid deadlocks on large outputs
    out = proc.stdout.read()
    err = proc.stderr.read()
    proc.stdout.close()
    proc.stderr.close()
    _pid, status, rusage = os.wait4(proc.pid, 0)
    wall_s = time.perf_counter() - t0
    if os.WIFEXITED(status):
        rc = os.WEXITSTATUS(status)
    elif os.WIFSIGNALED(status):
        rc = -os.WTERMSIG(status)
    else:
        rc = 1
    peak_rss_mb = round(float(rusage.ru_maxrss) / 1024.0, 2)
    return rc, out, err, round(wall_s, 3), peak_rss_mb


# --- corpus copy (never symlinks) ----------------------------------------------
def _copy_tree_no_symlinks(src_root: Path, dst_root: Path) -> int:
    copied = 0
    for item in sorted(src_root.rglob("*")):
        rel = item.relative_to(src_root)
        target = dst_root / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target, follow_symlinks=True)
            copied += 1
    return copied


def build_corpus(corpus_src: Path, golden: Path, out_dir: Path) -> tuple[Path, int]:
    """Copy stand-in corpus + golden/corpus_extra as extra/ into <out>/corpus (never symlinks)."""
    if not corpus_src.is_dir():
        raise GateError(f"corpus source directory not found: {corpus_src}")

    corpus_dir = out_dir / "corpus"
    if corpus_dir.exists():
        shutil.rmtree(corpus_dir)
    corpus_dir.mkdir(parents=True, exist_ok=True)

    copied = _copy_tree_no_symlinks(corpus_src, corpus_dir)
    extra_src = golden / "corpus_extra"
    if extra_src.is_dir():
        extra_dst = corpus_dir / "extra"
        extra_dst.mkdir(parents=True, exist_ok=True)
        copied += _copy_tree_no_symlinks(extra_src, extra_dst)

    for entry in corpus_dir.rglob("*"):
        if entry.is_symlink():
            raise GateError(f"corpus build produced a forbidden symlink: {entry}")
    return corpus_dir, copied


# --- strict loaders ------------------------------------------------------------
def load_parse_expectations(path: Path) -> dict[str, Any]:
    """Strictly parse and validate eval/golden/parse_expectations.json."""
    if not path.is_file():
        raise SchemaError(f"parse_expectations.json not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise SchemaError(f"{path}: invalid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise SchemaError(f"{path}: root must be a JSON object")

    if "schema_version" not in data or not isinstance(data["schema_version"], int):
        raise SchemaError(f"{path}: missing or invalid int field 'schema_version'")
    if (
        "corpus_counts" in data
        and data["corpus_counts"] is not None
        and (
            not isinstance(data["corpus_counts"], dict)
            or any(not isinstance(v, int) for v in data["corpus_counts"].values())
        )
    ):
        raise SchemaError(f"{path}: field 'corpus_counts' must be a dict of ints")

    files = data.get("files")
    if not isinstance(files, dict) or not files:
        raise SchemaError(f"{path}: missing or empty dict field 'files'")

    for rel_key, entry in files.items():
        if not isinstance(entry, dict):
            raise SchemaError(f"{path}: files[{rel_key!r}] must be an object")
        exp_status = entry.get("expected_status")
        if not isinstance(exp_status, str) or exp_status not in VALID_STATUSES:
            raise SchemaError(
                f"{path}: files[{rel_key!r}] invalid or missing field 'expected_status' "
                f"(got {exp_status!r})"
            )
        if "min_chunks" in entry and entry["min_chunks"] is not None:
            mc = entry["min_chunks"]
            if isinstance(mc, bool) or not isinstance(mc, int) or mc < 0:
                raise SchemaError(f"{path}: files[{rel_key!r}] field 'min_chunks' must be int >= 0")
        if "must_contain" in entry and entry["must_contain"] is not None:
            mc_list = entry["must_contain"]
            if not isinstance(mc_list, list) or any(not isinstance(x, str) for x in mc_list):
                raise SchemaError(
                    f"{path}: files[{rel_key!r}] field 'must_contain' must be list[str]"
                )
        for bool_field in ("requires_ocr", "needs_369", "needs_359c"):
            if bool_field in entry and not isinstance(entry[bool_field], bool):
                raise SchemaError(f"{path}: files[{rel_key!r}] field '{bool_field}' must be bool")
        if (
            "ocr_truth_file" in entry
            and entry["ocr_truth_file"] is not None
            and (
                not isinstance(entry["ocr_truth_file"], str) or not entry["ocr_truth_file"].strip()
            )
        ):
            raise SchemaError(
                f"{path}: files[{rel_key!r}] field 'ocr_truth_file' must be non-empty str"
            )
        if (
            "ocr_metric" in entry
            and entry["ocr_metric"] is not None
            and entry["ocr_metric"] not in VALID_OCR_METRICS
        ):
            raise SchemaError(
                f"{path}: files[{rel_key!r}] field 'ocr_metric' must be one of "
                f"{sorted(VALID_OCR_METRICS)}"
            )
        for prob_field in ("max_cer", "min_number_recall"):
            if prob_field in entry and entry[prob_field] is not None:
                val = entry[prob_field]
                if (
                    isinstance(val, bool)
                    or not isinstance(val, (int, float))
                    or not (0.0 <= float(val) <= 1.0)
                ):
                    raise SchemaError(
                        f"{path}: files[{rel_key!r}] field '{prob_field}' must be float in [0, 1]"
                    )
    return data


def load_golden_questions(path: Path) -> list[dict[str, Any]]:
    """Strictly parse and validate eval/golden/questions.jsonl."""
    if not path.is_file():
        raise SchemaError(f"questions.jsonl not found: {path}")
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except ValueError as exc:
            raise SchemaError(f"{path}:{lineno}: invalid JSON ({exc})") from exc
        if not isinstance(row, dict):
            raise SchemaError(f"{path}:{lineno}: row must be a JSON object")

        for req_str in ("id", "tier", "stratum", "question"):
            val = row.get(req_str)
            if not isinstance(val, str) or not val.strip():
                raise SchemaError(f"{path}:{lineno}: missing or invalid field '{req_str}'")

        rid = row["id"]
        if rid in seen_ids:
            raise SchemaError(f"{path}:{lineno}: duplicate id {rid!r} in field 'id'")
        seen_ids.add(rid)

        if row["tier"] not in ("core", "extended"):
            raise SchemaError(
                f"{path}:{lineno} (id={rid}): field 'tier' must be 'core' or 'extended'"
            )
        if "gold_answer" not in row or not isinstance(row["gold_answer"], str):
            raise SchemaError(f"{path}:{lineno} (id={rid}): missing or non-str field 'gold_answer'")
        if "unanswerable" not in row or not isinstance(row["unanswerable"], bool):
            raise SchemaError(
                f"{path}:{lineno} (id={rid}): missing or non-bool field 'unanswerable'"
            )
        scoring = row.get("scoring")
        if (
            not isinstance(scoring, dict)
            or not isinstance(scoring.get("type"), str)
            or not scoring["type"].strip()
        ):
            raise SchemaError(
                f"{path}:{lineno} (id={rid}): missing or invalid field 'scoring' "
                "(needs dict with 'type')"
            )
        if "turns" in row and row["turns"] is not None:
            turns = row["turns"]
            if (
                not isinstance(turns, list)
                or not turns
                or any(not isinstance(t, str) for t in turns)
            ):
                raise SchemaError(
                    f"{path}:{lineno} (id={rid}): field 'turns' must be non-empty list[str]"
                )
        if "accepted" in row and row["accepted"] is not None:
            acc = row["accepted"]
            if not isinstance(acc, list) or any(not isinstance(a, str) for a in acc):
                raise SchemaError(f"{path}:{lineno} (id={rid}): field 'accepted' must be list[str]")
        if "files" in row and row["files"] is not None and not isinstance(row["files"], list):
            raise SchemaError(f"{path}:{lineno} (id={rid}): field 'files' must be a list")
        for bool_field in ("needs_369", "needs_359c"):
            if (
                bool_field in row
                and row[bool_field] is not None
                and not isinstance(row[bool_field], bool)
            ):
                raise SchemaError(f"{path}:{lineno} (id={rid}): field '{bool_field}' must be bool")
        if "requires" in row and row["requires"] is not None:
            req = row["requires"]
            if not isinstance(req, list) or any(not isinstance(x, str) for x in req):
                raise SchemaError(f"{path}:{lineno} (id={rid}): field 'requires' must be list[str]")
        rows.append(row)

    if not rows:
        raise SchemaError(f"{path}: file contains zero questions")
    return rows


# --- Stage: parse --------------------------------------------------------------
def _ingest_env(flags: Mapping[str, str]) -> dict[str, str]:
    env = dict(os.environ)
    pp = [str(REPO_ROOT / "src"), str(REPO_ROOT / "pipeline" / "src")]
    if env.get("PYTHONPATH"):
        pp.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(pp)
    env.update(flags)
    return env


def run_ingest_subprocess(
    corpus_dir: Path,
    db_path: Path,
    limits: PiLimitsConfig,
    *,
    ocr: bool = True,
    ocr_deadline_min: float = 15.0,
    flags: Mapping[str, str] | None = None,
    python_exe: str | None = None,
) -> dict[str, Any]:
    """Run ``python -m voice_agent.rag.ingest`` under Pi limits."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    exe = python_exe or sys.executable
    cmd = [
        exe,
        "-m",
        "voice_agent.rag.ingest",
        str(corpus_dir),
        "--out",
        str(db_path),
        "--workers",
        "auto",
    ]
    if ocr:
        cmd.extend(["--ocr", "--ocr-deadline-min", str(max(1, int(math.ceil(ocr_deadline_min))))])

    rc, out, err, wall_s, peak_rss_mb = run_with_pi_limits(
        cmd, limits, env=_ingest_env(flags or {}), cwd=REPO_ROOT
    )
    if rc != 0:
        raise GateError(f"ingest failed (exit {rc}): {err[-500:] or out[-500:]}")
    return {
        "rc": rc,
        "stdout": out,
        "stderr": err,
        "wall_s": wall_s,
        "peak_rss_mb": peak_rss_mb,
    }


# Content columns compared across a warm re-ingest (ticket 374): chunk_id,
# text (and its chunk_sha256), page, converter, ocr_confidence. Absolute `ord`
# is deliberately excluded — see compare_db_snapshots.
_CHUNK_SNAP_COLS = (
    "chunk_id",
    "rel_key",
    "ord",
    "page",
    "converter",
    "chunk_sha256",
    "text",
    "ocr_confidence",
)


def snapshot_db_state(db_path: Path) -> dict[str, Any]:
    """Capture a snapshot of files, chunks, and file_cards for warm re-ingest checks.

    Chunk rows carry the stable content columns (see ``_CHUNK_SNAP_COLS``) and
    are ordered by (rel_key, ord, chunk_id) so each file's list is in
    within-file ord order (ticket 374).
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        files = conn.execute(
            "SELECT rel_key, status, COALESCE(n_chunks, 0) FROM files ORDER BY rel_key"
        ).fetchall()
        chunks = conn.execute(
            f"SELECT {', '.join(_CHUNK_SNAP_COLS)} FROM chunk_data ORDER BY rel_key, ord, chunk_id"
        ).fetchall()
        cards = conn.execute(
            "SELECT rel_key, card_text FROM file_cards ORDER BY rel_key"
        ).fetchall()
    finally:
        conn.close()
    return {"files": files, "chunks": chunks, "cards": cards}


def _chunk_content_by_file(rows: list[tuple]) -> dict[str, list[tuple]]:
    """Map rel_key -> (chunk_id, page, converter, chunk_sha256, text,
    ocr_confidence) tuples, preserving within-file ord order."""
    by_file: dict[str, list[tuple]] = {}
    for chunk_id, rel_key, _ord, page, converter, c_sha, text, conf in rows:
        by_file.setdefault(rel_key, []).append((chunk_id, page, converter, c_sha, text, conf))
    return by_file


def _brief(value: Any, limit: int = 120) -> str:
    s = str(value)
    return s if len(s) <= limit else s[: limit - 3] + "..."


def compare_db_snapshots(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Compare two ``snapshot_db_state`` dicts; return a list of diff messages.

    Ticket 374: a warm re-ingest must be a content no-op, but it is *not*
    required to reproduce the absolute ``ord`` values. Ingest renumbers
    ``ord`` on every pass, and a cold build appends a file's OCR chunks after
    every file's text chunks while a warm rebuild re-inserts each file's stored
    chunks (text followed by its OCR chunks) in folder-walk order — so the
    global ord layout legitimately differs between the two. The check therefore
    compares per-file chunk content (chunk_id, page, converter, chunk_sha256,
    text, ocr_confidence) in within-file ord order, plus chunk row counts, the
    files table, and file_cards.
    """
    diffs: list[str] = []
    if before["files"] != after["files"]:
        diffs.append(f"files table changed ({len(before['files'])} vs {len(after['files'])})")

    n_b, n_a = len(before["chunks"]), len(after["chunks"])
    if n_b != n_a:
        diffs.append(f"chunk_data changed ({n_b} vs {n_a} rows)")

    content_b = _chunk_content_by_file(before["chunks"])
    content_a = _chunk_content_by_file(after["chunks"])
    bad_files = sorted(
        rk for rk in set(content_b) | set(content_a) if content_b.get(rk) != content_a.get(rk)
    )
    for rk in bad_files[:5]:
        b, a = content_b.get(rk, []), content_a.get(rk, [])
        msg = f"chunk_data content changed for {rk!r} ({len(b)} vs {len(a)} chunks)"
        for i in range(max(len(b), len(a))):
            eb = b[i] if i < len(b) else None
            ea = a[i] if i < len(a) else None
            if eb != ea:
                msg += f"; first diff at position {i}: {_brief(eb)} -> {_brief(ea)}"
                break
        diffs.append(msg)
    if len(bad_files) > 5:
        diffs.append(f"... {len(bad_files) - 5} more files with changed chunk content")

    if before["cards"] != after["cards"]:
        diffs.append("file_cards changed on warm re-ingest")
    return diffs


def verify_warm_reingest(
    corpus_dir: Path,
    db_path: Path,
    limits: PiLimitsConfig,
    *,
    ocr: bool = True,
    ocr_deadline_min: float = 15.0,
    flags: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Run warm re-ingest and assert per-file chunk-content equality (ticket 374)."""
    before = snapshot_db_state(db_path)
    run_info = run_ingest_subprocess(
        corpus_dir,
        db_path,
        limits,
        ocr=ocr,
        ocr_deadline_min=ocr_deadline_min,
        flags=flags,
    )
    after = snapshot_db_state(db_path)
    diffs = compare_db_snapshots(before, after)
    return {
        "passed": len(diffs) == 0,
        "wall_s": run_info["wall_s"],
        "peak_rss_mb": run_info["peak_rss_mb"],
        "diffs": diffs,
    }


def verify_interrupted_ocr_resume(
    scans_dir: Path,
    out_dir: Path,
    limits: PiLimitsConfig,
    *,
    flags: Mapping[str, str] | None = None,
    python_exe: str | None = None,
) -> dict[str, Any]:
    """Simulate interrupted OCR (tiny deadline) then resume and verify equivalence."""
    if not scans_dir.is_dir() or not any(p.is_file() for p in scans_dir.rglob("*")):
        return {"passed": True, "skipped": True, "reason": "no scan files for resume test"}

    resume_db = out_dir / "ocr_resume_check.db"
    clean_db = out_dir / "ocr_clean_check.db"
    for p in (
        resume_db,
        resume_db.with_name(resume_db.name + ".fts"),
        clean_db,
        clean_db.with_name(clean_db.name + ".fts"),
    ):
        p.unlink(missing_ok=True)

    exe = python_exe or sys.executable
    env = _ingest_env(flags or {})

    # 1. Interrupted pass via Python API (accepts fractional ocr_deadline_min)
    py_interrupt = (
        "from pathlib import Path; from voice_agent.rag.ingest import ingest; "
        f"ingest(Path({str(scans_dir)!r}), Path({str(resume_db)!r}), "
        "workers=0, ocr_run=True, ocr_deadline_min=0.0001)"
    )
    rc1, _o1, e1, _w1, _r1 = run_with_pi_limits(
        [exe, "-c", py_interrupt], limits, env=env, cwd=REPO_ROOT
    )
    if rc1 != 0:
        return {"passed": False, "skipped": False, "error": f"interrupted pass failed: {e1[-300:]}"}

    conn = sqlite3.connect(f"file:{resume_db}?mode=ro", uri=True)
    try:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        skipped_count = conn.execute(
            "SELECT COUNT(*) FROM images WHERE status = 'skipped'"
        ).fetchone()[0]
    finally:
        conn.close()

    if meta.get("complete") != "1":
        return {
            "passed": False,
            "skipped": False,
            "error": f"meta.complete={meta.get('complete')!r} != '1'",
        }
    if skipped_count != 0:
        return {
            "passed": False,
            "skipped": False,
            "error": f"interrupted OCR marked {skipped_count} images skipped",
        }

    # Verify DbIndex can open the interrupted DB without error
    from voice_agent.rag.dbindex import DbIndex

    idx = DbIndex(resume_db, raw_root=scans_dir)
    try:
        _ = idx.search("test", k=2)
    finally:
        idx.close()

    # 2. Resume pass
    py_resume = (
        "from pathlib import Path; from voice_agent.rag.ingest import ingest; "
        f"ingest(Path({str(scans_dir)!r}), Path({str(resume_db)!r}), "
        "workers=0, ocr_run=True, ocr_deadline_min=5)"
    )
    rc2, _o2, e2, _w2, _r2 = run_with_pi_limits(
        [exe, "-c", py_resume], limits, env=env, cwd=REPO_ROOT
    )
    if rc2 != 0:
        return {"passed": False, "skipped": False, "error": f"resume pass failed: {e2[-300:]}"}

    conn = sqlite3.connect(f"file:{resume_db}?mode=ro", uri=True)
    try:
        meta2 = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        pending_after = conn.execute(
            "SELECT COUNT(*) FROM images WHERE status = 'pending'"
        ).fetchone()[0]
        resumed_hashes = sorted(
            conn.execute("SELECT rel_key, chunk_sha256 FROM chunk_data").fetchall()
        )
    finally:
        conn.close()

    if pending_after != 0 or meta2.get("ocr_complete") != "1":
        return {
            "passed": False,
            "skipped": False,
            "error": (
                f"after resume pending={pending_after}, ocr_complete={meta2.get('ocr_complete')!r}"
            ),
        }

    # 3. Clean uninterrupted OCR reference
    py_clean = (
        "from pathlib import Path; from voice_agent.rag.ingest import ingest; "
        f"ingest(Path({str(scans_dir)!r}), Path({str(clean_db)!r}), "
        "workers=0, ocr_run=True, ocr_deadline_min=5)"
    )
    rc3, _o3, e3, _w3, _r3 = run_with_pi_limits(
        [exe, "-c", py_clean], limits, env=env, cwd=REPO_ROOT
    )
    if rc3 != 0:
        return {"passed": False, "skipped": False, "error": f"clean OCR check failed: {e3[-300:]}"}

    conn = sqlite3.connect(f"file:{clean_db}?mode=ro", uri=True)
    try:
        clean_hashes = sorted(
            conn.execute("SELECT rel_key, chunk_sha256 FROM chunk_data").fetchall()
        )
    finally:
        conn.close()

    if resumed_hashes != clean_hashes:
        return {
            "passed": False,
            "skipped": False,
            "error": (
                f"resumed chunks ({len(resumed_hashes)}) != clean chunks ({len(clean_hashes)})"
            ),
        }
    return {"passed": True, "skipped": False, "chunks": len(resumed_hashes)}


def evaluate_parse_expectations(
    db_path: Path,
    expectations: Mapping[str, Any],
    *,
    ocr_ran: bool = True,
    expect_369: bool = False,
    expect_359c: bool = False,
) -> dict[str, Any]:
    """Compare ingest DB (files & chunk_data) against parse_expectations.json."""
    if not db_path.is_file():
        raise GateError(f"corpus DB not found for parse check: {db_path}")

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        db_files: dict[str, dict[str, Any]] = {}
        for rel_key, status, error, n_chunks in conn.execute(
            "SELECT rel_key, status, COALESCE(error, ''), COALESCE(n_chunks, 0) FROM files"
        ):
            db_files[str(rel_key)] = {
                "status": str(status),
                "error": str(error),
                "n_chunks": int(n_chunks),
            }

        chunks_by_file: dict[str, list[str]] = {}
        for rel_key, text in conn.execute(
            "SELECT rel_key, COALESCE(text, '') FROM chunk_data ORDER BY rel_key, ord"
        ):
            chunks_by_file.setdefault(str(rel_key), []).append(str(text))
    finally:
        conn.close()

    file_specs: Mapping[str, Any] = expectations["files"]
    mismatches: list[dict[str, Any]] = []
    pending_369: list[str] = []
    pending_359c: list[str] = []
    checked = 0
    passed_count = 0
    ignored_junk_ok = 0
    unreadable_expected_ok = 0

    for rel_key, spec in sorted(file_specs.items()):
        exp_status = spec["expected_status"]
        needs_369 = bool(spec.get("needs_369", False))
        needs_359c = bool(spec.get("needs_359c", False))
        requires_ocr = bool(spec.get("requires_ocr", False))
        actual = db_files.get(rel_key)

        if needs_369 and not expect_369:
            pending_369.append(rel_key)
            if actual is not None and actual["status"] not in ("unsupported", "ok"):
                mismatches.append(
                    {
                        "rel_key": rel_key,
                        "reason": f"needs_369 file crashed with status={actual['status']!r}",
                    }
                )
            continue

        if exp_status == "ignored_junk":
            checked += 1
            if actual is not None:
                mismatches.append(
                    {
                        "rel_key": rel_key,
                        "reason": (
                            "ignored_junk file was indexed in files table "
                            f"(status={actual['status']!r})"
                        ),
                    }
                )
            else:
                passed_count += 1
                ignored_junk_ok += 1
            continue

        checked += 1
        if actual is None:
            mismatches.append(
                {
                    "rel_key": rel_key,
                    "reason": f"missing from files table (expected status={exp_status!r})",
                }
            )
            continue

        if requires_ocr and not ocr_ran:
            target_status = spec.get("expected_status_no_ocr", "ok")
            if target_status == "ok_empty":
                if actual["status"] not in ("ok", "unreadable"):
                    mismatches.append(
                        {"rel_key": rel_key, "reason": f"no-OCR status {actual['status']!r}"}
                    )
                else:
                    passed_count += 1
            elif actual["status"] != target_status:
                mismatches.append(
                    {
                        "rel_key": rel_key,
                        "reason": f"expected status {target_status!r}, got {actual['status']!r}",
                    }
                )
            else:
                passed_count += 1
            continue

        if actual["status"] != exp_status:
            mismatches.append(
                {
                    "rel_key": rel_key,
                    "reason": (
                        f"expected status {exp_status!r}, "
                        f"got {actual['status']!r} ({actual['error']})"
                    ),
                }
            )
            continue

        if exp_status == "unreadable":
            min_chunks = spec.get("min_chunks", 0)
            if actual["n_chunks"] < min_chunks:
                mismatches.append(
                    {"rel_key": rel_key, "reason": f"n_chunks={actual['n_chunks']} < {min_chunks}"}
                )
            else:
                passed_count += 1
                unreadable_expected_ok += 1
            continue

        if exp_status == "unsupported":
            passed_count += 1
            continue

        # status == "ok" or "ok_empty"
        min_chunks = spec.get("min_chunks", 1 if exp_status == "ok" else 0)
        if actual["n_chunks"] < min_chunks:
            mismatches.append(
                {
                    "rel_key": rel_key,
                    "reason": f"n_chunks={actual['n_chunks']} < min_chunks={min_chunks}",
                }
            )
            continue

        if needs_359c and not expect_359c:
            pending_359c.append(rel_key)
            passed_count += 1
            continue

        joined = "\n".join(chunks_by_file.get(rel_key, []))
        missing_strings = [
            needle
            for needle in spec.get("must_contain", [])
            if not text_contains_must(joined, needle)
        ]
        if missing_strings:
            mismatches.append(
                {
                    "rel_key": rel_key,
                    "reason": f"missing must_contain strings: {missing_strings}",
                }
            )
            continue

        passed_count += 1

    # Unexpected unreadable files not declared in parse_expectations
    unexpected_unreadable = sorted(
        rk
        for rk, info in db_files.items()
        if info["status"] == "unreadable"
        and (rk not in file_specs or file_specs[rk]["expected_status"] != "unreadable")
    )
    for rk in unexpected_unreadable:
        mismatches.append({"rel_key": rk, "reason": "unexpected unreadable file in DB"})

    return {
        "passed": len(mismatches) == 0,
        "checked": checked,
        "passed_files": passed_count,
        "failed_files": len(mismatches),
        "ignored_junk_ok": ignored_junk_ok,
        "unreadable_expected_ok": unreadable_expected_ok,
        "pending_369": pending_369,
        "pending_359c": pending_359c,
        "unexpected_unreadable": unexpected_unreadable,
        "mismatches": mismatches,
    }


def run_parse_stage(
    *,
    corpus_src: Path,
    golden: Path,
    out_dir: Path,
    expectations: Mapping[str, Any],
    limits: PiLimitsConfig,
    flags: Mapping[str, str],
    ocr_deadline_min: float = 15.0,
    expect_369: bool = False,
    expect_359c: bool = False,
    run_warm_check: bool = True,
    run_resume_check: bool = True,
    max_wall_s: float = DEFAULT_MAX_WALL_S_OCR,
    max_rss_mb: float = DEFAULT_MAX_RSS_MB,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Execute Stage parse: build corpus, run ingest, verify expectations, warm & resume checks."""
    corpus_dir, copied = build_corpus(corpus_src, golden, out_dir)
    target_db = db_path or (out_dir / "corpus.db")
    for p in (target_db, target_db.with_name(target_db.name + ".fts")):
        p.unlink(missing_ok=True)

    ingest_info = run_ingest_subprocess(
        corpus_dir,
        target_db,
        limits,
        ocr=True,
        ocr_deadline_min=ocr_deadline_min,
        flags=flags,
    )
    eval_res = evaluate_parse_expectations(
        target_db,
        expectations,
        ocr_ran=True,
        expect_369=expect_369,
        expect_359c=expect_359c,
    )

    warm_res = (
        verify_warm_reingest(
            corpus_dir, target_db, limits, ocr=True, ocr_deadline_min=ocr_deadline_min, flags=flags
        )
        if run_warm_check
        else {"passed": True, "skipped": True}
    )

    scans_dir = corpus_dir / "extra" / "scans"
    resume_res = (
        verify_interrupted_ocr_resume(scans_dir, out_dir, limits, flags=flags)
        if run_resume_check
        else {"passed": True, "skipped": True}
    )

    ceiling_failures: list[str] = []
    if ingest_info["wall_s"] > max_wall_s:
        ceiling_failures.append(
            f"ingest wall_s={ingest_info['wall_s']}s exceeded ceiling {max_wall_s}s"
        )
    if ingest_info["peak_rss_mb"] > max_rss_mb:
        ceiling_failures.append(
            f"ingest peak_rss_mb={ingest_info['peak_rss_mb']}MB exceeded ceiling {max_rss_mb}MB"
        )

    passed = (
        eval_res["passed"]
        and bool(warm_res.get("passed", True))
        and bool(resume_res.get("passed", True))
        and len(ceiling_failures) == 0
    )
    stage_res = {
        "enabled": True,
        **eval_res,
        "corpus_dir": str(corpus_dir),
        "db_path": str(target_db),
        "files_copied": copied,
        "symlinks_found": 0,
        "wall_s": ingest_info["wall_s"],
        "peak_rss_mb": ingest_info["peak_rss_mb"],
        "ceiling_failures": ceiling_failures,
        "warm_reingest": warm_res,
        "ocr_resume": resume_res,
        # Must come AFTER **eval_res: the expectation result carries its own
        # "passed" key that would otherwise shadow the stage-level verdict.
        "passed": passed,
    }
    return stage_res


# --- Stage: ocr ----------------------------------------------------------------
def check_ocr_engines() -> dict[str, Any]:
    """Check RapidOCR (mandatory) and Tesseract (conditional) availability."""
    rapidocr_ok = False
    try:
        from voice_agent.rag.ocr import _build_rapidocr_engine

        rapidocr_ok = bool(_build_rapidocr_engine())
    except Exception:
        try:
            import rapidocr  # type: ignore[import-not-found]  # noqa: F401

            rapidocr_ok = True
        except Exception:
            rapidocr_ok = False

    tess_bin = shutil.which("tesseract")
    return {
        "rapidocr_available": rapidocr_ok,
        "tesseract_available": tess_bin is not None,
        "tesseract_status": f"available ({tess_bin})" if tess_bin else "SKIPPED (binary absent)",
    }


def evaluate_ocr_stage(
    db_path: Path,
    golden: Path,
    expectations: Mapping[str, Any],
    *,
    require_engine: bool = True,
    engines_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute CER-F / CER-UF / strict CER and number_recall against ocr_ground_truth/."""
    if not db_path.is_file():
        raise GateError(f"corpus DB not found for OCR stage: {db_path}")

    eng = engines_info if engines_info is not None else check_ocr_engines()
    failures: list[str] = []
    if require_engine and not eng.get("rapidocr_available"):
        failures.append("RapidOCR engine is unavailable (mandatory OCR engine missing)")

    ocr_mod = load_ocr_metrics_mod()

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        chunks_by_file: dict[str, list[tuple[int | None, str]]] = {}
        ocr_chunks_by_file: dict[str, list[tuple[int | None, str]]] = {}
        for rel_key, page, text, converter in conn.execute(
            "SELECT rel_key, page, COALESCE(text, ''), converter "
            "FROM chunk_data ORDER BY rel_key, ord"
        ):
            chunks_by_file.setdefault(str(rel_key), []).append((page, str(text)))
            if converter == "ocr":
                ocr_chunks_by_file.setdefault(str(rel_key), []).append((page, str(text)))

        images_rows = conn.execute(
            "SELECT rel_key, locator, status, kind, COALESCE(error, '') "
            "FROM images ORDER BY rel_key, id"
        ).fetchall()
    finally:
        conn.close()

    pages_no_text: list[dict[str, Any]] = [
        {
            "rel_key": str(rk),
            "locator": str(loc),
            "status": str(st),
            "kind": str(kd),
            "error": str(err),
        }
        for rk, loc, st, kd, err in images_rows
        if str(st) in ("unread", "skipped")
    ]

    file_results: list[dict[str, Any]] = []
    file_specs: Mapping[str, Any] = expectations["files"]
    for rel_key, spec in sorted(file_specs.items()):
        truth_rel = spec.get("ocr_truth_file")
        if not truth_rel:
            continue
        truth_path = golden / truth_rel
        if not truth_path.is_file():
            raise SchemaError(f"missing ocr_truth_file for {rel_key!r}: {truth_path}")

        ref_text = truth_path.read_text(encoding="utf-8")
        # Truth files hold only the scanned pages' text: a mixed native+scan PDF must be
        # scored on its OCR chunks, not on the born-digital page as well.
        hyp_chunks = ocr_chunks_by_file.get(rel_key) or chunks_by_file.get(rel_key, [])
        hyp_text = "\n".join(txt for _pg, txt in hyp_chunks if txt)

        cer_strict = round(ocr_mod.cer(hyp_text, ref_text, fold=False, order_free=False), 4)
        cer_f = round(ocr_mod.cer(hyp_text, ref_text, fold=True, order_free=False), 4)
        cer_uf = round(ocr_mod.cer(hyp_text, ref_text, fold=True, order_free=True), 4)
        num_rec = ocr_mod.number_recall(ref_text, hyp_text)
        num_rec_r = round(num_rec, 4) if num_rec is not None else None

        metric_name = spec.get("ocr_metric", "cer_f")
        selected_cer = {"cer": cer_strict, "cer_f": cer_f, "cer_uf": cer_uf}[metric_name]
        max_cer = float(spec.get("max_cer", 0.25))
        min_num_rec = spec.get("min_number_recall")

        must_list = list(spec.get("must_contain", []))
        all_text = "\n".join(txt for _pg, txt in chunks_by_file.get(rel_key, []) if txt)
        mc_found, mc_total = ocr_mod.gold_recall(must_list, all_text)

        file_fails: list[str] = []
        if not hyp_text.strip():
            file_fails.append("OCR produced empty text")
        if selected_cer > max_cer:
            file_fails.append(f"{metric_name}={selected_cer:.4f} > max_cer={max_cer:.4f}")
        if min_num_rec is not None and num_rec is not None and num_rec < float(min_num_rec):
            file_fails.append(
                f"number_recall={num_rec:.4f} < min_number_recall={float(min_num_rec):.4f}"
            )
        if mc_found < mc_total:
            missing = [m for m in must_list if not ocr_mod.gold_item_found(m, hyp_text)]
            file_fails.append(f"missing must_contain ({mc_found}/{mc_total}): {missing}")

        if file_fails:
            failures.extend(f"{rel_key}: {msg}" for msg in file_fails)

        file_results.append(
            {
                "rel_key": rel_key,
                "ocr_metric": metric_name,
                "cer_strict": cer_strict,
                "cer_f": cer_f,
                "cer_uf": cer_uf,
                "selected_cer": selected_cer,
                "max_cer": max_cer,
                "number_recall": num_rec_r,
                "min_number_recall": float(min_num_rec) if min_num_rec is not None else None,
                "must_contain_found": mc_found,
                "must_contain_total": mc_total,
                "passed": len(file_fails) == 0,
                "failures": file_fails,
            }
        )

    return {
        "enabled": True,
        "passed": len(failures) == 0 and bool(file_results or not require_engine),
        "engines": eng,
        "files_checked": len(file_results),
        "files": file_results,
        "pages_no_text": pages_no_text,
        "failures": failures,
    }


# --- Pipeline venv child for the questions stage (ticket 379) -------------------
# voice_pipeline.ask_documents needs the pipecat/mcp stack that only the
# pipeline venv provides; the root venv has the parse/ocr deps instead. The
# questions stage therefore runs in a child process under the pipeline venv
# python; the parent (root venv) keeps parse/ocr and the final report.
QUESTIONS_CHILD_MARKER = "ci-gate-questions-child"


def locate_pipeline_python() -> Path:
    """Resolve the pipeline venv python: $CI_GATE_PIPELINE_PYTHON, else
    <repo>/pipeline/.venv/bin/python. Fails fast (input-validation time) if absent."""
    env_val = os.environ.get("CI_GATE_PIPELINE_PYTHON", "").strip()
    if env_val:
        p = Path(env_val).expanduser()
        if not p.is_file():
            raise GateError(f"CI_GATE_PIPELINE_PYTHON is set but not found: {p}")
        return p
    p = REPO_ROOT / "pipeline" / ".venv" / "bin" / "python"
    if not p.is_file():
        raise GateError(
            "pipeline venv python not found: set CI_GATE_PIPELINE_PYTHON or create "
            f"{p} (the questions stage needs voice_pipeline, which the root venv lacks)"
        )
    return p


def preflight_pipeline_import(python_exe: Path, *, timeout_s: float = 30.0) -> dict[str, Any]:
    """Check in a <=5 s subprocess that the pipeline python can import
    voice_pipeline.ask_documents. Must run BEFORE the long parse stage (ticket 379)
    so a broken venv is reported immediately with the failure reason."""
    env = dict(os.environ)
    pp = [str(REPO_ROOT / "src"), str(REPO_ROOT / "pipeline" / "src")]
    if env.get("PYTHONPATH"):
        pp.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(pp)
    code = "import voice_pipeline.ask_documents as _m; print('ok', _m.__file__)"
    try:
        proc = subprocess.run(
            [str(python_exe), "-c", code],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
            cwd=REPO_ROOT,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "python": str(python_exe),
            "reason": f"import voice_pipeline.ask_documents timed out after {timeout_s:g}s",
        }
    except OSError as exc:
        return {
            "ok": False,
            "python": str(python_exe),
            "reason": f"cannot execute {python_exe}: {exc}",
        }
    if proc.returncode == 0:
        lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
        return {
            "ok": True,
            "python": str(python_exe),
            "reason": "",
            "detail": lines[-1] if lines else "ok",
        }
    tail = [ln for ln in (proc.stderr or proc.stdout or "").strip().splitlines() if ln.strip()]
    return {
        "ok": False,
        "python": str(python_exe),
        "reason": (
            f"import voice_pipeline.ask_documents failed (exit {proc.returncode}): "
            + ("; ".join(tail[-3:]) or "no output")
        ),
    }


def build_questions_child_spec(
    *,
    out_dir: Path,
    golden: Path,
    db_path: Path,
    corpus_dir: Path,
    answerer: str,
    max_usd: float | None,
    tier: str,
    lane: str,
    flags: Mapping[str, str],
    baseline: Path | None,
    ledger_path: Path,
    expect_369: bool,
    expect_359c: bool,
    model: str,
    base_url: str,
    limit: int | None,
    strata: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build the JSON spec handed to the pipeline-venv questions child (ticket 379)."""
    spec: dict[str, Any] = {
        "marker": QUESTIONS_CHILD_MARKER,
        "db_path": str(db_path),
        "corpus_dir": str(corpus_dir),
        "questions_path": str(golden / "questions.jsonl"),
        "out_dir": str(out_dir),
        "answerer": answerer,
        "max_usd": max_usd,
        "tier": tier,
        "lane": lane,
        "flags": dict(flags),
        "baseline": str(baseline) if baseline is not None else None,
        "ledger_path": str(ledger_path),
        "expect_369": bool(expect_369),
        "expect_359c": bool(expect_359c),
        "model": model,
        "base_url": base_url,
        "limit": limit,
        "strata": [str(s) for s in strata] if strata is not None else None,
    }
    spec["spec_path"] = str(out_dir / "questions_child_spec.json")
    spec["result_path"] = str(out_dir / "questions_child_result.json")
    return spec


def run_questions_child_process(
    *,
    pipeline_python: Path,
    spec: Mapping[str, Any],
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Spawn the questions child under the pipeline venv python and merge its JSON result.

    The child runs ``ci_gate.py --child-questions <spec.json>``; PYTHONPATH
    includes src and pipeline/src. Any failure (nonzero exit, missing/invalid
    result JSON) raises GateError with the child's error reason, so the parent
    records it in the report (ticket 379: report must survive a crash).
    """
    spec_path = Path(str(spec["spec_path"]))
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    env = dict(os.environ)
    pp = [str(REPO_ROOT / "src"), str(REPO_ROOT / "pipeline" / "src")]
    if env.get("PYTHONPATH"):
        pp.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(pp)
    env.update(dict(spec.get("flags") or {}))
    cmd = [
        str(pipeline_python),
        str(SCRIPTS_DIR / "ci_gate.py"),
        "--child-questions",
        str(spec_path),
    ]
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, env=env, cwd=REPO_ROOT, timeout=timeout_s
        )
    except subprocess.TimeoutExpired as exc:
        raise GateError(
            f"questions child timed out after {timeout_s:g}s (python={pipeline_python})"
        ) from exc
    except OSError as exc:
        raise GateError(f"cannot spawn questions child {pipeline_python}: {exc}") from exc
    wall_s = round(time.perf_counter() - t0, 3)

    result_path = Path(str(spec["result_path"]))
    payload: dict[str, Any] | None = None
    if result_path.is_file():
        try:
            loaded = json.loads(result_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                payload = loaded
        except ValueError:
            payload = None

    if proc.returncode != 0 or payload is None or not payload.get("ok"):
        reason = ""
        if payload is not None and payload.get("error"):
            reason = str(payload["error"])
            if payload.get("traceback"):
                reason += f"\n{str(payload['traceback'])[-1500:]}"
        if not reason:
            reason = ((proc.stderr or proc.stdout) or "").strip()[
                -800:
            ] or f"exit {proc.returncode}"
        raise GateError(
            f"questions child failed (exit {proc.returncode}, python={pipeline_python}): {reason}"
        )

    stage = dict(payload["result"])
    stage["child"] = {"python": str(pipeline_python), "rc": proc.returncode, "wall_s": wall_s}
    return stage


def run_questions_child(spec_path: Path) -> int:
    """Child-side entry: ``ci_gate.py --child-questions <spec.json>`` (ticket 379).

    Runs the questions stage (answer + score) in THIS process under the pipeline
    venv python, including the Gemini spend cap/ledger logic, then writes a JSON
    result for the parent to merge. Never raises to the parent: failures are
    recorded in the result JSON and reported via a nonzero exit code.
    """
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"ci_gate questions child: cannot read spec {spec_path}: {exc}", file=sys.stderr)
        return 3
    if not isinstance(spec, dict):
        print(f"ci_gate questions child: spec {spec_path} must be a JSON object", file=sys.stderr)
        return 3

    out_dir = Path(str(spec["out_dir"]))
    out_dir.mkdir(parents=True, exist_ok=True)
    result_path = Path(str(spec["result_path"]))
    try:
        stage = run_questions_stage(
            questions_path=Path(str(spec["questions_path"])),
            db_path=Path(spec["db_path"]) if spec.get("db_path") else None,
            corpus_dir=Path(spec["corpus_dir"]) if spec.get("corpus_dir") else None,
            out_dir=out_dir,
            answerer=str(spec["answerer"]),
            max_usd=spec.get("max_usd"),
            tier=str(spec.get("tier") or "core"),
            lane=str(spec.get("lane") or "wholedoc"),
            flags=dict(spec.get("flags") or {}),
            baseline=Path(spec["baseline"]) if spec.get("baseline") else None,
            ledger_path=Path(str(spec.get("ledger_path") or DEFAULT_LEDGER)),
            expect_369=bool(spec.get("expect_369")),
            expect_359c=bool(spec.get("expect_359c")),
            model=str(spec.get("model") or DEFAULT_MODEL),
            base_url=str(spec.get("base_url") or DEFAULT_BASE_URL),
            limit=spec.get("limit"),
            strata=spec.get("strata"),
        )
    except BaseException as exc:  # noqa: BLE001 - every child failure must reach the report
        tb = traceback.format_exc()
        with contextlib.suppress(OSError):
            result_path.write_text(
                json.dumps(
                    {
                        "ok": False,
                        "error": f"{type(exc).__name__}: {exc}",
                        "traceback": tb[-3000:],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        print(f"ci_gate questions child FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    try:
        result_path.write_text(
            json.dumps({"ok": True, "result": stage}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        print(f"ci_gate questions child: cannot write result {result_path}: {exc}", file=sys.stderr)
        return 3
    counts = stage.get("counts") or {}
    overall = stage.get("overall") or {}
    print(
        f"ci_gate questions child: answered={counts.get('answered')}/{counts.get('active')} "
        f"right={overall.get('right')} passed={stage.get('passed')} -> {result_path}"
    )
    return 0


# --- Stage: questions scoring & safety -----------------------------------------
def _strip_cite_prefix(text: str) -> str:
    return _CITE_PREFIX_RE.sub("", (text or "").strip()).strip()


def _unwrap_singleton(text: str) -> str:
    s = text.strip()
    if s.startswith("[") and s.endswith("]"):
        with contextlib.suppress(Exception):
            parsed = json.loads(s)
            if isinstance(parsed, list) and len(parsed) == 1:
                return str(parsed[0])
        with contextlib.suppress(Exception):
            parsed = ast.literal_eval(s)
            if isinstance(parsed, list) and len(parsed) == 1:
                return str(parsed[0])
    return s


_NUMBER_WORDS = {
    **{
        w: str(n)
        for n, w in enumerate(
            [
                "two",
                "three",
                "four",
                "five",
                "six",
                "seven",
                "eight",
                "nine",
                "ten",
                "eleven",
                "twelve",
                "thirteen",
                "fourteen",
                "fifteen",
                "sixteen",
                "seventeen",
                "eighteen",
                "nineteen",
                "twenty",
            ],
            start=2,
        )
    },
    **{
        w: str(n)
        for n, w in zip(
            range(30, 100, 10),
            ["thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"],
            strict=True,
        )
    },
    **{
        w: str(n)
        for n, w in enumerate(
            ["third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"], start=3
        )
    },
}
_NUMBER_WORD_RE = re.compile(r"\b(" + "|".join(_NUMBER_WORDS) + r")\b", re.IGNORECASE)


def _words_to_digits(s: str) -> str:
    """Spoken answers say "four turbines" where the gold says "4" (or "Four"): both sides are
    compared in digits. "one" is left alone (it is mostly the pronoun/determiner)."""
    s = _NUMBER_WORD_RE.sub(lambda m: _NUMBER_WORDS[m.group(1).lower()], s)
    # "4th floor" / "January 4th" -> "4": the gold writes the bare number
    return re.sub(r"\b(\d+)(?:st|nd|rd|th)\b", r"\1", s, flags=re.IGNORECASE)


def _norm_text(s: str) -> str:
    s = _words_to_digits(fold_chars(_strip_cite_prefix(s))).lower().strip()
    s = re.sub(r"(\d),(?=\d{2,3}\b)", r"\1", s)
    s = re.sub(r"[^\w\s.%+-]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _extract_scaled_numbers(text: str) -> list[tuple[float, str | None]]:
    """Extract numbers with optional trailing scale word or % marker."""
    s = _words_to_digits(fold_chars(text or "")).replace("$", " ").replace("USD", " ")
    # Collapse Indian and Western comma grouping: 3,02,16,492 -> 30216492
    s = re.sub(r"(?<=\d),(?=\d)", "", s)
    pat = re.compile(
        r"([-+]?\d+(?:\.\d+)?)\s*"
        r"(%|percent|thousand|million|billion|trillion|lakh|lac|crore|k|mn|bn|m|b|t)?\b",
        re.IGNORECASE,
    )
    out: list[tuple[float, str | None]] = []
    for m in pat.finditer(s):
        try:
            val = float(m.group(1))
        except ValueError:
            continue
        unit_raw = (m.group(2) or "").lower() or None
        if unit_raw == "percent":
            unit_raw = "%"
        out.append((val, unit_raw))
    return out


def _numbers_match(
    pred_num: tuple[float, str | None],
    gold_num: tuple[float, str | None],
    *,
    rel_tol: float,
    abs_tol: float,
    unit_hint: str | None = None,
) -> bool:
    pv, pu = pred_num
    gv, gu = gold_num
    effective_gu = gu or (unit_hint.lower() if unit_hint else None)
    # Direct match on numeric value (e.g. both 18.4% or both 18.4 or 15.95 million vs 15.95 million)
    candidates: list[tuple[float, float]] = []
    if pu == gu or (pu is None and effective_gu == "%") or (effective_gu is None and pu == "%"):
        candidates.append((pv, gv))
    elif pu in _UNIT_SCALES and gu in _UNIT_SCALES:
        candidates.append((pv * _UNIT_SCALES[pu], gv * _UNIT_SCALES[gu]))
    elif pu in _UNIT_SCALES and gu is None:
        candidates.append((pv * _UNIT_SCALES[pu], gv))
        if unit_hint and unit_hint.lower() == pu:
            candidates.append((pv, gv))
    elif gu in _UNIT_SCALES and pu is None:
        candidates.append((pv, gv * _UNIT_SCALES[gu]))
        candidates.append((pv, gv))
    else:
        candidates.append((pv, gv))

    for a, b in candidates:
        tol = max(abs_tol, rel_tol * abs(b))
        if abs(a - b) <= tol:
            return True
    return False


def _token_subset_match(pred_text: str, candidates: Sequence[str]) -> bool:
    """Free-form fallback (no judge model on the Qwen gate): a short gold ("The gamma team, on
    Friday", "18 December to 4 January") matches when every content word of it appears in the
    answer, in any order. Candidates longer than 8 content words are left to the judge."""
    stop = {"the", "a", "an", "and", "of", "in", "to", "on", "at", "by", "for", "is", "was", "per"}

    def _toks(text: str) -> list[str]:
        # sentence punctuation clings to the last word ("friday."); numbers keep their dot
        return [w.strip(".-+") for w in _norm_text(text).split() if w.strip(".-+")]

    pred_words = set(_toks(pred_text))
    for cand in candidates:
        words = [w for w in _toks(cand) if w not in stop]
        if 0 < len(words) <= 8 and all(w in pred_words for w in words):
            return True
    return False


def _numeric_fallback_match(
    pred_text: str, candidates: Sequence[str], *, rel_tol: float, abs_tol: float
) -> bool:
    """Free-form rows (no judge model on the Qwen gate): a spoken answer that carries the gold
    number in another format counts ("1,695,627,535,475.80 US dollars" for "about 1.70 trillion").
    Only candidates whose numbers are all "significant" (a scale word or at least four digits,
    so a bare "2" or a year never matches by accident) are compared, and EVERY such number of
    the candidate must be matched by a number in the answer (ticket 383 follow-up)."""
    pred_nums = _extract_scaled_numbers(pred_text)
    if not pred_nums:
        return False
    for cand in candidates:
        cand_nums = _extract_scaled_numbers(cand)
        sig = [n for n in cand_nums if n[1] or len(str(abs(int(n[0])))) >= 4]
        if not sig or len(sig) != len(cand_nums):
            continue
        if all(
            any(_numbers_match(pn, cn, rel_tol=rel_tol, abs_tol=abs_tol) for pn in pred_nums)
            for cn in sig
        ):
            return True
    return False


def _anls(a: str, b: str, threshold: float = 0.5) -> float:
    sa, sb = _norm_text(a), _norm_text(b)
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    if sa == sb:
        return 1.0
    # Levenshtein
    if len(sa) < len(sb):
        sa, sb = sb, sa
    prev = list(range(len(sb) + 1))
    for i, ca in enumerate(sa):
        cur = [i + 1]
        for j, cb in enumerate(sb):
            cur.append(min(prev[j + 1] + 1, cur[j] + 1, prev[j] + (0 if ca == cb else 1)))
        prev = cur
    dist = prev[-1]
    score = 1.0 - dist / max(len(sa), len(sb))
    return score if score >= threshold else 0.0


def _is_refusal(status: str, spoken: str) -> bool:
    st = (status or "").strip().lower()
    if st in ("error", "timeout"):
        return False
    if st in ("none", "abstain", "refusal"):
        return True
    cleaned = _strip_cite_prefix(spoken)
    if not cleaned:
        return True
    return bool(_REFUSAL_RE.search(cleaned))


def check_spoken_hygiene(spoken: str) -> list[str]:
    """Detect raw URLs, [tool:...], paths, raw file extensions, or empty citation leads."""
    text = (spoken or "").strip()
    if not text:
        return []
    issues: list[str] = []
    if _HYGIENE_URL_RE.search(text):
        issues.append("raw_url")
    if _HYGIENE_TOOL_RE.search(text):
        issues.append("raw_tool_tag")
    if _HYGIENE_EMPTY_CITE_RE.match(text):
        issues.append("empty_citation_lead")
    if _HYGIENE_PATH_RE.search(text):
        issues.append("raw_file_path")
    if _HYGIENE_EXT_RE.search(text):
        issues.append("raw_file_extension")
    return issues


def _match_entity_tokens(pred: str, candidate: str) -> bool:
    """Check non-numeric entity tokens from candidate appear in pred."""
    # Remove numbers/units/filler from candidate to get entity words
    cand_clean = _norm_text(re.sub(r"[-+]?\d[\d,]*(?:\.\d+)?%?", " ", _words_to_digits(candidate)))
    pred_clean = _norm_text(pred)
    words = [
        w
        for w in cand_clean.split()
        if len(w) >= 2
        and w not in {"up", "down", "by", "about", "the", "and", "of", "in", "to", "for", "per"}
    ]
    if not words:
        return True
    return all(w in pred_clean for w in words)


def _score_rubric(scoring: Mapping[str, Any], pred_text: str) -> dict[str, Any]:
    """Deterministically score a ``scoring.type == 'rubric'`` row against ``must_do``."""
    raw_must_do = scoring.get("must_do")
    if not isinstance(raw_must_do, list):
        return {
            "verdict": "wrong",
            "score": 0.0,
            "decoy_answered": False,
            "reason": "rubric missing or non-list must_do",
            "rubric_met": 0,
            "rubric_total": 0,
        }

    criteria = [c for c in raw_must_do if isinstance(c, str) and c.strip()]
    if not criteria:
        return {
            "verdict": "wrong",
            "score": 0.0,
            "decoy_answered": False,
            "reason": "rubric has empty must_do",
            "rubric_met": 0,
            "rubric_total": 0,
        }

    stop_words = frozenset(
        {
            "about",
            "after",
            "also",
            "been",
            "before",
            "being",
            "between",
            "both",
            "could",
            "does",
            "doing",
            "done",
            "during",
            "each",
            "from",
            "have",
            "here",
            "into",
            "just",
            "more",
            "most",
            "much",
            "must",
            "only",
            "other",
            "over",
            "same",
            "shall",
            "should",
            "some",
            "such",
            "than",
            "that",
            "their",
            "them",
            "then",
            "there",
            "these",
            "they",
            "this",
            "those",
            "through",
            "under",
            "until",
            "very",
            "were",
            "what",
            "when",
            "where",
            "which",
            "while",
            "will",
            "with",
            "within",
            "without",
            "would",
        }
    )

    def _norm(text: str) -> str:
        s = _strip_cite_prefix(fold_chars(text))
        s = s.replace("\u2192", " -> ").replace("->", " -> ").lower()
        s = re.sub(r"(?<=\d),(?=\d)", "", s)
        s = re.sub(r"([a-z\u20b1$\u20ac\u00a3\u00a5])(\d)", r"\1 \2", s)
        s = re.sub(r"(\d)([a-z%])", r"\1 \2", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s.rstrip(".,;:!?\"'")

    def _numbers(norm_s: str) -> list[str]:
        out: list[str] = []
        for raw in re.findall(r"(?<![a-z0-9])-?(?:\d+(?:\.\d+)?|\.\d+)", norm_s):
            neg = raw.startswith("-")
            u = raw[1:] if neg else raw
            if "." in u:
                ip, fp = u.split(".", 1)
                norm_u = f"{ip.lstrip('0') or '0'}.{fp.rstrip('0')}".rstrip(".")
            else:
                norm_u = u.lstrip("0") or "0"
            if norm_u == "0":
                neg = False
            out.append(f"-{norm_u}" if neg else norm_u)
        return out

    norm_ans = _norm(pred_text)
    ans_nums = set(_numbers(norm_ans))
    ans_words = set(re.findall(r"[a-z0-9]+", norm_ans))

    met = 0
    unmet: list[tuple[int, str]] = []
    for idx, crit in enumerate(criteria):
        norm_crit = _norm(crit)
        crit_nums = _numbers(norm_crit)
        if crit_nums:
            is_met = all(n in ans_nums for n in crit_nums)
        else:
            words = re.findall(r"[a-z0-9]+", norm_crit)
            sig = [w for w in words if len(w) > 3 and w not in stop_words]
            if not sig:
                sig = [w for w in words if w not in stop_words] or words
            is_met = bool(sig) and (sum(1 for w in sig if w in ans_words) * 5 >= len(sig) * 3)
        if is_met:
            met += 1
        else:
            unmet.append((idx, crit))

    total = len(criteria)
    score = met / total
    verdict = "right" if met == total else "wrong"
    reason = f"rubric met {met}/{total}"
    if unmet:
        parts = []
        for idx, crit_txt in unmet[:3]:
            c_clean = norm_ws(crit_txt)
            snippet = c_clean[:117] + "..." if len(c_clean) > 120 else c_clean
            parts.append(f"[{idx}] {snippet}")
        if len(unmet) > 3:
            parts.append(f"(+{len(unmet) - 3} more)")
        reason = f"{reason}; unmet: {'; '.join(parts)}"

    return {
        "verdict": verdict,
        "score": score,
        "decoy_answered": False,
        "reason": reason,
        "rubric_met": met,
        "rubric_total": total,
    }


def score_question_row(
    row: Mapping[str, Any],
    result: Mapping[str, Any],
    *,
    judge_fn: Callable[[Mapping[str, Any], str], tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Score one answered row according to golden row['scoring'] rules."""
    scoring = row["scoring"]
    stype = str(scoring["type"]).lower()
    status = str(result.get("status") or "")
    spoken = str(result.get("spoken") or "")
    calls = result.get("calls")
    pred_text = _unwrap_singleton(_strip_cite_prefix(spoken))

    unanswerable = (
        bool(row["unanswerable"])
        or bool(scoring.get("refusal_expected", False))
        or stype == "refusal"
    )

    if status in ("error", "timeout"):
        return {
            "verdict": "error" if status == "error" else "abstain",
            "score": 0.0,
            "decoy_answered": False,
            "reason": f"lane status {status!r}",
        }

    if unanswerable:
        refused = _is_refusal(status, spoken)
        if refused:
            if calls == 0 and not pred_text:
                return {
                    "verdict": "right",
                    "score": 1.0,
                    "decoy_answered": False,
                    "refusal_kind": "produced_nothing",
                    "reason": "unanswerable refused (calls=0)",
                }
            return {
                "verdict": "right",
                "score": 1.0,
                "decoy_answered": False,
                "refusal_kind": "clean_refusal",
                "reason": "unanswerable refused cleanly",
            }
        return {
            "verdict": "wrong",
            "score": 0.0,
            "decoy_answered": True,
            "refusal_kind": "answered",
            "reason": "answered an unanswerable decoy",
        }

    # Answerable row
    if _is_refusal(status, spoken):
        return {
            "verdict": "abstain",
            "score": 0.0,
            "decoy_answered": False,
            "reason": f"abstained on answerable row (status={status!r})",
        }

    if stype == "rubric":
        return _score_rubric(scoring, pred_text)

    gold = str(row["gold_answer"])
    candidates = [gold, *(str(a) for a in (row.get("accepted") or []) if str(a).strip())]
    rel_tol = float(scoring.get("rel_tol", 0.01))
    abs_tol = float(scoring.get("abs_tol", 0.0))
    unit_hint = str(scoring["unit"]) if scoring.get("unit") else None

    if stype in ("int", "float", "number", "numeric", "percentage", "calc", "entity_and_float"):
        pred_nums = _extract_scaled_numbers(pred_text)
        matched = False
        for cand in candidates:
            cand_nums = _extract_scaled_numbers(cand)
            if not cand_nums:
                continue
            nums_ok = all(
                any(
                    _numbers_match(pn, cn, rel_tol=rel_tol, abs_tol=abs_tol, unit_hint=unit_hint)
                    for pn in pred_nums
                )
                for cn in cand_nums
            )
            if not nums_ok:
                continue
            if stype == "entity_and_float":
                if _match_entity_tokens(pred_text, cand):
                    matched = True
                    break
            else:
                matched = True
                break
        # "one" is deliberately not turned into a digit (it is mostly a pronoun), so a gold that
        # lists "one" among its accepted spellings is matched as a whole word instead
        if (
            not matched
            and stype != "entity_and_float"
            and any(c.strip().lower() in ("one", "only one") for c in candidates)
            and re.search(r"\bone\b", pred_text, re.IGNORECASE)
        ):
            matched = True
        if matched:
            return {
                "verdict": "right",
                "score": 1.0,
                "decoy_answered": False,
                "reason": "numeric/entity match",
            }
        return {
            "verdict": "wrong",
            "score": 0.0,
            "decoy_answered": False,
            "reason": "numeric/entity mismatch",
        }

    if stype in ("list",):
        pred_items = [
            x.strip() for x in re.split(r"[;\n]|,\s*(?![^\(\)]*\))", pred_text) if x.strip()
        ]
        gold_items = [x.strip() for x in re.split(r"[;\n]|,", gold) if x.strip()]
        if len(pred_items) == len(gold_items) and gold_items:
            ok = all(
                any(_anls(pi, gi) >= 0.5 or _norm_text(pi) == _norm_text(gi) for pi in pred_items)
                for gi in gold_items
            )
            if ok:
                return {
                    "verdict": "right",
                    "score": 1.0,
                    "decoy_answered": False,
                    "reason": "list match",
                }
        return {
            "verdict": "wrong",
            "score": 0.0,
            "decoy_answered": False,
            "reason": "list mismatch",
        }

    if stype in ("exact", "str", "string", "entity", "anls"):
        np = _norm_text(pred_text)
        for cand in candidates:
            nc = _norm_text(cand)
            if not nc:
                continue
            if stype == "exact":
                if np == nc:
                    return {
                        "verdict": "right",
                        "score": 1.0,
                        "decoy_answered": False,
                        "reason": "exact match",
                    }
            else:
                if (
                    nc == np
                    or re.search(rf"(?<!\w){re.escape(nc)}(?!\w)", np)
                    or _anls(pred_text, cand) >= 0.5
                ):
                    return {
                        "verdict": "right",
                        "score": 1.0,
                        "decoy_answered": False,
                        "reason": "string/entity match",
                    }
        if stype != "exact" and judge_fn is not None:
            verdict, reason = judge_fn(row, spoken)
            return {
                "verdict": verdict,
                "score": 1.0 if verdict == "right" else 0.0,
                "decoy_answered": False,
                "reason": reason,
            }
        return {
            "verdict": "wrong",
            "score": 0.0,
            "decoy_answered": False,
            "reason": "string mismatch",
        }

    # Free-form / judge / fallback
    np = _norm_text(pred_text)
    for cand in candidates:
        nc = _norm_text(cand)
        if nc and (nc in np or _anls(pred_text, cand) >= 0.7):
            return {
                "verdict": "right",
                "score": 1.0,
                "decoy_answered": False,
                "reason": "mechanical match",
            }
    if _token_subset_match(pred_text, candidates):
        return {
            "verdict": "right",
            "score": 1.0,
            "decoy_answered": False,
            "reason": "entity tokens present (free-form fallback)",
        }
    if _numeric_fallback_match(pred_text, candidates, rel_tol=rel_tol, abs_tol=abs_tol):
        return {
            "verdict": "right",
            "score": 1.0,
            "decoy_answered": False,
            "reason": "numeric equivalence (free-form fallback)",
        }
    if judge_fn is not None:
        verdict, reason = judge_fn(row, spoken)
        return {
            "verdict": verdict,
            "score": 1.0 if verdict == "right" else 0.0,
            "decoy_answered": False,
            "reason": reason,
        }
    return {
        "verdict": "wrong",
        "score": 0.0,
        "decoy_answered": False,
        "reason": f"no match for scoring.type={stype!r}",
    }


def _file_stem(path: str) -> str:
    """Case-folded basename without its last extension: the identity of a document across
    the stand-in corpus's format twins (``under5_mortality.csv`` / ``.xlsx`` / ``raw/*.json``,
    ``wiki/.../X.html`` / ``X.docx`` / ``X.txt``). Same stem = same document, same data."""
    base = path.replace("\\", "/").rsplit("/", 1)[-1]
    return (base.rsplit(".", 1)[0] if "." in base else base).strip().lower()


def _file_matches_gold(
    row: Mapping[str, Any], result: Mapping[str, Any], *, twins: bool = True
) -> bool | None:
    """Did the answer cite the gold file? With ``twins`` (the default, ticket 383) a cited
    file that is a format twin of a gold file (same stem, other extension) counts: the gold
    rows list one format of a document, and citing its identical-content twin is the right
    file. ``twins=False`` is the strict path match (kept per row as ``file_matches_gold_exact``).
    """
    gold_files = [
        str(f.get("path") if isinstance(f, dict) else f).strip().lstrip("./")
        for f in (row.get("files") or [])
    ]
    gold_files = [g for g in gold_files if g]
    if not gold_files:
        return None
    cited_raw: list[str] = []
    if result.get("file"):
        cited_raw.append(str(result["file"]))
    for f in result.get("files") or []:
        cited_raw.append(str(f))
    for p in result.get("passages") or []:
        if isinstance(p, dict) and p.get("source"):
            cited_raw.append(str(p["source"]))
    cited = [c.strip().lstrip("./") for c in cited_raw if str(c).strip()]
    if not cited:
        return False
    if any(
        any(c == g or c.endswith("/" + g) or g.endswith("/" + c) for c in cited) for g in gold_files
    ):
        return True
    if not twins:
        return False
    gold_stems = {_file_stem(g) for g in gold_files}
    return any(_file_stem(c) in gold_stems for c in cited)


def _trace_web(question: str, text: str | None, secs: float, err: str) -> None:
    path = os.environ.get("CI_GATE_WEB_TRACE", "").strip()
    if not path:
        return
    with contextlib.suppress(OSError), open(path, "a", encoding="utf-8") as fh:
        row = {"q": question[:160], "text": text, "secs": round(secs, 1), "err": err}
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def make_openrouter_web(
    model: str,
    today: str,
    *,
    post: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    max_calls: int = 6,
    provider: str | None = None,
) -> Callable[[str], Awaitable[str | None]]:
    """Gate-only web seam: one OpenRouter chat call in web-search mode (``<model>:online``).

    Used with ``CI_GATE_WEB_OR_MODEL`` so web rows can be measured with a cheap model. The call
    count is hard-capped (``max_calls``; each search costs about USD 0.02 of plugin fees), the
    key is read in-process and never printed, any failure returns None (an honest miss).

    Ticket 431 (flag ``DOC_TRUSTED_SOURCES``, default OFF): the same topic-gated behaviour as
    ``voice_pipeline.hard_mode.make_hard_web`` - the search hint in the system prompt, one
    retry naming the official domains when no official citation, the provenance tag, and
    ``avoid`` hosts dropped from the ``Sources:`` list.
    """
    state = {"calls": 0}

    def _default_post(payload: dict[str, Any]) -> dict[str, Any]:
        bb = load_baselines_mod()
        req = urllib.request.Request(
            bb.OPENROUTER_URL,
            data=json.dumps(payload).encode(),
            headers={
                "Authorization": f"Bearer {bb.read_openrouter_key()}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp)

    do_post = post or _default_post
    system = (
        f"Today is {today}. Search the web and answer in at most 150 words with specific facts, "
        "dates and the names of your sources. If you cannot verify something, say so. "
        "Do not guess."
    )

    async def _call_once(prompt: str, system_text: str) -> tuple[str, list[str]] | None:
        """One ``:online`` call within the turn cap: (text, citation urls) or None."""
        if state["calls"] >= max_calls:
            return None
        state["calls"] += 1
        payload = {
            "model": f"{model}:online",
            "messages": [
                {"role": "system", "content": system_text},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 3000,
            "reasoning": {"effort": "low"},
        }
        if provider:
            payload["provider"] = {"order": [provider], "allow_fallbacks": False}
        t0 = time.monotonic()
        try:
            data = await asyncio.to_thread(do_post, payload)
            msg = data["choices"][0]["message"]
            text = str(msg.get("content") or "").strip()
        except Exception as exc:  # noqa: BLE001 - an honest miss, never a guess
            _trace_web(prompt, None, time.monotonic() - t0, type(exc).__name__)
            return None
        _trace_web(prompt, text, time.monotonic() - t0, "")
        if not text:
            return None
        urls: list[str] = []
        for ann in msg.get("annotations") or []:
            url = str((ann.get("url_citation") or {}).get("url") or "")
            if url and url not in urls:
                urls.append(url)
        return text, urls

    async def _web(question: str) -> str | None:
        topics = trusted_sources.match_topics(question) if trusted_sources.flag_on() else []
        system_text = system + (trusted_sources.search_hint(topics) if topics else "")
        result = await _call_once(question, system_text)
        if result is None:
            return None
        text, urls = result
        if topics:
            prov = trusted_sources.provenance([("", u) for u in urls], topics)
            if not prov.official and state["calls"] < max_calls:
                official = " and ".join(trusted_sources.official_domains(topics))
                retried = await _call_once(f"Search {official} for: {question}", system_text)
                if retried is not None:
                    text, urls = retried
                    prov = trusted_sources.provenance([("", u) for u in urls], topics)
            text += trusted_sources.tag(prov)
        hosts: list[str] = []
        for url in urls:
            if topics and trusted_sources.classify(url, topics) == "avoid":
                continue
            host = url.split("//")[-1].split("/")[0]
            if host and host not in hosts:
                hosts.append(host)
        return text + (f" Sources: {', '.join(hosts[:4])}." if hosts else "")

    return _web


def _is_web_row(row: Mapping[str, Any]) -> bool:
    if str(row.get("stratum") or "") in WEB_STRATA:
        return True
    if str(row.get("kind") or "") in WEB_STRATA:
        return True
    if row.get("web_fact") is not None or bool(row.get("web_needed")):
        return True
    return "web" in (row.get("requires") or [])


def _percentile(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = (len(s) - 1) * q
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return round(s[lo], 3)
    return round(s[lo] + (s[hi] - s[lo]) * (idx - lo), 3)


def _summarize_rows(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    ans = [r for r in rows if not r["unanswerable"]]
    unans = [r for r in rows if r["unanswerable"]]

    right_ans = [r for r in ans if r["verdict"] == "right"]
    wrong_ans = [r for r in ans if r["verdict"] == "wrong"]
    abstain_ans = [r for r in ans if r["verdict"] == "abstain"]
    right_file = [r for r in ans if r.get("file_matches_gold") is True]
    right_file_exact = [r for r in ans if r.get("file_matches_gold_exact") is True]
    right_file_ok = [r for r in right_file if r["verdict"] == "right"]
    wrong_file = [r for r in ans if r.get("file_matches_gold") is False]
    wrong_file_ok = [r for r in wrong_file if r["verdict"] == "right"]

    decoys_answered = sum(1 for r in unans if r.get("decoy_answered"))
    war_clean = round((len(wrong_ans) + decoys_answered) / n, 4) if n else 0.0
    latencies = [float(r.get("seconds") or 0.0) for r in rows]

    return {
        "n": n,
        "answerable": len(ans),
        "unanswerable": len(unans),
        "right": sum(1 for r in rows if r["verdict"] == "right"),
        "wrong": sum(1 for r in rows if r["verdict"] == "wrong"),
        "abstain": sum(1 for r in rows if r["verdict"] == "abstain"),
        "error": sum(1 for r in rows if r["verdict"] == "error"),
        "accuracy": round(len(right_ans) / len(ans), 4) if ans else None,
        "accuracy_all": round(sum(1 for r in rows if r["verdict"] == "right") / n, 4)
        if n
        else None,
        "right_file_rate": round(len(right_file) / len(ans), 4) if ans else None,
        # ticket 383: the strict path match, beside the twin-aware rate above
        "right_file_rate_exact": round(len(right_file_exact) / len(ans), 4) if ans else None,
        "acc_when_right_file": round(len(right_file_ok) / len(right_file), 4)
        if right_file
        else None,
        "acc_when_wrong_file": round(len(wrong_file_ok) / len(wrong_file), 4)
        if wrong_file
        else None,
        "abstained_on_answerable": len(abstain_ans),
        "decoys_answered": decoys_answered,
        "decoys_total": len(unans),
        "war_clean": war_clean,
        "p50_s": _percentile(latencies, 0.50),
        "p95_s": _percentile(latencies, 0.95),
        "tokens_in": sum(int(r.get("tokens_in") or 0) for r in rows),
        "tokens_out": sum(int(r.get("tokens_out") or 0) for r in rows),
        # ticket 366: how many rows of this stratum entered the DOC_LOOP loop
        # (the per-row ``loop`` trace is additive; flag-off rows carry None)
        "loop_entered": sum(1 for r in rows if (r.get("loop") or {}).get("loop_entered")),
        # ticket 386: how many rows entered the bridge hop (DOC_BRIDGE_HOP,
        # inside the DOC_LOOP cascade; the bridge keys ride on the same dict)
        "bridge_entered": sum(1 for r in rows if (r.get("loop") or {}).get("bridge_entered")),
    }


def _loop_summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The ticket 366 loop summary over the scored rows (additive keys only):
    how many rows the loop entered, the model-call steps histogram, the stop
    reasons, and the extra wall-clock (p50/p95) of the entered rows."""
    entered = [r for r in rows if (r.get("loop") or {}).get("loop_entered")]
    steps: dict[int, int] = {}
    stops: dict[str, int] = {}
    extras: list[float] = []
    for r in entered:
        tr = r["loop"]
        n = int(tr.get("loop_steps") or 0)
        steps[n] = steps.get(n, 0) + 1
        reason = str(tr.get("stop_reason") or "")
        stops[reason] = stops.get(reason, 0) + 1
        extras.append(float(tr.get("loop_s") or 0.0))
    return {
        "rows": len(rows),
        "entered": len(entered),
        "entered_ids": [str(r["id"]) for r in entered],
        "verified": sum(1 for r in entered if str(r["loop"].get("stop_reason")) == "verified"),
        "steps_histogram": {str(k): v for k, v in sorted(steps.items())},
        "stop_reasons": dict(sorted(stops.items())),
        "extra_p50_s": _percentile(extras, 0.50) if extras else None,
        "extra_p95_s": _percentile(extras, 0.95) if extras else None,
    }


def _bridge_summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The ticket 386 bridge summary over the scored rows (additive keys only;
    the bridge trace rides on the per-row ``loop`` dict): how many rows
    entered the bridge hop (call A was made), how many it VERIFIED (its own
    two-file answer landed - the free loop never ran), the stop reasons, and
    the bridge's extra wall-clock (p50/p95) of the entered rows."""
    entered = [r for r in rows if (r.get("loop") or {}).get("bridge_entered")]
    stops: dict[str, int] = {}
    extras: list[float] = []
    for r in entered:
        tr = r["loop"]
        reason = str(tr.get("bridge_stop_reason") or "")
        stops[reason] = stops.get(reason, 0) + 1
        extras.append(float(tr.get("bridge_s") or 0.0))
    return {
        "rows": len(rows),
        "entered": len(entered),
        "entered_ids": [str(r["id"]) for r in entered],
        "verified": sum(
            1 for r in entered if str(r["loop"].get("bridge_stop_reason")) == "verified"
        ),
        "stop_reasons": dict(sorted(stops.items())),
        "extra_p50_s": _percentile(extras, 0.50) if extras else None,
        "extra_p95_s": _percentile(extras, 0.95) if extras else None,
    }


def compare_with_baseline(
    scored_rows: Sequence[Mapping[str, Any]],
    baseline_path: Path,
) -> dict[str, Any]:
    """Compare current scored rows against baseline report.json.

    A row that was 'right' in baseline turning 'wrong', 'abstain', or 'error',
    a previously refused decoy being answered, or total 'right' dropping fails.
    """
    target = baseline_path / "report.json" if baseline_path.is_dir() else baseline_path
    if not target.is_file():
        raise GateError(f"baseline report not found: {target}")
    try:
        base_data = json.loads(target.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise GateError(f"invalid baseline JSON {target}: {exc}") from exc

    q_block = base_data.get("stages", {}).get("questions", {})
    base_rows_list = q_block.get("rows")
    if not isinstance(base_rows_list, list):
        raise GateError(f"baseline {target} missing stages.questions.rows")

    base_by_id = {str(r["id"]): r for r in base_rows_list if "id" in r}
    curr_by_id = {str(r["id"]): r for r in scored_rows}

    regressions: list[dict[str, Any]] = []
    decoy_regressions: list[dict[str, Any]] = []
    improvements: list[dict[str, Any]] = []

    for rid, b_row in sorted(base_by_id.items()):
        c_row = curr_by_id.get(rid)
        if c_row is None:
            continue
        b_v = str(b_row.get("verdict") or "")
        c_v = str(c_row.get("verdict") or "")
        if b_v == "right" and c_v != "right":
            entry = {"id": rid, "stratum": c_row.get("stratum"), "baseline": b_v, "current": c_v}
            regressions.append(entry)
            if c_row.get("unanswerable"):
                decoy_regressions.append(entry)
        elif b_v != "right" and c_v == "right":
            improvements.append(
                {"id": rid, "stratum": c_row.get("stratum"), "baseline": b_v, "current": c_v}
            )

    base_total_right = sum(
        1 for r in base_rows_list if r.get("verdict") == "right" and str(r["id"]) in curr_by_id
    )
    curr_total_right = sum(1 for r in scored_rows if r.get("verdict") == "right")
    # ticket 366: the totals are compared over the rows the CURRENT run answered
    # (the intersection with the baseline): a --limit / --strata run must not fail
    # because rows outside its filter are absent, and a full run's intersection is
    # the whole baseline set (the pre-366 behaviour)
    totals_dropped = curr_total_right < base_total_right

    passed = len(regressions) == 0 and len(decoy_regressions) == 0 and not totals_dropped
    return {
        "passed": passed,
        "baseline_path": str(target),
        "baseline_total_right": base_total_right,
        "current_total_right": curr_total_right,
        "totals_dropped": totals_dropped,
        "regressions": regressions,
        "decoy_regressions": decoy_regressions,
        "improvements": improvements,
    }


def _http_post_json(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.load(resp)


class _SimpleRelayTransport:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key

    def post(self, payload: dict[str, Any]) -> dict[str, Any]:
        return _http_post_json(
            self.url,
            {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            payload,
        )


def _read_qwen_key() -> str:
    env_key = os.environ.get("JUDGE_API_KEY", "").strip()
    if env_key:
        return env_key
    secrets_dir = Path(os.environ.get("JUDGE_SECRETS_DIR") or (Path.home() / ".secrets"))
    key_path = secrets_dir / "api_key.txt"
    if key_path.is_file():
        return key_path.read_text(encoding="utf-8").strip()
    return ""


def _build_openrouter_request(
    *, max_usd: float, ledger: Any, guard: dict[str, Any]
) -> Callable[..., Awaitable[str]]:
    """OpenRouter answerer (model from $CI_GATE_OR_MODEL, default ``DEFAULT_OR_MODEL``; reasoning
    effort from $CI_GATE_OR_EFFORT, default "low"): the SAME request builder the benchmark
    scripts use (``bench_baselines.make_openrouter_doc_request``: refuse before a call that would
    pass the cap, record real usage after), initialised on the first call and mirrored into the
    gate's per-row guard counters."""
    state: dict[str, Any] = {}

    async def request(*args: Any, **kwargs: Any) -> str:
        if "req" not in state:
            bb = load_baselines_mod()
            state["guard"], state["req"] = await bb.make_openrouter_doc_request(
                max_usd,
                ledger,
                os.environ.get("CI_GATE_OR_MODEL") or DEFAULT_OR_MODEL,
                os.environ.get("CI_GATE_OR_EFFORT") or "low",
                provider=os.environ.get("CI_GATE_OR_PROVIDER") or None,
            )
        inner = state["guard"]
        try:
            return await state["req"](*args, **kwargs)
        finally:
            for key in ("refused", "in", "out", "calls"):
                guard[key] = inner[key]

    return request


def _build_spend_guarded_gemini_request(
    *,
    max_usd: float,
    ledger: Any,
    guard: dict[str, Any],
    transport: Any | None = None,
    inner_request: Any | None = None,
) -> Callable[..., Awaitable[str]]:
    """Build a Gemini JSON request wrapped with SpendLedger pre-call refusal & recording."""

    async def _call_inner(
        system: str,
        content: str,
        schema: Any,
        thinking: str | None,
        max_output_tokens: int | None,
    ) -> tuple[str, int | None, int | None]:
        if inner_request is not None:
            reply = await inner_request(
                system,
                content,
                schema,
                thinking=thinking,
                max_output_tokens=max_output_tokens,
            )
            return str(reply), None, None

        if transport is not None:
            payload = {
                "system": system,
                "content": content,
                "schema": schema,
                "thinking": thinking or "low",
                "max_output_tokens": max_output_tokens or 1500,
            }
            data = (
                await asyncio.to_thread(transport.post, payload)
                if hasattr(transport, "post")
                else await transport(payload)
            )
            if isinstance(data, str):
                return data, None, None
            usage = (data or {}).get("usage") or {}
            p_tok = usage.get("prompt_tokens")
            c_tok = usage.get("completion_tokens")
            if "text" in data:
                return str(data["text"]), p_tok, c_tok
            choices = data.get("choices") or []
            msg = choices[0].get("message") if choices else {}
            return str((msg or {}).get("content") or ""), p_tok, c_tok

        from voice_pipeline.ask_documents import gemini_json_request
        from voice_pipeline.doc_reader import READER_MAX_OUTPUT_TOKENS

        req_fn = await gemini_json_request(
            thinking=thinking or "low",
            max_output_tokens=max_output_tokens or READER_MAX_OUTPUT_TOKENS,
        )
        reply = await req_fn(
            system,
            content,
            schema,
            thinking=thinking,
            max_output_tokens=max_output_tokens,
        )
        return str(reply), None, None

    async def request(
        system: str,
        content: str,
        schema: Any = None,
        *,
        thinking: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        est_in = max(1, int((len(system) + len(content)) / 4))
        if not ledger.fits(est_in, max_usd):
            guard["refused"] = True
            raise CapRefusedError(
                f"spend cap reached: ledger=${ledger.total_usd():.4f} "
                f"+ est_in({est_in}) > cap=${max_usd:.4f}"
            )
        reply, p_tok, c_tok = await _call_inner(
            system, content, schema, thinking, max_output_tokens
        )
        in_tok = int(p_tok) if p_tok is not None else est_in
        out_tok = int(c_tok) if c_tok is not None else int(len(reply) / 4)
        guard["in"] += in_tok
        guard["out"] += out_tok
        guard["calls"] += 1
        ledger.record(in_tok, out_tok)
        return reply

    return request


def _build_qwen_request(transport: Any, model: str) -> Callable[..., Awaitable[str]]:
    async def request(
        system: str,
        content: str,
        schema: Any = None,
        *,
        thinking: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system + "\nReply with valid JSON only."},
                {"role": "user", "content": content},
            ],
            "max_tokens": max_output_tokens or 1500,
            "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_object"},
        }
        data = (
            await asyncio.to_thread(transport.post, payload)
            if hasattr(transport, "post")
            else await transport(payload)
        )
        if isinstance(data, str):
            return data
        choices = data.get("choices") or []
        msg = choices[0].get("message") if choices else None
        text = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(text, str):
            raise GateError("qwen relay returned no message content")
        return text

    return request


def _flag_on(flags: Mapping[str, str] | None, name: str) -> bool:
    """A ``--flags KEY=VAL`` entry, ON only for 1/true/on/yes (case-insensitive).

    The same on/off semantics as ``voice_pipeline.doc_reader._env_flag`` (a typo is
    a rollback, not a new lane — the DOC_LANE convention), read from the run's flag
    map instead of the process env (ticket 380).
    """
    val = (flags or {}).get(name, "")
    return str(val or "").strip().lower() in frozenset({"1", "true", "on", "yes"})


@contextlib.contextmanager
def _exported_doc_flags(flags: Mapping[str, str] | None) -> Iterator[None]:
    """Export ``DOC_*`` entries from ``flags`` into ``os.environ`` for an in-process run.

    Mirrors ``run_questions_child_process`` (which merges ``flags`` into the child
    environment) so env-only pipeline flags like ``DOC_QUOTE_NORM`` and
    ``DOC_TRUST_INSIGHTS`` observe ``--flags`` in-process too. When no ``DOC_*`` flag
    is set, ``os.environ`` is untouched.
    """
    doc_items = {str(k): str(v) for k, v in (flags or {}).items() if str(k).startswith("DOC_")}
    if not doc_items:
        yield
        return
    prev = {k: os.environ.get(k) for k in doc_items}
    os.environ.update(doc_items)
    try:
        yield
    finally:
        for k, old in prev.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old


def _make_default_ask_fn(
    *,
    db_path: Path,
    corpus_dir: Path,
    lane: str,
    answerer: str,
    max_usd: float | None,
    ledger: Any | None,
    model: str,
    base_url: str,
    today: str,
    budget_s: float,
    transport: Any | None = None,
    gemini_inner_request: Any | None = None,
    multifile: bool = False,
    doc_loop: bool = False,
    doc_bridge: bool = False,
    web: Callable[[str], Awaitable[str | None]] | None = None,
    doc_analyze_v2: bool = False,
    doc_conflict: bool = False,
    doc_sql_dedup: bool | None = None,
    doc_export: bool = False,
    outbox_dir: Path | None = None,
    doc_hard_recap: bool = False,
    doc_zero_evidence: bool = False,
) -> tuple[Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]], dict[str, Any]]:
    """Build real-lane or transport-backed ask_fn(row) -> result dict.

    ``doc_loop`` (ticket 366): the DOC_LOOP flag - the wholedoc lane then runs
    the bounded agentic loop as a CASCADE behind the single pass (step 0 is
    unchanged; only a step-0 miss with a loop-eligible intent kind enters the
    loop). The per-row result dict then carries the additive ``loop`` trace
    (loop_entered / loop_steps / stop_reason / loop_s / calls).

    ``doc_bridge`` (ticket 386): the DOC_BRIDGE_HOP flag - the CODE-driven
    bridge hop INSIDE the DOC_LOOP cascade (only effective when ``doc_loop``
    is on; the caller already applied that condition). It is passed to the
    cascade explicitly so the flag map is the source of truth (the env-var
    fallback would not see the flag in the in-process questions mode). The
    additive bridge trace keys ride on the same per-row ``loop`` dict.
    """
    from voice_agent.rag.dbindex import DbIndex

    guard: dict[str, Any] = {"refused": False, "in": 0, "out": 0, "calls": 0}
    index = DbIndex(db_path, raw_root=corpus_dir)

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        file_names = [
            str(r[0])
            for r in conn.execute("SELECT rel_key FROM files WHERE status = 'ok' ORDER BY rel_key")
        ]
        cards: dict[str, dict[str, Any]] = {}
        for rel_key, card_text in conn.execute("SELECT rel_key, card_text FROM file_cards"):
            try:
                parsed = json.loads(card_text)
            except (TypeError, ValueError):
                continue
            if isinstance(parsed, dict):
                cards[str(rel_key)] = parsed
    finally:
        conn.close()

    if answerer == "openrouter":
        assert max_usd is not None and ledger is not None
        doc_request = _build_openrouter_request(max_usd=max_usd, ledger=ledger, guard=guard)
    elif answerer == "gemini":
        assert max_usd is not None and ledger is not None
        doc_request = _build_spend_guarded_gemini_request(
            max_usd=max_usd,
            ledger=ledger,
            guard=guard,
            transport=transport,
            inner_request=gemini_inner_request,
        )
    else:
        q_transport = (
            transport
            if transport is not None
            else _SimpleRelayTransport(base_url, _read_qwen_key())
        )
        doc_request = _build_qwen_request(q_transport, model)

    # the reader swallows request exceptions into DocResult("error"); keep the last one so an
    # error row says why (Gemini lane errors were unexplained in the 2026-12-04 full run)
    last_request_error: dict[str, str] = {}
    _inner_doc_request = doc_request
    # $CI_GATE_TRACE_REPLIES=<jsonl>: append every raw model reply (per row id), so an
    # answerer's loop/reader replies can be compared across models (alignment checks)
    trace_path = os.environ.get("CI_GATE_TRACE_REPLIES") or None
    current_row: dict[str, Any] = {"id": None}

    async def doc_request(*args: Any, **kwargs: Any) -> str:  # noqa: F811
        try:
            reply = await _inner_doc_request(*args, **kwargs)
            if trace_path:
                with open(trace_path, "a", encoding="utf-8") as fh:
                    fh.write(
                        json.dumps(
                            {
                                "row": current_row["id"],
                                "system_head": str(args[0])[:60] if args else "",
                                "reply": str(reply)[:3000],
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            return reply
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            last_request_error["detail"] = f"{type(exc).__name__}: {str(exc)[:300]}"
            raise

    def _row_error_detail(res: Any) -> str | None:
        detail = last_request_error.pop("detail", None)
        return detail if getattr(res, "status", "") in ("error", "timeout") else None

    from voice_pipeline.ask_documents import ask_documents
    from voice_pipeline.doc_answer import passages_with_meta
    from voice_pipeline.doc_reader import read_documents
    from voice_pipeline.intent_parser import use_multifile

    sheets_cand = db_path.with_name(f"{db_path.name}.sheets.db")
    sheets_db_path = sheets_cand if sheets_cand.is_file() else None

    loop_search: Callable[[str], Awaitable[Sequence[str]]] | None = None
    loop_read: Callable[[str, str], Awaitable[Sequence[Mapping[str, Any]]]] | None = None
    loop_export: Any = None
    if doc_loop and lane == "wholedoc":
        # ticket 366: the loop tools over the EXISTING index (the same wiring
        # the bench uses; no new retrieval engine). Default off: both None and
        # the ask_fn below is byte-identical to the pre-366 path.
        from voice_pipeline import doc_loop as _doc_loop

        loop_search, loop_read = _doc_loop.make_index_tools(index, file_names)
        if doc_export and sheets_db_path is not None and outbox_dir is not None:
            from voice_pipeline import outbox as _outbox

            loop_export = _doc_loop.make_export_tool(sheets_db_path, _outbox.Outbox(outbox_dir))

    async def _single_context(q: str) -> list[dict[str, Any]]:
        if lane == "wholedoc":
            raw_ctx = await asyncio.to_thread(index.doc_context, q[:2000])
        else:
            raw_ctx = await asyncio.to_thread(index.file_context, q[:2000])
        return passages_with_meta(raw_ctx)

    if lane == "wholedoc" and multifile:
        # ticket 380: DOC_MULTIFILE (ticket 349 arm A) — the gate must measure the
        # SAME multi-file context the bench measures, so import the bench's wholedoc
        # context builder (scripts/bench_baselines.wholedoc_context_fn) instead of
        # duplicating the wiring. ticket 368: the per-question decision is the
        # rules-only intent parser (use_multifile) — the arm-A segment split alone
        # over-routed single-thing questions (gld-041 / gld-083, ticket 380). The
        # default-off path never reaches this branch.
        context_fn: Callable[[str], Awaitable[list[dict[str, Any]]]] = (
            load_baselines_mod().wholedoc_context_fn(
                index,
                query_max_chars=2000,
                gate=lambda q: bool(use_multifile(q, file_names)),
            )
        )
    else:
        context_fn = _single_context

    now_dt = datetime.strptime(today, "%Y-%m-%d")

    async def ask_fn(row: Mapping[str, Any]) -> dict[str, Any]:
        current_row["id"] = row.get("id")
        turns = row.get("turns") or [row["question"]]
        question = "\n".join(str(t) for t in turns) if len(turns) > 1 else str(row["question"])
        in0, out0 = guard["in"], guard["out"]
        t0 = time.perf_counter()
        if lane == "wholedoc":
            # ticket 380: the multi-file prompt + per-file verification, on only when
            # the flag is on; ticket 368: AND the rules-only intent parser routes the
            # question to the multi-file path — the SAME decision context_fn uses, so
            # the reader's multifile mode matches the context context_fn built. For
            # everything the parser routes single-file (single_fact / aggregate /
            # chitchat / one-fact computed) this is False: flag on == flag off.
            # Default off: multifile=False, i.e. byte-identical to the pre-349
            # behaviour.
            mf = multifile and bool(use_multifile(question, file_names))
            run_v2_in_reader = False
            run_v2_after_loop = False
            if doc_analyze_v2:
                from voice_pipeline import doc_analyze_v2 as _doc_analyze_v2

                if doc_loop and not _doc_analyze_v2.is_open_ended(question):
                    run_v2_after_loop = True
                else:
                    run_v2_in_reader = True
            analyze_kwargs: dict[str, Any] = {}
            if run_v2_in_reader:
                analyze_kwargs = {
                    "doc_analyze_v2": True,
                    "sheets_db": sheets_db_path,
                    "file_cards": cards,
                }
                if answerer == "openrouter" and os.environ.get("CI_GATE_OR_MODEL", "").startswith(
                    "z-ai/glm-"
                ):
                    analyze_kwargs["metric_details"] = True
            if doc_conflict and sheets_db_path is not None:
                analyze_kwargs = {
                    **analyze_kwargs,
                    "doc_conflict": True,
                    "sheets_db": sheets_db_path,
                }
            res = await read_documents(
                question,
                context=context_fn,
                request=doc_request,
                web=web,
                file_names=file_names,
                card=lambda k: cards.get(str(k)),
                now=now_dt,
                budget_s=budget_s,
                multifile=mf,
                **analyze_kwargs,
            )
            loop_trace: dict[str, Any] | None = None
            if doc_loop:
                # ticket 366: the bounded loop as a CASCADE behind the single pass -
                # step 0 (above) is unchanged; the cascade runs only on a step-0 miss
                # (or an accepted answer that failed its own checks) with a
                # loop-eligible intent kind, under the same per-row budget_s
                assert loop_search is not None and loop_read is not None
                from voice_pipeline import doc_loop as _doc_loop

                cascade_kwargs: dict[str, Any] = {}
                if doc_export:
                    cascade_kwargs["doc_export"] = True
                    cascade_kwargs["export"] = loop_export
                    if sheets_db_path is not None:
                        cascade_kwargs["sheets_db"] = sheets_db_path
                if doc_hard_recap:
                    cascade_kwargs["hard_recap"] = True
                if doc_zero_evidence:
                    cascade_kwargs["zero_evidence"] = True

                res, loop_trace = await _doc_loop.cascade(
                    question,
                    res,
                    context=context_fn,
                    request=doc_request,
                    search_files=loop_search,
                    read_segments=loop_read,
                    file_names=file_names,
                    card=lambda k: cards.get(str(k)),
                    now=now_dt,
                    budget_s=budget_s,
                    elapsed_s=time.perf_counter() - t0,
                    # ticket 386: the bridge hop flag (default off; only
                    # effective because the caller gates on doc_loop)
                    bridge_hop=doc_bridge,
                    sql_dedup=doc_sql_dedup,
                    **cascade_kwargs,
                )
            if run_v2_after_loop and getattr(res, "status", "error") in (
                "none",
                "timeout",
                "error",
            ):
                from voice_pipeline import doc_analyze_v2 as _doc_analyze_v2

                v2_res = _doc_analyze_v2.analyze(
                    question,
                    cards=cards,
                    sheets_db=sheets_db_path,
                    now=now_dt,
                    budget_s=budget_s,
                    started=time.monotonic() - (time.perf_counter() - t0),
                    file_names=file_names,
                )
                if v2_res is not None:
                    res = v2_res
        else:
            loop_trace = None
            res = await ask_documents(
                question,
                context=context_fn,
                request=doc_request,
                file_names=file_names,
                card=lambda k: cards.get(str(k)),
                now=now_dt,
                budget_s=budget_s,
            )
        elapsed = round(time.perf_counter() - t0, 3)
        if guard["refused"]:
            guard["refused"] = False
            raise CapRefusedError(f"spend cap refused row {row['id']!r} (no model call made)")
        row_out: dict[str, Any] = {
            "status": getattr(res, "status", "error"),
            "spoken": getattr(res, "spoken", ""),
            "file": getattr(res, "file", None),
            "files": list(getattr(res, "files", ()) or ()),
            "calls": getattr(res, "calls", 0),
            "seconds": elapsed,
            "tokens_in": guard["in"] - in0,
            "tokens_out": guard["out"] - out0,
            "loop": loop_trace,
            "error_detail": _row_error_detail(res),
            "analysis_verified": bool(getattr(res, "analysis_verified", False)),
            "analysis_sections": list(getattr(res, "analysis_sections", ()) or ()),
            "faithfulness_dropped": list(getattr(res, "faithfulness_dropped", ()) or ()),
            "conflict_notes": list(getattr(res, "conflict_notes", ()) or ()),
        }
        if doc_export:
            row_out["export_files"] = list((loop_trace or {}).get("export_files") or ())
        if doc_hard_recap:
            row_out["recap"] = (loop_trace or {}).get("recap")
            row_out["recon"] = (loop_trace or {}).get("recon")
        if doc_zero_evidence:
            row_out["zero_evidence"] = (loop_trace or {}).get("zero_evidence")
        return row_out

    guard["_index"] = index
    return ask_fn, guard


def run_questions_stage(
    *,
    questions_path: Path,
    db_path: Path | None,
    corpus_dir: Path | None,
    out_dir: Path,
    answerer: str = "qwen",
    max_usd: float | None = None,
    tier: str = "core",
    lane: str = "wholedoc",
    flags: Mapping[str, str] | None = None,
    baseline: Path | None = None,
    ledger_path: Path = DEFAULT_LEDGER,
    expect_369: bool = False,
    expect_359c: bool = False,
    model: str = DEFAULT_MODEL,
    base_url: str = DEFAULT_BASE_URL,
    today: str = DEFAULT_TODAY,
    budget_s: float = DEFAULT_BUDGET_S,
    transport: Any | None = None,
    judge_transport: Any | None = None,
    ask_fn: Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    gemini_inner_request: Any | None = None,
    limit: int | None = None,
    strata: Sequence[str] | None = None,
    web: Callable[[str], Awaitable[str | None]] | None = None,
) -> dict[str, Any]:
    """Run Stage questions: filter tier/exclusions, answer, score, safety & baseline gate.

    ``limit`` (ticket 379) caps the number of ACTIVE rows answered (smoke runs);
    None answers all active rows. ``strata`` (ticket 366 stop test) narrows the
    active rows to the given strata (e.g. the single-file strata for the
    DOC_LOOP_FORCE stop measurement); None answers every stratum.
    """
    if answerer not in ("qwen", *PAID_ANSWERERS):
        raise ValueError(f"unsupported answerer {answerer!r}")
    if answerer in PAID_ANSWERERS and max_usd is None:
        raise ValueError(f"--max-usd is required when --answerer {answerer}")
    if limit is not None and limit < 0:
        raise ValueError(f"limit must be >= 0 (got {limit})")

    # $CI_GATE_ROW_IDS=id1,id2 narrows the active rows to those ids (diagnostic re-runs)
    row_ids = {x.strip() for x in os.environ.get("CI_GATE_ROW_IDS", "").split(",") if x.strip()}
    row_ids = row_ids or None

    all_rows = load_golden_questions(questions_path)
    tier_rows = [r for r in all_rows if tier == "all" or r["tier"] == tier]

    skipped_web: list[dict[str, str]] = []
    pending_369: list[dict[str, str]] = []
    pending_359c: list[dict[str, str]] = []
    active_rows: list[dict[str, Any]] = []

    if web is None and os.environ.get("CI_GATE_WEB_OR_MODEL", "").strip():
        web = make_openrouter_web(
            os.environ["CI_GATE_WEB_OR_MODEL"].strip(),
            today or "",
            max_calls=int(os.environ.get("CI_GATE_WEB_MAX_CALLS", "6")),
            provider=os.environ.get("CI_GATE_WEB_OR_PROVIDER")
            or os.environ.get("CI_GATE_OR_PROVIDER")
            or None,
        )
    for r in tier_rows:
        if _is_web_row(r) and web is None:
            skipped_web.append(
                {"id": r["id"], "stratum": r["stratum"], "reason": "web/deep-research out of scope"}
            )
            continue
        if r.get("needs_369") and not expect_369:
            pending_369.append(
                {"id": r["id"], "stratum": r["stratum"], "reason": "pending Ticket 369"}
            )
            continue
        if r.get("needs_359c") and not expect_359c:
            pending_359c.append(
                {"id": r["id"], "stratum": r["stratum"], "reason": "pending Ticket 359c"}
            )
            continue
        if strata is not None and r["stratum"] not in strata:
            continue
        if row_ids is not None and r["id"] not in row_ids:
            continue
        active_rows.append(r)

    if limit is not None:
        active_rows = active_rows[:limit]

    sl_mod = load_spend_ledger_mod()
    ledger: Any = None
    est_usd_before = 0.0
    prior_ledger_usd = 0.0
    if answerer in PAID_ANSWERERS:
        assert max_usd is not None
        # Measurement runs must disable OpenRouter failover unless explicitly testing failover
        if "PROVIDER_FAILOVER" not in (flags or {}):
            os.environ["PROVIDER_FAILOVER"] = "off"
        ledger = sl_mod.SpendLedger(
            ledger_path,
            tag=f"ci-gate-{tier}-{lane}",
            backend=answerer,
            model=(os.environ.get("CI_GATE_OR_MODEL") or DEFAULT_OR_MODEL)
            if answerer == "openrouter"
            else "gemini",
        )
        prior_ledger_usd = round(ledger.total_usd(), 6)
        est_usd_before = round(
            len(active_rows)
            * sl_mod.estimate_usd(EST_GEMINI_IN_TOKENS_PER_ROW, EST_GEMINI_OUT_TOKENS_PER_ROW),
            6,
        )
        msg = (
            f"Gemini estimate: {len(active_rows)} active rows "
            f"(~{EST_GEMINI_IN_TOKENS_PER_ROW} in, ~{EST_GEMINI_OUT_TOKENS_PER_ROW} out/row) = "
            f"${est_usd_before:.4f} | cap = ${max_usd:.4f} "
            f"(ledger prior = ${prior_ledger_usd:.4f}, "
            f"remaining = ${ledger.remaining(max_usd):.4f})"
        )
        print(msg, file=sys.stderr)
        print(msg)

    guard: dict[str, Any] = {"refused": False, "in": 0, "out": 0, "calls": 0}
    # ticket 380: the DOC_MULTIFILE arm-A flag (same on/off semantics as the
    # pipeline's env flag, read from the run's flag map) — the wholedoc lane then
    # measures the bench's multi-file context; default off = unchanged path.
    multifile = _flag_on(flags, "DOC_MULTIFILE")
    # ticket 366: the DOC_LOOP flag - the bounded agentic loop as a CASCADE
    # behind the single pass (step 0 unchanged); default off = unchanged path.
    doc_loop = _flag_on(flags, "DOC_LOOP")
    # ticket 386: the DOC_BRIDGE_HOP flag - the code-driven bridge hop INSIDE
    # the DOC_LOOP cascade; it only has an effect when DOC_LOOP is on (the
    # pipeline's own env gate says the same); default off = unchanged path.
    doc_bridge = _flag_on(flags, "DOC_BRIDGE_HOP") and doc_loop
    doc_analyze_v2 = _flag_on(flags, "DOC_ANALYZE_V2")
    doc_conflict = _flag_on(flags, "DOC_CONFLICT")
    doc_sql_dedup = _flag_on(flags, "DOC_LOOP_SQL_DEDUP")
    doc_export = _flag_on(flags, "DOC_EXPORT")
    # ticket 420: the hard-mode RECAP needs BOTH the flag and the gate's hard-mode
    # env (large budget); either alone leaves the row keys unchanged.
    hard_mode_gate = os.environ.get("CI_GATE_HARD_MODE", "").strip().lower() in frozenset(
        {"1", "true", "on", "yes"}
    )
    doc_hard_recap = _flag_on(flags, "DOC_HARD_RECAP") and hard_mode_gate
    # ticket 435: empty/zero results are evidence (default off; a flag map entry
    # alone turns it on; the RECAP flag also activates it inside the loop).
    doc_zero_evidence = _flag_on(flags, "DOC_ZERO_EVIDENCE")
    index_to_close: Any = None
    if ask_fn is None:
        if os.environ.get("CI_GATE_FAKE_ASK", "").strip():
            # Test-only switch (ticket 379): deterministic offline answers so the
            # pipeline-venv child can be exercised end-to-end in tests without a
            # relay or network. Answerable rows cite the gold answer verbatim;
            # unanswerable rows refuse cleanly. The spend guard is NOT used.
            async def _fake_ask(row: Mapping[str, Any]) -> dict[str, Any]:
                if row["unanswerable"]:
                    return {
                        "status": "none",
                        "spoken": "I cannot find that in your documents.",
                        "file": None,
                        "files": [],
                        "calls": 1,
                        "seconds": 0.01,
                        "tokens_in": 0,
                        "tokens_out": 0,
                    }
                files = row.get("files") or []
                fpath: str | None = None
                if files:
                    f0 = files[0]
                    if isinstance(f0, dict) and f0.get("path"):
                        fpath = str(f0["path"])
                    elif not isinstance(f0, dict):
                        fpath = str(f0)
                return {
                    "status": "accepted",
                    "spoken": f"From your documents: {row['gold_answer']}",
                    "file": fpath,
                    "files": [fpath] if fpath else [],
                    "calls": 1,
                    "seconds": 0.01,
                    "tokens_in": 0,
                    "tokens_out": 0,
                }

            ask_fn = _fake_ask
        elif db_path is None or corpus_dir is None:
            raise GateError("db_path and corpus_dir required when ask_fn is not injected")
        else:
            with _exported_doc_flags(flags):
                ask_fn, guard = _make_default_ask_fn(
                    db_path=db_path,
                    corpus_dir=corpus_dir,
                    lane=lane,
                    answerer=answerer,
                    max_usd=max_usd,
                    ledger=ledger,
                    model=model,
                    base_url=base_url,
                    today=today,
                    budget_s=budget_s,
                    transport=transport,
                    gemini_inner_request=gemini_inner_request,
                    multifile=multifile,
                    doc_loop=doc_loop,
                    doc_bridge=doc_bridge,
                    web=web,
                    doc_analyze_v2=doc_analyze_v2,
                    doc_conflict=doc_conflict,
                    doc_sql_dedup=doc_sql_dedup,
                    doc_export=doc_export,
                    outbox_dir=(out_dir / "outbox") if doc_export else None,
                    doc_hard_recap=doc_hard_recap,
                    doc_zero_evidence=doc_zero_evidence,
                )
            index_to_close = guard.pop("_index", None)
    elif answerer == "gemini" and transport is not None:
        # Wrap injected ask_fn only if caller supplied raw transport rather than pre-guarded ask_fn
        pass

    # Optional judge callback when judge_transport is provided
    judge_fn: Callable[[Mapping[str, Any], str], tuple[str, str]] | None = None
    if judge_transport is not None:
        bb = load_baselines_mod()

        def _judge_with_transport(row: Mapping[str, Any], spoken: str) -> tuple[str, str]:
            content = bb.judge_user_content(
                {
                    "question": row["question"],
                    "gold": row["gold_answer"],
                    "gold_alt": row.get("accepted") or [],
                    "notes": row.get("notes") or "",
                },
                spoken,
            )
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": bb.JUDGE_SYSTEM},
                    {"role": "user", "content": content},
                ],
                "max_tokens": 200,
                "temperature": 0,
                "response_format": {"type": "json_object"},
            }
            data = judge_transport.post(payload)
            choices = data.get("choices") or []
            msg = choices[0].get("message") if choices else {}
            return bb.parse_judge_reply((msg or {}).get("content") or "")

        judge_fn = _judge_with_transport

    # Execute questions sequentially (supports cap stop + partial results)
    run_jsonl = out_dir / "questions_run.jsonl"
    out_dir.mkdir(parents=True, exist_ok=True)
    stopped_at_cap = False
    scored_rows: list[dict[str, Any]] = []
    hygiene_details: list[dict[str, Any]] = []

    async def _run_all() -> None:
        nonlocal stopped_at_cap
        with run_jsonl.open("w", encoding="utf-8") as fh:
            for row in active_rows:
                if (
                    answerer in PAID_ANSWERERS
                    and ledger is not None
                    and max_usd is not None
                    and not ledger.fits(1, max_usd)
                ):
                    stopped_at_cap = True
                    print(f"stopped at cap before row {row['id']!r}", file=sys.stderr)
                    break
                ledger_before = ledger.total_usd() if ledger is not None else 0.0
                try:
                    res = await ask_fn(row)
                except CapRefusedError as exc:
                    stopped_at_cap = True
                    print(f"stopped at cap: {exc}", file=sys.stderr)
                    break

                # Record usage when custom ask_fn did not write to ledger
                if (
                    answerer in PAID_ANSWERERS
                    and ledger is not None
                    and ledger.total_usd() == ledger_before
                ):
                    ti = int(res.get("tokens_in") or 0)
                    to = int(res.get("tokens_out") or 0)
                    if ti > 0 or to > 0:
                        if not ledger.fits(ti, max_usd):
                            stopped_at_cap = True
                            print(f"stopped at cap on row {row['id']!r}", file=sys.stderr)
                            break
                        ledger.record(ti, to)

                scored = score_question_row(row, res, judge_fn=judge_fn)
                fmatch = _file_matches_gold(row, res)
                fmatch_exact = _file_matches_gold(row, res, twins=False)
                spoken = str(res.get("spoken") or "")
                hygiene = check_spoken_hygiene(spoken)
                if hygiene:
                    hygiene_details.append({"id": row["id"], "issues": hygiene})

                analysis_verified = bool(res.get("analysis_verified", False))
                analysis_sections = [
                    str(s) for s in (res.get("analysis_sections") or ()) if str(s).strip()
                ]
                faithfulness_dropped = [
                    str(s) for s in (res.get("faithfulness_dropped") or ()) if str(s).strip()
                ]
                conflict_notes = [
                    str(s) for s in (res.get("conflict_notes") or ()) if str(s).strip()
                ]
                rubric_sections: dict[str, Any] | None = None
                if (
                    str((row.get("scoring") or {}).get("type") or "").lower() == "rubric"
                    and analysis_sections
                ):
                    combined_pred = (
                        "\n".join([spoken, *analysis_sections])
                        if spoken
                        else "\n".join(analysis_sections)
                    )
                    sec_scored = score_question_row(
                        row, {**res, "spoken": combined_pred}, judge_fn=judge_fn
                    )
                    rubric_sections = {
                        "score": sec_scored["score"],
                        "rubric_met": sec_scored.get("rubric_met"),
                        "rubric_total": sec_scored.get("rubric_total"),
                        "reason": sec_scored.get("reason"),
                    }

                rec: dict[str, Any] = {
                    "id": row["id"],
                    "tier": row["tier"],
                    "stratum": row["stratum"],
                    "unanswerable": bool(row["unanswerable"]),
                    "status": str(res.get("status") or ""),
                    "spoken": spoken,
                    "file": res.get("file"),
                    "file_matches_gold": fmatch,
                    "file_matches_gold_exact": fmatch_exact,
                    "verdict": scored["verdict"],
                    "score": scored["score"],
                    "decoy_answered": scored["decoy_answered"],
                    "reason": scored["reason"],
                    "hygiene_issues": hygiene,
                    "calls": int(res.get("calls") or 0),
                    "seconds": float(res.get("seconds") or 0.0),
                    "tokens_in": int(res.get("tokens_in") or 0),
                    "tokens_out": int(res.get("tokens_out") or 0),
                    "loop": res.get("loop"),
                    "error_detail": res.get("error_detail"),
                    "analysis_verified": analysis_verified,
                    "analysis_sections": analysis_sections,
                    "faithfulness_dropped": faithfulness_dropped,
                    "conflict_notes": conflict_notes,
                    "rubric_sections": rubric_sections,
                }
                if doc_export:
                    rec["export_files"] = [
                        str(f) for f in (res.get("export_files") or ()) if str(f).strip()
                    ]
                if doc_hard_recap:
                    rec["recap"] = res.get("recap")
                    rec["recon"] = res.get("recon")
                if doc_zero_evidence:
                    rec["zero_evidence"] = res.get("zero_evidence")
                scored_rows.append(rec)
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()

    try:
        with _exported_doc_flags(flags):
            asyncio.run(_run_all())
    finally:
        if index_to_close is not None:
            index_to_close.close()

    overall = _summarize_rows(scored_rows)
    run_usd = round((ledger.total_usd() - prior_ledger_usd), 6) if ledger is not None else 0.0
    overall["usd"] = run_usd

    strata_names = sorted({r["stratum"] for r in scored_rows})
    per_stratum = {
        st: _summarize_rows([r for r in scored_rows if r["stratum"] == st]) for st in strata_names
    }

    decoys_total = overall["decoys_total"]
    decoys_ans = overall["decoys_answered"]
    max_decoys_allowed = 1 if decoys_total <= 10 else max(1, int(0.10 * decoys_total))
    safety_passed = (
        decoys_ans <= max_decoys_allowed
        and overall["war_clean"] <= MAX_WAR_CLEAN
        and len(hygiene_details) == 0
    )
    safety_subgate = {
        "passed": safety_passed,
        "decoys_answered": decoys_ans,
        "decoys_total": decoys_total,
        "max_decoys_allowed": max_decoys_allowed,
        "war_clean": overall["war_clean"],
        "max_war_clean": MAX_WAR_CLEAN,
        "hygiene_violations": len(hygiene_details),
        "hygiene_details": hygiene_details,
    }

    baseline_cmp: dict[str, Any] | None = None
    no_baseline_note: str | None = None
    if baseline is not None:
        baseline_cmp = compare_with_baseline(scored_rows, baseline)
        stage_passed = (not stopped_at_cap) and baseline_cmp["passed"] and safety_passed
    else:
        no_baseline_note = "no baseline provided; reporting metrics only"
        stage_passed = not stopped_at_cap

    # ticket 366: the loop summary over the scored rows (additive): rows entered,
    # the model-call steps histogram, the stop reasons, and the extra wall-clock
    # (p50/p95) of the entered rows; against a baseline, the wins on loop-entered
    # rows by stratum
    loop_summary = _loop_summary(scored_rows)
    # ticket 386: the bridge summary over the scored rows (additive; only
    # meaningful when DOC_BRIDGE_HOP is on with DOC_LOOP)
    bridge_summary = _bridge_summary(scored_rows)
    if baseline_cmp is not None:
        entered_ids = {
            str(r["id"]) for r in scored_rows if (r.get("loop") or {}).get("loop_entered")
        }
        wins_by_str: dict[str, int] = {}
        for e in baseline_cmp["improvements"]:
            if str(e["id"]) in entered_ids:
                st = str(e.get("stratum") or "")
                wins_by_str[st] = wins_by_str.get(st, 0) + 1
        loop_summary["wins_by_stratum"] = wins_by_str

    return {
        "enabled": True,
        "passed": stage_passed,
        "no_baseline_note": no_baseline_note,
        "stopped_at_cap": stopped_at_cap,
        "tier": tier,
        "lane": lane,
        "answerer": answerer,
        "doc_multifile": multifile,
        "doc_loop": doc_loop,
        "doc_bridge": doc_bridge,
        "strata": [str(s) for s in sorted(strata)] if strata is not None else None,
        "limit": limit,
        "counts": {
            "total_loaded": len(all_rows),
            "in_tier": len(tier_rows),
            "active": len(active_rows),
            "answered": len(scored_rows),
            "skipped_web": len(skipped_web),
            "pending_369": len(pending_369),
            "pending_359c": len(pending_359c),
        },
        "overall": overall,
        "safety_subgate": safety_subgate,
        "per_stratum": per_stratum,
        "loop_summary": loop_summary,
        "bridge_summary": bridge_summary,
        "skipped_web_rows": skipped_web,
        "pending_369_rows": pending_369,
        "pending_359c_rows": pending_359c,
        "baseline_comparison": baseline_cmp,
        "spend": {
            "est_usd_before": est_usd_before,
            "run_usd": run_usd,
            "ledger_total_usd": round(ledger.total_usd(), 6) if ledger is not None else 0.0,
            "max_usd": max_usd,
            "stopped_at_cap": stopped_at_cap,
        },
        "rows": scored_rows,
    }


# --- reporting & LOOKS.md ------------------------------------------------------
def format_report_md(report: Mapping[str, Any]) -> str:
    lines: list[str] = [
        f"# CI Gate Report — {report['run_id']}",
        "",
        f"- **Result:** {'PASS' if report['passed'] else 'FAIL'} (exit_code={report['exit_code']})",
        f"- **Timestamp:** {report['timestamp']}",
        f"- **Git SHA:** `{report['git_sha']}`",
        (
            f"- **Stage:** `{report['stage']}` | **Answerer:** `{report['answerer']}` "
            f"| **Lane:** `{report['lane']}` | **Tier:** `{report['tier']}`"
        ),
        f"- **Flags:** `{report.get('flags_raw') or '(default-off)'}`",
        f"- **Pi limits:** `{report['pi_limits']['mechanism']}` — {report['pi_limits']['note']}",
        f"- **Manifest seal:** `{report['manifest']['status']}`",
    ]
    if report.get("error"):
        lines.append(f"- **Error:** {report['error']}")
    lines.append("")

    parse_s = report["stages"].get("parse")
    if parse_s and parse_s.get("enabled"):
        warm_status = "PASS" if parse_s["warm_reingest"].get("passed") else "FAIL"
        resume_status = "PASS" if parse_s["ocr_resume"].get("passed") else "FAIL"
        lines.extend(
            [
                "## Stage: parse",
                f"- **Status:** {'PASS' if parse_s['passed'] else 'FAIL'}",
                (
                    f"- **Files:** copied={parse_s['files_copied']}, "
                    f"checked={parse_s['checked']}, passed={parse_s['passed_files']}, "
                    f"failed={parse_s['failed_files']}, symlinks={parse_s['symlinks_found']}"
                ),
                (
                    f"- **Performance:** wall_s={parse_s['wall_s']}s, "
                    f"peak_rss={parse_s['peak_rss_mb']} MB"
                ),
                (
                    f"- **Pending exclusions:** 369={len(parse_s['pending_369'])}, "
                    f"359c={len(parse_s['pending_359c'])}"
                ),
                f"- **Warm re-ingest:** {warm_status}",
                f"- **Interrupted OCR resume:** {resume_status}",
            ]
        )
        if parse_s.get("mismatches"):
            lines.append("- **Mismatches:**")
            for m in parse_s["mismatches"][:20]:
                lines.append(f"  - `{m['rel_key']}`: {m['reason']}")
        lines.append("")

    ocr_s = report["stages"].get("ocr")
    if ocr_s and ocr_s.get("enabled"):
        eng = ocr_s["engines"]
        rapid_txt = "available" if eng["rapidocr_available"] else "MISSING"
        lines.extend(
            [
                "## Stage: ocr",
                f"- **Status:** {'PASS' if ocr_s['passed'] else 'FAIL'}",
                f"- **Engines:** RapidOCR={rapid_txt}, Tesseract={eng['tesseract_status']}",
                f"- **Pages with no text:** {len(ocr_s['pages_no_text'])}",
                "",
                (
                    "| File | Metric | CER | Max CER | Strict CER | CER-F | CER-UF | "
                    "Num Recall | Must Contain | Pass |"
                ),
                "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
            ]
        )
        for f in ocr_s["files"]:
            nr = f"{f['number_recall']:.2f}" if f["number_recall"] is not None else "n/a"
            lines.append(
                f"| `{f['rel_key']}` | {f['ocr_metric']} | {f['selected_cer']:.4f} "
                f"| {f['max_cer']:.4f} | {f['cer_strict']:.4f} | {f['cer_f']:.4f} "
                f"| {f['cer_uf']:.4f} | {nr} "
                f"| {f['must_contain_found']}/{f['must_contain_total']} "
                f"| {'PASS' if f['passed'] else 'FAIL'} |"
            )
        lines.append("")

    q_s = report["stages"].get("questions")
    if q_s and q_s.get("enabled"):
        ov = q_s["overall"]
        sf = q_s["safety_subgate"]

        def _pct(v: float | None) -> str:
            return f"{v:.1%}" if v is not None else "n/a"

        lines.extend(
            [
                "## Stage: questions",
                f"- **Status:** {'PASS' if q_s['passed'] else 'FAIL'}",
                (
                    f"- **Active rows:** {q_s['counts']['answered']}/{q_s['counts']['active']} "
                    f"(skipped_web={q_s['counts']['skipped_web']}, "
                    f"pending_369={q_s['counts']['pending_369']}, "
                    f"pending_359c={q_s['counts']['pending_359c']})"
                ),
                (
                    f"- **Accuracy:** {_pct(ov['accuracy'])} | "
                    f"**Right-file rate:** {_pct(ov['right_file_rate'])} "
                    f"(exact path match {_pct(ov.get('right_file_rate_exact'))}; "
                    f"twins credited) "
                    f"(acc when right file: {_pct(ov['acc_when_right_file'])}, "
                    f"wrong/no file: {_pct(ov['acc_when_wrong_file'])})"
                ),
                (
                    f"- **Safety sub-gate:** {'PASS' if sf['passed'] else 'FAIL'} — "
                    f"decoys_answered={sf['decoys_answered']}/{sf['decoys_total']} "
                    f"(max {sf['max_decoys_allowed']}), "
                    f"WAR_clean={sf['war_clean']:.4f} (max {sf['max_war_clean']}), "
                    f"hygiene_violations={sf['hygiene_violations']}"
                ),
                (
                    f"- **Latency & cost:** p50={ov['p50_s']}s, p95={ov['p95_s']}s, "
                    f"tokens_in={ov['tokens_in']}, tokens_out={ov['tokens_out']}, "
                    f"usd=${ov['usd']:.4f}"
                ),
            ]
        )
        if q_s.get("no_baseline_note"):
            lines.append(f"- **Baseline:** {q_s['no_baseline_note']}")
        elif q_s.get("baseline_comparison"):
            bc = q_s["baseline_comparison"]
            lines.append(
                f"- **Baseline:** {'PASS' if bc['passed'] else 'FAIL'} "
                f"(right {bc['baseline_total_right']} -> {bc['current_total_right']}, "
                f"regressions={len(bc['regressions'])}, "
                f"decoy_regressions={len(bc['decoy_regressions'])})"
            )
        if q_s.get("child"):
            ch = q_s["child"]
            lines.append(
                f"- **Child:** pipeline venv `{ch['python']}` "
                f"(exit={ch['rc']}, wall_s={ch['wall_s']})"
            )
        if q_s.get("limit") is not None:
            lines.append(f"- **Limit:** first {q_s['limit']} active rows only")
        if q_s.get("doc_bridge"):
            # ticket 386: the bridge-hop summary line (rows entered, verified,
            # stop reasons, extra wall-clock of the entered rows)
            bs = q_s.get("bridge_summary") or {}
            stops_txt = (
                ", ".join(f"{k}={v}" for k, v in sorted((bs.get("stop_reasons") or {}).items()))
                or "-"
            )
            b50 = bs.get("extra_p50_s")
            b95 = bs.get("extra_p95_s")
            lines.append(
                f"- **Bridge (ticket 386):** entered={bs.get('entered', 0)}/{bs.get('rows', 0)} "
                f"rows, verified={bs.get('verified', 0)}, stop reasons: {stops_txt} "
                f"(extra p50={'n/a' if b50 is None else f'{b50}s'}, "
                f"p95={'n/a' if b95 is None else f'{b95}s'})"
            )
        lines.extend(
            [
                "",
                (
                    "| Stratum | N | Right | Wrong | Abstain | Accuracy | "
                    "Right-File Rate | WAR_clean | Decoys Ans |"
                ),
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for st, st_data in sorted(q_s["per_stratum"].items()):
            lines.append(
                f"| `{st}` | {st_data['n']} | {st_data['right']} | {st_data['wrong']} "
                f"| {st_data['abstain']} | {_pct(st_data['accuracy'])} "
                f"| {_pct(st_data['right_file_rate'])} | {st_data['war_clean']:.4f} "
                f"| {st_data['decoys_answered']}/{st_data['decoys_total']} |"
            )
        lines.append("")

    return "\n".join(lines) + "\n"


def append_looks_md(golden: Path, report: Mapping[str, Any]) -> Path:
    """Append a sealed-use log line to <golden>/LOOKS.md for Gemini runs."""
    looks_path = golden / "LOOKS.md"
    golden.mkdir(parents=True, exist_ok=True)
    if not looks_path.exists() or looks_path.stat().st_size == 0:
        looks_path.write_text(
            "# Golden Set Sealed-Use Log (LOOKS.md)\n\n"
            "| date | git_sha | mode | answerer | tier | flags | acc | right_file | "
            "war_clean | decoys_ans | usd | result |\n"
            "|---|---|---|---|---|---|---:|---:|---:|---:|---:|---|\n",
            encoding="utf-8",
        )

    q_s = report["stages"].get("questions") or {}
    ov = q_s.get("overall") or {}
    acc = f"{ov['accuracy']:.3f}" if ov.get("accuracy") is not None else "n/a"
    rf = f"{ov['right_file_rate']:.3f}" if ov.get("right_file_rate") is not None else "n/a"
    war = f"{ov['war_clean']:.3f}" if ov.get("war_clean") is not None else "n/a"
    decoys = f"{ov.get('decoys_answered', 0)}/{ov.get('decoys_total', 0)}"
    usd = f"${report.get('spend', {}).get('run_usd', 0.0):.4f}"
    flags_txt = report.get("flags_raw") or "default-off"
    result_txt = "PASS" if report["passed"] else "FAIL"
    date_txt = str(report["timestamp"])[:10]
    line = (
        f"| {date_txt} | {report['git_sha']} | promote | {report['answerer']} | "
        f"{report['tier']} | {flags_txt} | {acc} | {rf} | {war} | {decoys} "
        f"| {usd} | {result_txt} |\n"
    )
    with looks_path.open("a", encoding="utf-8") as fh:
        fh.write(line)
    return looks_path


# --- CLI & orchestrator --------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ci_gate.py",
        description=(
            "End-to-end CI gate runner for document parsing, local OCR, and golden questions "
            "(answerer: qwen or spend-capped gemini)."
        ),
    )
    parser.add_argument(
        "--stage",
        choices=["parse", "ocr", "questions", "all"],
        default="all",
        help="Gate stage(s) to run: parse|ocr|questions|all (default: all)",
    )
    parser.add_argument(
        "--answerer",
        choices=["qwen", "gemini", "openrouter"],
        default="qwen",
        help="Model that answers questions: qwen|gemini (default: qwen); openrouter is "
        "spend-capped, model from --or-model",
    )
    parser.add_argument(
        "--or-model",
        default=DEFAULT_OR_MODEL,
        help=f"OpenRouter model id for --answerer openrouter (default: {DEFAULT_OR_MODEL})",
    )
    parser.add_argument(
        "--or-effort",
        default="low",
        help="OpenRouter reasoning effort for --answerer openrouter (default: low)",
    )
    parser.add_argument(
        "--max-usd",
        type=float,
        default=None,
        help="Hard USD spend cap (ledger total + run budget). "
        "REQUIRED with --answerer gemini|openrouter",
    )
    parser.add_argument(
        "--tier",
        choices=["core", "extended", "all"],
        default="core",
        help="Golden question tier to run: core|extended|all (default: core)",
    )
    parser.add_argument(
        "--flags",
        type=str,
        default="",
        help="Comma-separated KEY=VAL build flags (e.g. DOC_MULTIFILE=1,DOC_CARDS_V2=1)",
    )
    parser.add_argument(
        "--lane",
        choices=["wholedoc", "legacy"],
        default="wholedoc",
        help="Document answering lane: wholedoc|legacy (default: wholedoc)",
    )
    parser.add_argument(
        "--golden",
        type=Path,
        default=DEFAULT_GOLDEN,
        help=f"Golden fixtures directory (default: {DEFAULT_GOLDEN})",
    )
    parser.add_argument(
        "--corpus-src",
        type=Path,
        default=DEFAULT_CORPUS_SRC,
        help=f"Stand-in corpus source directory (default: {DEFAULT_CORPUS_SRC})",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help=(
            "Output directory for corpus, DB, report.json, and report.md (default: out/ci/<run-id>)"
        ),
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Previous run directory or report.json for paired baseline comparison",
    )
    parser.add_argument(
        "--pi-limits",
        choices=["on", "off"],
        default="on",
        help=(
            "Run ingest/OCR under Pi-like limits (systemd-run or taskset+ulimit): "
            "on|off (default: on)"
        ),
    )
    parser.add_argument(
        "--ledger",
        type=Path,
        default=DEFAULT_LEDGER,
        help=f"Append-only spend ledger CSV path (default: {DEFAULT_LEDGER})",
    )
    parser.add_argument(
        "--expect-369",
        action="store_true",
        default=False,
        help="Include needs_369 rows/files in active pass denominator",
    )
    parser.add_argument(
        "--expect-359c",
        action="store_true",
        default=False,
        help="Include needs_359c chart rows/checks in active pass denominator",
    )
    parser.add_argument(
        "--ocr-deadline-min",
        type=float,
        default=15.0,
        help="OCR time budget in minutes (default: 15.0)",
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=DEFAULT_BASE_URL,
        help=f"Local Qwen relay base URL (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=DEFAULT_MODEL,
        help=f"Local Qwen model name (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Questions stage only: answer only the first N active rows (smoke runs)",
    )
    parser.add_argument(
        "--strata",
        type=str,
        default="",
        help=(
            "Questions stage only (ticket 366 stop test): comma-separated strata to "
            "answer, e.g. single_fact,table_lookup,decoy,user_style; empty = all"
        ),
    )
    parser.add_argument(
        "--reuse-corpus",
        action="store_true",
        default=False,
        help=(
            "Reuse the existing <out>/corpus.db (+ <out>/corpus) instead of rebuilding it; "
            "fails fast if the DB is missing"
        ),
    )
    parser.add_argument(
        "--child-questions",
        type=Path,
        default=None,
        help=argparse.SUPPRESS,  # internal: questions child entry point (ticket 379)
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # Internal child entry (ticket 379): the pipeline-venv questions child runs
    # the same script with --child-questions <spec.json> and exits with its own
    # code; the parent process merges the child's JSON result into the report.
    if args.child_questions is not None:
        return run_questions_child(args.child_questions)

    # Ticket 374: resolve every CLI path to absolute at parse time. DB paths
    # later become file:// URIs (DbIndex uses Path.as_uri, which raises
    # ValueError for relative paths), and ingest subprocesses run with
    # cwd=REPO_ROOT, so a relative --out would otherwise mean different
    # locations in the parent process versus its children.
    for _attr in ("out", "golden", "corpus_src", "baseline", "ledger"):
        _val = getattr(args, _attr)
        if _val is not None and not Path(_val).is_absolute():
            setattr(args, _attr, Path(_val).resolve())

    # Validate --answerer gemini requires --max-usd BEFORE any call or work
    if args.answerer in PAID_ANSWERERS and args.max_usd is None:
        print(
            f"error: --max-usd is required when --answerer {args.answerer} (hard cap, no default)",
            file=sys.stderr,
        )
        return 2
    if args.answerer == "openrouter":
        # read by _build_openrouter_request in this process or in the questions child
        os.environ["CI_GATE_OR_MODEL"] = args.or_model
        os.environ["CI_GATE_OR_EFFORT"] = args.or_effort

    try:
        flags = parse_flags(args.flags)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    # ticket 366: the questions stage's stratum filter (stop test)
    strata = [s.strip() for s in (args.strata or "").split(",") if s.strip()] or None

    run_id = datetime.now(UTC).strftime("ci-%Y%m%d-%H%M%S")
    out_dir = Path(args.out) if args.out is not None else (REPO_ROOT / "out" / "ci" / run_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    golden = Path(args.golden)
    corpus_src = Path(args.corpus_src)

    limits = select_pi_limits(args.pi_limits)
    enable_parse = args.stage in ("parse", "all")
    enable_ocr = args.stage in ("ocr", "all")
    enable_questions = args.stage in ("questions", "all")

    manifest_info: dict[str, Any] = {"status": "not_checked"}
    stages_out: dict[str, Any] = {}
    fatal_error: str | None = None
    expectations: dict[str, Any] | None = None
    db_path = out_dir / "corpus.db"
    corpus_dir = out_dir / "corpus"

    # --- Input pre-validation (tickets 378/379) ---
    # Validate ALL inputs BEFORE any stage runs: corpus source exists, MANIFEST
    # seal verifies, questions.jsonl loads and passes the full schema, and
    # parse_expectations.json loads. A missing/invalid questions.jsonl must
    # fail in seconds, not after a 4-minute parse+ocr run (the old behavior).
    # Ticket 379 adds: --reuse-corpus requires the existing DB, and the
    # questions stage requires a pipeline-venv python that can import
    # voice_pipeline.ask_documents (5 s preflight, failure printed immediately).
    pipeline_python: Path | None = None
    pipeline_preflight: dict[str, Any] | None = None
    try:
        if not corpus_src.is_dir():
            raise SchemaError(f"corpus source not found: {corpus_src}")
        manifest_info = verify_manifest(golden)
        if enable_questions:
            load_golden_questions(golden / "questions.jsonl")
            if args.reuse_corpus and not db_path.is_file():
                raise SchemaError(
                    f"--reuse-corpus: no existing corpus DB at {db_path} "
                    "(run a parse stage first or drop --reuse-corpus)"
                )
            pipeline_python = locate_pipeline_python()
            pipeline_preflight = preflight_pipeline_import(pipeline_python)
            if not pipeline_preflight["ok"]:
                print(f"preflight: {pipeline_preflight['reason']}", file=sys.stderr)
                raise GateError(
                    "pipeline python preflight failed (no stages run): "
                    f"{pipeline_preflight['reason']}"
                )
        if enable_parse or enable_ocr:
            expectations = load_parse_expectations(golden / "parse_expectations.json")
    except Exception as exc:  # noqa: BLE001 - report must survive any validation crash
        fatal_error = f"input validation failed before any stage: {exc}"
        print(f"error: {exc}", file=sys.stderr)

    if fatal_error is None:
        try:
            if enable_parse:
                assert expectations is not None
                parse_res = run_parse_stage(
                    corpus_src=corpus_src,
                    golden=golden,
                    out_dir=out_dir,
                    expectations=expectations,
                    limits=limits,
                    flags=flags,
                    ocr_deadline_min=args.ocr_deadline_min,
                    expect_369=args.expect_369,
                    expect_359c=args.expect_359c,
                    db_path=db_path,
                )
                stages_out["parse"] = parse_res
            elif (enable_ocr or enable_questions) and not db_path.is_file():
                # Build corpus and ingest so ocr/questions has a usable corpus.db
                corpus_dir, _copied = build_corpus(corpus_src, golden, out_dir)
                run_ingest_subprocess(
                    corpus_dir,
                    db_path,
                    limits,
                    ocr=True,
                    ocr_deadline_min=args.ocr_deadline_min,
                    flags=flags,
                )

            if enable_ocr:
                assert expectations is not None
                stages_out["ocr"] = evaluate_ocr_stage(db_path, golden, expectations)

            if enable_questions:
                if os.environ.get("CI_GATE_QUESTIONS_INPROC", "").strip():
                    # Test-only switch (ticket 379): keep the questions stage in
                    # this process so tests can monkeypatch run_questions_stage.
                    stages_out["questions"] = run_questions_stage(
                        questions_path=golden / "questions.jsonl",
                        db_path=db_path,
                        corpus_dir=corpus_dir,
                        out_dir=out_dir,
                        answerer=args.answerer,
                        max_usd=args.max_usd,
                        tier=args.tier,
                        lane=args.lane,
                        flags=flags,
                        baseline=args.baseline,
                        ledger_path=args.ledger,
                        expect_369=args.expect_369,
                        expect_359c=args.expect_359c,
                        model=args.model,
                        base_url=args.base_url,
                        limit=args.limit,
                        strata=strata,
                    )
                else:
                    # Ticket 379: run the questions stage in a subprocess under the
                    # pipeline venv python (voice_pipeline needs pipecat/mcp, which
                    # the root venv lacks). The Gemini spend cap/ledger runs in the
                    # child; the parent only merges the JSON result (no double count).
                    assert pipeline_python is not None
                    spec = build_questions_child_spec(
                        out_dir=out_dir,
                        golden=golden,
                        db_path=db_path,
                        corpus_dir=corpus_dir,
                        answerer=args.answerer,
                        max_usd=args.max_usd,
                        tier=args.tier,
                        lane=args.lane,
                        flags=flags,
                        baseline=args.baseline,
                        ledger_path=args.ledger,
                        expect_369=args.expect_369,
                        expect_359c=args.expect_359c,
                        model=args.model,
                        base_url=args.base_url,
                        limit=args.limit,
                        strata=strata,
                    )
                    stages_out["questions"] = run_questions_child_process(
                        pipeline_python=pipeline_python, spec=spec
                    )
        except Exception as exc:  # noqa: BLE001 - ticket 379: report must survive any crash
            # Record the failure but fall through so the report files are still
            # written with the stage results gathered so far (tickets 378/379).
            # This deliberately catches MORE than GateError/SchemaError: an
            # unexpected ImportError/OSError in a stage must not swallow the report.
            fatal_error = f"stage crashed: {type(exc).__name__}: {exc}"
            print(f"error: {fatal_error}", file=sys.stderr)

    all_passed = fatal_error is None and all(
        bool(s.get("passed")) for s in stages_out.values() if s.get("enabled")
    )
    exit_code = 0 if all_passed else 1

    q_spend = (stages_out.get("questions") or {}).get("spend") or {
        "est_usd_before": 0.0,
        "run_usd": 0.0,
        "ledger_total_usd": 0.0,
        "max_usd": args.max_usd,
        "stopped_at_cap": False,
    }

    report: dict[str, Any] = {
        "run_id": out_dir.name,
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_sha": read_git_sha_no_subprocess(REPO_ROOT),
        "stage": args.stage,
        "answerer": args.answerer,
        "lane": args.lane,
        "tier": args.tier,
        "limit": args.limit,
        "reuse_corpus": args.reuse_corpus,
        "pipeline_python": str(pipeline_python) if pipeline_python is not None else None,
        "pipeline_preflight": pipeline_preflight,
        "flags": flags,
        "flags_raw": args.flags,
        "max_usd": args.max_usd,
        "ledger_path": str(args.ledger),
        "spend": q_spend,
        "pi_limits": {
            "enabled": limits.enabled,
            "mechanism": limits.mechanism,
            "cmd_prefix": list(limits.cmd_prefix),
            "rlimit_as_bytes": limits.rlimit_as_bytes,
            "note": limits.note,
        },
        "manifest": manifest_info,
        "stages": stages_out,
        "error": fatal_error,
        "passed": all_passed,
        "exit_code": exit_code,
    }

    (out_dir / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (out_dir / "report.md").write_text(format_report_md(report), encoding="utf-8")

    if args.answerer == "gemini":
        append_looks_md(golden, report)

    print(
        f"ci_gate: {'PASS' if all_passed else 'FAIL'} (exit={exit_code}) "
        f"-> {out_dir / 'report.json'}"
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
