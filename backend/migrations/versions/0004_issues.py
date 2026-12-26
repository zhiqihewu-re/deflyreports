"""Create a searchable index for the authorized issue list. Preserve original jobs."""

from alembic import op
from sqlalchemy.orm import Session
from sqlalchemy import JSON, column, select, table

revision = "0004_issues"
down_revision = "0003_counts"


def upgrade():
    from backend.issues import Entry, rebuild
    conn = op.get_bind()
    Entry.__table__.create(conn, checkfirst=True)
    jobs = table("metra_jobs", column("id"), column("state"), column("plan", JSON()),
                 column("result", JSON()), column("decisions", JSON()))
    with Session(bind=conn) as s:
        for job in s.execute(
            select(jobs.c.id, jobs.c.plan, jobs.c.result, jobs.c.decisions)
            .where(jobs.c.state.in_(["已复核", "待复核", "部分完成"]))
            .execution_options(yield_per=100)
        ):
            rebuild(s, job)
        s.commit()
