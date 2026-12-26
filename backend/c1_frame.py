"""Validate a projected C1 frame without changing the archived receipt."""

import re
from collections import Counter, defaultdict
from copy import deepcopy

from .model_dispatch import _role, outside


def _id(value):
    return isinstance(value, str) and value.strip() not in ("", "[]")


def _ids(values, label, gaps):
    if not isinstance(values, list):
        gaps.append(f"{label}不是数组")
        return []
    seen = {}
    for value in values:
        if not _id(value) or value in seen:
            gaps.append(f"{label}为空、格式错误或重复 {value!r}")
        else:
            seen[value] = None
    return list(seen)


def _owners(rows, gaps, allowed_pages):
    claims = defaultdict(set)
    for row in rows:
        page = row.get("页ID")
        if not isinstance(page, str) or not re.fullmatch(r"[1-9]\d*\.[1-9]\d*", page):
            gaps.append(f"文书身份页ID无效 {page!r}")
            continue
        declared = allowed_pages.get(page) if isinstance(allowed_pages, dict) else ""
        role = _role(row, declared or "")
        key = row.get(role + "组")
        assigned = [r for r in ("报告", "记录") if row.get(r + "组")]
        if not role and not assigned:
            claims[page].add(("页", page))
        elif role and assigned == [role] and _id(key):
            claims[page].add((role, key))
        else:
            claims[page].add(None)

    owners = {}
    for p, options in claims.items():
        if len(options) == 1 and None not in options:
            owners[p] = next(iter(options))
        else:
            gaps.append(f"{p} 文书角色或组号冲突，隔离该页")
    for row in rows:
        p = row.get("页ID")
        if p not in owners:
            row["报告组"] = row["记录组"] = ""
        linked = _ids(row.get("关联页", []), f"{p} 关联页", gaps)
        row["关联页"] = [q for q in linked if q in owners]
        if linked != row["关联页"]:
            gaps.append(f"{p} 关联页包含无效页")
    return owners


def _citation_parts(row):
    """Split only fully recognizable, explicitly separated codes in one cell."""
    from .standards import CODE, norm

    raw = row.get("规范编号") or ""
    title = (row.get("题名") or "").strip()
    if title and raw.startswith(f"《{title}》"):
        code = raw[len(title) + 2:].strip()
        if CODE.fullmatch(norm(code)):
            return [dict(row, 规范编号=code)]
    parts = re.split(r"\s*[、,，;；\n]\s*", raw)
    if (not title and len(parts) > 1 and
            all(CODE.fullmatch(norm(k).removesuffix("-")) for k in parts)):
        return [dict(row, 规范编号=k) for k in parts]
    return [row]


def _standards(info, owners, gaps):
    dates = []
    for row in info.get("试验日期", []):
        p = row.get("来源页")
        if not isinstance(p, str) or p not in owners:
            gaps.append(f"试验日期来源页无效 {p!r}")
            continue
        level, obj = row.get("适用层级"), row.get("适用对象原文", "")
        if not ((level == "整份文书" and not obj) or
                (level == "特定对象" and _id(obj)) or level == "未确认"):
            gaps.append(f"{p} 日期适用层级与对象不符，仅保留本页线索")
            level = row["适用层级"] = "未确认"
        row["适用范围"] = obj if level == "特定对象" else ""
        row["起止日期原文"] = row.get("日期原文", "")
        dates.append(row)
    info["试验日期"] = dates

    rows = info.get("规范号", [])
    counts = Counter(row["引用ID"] for row in rows if _id(row.get("引用ID")))
    index = {}
    kept = []
    for i, row in enumerate(rows, 1):
        key = row.get("引用ID")
        label = f"规范号 {i} 引用ID {key!r}"
        uses = _ids(row.get("用途"), label + " 用途", gaps)
        valid = [u for u in uses if u in ("方法", "判定", "检测依据用途未明", "其他", "未确认")]
        if not valid or valid != uses:
            gaps.append(label + " 用途缺失或不合法")
        row["用途"] = "、".join(valid)
        pages = _ids(row.get("来源页"), label + " 来源页", gaps)
        groups = {owners.get(p) for p in pages}
        if not pages or len(groups) != 1 or None in groups:
            gaps.append(label + " 来源页缺失、无效或跨组")
            continue
        row["来源页"] = pages
        parts = _citation_parts(row)
        kept.extend(parts)
        if not _id(key) or counts[key] != 1:
            gaps.append(label + " 缺失或重复，不作项目引用")
            continue
        # A single printed cell may cite multiple standards. Do not attach
        # the whole quotation, a catalog title or a replacement edition.
        text = row.get("规范编号")
        if not _id(text):
            text = row.get("题名")
        if not _id(text):
            gaps.append(label + " 编号与题名均缺失")
            continue
        index[key] = (groups.pop(), set(valid), [p.get("规范编号") or text for p in parts])
    info["规范号"] = kept
    return index


def _resolve(row, owner, index, gaps):
    report = owner[0] == "报告"
    source, target = ("判定依据引用ID", "判定依据") if report else ("规范引用ID", "引用规范")
    allowed = {"判定"} if report else {"方法", "判定", "检测依据用途未明"}
    label = f"{owner[0]}组 {owner[1]} {row.get('项目ID', '')} {source}"
    ids = _ids(row.get(source), label, gaps)
    row[source], row[target] = [], []
    for key in ids:
        if key not in index or index[key][0] != owner:
            gaps.append(f"{label} 无效或跨组 {key}")
            continue
        _, uses, texts = index[key]
        if not uses & allowed:
            gaps.append(f"{label} 用途不符 {key}")
            continue
        row[source].append(key)
        for text in texts:
            if text not in row[target]:
                row[target].append(text)


