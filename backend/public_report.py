"""The user-facing review, shared by the task page and both export formats."""

import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone

from . import display, review_summary
from .c1_frame import PROJECT_DRAWING

GRADES = ("虚假", "不实", "不规范", "其他", "未分类")
GRADE_LABELS = {"虚假": "虚假风险", "不实": "不实风险", "不规范": "不规范行为", "其他": "其他", "未分类": "未分类"}
SECTIONS = ("通用审查", "标准规范审查", "试验过程审查", "核心数据审查", "结论审查")
PROFILE = ("样品名称", "规格型号", "等级", "报告编号", "样品编号", "工程名称", "委托单位")
DIMENSIONS = ("样品审查", "设备审查", "过程审查", "参数审查")
CORE_FIELDS = ("检测项目", "报告技术指标", "适用技术要求", "报告结果", "记录原值", "复算结果")
CORE_VALUES = ("item", "reportedRequirement", "requirement", "reported", "recorded", "recalculated")
CORE_CHECKS = (("指标填报", "indicator"), ("实测符合性", "compliance"), ("单项判定", "decision"), ("错录核对", "transfer"))
PROBLEM_FIELDS = ("问题分类", "问题简述", "原文位置")
VERSION_PROBLEMS = {"试验时已被替代", "试验时尚未实施", "未写版本年份"}
NAMES = {
    "报告": "检测报告", "检测报告": "检测报告",
    "记录": "记录表", "原始记录": "记录表", "试验记录": "记录表", "检测记录": "记录表",
    "委托": "委托单", "委托单": "委托单", "任务": "任务单", "任务单": "任务单",
    "任务分配单": "任务单", "附件": "附件", "其他": "附件", "证书": "证书",
}
ADDRESS = r"[1-9]\d*\.[1-9]\d*(?:\.\d+(?:\.c\d+)?)?"
TAGGED = re.compile(r"(?:页ID\s*[:：]?\s*|页\s*)(" + ADDRESS + r")(?![\d.])")


def text(value):
    if isinstance(value, dict):
        return " · ".join(filter(None, (text(v) for v in value.values())))
    if isinstance(value, list):
        return "、".join(filter(None, (text(v) for v in value)))
    return display.text(value)


def unique(values):
    return list(dict.fromkeys(value for value in values if value))


def standard_overview(summary):
    groups = [group for group in summary.get("groups", []) if group.get("code") != "未提供编号"]
    if not groups:
        return "未取得可核对的规范编号。"
    outcomes = Counter()
    for group in groups:
        states = {row.get("核查结果") for row in group["rows"]}
        if states & VERSION_PROBLEMS:
            outcomes["发现版本问题"] += 1
        elif states == {"符合"}:
            outcomes["版本与试验日期相符"] += 1
        else:
            outcomes["存在日期待核的引用"] += 1
    notes = "，".join(f"{n} 项{k}" for k, n in outcomes.items())
    return f"共核查 {len(groups)} 项规范引用，{notes}。各材料引用的日期核查结果以对应原文为准。"


def applicable_evidence(audit):
    """Resolve receipt citations against saved evidence without changing the audit."""
    from . import v5_sources
    accepted = list(audit.get("applicableStandards") or [])
    outputs = audit.get("sectionOutputs") or {}
    for package in audit.get("sources") or []:
        role = {3: "技术", 4: "核心"}.get(package.get("板块"))
        if not role:
            continue
        group = package.get("组")
        reply = outputs.get(f"{role}-{group}") or {}
        materials = package.get("资料") or []
        pages = next((g.get("页", []) for g in audit.get("technicalGroups") or []
                      if role == "技术" and g.get("组") == group), [])
        if role == "核心":
            pages = list(dict.fromkeys(p for row in audit.get("coreRows") or []
                                      if row.get("报告组") == group for p in row.get("来源页", [])))
        resolved = []
        for row in reply.get("正确适用规范") or []:
            source = row.get("出处", "").strip()
            quote = re.sub(r"\s+", "", row.get("原文引文", ""))
            code = v5_sources.standards.norm(row.get("规范编号", ""))
            candidates = {
                fragment["出处"].strip()
                for material in materials if v5_sources.standards.norm(material["标准号"]) == code
                for fragment in material.get("原文片段", [])
                if source and re.sub(r" · L\d+[–-]\d+$", "", fragment["出处"].strip())
                   == re.sub(r" · L\d+[–-]\d+$", "", source)
                and len(quote) >= 8 and quote in re.sub(r"\s+", "", fragment["原文"])
            }
            if len(candidates) == 1:
                resolved.append(dict(row, 出处=next(iter(candidates))))
        confirmed = v5_sources.confirmed_applicability(
            resolved, materials, audit.get("standardRows") or [], pages)
        for row in confirmed:
            if not any(all(old.get(k) == v for k, v in row.items()) for old in accepted):
                accepted.append(dict(row, 用途="试验方法" if role == "技术" else "报告判定",
                                     来源页=pages))
    return accepted


