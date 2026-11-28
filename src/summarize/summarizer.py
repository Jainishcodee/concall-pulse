"""Map-reduce long-context AI summarizer with strict no-hallucination grounding."""

import asyncio
import json
import logging
from typing import Any, Dict, List

from src.config import settings
from src.models import (
    ConcallSummary,
    FilingEvent,
    KeyMetric,
    NotableQA,
    SegmentPerformance,
)
from src.summarize.llm_client import LLMClient

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """You are a senior equity research analyst summarizing an Indian listed company's quarterly earnings conference call transcript.

STRICT GROUNDING RULES:
1. NO HALLUCINATION: Every single number, target, segment name, analyst name, quote, and claim MUST appear explicitly in the provided transcript text.
2. If a field has no information in the text, return an empty list [] or omit it. Never invent or infer unstated numbers.
3. Preserve exact units and currency (e.g., INR Cr, %, bps, USD Mn) as stated in the transcript.
4. Return valid JSON only."""

_CHUNK_PROMPT_TEMPLATE = """Extract all factual signals from this excerpt (part {idx} of {total}) of the earnings call for {company} ({nse_symbol}, {quarter}).

Return a JSON object with these keys:
{{
  "management_commentary": ["concise factual highlight with exact context"],
  "guidance": ["explicit forward-looking target, margin/growth outlook, or capex plan"],
  "segment_performance": [{{"segment": "name", "notes": "factual performance"}}],
  "key_metrics": [{{"metric": "name", "value": "exact figure", "context": "period/comparison"}}],
  "notable_qa": [{{"question": "sharp analyst question", "answer": "management response", "asked_by": "analyst/firm name if stated else Analyst"}}],
  "risks": ["explicit headwind, regulatory issue, or concern raised"],
  "tone_observations": ["brief note on management tone in this section"]
}}

TRANSCRIPT EXCERPT:
\"\"\"
{chunk}
\"\"\""""

_REDUCE_PROMPT_TEMPLATE = """Synthesize the extracted chunk notes below into one clean, deduplicated, faithful earnings call summary for {company} ({nse_symbol}, {quarter}, call date {call_date}).

RULES:
- Deduplicate overlapping points from adjacent chunks.
- Do NOT add any facts not present in the extracted notes.
- `tldr` must be 3 to 5 crisp bullets a busy analyst can read in 20 seconds.
- `management_tone` should be one concise phrase (e.g., "Cautiously optimistic", "Confident on margins, watchful on rural demand") grounded in the tone observations.

Return JSON with this exact structure:
{{
  "tldr": ["..."],
  "management_commentary": ["..."],
  "guidance": ["..."],
  "segment_performance": [{{"segment": "...", "notes": "..."}}],
  "key_metrics": [{{"metric": "...", "value": "...", "context": "..."}}],
  "notable_qa": [{{"question": "...", "answer": "...", "asked_by": "..."}}],
  "risks": ["..."],
  "management_tone": "..."
}}

EXTRACTED CHUNK NOTES:
{notes_json}"""

_SINGLE_PASS_TEMPLATE = """Summarize this complete earnings conference call transcript for {company} ({nse_symbol}, {quarter}, call date {call_date}).

Return JSON with this exact structure:
{{
  "tldr": ["3 to 5 crisp bullets a busy analyst can read in 20 seconds"],
  "management_commentary": ["key highlights"],
  "guidance": ["explicit forward-looking statements and targets"],
  "segment_performance": [{{"segment": "...", "notes": "..."}}],
  "key_metrics": [{{"metric": "...", "value": "...", "context": "..."}}],
  "notable_qa": [{{"question": "...", "answer": "...", "asked_by": "..."}}],
  "risks": ["explicit risks or concerns flagged on the call"],
  "management_tone": "concise characterization of management tone"
}}

TRANSCRIPT:
\"\"\"
{transcript}
\"\"\""""


