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


def ownership(rows, pages, report, *, shared=None):
    """Only explicit model claims can authorize a packet within the input pages.

    File names, titles and detected document types never vote on ownership.
    This single-owner view is used solely for edition and citation lookup.
    """
    claims = defaultdict(set)
    explicit = {}
    for i, row in enumerate(rows, 1):
        page = row.get("页ID") if isinstance(row, dict) else None
        if not _id(page) or (pages is not None and page not in pages):
            report(f"文书身份 {i}", f"页ID不在输入范围 {page!r}")
            continue
        if "审查归属" in row:
            items = row["审查归属"]
            entries = [(item.get("角色"), item.get("组号")) if isinstance(item, dict)
                       else (None, None) for item in items] if isinstance(items, list) else []
            # No group address still leaves a page address for its citations.
            if items == []:
                claims[page].add(("页", page))
                continue
            # Distinct declarations on a single physical page are intentional.
            # Keep their order, but do not add the page twice to the same group.
            declared = list(dict.fromkeys((r, k) for r, k in entries
                                           if r in ("报告", "记录") and _id(k)))
            for claim in declared:
                explicit.setdefault(page, {})[claim] = None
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
        elif page in explicit:
            owners[page] = ("页", page)
            if shared is not None:
                shared[page] = list(explicit[page])
        else:
            report(page, "页面角色或组号缺失、冲突，保留原声明，不分发争议页")
    return owners


def _identities(frame, plan, pages):
    rows = frame["文书身份"]
    shared = {}
    owners = ownership(rows, pages, lambda p, msg: missing(plan, 2, p, msg), shared=shared)
    roles, reports, records = [], {}, {}
    # Keep model group order (existing batch references), physical page order within groups.
    seen = set()
    for row in rows:
        p = row.get("页ID") if isinstance(row, dict) else None
        if not _id(p) or p not in pages or p in seen:
            continue
        seen.add(p)
        assignments = shared.get(p, [owners.get(p, ("待确认", ""))])
        for role, key in assignments:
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
        role = "、".join(dict.fromkeys(r for r, _ in assignments))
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
    for idx, row in enumerate(frame["报告核心数据"], 1):
        src = f"报告核心数据 {idx}"
        key = row.get("报告组")
        d = reports.get(key) if _id(key) else None
        if not d:
            missing(plan, 4, src, f"未转发，报告组缺失或无对应报告页 {key}")
            continue
        d["core"].append({k: v for k, v in row.items() if k != "报告组"})
        for item in row.get("检测项目", []):
            ref = item.get("来源页")
            if outside(ref, d["pages"]):
                missing(plan, 4, src, f"位置在组外，保留原文 {ref}")


_IDENTITY = ("文书ID", "文书编号", "对象标识", "规格型号", "等级", "材料特征")


def _record_data(frame, plan, records):
    for idx, row in enumerate(frame["记录试验参数"], 1):
        key = row.get("记录组")
        src = f"记录试验参数 {idx}"
        rec = records.get(key) if _id(key) else None
        if not rec:
            missing(plan, 3, src, f"无已确认记录页，未转发参数及关系 {key}")
            continue
        if row.get("未确认说明"):
            notes = row["未确认说明"]
            rec["remarks"].extend(notes if isinstance(notes, list) else [notes])
        # This is metadata, never the image allowlist. Do not rewrite it.
        refs = row.get("所属页", [])
        if not refs or any(p not in rec["pages"] for p in refs):
            missing(plan, 3, src, "所属页缺失或跨组，保留原声明，按文书身份实发图片")
        rec["params"].append(dict(
            所属页=refs, 记录文书=row.get("记录文书", ""), 样品名称=row.get("样品名称", ""),
            试验项目=row["试验项目"],
            **{k: row[k] for k in (*_IDENTITY, "独立核算需求") if k in row},
        ))
        rec["relations"].extend(row.get("报告关系", []))


