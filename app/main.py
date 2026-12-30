"""FastAPI backend for Smart Hindi Electoral Roll Finder (up to 50 PDFs)."""

from __future__ import annotations

import csv
import hashlib
import io
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

import openpyxl
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import (
    ALLOWED_EXTENSIONS,
    MAX_PDFS,
    MAX_PDF_SIZE_MB,
    STATIC_DIR,
    UPLOADS_DIR,
    detect_tesseract,
)
from app.database import (
    clear_all_documents,
    count_documents,
    create_document,
    delete_document,
    find_document_by_hash,
    find_duplicates,
    get_analytics,
    get_document,
    get_family_members,
    get_voter_by_id,
    get_voters_by_ids,
    init_db,
    list_documents,
    mark_document_error,
    store_parsed_document,
    update_document_progress,
)
from app.exporter import (
    export_bulk_xlsx,
    export_voters_csv,
    export_voters_json,
    export_voters_xlsx,
)
from app.pdf_parser import parse_electoral_pdf, render_page_png
from app.search_engine import bulk_search, search_voters

init_db()

app = FastAPI(title="Electoral Roll Finder (Hindi & English)", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

import os

# Use up to 16 parallel workers on multi-core CPUs (each Tesseract runs OMP_THREAD_LIMIT=1!)
_MAX_WORKERS = max(4, min(16, os.cpu_count() or 8))
_EXECUTOR = ThreadPoolExecutor(max_workers=_MAX_WORKERS)


def _process_pdf_job(doc_id: int, pdf_path: Path) -> None:
    try:
        # Abort immediately if document was removed / cleared while sitting in queue!
        if not get_document(doc_id) or not pdf_path.is_file():
            return

        def _cb(cur: int, tot: int, msg: str) -> None:
            if get_document(doc_id):
                update_document_progress(doc_id, cur, tot, msg)

        def _cancelled() -> bool:
            return get_document(doc_id) is None

        parsed = parse_electoral_pdf(pdf_path, progress_cb=_cb, cancel_check=_cancelled)
        if parsed.get("cancelled"):
            return
        doc_row = get_document(doc_id)
        if doc_row:
            # Prefer authoritative ECI filename part number (prevents OCR truncation like '211' -> '2'!)
            from app.pdf_parser import part_no_from_filename
            fn_part = part_no_from_filename(doc_row["original_filename"])
            if fn_part:
                parsed["metadata"]["part_no"] = fn_part
            store_parsed_document(doc_id, parsed)
    except Exception as exc:
        if get_document(doc_id):
            mark_document_error(doc_id, str(exc))


def _resume_pending_documents() -> None:
    """Re-queue any PDFs left in 'processing' state across a server restart."""
    for d in list_documents():
        if d["status"] == "processing":
            p = UPLOADS_DIR / d["stored_filename"]
            if p.is_file():
                update_document_progress(d["id"], 0, d.get("page_count") or 0, "Queued for fast Hindi OCR...")
                _EXECUTOR.submit(_process_pdf_job, d["id"], p)
            else:
                mark_document_error(d["id"], "PDF file missing on disk.")


_resume_pending_documents()


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------
class SearchRequest(BaseModel):
    query: str = ""
    relative_query: str = ""
    mode: str = "smart"  # smart | exact | epic | relative | house | serial
    doc_ids: Optional[List[int]] = None
    status: str = "all"  # all | active | deleted | modified
    reason_filter: str = ""
    gender: str = "all"  # all | पुरुष | महिला | अन्य
    age_min: Optional[int] = None
    age_max: Optional[int] = None
    fuzzy_level: str = "balanced"  # strict | balanced | broad
    limit: int = Field(default=250, ge=1, le=2000)
    sort_by: str = "relevance"  # relevance | name | page | status_deleted


class BatchIdsRequest(BaseModel):
    ids: List[int] = []


class BulkEntry(BaseModel):
    query: str = ""
    relative: str = ""


class BulkSearchRequest(BaseModel):
    entries: List[BulkEntry] = []
    raw_text: str = ""
    fuzzy_level: str = "balanced"
    doc_ids: Optional[List[int]] = None
    max_per_entry: int = Field(default=5, ge=1, le=20)


# ---------------------------------------------------------------------------
# System & Status API
# ---------------------------------------------------------------------------
@app.get("/api/system")
def api_system() -> Dict[str, Any]:
    return {
        "max_pdfs": MAX_PDFS,
        "max_pdf_size_mb": MAX_PDF_SIZE_MB,
        "current_pdfs": count_documents(),
        "ocr": detect_tesseract(),
    }


@app.get("/api/documents")
def api_list_documents() -> Dict[str, Any]:
    docs = list_documents()
    return {
        "max_pdfs": MAX_PDFS,
        "count": len(docs),
        "remaining_slots": max(0, MAX_PDFS - len(docs)),
        "documents": docs,
    }


@app.post("/api/upload")
async def api_upload_pdfs(files: List[UploadFile] = File(...)) -> Dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="No PDF files provided.")

    existing = count_documents()
    remaining = MAX_PDFS - existing
    if remaining <= 0:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum limit of {MAX_PDFS} PDFs reached. Please remove some PDFs before uploading more.",
        )

    accepted: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    for f in files:
        orig_name = Path(f.filename or "document.pdf").name
        ext = Path(orig_name).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            skipped.append({"filename": orig_name, "reason": "Only PDF files are supported."})
            continue
        if len(accepted) >= remaining:
            skipped.append({
                "filename": orig_name,
                "reason": f"Limit reached ({MAX_PDFS} PDFs max).",
            })
            continue

        data = await f.read()
        if len(data) == 0:
            skipped.append({"filename": orig_name, "reason": "File is empty."})
            continue
        if len(data) > MAX_PDF_SIZE_MB * 1024 * 1024:
            skipped.append({"filename": orig_name, "reason": f"Exceeds {MAX_PDF_SIZE_MB} MB limit."})
            continue
        if not data.startswith(b"%PDF-"):
            skipped.append({"filename": orig_name, "reason": "Invalid PDF header."})
            continue

        fhash = hashlib.sha256(data).hexdigest()
        dup = find_document_by_hash(fhash)
        if dup:
            skipped.append({
                "filename": orig_name,
                "reason": f"Already uploaded as '{dup['original_filename']}'.",
            })
            continue

        stored_name = f"{uuid.uuid4().hex}.pdf"
        stored_path = UPLOADS_DIR / stored_name
        stored_path.write_bytes(data)

        doc_id = create_document(
            original_filename=orig_name,
            stored_filename=stored_name,
            file_hash=fhash,
            file_size=len(data),
        )
        _EXECUTOR.submit(_process_pdf_job, doc_id, stored_path)
        accepted.append({"id": doc_id, "filename": orig_name, "status": "processing"})

    return {
        "accepted": accepted,
        "skipped": skipped,
        "total_pdfs": count_documents(),
        "max_pdfs": MAX_PDFS,
    }


