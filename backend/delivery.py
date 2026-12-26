"""Count published opinions separately from model classification coverage."""

KINDS = ("虚假", "不实", "不规范", "其他")


def classification_counts(findings):
    counts = dict.fromkeys(KINDS, 0)
    missing = 0
    for card in findings:
        if card.get("classification") != "llm" or card.get("kind") not in counts:
            missing += 1
        else:
            counts[card["kind"]] += 1
    return dict(
        counts=counts,
        classificationMissing=missing,
        total=sum(counts.values()) + missing,
    )


def legacy_status(audit, card):
    """Return a hold label or None. A projection or a human action is never proof."""
    key = card.get("opinionId")
    unknown = "历史状态待核实"
    draft = "历史初稿"
    if (
        not key
        or key in (audit.get("pendingIds") or [])
        or key in (audit.get("revisionPending") or [])
    ):
        return unknown
    if card.get("draft") or key in (audit.get("withheld") or {}):
        return draft
    stages = {"主审", "跨批", "复核", "更正复评"}
    decision = None
    for batch in audit.get("decisions") or []:
        if not isinstance(batch, dict) or batch.get("stage") not in stages:
            continue
        expected_version = card.get("version", audit.get("version"))
        if batch.get("version", expected_version) != expected_version:
            continue
        matches = [
            v
            for v in batch.get("verdicts") or []
            if isinstance(v, dict) and v.get("itemId") == key
        ]
        if key in (batch.get("damaged") or []) or len(matches) > 1:
            return unknown
        if matches:
            row = matches[0]
            if decision is not None and batch.get("stage") == "主审":
                return unknown
            decision = row.get("decision", "")
            if decision == "修改":
                content = row.get("change") or {}
                if (
                    not isinstance(content, dict)
                    or not content.get("title")
                    or any(
                        content[f] != card.get(f)
                        for f in (
                            "title",
                            "actual",
                            "expected",
                            "refs",
                            "groupIds",
                            "detail",
                        )
                        if f in content
                    )
                ):
                    return unknown
    if decision is not None:
        return (
            None
            if decision in ("确认", "修改")
            else draft
            if decision == "排除"
            else unknown
        )

    completed = {
        (r.get("stage"), r.get("batch", 1))
        for r in audit.get("completed") or []
        if isinstance(r, dict)
    }
    only = audit.get("generalOnly")
    role = "通用" if only else "主审"
    if not any(s == role for s, _ in completed):
        if any(s in ("通用", "初审") for s, _ in completed) and not only:
            return draft
        return unknown
    if audit.get("pendingDisputes") or any(
        e.get("stage") in stages | {"结论" if not only else "通用"}
        for e in audit.get("errors", [])
        if isinstance(e, dict)
    ):
        return unknown
    if not only:
        n = audit.get("leads")
        if (
            not isinstance(n, int)
            or n < 1
            or n > len(completed)
            or any(("主审", i) not in completed for i in range(1, n + 1))
            or ("结论", 1) not in completed
            or audit.get("conclusionStatus") != "已完成"
        ):
            return unknown
    response = audit.get("classificationReply")
    if not isinstance(response, dict) or not isinstance(response.get("labels"), list):
        return unknown
    labels = response["labels"]
    matching = [v for v in labels if isinstance(v, dict) and v.get("itemId") == key]
    if (
        ("分类", 1) in completed
        and len(matching) == 1
        and card.get("classification") == "llm"
        and card.get("kind") in KINDS
        and matching[0].get("kind") == card.get("kind")
    ):
        return None
    return unknown


def partition_delivery(result):
    audit = result.get("professionalReview") or {}
    rows = result.get("findings", [])
    if audit.get("publicationVersion"):
        return rows, []
    from collections import Counter

    ids = Counter(row.get("opinionId") for row in rows)
    published, held = [], []
    for card in rows:
        status = (
            "历史状态待核实"
            if ids[card.get("opinionId")] != 1
            else legacy_status(audit, card)
        )
        if status:
            held.append(dict(card, historyStatus=status))
        else:
            published.append(card)
    return published, held


def report_view(job):
    """Build a read-only view without touching stored reports or manual records."""
    result = dict(job.result)
    rows, held = partition_delivery(result)
    result["findings"] = rows
    history = list(result.get("historicalOpinions", []))
    history.extend(
        dict(card, handling=job.decisions.get(card.get("opinionId"), {}))
        for card in held
    )
    if job.plan.get("inactiveRevision"):
        history.extend(
            dict(
                card,
                historyStatus="更正未生效",
                handling=job.decisions.get(card["opinionId"], {}),
            )
            for card in rows
        )
        result["findings"] = []
    result["historicalOpinions"] = history
    if held or job.plan.get("inactiveRevision"):
        audit = dict(result.get("professionalReview") or {})
        audit["summary"] = (
            "本次更正未生效，原版仍有效。"
            if job.plan.get("inactiveRevision")
            else "历史版本含未核实意见，正式意见仅列有交付依据的项目。"
        )
        if job.plan.get("inactiveRevision"):
            audit.pop("conclusion", None)
            audit["conclusionStatus"] = "未出具"
        audit["sections"] = [
            dict(
                row,
                summary="",
                count=sum(
                    c.get("section") == row.get("section") for c in result["findings"]
                ),
            )
            for row in audit.get("sections", [])
        ]
        result["professionalReview"] = audit
    return result


def legacy_index(session, scope):
    """Read only the delivery fields of visible legacy jobs, never pages or tool caches."""
    from sqlalchemy import select
    from .store import Job

    audit = Job.result["professionalReview"]
    fields = (
        "version",
        "generalOnly",
        "completed",
        "decisions",
        "leads",
        "errors",
        "pendingIds",
        "revisionPending",
        "pendingDisputes",
        "withheld",
        "classificationReply",
        "conclusionStatus",
    )
    stmt = select(Job.id, Job.result["findings"], *(audit[k] for k in fields)).where(
        scope,
        Job.state.in_(["已完成", "部分完成"]),
        audit["publicationVersion"].as_integer().is_(None),
    )
    result = {}
    for key, findings, *values in session.execute(stmt):
        if not findings:
            continue
        meta = {k: v for k, v in zip(fields, values) if v is not None}
        formal, held = partition_delivery(
            dict(findings=findings, professionalReview=meta)
        )
        if held:
            result[key] = (formal, held)
    return result


def public_summary(job, index):
    row = job.public()
    if job.id in index:
        formal, held = index[job.id]
        row["summary"] = dict(
            row["summary"],
            **classification_counts(formal),
            count=len(formal),
            summary=f"有 {len(held)} 条历史意见单列，详见原报告。",
        )
    return row