def _relations(row, owner, projects, owners, groups, gaps):
    accepted = []
    known = [k for k, count in projects.items() if count == 1 and _id(k)]
    for n, rel in enumerate(row.get("报告关系", []), 1):
        target = rel.get("报告组")
        scope = rel.get("关联范围")
        purpose = rel.get("用途")
        note = rel.get("说明", "")
        label = f"记录组 {owner[1]} 关系 {n} 报告组 {target}"
        if scope == "未确认":
            msg = f"{label} 关联范围未确认，依据页 {rel.get('依据页', [])} {note}"
            if rel.get("相关项目ID") != []:
                msg += "，忽略不合规的相关项目ID"
            gaps.append(msg)
            row["未确认说明"] = "\n".join(filter(None, [row.get("未确认说明"), msg]))
            continue
        report = ("报告", target)
        if not _id(target) or report not in groups or purpose not in ("直接记录", "支撑记录"):
            gaps.append(label + " 目标或用途无效")
            continue
        if purpose == "支撑记录" and not _id(note):
            gaps.append(label + " 缺少支撑说明")
            continue
        pages = _ids(rel.get("依据页"), label + " 依据页", gaps)
        if not pages or any(owners.get(p) not in (owner, report, ("页", p)) for p in pages):
            gaps.append(label + " 依据页缺失、无效或跨组")
            continue
        rel["依据页"] = pages
        chosen = rel.get("相关项目ID")
        # Some replies enumerate every ID even with explicit whole-group scope.
        # Accept only an exact bijection. Never widen a subset or a duplicate.
        if (scope == "全组" and isinstance(chosen, list) and chosen
                and all(_id(k) for k in chosen)
                and len(chosen) == len(known) == sum(projects.values())
                and set(chosen) == set(known)):
            chosen = rel["相关项目ID"] = []
        if scope == "全组" and chosen == []:
            if not known:
                gaps.append(label + " 全组无可识别项目")
                continue
            if len(known) != sum(projects.values()):
                rel["关联范围"], rel["相关项目ID"] = "部分", known
                gaps.append(label + " 全组含歧义项目，仅保留唯一项目")
        elif scope == "部分":
            ids = _ids(chosen, label + " 相关项目ID", gaps)
            subset = [k for k in ids if k in known]
            if not subset or subset != ids:
                gaps.append(label + " 部分项目ID缺失、重复或不存在")
            if not subset:
                continue
            rel["相关项目ID"] = subset
        else:
            gaps.append(label + " 关联范围无效或与项目列表冲突")
            continue
        accepted.append(rel)
    row["报告关系"] = accepted


def normalize(frame, allowed_pages=None):
    """Return a routing copy and local gaps. Input has C1 field types, not B."""
    result = deepcopy(frame)
    gaps = []
    rows = result.get("文书身份", [])
    if allowed_pages is not None:
        kept = []
        for row in rows:
            p = row.get("页ID")
            if not isinstance(p, str) or p not in allowed_pages:
                gaps.append(f"文书身份页ID不在输入范围 {p!r}")
            else:
                kept.append(row)
        result["文书身份"] = rows = kept
    owners = _owners(rows, gaps, allowed_pages)
    groups = set(owners.values())
    index = _standards(result.setdefault("规范信息", {}), owners, gaps)

    for field in ("报告核心数据", "报告总结论"):
        kept = []
        for row in result.get(field, []):
            owner = ("报告", row.get("报告组"))
            if owner not in groups:
                gaps.append(f"{field} 无对应报告组 {owner[1]}")
                continue
            pages = {p for p, doc in owners.items() if doc == owner}
            if field == "报告核心数据":
                _resolve(row, owner, index, gaps)
                items = row.get("检测项目", [])
                row["检测项目"] = [x for x in items if x.get("来源页") in pages]
                if len(items) != len(row["检测项目"]):
                    gaps.append(f"报告组 {owner[1]} 检测项目来源页无效")
                    if not row["检测项目"]:
                        continue
            elif outside(row.get("原件位置"), pages) or any(
                p not in pages for p in re.findall(
                    r"页\s*[:：]?\s*(\d+\.\d+)(?![\d.])", row.get("原件位置", "")
                )
            ):
                gaps.append(f"报告组 {owner[1]} 总结论位置跨组")
                continue
            kept.append(row)
        result[field] = kept

    records = []
    projects = defaultdict(Counter)
    for row in result.get("记录试验参数", []):
        owner = ("记录", row.get("记录组"))
        label = f"记录组 {owner[1]}"
        pages = _ids(row.get("所属页"), label + " 所属页", gaps)
        local = [p for p in pages if owners.get(p) == owner]
        if not local or local != pages:
            gaps.append(label + " 所属页缺失、无效或跨组")
        if not local:
            continue
        row["所属页"] = local
        records.append(row)
        for item in row.get("试验项目", []):
            key = item.get("项目ID")
            if not _id(key):
                key = item["项目ID"] = ""
            projects[owner][key] += 1
            if not key or projects[owner][key] > 1:
                gaps.append(f"{label} 项目ID缺失或重复 {key!r}")
            _resolve(item, owner, index, gaps)
    result["记录试验参数"] = records
    for row in records:
        owner = ("记录", row["记录组"])
        _relations(row, owner, projects[owner], owners, groups, gaps)
    return result, gaps
