"""Platform default review model, with existing organization overrides retained."""

from alembic import op

revision = "0008_platform_model"
down_revision = "0007_org_integration"


def upgrade():
    from backend.store import PlatformModel

    PlatformModel.__table__.create(op.get_bind(), checkfirst=True)