def group_labels(audit, profiles, scope):
    routing = audit.get("modelRouting") or {}
    frame = audit.get("dispatchFrame") or (audit.get("sectionOutputs") or {}).get("框架-1") or {}
    identities = display.rows(frame.get("文书身份")) if isinstance(frame, dict) else []
    labels = {}
    for name, key in (("报告", "reports"), ("记录", "records")):
        groups = display.rows(routing.get(key))
        for i, group in enumerate(groups):
            pages = [p for p in group.get("pages", []) if p in scope and re.fullmatch(ADDRESS, p)]
            if not pages:
                continue
            profile = profiles[i] if key == "reports" and i < len(profiles) else {}
            numbers = unique(text(r.get("文书编号")) for r in identities if r.get("页ID") in pages)
            number = profile.get("报告编号") or (numbers[0] if len(numbers) == 1 else "")
            file, page = pages[0].split(".")[:2]
            label = (number or name) + f"（文件{file}第{page}页起）"
            for ref in pages:
                labels[ref] = label
    return labels


C2 = "V5.1.10-C2"


def verbatim(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "、".join(map(verbatim, value))
    if isinstance(value, dict):
        return " · ".join(f"{k} {verbatim(v)}" for k, v in value.items())
    return "" if value is None else str(value)


def citation_rows(audit, cited, location):
    """Keep every quotation. A stored match describes provenance only."""
    def identity(row):
        code = re.sub(r"\s+", "", text(row.get("规范编号"))).upper()
        return (code, *(text(row.get(k)) for k in ("用途", "组", "适用范围", "出处", "原文引文")))

    matched = {identity(r) for r in display.rows(audit.get("applicableStandards"))}
    groups = {}
    for row in display.rows(audit.get("modelCitations")):
        code = verbatim(row.get("规范编号"))
        groups.setdefault(code, []).append(dict(
            purpose=verbatim(row.get("用途")), group=verbatim(row.get("组")),
            scope=verbatim(row.get("适用范围")), source=verbatim(row.get("出处")),
            quote=verbatim(row.get("原文引文")), location=location(row.get("来源页")),
            status="已匹配" if identity(row) in matched else "未匹配",
        ))
    for code in cited:
        groups.setdefault(code, [])
    return [dict(code=code, cited=code in cited, evidence=items) for code, items in groups.items()]


def complete_issue(item, section, grade, location):
    raw = item.get("original")
    raw = raw if isinstance(raw, dict) else {}
    title = verbatim(raw.get("问题项"))
    project = verbatim(raw.get("检测项目"))
    subproject = verbatim(raw.get("子项名称"))
    detail = verbatim(raw.get("问题说明", raw.get("问题描述", item.get("detail"))))
    subject = " · ".join(filter(None, (project, subproject)))
    summary = "\n".join(filter(None, (title, subject, detail)))
    notice = "" if detail.strip() else "模型未提供问题正文"
    return dict(
        key=item["opinionId"], section=section, grade=grade,
        **({"initialDetail": verbatim(raw["原答问题描述"])} if "原答问题描述" in raw else {}),
        dimension=verbatim(raw.get("审查维度")), title=title, project=project, subproject=subproject, summary=detail,
        listSummary=summary, detail=detail, notice=notice,
        basis=verbatim(raw.get("依据", item.get("basis"))),
        location=location(raw.get("原件位置", item.get("location"))),
        action=verbatim(item.get("action")),
    )


# Only resolve explicit document addresses. Leave model prose untouched.
DOC_PAGE = re.compile(
    r"(?<![A-Za-z0-9_-])(DOC-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)[\s,，]+"
    r"(?:页(?:ID)?\s*[:：]?\s*)?([1-9]\d*\.[1-9]\d*)(?![\d.])"
)


def standard_issues(versions):
    """Group exceptions by cited edition, keeping the full citation ledger intact."""
    rows = []
    labels = {"未写版本年份": "版本号缺年份", "试验时已被替代": "试验时使用非现行版本"}
    for group in versions["groups"]:
        refs = [ref for ref in group["references"] if is_standard_alert(ref)]
        if not refs:
            continue
        number = f"S{len(rows) + 1}"
        results = unique(r["result"] for r in refs)
        reason = "、".join(labels.get(result, result) for result in results)
        group.update(issueNumber=number, issueLabel=reason)
        links = {}
        bases = {}
        for ref in refs:
            loc = ref["location"]
            for link in loc["links"]:
                links.setdefault(link["ref"], link)
            dates = []
            if ref["period"]:
                dates.append("试验日期 " + ref["period"])
            if ref["result"] == "试验时已被替代" and ref["replaced"]:
                dates.append("替代日期 " + ref["replaced"])
            elif ref["effective"]:
                dates.append("实施日期 " + ref["effective"])
            if len(results) > 1:
                dates.insert(0, ref["result"])
            bases.setdefault(" · ".join(dates), []).append(loc["text"])
        basis = "；".join(("、".join(unique(positions)) + "：" if len(bases) > 1 else "") + text
                         for text, positions in bases.items() if text)
        position = "、".join(unique(r["location"]["text"] for r in refs))
        rows.append(dict(number=number, code=group["code"], reason=reason,
                         detail=f"{group['code']}　{reason}", basis=basis, citationCount=len(refs),
                         location=dict(text=position, links=list(links.values()))))
    return rows


def is_standard_alert(ref):
    return ref["result"] not in ("版本适用", "厂家材料单独核查", PROJECT_DRAWING)


def technical_detail(audit):
    """Read business fields only. Never expose the prompt or transport records."""
    outputs = audit.get("sectionOutputs") or {}
    calculations, excluded = [], []
    for group in display.rows(audit.get("technicalGroups")):
        number = group.get("组")
        prefix = f"第 {number} 组　"
        for batch in (number, group.get("补充批次")):
            reply = outputs.get(f"技术-{batch}") if batch is not None else None
            if not isinstance(reply, dict):
                continue
            for field, target in (("核算结果", calculations), ("已排除疑点", excluded)):
                values = reply.get(field)
                if values is not None:
                    for value in values if isinstance(values, list) else [values]:
                        target.append(prefix + verbatim(value))
    if not calculations:
        calculations = [verbatim(row) for row in display.rows(audit.get("modelResults"))]
    return calculations, excluded


def column_widths(rows, results):
    """Budget space by average rendered character widths, with a floor for headers."""
    columns = [(*[row[k] for k in CORE_VALUES], result)
               for row, result in zip(rows, results, strict=True)]
    if not columns:
        return []
    def weight(values):
        lengths = [sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in v)
                   for v in values]
        return (sum(lengths) / len(lengths) + 1) ** 0.95
    weights = [weight(values) for values in zip(*columns)]
    floors = [8, 8, 8, 10, 9, 6, 9]
    return [round(base + (100 - sum(floors)) * w / sum(weights), 2)
            for base, w in zip(floors, weights)]


