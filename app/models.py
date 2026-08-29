"""
Persisted tables. Live simulation state itself lives in memory in
simulation.py (it changes every ~2s and doesn't need row-per-tick durability),
but every *event* that happens to that state — alerts, operator actions,
timeline entries, and periodic zone snapshots for the historical charts — is
written here so the dashboard survives a backend restart and the incident
timeline / trend charts are backed by real rows, not client-side arrays.
"""
from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime
from datetime import datetime, timezone
from app.database import Base


def now_utc():
    return datetime.now(timezone.utc)


class IncidentEvent(Base):
    """One row per timeline entry (surge detected, risk changed, diversion
    activated, etc.) — this is what powers the incident timeline in the UI."""
    __tablename__ = "incident_events"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=now_utc, index=True)
    zone_id = Column(String, nullable=True)
    category = Column(String)  # surge | risk_change | prediction | diversion | gate | stabilized | reset
    message = Column(String)
    severity = Column(String, default="info")  # info | caution | high | critical


class Alert(Base):
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, index=True)
    zone_id = Column(String, index=True)
    level = Column(String)  # caution | high | critical
    title = Column(String)
    message = Column(String)
    recommended_action = Column(String, nullable=True)
    created_at = Column(DateTime, default=now_utc)
    resolved = Column(Boolean, default=False)
    resolved_at = Column(DateTime, nullable=True)


class ZoneSnapshot(Base):
    """A periodic (~every tick) snapshot of one zone's metrics, used to
    reconstruct historical charts (density over time, inflow vs outflow,
    predicted vs actual) instead of only ever showing the live instant."""
    __tablename__ = "zone_snapshots"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=now_utc, index=True)
    zone_id = Column(String, index=True)
    density = Column(Float)
    inflow = Column(Float)
    outflow = Column(Float)
    predicted_density = Column(Float, nullable=True)
    risk_score = Column(Float)
