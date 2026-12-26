"""Project explicit model addresses onto authorized transport packets, once."""

import re
from collections import Counter


def ledger():
    return dict(schema=1, reports=[], records=[], notes=[])


def missing(plan, n, source, reason):
    plan["notes"].append(dict(section=n, source=source, reason=reason))


def outside(value, allowed):
    # Only a complete physical address, never a number embedded in prose.
    addresses = re.split(r"[,，、;；]", value)
    return any(
        re.fullmatch(r"(?:页ID\s*)?\d+\.\d+", token.strip())
        and token.strip().removeprefix("页ID").strip() not in allowed
        for token in addresses
    )


def assemble(frame, plan, pages):
    reports, records, roles = {}, {}, []

    def record(key):
        return records.setdefault(
            key, dict(id=key, pages=[], relations=[], params=[], remarks=[])
        )

    for k, row in enumerate(frame["文书身份"], 1):
        p = row["页ID"]
        if p not in pages:
            missing(plan, 2, f"文书身份 {k}", "页ID不在框架输入范围 " + p)
            continue
        roles.append(dict(页ID=p, 采用角色=row["文书类型"], 状态="框架原答"))
        r, t = row["报告组"], row["记录组"]
        if r.strip():
            d = reports.setdefault(
                r, dict(id=r, pages=[], core=[], summary=[], direct=[], support=[])
            )
            if p not in d["pages"]:
                d["pages"].append(p)
        if t.strip() and p not in record(t)["pages"]:
            record(t)["pages"].append(p)
    for name, field, n in (("报告核心数据", "core", 4), ("报告总结论", "summary", 5)):
        for idx, row in enumerate(frame[name], 1):
            src = f"{name} {idx}"
            d = reports.get(row["报告组"])
            if not d:
                missing(
                    plan, n, src, "未转发，报告组缺失或无对应报告页 " + row["报告组"]
                )
                continue
            obj = {k: v for k, v in row.items() if k != "报告组"}
            if field == "core":
                obj["检测项目"] = []
                for j, x in enumerate(row["检测项目"], 1):
                    if outside(x["来源页"], pages):
                        missing(
                            plan,
                            n,
                            f"{src} 项目 {j}",
                            "来源页不在框架输入范围 " + x["来源页"],
                        )
                    else:
                        obj["检测项目"].append(x)
            elif outside(row["原件位置"], pages):
                missing(plan, n, src, "原件位置不在框架输入范围 " + row["原件位置"])
                continue
            d[field].append(obj)
    for idx, row in enumerate(frame["记录试验参数"], 1):
        key = row["记录组"]
        src = f"记录试验参数 {idx}"
        if not key.strip():
            missing(plan, 3, src, "缺记录组，参数未转发")
            continue
        rec = record(key)
        refs = row["所属页"]
        for p in refs:
            if p in pages and p not in rec["pages"]:
                rec["pages"].append(p)
        if row["未确认说明"]:
            rec["remarks"].append(row["未确认说明"])
        if any(outside(p, pages) for p in refs):
            missing(plan, 3, src, "参数包含输入范围外来源，未转发该参数及关系")
            continue
        rec["params"].append(
            {
                k: v
                for k, v in row.items()
                if k not in ("记录组", "报告关系", "未确认说明")
            }
        )
        rec["relations"].extend(row["报告关系"])
    for kind, groups, n in (("报告", reports, 4), ("记录", records, 3)):
        addressed = {p for g in groups.values() for p in g["pages"]}
        for row in roles:
            if row["采用角色"] == kind and row["页ID"] not in addressed:
                missing(
                    plan,
                    n,
                    row["页ID"],
                    "框架标为" + kind + "但未给出对应组号，未单独派发",
                )
    plan["reports"] = list(reports.values())
    plan["records"] = [x for x in records.values() if x["pages"]]
    docs = [dict(d, routes={}, issueKeys=set()) for d in plan["reports"]]
    targets = {d["id"]: d for d in docs}
    owners = {p: [] for p in pages}
    for i, d in enumerate(docs, 1):
        d["batch"] = i
        for p in d["pages"]:
            owners[p].append(f"报告组{i}")
    for t, rec in records.items():
        if not rec["pages"]:
            missing(plan, 3, t, "记录组无可发送的物理页")
    for i, rec in enumerate(plan["records"], 1):
        for p in rec["pages"]:
            owners[p].append(f"记录组{i}")
        ids = Counter(x["项目ID"] for b in rec["params"] for x in b["试验项目"])
        unique = {k for k, count in ids.items() if k.strip() and count == 1}
        for j, rel in enumerate(rec["relations"], 1):
            src = f"记录组 {rec['id']} 关系 {j}"
            if rel["用途"] in ("归属不明", "独立记录"):
                continue
            d = targets.get(rel["报告组"])
            if not d or rel["用途"] not in ("直接记录", "支撑记录"):
                missing(plan, 4, src, "关系目标组或用途无效 " + rel["报告组"])
                continue
            if any(outside(p, pages) for p in rel["依据页"]):
                missing(plan, 4, src, "关系依据页超出输入范围")
                continue
            chosen = rel["相关项目ID"]
            subset = unique.intersection(chosen)
            for k in sorted(set(chosen) - subset):
                missing(plan, 4, src, "相关项目ID缺失、重复或不存在 " + k)
            if chosen and not subset:
                continue
            # One destination per wire reference. Take the union before walking
            # receipt rows so different specimens never collapse by value.
            purpose = rel["用途"]
            reference = (
                (rel["说明"], tuple(sorted(set(rel["依据页"]))))
                if purpose == "支撑记录"
                else ()
            )
            route = d["routes"].setdefault(
                (i, purpose, reference),
                dict(
                    relation=rel, source=src, valid=unique, whole=False, selected=set()
                ),
            )
            route["whole"] |= not chosen
            route["selected"].update(subset)
            d["issueKeys"].update((i, k) for k in (subset if chosen else unique))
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
    batches = {
        p: tuple(keys) if len(keys) > 1 else keys[0] if keys else "页" + p
        for p, keys in owners.items()
    }
    return roles, docs, batches


def payload(audit, d):
    plan = audit["modelRouting"]
    allowed = {
        p
        for r in audit["requestStates"]
        if r["role"] == "框架"
        for p in r.get("images", [])
    }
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
        rows = []
        found = set()
        for j, v in enumerate((x for x in audit["modelResults"] if x["组"] == i), 1):
            k = v["项目ID"]
            if not route["whole"] and k not in subset:
                if k not in route["valid"]:
                    missing(plan, 4, f"{src} 回执 {j}", "不能按项目ID转发 " + k)
                continue
            if outside(v["原件位置"], allowed):
                missing(plan, 4, f"{src} 回执 {j}", "来源不在授权范围 " + v["原件位置"])
                continue
            found.add(k)
            row = {
                f: v[f]
                for f in ("试验项目", "子项名称", "记录表原值", "原值状态", "复算结果")
            }
            if purpose == "支撑记录":
                row["项目ID"] = k
            rows.append(row)
        for k in sorted(subset - found):
            missing(plan, 4, src, "未取得可转发核算结果 " + k)
        if not rows:
            continue
        if purpose == "直接记录":
            direct.extend(rows)
            links["direct"].append(i)
        else:
            support.append(
                dict(
                    记录组=rec["id"],
                    用途=rel["说明"],
                    来源页=sent,
                    关系依据页=rel["依据页"],
                    核算结果=rows,
                )
            )
            links["support"].append(i)
    data = dict(核算结果=direct)
    if support:
        data["支撑资料"] = support
    return data, links
