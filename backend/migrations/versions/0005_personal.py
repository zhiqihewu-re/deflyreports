"""Create private profiles without inheriting organization credentials."""

from alembic import op
import sqlalchemy as sa

revision = "0005_personal"
down_revision = "0004_issues"


def upgrade():
    from backend.store import PersonalProfile

    conn = op.get_bind()
    PersonalProfile.__table__.create(conn, checkfirst=True)
    existing = {c["name"] for c in sa.inspect(conn).get_columns("metra_issues")}
    for name, kind, default in [
        ("opinionId", sa.String(), ""),
        ("classification", sa.String(), "classification_unavailable"),
        ("reason", sa.Text(), ""),
        ("version", sa.Integer(), "0"),
    ]:
        if name not in existing:
            op.add_column(
                "metra_issues",
                sa.Column(name, kind, nullable=False, server_default=default),
            )
