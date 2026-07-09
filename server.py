"""
server.py — Statement Audit web service.

Upload one or more PDF bank/credit-card statements, get back an Excel
spending audit (categories, recurring subscriptions, duplicate services,
discretionary spending).

Privacy model:
  * Uploaded PDFs are deleted the moment parsing finishes — before the
    report is even built.
  * All intermediate transaction data is deleted as soon as the Excel
    report exists.
  * The report itself is deleted immediately after it is downloaded,
    when the user clicks "Delete my data", or after JOB_TTL_SECONDS —
    whichever comes first.
  * Nothing is ever written to a database. Job state lives in memory.

Run locally:
    pip install -r requirements.txt
    uvicorn server:app --host 0.0.0.0 --port 8000
"""

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.background import BackgroundTask

BASE_DIR = Path(__file__).resolve().parent
PIPELINE_DIR = BASE_DIR / "pipeline"
STATIC_DIR = BASE_DIR / "static"

MAX_FILES = int(os.environ.get("MAX_FILES", "20"))
MAX_FILE_MB = int(os.environ.get("MAX_FILE_MB", "15"))
JOB_TTL_SECONDS = int(os.environ.get("JOB_TTL_SECONDS", str(30 * 60)))
TOOL_TIMEOUT_SECONDS = int(os.environ.get("TOOL_TIMEOUT_SECONDS", "300"))
JOBS_ROOT = Path(os.environ.get("JOBS_DIR", str(Path(tempfile.gettempdir()) / "statement_audit_jobs")))

VALID_ACCOUNT_TYPES = {"credit", "debit", "checking", "savings"}

app = FastAPI(title="Statement Audit", docs_url=None, redoc_url=None, openapi_url=None)

# ---------------------------------------------------------------------------
# In-memory job registry (no database, by design)
# ---------------------------------------------------------------------------

jobs: dict[str, dict] = {}
jobs_lock = threading.Lock()

PIPELINE_STEPS = [
    "Reading statements",
    "Merging transactions",
    "Categorizing spending",
    "Finding recurring subscriptions",
    "Checking for duplicate services",
    "Flagging discretionary spending",
    "Compiling results",
    "Building Excel report",
]


def _job_public(job: dict) -> dict:
    """The subset of job state exposed to the browser."""
    return {
        "job_id": job["job_id"],
        "status": job["status"],            # queued | running | done | error
        "step": job["step"],
        "step_index": job["step_index"],
        "total_steps": len(PIPELINE_STEPS),
        "files": job["files"],
        "error": job["error"],
        "results": job["results"],
    }


def _set(job_id: str, **kwargs):
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(kwargs)


def _delete_job(job_id: str):
    """Remove every trace of a job: files on disk and in-memory state."""
    with jobs_lock:
        job = jobs.pop(job_id, None)
    if job:
        shutil.rmtree(job["dir"], ignore_errors=True)


def _sweep_expired():
    """Background sweeper: delete any job older than JOB_TTL_SECONDS."""
    while True:
        time.sleep(60)
        cutoff = time.time() - JOB_TTL_SECONDS
        with jobs_lock:
            expired = [jid for jid, j in jobs.items() if j["created_at"] < cutoff]
        for jid in expired:
            _delete_job(jid)
        # Also clear orphaned dirs from previous runs (e.g. after a restart)
        if JOBS_ROOT.is_dir():
            with jobs_lock:
                live = set(jobs.keys())
            for d in JOBS_ROOT.iterdir():
                if d.is_dir() and d.name not in live and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d, ignore_errors=True)


threading.Thread(target=_sweep_expired, daemon=True).start()


# ---------------------------------------------------------------------------
# Pipeline execution
# ---------------------------------------------------------------------------

