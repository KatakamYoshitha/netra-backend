"""
Database engine + session management.

Dev default: SQLite file at backend/prahari.db (zero setup for the hackathon
demo). To move to Postgres later, only DATABASE_URL needs to change — every
model and query in this project goes through SQLAlchemy's ORM layer, no
SQLite-specific SQL anywhere.

    # Postgres example (future):
    DATABASE_URL = "postgresql+psycopg2://user:pass@host:5432/prahari"
"""
import os
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

DATABASE_URL = os.environ.get("PRAHARI_DATABASE_URL", "sqlite:///./prahari.db")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    # Import models so they're registered on Base.metadata before create_all
    from app import models  # noqa: F401
    Base.metadata.create_all(bind=engine)
