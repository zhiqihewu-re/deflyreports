"""Organization model publication and company tenant bindings."""

from alembic import op

revision = "0007_org_integration"
down_revision = "0006_recipes"


def upgrade():
    from backend.integration.registry import Client, Tenant
    from backend.store import OrganizationModel

    for model in (OrganizationModel, Client, Tenant):
        model.__table__.create(op.get_bind(), checkfirst=True)
