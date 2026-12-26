"""Resolve page ownership before building per-document transport packets."""

import re
from collections import Counter, defaultdict


def ledger():
    return dict(schema=1, reports=[], records=[], notes=[])


def missing(plan, n, source, reason):
    plan["notes"].append(dict(section=n, source=source, reason=reason))


def outside(value, allowed):
    # Accept an address or an explicit page prefix, not measurements in prose.
    if not isinstance(value, str):
        return True
    refs = re.findall(r"页\s*ID\s*[:：]?\s*(\d+\.\d+)(?![\d.])", value, re.I)
    refs.extend(re.findall(
        r"(?:^|[,，、;；\n/])\s*(?:报告|记录)?\s*(\d+\.\d+)"
        r"(?=$|[\s:：，、（(页/;,；])", value,
    ))
    return any(p not in allowed for p in refs)


def _role(row, declared):
    kind = row.get("文书类型", "").strip()
    title = row.get("文书名称", "")
    text = kind + " " + title
    report = "报告" in text
    record = bool(re.search(
        r"记录|原始数据|仪器(?:输出|打印)|计算表|测量数据|试验数据|测试数据", text
    ))
    other = bool(re.search(r"委托单|委托书|任务单|任务分配|任务书|混合页|混页", text))
    if re.search(r"委托|任务|规范|混合文书", kind) or other:
        return ""
    if report == record:
        return ""
    role = "报告" if report else "记录"
    if declared not in ("", "待确认", role) and not (
        declared == "附件" and role == "记录"
    ):
        return ""
    if role == "报告" and ("附件" in kind or "附录" in kind):
        return ""
    return role


def _identities(frame, plan, pages):
    # Resolve duplicates first. A later conflicting row must invalidate the
    # earlier claim before any image is appended to a group.
    claims = defaultdict(list)
    roles, reports, records = [], {}, {}
    for i, row in enumerate(frame["文书身份"], 1):
        if not isinstance(row, dict) or not isinstance(row.get("页ID"), str):
            missing(plan, 2, f"文书身份 {i}", "页ID缺失")
            continue
        p = row["页ID"]
        if p not in pages:
            missing(plan, 2, f"文书身份 {i}", "页ID不在框架输入范围 " + p)
            continue
        declared = pages.get(p) if isinstance(pages, dict) else ""
        role = _role(row, declared or "")
        key = row.get(role + "组", "") if role else ""
        claims[p].append((role, key, row))

    for p in sorted(set(pages) - claims.keys()):
        missing(plan, 2, p, "未取得文书身份，未按组派发")
    for p, entries in claims.items():
        role, key, first = entries[0]
        if any((r, k) != (role, key) for r, k, _ in entries):
            role = ""
        assigned = {k for _, _, row in entries for k in ("报告", "记录")
                    if row.get(k + "组", "").strip()}
        if role and key.strip():
            if role == "报告":
                doc = reports.setdefault(
                    key, dict(id=key, pages=[], core=[], summary=[], direct=[], support=[])
                )
            else:
                doc = records.setdefault(
                    key, dict(id=key, pages=[], params=[], relations=[], remarks=[])
                )
            doc["pages"].append(p)
            assigned.discard(role)
        elif role:
            assigned.add(role)
        for bad in sorted(assigned):
            missing(plan, 3 if bad == "记录" else 4, p,
                    f"页面角色或组号缺失、冲突，未作为{bad}页派发")
        roles.append(dict(页ID=p, 采用角色=role or ("待确认" if assigned else first.get("文书类型", "")),
                          状态="归属异常" if assigned else "框架原答"))
    return roles, reports, records


