"""gold_calc.py -- deterministic gold-value computation for the golden-set extras.

Reads the extras' OWN data (openpyxl for the multi-sheet XLSX, stdlib csv for the
sensor CSV, the policy Markdown pair, and the ODS calibration table) and computes
min / max / sum / mean / rank / percent-change / ratio aggregates. No network, no LLM.

verify_golden.py (design section 3.4, check 7) executes every `gold_calc.py::<name>`
referenced by a row in questions.jsonl and asserts it matches the row's gold_answer
to the stated rounding. Run as a script to print the full gold table.

The extras live in eval/golden/corpus_extra/ (mounted by the gate as extra/); the
base directory is overridable via $GOLDEN_CORPUS_EXTRA or argv[1].
"""

from __future__ import annotations

import csv
import io
import os
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

try:
    import openpyxl  # available in the w250 venv
except ImportError:  # pragma: no cover - openpyxl is expected to be present
    openpyxl = None

HERE = Path(__file__).resolve().parent
DEFAULT_BASE = HERE / "corpus_extra"


def _base(base: str | Path | None = None) -> Path:
    if base is not None:
        return Path(base)
    env = os.environ.get("GOLDEN_CORPUS_EXTRA")
    return Path(env) if env else DEFAULT_BASE


# --- loaders (read the extras' real data; never hardcoded) -------------------------


def load_ridership(base: Path) -> dict[str, tuple[float, float]]:
    """Return {station: (ridership_2024, ridership_2025)} in thousands."""
    if openpyxl is None:  # pragma: no cover
        raise RuntimeError("openpyxl is required for the ridership workbook")
    ws = openpyxl.load_workbook(base / "sheets" / "brambleton_ridership.xlsx", data_only=True)[
        "Ridership_2024_2025"
    ]
    rows = list(ws.iter_rows(values_only=True))
    hdr = next(i for i, r in enumerate(rows) if r and r[0] == "Station")
    out: dict[str, tuple[float, float]] = {}
    for r in rows[hdr + 1 :]:
        if not r or r[0] is None:
            continue
        station = str(r[0])
        if station.startswith("*") or station.startswith("("):  # footnote row
            continue
        out[station] = (float(r[1]), float(r[2]))
    return out


def load_station_meta(base: Path) -> dict[str, tuple[float, int]]:
    """Return {station: (capacity, opened_year)}."""
    if openpyxl is None:  # pragma: no cover
        raise RuntimeError("openpyxl is required for the ridership workbook")
    ws = openpyxl.load_workbook(base / "sheets" / "brambleton_ridership.xlsx", data_only=True)[
        "Station_Meta"
    ]
    rows = list(ws.iter_rows(values_only=True))
    hdr = next(i for i, r in enumerate(rows) if r and r[0] == "Station")
    out: dict[str, tuple[float, int]] = {}
    for r in rows[hdr + 1 :]:
        if not r or r[0] is None:
            continue
        out[str(r[0])] = (float(r[1]), int(r[2]))
    return out


