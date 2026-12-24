"""End-to-end automated tests for Electoral Roll Finder (Matdata Khoj)."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Always isolate tests in a temporary directory so running pytest NEVER wipes real indexed rolls!
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="matdata_pytest_")
os.environ["MATDATA_DATA_DIR"] = _TEST_DATA_DIR

from app.hindi_nlp import (
    convert_krutidev_to_unicode,
    detect_krutidev,
    devanagari_to_latin,
    epic_fuzzy_key,
    normalize_epic,
    phonetic_key,
)
from app.pdf_parser import parse_electoral_pdf, render_page_png
from app.database import (
    clear_all_documents,
    create_document,
    find_duplicates,
    get_analytics,
    init_db,
    store_parsed_document,
)
from app.search_engine import bulk_search, search_voters
from app.exporter import export_voters_csv, export_voters_xlsx
from tests.generate_sample_pdfs import find_devanagari_font, generate_samples


@pytest.fixture(scope="module")
def sample_pdfs(tmp_path_factory):
    # On Linux CI runners without Nirmala/Noto Devanagari fonts installed,
    # reuse the pre-generated synthetic fixtures committed under tests/samples/.
    if find_devanagari_font():
        sample_dir = tmp_path_factory.mktemp("rolls")
        return generate_samples(sample_dir)
    samples = ROOT / "tests" / "samples"
    return [
        samples / "draft_roll_part_101.pdf",
        samples / "draft_roll_part_102.pdf",
    ]


def test_hindi_transliteration_and_phonetic():
    assert "ramesh" in devanagari_to_latin("रमेश")
    assert "sharma" in devanagari_to_latin("शर्मा")
    assert phonetic_key("रमेश") == phonetic_key("ramesh")
    assert phonetic_key("शर्मा") == phonetic_key("sarma")
    assert phonetic_key("पूजा") == phonetic_key("pooja")
    assert phonetic_key("दीपक") == phonetic_key("dipak")
    assert phonetic_key("विकास") == phonetic_key("vikash")


def test_epic_normalization():
    assert normalize_epic(" up/01-001/123456 ") == "UP01001123456"
    assert epic_fuzzy_key("OPX12345O7") == epic_fuzzy_key("0PX1234507")
    assert epic_fuzzy_key("UPXI234S6B") == epic_fuzzy_key("UPX1234568")


def test_krutidev_detection_and_conversion():
    legacy = "fuokZpd dk uke : jes'k firk dk uke : eksgu edku la[;k : 12 vk;q : 35 fyax : iq#\"k"
    assert detect_krutidev(legacy) is True
    uni = convert_krutidev_to_unicode(legacy)
    assert "निर्वाचक" in uni
    assert "पिता" in uni
    assert "मकान" in uni
    assert "आयु" in uni
    assert "लिंग" in uni


def test_pdf_parsing_and_all_deleted_signals(sample_pdfs):
    p1, p2 = sample_pdfs
    res1 = parse_electoral_pdf(p1)
    assert res1["metadata"]["part_no"] == "101"
    assert res1["stats"]["total_voters"] == 12
    assert res1["stats"]["active_voters"] == 6
    assert res1["stats"]["deleted_voters"] == 5
    assert res1["stats"]["modified_voters"] == 1

    by_epic = {r.epic_no: r for r in res1["records"]}
    assert by_epic["UPX1234561"].status == "active"
    assert by_epic["UPX1234562"].gender == "महिला"
    assert by_epic["UPX1234564"].gender == "महिला"
    assert by_epic["UPX1234563"].status == "deleted"  # rotated DELETED watermark
    assert by_epic["UPX1234565"].status == "deleted"  # E + विलोपित
    assert by_epic["UPX1234566"].status == "deleted"  # S + DELETED text
    assert by_epic["UPX1234567"].status == "modified" # # mark is MODIFIED, not deleted!
    assert by_epic["UPX1234569"].status == "deleted"  # vector X cross strikethrough
    assert by_epic["UPX1234571"].status == "deleted"  # red stamp visual detection!

    # Check page & crop PNG rendering works cleanly
    target = by_epic["UPX1234563"]
    page_png = render_page_png(p1, target.page_number, target.bbox, target.status, crop=False)
    crop_png = render_page_png(p1, target.page_number, target.bbox, target.status, crop=True)
    assert page_png.is_file() and page_png.stat().st_size > 1000
    assert crop_png.is_file() and crop_png.stat().st_size > 500


def test_search_hindi_english_deleted_bulk_and_export(sample_pdfs):
    init_db()
    clear_all_documents()
    try:
        for i, p in enumerate(sample_pdfs, start=1):
            parsed = parse_electoral_pdf(p)
            did = create_document(p.name, p.name, f"hash_{i}", p.stat().st_size)
            store_parsed_document(did, parsed)

        # 1. Cross-script search: English "vikas verma" finds Hindi deleted "विकास वर्मा"
        r1 = search_voters(query="vikas verma")
        assert r1["total_matches"] >= 1
        assert r1["results"][0]["voter_name"] == "विकास वर्मा"
        assert r1["results"][0]["status"] == "deleted"

        # 2. Hindi fuzzy search: "पुजा" finds "पूजा देवी"
        r2 = search_voters(query="पुजा")
        assert any("पूजा" in x["voter_name"] for x in r2["results"])

        # 3. EPIC OCR-confusion search: "UPX1234S66" finds "UPX1234566" (deleted Deepak)
        r3 = search_voters(query="UPX1234S66")
        assert r3["total_matches"] >= 1
        assert r3["results"][0]["epic_no"] == "UPX1234566"
        assert r3["results"][0]["status"] == "deleted"

        # 4. Duplicate detection catches UPX1234561 across Part 101 & Part 102
        dups = find_duplicates(kind="epic")
        assert any(g["key"] == "UPX1234561" and g["count"] == 2 for g in dups)

        # 5. Bulk search across Hindi + English + EPIC + missing name
        bulk = bulk_search([
            {"query": "रमेश शर्मा", "relative": "मोहन"},
            {"query": "vikas verma"},
            {"query": "UPX2234506"},
            {"query": "NonExistent Voter XYZ"},
        ])
        assert bulk["summary"]["found_both"] == 1     # Ramesh Sharma: Active in 101 & Deleted(R) in 102!
        assert bulk["summary"]["found_deleted"] == 2  # Vikas Verma & Kiran Devi
        assert bulk["summary"]["not_found"] == 1

        # 6. Export Excel & UTF-8 BOM CSV
        csv_bytes = export_voters_csv(r1["results"])
        assert csv_bytes.startswith(b"\xef\xbb\xbf")
        assert "विकास वर्मा".encode("utf-8") in csv_bytes
        xlsx_bytes = export_voters_xlsx(r1["results"])
        assert xlsx_bytes[:2] == b"PK"

        # 7. Analytics counts
        stats = get_analytics()
        assert stats["total_pdfs"] == 2
        assert stats["total_voters"] == 18
        assert stats["deleted_voters"] == 7
    finally:
        clear_all_documents()
