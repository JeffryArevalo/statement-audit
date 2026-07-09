"""
build_report.py — Generate the Spending Audit Excel report (.xlsx).

7 tabs:
  1. Summary       — high-level KPIs, spend by category, top merchants
  2. All Transactions
  3. Subscriptions & Recurring
  4. Duplicate Subscriptions
  5. Discretionary Spending
  6. Needs Review
  7. Raw Data

Formatting: white background throughout, blue accents.

Usage:
    python pipeline/build_report.py \
        --input    ".tmp/analysis_final.json" \
        --output   "output/Spending_Audit_2024-12-31.xlsx" \
        --title    "Personal Spending Audit" \
        --period   "Jan–Mar 2026" \
        [--merchant-category "Amazon=office_supplies"] \
        [--merchant-personal "Netflix=true"] \
        [--duplicate-confirmed "dup_zoom_001=true"]
"""

import argparse
import json
import os
import sys
from datetime import date, datetime
from collections import defaultdict

try:
    from openpyxl import Workbook
    from openpyxl.styles import (
        Font, PatternFill, Alignment, Border, Side, numbers
    )
    from openpyxl.utils import get_column_letter
    from openpyxl.styles.numbers import FORMAT_NUMBER_COMMA_SEPARATED1 as FORMAT_NUMBER_COMMA_SEP1
except ImportError:
    print(json.dumps({"error": "openpyxl not installed. Run: pip install openpyxl"}))
    sys.exit(1)


# ---------------------------------------------------------------------------
# Report colors
# ---------------------------------------------------------------------------

ACCENT_BLUE = "2563EB"
ACCENT_BLUE_LIGHT = "EFF6FF"   # ~10% tint for duplicate rows
FLAG_YELLOW = "FFF9E6"         # personal flag rows
FLAG_ORANGE = "FFF3E6"         # needs review rows
WHITE = "FFFFFF"
BLACK = "000000"
RED = "C00000"
GREY_BORDER = "D0D0D0"

