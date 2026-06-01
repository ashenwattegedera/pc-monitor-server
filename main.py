"""
main.py — PC Monitor FastAPI server

Endpoints:
  GET  /             → health check
  GET  /snapshot     → one-shot REST snapshot (JSON)
  WS   /ws           → live WebSocket feed (1s interval)

Run in dev:
  uvicorn main:app --reload --host 0.0.0.0 --port 8000
"""

import asyncio
import json
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from sensors import collect_snapshot
from models import SystemSnapshot


# --- Connection manager ---

class ConnectionManager:
    def __init__(self):
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)
        print(f"[ws] client connected  — total: {len(self.active)}")

    def disconnect(self, ws: WebSocket):
        self.active.remove(ws)
        print(f"[ws] client disconnected — total: {len(self.active)}")

    async def broadcast(self, data: str):
        dead = []
        for ws in self.active:
            try:
                await ws.send_text(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.active.remove(ws)


manager = ConnectionManager()


# --- Background broadcast loop ---

async def broadcast_loop(interval: float = 1.0):
    """Collect a snapshot every `interval` seconds and push to all WS clients."""
    while True:
        start = time.monotonic()
        try:
            snapshot = await collect_snapshot()
            payload = snapshot.model_dump_json()
            if manager.active:
                await manager.broadcast(payload)
        except Exception as e:
            print(f"[loop] error: {e}")
        elapsed = time.monotonic() - start
        await asyncio.sleep(max(0, interval - elapsed))


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(broadcast_loop(interval=1.0))
    yield
    task.cancel()


# --- App ---

app = FastAPI(
    title="PC Monitor Server",
    description="Real-time hardware sensor feed for gaming PC dashboard",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # tighten to your LAN subnet in production
    allow_methods=["GET"],
    allow_headers=["*"],
)


# --- Routes ---

@app.get("/")
async def health():
    return {"status": "ok", "timestamp": time.time()}


@app.get("/snapshot", response_model=SystemSnapshot)
async def snapshot():
    """One-shot REST endpoint — useful for initial page load."""
    return await collect_snapshot()


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await manager.connect(ws)
    try:
        # Send an immediate snapshot on connect so the dashboard isn't blank
        snapshot = await collect_snapshot()
        await ws.send_text(snapshot.model_dump_json())
        # Keep the connection alive; broadcast_loop handles the rest
        while True:
            await asyncio.sleep(30)  # ping keepalive
            await ws.send_text(json.dumps({"ping": True}))
    except WebSocketDisconnect:
        manager.disconnect(ws)
    except Exception as e:
        print(f"[ws] error: {e}")
        manager.disconnect(ws)