def version_review(citations):
    """A single presentation for the workbook, detailed report and company client."""
    groups = {}
    for i, row in enumerate(citations):
        code = row["number"] or row["code"]
        key = re.sub(r"\s+", "", code).upper() or f"#{i}"
        group = groups.setdefault(key, dict(code=code, results=[], references=[]))
        group["references"].append(row)
        if row["result"] not in group["results"]:
            group["results"].append(row["result"])
    def period(start, end):
        return start if start == end else f"{start} 至 {end}"
    standards = [r for r in citations if r["result"] != PROJECT_DRAWING]
    times = [r for r in standards if r["start"] and r["end"]]
    # Project dates can be outside the document period. Never present their union
    # as the test window for every standard.
    common = [r for r in times if r["dateScope"] in ("同页", "同一文书", "同卷试验范围", "同一报告组")]
    span = period(min(r["start"] for r in common), max(r["end"] for r in common)) if common else ""
    for row in citations:
        row["period"] = period(row["start"], row["end"])
    counts = Counter(r["result"] for r in standards)
    results = "，".join(f"{v} 处{k}" for k, v in counts.items())
    count = sum(any(r != PROJECT_DRAWING for r in g["results"]) for g in groups.values())
    summary = f"共涉及 {count} 项规范，{len(standards)} 处引用。{results}。" if count else ""
    if len(standards) < len(citations):
        summary += f"项目图纸引用 {len(citations) - len(standards)} 处，需对照设计文件，不作规范版本核查。"
    exceptions = []
    for g in groups.values():
        for result in g["results"]:
            if result in ("版本适用", PROJECT_DRAWING):
                continue
            refs = [r for r in g["references"] if r["result"] == result]
            if result in ("试验时已被替代", "试验时尚未实施", "跨实施日，项目日期未确定"):
                for day, window in dict.fromkeys((r["replaced"] if result == "试验时已被替代"
                                                 else r["effective"] if result == "试验时尚未实施" else "",
                                                 r["period"]) for r in refs):
                    positions = unique(r["location"]["text"] for r in refs if r["period"] == window and
                                       (not day or day == (r["replaced"] if result == "试验时已被替代" else r["effective"])))
                    change = (f"已于 {day} 被替代" if result == "试验时已被替代" else
                              f"自 {day} 起实施" if result == "试验时尚未实施" else result)
                    exceptions.append(f"{'、'.join(positions)}引用的 {g['code']} {change}，核查采用的试验日期为 {window}。")
            else:
                exceptions.append(f"{g['code']}（{result}）")
    groups = dict(sorted(groups.items(), key=lambda pair: not any(
        r in ("试验时已被替代", "试验时尚未实施") for r in pair[1]["results"])))
    alerts = [r for r in citations if is_standard_alert(r)]
    return dict(period=span, summary=summary, exceptions=exceptions, groups=list(groups.values()),
                alerts=alerts, alertCount=len(alerts))