def _report_data(frame, plan, reports):
    for name, field, n in (("报告核心数据", "core", 4), ("报告总结论", "summary", 5)):
        for idx, row in enumerate(frame[name], 1):
            src = f"{name} {idx}"
            d = reports.get(row["报告组"])
            if not d:
                missing(plan, n, src, "未转发，报告组缺失或无对应报告页 " + row["报告组"])
                continue
            obj = {k: v for k, v in row.items() if k != "报告组"}
            if field == "core":
                obj["检测项目"] = []
                for j, item in enumerate(row["检测项目"], 1):
                    if outside(item["来源页"], d["pages"]):
                        missing(plan, n, f"{src} 项目 {j}", "来源页不属于本报告 " + item["来源页"])
                    else:
                        obj["检测项目"].append(item)
                if row["检测项目"] and not obj["检测项目"]:
                    continue
            elif outside(row["原件位置"], d["pages"]):
                missing(plan, n, src, "原件位置不属于本报告 " + row["原件位置"])
                continue
            d[field].append(obj)


def _record_data(frame, plan, records):
    for idx, row in enumerate(frame["记录试验参数"], 1):
        key = row["记录组"]
        src = f"记录试验参数 {idx}"
        rec = records.get(key)
        if not rec:
            missing(plan, 3, src, "无已确认记录页，未转发参数及关系 " + key)
            continue
        if row.get("未确认说明"):
            rec["remarks"].append(row["未确认说明"])
        # Parameter references never grant image access. Keep independently
        # identified group pages reviewable even if their parameters fail.
        refs = row["所属页"]
        kept = [p for p in refs if p in rec["pages"]]
        if kept != refs:
            missing(plan, 3, src, "所属页包含本组以外页面，已隔离异常页")
            if not kept:
                continue
        rec["params"].append(dict(
            所属页=kept, 记录文书=row.get("记录文书", ""), 样品名称=row.get("样品名称", ""),
            试验项目=row["试验项目"],
        ))
        rec["relations"].extend(row.get("报告关系", []))


def _routes(plan, docs, pages, owners):
    targets = {d["id"]: d for d in docs}
    for i, rec in enumerate(plan["records"], 1):
        ids = Counter(x["项目ID"] for b in rec["params"] for x in b["试验项目"])
        unique = {k for k, count in ids.items() if k.strip() and count == 1}
        for j, rel in enumerate(rec["relations"], 1):
            src = f"记录组 {rec['id']} 关系 {j}"
            if not isinstance(rel, dict):
                missing(plan, 4, src, "关系格式异常")
                continue
            purpose = rel.get("用途")
            if purpose in ("归属不明", "独立记录"):
                continue
            target = rel.get("报告组")
            d = targets.get(target) if isinstance(target, str) else None
            if not d or purpose not in ("直接记录", "支撑记录"):
                missing(plan, 4, src, "关系目标组或用途无效")
                continue
            if purpose == "支撑记录" and not (
                isinstance(rel.get("说明"), str) and rel["说明"].strip()
            ):
                missing(plan, 4, src, "支撑用途未说明")
                continue
            refs = rel.get("依据页")
            if not isinstance(refs, list) or not refs or any(
                not isinstance(p, str) or p not in pages
                or (p in owners and p not in rec["pages"] and p not in d["pages"])
                for p in refs
            ):
                missing(plan, 4, src, "关系依据页不属于本次对照范围")
                continue
            chosen = rel.get("相关项目ID")
            if not isinstance(chosen, list):
                missing(plan, 4, src, "未取得项目范围")
                continue
            subset = {k for k in chosen if isinstance(k, str) and k in unique}
            for k in chosen:
                if not isinstance(k, str) or k not in subset:
                    missing(plan, 4, src, f"相关项目ID缺失、重复或不存在 {k}")
            if chosen and not subset:
                continue
            # Merge references before reading results, never merge specimens.
            reference = (rel["说明"], tuple(sorted(set(refs)))) if purpose == "支撑记录" else ()
            route = d["routes"].setdefault(
                (i, purpose, reference),
                dict(relation=rel, source=src, valid=unique, whole=False, selected=set()),
            )
            route["whole"] |= not chosen
            route["selected"].update(subset)
            d["issueKeys"].update((i, k) for k in (subset if chosen else unique))


