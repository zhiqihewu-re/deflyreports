"""Single-pass review. Only whitelisted projections cross stage boundaries."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import re
import time
from collections import defaultdict

from . import model_dispatch, conclusion_scope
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


def project(value, shape, errors, path=""):
    if isinstance(shape, list):
        if isinstance(value, list):
            items = []
            for x in value:
                if isinstance(x, type(shape[0])):
                    items.append(project(x, shape[0], errors, path))
                else:
                    errors.append(path + " 条目格式异常")
                    if path.endswith("/相关项目ID"):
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
        if set(value) - set(shape):
            errors.append(path + " 存在额外字段")
        result = {}
        parts = tuple(path.strip("/").split("/")) if path else ()
        for key, field in shape.items():
            raw = value.get(key, "" if key == "项目ID" and path.endswith("/问题") else None)
            if parts == ("报告核心数据",) and key in REPORT_HEADER:
                result[key] = raw if isinstance(raw, str) else ""
            else:
                result[key] = project(
                    raw, field, [] if delivery_field(parts, key) else errors, path + "/" + key
                )
        return result
    if not isinstance(value, str):
        errors.append(path + " 未取得文本")
        if path.endswith(("/记录组", "/报告组", "/项目ID", "/页ID", "/引用ID")):
            return ""
        return str(value) if type(value) in (float, int) else ""
    return value


def references(position, labels):
    return list(
        dict.fromkeys(
            k
            for k in re.findall(r"(?<![\d.])\d+\.\d+(?![\d.])", str(position))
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
        conclusions=[],
        conclusion={},
        classificationStatus="未执行",
        classificationFallback=False,
        settlementStatus="进行中",
        generalOnly=only,
        sectionOutputs={},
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
        write(role, message, batch=batch)

    for description in estimate.get("unreadable", []):
        key, _, status = description.partition(" ")
        page = next(
            (p for p in result["pages"] if f"{p['file'] + 1}.{p['page']}" == key), {}
        )
        audit["未取到页"].append(
            dict(页=key, 来源=page.get("role", "待确认"), 状态=status, 原文="")
        )
        fault(1, "通用", description)

    origins = {}
    project_ids = {}
    targets = {}

    def publish(n, items, group=(), category="", batch=None):
        section = sections[n - 1]
        for item in items:
            title = item.get("问题项") or item.get("问题描述") or item.get("问题说明")
            if not title or not title.strip():
                fault(n, section["section"], "问题条目缺少可读内容")
                continue
            detail = item.get("问题说明") or title
            pos = item.get("原件位置", "")
            location = "、".join(pos) if isinstance(pos, list) else pos
            refs = references(location, group or labels) or list(group)
            section["count"] += 1
            cards.append(
                dict(
                    opinionId=f"V51-{n}-{section['count']:03d}",
                    section=section["section"],
                    stage=section["section"],
                    title=title,
                    detail=detail,
                    actual=detail,
                    location=location or "、".join(refs),
                    refs=refs,
                    basis=item.get("依据", ""),
                    category=category,
                    kind="未分类",
                    classification="classification_unavailable",
                    original=item,
                    scope=list(group),
                )
            )

            if n in (1, 2):
                origins[cards[-1]["opinionId"]] = (n, None)
            if batch is not None:
                if any(
                    model_dispatch.outside(ref, set(group))
                    for ref in (pos if isinstance(pos, list) else [pos])
                ):
                    model_dispatch.missing(
                        audit["modelRouting"],
                        5,
                        cards[-1]["opinionId"],
                        "问题来源超出输入范围，未转交结论",
                    )
                else:
                    address = (batch, item.get("项目ID", ""))
                    if (
                        n == 3
                        and address[1].strip()
                        and batch in project_ids
                        and address[1] not in project_ids[batch]
                    ):
                        model_dispatch.missing(
                            audit["modelRouting"],
                            5,
                            cards[-1]["opinionId"],
                            f"记录组 {batch} 问题项目ID缺失、重复或无效，保留在技术审查，未转交结论",
                        )
                    else:
                        origins[cards[-1]["opinionId"]] = (
                            n,
                            address if n == 3 else batch,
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
                for k in state.get("missingImages", []):
                    audit["未取到页"].append(
                        dict(页=k, 来源=labels[k], 状态="转图失败", 阶段=role)
                    )
                    errors.append(k + " 转图失败")
                if state.get("receiptDuplicateConflicts"):
                    errors.append("回执字段冲突")
        if not isinstance(answer, dict):
            errors.append("回执根结构异常")
            answer = {}
        audit["sectionOutputs"][f"{role}-{batch}"] = answer
        if role == "结论":
            clean = {
                k: v
                for k, v in answer.items()
                if k in EXAMPLES[role] and isinstance(v, str) and v.strip()
            }
            if len(clean) != 1 or len(answer) != 1:
                errors.append("未取得唯一结论字段")
                clean = {}
        else:
            clean = project(answer, EXAMPLES[role], errors)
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
            texts, images, gaps = await lookup(MATERIAL_SECONDS, sources.retrieve, items, lane)
        except Exception as exc:
            propagate(exc)
            texts, images, gaps = [], [], ["检索异常 " + type(exc).__name__]
        audit["sources"].append(
            dict(板块=n, 组=batch, 资料=texts, 缺口=gaps, 规范图=[x[0] for x in images])
        )
        for msg in gaps:
            fault(n, "规范原文", msg, batch)
        return texts, images

    async def standards():
        try:
            info = dict(frame["规范信息"], 记录试验参数=frame["记录试验参数"],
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
        publish(2, issues)
        finish(
            2,
            bool(
                frame["规范信息"]["规范号"]
                or audit["sectionOutputs"]["框架-1"].get("规范信息")
            ),
        )

    def save_applicable(reply, material, pages, purpose, group):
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

    async def technical(i, pages, params, query):
        group = dict(组=i, 页=pages, 状态="检索中", 开始=time.time())
        audit["technicalGroups"].append(group)
        texts, images = await retrieve(3, i, query, "A")
        group.update(就绪=time.time(), 状态="审查中")
        reply = await ask(
            3,
            "技术",
            dict(记录试验参数=params, 方法规范=texts, _标准图=images),
            pages,
            i,
        )
        for key, part in reply.items():
            if key in ("核算结果", APPLICABILITY_FIELD):
                continue
            group[key] = part["简要说明"]
            publish(3, part["问题"], pages, key, i)
        for row in reply["核算结果"]:
            try:
                audit["modelResults"].append(dict(record_result(row), 组=i, 来源页=pages))
            except Exception as exc:
                propagate(exc)
                fault(3, "技术", "核算结果组装异常 " + type(exc).__name__, i)
        if not reply["核算结果"]:
            fault(3, "技术", "未取得核算结果", i)
        group.update(
            结束=time.time(),
            状态="已返回" if audit["sectionOutputs"][f"技术-{i}"] else "未完成",
        )
        sections[2]["progress"] = (
            f"{sum('结束' in x for x in audit['technicalGroups'])}/{len(records)}"
        )
        save_applicable(reply, texts, pages, "试验方法", i)
        save(result)

    async def core(i, d):
        texts, images = d.get("material", ([], []))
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
        reply = await ask(
            4,
            "核心",
            dict(报告核心数据=report_data, **data, 判定资料=texts, _标准图=images),
            d["pages"],
            i,
        )
        publish(4, reply["问题"], d["pages"], batch=i)
        if any(
            r["role"] == "核心"
            and r["batch"] == i
            and (r.get("sentAt") or r.get("state") in ("已返回", "复用回执"))
            for r in client.requests
        ):
            for key, groups in links.items():
                d[key].extend(dict.fromkeys(groups))
        rows = reply["逐项审查"]
        audit["coreRows"].extend(dict(x, 报告组=i, 来源页=d["pages"]) for x in rows)
        d["facts"] = list(conclusion_scope.facts(
            d, rows, data.get("核算结果", []),
            lambda msg: model_dispatch.missing(audit["modelRouting"], 5, d["id"], msg),
        ))
        save_applicable(reply, texts, d["pages"], "报告判定", i)
        save(result)

    def conclusion_issue(card, origin):
        # Preserve source values, including location arrays. Display references
        # may contain fallback pages and must never substitute for the reply.
        raw = card["original"]
        row = dict(
            编号=card["opinionId"], 板块=card["section"], 问题描述=card["detail"]
        )
        if origin[0] == 3:
            row["记录组"] = origin[1][0]
            if card["category"]:
                row["审查类别"] = card["category"]
        for key in ("项目ID", "检测项目", "依据", "原件位置"):
            value = raw.get(key)
            values = value if isinstance(value, list) else [value]
            if any(isinstance(v, str) and v.strip() for v in values):
                row[key] = value
        return row

    async def conclusion(i, d, summary):
        linked = {(4, d["batch"]), *((3, key) for key in d["issueKeys"])}
        for idx, _, _ in d["routes"]:
            if records[idx - 1] and all(targets.get(p) == {d["batch"]} for p in records[idx - 1]):
                linked.add((3, (idx, "")))
        linked.update(((1, d["batch"]), (2, d["batch"])))
        prior = [
            conclusion_issue(c, origins[c["opinionId"]])
            for c in cards
            if origins.get(c["opinionId"]) in linked
        ]
        payload = {k: v for k, v in summary.items() if k != "原件位置"}
        answer = await ask(
            5, "结论", dict(报告总结论=payload, 已发现问题=prior, 明确不符合事实=d.get("facts", [])), batch=i
        )
        if answer:
            key, value = next(iter(answer.items()))
            audit["conclusions"].append(
                dict(
                    报告编号=summary["报告编号"],
                    样品名称=summary["样品名称"],
                    报告总结论原文=summary["报告总结论原文"],
                    结论附注及限定条件=summary["结论附注及限定条件"],
                    类型=key,
                    内容=value,
                    位置=summary["原件位置"],
                )
            )
            if key == "结论问题":
                publish(
                    5, [dict(问题描述=value, 原件位置=summary["原件位置"])], d["pages"]
                )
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
        frame, gaps = c1_frame.normalize(frame, allowed_pages=pages)
        for gap in gaps:
            fault(2, "框架", gap, 1)
        audit["页角色"], docs, batches = model_dispatch.assemble(
            frame, plan, {p: labels[p] for p in labels if p in pages}
        )
        for d in docs:
            for (batch, _, _), route in d["routes"].items():
                project_ids[batch] = route["valid"]
        records = [rec["pages"] for rec in plan["records"]]
        targets.update(conclusion_scope.page_targets(docs, records))
        params = {i: rec["params"] for i, rec in enumerate(plan["records"], 1)}
        # Keep estimates advisory. After routing, no longer reserve forecast
        # slots for continuation pages merged into a single report.
        client.trim_forecast("核心", len(docs))
        client.trim_forecast("结论", sum(bool(d["summary"]) for d in docs))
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

        async def work():
            await asyncio.gather(
                *(
                    isolated(3, "技术", i, technical(i, p, params[i], record_queries[i]))
                    for i, p in enumerate(records, 1)
                )
            )
            audit["modelResults"].sort(key=lambda x: x["组"])
            finish(3, any(audit["sectionOutputs"].get(f"技术-{i}") for i in params))

        async def reports_work():
            await asyncio.gather(
                work(), *(isolated(4, "规范原文", i, criteria(i, d)) for i, d in enumerate(docs, 1))
            )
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

    frame, records, batches, docs = {}, [], {}, []
    if only:
        for row in sections[1:]:
            row["state"] = "未选择"
        await isolated(1, "通用", 1, general())
    else:
        await asyncio.gather(isolated(1, "通用", 1, general()), isolated(2, "框架", 1, pipeline()))
        for card in cards:
            key = card["opinionId"]
            stage, _ = origins.get(key, (0, None))
            if stage in (1, 2):
                target = conclusion_scope.owner(card["original"].get("原件位置"), targets)
                if target is None:
                    audit.setdefault("unassignedIssues", []).append(key)
                else:
                    origins[key] = (stage, target)
        client.trim_forecast("核心", 0)
        pending = []
        for group, d in enumerate(docs, 1):
            if not d["summary"]:
                fault(5, "结论", "报告总结论提取未取得", group)
            if len(d["summary"]) > 1:
                fault(5, "结论", "同一报告存在重复总结论，保留原答", group)
                if any(x != d["summary"][0] for x in d["summary"]):
                    continue
            if d["summary"]:
                batch = len(pending) + 1
                pending.append(isolated(5, "结论", batch, conclusion(batch, d, d["summary"][0])))
        audit["conclusionBatches"] = len(pending)
        if docs and not pending:
            fault(5, "结论", "无可派发的总结论数据")
        await asyncio.gather(*pending)
        finish(5, bool(audit["conclusions"]))
    client.trim_forecast("结论", 0)
    cards.sort(key=lambda x: x["opinionId"])
    if cards:
        inputs = [dict(编号=c["opinionId"], 问题结论=c["detail"]) for c in cards]
        reply = await isolated(0, "分级", 1, ask(0, "分级", dict(问题=inputs)))
        by_id = defaultdict(list)
        for item in (reply or {}).get("分级结果", []):
            by_id[item["编号"]].append(item["类别"])
        for card in cards:
            kinds = by_id.pop(card["opinionId"], [])
            if len(kinds) == 1 and kinds[0] in ("虚假", "不实", "不规范", "其他"):
                card.update(kind=kinds[0], classification="llm")
        audit["classificationFallback"] = any(
            c["classification"] != "llm" for c in cards
        )
        if by_id or audit["classificationFallback"]:
            fault(0, "分级", "分级编号缺失、重复、多余或类别无效")
        audit["classificationStatus"] = (
            "部分或全部未完成" if audit["classificationFallback"] else "已完成"
        )
    else:
        audit["classificationStatus"] = "无正式问题，未派发"
    audit["settlementStatus"] = "待结算" if client.pending else "已结算"
    audit["summary"] = f"已交付 {len(cards)} 条问题"
    save(result)
    return audit
