"""
detect_recurring.py — Identify recurring payments and subscriptions.

Algorithm:
  1. Group transactions by (account_id, merchant_name) with amount within 5%.
  2. Test the date intervals for regularity (weekly / monthly / quarterly /
     semi-annual / annual).
  3. Flag series that meet confidence thresholds.

Usage:
    python tools/detect_recurring.py \
        --input  ".tmp/categorized.json" \
        --output ".tmp/analysis_recurring.json"
"""

import argparse
import json
import os
import re
import sys
from datetime import date, datetime
from statistics import median, stdev


# ---------------------------------------------------------------------------
# Interval definitions (days)
# ---------------------------------------------------------------------------

INTERVALS = [
    ("weekly",      5,   9,   4),
    ("monthly",     25,  35,  10),
    ("quarterly",   80,  100, 20),
    ("semi_annual", 170, 195, 25),
    ("annual",      350, 380, 30),
]


def classify_interval(days_list: list[float]) -> str | None:
    """Return interval label if the list of day-gaps fits a known pattern."""
    if not days_list:
        return None
    med = median(days_list)
    for label, lo, hi, _ in INTERVALS:
        if lo <= med <= hi:
            return label
    return None


def interval_is_consistent(days_list: list[float], label: str) -> bool:
    """Return True if the standard deviation is within tolerance for the interval."""
    if len(days_list) < 2:
        return True
    sd = stdev(days_list) if len(days_list) > 1 else 0
    for lbl, _, _, tolerance in INTERVALS:
        if lbl == label:
            return sd <= tolerance
    return False


def amounts_similar(a: float, b: float, pct: float = 0.05) -> bool:
    if a == 0 and b == 0:
        return True
    if a == 0 or b == 0:
        return False
    return abs(a - b) / max(abs(a), abs(b)) <= pct


def parse_iso_date(s: str) -> date | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def slugify(s: str) -> str:
    s = s.lower()
    s = re.sub(r'[^a-z0-9]+', '_', s)
    return s.strip('_')


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run(input_path: str, output_path: str):
    if not os.path.isfile(input_path):
        print(json.dumps({"error": f"Input file not found: {input_path}"}))
        sys.exit(1)

    with open(input_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    transactions = data.get("transactions", [])

    # Index transactions by txn_id for easy update
    txn_map = {t["txn_id"]: t for t in transactions}

    # Group by (account_id, merchant_name) — amounts must be within 5% of median
    groups: dict[str, list] = {}
    for txn in transactions:
        if not txn.get("date") or txn.get("amount") is None:
            continue
        # Skip credits / refunds (positive amounts) — focus on charges
        if txn["amount"] >= 0:
            continue
        key = f"{txn['account_id']}||{txn['merchant_name'].lower()}"
        groups.setdefault(key, []).append(txn)

    recurring_series = []
    flagged_txn_ids: set[str] = set()

    for key, group in groups.items():
        if len(group) < 2:
            continue

        # Sort by date
        group_sorted = sorted(group, key=lambda t: t["date"])
        amounts = [abs(t["amount"]) for t in group_sorted]
        median_amount = median(amounts)

        # Filter to transactions with amounts within 5% of the median
        consistent = [t for t in group_sorted if amounts_similar(abs(t["amount"]), median_amount)]
        if len(consistent) < 2:
            continue

        dates = [parse_iso_date(t["date"]) for t in consistent if parse_iso_date(t["date"])]
        dates.sort()
        if len(dates) < 2:
            continue

        # Compute gaps between consecutive dates
        gaps = [(dates[i + 1] - dates[i]).days for i in range(len(dates) - 1)]

        interval_label = classify_interval(gaps)
        if not interval_label:
            continue

        consistent_enough = interval_is_consistent(gaps, interval_label)

        # Confidence: 3+ occurrences + consistent, OR 2 occurrences with identical amounts
        is_confident = (
            (len(consistent) >= 3 and consistent_enough) or
            (len(consistent) == 2 and consistent[0]["amount"] == consistent[1]["amount"])
        )

        if not is_confident:
            continue

        # Build group_id
        account_part = consistent[0]["account_id"]
        merchant_part = slugify(consistent[0]["merchant_name"])
        group_id = f"recurring_{merchant_part}_{account_part}"

        # Estimate representative amount (median)
        rep_amount = -round(median_amount, 2)

        series = {
            "group_id": group_id,
            "merchant": consistent[0]["merchant_name"],
            "account_id": account_part,
            "account_display": consistent[0]["account_display"],
            "interval": interval_label,
            "amount": rep_amount,
            "occurrences": len(consistent),
            "first_seen": min(t["date"] for t in consistent),
            "last_seen": max(t["date"] for t in consistent),
            "txn_ids": [t["txn_id"] for t in consistent]
        }
        recurring_series.append(series)

        for txn in consistent:
            txn_map[txn["txn_id"]]["is_recurring"] = True
            txn_map[txn["txn_id"]]["recurring_group_id"] = group_id
            txn_map[txn["txn_id"]]["recurring_interval"] = interval_label
            txn_map[txn["txn_id"]]["recurring_amount"] = rep_amount
            flagged_txn_ids.add(txn["txn_id"])

    data["recurring_summary"] = {
        "total_series": len(recurring_series),
        "total_flagged_transactions": len(flagged_txn_ids),
        "series": recurring_series
    }
    data["transactions"] = list(txn_map.values())

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    # Summary to stdout
    print(json.dumps({
        "status": "ok",
        "recurring_series_found": len(recurring_series),
        "flagged_transactions": len(flagged_txn_ids),
        "series": [
            {
                "merchant": s["merchant"],
                "account": s["account_display"],
                "interval": s["interval"],
                "amount": s["amount"],
                "occurrences": s["occurrences"]
            }
            for s in sorted(recurring_series, key=lambda x: abs(x["amount"]), reverse=True)
        ],
        "output_file": output_path
    }, indent=2))
    sys.exit(0)


def main():
    parser = argparse.ArgumentParser(description="Detect recurring payments and subscriptions.")
    parser.add_argument("--input", default=".tmp/categorized.json")
    parser.add_argument("--output", default=".tmp/analysis_recurring.json")
    args = parser.parse_args()
    run(args.input, args.output)


if __name__ == "__main__":
    main()