def load_sensor(base: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Return (header, rows) for the Kestrel sensor CSV, skipping title + note lines."""
    lines = (base / "sheets" / "kestrel_sensor_readings.csv").read_text().splitlines()
    hdr_idx = next(i for i, ln in enumerate(lines) if ln.startswith("timestamp,"))
    reader = csv.reader(io.StringIO("\n".join(lines[hdr_idx:])))
    header = next(reader)
    rows: list[dict[str, str]] = []
    for row in reader:
        if not row or not row[0].strip() or row[0].startswith("Note"):
            continue
        rows.append(dict(zip(header, row, strict=False)))
    return header, rows


def load_policy(base: Path, year: str) -> dict[str, float]:
    """Return {meal_cap, mileage, approval} from one policy Markdown edition."""
    fname = (
        "travel_reimbursement_2024.md" if year == "2024" else "travel_reimbursement_2025_revised.md"
    )
    text = (base / "policies" / fname).read_text(encoding="utf-8")

    def money(label: str, unit: str | None = None) -> float:
        pat = rf"{label}:\s*\$\s*([\d.,]+)" + (rf"/\s*{re.escape(unit)}" if unit else "")
        m = re.search(pat, text)
        if not m:
            raise ValueError(f"{fname}: {label!r} not found")
        return float(m.group(1).replace(",", ""))

    return {
        "meal_cap": money("Meal cap", "day"),
        "mileage": money("Mileage", "mile"),
        "approval": money("Approval threshold"),
    }


def load_equipment(base: Path) -> dict[str, str]:
    """Return {equipment: setting} from the ODS calibration table (first <table:table>)."""
    xml_bytes = zipfile.ZipFile(base / "alt" / "vespera_equipment.ods").read("content.xml")
    text = re.findall(r"<text:p[^>]*>([^<]*)</text:p>", xml_bytes.decode("utf-8"))
    vals = [re.sub(r"^\s+|\s+$", "", v) for v in text]
    # layout: Equipment, Setting, <eq1>, <set1>, <eq2>, <set2>, ...
    pairs: dict[str, str] = {}
    body = vals[2:]
    for i in range(0, len(body) - 1, 2):
        pairs[body[i]] = body[i + 1]
    return pairs


# --- aggregate computation --------------------------------------------------------


def _col(rows: list[dict[str, str]], name: str) -> list[float]:
    return [float(r[name]) for r in rows]


def _extreme(items: dict[str, float], fn: Any) -> tuple[str, float]:
    k, v = fn(items.items(), key=lambda kv: kv[1])
    return k, v


def build_calcs(base: Path | str | None = None) -> dict[str, str]:
    """Compute every gold value from the extras' own data -> {calc_name: answer}."""
    base = _base(base)
    riders = load_ridership(base)
    meta = load_station_meta(base)
    _, sensor = load_sensor(base)
    pol24 = load_policy(base, "2024")
    pol25 = load_policy(base, "2025")
    equip = load_equipment(base)

    C: dict[str, str] = {}
    r24 = {s: v[0] for s, v in riders.items()}
    r25 = {s: v[1] for s, v in riders.items()}
    pcts = {s: (v[1] - v[0]) / v[0] * 100 for s, v in riders.items() if v[0]}
    cap = {s: v[0] for s, v in meta.items()}

    # E08 multi-sheet ridership: percent change / rank / totals / means
    s, p = _extreme(pcts, max)
    C["brambleton_max_pct_change_24_25"] = f"{s}, {p:.1f}%"
    s, p = _extreme(pcts, min)
    C["brambleton_min_pct_change_24_25"] = f"{s}, {p:.1f}%"
    t24, t25 = sum(r24.values()), sum(r25.values())
    C["brambleton_total_2024"] = f"{t24:.1f}"
    C["brambleton_total_2025"] = f"{t25:.1f}"
    C["brambleton_mean_2024"] = f"{t24 / len(r24):.2f}"
    C["brambleton_mean_2025"] = f"{t25 / len(r25):.2f}"
    C["brambleton_overall_pct_change_24_25"] = f"{(t25 - t24) / t24 * 100:.1f}%"
    s, v = _extreme(r25, max)
    C["brambleton_largest_2025"] = f"{s}, {v:.1f}"
    s, v = _extreme(r24, min)
    C["brambleton_smallest_2024"] = f"{s}, {v:.1f}"
    C["brambleton_growth_rank_top"] = sorted(pcts, key=pcts.get, reverse=True)[0]
    C["brambleton_harbor_line_2025"] = f"{riders['Harbor Line'][1]:.1f}"

    # E08 station meta: capacity min/max
    s, v = _extreme(cap, max)
    C["brambleton_capacity_max"] = f"{s}, {v:.0f}"
    s, v = _extreme(cap, min)
    C["brambleton_capacity_min"] = f"{s}, {v:.0f}"

    # E09 sensor CSV: min/max/mean per numeric column + count
    for name in ("buoy_depth_m", "salinity_PSU", "temp_C", "battery_pct", "wave_height_m"):
        vals = _col(sensor, name)
        C[f"kestrel_{name}_min"] = f"{min(vals):.2f}"
        C[f"kestrel_{name}_max"] = f"{max(vals):.2f}"
        C[f"kestrel_{name}_mean"] = f"{sum(vals) / len(vals):.2f}"
    C["kestrel_n_readings"] = str(len(sensor))

    # E13/E14 policy near-duplicate: values + version deltas
    C["policy_meal_cap_2024"] = f"${pol24['meal_cap']:.0f}/day"
    C["policy_meal_cap_2025"] = f"${pol25['meal_cap']:.0f}/day"
    C["policy_mileage_2024"] = f"${pol24['mileage']:.2f}/mile"
    C["policy_mileage_2025"] = f"${pol25['mileage']:.2f}/mile"
    C["policy_approval_2024"] = f"${pol24['approval']:.0f}"
    C["policy_approval_2025"] = f"${pol25['approval']:.0f}"
    C["policy_meal_cap_delta_24_25"] = f"${pol25['meal_cap'] - pol24['meal_cap']:.0f}/day"
    C["policy_mileage_delta_24_25"] = f"${pol25['mileage'] - pol24['mileage']:.2f}/mile"

    # E15b equipment ODS (needs_369): calibration settings
    for eq, setting in equip.items():
        key = eq.lower().replace("-", "_").replace(" ", "_")
        C[f"vespera_{key}"] = setting

    return C


def calc(name: str, base: str | Path | None = None) -> str:
    """Return the gold value for `name` (KeyError with the available names if unknown)."""
    table = build_calcs(base)
    if name not in table:
        raise KeyError(f"unknown calc {name!r}; available: {sorted(table)}")
    return table[name]


def main(argv: list[str]) -> int:
    base = _base(argv[1] if len(argv) > 1 else None)
    table = build_calcs(base)
    for name in sorted(table):
        print(f"{name} = {table[name]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
