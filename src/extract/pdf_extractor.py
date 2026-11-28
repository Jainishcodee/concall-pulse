"""PDF transcript extractor with multi-column awareness, header/footer removal, and speaker normalization."""

import logging
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import fitz  # PyMuPDF

logger = logging.getLogger(__name__)

# Patterns for standalone page numbers and boilerplate footers
_PAGE_NUM_RE = re.compile(
    r"^\s*(?:page\s*\d+(?:\s*of\s*\d+)?|\d+\s*/\s*\d+|\-\s*\d+\s*\-|\d{1,3})\s*$",
    re.IGNORECASE,
)
_QUARTER_RE = re.compile(
    r"\b(Q[1-4]\s*[-]?\s*FY\s*['’]?\s*\d{2,4})\b",
    re.IGNORECASE,
)


@dataclass
class ExtractedTranscript:
    text: str
    page_count: int
    detected_quarter: Optional[str] = None
    is_scanned: bool = False


def _detect_columns(blocks: List[tuple], page_width: float) -> bool:
    """Heuristic to check if a page uses a two-column layout."""
    if len(blocks) < 4 or page_width <= 0:
        return False
    mid = page_width / 2.0
    left_only = 0
    right_only = 0
    spanning = 0
    for b in blocks:
        x0, _, x1, _, text, _, btype = b
        if btype != 0 or not text.strip():
            continue
        if x1 < mid + 15:
            left_only += 1
        elif x0 > mid - 15:
            right_only += 1
        else:
            spanning += 1
    return left_only >= 2 and right_only >= 2 and (left_only + right_only) > spanning * 2


def _sort_blocks_reading_order(blocks: List[tuple], page_width: float) -> List[tuple]:
    """Sort PyMuPDF text blocks in natural reading order (handling 2-column pages)."""
    text_blocks = [b for b in blocks if b[6] == 0 and b[4].strip()]
    if not _detect_columns(text_blocks, page_width):
        return sorted(text_blocks, key=lambda b: (round(b[1], 1), round(b[0], 1)))

    mid = page_width / 2.0
    top_banner = []
    left_col = []
    right_col = []
    bottom_banner = []

    for b in text_blocks:
        x0, y0, x1, _, _, _, _ = b
        if x0 < mid - 20 and x1 > mid + 20:
            # Wide block spanning both columns
            if y0 < 140:
                top_banner.append(b)
            else:
                bottom_banner.append(b)
        elif (x0 + x1) / 2.0 <= mid:
            left_col.append(b)
        else:
            right_col.append(b)

    top_banner.sort(key=lambda b: b[1])
    left_col.sort(key=lambda b: b[1])
    right_col.sort(key=lambda b: b[1])
    bottom_banner.sort(key=lambda b: b[1])
    return top_banner + left_col + right_col + bottom_banner


def _strip_repeated_headers_footers(pages_lines: List[List[str]]) -> List[List[str]]:
    """Remove lines that repeat across >= 40% of pages (headers, footers, watermarks)."""
    n_pages = len(pages_lines)
    if n_pages < 3:
        return pages_lines

    line_page_counts: Counter[str] = Counter()
    for lines in pages_lines:
        if len(lines) < 3:
            continue
        unique_lines = set()
        # Check only top/bottom edge lines for repeated headers/footers
        candidates = (lines[:2] + lines[-2:]) if len(lines) >= 6 else [lines[0], lines[-1]]
        for line in candidates:
            norm = re.sub(r"\d+", "#", line.strip())
            if norm and len(norm) > 3:
                unique_lines.add(norm)
        for u in unique_lines:
            line_page_counts[u] += 1

    threshold = max(3, int(n_pages * 0.4))
    repeated = {line for line, cnt in line_page_counts.items() if cnt >= threshold}

    cleaned_pages: List[List[str]] = []
    for lines in pages_lines:
        kept = []
        for idx, line in enumerate(lines):
            stripped = line.strip()
            if not stripped:
                continue
            if _PAGE_NUM_RE.match(stripped):
                continue
            is_edge = (
                (idx < 2 or idx >= len(lines) - 2)
                if len(lines) >= 6
                else (idx == 0 or idx == len(lines) - 1)
            )
            if is_edge:
                norm = re.sub(r"\d+", "#", stripped)
                if norm in repeated:
                    continue
            kept.append(stripped)
        cleaned_pages.append(kept)
    return cleaned_pages


def _normalize_speaker_turns(text: str) -> str:
    """Ensure speaker labels like 'Moderator:', 'Analyst:', 'Name:' start cleanly."""
    # Collapse excessive blank lines
    text = re.sub(r"\n{3,}", "\n\n", text)
    # Normalize common speaker label spacing
    text = re.sub(
        r"(?m)^([A-Z][A-Za-z.\s'()-]{2,45}):\s*",
        r"\n\1: ",
        text,
    )
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def extract_pdf_transcript(pdf_path: Path) -> ExtractedTranscript:
    """Extract clean, readable transcript text from a PDF file."""
    doc = fitz.open(pdf_path)
    page_count = len(doc)
    pages_lines: List[List[str]] = []
    total_chars = 0

    for page in doc:
        blocks = page.get_text("blocks")
        ordered = _sort_blocks_reading_order(blocks, page.rect.width)
        page_text = "\n".join(b[4].strip() for b in ordered)
        total_chars += len(page_text)
        lines = [ln.strip() for ln in page_text.splitlines() if ln.strip()]
        pages_lines.append(lines)

    doc.close()

    # Detect scanned / image-only PDFs (very low extracted character density)
    if page_count > 0 and (total_chars / page_count) < 80:
        logger.warning(
            "PDF %s appears to be scanned/image-only (%d chars across %d pages)",
            pdf_path.name,
            total_chars,
            page_count,
        )
        return ExtractedTranscript(
            text="",
            page_count=page_count,
            is_scanned=True,
        )

    cleaned_pages = _strip_repeated_headers_footers(pages_lines)
    joined = "\n\n".join("\n".join(lines) for lines in cleaned_pages if lines)
    normalized = _normalize_speaker_turns(joined)

    detected_quarter = None
    m = _QUARTER_RE.search(normalized[:4000])
    if m:
        detected_quarter = re.sub(r"[-’'\s]+", " ", m.group(1).upper()).strip()
        detected_quarter = re.sub(r"Q(\d)\s*FY\s*(\d+)", r"Q\1 FY\2", detected_quarter)

    return ExtractedTranscript(
        text=normalized,
        page_count=page_count,
        detected_quarter=detected_quarter,
        is_scanned=False,
    )
