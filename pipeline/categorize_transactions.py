"""
categorize_transactions.py — Assign spending categories to each transaction
using keyword matching against merchant name and description.

No AI/API calls. Rule-based only: transparent, auditable, zero cost per run.
To extend: add keywords to CATEGORY_RULES below.

Usage:
    python tools/categorize_transactions.py \
        --input  ".tmp/normalized.json" \
        --output ".tmp/categorized.json"
"""

import argparse
import json
import os
import sys

# ---------------------------------------------------------------------------
# Category taxonomy
# ---------------------------------------------------------------------------

CATEGORIES = {
    "software_saas":        "Software & Apps",
    "advertising":          "Advertising & Marketing",
    "travel_airfare":       "Travel — Airfare",
    "travel_hotel":         "Travel — Hotel",
    "travel_ground":        "Travel — Ground Transport",
    "meals_entertainment":  "Dining & Entertainment",
    "groceries":            "Groceries",
    "fuel_gas":             "Gas & Fuel",
    "office_supplies":      "Office & Electronics",
    "utilities":            "Utilities & Telecom",
    "professional_services":"Professional Services",
    "financial_fees":       "Bank & Financial Fees",
    "payments_transfers":   "Card Payments & Transfers",
    "insurance":            "Insurance",
    "payroll":              "Payroll / Income",
    "subscriptions_media":  "Subscriptions — Media",
    "shipping":             "Shipping & Postage",
    "health_wellness":      "Health & Wellness",
    "personal_shopping":    "Shopping",
    "uncategorized":        "Uncategorized",
}

# ---------------------------------------------------------------------------
# Rules: keyword → category_key
# Longer/more specific keywords take priority over shorter ones.
# All keywords are matched case-insensitively as substrings of
# (merchant_name + " " + description_clean).
# ---------------------------------------------------------------------------

