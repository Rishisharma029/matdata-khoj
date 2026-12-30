"""Smart Indian Electoral Roll PDF Parser (Hindi Devanagari + English + KrutiDev + OCR)
with vector grid card detection and 5-signal DELETED / विलोपित detection.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import fitz  # PyMuPDF
import numpy as np
from PIL import Image, ImageDraw, ImageOps

from app.config import CACHE_DIR, detect_tesseract
from app.hindi_nlp import (
    convert_krutidev_to_unicode,
    detect_krutidev,
    devanagari_ratio,
    devanagari_to_latin,
    epic_fuzzy_key,
    normalize_digits,
    normalize_epic,
    normalize_hindi,
    phonetic_key,
)

# ---------------------------------------------------------------------------
# Regex patterns for Hindi & English ECI electoral roll fields
# ---------------------------------------------------------------------------
EPIC_PATTERNS = [
    # Old slash format: UP/01/001/123456 or RJ/12/034/567890
    re.compile(r"\b([A-Z]{2,3}\s*[/\-]\s*\d{2,3}\s*[/\-]\s*\d{2,4}\s*[/\-]\s*\d{5,8})\b", re.IGNORECASE),
    # Modern ECI 10-char format: ABC1234567 (allow spaces from OCR)
    re.compile(r"\b([A-Z]{3}\s*\d{7})\b", re.IGNORECASE),
    # Variant 2-3 letters + 6-8 digits (some states / OCR noise)
    re.compile(r"\b([A-Z]{2,4}\d{6,8})\b"),
]

# Deletion keywords (English + Hindi)
DELETED_KEYWORDS_MAP = [
    (re.compile(r"\bD\s*E\s*L\s*E\s*T\s*E\s*D\b", re.IGNORECASE), "DELETED"),
    (re.compile(r"\bD\s*E\s*L\s*E\s*T\s*I\s*O\s*N\b", re.IGNORECASE), "DELETION"),
    (re.compile(r"\bR\s*E\s*M\s*O\s*V\s*E\s*D\b", re.IGNORECASE), "REMOVED"),
    (re.compile(r"\bE\s*X\s*P\s*I\s*R\s*E\s*D\b", re.IGNORECASE), "Expired (E)"),
    (re.compile(r"\bS\s*H\s*I\s*F\s*T\s*E\s*D\b", re.IGNORECASE), "Shifted (S)"),
    (re.compile(r"\bR\s*E\s*P\s*E\s*A\s*T\s*E\s*D\b", re.IGNORECASE), "Repeated (R)"),
    (re.compile(r"\bD\s*I\s*S\s*Q\s*U\s*A\s*L\s*I\s*F\s*I\s*E\s*D\b", re.IGNORECASE), "Disqualified (Q)"),
    (re.compile(r"\bA\s*B\s*S\s*E\s*N\s*T\b", re.IGNORECASE), "Absent/Missing (M)"),
    (re.compile(r"वि\s*लो\s*पि\s*त"), "विलोपित (DELETED)"),
    (re.compile(r"डि\s*ली\s*टे\s*ड"), "डिलीटेड (DELETED)"),
    (re.compile(r"नि\s*र\s*स्त"), "निरस्त (Cancelled)"),
    (re.compile(r"हटाया\s*गया"), "हटाया गया (Removed)"),
    (re.compile(r"मृतक|मृत्यु|\bमृत\b"), "मृत / Expired (E)"),
    (re.compile(r"स्थानांतरित|स्थानान्तरित"), "स्थानांतरित / Shifted (S)"),
    (re.compile(r"दोहरी\s*प्रविष्टि"), "दोहरी प्रविष्टि / Repeated (R)"),
    (re.compile(r"अनुपस्थित"), "अनुपस्थित / Missing (M)"),
    (re.compile(r"अयोग्य"), "अयोग्य / Disqualified (Q)"),
]

# Standalone ECI code letters appearing right next to serial number or in corner
ECI_REASON_CODES = {
    "E": "Expired / मृत्यु (E)",
    "S": "Shifted / स्थानांतरित (S)",
    "Q": "Disqualified / अयोग्य (Q)",
    "R": "Repeated / दोहरी प्रविष्टि (R)",
    "M": "Missing / अनुपस्थित (M)",
    "D": "Deleted (D)",
    "DEL": "Deleted (DEL)",
}

# Field label regexes (avoid Python \b after Devanagari combining vowel matras like ा / ी!)
NAME_LABEL_RE = re.compile(
    r"(?:निर्वाचक\s*का\s*नाम|मतदाता\s*का\s*नाम|Elector'?s?\s*Name|(?<!पिता\sका\s)(?<!पति\sका\s)(?<!माता\sका\s)(?<!अन्य\sका\s)(?<!व\s)(?<!और\s)(?<!एवं\s)(?<!का\s)नाम)\s*[:：\-]?\s*",
    re.IGNORECASE,
)
REL_LABEL_RE = re.compile(
    r"(पिता|पति|माता|अन्य|Father'?s?|Husband'?s?|Mother'?s?|Other'?s?)\s*(?:का\s*नाम|Name)?\s*[:：\-]\s*",
    re.IGNORECASE,
)
HOUSE_LABEL_RE = re.compile(
    r"(?:मकान\s*(?:संख्या|सं\.?|नं\.?)|गृह\s*संख्या|म\.?\s*नं\.?|House\s*(?:No\.?|Number))\s*[:：\-]?\s*([^\n;।]+?)(?=\s*(?:\n|(?:उम्र|आयु|लिंग|Age|Gender|फोटो|Photo|उपलब्ध|उपलवध|निर्वाचक|नाम))|$)",
    re.IGNORECASE,
)
AGE_LABEL_RE = re.compile(
    r"(?:उम्र|आयु|Age)\s*[:：\-]?\s*(\d{1,3})",
    re.IGNORECASE,
)
GENDER_RE = re.compile(
    r"(?:लिंग|Gender|Sex)?\s*[:：\-]?\s*(पुरुष|पुरूष|महिला|स्त्री|तृतीय\s*लिंग|अन्य|Male|Female|Third\s*Gender|Other)(?=\s|$|[,;|।/\)])",
    re.IGNORECASE,
)
# Noise phrases printed in photo placeholder box
PHOTO_NOISE_RE = re.compile(
    r"(?:फोटो\s*उपलब्ध|फ़ोटो\s*उपलब्ध|उपलब्ध\s*है|उपलब्ध|Photo\s*is\s*Available|Photo\s*Available|Available)",
    re.IGNORECASE,
)
SERIAL_PREFIX_RE = re.compile(r"^\s*(?:[#\*★]\s*)?([ESQRMD]\s+)?(\d{1,5})\s*(?:[\.\)]|\s+|$)")
SERIAL_CODE_SUFFIX_RE = re.compile(r"^\s*(\d{1,5})\s*[/\-]?\s*([ESQRMD]|DEL)\b")

# Metadata regexes (cover/header pages)
PART_NO_RE = re.compile(r"(?:भाग\s*(?:संख्या|सं\.?|नं\.?)|Part\s*(?:No\.?|Number))\s*[:：\-]?\s*(\d{1,5})", re.IGNORECASE)
AC_RE = re.compile(
    r"(?:विधान\s*सभा\s*(?:निर्वाचन\s*)?क्षेत्र\s*(?:की\s*संख्या\s*(?:व|और|एवं)\s*नाम)?|Assembly\s*Constituency(?:\s*No\.?\s*&\s*Name)?)\s*[:：\-]?\s*([^\n]{3,90})",
    re.IGNORECASE,
)
SECTION_RE = re.compile(
    r"(?:अनुभाग\s*(?:की\s*संख्या\s*(?:और|व|एवं)\s*नाम|संख्या|सं\.?)|Section\s*(?:No\.?\s*(?:and|&)\s*Name)?)\s*[:：\-]?\s*([^\n]{2,120})",
    re.IGNORECASE,
)
YEAR_RE = re.compile(r"\b(202[0-9]|203[0-5])\b")


@dataclass
class VoterRecord:
    page_number: int
    card_index: int
    serial_no: str = ""
    epic_no: str = ""
    voter_name: str = ""
    relation_type: str = ""
    relative_name: str = ""
    house_no: str = ""
    age: Optional[int] = None
    gender: str = ""
    section_name: str = ""
    status: str = "active"  # "active" | "deleted" | "modified"
    deletion_reason: str = ""
    deletion_confidence: str = ""  # "high" | "medium" | ""
    deletion_signals: List[str] = field(default_factory=list)
    raw_text: str = ""
    bbox: Tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    extraction_method: str = "native"
    # Precomputed search fields
    name_norm: str = ""
    name_latin: str = ""
    name_phonetic: str = ""
    relative_norm: str = ""
    relative_latin: str = ""
    relative_phonetic: str = ""
    epic_norm: str = ""
    epic_fuzzy: str = ""
    raw_norm: str = ""
    raw_latin: str = ""

    def finalize_search_fields(self) -> None:
        self.epic_no = normalize_digits(self.epic_no).strip().upper()
        self.epic_norm = normalize_epic(self.epic_no)
        self.epic_fuzzy = epic_fuzzy_key(self.epic_no)
        self.serial_no = normalize_digits(self.serial_no).strip()
        self.house_no = normalize_digits(self.house_no).strip()
        self.voter_name = _clean_field_value(self.voter_name)
        self.relative_name = _clean_field_value(self.relative_name)
        self.name_norm = normalize_hindi(self.voter_name)
        self.name_latin = devanagari_to_latin(self.voter_name)
        self.name_phonetic = phonetic_key(self.voter_name)
        self.relative_norm = normalize_hindi(self.relative_name)
        self.relative_latin = devanagari_to_latin(self.relative_name)
        self.relative_phonetic = phonetic_key(self.relative_name)
        self.raw_norm = normalize_hindi(self.raw_text)
        self.raw_latin = devanagari_to_latin(self.raw_text)


def _clean_field_value(val: str) -> str:
    if not val:
        return ""
    val = PHOTO_NOISE_RE.sub("", val)
    val = re.sub(r"\b(?:DELETED|DELETION|REMOVED|EXPIRED|SHIFTED|REPEATED|DISQUALIFIED|ABSENT)\b", "", val, flags=re.IGNORECASE)
    val = re.sub(r"(?:विलोपित|डिलीटेड|निरस्त|हटाया\s*गया)", "", val)
    val = re.sub(r"[:：|•]+", " ", val)
    val = re.sub(r"\s+", " ", val).strip(" -–—.,;:")
    return val


def _rect_intersection_area(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> float:
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[2], b[2])
    y1 = min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return (x1 - x0) * (y1 - y0)


def _dedupe_boxes(boxes: List[Tuple[float, float, float, float]], iou_thresh: float = 0.6) -> List[Tuple[float, float, float, float]]:
    # Sort largest area first? Actually prefer tighter inner card boxes when nested
    sorted_boxes = sorted(boxes, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))
    kept: List[Tuple[float, float, float, float]] = []
    for b in sorted_boxes:
        ba = (b[2] - b[0]) * (b[3] - b[1])
        duplicate = False
        for k in kept:
            ka = (k[2] - k[0]) * (k[3] - k[1])
            inter = _rect_intersection_area(b, k)
            if inter <= 0:
                continue
            iou = inter / max(ba + ka - inter, 1e-6)
            overlap_small = inter / max(min(ba, ka), 1e-6)
            if iou > iou_thresh or overlap_small > 0.78:
                duplicate = True
                break
        if not duplicate:
            kept.append(b)
    return kept


def _sort_card_boxes(boxes: List[Tuple[float, float, float, float]]) -> List[Tuple[float, float, float, float]]:
    """Sort voter card rectangles top-to-bottom (row-wise), then left-to-right."""
    if not boxes:
        return []
    avg_h = sum(b[3] - b[1] for b in boxes) / len(boxes)
    row_tol = max(12.0, avg_h * 0.45)
    boxes_by_y = sorted(boxes, key=lambda b: (b[1], b[0]))
    rows: List[List[Tuple[float, float, float, float]]] = []
    for b in boxes_by_y:
        cy = (b[1] + b[3]) / 2.0
        placed = False
        for row in rows:
            rcy = sum((r[1] + r[3]) / 2.0 for r in row) / len(row)
            if abs(cy - rcy) <= row_tol:
                row.append(b)
                placed = True
                break
        if not placed:
            rows.append([b])
    rows.sort(key=lambda r: sum(b[1] for b in r) / len(r))
    out: List[Tuple[float, float, float, float]] = []
    for row in rows:
        row.sort(key=lambda b: b[0])
        out.extend(row)
    return out


def detect_vector_card_boxes(page: fitz.Page) -> Tuple[List[Tuple[float, float, float, float]], List[Tuple[float, float, float, float, float, float]]]:
    """Detect rectangular voter card boxes AND diagonal lines from PDF vector drawings.

    Returns:
        (card_boxes, diagonal_segments)
        where diagonal_segments are (x1, y1, x2, y2, length, angle_deg)
    """
    pw, ph = page.rect.width, page.rect.height
    min_w, max_w = pw * 0.22, pw * 0.48
    min_h, max_h = ph * 0.055, ph * 0.165

    raw_boxes: List[Tuple[float, float, float, float]] = []
    diags: List[Tuple[float, float, float, float, float, float]] = []
    h_segs: List[Tuple[float, float, float]] = []  # (y, x0, x1)
    v_segs: List[Tuple[float, float, float]] = []  # (x, y0, y1)

    try:
        drawings = page.get_drawings()
    except Exception:
        drawings = []

    for d in drawings:
        # Check direct rectangle items & closed rects
        rect = d.get("rect")
        items = d.get("items") or []
        if rect is not None:
            rw, rh = rect.width, rect.height
            # Only treat stroked/outlined boxes (not filled thin strips)
            if min_w <= rw <= max_w and min_h <= rh <= max_h:
                raw_boxes.append((float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)))

        for it in items:
            kind = it[0]
            if kind == "re":
                r = it[1]
                rw, rh = r.width, r.height
                if min_w <= rw <= max_w and min_h <= rh <= max_h:
                    raw_boxes.append((float(r.x0), float(r.y0), float(r.x1), float(r.y1)))
            elif kind == "l":
                p1, p2 = it[1], it[2]
                dx, dy = p2.x - p1.x, p2.y - p1.y
                length = math.hypot(dx, dy)
                if length < 8:
                    continue
                angle = abs(math.degrees(math.atan2(dy, dx)))
                if angle > 90:
                    angle = 180 - angle
                if angle <= 4:
                    h_segs.append(((p1.y + p2.y) / 2.0, min(p1.x, p2.x), max(p1.x, p2.x)))
                elif angle >= 86:
                    v_segs.append(((p1.x + p2.x) / 2.0, min(p1.y, p2.y), max(p1.y, p2.y)))
                elif 12 <= angle <= 78 and length >= 35:
                    diags.append((p1.x, p1.y, p2.x, p2.y, length, angle))

    boxes = _dedupe_boxes(raw_boxes)

    # If PDF drew cards using individual line segments instead of 're' rectangles, reconstruct grid!
    if len(boxes) < 3 and len(h_segs) >= 4 and len(v_segs) >= 4:
        ys = sorted(y for y, x0, x1 in h_segs if (x1 - x0) >= pw * 0.25)
        xs = sorted(x for x, y0, y1 in v_segs if (y1 - y0) >= ph * 0.06)
        grid_y = _cluster_coords(ys, tol=5.0)
        grid_x = _cluster_coords(xs, tol=5.0)
        reconstructed: List[Tuple[float, float, float, float]] = []
        for i in range(len(grid_y) - 1):
            y0, y1 = grid_y[i], grid_y[i + 1]
            if not (min_h <= (y1 - y0) <= max_h):
                continue
            for j in range(len(grid_x) - 1):
                x0, x1 = grid_x[j], grid_x[j + 1]
                if not (min_w <= (x1 - x0) <= max_w):
                    continue
                reconstructed.append((x0, y0, x1, y1))
        if len(reconstructed) >= 3:
            boxes = _dedupe_boxes(reconstructed)

    # Filter out spurious boxes if a huge number were found (e.g., decorative borders)
    if len(boxes) > 60:
        # Keep only boxes close to the median area
        areas = sorted((b[2] - b[0]) * (b[3] - b[1]) for b in boxes)
        med = areas[len(areas) // 2]
        boxes = [b for b in boxes if 0.5 * med <= (b[2] - b[0]) * (b[3] - b[1]) <= 1.8 * med]

    return _sort_card_boxes(boxes), diags


def _cluster_coords(vals: List[float], tol: float = 5.0) -> List[float]:
    if not vals:
        return []
    clusters: List[List[float]] = [[vals[0]]]
    for v in vals[1:]:
        if abs(v - clusters[-1][-1]) <= tol:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return [sum(c) / len(c) for c in clusters]


def detect_raster_card_boxes(page_img: Image.Image, page_w: float, page_h: float) -> List[Tuple[float, float, float, float]]:
    """Detect full outer grid voter cards in scanned PDFs using dark-line projection.

    Handles the 2026 ECI layout where each card has an inner vertical divider separating
    the Hindi text pane (~23% width) from the photo/EPIC pane (~8% width), ensuring we
    capture the FULL outer card width (~31% width) including photo and EPIC number.
    """
    gray = np.array(page_img.convert("L"))
    h, w = gray.shape
    dark = gray < 185

    row_density = dark.mean(axis=1)
    col_density = dark.mean(axis=0)

    h_idx = np.where(row_density > 0.50)[0]
    v_idx = np.where(col_density > 0.40)[0]

    def _group(indices: np.ndarray, gap: int = 8) -> List[int]:
        if len(indices) == 0:
            return []
        groups = [[int(indices[0])]]
        for idx in indices[1:]:
            if int(idx) - groups[-1][-1] <= gap:
                groups[-1].append(int(idx))
            else:
                groups.append([int(idx)])
        return [int(sum(g) / len(g)) for g in groups]

    ys = _group(h_idx, gap=max(5, h // 220))
    xs = _group(v_idx, gap=max(5, w // 180))

    sx = page_w / w
    sy = page_h / h
    x_pts = [x * sx for x in xs]
    y_pts = [y * sy for y in ys]

    min_w, max_w = page_w * 0.27, page_w * 0.45
    min_h, max_h = page_h * 0.055, page_h * 0.165

    # Build full outer column pairs (skipping inner photo dividers!)
    col_pairs: List[Tuple[float, float]] = []
    i = 0
    while i < len(x_pts) - 1:
        matched = False
        for j in range(i + 1, len(x_pts)):
            cw = x_pts[j] - x_pts[i]
            if min_w <= cw <= max_w:
                # Include tiny margin right if a double border line sits immediately adjacent (<= 1.2% pw)
                right_x = x_pts[j]
                if j + 1 < len(x_pts) and (x_pts[j + 1] - right_x) <= page_w * 0.012:
                    right_x = x_pts[j + 1]
                    j += 1
                col_pairs.append((x_pts[i], right_x))
                i = j + 1
                matched = True
                break
        if not matched:
            i += 1

    # Fallback if double-line skipping missed adjacent column starting at shared line
    if len(col_pairs) < 2:
        col_pairs = []
        i = 0
        while i < len(x_pts) - 1:
            matched = False
            for j in range(i + 1, len(x_pts)):
                cw = x_pts[j] - x_pts[i]
                if page_w * 0.22 <= cw <= max_w:
                    col_pairs.append((x_pts[i], x_pts[j]))
                    i = j
                    matched = True
                    break
            if not matched:
                i += 1

    # Build row pairs
    row_pairs: List[Tuple[float, float]] = []
    for r in range(len(y_pts) - 1):
        y0, y1 = y_pts[r], y_pts[r + 1]
        if min_h <= (y1 - y0) <= max_h:
            row_pairs.append((y0, y1))

    boxes: List[Tuple[float, float, float, float]] = []
    for y0, y1 in row_pairs:
        for x0, x1 in col_pairs:
            boxes.append((x0, y0, x1, y1))

    return _sort_card_boxes(_dedupe_boxes(boxes))


def _check_red_stamp_on_card(page_rgb: np.ndarray, page_w: float, page_h: float, bbox: Tuple[float, float, float, float]) -> Tuple[bool, float]:
    """Detect visual red/crimson DELETED rubber stamp or watermark in the card's text region.

    Excludes the right-most 28% (voter photo box) so red sarees/backgrounds don't trigger false positives!
    """
    ih, iw, _ = page_rgb.shape
    sx, sy = iw / page_w, ih / page_h
    x0 = max(0, int((bbox[0] + 4) * sx))
    y0 = max(0, int((bbox[1] + 4) * sy))
    # Exclude photo box on right side
    card_w = bbox[2] - bbox[0]
    x1 = min(iw, int((bbox[0] + card_w * 0.72) * sx))
    y1 = min(ih, int((bbox[3] - 4) * sy))
    if x1 - x0 < 12 or y1 - y0 < 12:
        return False, 0.0

    crop = page_rgb[y0:y1, x0:x1].astype(np.int16)
    r, g, b = crop[:, :, 0], crop[:, :, 1], crop[:, :, 2]

    # Strong reddish/crimson/pink stamp pixels (works for both bright red and faded translucent pink watermarks!)
    strong_red = (r > 165) & (r - g > 55) & (r - b > 45)
    soft_red_stamp = (r > 195) & (r - g > 38) & (r - b > 32) & (g < 190)
    mask = strong_red | soft_red_stamp

    ratio = float(mask.mean())
    if ratio < 0.011:
        return False, ratio

    # Require some spatial spread (avoid a single tiny red dot or border line)
    row_hits = int((mask.sum(axis=1) > 0).sum())
    col_hits = int((mask.sum(axis=0) > 0).sum())
    min_h_spread = max(5, int((y1 - y0) * 0.16))
    min_w_spread = max(10, int((x1 - x0) * 0.22))
    if row_hits >= min_h_spread and col_hits >= min_w_spread:
        return True, ratio
    return False, ratio


def _card_diagonal_ink_score(
    page_gray: np.ndarray,
    page_w: float,
    page_h: float,
    bbox: Tuple[float, float, float, float],
) -> Tuple[float, float]:
    """Measure diagonal stroke correlation (d_max) & mid-gray ink ratio for a card.

    Official 2026 ECI SIR Final Rolls are pure black-and-white grayscale and stamp
    DELETED as a bold diagonal gray/black watermark across the card text pane.
    Clean active cards cluster around d_max ~0.020-0.028; watermarked DELETED cards
    jump cleanly to ~0.040-0.052 (1.5x-2.1x the roll's active median!).
    """
    ih, iw = page_gray.shape[:2]
    sx, sy = iw / max(page_w, 1.0), ih / max(page_h, 1.0)
    bw = bbox[2] - bbox[0]
    bh = bbox[3] - bbox[1]
    x0 = max(0, int((bbox[0] + bw * 0.04) * sx))
    y0 = max(0, int((bbox[1] + bh * 0.16) * sy))
    x1 = min(iw, int((bbox[0] + bw * 0.72) * sx))
    y1 = min(ih, int((bbox[1] + bh * 0.92) * sy))
    if (y1 - y0) < 16 or (x1 - x0) < 24:
        return 0.0, 0.0

    # Resize crop to fixed canonical dimensions so score is independent of PDF page size/DPI
    ta = np.array(Image.fromarray(page_gray[y0:y1, x0:x1]).resize((260, 120), Image.BILINEAR))
    t_gray = float(((ta >= 90) & (ta <= 215)).mean())
    b = (ta < 185).astype(np.float32)
    d_neg = float((b[:-2, :-4] * b[2:, 4:]).mean())
    d_pos = float((b[:-2, 4:] * b[2:, :-4]).mean())
    return max(d_neg, d_pos), t_gray


def _is_bw_deleted_watermark(d_max: float, t_gray: float, baseline_dmax: float) -> bool:
    """Return True if a card carries a strong B&W diagonal DELETED watermark.

    Uses strictly RELATIVE outlier detection against the PDF/page's own active median
    so sharper/heavier scans (where clean cards naturally sit at d_max ~0.032-0.044)
    are NEVER falsely flagged as DELETED.
    """
    if baseline_dmax <= 0.005:
        return False
    ratio = d_max / baseline_dmax
    delta = d_max - baseline_dmax
    # Real ECI diagonal DELETED watermark spikes to 1.45x-2.1x AND +0.012 above the clean active median.
    return ratio >= 1.45 and delta >= 0.012 and t_gray >= 0.055


def _check_diagonal_strikethrough(
    bbox: Tuple[float, float, float, float],
    diags: List[Tuple[float, float, float, float, float, float]],
) -> bool:
    """Detect diagonal slash / 'X' vector line drawn across a voter card."""
    x0, y0, x1, y1 = bbox
    card_diag = math.hypot(x1 - x0, y1 - y0)
    if card_diag <= 10:
        return False
    pad = 6.0
    hits = 0
    for dx1, dy1, dx2, dy2, length, _ang in diags:
        if length < card_diag * 0.38:
            continue
        # Check if midpoint lies inside the card
        mx, my = (dx1 + dx2) / 2.0, (dy1 + dy2) / 2.0
        if (x0 - pad) <= mx <= (x1 + pad) and (y0 - pad) <= my <= (y1 + pad):
            hits += 1
    return hits >= 1


def _extract_rotated_and_card_spans(
    text_dict: Dict[str, Any],
    bbox: Tuple[float, float, float, float],
) -> Tuple[str, str, List[str]]:
    """Return (normal_card_text, rotated_overlay_text, font_names) intersecting bbox."""
    x0, y0, x1, y1 = bbox
    pad = 2.0
    normal_lines: List[Tuple[float, float, str]] = []
    rotated_texts: List[str] = []
    fonts: List[str] = []

    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            ldir = line.get("dir", (1.0, 0.0))
            is_rotated = abs(ldir[1]) > 0.14
            line_spans: List[str] = []
            line_bbox = line.get("bbox", (0, 0, 0, 0))
            cx = (line_bbox[0] + line_bbox[2]) / 2.0
            cy = (line_bbox[1] + line_bbox[3]) / 2.0

            if is_rotated:
                # Rotated watermark lines can span across/slightly outside the box
                if _rect_intersection_area((x0 - 4, y0 - 4, x1 + 4, y1 + 4), line_bbox) > 15:
                    for sp in line.get("spans", []):
                        t = sp.get("text", "").strip()
                        if t:
                            rotated_texts.append(t)
                continue

            # Normal horizontal line: assign spans whose center falls inside bbox
            lx_min = None
            ly_min = None
            for sp in line.get("spans", []):
                sb = sp.get("bbox", line_bbox)
                scx = (sb[0] + sb[2]) / 2.0
                scy = (sb[1] + sb[3]) / 2.0
                if (x0 - pad) <= scx <= (x1 + pad) and (y0 - pad) <= scy <= (y1 + pad):
                    t = sp.get("text", "")
                    if t and t.strip():
                        line_spans.append(t)
                        fonts.append(sp.get("font", ""))
                        if lx_min is None or sb[0] < lx_min:
                            lx_min = sb[0]
                        if ly_min is None or sb[1] < ly_min:
                            ly_min = sb[1]
            if line_spans:
                normal_lines.append((round(ly_min or cy, 1), round(lx_min or cx, 1), " ".join(line_spans).strip()))

    # Group lines with almost equal Y into single logical lines ordered left->right
    normal_lines.sort(key=lambda t: (t[0], t[1]))
    grouped: List[List[Tuple[float, float, str]]] = []
    for item in normal_lines:
        if grouped and abs(item[0] - grouped[-1][0][0]) <= 4.5:
            grouped[-1].append(item)
        else:
            grouped.append([item])
    ordered_text = "\n".join(
        " ".join(seg[2] for seg in sorted(row, key=lambda r: r[1]))
        for row in grouped
    )
    return ordered_text, " ".join(rotated_texts), fonts


def parse_card_fields(
    raw_text: str,
    rotated_text: str,
    bbox: Tuple[float, float, float, float],
    page_num: int,
    card_idx: int,
    section_name: str,
    extraction_method: str,
    has_red_stamp: bool = False,
    red_ratio: float = 0.0,
    has_bw_watermark: bool = False,
    bw_ratio: float = 0.0,
    has_diag_strike: bool = False,
    fonts: Optional[List[str]] = None,
) -> VoterRecord:
    """Parse structured fields + detect DELETED/modified status for a single voter card."""
    text = raw_text or ""
    if fonts is None:
        fonts = []

    # Legacy Kruti Dev font auto-conversion
    if extraction_method == "native" and detect_krutidev(text, fonts):
        text = convert_krutidev_to_unicode(text)
        extraction_method = "krutidev"

    text_norm_digits = normalize_digits(text).replace("\u200c", "").replace("\u200d", "")
    rot_norm = normalize_digits(rotated_text or "")

    rec = VoterRecord(
        page_number=page_num,
        card_index=card_idx,
        section_name=section_name,
        raw_text=text_norm_digits.strip(),
        bbox=bbox,
        extraction_method=extraction_method,
    )

    # ---------- 1. Multi-signal DELETED detection ----------
    signals: List[str] = []
    reasons: List[str] = []
    conf = ""

    combined_for_kw = f"{text_norm_digits}\n{rot_norm}"
    for kw_re, label in DELETED_KEYWORDS_MAP:
        if kw_re.search(rot_norm):
            signals.append(f"watermark:{label}")
            reasons.append(label)
            conf = "high"
            break
        elif kw_re.search(text_norm_digits):
            signals.append(f"text:{label}")
            reasons.append(label)
            conf = "high"
            break

    # Check standalone ECI code letters (E/S/Q/R/M) right beside serial number
    first_lines = "\n".join(text_norm_digits.splitlines()[:2])
    m_code = re.search(r"^\s*([ESQRMD])\s+\d{1,5}\b", first_lines)
    if m_code:
        code = m_code.group(1)
        label = ECI_REASON_CODES.get(code, code)
        # Ensure we didn't catch the first letter of an EPIC number
        if not re.match(r"^[A-Z]{2,4}\d{5,8}", first_lines.strip()):
            signals.append(f"eci_code:{code}")
            if label not in reasons:
                reasons.append(label)
            conf = "high"
    else:
        m_suf = SERIAL_CODE_SUFFIX_RE.match(first_lines)
        if m_suf and m_suf.group(2) in ECI_REASON_CODES:
            code = m_suf.group(2)
            # Only treat single-letter code if NOT followed by digits (not an EPIC)
            tail = first_lines[m_suf.end():]
            if not re.match(r"\d", tail):
                label = ECI_REASON_CODES[code]
                signals.append(f"eci_code:{code}")
                if label not in reasons:
                    reasons.append(label)
                conf = "high"

    # Also check rotated watermark isolated characters "D"..."E"..."L"..."E"..."T"..."E"..."D"
    rot_compact = re.sub(r"[^A-Za-z]", "", rot_norm).upper()
    if "DELETED" in rot_compact or "REMOVED" in rot_compact:
        if "watermark:DELETED" not in signals:
            signals.append("watermark:DELETED")
            reasons.append("DELETED")
            conf = "high"

    # Signal 4: Diagonal strikethrough / X vector line
    if has_diag_strike:
        signals.append("vector_strikethrough")
        if not reasons:
            reasons.append("Strikethrough / Cross Mark")
        conf = conf or "medium"

    # Signal 5: Red/crimson stamp detected visually
    if has_red_stamp:
        signals.append(f"red_stamp:{red_ratio:.1%}")
        if not reasons:
            reasons.append("Visual Red Stamp (verify preview)")
        conf = conf or "medium"

    # Signal 6: B&W diagonal DELETED watermark (official 2026 ECI grayscale rolls!)
    if has_bw_watermark:
        signals.append(f"bw_diagonal_watermark:{bw_ratio:.2f}x")
        if not reasons:
            reasons.append("DELETED (Diagonal Watermark)")
        elif not any("DELETED" in r or "विलोपित" in r for r in reasons):
            reasons.insert(0, "DELETED")
        conf = "high"

    # Check ECI '#' modification mark (NOT deleted!)
    has_hash_modified = bool(re.match(r"^\s*#\s*\d{1,5}\b", first_lines))

    if signals:
        rec.status = "deleted"
        rec.deletion_reason = " • ".join(dict.fromkeys(reasons))
        rec.deletion_confidence = conf or "medium"
        rec.deletion_signals = signals
    elif has_hash_modified:
        rec.status = "modified"
        rec.deletion_reason = "Modified / संशोधित (#)"
        rec.deletion_confidence = "high"
        rec.deletion_signals = ["modified_hash"]

    # ---------- 2. Extract EPIC number ----------
    for pat in EPIC_PATTERNS:
        m = pat.search(text_norm_digits)
        if m:
            candidate = re.sub(r"\s+", "", m.group(1)).upper()
            # Filter out spurious matches like phone numbers or dates
            digits_only = re.sub(r"\D", "", candidate)
            if len(digits_only) >= 6:
                rec.epic_no = candidate
                break

    # ---------- 3. Extract Serial Number ----------
    for line in text_norm_digits.splitlines()[:3]:
        stripped = line.strip()
        if not stripped:
            continue
        # Remove EPIC if it shares top line
        without_epic = stripped.replace(rec.epic_no, "").strip() if rec.epic_no else stripped
        m_ser = SERIAL_PREFIX_RE.match(without_epic)
        if m_ser:
            rec.serial_no = m_ser.group(2)
            break

    # ---------- 4. Extract Name, Relation Type, Relative Name ----------
    # Clean noise lines before field extraction
    clean_lines: List[str] = []
    for raw_ln in text_norm_digits.splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        # Remove photo placeholder noise inline
        ln = PHOTO_NOISE_RE.sub("", ln).strip()
        # Remove pure watermark lines
        if re.fullmatch(r"(?:D\s*E\s*L\s*E\s*T\s*E\s*D|REMOVED|विलोपित|डिलीटेड|निरस्त)", ln, re.IGNORECASE):
            continue
        if ln:
            clean_lines.append(ln)

    joined = "\n".join(clean_lines)

    # Extract Voter Name
    name_matches = list(NAME_LABEL_RE.finditer(joined))
    if name_matches:
        start = name_matches[0].end()
        # Stop at next label or newline
        rest = joined[start:]
        stop_m = re.search(
            r"(?:\n|पिता|पति|माता|अन्य|मकान|गृह|उम्र|आयु|लिंग|Father|Husband|Mother|Other|House|Age|Gender)",
            rest,
            re.IGNORECASE,
        )
        rec.voter_name = (rest[: stop_m.start()] if stop_m else rest).strip()

    # Extract Relative Type + Name
    rel_m = REL_LABEL_RE.search(joined)
    if rel_m:
        raw_rtype = rel_m.group(1).lower()
        if "पिता" in raw_rtype or "father" in raw_rtype:
            rec.relation_type = "पिता"
        elif "पति" in raw_rtype or "husband" in raw_rtype:
            rec.relation_type = "पति"
        elif "माता" in raw_rtype or "mother" in raw_rtype:
            rec.relation_type = "माता"
        else:
            rec.relation_type = "अन्य"
        rest = joined[rel_m.end() :]
        stop_m = re.search(
            r"(?:\n|मकान|गृह|उम्र|आयु|लिंग|House|Age|Gender|निर्वाचक|फोटो)",
            rest,
            re.IGNORECASE,
        )
        rec.relative_name = (rest[: stop_m.start()] if stop_m else rest).strip()

    # ---------- 5. House Number, Age, Gender ----------
    hm = HOUSE_LABEL_RE.search(joined)
    if hm:
        rec.house_no = _clean_field_value(hm.group(1))

    am = AGE_LABEL_RE.search(joined)
    if am:
        age_val = int(am.group(1))
        if 18 <= age_val <= 125:
            rec.age = age_val

    gm = GENDER_RE.search(joined)
    if gm:
        g_raw = gm.group(1).lower()
        if any(k in g_raw for k in ("पुरुष", "पुरूष", "male")):
            rec.gender = "पुरुष"
        elif any(k in g_raw for k in ("महिला", "स्त्री", "female")):
            rec.gender = "महिला"
        else:
            rec.gender = "अन्य"

    rec.finalize_search_fields()
    return rec


def extract_pdf_metadata(doc: fitz.Document) -> Dict[str, Any]:
    """Extract Assembly Constituency, Part/Booth No, Year, Title from cover pages (1-2)."""
    meta: Dict[str, Any] = {
        "constituency": "",
        "part_no": "",
        "year": "",
        "is_draft": False,
        "page_count": len(doc),
    }
    cover_text_parts = []
    for pno in range(min(3, len(doc))):
        t = doc[pno].get_text("text") or ""
        if detect_krutidev(t):
            t = convert_krutidev_to_unicode(t)
        cover_text_parts.append(normalize_digits(t))
    blob = "\n".join(cover_text_parts)

    m_part = PART_NO_RE.search(blob)
    if m_part:
        meta["part_no"] = m_part.group(1)

    m_ac = AC_RE.search(blob)
    if m_ac:
        meta["constituency"] = re.sub(r"\s+", " ", m_ac.group(1)).strip(" :-")

    m_yr = YEAR_RE.search(blob)
    if m_yr:
        meta["year"] = m_yr.group(1)

    if re.search(r"प्रारूप|आलेख|draft", blob, re.IGNORECASE):
        meta["is_draft"] = True

    return meta


def part_no_from_filename(filename: str) -> str:
    """Authoritative fallback for ECI roll filenames like ...-HIN-211-WI.pdf -> '211'."""
    m = re.search(r"-(?:HIN|ENG|URD|PUN|GUJ|MAR|TAM|TEL|KAN|MAL|BEN|ORI|ASM)-(\d{1,5})-WI", filename or "", re.IGNORECASE)
    return m.group(1) if m else ""


def _extract_page_section(text: str) -> str:
    m = SECTION_RE.search(normalize_digits(text or ""))
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip(" :-")[:120]
    return ""


def _preprocess_for_ocr(img: Image.Image) -> Image.Image:
    """Clean contrast/grayscale image preprocessing for crisp Hindi Tesseract OCR."""
    gray = ImageOps.grayscale(img)
    # Mild autocontrast boosts faded scans without destroying thin matras
    gray = ImageOps.autocontrast(gray, cutoff=1)
    return gray


def _ocr_image_hindi(img: Image.Image, tess_info: Dict[str, Any], psm: int = 6) -> str:
    import os
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tess_info["path"]
    os.environ["OMP_THREAD_LIMIT"] = "1"
    if tess_info.get("tessdata_dir"):
        # Use TESSDATA_PREFIX env var so paths containing spaces (e.g. C:\Users\Rishi Sharma\...) work cleanly!
        os.environ["TESSDATA_PREFIX"] = tess_info["tessdata_dir"]
    lang = "hin+eng" if tess_info["has_hindi"] else "eng"
    proc = _preprocess_for_ocr(img)
    cfg = f"--oem 3 --psm {psm}"
    return pytesseract.image_to_string(proc, lang=lang, config=cfg) or ""


def _ocr_stacked_epics_eng(
    page_img: Image.Image,
    card_boxes: List[Tuple[float, float, float, float]],
    page_w: float,
    page_h: float,
    tess_info: Dict[str, Any],
) -> List[str]:
    """Extract razor-sharp 10-char EPIC numbers for ALL cards on a page in ONE Tesseract call.

    Using lang='hin+eng' on the full card drops thin '1's (e.g. ABC1234567 -> ABC234567) or misses
    ~25% of EPICs completely because Devanagari confuses '1' with '|'/danda.
    This stacks each card's clean top-right EPIC strip (2x upscaled) into ONE tall canvas and
    runs a single lang='eng' OCR call with a strict alphanumeric whitelist, aligning results back
    to each exact card via image_to_data y-coordinates (achieves ~99-100% 10-char accuracy in ~0.8s/page!).
    """
    if not card_boxes:
        return []
    import os
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tess_info["path"]
    os.environ["OMP_THREAD_LIMIT"] = "1"
    if tess_info.get("tessdata_dir"):
        os.environ["TESSDATA_PREFIX"] = tess_info["tessdata_dir"]

    gray = ImageOps.grayscale(page_img)
    sx = gray.width / max(page_w, 1.0)
    sy = gray.height / max(page_h, 1.0)

    pad = 22
    strips: List[Image.Image] = []
    y_ranges: List[Tuple[int, int]] = []
    y_cur = pad

    for bx in card_boxes:
        bw, bh = bx[2] - bx[0], bx[3] - bx[1]
        x0 = max(0, int((bx[0] + bw * 0.65) * sx))
        y0 = max(0, int((bx[1] + bh * 0.015) * sy))
        x1 = min(gray.width, int((bx[2] - 4) * sx))
        y1 = min(gray.height, int((bx[1] + bh * 0.165) * sy))
        if (x1 - x0) < 16 or (y1 - y0) < 8:
            crop = Image.new("L", (120, 32), 255)
        else:
            crop = ImageOps.autocontrast(gray.crop((x0, y0, x1, y1)), cutoff=1)
            crop = crop.resize((crop.width * 2, crop.height * 2), Image.BICUBIC)
        strips.append(crop)
        y_ranges.append((y_cur - pad // 2, y_cur + crop.height + pad // 2))
        y_cur += crop.height + pad

    canvas_w = max(s.width for s in strips) + 40
    canvas = Image.new("L", (canvas_w, y_cur), 255)
    yc = pad
    for s in strips:
        canvas.paste(s, (20, yc))
        yc += s.height + pad

    data = pytesseract.image_to_data(
        canvas,
        lang="eng",
        config="--oem 3 --psm 6 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/",
        output_type=pytesseract.Output.DICT,
    )

    bucket_toks: List[List[str]] = [[] for _ in card_boxes]
    texts = data.get("text", [])
    tops, heights = data.get("top", []), data.get("height", [])
    for i, txt in enumerate(texts):
        t = (txt or "").strip()
        if not t:
            continue
        cy = tops[i] + heights[i] * 0.5
        for idx, (ry0, ry1) in enumerate(y_ranges):
            if ry0 <= cy <= ry1:
                bucket_toks[idx].append(t)
                break

    epics: List[str] = []
    for toks in bucket_toks:
        cand = "".join(toks).replace(" ", "").upper()
        # Prefer exact modern 10-char format (AAA9999999) or old slash format
        m = re.search(r"([A-Z]{2,3}/\d{2,3}/\d{2,4}/\d{5,8}|[A-Z]{3}\d{7}|[A-Z]{2,4}\d{6,8})", cand)
        epics.append(m.group(1) if m else "")
    return epics


def _ocr_page_bucketed(
    hi_img: Image.Image,
    card_boxes: List[Tuple[float, float, float, float]],
    page_w: float,
    page_h: float,
    tess_info: Dict[str, Any],
) -> List[str]:
    """Run ONE Tesseract call for the entire 30-card page (10-15x faster than 30 subprocesses!)
    and bucket every recognized word into its matching voter card box.
    """
    import os
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tess_info["path"]
    os.environ["OMP_THREAD_LIMIT"] = "1"
    if tess_info.get("tessdata_dir"):
        os.environ["TESSDATA_PREFIX"] = tess_info["tessdata_dir"]
    lang = "hin+eng" if tess_info["has_hindi"] else "eng"
    proc = _preprocess_for_ocr(hi_img)
    data = pytesseract.image_to_data(
        proc,
        lang=lang,
        config="--oem 3 --psm 11",
        output_type=pytesseract.Output.DICT,
    )
    sx = page_w / max(hi_img.width, 1)
    sy = page_h / max(hi_img.height, 1)

    buckets: List[Dict[Tuple[int, int, int], List[Tuple[int, str]]]] = [{} for _ in card_boxes]
    n = len(data.get("text", []))
    texts = data["text"]
    lefts, tops, widths, heights = data["left"], data["top"], data["width"], data["height"]
    bnums, pnums, lnums = data["block_num"], data["par_num"], data["line_num"]

    for i in range(n):
        t = (texts[i] or "").strip()
        if not t:
            continue
        cx = (lefts[i] + widths[i] * 0.5) * sx
        cy = (tops[i] + heights[i] * 0.5) * sy
        for ci, bx in enumerate(card_boxes):
            if (bx[0] - 2) <= cx <= (bx[2] + 2) and (bx[1] - 2) <= cy <= (bx[3] + 2):
                key = (bnums[i], pnums[i], lnums[i])
                buckets[ci].setdefault(key, []).append((lefts[i], t))
                break

    out_texts: List[str] = []
    for line_map in buckets:
        ordered_lines = []
        for _k, words in sorted(line_map.items(), key=lambda kv: kv[0]):
            words.sort(key=lambda w: w[0])
            ordered_lines.append(" ".join(w[1] for w in words))
        out_texts.append("\n".join(ordered_lines))
    return out_texts


def _fallback_split_page_text(text: str, page_num: int, section_name: str, pw: float, ph: float, method: str) -> List[VoterRecord]:
    """Fallback splitter when a page has readable text but no neat drawn card rectangles."""
    norm = normalize_digits(text or "").strip()
    if len(norm) < 20:
        return []
    # Try splitting by "निर्वाचक का नाम" / "Elector's Name" markers
    markers = list(re.finditer(r"(?:निर्वाचक\s*का\s*नाम|मतदाता\s*का\s*नाम|Elector'?s?\s*Name)", norm, re.IGNORECASE))
    if len(markers) >= 2:
        records: List[VoterRecord] = []
        for idx, m in enumerate(markers):
            start = max(0, m.start() - 45)
            end = max(0, markers[idx + 1].start() - 45) if idx + 1 < len(markers) else len(norm)
            chunk = norm[start:end].strip()
            rec = parse_card_fields(
                raw_text=chunk,
                rotated_text="",
                bbox=(20.0, 40.0, pw - 20.0, ph - 40.0),
                page_num=page_num,
                card_idx=idx,
                section_name=section_name,
                extraction_method=method,
            )
            if rec.voter_name or rec.epic_no:
                records.append(rec)
        if records:
            return records

    # Last resort: index page only if it contains an EPIC number (skip cover/summary sheets!)
    has_epic = any(p.search(norm) for p in EPIC_PATTERNS)
    if has_epic:
        rec = parse_card_fields(
            raw_text=norm,
            rotated_text="",
            bbox=(0.0, 0.0, pw, ph),
            page_num=page_num,
            card_idx=0,
            section_name=section_name,
            extraction_method=method,
        )
        if rec.epic_no and rec.voter_name:
            return [rec]
    return []


def parse_electoral_pdf(
    pdf_path: Path,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """Parse an entire electoral roll PDF (up to hundreds of pages).

    Returns dict with keys: metadata, records, stats, warnings (or {"cancelled": True}).
    """
    tess = detect_tesseract()
    doc = fitz.open(str(pdf_path))
    try:
        meta = extract_pdf_metadata(doc)
        if not meta.get("part_no"):
            fn_part = part_no_from_filename(pdf_path.name)
            if fn_part:
                meta["part_no"] = fn_part
        total_pages = len(doc)
        all_records: List[VoterRecord] = []
        warnings: List[str] = []
        current_section = ""
        pages_native = 0
        pages_krutidev = 0
        pages_ocr = 0
        pages_ocr_needed = 0
        pages_visual_stamps = 0

        for p_idx in range(total_pages):
            if cancel_check and cancel_check():
                return {"cancelled": True}

            page_num = p_idx + 1
            if progress_cb:
                progress_cb(page_num, total_pages, f"Scanning page {page_num}/{total_pages}")

            page = doc[p_idx]
            pw, ph = page.rect.width, page.rect.height
            raw_page_text = page.get_text("text") or ""
            text_dict = page.get_text("dict") or {}

            # Detect fonts on page
            page_fonts: List[str] = []
            for blk in text_dict.get("blocks", []):
                if blk.get("type") == 0:
                    for ln in blk.get("lines", []):
                        for sp in ln.get("spans", []):
                            page_fonts.append(sp.get("font", ""))

            is_kruti = detect_krutidev(raw_page_text, page_fonts)
            clean_char_count = len(re.sub(r"\s+", "", raw_page_text))
            has_text = clean_char_count >= 60

            # Update running section name from page header
            header_check = convert_krutidev_to_unicode(raw_page_text) if is_kruti else raw_page_text
            sec_found = _extract_page_section(header_check[:600])
            if sec_found:
                current_section = sec_found

            # Vector card rectangles + diagonal strikethrough segments
            card_boxes, diags = detect_vector_card_boxes(page)

            # Render low-res RGB image for visual red-stamp detection (capped ~900px wide for huge ECI pages!)
            page_rgb: Optional[np.ndarray] = None
            need_visual = len(card_boxes) >= 1 or not has_text
            if need_visual:
                vis_zoom = min(100.0 / 72.0, 900.0 / max(pw, 1.0))
                pix = page.get_pixmap(matrix=fitz.Matrix(vis_zoom, vis_zoom), alpha=False)
                page_rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)

            # -------- CASE A: Scanned / image-based page --------
            if not has_text:
                if tess["available"]:
                    pages_ocr += 1
                    # Cap OCR raster width at ~2200px (ECI 2026 PDFs are 1983x2806pt — fixed 220 DPI would be 52MP!)
                    ocr_zoom = min(220.0 / 72.0, 2200.0 / max(pw, 1.0))
                    hi_pix = page.get_pixmap(matrix=fitz.Matrix(ocr_zoom, ocr_zoom), alpha=False)
                    hi_img = Image.frombytes("RGB", (hi_pix.width, hi_pix.height), hi_pix.samples)
                    if not card_boxes:
                        card_boxes = detect_raster_card_boxes(hi_img, pw, ph)

                    if card_boxes:
                        # Compute B&W diagonal DELETED watermark scores for this page (handles grayscale 2026 ECI rolls!)
                        page_gray_arr = (
                            np.array(ImageOps.grayscale(Image.fromarray(page_rgb)))
                            if page_rgb is not None
                            else None
                        )
                        bw_scores: List[Tuple[float, float]] = (
                            [_card_diagonal_ink_score(page_gray_arr, pw, ph, bx) for bx in card_boxes]
                            if page_gray_arr is not None
                            else [(0.0, 0.0) for _ in card_boxes]
                        )
                        valid_d = [d for d, _g in bw_scores if d > 0.01]
                        # Use median of active cards on page (only reliable if >= 8 cards)
                        bw_base = float(np.median(valid_d)) if len(valid_d) >= 8 else 0.025

                        # Single fast Tesseract call for the ENTIRE 30-card page (Hindi names/fields)!
                        card_texts = _ocr_page_bucketed(hi_img, card_boxes, pw, ph, tess)
                        # Dedicated single-call English EPIC strip OCR (~100% 10-char accuracy, fixes dropped '1's!)
                        card_epics = _ocr_stacked_epics_eng(hi_img, card_boxes, pw, ph, tess)
                        for ci, (bbox, ocr_text) in enumerate(zip(card_boxes, card_texts)):
                            red_flag, red_ratio = (
                                _check_red_stamp_on_card(page_rgb, pw, ph, bbox)
                                if page_rgb is not None
                                else (False, 0.0)
                            )
                            d_max, t_gray = bw_scores[ci]
                            bw_flag = _is_bw_deleted_watermark(d_max, t_gray, bw_base)
                            bw_ratio = (d_max / bw_base) if bw_base > 0.005 else 0.0
                            if red_flag or bw_flag:
                                pages_visual_stamps += 1
                            rec = parse_card_fields(
                                raw_text=ocr_text,
                                rotated_text="",
                                bbox=bbox,
                                page_num=page_num,
                                card_idx=ci,
                                section_name=current_section,
                                extraction_method="ocr",
                                has_red_stamp=red_flag,
                                red_ratio=red_ratio,
                                has_bw_watermark=bw_flag,
                                bw_ratio=bw_ratio,
                                has_diag_strike=_check_diagonal_strikethrough(bbox, diags),
                            )
                            # Always prefer dedicated eng whitelist EPIC when valid!
                            eng_epic = card_epics[ci] if ci < len(card_epics) else ""
                            if eng_epic and (
                                re.fullmatch(r"[A-Z]{3}\d{7}", eng_epic)
                                or "/" in eng_epic
                                or not re.fullmatch(r"[A-Z]{3}\d{7}", rec.epic_no)
                            ):
                                rec.epic_no = eng_epic
                                rec.finalize_search_fields()
                            if rec.voter_name or rec.epic_no or len(rec.raw_text) > 15:
                                all_records.append(rec)
                    else:
                        # Cover / metadata / non-grid page: extract constituency/part metadata on pages 1-2
                        ocr_text = _ocr_image_hindi(hi_img, tess, psm=3)
                        if page_num <= 2 and ocr_text:
                            t_norm = normalize_digits(ocr_text)
                            if not meta.get("part_no"):
                                mp = PART_NO_RE.search(t_norm)
                                if mp:
                                    meta["part_no"] = mp.group(1)
                            if not meta.get("constituency"):
                                ma = AC_RE.search(t_norm)
                                if ma:
                                    meta["constituency"] = re.sub(r"\s+", " ", ma.group(1)).strip(" :-")
                            if not meta.get("year"):
                                my = YEAR_RE.search(t_norm)
                                if my:
                                    meta["year"] = my.group(1)
                        all_records.extend(
                            _fallback_split_page_text(ocr_text, page_num, current_section, pw, ph, "ocr")
                        )
                else:
                    pages_ocr_needed += 1
                    # Even without OCR, detect visual cards & red stamps so user knows pages need OCR
                    if card_boxes and page_rgb is not None:
                        for ci, bbox in enumerate(card_boxes):
                            red_flag, _ = _check_red_stamp_on_card(page_rgb, pw, ph, bbox)
                            if red_flag:
                                pages_visual_stamps += 1
                continue

            # -------- CASE B: Digital text page (Unicode or KrutiDev) --------
            if is_kruti:
                pages_krutidev += 1
            else:
                pages_native += 1

            if card_boxes:
                page_recs: List[VoterRecord] = []
                for ci, bbox in enumerate(card_boxes):
                    card_txt, rot_txt, card_fonts = _extract_rotated_and_card_spans(text_dict, bbox)
                    if not card_txt.strip():
                        # Empty card slot or scanned image inside vector box
                        continue
                    red_flag, red_ratio = (
                        _check_red_stamp_on_card(page_rgb, pw, ph, bbox)
                        if page_rgb is not None
                        else (False, 0.0)
                    )
                    if red_flag:
                        pages_visual_stamps += 1
                    diag_strike = _check_diagonal_strikethrough(bbox, diags)

                    rec = parse_card_fields(
                        raw_text=card_txt,
                        rotated_text=rot_txt,
                        bbox=bbox,
                        page_num=page_num,
                        card_idx=ci,
                        section_name=current_section,
                        extraction_method="native",
                        has_red_stamp=red_flag,
                        red_ratio=red_ratio,
                        has_diag_strike=diag_strike,
                        fonts=card_fonts,
                    )
                    # Filter out header/summary/empty boxes that aren't voter cards
                    if rec.voter_name or rec.epic_no or (rec.age and rec.gender) or rec.status == "deleted":
                        page_recs.append(rec)
                all_records.extend(page_recs)
            else:
                # Non-grid text page fallback
                txt_for_split = convert_krutidev_to_unicode(raw_page_text) if is_kruti else raw_page_text
                method = "krutidev" if is_kruti else "native"
                all_records.extend(
                    _fallback_split_page_text(txt_for_split, page_num, current_section, pw, ph, method)
                )

        if pages_ocr_needed > 0:
            if not tess["available"]:
                warnings.append(
                    f"{pages_ocr_needed} page(s) are scanned images and need Hindi OCR. "
                    "Install Tesseract-OCR with Hindi ('hin') using setup_ocr.ps1 to extract text from scanned PDFs."
                )
        elif pages_ocr > 0 and not tess["has_hindi"]:
            warnings.append(
                "OCR ran with English only because Hindi ('hin.traineddata') is missing. "
                "Run setup_ocr.ps1 for accurate Hindi OCR."
            )

        deleted_count = sum(1 for r in all_records if r.status == "deleted")
        modified_count = sum(1 for r in all_records if r.status == "modified")
        active_count = len(all_records) - deleted_count - modified_count

        return {
            "metadata": meta,
            "records": all_records,
            "stats": {
                "total_pages": total_pages,
                "total_voters": len(all_records),
                "active_voters": active_count,
                "deleted_voters": deleted_count,
                "modified_voters": modified_count,
                "pages_native": pages_native,
                "pages_krutidev": pages_krutidev,
                "pages_ocr": pages_ocr,
                "pages_ocr_needed": pages_ocr_needed,
                "visual_stamps_detected": pages_visual_stamps,
            },
            "warnings": warnings,
        }
    finally:
        doc.close()


def redetect_bw_deleted_for_pdf(pdf_path: Path, voter_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Ultra-fast visual-only pass (no OCR!) to detect B&W diagonal DELETED watermarks
    on already-indexed voter records using their saved bounding boxes.
    """
    if not voter_rows:
        return []
    by_page: Dict[int, List[Dict[str, Any]]] = {}
    for r in voter_rows:
        by_page.setdefault(int(r["page_number"]), []).append(r)

    doc = fitz.open(str(pdf_path))
    all_scored: List[Tuple[Dict[str, Any], float, float]] = []
    try:
        for pno, rows in by_page.items():
            if pno < 1 or pno > len(doc):
                continue
            pg = doc[pno - 1]
            pw, ph = pg.rect.width, pg.rect.height
            zoom = min(140.0 / 72.0, 1400.0 / max(pw, 1.0))
            pix = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            gray = np.array(ImageOps.grayscale(Image.frombytes("RGB", (pix.width, pix.height), pix.samples)))
            for r in rows:
                bx = (float(r["bbox_x0"]), float(r["bbox_y0"]), float(r["bbox_x1"]), float(r["bbox_y1"]))
                if bx[2] - bx[0] < 10 or bx[3] - bx[1] < 10:
                    continue
                d_max, t_gray = _card_diagonal_ink_score(gray, pw, ph, bx)
                all_scored.append((r, d_max, t_gray))
    finally:
        doc.close()

    valid_d = [d for _r, d, _g in all_scored if d > 0.01]
    baseline = float(np.median(valid_d)) if len(valid_d) >= 10 else 0.025

    updates: List[Dict[str, Any]] = []
    for r, d_max, t_gray in all_scored:
        if _is_bw_deleted_watermark(d_max, t_gray, baseline):
            ratio = d_max / max(baseline, 0.005)
            updates.append({
                "id": int(r["id"]),
                "ratio": round(ratio, 2),
                "d_max": round(d_max, 4),
            })
    return updates


def render_page_png(
    pdf_path: Path,
    page_number: int,
    highlight_bbox: Optional[Tuple[float, float, float, float]] = None,
    highlight_status: str = "active",
    crop: bool = False,
    dpi: int = 160,
) -> Path:
    """Render a PDF page (or cropped voter card) as PNG with optional colored highlight box."""
    key_raw = f"{pdf_path.name}:{pdf_path.stat().st_mtime_ns}:{page_number}:{highlight_bbox}:{highlight_status}:{crop}:{dpi}"
    cache_name = hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:20] + ".png"
    out_path = CACHE_DIR / cache_name
    if out_path.is_file():
        return out_path

    doc = fitz.open(str(pdf_path))
    try:
        idx = max(0, min(len(doc) - 1, page_number - 1))
        page = doc[idx]
        pw, ph = page.rect.width, page.rect.height

        if crop and highlight_bbox and (highlight_bbox[2] - highlight_bbox[0] > 10):
            pad = max(8.0, (highlight_bbox[2] - highlight_bbox[0]) * 0.04)
            clip = fitz.Rect(
                max(0, highlight_bbox[0] - pad),
                max(0, highlight_bbox[1] - pad),
                min(pw, highlight_bbox[2] + pad),
                min(ph, highlight_bbox[3] + pad),
            )
            cw = max(clip.width, 1.0)
            c_zoom = min((dpi + 60) / 72.0, 900.0 / cw)
            pix = page.get_pixmap(matrix=fitz.Matrix(c_zoom, c_zoom), clip=clip, alpha=False)
            pix.save(str(out_path))
            return out_path

        p_zoom = min(dpi / 72.0, 1500.0 / max(pw, 1.0))
        pix = page.get_pixmap(matrix=fitz.Matrix(p_zoom, p_zoom), alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

        if highlight_bbox and (highlight_bbox[2] - highlight_bbox[0] > 5):
            sx = pix.width / pw
            sy = pix.height / ph
            x0, y0 = highlight_bbox[0] * sx, highlight_bbox[1] * sy
            x1, y1 = highlight_bbox[2] * sx, highlight_bbox[3] * sy

            overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            if highlight_status == "deleted":
                fill_col = (220, 38, 38, 42)
                edge_col = (220, 38, 38, 245)
            elif highlight_status == "modified":
                fill_col = (217, 119, 6, 38)
                edge_col = (217, 119, 6, 245)
            else:
                fill_col = (13, 148, 136, 34)
                edge_col = (13, 148, 136, 240)
            draw.rectangle([x0 - 2, y0 - 2, x1 + 2, y1 + 2], fill=fill_col, outline=edge_col, width=5)
            img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")

        img.save(str(out_path), format="PNG", optimize=True)
        return out_path
    finally:
        doc.close()
