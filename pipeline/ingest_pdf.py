"""
ingest_pdf.py — Extract transactions from a PDF bank/CC statement.

Strategy:
  1. Try pdfplumber table extraction on each page.
  2. If no table found, fall back to line-by-line regex parsing.
  3. Apply column detection heuristics (same logic as CSV would use) to handle
     different bank layouts without hardcoding bank names.

Usage:
    python tools/ingest_pdf.py \
        --file     "statements/amex_jan2024.pdf" \
        --account  "Amex Gold 1009" \
        --type     "credit" \
        [--password "secret"] \
        [--date-col "Date"] \
        [--amount-col "Amount"] \
        [--desc-col "Description"]

Output:
    .tmp/raw_{account_slug}.json
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime


# ---------------------------------------------------------------------------
# Merchant name cleaning helpers
# ---------------------------------------------------------------------------

_PHONE_RE = re.compile(r'\s+\d{3}[\-.\s]\d{3,4}[\-.\s]\d{4}')
_CITY_STATE_RE = re.compile(r'\s+[A-Z]{2,3}\s+[A-Z]{2}$')
_REF_CODE_RE = re.compile(r'\s+[A-Z0-9]{6,}$')
_PREFIX_RE = re.compile(
    r'^(SQ\s*\*|TST\*\s*|PP\*|PAYPAL\s*\*|AMZN\s+MKTP\s*|WWW\.)',
    re.IGNORECASE
)


def clean_merchant(raw: str) -> str:
    s = raw.strip()
    s = _PHONE_RE.sub('', s)
    s = _CITY_STATE_RE.sub('', s)
    s = _REF_CODE_RE.sub('', s)
    s = _PREFIX_RE.sub('', s)
    # Remove trailing punctuation and extra spaces
    s = re.sub(r'[*#]+', ' ', s).strip()
    s = re.sub(r'\s{2,}', ' ', s)
    return s.title()


# ---------------------------------------------------------------------------
# Amount parsing
# ---------------------------------------------------------------------------

def parse_amount(raw: str) -> float | None:
    """Parse a dollar amount string to a signed float. Returns None on failure."""
    if not raw:
        return None
    s = raw.strip().replace(',', '').replace('$', '').replace(' ', '')
    negative = False
    if s.startswith('(') and s.endswith(')'):
        negative = True
        s = s[1:-1]
    if s.startswith('-'):
        negative = True
        s = s[1:]
    try:
        val = float(s)
        return -val if negative else val
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Date parsing
# ---------------------------------------------------------------------------

_DATE_FORMATS = [
    '%m/%d/%Y', '%m/%d/%y',
    '%Y-%m-%d',
    '%m-%d-%Y', '%m-%d-%y',
    '%b %d, %Y', '%B %d, %Y',
    '%d %b %Y', '%d %B %Y',
    '%m/%d',  # no year — will attach current year
]


def parse_date(raw: str) -> str | None:
    """Return ISO date string (YYYY-MM-DD) or None."""
    if not raw:
        return None
    raw = raw.strip()
    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(raw, fmt)
            if dt.year == 1900:  # no year in format
                dt = dt.replace(year=datetime.now().year)
            return dt.strftime('%Y-%m-%d')
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Column detection heuristics
# ---------------------------------------------------------------------------

def score_columns(headers: list[str], sample_rows: list[list[str]]) -> dict:
    """
    Score header columns against DATE / AMOUNT / DESCRIPTION slots.
    Returns best guess mapping: {'date': col_name, 'amount': col_name, 'desc': col_name}
    or raises ValueError if mapping is ambiguous and cannot be resolved.
    """
    date_keywords = re.compile(r'date|posted|trans|post', re.IGNORECASE)
    amount_keywords = re.compile(r'amount|debit|credit|charge|payment|total', re.IGNORECASE)
    desc_keywords = re.compile(r'description|merchant|memo|name|payee|detail|narrative', re.IGNORECASE)
    balance_keywords = re.compile(r'balance|running|bal\b', re.IGNORECASE)

    candidates = {h: {'date': 0, 'amount': 0, 'desc': 0} for h in headers}

    for h in headers:
        if balance_keywords.search(h):
            continue  # exclude balance columns from amount candidacy
        if date_keywords.search(h):
            candidates[h]['date'] += 2
        if amount_keywords.search(h):
            candidates[h]['amount'] += 2
        if desc_keywords.search(h):
            candidates[h]['desc'] += 2

    # Boost by value-type sampling
    for row in sample_rows[:20]:
        for i, val in enumerate(row):
            if i >= len(headers):
                break
            h = headers[i]
            val = str(val).strip()
            if parse_date(val):
                candidates[h]['date'] += 1
            if parse_amount(val) is not None and not balance_keywords.search(h):
                candidates[h]['amount'] += 1
            if len(val) > 15 and not re.match(r'^[\d\s$,.()\-]+$', val):
                candidates[h]['desc'] += 1

    def best(slot):
        ranked = sorted(candidates.items(), key=lambda x: x[1][slot], reverse=True)
        top = ranked[0] if ranked else None
        return top[0] if top and top[1][slot] > 0 else None

    result = {'date': best('date'), 'amount': best('amount'), 'desc': best('desc')}
    return result


# ---------------------------------------------------------------------------
# Table extraction via pdfplumber
# ---------------------------------------------------------------------------

def extract_via_tables(pdf, account_slug: str, overrides: dict) -> tuple[list, list, list]:
    """
    Returns (transactions, warnings, all_headers).
    transactions: list of raw dicts with keys raw_date, raw_description, raw_amount, raw_row_index
    """
    transactions = []
    warnings = []
    row_index = 0
    detected_map = None
    all_headers = []

    for page_num, page in enumerate(pdf.pages, 1):
        tables = page.extract_tables()
        if not tables:
            continue

        for table in tables:
            if not table or len(table) < 2:
                continue

            # Detect header row: first row where most cells are non-numeric strings
            header_row_idx = 0
            for i, row in enumerate(table[:3]):
                non_num = sum(
                    1 for c in row
                    if c and not re.match(r'^[\d\s$,.()\-/]+$', str(c).strip())
                )
                if non_num >= 2:
                    header_row_idx = i
                    break

            raw_headers = [str(c).strip() if c else '' for c in table[header_row_idx]]
            data_rows = table[header_row_idx + 1:]

            # Skip repeated header rows (some PDFs repeat headers on each page)
            data_rows = [
                r for r in data_rows
                if not all(
                    str(c).strip().lower() == h.lower()
                    for c, h in zip(r, raw_headers)
                    if h
                )
            ]

            if not raw_headers or all(h == '' for h in raw_headers):
                # Wells Fargo positional fallback (no header row)
                if len(table[0]) >= 5:
                    raw_headers = ['Date', 'Amount', 'Col3', 'Col4', 'Description']
                    data_rows = table

            # Apply overrides if provided
            headers = raw_headers
            all_headers = headers

            if not detected_map:
                if overrides.get('date_col') and overrides.get('amount_col') and overrides.get('desc_col'):
                    detected_map = {
                        'date': overrides['date_col'],
                        'amount': overrides['amount_col'],
                        'desc': overrides['desc_col']
                    }
                else:
                    sample = [[str(c) if c else '' for c in r] for r in data_rows[:20]]
                    detected_map = score_columns(headers, sample)

                if not all(detected_map.get(k) for k in ('date', 'amount', 'desc')):
                    warnings.append({
                        "type": "ambiguous_columns",
                        "message": (
                            f"Could not confidently detect date/amount/description columns "
                            f"from headers: {headers}. "
                            f"Re-run with --date-col, --amount-col, --desc-col to specify manually."
                        ),
                        "detected": detected_map,
                        "headers": headers
                    })
                    return [], warnings, all_headers

            date_col = detected_map['date']
            amount_col = detected_map['amount']
            desc_col = detected_map['desc']

            # Detect debit/credit split (BofA pattern)
            debit_col = None
            credit_col = None
            if amount_col and 'debit' in amount_col.lower():
                for h in headers:
                    if 'credit' in h.lower() and h != amount_col:
                        debit_col = amount_col
                        credit_col = h
                        amount_col = None
                        break

            try:
                date_idx = headers.index(date_col) if date_col else None
                desc_idx = headers.index(desc_col) if desc_col else None
                amount_idx = headers.index(amount_col) if amount_col and not debit_col else None
                debit_idx = headers.index(debit_col) if debit_col else None
                credit_idx = headers.index(credit_col) if credit_col else None
            except ValueError as e:
                warnings.append({"type": "column_index_error", "message": str(e)})
                continue

            for row in data_rows:
                row = [str(c).strip() if c else '' for c in row]
                if not any(row):
                    continue

                raw_date = row[date_idx] if date_idx is not None and date_idx < len(row) else ''
                raw_desc = row[desc_idx] if desc_idx is not None and desc_idx < len(row) else ''
                raw_amount_str = ''

                if amount_idx is not None and amount_idx < len(row):
                    raw_amount_str = row[amount_idx]
                elif debit_idx is not None:
                    debit_val = row[debit_idx] if debit_idx < len(row) else ''
                    credit_val = row[credit_idx] if credit_idx is not None and credit_idx < len(row) else ''
                    if debit_val and parse_amount(debit_val) is not None:
                        raw_amount_str = f"-{debit_val}"
                    elif credit_val and parse_amount(credit_val) is not None:
                        raw_amount_str = credit_val  # positive = credit/refund

                parsed_date = parse_date(raw_date)
                parsed_amount = parse_amount(raw_amount_str)

                if not parsed_date and not parsed_amount and not raw_desc:
                    continue  # skip empty rows

                transactions.append({
                    "raw_date": raw_date,
                    "raw_description": raw_desc,
                    "raw_amount": parsed_amount,
                    "raw_row_index": row_index
                })
                row_index += 1

    return transactions, warnings, all_headers


# ---------------------------------------------------------------------------
# Fallback: line-by-line regex parsing
# ---------------------------------------------------------------------------

_LINE_DATE_RE = re.compile(
    r'^(\d{1,2}[/\-]\d{1,2}(?:[/\-]\d{2,4})?|\w{3,9}\s+\d{1,2},?\s+\d{4})'
)
_AMOUNT_RE = re.compile(r'[\-\(]?\$?[\d,]+\.\d{2}\)?')

# Capital One uses "Mon DD Mon DD Description $Amount" in a single table cell
_CO_TXN_RE = re.compile(
    r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2})\s+'
    r'(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+'
    r'(.+?)\s+(-\s*)?\$\s*([\d,]+\.\d{2})\s*$',
    re.IGNORECASE
)
_STATEMENT_PERIOD_RE = re.compile(
    r'(\w+ \d+,\s*\d{4})\s*[-–]\s*(\w+ \d+,\s*\d{4})'
)
_MONTH_MAP = {
    'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
    'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12
}


def _infer_year(month_abbr: str, day: int, start_year: int, end_year: int,
                start_month: int, end_month: int) -> int:
    """Pick the correct year for a month/day combination in a statement period."""
    m = _MONTH_MAP.get(month_abbr.lower(), 1)
    # If start and end are in same year, easy
    if start_year == end_year:
        return start_year
    # Statement spans two years (e.g. Dec 2025 – Jan 2026)
    # Months in the start year's range belong to start_year, others to end_year
    if m >= start_month:
        return start_year
    return end_year


def extract_capital_one(pdf) -> tuple[list, list]:
    """
    Capital One-specific extractor.
    Transactions live in a single merged table cell as a text block.
    """
    transactions = []
    warnings = []
    row_index = 0

    # Gather all page text to find statement period
    all_text = ""
    for page in pdf.pages:
        t = page.extract_text() or ""
        all_text += t + "\n"

    # Extract statement period years
    start_year, end_year = datetime.now().year, datetime.now().year
    start_month, end_month = 1, 12
    period_match = _STATEMENT_PERIOD_RE.search(all_text)
    if period_match:
        try:
            start_dt = datetime.strptime(period_match.group(1).strip(), "%b %d, %Y")
            end_dt = datetime.strptime(period_match.group(2).strip(), "%b %d, %Y")
            start_year, start_month = start_dt.year, start_dt.month
            end_year, end_month = end_dt.year, end_dt.month
        except ValueError:
            pass

    # Parse transaction lines from all page text
    in_txn_block = False
    for line in all_text.splitlines():
        line = line.strip()
        if not line:
            continue
        # Detect start of transaction block
        if 'Trans Date' in line and 'Post Date' in line and 'Description' in line:
            in_txn_block = True
            continue
        # Detect end of transaction block
        if in_txn_block and any(kw in line for kw in [
            'Total Fees', 'Total Interest', 'Interest Charged',
            'Fees', 'Total Transactions'
        ]):
            in_txn_block = False
            continue

        m = _CO_TXN_RE.match(line)
        if not m:
            continue

        month_abbr = m.group(1)
        day = int(m.group(2))
        raw_desc = m.group(3).strip()
        is_credit = bool(m.group(4))  # "- $" means payment/credit
        amount_str = m.group(5)

        year = _infer_year(month_abbr, day, start_year, end_year, start_month, end_month)
        iso_date = f"{year}-{_MONTH_MAP[month_abbr.lower()]:02d}-{day:02d}"

        raw_amount = parse_amount(amount_str)
        if raw_amount is not None:
            # Credits (payments) stay positive; charges become negative
            if not is_credit:
                raw_amount = -abs(raw_amount)
            else:
                raw_amount = abs(raw_amount)

        transactions.append({
            "raw_date": iso_date,
            "raw_description": raw_desc,
            "raw_amount": raw_amount,
            "raw_row_index": row_index
        })
        row_index += 1

    if not transactions:
        warnings.append({
            "type": "no_transactions_found",
            "message": "Capital One parser found no transactions. "
                       "Check that the PDF contains transaction text."
        })
    return transactions, warnings


# ---------------------------------------------------------------------------
# AMEX-specific extractor
# Format: MM/DD/YY Description $Amount (charges positive, payments negative)
# ---------------------------------------------------------------------------

_AMEX_TXN_RE = re.compile(
    r'^(\d{2}/\d{2}/\d{2,4})\*?\s+(.+?)\s+(-?\$[\d,]+\.\d{2})\S*\s*$'
)
_AMEX_SKIP_RE = re.compile(
    r'^(Total|Continued|Interest|Fees|Balance|Summary|Detail|Amount|Payments|Credits|'
    r'Card Ending|New Charges|Closing|Account|Customer)',
    re.IGNORECASE
)


def extract_amex_format(pdf) -> tuple[list, list]:
    """
    AMEX extractor: MM/DD/YY Description $Amount
    Charges are positive in raw PDF → stored as negative in our schema.
    Payments are negative (-$) in raw PDF → stored as positive.
    """
    transactions = []
    warnings = []
    row_index = 0
    in_txn_section = False

    for page in pdf.pages:
        text = page.extract_text() or ""
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            if any(kw in line for kw in ['New Charges', 'Payments and Credits', 'Detail']):
                in_txn_section = True
                continue
            if any(kw in line for kw in ['Fees', 'Interest Charged', 'Total Fees',
                                          'Total Interest', 'About Trailing']):
                in_txn_section = False
                continue

            m = _AMEX_TXN_RE.match(line)
            if not m:
                continue
            if _AMEX_SKIP_RE.match(line):
                continue

            raw_date = m.group(1).replace('*', '')
            raw_desc = m.group(2).strip()
            raw_amount_str = m.group(3)

            raw_amount = parse_amount(raw_amount_str)
            if raw_amount is not None:
                # AMEX convention: positive = charge, negative = payment
                # Our schema: charges negative, payments positive → negate
                raw_amount = -raw_amount

            transactions.append({
                "raw_date": raw_date,
                "raw_description": raw_desc,
                "raw_amount": raw_amount,
                "raw_row_index": row_index
            })
            row_index += 1

    return transactions, warnings


# ---------------------------------------------------------------------------
# Two-date format extractor (Truist, Bank of America, similar banks)
# Truist: MM/DD MM/DD REFNUM Description $Amount
# BoA:    MM/DD MM/DD Description REFNUM Amount
# In both cases charges are positive → negate to our schema.
# ---------------------------------------------------------------------------

_TWO_DATE_LINE_RE = re.compile(
    r'^(\d{2}/\d{2}(?:/\d{2,4})?)\s+'   # transaction date (group 1)
    r'\d{2}/\d{2}(?:/\d{2,4})?\s+'       # post date (skip)
    r'(.+?)\s+'                            # description + possible ref (group 2)
    r'(-?\$?[\d,]+\.\d{2})\s*$'           # amount (group 3)
)
_REF_TOKEN_RE = re.compile(r'^[A-Z0-9]{10,}$')


def _strip_ref_tokens(s: str) -> str:
    """Remove long alphanumeric reference number tokens from a description string."""
    tokens = s.split()
    clean = [t for t in tokens if not _REF_TOKEN_RE.match(t)]
    return ' '.join(clean).strip()


_TWO_DATE_SKIP_RE = re.compile(
    r'^(Total|Page|Tran\s|Post\s|Reference|Organization|Cardholder|Reward|Interest|'
    r'Fee|Balance|Credit|Payment|Available|Billing|Date\s|Amount)',
    re.IGNORECASE
)


def extract_two_date_format(pdf) -> tuple[list, list]:
    """
    Two-date format extractor for Truist and Bank of America.
    Handles: MM/DD MM/DD [REFNUM] Description [REFNUM] $?Amount
    Charges in raw PDF are positive → stored as negative in our schema.
    Payments have -$ prefix in raw → stored as positive.
    """
    transactions = []
    warnings = []
    row_index = 0

    # Determine statement year from page text
    all_text = ""
    for page in pdf.pages:
        all_text += (page.extract_text() or "") + "\n"

    # Look for billing cycle line: "Billing cycle MM/DD/YY - MM/DD/YY"
    year = datetime.now().year
    billing_match = re.search(r'Billing cycle\s+(\d{2}/\d{2}/(\d{2,4}))', all_text, re.IGNORECASE)
    if billing_match:
        raw_year = billing_match.group(2)
        year = int(raw_year) if len(raw_year) == 4 else 2000 + int(raw_year)

    for page in pdf.pages:
        text = page.extract_text() or ""
        for line in text.splitlines():
            line = line.strip()
            if not line or _TWO_DATE_SKIP_RE.match(line):
                continue

            m = _TWO_DATE_LINE_RE.match(line)
            if not m:
                continue

            raw_date_str = m.group(1)  # e.g. "01/05" or "01/05/26"
            raw_desc = m.group(2).strip()
            raw_amount_str = m.group(3)

            # Attach year if not present
            if raw_date_str.count('/') == 1:
                raw_date_str = f"{raw_date_str}/{year % 100:02d}"

            # Strip reference numbers from description
            raw_desc = _strip_ref_tokens(raw_desc)
            if not raw_desc:
                continue

            raw_amount = parse_amount(raw_amount_str)
            if raw_amount is not None:
                # Charges are positive in Truist/BoA raw → negate to our schema
                # Payments are -$ in Truist raw → negate → becomes positive ✓
                raw_amount = -raw_amount

            transactions.append({
                "raw_date": raw_date_str,
                "raw_description": raw_desc,
                "raw_amount": raw_amount,
                "raw_row_index": row_index
            })
            row_index += 1

    return transactions, warnings


def extract_via_text(pdf, overrides: dict) -> tuple[list, list]:
    transactions = []
    warnings = []
    row_index = 0

    for page in pdf.pages:
        text = page.extract_text()
        if not text:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            date_match = _LINE_DATE_RE.match(line)
            if not date_match:
                continue
            amounts = _AMOUNT_RE.findall(line)
            if not amounts:
                continue
            raw_date = date_match.group(1)
            raw_amount_str = amounts[-1]  # last amount on line is usually the charge
            # Description is everything between date and first amount
            first_amount_pos = line.find(amounts[0])
            raw_desc = line[len(raw_date):first_amount_pos].strip(' ,-')

            parsed_amount = parse_amount(raw_amount_str)
            transactions.append({
                "raw_date": raw_date,
                "raw_description": raw_desc,
                "raw_amount": parsed_amount,
                "raw_row_index": row_index
            })
            row_index += 1

    if not transactions:
        warnings.append({
            "type": "no_transactions_found",
            "message": "No transactions found via table extraction or line-by-line parsing. "
                       "Check that the PDF is text-based and not a scanned image."
        })
    return transactions, warnings


# ---------------------------------------------------------------------------
# Account slug
# ---------------------------------------------------------------------------

def make_slug(account_display: str) -> str:
    s = account_display.lower()
    s = re.sub(r'[^a-z0-9\s]', '', s)
    s = re.sub(r'\s+', '_', s.strip())
    return s


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run(args):
    try:
        import pdfplumber
    except ImportError:
        print(json.dumps({"error": "pdfplumber not installed. Run: pip install pdfplumber"}))
        sys.exit(1)

    if not os.path.isfile(args.file):
        print(json.dumps({"error": f"File not found: {args.file}"}))
        sys.exit(1)

    overrides = {
        'date_col': args.date_col,
        'amount_col': args.amount_col,
        'desc_col': args.desc_col
    }

    account_slug = make_slug(args.account)
    bank_detected = "Unknown"

    open_kwargs = {}
    if args.password:
        open_kwargs['password'] = args.password

    try:
        with pdfplumber.open(args.file, **open_kwargs) as pdf:
            # ----------------------------------------------------------------
            # Parser priority order — each is format-specific and mutually
            # exclusive, so we stop at the first one that finds transactions.
            # ----------------------------------------------------------------

            # 1. Structured table extraction (best quality)
            transactions, warnings, headers = extract_via_tables(pdf, account_slug, overrides)
            used_method = "table"

            # 2. Capital One: "Mon DD Mon DD Description $Amount" in a single cell
            if not transactions:
                transactions, co_warnings = extract_capital_one(pdf)
                warnings = [w for w in warnings if w.get("type") != "no_transactions_found"]
                if transactions:
                    used_method = "capital_one_parser"
                else:
                    warnings.extend(co_warnings)

            # 3. Two-date format: "MM/DD MM/DD [RefNum] Description Amount" (Truist, BoA)
            if not transactions:
                transactions, two_date_warnings = extract_two_date_format(pdf)
                if transactions:
                    used_method = "two_date_parser"
                else:
                    warnings.extend(two_date_warnings)

            # 4. AMEX format: "MM/DD/YY Description $Amount"
            if not transactions:
                transactions, amex_warnings = extract_amex_format(pdf)
                if transactions:
                    used_method = "amex_parser"
                else:
                    warnings.extend(amex_warnings)

            # 5. Generic text fallback (last resort)
            if not transactions:
                transactions, text_warnings = extract_via_text(pdf, overrides)
                warnings.extend(text_warnings)
                used_method = "text_fallback"

            page_count = len(pdf.pages)

    except Exception as e:
        err = str(e)
        if "password" in err.lower() or "encrypt" in err.lower():
            print(json.dumps({"error": "PDF is password-protected. Re-run with --password argument."}))
        else:
            print(json.dumps({"error": f"Failed to open PDF: {err}"}))
        sys.exit(1)

    # Enrich transactions with clean merchant names
    for txn in transactions:
        txn['description_clean'] = clean_merchant(txn['raw_description'])
        txn['date_parsed'] = parse_date(txn['raw_date'])

    result = {
        "account_id": account_slug,
        "account_display": args.account,
        "account_type": args.type,
        "source_file": os.path.basename(args.file),
        "page_count": page_count,
        "extraction_method": used_method,
        "transaction_count": len(transactions),
        "parse_warnings": warnings,
        "transactions": transactions
    }

    # Write output — include source filename so multiple statements for the same
    # account don't overwrite each other (e.g. raw_chase_4421_jan2024.json,
    # raw_chase_4421_feb2024.json, raw_chase_4421_mar2024.json).
    os.makedirs(".tmp", exist_ok=True)
    source_slug = re.sub(r'[^a-z0-9]+', '_', os.path.splitext(os.path.basename(args.file))[0].lower()).strip('_')
    out_path = os.path.join(".tmp", f"raw_{account_slug}__{source_slug}.json")
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    # Print summary to stdout for Claude to read
    summary = {
        "status": "ok" if not [w for w in warnings if "ambiguous" in w.get("type", "") or "no_transactions" in w.get("type", "")] else "warning",
        "account_id": account_slug,
        "account_display": args.account,
        "transaction_count": len(transactions),
        "extraction_method": used_method,
        "output_file": out_path,
        "warnings": warnings
    }
    print(json.dumps(summary, indent=2))
    sys.exit(0)


def main():
    parser = argparse.ArgumentParser(description="Ingest a PDF bank/CC statement into raw transaction JSON.")
    parser.add_argument("--file", required=True, help="Path to the PDF statement file")
    parser.add_argument("--account", required=True, help='Human-readable account name, e.g. "Chase Sapphire 4421"')
    parser.add_argument("--type", required=True, choices=["credit", "debit", "checking", "savings"],
                        help="Account type")
    parser.add_argument("--password", default=None, help="Password for encrypted PDFs")
    parser.add_argument("--date-col", default=None, help="Override: exact column header name for date")
    parser.add_argument("--amount-col", default=None, help="Override: exact column header name for amount")
    parser.add_argument("--desc-col", default=None, help="Override: exact column header name for description")
    args = parser.parse_args()
    run(args)


if __name__ == "__main__":
    main()
