"""Tests for announcement classification and quarter extraction."""

from src.ingest.classifier import classify_announcement, extract_quarter_hint, make_filing_id


def test_classify_transcript_pdf():
    relevant, audio = classify_announcement(
        "Transcript of Earnings Conference Call for Q2 FY26",
        "Analyst / Institutional Investor Meet",
        "HDFCBANK_Q2FY26_Transcript.pdf",
    )
    assert relevant is True
    assert audio is False


def test_classify_audio_only():
    relevant, audio = classify_announcement(
        "Audio Recording of Earnings Call for Q2 FY26",
        "Analyst / Institutional Investor Meet",
        "",
    )
    assert relevant is True
    assert audio is True


def test_classify_ignores_schedule_and_board_meeting():
    assert classify_announcement("Schedule of Analyst / Institutional Investor Meet", "", "sched.pdf") == (False, False)
    assert classify_announcement("Outcome of Board Meeting", "", "bm.pdf") == (False, False)


def test_extract_quarter_hint():
    assert extract_quarter_hint("Earnings Call Transcript - Q1 FY26") == "Q1 FY26"
    assert extract_quarter_hint("Concall Q3-FY2025 results") == "Q3 FY2025"
    assert extract_quarter_hint("General disclosure") is None


def test_deterministic_filing_id():
    id1 = make_filing_id("TCS", "NSE", "2025-10-15", "12345")
    id2 = make_filing_id("tcs", "nse", "2025-10-15", "12345")
    assert id1 == id2
    assert len(id1) == 16
