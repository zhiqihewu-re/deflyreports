"""Read only final, explicit evidence. Missing legacy counts are JSON null."""

from collections.abc import Mapping

OUTCOMES = frozenset(['conclusion', 'gap', 'not_applicable'])


def counts(report):
    """A missing or empty list has no proof of complete enumeration in V5.1."""
    total = undetermined = row_count = gaps = None
    points = report.get("checkpoints")
    if isinstance(points, list) and points and all(
        isinstance(row, Mapping)
        and isinstance(row.get("check_point"), str)
        and row["check_point"].strip() for row in points
    ):
        if len({r["check_point"].strip() for r in points}) == len(points):
            total = len(points)
            if all(
                isinstance(r.get("outcome"), str) and r["outcome"] in OUTCOMES
                for r in points
            ):
                undetermined = sum(r["outcome"] != "conclusion" for r in points)

    rows = report.get("ruleLedger")
    if isinstance(rows, list) and rows and all(isinstance(r, Mapping) and r for r in rows):
        row_count = len(rows)
        if all(isinstance(r.get("status"), str) and r["status"].strip() for r in rows):
            gaps = sum(r["status"] == "insufficient" for r in rows)
    return {
        'checkpointTotal': total,
        'undeterminedCount': undetermined,
        'ruleLedgerRowCount': row_count,
        'gapCount': gaps,
    }
