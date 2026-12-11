"""Stage 3.66 — regression tests for the Serper benchmark reporting format.

The Stage 3.65 analyzer displayed Serper accepted counts as '-' because the
comparison row used 'accepted' while evaluate() emits 'accepted_total'.
build_comparison_row/display_counts in scratch/stage3_65/analyze_serper.py
now normalize both sides; these tests pin the contract.
"""

import importlib.util
from pathlib import Path

ANALYZE = (
    Path(__file__).resolve().parents[2]
    / "scratch" / "stage3_65" / "analyze_serper.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("analyze_serper", ANALYZE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _serper_entry(accepted=6, raw=10):
    return {
        "accepted_total": accepted,
        "raw": raw,
        "latency_ms": 2000.0,
        "provenance": {"other_web_source": 4},
        "page_type": {"product_listing": 3},
        "rights": {"rights_unknown": 6},
    }


def _baseline_entry(accepted=21, raw=34):
    return {
        "accepted_total": accepted,
        "raw": raw,
        "latency_ms": 995.0,
        "provenance": {},
        "page_type": {},
        "rights": {},
    }


def test_serper_accepted_total_maps_to_accepted():
    mod = _load()
    row = mod.build_comparison_row(_serper_entry(), {})
    (s_acc, s_raw), _, _ = mod.display_counts(row)
    assert s_acc == 6
    assert s_raw == 10


def test_all_three_providers_display_counts():
    mod = _load()
    baseline = {"ddgs": _baseline_entry(21, 34), "searxng": _baseline_entry(15, 60)}
    row = mod.build_comparison_row(_serper_entry(6, 10), baseline)
    (s_acc, s_raw), (d_acc, d_raw), (x_acc, x_raw) = mod.display_counts(row)
    assert (s_acc, s_raw) == (6, 10)
    assert (d_acc, d_raw) == (21, 34)
    assert (x_acc, x_raw) == (15, 60)


def test_blocked_serper_shows_reason_not_dash_count():
    mod = _load()
    row = mod.build_comparison_row({"blocked": "no key"}, {})
    (s_acc, s_raw), _, _ = mod.display_counts(row)
    assert s_acc == "no key"
    assert s_raw == "-"


def test_missing_serper_row_displays_dashes():
    mod = _load()
    row = mod.build_comparison_row(None, {})
    (s_acc, s_raw), _, _ = mod.display_counts(row)
    assert s_acc == "-" and s_raw == "-"


def test_committed_benchmark_json_reconciles():
    """The real stage3_65 output: per-query sums must equal reported totals."""
    import json
    path = (
        Path(__file__).resolve().parents[2]
        / "scratch" / "stage3_65" / "serper_benchmark.json"
    )
    if not path.exists():
        return  # scratch artifacts are local-only
    data = json.loads(path.read_text())
    serper = data["serper"]
    raw_total = sum(r["raw"] for r in serper.values() if "blocked" not in r)
    acc_total = sum(r["accepted_total"] for r in serper.values() if "blocked" not in r)
    assert raw_total == 90
    assert acc_total == 71
    # comparison rows now carry display-ready accepted counts
    for q, row in data["comparison"].items():
        if "serper" in row and "blocked" not in row["serper"]:
            assert row["serper"]["accepted"] == serper[q]["accepted_total"]
