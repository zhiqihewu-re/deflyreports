"""Record one durable provider receipt per request inside the locked job transaction."""

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .store import ModelUsage


def record(session, job, request_id, receipt=None):
    insert = postgres_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    cost = Decimal(str(receipt["cost"])).quantize(Decimal("0.000000001")) if receipt and not receipt.get("priceUnknown") else None
    statement = insert(ModelUsage).values(
        job_id=job.id, request_id=request_id, tenant=job.tenant,
        model_version=job.plan.get("modelVersion") or "",
        status="confirmed" if cost is not None else "unsettled", simulated=job.simulated,
        input_tokens=receipt["input"] if receipt else None,
        output_tokens=receipt["output"] if receipt else None,
        cost=cost, currency="CNY", occurred_at=datetime.now(timezone.utc),
    )
    statement = statement.on_conflict_do_nothing(
        index_elements=[ModelUsage.job_id, ModelUsage.request_id],
    ).returning(ModelUsage.request_id)
    if session.scalar(statement) is None:
        return False
    if receipt:
        job.money = float(Decimal(str(job.money)).quantize(Decimal("0.000000001")) + (cost or 0))
        job.tokens += receipt["input"] + receipt["output"]
    return True
