"""Only consume the frozen public manifest, never private prompts or traces."""

import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from .statistics import counts

PREFIX = "/api/integration"
CATEGORIES = {
    "虚假": "虚假风险",
    "不实": "不实风险",
    "不规范": "严重不规范行为",
    "其他": "其他问题",
}
LABEL = {
    "partial": "部分完成",
    "fail": "发现问题",
    "pass": "未发现确定性问题",
    "insufficient_evidence": "未产出有效结论",
}
TITLES = ["【一、整体分析】", "【二、问题清单】", "【三、结论与处置建议】"]


def usage(calls):
    known = 0
    totals = [0, 0]
    attempts = [r for r in calls if not (r.get("cache_hit") or r.get("cached"))]
    for row in attempts:
        for i, name in enumerate(("input_tokens", "output_tokens")):
            n = (row.get("reported_usage") or {}).get(name)
            if type(n) is int and n >= 0:
                totals[i] += n
                known += 1
    status = (
        "complete"
        if known == len(attempts) * 2
        else "partial"
        if known
        else "unavailable"
    )
    return {
        "input_tokens": totals[0] if status != "unavailable" else None,
        "output_tokens": totals[1] if status != "unavailable" else None,
        "total_tokens": sum(totals) if status != "unavailable" else None,
        "status": status,
    }


def aggregate(rows):
    counts = Counter(r["status"] for r in rows)
    result = usage([{"reported_usage": r} for r in rows])
    incomplete = len(rows) - counts["complete"]
    if incomplete and result["status"] == "complete":
        result["status"] = "partial"
    return dict(result, task_count=len(rows), incomplete_task_count=incomplete)


def envelope_fields(key, now):
    path = f"{PREFIX}/detailed-report/{key}"
    return {
        "status": "completed",
        "task_id": key,
        "completed_at": now,
        "detailed_report_url": path,
        "detailed_report_pdf_url": path + "/pdf",
    }


def sandbox(key, now):
    return dict(
        json.loads(Path(__file__).with_name("sandbox.json").read_text("utf8")),
        **envelope_fields(key, now),
    )


class UnclassifiedIssue(ValueError):
    """A confirmed issue cannot be silently assigned to a legacy bucket."""