def three_sections(report):
    """One public reading order for the workbench and the plain-text company contract."""
    notice = report["reading"]["notice"]
    distribution = "、".join(f'{g["label"]} {g["count"]}' for g in report["counts"])
    versions = report["reading"].get("versionReview", {})
    analysis = "\n".join(filter(None, (report["overview"], distribution, versions.get("summary"), notice)))
    lines = []
    for original in report["issues"]:
        issue = original["display"]
        content = issue["listSummary"] or issue["detail"]
        parts = [f'{issue["number"]}. 【{issue["gradeLabel"]}】{content}', issue["notice"]]
        if issue["basis"]:
            parts.append("核查依据　" + issue["basis"])
        if issue["location"]["text"]:
            parts.append("原文位置　" + issue["location"]["text"])
        lines.append("\n".join(filter(None, parts)))
    for row in report["reading"].get("standardIssues", []):
        lines.append("\n".join(filter(None, (
            f'{row["number"]}. 【规范核查】{row["detail"]}', row["basis"],
            "原文位置　" + row["location"]["text"] if row["location"]["text"] else ""))))
    opinions = report["opinions"]
    conclusions = [
        "　".join(filter(None, (op["report"] if len(opinions) > 1 else "", op["kind"], op["content"])))
        for op in opinions
    ] or [report["sections"][4]["message"]]
    return [
        dict(id="analysis", title="一、审查概述", text=analysis),
        dict(id="issues", title="二、问题清单", text="\n\n".join(lines) or report["empty"]),
        dict(id="conclusion", title="三、审查结论",
             text="\n".join([*conclusions, *report["actions"]])),
    ]


def scope_notice(status, audit, location):
    """Describe missing checks without turning execution gaps into findings."""
    # The reading text participates in the signed publication. Keep old versions stable.
    if status.get("deliveryRevision") != review_summary.SCOPE_REVISION:
        return ""
    stages = display.rows(status.get("sections"))
    notes = []
    for ref in display.rows(audit.get("methodCandidates")):
        codes = "、".join(ref["标准号"])
        notes.append(f"第{ref['报告组']}组报告未取得明确判定依据，{codes}仅作检测依据参考。"
                     "请核对委托范围和条文适用条件后再采用限值。")
    if len(stages) > 1 and (stages[1].get("gaps") or stages[1].get("state") in ("未完成", "部分完成")):
        notes.append("部分规范引用尚未核实，请查看标准规范审查。")
    if len(stages) > 2 and stages[2].get("state") in ("未完成", "部分完成"):
        groups = display.rows(audit.get("technicalGroups"))
        missing = [g for g in groups if g.get("状态") == "未完成" and isinstance(g.get("组"), int)]
        if missing and stages[2].get("progress"):
            notes.append(SECTIONS[2] + stages[2]["progress"] + "。")
            for group in missing[:3]:
                links = location("", group.get("页"))["links"]
                pages = "、".join(
                    f"文件 {doc} 第 {page} 页"
                    for doc, page in (link["ref"].split(".")[:2] for link in links)
                )
                where = f"（{pages}）" if pages else ""
                notes.append(f"第 {group['组']} 组{where}未取得回执，请人工复核原始记录。")
            if len(missing) > 3:
                notes.append("其余未返回的记录组详见" + SECTIONS[2] + "。")
        else:
            notes.append(SECTIONS[2] + "有未完成项，请核对相应记录。")
    elif status.get("execution") == "部分完成":
        notes.append("部分范围未完成审查，请核对各板块的审查范围。")
    return "".join(notes)


