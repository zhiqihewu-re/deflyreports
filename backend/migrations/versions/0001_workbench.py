"""Baseline application tables. Adopt existing workbench installations in place."""

from alembic import op
import sqlalchemy as sa

revision = "0001_workbench"
down_revision = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("metra_accounts"):
        op.create_table(
            "metra_accounts",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("password", sa.String(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("created", sa.Float(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("name"),
        )
    if not inspector.has_table("metra_audit"):
        op.create_table(
            "metra_audit",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("tenant", sa.String(), nullable=False),
            sa.Column("actor", sa.String(), nullable=False),
            sa.Column("action", sa.String(), nullable=False),
            sa.Column("target", sa.String(), nullable=False),
            sa.Column("stamp", sa.Float(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "ix_metra_audit_stamp" not in {
        r["name"] for r in inspector.get_indexes("metra_audit")
    }:
        op.create_index(
            op.f("ix_metra_audit_stamp"), "metra_audit", ["stamp"], unique=False
        )
    if "ix_metra_audit_tenant" not in {
        r["name"] for r in inspector.get_indexes("metra_audit")
    }:
        op.create_index(
            op.f("ix_metra_audit_tenant"), "metra_audit", ["tenant"], unique=False
        )
    if not inspector.has_table("metra_chat_messages"):
        op.create_table(
            "metra_chat_messages",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("thread", sa.String(), nullable=False),
            sa.Column("question", sa.Text(), nullable=False),
            sa.Column("focus", sa.JSON(), nullable=False),
            sa.Column("response", sa.JSON(), nullable=False),
            sa.Column("stamp", sa.Float(), nullable=False),
            sa.Column("added", sa.Boolean(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "ix_metra_chat_messages_thread" not in {
        r["name"] for r in inspector.get_indexes("metra_chat_messages")
    }:
        op.create_index(
            op.f("ix_metra_chat_messages_thread"),
            "metra_chat_messages",
            ["thread"],
            unique=False,
        )
    if not inspector.has_table("metra_chat_threads"):
        op.create_table(
            "metra_chat_threads",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("tenant", sa.String(), nullable=False),
            sa.Column("owner", sa.String(), nullable=False),
            sa.Column("job", sa.String(), nullable=False),
            sa.Column("title", sa.String(), nullable=False),
            sa.Column("stamp", sa.Float(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "ix_metra_chat_threads_job" not in {
        r["name"] for r in inspector.get_indexes("metra_chat_threads")
    }:
        op.create_index(
            op.f("ix_metra_chat_threads_job"),
            "metra_chat_threads",
            ["job"],
            unique=False,
        )
    if "ix_metra_chat_threads_owner" not in {
        r["name"] for r in inspector.get_indexes("metra_chat_threads")
    }:
        op.create_index(
            op.f("ix_metra_chat_threads_owner"),
            "metra_chat_threads",
            ["owner"],
            unique=False,
        )
    if "ix_metra_chat_threads_tenant" not in {
        r["name"] for r in inspector.get_indexes("metra_chat_threads")
    }:
        op.create_index(
            op.f("ix_metra_chat_threads_tenant"),
            "metra_chat_threads",
            ["tenant"],
            unique=False,
        )
    if not inspector.has_table("metra_events"):
        op.create_table(
            "metra_events",
            sa.Column("seq", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("job", sa.String(), nullable=False),
            sa.Column("stamp", sa.Float(), nullable=False),
            sa.Column("stage", sa.String(), nullable=False),
            sa.Column("message", sa.String(), nullable=False),
            sa.Column("more", sa.JSON(), nullable=False),
            sa.PrimaryKeyConstraint("seq"),
        )
    if "ix_metra_events_job" not in {
        r["name"] for r in inspector.get_indexes("metra_events")
    }:
        op.create_index(
            op.f("ix_metra_events_job"), "metra_events", ["job"], unique=False
        )
    if not inspector.has_table("metra_extra_opinions"):
        op.create_table(
            "metra_extra_opinions",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("job", sa.String(), nullable=False),
            sa.Column("source", sa.String(), nullable=False),
            sa.Column("card", sa.JSON(), nullable=False),
            sa.Column("created", sa.Float(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "ix_metra_extra_opinions_job" not in {
        r["name"] for r in inspector.get_indexes("metra_extra_opinions")
    }:
        op.create_index(
            op.f("ix_metra_extra_opinions_job"),
            "metra_extra_opinions",
            ["job"],
            unique=False,
        )
    if not inspector.has_table("metra_jobs"):
        op.create_table(
            "metra_jobs",
            sa.Column("id", sa.String(length=40), nullable=False),
            sa.Column("tenant", sa.String(length=90), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("names", sa.JSON(), nullable=False),
            sa.Column("folder", sa.String(), nullable=False),
            sa.Column("state", sa.String(), nullable=False),
            sa.Column("created", sa.Float(), nullable=False),
            sa.Column("started", sa.Float(), nullable=False),
            sa.Column("ended", sa.Float(), nullable=False),
            sa.Column("heartbeat", sa.Float(), nullable=False),
            sa.Column("config", sa.Text(), nullable=False),
            sa.Column("plan", sa.JSON(), nullable=False),
            sa.Column("result", sa.JSON(), nullable=False),
            sa.Column("summary", sa.JSON(), nullable=False),
            sa.Column("decisions", sa.JSON(), nullable=False),
            sa.Column("money", sa.Float(), nullable=False),
            sa.Column("pending", sa.JSON(), nullable=False),
            sa.Column("tokens", sa.Integer(), nullable=False),
            sa.Column("generation", sa.Integer(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "ix_metra_jobs_state" not in {
        r["name"] for r in inspector.get_indexes("metra_jobs")
    }:
        op.create_index(
            op.f("ix_metra_jobs_state"), "metra_jobs", ["state"], unique=False
        )
    if "ix_metra_jobs_tenant" not in {
        r["name"] for r in inspector.get_indexes("metra_jobs")
    }:
        op.create_index(
            op.f("ix_metra_jobs_tenant"), "metra_jobs", ["tenant"], unique=False
        )
    if not inspector.has_table("metra_login_attempts"):
        op.create_table(
            "metra_login_attempts",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("key", sa.String(), nullable=False),
            sa.Column("stamp", sa.Float(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "ix_metra_login_attempts_key" not in {
        r["name"] for r in inspector.get_indexes("metra_login_attempts")
    }:
        op.create_index(
            op.f("ix_metra_login_attempts_key"),
            "metra_login_attempts",
            ["key"],
            unique=False,
        )
    if not inspector.has_table("metra_members"):
        op.create_table(
            "metra_members",
            sa.Column("user", sa.String(), nullable=False),
            sa.Column("tenant", sa.String(), nullable=False),
            sa.Column("role", sa.String(), nullable=False),
            sa.PrimaryKeyConstraint("user"),
        )
    if "ix_metra_members_tenant" not in {
        r["name"] for r in inspector.get_indexes("metra_members")
    }:
        op.create_index(
            op.f("ix_metra_members_tenant"), "metra_members", ["tenant"], unique=False
        )
    if not inspector.has_table("metra_one_time_tokens"):
        op.create_table(
            "metra_one_time_tokens",
            sa.Column("token", sa.String(), nullable=False),
            sa.Column("purpose", sa.String(), nullable=False),
            sa.Column("user", sa.String(), nullable=False),
            sa.Column("tenant", sa.String(), nullable=False),
            sa.Column("role", sa.String(), nullable=False),
            sa.Column("expires", sa.Float(), nullable=False),
            sa.PrimaryKeyConstraint("token"),
        )
    if not inspector.has_table("metra_organizations"):
        op.create_table(
            "metra_organizations",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("policy", sa.String(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if not inspector.has_table("metra_profiles"):
        op.create_table(
            "metra_profiles",
            sa.Column("tenant", sa.String(length=90), nullable=False),
            sa.Column("config", sa.Text(), nullable=False),
            sa.Column("rules", sa.JSON(), nullable=False),
            sa.PrimaryKeyConstraint("tenant"),
        )
    if not inspector.has_table("metra_report_grants"):
        op.create_table(
            "metra_report_grants",
            sa.Column("job", sa.String(), nullable=False),
            sa.Column("user", sa.String(), nullable=False),
            sa.PrimaryKeyConstraint("job", "user"),
        )
    if not inspector.has_table("metra_sessions"):
        op.create_table(
            "metra_sessions",
            sa.Column("token", sa.String(), nullable=False),
            sa.Column("user", sa.String(), nullable=False),
            sa.Column("expires", sa.Float(), nullable=False),
            sa.PrimaryKeyConstraint("token"),
        )
    if "ix_metra_sessions_user" not in {
        r["name"] for r in inspector.get_indexes("metra_sessions")
    }:
        op.create_index(
            op.f("ix_metra_sessions_user"), "metra_sessions", ["user"], unique=False
        )
    if not inspector.has_table("metra_studio_versions"):
        op.create_table(
            "metra_studio_versions",
            sa.Column("tenant", sa.String(length=90), nullable=False),
            sa.Column("number", sa.Integer(), nullable=False),
            sa.Column("author", sa.String(), nullable=False),
            sa.Column("created", sa.Float(), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.PrimaryKeyConstraint("tenant", "number"),
        )


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to roll back this baseline")
