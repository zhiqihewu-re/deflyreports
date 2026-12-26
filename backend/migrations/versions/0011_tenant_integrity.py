"""Give accounts, task ownership and provider receipts database constraints."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from alembic import op
import sqlalchemy as sa

revision = "0011_tenant_integrity"
down_revision = "0010_account_isolation"


def upgrade():
    conn = op.get_bind()
    op.add_column("metra_accounts", sa.Column("account_kind", sa.String(), server_default="human", nullable=False))
    op.add_column("metra_members", sa.Column("account_kind", sa.String(), server_default="human", nullable=False))
    with op.batch_alter_table("metra_accounts") as batch:
        batch.create_unique_constraint("uq_account_id_kind", ["id", "account_kind"])
        batch.create_check_constraint("ck_account_kind", "account_kind IN ('human','platform','retired_service')")
    op.create_table(
        "defly_platform_admins",
        sa.Column("user", sa.String(), primary_key=True),
        sa.Column("account_kind", sa.String(), nullable=False, server_default="platform"),
        sa.CheckConstraint("account_kind = 'platform'", name="ck_platform_kind"),
        sa.ForeignKeyConstraint(["user", "account_kind"], ["metra_accounts.id", "metra_accounts.account_kind"], name="fk_platform_account"),
    )
    conn.execute(sa.text("""
        UPDATE metra_accounts SET account_kind = CASE
            WHEN id IN (SELECT "user" FROM metra_members WHERE role = 'platform') THEN 'platform'
            ELSE 'retired_service' END
        WHERE id IN (SELECT "user" FROM metra_members WHERE role IN ('platform','retired_service'))
    """))
    conn.execute(sa.text("""INSERT INTO defly_platform_admins ("user")
                            SELECT "user" FROM metra_members WHERE role = 'platform'"""))
    conn.execute(sa.text("DELETE FROM metra_members WHERE role IN ('platform','retired_service')"))
    with op.batch_alter_table("metra_members") as batch:
        batch.create_unique_constraint("uq_member_tenant_user", ["tenant", "user"])
        batch.create_check_constraint("ck_member_role", "role IN ('admin','reviewer','member')")
        batch.create_check_constraint("ck_member_kind", "account_kind = 'human'")
        batch.create_foreign_key("fk_member_account", "metra_accounts", ["user", "account_kind"], ["id", "account_kind"])
        batch.create_foreign_key("fk_member_org", "metra_organizations", ["tenant"], ["id"])
    with op.batch_alter_table("metra_organizations") as batch:
        batch.create_check_constraint("ck_org_policy", "policy IN ('邀请','管理员创建')")
    with op.batch_alter_table("metra_sessions") as batch:
        batch.create_foreign_key("fk_session_account", "metra_accounts", ["user"], ["id"])
        batch.create_index("ix_session_expiry", ["expires"])
    with op.batch_alter_table("defly_organization_models") as batch:
        batch.create_foreign_key("fk_org_model_org", "metra_organizations", ["tenant"], ["id"])
    with op.batch_alter_table("defly_integration_tenants") as batch:
        batch.create_unique_constraint("uq_integration_organization", ["organization"])
        batch.create_unique_constraint("uq_integration_organization_id", ["organization", "id"])

    op.create_table(
        "defly_org_invitations",
        sa.Column("token", sa.String(), primary_key=True),
        sa.Column("tenant", sa.String(), sa.ForeignKey("metra_organizations.id"), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("issued_by", sa.String(), nullable=False),
        sa.Column("expires", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('reviewer','member')", name="ck_invitation_role"),
    )
    op.create_index("ix_invitation_tenant_expiry", "defly_org_invitations", ["tenant", "expires"])
    op.create_table(
        "defly_password_resets",
        sa.Column("token", sa.String(), primary_key=True),
        sa.Column("user", sa.String(), nullable=False),
        sa.Column("tenant", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("issued_by", sa.String(), nullable=False),
        sa.Column("expires", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant", "user"], ["metra_members.tenant", "metra_members.user"], name="fk_reset_member"),
    )
    op.create_index("ix_reset_account", "defly_password_resets", ["user"])
    conn.execute(sa.text("DELETE FROM metra_one_time_tokens"))

    op.add_column("metra_jobs", sa.Column("source", sa.String(), nullable=True))
    op.add_column("metra_jobs", sa.Column("owner_user_id", sa.String()))
    op.add_column("metra_jobs", sa.Column("integration_binding_id", sa.String(32)))
    op.add_column("metra_jobs", sa.Column("simulated", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("metra_jobs", sa.Column("usage_source", sa.String(), server_default="legacy", nullable=False))
    jobs = backfill_jobs(conn)
    with op.batch_alter_table("metra_jobs") as batch:
        batch.alter_column("source", existing_type=sa.String(), nullable=False)
        batch.alter_column("usage_source", existing_type=sa.String(), server_default="ledger")
        batch.create_check_constraint("ck_job_usage_source", "usage_source IN ('legacy','ledger')")
        batch.create_unique_constraint("uq_job_tenant_id", ["tenant", "id"])
        batch.create_foreign_key("fk_job_org", "metra_organizations", ["tenant"], ["id"])
        batch.create_foreign_key("fk_job_owner", "metra_members", ["tenant", "owner_user_id"], ["tenant", "user"])
        batch.create_foreign_key("fk_job_integration", "defly_integration_tenants", ["tenant", "integration_binding_id"], ["organization", "id"])
        batch.create_check_constraint("ck_job_source", """
            (source = 'workbench' AND owner_user_id IS NOT NULL AND integration_binding_id IS NULL)
            OR (source = 'integration' AND owner_user_id IS NULL AND integration_binding_id IS NOT NULL)
            OR (source = 'legacy' AND owner_user_id IS NULL AND integration_binding_id IS NULL)
        """)
        batch.create_index("ix_job_tenant_created", ["tenant", "created", "id"])
        batch.create_index("ix_job_owner_created", ["tenant", "owner_user_id", "created"])
        batch.create_index("ix_job_integration_created", ["integration_binding_id", "created"])

    op.add_column("metra_report_grants", sa.Column("tenant", sa.String(90)))
    conn.execute(sa.text("""UPDATE metra_report_grants
        SET tenant = (SELECT tenant FROM metra_jobs WHERE metra_jobs.id = metra_report_grants.job)"""))
    with op.batch_alter_table("metra_report_grants") as batch:
        batch.alter_column("tenant", existing_type=sa.String(90), nullable=False)
        batch.create_foreign_key("fk_grant_job", "metra_jobs", ["tenant", "job"], ["tenant", "id"])
        batch.create_foreign_key("fk_grant_member", "metra_members", ["tenant", "user"], ["tenant", "user"])

    usage = op.create_table(
        "defly_model_usage",
        sa.Column("job_id", sa.String(40), primary_key=True),
        sa.Column("request_id", sa.String(), primary_key=True),
        sa.Column("tenant", sa.String(90), nullable=False),
        sa.Column("model_version", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column("input_tokens", sa.BigInteger()),
        sa.Column("output_tokens", sa.BigInteger()),
        sa.Column("cost", sa.Numeric(24, 9)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant", "job_id"], ["metra_jobs.tenant", "metra_jobs.id"], name="fk_usage_job"),
        sa.CheckConstraint("""(status = 'confirmed' AND input_tokens IS NOT NULL AND output_tokens IS NOT NULL
            AND cost IS NOT NULL AND input_tokens >= 0 AND output_tokens >= 0 AND cost >= 0)
            OR (status = 'unsettled' AND input_tokens IS NULL AND output_tokens IS NULL AND cost IS NULL)""", name="ck_usage_amounts"),
    )
    op.create_index("ix_usage_tenant_time", "defly_model_usage", ["tenant", "occurred_at"])
    backfill_usage(conn, usage, jobs)


def backfill_jobs(conn):
    jobs = sa.table("metra_jobs", sa.column("id"), sa.column("tenant"), sa.column("plan", sa.JSON()),
                    sa.column("source"), sa.column("owner_user_id"), sa.column("integration_binding_id"), sa.column("simulated"))
    members = set(conn.execute(sa.text('SELECT tenant, "user" FROM metra_members')))
    bindings = {row.id: (row.organization, row.client, row.external_id) for row in conn.execute(
        sa.text("SELECT id, organization, client, external_id FROM defly_integration_tenants")
    )}
    scopes = {}
    for row in conn.execute(sa.select(jobs.c.id, jobs.c.tenant, jobs.c.plan)).all():
        plan = row.plan or {}
        claim = plan.get("integration")
        owner, binding, source = None, None, "legacy"
        if isinstance(claim, dict) and claim:
            candidate = claim.get("binding")
            if (isinstance(candidate, str) and candidate == plan.get("owner")
                    and bindings.get(candidate) == (row.tenant, claim.get("client"), claim.get("externalTenant"))):
                binding, source = candidate, "integration"
        elif isinstance(plan.get("owner"), str) and (row.tenant, plan["owner"]) in members:
            owner, source = plan["owner"], "workbench"
        estimate = plan.get("estimate") or {}
        simulated = estimate.get("measurementOnly") is True
        scopes[row.id] = (row.tenant, str(plan.get("modelVersion") or ""), simulated)
        conn.execute(jobs.update().where(jobs.c.id == row.id).values(
            source=source, owner_user_id=owner, integration_binding_id=binding, simulated=simulated,
        ))
    return scopes


def backfill_usage(conn, usage, jobs):
    events = sa.table("metra_events", sa.column("seq"), sa.column("job"), sa.column("stamp"), sa.column("more", sa.JSON()))
    seen = set()
    for row in conn.execute(sa.select(events).order_by(events.c.seq)).all():
        more = row.more or {}
        receipt, request_id = more.get("usage"), more.get("requestId")
        if not isinstance(receipt, dict) or not isinstance(request_id, str) or not request_id or row.job not in jobs:
            continue
        key = (row.job, request_id)
        if key in seen:
            continue
        input_tokens, output_tokens = receipt.get("input"), receipt.get("output")
        try:
            cost = Decimal(str(receipt.get("cost"))).quantize(Decimal("0.000000001"))
        except InvalidOperation:
            continue
        if not all(type(value) is int and 0 <= value < 2**63 for value in (input_tokens, output_tokens)):
            continue
        if not cost.is_finite() or not 0 <= cost < 10**15:
            continue
        tenant, version, simulated = jobs[row.job]
        conn.execute(usage.insert().values(
            job_id=row.job, request_id=request_id, tenant=tenant, model_version=version,
            status="confirmed", simulated=simulated, input_tokens=input_tokens,
            output_tokens=output_tokens, cost=cost, currency="CNY",
            occurred_at=datetime.fromtimestamp(row.stamp, timezone.utc),
        ))
        seen.add(key)