def _legacy_selection(rel, unique, count, warn, legacy):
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
            if any(k in rel for k in ("适用项目", "相关项目ID", "关联范围")):
                whole, subset = _legacy_selection(rel, unique, len(ids), warn, legacy)
            else:
                # A current relation addresses the complete record. The reader
                # sees the stated use and scope and interprets each result.
                whole, subset = True, set()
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
    owners = {}
    for name, groups in (("报告", docs), ("记录", plan["records"])):
        for i, group in enumerate(groups, 1):
            for p in group["pages"]:
                label = f"{name}组{i}"
                owners[p] = "页" + p if p in owners else label
    evidence = {r["页ID"] for r in roles if r["状态"] == "框架原答"} | owners.keys()
    legacy = not any("审查归属" in r for r in frame["文书身份"]) and not any(
        "判定依据引用ID" in r for r in frame["报告核心数据"]
    ) and not any("规范引用ID" in p for r in frame["记录试验参数"] for p in r["试验项目"])
    _routes(plan, docs, evidence, owners, legacy)
    return roles, docs, {p: owners.get(p, "页" + p) for p in pages}


def _sent_pages(requests, batch, rec):
    """Reference images are allowed in the request but never own primary results."""
    sent = list(dict.fromkeys(
        p for r in requests
        if r["role"] == "技术" and r["batch"] == batch
        and (r.get("sentAt") or r.get("state") in ("已返回", "复用回执"))
        for p in r.get("images", [])
    ))
    primary = set(rec.get("primaryPages", rec["pages"]))
    if set(sent) - primary - set(rec.get("referencePages", [])):
        return []
    return [p for p in sent if p in primary]


def _document_index(rec, reports):
    """Index only declared document addresses, never project names or measured values."""
    info = defaultdict(list)
    pages = defaultdict(set)
    targets = defaultdict(set)
    scoped = any(_id(p.get("文书ID")) for p in rec["params"])
    for item in rec["params"]:
        key = item.get("文书ID") if scoped else None
        pages[key].update(item["所属页"])
        info[key].append({k: item[k] for k in (*_IDENTITY, "样品名称", "记录文书") if k in item})
    for rel in rec["relations"]:
        if isinstance(rel, dict) and rel.get("报告组") in reports:
            targets[rel.get("来源文书ID") if scoped else None].add(rel["报告组"])
    return scoped, info, pages, targets


def _qualified_refs(raw, owner):
    """Accept only explicit document/page addresses; don't scan readings for page numbers."""
    locations = raw.get("原件位置")
    if not _id(owner) or not isinstance(locations, list):
        return []
    refs = []
    for location in locations:
        match = isinstance(location, str) and re.match(
            re.escape(owner) + r"\s+(\d+\.\d+)(?=\s|$)", location)
        if not match:
            return []
        refs.append(match[1])
    return list(dict.fromkeys(refs))


def direct_issues(audit, report, cards):
    """Limit prior technical observations to addressed items on this report's records."""
    owners = {}
    for (batch, purpose, _), route in report["routes"].items():
        if purpose != "直接记录":
            continue
        rec = audit["modelRouting"]["records"][batch - 1]
        owner = route["relation"].get("来源文书ID")
        sent = set(_sent_pages(audit["requestStates"], batch, rec))
        for param in rec["params"]:
            if param.get("文书ID") != owner:
                continue
            for item in param["试验项目"]:
                key = item.get("项目ID")
                if _id(key) and (batch, key) in report["issueKeys"] and (
                    route["whole"] or key in route["selected"]
                ):
                    owners[batch, key] = (item.get("项目名称"), sent.intersection(param["所属页"]), owner)

    evidence = []
    for card in cards:
        raw = card["original"]
        key = raw.get("项目ID")
        batch = card["sourceBatch"]
        if not _id(key) or (batch, key) not in owners:
            continue
        name, pages, owner = owners[batch, key]
        refs = card["refs"] or _qualified_refs(raw, owner)
        if not refs or not pages.issuperset(refs):
            continue
        evidence.append(dict(编号=card["opinionId"], 检测项目=name, 来源页=refs, 问题描述=card["detail"]))
    return sorted(evidence, key=lambda row: row["编号"])