@app.delete("/api/documents/{doc_id}")
def api_delete_document(doc_id: int) -> Dict[str, Any]:
    stored = delete_document(doc_id)
    if not stored:
        raise HTTPException(status_code=404, detail="Document not found.")
    path = UPLOADS_DIR / stored
    if path.is_file():
        try:
            path.unlink()
        except OSError:
            pass
    return {"deleted": doc_id, "total_pdfs": count_documents()}


@app.delete("/api/documents")
def api_clear_documents() -> Dict[str, Any]:
    files = clear_all_documents()
    for name in files:
        p = UPLOADS_DIR / name
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
    return {"cleared": len(files)}


@app.post("/api/documents/redetect-deleted")
def api_redetect_deleted() -> Dict[str, Any]:
    """Ultra-fast visual pass (no OCR!) to detect B&W diagonal DELETED watermarks on all indexed PDFs."""
    import json
    from app.database import db_tx
    from app.pdf_parser import redetect_bw_deleted_for_pdf

    docs = [d for d in list_documents() if d["status"] == "ready"]
    total_newly_flagged = 0
    per_doc: List[Dict[str, Any]] = []

    for d in docs:
        pdf_path = UPLOADS_DIR / d["stored_filename"]
        if not pdf_path.is_file():
            continue
        with db_tx() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, page_number, bbox_x0, bbox_y0, bbox_x1, bbox_y1, status, deletion_reason, deletion_signals_json "
                    "FROM voters WHERE doc_id = ?",
                    (d["id"],),
                ).fetchall()
            ]
        hits = redetect_bw_deleted_for_pdf(pdf_path, rows)
        hit_map = {h["id"]: h for h in hits}
        newly = 0

        with db_tx() as conn:
            for r in rows:
                h = hit_map.get(int(r["id"]))
                if not h:
                    continue
                try:
                    sigs = json.loads(r["deletion_signals_json"] or "[]")
                except Exception:
                    sigs = []
                if any(s.startswith("bw_diagonal_watermark:") for s in sigs):
                    continue
                sigs.append(f"bw_diagonal_watermark:{h['ratio']:.2f}x")
                prev_reason = (r["deletion_reason"] or "").strip()
                if not prev_reason or prev_reason == "Modified / संशोधित (#)":
                    new_reason = "DELETED (Diagonal Watermark)"
                elif "DELETED" not in prev_reason and "विलोपित" not in prev_reason:
                    new_reason = f"DELETED • {prev_reason}"
                else:
                    new_reason = prev_reason
                if r["status"] != "deleted":
                    newly += 1
                conn.execute(
                    "UPDATE voters SET status='deleted', deletion_reason=?, deletion_confidence='high', deletion_signals_json=? WHERE id=?",
                    (new_reason, json.dumps(sigs, ensure_ascii=False), int(r["id"])),
                )
            # Recompute document totals
            counts = conn.execute(
                """SELECT
                    COUNT(*) AS tot,
                    SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) AS act,
                    SUM(CASE WHEN status='deleted' THEN 1 ELSE 0 END) AS del,
                    SUM(CASE WHEN status='modified' THEN 1 ELSE 0 END) AS mod
                   FROM voters WHERE doc_id=?""",
                (d["id"],),
            ).fetchone()
            conn.execute(
                "UPDATE documents SET total_voters=?, active_voters=?, deleted_voters=?, modified_voters=? WHERE id=?",
                (
                    int(counts["tot"] or 0),
                    int(counts["act"] or 0),
                    int(counts["del"] or 0),
                    int(counts["mod"] or 0),
                    d["id"],
                ),
            )
        total_newly_flagged += newly
        per_doc.append({
            "id": d["id"],
            "filename": d["original_filename"],
            "newly_flagged": newly,
            "deleted_total": int(counts["del"] or 0),
        })

    return {"docs_scanned": len(per_doc), "newly_flagged_deleted": total_newly_flagged, "details": per_doc}