CATEGORY_RULES: dict[str, str] = {
    # --- SaaS / Software ---
    "adobe acrobat":            "software_saas",
    "adobe creative":           "software_saas",
    "adobe inc":                "software_saas",
    "adobe":                    "software_saas",
    "amazon web services":      "software_saas",
    "aws":                      "software_saas",
    "atlassian":                "software_saas",
    "autodesk":                 "software_saas",
    "box.com":                  "software_saas",
    "canva":                    "software_saas",
    "calendly":                 "software_saas",
    "cloudflare":               "software_saas",
    "docusign":                 "software_saas",
    "dropbox":                  "software_saas",
    "figma":                    "software_saas",
    "freshbooks":               "software_saas",
    "github":                   "software_saas",
    "gitlab":                   "software_saas",
    "go daddy":                 "software_saas",
    "godaddy":                  "software_saas",
    "google workspace":         "software_saas",
    "google cloud":             "software_saas",
    "grammarly":                "software_saas",
    "hootsuite":                "software_saas",
    "hubspot":                  "software_saas",
    "intercom":                 "software_saas",
    "jira":                     "software_saas",
    "lastpass":                 "software_saas",
    "loom":                     "software_saas",
    "mailchimp":                "software_saas",
    "microsoft 365":            "software_saas",
    "microsoft azure":          "software_saas",
    "msft":                     "software_saas",
    "notion":                   "software_saas",
    "openai":                   "software_saas",
    "anthropic":                "software_saas",
    "claude.ai":                "software_saas",
    "quickbooks":               "software_saas",
    "salesforce":               "software_saas",
    "semrush":                  "software_saas",
    "sendgrid":                 "software_saas",
    "servicenow":               "software_saas",
    "shopify":                  "software_saas",
    "slack":                    "software_saas",
    "squarespace":              "software_saas",
    "stripe":                   "software_saas",
    "typeform":                 "software_saas",
    "twilio":                   "software_saas",
    "webflow":                  "software_saas",
    "wix":                      "software_saas",
    "wordpress":                "software_saas",
    "xero":                     "software_saas",
    "zendesk":                  "software_saas",
    "zoom video":               "software_saas",
    "zoom.us":                  "software_saas",
    "zoom":                     "software_saas",
    "1password":                "software_saas",

    # --- Advertising & Marketing ---
    "google ads":               "advertising",
    "meta ads":                 "advertising",
    "facebook ads":             "advertising",
    "facebook":                 "advertising",
    "instagram":                "advertising",
    "linkedin ads":             "advertising",
    "linkedin":                 "advertising",
    "twitter ads":              "advertising",
    "x.com ads":                "advertising",
    "tiktok ads":               "advertising",
    "yelp":                     "advertising",
    "angi":                     "advertising",
    "thumbtack":                "advertising",
    "constant contact":         "advertising",
    "klaviyo":                  "advertising",
    "google analytics":         "advertising",
    "seo":                      "advertising",

    # --- Travel — Airfare ---
    "american airlines":        "travel_airfare",
    "delta air":                "travel_airfare",
    "united airlines":          "travel_airfare",
    "southwest airlines":       "travel_airfare",
    "jetblue":                  "travel_airfare",
    "spirit airlines":          "travel_airfare",
    "frontier airlines":        "travel_airfare",
    "alaska airlines":          "travel_airfare",
    "allegiant":                "travel_airfare",
    "expedia flights":          "travel_airfare",
    "google flights":           "travel_airfare",
    "kayak":                    "travel_airfare",
    "priceline":                "travel_airfare",

    # --- Travel — Hotel ---
    "marriott":                 "travel_hotel",
    "hilton":                   "travel_hotel",
    "hyatt":                    "travel_hotel",
    "ihg":                      "travel_hotel",
    "wyndham":                  "travel_hotel",
    "best western":             "travel_hotel",
    "hampton inn":              "travel_hotel",
    "holiday inn":              "travel_hotel",
    "radisson":                 "travel_hotel",
    "sheraton":                 "travel_hotel",
    "westin":                   "travel_hotel",
    "four seasons":             "travel_hotel",
    "ritz carlton":             "travel_hotel",
    "airbnb":                   "travel_hotel",
    "vrbo":                     "travel_hotel",
    "hotels.com":               "travel_hotel",
    "booking.com":              "travel_hotel",

    # --- Travel — Ground Transport ---
    "uber":                     "travel_ground",
    "lyft":                     "travel_ground",
    "hertz":                    "travel_ground",
    "enterprise rent":          "travel_ground",
    "national car":             "travel_ground",
    "avis":                     "travel_ground",
    "budget car":               "travel_ground",
    "turo":                     "travel_ground",
    "mta":                      "travel_ground",
    "amtrak":                   "travel_ground",
    "parking":                  "travel_ground",
    "garage":                   "travel_ground",
    "ez pass":                  "travel_ground",
    "sunpass":                  "travel_ground",
    "toll":                     "travel_ground",
    "taxi":                     "travel_ground",

    # --- Groceries ---
    "whole foods":              "groceries",
    "trader joe":               "groceries",
    "kroger":                   "groceries",
    "safeway":                  "groceries",
    "publix":                   "groceries",
    "albertsons":               "groceries",
    "wegmans":                  "groceries",
    "aldi":                     "groceries",
    "lidl":                     "groceries",
    "sprouts":                  "groceries",
    "food lion":                "groceries",
    "giant food":               "groceries",
    "harris teeter":            "groceries",
    "h-e-b":                    "groceries",
    "winco":                    "groceries",
    "meijer":                   "groceries",
    "stop & shop":              "groceries",
    "instacart":                "groceries",
    "grocery":                  "groceries",
    "supermarket":              "groceries",

    # --- Gas & Fuel ---
    "shell oil":                "fuel_gas",
    "exxon":                    "fuel_gas",
    "chevron":                  "fuel_gas",
    "mobil":                    "fuel_gas",
    "sunoco":                   "fuel_gas",
    "circle k":                 "fuel_gas",
    "speedway":                 "fuel_gas",
    "marathon petro":           "fuel_gas",
    "valero":                   "fuel_gas",
    "racetrac":                 "fuel_gas",
    "quiktrip":                 "fuel_gas",
    "wawa":                     "fuel_gas",
    "sheetz":                   "fuel_gas",
    "pilot travel":             "fuel_gas",
    "gas station":              "fuel_gas",
    "fuel":                     "fuel_gas",

    # --- Card Payments & Transfers (not spending) ---
    "payment - thank you":      "payments_transfers",
    "payments - thank you":     "payments_transfers",
    "payment thank you":        "payments_transfers",
    "autopay":                  "payments_transfers",
    "online payment":           "payments_transfers",
    "mobile payment":           "payments_transfers",
    "mobile pymt":              "payments_transfers",
    "elecphonepmt":             "payments_transfers",
    "e-payment":                "payments_transfers",
    "electronic payment":       "payments_transfers",
    "ach payment":              "payments_transfers",
    "payment received":         "payments_transfers",
    "balance transfer":         "payments_transfers",
    "venmo":                    "payments_transfers",
    "zelle":                    "payments_transfers",
    "cash app":                 "payments_transfers",

    # --- Meals & Entertainment ---
    "doordash":                 "meals_entertainment",
    "grubhub":                  "meals_entertainment",
    "uber eats":                "meals_entertainment",
    "seamless":                 "meals_entertainment",
    "postmates":                "meals_entertainment",
    "instacart restaurant":     "meals_entertainment",
    "opentable":                "meals_entertainment",
    "restaurant":               "meals_entertainment",
    "cafe":                     "meals_entertainment",
    "coffee":                   "meals_entertainment",
    "starbucks":                "meals_entertainment",
    "dunkin":                   "meals_entertainment",
    "mcdonald":                 "meals_entertainment",
    "chick-fil-a":              "meals_entertainment",
    "chipotle":                 "meals_entertainment",
    "panera":                   "meals_entertainment",
    "subway":                   "meals_entertainment",
    "pizza":                    "meals_entertainment",
    "sushi":                    "meals_entertainment",
    "bar & grill":              "meals_entertainment",
    "grill":                    "meals_entertainment",
    "bistro":                   "meals_entertainment",
    "steakhouse":               "meals_entertainment",
    "vending":                  "meals_entertainment",
    "ctlp":                     "meals_entertainment",
    "bakery":                   "meals_entertainment",
    "deli":                     "meals_entertainment",
    "taco":                     "meals_entertainment",
    "burger":                   "meals_entertainment",
    "wendy's":                  "meals_entertainment",
    "taco bell":                "meals_entertainment",
    "kfc":                      "meals_entertainment",
    "popeyes":                  "meals_entertainment",
    "domino's":                 "meals_entertainment",
    "papa john":                "meals_entertainment",
    "ihop":                     "meals_entertainment",
    "denny's":                  "meals_entertainment",
    "cinema":                   "meals_entertainment",
    "amc theat":                "meals_entertainment",
    "regal":                    "meals_entertainment",
    "ticketmaster":             "meals_entertainment",
    "eventbrite":               "meals_entertainment",
    "live nation":              "meals_entertainment",
    "stubhub":                  "meals_entertainment",

    # --- Office Supplies ---
    "staples":                  "office_supplies",
    "office depot":             "office_supplies",
    "officemax":                "office_supplies",
    "best buy":                 "office_supplies",
    "b&h photo":                "office_supplies",
    "bhphotovideo":             "office_supplies",
    "apple store":              "office_supplies",
    "dell":                     "office_supplies",
    "hp inc":                   "office_supplies",
    "lenovo":                   "office_supplies",
    "newegg":                   "office_supplies",
    "brother":                  "office_supplies",

    # --- Utilities ---
    "at&t":                     "utilities",
    "verizon":                  "utilities",
    "t-mobile":                 "utilities",
    "sprint":                   "utilities",
    "comcast":                  "utilities",
    "xfinity":                  "utilities",
    "spectrum":                 "utilities",
    "cox communication":        "utilities",
    "optimum":                  "utilities",
    "frontier comm":            "utilities",
    "electric":                 "utilities",
    "con edison":               "utilities",
    "pge":                      "utilities",
    "pg&e":                     "utilities",
    "duke energy":              "utilities",
    "national grid":            "utilities",
    "water":                    "utilities",
    "natural gas":              "utilities",
    "ring":                     "utilities",

    # --- Professional Services ---
    "upwork":                   "professional_services",
    "fiverr":                   "professional_services",
    "toptal":                   "professional_services",
    "99designs":                "professional_services",
    "legal":                    "professional_services",
    "attorney":                 "professional_services",
    "law firm":                 "professional_services",
    "cpa":                      "professional_services",
    "accountant":               "professional_services",
    "bookkeeper":               "professional_services",
    "consulting":               "professional_services",
    "consultant":               "professional_services",
    "notary":                   "professional_services",

    # --- Bank & Financial Fees ---
    "annual fee":               "financial_fees",
    "late fee":                 "financial_fees",
    "wire transfer":            "financial_fees",
    "wire fee":                 "financial_fees",
    "interest charge":          "financial_fees",
    "foreign transaction":      "financial_fees",
    "overdraft":                "financial_fees",
    "bank fee":                 "financial_fees",
    "service charge":           "financial_fees",
    "finance charge":           "financial_fees",
    "returned payment":         "financial_fees",

    # --- Insurance ---
    "state farm":               "insurance",
    "allstate":                 "insurance",
    "geico":                    "insurance",
    "progressive":              "insurance",
    "travelers":                "insurance",
    "hiscox":                   "insurance",
    "hartford":                 "insurance",
    "nationwide":               "insurance",
    "liberty mutual":           "insurance",
    "aflac":                    "insurance",
    "blue cross":               "insurance",
    "aetna":                    "insurance",
    "cigna":                    "insurance",
    "united health":            "insurance",
    "humana":                   "insurance",
    "insurance":                "insurance",

    # --- Payroll & HR ---
    "adp":                      "payroll",
    "gusto":                    "payroll",
    "paychex":                  "payroll",
    "rippling":                 "payroll",
    "bamboohr":                 "payroll",
    "justworks":                "payroll",
    "paycor":                   "payroll",
    "workday":                  "payroll",
    "indeed":                   "payroll",
    "ziprecruiter":             "payroll",
    "linkedin recruiter":       "payroll",

    # --- Subscriptions — Media (personal signals) ---
    "netflix":                  "subscriptions_media",
    "hulu":                     "subscriptions_media",
    "disney+":                  "subscriptions_media",
    "disneyplus":               "subscriptions_media",
    "hbo max":                  "subscriptions_media",
    "max.com":                  "subscriptions_media",
    "apple tv":                 "subscriptions_media",
    "amazon prime":             "subscriptions_media",
    "spotify":                  "subscriptions_media",
    "apple music":              "subscriptions_media",
    "youtube premium":          "subscriptions_media",
    "youtube":                  "subscriptions_media",
    "tidal":                    "subscriptions_media",
    "peacock":                  "subscriptions_media",
    "paramount+":               "subscriptions_media",
    "nyt":                      "subscriptions_media",
    "new york times":           "subscriptions_media",
    "wsj":                      "subscriptions_media",
    "wall street journal":      "subscriptions_media",
    "washington post":          "subscriptions_media",
    "audible":                  "subscriptions_media",
    "kindle":                   "subscriptions_media",

    # --- Shipping & Postage ---
    "fedex":                    "shipping",
    "ups":                      "shipping",
    "usps":                     "shipping",
    "dhl":                      "shipping",
    "stamps.com":               "shipping",
    "shipstation":              "shipping",
    "pirateship":               "shipping",
    "easypost":                 "shipping",

    # --- Health & Wellness ---
    "cvs":                      "health_wellness",
    "walgreens":                "health_wellness",
    "rite aid":                 "health_wellness",
    "pharmacy":                 "health_wellness",
    "dental":                   "health_wellness",
    "medical":                  "health_wellness",
    "doctor":                   "health_wellness",
    "optometry":                "health_wellness",
    "vision":                   "health_wellness",
    "gym":                      "health_wellness",
    "planet fitness":           "health_wellness",
    "equinox":                  "health_wellness",
    "peloton":                  "health_wellness",
    "massage":                  "health_wellness",
    "chiropract":               "health_wellness",
    "urgent care":              "health_wellness",

    # --- Personal Shopping (flag) ---
    "target":                   "personal_shopping",
    "walmart":                  "personal_shopping",
    "costco":                   "personal_shopping",
    "sam's club":               "personal_shopping",
    "nordstrom":                "personal_shopping",
    "macy's":                   "personal_shopping",
    "macys":                    "personal_shopping",
    "gap":                      "personal_shopping",
    "h&m":                      "personal_shopping",
    "zara":                     "personal_shopping",
    "tj maxx":                  "personal_shopping",
    "marshalls":                "personal_shopping",
    "ross stores":              "personal_shopping",
    "sephora":                  "personal_shopping",
    "ulta":                     "personal_shopping",
    "bath & body":              "personal_shopping",
    "victoria's secret":        "personal_shopping",
    "lululemon":                "personal_shopping",
    "nike":                     "personal_shopping",
    "foot locker":              "personal_shopping",
    "gamestop":                 "personal_shopping",
    "ebay":                     "personal_shopping",
    "etsy":                     "personal_shopping",
}

