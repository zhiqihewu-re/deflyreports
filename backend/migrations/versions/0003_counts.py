"""Backfill missing category rollups, without editing the archived model result."""

from alembic import op
import sqlalchemy as sa

revision = "0003_counts"
down_revision = "0002_library"


def upgrade():
    conn = op.get_bind()
    jobs = sa.table(
        "metra_jobs",
        sa.column("id", sa.String),
        sa.column("result", sa.JSON),
        sa.column("summary", sa.JSON),
    )
    s = jobs.c.summary
    ids = conn.scalars(
        sa.select(jobs.c.id).where(
            s["consolidated"].as_integer().is_not(None),
            s["primaryCounts"].as_string().is_(None),
        )
    ).all()
    for key in ids:
        summary, result = conn.execute(
            sa.select(s, jobs.c.result).where(jobs.c.id == key).with_for_update()
        ).one()
        if summary.get("primaryCounts") is not None:
            continue
        counts = dict.fromkeys(["虚假", "不实", "不规范", "其他"], 0)
        for f in result.get("findings", []):
            if f.get("stage") == "复核":
                kind = f.get("kind")
                counts[kind if kind in counts else "其他"] += 1
        if sum(counts.values()) == summary["consolidated"]:
            conn.execute(
                jobs.update()
                .where(jobs.c.id == key)
                .values(summary={**summary, "primaryCounts": counts})
            )
    op.create_index(
        "ix_metra_job_tenant_created",
        "metra_jobs",
        ["tenant", "created"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_metra_event_job_sequence",
        "metra_events",
        ["job", "seq"],
        if_not_exists=True,
    )
