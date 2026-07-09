"""
detect_duplicates.py — Find the same subscription charged on multiple cards,
or multiple plans for the same service on one card.

Algorithm:
  1. Build a cross-account map of all recurring series.
  2. Normalize merchant names using a hard alias list.
  3. Compare normalized names across different accounts with difflib fuzzy matching.
  4. Also detect same merchant / same account / different amounts (multiple plans).

Usage:
    python tools/detect_duplicates.py \
        --input  ".tmp/analysis_recurring.json" \
        --output ".tmp/analysis_duplicates.json"
"""

import argparse
import json
import os
import sys
from difflib import SequenceMatcher


# ---------------------------------------------------------------------------
# Merchant alias normalization
# Known naming variants that should resolve to the same service.
# ---------------------------------------------------------------------------

MERCHANT_ALIASES: dict[str, str] = {
    # Adobe
    "adobe acrobat": "adobe",
    "adobe creative cloud": "adobe",
    "adobe creative": "adobe",
    "adobe inc": "adobe",
    "adobe systems": "adobe",
    # Microsoft
    "microsoft 365": "microsoft",
    "microsoft office": "microsoft",
    "msft": "microsoft",
    "ms 365": "microsoft",
    "office 365": "microsoft",
    # Google
    "google workspace": "google workspace",
    "google apps": "google workspace",
    "g suite": "google workspace",
    "google cloud": "google cloud",
    # Zoom
    "zoom.us": "zoom",
    "zoom video": "zoom",
    "zoom communications": "zoom",
    # Slack
    "slack technologies": "slack",
    # Dropbox
    "dropbox inc": "dropbox",
    # Amazon
    "amazon web services": "aws",
    "amazon prime": "amazon prime",
    "amzn prime": "amazon prime",
    # QuickBooks
    "quickbooks online": "quickbooks",
    "intuit quickbooks": "quickbooks",
    "intuit": "quickbooks",
    # Hubspot
    "hubspot inc": "hubspot",
    # Salesforce
    "salesforce.com": "salesforce",
    # Mailchimp
    "the rocket science group": "mailchimp",
    # Notion
    "notion labs": "notion",
    # GitHub
    "github inc": "github",
    "github.com": "github",
    # Atlassian
    "atlassian pty": "atlassian",
    "jira atlassian": "atlassian",
}


def normalize_merchant(name: str) -> str:
    """Lowercase, strip common suffixes, apply alias map."""
    s = name.lower().strip()
    # Remove common legal/domain suffixes
    for suffix in [" inc", " llc", " ltd", " corp", " co", ".com", ".us", ".io", ".net"]:
        if s.endswith(suffix):
            s = s[:-len(suffix)].strip()
    # Apply alias map (check full string first, then check if any alias is a substring)
    if s in MERCHANT_ALIASES:
        return MERCHANT_ALIASES[s]
    for alias, canonical in MERCHANT_ALIASES.items():
        if alias in s:
            return canonical
    return s


