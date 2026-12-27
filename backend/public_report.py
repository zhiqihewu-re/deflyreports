"""The user-facing review, shared by the task page and both export formats."""

import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from . import display, review_summary

GRADES = ("虚假", "不实", "不规范", "其他", "未分类")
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
TAGGED = re.compile(r"(?:页ID\s*|页\s*)(" + ADDRESS + r")(?![\d.])")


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


def first_sentence(content):
    # A full stop within a quote, a decimal point or a list marker is not a boundary.
    head, stop, tail = content.partition("。")
    if not stop or not tail.strip() or not head.strip() or "\n" in head:
        return content
    if any(head.count(a) != head.count(b) for a, b in ("“”", "「」", "（）", "()", "《》", "‘’")):
        return content
    if head.count('"') % 2 or re.match(r"^\s*(?:[0-9一二三四五]+|[。！？])\s*$", head):
        return content
    return head + stop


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
        title=title, project=project, subproject=subproject, summary=detail,
        listSummary=summary, detail=detail, notice=notice,
        basis=verbatim(raw.get("依据", item.get("basis"))),
        location=location(raw.get("原件位置", item.get("location"))),
        action=verbatim(item.get("action")),
    )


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
    for i, doc in enumerate(view["documents"], 1):
        names = unique(NAMES.get(r) for r in doc.get("roles", []))
        for page in (row["page"] for row in display.rows(job.result.get("pages"))
                     if row.get("file") == i - 1 and isinstance(row.get("page"), int)):
            ref = f"{i}.{page}"
            kind = types.get(ref) or (names[0] if len(names) == 1 else "")
            if kind and ref in scope:
                material[kind] += 1
            page_names[ref] = (kind, doc["name"], page)
    if not material and scope:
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

    def location(value, refs=()):
        explicit = []
        descriptions = []
        for part in value if isinstance(value, list) else [value]:
            part = text(part)
            if not part:
                continue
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

    def prose(value):
        if complete:
            return verbatim(value)
        return TAGGED.sub(lambda m: page_label(m[1]) if ".".join(m[1].split(".")[:2]) in scope
                          and ".".join(m[1].split(".")[:2]) in page_names else "原文页", text(value))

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
            summary = first_sentence(full) if current and section == 5 else full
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

    core = []
    for entry in view["core"]:
        row = entry["row"]
        core.append(dict(
            item=" · ".join(unique((text(row.get("检测项目")), text(row.get("子项名称"))))),
            reportedRequirement=text(row.get("报告技术指标")),
            requirement=text(row.get("正确技术要求")),
            reported=text(row.get("报告实测值")),
            recorded=text(row.get("记录原值")), recalculated=text(row.get("复算结果")),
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
            location=location(row.get("原件位置")), issues=[],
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
        checks = []
        for row in display.rows(audit.get("standardRows")):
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
    ended = getattr(job, "ended", None)
    return dict(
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
