"""SQLite persistence, deduplication, and artifact caching for filings and summaries."""

import json
import sqlite3
from pathlib import Path
from typing import List, Optional

from src.models import ConcallSummary, FilingEvent, FilingStatus


class PipelineStore:
    """Thread-safe SQLite store for tracking filings and storing summaries."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.pdfs_dir = self.data_dir / "pdfs"
        self.xbrl_dir = self.data_dir / "xbrl"
        self.transcripts_dir = self.data_dir / "transcripts"
        self.summaries_dir = self.data_dir / "summaries"
        for d in (self.pdfs_dir, self.xbrl_dir, self.transcripts_dir, self.summaries_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.db_path = self.data_dir / "pipeline.db"
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS filings (
                    filing_id TEXT PRIMARY KEY,
                    company TEXT NOT NULL,
                    nse_symbol TEXT NOT NULL,
                    scrip_code TEXT NOT NULL,
                    sector TEXT,
                    source TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    xbrl_url TEXT,
                    headline TEXT NOT NULL,
                    category TEXT DEFAULT '',
                    announcement_date TEXT NOT NULL,
                    quarter TEXT,
                    is_audio_only INTEGER DEFAULT 0,
                    status TEXT NOT NULL,
                    pdf_path TEXT,
                    xbrl_path TEXT,
                    transcript_path TEXT,
                    error_message TEXT,
                    detected_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_filings_symbol_date
                ON filings (nse_symbol, announcement_date)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS summaries (
                    filing_id TEXT PRIMARY KEY,
                    nse_symbol TEXT NOT NULL,
                    scrip_code TEXT NOT NULL,
                    company TEXT NOT NULL,
                    sector TEXT,
                    quarter TEXT NOT NULL,
                    call_date TEXT NOT NULL,
                    source TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    summary_md TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    FOREIGN KEY (filing_id) REFERENCES filings (filing_id)
                )
                """
            )
            conn.commit()

    def has_filing(self, filing_id: str) -> bool:
        """Check whether a filing_id has already been recorded."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM filings WHERE filing_id = ?", (filing_id,)
            ).fetchone()
            return row is not None

    def has_duplicate_transcript(
        self, nse_symbol: str, announcement_date: str, quarter: Optional[str] = None
    ) -> bool:
        """Cross-exchange deduplication: check if a non-audio transcript already exists
        for the same company on the same date (or same quarter within recent filings).
        """
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM filings
                WHERE nse_symbol = ?
                  AND is_audio_only = 0
                  AND status != 'failed'
                  AND (announcement_date = ? OR (? IS NOT NULL AND quarter = ?))
                LIMIT 1
                """,
                (nse_symbol, announcement_date, quarter, quarter),
            ).fetchone()
            return row is not None

    def upsert_filing(self, filing: FilingEvent) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO filings (
                    filing_id, company, nse_symbol, scrip_code, sector,
                    source, source_url, xbrl_url, headline, category,
                    announcement_date, quarter, is_audio_only, status,
                    pdf_path, xbrl_path, transcript_path, error_message, detected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(filing_id) DO UPDATE SET
                    quarter = COALESCE(excluded.quarter, filings.quarter),
                    status = excluded.status,
                    pdf_path = COALESCE(excluded.pdf_path, filings.pdf_path),
                    xbrl_path = COALESCE(excluded.xbrl_path, filings.xbrl_path),
                    transcript_path = COALESCE(excluded.transcript_path, filings.transcript_path),
                    error_message = excluded.error_message
                """,
                (
                    filing.filing_id,
                    filing.company,
                    filing.nse_symbol,
                    filing.scrip_code,
                    filing.sector,
                    filing.source.value,
                    filing.source_url,
                    filing.xbrl_url,
                    filing.headline,
                    filing.category,
                    filing.announcement_date,
                    filing.quarter,
                    1 if filing.is_audio_only else 0,
                    filing.status.value,
                    filing.pdf_path,
                    filing.xbrl_path,
                    filing.transcript_path,
                    filing.error_message,
                    filing.detected_at,
                ),
            )
            conn.commit()

    def save_summary(
        self, filing_id: str, summary: ConcallSummary, markdown_text: str
    ) -> None:
        summary_dict = summary.model_dump()
        summary_json_str = json.dumps(summary_dict, indent=2, ensure_ascii=False)

        # Persist JSON and Markdown artifacts to disk for easy inspection/caching
        safe_name = f"{summary.nse_symbol}_{summary.call_date}_{filing_id[:8]}"
        (self.summaries_dir / f"{safe_name}.json").write_text(
            summary_json_str, encoding="utf-8"
        )
        (self.summaries_dir / f"{safe_name}.md").write_text(
            markdown_text, encoding="utf-8"
        )

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO summaries (
                    filing_id, nse_symbol, scrip_code, company, sector,
                    quarter, call_date, source, summary_json, summary_md, generated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(filing_id) DO UPDATE SET
                    summary_json = excluded.summary_json,
                    summary_md = excluded.summary_md,
                    generated_at = excluded.generated_at
                """,
                (
                    filing_id,
                    summary.nse_symbol,
                    summary.scrip_code,
                    summary.company,
                    summary.sector,
                    summary.quarter,
                    summary.call_date,
                    summary.source,
                    summary_json_str,
                    markdown_text,
                    summary.generated_at,
                ),
            )
            conn.commit()

    def list_filings(self, limit: int = 50) -> List[FilingEvent]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM filings ORDER BY announcement_date DESC, detected_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            FilingEvent(
                filing_id=r["filing_id"],
                company=r["company"],
                nse_symbol=r["nse_symbol"],
                scrip_code=r["scrip_code"],
                sector=r["sector"],
                source=r["source"],
                source_url=r["source_url"],
                xbrl_url=r["xbrl_url"],
                headline=r["headline"],
                category=r["category"],
                announcement_date=r["announcement_date"],
                quarter=r["quarter"],
                is_audio_only=bool(r["is_audio_only"]),
                status=FilingStatus(r["status"]),
                pdf_path=r["pdf_path"],
                xbrl_path=r["xbrl_path"],
                transcript_path=r["transcript_path"],
                error_message=r["error_message"],
                detected_at=r["detected_at"],
            )
            for r in rows
        ]

    def list_summaries(self, symbol: Optional[str] = None, limit: int = 50) -> List[dict]:
        with self._connect() as conn:
            if symbol:
                rows = conn.execute(
                    """
                    SELECT filing_id, summary_json, summary_md, generated_at
                    FROM summaries
                    WHERE UPPER(nse_symbol) = UPPER(?)
                    ORDER BY call_date DESC, generated_at DESC
                    LIMIT ?
                    """,
                    (symbol, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT filing_id, summary_json, summary_md, generated_at
                    FROM summaries
                    ORDER BY call_date DESC, generated_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()

        results = []
        for r in rows:
            data = json.loads(r["summary_json"])
            data["filing_id"] = r["filing_id"]
            data["markdown"] = r["summary_md"]
            results.append(data)
        return results

    def get_summary(self, filing_id: str) -> Optional[dict]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT filing_id, summary_json, summary_md FROM summaries WHERE filing_id = ?",
                (filing_id,),
            ).fetchone()
        if not row:
            return None
        data = json.loads(row["summary_json"])
        data["filing_id"] = row["filing_id"]
        data["markdown"] = row["summary_md"]
        return data
