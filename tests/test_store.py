"""Tests for SQLite store, cross-exchange deduplication, and summary persistence."""

from pathlib import Path

from src.models import ConcallSummary, ExchangeSource, FilingEvent, FilingStatus, KeyMetric
from src.store import PipelineStore


def test_store_dedup_and_summary_roundtrip(tmp_path: Path):
    store = PipelineStore(tmp_path)

    ev_nse = FilingEvent(
        filing_id="nse_001",
        company="TCS",
        nse_symbol="TCS",
        scrip_code="532540",
        sector="IT",
        source=ExchangeSource.NSE,
        source_url="https://nseindia.com/tcs.pdf",
        headline="Q2 FY26 Transcript",
        announcement_date="2025-10-10",
        quarter="Q2 FY26",
        status=FilingStatus.SUMMARIZED,
    )
    store.upsert_filing(ev_nse)

    assert store.has_filing("nse_001") is True
    assert store.has_duplicate_transcript("TCS", "2025-10-10", "Q2 FY26") is True
    assert store.has_duplicate_transcript("INFY", "2025-10-10", "Q2 FY26") is False

    summary = ConcallSummary(
        company="TCS",
        scrip_code="532540",
        nse_symbol="TCS",
        sector="IT",
        quarter="Q2 FY26",
        call_date="2025-10-10",
        source="NSE",
        source_url="https://nseindia.com/tcs.pdf",
        tldr=["Revenue grew 5% YoY."],
        key_metrics=[KeyMetric(metric="Revenue", value="INR 64,259 Cr", context="Q2 FY26")],
        filing_id="nse_001",
    )
    store.save_summary("nse_001", summary, "# TCS Summary")

    items = store.list_summaries(symbol="TCS")
    assert len(items) == 1
    assert items[0]["tldr"] == ["Revenue grew 5% YoY."]
    assert items[0]["markdown"] == "# TCS Summary"
