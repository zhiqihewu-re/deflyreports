"""Upgrade only the workbench application's own schema."""

from pathlib import Path
from sqlalchemy import text
from alembic import command
from alembic.config import Config


def upgrade(engine):
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).with_name("migrations"))
    )
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(1874300)"))
        config.attributes["connection"] = conn
        command.upgrade(config, "head")


if __name__ == "__main__":
    from .store import db

    upgrade(db)