def assemble(frame, plan, pages):
    roles, reports, records = _identities(frame, plan, pages)
    _report_data(frame, plan, reports)
    _record_data(frame, plan, records)
    plan["reports"] = list(reports.values())
    plan["records"] = list(records.values())
    docs = [dict(d, batch=i, routes={}, issueKeys=set())
            for i, d in enumerate(plan["reports"], 1)]
    owners = {
        p: f"{name}组{i}"
        for name, groups in (("报告", docs), ("记录", plan["records"]))
        for i, group in enumerate(groups, 1)
        for p in group["pages"]
    }
    evidence = {r["页ID"] for r in roles if r["状态"] == "框架原答"} | owners.keys()
    _routes(plan, docs, evidence, owners)
    info = frame["规范信息"]
    for name, rows in info.items():
        info[name] = []
        for i, row in enumerate(rows, 1):
            refs = row["来源页"]
            if isinstance(refs, str):
                if outside(refs, pages):
                    missing(plan, 2, f"{name} {i}", "来源页超出输入范围")
                    continue
            else:
                kept = [p for p in refs if not outside(p, pages)]
                if kept != refs:
                    missing(plan, 2, f"{name} {i}", "部分来源页超出输入范围")
                    if not kept:
                        continue
                    row = dict(row, 来源页=kept)
            info[name].append(row)
    return roles, docs, {p: owners.get(p, "页" + p) for p in pages}


def payload(audit, d):
    plan = audit["modelRouting"]
    direct, support = [], []
    links = {"direct": [], "support": []}
    for (i, purpose, _), route in d["routes"].items():
        rel, src = route["relation"], route["source"]
        subset = route["selected"]
        rec = plan["records"][i - 1]
        sent = [
            p
            for r in audit["requestStates"]
            if r["role"] == "技术"
            and r["batch"] == i
            and (r.get("sentAt") or r.get("state") in ("已返回", "复用回执"))
            for p in r.get("images", [])
        ]
        if not sent or not set(sent).issubset(rec["pages"]):
            missing(plan, 4, src, "未确认本组记录实际发图范围")
            continue
        rows = []
        found = set()
        for j, v in enumerate(audit["modelResults"], 1):
            if not isinstance(v, dict) or v.get("组") != i:
                continue
            k = v.get("项目ID")
            if not isinstance(k, str) or not isinstance(v.get("试验项目"), str):
                missing(plan, 4, f"{src} 回执 {j}", "结果字段异常")
                continue
            if not route["whole"] and k not in subset:
                if k not in route["valid"]:
                    missing(plan, 4, f"{src} 回执 {j}", "不能按项目ID转发 " + k)
                continue
            if outside(v.get("原件位置", ""), sent):
                missing(plan, 4, f"{src} 回执 {j}", "来源不在本组实际发图范围")
                continue
            found.add(k)
            rows.append(dict(
                {f: v[f] for f in (
                    "项目ID", "试验项目", "子项名称", "记录表原值", "原值状态", "复算结果",
                    "原件位置", "试件", "龄期", "测次", "条件",
                ) if f in v},
                记录组=rec["id"], 来源页=sent,
            ))
        for k in sorted((route["valid"] if route["whole"] else subset) - found):
            missing(plan, 4, src, "未取得可转发核算结果 " + k)
        if not rows:
            missing(plan, 4, src, "未取得本次关系的可用核算结果")
            continue
        if purpose == "直接记录":
            direct.extend(rows)
            links["direct"].append(i)
        else:
            support.append(dict(
                记录组=rec["id"], 用途=rel["说明"], 来源页=sent,
                关系依据页=rel["依据页"], 核算结果=rows,
            ))
            links["support"].append(i)
    data = dict(核算结果=direct)
    if support:
        data["支撑资料"] = support
    return data, links
