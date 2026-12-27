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


def _id(value):
    return isinstance(value, str) and value.strip() not in ("", "[]")


def ownership(rows, pages, report):
    """Only explicit model claims can authorize a packet within the input pages.

    File names, titles and detected document types never vote on ownership.
    Sharing an image between incompatible groups needs a separate crop protocol.
    """
    claims = defaultdict(set)
    for i, row in enumerate(rows, 1):
        page = row.get("页ID") if isinstance(row, dict) else None
        if not _id(page) or (pages is not None and page not in pages):
            report(f"文书身份 {i}", f"页ID不在输入范围 {page!r}")
            continue
        if "审查归属" in row:
            items = row["审查归属"]
            entries = [(item.get("角色"), item.get("组号")) if isinstance(item, dict)
                       else (None, None) for item in items] if isinstance(items, list) else []
        else:
            # A/B/C1: the two group columns were the explicit assignment.
            entries = [(r, row.get(r + "组")) for r in ("报告", "记录") if row.get(r + "组")]
            if not entries:
                entries = [("其他", "")]
        for role, key in entries or [(None, None)]:
            if role in ("报告", "记录") and _id(key):
                claims[page].add((role, key))
            elif role in ("其他", "未确认") and not key:
                claims[page].add(("页", page))
            else:
                claims[page].add(None)
    owners = {}
    for page, options in claims.items():
        if len(options) == 1 and None not in options:
            owners[page] = next(iter(options))
        else:
            report(page, "页面角色或组号缺失、冲突，保留原声明，不分发争议页")
    return owners


def _identities(frame, plan, pages):
    rows = frame["文书身份"]
    owners = ownership(rows, pages, lambda p, msg: missing(plan, 2, p, msg))
    roles, reports, records = [], {}, {}
    # Keep model group order (existing batch references), physical page order within groups.
    seen = set()
    for row in rows:
        p = row.get("页ID") if isinstance(row, dict) else None
        if not _id(p) or p not in pages or p in seen:
            continue
        seen.add(p)
        role, key = owners.get(p, ("待确认", ""))
        if role == "报告":
            doc = reports.setdefault(
                key, dict(id=key, pages=[], core=[], summary=[], direct=[], support=[], uncertain=[])
            )
            doc["pages"].append(p)
        elif role == "记录":
            rec = records.setdefault(
                key, dict(id=key, pages=[], params=[], relations=[], remarks=[])
            )
            rec["pages"].append(p)
        roles.append(dict(页ID=p, 采用角色=role if role != "页" else row.get("文书类型", ""),
                          状态="框架原答" if p in owners else "归属异常"))
    for p in sorted(set(pages) - seen):
        missing(plan, 2, p, "未取得文书身份，未按组派发")
    if isinstance(pages, dict):
        order = {p: i for i, p in enumerate(pages)}
        for group in (*reports.values(), *records.values()):
            group["pages"].sort(key=order.get)
    return roles, reports, records


def _report_data(frame, plan, reports):
    for name, field, n in (("报告核心数据", "core", 4), ("报告总结论", "summary", 5)):
        for idx, row in enumerate(frame[name], 1):
            src = f"{name} {idx}"
            key = row.get("报告组")
            d = reports.get(key) if _id(key) else None
            if not d:
                missing(plan, n, src, f"未转发，报告组缺失或无对应报告页 {key}")
                continue
            d[field].append({k: v for k, v in row.items() if k != "报告组"})
            refs = ([item.get("来源页") for item in row.get("检测项目", [])]
                    if field == "core" else [row.get("原件位置")])
            for ref in refs:
                if outside(ref, d["pages"]):
                    missing(plan, n, src, f"位置在组外，保留原文 {ref}")


def _record_data(frame, plan, records):
    for idx, row in enumerate(frame["记录试验参数"], 1):
        key = row.get("记录组")
        src = f"记录试验参数 {idx}"
        rec = records.get(key) if _id(key) else None
        if not rec:
            missing(plan, 3, src, f"无已确认记录页，未转发参数及关系 {key}")
            continue
        if row.get("未确认说明"):
            rec["remarks"].append(row["未确认说明"])
        # This is metadata, never the image allowlist. Do not rewrite it.
        refs = row.get("所属页", [])
        if not refs or any(p not in rec["pages"] for p in refs):
            missing(plan, 3, src, "所属页缺失或跨组，保留原声明，按文书身份实发图片")
        rec["params"].append(dict(
            所属页=refs, 记录文书=row.get("记录文书", ""), 样品名称=row.get("样品名称", ""),
            试验项目=row["试验项目"],
        ))
        rec["relations"].extend(row.get("报告关系", []))


def _selection(rel, unique, count, warn, legacy):
    """Return whole, selected; an unresolved declaration never widens scope."""
    if "适用项目" in rel:
        chosen = rel["适用项目"]
        if chosen == ["全组"]:
            return True, set()
        if isinstance(chosen, list) and any(k in ("全组", "未确认") for k in chosen):
            warn("适用项目未确认或声明冲突")
            return False, set()
    else:
        chosen = rel.get("相关项目ID")
        scope = rel.get("关联范围")
        if scope == "全组":
            # C1 sometimes redundantly enumerated the exact same full set.
            if chosen == [] or (isinstance(chosen, list) and all(_id(k) for k in chosen)
                                and len(chosen) == len(unique) == count and set(chosen) == unique):
                return True, set()
            warn("全组与项目列表冲突")
            return False, set()
        if legacy and "关联范围" not in rel:
            if chosen == []:
                return True, set()
        elif scope != "部分":
            warn("关联范围未确认")
            return False, set()
    if not isinstance(chosen, list) or not chosen:
        warn("适用项目缺失")
        return False, set()
    selected = set()
    for k in chosen:
        if _id(k) and k in unique:
            selected.add(k)
        else:
            warn(f"项目ID缺失、重复或不存在 {k}")
    return False, selected


