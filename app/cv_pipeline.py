"""
COMPUTER VISION PIPELINE — architecture stub, ready for real YOLO inference.

Intended pipeline (future):

    CCTV video -> Frame Extraction -> Person Detection (YOLO) ->
    Multi-Object Tracking -> Zone Assignment -> People Count ->
    Density -> Inflow/Outflow -> Crowd Flow -> Prediction -> Risk -> Routing

`process_video_frame()` is the single function the rest of the app calls.
Right now it does NOT run real computer vision — there is no object
detector wired in — so it returns a clearly-labeled, deterministic
simulation keyed off video playback time (not random noise), so a demo
looks like a live feed instead of flickering nonsense. `source: "simulated"`
is stamped on every result so no caller can accidentally present this as a
real detection.

REAL CV INTEGRATION (later):
    1. `pip install ultralytics opencv-python` (see requirements.txt)
    2. Load a YOLO model once at startup:  model = YOLO("yolov8n.pt")
    3. Replace the body of process_video_frame() with:
         results = model.predict(frame, classes=[0])  # class 0 = person
         people_count = len(results[0].boxes)
         # feed detections into a tracker (e.g. ByteTrack) for flow direction
    4. Set source="yolo" in the returned dict.
    Every other module (risk, prediction, routing) already consumes this
    same dict shape, so nothing downstream needs to change.
"""
import math
import hashlib
from dataclasses import dataclass


@dataclass
class FrameAnalytics:
    people_detected: int
    density_pct: float
    flow_per_min: float
    direction: str
    source: str  # "simulated" | "yolo"


def _seeded_wave(seed: str, t: float, period: float, amplitude: float, base: float) -> float:
    """Deterministic pseudo-random-looking wave: same camera + same playback
    time always produces the same value (repeatable demo), different
    cameras produce visibly different patterns."""
    offset = (int(hashlib.md5(seed.encode()).hexdigest(), 16) % 1000) / 1000.0
    return base + amplitude * math.sin((t / period + offset) * 2 * math.pi)


def process_video_frame(camera_id: str, playback_time_sec: float) -> FrameAnalytics:
    """
    Simulated analytics layer, deterministic on (camera_id, playback_time).

    This intentionally mimics what a real detector+tracker pipeline would
    output (people_detected, density_pct, flow_per_min, direction) so the
    rest of the system (risk engine, prediction, routing) can be built and
    demoed against a stable interface today, and pointed at a real model
    later with no shape changes.
    """
    t = max(0.0, playback_time_sec)

    base_count = _seeded_wave(camera_id, t, period=45, amplitude=60, base=180)
    # a slow upward creep the longer the clip plays, like a real gathering crowd
    creep = min(80.0, t * 0.6)
    people = max(20, round(base_count + creep))

    density = max(4.0, min(98.0, (people / 320.0) * 100))

    flow = max(10.0, _seeded_wave(camera_id + "-flow", t, period=20, amplitude=40, base=110))

    direction_wave = _seeded_wave(camera_id + "-dir", t, period=60, amplitude=1, base=0)
    direction = "\u2192" if direction_wave >= 0 else "\u2190"

    return FrameAnalytics(
        people_detected=int(people),
        density_pct=round(density, 1),
        flow_per_min=round(flow, 0),
        direction=direction,
        source="simulated",
    )
