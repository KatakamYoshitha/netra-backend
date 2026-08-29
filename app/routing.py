"""
DYNAMIC CROWD ROUTING

Evaluates candidate routes for a congested zone and recommends the safest
available alternative, based on live occupancy, remaining capacity, current
inflow, and the same forecasting function used elsewhere (so "predicted
congestion" here is the real forecast, not a separate guess).
"""
from dataclasses import dataclass
from typing import Optional
from app.graph import NODES, ZONE_ALTERNATES
from app.prediction import forecast_zone


@dataclass
class RouteEvaluation:
    zone_id: str
    name: str
    occupancy: float
    predicted_occupancy: float
    inflow: float
    remaining_capacity_pct: float
    risk: str


def evaluate_route(zone_id: str, density: float, inflow: float, outflow: float,
                    density_history: list[float]) -> RouteEvaluation:
    from app.risk import risk_level_from_score, compute_risk_score

    node = NODES[zone_id]
    headroom = max(0.0, 100.0 - density)
    fc = forecast_zone(density_history, inflow, outflow, headroom)
    score = compute_risk_score(density, inflow, outflow, fc.trend_per_min)
    return RouteEvaluation(
        zone_id=zone_id,
        name=node.name,
        occupancy=round(density, 1),
        predicted_occupancy=fc.predicted_density,
        inflow=round(inflow, 1),
        remaining_capacity_pct=round(headroom, 1),
        risk=risk_level_from_score(score),
    )


def recommend_diversion(congested_zone_id: str, zone_states: dict) -> Optional[dict]:
    """
    zone_states: { zone_id: {"density":..,"inflow":..,"outflow":..,"history":[...]} }
    Returns a recommendation dict, or None if the congested zone has no
    configured alternate route.
    """
    meta = ZONE_ALTERNATES.get(congested_zone_id)
    if not meta or not meta.get("alt_route"):
        return None

    alt_id = meta["alt_route"]
    alt_state = zone_states.get(alt_id)
    src_state = zone_states.get(congested_zone_id)
    if not alt_state or not src_state:
        return None

    alt_eval = evaluate_route(alt_id, alt_state["density"], alt_state["inflow"],
                               alt_state["outflow"], alt_state["history"])
    src_eval = evaluate_route(congested_zone_id, src_state["density"], src_state["inflow"],
                               src_state["outflow"], src_state["history"])

    return {
        "congested_zone": src_eval.__dict__,
        "recommended_route": alt_eval.__dict__,
        "action": meta["action"],
        "label": meta["alt_label"],
        "statement": f"DIVERT INCOMING CROWD \u2192 {meta['alt_label'].upper()}",
    }
