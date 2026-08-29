import asyncio
import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.database import init_db, SessionLocal
from app.simulation import engine
from app.graph import CAMERAS
from app.cv_pipeline import process_video_frame

TICK_SECONDS = 2.5


class ConnectionManager:
    def __init__(self):
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, payload: dict):
        dead = []
        for ws in self.active:
            try:
                await ws.send_text(json.dumps(payload))
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


manager = ConnectionManager()


async def simulation_loop():
    while True:
        db = SessionLocal()
        try:
            engine.step(db)
            await manager.broadcast({"type": "state", "data": engine.get_state()})
        finally:
            db.close()
        await asyncio.sleep(TICK_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    task = asyncio.create_task(simulation_loop())
    yield
    task.cancel()


app = FastAPI(title="PRAHARI API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------- #
# WEBSOCKET — live state stream (broadcast every tick)
# ---------------------------------------------------------------------- #
@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        await websocket.send_text(json.dumps({"type": "state", "data": engine.get_state()}))
        while True:
            # We don't need client->server messages on this socket, but keep
            # the receive loop alive so disconnects are detected promptly.
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)


# ---------------------------------------------------------------------- #
# REST — state, actions, cameras, video analytics, history
# ---------------------------------------------------------------------- #
@app.get("/api/state")
def get_state():
    return engine.get_state()


@app.get("/api/cameras")
def get_cameras():
    return CAMERAS


@app.get("/api/events")
def get_events():
    db = SessionLocal()
    try:
        return engine.recent_events(db)
    finally:
        db.close()


@app.get("/api/history/{zone_id}")
def get_zone_history(zone_id: str):
    db = SessionLocal()
    try:
        return engine.zone_history(db, zone_id)
    finally:
        db.close()


class PlaybackQuery(BaseModel):
    camera_id: str
    playback_time_sec: float


@app.post("/api/video/analytics")
def video_analytics(q: PlaybackQuery):
    """
    Called by the frontend's CCTV panel on a short interval while the video
    plays, passing the video element's currentTime. Returns simulated
    (clearly labeled) analytics deterministic on that timestamp — see
    cv_pipeline.py for the real-YOLO swap-in point.
    """
    result = process_video_frame(q.camera_id, q.playback_time_sec)
    return {
        "people_detected": result.people_detected,
        "density_pct": result.density_pct,
        "flow_per_min": result.flow_per_min,
        "direction": result.direction,
        "source": result.source,
    }


class ZoneAction(BaseModel):
    zone_id: str


class GateAction(BaseModel):
    gate_id: str


def _run(fn):
    db = SessionLocal()
    try:
        fn(db)
    finally:
        db.close()


@app.post("/api/action/divert")
def action_divert(body: ZoneAction):
    _run(lambda db: engine.divert_zone(body.zone_id, db))
    return engine.get_state()


@app.post("/api/action/restrict-gate")
def action_restrict_gate(body: GateAction):
    _run(lambda db: engine.restrict_gate(body.gate_id, db))
    return engine.get_state()


@app.post("/api/action/restore-gate")
def action_restore_gate(body: GateAction):
    _run(lambda db: engine.restore_gate(body.gate_id, db))
    return engine.get_state()


@app.post("/api/action/festival-rush")
def action_festival_rush():
    _run(engine.simulate_festival_rush)
    return engine.get_state()


@app.post("/api/action/darshan-surge")
def action_darshan_surge():
    _run(engine.simulate_darshan_surge)
    return engine.get_state()


@app.post("/api/action/block-route-c")
def action_block_route_c():
    _run(engine.block_route_c)
    return engine.get_state()


@app.post("/api/action/open-alternate-gate")
def action_open_alternate_gate():
    _run(engine.open_alternate_gate)
    return engine.get_state()


@app.post("/api/action/reset")
def action_reset():
    _run(lambda db: engine.reset(db, persist=True))
    return engine.get_state()


@app.post("/api/scenario/run")
def scenario_run():
    _run(engine.start_scenario)
    return engine.get_state()


class DismissAction(BaseModel):
    alert_id: int


@app.post("/api/alerts/dismiss")
def dismiss_alert(body: DismissAction):
    db = SessionLocal()
    try:
        engine.dismiss_alert(body.alert_id, db)
    finally:
        db.close()
    return engine.get_state()


@app.get("/api/health")
def health():
    return {"status": "ok"}
