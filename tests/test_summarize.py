"""Tests for long-transcript chunking, map-reduce summarization, and Markdown rendering."""

import pytest

from src.models import ExchangeSource, FilingEvent
from src.summarize.markdown import render_markdown
from src.summarize.summarizer import chunk_transcript, summarize_transcript


class _FakeLLM:
    def __init__(self) -> None:
        self.calls = 0

    async def generate_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.1):
        self.calls += 1
        if "EXTRACTED CHUNK NOTES" in user_prompt or "complete earnings conference call" in user_prompt:
            return {
                "tldr": ["Solid quarter with 14% YoY revenue growth."],
                "management_commentary": ["Demand remained resilient in BFSI."],
                "guidance": ["FY26 margin band guided at 20-22%."],
                "segment_performance": [{"segment": "BFSI", "notes": "Grew 12% YoY"}],
                "key_metrics": [{"metric": "Revenue", "value": "INR 10,000 Cr", "context": "Q2 FY26"}],
                "notable_qa": [{"question": "Margin outlook?", "answer": "Stable at 21%.", "asked_by": "Analyst"}],
                "risks": ["Macro uncertainty in Europe."],
                "management_tone": "Confident",
            }
        return {
            "management_commentary": ["Demand remained resilient."],
            "guidance": ["20-22% margin"],
            "segment_performance": [],
            "key_metrics": [],
            "notable_qa": [],
            "risks": [],
            "tone_observations": ["Confident"],
        }


def test_chunk_transcript_respects_boundaries():
    paras = [f"Speaker {i}: " + ("word " * 100) for i in range(10)]
    text = "\n\n".join(paras)
    chunks = chunk_transcript(text, max_chars=1500, overlap_chars=300)
    assert len(chunks) > 1
    assert all(len(c) <= 2200 for c in chunks)


@pytest.mark.asyncio
async def test_summarize_transcript_map_reduce_and_markdown():
    filing = FilingEvent(
        filing_id="test_1",
        company="Example Ltd",
        nse_symbol="EXAMPLE",
        scrip_code="500000",
        sector="IT",
        source=ExchangeSource.BSE,
        source_url="https://bseindia.com/example.pdf",
        headline="Q2 FY26 Transcript",
        announcement_date="2025-10-20",
        quarter="Q2 FY26",
    )
    long_text = "\n\n".join(["Moderator: Question and answer turn." * 20 for _ in range(50)])
    llm = _FakeLLM()
    summary = await summarize_transcript(filing, long_text, llm)  # type: ignore[arg-type]

    assert llm.calls >= 2  # Map + Reduce
    assert summary.nse_symbol == "EXAMPLE"
    assert summary.key_metrics[0].metric == "Revenue"

    md = render_markdown(summary)
    assert "# Example Ltd (EXAMPLE) — Q2 FY26 Earnings Call" in md
    assert "| **Revenue** | INR 10,000 Cr | Q2 FY26 |" in md
