"""Append-only plan versions. Existing review and billing records are untouched."""

from alembic import op

revision = "0006_recipes"
down_revision = "0005_personal"


def upgrade():
    from backend.recipes import Recipe

    Recipe.__table__.create(op.get_bind(), checkfirst=True)