def chunk_transcript(
    text: str,
    max_chars: int = settings.chunk_max_chars,
    overlap_chars: int = settings.chunk_overlap_chars,
) -> List[str]:
    """Split a long transcript along paragraph/speaker boundaries with overlap."""
    if len(text) <= max_chars:
        return [text]

    paragraphs = text.split("\n\n")
    chunks: List[str] = []
    current: List[str] = []
    current_len = 0

    for para in paragraphs:
        para_len = len(para) + 2
        if current and current_len + para_len > max_chars:
            chunk_text = "\n\n".join(current)
            chunks.append(chunk_text)
            # Build overlap tail from the end of current paragraphs
            overlap: List[str] = []
            ov_len = 0
            for prev in reversed(current):
                if ov_len + len(prev) + 2 > overlap_chars and overlap:
                    break
                overlap.insert(0, prev)
                ov_len += len(prev) + 2
            current = overlap
            current_len = ov_len

        current.append(para)
        current_len += para_len

    if current:
        chunks.append("\n\n".join(current))
    return chunks


def _build_summary(filing: FilingEvent, data: Dict[str, Any]) -> ConcallSummary:
    return ConcallSummary(
        company=filing.company,
        scrip_code=filing.scrip_code,
        nse_symbol=filing.nse_symbol,
        sector=filing.sector,
        quarter=filing.quarter or "Latest Quarter",
        call_date=filing.announcement_date,
        source=filing.source.value,
        source_url=filing.source_url,
        tldr=data.get("tldr", []) or [],
        management_commentary=data.get("management_commentary", []) or [],
        guidance=data.get("guidance", []) or [],
        segment_performance=[
            SegmentPerformance(**s)
            for s in (data.get("segment_performance") or [])
            if isinstance(s, dict) and s.get("segment")
        ],
        key_metrics=[
            KeyMetric(**m)
            for m in (data.get("key_metrics") or [])
            if isinstance(m, dict) and m.get("metric")
        ],
        notable_qa=[
            NotableQA(**q)
            for q in (data.get("notable_qa") or [])
            if isinstance(q, dict) and q.get("question")
        ],
        risks=data.get("risks", []) or [],
        management_tone=data.get("management_tone"),
        filing_id=filing.filing_id,
    )


async def summarize_transcript(
    filing: FilingEvent, transcript_text: str, llm: LLMClient
) -> ConcallSummary:
    """Summarize a concall transcript using single-pass or map-reduce for long transcripts."""
    quarter = filing.quarter or "Latest Quarter"
    chunks = chunk_transcript(transcript_text)

    if len(chunks) == 1:
        logger.info("Summarizing %s in single pass (%d chars)", filing.nse_symbol, len(transcript_text))
        prompt = _SINGLE_PASS_TEMPLATE.format(
            company=filing.company,
            nse_symbol=filing.nse_symbol,
            quarter=quarter,
            call_date=filing.announcement_date,
            transcript=chunks[0],
        )
        data = await llm.generate_json(_SYSTEM_PROMPT, prompt)
        return _build_summary(filing, data)

    logger.info(
        "Summarizing %s via map-reduce across %d chunks (%d total chars)",
        filing.nse_symbol,
        len(chunks),
        len(transcript_text),
    )
    sem = asyncio.Semaphore(3)

    async def _map_chunk(idx: int, chunk: str) -> Dict[str, Any]:
        async with sem:
            prompt = _CHUNK_PROMPT_TEMPLATE.format(
                idx=idx + 1,
                total=len(chunks),
                company=filing.company,
                nse_symbol=filing.nse_symbol,
                quarter=quarter,
                chunk=chunk,
            )
            return await llm.generate_json(_SYSTEM_PROMPT, prompt)

    chunk_results = await asyncio.gather(
        *[_map_chunk(i, ch) for i, ch in enumerate(chunks)]
    )

    reduce_prompt = _REDUCE_PROMPT_TEMPLATE.format(
        company=filing.company,
        nse_symbol=filing.nse_symbol,
        quarter=quarter,
        call_date=filing.announcement_date,
        notes_json=json.dumps(chunk_results, indent=2, ensure_ascii=False),
    )
    final_data = await llm.generate_json(_SYSTEM_PROMPT, reduce_prompt)
    return _build_summary(filing, final_data)
