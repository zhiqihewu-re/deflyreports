"""Read settled V4 receipts without changing reservations or initiating recovery."""

from sqlalchemy import select

from .store import Event


def journal(session, job):
    usage, answers = [], {}
    events = select(Event.more).where(Event.job == job.id).order_by(Event.seq)
    for event in session.scalars(events):
        receipt = event.get("usage")
        if not receipt:
            continue
        usage.append(receipt)
        signature = event.get("signature")
        raw = event.get("reviewResponse")
        if (
            signature
            and raw
            and receipt.get("structured")
            and receipt.get("reusable", True)
        ):
            answers[signature] = raw
    return dict(
        usage=usage, answers=answers, elapsed=job.plan["budget"].get("elapsed", 0)
    )