def fuzzy_match(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run(input_path: str, output_path: str):
    if not os.path.isfile(input_path):
        print(json.dumps({"error": f"Input file not found: {input_path}"}))
        sys.exit(1)

    with open(input_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    recurring_summary = data.get("recurring_summary", {})
    series_list = recurring_summary.get("series", [])
    transactions = data.get("transactions", [])
    txn_map = {t["txn_id"]: t for t in transactions}

    # Normalize all series merchant names
    for s in series_list:
        s["_normalized"] = normalize_merchant(s["merchant"])

    duplicate_groups = []
    dup_counter = 0
    processed_pairs: set[frozenset] = set()

    # -----------------------------------------------------------------------
    # Pass 1: Cross-card duplicates (same normalized merchant, different accounts)
    # -----------------------------------------------------------------------
    for i, s1 in enumerate(series_list):
        for j, s2 in enumerate(series_list):
            if i >= j:
                continue
            if s1["account_id"] == s2["account_id"]:
                continue

            pair_key = frozenset([s1["group_id"], s2["group_id"]])
            if pair_key in processed_pairs:
                continue

            n1 = s1["_normalized"]
            n2 = s2["_normalized"]

            # Match if: identical normalized name, OR one is substring of other (len >= 4),
            # OR fuzzy ratio >= 0.85
            is_match = (
                n1 == n2 or
                (len(n1) >= 4 and n1 in n2) or
                (len(n2) >= 4 and n2 in n1) or
                fuzzy_match(n1, n2) >= 0.85
            )

            if not is_match:
                continue

            processed_pairs.add(pair_key)
            dup_counter += 1
            group_id = f"dup_{n1.replace(' ', '_')}_{dup_counter:03d}"

            monthly_total = abs(s1["amount"]) + abs(s2["amount"])
            # Normalize both to monthly for annual estimate
            def to_monthly(s):
                amt = abs(s["amount"])
                interval = s.get("interval", "monthly")
                if interval == "annual":
                    return amt / 12
                elif interval == "semi_annual":
                    return amt / 6
                elif interval == "quarterly":
                    return amt / 3
                elif interval == "weekly":
                    return amt * 4.33
                return amt  # monthly

            monthly_est = to_monthly(s1) + to_monthly(s2)
            annual_waste = round(monthly_est * 12, 2)

            group = {
                "group_id": group_id,
                "service": s1["merchant"],
                "duplicate_type": "cross_card",
                "card_a": {
                    "account_id": s1["account_id"],
                    "account_display": s1["account_display"],
                    "amount": s1["amount"],
                    "interval": s1["interval"],
                    "recurring_group_id": s1["group_id"]
                },
                "card_b": {
                    "account_id": s2["account_id"],
                    "account_display": s2["account_display"],
                    "amount": s2["amount"],
                    "interval": s2["interval"],
                    "recurring_group_id": s2["group_id"]
                },
                "monthly_total_est": round(monthly_est, 2),
                "annual_waste_est": annual_waste,
                "confirmed": False,
                "txn_ids": s1["txn_ids"] + s2["txn_ids"]
            }
            duplicate_groups.append(group)

            # Tag transactions
            for tid in group["txn_ids"]:
                if tid in txn_map:
                    txn_map[tid]["is_duplicate_subscription"] = True
                    txn_map[tid]["duplicate_group_id"] = group_id
                    txn_map[tid]["duplicate_type"] = "cross_card"

    # -----------------------------------------------------------------------
    # Pass 2: Same account, same merchant, different amounts (multiple plans)
    # -----------------------------------------------------------------------
    same_account_groups: dict[str, list] = {}
    for s in series_list:
        key = f"{s['account_id']}||{s['_normalized']}"
        same_account_groups.setdefault(key, []).append(s)

    for key, group in same_account_groups.items():
        if len(group) < 2:
            continue
        # Check if amounts differ by more than 10%
        amounts = [abs(s["amount"]) for s in group]
        if max(amounts) / min(amounts) <= 1.10:
            continue  # same amount — not a multi-plan situation

        dup_counter += 1
        n = group[0]["_normalized"]
        group_id = f"dup_{n.replace(' ', '_')}_{dup_counter:03d}"

        monthly_est = sum(
            abs(s["amount"]) / (12 if s.get("interval") == "annual" else
                                6 if s.get("interval") == "semi_annual" else
                                3 if s.get("interval") == "quarterly" else
                                1/4.33 if s.get("interval") == "weekly" else 1)
            for s in group
        )

        dup_group = {
            "group_id": group_id,
            "service": group[0]["merchant"],
            "duplicate_type": "multiple_plans_same_account",
            "card_a": {
                "account_id": group[0]["account_id"],
                "account_display": group[0]["account_display"],
                "amount": group[0]["amount"],
                "interval": group[0]["interval"],
                "recurring_group_id": group[0]["group_id"]
            },
            "card_b": {
                "account_id": group[1]["account_id"],
                "account_display": group[1]["account_display"],
                "amount": group[1]["amount"],
                "interval": group[1]["interval"],
                "recurring_group_id": group[1]["group_id"]
            },
            "monthly_total_est": round(monthly_est, 2),
            "annual_waste_est": round(monthly_est * 12, 2),
            "confirmed": False,
            "txn_ids": [tid for s in group for tid in s["txn_ids"]]
        }
        duplicate_groups.append(dup_group)

        for tid in dup_group["txn_ids"]:
            if tid in txn_map:
                txn_map[tid]["is_duplicate_subscription"] = True
                txn_map[tid]["duplicate_group_id"] = group_id
                txn_map[tid]["duplicate_type"] = "multiple_plans_same_account"

    data["duplicate_summary"] = {
        "total_groups": len(duplicate_groups),
        "total_annual_waste_est": round(sum(g["annual_waste_est"] for g in duplicate_groups), 2),
        "groups": duplicate_groups
    }
    data["transactions"] = list(txn_map.values())

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    print(json.dumps({
        "status": "ok",
        "duplicate_groups_found": len(duplicate_groups),
        "total_annual_waste_est": data["duplicate_summary"]["total_annual_waste_est"],
        "groups": [
            {
                "service": g["service"],
                "type": g["duplicate_type"],
                "annual_waste_est": g["annual_waste_est"]
            }
            for g in sorted(duplicate_groups, key=lambda x: -x["annual_waste_est"])
        ],
        "output_file": output_path
    }, indent=2))
    sys.exit(0)


def main():
    parser = argparse.ArgumentParser(description="Detect duplicate subscriptions across cards.")
    parser.add_argument("--input", default=".tmp/analysis_recurring.json")
    parser.add_argument("--output", default=".tmp/analysis_duplicates.json")
    args = parser.parse_args()
    run(args.input, args.output)


if __name__ == "__main__":
    main()
