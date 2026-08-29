"""
The site layout, as a directed graph, ported directly from the original
PRAHARI prototype's `zones` / `edges` / `routing` objects so the topology,
names, and behaviour stay identical — just moved server-side so it's the
single source of truth instead of living in browser JS.

    Gate A ─▶ Zone A (North Corridor) ──┐
                                        ▼
    Gate B ─▶ Route D (Garden Bypass) ▶ Zone B (Main Courtyard) ─▶ Route C (Side Corridor)
                                        └────────────▶ Darshan Queue ◀────┘
                                                              │
                                                              ▼
                                                            Exit
"""
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class NodeDef:
    id: str
    name: str
    kind: str  # "gate" | "zone"
    base_inflow: float = 0.0   # gates only
    drain: float = 0.0         # zones only — fraction of load that exits per tick
    capacity: float = 260.0    # soft capacity used to normalize density


@dataclass
class EdgeDef:
    id: str
    src: str
    dst: str
    weight_key: Optional[str] = None  # None => fixed weight of 1.0


NODES: dict[str, NodeDef] = {
    "gateA":  NodeDef("gateA",  "Gate A — North Entrance", "gate", base_inflow=70),
    "gateB":  NodeDef("gateB",  "Gate B — East Entrance",  "gate", base_inflow=35),
    "zoneA":  NodeDef("zoneA",  "Zone A — North Corridor", "zone", drain=0.30),
    "routeD": NodeDef("routeD", "Route D — Garden Bypass", "zone", drain=0.40),
    "zoneB":  NodeDef("zoneB",  "Zone B — Main Courtyard", "zone", drain=0.24),
    "routeC": NodeDef("routeC", "Route C — Side Corridor", "zone", drain=0.38),
    "queue":  NodeDef("queue",  "Darshan Queue",           "zone", drain=0.20),
}

EDGES: list[EdgeDef] = [
    EdgeDef("gateA-zoneA",  "gateA",  "zoneA", None),
    EdgeDef("gateB-routeD", "gateB",  "routeD", None),
    EdgeDef("zoneA-zoneB",  "zoneA",  "zoneB", "zoneA_to_zoneB"),
    EdgeDef("routeD-zoneB", "routeD", "zoneB", "routeD_to_zoneB"),
    EdgeDef("zoneB-queue",  "zoneB",  "queue", "zoneB_to_queue"),
    EdgeDef("zoneB-routeC", "zoneB",  "routeC", "zoneB_to_routeC"),
    EdgeDef("routeC-queue", "routeC", "queue", "routeC_to_queue"),
]

DEFAULT_ROUTING_WEIGHTS: dict[str, float] = {
    "zoneA_to_zoneB":  1.0,
    "zoneB_to_queue":  0.72,
    "zoneB_to_routeC": 0.28,
    "routeC_to_queue": 1.0,
    "routeD_to_zoneB": 1.0,
}

# Alternate-route metadata used by the routing/prediction engine when
# recommending a diversion for a congested zone.
ZONE_ALTERNATES: dict[str, dict] = {
    "zoneA": {"alt_route": "routeD", "alt_label": "Gate B / Route D", "action": "restrict_gate:gateA"},
    "zoneB": {"alt_route": "routeC", "alt_label": "Route C — Side Corridor", "action": "divert:zoneB"},
    "queue": {"alt_route": "routeC", "alt_label": "Route C — Side Corridor", "action": "divert:zoneB"},
    "routeC": {"alt_route": None, "alt_label": None, "action": None},
    "routeD": {"alt_route": None, "alt_label": None, "action": None},
}

# CCTV camera registry. CAM-04 is backed by the uploaded crowd video and
# real (simulated-but-deterministic) playback-driven analytics; the rest are
# architecturally identical but ship with no video source yet — clearly
# marked as placeholders in both the API payload and the UI.
CAMERAS = [
    {"id": "CAM-01", "label": "North Gate",        "zone_id": "gateA",  "has_feed": False},
    {"id": "CAM-02", "label": "East Gate",          "zone_id": "gateB",  "has_feed": False},
    {"id": "CAM-03", "label": "North Corridor",     "zone_id": "zoneA",  "has_feed": False},
    {"id": "CAM-04", "label": "Main Courtyard",     "zone_id": "zoneB",  "has_feed": True},
    {"id": "CAM-05", "label": "Darshan Queue",      "zone_id": "queue",  "has_feed": False},
    {"id": "CAM-06", "label": "Side Corridor",      "zone_id": "routeC", "has_feed": False},
    {"id": "CAM-07", "label": "Garden Bypass",      "zone_id": "routeD", "has_feed": False},
]

RISK_THRESHOLDS = {"caution": 50, "high": 70, "critical": 85}