def project(key, now, manifest, calls):
    report = manifest["report"]
    issues = report["issues"]
    display = manifest["display"]
    state = display.get("overviewStatus") or display.get("reviewStatus") or {}
    pending = list(dict.fromkeys(state.get("pending", [])))
    limitations = [report["bounds"]] if report["bounds"] else []
    if state.get("excluded"):
        limitations.append("部分范围未纳入本次审查。")
    if state.get("warnings") or (not state and display.get("overviewGaps")):
        limitations.append("存在需核实的审查限制。")
    partial = report["state"] == "部分完成" or state.get("execution") == "部分完成"
    if partial and not limitations:
        limitations.append("部分审查步骤未完成，已完成的问题和结论仍可查看。")
    if pending and not any("待核" in s for s in limitations):
        limitations.append("仍有内容待核实。")
    complete = (
        report["state"] == "已完成"
        and not partial
        and not limitations
        and not report["generalOnly"]
        and report["pageCount"] > 0
        and len(report["sections"]) == 5
        and all(s["state"] == "已完成" for s in report["sections"])
    )
    if not complete and not limitations:
        limitations.append("未取得完整审查范围的完成证据。")
    status = "partial" if partial else "fail" if issues else "pass" if complete else "insufficient_evidence"
    buckets = dict.fromkeys(CATEGORIES.values(), 0)
    rules, lines = [], []
    for i, row in enumerate(issues, 1):
        category = CATEGORIES.get(row["grade"])
        if not category:
            raise UnclassifiedIssue("正式问题未分类，暂停发布，等待确认映射")
        buckets[category] += 1
        summary = row["summary"].replace("**", "")
        rules.append(
            {
                "display_name": summary,
                "status": "fail",
                "status_label": "不通过",
                "category": category,
                "message": summary,
            }
        )
        location = row["location"]["text"]
        lines.append(
            f"{i}. 【{category}】{summary}"
            + (f"；位置：{location}" if location else "")
        )
    by_status = {
        k: v
        for k, v in {"confirmed": len(issues), "pending_review": len(pending)}.items()
        if v
    }
    count = dict(
        total=len(issues),
        by_category=buckets,
        entry_total=sum(by_status.values()),
        by_review_status=by_status,
        **dict(zip(("xj", "bs", "bgf", "qt"), buckets.values())),
    )
    dist = " / ".join(f"{k} {n}" for k, n in buckets.items())
    header = f"问题清单共 {len(lines)} 项（{dist}）" if lines else "未发现确定性问题。"
    if report["state"] == "已入库":
        header = "尚未审查，无审查问题清单。"
    analysis = "\n".join([*limitations, report["overview"]])
    conclusion = "\n".join([LABEL[status], *limitations, *report["actions"]])
    sections = [
        {"id": i, "title": t, "text": s.replace("**", "")}
        for i, t, s in zip(
            ("analysis", "issues", "conclusion"),
            TITLES,
            (analysis, "\n".join([header, *lines]), conclusion),
        )
    ]
    profile = report["profiles"][0] if len(report["profiles"]) == 1 else {}
    facts = {
        "report_no": profile.get("报告编号", ""),
        "entrust_no": profile.get("委托编号", ""),
        "sample_no": profile.get("样品编号", ""),
        "material_type": profile.get("样品名称", ""),
        "grade": profile.get("等级", ""),
    }
    items = []
    seen = set()

    def normal(value):
        return re.sub(
            r"[\s/、，,;；。]", "", unicodedata.normalize("NFKC", value).lower()
        )

    for row in report["core"]:
        decision = {"通过": "pass", "不通过": "fail", "不适用": "not_applicable"}.get(
            row["decision"], ""
        )
        a, b = normal(row["reported"]), normal(row["reportedRequirement"])
        identity = normal(row["item"]), a, decision
        unit = r"[a-z%‰°μ³²·/]{1,8}"
        if (
            identity in seen
            or not (a or b)
            or (re.fullmatch(unit, a) and (not b or re.fullmatch(unit, b)))
        ):
            continue
        if (
            decision == "not_applicable"
            and not b
            and re.fullmatch(r"\d+\s*/\s*\d+", row["reported"])
        ):
            continue
        seen.add(identity)
        items.append(
            {
                "param_name": row["item"],
                "detect_result": row["reported"],
                "technical_indicators": row["reportedRequirement"],
                "conclusion": decision,
                "conclusion_label": row["decision"] if decision else "",
            }
        )
    standards = [
        {
            "basis_code": r["code"],
            "source": "report",
            "status": "declared_in_report",
            "version_tag": "",
            "publish_year": "",
        }
        for r in report["standards"]
        if r["cited"]
    ]
    counters = counts(report)
    ledger = report.get("ruleLedger")
    ledger = ledger if isinstance(ledger, list) else []
    for row in ledger:
        if isinstance(row, dict) and row.get("status") in ("pass", "not_applicable"):
            rules.append({k: str(row.get(k) or "") for k in
                          ("display_name", "status", "status_label", "message")} | {"category": ""})

    return dict(
        **envelope_fields(key, now),
        overall_status=status,
        overall_label=LABEL[status],
        partial=partial,
        review_limitations=limitations,
        summary=report["overview"],
        facts=facts,
        material_type=facts["material_type"],
        grade=facts["grade"],
        issue_count=count,
        rule_summary=rules,
        detection_items=items,
        candidates=[],
        meta={
            **counters,
            "unavailableCounts": [key for key, value in counters.items() if value is None],
            "countSource": "explicit_ledger" if all(v is not None for v in counters.values()) else "incomplete_evidence",
            "issueCount": len(lines),
            "confirmedCount": len(issues),
            "statusEntryCounts": {k: v for k, v in by_status.items() if k != "confirmed"},
            "detectionSource": "report" if items else "",
            "detectionSourceLabel": "报告原文" if items else "",
            "detectionItemCount": len(items),
        },
        gap_count=counters["gapCount"],
        three_section_source="new_chain",
        three_section_analysis=sections,
        narrative_analysis="",
        token_usage=usage(calls),
        standard_versions=standards,
        rule_version="",
        annotated_pdf_url="",
        annotated_pdf_urls=[],
        annotation_status="",
        annotation_commands=[],
    )
