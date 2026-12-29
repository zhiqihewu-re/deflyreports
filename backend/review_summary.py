"""Read-only summaries. Never choose an edition, infer ownership, or change a finding."""

from collections import defaultdict
from .c1_frame import PROJECT_DRAWING

DATE_STATUS = "实施日期或试验日期未取得"
RECEIVED = {"已返回", "复用回执"}
SCOPE_REVISION = 264
STAGES = ("通用", "框架", "技术", "核心", "结论")
FULL_RECEIPTS = ("V5.1.10-C2", "V5.1.11-DocumentGroups", "V5.1.12-ReviewEvidence", "V5.1.13-DirectRecords", "V5.1.14-SourceRefs")


def rows(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def technical_progress(groups, total):
    """Count primary group replies, not finished tasks or supplementary calls."""
    returned = sum(g.get("状态") == "已返回" for g in groups)
    return f"已返回 {returned}/{total} 组"


def result_notice(audit, count):
    """Use receipt facts, not the number of findings or billing success."""
    coverage = audit.get("coverage") or {}
    calls = [r for r in rows(audit.get("requestStates")) if r.get("role") in STAGES]
    answers = audit.get("sectionOutputs")

    def received(r):
        if r.get("state") not in RECEIVED | {"截断或结构异常"}:
            return False
        if not isinstance(answers, dict):
            return r.get("state") in RECEIVED
        reply = answers.get(f"{r['role']}-{r.get('batch', 1)}")
        if not isinstance(reply, dict) or not reply:
            return False
        return True

    usable = [r for r in calls if received(r)]
    extracted = any(r["role"] == "框架" for r in usable)
    reviewed = (
        count
        or any(r["role"] != "框架" for r in usable)
        or any(
            row.get("核查结果")
            in ("符合", "未写版本年份", "试验时已被替代", "试验时尚未实施")
            for row in rows(audit.get("standardRows"))
        )
    )
    failed = any(
        r.get("state") not in RECEIVED or r.get("missingImages") for r in calls
    )
    failed |= any(
        x.get("state") in ("未完成", "部分完成") for x in rows(coverage.get("sections"))
    )
    if not calls:
        kind = (
            "none"
            if not count
            and "dispatch" in coverage
            and not coverage.get("reviewed")
            and coverage.get("execution") == "部分完成"
            else "unknown"
        )
    elif not reviewed:
        kind = "none"
    elif failed or len(usable) != len(calls):
        kind = "partial"
    else:
        kind = "complete"
    if kind == "none":
        text = empty = "未取得有效审查结果。不能据此判断受审材料是否存在问题。"
        if extracted:
            text = empty = "仅完成框架提取，" + text
    elif kind == "partial":
        empty = "仅部分范围取得有效审查结果。已取得结果的范围内未列出正式问题，其余范围无法判断。"
        text = (
            f"仅部分范围取得有效审查结果。{count} 项正式问题仅来自已取得结果的范围。"
            if count
            else empty
        )
    else:
        empty = "本次审查范围内未列出正式问题。"
        if kind == "unknown" and coverage.get("execution") == "部分完成":
            empty = "现有记录不足以确认审查范围，请核对回执。"
        text = f"本次共发现{count}项正式问题。" if count else empty
    return dict(kind=kind, text=text, emptyText=empty)


def _date_index(audit):
    """One-hop membership only. Never use file adjacency, names or free text."""
    plan = (
        audit.get("modelRouting") or (audit.get("coverage") or {}).get("dispatch") or {}
    )
    members = {}
    owners = defaultdict(set)
    support = set()
    for i, r in enumerate(rows(plan.get("reports")), 1):
        key = f"报告组{i}"
        support.update(r.get("support") or [])
        for batch in r.get("direct") or []:
            owners[batch].add(key)
        members[key] = set(r.get("pages") or [])
    parent = {}
    for i, r in enumerate(rows(plan.get("records")), 1):
        key = f"记录组{i}"
        members[key] = set(r.get("pages") or [])
        if audit.get("回执协议版本") not in ("V5.1.10-B", "V5.1.10-C1.1", *FULL_RECEIPTS) and i not in support and len(owners[i]) == 1:
            parent[key] = next(iter(owners[i]))
    # A joint review may contain several independent test dates. Match the
    # document batches used by the edition lookup, never the reference images.
    identities = rows((audit.get("dispatchFrame") or {}).get("文书身份"))
    if identities:
        members = {}
        for doc in identities:
            if doc.get("文书ID") and doc.get("页ID"):
                members.setdefault("文书 " + doc["文书ID"], set()).add(doc["页ID"])
    # Only an explicitly addressed page belongs to the group's date evidence.
    address = defaultdict(set)
    for key, pages in members.items():
        for page in pages:
            address[page].add(parent.get(key, key))
    labels = {x.get("页ID"): x.get("采用角色") for x in rows(audit.get("页角色"))}
    dates = defaultdict(dict)
    frame = (audit.get("sectionOutputs") or {}).get("框架-1")
    info = frame.get("规范信息") if isinstance(frame, dict) else {}
    if isinstance(info, dict) and members and rows(info.get("试验日期")):
        from .v5_sources import dates as parse

        for row in rows(info.get("试验日期")):
            page = row.get("来源页")
            value = row.get("日期原文") or row.get("起止日期原文")
            if (
                not isinstance(page, str)
                or len(address.get(page, ())) != 1
                or not parse(value)
            ):
                continue
            dates[next(iter(address[page]))][page + " " + value] = None
    for row in rows(audit.get("standardRows")):
        key = row.get("批次")
        if key in members and row.get("日期依据") and not dates[parent.get(key, key)]:
            dates[parent.get(key, key)][str(row["日期依据"])] = None
    return members, parent, labels, dates


def _standards(audit):
    members, parent, labels, dates = _date_index(audit)
    groups = {}
    pending = {}
    replace = set()
    passed = total = drawings = 0
    for row in rows(audit.get("standardRows")):
        code = str(row.get("规范编号") or "").strip()
        batch = str(row.get("批次") or "")
        pages = row.get("来源页") or []
        origin = "、".join(map(str, pages)) if isinstance(pages, list) else str(pages)
        status = row.get("核查结果")
        if status == PROJECT_DRAWING:
            drawings += 1
            continue
        group = parent.get(batch, batch)
        evidence = "、".join(dates.get(group, {}))
        label = batch or origin or "范围未记录"
        if batch == "页" + origin:
            label = (labels.get(origin) or "文书") + " " + origin
        if (
            status == DATE_STATUS
            and not row.get("日期依据")
            and (batch in members or batch == "页" + origin)
        ):
            # Match the original structured gap exactly. Keep raw rows and errors.
            replace.add(
                " · ".join(filter(None, [batch, origin, code + " " + DATE_STATUS]))
            )
            if batch in members and not evidence:
                pending.setdefault(group, {})[code] = None
        groups.setdefault(code, []).append(
            dict(
                row,
                范围=label,
                同组试验日期=evidence if not row.get("日期依据") else "",
            )
        )
        passed += int(status == "符合")
        total += 1
    gaps = [
        key + " · 缺少该检测组的试验日期依据，无法核对版本（" + "、".join(codes) + "）"
        for key, codes in pending.items()
    ]
    count = sum(bool(k) for k in groups)
    text = (
        f"{count} 个不同规范引用，{total} 条范围核查明细，{passed} 条版本符合。"
        if total
        else "未取得规范核查明细。"
    )
    if drawings:
        text = (text if total else "") + f"项目图纸引用 {drawings} 处，需对照设计文件，不作规范版本核查。"
    return dict(
        text=text,
        count=count,
        total=total,
        passed=passed,
        dateGaps=gaps,
        groups=[dict(code=k or "未提供编号", rows=v) for k, v in groups.items()],
    ), replace


def standard_summary(audit):
    saved = (audit.get("coverage") or {}).get("standardSummary")
    if saved is not None:
        return saved
    return _standards(audit)[0]


def _overview(status, summary, replace):
    if not replace or len(status.get("sections", [])) < 2:
        return status
    sections = list(status["sections"])
    original = sections[1]
    label = original["section"] + " · "
    if not replace.intersection(original.get("gaps", [])):
        return status
    fresh = summary["dateGaps"]
    sections[1] = dict(
        original, gaps=[g for g in original["gaps"] if g not in replace] + fresh
    )
    remove = {label + x for x in replace}
    return dict(
        status,
        sections=sections,
        pending=[p for p in status["pending"] if p not in remove]
        + [label + x for x in fresh],
    )


def overview_status(audit):
    status = audit.get("coverage") or {}
    if status.get("deliveryRevision") in (262, 263, SCOPE_REVISION):
        return status
    if not (audit.get("modelRouting") or status.get("dispatch")):
        return status
    return _overview(status, *_standards(audit))


def new_coverage(out, audit):
    summary, replace = _standards(audit)
    groups = rows(audit.get("technicalGroups"))
    total = len(out["dispatch"]["records"])
    if groups and total:
        out["sections"][2]["progress"] = technical_progress(groups, total)
    return dict(
        _overview(out, summary, replace), deliveryRevision=SCOPE_REVISION, standardSummary=summary
    )
