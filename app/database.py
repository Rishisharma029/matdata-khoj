"""SQLite persistence & analytics layer for Electoral Roll Finder."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from app.config import DB_PATH
from app.pdf_parser import VoterRecord

_LOCAL = threading.local()

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_filename TEXT NOT NULL,
    stored_filename TEXT NOT NULL,
    file_hash TEXT NOT NULL,
    file_size INTEGER DEFAULT 0,
    constituency TEXT DEFAULT '',
    part_no TEXT DEFAULT '',
    roll_year TEXT DEFAULT '',
    is_draft INTEGER DEFAULT 0,
    page_count INTEGER DEFAULT 0,
    total_voters INTEGER DEFAULT 0,
    active_voters INTEGER DEFAULT 0,
    deleted_voters INTEGER DEFAULT 0,
    modified_voters INTEGER DEFAULT 0,
    pages_native INTEGER DEFAULT 0,
    pages_krutidev INTEGER DEFAULT 0,
    pages_ocr INTEGER DEFAULT 0,
    pages_ocr_needed INTEGER DEFAULT 0,
    visual_stamps_detected INTEGER DEFAULT 0,
    warnings_json TEXT DEFAULT '[]',
    status TEXT DEFAULT 'processing',
    progress_current INTEGER DEFAULT 0,
    progress_total INTEGER DEFAULT 0,
    progress_msg TEXT DEFAULT 'Queued...',
    error_msg TEXT DEFAULT '',
    uploaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS voters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    page_number INTEGER NOT NULL,
    card_index INTEGER DEFAULT 0,
    serial_no TEXT DEFAULT '',
    epic_no TEXT DEFAULT '',
    voter_name TEXT DEFAULT '',
    relation_type TEXT DEFAULT '',
    relative_name TEXT DEFAULT '',
    house_no TEXT DEFAULT '',
    age INTEGER,
    gender TEXT DEFAULT '',
    section_name TEXT DEFAULT '',
    status TEXT DEFAULT 'active',
    deletion_reason TEXT DEFAULT '',
    deletion_confidence TEXT DEFAULT '',
    deletion_signals_json TEXT DEFAULT '[]',
    raw_text TEXT DEFAULT '',
    bbox_x0 REAL DEFAULT 0,
    bbox_y0 REAL DEFAULT 0,
    bbox_x1 REAL DEFAULT 0,
    bbox_y1 REAL DEFAULT 0,
    extraction_method TEXT DEFAULT 'native',
    name_norm TEXT DEFAULT '',
    name_latin TEXT DEFAULT '',
    name_phonetic TEXT DEFAULT '',
    relative_norm TEXT DEFAULT '',
    relative_latin TEXT DEFAULT '',
    relative_phonetic TEXT DEFAULT '',
    epic_norm TEXT DEFAULT '',
    epic_fuzzy TEXT DEFAULT '',
    raw_norm TEXT DEFAULT '',
    raw_latin TEXT DEFAULT '',
    FOREIGN KEY (doc_id) REFERENCES documents(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_voters_doc_id ON voters(doc_id);
CREATE INDEX IF NOT EXISTS idx_voters_epic_norm ON voters(epic_norm);
CREATE INDEX IF NOT EXISTS idx_voters_epic_fuzzy ON voters(epic_fuzzy);
CREATE INDEX IF NOT EXISTS idx_voters_status ON voters(status);
CREATE INDEX IF NOT EXISTS idx_voters_gender ON voters(gender);
CREATE INDEX IF NOT EXISTS idx_voters_house ON voters(doc_id, house_no);
CREATE INDEX IF NOT EXISTS idx_voters_serial ON voters(serial_no);
CREATE INDEX IF NOT EXISTS idx_voters_name_phon ON voters(name_phonetic);
CREATE INDEX IF NOT EXISTS idx_voters_rel_phon ON voters(relative_phonetic);
"""


def get_conn() -> sqlite3.Connection:
    conn = getattr(_LOCAL, "conn", None)
    if conn is None:
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        _LOCAL.conn = conn
    return conn


@contextmanager
def db_tx():
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_db() -> None:
    with db_tx() as conn:
        conn.executescript(SCHEMA_SQL)


def count_documents() -> int:
    conn = get_conn()
    row = conn.execute("SELECT COUNT(*) AS c FROM documents").fetchone()
    return int(row["c"]) if row else 0