def _run_tool(job_dir: Path, script: str, args: list[str]) -> tuple[bool, dict, str]:
    """
    Run one pipeline script with the job directory as CWD (so `.tmp/`
    intermediates stay inside the job sandbox). Returns (ok, parsed_json, raw_output).
    """
    cmd = [sys.executable, str(PIPELINE_DIR / script)] + args
    try:
        proc = subprocess.run(
            cmd, cwd=str(job_dir), capture_output=True, text=True,
            timeout=TOOL_TIMEOUT_SECONDS, encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired:
        return False, {}, f"{script} timed out after {TOOL_TIMEOUT_SECONDS}s"

    stdout = (proc.stdout or "").strip()
    payload = {}
    # Tools print a JSON summary as their final output
    if stdout:
        try:
            payload = json.loads(stdout[stdout.index("{"):])
        except (ValueError, json.JSONDecodeError):
            payload = {}
    ok = proc.returncode == 0 and "error" not in payload
    return ok, payload, stdout or (proc.stderr or "").strip()


def _format_period(summary: dict) -> str:
    dr = summary.get("date_range") or {}
    d_from, d_to = dr.get("from"), dr.get("to")

    def pretty(iso):
        try:
            return datetime.strptime(iso, "%Y-%m-%d").strftime("%b %d, %Y")
        except (TypeError, ValueError):
            return iso or ""

    if d_from and d_to:
        return f"{pretty(d_from)} – {pretty(d_to)}"
    return ""


def _run_pipeline(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        return
    job_dir = Path(job["dir"])
    uploads_dir = job_dir / "uploads"

    def step(i):
        _set(job_id, status="running", step=PIPELINE_STEPS[i], step_index=i)

    try:
        # --- Step 1: ingest each PDF -----------------------------------
        step(0)
        file_results = []
        parsed_any = False
        for entry in job["files"]:
            ok, payload, raw = _run_tool(job_dir, "ingest_pdf.py", [
                "--file", str(uploads_dir / entry["stored_name"]),
                "--account", entry["account"],
                "--type", entry["type"],
            ])
            count = payload.get("transaction_count", 0)
            if ok and count > 0:
                parsed_any = True
                entry.update(status="parsed", transactions=count,
                             method=payload.get("extraction_method", ""))
            elif ok:
                entry.update(status="empty", transactions=0,
                             message="No transactions found in this PDF. It may be a "
                                     "scanned image or an unsupported layout.")
            else:
                msg = payload.get("error") or "Could not read this PDF."
                if "password" in msg.lower():
                    msg = "This PDF is password-protected. Remove the password and try again."
                entry.update(status="failed", transactions=0, message=msg)
            file_results.append(entry)
            _set(job_id, files=file_results)

        # Privacy: the original PDFs are no longer needed — delete immediately.
        shutil.rmtree(uploads_dir, ignore_errors=True)

        if not parsed_any:
            _set(job_id, status="error", error=(
                "None of the uploaded files could be read. Statement Audit works with "
                "text-based PDF statements (not scanned images). If your statement is a "
                "scan or an unusual layout, it won't parse — no data was retained."
            ))
            return

        # --- Steps 2–7: the analysis chain ------------------------------
        chain = [
            (1, "normalize_transactions.py", ["--input-dir", ".tmp", "--output", ".tmp/normalized.json"]),
            (2, "categorize_transactions.py", ["--input", ".tmp/normalized.json", "--output", ".tmp/categorized.json"]),
            (3, "detect_recurring.py", ["--input", ".tmp/categorized.json", "--output", ".tmp/analysis_recurring.json"]),
            (4, "detect_duplicates.py", ["--input", ".tmp/analysis_recurring.json", "--output", ".tmp/analysis_duplicates.json"]),
            (5, "flag_personal.py", ["--input", ".tmp/analysis_duplicates.json", "--output", ".tmp/analysis_flagged.json"]),
            (6, "merge_analysis.py", ["--flagged", ".tmp/analysis_flagged.json",
                                      "--output", ".tmp/analysis_final.json",
                                      "--summary", ".tmp/audit_summary.json"]),
        ]
        for idx, script, args in chain:
            step(idx)
            ok, payload, raw = _run_tool(job_dir, script, args)
            if not ok:
                _set(job_id, status="error", error=(
                    f"Processing failed at step '{PIPELINE_STEPS[idx]}'. "
                    "No data was retained."
                ))
                return

        # --- Step 8: build the Excel report ------------------------------
        step(7)
        with open(job_dir / ".tmp" / "audit_summary.json", encoding="utf-8") as f:
            summary = json.load(f)

        report_path = job_dir / "report.xlsx"
        ok, payload, raw = _run_tool(job_dir, "build_report.py", [
            "--input", ".tmp/analysis_final.json",
            "--output", str(report_path),
            "--title", "Personal Spending Audit",
            "--period", _format_period(summary),
        ])
        if not ok or not report_path.is_file():
            _set(job_id, status="error", error="Report generation failed. No data was retained.")
            return

        # Results shown on the page (aggregates only — no transaction detail)
        dup_groups = summary.get("duplicate_groups", [])
        results = {
            "total_transactions": summary.get("total_transactions", 0),
            "total_spend": summary.get("total_spend", 0),
            "accounts": len(summary.get("accounts", [])),
            "period": _format_period(summary),
            "recurring_count": len(summary.get("recurring_series", [])),
            "duplicate_count": len(dup_groups),
            "duplicate_annual_waste": round(sum(g.get("annual_waste_est", 0) for g in dup_groups), 2),
            "discretionary_count": summary.get("personal_flags", {}).get("count", 0),
            "needs_review_count": summary.get("needs_review", {}).get("count", 0),
        }

        # Privacy: intermediates contain full transaction data — delete now.
        shutil.rmtree(job_dir / ".tmp", ignore_errors=True)

        _set(job_id, status="done", step="Done", step_index=len(PIPELINE_STEPS),
             results=results)

    except Exception:
        _set(job_id, status="error", error="Unexpected server error. No data was retained.")
        shutil.rmtree(uploads_dir, ignore_errors=True)
        shutil.rmtree(job_dir / ".tmp", ignore_errors=True)


# ---------------------------------------------------------------------------
# HTTP endpoints
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def index():
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.post("/api/jobs")
async def create_job(
    files: list[UploadFile] = File(...),
    meta: str = Form("[]"),
):
    """
    Accept PDF uploads. `meta` is a JSON array parallel to `files`:
    [{"account": "Blue Card", "type": "credit"}, ...] — both fields optional.
    """
    if not files:
        raise HTTPException(400, "No files uploaded.")
    if len(files) > MAX_FILES:
        raise HTTPException(400, f"Too many files — the limit is {MAX_FILES}.")

    try:
        meta_list = json.loads(meta)
        assert isinstance(meta_list, list)
    except (ValueError, AssertionError):
        meta_list = []

    job_id = secrets.token_urlsafe(16)
    job_dir = JOBS_ROOT / job_id
    uploads_dir = job_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    max_bytes = MAX_FILE_MB * 1024 * 1024
    entries = []
    try:
        for i, up in enumerate(files):
            data = await up.read()
            if len(data) > max_bytes:
                raise HTTPException(400, f"'{up.filename}' is larger than {MAX_FILE_MB} MB.")
            if not data.startswith(b"%PDF"):
                raise HTTPException(400, f"'{up.filename}' is not a PDF file.")

            m = meta_list[i] if i < len(meta_list) and isinstance(meta_list[i], dict) else {}
            account = str(m.get("account") or "").strip()
            if not account:
                account = Path(up.filename or f"statement {i + 1}").stem
            account = re.sub(r"[^\w\s\-\.]", "", account)[:60] or f"Statement {i + 1}"
            acct_type = str(m.get("type") or "credit").lower()
            if acct_type not in VALID_ACCOUNT_TYPES:
                acct_type = "credit"

            stored_name = f"upload_{i + 1}.pdf"
            (uploads_dir / stored_name).write_bytes(data)
            entries.append({
                "filename": Path(up.filename or stored_name).name,
                "stored_name": stored_name,
                "account": account,
                "type": acct_type,
                "status": "pending",
                "transactions": 0,
            })
    except HTTPException:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise

    with jobs_lock:
        jobs[job_id] = {
            "job_id": job_id,
            "dir": str(job_dir),
            "created_at": time.time(),
            "status": "queued",
            "step": "Queued",
            "step_index": 0,
            "files": entries,
            "error": None,
            "results": None,
        }

    threading.Thread(target=_run_pipeline, args=(job_id,), daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found — it may have expired and been deleted.")
    return _job_public(job)


@app.get("/api/jobs/{job_id}/report")
def download_report(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or job["status"] != "done":
        raise HTTPException(404, "Report not available.")
    report = Path(job["dir"]) / "report.xlsx"
    if not report.is_file():
        raise HTTPException(404, "Report not available.")
    filename = f"Spending_Audit_{datetime.now().date().isoformat()}.xlsx"
    # Privacy: the report (the last remaining artifact) is deleted right
    # after this response is sent.
    return FileResponse(
        report,
        filename=filename,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        background=BackgroundTask(_delete_job, job_id),
    )


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    _delete_job(job_id)
    return JSONResponse({"deleted": True})
