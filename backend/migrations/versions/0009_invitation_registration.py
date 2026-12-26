"""Require institution invitations for all personal registrations."""

from alembic import op
from sqlalchemy import text

revision = "0009_invitation_registration"
down_revision = "0008_platform_model"


def upgrade():
    op.get_bind().execute(text("UPDATE metra_organizations SET policy='邀请' WHERE policy='开放'"))