def project(job, view):
    audit = (job.result or {}).get("professionalReview") or {}
    complete = audit.get("回执协议版本") in review_summary.FULL_RECEIPTS
    current = complete or audit.get("回执协议版本") in ("V5.1.10-B", "V5.1.10-C1.1")
    docs = [dict(name=d["name"], pages=d["pages"], selected=d["selected"]) for d in view["documents"]]
    scope = set(view["scope"])
    labels = group_labels(audit, view["reports"], scope) if current else {}
    multi = len(view["reports"]) > 1
    duplicate_names = Counter(d["name"] for d in docs)
    material = Counter()
    page_names = {}
    types = {}
    for item in view.get("documentRoles", []):
        name = NAMES.get(item["role"])
        for ref in item["pages"]:
            if name and ref in scope:
                types.setdefault(ref, name)
    if complete:
        for page in display.rows(audit.get("页角色")):
            role = text(page.get("采用角色"))
            ref = text(page.get("页ID"))
            if ref in scope and role:
                types[ref] = NAMES.get(role, role)
    for i, doc in enumerate(view["documents"], 1):
        names = unique(NAMES.get(r) for r in doc.get("roles", []))
        for page in (row["page"] for row in display.rows(job.result.get("pages"))
                     if row.get("file") == i - 1 and isinstance(row.get("page"), int)):
            ref = f"{i}.{page}"
            kind = types.get(ref) or (names[0] if len(names) == 1 else "")
            if kind and ref in scope:
                material[kind] += 1
            page_names[ref] = (kind, doc["name"], page)
    if complete and len(scope) > sum(material.values()):
        material["其他材料"] += len(scope) - sum(material.values())
    elif not material and scope:
        material["受审材料"] = len(scope)
    kind_files = {}
    for ref, (kind, _, _) in page_names.items():
        if kind:
            kind_files.setdefault(kind, set()).add(ref.split(".")[0])

    def page_label(ref):
        key = ".".join(ref.split(".")[:2])
        kind, filename, page = page_names[key]
        if current and duplicate_names[filename] > 1:
            return f"文件{key.split('.')[0]} · {filename}第 {page} 页"
        return f"{kind if kind and len(kind_files[kind]) == 1 else filename}第 {page} 页"

    frame = audit.get("dispatchFrame") or (audit.get("sectionOutputs") or {}).get("框架-1") or {}
    doc_pages = {(text(x.get("文书ID")), text(x.get("页ID")))
                 for x in display.rows(frame.get("文书身份"))} if isinstance(frame, dict) else set()

    def location(value, refs=()):
        explicit = []
        descriptions = []
        for part in value if isinstance(value, list) else [value]:
            part = text(part)
            if not part:
                continue
            explicit.extend(ref for doc, ref in DOC_PAGE.findall(part) if (doc, ref) in doc_pages)
            tokens = re.split(r"[、，,；;]", part)
            if all(re.fullmatch(ADDRESS, t.strip()) for t in tokens):
                explicit.extend(t.strip() for t in tokens)
                continue
            def mark(match):
                ref = match[1]
                key = ".".join(ref.split(".")[:2])
                if key not in scope or key not in page_names:
                    return "原文页"
                explicit.append(ref)
                return page_label(ref)
            part = re.sub(r"^(" + ADDRESS + r")(?=\s|[-－—])", mark, part)
            descriptions.append(TAGGED.sub(mark, part))
        links = {}
        for ref in [*explicit, *(refs if isinstance(refs, (list, tuple)) else ())]:
            if isinstance(ref, str) and re.fullmatch(ADDRESS, ref):
                page = ".".join(ref.split(".")[:2])
                if page in scope and page in page_names:
                    if page not in links or links[page]["ref"].count(".") < ref.count("."):
                        links[page] = dict(ref=ref, label=page_label(ref))
        description = "、".join(unique(descriptions))
        suffix = "、".join(link["label"] for link in links.values() if link["label"] not in description)
        # Navigation labels are separate from the original model location.
        label = verbatim(value) if complete and value != "" else " · ".join(filter(None, (description, suffix)))
        return dict(text=label, links=list(links.values()))

    prose = verbatim
    counts = Counter(item["kind"] for item in view["issues"])
    issues = []
    for grade in GRADES:
        for item in view["issues"]:
            if item["kind"] != grade:
                continue
            section = item["sectionNo"] or 1
            if complete:
                issues.append(complete_issue(item, section, grade, location))
                continue
            full = prose(item.get("detail") or item.get("title"))
            summary = full
            if current:
                refs = item.get("scope") if section >= 3 else item.get("refs")
                names = unique(labels.get(".".join(p.split(".")[:2])) for p in refs or [] if isinstance(p, str))
                if multi or (section == 3 and len((audit.get("modelRouting") or {}).get("records", [])) > 1):
                    summary = " · ".join([*names, summary])
            issues.append(dict(
                key=item["opinionId"], section=section, grade=grade,
                summary=full,
                **({"listSummary": summary} if current else {}),
                detail=prose(item.get("detail")), basis=prose(item.get("basis")),
                location=location(item.get("location"), item.get("refs", [])),
                action=prose(item.get("action")),
            ))

    # Only explicit references in the receipt may connect findings to data rows.
    def subject_of(row):
        return (text(row.get("检测项目")), text(row.get("子项名称")))

    subjects = Counter(subject_of(e["row"]) for e in view["core"])
    transfers = {}
    for issue in issues:
        if issue["section"] == 4:
            transfers.setdefault((issue["detail"], issue["basis"], issue["location"]["text"]), []).append(issue["key"])
    technical = {issue["key"] for issue in issues if issue["section"] == 3}
    linked_items = []
    core = []
    for entry in view["core"]:
        row = entry["row"]
        links = []
        if complete:
            # An explicit calculation reference identifies the source project,
            # not an additional core error or a change to the original verdict.
            related = [key for key in row.get("关联技术意见", []) if key in technical]
            if related:
                links.extend(related)
                linked_items.append(text(row.get("检测项目")))
            for problem in display.rows(row.get("传递问题")):
                identity = tuple(verbatim(problem.get(k)) for k in ("问题描述", "依据", "原件位置"))
                match = transfers.get(identity, [])
                if identity[0] and len(match) == 1:
                    links.extend(match)
            subject = subject_of(row)
            if any(subject) and subjects[subject] == 1:
                links.extend(i["key"] for i in issues if i["section"] == 4 and
                             (i["project"], i["subproject"]) == subject)
        core.append(dict(
            item=" · ".join(unique((text(row.get("检测项目")), text(row.get("子项名称"))))),
            reportedRequirement=text(row.get("报告技术指标")),
            requirement=text(row.get("正确技术要求")),
            reported=text(row.get("报告实测值")),
            recorded=verbatim(row.get("记录原值")), recalculated=verbatim(row.get("复算结果")),
            **({"original": {k: v for k, v in row.items() if k not in ("来源页", "报告组", "关联技术意见")}} if complete else {}),
            indicator=" · ".join(unique(prose(row.get(k)) for k in ("指标填报", "指标比较"))),
            compliance=" · ".join(filter(None, [
                prose(row.get("实测符合性")),
                *[k + " " + prose(row[k]) for k in ("报告值比较式", "记录及复算比较式") if row.get(k)],
            ])),
            decision=" · ".join(filter(None, [
                "报告原判定 " + prose(row["报告原判定"]) if row.get("报告原判定") else "",
                prose(row.get("单项判定")),
            ])),
            transfer=prose(row.get("错录核对")),
            location=location(row.get("原件位置")), issues=unique(links),
        ))

    standards = []
    # B accepts only evidence validated in the original group. Never re-approve
    # a retrieval candidate during presentation or consult a changing catalogue.
    if complete:
        standards = citation_rows(audit, unique(view.get("cited", [])), location)
    else:
        applicable = display.rows(audit.get("applicableStandards")) if current else applicable_evidence(audit)
        cited = unique(view.get("cited", []))
        for code in unique([*(r["规范编号"] for r in applicable), *cited]):
            evidence = [dict(purpose=row["用途"], scope=prose(row["适用范围"]), source=row["出处"],
                             quote=row["原文引文"], location=location("", row.get("来源页", [])))
                        for row in applicable if row["规范编号"] == code]
            standards.append(dict(code=code, cited=code in cited, evidence=evidence))
    notes = [] if any(issue["section"] == 3 for issue in issues) else [
        f"{name}　{value}" for name in DIMENSIONS
        for value in unique(prose(group["group"].get(name)) for group in view["groups"])
    ]
    def report_label(row):
        if current and multi:
            refs = location(row.get("位置") or row.get("原件位置"))["links"]
            owners = unique(labels.get(".".join(link["ref"].split(".")[:2])) for link in refs)
            if len(owners) == 1:
                return owners[0]
            return " · ".join(filter(None, (text(row.get("报告编号")), text(row.get("样品名称")))))
        return text(row.get("报告编号"))

    opinions = [dict(report=report_label(r), kind=text(r.get("类型")), content=prose(r.get("内容")))
                for r in view["opinions"] if text(r.get("内容"))]
    originals = [dict(report=report_label(r), content=prose(r.get("报告总结论原文")),
                      conditions=prose(r.get("结论附注及限定条件")), location=location(r.get("原件位置")))
                 for r in view["originals"] if complete or text(r.get("报告总结论原文"))]
    notice = view["resultNotice"]
    status = view.get("overviewStatus") or view.get("reviewStatus") or {}
    limited = job.state == "部分完成" or notice["kind"] == "partial" or status.get("execution") == "部分完成"
    pending = bool(status.get("pending") or (not status and view.get("gaps") and not view["generalOnly"]))
    bounds = ("本次仅开展通用审查。" if view["generalOnly"] else "仅部分范围完成审查。" if limited else "")
    if scope and len(scope) < sum(doc["pages"] for doc in docs):
        bounds += "意见限于所选材料页。"
    if pending:
        bounds += "仍有内容待核实。"
    if job.plan.get("inactiveRevision"):
        bounds = "本次更正未生效，仅供查阅。" + bounds
    elif job.plan.get("supersededBy"):
        bounds = "本次结果已有后续版本，仅供查阅。" + bounds
    stages = view.get("coverage", [])
    extra = {}
    if current:
        from . import v5_sources
        checks = []
        checked = v5_sources.saved_versions(audit, scope) if complete else audit.get("standardRows")
        for row in display.rows(checked):
            code = text(row.get("规范编号"))
            target = text(row.get("检索适用规范号"))
            checks.append(" · ".join(filter(None, (
                location("", row.get("来源页")).get("text"),
                "原引 " + (text(row.get("引用原文")) or code) if code else "",
                text(row.get("栏位")), text(row.get("题名")), text(row.get("现行状态")), text(row.get("核查结果")),
                "检索候选 " + target if target and target != code else "",
                text(row.get("候选来源")), text(row.get("适用范围")), text(row.get("用途")),
                "实施 " + text(row["实施日期"]) if row.get("实施日期") else "",
                "替代 " + text(row["替代日期"]) if row.get("替代日期") else "",
                "检索版实施 " + text(row["检索实施日期"]) if row.get("检索实施日期") and target != code else "",
                text(row.get("候选说明")), text(row.get("确认状态")), prose(row.get("日期依据")),
            ))))
        extra = dict(paginated=True, versionChecks=checks if complete else unique(checks))
        if complete:
            extra["fullText"] = True
            extra["reading"] = dict(
                citations=[dict(
                    number=text(row.get("规范编号")),
                    start=text(row.get("试验开始")), end=text(row.get("试验结束")),
                    dateScope=text(row.get("日期范围来源")),
                    dateSources=location("", row.get("日期来源页") or []),
                    code=text(row.get("引用原文")) or text(row.get("规范编号")),
                    field=text(row.get("栏位")) or text(row.get("用途")),
                    effective=text(row.get("实施日期")), replaced=text(row.get("替代日期")),
                    result=("版本适用" if row.get("核查结果") == "符合" else
                            text(row.get("核查结果")) or text(row.get("编号版本核查")) or "无核查结果"),
                    versionResult=text(row.get("编号版本核查")),
                    location=location("", row.get("来源页") or []),
                ) for row in display.rows(checked)] if not view["generalOnly"] else [],
                standards=unique(s["code"] for s in standards if s["evidence"]),
                process=[dict(dimension=k, content=verbatim(g["group"][k]))
                         for g in view["groups"] for k in DIMENSIONS if g["group"].get(k)],
                limited=bool(limited or pending or (scope and len(scope) < sum(d["pages"] for d in docs))),
                historical=bool(job.plan.get("inactiveRevision") or job.plan.get("supersededBy")),
            )
            absent = audit.get("unassignedIssues") or []
            if absent:
                bounds += f"{len(absent)} 条意见未定位到报告，详见结论审查。"
            if view.get("dispatchRows"):
                bounds += "各组资料转交情况见板块明细。"
            if any(i["notice"] for i in issues):
                bounds += "有问题条目缺少正文，已保留原有字段。"
        missing = unique(text(x.get("页")) for x in display.rows(audit.get("未取到页")))
        if missing:
            bounds += "缺少原图：" + (location("", missing)["text"] or "、".join(missing)) + "。"
        failed = [SECTIONS[i] for i, stage in enumerate(stages[:5])
                  if stage.get("state") in ("未完成", "部分完成") or stage.get("gaps")]
        if failed:
            bounds += "、".join(failed) + "存在缺口，详见相应板块。"
        if counts["未分类"]:
            bounds += f"{counts['未分类']} 条问题未取得有效分级，已保留。"
        if any(s.get("缺口") for s in display.rows(audit.get("sources"))):
            bounds += "部分规范原文未取得，检索缺口不计为原件问题。"
        notes = []
        for group in view["groups"]:
            row = group["group"]
            prefix = location("", row.get("页"))["text"]
            for key in DIMENSIONS:
                if text(row.get(key)):
                    notes.append(" · ".join(filter(None, [prefix, key, prose(row[key])])))
            for calc in group["calculations"]:
                raw_value = calc.get("记录表原值")
                original = (verbatim(raw_value) if complete and raw_value is not None
                            else text(raw_value or calc.get("原值状态")))
                result_value = (verbatim if complete else text)(calc.get("复算结果"))
                source = text(calc.get("来源文书ID"))
                reference = location("", calc.get("来源页"))["text"] if source else ""
                notes.append(" · ".join(filter(None, [
                    reference or prefix, "来源文书 " + source if source else "",
                    text(calc.get("试验项目")), text(calc.get("子项名称")),
                    *(text(calc.get(k)) for k in ("对象及测次", "试件", "龄期", "测次", "条件")),
                    verbatim(calc.get("结果条件")) if complete else "",
                    "原值 " + original,
                    "复算 " + result_value if result_value else "",
                    prose(calc.get("核算说明")), prose(calc.get("原件位置")),
                ])))
    sections = []
    for i, name in enumerate(SECTIONS):
        state = text(stages[i].get("state")) if i < len(stages) else ""
        message = ("本次仅开展通用审查。" if view["generalOnly"] and i else
                   "已审范围内未列出正式问题。" if state == "已完成" and i < 3 else
                   "未取得本板块审查结果。")
        sections.append(dict(title=name, state=state, message=message))
        if current:
            gaps = list(stages[i].get("gaps") or []) if i < len(stages) else []
            gaps.extend(f"第 {s.get('组')} 组 · {gap}" for s in display.rows(audit.get("sources"))
                        if s.get("板块") == i + 1 for gap in s.get("缺口") or [])
            if complete:
                if i == 3:
                    for entry in view["core"]:
                        row = entry["row"]
                        for fact in display.rows(row.get("明确不符合事实")):
                            fact_text = " · ".join(filter(None, ("模型所列不符合事实", text(row.get("检测项目")),
                                                                  text(row.get("子项名称")), verbatim(fact))))
                            sections[-1].setdefault("facts", []).append(fact_text)
                if i == 4 and absent:
                    gaps.append("未定位至报告的意见编号　" + verbatim(absent))
                for entry in display.rows(audit.get("errors")):
                    if {"通用": 0, "框架": 1, "规范号": 1, "技术": 2, "核心": 3, "结论": 4}.get(
                            entry.get("stage"), 0) == i:
                        gaps.append(f"{entry.get('stage', '')} 第 {entry.get('batch', '')} 组 · {entry.get('message', '')}")
                sections[-1]["transfers"] = [
                    f"{r['label']} · {r['detail']}" for r in view.get("dispatchRows", [])
                    if r["section"] == i + 1
                ]
            sections[-1]["gaps"] = unique(prose(gap) for gap in gaps)
    profiles = [{k: text(r[k]) for k in PROFILE if text(r.get(k))
                 and not re.fullmatch(r"[/／—-]+|未取得|未提供", text(r[k]))} for r in view["reports"]]
    if current and multi:
        for profile, group in zip(profiles, display.rows((audit.get("modelRouting") or {}).get("reports"))):
            profile["报告位置"] = location("", group.get("pages"))["text"]
    if complete:
        reading = extra["reading"]
        numbers = {issue["key"]: n for n, issue in enumerate(issues, 1)}
        for issue in issues:
            issue["number"] = numbers[issue["key"]]
            issue["gradeLabel"] = GRADE_LABELS[issue["grade"]]
            loc = issue["location"]
            shown = {key: issue[key]
                     for key in ("title", "detail", "basis", "project", "subproject", "listSummary")}
            shown.update(number=issue["number"], gradeLabel=issue["gradeLabel"], notice=issue["notice"],
                         location=dict(links=loc["links"], text="、".join(link["label"] for link in loc["links"])
                                       or loc["text"]))
            issue["display"] = shown
        # Grade buckets are contiguous in the delivered order. Keep the same
        # numbers in the PDF, the interactive list and the company annotations.
        # Only link record pages explicitly identified in the corresponding data row.
        for row, entry in zip(core, view["core"], strict=True):
            refs = [ref for doc, ref in DOC_PAGE.findall(text(entry["row"].get("记录原值")))
                    if (doc, ref) in doc_pages]
            row["recordLinks"] = location("", refs)["links"]
        reading["ranges"] = {}
        start = 1
        for grade in GRADES:
            if counts[grade]:
                end = start + counts[grade] - 1
                reading["ranges"][grade] = str(start) if start == end else f"{start}–{end}"
                start = end + 1
        reading["calculations"], reading["excluded"] = technical_detail(audit)
        reading["results"] = [verbatim(row["original"].get("单项判定")) or row["decision"]
                              or verbatim(row["original"].get("实测符合性")) or row["transfer"] or row["indicator"]
                              for row in core]
        labels = [result + (" 详见问题 " + "、".join(str(numbers[k]) for k in row["issues"])
                            if row["issues"] else "") for row, result in zip(core, reading["results"])]
        reading["widths"] = column_widths(core, labels)
        reading["standardIssues"] = []
        if reading["citations"]:
            versions = reading["versionReview"] = version_review(reading["citations"])
            reading["standardIssues"] = standard_issues(versions)
            sections[1]["message"] = (("试验日期 " + versions["period"] + "。" if versions["period"] else "")
                                      + versions["summary"] + "\n".join(versions["exceptions"]))
        elif not view["generalOnly"] and not any(i["section"] == 2 for i in issues):
            sections[1]["message"] = "未取得逐项规范核查记录。"
        scope_note = "" if reading["historical"] or view["generalOnly"] else scope_notice(status, audit, location)
        if (linked_items and not reading["historical"] and not view["generalOnly"]
                and status.get("deliveryRevision") == review_summary.SCOPE_REVISION):
            items = unique(linked_items)
            names = "、".join(items[:3]) + ("等" if len(items) > 3 else "")
            scope_note += f"{names}有相关技术意见，请结合核心数据表的关联问题复核总结论。"
        reading["notice"] = ("历史版本，仅供查阅。" if reading["historical"] else
                             "本次仅开展通用审查。" if view["generalOnly"] else scope_note)
        bounds += scope_note
    ended = getattr(job, "ended", None)
    report = dict(
        name=job.name, state=job.state, generalOnly=view["generalOnly"],
        completed=datetime.fromtimestamp(ended, timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M") if ended else "",
        profiles=[r for r in profiles if r], documents=docs,
        materials=[dict(name=name, pages=pages) for name, pages in material.items()], pageCount=len(scope),
        overview=(f"发现 {len(issues)} 条正式问题 · " + "、".join(f"{grade} {counts[grade]}" for grade in GRADES if counts[grade])
                  if issues else notice["emptyText"]),
        bounds=bounds, empty=notice["emptyText"], counts=[dict(grade=grade, count=counts[grade]) for grade in GRADES if counts[grade]],
        standards=standards, standardSummary=(text(view["standardSummary"].get("text")) if current else standard_overview(view["standardSummary"])), issues=issues, sections=sections,
        **extra,
        technicalNotes=notes, core=core, opinions=opinions, originals=originals,
        actions=unique(issue["action"] for issue in issues),
        coreColumns=list(CORE_FIELDS), problemColumns=["等级与编号", "问题内容", "原件位置"] if complete else list(PROBLEM_FIELDS),
    )
    if complete:
        if reading.get("versionReview"):
            report["standardSummary"] = reading["versionReview"]["summary"]
        for bucket in report["counts"]:
            bucket["label"] = GRADE_LABELS[bucket["grade"]]
        breakdown = "、".join(f"{name} {count} 页" for name, count in material.items())
        received = f"收到 {len(docs)} 份文件，共 {len(scope)} 页"
        report["overview"] = received + ("（" + breakdown + "）" if breakdown else "") + f"，共 {len(issues)} 条正式意见"
        if reading["standardIssues"]:
            report["overview"] += f'，另有 {len(reading["standardIssues"])} 项规范异常'
        reading["three_section_analysis"] = three_sections(report)
    return report