@app.post("/api/documents/rescan")
def api_rescan_documents(only_empty: bool = Query(True)) -> Dict[str, Any]:
    """Re-queue already-uploaded PDFs for indexing (e.g. after installing Hindi OCR)."""
    docs = list_documents()
    queued = 0
    for d in docs:
        if d["status"] == "processing":
            continue
        if only_empty and (d.get("pages_ocr_needed") or 0) == 0 and (d.get("total_voters") or 0) > 0:
            continue
        pdf_path = UPLOADS_DIR / d["stored_filename"]
        if not pdf_path.is_file():
            continue
        update_document_progress(d["id"], 0, d.get("page_count") or 0, "Queued for Hindi OCR...")
        # Flip status back to processing
        from app.database import db_tx
        with db_tx() as conn:
            conn.execute("UPDATE documents SET status='processing', error_msg='' WHERE id=?", (d["id"],))
        _EXECUTOR.submit(_process_pdf_job, d["id"], pdf_path)
        queued += 1
    return {"queued": queued}


# ---------------------------------------------------------------------------
# Search, Family, Duplicates, Analytics
# ---------------------------------------------------------------------------
@app.post("/api/search")
def api_search(req: SearchRequest) -> Dict[str, Any]:
    return search_voters(
        query=req.query,
        relative_query=req.relative_query,
        mode=req.mode,
        doc_ids=req.doc_ids,
        status=req.status,
        reason_filter=req.reason_filter,
        gender=req.gender,
        age_min=req.age_min,
        age_max=req.age_max,
        fuzzy_level=req.fuzzy_level,
        limit=req.limit,
        sort_by=req.sort_by,
    )


@app.get("/api/suggest")
def api_suggest(q: str = Query("", min_length=1), limit: int = Query(8, ge=1, le=20)) -> Dict[str, Any]:
    """Fast live autocomplete suggestions (Hindi/English names & EPICs) across all indexed PDFs."""
    res = search_voters(query=q, mode="smart", fuzzy_level="balanced", limit=limit * 2)
    seen = set()
    suggestions: List[Dict[str, Any]] = []
    for r in res["results"]:
        key = (r.get("voter_name", ""), r.get("epic_no", ""), r.get("status", ""))
        if key in seen:
            continue
        seen.add(key)
        suggestions.append({
            "id": r["id"],
            "name": r.get("voter_name", ""),
            "latin": r.get("name_latin", ""),
            "relative": r.get("relative_name", ""),
            "epic_no": r.get("epic_no", ""),
            "status": r.get("status", "active"),
            "filename": r.get("original_filename", ""),
            "page_number": r.get("page_number", 1),
        })
        if len(suggestions) >= limit:
            break
    return {"suggestions": suggestions}