def _routes(plan, docs, pages, owners, legacy):
    targets = {d["id"]: d for d in docs}
    for i, rec in enumerate(plan["records"], 1):
        ids = [x.get("项目ID") for b in rec["params"] for x in b["试验项目"]]
        unique = {k for k, count in Counter(x for x in ids if _id(x)).items() if count == 1}
        for j, rel in enumerate(rec["relations"], 1):
            src = f"记录组 {rec['id']} 关系 {j}"
            def warn(reason):
                missing(plan, 4, src, reason)

            if not isinstance(rel, dict):
                warn("关系格式异常")
                continue
            target = rel.get("报告组")
            d = targets.get(target) if _id(target) else None
            if not d:
                warn(f"未确认目标报告组 {target}")
                continue
            purpose = rel.get("用途")
            if purpose not in ("直接记录", "支撑记录"):
                purpose = "未确认"
                warn("用途未确认，单列原关联")
            if purpose == "支撑记录" and not _id(rel.get("说明")):
                warn("支撑用途说明缺失")
            refs = rel.get("依据页")
            if not isinstance(refs, list) or not refs or any(
                not _id(p) or p not in pages
                or (p in owners and p not in rec["pages"] and p not in d["pages"])
                for p in refs
            ):
                warn("关系依据页缺失或跨组，保留声明，不扩大图片范围")
            whole, subset = _selection(rel, unique, len(ids), warn, legacy)
            # Preserve distinct declarations. Payload rows are referenced once per use.
            d["routes"][i, purpose, j] = dict(
                relation=rel, source=src, valid=unique, whole=whole, selected=subset)
            d["issueKeys"].update((i, k) for k in (unique if whole else subset))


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
    legacy = not any("审查归属" in r for r in frame["文书身份"]) and not any(
        "判定依据引用ID" in r for r in frame["报告核心数据"]
    ) and not any("规范引用ID" in p for r in frame["记录试验参数"] for p in r["试验项目"])
    _routes(plan, docs, evidence, owners, legacy)
    return roles, docs, {p: owners.get(p, "页" + p) for p in pages}


def payload(audit, d):
    plan = audit["modelRouting"]
    links = {"direct": [], "support": [], "uncertain": []}
    data = {"核算结果": []}
    # Same source index may have multiple declarations for one purpose.
    # Never collapse two different source rows, even when their text matches.
    by_use = {}
    for (i, purpose, j), route in d["routes"].items():
        rel, src = route["relation"], route["source"]
        rec = plan["records"][i - 1]
        declaration = dict(rel, 记录组=rec["id"], 关系序号=j)
        data.setdefault("关联说明", []).append(declaration)
        if not route["whole"] and not route["selected"]:
            continue
        sent = [
            p for r in audit["requestStates"]
            if r["role"] == "技术" and r["batch"] == i
            and (r.get("sentAt") or r.get("state") in ("已返回", "复用回执"))
            for p in r.get("images", [])
        ]
        if not sent or not set(sent).issubset(rec["pages"]):
            missing(plan, 4, src, "未确认本组记录实际发图范围")
            continue
        rows = by_use.setdefault((i, purpose), {})
        found = set()
        for idx, row in enumerate(audit["modelResults"], 1):
            if not isinstance(row, dict) or row.get("组") != i:
                continue
            key = row.get("项目ID")
            if not route["whole"] and (not _id(key) or key not in route["selected"]):
                if not _id(key) or key not in route["valid"]:
                    missing(plan, 4, f"{src} 回执 {idx}", f"未定位项目ID {key}")
                continue
            if _id(key):
                found.add(key)
            if idx not in rows:
                rows[idx] = dict(
                    {k: v for k, v in row.items() if k not in ("组", "来源页")},
                    记录组=rec["id"], 来源页=sent, 关系序号=[],
                )
            rows[idx]["关系序号"].append(j)
        for k in sorted((route["valid"] if route["whole"] else route["selected"]) - found):
            missing(plan, 4, src, "未取得可转发核算结果 " + k)
    for (i, purpose), selected in by_use.items():
        rec = plan["records"][i - 1]
        if not selected:
            missing(plan, 4, rec["id"], "未取得本次关系的可用核算结果")
            continue
        rows = [selected[idx] for idx in sorted(selected)]
        if purpose == "直接记录":
            links["direct"].append(i)
            data["核算结果"].extend(rows)
        else:
            field = "用途未确定的关联资料"
            if purpose == "支撑记录":
                links["support"].append(i)
                field = "支撑资料"
            else:
                links["uncertain"].append(i)
            data.setdefault(field, []).append(dict(
                记录组=rec["id"], 来源页=rows[0]["来源页"], 核算结果=rows,
            ))
    return data, links