def calculation_issues(audit, cards, issues, comparison):
    """Link a cited calculation to existing observations. Never infer a verdict."""
    if not issues:
        return {}
    records = audit["modelRouting"]["records"]
    admitted = {x["编号"]: x["来源页"] for x in issues}
    by_item = defaultdict(list)
    for card in cards:
        if card["opinionId"] in admitted:
            rec = records[card["sourceBatch"] - 1]
            by_item[rec["id"], card["original"]["项目ID"]].append(card["opinionId"])

    links = {}
    for row in comparison["技术复算结果"]:
        key = row["记录组"], row.get("项目ID")
        pages = row["来源页"]
        links[row["复算引用"]] = [
            number for number in by_item.get(key, ())
            if set(admitted[number]).issubset(pages)
        ]
    return links


def payload(audit, d):
    plan = audit["modelRouting"]
    links = {"direct": [], "support": [], "uncertain": []}
    data = {"核算结果": []}
    reports = {doc["id"] for doc in plan["reports"]}
    # Bind only to actual requests and the supplied report address. A project
    # label determines the envelope, never whether a returned value survives.
    for i, rec in enumerate(plan["records"], 1):
        relations = [(purpose, j, route) for (batch, purpose, j), route in d["routes"].items()
                     if batch == i]
        # A joint technical call can read several documents belonging to
        # different reports. Only an explicit source ID can distinguish them.
        scoped, info, pages, targets = _document_index(rec, reports)
        sent = _sent_pages(audit["requestStates"], i, rec)
        for _, j, route in relations:
            key = route["relation"].get("来源文书ID") if scoped else None
            data.setdefault("关联说明", []).append(dict(route["relation"], 记录组=rec["id"],
                                                  关系序号=j, 记录信息=info.get(key, [])))
        if not sent:
            continue
        by_use = defaultdict(list)
        for row in audit["modelResults"]:
            if not isinstance(row, dict) or row.get("组") != i:
                continue
            source = row.get("来源文书ID")
            known = scoped and _id(source) and source in pages
            key = source if known else None
            if known and targets.get(key) and d["id"] not in targets[key]:
                continue
            if not known and targets and not relations:
                continue
            origin = [p for p in sent if p in pages[key]] if known else sent
            matches = defaultdict(list)
            for purpose, j, route in relations:
                if scoped and (not known or route["relation"].get("来源文书ID") != source):
                    continue
                if route["whole"] or row.get("项目ID") in route["selected"]:
                    matches[purpose].append(j)
            # Keep every declared use. A row without a matching address
            # travels separately, without inventing a direct or support link.
            for purpose, indices in (matches or {"未确认": []}).items():
                by_use[purpose, None if purpose == "直接记录" else key].append(dict(
                    {k: v for k, v in row.items() if k not in ("组", "来源页")},
                    记录组=rec["id"], 来源页=origin, 关系序号=indices,
                ))
        for (purpose, key), rows in by_use.items():
            link = {"直接记录": "direct", "支撑记录": "support", "未确认": "uncertain"}[purpose]
            if i not in links[link]:
                links[link].append(i)
            if purpose == "直接记录":
                data["核算结果"].extend(rows)
                continue
            field = "支撑资料" if purpose == "支撑记录" else "用途未确定的关联资料"
            packet = dict(记录组=rec["id"], 来源页=rows[0]["来源页"], 核算结果=rows)
            if key is not None:
                packet["来源文书ID"] = key
            if purpose == "未确认":
                relevant = [rel for rel in rec["relations"] if not scoped or (
                    isinstance(rel, dict) and (not key or rel.get("来源文书ID") == key)
                    and (rel.get("报告组") == d["id"] or rel.get("报告组") not in reports))]
                notes = [note for note in rec["remarks"] if not key or not isinstance(note, dict)
                         or note.get("文书ID") == key]
                packet.update(记录信息=info.get(key, []), 报告关系=relevant, 未确认说明=notes)
            data.setdefault(field, []).append(packet)
    return data, links
