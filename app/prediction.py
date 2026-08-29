"""
PREDICTION ENGINE

Real forecasting logic — not random text. Given a short rolling window of
density history plus current inflow/outflow, this extrapolates where density
is headed and estimates time-to-critical.

Formula:
    trend_per_min      = slope of recent density samples (points/min)
    flow_pressure      = (inflow - outflow) mapped onto density-points/min,
                          scaled by remaining headroom to capacity
    projected_rate     = blend of observed trend and flow-driven pressure
    predicted_density  = clamp(current + projected_rate * horizon_min, 0, 100)

`forecast_zone()` is the single call site the rest of the app depends on.
Swap its internals for a trained model later (e.g. an LSTM/Prophet model
over the same ZoneSnapshot history rows) without touching any caller.
"""
from dataclasses import dataclass
from typing import Optional

HORIZON_MIN = 5.0           # how far ahead we forecast
SAMPLE_INTERVAL_SEC = 2.5   # matches the simulation tick rate
CRITICAL_THRESHOLD = 85.0


@dataclass
class Forecast:
    current_density: float
    trend_per_min: float           # observed density change, points/min
    predicted_density: float       # projected density at +HORIZON_MIN
    minutes_to_critical: Optional[float]  # None if not trending toward critical


def _slope_per_min(history: list[float]) -> float:
    """Simple least-squares slope over the recent density samples, in
    density-points per minute."""
    n = len(history)
    if n < 2:
        return 0.0
    xs = list(range(n))
    mean_x = sum(xs) / n
    mean_y = sum(history) / n
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, history))
    den = sum((x - mean_x) ** 2 for x in xs) or 1e-6
    slope_per_sample = num / den
    samples_per_min = 60.0 / SAMPLE_INTERVAL_SEC
    slope_per_min = slope_per_sample * samples_per_min
    # Clamp: with only a handful of early samples a noisy point can produce
    # an implausible slope (e.g. 100+ density-points/min). Real crowd density
    # doesn't move that fast tick-to-tick, so bound it to a believable range.
    return max(-25.0, min(25.0, slope_per_min))


def forecast_zone(density_history: list[float], inflow: float, outflow: float,
                   capacity_headroom_pct: float) -> Forecast:
    current = density_history[-1] if density_history else 0.0
    trend = _slope_per_min(density_history[-6:])  # last ~15s of samples

    # Flow pressure: net people/min converted to an approximate density-points/min
    # contribution, damped as the zone approaches full capacity (headroom shrinks).
    headroom_factor = max(0.15, capacity_headroom_pct / 100.0)
    flow_pressure = (inflow - outflow) * 0.12 * headroom_factor

    projected_rate = 0.6 * trend + 0.4 * flow_pressure

    predicted = current + projected_rate * HORIZON_MIN
    predicted = max(0.0, min(100.0, predicted))

    minutes_to_critical = None
    if projected_rate > 0.05 and current < CRITICAL_THRESHOLD:
        minutes_to_critical = round((CRITICAL_THRESHOLD - current) / projected_rate, 1)
        if minutes_to_critical > 30:  # not meaningfully "predicted" that far out
            minutes_to_critical = None

    return Forecast(
        current_density=round(current, 1),
        trend_per_min=round(trend, 2),
        predicted_density=round(predicted, 1),
        minutes_to_critical=minutes_to_critical,
    )
