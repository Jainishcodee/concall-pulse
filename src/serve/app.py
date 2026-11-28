"""FastAPI application serving REST API, WebSocket real-time feed, and minimal UI."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional, Set

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from src.config import DEFAULT_COMPANIES, settings
from src.ingest.watcher import ConcallWatcher
from src.store import PipelineStore

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"


class ConnectionManager:
    """Manages active WebSocket subscribers for the real-time summary feed."""

    def __init__(self) -> None:
        self._connections: Set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.add(websocket)
        logger.info("WebSocket client connected (total=%d)", len(self._connections))

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(websocket)
        logger.info("WebSocket client disconnected (total=%d)", len(self._connections))

    async def broadcast(self, message: dict) -> None:
        payload = json.dumps(message, ensure_ascii=False)
        async with self._lock:
            targets = list(self._connections)
        dead: List[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._connections.discard(ws)

    @property
    def client_count(self) -> int:
        return len(self._connections)


store = PipelineStore(settings.data_dir)
ws_manager = ConnectionManager()
watcher = ConcallWatcher(store=store, broadcast=ws_manager.broadcast)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await watcher.start()
    try:
        yield
    finally:
        await watcher.stop()


app = FastAPI(
    title="Finosauras Concall Intelligence Pipeline",
    description="Real-time NSE/BSE earnings conference call transcript watcher, extractor, AI summarizer, and WebSocket feed.",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    html_path = STATIC_DIR / "index.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


@app.get("/api/health")
async def health() -> dict:
    return {
        "status": "ok",
        "watcher_running": watcher.is_running,
        "last_poll_at": watcher.last_poll_at,
        "poll_interval_seconds": settings.poll_interval_seconds,
        "tracked_companies": len(DEFAULT_COMPANIES),
        "summaries_count": len(store.list_summaries(limit=1000)),
        "ws_clients": ws_manager.client_count,
    }


@app.get("/api/companies")
async def list_companies() -> List[dict]:
    return [c.model_dump() for c in DEFAULT_COMPANIES]


@app.get("/api/filings")
async def list_filings(limit: int = Query(50, ge=1, le=200)) -> List[dict]:
    return [f.model_dump() for f in store.list_filings(limit=limit)]


@app.get("/api/summaries")
async def list_summaries(
    symbol: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> List[dict]:
    return store.list_summaries(symbol=symbol, limit=limit)


@app.get("/api/summaries/{filing_id}")
async def get_summary(filing_id: str) -> dict:
    item = store.get_summary(filing_id)
    if not item:
        raise HTTPException(status_code=404, detail="Summary not found")
    return item


@app.post("/api/poll")
async def trigger_poll(lookback_days: int = Query(90, ge=1, le=365)) -> dict:
    """Trigger an immediate poll/backfill cycle."""
    processed = await watcher.poll_once(lookback_days=lookback_days)
    return {"processed": processed, "lookback_days": lookback_days}


@app.websocket("/ws/feed")
async def websocket_feed(websocket: WebSocket) -> None:
    """Real-time WebSocket feed streaming new concall summaries as they land."""
    await ws_manager.connect(websocket)
    try:
        await websocket.send_text(
            json.dumps(
                {
                    "event": "connected",
                    "message": "Subscribed to real-time concall summary feed",
                    "summaries_count": len(store.list_summaries(limit=1000)),
                }
            )
        )
        while True:
            # Keep connection alive and respond to client pings
            msg = await websocket.receive_text()
            if msg.strip().lower() == "ping":
                await websocket.send_text(json.dumps({"event": "pong"}))
    except WebSocketDisconnect:
        await ws_manager.disconnect(websocket)
    except Exception:
        await ws_manager.disconnect(websocket)
