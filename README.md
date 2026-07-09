# Statement Audit

**Use it now: https://jeffryarevalo.github.io/statement-audit/** — free, no
account, and your statements never leave your device.

A privacy-first web tool that turns PDF bank/credit-card statements into a
personal spending audit: a 7-tab Excel report covering categories, recurring
subscriptions, duplicate services, and discretionary spending.

It ships in two forms:

1. **Browser version** (`docs/`, hosted on GitHub Pages) — the entire Python
   engine runs client-side via [Pyodide](https://pyodide.org) (WebAssembly).
   There is no backend at all: statements are parsed in the browser tab and
   generate zero network requests.
2. **Server version** (`server.py`) — the same pipeline behind a FastAPI
   upload API, for self-hosting.

## What the report finds

| Tab | Contents |
|---|---|
| **Summary** | Totals per account, spend by category, top merchants, alerts |
| **All Transactions** | Every charge, color-coded and filterable |
| **Subscriptions & Recurring** | Recurring charges detected by interval math, with estimated annual cost |
| **Duplicate Subscriptions** | The same service billed on more than one card, with estimated yearly waste |
| **Discretionary Spending** | Streaming, retail, fitness and similar charges worth a keep / reduce / cancel pass |
| **Needs Review** | Transactions the analyzer couldn't classify confidently |
| **Raw Data** | The full extracted dataset |

## Privacy model

**Browser version (the hosted site):** nothing is ever uploaded. The analysis
engine runs in WebAssembly inside the visitor's tab; statements produce zero
network requests, and closing the tab removes every trace.

**Server version (self-hosted):**
- Uploaded PDFs are deleted **the moment parsing finishes** — before the report is even built.
- Extracted transaction data is deleted as soon as the Excel file exists.
- The Excel file is deleted right after download, on request, or after 30 minutes — whichever comes first.
- No accounts, no database, no analytics on financial data. Job state lives only in memory.

## Run the server version locally

**Windows:** double-click `start.bat` — it installs dependencies, starts the
server, and opens http://localhost:8000 in your browser.

**Any OS:**

```bash
pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 8000
```

Then open http://localhost:8000.

## Run with Docker

```bash
docker build -t statement-audit .
docker run -p 8000:8000 statement-audit
```

Works out of the box on Render, Railway, Fly.io, or any host that runs a Dockerfile.

## How it works

The web server (`server.py`, FastAPI) orchestrates a deterministic pipeline of
standalone Python scripts (`pipeline/`), each run in an isolated per-job temp
directory:

```
ingest_pdf.py            PDF → raw transactions (bank-format parsers + generic fallbacks)
normalize_transactions.py  merge + dedupe all statements
categorize_transactions.py keyword-based category matching
detect_recurring.py        recurring charges by interval math
detect_duplicates.py       same service on multiple cards
flag_personal.py           discretionary / lifestyle spending flags
merge_analysis.py          combine passes → summary stats
build_report.py            generate the Excel workbook
```

No AI/LLM calls are involved — extraction and analysis are rule-based and run
entirely on the server you control.

### Supported statements

Text-based PDF statements from major banks (dedicated parsers for several common
credit-card layouts, plus generic table and text extractors as fallbacks).
Scanned or image-only PDFs are **not** supported. If a file can't be read, the
UI says so per file and nothing is retained.

### Configuration (env vars, all optional)

| Variable | Default | Meaning |
|---|---|---|
| `MAX_FILES` | `20` | Max PDFs per job |
| `MAX_FILE_MB` | `15` | Max size per PDF |
| `JOB_TTL_SECONDS` | `1800` | Hard deadline before a job's files are wiped |
| `TOOL_TIMEOUT_SECONDS` | `300` | Per-script execution timeout |
| `JOBS_DIR` | system temp | Where per-job working dirs are created |

## Disclaimer

Statement Audit is an automated informational tool. It is **not** financial,
tax, legal, or investment advice, and is not a substitute for a qualified
professional. Automated extraction and categorization may contain errors or
omissions — always verify against your original statements before acting on
anything. The software is provided "as is", without warranty of any kind; see
[LICENSE](LICENSE). By uploading files you confirm they are yours to upload.

## License

MIT
