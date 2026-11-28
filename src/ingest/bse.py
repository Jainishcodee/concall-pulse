"""BSE India corporate announcements API client with rate limiting and attachment fallback."""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import List, Optional

import httpx

from src.config import TrackedCompany, settings
from src.ingest.classifier import (
    classify_announcement,
    extract_quarter_hint,
    make_filing_id,
)
from src.models import ExchangeSource, FilingEvent

logger = logging.getLogger(__name__)

_BSE_API_URL = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
_BSE_ATTACH_LIVE = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/"
_BSE_ATTACH_HIS = "https://www.bseindia.com/xml-data/corpfiling/AttachHis/"

_BSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Origin": "https://www.bseindia.com",
    "Referer": "https://www.bseindia.com/",
}


class BSEClient:
    """Async client for BSE corporate announcements."""

    def __init__(self) -> None:
        self._client: Optional[httpx.AsyncClient] = None
        self._last_request_ts: float = 0.0

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                headers=_BSE_HEADERS,
                timeout=30.0,
                follow_redirects=True,
            )
        return self._client

    async def _throttle(self) -> None:
        now = asyncio.get_event_loop().time()
        elapsed = now - self._last_request_ts
        if elapsed < settings.bse_min_delay_sec:
            await asyncio.sleep(settings.bse_min_delay_sec - elapsed)
        self._last_request_ts = asyncio.get_event_loop().time()

    async def fetch_announcements(
        self,
        companies: List[TrackedCompany],
        lookback_days: int = 90,
    ) -> List[FilingEvent]:
        """Fetch recent concall transcript announcements for tracked companies from BSE."""
        to_dt = datetime.now()
        from_dt = to_dt - timedelta(days=lookback_days)
        from_str = from_dt.strftime("%Y%m%d")
        to_str = to_dt.strftime("%Y%m%d")

        client = await self._get_client()
        events: List[FilingEvent] = []

        for company in companies:
            params = {
                "pageno": 1,
                "strCat": -1,
                "strPrevDate": from_str,
                "strToDate": to_str,
                "strSearch": "P",
                "strscrip": company.bse_scrip_code,
                "strType": "C",
                "subcategory": -1,
            }
            rows = await self._get_rows(client, params)
            for row in rows:
                ev = self._parse_row(row, company)
                if ev:
                    events.append(ev)

        return events

    async def _get_rows(self, client: httpx.AsyncClient, params: dict) -> list:
        for attempt in range(3):
            await self._throttle()
            try:
                resp = await client.get(_BSE_API_URL, params=params)
                if resp.status_code == 429:
                    await asyncio.sleep(2 ** (attempt + 1))
                    continue
                resp.raise_for_status()
                payload = resp.json()
                return payload.get("Table", []) if isinstance(payload, dict) else []
            except (httpx.RequestError, httpx.HTTPStatusError, ValueError) as exc:
                logger.warning("BSE request error (attempt %d/3): %s", attempt + 1, exc)
                await asyncio.sleep(1.5 * (attempt + 1))
        return []

    def _parse_row(self, row: dict, company: TrackedCompany) -> Optional[FilingEvent]:
        headline = str(row.get("HEADLINE") or row.get("NEWSSUB") or "").strip()
        category = str(row.get("CATEGORYNAME") or "").strip()
        subcat = str(row.get("SUBCATNAME") or "").strip()
        att_name = str(row.get("ATTACHMENTNAME") or "").strip()

        is_relevant, is_audio = classify_announcement(
            headline, f"{category} {subcat}", att_name
        )
        if not is_relevant:
            return None

        if not att_name and not is_audio:
            return None

        source_url = (
            f"{_BSE_ATTACH_LIVE}{att_name}"
            if att_name
            else str(row.get("NSURL") or "https://www.bseindia.com/")
        )
        raw_dt = str(row.get("NEWS_DT") or row.get("DT_TM") or "").strip()
        iso_date = self._parse_date(raw_dt)
        quarter = extract_quarter_hint(headline)
        news_id = str(row.get("NEWSID") or att_name or headline[:40])

        return FilingEvent(
            filing_id=make_filing_id(company.nse_symbol, "BSE", iso_date, news_id),
            company=company.name,
            nse_symbol=company.nse_symbol,
            scrip_code=company.bse_scrip_code,
            sector=company.sector,
            source=ExchangeSource.BSE,
            source_url=source_url,
            xbrl_url=None,
            headline=headline[:300],
            category=f"{category} / {subcat}".strip(" /"),
            announcement_date=iso_date,
            quarter=quarter,
            is_audio_only=is_audio,
        )

    @staticmethod
    def _parse_date(raw_dt: str) -> str:
        if not raw_dt:
            return datetime.now().strftime("%Y-%m-%d")
        # BSE returns ISO-like strings e.g. '2025-07-24T18:45:12.123'
        if len(raw_dt) >= 10 and raw_dt[4] == "-" and raw_dt[7] == "-":
            return raw_dt[:10]
        return datetime.now().strftime("%Y-%m-%d")

    async def download_file(self, url: str) -> bytes:
        client = await self._get_client()
        await self._throttle()
        resp = await client.get(url)
        if resp.status_code == 404 and _BSE_ATTACH_LIVE in url:
            fallback_url = url.replace(_BSE_ATTACH_LIVE, _BSE_ATTACH_HIS)
            await self._throttle()
            resp = await client.get(fallback_url)
        resp.raise_for_status()
        return resp.content

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
