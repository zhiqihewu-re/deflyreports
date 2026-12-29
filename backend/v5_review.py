"""Single-pass review. Only whitelisted projections cross stage boundaries."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import re
import time
from collections import defaultdict

from . import core_candidates, model_dispatch, document_groups
from .review_summary import technical_progress
from .v5_contract import TECH_DIMENSIONS, receipt_shape
from . import v5_sources as sources
from .v4_contract import SECTIONS
from .v5_contract import APPLICABILITY_FIELD, EXAMPLES, REPORT_HEADER, REVISION, delivery_field
from .v5_receipts import record_result


CATALOG_SECONDS = 12
MATERIAL_SECONDS = 15


_lookups = ThreadPoolExecutor(max_workers=6, thread_name_prefix="review-sources")


async def lookup(seconds, function, *args):
    partial = [None]

    def load():
        token = sources.checkpoint.set(lambda snapshot: partial.__setitem__(0, snapshot))
        try:
            return function(*args)
        finally:
            sources.checkpoint.reset(token)

    future = asyncio.get_running_loop().run_in_executor(_lookups, load)
    try:
        return await asyncio.wait_for(future, seconds)
    except TimeoutError:
        snapshot = partial[0]
        if snapshot is None:
            raise
        rows, other, warnings = snapshot
        return rows, other, [*warnings, "检索超时，保留截止前取得的资料"]


def propagate(exc):
    if type(exc).__name__ in ("Stopped", "SourceChanged"):
        raise exc


LEGACY_FIELDS = {
    "审查归属": ("报告组", "记录组"),
    "结果条件": ("试件", "龄期", "测次", "条件"),
    "规范引用ID": ("引用规范",),
    "判定依据引用ID": ("判定依据",),
}


def project(value, shape, errors, path=""):
    issue_list = path.endswith(("/问题", "/传递问题", "/指标判定及漏项问题"))
    if issue_list and isinstance(shape, list) and isinstance(value, (str, dict)):
        errors.append(path + " 未取得列表，按单条保留")
        value = [value]
    if isinstance(shape, list):
        if isinstance(value, list):
            items = []
            for x in value:
                if isinstance(x, type(shape[0])):
                    items.append(project(x, shape[0], errors, path))
                else:
                    errors.append(path + " 条目格式异常")
                    if issue_list:
                        import json
                        items.append({"问题描述": x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)})
                    elif path.endswith(("/适用项目", "/相关项目ID")):
                        # Invalid subset must never expand to the whole group.
                        items.append("")
            return items
        errors.append(path + " 未取得列表")
        if path.endswith("/相关项目ID"):
            return [""]
        return []
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            errors.append(path + " 未取得对象")
            value = {}
        if not shape:
            if any(not isinstance(v, str) for v in value.values()):
                errors.append(path + " 扩展条件格式异常")
            return {k: v for k, v in value.items() if isinstance(v, str)}
        if path == "/核算结果" and "对象及测次" not in value:
            shape = {k: v for k, v in shape.items() if k != "对象及测次"}
        if path == "/记录试验参数" and "独立核算需求" not in value:
            shape = {k: v for k, v in shape.items() if k != "独立核算需求"}
        if path == "/逐项审查":
            # Archived transfers used a single top-level issue list.
            extra = {"报告原判定", "指标比较", "传递问题", "报告值比较式", "记录及复算比较式"}
            shape = {k: v for k, v in shape.items() if k not in extra or k in value}
        if path == "/核算结果" and "来源文书ID" not in value:
            shape = {k: v for k, v in shape.items() if k != "来源文书ID"}
        # Retain existing addresses on older receipts without inventing new ones.
        for key, old in LEGACY_FIELDS.items():
            if key in shape and key not in value and (key == "结果条件" or not old or any(k in value for k in old)):
                shape = dict(shape)
                del shape[key]
                for k in old:
                    if k in value:
                        shape[k] = [""] if k in ("引用规范", "判定依据", "相关项目ID") else ""
        if path == "/记录试验参数/报告关系":
            # Historical replies may carry item-level declarations. Retain the
            # source fields for replay, without requesting them on new calls.
            shape = dict(shape)
            for key in ("适用项目", "相关项目ID", "关联范围"):
                if key in value:
                    shape[key] = "" if key == "关联范围" else [""]
        if path == "/规范信息/规范号" and "引用ID" not in value and not isinstance(value.get("用途"), list):
            shape = {k: ("" if k == "用途" else field) for k, field in shape.items()
                     if k in value and k != "引用ID"}
            shape.setdefault("来源页", [""])
            shape.setdefault("规范编号", "")
        if path == "/规范信息/试验日期" and "适用层级" not in value:
            shape = {k: "" for k in ("日期原文", "起止日期原文", "来源页", "适用范围") if k in value}
        if set(value) - set(shape):
            errors.append(path + " 存在额外字段")
        result = {}
        parts = tuple(path.strip("/").split("/")) if path else ()
        for key, field in shape.items():
            raw = value.get(key, "" if key == "项目ID" and issue_list else None)
            if parts == ("报告核心数据",) and key in REPORT_HEADER:
                result[key] = raw if isinstance(raw, str) else ""
            else:
                result[key] = project(
                    raw, field, [] if delivery_field(parts, key) else errors, path + "/" + key
                )
        return result
    if not isinstance(value, str):
        errors.append(path + " 未取得文本")
        if path.endswith(("/记录组", "/报告组", "/项目ID", "/页ID", "/引用ID", "/组号")):
            return ""
        return str(value) if type(value) in (float, int) else ""
    return value


def references(position, labels):
    return list(
        dict.fromkeys(
            k
            for k in re.findall(r"(?:页\s*(?:ID)?\s*[:：]?\s*|(?:^|[、，,；;])\s*)(\d+\.\d+)(?=$|[、，,；;\s页：:（(])", str(position))
            if k in labels
        )
    )


async def review(result, client, save, write):
    rt = client.c.runtime
    only = rt["generalOnly"]
    estimate = client.plan["estimate"]
    authorized = set(estimate["imageScopes"]["通用"])
    labels = {
        f"{p['file'] + 1}.{p['page']}": p.get("declaredRole") or "待确认"
        for p in result["pages"]
        if f"{p['file'] + 1}.{p['page']}" in authorized
    }
    sections = [
        dict(section=name, state="未执行", count=0, gaps=[]) for name in SECTIONS
    ]
    cards = result["findings"] = []
    audit = result["professionalReview"] = dict(
        engine="V5.1",
        version=1,
        publicationVersion=5,
        合同版本="V5.1",
        回执协议版本=REVISION,
        sections=sections,
        errors=[],
        completed=[],
        requestStates=client.requests,
        standardRows=[],
        applicableStandards=[],
        coreRows=[],
        modelResults=[],
        technicalGroups=[],
        sources=[],
        reportSummaries=[],
        conclusions=[],
        conclusion={},
        classificationStatus="未执行",
        classificationFallback=False,
        settlementStatus="进行中",
        generalOnly=only,
        sectionOutputs={},
        modelCitations=[],
        modelRouting=model_dispatch.ledger(),
        summary="审查中",
        未取到页=[],
    )
    if getattr(client, "page_images", None) is not None:
        audit["pageImageCache"] = client.page_images.stats

    def fault(n, role, message, batch=1):
        audit["errors"].append(dict(stage=role, batch=batch, message=message))
        if n and role != "规范原文":
            sections[n - 1]["gaps"].append(message)
        try:
            write(role, message, batch=batch)
        except Exception as exc:
            propagate(exc)
            audit.setdefault("deliveryWarnings", []).append(
                dict(状态="诊断事件未写入", 阶段=role, 组=batch, 原因=type(exc).__name__)
            )

    for description in estimate.get("unreadable", []):
        key, _, status = description.partition(" ")
        page = next(
            (p for p in result["pages"] if f"{p['file'] + 1}.{p['page']}" == key), {}
        )
        audit["未取到页"].append(
            dict(页=key, 来源=page.get("role", "待确认"), 状态=status, 原文="")
        )
        fault(1, "通用", description)

    def publish(n, items, group=(), category="", batch=None):
        section = sections[n - 1]
        for ordinal, item in enumerate(items, 1):
            title = item.get("问题项") or item.get("问题描述") or ""
            detail = item.get("问题说明") or item.get("问题描述") or ""
            if not title.strip() and not detail.strip():
                fault(n, section["section"], f"{category}问题第{ordinal}项缺少正文，保留原字段", batch or 1)
                if not any(item.values()):
                    continue
            pos = item.get("原件位置", "")
            location = "、".join(pos) if isinstance(pos, list) else pos
            refs = references(location, labels)
            section["count"] += 1
            cards.append(
                dict(
                    opinionId=f"V51-{n}-{section['count']:03d}",
                    section=section["section"],
                    stage=section["section"],
                    title=title,
                    detail=detail,
                    actual=detail,
                    location=location,
                    sourceBatch=batch or 1, sourceOrdinal=ordinal,
                    refs=refs,
                    basis=item.get("依据", ""),
                    category=item.get("审查维度", category),
                    kind="未分类",
                    classification="classification_unavailable",
                    original=item,
                    scope=list(group),
                )
            )

    async def isolated(n, role, batch, task):
        try:
            return await task
        except Exception as exc:
            propagate(exc)
            fault(n, role, "组处理异常 " + type(exc).__name__, batch)
            if n == 3:
                for group in audit["technicalGroups"]:
                    if group["组"] == batch:
                        group.update(状态="部分成果或未完成", 结束=time.time())
            return None

    async def ask(n, role, data, pages=(), batch=1):
        if n:
            sections[n - 1]["state"] = "执行中"
        errors = []
        answer = {}
        try:
            answer, partial = await client.call(
                role, data, {k: "" for k in pages}, batch
            )
            if partial:
                errors.append("截断或回执结构异常")
            audit["completed"].append(dict(role=role, batch=batch))
        except Exception as exc:
            propagate(exc)
            errors.append(
                str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            )
        for state in client.requests:
            if (state["role"], state["batch"]) == (role, batch):
                if (
                    state.get("settlement") == "用量未知"
                    and state.get("state") != "超时"
                ):
                    errors.append("未取得用量，保留预留")
                if state.get("receiptStorageFailed"):
                    errors.append("未取得用量结算凭据，原答已保留")
                for k in state.get("missingImages", []):
                    audit["未取到页"].append(
                        dict(页=k, 来源=labels[k], 状态="转图失败", 阶段=role)
                    )
                    errors.append(k + " 转图失败")
                if state.get("unexpectedRoot"):
                    errors.append("回执根结构异常，见原答记录")
                if state.get("nonTextContent") or state.get("extraChoices"):
                    errors.append("存在附加或非文本回执，见原答记录")
                if state.get("receiptDuplicateConflicts"):
                    errors.append("回执字段冲突")
        if not isinstance(answer, dict):
            audit.setdefault("unexpectedReplies", {})[f"{role}-{batch}"] = answer
            errors.append("回执根结构异常")
            answer = {}
        audit["sectionOutputs"][f"{role}-{batch}"] = answer
        if role == "结论":
            clean = {}
            issue = answer.get("存在问题")
            opinion = answer.get("审查意见")
            kind = answer.get("问题类别")
            if type(issue) is bool and isinstance(opinion, str) and opinion.strip():
                clean = dict(存在问题=issue, 审查意见=opinion, 问题类别=kind)
            if (not clean or set(answer) != set(EXAMPLES[role])
                    or (kind not in ("不规范", "其他") if issue else kind != "")):
                errors.append("结论回执格式异常，保留原答")
        else:
            if role == "技术" and data.get("补充任务"):
                from .v5_contract import supplement_spec
                _, shape = supplement_spec(data["补充任务"])
            else:
                shape = receipt_shape(role, answer)
            clean = project(answer, shape, errors)
        for msg in dict.fromkeys(errors):
            fault(n, role, msg, batch)
        return clean

    def finish(n, usable=True):
        row = sections[n - 1]
        row["state"] = ("部分完成" if row["gaps"] else "已完成") if usable else "未完成"
        save(result)

    async def general():
        answer = await ask(1, "通用", {}, labels)
        publish(1, answer["问题"])
        if sections[0]["gaps"]:
            fault(1, "通用", "①覆盖不完整，未列出问题的范围不能视为审查通过")
        finish(1, bool(audit["sectionOutputs"]["通用-1"]))

    async def retrieve(n, batch, items, lane):
        try:
            texts, _, gaps = await lookup(MATERIAL_SECONDS, sources.retrieve, items, lane)
        except Exception as exc:
            propagate(exc)
            texts, gaps = [], ["检索异常 " + type(exc).__name__]
        audit["sources"].append(
            dict(板块=n, 组=batch, 资料=texts, 缺口=gaps)
        )
        for msg in gaps:
            fault(n, "规范原文", msg, batch)
        return texts

    async def standards():
        try:
            info = dict(frame["规范信息"], 文书身份=frame.get("文书身份", []), 记录试验参数=frame["记录试验参数"],
                        报告核心数据=frame["报告核心数据"])
            rows, issues, gaps = await lookup(CATALOG_SECONDS, sources.resolve, info, batches)
        except Exception as exc:
            propagate(exc)
            fault(2, "规范号", "本地核查异常 " + type(exc).__name__)
            finish(2, False)
            return
        audit["standardRows"] = rows
        for msg in gaps:
            fault(2, "规范号", msg)
        finish(
            2,
            bool(
                frame["规范信息"]["规范号"]
                or audit["sectionOutputs"]["框架-1"].get("规范信息")
            ),
        )

    def save_applicable(reply, material, pages, purpose, group):
        audit["modelCitations"].extend(
            dict(row, 用途=purpose, 组=group, 来源页=pages)
            for row in reply[APPLICABILITY_FIELD]
        )
        try:
            confirmed = sources.confirmed_applicability(
                reply[APPLICABILITY_FIELD], material, audit["standardRows"], pages
            )
        except Exception as exc:
            propagate(exc)
            audit.setdefault("deliveryWarnings", []).append(
                dict(用途=purpose, 组=group, 状态="规范适用取证未取得", 原因=type(exc).__name__)
            )
            return
        audit["applicableStandards"].extend(
            dict(row, 用途=purpose, 组=group, 来源页=pages) for row in confirmed
        )

    async def technical(i, pages, params, query, criteria_jobs):
        group = dict(组=i, 页=pages, 状态="检索中", 开始=time.time())
        audit["technicalGroups"].append(group)
        rec = audit["modelRouting"]["records"][i - 1]
        texts = await retrieve(3, i, query, "A")
        # Reuse only source excerpts. No report readings, limits transcribed
        # from the report, verdicts or query metadata enter the calculation.
        related = [(doc, job) for doc, job in criteria_jobs
                   if any(batch == i for batch, _, _ in doc["routes"])]
        await asyncio.gather(*(job for _, job in related))
        products = [dict(标准号=item.get("标准号", ""), 原文片段=item.get("原文片段", []))
                    for doc, _ in related for item in doc.get("material", [])]
        group.update(就绪=time.time(), 状态="审查中")
        payload = document_groups.packet(rec, dict(记录试验参数=params, 方法规范=texts, 产品规范=products))
        images_sent = document_groups.images(rec)
        reply = await ask(3, "技术", payload, images_sent, i)
        # One optional follow-up per group. Only request missing output,
        # never regenerate a populated table or discard the first receipt.
        first = audit["sectionOutputs"].get(f"技术-{i}", {})
        missing_rows = bool(first.get("原始填写") and first.get("核算结果") == [])
        unfinished = {
            f"Q{n}": issue for n, issue in enumerate(reply.get("问题", []), 1)
            if not issue.get("问题描述", "").rstrip().endswith(("。", "！", "？", "!", "?", "."))
        }
        if missing_rows or unfinished:
            extra = len(records) + i
            group["补充批次"] = extra
            task = dict(补核算表=missing_rows, 待补问题={k: dict(v) for k, v in unfinished.items()})
            retry = await isolated(3, "技术", extra, ask(
                3, "技术", dict(payload, 补充任务=task), images_sent, extra
            ))
            if retry and missing_rows:
                reply = dict(reply, 核算结果=retry.get("核算结果", []))
            for key, issue in unfinished.items():
                text = (retry or {}).get("补充说明", {}).get(key, "")
                if text.strip():
                    issue["原答问题描述"] = issue.get("问题描述", "")
                    issue["问题描述"] = text
                    group.setdefault("原答补充", []).append(key)
                else:
                    fault(3, "技术", f"{key} 补充未取得，保留原答", i)
        for key in TECH_DIMENSIONS:
            group[key] = reply[key]["简要说明"]
            publish(3, reply[key].get("问题", []), pages, key, i)
        publish(3, reply.get("问题", []), pages, batch=i)
        origins = defaultdict(list)
        for item in params:
            if item.get("文书ID"):
                origins[item["文书ID"]].extend(p for p in item["所属页"] if p in pages)
        for row in reply["核算结果"]:
            try:
                scope = list(dict.fromkeys(origins.get(row.get("来源文书ID"), []))) or pages
                audit["modelResults"].append(dict(record_result(row), 组=i, 来源页=scope))
            except Exception as exc:
                propagate(exc)
                fault(3, "技术", "核算结果组装异常 " + type(exc).__name__, i)
        if not reply["核算结果"]:
            fault(3, "技术", "未取得核算结果", i)
        group.update(
            结束=time.time(),
            状态="已返回" if audit["sectionOutputs"][f"技术-{i}"] else "未完成",
        )
        sections[2]["progress"] = technical_progress(audit["technicalGroups"], len(records))
        save_applicable(reply, [*texts, *products], pages, "试验方法", i)
        save(result)

    async def core(i, d):
        texts = d.get("material", [])
        allowed = set(labels).intersection(estimate["imageScopes"].get("核心", labels))
        sources, record_pages = document_groups.comparison_sources(audit, d, allowed)
        # Reference images must not change ownership or the report's primary pages.
        refs = list(dict.fromkeys([*d.get("referencePages", []), *record_pages]))
        audit["modelRouting"]["reports"][i - 1]["referencePages"] = refs
        images = list(dict.fromkeys([*d["pages"], *refs]))
        try:
            data, links = model_dispatch.payload(audit, d)
        except Exception as exc:
            propagate(exc)
            model_dispatch.missing(audit["modelRouting"], 4, d["id"], "记录对照组装失败")
            data, links = {"核算结果": []}, {}
        report_data = [
            {k: v for k, v in row.items() if k not in REPORT_HEADER}
            for row in d["core"]
        ]
        refs = {}
        comparison = document_groups.comparison_packet(data, refs)
        # Only prior observations from directly linked items travel with this
        # report. They remain technical opinions, never new report findings.
        technical_cards = (c for c in cards if c["section"] == sections[2]["section"])
        d["technicalIssues"] = model_dispatch.direct_issues(audit, d, technical_cards)
        if d["technicalIssues"]:
            comparison["关联技术问题"] = d["technicalIssues"]
        related = model_dispatch.calculation_issues(audit, cards, d["technicalIssues"], comparison)
        for calc in comparison["技术复算结果"]:
            opinions = related.get(calc["复算引用"])
            if opinions:
                calc["关联技术意见编号"] = opinions
        candidate = core_candidates.method_candidates(audit, d)
        if candidate:
            comparison.update(candidate)
            audit.setdefault("methodCandidates", []).append(dict(
                报告组=i, 来源页=d["pages"],
                标准号=list(dict.fromkeys(e["标准号"] for e in candidate[core_candidates.FIELD])),
            ))
        reply = await ask(
            4,
            "核心",
            document_groups.packet(d, dict(报告核心数据=report_data, **comparison, 判定资料=texts, 记录来源=sources)),
            images,
            i,
        )
        # The report batch owns the transcription, independent of model-supplied identifiers.
        d["summary"] = reply["报告总结论"]
        audit["reportSummaries"] = [row for doc in docs for row in doc["summary"]]
        # Copy each model-issued finding with its parent row address, including
        # parallel sources. No value comparison or business filtering here.
        findings = [
            dict(item, 检测项目=row["检测项目"], 子项名称=row["子项名称"])
            for row in reply["逐项审查"]
            for item in row.get("传递问题", [])
        ]
        findings.extend(reply.get("指标判定及漏项问题", []))
        findings.extend(reply.get("问题", []))
        publish(4, findings, d["pages"], batch=i)
        if any(
            r["role"] == "核心"
            and r["batch"] == i
            and (r.get("sentAt") or r.get("state") in ("已返回", "复用回执"))
            for r in client.requests
        ):
            for key, groups in links.items():
                d[key].extend(dict.fromkeys(groups))
        rows = reply["逐项审查"]
        for row in rows:
            row["复算结果"] = document_groups.resolve_calculations(row, refs)
            saved = dict(row, 报告组=i, 来源页=d["pages"])
            ids = [k for ref in row.get("复算引用", []) for k in related.get(ref, [])]
            if ids:
                saved["关联技术意见"] = sorted(set(ids))
            audit["coreRows"].append(saved)
        save_applicable(reply, texts, d["pages"], "报告判定", i)
        save(result)

    async def conclusion(i, d, summary):
        payload = summary[0] if len(summary) == 1 else summary
        fields = ("检测项目", "子项名称", "报告实测值", "记录原值", "复算结果",
                  "实测符合性", "单项判定", "错录核对", "明确不符合事实",
                  "正确技术要求", "报告值比较式", "记录及复算比较式", "报告原判定", "复算引用")
        rows = [{k: row[k] for k in fields if row.get(k)}
                for row in audit["coreRows"] if row["报告组"] == d["batch"]]
        prior = list(d.get("technicalIssues", []))
        for card in cards:
            if card["section"] != sections[3]["section"] or card["sourceBatch"] != d["batch"]:
                continue
            raw = card["original"]
            prior.append(dict(编号=card["opinionId"], **{
                k: raw[k] for k in ("检测项目", "子项名称", "问题描述") if raw.get(k)
            }))
        answer = await ask(
            5, "结论", dict(报告总结论=payload, 逐项审查=rows, 已发现问题=prior), batch=i
        )
        source = summary[0] if len(summary) == 1 else {
            k: "、".join(dict.fromkeys(x[k] for x in summary if x[k]))
            for k in ("报告编号", "样品名称", "原件位置")
        }
        if answer:
            value = answer["审查意见"]
            key = "结论问题" if answer["存在问题"] else "结论说明"
            audit["conclusions"].append(
                dict(
                    报告编号=source["报告编号"],
                    样品名称=source["样品名称"],
                    报告总结论原文=source.get("报告总结论原文", ""),
                    结论附注及限定条件=source.get("结论附注及限定条件", ""),
                    类型=key,
                    内容=value,
                    位置=source["原件位置"],
                )
            )
            if key == "结论问题":
                publish(
                    5, [dict(问题描述=value, 原件位置=source["原件位置"])], d["pages"], batch=i
                )
                if answer["问题类别"] in ("不规范", "其他"):
                    cards[-1].update(kind=answer["问题类别"], classification="llm")
        save(result)

    async def pipeline():
        nonlocal frame, records, batches, docs
        from . import c1_frame
        frame = await ask(2, "框架", {}, labels)
        plan = audit["modelRouting"]
        pages = {
            p
            for r in client.requests
            if r["role"] == "框架"
            for p in r.get("images", [])
            if p in labels
        }
        frame = document_groups.page_addresses(frame, pages)
        grouped = frame if "记录审查组" in frame else None
        if grouped:
            frame, document_batches = document_groups.project_frame(grouped, pages)
            audit["dispatchFrame"] = frame
        frame, gaps = c1_frame.normalize(frame, allowed_pages=pages)
        for gap in gaps:
            fault(2, "框架", gap, 1)
        audit["页角色"], docs, batches = model_dispatch.assemble(
            frame, plan, {p: labels[p] for p in labels if p in pages}
        )
        if grouped:
            batches.update(document_batches)
            document_groups.attach(grouped, plan, docs, pages)
        records = [rec["pages"] for rec in plan["records"]]
        params = {i: rec["params"] for i, rec in enumerate(plan["records"], 1)}
        # Keep estimates advisory. After routing, no longer reserve forecast
        # slots for continuation pages merged into a single report.
        client.trim_forecast("核心", len(docs))
        client.trim_forecast("结论", len(docs))
        sections[2]["state"] = "执行中"
        sections[3]["state"] = "等待核算"
        sections[4]["state"] = "等待前序结果"
        save(result)

        # Only local lookups consume resolved editions. Preserve every original
        # citation for the audit, image review and the model-facing JSON.
        await isolated(2, "规范号", 1, standards())
        rows = audit["standardRows"]

        def query(items, lane, scope, batch):
            try:
                return sources.search_items(items, lane, rows, scope, batches)
            except Exception as exc:
                propagate(exc)
                fault(3 if lane == "A" else 4, "规范原文", "检索准备异常 " + type(exc).__name__, batch)
                return []

        record_queries = {
            i: query(params[i], "A", pages, i)
            for i, pages in enumerate(records, 1)
        }
        report_queries = {
            i: query(d["core"], "B", d["pages"], i)
            for i, d in enumerate(docs, 1)
        }

        async def criteria(i, d):
            d["material"] = await retrieve(
                4,
                i,
                report_queries[i],
                "B",
            )

        async def work(criteria_jobs):
            await asyncio.gather(
                *(
                    isolated(3, "技术", i, technical(i, p, params[i], record_queries[i], criteria_jobs))
                    for i, p in enumerate(records, 1)
                )
            )
            audit["modelResults"].sort(key=lambda x: x["组"])
            finish(3, any(audit["sectionOutputs"].get(f"技术-{i}") for i in params))

        async def reports_work():
            jobs = [(d, asyncio.create_task(isolated(4, "规范原文", i, criteria(i, d))))
                    for i, d in enumerate(docs, 1)]
            await asyncio.gather(work(jobs), *(job for _, job in jobs))
            await asyncio.gather(*(isolated(4, "核心", i, core(i, d)) for i, d in enumerate(docs, 1)))
            finish(
                4,
                any(
                    audit["sectionOutputs"].get(f"核心-{i}")
                    for i in range(1, len(docs) + 1)
                ),
            )

        await reports_work()
        audit["applicableStandards"].sort(
            key=lambda x: (x["用途"], x["组"], x["规范编号"], x["出处"])
        )

    async def classify(prior):
        inputs = [
            dict(编号=c["opinionId"], 问题结论=c["detail"], 板块=c["section"],
                 **{k: v for k, v in c["original"].items()
                    if k in ("问题项", "检测项目", "子项名称", "项目ID", "依据", "原件位置")})
            for c in prior
        ]
        reply = await isolated(0, "分级", 1, ask(0, "分级", dict(问题=inputs)))
        by_id = defaultdict(list)
        for item in (reply or {}).get("分级结果", []):
            by_id[item["编号"]].append(item["类别"])
        for card in prior:
            kinds = by_id.pop(card["opinionId"], [])
            if len(kinds) == 1 and kinds[0] in ("虚假", "不实", "不规范", "其他"):
                card.update(kind=kinds[0], classification="llm")
        if by_id or any(card["classification"] != "llm" for card in prior):
            fault(0, "分级", "分级编号缺失、重复、多余或类别无效")

    frame, records, batches, docs = {}, [], {}, []

    async def professional():
        await isolated(2, "框架", 1, pipeline())
        client.trim_forecast("核心", 0)
        client.trim_forecast("结论", sum(bool(d["summary"]) for d in docs))
        pending = []
        for group, d in enumerate(docs, 1):
            if not d["summary"]:
                fault(5, "结论", "报告总结论提取未取得", group)
                continue
            batch = len(pending) + 1
            pending.append(isolated(5, "结论", batch, conclusion(batch, d, d["summary"])))
        audit["conclusionBatches"] = len(pending)
        if docs and not pending:
            fault(5, "结论", "无可派发的总结论数据")
        return pending

    async def grade_after_general(general_task):
        await general_task
        prior = sorted((c for c in cards if c["section"] != sections[4]["section"]),
                       key=lambda card: card["opinionId"])
        audit["classificationRequested"] = bool(prior)
        if prior:
            await classify(prior)
        else:
            client.trim_forecast("分级", 0)

    general_task = asyncio.create_task(isolated(1, "通用", 1, general()))
    try:
        if only:
            for row in sections[1:]:
                row["state"] = "未选择"
        pending = [] if only else await professional()
        await asyncio.gather(grade_after_general(general_task), *pending)
    finally:
        if not general_task.done():
            general_task.cancel()
        await asyncio.gather(general_task, return_exceptions=True)
    if not only:
        finish(5, bool(audit["conclusions"]))
    client.trim_forecast("结论", 0)
    cards.sort(key=lambda x: x["opinionId"])
    if cards:
        audit["classificationFallback"] = any(c["classification"] != "llm" for c in cards)
        audit["classificationStatus"] = (
            "部分或全部未完成" if audit["classificationFallback"] else "已完成"
        )
    else:
        audit["classificationStatus"] = "无正式问题，未派发"
    audit["settlementStatus"] = "待结算" if client.pending else "已结算"
    audit["summary"] = f"已交付 {len(cards)} 条问题"
    save(result)
    return audit
