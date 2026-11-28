"""Real-time async watcher orchestrating Stage 1 -> 2 -> 3 -> WebSocket broadcast."""

import asyncio
import logging
from pathlib import Path
from typing import Awaitable, Callable, List, Optional

from src.config import DEFAULT_COMPANIES, TrackedCompany, settings
from src.extract.pdf_extractor import extract_pdf_transcript
from src.extract.xbrl_parser import parse_xbrl_file
from src.ingest.bse import BSEClient
from src.ingest.nse import NSEClient
from src.models import ExchangeSource, FilingEvent, FilingStatus
from src.store import PipelineStore
from src.summarize.llm_client import LLMClient, MissingAPIKeyError
from src.summarize.markdown import render_markdown
from src.summarize.summarizer import summarize_transcript

logger = logging.getLogger(__name__)

BroadcastFn = Callable[[dict], Awaitable[None]]


class ConcallWatcher:
    """Continuously watches NSE + BSE, processes new transcripts, and broadcasts summaries."""

    def __init__(
        self,
        store: PipelineStore,
        broadcast: Optional[BroadcastFn] = None,
        companies: Optional[List[TrackedCompany]] = None,
    ) -> None:
        self.store = store
        self.broadcast = broadcast
        self.companies = companies or DEFAULT_COMPANIES
        self.nse = NSEClient()
        self.bse = BSEClient()
        self.llm = LLMClient()
        self._stop_event: Optional[asyncio.Event] = None
        self._task: Optional[asyncio.Task] = None
        self.last_poll_at: Optional[str] = None
        self.is_running: bool = False

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self.is_running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("ConcallWatcher started (interval=%ds)", settings.poll_interval_seconds)

    async def stop(self) -> None:
        if self._stop_event:
            self._stop_event.set()
        self.is_running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await self.nse.close()
        await self.bse.close()
        logger.info("ConcallWatcher stopped")

    async def _run_loop(self) -> None:
        # Initial lookback on startup to catch the latest available quarter
        await self.poll_once(lookback_days=120)
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=settings.poll_interval_seconds
                )
            except asyncio.TimeoutError:
                await self.poll_once(lookback_days=7)

    async def poll_once(self, lookback_days: int = 7) -> int:
        """Poll both exchanges once and process any newly discovered filings."""
        from datetime import datetime, timezone

        self.last_poll_at = datetime.now(timezone.utc).isoformat()
        logger.info("Polling NSE & BSE (lookback=%d days)...", lookback_days)

        nse_events, bse_events = await asyncio.gather(
            self.nse.fetch_announcements(self.companies, lookback_days=lookback_days),
            self.bse.fetch_announcements(self.companies, lookback_days=lookback_days),
            return_exceptions=True,
        )

        combined: List[FilingEvent] = []
        if isinstance(nse_events, list):
            combined.extend(nse_events)
        else:
            logger.error("NSE poll failed: %s", nse_events)

        if isinstance(bse_events, list):
            combined.extend(bse_events)
        else:
            logger.error("BSE poll failed: %s", bse_events)

        # Sort newest first and keep at most latest transcript per company on initial backfill
        combined.sort(key=lambda e: e.announcement_date, reverse=True)
        processed = 0
        for ev in combined:
            if self._stop_event and self._stop_event.is_set():
                break
            if await self.process_filing(ev):
                processed += 1

        logger.info("Poll complete: %d new filing(s) processed", processed)
        return processed

    async def process_filing(self, filing: FilingEvent) -> bool:
        """Run Stages 1 -> 2 -> 3 -> 4 for a single filing. Returns True if newly processed."""
        if self.store.has_filing(filing.filing_id):
            return False

        if filing.is_audio_only:
            filing.status = FilingStatus.AUDIO_ONLY
            self.store.upsert_filing(filing)
            await self._emit(
                {
                    "event": "filing_audio_only",
                    "data": filing.model_dump(),
                }
            )
            return True

        # Cross-exchange deduplication (e.g., same transcript on both NSE & BSE)
        if self.store.has_duplicate_transcript(
            filing.nse_symbol, filing.announcement_date, filing.quarter
        ):
            logger.debug(
                "Skipping duplicate transcript for %s on %s (%s)",
                filing.nse_symbol,
                filing.announcement_date,
                filing.source.value,
            )
            return False

        self.store.upsert_filing(filing)

        try:
            # Stage 1: Download PDF (cached if already on disk)
            pdf_filename = f"{filing.nse_symbol}_{filing.announcement_date}_{filing.filing_id[:8]}.pdf"
            pdf_path = self.store.pdfs_dir / pdf_filename
            if not pdf_path.exists():
                client = self.nse if filing.source == ExchangeSource.NSE else self.bse
                pdf_bytes = await client.download_file(filing.source_url)
                pdf_path.write_bytes(pdf_bytes)

            filing.pdf_path = str(pdf_path)
            filing.status = FilingStatus.DOWNLOADED
            self.store.upsert_filing(filing)

            # Optional XBRL metadata enrichment
            if filing.xbrl_url:
                try:
                    xbrl_path = self.store.xbrl_dir / f"{filing.filing_id[:8]}.xml"
                    if not xbrl_path.exists():
                        xbrl_bytes = await self.nse.download_file(filing.xbrl_url)
                        xbrl_path.write_bytes(xbrl_bytes)
                    filing.xbrl_path = str(xbrl_path)
                    xmeta = parse_xbrl_file(xbrl_path)
                    if xmeta.quarter and not filing.quarter:
                        filing.quarter = xmeta.quarter
                except Exception as exc:
                    logger.debug("XBRL fetch/parse skipped: %s", exc)

            # Stage 2: Extract clean text
            extracted = extract_pdf_transcript(pdf_path)
            if extracted.is_scanned or not extracted.text.strip():
                raise ValueError("PDF appears scanned/image-only or yielded empty text")

            if extracted.detected_quarter and not filing.quarter:
                filing.quarter = extracted.detected_quarter

            txt_path = self.store.transcripts_dir / f"{filing.nse_symbol}_{filing.announcement_date}_{filing.filing_id[:8]}.txt"
            txt_path.write_text(extracted.text, encoding="utf-8")
            filing.transcript_path = str(txt_path)
            filing.status = FilingStatus.EXTRACTED
            self.store.upsert_filing(filing)

            # Stage 3: Summarize via LLM
            summary = await summarize_transcript(filing, extracted.text, self.llm)
            md_text = render_markdown(summary)
            self.store.save_summary(filing.filing_id, summary, md_text)

            filing.status = FilingStatus.SUMMARIZED
            self.store.upsert_filing(filing)

            # Stage 4: Stream over WebSocket
            payload = summary.model_dump()
            payload["markdown"] = md_text
            await self._emit({"event": "new_summary", "data": payload})
            logger.info("Summarized & streamed %s (%s)", filing.nse_symbol, summary.quarter)
            return True

        except MissingAPIKeyError as exc:
            filing.status = FilingStatus.FAILED
            filing.error_message = str(exc)
            self.store.upsert_filing(filing)
            logger.warning("Cannot summarize %s: %s", filing.nse_symbol, exc)
            return False
        except Exception as exc:
            filing.status = FilingStatus.FAILED
            filing.error_message = str(exc)
            self.store.upsert_filing(filing)
            logger.error("Failed processing %s: %s", filing.nse_symbol, exc)
            return False

    async def _emit(self, message: dict) -> None:
        if self.broadcast:
            await self.broadcast(message)
