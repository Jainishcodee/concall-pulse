"""Tests for FastAPI REST endpoints and WebSocket real-time feed."""

from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from src.serve.app import app, watcher


def test_health_and_companies_endpoints():
    with patch.object(watcher, "poll_once", new=AsyncMock(return_value=0)):
        with TestClient(app) as client:
            res = client.get("/api/health")
            assert res.status_code == 200
            body = res.json()
            assert body["status"] == "ok"
            assert body["tracked_companies"] >= 5

            comp = client.get("/api/companies")
            assert comp.status_code == 200
            assert len(comp.json()) >= 5

            home = client.get("/")
            assert home.status_code == 200
            assert "Concall Pulse" in home.text


def test_websocket_feed_connect_and_ping():
    with patch.object(watcher, "poll_once", new=AsyncMock(return_value=0)):
        with TestClient(app) as client:
            with client.websocket_connect("/ws/feed") as ws:
                welcome = ws.receive_json()
                assert welcome["event"] == "connected"
                ws.send_text("ping")
                pong = ws.receive_json()
                assert pong["event"] == "pong"