@app.post("/api/voters/batch")
def api_voters_batch(req: BatchIdsRequest) -> Dict[str, Any]:
    items = get_voters_by_ids(req.ids[:500])
    return {"count": len(items), "voters": items}


@app.post("/api/voters/batch/export/{fmt}")
def api_voters_batch_export(fmt: str, req: BatchIdsRequest) -> Response:
    rows = get_voters_by_ids(req.ids[:2000])
    if fmt == "xlsx":
        return Response(
            content=export_voters_xlsx(rows, sheet_title="Saved Shortlist"),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="saved_voters.xlsx"'},
        )
    if fmt == "csv":
        return Response(
            content=export_voters_csv(rows),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="saved_voters.csv"'},
        )
    return Response(
        content=export_voters_json(rows),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="saved_voters.json"'},
    )


def _parse_raw_bulk_text(raw_text: str) -> List[Dict[str, str]]:
    entries: List[Dict[str, str]] = []
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        # Support "Name, Father" or "Name | Father" or "Name\tFather"
        parts = re.split(r"\s*[,\t|]\s*", s, maxsplit=1)
        q = parts[0].strip()
        rel = parts[1].strip() if len(parts) > 1 else ""
        if q or rel:
            entries.append({"query": q, "relative": rel})
    return entries


@app.post("/api/bulk-search")
def api_bulk_search(req: BulkSearchRequest) -> Dict[str, Any]:
    entries = [{"query": e.query, "relative": e.relative} for e in req.entries if e.query.strip() or e.relative.strip()]
    if not entries and req.raw_text.strip():
        entries = _parse_raw_bulk_text(req.raw_text)
    if not entries:
        raise HTTPException(status_code=400, detail="Please enter at least one name or EPIC number.")
    return bulk_search(
        entries=entries,
        fuzzy_level=req.fuzzy_level,
        doc_ids=req.doc_ids,
        max_per_entry=req.max_per_entry,
    )


@app.post("/api/bulk-search/file")
async def api_bulk_search_file(
    file: UploadFile = File(...),
    fuzzy_level: str = Form("balanced"),
) -> Dict[str, Any]:
    raw = await file.read()
    name = (file.filename or "").lower()
    entries: List[Dict[str, str]] = []

    if name.endswith(".xlsx") or name.endswith(".xlsm"):
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb.active
        for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
            if not row or not any(row):
                continue
            c0 = str(row[0] or "").strip()
            c1 = str(row[1] or "").strip() if len(row) > 1 else ""
            # Skip probable header row
            if r_idx == 0 and c0.lower() in ("name", "voter name", "epic", "epic no", "query", "नाम"):
                continue
            entries.append({"query": c0, "relative": c1})
        wb.close()
    elif name.endswith(".csv"):
        text = raw.decode("utf-8-sig", errors="replace")
        reader = csv.reader(io.StringIO(text))
        for r_idx, row in enumerate(reader):
            if not row or not any(c.strip() for c in row):
                continue
            c0 = row[0].strip()
            c1 = row[1].strip() if len(row) > 1 else ""
            if r_idx == 0 and c0.lower() in ("name", "voter name", "epic", "epic no", "query", "नाम"):
                continue
            entries.append({"query": c0, "relative": c1})
    else:
        text = raw.decode("utf-8-sig", errors="replace")
        entries = _parse_raw_bulk_text(text)

    if not entries:
        raise HTTPException(status_code=400, detail="No rows found in uploaded file.")
    return bulk_search(entries=entries, fuzzy_level=fuzzy_level)


@app.post("/api/bulk-search/export")
def api_bulk_search_export(req: BulkSearchRequest) -> Response:
    entries = [{"query": e.query, "relative": e.relative} for e in req.entries if e.query.strip() or e.relative.strip()]
    if not entries and req.raw_text.strip():
        entries = _parse_raw_bulk_text(req.raw_text)
    if not entries:
        raise HTTPException(status_code=400, detail="No entries to export.")
    res = bulk_search(entries=entries, fuzzy_level=req.fuzzy_level, doc_ids=req.doc_ids, max_per_entry=req.max_per_entry)
    blob = export_bulk_xlsx(res)
    return Response(
        content=blob,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="bulk_electoral_report.xlsx"'},
    )


@app.get("/api/voters/{voter_id}")
def api_get_voter(voter_id: int) -> Dict[str, Any]:
    voter = get_voter_by_id(voter_id)
    if not voter:
        raise HTTPException(status_code=404, detail="Voter record not found.")
    return voter


