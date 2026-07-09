"""
normalize_transactions.py — Merge all raw_{slug}.json files from .tmp/ into a single
unified transaction list with a stable schema and unique transaction IDs.

Usage:
    python tools/normalize_transactions.py \
        --input-dir ".tmp" \
        --output    ".tmp/normalized.json"

Output:
    JSON file with a list of normalized transactions, each with the full schema.
"""

import argparse
import glob
import json
import os
import re
import sys
from datetime import datetime


# ---------------------------------------------------------------------------
# Merchant name extraction — strips noise from raw descriptions
# ---------------------------------------------------------------------------

_PHONE_RE = re.compile(r'\s+\d{3}[\-.\s]\d{3,4}[\-.\s]\d{4}')
_CITY_STATE_RE = re.compile(r'\s+[A-Z]{2,3}\s+[A-Z]{2}$')
_REF_CODE_RE = re.compile(r'\s+[A-Z0-9]{6,}$')
_PREFIX_RE = re.compile(
    r'^(SQ\s*\*|TST\*\s*|PP\*|PAYPAL\s*\*|AMZN\s+MKTP\s*|WWW\.)',
    re.IGNORECASE
)


def extract_merchant(description_clean: str, description_raw: str) -> str:
    """
    Derive a clean merchant name from ingest-time description_clean.
    Falls back to raw if clean is empty.
    """
    s = (description_clean or description_raw or '').strip()
    if not s:
        return 'Unknown'
    # Strip phone numbers
    s = _PHONE_RE.sub('', s)
    # Strip trailing city/state
    s = _CITY_STATE_RE.sub('', s)
    # Strip trailing reference codes (6+ uppercase alphanumeric)
    s = _REF_CODE_RE.sub('', s)
    # Strip known service prefixes
    s = _PREFIX_RE.sub('', s)
    # Clean up punctuation
    s = re.sub(r'[*#]+', ' ', s).strip()
    s = re.sub(r'\s{2,}', ' ', s)
    # Take only the first meaningful segment (before a slash or comma)
    s = re.split(r'[/,]', s)[0].strip()
    return s.title() if s else 'Unknown'


# ---------------------------------------------------------------------------
# Date normalization
# ---------------------------------------------------------------------------

_DATE_FORMATS = [
    '%m/%d/%Y', '%m/%d/%y',
    '%Y-%m-%d',
    '%m-%d-%Y', '%m-%d-%y',
    '%b %d, %Y', '%B %d, %Y',
    '%d %b %Y', '%d %B %Y',
]


def normalize_date(raw: str) -> str | None:
    if not raw:
        return None
    raw = str(raw).strip()
    # Already ISO
    if re.match(r'^\d{4}-\d{2}-\d{2}$', raw):
        return raw
    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(raw, fmt)
            if dt.year == 1900:
                dt = dt.replace(year=datetime.now().year)
            return dt.strftime('%Y-%m-%d')
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Build normalized transaction
# ---------------------------------------------------------------------------

EMPTY_TRANSACTION = {
    "txn_id": None,
    "account_id": None,
    "account_display": None,
    "account_type": None,
    "date": None,
    "description_raw": None,
    "description_clean": None,
    "merchant_name": None,
    "amount": None,
    "category": None,
    "is_recurring": False,
    "recurring_group_id": None,
    "recurring_interval": None,
    "recurring_amount": None,
    "is_duplicate_subscription": False,
    "duplicate_group_id": None,
    "duplicate_type": None,
    "personal_flag": False,
    "personal_flag_reason": None,
    "needs_review": False,
    "review_reason": None,
    "notes": ""
}


