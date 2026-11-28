"""Pydantic data models for filings, extracted text, and structured summaries."""

from datetime import datetime, timezone
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field


class ExchangeSource(str, Enum):
    NSE = "NSE"
    BSE = "BSE"


class FilingStatus(str, Enum):
    DETECTED = "detected"
    DOWNLOADED = "downloaded"
    EXTRACTED = "extracted"
    SUMMARIZED = "summarized"
    AUDIO_ONLY = "audio_only"
    FAILED = "failed"


class FilingEvent(BaseModel):
    """Normalized corporate announcement representing a concall transcript filing."""

    filing_id: str  # Deterministic dedup key (e.g., hash of company + date + attachment/title)
    company: str
    nse_symbol: str
    scrip_code: str
    sector: Optional[str] = None
    source: ExchangeSource
    source_url: str
    xbrl_url: Optional[str] = None
    headline: str
    category: str = ""
    announcement_date: str  # ISO date YYYY-MM-DD
    quarter: Optional[str] = None
    is_audio_only: bool = False
    status: FilingStatus = FilingStatus.DETECTED
    pdf_path: Optional[str] = None
    xbrl_path: Optional[str] = None
    transcript_path: Optional[str] = None
    error_message: Optional[str] = None
    detected_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class SegmentPerformance(BaseModel):
    segment: str
    notes: str


class KeyMetric(BaseModel):
    metric: str
    value: str
    context: str


class NotableQA(BaseModel):
    question: str
    answer: str
    asked_by: str = "Analyst"


class ConcallSummary(BaseModel):
    """Structured output schema for an earnings conference call summary.

    Extends the assignment schema with `sector`, `sentiment`, `confidence_notes`,
    and `generated_at` while remaining backwards-compatible with all required fields.
    """

    company: str
    scrip_code: str
    nse_symbol: str
    sector: Optional[str] = None
    quarter: str
    call_date: str
    source: str
    source_url: str
    tldr: List[str] = Field(default_factory=list)
    management_commentary: List[str] = Field(default_factory=list)
    guidance: List[str] = Field(default_factory=list)
    segment_performance: List[SegmentPerformance] = Field(default_factory=list)
    key_metrics: List[KeyMetric] = Field(default_factory=list)
    notable_qa: List[NotableQA] = Field(default_factory=list)
    risks: List[str] = Field(default_factory=list)
    management_tone: Optional[str] = None
    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    filing_id: Optional[str] = None
