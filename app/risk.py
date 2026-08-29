"""
CROWD SAFETY RISK SCORE — a configurable 0-100 composite score.

This is a prototype heuristic, not a validated real-world crowd-safety
standard. Thresholds and weights are intentionally exposed as module-level
constants so they're easy to tune during the hackathon, and easy to point
to when explaining "how it works" to judges.
"""
from app.graph import RISK_THRESHOLDS

# Relative weight of each contributing factor. Must sum to 1.0.
WEIGHTS = {
    "density": 0.45,        # how full the zone is right now
    "accumulation": 0.25,   # net inflow-outflow trend (is it getting worse?)
    "bottleneck": 0.20,     # inflow overwhelming outflow capacity
    "surge": 0.10,          # sudden jump vs. recent baseline
}


def risk_level_from_score(score: float) -> str:
    if score >= RISK_THRESHOLDS["critical"]:
        return "critical"
    if score >= RISK_THRESHOLDS["high"]:
        return "high"
    if score >= RISK_THRESHOLDS["caution"]:
        return "caution"
    return "safe"


def compute_risk_score(density: float, inflow: float, outflow: float,
                        recent_density_trend: float, surge_delta: float = 0.0) -> float:
    """
    density               : current density 0-100
    inflow / outflow      : people/min
    recent_density_trend  : density points changed over the last ~3 samples
    surge_delta           : abrupt jump vs rolling baseline (0-100 scale)
    """
    density_component = density

    accumulation_component = max(0.0, min(100.0, 50 + recent_density_trend * 4))

    net_flow = inflow - outflow
    bottleneck_component = max(0.0, min(100.0, 50 + net_flow * 0.8))

    surge_component = max(0.0, min(100.0, surge_delta * 6))

    score = (
        WEIGHTS["density"] * density_component
        + WEIGHTS["accumulation"] * accumulation_component
        + WEIGHTS["bottleneck"] * bottleneck_component
        + WEIGHTS["surge"] * surge_component
    )
    return round(max(0.0, min(100.0, score)), 1)
