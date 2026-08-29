"""
SIMULATION ENGINE

Owns all live state (single source of truth) and steps it forward on a
fixed tick, mirroring the original prototype's stepSimulation() logic:

    gates: inflow = base + surge (or throttled if restricted), with
           smoothing + small noise so it reads as "live" rather than static
    zones: inflow = sum of upstream edges' outflow * routing weight
           outflow = currentLoad * drain
           load evolves by (inflow - outflow); density = load / capacity

Every action (`divert_zone`, `restrict_gate`, `run_scenario`, ...) mutates
this same state — nothing in the frontend fakes an effect independently.
Alerts, forecasts, and route recommendations are recomputed from this state
every tick, and DB rows (IncidentEvent / Alert / ZoneSnapshot) are written
so the timeline and charts are backed by persisted history.
"""
import random
import time
from collections import deque
from datetime import datetime, timezone
from sqlalchemy.orm import Session

from app.graph import NODES, EDGES, DEFAULT_ROUTING_WEIGHTS, ZONE_ALTERNATES, RISK_THRESHOLDS
from app.risk import compute_risk_score, risk_level_from_score
from app.prediction import forecast_zone
from app.routing import recommend_diversion
from app.models import IncidentEvent, Alert, ZoneSnapshot

HISTORY_LEN = 60          # samples kept per zone for trend/forecast (~2.5 min at 2.5s/tick)
ZONE_IDS = [n for n, d in NODES.items() if d.kind == "zone"]
GATE_IDS = [n for n, d in NODES.items() if d.kind == "gate"]


def clamp(v, a, b):
    return max(a, min(b, v))