CATEGORY_DISPLAY = {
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
# Style helpers
# ---------------------------------------------------------------------------

def font(bold=False, size=11, color=BLACK, italic=False):
    return Font(name="Calibri", bold=bold, size=size, color=color, italic=italic)


def fill(hex_color):
    return PatternFill("solid", fgColor=hex_color)


def border_bottom(color=ACCENT_BLUE):
    side = Side(style="medium", color=color)
    return Border(bottom=side)


def thin_border():
    s = Side(style="thin", color=GREY_BORDER)
    return Border(left=s, right=s, top=s, bottom=s)


def header_style(ws, row, col, value, width=None):
    """Apply column header style: bold accent blue text, blue bottom border, white bg."""
    cell = ws.cell(row=row, column=col, value=value)
    cell.font = font(bold=True, color=ACCENT_BLUE)
    cell.fill = fill(WHITE)
    cell.border = border_bottom(ACCENT_BLUE)
    cell.alignment = Alignment(horizontal="left", vertical="center")
    if width and ws.column_dimensions[get_column_letter(col)].width < width:
        ws.column_dimensions[get_column_letter(col)].width = width
    return cell


def money_fmt(ws, cell, amount, red_negative=True):
    """Format a cell as currency, optionally red if negative."""
    if amount is None:
        return
    cell.number_format = '#,##0.00'
    if red_negative and amount < 0:
        cell.font = Font(name="Calibri", size=11, color=RED)
    elif not red_negative:
        cell.font = font()


def set_col_width(ws, col, width):
    ws.column_dimensions[get_column_letter(col)].width = width


def freeze(ws, row=2, col=1):
    ws.freeze_panes = ws.cell(row=row, column=col)


def autofilter(ws, row, max_col):
    ws.auto_filter.ref = f"A{row}:{get_column_letter(max_col)}{row}"


# ---------------------------------------------------------------------------
# Apply merchant / personal overrides from user Phase 4 answers
# ---------------------------------------------------------------------------

def apply_overrides(transactions, merchant_categories, merchant_personals, dup_confirmations):
    """Mutate transactions in place based on user overrides."""
    for txn in transactions:
        m = txn.get("merchant_name", "").lower()
        # Category override
        for raw_m, cat in merchant_categories.items():
            if raw_m.lower() in m or m in raw_m.lower():
                txn["category"] = cat
                if txn.get("needs_review") and "category" in (txn.get("review_reason") or "").lower():
                    txn["needs_review"] = False
                    txn["review_reason"] = None
                break
        # Personal override
        for raw_m, flag in merchant_personals.items():
            if raw_m.lower() in m or m in raw_m.lower():
                txn["personal_flag"] = flag
                if flag:
                    txn["personal_flag_reason"] = "Confirmed personal by user"
                break

    return transactions


# ---------------------------------------------------------------------------
# TAB 1: Summary
# ---------------------------------------------------------------------------

def build_summary(wb, data, summary, title, period):
    ws = wb.active
    ws.title = "Summary"
    ws.sheet_view.showGridLines = False

    run_date = datetime.now().strftime("%B %d, %Y")

    # Reserve rows 1-3 for header area
    ws.row_dimensions[1].height = 24
    ws.row_dimensions[2].height = 18
    ws.row_dimensions[3].height = 18

    c = ws.cell(row=1, column=1, value=title)
    c.font = Font(name="Calibri", bold=True, size=14, color=ACCENT_BLUE)

    c2 = ws.cell(row=2, column=1, value=f"Period: {period}" if period else "")
    c2.font = font(size=11, italic=True)

    c3 = ws.cell(row=3, column=1, value=f"Report generated: {run_date}")
    c3.font = font(size=10, color="808080")

    current_row = 5

    # --- Accounts Audited ---
    ws.cell(row=current_row, column=1, value="ACCOUNTS AUDITED").font = font(bold=True, size=12, color=ACCENT_BLUE)
    current_row += 1

    acct_headers = ["Account", "Type", "Transactions", "Total Charges", "Total Credits", "Net"]
    for ci, h in enumerate(acct_headers, 1):
        header_style(ws, current_row, ci, h)
    current_row += 1

    for acct in summary.get("accounts", []):
        ws.cell(row=current_row, column=1, value=acct.get("account_display", "")).font = font()
        ws.cell(row=current_row, column=2, value=acct.get("account_type", "").title()).font = font()
        ws.cell(row=current_row, column=3, value=acct.get("transaction_count", 0)).font = font()
        charge_cell = ws.cell(row=current_row, column=4, value=acct.get("total_charges", 0))
        money_fmt(ws, charge_cell, acct.get("total_charges", 0))
        credit_cell = ws.cell(row=current_row, column=5, value=acct.get("total_credits", 0))
        money_fmt(ws, credit_cell, acct.get("total_credits", 0), red_negative=False)
        net = (acct.get("total_charges", 0) or 0) + (acct.get("total_credits", 0) or 0)
        net_cell = ws.cell(row=current_row, column=6, value=round(net, 2))
        money_fmt(ws, net_cell, net)
        current_row += 1

    # Totals row
    total_charge = sum(a.get("total_charges", 0) or 0 for a in summary.get("accounts", []))
    total_credit = sum(a.get("total_credits", 0) or 0 for a in summary.get("accounts", []))
    ws.cell(row=current_row, column=1, value="TOTAL").font = font(bold=True)
    tc = ws.cell(row=current_row, column=4, value=round(total_charge, 2))
    money_fmt(ws, tc, total_charge)
    tc.font = Font(name="Calibri", bold=True, size=11, color=RED)
    cr = ws.cell(row=current_row, column=5, value=round(total_credit, 2))
    money_fmt(ws, cr, total_credit, red_negative=False)
    cr.font = Font(name="Calibri", bold=True, size=11)
    current_row += 2

    # --- Spend by Category ---
    ws.cell(row=current_row, column=1, value="SPEND BY CATEGORY").font = font(bold=True, size=12, color=ACCENT_BLUE)
    current_row += 1

    cat_headers = ["Category", "Transactions", "Total Amount", "% of Total Spend"]
    for ci, h in enumerate(cat_headers, 1):
        header_style(ws, current_row, ci, h)
    current_row += 1

    total_abs = abs(summary.get("total_spend", 0)) or 1
    by_cat = summary.get("by_category", {})
    sorted_cats = sorted(by_cat.items(), key=lambda x: x[1]["total"])

    for cat_key, cat_data in sorted_cats:
        display = CATEGORY_DISPLAY.get(cat_key, cat_key.replace("_", " ").title())
        ws.cell(row=current_row, column=1, value=display).font = font()
        ws.cell(row=current_row, column=2, value=cat_data["count"]).font = font()
        amt_cell = ws.cell(row=current_row, column=3, value=cat_data["total"])
        money_fmt(ws, amt_cell, cat_data["total"])
        pct = round(abs(cat_data["total"]) / total_abs * 100, 1) if cat_data["total"] < 0 else 0
        ws.cell(row=current_row, column=4, value=f"{pct}%").font = font()
        current_row += 1
    current_row += 1

    # --- Flags & Alerts ---
    ws.cell(row=current_row, column=1, value="FLAGS & ALERTS").font = font(bold=True, size=12, color=ACCENT_BLUE)
    current_row += 1

    dup_groups = summary.get("duplicate_groups", [])
    if dup_groups:
        ws.cell(row=current_row, column=1, value="Potential Duplicate Subscriptions").font = font(bold=True)
        current_row += 1
        for g in dup_groups:
            accts = " / ".join(g.get("accounts", []))
            ws.cell(row=current_row, column=1, value=f"  {g['merchant']}").font = font()
            ws.cell(row=current_row, column=2, value=accts).font = font(italic=True)
            waste_cell = ws.cell(row=current_row, column=3, value=g.get("annual_waste_est", 0))
            money_fmt(ws, waste_cell, -abs(g.get("annual_waste_est", 0)))
            ws.cell(row=current_row, column=4, value="est. annual waste").font = font(color="808080", italic=True)
            current_row += 1
        current_row += 1

    pf = summary.get("personal_flags", {})
    if pf.get("count", 0) > 0:
        ws.cell(row=current_row, column=1, value=f"Discretionary Spending Flags: {pf['count']} transactions").font = font(bold=True)
        top = ", ".join(pf.get("top_merchants", [])[:5])
        ws.cell(row=current_row, column=2, value=f"Top merchants: {top}").font = font(italic=True)
        current_row += 1

    nr = summary.get("needs_review", {})
    if nr.get("count", 0) > 0:
        ws.cell(row=current_row, column=1, value=f"Needs Review: {nr['count']} transactions — see 'Needs Review' tab").font = font(bold=True, color=ACCENT_BLUE)
        current_row += 2

    # --- Top 10 Merchants ---
    ws.cell(row=current_row, column=1, value="TOP 10 MERCHANTS BY SPEND").font = font(bold=True, size=12, color=ACCENT_BLUE)
    current_row += 1

    merch_headers = ["Merchant", "Total Spend", "Transactions"]
    for ci, h in enumerate(merch_headers, 1):
        header_style(ws, current_row, ci, h)
    current_row += 1

    for m in summary.get("top_merchants", []):
        ws.cell(row=current_row, column=1, value=m["merchant"]).font = font()
        amt_cell = ws.cell(row=current_row, column=2, value=-abs(m["total"]))
        money_fmt(ws, amt_cell, -abs(m["total"]))
        ws.cell(row=current_row, column=3, value=m["count"]).font = font()
        current_row += 1

    # Column widths
    set_col_width(ws, 1, 35)
    set_col_width(ws, 2, 30)
    set_col_width(ws, 3, 18)
    set_col_width(ws, 4, 22)
    set_col_width(ws, 5, 18)
    set_col_width(ws, 6, 18)


# ---------------------------------------------------------------------------
# TAB 2: All Transactions
# ---------------------------------------------------------------------------

def build_all_transactions(wb, transactions):
    ws = wb.create_sheet("All Transactions")
    ws.sheet_view.showGridLines = False

    headers = [
        ("Date", 12), ("Account", 22), ("Description (Raw)", 38),
        ("Merchant", 25), ("Category", 24), ("Amount", 14),
        ("Recurring?", 13), ("Discretionary", 14), ("Needs Review", 13), ("Notes", 28)
    ]

    for ci, (h, w) in enumerate(headers, 1):
        header_style(ws, 1, ci, h, width=w)

    freeze(ws, row=2)
    autofilter(ws, 1, len(headers))

    for ri, txn in enumerate(sorted(transactions, key=lambda t: t.get("date") or ""), 2):
        row_fill = None
        if txn.get("personal_flag"):
            row_fill = fill(FLAG_YELLOW)
        elif txn.get("needs_review") and not txn.get("personal_flag"):
            row_fill = fill(FLAG_ORANGE)
        if txn.get("is_duplicate_subscription"):
            row_fill = fill(ACCENT_BLUE_LIGHT)

        def cell(col, value):
            c = ws.cell(row=ri, column=col, value=value)
            c.font = font(size=11)
            if row_fill:
                c.fill = row_fill
            return c

        cell(1, txn.get("date"))
        cell(2, txn.get("account_display"))
        cell(3, txn.get("description_raw", ""))
        cell(4, txn.get("merchant_name", ""))
        cell(5, CATEGORY_DISPLAY.get(txn.get("category", ""), txn.get("category", "")))

        amt = txn.get("amount")
        amt_cell = cell(6, amt)
        if amt is not None:
            amt_cell.number_format = '#,##0.00'
            if amt < 0:
                amt_cell.font = Font(name="Calibri", size=11, color=RED)
                if row_fill:
                    amt_cell.fill = row_fill

        cell(7, "Yes" if txn.get("is_recurring") else "")
        cell(8, txn.get("personal_flag_reason", "") if txn.get("personal_flag") else "")
        cell(9, "Yes" if txn.get("needs_review") else "")
        cell(10, txn.get("notes", ""))


# ---------------------------------------------------------------------------
# TAB 3: Subscriptions & Recurring
# ---------------------------------------------------------------------------

def build_recurring(wb, data):
    ws = wb.create_sheet("Subscriptions & Recurring")
    ws.sheet_view.showGridLines = False

    series = data.get("recurring_summary", {}).get("series", [])

    headers = [
        ("Merchant", 28), ("Category", 24), ("Interval", 14),
        ("Amount", 14), ("Account", 22), ("First Seen", 13),
        ("Last Seen", 13), ("Occurrences", 13), ("Annual Cost (Est.)", 18)
    ]
    for ci, (h, w) in enumerate(headers, 1):
        header_style(ws, 1, ci, h, width=w)

    freeze(ws, row=2)
    autofilter(ws, 1, len(headers))

    # Sort by interval group then by amount
    INTERVAL_ORDER = {"monthly": 0, "weekly": 1, "quarterly": 2, "semi_annual": 3, "annual": 4}
    sorted_series = sorted(series, key=lambda s: (INTERVAL_ORDER.get(s["interval"], 9), s["amount"]))

    # Transactions map for category lookup
    txns = {t["txn_id"]: t for t in data.get("transactions", [])}

    def annual_est(s):
        amt = abs(s["amount"])
        interval = s.get("interval", "monthly")
        if interval == "annual":
            return amt
        elif interval == "semi_annual":
            return amt * 2
        elif interval == "quarterly":
            return amt * 4
        elif interval == "weekly":
            return amt * 52
        return amt * 12

    total_annual = 0
    for ri, s in enumerate(sorted_series, 2):
        # Get category from first transaction in the series
        cat = ""
        if s.get("txn_ids"):
            t = txns.get(s["txn_ids"][0])
            if t:
                cat = CATEGORY_DISPLAY.get(t.get("category", ""), "")

        ann = annual_est(s)
        total_annual += ann

        ws.cell(row=ri, column=1, value=s["merchant"]).font = font()
        ws.cell(row=ri, column=2, value=cat).font = font()
        ws.cell(row=ri, column=3, value=s["interval"].replace("_", " ").title()).font = font()

        amt_cell = ws.cell(row=ri, column=4, value=s["amount"])
        amt_cell.number_format = '#,##0.00'
        amt_cell.font = Font(name="Calibri", size=11, color=RED)

        ws.cell(row=ri, column=5, value=s.get("account_display", s.get("account_id", ""))).font = font()
        ws.cell(row=ri, column=6, value=s.get("first_seen", "")).font = font()
        ws.cell(row=ri, column=7, value=s.get("last_seen", "")).font = font()
        ws.cell(row=ri, column=8, value=s.get("occurrences", 0)).font = font()

        ann_cell = ws.cell(row=ri, column=9, value=-round(ann, 2))
        ann_cell.number_format = '#,##0.00'
        ann_cell.font = Font(name="Calibri", size=11, color=RED)

    # Total row
    total_row = len(sorted_series) + 2
    ws.cell(row=total_row, column=8, value="TOTAL ANNUAL").font = font(bold=True)
    tc = ws.cell(row=total_row, column=9, value=-round(total_annual, 2))
    tc.number_format = '#,##0.00'
    tc.font = Font(name="Calibri", bold=True, size=11, color=RED)


# ---------------------------------------------------------------------------
# TAB 4: Duplicate Subscriptions
# ---------------------------------------------------------------------------

def build_duplicates(wb, data):
    ws = wb.create_sheet("Duplicate Subscriptions")
    ws.sheet_view.showGridLines = False

    dup_groups = data.get("duplicate_summary", {}).get("groups", [])

    headers = [
        ("Service", 28), ("Card A", 22), ("Card A Amount", 15),
        ("Card B", 22), ("Card B Amount", 15),
        ("Monthly Cost (Total)", 20), ("Annual Waste (Est.)", 18),
        ("Status", 24), ("Notes / Resolution", 30)
    ]
    for ci, (h, w) in enumerate(headers, 1):
        header_style(ws, 1, ci, h, width=w)

    freeze(ws, row=2)

    sorted_dups = sorted(dup_groups, key=lambda g: -g.get("annual_waste_est", 0))

    for ri, g in enumerate(sorted_dups, 2):
        status = "Confirmed Duplicate" if g.get("confirmed") else "Possible Duplicate — Review"
        row_fill = fill(ACCENT_BLUE_LIGHT)

        def cell(col, value):
            c = ws.cell(row=ri, column=col, value=value)
            c.font = font(size=11)
            c.fill = row_fill
            return c

        cell(1, g.get("service", ""))
        cell(2, g["card_a"].get("account_display", ""))

        ca_amt = ws.cell(row=ri, column=3, value=g["card_a"].get("amount", 0))
        ca_amt.number_format = '#,##0.00'
        ca_amt.font = Font(name="Calibri", size=11, color=RED)
        ca_amt.fill = row_fill

        cell(4, g["card_b"].get("account_display", ""))

        cb_amt = ws.cell(row=ri, column=5, value=g["card_b"].get("amount", 0))
        cb_amt.number_format = '#,##0.00'
        cb_amt.font = Font(name="Calibri", size=11, color=RED)
        cb_amt.fill = row_fill

        mo_cell = ws.cell(row=ri, column=6, value=-round(g.get("monthly_total_est", 0), 2))
        mo_cell.number_format = '#,##0.00'
        mo_cell.font = Font(name="Calibri", size=11, color=RED)
        mo_cell.fill = row_fill

        aw_cell = ws.cell(row=ri, column=7, value=-round(g.get("annual_waste_est", 0), 2))
        aw_cell.number_format = '#,##0.00'
        aw_cell.font = Font(name="Calibri", bold=True, size=11, color=RED)
        aw_cell.fill = row_fill

        cell(8, status)
        cell(9, "")  # user fills in

    # Summary row
    if sorted_dups:
        sr = len(sorted_dups) + 3
        ws.cell(row=sr, column=6, value="Potential Annual Savings:").font = font(bold=True)
        total_waste = sum(g.get("annual_waste_est", 0) for g in sorted_dups)
        tc = ws.cell(row=sr, column=7, value=-round(total_waste, 2))
        tc.number_format = '#,##0.00'
        tc.font = Font(name="Calibri", bold=True, size=12, color=RED)


# ---------------------------------------------------------------------------
# TAB 5: Personal Flags
# ---------------------------------------------------------------------------

def build_personal_flags(wb, transactions):
    ws = wb.create_sheet("Discretionary Spending")
    ws.sheet_view.showGridLines = False

    flagged = [t for t in transactions if t.get("personal_flag")]
    flagged.sort(key=lambda t: abs(t.get("amount") or 0), reverse=True)

    headers = [
        ("Date", 12), ("Account", 22), ("Merchant", 25),
        ("Description", 36), ("Category", 24), ("Amount", 14),
        ("Flag Reason", 38), ("Disposition", 20)
    ]
    for ci, (h, w) in enumerate(headers, 1):
        header_style(ws, 1, ci, h, width=w)

    freeze(ws, row=2)
    autofilter(ws, 1, len(headers))

    for ri, txn in enumerate(flagged, 2):
        row_fill = fill(FLAG_YELLOW)

        def cell(col, value):
            c = ws.cell(row=ri, column=col, value=value)
            c.font = font(size=11)
            c.fill = row_fill
            return c

        cell(1, txn.get("date"))
        cell(2, txn.get("account_display"))
        cell(3, txn.get("merchant_name", ""))
        cell(4, txn.get("description_clean") or txn.get("description_raw", ""))
        cell(5, CATEGORY_DISPLAY.get(txn.get("category", ""), ""))

        amt = txn.get("amount")
        amt_cell = ws.cell(row=ri, column=6, value=amt)
        amt_cell.number_format = '#,##0.00'
        amt_cell.fill = row_fill
        if amt and amt < 0:
            amt_cell.font = Font(name="Calibri", size=11, color=RED)

        cell(7, txn.get("personal_flag_reason", ""))
        cell(8, "")  # Keep / Reduce / Cancel — user fills in


# ---------------------------------------------------------------------------
# TAB 6: Needs Review
# ---------------------------------------------------------------------------

def build_needs_review(wb, transactions):
    ws = wb.create_sheet("Needs Review")
    ws.sheet_view.showGridLines = False

    review = [t for t in transactions if t.get("needs_review")]
    review.sort(key=lambda t: abs(t.get("amount") or 0), reverse=True)

    headers = [
        ("Date", 12), ("Account", 22), ("Merchant", 25),
        ("Description", 36), ("Amount", 14),
        ("Review Reason", 45), ("Assigned Category", 24), ("Notes", 28)
    ]
    for ci, (h, w) in enumerate(headers, 1):
        header_style(ws, 1, ci, h, width=w)

    freeze(ws, row=2)
    autofilter(ws, 1, len(headers))

    for ri, txn in enumerate(review, 2):
        row_fill = fill(FLAG_ORANGE)

        def cell(col, value):
            c = ws.cell(row=ri, column=col, value=value)
            c.font = font(size=11)
            c.fill = row_fill
            return c

        cell(1, txn.get("date"))
        cell(2, txn.get("account_display"))
        cell(3, txn.get("merchant_name", ""))
        cell(4, txn.get("description_clean") or txn.get("description_raw", ""))

        amt = txn.get("amount")
        amt_cell = ws.cell(row=ri, column=5, value=amt)
        amt_cell.number_format = '#,##0.00'
        amt_cell.fill = row_fill
        if amt and amt < 0:
            amt_cell.font = Font(name="Calibri", size=11, color=RED)

        cell(6, txn.get("review_reason", ""))
        cell(7, "")  # user fills in assigned category
        cell(8, "")


# ---------------------------------------------------------------------------
# TAB 7: Raw Data
# ---------------------------------------------------------------------------

def build_raw_data(wb, transactions):
    ws = wb.create_sheet("Raw Data")
    ws.sheet_view.showGridLines = False

    if not transactions:
        return

    # Write all keys as headers
    all_keys = list(transactions[0].keys()) if transactions else []

    for ci, key in enumerate(all_keys, 1):
        cell = ws.cell(row=1, column=ci, value=key)
        cell.font = font(bold=True, color=ACCENT_BLUE)
        cell.border = border_bottom(ACCENT_BLUE)

    for ri, txn in enumerate(transactions, 2):
        for ci, key in enumerate(all_keys, 1):
            ws.cell(row=ri, column=ci, value=str(txn.get(key, "")) if txn.get(key) is not None else "")

    freeze(ws, row=2)
    ws.auto_filter.ref = f"A1:{get_column_letter(len(all_keys))}1"


# ---------------------------------------------------------------------------
# Parse CLI overrides
# ---------------------------------------------------------------------------

def parse_overrides(override_list: list[str]) -> dict:
    result = {}
    for item in (override_list or []):
        if "=" in item:
            k, v = item.split("=", 1)
            result[k.strip()] = v.strip()
    return result


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run(args):
    if not os.path.isfile(args.input):
        print(json.dumps({"error": f"Input file not found: {args.input}"}))
        sys.exit(1)

    with open(args.input, 'r', encoding='utf-8') as f:
        data = json.load(f)

    # Load audit summary
    summary_path = os.path.join(os.path.dirname(args.input), "audit_summary.json")
    if os.path.isfile(summary_path):
        with open(summary_path, 'r', encoding='utf-8') as f:
            summary = json.load(f)
    else:
        summary = {}

    transactions = data.get("transactions", [])

    # Apply user overrides from Phase 4
    merchant_categories = parse_overrides(args.merchant_category)
    merchant_personals = {k: v.lower() == "true" for k, v in parse_overrides(args.merchant_personal).items()}
    dup_confirmations = {k: v.lower() == "true" for k, v in parse_overrides(args.duplicate_confirmed).items()}

    # Mark confirmed duplicates
    for group in data.get("duplicate_summary", {}).get("groups", []):
        if dup_confirmations.get(group["group_id"]) is True:
            group["confirmed"] = True

    transactions = apply_overrides(transactions, merchant_categories, merchant_personals, dup_confirmations)

    # Build workbook
    wb = Workbook()
    build_summary(wb, data, summary, args.title, args.period)
    build_all_transactions(wb, transactions)
    build_recurring(wb, data)
    build_duplicates(wb, data)
    build_personal_flags(wb, transactions)
    build_needs_review(wb, transactions)
    build_raw_data(wb, transactions)

    # Ensure output directory exists
    out_dir = os.path.dirname(args.output)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    # Default output filename if not specified with date
    if "{" in args.output:
        out_path = args.output.replace("{YYYY-MM-DD}", date.today().isoformat())
    else:
        out_path = args.output

    wb.save(out_path)
    file_size_kb = round(os.path.getsize(out_path) / 1024, 1)

    print(json.dumps({
        "status": "ok",
        "output_file": out_path,
        "file_size_kb": file_size_kb,
        "tabs": ["Summary", "All Transactions", "Subscriptions & Recurring",
                 "Duplicate Subscriptions", "Discretionary Spending", "Needs Review", "Raw Data"],
        "total_transactions": len(transactions)
    }, indent=2))
    sys.exit(0)


def main():
    parser = argparse.ArgumentParser(description="Build the Spending Audit Excel report.")
    parser.add_argument("--input", default=".tmp/analysis_final.json")
    parser.add_argument("--output", default="output/Spending_Audit_{YYYY-MM-DD}.xlsx")
    parser.add_argument("--title", default="Personal Spending Audit")
    parser.add_argument("--period", default="")
    parser.add_argument("--merchant-category", action="append", default=[],
                        metavar="MERCHANT=CATEGORY",
                        help="Override category for a merchant. Can repeat.")
    parser.add_argument("--merchant-personal", action="append", default=[],
                        metavar="MERCHANT=true/false",
                        help="Override personal flag for a merchant. Can repeat.")
    parser.add_argument("--duplicate-confirmed", action="append", default=[],
                        metavar="GROUP_ID=true",
                        help="Confirm a duplicate group. Can repeat.")
    args = parser.parse_args()
    run(args)


if __name__ == "__main__":
    main()
