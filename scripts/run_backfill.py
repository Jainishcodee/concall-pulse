"""One-shot backfill & sample generator: fetches latest transcripts from NSE & BSE, extracts text, and optionally summarizes."""

import asyncio
import json
import logging
from pathlib import Path

from src.config import DEFAULT_COMPANIES, settings
from src.extract.pdf_extractor import extract_pdf_transcript
from src.ingest.bse import BSEClient
from src.ingest.nse import NSEClient
from src.models import ExchangeSource
from src.store import PipelineStore
from src.summarize.llm_client import LLMClient, MissingAPIKeyError
from src.summarize.markdown import render_markdown
from src.summarize.summarizer import summarize_transcript

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
)
logger = logging.getLogger("backfill")


async def main() -> None:
    sample_dir = Path("sample_outputs")
    sample_dir.mkdir(parents=True, exist_ok=True)
    store = PipelineStore(settings.data_dir)
    nse = NSEClient()
    bse = BSEClient()
    llm = LLMClient()

    try:
        logger.info("Fetching recent announcements from NSE & BSE (lookback=120 days)...")
        nse_events, bse_events = await asyncio.gather(
            nse.fetch_announcements(DEFAULT_COMPANIES, lookback_days=120),
            bse.fetch_announcements(DEFAULT_COMPANIES, lookback_days=120),
            return_exceptions=True,
        )

        all_events = []
        if isinstance(nse_events, list):
            logger.info("NSE returned %d concall-related announcements", len(nse_events))
            all_events.extend(nse_events)
        else:
            logger.warning("NSE fetch error: %s", nse_events)

        if isinstance(bse_events, list):
            logger.info("BSE returned %d concall-related announcements", len(bse_events))
            all_events.extend(bse_events)
        else:
            logger.warning("BSE fetch error: %s", bse_events)

        # Keep latest non-audio transcript per company
        all_events.sort(key=lambda e: e.announcement_date, reverse=True)
        seen_symbols = set()
        for ev in all_events:
            if ev.is_audio_only:
                logger.info("[AUDIO-ONLY] %s (%s): %s", ev.nse_symbol, ev.announcement_date, ev.headline)
                continue
            if ev.nse_symbol in seen_symbols:
                continue
            seen_symbols.add(ev.nse_symbol)

            logger.info(
                "[TRANSCRIPT] %s | %s | %s | %s",
                ev.nse_symbol,
                ev.announcement_date,
                ev.source.value,
                ev.source_url,
            )

            pdf_path = store.pdfs_dir / f"{ev.nse_symbol}_{ev.announcement_date}_{ev.filing_id[:8]}.pdf"
            if not pdf_path.exists():
                client = nse if ev.source == ExchangeSource.NSE else bse
                pdf_bytes = await client.download_file(ev.source_url)
                pdf_path.write_bytes(pdf_bytes)

            extracted = extract_pdf_transcript(pdf_path)
            if extracted.is_scanned or not extracted.text.strip():
                logger.warning("Skipping %s: PDF appears scanned/empty", ev.nse_symbol)
                continue

            if extracted.detected_quarter and not ev.quarter:
                ev.quarter = extracted.detected_quarter

            comp_dir = sample_dir / ev.nse_symbol
            comp_dir.mkdir(parents=True, exist_ok=True)
            (comp_dir / "raw_transcript.txt").write_text(extracted.text, encoding="utf-8")
            logger.info(
                "Saved raw_transcript.txt for %s (%d pages, %d chars)",
                ev.nse_symbol,
                extracted.page_count,
                len(extracted.text),
            )

            try:
                summary = await summarize_transcript(ev, extracted.text, llm)
                md = render_markdown(summary)
                (comp_dir / "summary.json").write_text(
                    json.dumps(summary.model_dump(), indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                (comp_dir / "summary.md").write_text(md, encoding="utf-8")
                store.upsert_filing(ev)
                store.save_summary(ev.filing_id, summary, md)
                logger.info("Saved summary.json & summary.md for %s", ev.nse_symbol)
            except MissingAPIKeyError:
                logger.warning("LLM_API_KEY not set — skipping AI summary for %s (raw transcript saved)", ev.nse_symbol)
            except Exception as exc:
                logger.error("Summarization failed for %s: %s", ev.nse_symbol, exc)
    finally:
        await nse.close()
        await bse.close()


if __name__ == "__main__":
    asyncio.run(main())
