"""Generate realistic Indian Hindi Draft Electoral Roll PDFs for testing & demo.

Uses Windows Nirmala UI Devanagari font so Hindi text renders cleanly in real 3x10/3x4
electoral card grids, including:
  - Active voters (Hindi Devanagari names + relative names + EPIC + House No + Age + Gender)
  - DELETED voters stamped with text "DELETED", Hindi "विलोपित", rotated red diagonal watermark,
    ECI codes (E=Expired, S=Shifted, R=Repeated), and diagonal strikethrough vector X!
  - Modified voter marked with "#"
  - Duplicate EPIC across two parts to verify duplicate detection!
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import fitz  # PyMuPDF

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\Nirmala.ttc",
    r"C:\Windows\Fonts\mangal.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansDevanagari-Regular.ttf",
    "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
    "/System/Library/Fonts/Kohinoor.ttc",
]


def find_devanagari_font() -> str | None:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def _build_roll_pdf(
    out_path: Path,
    constituency: str,
    part_no: str,
    section_name: str,
    voters: List[Dict[str, Any]],
) -> Path:
    font_path = find_devanagari_font()
    if not font_path:
        raise FileNotFoundError(
            "No Devanagari TTF/TTC font found on this system. Install Noto Sans Devanagari "
            "or use the pre-generated fixtures in tests/samples/."
        )
    doc = fitz.open()
    page_w, page_h = 595, 842  # A4 portrait

    # ---- Page 1: Cover Sheet ----
    cover = doc.new_page(width=page_w, height=page_h)
    cover.insert_font(fontname="nirmala", fontfile=font_path)
    cover.insert_text((45, 90), "प्रारूप मतदाता सूची - 2026 (Draft Electoral Roll)", fontname="nirmala", fontsize=19, color=(0.06, 0.16, 0.26))
    cover.insert_text((45, 130), f"विधानसभा क्षेत्र की संख्या व नाम : {constituency}", fontname="nirmala", fontsize=13)
    cover.insert_text((45, 160), f"भाग संख्या : {part_no}", fontname="nirmala", fontsize=13)
    cover.insert_text((45, 190), f"अनुभाग की संख्या और नाम : {section_name}", fontname="nirmala", fontsize=12)
    cover.insert_text((45, 230), f"कुल निर्वाचक : {len(voters)}", fontname="nirmala", fontsize=12)

    # ---- Voter Grid Pages (3 cols x 6 rows = 18 cards/page) ----
    cols, rows = 3, 6
    margin_x, top_y, gap_x, gap_y = 20, 62, 8, 10
    card_w = (page_w - 2 * margin_x - (cols - 1) * gap_x) / cols
    card_h = (page_h - top_y - 36 - (rows - 1) * gap_y) / rows
    per_page = cols * rows

    for page_start in range(0, len(voters), per_page):
        chunk = voters[page_start : page_start + per_page]
        page = doc.new_page(width=page_w, height=page_h)
        page.insert_font(fontname="nirmala", fontfile=font_path)

        # Page header
        page.insert_text((margin_x, 28), f"विधानसभा क्षेत्र: {constituency}   |   भाग संख्या: {part_no}", fontname="nirmala", fontsize=10, color=(0.15, 0.2, 0.3))
        page.insert_text((margin_x, 46), f"अनुभाग की संख्या और नाम: {section_name}", fontname="nirmala", fontsize=9.5, color=(0.25, 0.3, 0.4))

        for idx, v in enumerate(chunk):
            r = idx // cols
            c = idx % cols
            x0 = margin_x + c * (card_w + gap_x)
            y0 = top_y + r * (card_h + gap_y)
            x1 = x0 + card_w
            y1 = y0 + card_h

            # Card border rectangle
            page.draw_rect(fitz.Rect(x0, y0, x1, y1), color=(0.25, 0.3, 0.38), width=0.9)

            # Photo box on right
            px0 = x1 - 46
            page.draw_rect(fitz.Rect(px0, y0 + 24, x1 - 6, y1 - 12), color=(0.55, 0.6, 0.68), width=0.6)
            page.insert_text((px0 + 4, y0 + 62), "फोटो", fontname="nirmala", fontsize=7.5, color=(0.45, 0.5, 0.58))
            page.insert_text((px0 + 3, y0 + 73), "उपलब्ध", fontname="nirmala", fontsize=7.5, color=(0.45, 0.5, 0.58))

            # Top row: Serial (+ optional ECI code prefix) and EPIC
            prefix = f"{v.get('prefix', '')} ".strip()
            ser_label = f"{prefix} {v['serial']}" if prefix else str(v["serial"])
            page.insert_text((x0 + 6, y0 + 15), ser_label, fontname="nirmala", fontsize=9.5, color=(0.1, 0.1, 0.1))
            page.insert_text((x0 + card_w * 0.44, y0 + 15), v["epic"], fontname="helv", fontsize=8.5, color=(0.05, 0.18, 0.4))

            # Fields
            page.insert_text((x0 + 6, y0 + 35), f"निर्वाचक का नाम : {v['name']}", fontname="nirmala", fontsize=8.5)
            page.insert_text((x0 + 6, y0 + 52), f"{v['rel_type']} का नाम : {v['rel_name']}", fontname="nirmala", fontsize=8.2)
            page.insert_text((x0 + 6, y0 + 69), f"मकान संख्या : {v['house']}", fontname="nirmala", fontsize=8.2)
            page.insert_text((x0 + 6, y0 + 86), f"उम्र : {v['age']}   लिंग : {v['gender']}", fontname="nirmala", fontsize=8.2)

            # Deletion stamp variations
            stamp = v.get("stamp")
            if stamp == "text_deleted":
                page.insert_text((x0 + 18, y1 - 8), "DELETED", fontname="helv", fontsize=11, color=(0.82, 0.08, 0.08))
            elif stamp == "hindi_deleted":
                page.insert_text((x0 + 22, y1 - 8), "विलोपित", fontname="nirmala", fontsize=10.5, color=(0.82, 0.08, 0.08))
            elif stamp == "rotated_watermark":
                # Diagonal rotated DELETED watermark across card
                p_center = fitz.Point(x0 + 26, y0 + 78)
                page.insert_text(
                    p_center,
                    "DELETED",
                    fontname="helv",
                    fontsize=20,
                    color=(0.85, 0.1, 0.1),
                    morph=(p_center, fitz.Matrix(-26)),
                )
            elif stamp == "vector_cross":
                page.draw_line(fitz.Point(x0 + 8, y0 + 22), fitz.Point(x1 - 50, y1 - 8), color=(0.82, 0.1, 0.1), width=1.4)
                page.draw_line(fitz.Point(x0 + 8, y1 - 8), fitz.Point(x1 - 50, y0 + 22), color=(0.82, 0.1, 0.1), width=1.4)
            elif stamp == "red_visual_only":
                # Drawn red translucent box + thick red diagonal strokes (no text keyword!)
                page.draw_rect(fitz.Rect(x0 + 16, y0 + 38, x0 + 96, y0 + 72), color=(0.88, 0.12, 0.12), width=2.2)
                page.draw_line(fitz.Point(x0 + 16, y0 + 38), fitz.Point(x0 + 96, y0 + 72), color=(0.88, 0.12, 0.12), width=2.0)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    doc.close()
    return out_path


def generate_samples(out_dir: Path) -> List[Path]:
    part1_voters = [
        {"serial": 1, "epic": "UPX1234561", "name": "रमेश कुमार शर्मा", "rel_type": "पिता", "rel_name": "मोहन लाल शर्मा", "house": "12", "age": 42, "gender": "पुरुष"},
        {"serial": 2, "epic": "UPX1234562", "name": "सुनीता शर्मा", "rel_type": "पति", "rel_name": "रमेश कुमार शर्मा", "house": "12", "age": 38, "gender": "महिला"},
        {"serial": 3, "epic": "UPX1234563", "name": "विकास वर्मा", "rel_type": "पिता", "rel_name": "राजेश वर्मा", "house": "15/A", "age": 26, "gender": "पुरुष", "stamp": "rotated_watermark"},
        {"serial": 4, "epic": "UPX1234564", "name": "पूजा देवी", "rel_type": "पति", "rel_name": "अनिल यादव", "house": "20", "age": 31, "gender": "महिला"},
        {"serial": 5, "epic": "UPX1234565", "name": "राजेन्द्र सिंह", "rel_type": "पिता", "rel_name": "सत्यपाल सिंह", "house": "24", "age": 67, "gender": "पुरुष", "prefix": "E", "stamp": "hindi_deleted"},
        {"serial": 6, "epic": "UPX1234566", "name": "दीपक मिश्रा", "rel_type": "पिता", "rel_name": "सुरेश मिश्रा", "house": "27", "age": 29, "gender": "पुरुष", "prefix": "S", "stamp": "text_deleted"},
        {"serial": 7, "epic": "UPX1234567", "name": "अनिता गुप्ता", "rel_type": "पति", "rel_name": "संजय गुप्ता", "house": "30", "age": 45, "gender": "महिला", "prefix": "#"},
        {"serial": 8, "epic": "UPX1234568", "name": "मोहम्मद अंसारी", "rel_type": "पिता", "rel_name": "अब्दुल करीम", "house": "32", "age": 51, "gender": "पुरुष"},
        {"serial": 9, "epic": "UPX1234569", "name": "कविता तिवारी", "rel_type": "पिता", "rel_name": "राम प्रकाश तिवारी", "house": "35", "age": 23, "gender": "महिला", "stamp": "vector_cross"},
        {"serial": 10, "epic": "UPX1234570", "name": "संतोष कुमार", "rel_type": "पिता", "rel_name": "हरिश्चंद्र", "house": "41", "age": 36, "gender": "पुरुष"},
        {"serial": 11, "epic": "UPX1234571", "name": "गीता पांडेय", "rel_type": "पति", "rel_name": "विजय पांडेय", "house": "44", "age": 49, "gender": "महिला", "stamp": "red_visual_only"},
        {"serial": 12, "epic": "UPX1234572", "name": "अमित कुमार शर्मा", "rel_type": "पिता", "rel_name": "रमेश कुमार शर्मा", "house": "12", "age": 20, "gender": "पुरुष"},
    ]

    part2_voters = [
        {"serial": 1, "epic": "UPX2234501", "name": "रमेश यादव", "rel_type": "पिता", "rel_name": "रामस्वरूप यादव", "house": "5", "age": 48, "gender": "पुरुष"},
        {"serial": 2, "epic": "UPX2234502", "name": "सीमा मौर्य", "rel_type": "पति", "rel_name": "धर्मेन्द्र मौर्य", "house": "8", "age": 34, "gender": "महिला"},
        {"serial": 3, "epic": "UPX1234561", "name": "रमेश कुमार शर्मा", "rel_type": "पिता", "rel_name": "मोहन लाल शर्मा", "house": "19", "age": 42, "gender": "पुरुष", "prefix": "R", "stamp": "text_deleted"},
        {"serial": 4, "epic": "UPX2234504", "name": "प्रिया सिंह", "rel_type": "पिता", "rel_name": "अशोक सिंह", "house": "14", "age": 22, "gender": "महिला"},
        {"serial": 5, "epic": "UPX2234505", "name": "विष्णु दत्त", "rel_type": "पिता", "rel_name": "किशन दत्त", "house": "22", "age": 55, "gender": "पुरुष"},
        {"serial": 6, "epic": "UPX2234506", "name": "किरण देवी", "rel_type": "पति", "rel_name": "नवीन कुमार", "house": "25", "age": 39, "gender": "महिला", "stamp": "rotated_watermark"},
    ]

    p1 = _build_roll_pdf(
        out_dir / "draft_roll_part_101.pdf",
        constituency="174 - लखनऊ मध्य",
        part_no="101",
        section_name="1 - गांधी नगर मोहल्ला",
        voters=part1_voters,
    )
    p2 = _build_roll_pdf(
        out_dir / "draft_roll_part_102.pdf",
        constituency="174 - लखनऊ मध्य",
        part_no="102",
        section_name="2 - विवेकानंद मार्ग",
        voters=part2_voters,
    )
    return [p1, p2]


if __name__ == "__main__":
    sample_dir = Path(__file__).resolve().parent / "samples"
    paths = generate_samples(sample_dir)
    for p in paths:
        print(f"Generated: {p}")
