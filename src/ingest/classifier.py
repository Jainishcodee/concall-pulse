"""Classification and deterministic ID helpers for NSE/BSE announcements."""

import hashlib
import re
from typing import Optional, Tuple

_TRANSCRIPT_KEYWORDS = (
    "transcript",
    "earnings call transcript",
    "conference call transcript",
    "concall transcript",
    "analyst call transcript",
    "investor call transcript",
)

_MEET_CONTEXT_KEYWORDS = (
    "analyst",
    "institutional investor",
    "earnings call",
    "conference call",
    "concall",
    "investors call",
    "post results",
)

_AUDIO_ONLY_KEYWORDS = (
    "audio recording",
    "video recording",
    "audio/video",
    "webcast recording",
    "recording of",
)

_EXCLUDE_KEYWORDS = (
    "schedule of analyst",
    "intimation of schedule",
    "notice of analyst",
    "investor presentation",
    "press release",
    "board meeting",
    "trading window",
    "postal ballot",
    "outcome of board",
)


def classify_announcement(
    headline: str, category: str = "", attachment_name: str = ""
) -> Tuple[bool, bool]:
    """Return (is_relevant_concall, is_audio_only) for a corporate announcement."""
    text = f"{headline} {category}".lower()

    has_transcript = any(kw in text for kw in _TRANSCRIPT_KEYWORDS) or (
        "transcript" in text and any(kw in text for kw in _MEET_CONTEXT_KEYWORDS)
    )
    has_audio = any(kw in text for kw in _AUDIO_ONLY_KEYWORDS)

    if has_transcript:
        # Must have a PDF attachment (or URL) to be a downloadable transcript
        if attachment_name and not attachment_name.lower().endswith(".pdf"):
            return (False, False)
        return (True, False)

    if has_audio and any(kw in text for kw in _MEET_CONTEXT_KEYWORDS):
        # Bonus feature: gracefully track audio-only filings when transcript is not yet up
        return (True, True)

    if any(kw in text for kw in _EXCLUDE_KEYWORDS):
        return (False, False)

    return (False, False)


def extract_quarter_hint(text: str) -> Optional[str]:
    """Best-effort quarter extraction from announcement headline."""
    m = re.search(r"\b(Q[1-4]\s*[-]?\s*FY\s*['’]?\s*\d{2,4})\b", text, re.IGNORECASE)
    if m:
        q = re.sub(r"[-’'\s]+", " ", m.group(1).upper()).strip()
        return re.sub(r"Q(\d)\s*FY\s*(\d+)", r"Q\1 FY\2", q)
    return None


def make_filing_id(
    nse_symbol: str, source: str, announcement_date: str, unique_ref: str
) -> str:
    """Create a stable, deterministic ID for a filing."""
    raw = f"{nse_symbol.upper()}|{source.upper()}|{announcement_date}|{unique_ref}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
