"""Tests for PDF extraction, header/footer removal, and XBRL parsing."""

from pathlib import Path

import fitz

from src.extract.pdf_extractor import extract_pdf_transcript
from src.extract.xbrl_parser import parse_xbrl_file


def test_extract_pdf_strips_repeated_headers_and_page_numbers(tmp_path: Path):
    pdf_path = tmp_path / "sample_concall.pdf"
    doc = fitz.open()
    for page_num in range(1, 5):
        page = doc.new_page()
        page.insert_text((72, 40), "Example Corp Earnings Call")
        if page_num == 1:
            page.insert_text((72, 95), "Opening Remarks for Q2 FY26 Earnings Conference Call")
        page.insert_text((72, 120), f"Moderator: Welcome to part {page_num} of the call.")
        page.insert_text((72, 150), f"Management: Revenue grew {10 + page_num}% YoY.")
        page.insert_text((72, 760), f"Page {page_num} of 4")
    doc.save(pdf_path)
    doc.close()

    extracted = extract_pdf_transcript(pdf_path)
    assert extracted.is_scanned is False
    assert extracted.page_count == 4
    assert extracted.detected_quarter == "Q2 FY26"
    assert "Example Corp Earnings Call" not in extracted.text
    assert "Page 1 of 4" not in extracted.text
    assert "Moderator: Welcome to part 1" in extracted.text
    assert "Management: Revenue grew 14% YoY." in extracted.text


def test_extract_scanned_pdf_detection(tmp_path: Path):
    pdf_path = tmp_path / "scanned.pdf"
    doc = fitz.open()
    doc.new_page()  # Blank/image-only page with 0 text chars
    doc.save(pdf_path)
    doc.close()

    extracted = extract_pdf_transcript(pdf_path)
    assert extracted.is_scanned is True
    assert extracted.text == ""


def test_parse_xbrl_file(tmp_path: Path):
    xbrl_path = tmp_path / "filing.xml"
    xbrl_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
        <xbrl>
            <CompanyName>Infosys Limited</CompanyName>
            <ScripCode>500209</ScripCode>
            <Symbol>INFY</Symbol>
            <DateOfMeeting>2025-10-16</DateOfMeeting>
            <Subject>Transcript of Q2 FY26 Earnings Call</Subject>
        </xbrl>
        """,
        encoding="utf-8",
    )
    meta = parse_xbrl_file(xbrl_path)
    assert meta.company_name == "Infosys Limited"
    assert meta.scrip_code == "500209"
    assert meta.nse_symbol == "INFY"
    assert meta.event_date == "2025-10-16"
    assert meta.quarter == "Q2 FY26"