class SimulationEngine:
    def __init__(self):
        self.reset(persist=False)

    # ------------------------------------------------------------------ #
    # STATE LIFECYCLE
    # ------------------------------------------------------------------ #
    def reset(self, db: Session | None = None, persist: bool = True):
        self.tick = 0
        self.started_at = time.time()
        self.total_footfall = 2400.0
        self.routing = dict(DEFAULT_ROUTING_WEIGHTS)

        self.gates = {
            "gateA": {"current_inflow": 70.0, "density": 34.0, "restricted": False, "surge": 0.0},
            "gateB": {"current_inflow": 35.0, "density": 18.0, "restricted": False, "surge": 0.0},
        }
        self.zones = {
            "zoneA": {"density": 40.0, "current_load": 80.0, "current_inflow": 0.0, "current_outflow": 0.0},
            "zoneB": {"density": 36.0, "current_load": 72.0, "current_inflow": 0.0, "current_outflow": 0.0},
            "routeD": {"density": 14.0, "current_load": 28.0, "current_inflow": 0.0, "current_outflow": 0.0},
            "routeC": {"density": 20.0, "current_load": 40.0, "current_inflow": 0.0, "current_outflow": 0.0},
            "queue": {"density": 52.0, "current_load": 104.0, "current_inflow": 0.0, "current_outflow": 0.0},
        }
        self.density_history = {z: deque([self.zones[z]["density"]], maxlen=HISTORY_LEN) for z in ZONE_IDS}
        self.overall_risk_history = deque(maxlen=HISTORY_LEN)

        self.alerts: list[dict] = []
        self._alert_seq = 1
        self.scenario_active = False
        self.scenario_stage = 0
        self._scenario_ticks_in_stage = 0

        if persist and db is not None:
            self._log_event(db, None, "reset", "Simulation reset to baseline", "info")

    # ------------------------------------------------------------------ #
    # MAIN TICK
    # ------------------------------------------------------------------ #
    def step(self, db: Session):
        self.tick += 1

        if self.scenario_active:
            self._advance_scenario(db)

        # --- gates ---
        for gid in GATE_IDS:
            g = self.gates[gid]
            node = NODES[gid]
            target = node.base_inflow + g["surge"]
            if g["restricted"]:
                target *= 0.35
            g["current_inflow"] = g["current_inflow"] * 0.7 + target * 0.3 + random.uniform(-5, 5)
            g["current_inflow"] = max(5.0, g["current_inflow"])
            g["surge"] = max(0.0, g["surge"] - 3.0)
            pressure = 3 if g["current_inflow"] > 110 else -1
            g["density"] = clamp(g["density"] + (-4 if g["restricted"] else pressure) + random.uniform(-2, 2), 2, 98)
            self.total_footfall += g["current_inflow"] * 0.05

        # --- inflow to each zone from upstream edges ---
        inflow_to = {z: 0.0 for z in ZONE_IDS}
        for e in EDGES:
            src_kind = NODES[e.src].kind
            src_out = self.gates[e.src]["current_inflow"] if src_kind == "gate" else self.zones[e.src]["current_outflow"]
            w = self.routing.get(e.weight_key, 1.0) if e.weight_key else 1.0
            inflow_to[e.dst] += src_out * w

        # --- update each zone ---
        for zid in ZONE_IDS:
            z = self.zones[zid]
            node = NODES[zid]
            inflow = inflow_to[zid]
            outflow = z["current_load"] * node.drain
            new_load = max(0.0, z["current_load"] + inflow - outflow)
            z["current_inflow"] = inflow
            z["current_outflow"] = outflow
            z["current_load"] = new_load
            target_density = clamp((new_load / node.capacity) * 100, 2, 100)
            z["density"] = clamp(z["density"] * 0.55 + target_density * 0.45 + random.uniform(-1.5, 1.5), 2, 100)
            self.density_history[zid].append(z["density"])

            db.add(ZoneSnapshot(
                zone_id=zid, density=z["density"], inflow=inflow, outflow=outflow,
                predicted_density=self._forecast(zid).predicted_density,
                risk_score=self._risk_score(zid),
            ))

        overall = sum(self._risk_score(z) for z in ZONE_IDS) / len(ZONE_IDS)
        self.overall_risk_history.append(overall)

        self._evaluate_alerts(db)
        db.commit()

    # ------------------------------------------------------------------ #
    # RISK / PREDICTION HELPERS
    # ------------------------------------------------------------------ #
    def _risk_score(self, zone_id: str) -> float:
        z = self.zones[zone_id]
        fc = self._forecast(zone_id)
        return compute_risk_score(z["density"], z["current_inflow"], z["current_outflow"], fc.trend_per_min)

    def _forecast(self, zone_id: str):
        z = self.zones[zone_id]
        headroom = max(0.0, 100.0 - z["density"])
        return forecast_zone(list(self.density_history[zone_id]), z["current_inflow"], z["current_outflow"], headroom)

    # ------------------------------------------------------------------ #
    # ALERTS
    # ------------------------------------------------------------------ #
    def _evaluate_alerts(self, db: Session):
        for zid in ZONE_IDS:
            score = self._risk_score(zid)
            level = risk_level_from_score(score)
            existing = next((a for a in self.alerts if a["zone_id"] == zid and not a["resolved"]), None)

            if level in ("high", "critical") and not existing:
                fc = self._forecast(zid)
                meta = ZONE_ALTERNATES.get(zid, {})
                alert = {
                    "id": self._alert_seq,
                    "zone_id": zid,
                    "level": level,
                    "title": f"{'Critical density' if level == 'critical' else 'Congestion predicted'} — {NODES[zid].name}",
                    "message": (
                        f"Density at {round(self.zones[zid]['density'])}%. Immediate intervention required. "
                        f"Recommended: divert incoming flow to {meta.get('alt_label') or 'nearest alternate route'}."
                        if level == "critical" else
                        f"Density at {round(self.zones[zid]['density'])}%, trending +{max(0, round(fc.trend_per_min,1))}%/min. "
                        f"Projected {fc.predicted_density}% within 5 min."
                    ),
                    "recommended_action": meta.get("action"),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "resolved": False,
                }
                self.alerts.insert(0, alert)
                self._alert_seq += 1
                db.add(Alert(zone_id=zid, level=level, title=alert["title"], message=alert["message"],
                              recommended_action=alert["recommended_action"]))
                self._log_event(db, zid, "risk_change" if level == "high" else "prediction",
                                 f"{NODES[zid].name} reached {level.upper()} ({round(self.zones[zid]['density'])}% density)",
                                 level)
                if fc.minutes_to_critical:
                    self._log_event(db, zid, "prediction",
                                     f"AI predicts critical congestion at {NODES[zid].name} in ~{fc.minutes_to_critical} min",
                                     "high")
            elif existing and level not in ("high", "critical"):
                existing["resolved"] = True
                self._log_event(db, zid, "stabilized", f"{NODES[zid].name} stabilized ({round(self.zones[zid]['density'])}% density)", "info")

        self.alerts = self.alerts[:40]

    def dismiss_alert(self, alert_id: int, db: Session):
        for a in self.alerts:
            if a["id"] == alert_id:
                a["resolved"] = True
        db.commit()

    # ------------------------------------------------------------------ #
    # OPERATOR ACTIONS
    # ------------------------------------------------------------------ #
    def divert_zone(self, zone_id: str, db: Session):
        if zone_id == "zoneB":
            self.routing["zoneB_to_routeC"] = min(0.65, self.routing["zoneB_to_routeC"] + 0.25)
            self.routing["zoneB_to_queue"] = 1 - self.routing["zoneB_to_routeC"]
            for a in self.alerts:
                if a["zone_id"] in ("zoneB", "queue"):
                    a["resolved"] = True
            self._log_event(db, zone_id, "diversion", "Diversion activated — routing more flow via Route C bypass", "caution")
        db.commit()

    def restrict_gate(self, gate_id: str, db: Session):
        if gate_id in self.gates:
            self.gates[gate_id]["restricted"] = True
            other = "gateB" if gate_id == "gateA" else "gateA"
            if other in self.gates:
                self.gates[other]["surge"] = max(self.gates[other]["surge"], 40.0)
            for a in self.alerts:
                if a["zone_id"] == "zoneA" and gate_id == "gateA":
                    a["resolved"] = True
            self._log_event(db, gate_id, "gate", f"{NODES[gate_id].name} restricted — inflow reduced, redirecting to {NODES[other].name}", "caution")
        db.commit()

    def restore_gate(self, gate_id: str, db: Session):
        if gate_id in self.gates:
            self.gates[gate_id]["restricted"] = False
            self._log_event(db, gate_id, "gate", f"{NODES[gate_id].name} restored to normal operation", "info")
        db.commit()

    def simulate_festival_rush(self, db: Session):
        self.gates["gateA"]["surge"] = 160.0
        self._log_event(db, "gateA", "surge", "Festival rush simulated at Gate A — inflow spiking", "caution")
        db.commit()

    def simulate_darshan_surge(self, db: Session):
        self.zones["queue"]["current_load"] = self.zones["queue"]["current_load"] + 180.0
        self._log_event(db, "queue", "surge", "Darshan surge simulated — queue density rising sharply", "caution")
        db.commit()

    def block_route_c(self, db: Session):
        self.routing["zoneB_to_routeC"] = 0.0
        self.routing["zoneB_to_queue"] = 1.0
        self._log_event(db, "routeC", "gate", "Route C blocked — all Zone B flow redirected to Darshan Queue", "high")
        db.commit()

    def open_alternate_gate(self, db: Session):
        self.gates["gateB"]["surge"] = max(self.gates["gateB"]["surge"], 30.0)
        self._log_event(db, "gateB", "gate", "Alternate Gate B capacity opened", "info")
        db.commit()

    # ------------------------------------------------------------------ #
    # SCENARIO — RUN FESTIVAL RUSH (end-to-end demo)
    # ------------------------------------------------------------------ #
    SCENARIO_STAGES = [
        "normal", "gate_surge", "zoneA_fill", "zoneB_fill",
        "risk_rising", "prediction", "route_eval", "recommend",
        "auto_divert", "redistribute", "stabilizing", "stabilized",
    ]

    def start_scenario(self, db: Session):
        self.scenario_active = True
        self.scenario_stage = 0
        self._scenario_ticks_in_stage = 0
        self._log_event(db, None, "surge", "Festival Rush scenario started", "info")
        db.commit()

    def _advance_scenario(self, db: Session):
        stage = self.SCENARIO_STAGES[self.scenario_stage]
        self._scenario_ticks_in_stage += 1

        if stage == "gate_surge" and self._scenario_ticks_in_stage == 1:
            self.gates["gateA"]["surge"] = 170.0
            self._log_event(db, "gateA", "surge", "Crowd surge detected at Gate A", "caution")
        elif stage == "route_eval" and self._scenario_ticks_in_stage == 1:
            self._log_event(db, "zoneB", "routing", "Evaluating alternative routes for Zone B", "high")
        elif stage == "recommend" and self._scenario_ticks_in_stage == 1:
            self._log_event(db, "zoneB", "routing", "Route C recommended over Route D (lower predicted occupancy)", "high")
        elif stage == "auto_divert" and self._scenario_ticks_in_stage == 1:
            self.divert_zone("zoneB", db)
            self._log_event(db, "zoneB", "diversion", "Diversion activated automatically by scenario", "caution")
        elif stage == "stabilized" and self._scenario_ticks_in_stage == 1:
            self._log_event(db, None, "stabilized", "CROWD STABILIZED", "info")
            self.scenario_active = False

        # ~3 ticks (~7.5s) per stage keeps the whole run-through under a minute
        if self._scenario_ticks_in_stage >= 3 and self.scenario_stage < len(self.SCENARIO_STAGES) - 1:
            self.scenario_stage += 1
            self._scenario_ticks_in_stage = 0

    # ------------------------------------------------------------------ #
    # EVENTS
    # ------------------------------------------------------------------ #
    def _log_event(self, db: Session, zone_id: str | None, category: str, message: str, severity: str):
        db.add(IncidentEvent(zone_id=zone_id, category=category, message=message, severity=severity))

    def recent_events(self, db: Session, limit: int = 40):
        rows = db.query(IncidentEvent).order_by(IncidentEvent.id.desc()).limit(limit).all()
        return [{
            "id": r.id, "timestamp": r.timestamp.isoformat(), "zone_id": r.zone_id,
            "category": r.category, "message": r.message, "severity": r.severity,
        } for r in reversed(rows)]

    def zone_history(self, db: Session, zone_id: str, limit: int = 60):
        rows = (db.query(ZoneSnapshot).filter(ZoneSnapshot.zone_id == zone_id)
                .order_by(ZoneSnapshot.id.desc()).limit(limit).all())
        return [{
            "timestamp": r.timestamp.isoformat(), "density": r.density, "inflow": r.inflow,
            "outflow": r.outflow, "predicted_density": r.predicted_density, "risk_score": r.risk_score,
        } for r in reversed(rows)]

    # ------------------------------------------------------------------ #
    # SERIALIZATION
    # ------------------------------------------------------------------ #
    def get_state(self) -> dict:
        elapsed = int(time.time() - self.started_at)
        zones_out = {}
        for zid in ZONE_IDS:
            z = self.zones[zid]
            score = self._risk_score(zid)
            level = risk_level_from_score(score)
            fc = self._forecast(zid)
            zones_out[zid] = {
                "id": zid, "name": NODES[zid].name, "kind": "zone",
                "density": round(z["density"], 1),
                "inflow": round(z["current_inflow"], 1),
                "outflow": round(z["current_outflow"], 1),
                "net": round(z["current_inflow"] - z["current_outflow"], 1),
                "capacity": NODES[zid].capacity,
                "risk_score": score, "risk_level": level,
                "forecast": {
                    "trend_per_min": fc.trend_per_min,
                    "predicted_density": fc.predicted_density,
                    "minutes_to_critical": fc.minutes_to_critical,
                },
            }

        gates_out = {}
        for gid in GATE_IDS:
            g = self.gates[gid]
            gates_out[gid] = {
                "id": gid, "name": NODES[gid].name, "kind": "gate",
                "inflow": round(g["current_inflow"], 1), "density": round(g["density"], 1),
                "restricted": g["restricted"],
            }

        worst = "safe"
        order = {"safe": 0, "caution": 1, "high": 2, "critical": 3}
        for z in zones_out.values():
            if order[z["risk_level"]] > order[worst]:
                worst = z["risk_level"]

        recommendations = []
        for zid in ZONE_IDS:
            if zones_out[zid]["risk_level"] in ("high", "critical"):
                zs = {z: {"density": self.zones[z]["density"], "inflow": self.zones[z]["current_inflow"],
                          "outflow": self.zones[z]["current_outflow"], "history": list(self.density_history[z])}
                      for z in ZONE_IDS}
                rec = recommend_diversion(zid, zs)
                if rec:
                    recommendations.append(rec)

        return {
            "tick": self.tick,
            "sim_clock_sec": elapsed,
            "total_footfall": round(self.total_footfall),
            "system_risk_level": worst,
            "zones": zones_out,
            "gates": gates_out,
            "routing": self.routing,
            "alerts": [a for a in self.alerts if not a["resolved"]][:12],
            "overall_risk_history": list(self.overall_risk_history),
            "recommendations": recommendations,
            "scenario": {"active": self.scenario_active, "stage": self.SCENARIO_STAGES[self.scenario_stage] if self.scenario_active else None,
                         "stage_index": self.scenario_stage, "total_stages": len(self.SCENARIO_STAGES)},
        }


engine = SimulationEngine()