def find_document_by_hash(file_hash: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM documents WHERE file_hash = ? LIMIT 1", (file_hash,)).fetchone()
    return _doc_row_to_dict(row) if row else None


def create_document(
    original_filename: str,
    stored_filename: str,
    file_hash: str,
    file_size: int,
) -> int:
    now = datetime.now(timezone.utc).isoformat()
    with db_tx() as conn:
        cur = conn.execute(
            """INSERT INTO documents
               (original_filename, stored_filename, file_hash, file_size, status, progress_msg, uploaded_at)
               VALUES (?, ?, ?, ?, 'processing', 'Starting...', ?)""",
            (original_filename, stored_filename, file_hash, file_size, now),
        )
        return int(cur.lastrowid)


def update_document_progress(doc_id: int, current: int, total: int, msg: str) -> None:
    with db_tx() as conn:
        conn.execute(
            "UPDATE documents SET progress_current=?, progress_total=?, progress_msg=? WHERE id=?",
            (current, total, msg, doc_id),
        )


def mark_document_error(doc_id: int, error_msg: str) -> None:
    with db_tx() as conn:
        conn.execute(
            "UPDATE documents SET status='error', error_msg=?, progress_msg='Failed' WHERE id=?",
            (error_msg, doc_id),
        )


def store_parsed_document(doc_id: int, parsed: Dict[str, Any]) -> None:
    meta = parsed["metadata"]
    stats = parsed["stats"]
    records: List[VoterRecord] = parsed["records"]
    warnings: List[str] = parsed.get("warnings", [])

    with db_tx() as conn:
        conn.execute("DELETE FROM voters WHERE doc_id = ?", (doc_id,))
        conn.executemany(
            """INSERT INTO voters (
                doc_id, page_number, card_index, serial_no, epic_no, voter_name,
                relation_type, relative_name, house_no, age, gender, section_name,
                status, deletion_reason, deletion_confidence, deletion_signals_json,
                raw_text, bbox_x0, bbox_y0, bbox_x1, bbox_y1, extraction_method,
                name_norm, name_latin, name_phonetic,
                relative_norm, relative_latin, relative_phonetic,
                epic_norm, epic_fuzzy, raw_norm, raw_latin
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    doc_id,
                    r.page_number,
                    r.card_index,
                    r.serial_no,
                    r.epic_no,
                    r.voter_name,
                    r.relation_type,
                    r.relative_name,
                    r.house_no,
                    r.age,
                    r.gender,
                    r.section_name,
                    r.status,
                    r.deletion_reason,
                    r.deletion_confidence,
                    json.dumps(r.deletion_signals, ensure_ascii=False),
                    r.raw_text,
                    r.bbox[0],
                    r.bbox[1],
                    r.bbox[2],
                    r.bbox[3],
                    r.extraction_method,
                    r.name_norm,
                    r.name_latin,
                    r.name_phonetic,
                    r.relative_norm,
                    r.relative_latin,
                    r.relative_phonetic,
                    r.epic_norm,
                    r.epic_fuzzy,
                    r.raw_norm,
                    r.raw_latin,
                )
                for r in records
            ],
        )
        conn.execute(
            """UPDATE documents SET
                constituency=?, part_no=?, roll_year=?, is_draft=?,
                page_count=?, total_voters=?, active_voters=?, deleted_voters=?, modified_voters=?,
                pages_native=?, pages_krutidev=?, pages_ocr=?, pages_ocr_needed=?,
                visual_stamps_detected=?, warnings_json=?,
                status='ready', progress_current=?, progress_total=?, progress_msg='Ready', error_msg=''
               WHERE id=?""",
            (
                meta.get("constituency", ""),
                meta.get("part_no", ""),
                meta.get("year", ""),
                1 if meta.get("is_draft") else 0,
                stats.get("total_pages", 0),
                stats.get("total_voters", 0),
                stats.get("active_voters", 0),
                stats.get("deleted_voters", 0),
                stats.get("modified_voters", 0),
                stats.get("pages_native", 0),
                stats.get("pages_krutidev", 0),
                stats.get("pages_ocr", 0),
                stats.get("pages_ocr_needed", 0),
                stats.get("visual_stamps_detected", 0),
                json.dumps(warnings, ensure_ascii=False),
                stats.get("total_pages", 0),
                stats.get("total_pages", 0),
                doc_id,
            ),
        )


def _doc_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["is_draft"] = bool(d.get("is_draft"))
    try:
        d["warnings"] = json.loads(d.pop("warnings_json", "[]") or "[]")
    except Exception:
        d["warnings"] = []
    return d


def voter_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    try:
        d["deletion_signals"] = json.loads(d.pop("deletion_signals_json", "[]") or "[]")
    except Exception:
        d["deletion_signals"] = []
    d["bbox"] = [d.pop("bbox_x0", 0), d.pop("bbox_y0", 0), d.pop("bbox_x1", 0), d.pop("bbox_y1", 0)]
    return d


def list_documents() -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM documents ORDER BY id ASC").fetchall()
    return [_doc_row_to_dict(r) for r in rows]


def get_document(doc_id: int) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    return _doc_row_to_dict(row) if row else None


def delete_document(doc_id: int) -> Optional[str]:
    doc = get_document(doc_id)
    if not doc:
        return None
    with db_tx() as conn:
        conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
    return doc["stored_filename"]


def clear_all_documents() -> List[str]:
    conn = get_conn()
    rows = conn.execute("SELECT stored_filename FROM documents").fetchall()
    files = [r["stored_filename"] for r in rows]
    with db_tx() as conn:
        conn.execute("DELETE FROM voters")
        conn.execute("DELETE FROM documents")
    return files


def get_voter_by_id(voter_id: int) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    row = conn.execute(
        """SELECT v.*, d.original_filename, d.stored_filename, d.part_no, d.constituency
           FROM voters v JOIN documents d ON v.doc_id = d.id
           WHERE v.id = ?""",
        (voter_id,),
    ).fetchone()
    return voter_row_to_dict(row) if row else None


def load_candidate_voters(
    doc_ids: Optional[Iterable[int]] = None,
    status: str = "all",
    gender: str = "all",
    age_min: Optional[int] = None,
    age_max: Optional[int] = None,
) -> List[sqlite3.Row]:
    conn = get_conn()
    clauses: List[str] = ["d.status = 'ready'"]
    params: List[Any] = []

    if doc_ids:
        ids = [int(i) for i in doc_ids]
        placeholders = ",".join("?" for _ in ids)
        clauses.append(f"v.doc_id IN ({placeholders})")
        params.extend(ids)

    if status and status != "all":
        clauses.append("v.status = ?")
        params.append(status)

    if gender and gender != "all":
        clauses.append("v.gender = ?")
        params.append(gender)

    if age_min is not None:
        clauses.append("v.age >= ?")
        params.append(int(age_min))

    if age_max is not None:
        clauses.append("v.age <= ?")
        params.append(int(age_max))

    where_sql = " AND ".join(clauses)
    return conn.execute(
        f"""SELECT v.*, d.original_filename, d.part_no, d.constituency, d.roll_year, d.is_draft
            FROM voters v JOIN documents d ON v.doc_id = d.id
            WHERE {where_sql}""",
        params,
    ).fetchall()


def get_voters_by_ids(voter_ids: Iterable[int]) -> List[Dict[str, Any]]:
    ids = [int(i) for i in voter_ids if i]
    if not ids:
        return []
    conn = get_conn()
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"""SELECT v.*, d.original_filename, d.part_no, d.constituency
            FROM voters v JOIN documents d ON v.doc_id = d.id
            WHERE v.id IN ({placeholders})
            ORDER BY v.doc_id, v.page_number, v.card_index""",
        ids,
    ).fetchall()
    return [voter_row_to_dict(r) for r in rows]


def get_family_members(voter_id: int) -> List[Dict[str, Any]]:
    voter = get_voter_by_id(voter_id)
    if not voter:
        return []
    conn = get_conn()
    house = (voter.get("house_no") or "").strip()
    doc_id = voter["doc_id"]
    if house:
        rows = conn.execute(
            """SELECT v.*, d.original_filename, d.part_no, d.constituency
               FROM voters v JOIN documents d ON v.doc_id = d.id
               WHERE v.doc_id = ? AND v.house_no = ?
               ORDER BY v.page_number, v.card_index""",
            (doc_id, house),
        ).fetchall()
    elif voter.get("relative_phonetic"):
        rows = conn.execute(
            """SELECT v.*, d.original_filename, d.part_no, d.constituency
               FROM voters v JOIN documents d ON v.doc_id = d.id
               WHERE v.doc_id = ? AND v.relative_phonetic = ?
               ORDER BY v.page_number, v.card_index""",
            (doc_id, voter["relative_phonetic"]),
        ).fetchall()
    else:
        return [voter]
    return [voter_row_to_dict(r) for r in rows]


def get_analytics() -> Dict[str, Any]:
    conn = get_conn()
    docs = list_documents()
    summary = conn.execute(
        """SELECT
            COUNT(*) AS total_voters,
            SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) AS active_voters,
            SUM(CASE WHEN status='deleted' THEN 1 ELSE 0 END) AS deleted_voters,
            SUM(CASE WHEN status='modified' THEN 1 ELSE 0 END) AS modified_voters,
            SUM(CASE WHEN gender='पुरुष' THEN 1 ELSE 0 END) AS male_voters,
            SUM(CASE WHEN gender='महिला' THEN 1 ELSE 0 END) AS female_voters,
            SUM(CASE WHEN gender='अन्य' THEN 1 ELSE 0 END) AS other_voters,
            AVG(CASE WHEN age IS NOT NULL THEN age END) AS avg_age
           FROM voters"""
    ).fetchone()

    reason_rows = conn.execute(
        """SELECT deletion_reason, COUNT(*) AS cnt
           FROM voters WHERE status='deleted' AND deletion_reason != ''
           GROUP BY deletion_reason ORDER BY cnt DESC LIMIT 12"""
    ).fetchall()

    age_buckets = conn.execute(
        """SELECT
            SUM(CASE WHEN age BETWEEN 18 AND 25 THEN 1 ELSE 0 END) AS a_18_25,
            SUM(CASE WHEN age BETWEEN 26 AND 35 THEN 1 ELSE 0 END) AS a_26_35,
            SUM(CASE WHEN age BETWEEN 36 AND 45 THEN 1 ELSE 0 END) AS a_36_45,
            SUM(CASE WHEN age BETWEEN 46 AND 60 THEN 1 ELSE 0 END) AS a_46_60,
            SUM(CASE WHEN age >= 61 THEN 1 ELSE 0 END) AS a_61_plus
           FROM voters WHERE age IS NOT NULL"""
    ).fetchone()

    dup_epic_count = conn.execute(
        """SELECT COUNT(*) AS c FROM (
            SELECT epic_norm FROM voters
            WHERE epic_norm != '' AND LENGTH(epic_norm) >= 7
            GROUP BY epic_norm HAVING COUNT(*) > 1
           )"""
    ).fetchone()

    dup_name_count = conn.execute(
        """SELECT COUNT(*) AS c FROM (
            SELECT name_phonetic, relative_phonetic, gender FROM voters
            WHERE name_phonetic != '' AND relative_phonetic != ''
            GROUP BY name_phonetic, relative_phonetic, gender HAVING COUNT(*) > 1
           )"""
    ).fetchone()

    per_pdf_rows = conn.execute(
        """SELECT d.id, d.original_filename, d.part_no, d.constituency, d.page_count,
                  d.total_voters, d.active_voters, d.deleted_voters, d.modified_voters,
                  SUM(CASE WHEN v.gender='पुरुष' THEN 1 ELSE 0 END) AS male_voters,
                  SUM(CASE WHEN v.gender='महिला' THEN 1 ELSE 0 END) AS female_voters
           FROM documents d
           LEFT JOIN voters v ON v.doc_id = d.id
           WHERE d.status = 'ready'
           GROUP BY d.id
           ORDER BY d.deleted_voters DESC, d.original_filename ASC"""
    ).fetchall()
    per_pdf = []
    for pr in per_pdf_rows:
        tv = int(pr["total_voters"] or 0)
        dv = int(pr["deleted_voters"] or 0)
        per_pdf.append({
            "id": int(pr["id"]),
            "filename": pr["original_filename"],
            "part_no": pr["part_no"] or "",
            "constituency": pr["constituency"] or "",
            "page_count": int(pr["page_count"] or 0),
            "total_voters": tv,
            "active_voters": int(pr["active_voters"] or 0),
            "deleted_voters": dv,
            "modified_voters": int(pr["modified_voters"] or 0),
            "deleted_percent": round((dv / tv * 100.0), 1) if tv else 0.0,
            "male_voters": int(pr["male_voters"] or 0),
            "female_voters": int(pr["female_voters"] or 0),
        })

    total_v = int(summary["total_voters"] or 0)
    del_v = int(summary["deleted_voters"] or 0)

    return {
        "total_pdfs": len(docs),
        "ready_pdfs": sum(1 for d in docs if d["status"] == "ready"),
        "processing_pdfs": sum(1 for d in docs if d["status"] == "processing"),
        "ocr_needed_pdfs": sum(1 for d in docs if (d.get("pages_ocr_needed") or 0) > 0),
        "total_voters": total_v,
        "active_voters": int(summary["active_voters"] or 0),
        "deleted_voters": del_v,
        "modified_voters": int(summary["modified_voters"] or 0),
        "deleted_percent": round((del_v / total_v * 100.0), 1) if total_v else 0.0,
        "male_voters": int(summary["male_voters"] or 0),
        "female_voters": int(summary["female_voters"] or 0),
        "other_voters": int(summary["other_voters"] or 0),
        "avg_age": round(float(summary["avg_age"]), 1) if summary["avg_age"] else None,
        "deletion_reasons": [dict(r) for r in reason_rows],
        "per_pdf": per_pdf,
        "age_distribution": {
            "18–25": int(age_buckets["a_18_25"] or 0),
            "26–35": int(age_buckets["a_26_35"] or 0),
            "36–45": int(age_buckets["a_36_45"] or 0),
            "46–60": int(age_buckets["a_46_60"] or 0),
            "61+": int(age_buckets["a_61_plus"] or 0),
        },
        "duplicate_epic_groups": int(dup_epic_count["c"] or 0),
        "duplicate_name_groups": int(dup_name_count["c"] or 0),
    }


def find_duplicates(kind: str = "all", limit: int = 100) -> List[Dict[str, Any]]:
    """Detect probable duplicate voter entries (by EPIC or Name+Relative+Gender)."""
    conn = get_conn()
    groups: List[Dict[str, Any]] = []

    if kind in ("all", "epic"):
        dup_epics = conn.execute(
            """SELECT epic_norm, COUNT(*) AS cnt FROM voters
               WHERE epic_norm != '' AND LENGTH(epic_norm) >= 7
               GROUP BY epic_norm HAVING COUNT(*) > 1
               ORDER BY cnt DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        for row in dup_epics:
            members = conn.execute(
                """SELECT v.*, d.original_filename, d.part_no, d.constituency
                   FROM voters v JOIN documents d ON v.doc_id = d.id
                   WHERE v.epic_norm = ? ORDER BY v.doc_id, v.page_number""",
                (row["epic_norm"],),
            ).fetchall()
            groups.append({
                "type": "EPIC Duplicate",
                "key": row["epic_norm"],
                "count": int(row["cnt"]),
                "records": [voter_row_to_dict(m) for m in members],
            })

    if kind in ("all", "name"):
        remaining = max(0, limit - len(groups))
        if remaining > 0:
            dup_names = conn.execute(
                """SELECT name_phonetic, relative_phonetic, gender, COUNT(*) AS cnt
                   FROM voters
                   WHERE name_phonetic != '' AND relative_phonetic != ''
                   GROUP BY name_phonetic, relative_phonetic, gender
                   HAVING COUNT(*) > 1
                   ORDER BY cnt DESC LIMIT ?""",
                (remaining,),
            ).fetchall()
            seen_epics = {g["key"] for g in groups if g["type"] == "EPIC Duplicate"}
            for row in dup_names:
                members = conn.execute(
                    """SELECT v.*, d.original_filename, d.part_no, d.constituency
                       FROM voters v JOIN documents d ON v.doc_id = d.id
                       WHERE v.name_phonetic = ? AND v.relative_phonetic = ? AND v.gender = ?
                       ORDER BY v.doc_id, v.page_number""",
                    (row["name_phonetic"], row["relative_phonetic"], row["gender"]),
                ).fetchall()
                # Skip if already shown identically under EPIC Duplicate
                epic_set = {m["epic_norm"] for m in members if m["epic_norm"]}
                if len(epic_set) == 1 and next(iter(epic_set)) in seen_epics:
                    continue
                sample = members[0]
                groups.append({
                    "type": "Name + Relative Match",
                    "key": f"{sample['voter_name']} / {sample['relative_name']}",
                    "count": int(row["cnt"]),
                    "records": [voter_row_to_dict(m) for m in members],
                })

    return groups