# Broad merchants where a single consumer-sensible default beats flagging
# every charge for review (Apple = apps/iCloud, Amazon = shopping, ...)
CONSUMER_DEFAULTS = {
    "amazon":    "personal_shopping",
    "amzn":      "personal_shopping",
    "apple.com": "software_saas",
    "apple":     "software_saas",
    "microsoft": "software_saas",
    "google":    "software_saas",
}


def find_category(merchant_name: str, description_clean: str) -> tuple[str | None, bool, str | None]:
    """
    Returns (category_key, needs_review, review_reason).
    Longer keyword wins over shorter (priority rule).
    """
    haystack = f"{merchant_name} {description_clean}".lower()

    # Specific rules (e.g. "amazon web services", "apple store") win over the
    # broad consumer defaults, so only apply a default when no longer keyword
    # in CATEGORY_RULES also matches.
    for def_key, def_cat in CONSUMER_DEFAULTS.items():
        if def_key in haystack:
            longer_rule = any(
                kw in haystack and len(kw) > len(def_key)
                for kw in CATEGORY_RULES
            )
            if not longer_rule:
                return def_cat, False, None
            break

    # Sort rules by keyword length descending (longer = more specific = higher priority)
    matches = []
    for keyword, category in sorted(CATEGORY_RULES.items(), key=lambda x: len(x[0]), reverse=True):
        if keyword in haystack:
            matches.append((keyword, category))

    if not matches:
        return "uncategorized", True, f"No category match for merchant: {merchant_name}"

    # First (longest) match wins
    best_keyword, best_category = matches[0]

    # If multiple distinct categories matched, flag for review
    matched_categories = list(dict.fromkeys(cat for _, cat in matches))
    if len(matched_categories) > 1:
        cats_str = ", ".join(CATEGORIES.get(c, c) for c in matched_categories[:3])
        return best_category, True, f"Multiple category matches for '{merchant_name}': {cats_str}"

    return best_category, False, None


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
    category_counts: dict[str, int] = {}
    needs_review_count = 0

    for txn in transactions:
        # Skip if already marked needs_review for amount/date issues
        if txn.get("needs_review") and not txn.get("category"):
            txn["category"] = "uncategorized"
            category_counts["uncategorized"] = category_counts.get("uncategorized", 0) + 1
            needs_review_count += 1
            continue

        category, needs_review, review_reason = find_category(
            txn.get("merchant_name", ""),
            txn.get("description_clean", "")
        )

        txn["category"] = category
        category_counts[category] = category_counts.get(category, 0) + 1

        if needs_review:
            txn["needs_review"] = True
            # Append to existing review_reason if present
            existing = txn.get("review_reason") or ""
            txn["review_reason"] = (existing + "; " + review_reason).lstrip("; ") if existing else review_reason
            needs_review_count += 1

    data["categorization_summary"] = {
        "total": len(transactions),
        "needs_review": needs_review_count,
        "by_category": {
            CATEGORIES.get(k, k): v
            for k, v in sorted(category_counts.items(), key=lambda x: -x[1])
        }
    }

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    # Summary to stdout
    summary = {
        "status": "ok",
        "total_transactions": len(transactions),
        "needs_review": needs_review_count,
        "categorized": len(transactions) - needs_review_count,
        "by_category": data["categorization_summary"]["by_category"],
        "output_file": output_path
    }
    print(json.dumps(summary, indent=2))
    sys.exit(0)


def main():
    parser = argparse.ArgumentParser(description="Categorize transactions using keyword rules.")
    parser.add_argument("--input", default=".tmp/normalized.json")
    parser.add_argument("--output", default=".tmp/categorized.json")
    args = parser.parse_args()
    run(args.input, args.output)


if __name__ == "__main__":
    main()
