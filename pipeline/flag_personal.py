"""
flag_personal.py — Flag discretionary / lifestyle spending.

Highlights transactions in categories where people most often find savings:
streaming, fitness, retail, gaming, beauty, cash withdrawals, etc.
Signals are rule-based; no AI calls. Flags are advisory — final disposition
is recorded by the user in the Excel report ("Keep / Reduce / Cancel").

Usage:
    python pipeline/flag_personal.py \
        --input  ".tmp/analysis_duplicates.json" \
        --output ".tmp/analysis_flagged.json"
"""

import argparse
import json
import os
import re
import sys


# ---------------------------------------------------------------------------
# Discretionary signal rules
# Each rule: (keywords_list, flag_reason)
# Match is case-insensitive substring on merchant_name + description_clean.
# First matching rule wins.
# ---------------------------------------------------------------------------

DISCRETIONARY_RULES: list[tuple[list[str], str]] = [
    # ATM / cash
    (["atm", "cash advance", "casino", "lottery", "coinstar"],
     "Cash withdrawal / gambling"),

    # Retail / apparel
    (["nordstrom", "macy's", "macys", "bloomingdale", "neiman marcus",
      "saks fifth", "tj maxx", "marshalls", "ross stores", "burlington",
      "gap", "old navy", "banana republic", "h&m", "zara", "forever 21",
      "uniqlo", "j.crew", "express", "american eagle", "hollister",
      "abercrombie", "victoria's secret", "calvin klein", "ralph lauren"],
     "Retail / apparel"),

    # Beauty / personal care
    (["sephora", "ulta", "bath & body", "lush", "the body shop",
      "sally beauty", "great clips", "supercuts", "sport clips",
      "hair salon", "nail salon", "spa", "barbershop"],
     "Beauty / personal care"),

    # Fitness subscriptions
    (["planet fitness", "equinox", "la fitness", "anytime fitness",
      "gold's gym", "orange theory", "f45", "soul cycle", "barry's",
      "crossfit", "peloton subscription", "beachbody"],
     "Fitness membership / subscription"),

    # Streaming / media subscriptions
    (["netflix", "hulu", "disney+", "disneyplus", "hbo max", "max.com",
      "peacock", "paramount+", "apple tv+", "tidal", "spotify",
      "audible", "kindle unlimited"],
     "Streaming / media subscription"),

    # Pet spending
    (["petco", "petsmart", "chewy", "pet supplies"],
     "Pet supplies"),

    # Alcohol
    (["liquor store", "spirits", "wine shop", "total wine",
      "binny's", "abc fine wine", "state liquor"],
     "Liquor / alcohol store"),

    # Gaming / hobby
    (["toys r us", "game stop", "gamestop", "xbox", "playstation store",
      "nintendo", "steam games", "hobby lobby", "michael's craft",
      "joann fabric"],
     "Gaming / hobby"),
]

# Categories that are treated as discretionary by default
DISCRETIONARY_CATEGORIES = {"personal_shopping", "subscriptions_media"}


def is_discretionary_signal(merchant: str, description: str, category: str) -> tuple[bool, str | None]:
    """
    Returns (should_flag, reason) based on merchant/description/category signals.
    """
    haystack = f"{merchant} {description}".lower()

    # Category-level signal
    if category in DISCRETIONARY_CATEGORIES:
        label = {
            "personal_shopping": "Shopping category",
            "subscriptions_media": "Streaming / media subscription",
        }.get(category)
        return True, label

    # Rule-based keyword match
    for keywords, reason in DISCRETIONARY_RULES:
        for kw in keywords:
            if kw in haystack:
                return True, reason

    return False, None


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
    flag_count = 0
    flag_by_reason: dict[str, int] = {}
    flagged_merchants: dict[str, int] = {}

    for txn in transactions:
        merchant = txn.get("merchant_name", "")
        description = txn.get("description_clean", "")
        category = txn.get("category", "")

        flagged, reason = is_discretionary_signal(merchant, description, category)

        if flagged:
            txn["personal_flag"] = True
            txn["personal_flag_reason"] = reason
            flag_count += 1
            flag_by_reason[reason] = flag_by_reason.get(reason, 0) + 1
            flagged_merchants[merchant] = flagged_merchants.get(merchant, 0) + 1

    # Top merchants by flag count
    top_merchants = sorted(flagged_merchants.items(), key=lambda x: -x[1])[:10]

    data["personal_flag_summary"] = {
        "total_flagged": flag_count,
        "by_reason": dict(sorted(flag_by_reason.items(), key=lambda x: -x[1])),
        "top_merchants": [{"merchant": m, "count": c} for m, c in top_merchants]
    }
    data["transactions"] = transactions

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    print(json.dumps({
        "status": "ok",
        "personal_flags": flag_count,
        "top_flagged_merchants": [m for m, _ in top_merchants[:5]],
        "by_reason": data["personal_flag_summary"]["by_reason"],
        "output_file": output_path
    }, indent=2))
    sys.exit(0)


def main():
    parser = argparse.ArgumentParser(description="Flag discretionary / lifestyle spending.")
    parser.add_argument("--input", default=".tmp/analysis_duplicates.json")
    parser.add_argument("--output", default=".tmp/analysis_flagged.json")
    args = parser.parse_args()
    run(args.input, args.output)


if __name__ == "__main__":
    main()