def make_txn_id(account_id: str, index: int) -> str:
    return f"{account_id}_{index:04d}"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run(input_dir: str, output_path: str):
    pattern = os.path.join(input_dir, "raw_*.json")
    raw_files = sorted(glob.glob(pattern))

    if not raw_files:
        print(json.dumps({
            "error": f"No raw_*.json files found in {input_dir}. Run ingest_pdf.py first."
        }))
        sys.exit(1)

    all_transactions = []
    account_summaries = []
    global_warnings = []

    for filepath in raw_files:
        with open(filepath, 'r', encoding='utf-8') as f:
            raw = json.load(f)

        account_id = raw.get("account_id", "unknown")
        account_display = raw.get("account_display", account_id)
        account_type = raw.get("account_type", "unknown")
        source_file = raw.get("source_file", "")
        txns = raw.get("transactions", [])
        file_warnings = raw.get("parse_warnings", [])

        if file_warnings:
            global_warnings.append({
                "account": account_display,
                "source_file": source_file,
                "warnings": file_warnings
            })

        count_before = len(all_transactions)

        for i, raw_txn in enumerate(txns):
            txn = dict(EMPTY_TRANSACTION)

            txn["txn_id"] = make_txn_id(account_id, i)
            txn["account_id"] = account_id
            txn["account_display"] = account_display
            txn["account_type"] = account_type

            raw_date = raw_txn.get("raw_date", "") or raw_txn.get("date_parsed", "")
            txn["date"] = normalize_date(raw_txn.get("date_parsed") or raw_date)

            txn["description_raw"] = raw_txn.get("raw_description", "")
            txn["description_clean"] = raw_txn.get("description_clean", "")
            txn["merchant_name"] = extract_merchant(
                txn["description_clean"], txn["description_raw"]
            )

            amount = raw_txn.get("raw_amount")
            if amount is not None:
                try:
                    txn["amount"] = float(amount)
                except (TypeError, ValueError):
                    txn["amount"] = None
                    txn["needs_review"] = True
                    txn["review_reason"] = f"Could not parse amount: {raw_txn.get('raw_amount')}"
            else:
                txn["needs_review"] = True
                txn["review_reason"] = "Amount missing"

            all_transactions.append(txn)

        count_added = len(all_transactions) - count_before
        account_summaries.append({
            "account_id": account_id,
            "account_display": account_display,
            "account_type": account_type,
            "source_file": source_file,
            "transaction_count": count_added
        })

    # Sort by date ascending for consistent downstream processing
    def sort_key(t):
        return t["date"] or "0000-00-00"

    all_transactions.sort(key=sort_key)

    # ---------------------------------------------------------------------------
    # Deduplication — remove exact duplicates that appear when statement periods
    # overlap across multiple PDFs for the same account.
    # A duplicate is: same account_id + same date + same amount + same description.
    # When duplicates exist, keep the first occurrence.
    # ---------------------------------------------------------------------------
    seen_keys: set[str] = set()
    deduped: list = []
    dup_count = 0

    for txn in all_transactions:
        # Build a fingerprint: account + date + amount (to 2 dp) + first 40 chars of raw description
        amount_str = f"{txn['amount']:.2f}" if txn.get("amount") is not None else "null"
        desc_key = (txn.get("description_raw") or "")[:40].strip().lower()
        fingerprint = f"{txn['account_id']}|{txn.get('date', '')}|{amount_str}|{desc_key}"

        if fingerprint in seen_keys:
            dup_count += 1
            continue
        seen_keys.add(fingerprint)
        deduped.append(txn)

    all_transactions = deduped

    # Re-assign IDs after sort + dedup (keep per-account prefix for traceability)
    account_counters = {}
    for txn in all_transactions:
        aid = txn["account_id"]
        account_counters[aid] = account_counters.get(aid, 0)
        txn["txn_id"] = make_txn_id(aid, account_counters[aid])
        account_counters[aid] += 1

    # Roll up account summaries — collapse multiple source files for the same account_id
    rolled_up: dict[str, dict] = {}
    for entry in account_summaries:
        aid = entry["account_id"]
        if aid not in rolled_up:
            rolled_up[aid] = {
                "account_id": aid,
                "account_display": entry["account_display"],
                "account_type": entry["account_type"],
                "source_files": [],
                "transaction_count": 0
            }
        rolled_up[aid]["source_files"].append(entry["source_file"])
        rolled_up[aid]["transaction_count"] += entry["transaction_count"]

    # Correct transaction counts after dedup
    actual_counts: dict[str, int] = {}
    for txn in all_transactions:
        actual_counts[txn["account_id"]] = actual_counts.get(txn["account_id"], 0) + 1
    for aid, entry in rolled_up.items():
        entry["transaction_count"] = actual_counts.get(aid, 0)
        entry["statement_count"] = len(entry["source_files"])

    account_summaries = list(rolled_up.values())

    # Date range
    dates = [t["date"] for t in all_transactions if t["date"]]
    date_min = min(dates) if dates else None
    date_max = max(dates) if dates else None

    result = {
        "total_transactions": len(all_transactions),
        "duplicates_removed": dup_count,
        "date_range": {"from": date_min, "to": date_max},
        "accounts": account_summaries,
        "global_warnings": global_warnings,
        "transactions": all_transactions
    }

    os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else ".", exist_ok=True)
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    # Summary to stdout for Claude
    summary = {
        "status": "ok",
        "total_transactions": len(all_transactions),
        "duplicates_removed": dup_count,
        "date_range": {"from": date_min, "to": date_max},
        "accounts": [
            {
                "account_display": a["account_display"],
                "account_type": a["account_type"],
                "statements_loaded": a["statement_count"],
                "transaction_count": a["transaction_count"]
            }
            for a in account_summaries
        ],
        "output_file": output_path,
        "warnings_count": sum(len(w["warnings"]) for w in global_warnings)
    }
    print(json.dumps(summary, indent=2))

    # Print a spot-check table (first 3 transactions per account)
    spot = {}
    for txn in all_transactions:
        aid = txn["account_id"]
        if aid not in spot:
            spot[aid] = []
        if len(spot[aid]) < 3:
            spot[aid].append({
                "date": txn["date"],
                "merchant": txn["merchant_name"],
                "amount": txn["amount"]
            })

    print("\n--- SPOT CHECK (first 3 transactions per account) ---")
    for aid, rows in spot.items():
        display = next((a["account_display"] for a in account_summaries if a["account_id"] == aid), aid)
        print(f"\n{display}:")
        for r in rows:
            print(f"  {r['date']}  {r['merchant']:<30}  ${r['amount']:>10.2f}")

    sys.exit(0)


def main():
    parser = argparse.ArgumentParser(description="Merge raw account JSONs into a normalized transaction list.")
    parser.add_argument("--input-dir", default=".tmp", help="Directory containing raw_*.json files")
    parser.add_argument("--output", default=".tmp/normalized.json", help="Output file path")
    args = parser.parse_args()
    run(args.input_dir, args.output)


if __name__ == "__main__":
    main()
