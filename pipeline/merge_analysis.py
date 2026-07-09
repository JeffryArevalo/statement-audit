"""
merge_analysis.py — Produce the final unified transaction JSON and a compact
audit_summary.json that Claude reads before asking the user clarifying questions.

Usage:
    python tools/merge_analysis.py \
        --flagged  ".tmp/analysis_flagged.json" \
        --output   ".tmp/analysis_final.json" \
        --summary  ".tmp/audit_summary.json"
"""

import argparse
import json
import os
import sys
from collections import defaultdict


def to_monthly_amount(amount: float, interval: str) -> float:
    """Convert a recurring charge to monthly equivalent."""
    amt = abs(amount)
    if interval == "annual":
        return amt / 12
    elif interval == "semi_annual":
        return amt / 6
    elif interval == "quarterly":
        return amt / 3
    elif interval == "weekly":
        return amt * 4.33
    return amt  # monthly


def run(flagged_path: str, output_path: str, summary_path: str):
    if not os.path.isfile(flagged_path):
        print(json.dumps({"error": f"Input file not found: {flagged_path}"}))
        sys.exit(1)

    with open(flagged_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    transactions = data.get("transactions", [])
    recurring_series = data.get("recurring_summary", {}).get("series", [])
    duplicate_groups = data.get("duplicate_summary", {}).get("groups", [])
    personal_summary = data.get("personal_flag_summary", {})

    # -----------------------------------------------------------------------
    # Compute summary statistics
    # -----------------------------------------------------------------------

    total_spend = sum(t["amount"] for t in transactions if t.get("amount") is not None and t["amount"] < 0)
    total_credits = sum(t["amount"] for t in transactions if t.get("amount") is not None and t["amount"] > 0)

    # By category
    by_category: dict[str, dict] = defaultdict(lambda: {"count": 0, "total": 0.0})
    for txn in transactions:
        cat = txn.get("category") or "uncategorized"
        by_category[cat]["count"] += 1
        if txn.get("amount") is not None:
            by_category[cat]["total"] = round(by_category[cat]["total"] + txn["amount"], 2)

    # Accounts
    account_map: dict[str, dict] = {}
    for txn in transactions:
        aid = txn["account_id"]
        if aid not in account_map:
            account_map[aid] = {
                "account_id": aid,
                "account_display": txn.get("account_display", aid),
                "account_type": txn.get("account_type", ""),
                "transaction_count": 0,
                "total_charges": 0.0,
                "total_credits": 0.0
            }
        account_map[aid]["transaction_count"] += 1
        amt = txn.get("amount") or 0
        if amt < 0:
            account_map[aid]["total_charges"] = round(account_map[aid]["total_charges"] + amt, 2)
        else:
            account_map[aid]["total_credits"] = round(account_map[aid]["total_credits"] + amt, 2)

    # Top merchants by spend
    merchant_spend: dict[str, float] = defaultdict(float)
    merchant_count: dict[str, int] = defaultdict(int)
    for txn in transactions:
        m = txn.get("merchant_name", "Unknown")
        amt = txn.get("amount") or 0
        if amt < 0:
            merchant_spend[m] += abs(amt)
            merchant_count[m] += 1

    top_merchants = sorted(merchant_spend.items(), key=lambda x: -x[1])[:10]

    # Needs review
    needs_review = [t for t in transactions if t.get("needs_review")]
    top_review_reasons: dict[str, int] = defaultdict(int)
    for txn in needs_review:
        reason = txn.get("review_reason") or "Unspecified"
        # Take just the first reason if multiple
        top_review_reasons[reason.split(";")[0].strip()] += 1

    # Date range
    dates = [t["date"] for t in transactions if t.get("date")]
    date_min = min(dates) if dates else None
    date_max = max(dates) if dates else None

    # -----------------------------------------------------------------------
    # Build audit_summary.json
    # -----------------------------------------------------------------------

    audit_summary = {
        "total_transactions": len(transactions),
        "total_spend": round(total_spend, 2),
        "total_credits": round(total_credits, 2),
        "date_range": {"from": date_min, "to": date_max},
        "accounts": list(account_map.values()),
        "by_category": {
            k: {"count": v["count"], "total": round(v["total"], 2)}
            for k, v in sorted(by_category.items(), key=lambda x: x[1]["total"])
        },
        "top_merchants": [
            {"merchant": m, "total": round(s, 2), "count": merchant_count[m]}
            for m, s in top_merchants
        ],
        "recurring_series": [
            {
                "merchant": s["merchant"],
                "interval": s["interval"],
                "amount": s["amount"],
                "accounts": [s["account_display"]],
                "count": s["occurrences"],
                "group_id": s["group_id"]
            }
            for s in sorted(recurring_series, key=lambda x: abs(x["amount"]), reverse=True)
        ],
        "duplicate_groups": [
            {
                "merchant": g["service"],
                "type": g["duplicate_type"],
                "accounts": [g["card_a"]["account_display"], g["card_b"]["account_display"]],
                "monthly_total": g["monthly_total_est"],
                "annual_waste_est": g["annual_waste_est"],
                "group_id": g["group_id"],
                "confirmed": g.get("confirmed", False)
            }
            for g in sorted(duplicate_groups, key=lambda x: -x["annual_waste_est"])
        ],
        "personal_flags": {
            "count": personal_summary.get("total_flagged", 0),
            "top_merchants": [
                m["merchant"] for m in personal_summary.get("top_merchants", [])[:5]
            ]
        },
        "needs_review": {
            "count": len(needs_review),
            "top_reasons": dict(sorted(top_review_reasons.items(), key=lambda x: -x[1])[:5])
        },
        "uncategorized_count": by_category.get("uncategorized", {}).get("count", 0)
    }

    # -----------------------------------------------------------------------
    # Write outputs
    # -----------------------------------------------------------------------

    # Final transaction file (same structure, just confirmed as the final state)
    data["audit_complete"] = True
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    with open(summary_path, 'w', encoding='utf-8') as f:
        json.dump(audit_summary, f, indent=2, ensure_ascii=False)

    print(json.dumps({
        "status": "ok",
        "total_transactions": len(transactions),
        "total_spend": audit_summary["total_spend"],
        "recurring_series": len(recurring_series),
        "duplicate_groups": len(duplicate_groups),
        "personal_flags": audit_summary["personal_flags"]["count"],
        "needs_review": audit_summary["needs_review"]["count"],
        "uncategorized": audit_summary["uncategorized_count"],
        "output_file": output_path,
        "summary_file": summary_path
    }, indent=2))
    sys.exit(0)


def main():
    parser = argparse.ArgumentParser(description="Merge all analysis passes into final JSON + audit summary.")
    parser.add_argument("--flagged", default=".tmp/analysis_flagged.json")
    parser.add_argument("--output", default=".tmp/analysis_final.json")
    parser.add_argument("--summary", default=".tmp/audit_summary.json")
    args = parser.parse_args()
    run(args.flagged, args.output, args.summary)


if __name__ == "__main__":
    main()
