"""Retire the legacy company workbench login after integration clients took over."""

from alembic import op
from sqlalchemy import text

revision = "0010_account_isolation"
down_revision = "0009_invitation_registration"


def upgrade():
    connection = op.get_bind()
    legacy_id = connection.execute(text("""
        SELECT a.id
        FROM metra_accounts AS a
        JOIN metra_members AS m ON m."user" = a.id
        WHERE a.name = 'company_service' AND m.tenant = 'local' AND m.role = 'admin'
    """)).scalar_one_or_none()
    if legacy_id is None:
        return

    params = {"id": legacy_id}
    connection.execute(text("UPDATE metra_members SET role = 'retired_service' WHERE \"user\" = :id"), params)
    connection.execute(text("UPDATE metra_accounts SET enabled = false WHERE id = :id"), params)
    connection.execute(text("DELETE FROM metra_sessions WHERE \"user\" = :id"), params)
    connection.execute(text("DELETE FROM metra_one_time_tokens WHERE \"user\" = :id AND purpose = 'reset'"), params)
