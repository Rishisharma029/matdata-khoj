"""Export search results, voter rolls, deleted lists, and bulk reports to Excel/CSV/JSON."""

from __future__ import annotations

import csv
import io
import json
from typing import Any, Dict, List

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

COLUMNS = [
    ("status_label", "Status / स्थिति", 18),
    ("deletion_reason", "Deletion Reason / कारण", 28),
    ("voter_name", "Voter Name / निर्वाचक का नाम", 26),
    ("relation_type", "Relation / संबंध", 12),
    ("relative_name", "Relative Name / पिता-पति-माता", 26),
    ("epic_no", "EPIC No / पहचान पत्र सं.", 18),
    ("house_no", "House No / मकान सं.", 14),
    ("age", "Age / आयु", 10),
    ("gender", "Gender / लिंग", 12),
    ("serial_no", "Serial No / क्र.सं.", 12),
    ("original_filename", "PDF File", 28),
    ("part_no", "Part / भाग", 10),
    ("page_number", "Page / पृष्ठ", 10),
    ("constituency", "Constituency / विधानसभा", 26),
    ("section_name", "Section / अनुभाग", 24),
    ("score", "Match %", 10),
    ("match_type", "Match Type", 18),
]


def _format_status(row: Dict[str, Any]) -> str:
    st = row.get("status", "active")
    if st == "deleted":
        return "DELETED (विलोपित)"
    if st == "modified":
        return "MODIFIED (संशोधित)"
    return "ACTIVE (सक्रिय)"


def export_voters_csv(rows: List[Dict[str, Any]]) -> bytes:
    """Return UTF-8 with BOM CSV so Microsoft Excel opens Hindi Devanagari cleanly."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([label for _, label, _ in COLUMNS])
    for r in rows:
        enriched = dict(r)
        enriched["status_label"] = _format_status(r)
        writer.writerow([enriched.get(k, "") if enriched.get(k) is not None else "" for k, _, _ in COLUMNS])
    return buf.getvalue().encode("utf-8-sig")


def export_voters_json(rows: List[Dict[str, Any]]) -> bytes:
    clean = []
    for r in rows:
        item = dict(r)
        item["status_label"] = _format_status(r)
        clean.append(item)
    return json.dumps(clean, ensure_ascii=False, indent=2).encode("utf-8")


def export_voters_xlsx(rows: List[Dict[str, Any]], sheet_title: str = "Electoral Roll Results") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]

    header_fill = PatternFill(start_color="0F2942", end_color="0F2942", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, name="Nirmala UI", size=11)
    deleted_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    deleted_font = Font(color="991B1B", bold=True, name="Nirmala UI", size=10)
    modified_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    normal_font = Font(name="Nirmala UI", size=10)

    for col_idx, (_, label, width) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=label)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width
    ws.row_dimensions[1].height = 28

    for row_idx, r in enumerate(rows, start=2):
        enriched = dict(r)
        enriched["status_label"] = _format_status(r)
        st = r.get("status", "active")
        for col_idx, (key, _, _) in enumerate(COLUMNS, start=1):
            val = enriched.get(key, "")
            if val is None:
                val = ""
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.alignment = Alignment(vertical="center", wrap_text=False)
            if st == "deleted":
                cell.fill = deleted_fill
                cell.font = deleted_font if col_idx in (1, 2, 3) else normal_font
            elif st == "modified":
                cell.fill = modified_fill
                cell.font = normal_font
            else:
                cell.font = normal_font

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{openpyxl.utils.get_column_letter(len(COLUMNS))}{max(1, len(rows) + 1)}"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_bulk_xlsx(bulk_result: Dict[str, Any]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Bulk Search Report"

    headers = [
        ("Query / खोजा गया नाम-EPIC", 26),
        ("Relative Filter", 20),
        ("Outcome / परिणाम", 20),
        ("Matches", 10),
        ("Deleted Count", 14),
        ("Top Match Name", 24),
        ("Top Match Status", 20),
        ("Deletion Reason", 24),
        ("Top Match Relative", 24),
        ("EPIC No", 18),
        ("House No", 12),
        ("Age/Gender", 14),
        ("PDF File", 26),
        ("Page", 8),
    ]
    h_fill = PatternFill(start_color="0F2942", end_color="0F2942", fill_type="solid")
    h_font = Font(color="FFFFFF", bold=True, name="Nirmala UI", size=11)
    del_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    ok_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    miss_fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    both_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    n_font = Font(name="Nirmala UI", size=10)

    for ci, (label, w) in enumerate(headers, start=1):
        c = ws.cell(row=1, column=ci, value=label)
        c.fill = h_fill
        c.font = h_font
        c.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[openpyxl.utils.get_column_letter(ci)].width = w
    ws.row_dimensions[1].height = 26

    for ri, item in enumerate(bulk_result.get("items", []), start=2):
        top = (item.get("top_matches") or [{}])[0]
        outcome = item.get("outcome", "NOT_FOUND")
        fill = {
            "FOUND_DELETED": del_fill,
            "FOUND_ACTIVE": ok_fill,
            "FOUND_BOTH": both_fill,
        }.get(outcome, miss_fill)

        ag = f"{top.get('age', '')} / {top.get('gender', '')}".strip(" /")
        vals = [
            item.get("query", ""),
            item.get("relative", ""),
            outcome,
            item.get("match_count", 0),
            item.get("deleted_count", 0),
            top.get("voter_name", ""),
            _format_status(top) if top else "",
            top.get("deletion_reason", ""),
            top.get("relative_name", ""),
            top.get("epic_no", ""),
            top.get("house_no", ""),
            ag,
            top.get("original_filename", ""),
            top.get("page_number", ""),
        ]
        for ci, v in enumerate(vals, start=1):
            cell = ws.cell(row=ri, column=ci, value=v)
            cell.fill = fill
            cell.font = n_font

    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
