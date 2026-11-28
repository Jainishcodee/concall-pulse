"""NSE India corporate announcements client with session/cookie management and rate limiting."""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import httpx

from src.config import TrackedCompany, settings
from src.ingest.classifier import (
    classify_announcement,
    extract_quarter_hint,
    make_filing_id,
)
from src.models import ExchangeSource, FilingEvent

logger = logging.getLogger(__name__)

_NSE_BASE = "https://www.nseindia.com"
_NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
    "Connection": "keep-alive",
}


class NSEClient:
    """Async client for NSE corporate announcements."""

    def __init__(self) -> None:
        self._client: Optional[httpx.AsyncClient] = None
        self._last_request_ts: float = 0.0
        self._cookies_warmed: bool = False

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                headers=_NSE_HEADERS,
                timeout=30.0,
                follow_redirects=True,
            )
            self._cookies_warmed = False
        return self._client

    async def _throttle(self) -> None:
        now = asyncio.get_event_loop().time()
        elapsed = now - self._last_request_ts
        if elapsed < settings.nse_min_delay_sec:
            await asyncio.sleep(settings.nse_min_delay_sec - elapsed)
        self._last_request_ts = asyncio.get_event_loop().time()

    async def _warm_cookies(self, client: httpx.AsyncClient) -> None:
        if self._cookies_warmed:
            return
        try:
            await self._throttle()
            await client.get(
                f"{_NSE_BASE}/companies-listing/corporate-filings-announcements",
                headers={
                    **_NSE_HEADERS,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                },
            )
            self._cookies_warmed = True
        except Exception as exc:
            logger.debug("NSE cookie warmup failed: %s", exc)

    async def _get_json(self, url: str, params: Optional[dict] = None) -> list:
        client = await self._get_client()
        await self._warm_cookies(client)

        for attempt in range(3):
            await self._throttle()
            try:
                resp = await client.get(url, params=params)
                if resp.status_code in (401, 403):
                    # Refresh cookies and retry
                    self._cookies_warmed = False
                    await self._warm_cookies(client)
                    continue
                if resp.status_code == 429:
                    await asyncio.sleep(2 ** (attempt + 1))
                    continue
                resp.raise_for_status()
                data = resp.json()
                return data if isinstance(data, list) else []
            except (httpx.RequestError, httpx.HTTPStatusError, ValueError) as exc:
                logger.warning("NSE request error (attempt %d/3): %s", attempt + 1, exc)
                await asyncio.sleep(1.5 * (attempt + 1))
        return []

    async def fetch_announcements(
        self,
        companies: List[TrackedCompany],
        lookback_days: int = 90,
    ) -> List[FilingEvent]:
        """Fetch recent concall transcript announcements for tracked companies from NSE."""
        by_symbol: Dict[str, TrackedCompany] = {
            c.nse_symbol.upper(): c for c in companies
        }
        to_dt = datetime.now()
        from_dt = to_dt - timedelta(days=lookback_days)
        from_str = from_dt.strftime("%d-%m-%Y")
        to_str = to_dt.strftime("%d-%m-%Y")

        events: List[FilingEvent] = []
        for symbol, company in by_symbol.items():
            rows = await self._get_json(
                f"{_NSE_BASE}/api/corporate-announcements",
                params={
                    "index": "equities",
                    "symbol": symbol,
                    "from_date": from_str,
                    "to_date": to_str,
                },
            )
            for row in rows:
                event = self._parse_row(row, company)
                if event:
                    events.append(event)

        return events

    def _parse_row(self, row: dict, company: TrackedCompany) -> Optional[FilingEvent]:
        desc = str(row.get("desc") or "").strip()
        att_text = str(row.get("attchmntText") or "").strip()
        att_file = str(row.get("attchmntFile") or "").strip()
        headline = f"{desc} — {att_text}" if att_text and att_text != desc else desc

        is_relevant, is_audio = classify_announcement(headline, desc, att_file)
        if not is_relevant:
            return None

        if not att_file and not is_audio:
            return None

        source_url = (
            att_file
            if att_file.startswith("http")
            else f"{_NSE_BASE}/{att_file.lstrip('/')}"
            if att_file
            else f"{_NSE_BASE}/companies-listing/corporate-filings-announcements"
        )

        raw_dt = str(row.get("an_dt") or row.get("sort_date") or "").strip()
        iso_date = self._parse_date(raw_dt)
        quarter = extract_quarter_hint(headline)
        seq_id = str(row.get("seq_id") or att_file or headline[:40])

        return FilingEvent(
            filing_id=make_filing_id(company.nse_symbol, "NSE", iso_date, seq_id),
            company=company.name,
            nse_symbol=company.nse_symbol,
            scrip_code=company.bse_scrip_code,
            sector=company.sector,
            source=ExchangeSource.NSE,
            source_url=source_url,
            xbrl_url=row.get("xbrl") or None,
            headline=headline[:300],
            category=desc,
            announcement_date=iso_date,
            quarter=quarter,
            is_audio_only=is_audio,
        )

    @staticmethod
    def _parse_date(raw_dt: str) -> str:
        for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(raw_dt[:19], fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        return datetime.now().strftime("%Y-%m-%d")

    async def download_file(self, url: str) -> bytes:
        client = await self._get_client()
        await self._warm_cookies(client)
        await self._throttle()
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.content

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