@app.get("/api/voters/{voter_id}/family")
def api_voter_family(voter_id: int) -> Dict[str, Any]:
    voter = get_voter_by_id(voter_id)
    if not voter:
        raise HTTPException(status_code=404, detail="Voter record not found.")
    members = get_family_members(voter_id)
    return {
        "anchor": voter,
        "house_no": voter.get("house_no", ""),
        "count": len(members),
        "deleted_count": sum(1 for m in members if m["status"] == "deleted"),
        "members": members,
    }


@app.get("/api/duplicates")
def api_duplicates(kind: str = Query("all"), limit: int = Query(100, ge=1, le=500)) -> Dict[str, Any]:
    groups = find_duplicates(kind=kind, limit=limit)
    return {"count": len(groups), "groups": groups}


@app.get("/api/analytics")
def api_analytics() -> Dict[str, Any]:
    return get_analytics()


# ---------------------------------------------------------------------------
# Visual PDF Page / Cropped Card Proof endpoints
# ---------------------------------------------------------------------------
@app.get("/api/voters/{voter_id}/image")
def api_voter_image(
    voter_id: int,
    crop: bool = Query(False),
    dpi: int = Query(160, ge=80, le=240),
):
    voter = get_voter_by_id(voter_id)
    if not voter:
        raise HTTPException(status_code=404, detail="Voter record not found.")
    pdf_path = UPLOADS_DIR / voter["stored_filename"]
    if not pdf_path.is_file():
        raise HTTPException(status_code=404, detail="Source PDF file not found on disk.")
    bbox = tuple(voter["bbox"]) if voter.get("bbox") else None
    png = render_page_png(
        pdf_path=pdf_path,
        page_number=voter["page_number"],
        highlight_bbox=bbox,
        highlight_status=voter.get("status", "active"),
        crop=crop,
        dpi=dpi,
    )
    return FileResponse(str(png), media_type="image/png")


@app.get("/api/documents/{doc_id}/page/{page_number}/image")
def api_doc_page_image(
    doc_id: int,
    page_number: int,
    dpi: int = Query(140, ge=72, le=220),
):
    doc = get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    pdf_path = UPLOADS_DIR / doc["stored_filename"]
    if not pdf_path.is_file():
        raise HTTPException(status_code=404, detail="Source PDF file missing.")
    png = render_page_png(pdf_path=pdf_path, page_number=page_number, dpi=dpi)
    return FileResponse(str(png), media_type="image/png")


@app.get("/api/documents/{doc_id}/download")
def api_doc_download(doc_id: int):
    doc = get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    pdf_path = UPLOADS_DIR / doc["stored_filename"]
    if not pdf_path.is_file():
        raise HTTPException(status_code=404, detail="Source PDF file missing.")
    return FileResponse(
        str(pdf_path),
        media_type="application/pdf",
        filename=doc["original_filename"],
    )


# ---------------------------------------------------------------------------
# Export endpoints (Excel / CSV UTF-8 BOM / JSON)
# ---------------------------------------------------------------------------
@app.post("/api/export/{fmt}")
def api_export(fmt: str, req: SearchRequest) -> Response:
    req_copy = req.model_copy(update={"limit": 50000})
    res = search_voters(
        query=req_copy.query,
        relative_query=req_copy.relative_query,
        mode=req_copy.mode,
        doc_ids=req_copy.doc_ids,
        status=req_copy.status,
        reason_filter=req_copy.reason_filter,
        gender=req_copy.gender,
        age_min=req_copy.age_min,
        age_max=req_copy.age_max,
        fuzzy_level=req_copy.fuzzy_level,
        limit=20000,
        sort_by=req_copy.sort_by,
    )
    rows = res["results"]
    tag = "deleted" if req.status == "deleted" else ("active" if req.status == "active" else "electoral_results")

    if fmt == "xlsx":
        data = export_voters_xlsx(rows, sheet_title=tag.title())
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{tag}.xlsx"'},
        )
    if fmt == "csv":
        data = export_voters_csv(rows)
        return Response(
            content=data,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{tag}.csv"'},
        )
    if fmt == "json":
        data = export_voters_json(rows)
        return Response(
            content=data,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{tag}.json"'},
        )
    raise HTTPException(status_code=400, detail="Unsupported format. Use xlsx, csv, or json.")


# ---------------------------------------------------------------------------
# Static Frontend
# ---------------------------------------------------------------------------
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def serve_index() -> HTMLResponse:
    index_file = STATIC_DIR / "index.html"
    return HTMLResponse(index_file.read_text(encoding="utf-8"))
