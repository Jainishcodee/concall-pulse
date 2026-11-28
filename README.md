# Concall Pulse — Real-Time NSE/BSE Earnings Call Pipeline

An end-to-end, unattended pipeline that watches NSE and BSE corporate announcements for earnings conference call ("concall") transcripts, extracts clean text from multi-column PDFs and XBRL metadata, produces grounded structured AI summaries via map-reduce, and streams them to a minimal web UI and WebSocket feed.

---

## Architecture

```
[ 1. WATCH & INGEST ] ──▶ [ 2. EXTRACT ] ──▶ [ 3. SUMMARIZE ] ──▶ [ 4. SERVE & STREAM ]
 NSE + BSE Poller          PyMuPDF + XBRL     Map-Reduce LLM       FastAPI + Web UI
 Deduplication + Cache     Header/Footer      Strict Grounding     WebSocket /ws/feed
 Audio-Only Detection      Speaker Turns      JSON + Markdown      SQLite Persistence
```

### Module Layout
- `main.py` — Single-command entrypoint starting the FastAPI server, WebSocket hub, and background watcher.
- `src/config.py` — Pydantic settings (`LLM_PROVIDER`, `LLM_API_KEY`, poll interval, chunking params) and the tracked company universe (8 companies across Banking, IT, Auto, and Pharma).
- `src/ingest/` — `nse.py` (cookie warmup + corporate-announcements API), `bse.py` (BSE announcements API + `AttachLive`/`AttachHis` fallback), `classifier.py` (transcript vs. audio-only vs. schedule/noise filtering), and `watcher.py` (async polling loop + cross-exchange deduplication).
- `src/extract/` — `pdf_extractor.py` (PyMuPDF block-level reading order for multi-column layouts, repeated header/footer & page-number stripping, speaker-turn normalization, scanned-PDF detection) and `xbrl_parser.py` (XML metadata extraction).
- `src/summarize/` — `llm_client.py` (async JSON-mode client for Gemini, OpenAI, Groq, or OpenRouter with exponential backoff), `summarizer.py` (single-pass or bounded-concurrency map-reduce for 15–50+ page transcripts), and `markdown.py` (human-readable Markdown renderer).
- `src/serve/` — `app.py` (REST API + `/ws/feed` WebSocket broadcaster) and `static/index.html` (zero-build dark-mode UI with live WebSocket updates).
- `src/store.py` — SQLite persistence (`data/pipeline.db`) and local artifact caching (`data/pdfs/`, `data/transcripts/`, `data/summaries/`).

---

## Setup & How to Run

### 1. Create virtual environment & install dependencies
```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Configure environment variables
Copy `.env.example` to `.env` and add your LLM API key (never commit `.env`):
```bash
cp .env.example .env
```
Example `.env` using Google Gemini (free tier works well):
```env
LLM_PROVIDER=gemini
LLM_API_KEY=your_gemini_api_key
LLM_MODEL=gemini-2.5-flash
POLL_INTERVAL_SECONDS=60
```
*(Also supports `LLM_PROVIDER=groq`, `openai`, or `openrouter` with `LLM_BASE_URL`.)*

### 3. Run the full pipeline (One Command)
```bash
python main.py
```
- **Web UI:** http://localhost:8000
- **WebSocket Feed:** `ws://localhost:8000/ws/feed`
- **API Docs:** http://localhost:8000/docs

On startup, the watcher runs an initial 120-day lookback to ingest the latest available quarter for all tracked companies, then polls continuously every `POLL_INTERVAL_SECONDS`.

### 4. Run Backfill / Sample Generator Only
```bash
python -m scripts.run_backfill
```

### 5. Run Tests
```bash
pytest -v
```

---

## Design Decisions & Trade-Offs

1. **Map-Reduce for Long Transcripts (`src/summarize/summarizer.py`)**
   - *Choice:* Split transcripts >24,000 chars along paragraph/speaker boundaries with 1,200-char overlap, extract grounded facts per chunk in parallel (`Semaphore(3)`), then merge in a Reduce pass.
   - *Trade-off:* Uses more LLM calls than stuffing 100k+ chars into one giant prompt, but avoids context-window truncation, keeps attention sharp on dense Q&A tables, and works reliably even on smaller-context free-tier models (e.g., Groq).

2. **Schema Extensions (`src/models.py`)**
   - *Choice:* Kept every field from the assignment schema (`company`, `scrip_code`, `nse_symbol`, `quarter`, `call_date`, `source`, `source_url`, `tldr`, `management_commentary`, `guidance`, `segment_performance`, `key_metrics`, `notable_qa`, `risks`) and added `sector`, `management_tone`, `generated_at`, and `filing_id`.
   - *Why:* `sector` enables sector-level filtering in the UI, `management_tone` captures qualitative sentiment, and `filing_id` gives downstream WebSocket consumers a stable idempotency key.

3. **SQLite + Local File Cache (`src/store.py`)**
   - *Choice:* Embedded SQLite (`pipeline.db`) + disk cache for PDFs, extracted text, JSON, and Markdown instead of Postgres/Redis.
   - *Trade-off:* Zero external infra needed for a single-node service; easy to swap for Postgres + S3 later.

4. **Cross-Exchange Deduplication**
   - Companies file the exact same transcript PDF on both NSE and BSE. We deduplicate on `(nse_symbol, announcement_date)` and `(nse_symbol, quarter)` so the same call isn't downloaded and summarized twice.

5. **Zero-Build Frontend (`src/serve/static/index.html`)**
   - Vanilla HTML/CSS/JS served directly by FastAPI—no Node.js toolchain needed, keeping the one-command startup (`python main.py`) fast and self-contained.

---

## Limitations & Known Issues

- **BSE 403 / WAF Friction:** `api.bseindia.com` frequently returns `403 Forbidden` to standard HTTP clients (`httpx`) due to TLS/WAF fingerprinting. In practice, NSE (`nseindia.com`) reliably serves `200 OK` after cookie warmup on `/companies-listing/corporate-filings-announcements` and covers all tracked large-cap companies.
- **Link-Only Intimations:** Some companies (e.g., `DRREDDY` in our test run) occasionally file a 1-page PDF cover letter containing a URL to their investor relations page instead of attaching the full transcript PDF. The pipeline flags these cleanly rather than hallucinating.
- **Scanned PDFs:** Image-only/scanned PDFs are detected via low character density (`< 80 chars/page`) and skipped with a warning; an OCR fallback (`pytesseract` / `pdf2image`) is not yet wired in.

---

## What I'd Do With More Time

- **OCR Fallback:** Wire `pytesseract` or a vision-LLM fallback when `ExtractedTranscript.is_scanned` is `True`.
- **Browser/curl_cffi Transport for BSE:** Use `curl_cffi` (Chrome TLS impersonation) for `bseindia.com` so BSE-only small/mid-cap filings work reliably alongside NSE.
- **Citation Spans:** Attach page numbers / speaker-turn offsets to every extracted metric and Q&A pair so analysts can click through to the exact PDF page.
- **Webhook / Slack / Telegram Alerts:** Add downstream alert sinks subscribing to `/ws/feed` for instant watchlist notifications.
