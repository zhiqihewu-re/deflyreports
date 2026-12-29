"""Prepare a lookup copy of a projected frame without changing the archived receipt."""

import re
from collections import Counter, defaultdict
from copy import deepcopy

from .model_dispatch import ownership, _id

PROJECT_DRAWING = "项目图纸，不作规范版本核查"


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


def _shared_citation(row, groups):
    """Accept a repeated printed code only at its explicitly named sources."""
    from .standards import CODE, norm, retrieval_codes

    code = row.get("规范编号")
    if not _id(code):
        return False
    code = norm(code)
    return (all(role in ("报告", "记录") for role, _ in groups)
            and CODE.fullmatch(code)
            and re.search(r"(?<=\d)-\d{4}$", code)
            and retrieval_codes(row.get("引用原文")) == [code])


def _standards(info, owners, gaps):
    dates = []
    for row in info.get("试验日期", []):
        p = row.get("来源页")
        if not isinstance(p, str) or p not in owners:
            gaps.append(f"试验日期来源页无效 {p!r}")
            continue
        if "适用层级" not in row:
            dates.append(row)
            continue
        level, obj = row.get("适用层级"), row.get("适用对象原文", "")
        if not ((level == "整份文书" and not obj) or
                (level == "特定对象" and (_id(obj) or _id(row.get("适用项目")))) or level == "未确认"):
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
        if isinstance(row.get("用途"), str) or "用途" not in row:
            # A/B citations use one role and may list several source groups.
            if not _id(key):
                kept.append(row)
                continue
            uses = [row.get("用途", "")]
        else:
            uses = _ids(row.get("用途"), label + " 用途", gaps)
        valid = [u for u in uses if u in ("方法", "判定", "检测依据用途未明", "其他", "未确认")]
        if not valid or valid != uses:
            gaps.append(label + " 用途缺失或不合法")
        row["用途"] = "、".join(uses)
        pages = _ids(row.get("来源页"), label + " 来源页", gaps)
        groups = {owners.get(p) for p in pages}
        if not pages or None in groups or (len(groups) > 1 and not _shared_citation(row, groups)):
            kept.append(row)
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
        # resolve() already partitions rows by source document and date.
        # Keep the receipt ID intact, and bind it only in explicitly cited groups.
        index[key] = (groups, [p.get("规范编号") or text for p in parts])
    info["规范号"] = kept
    return index


def _resolve(row, owner, index, gaps):
    report = owner[0] == "报告"
    source, target = ("判定依据引用ID", "判定依据") if report else ("规范引用ID", "引用规范")
    if source not in row:
        return
    label = f"{owner[0]}组 {owner[1]} {row.get('项目ID', '')} {source}"
    ids = _ids(row.get(source), label, gaps)
    row[target] = []
    for key in ids:
        if key not in index or owner not in index[key][0]:
            gaps.append(f"{label} 无效或跨组 {key}")
            continue
        _, texts = index[key]
        for text in texts:
            if text not in row[target]:
                row[target].append(text)


def normalize(frame, allowed_pages=None):
    """Use original group IDs and page metadata; enrich only the lookup fields."""
    result = deepcopy(frame)
    gaps = []
    rows = result.get("文书身份", [])
    owners = ownership(rows, allowed_pages, lambda p, msg: gaps.append(f"{p} {msg}"))
    for row in rows:
        p = row.get("页ID")
        for linked in _ids(row.get("关联页", []), f"{p} 关联页", gaps):
            if linked not in owners:
                gaps.append(f"{p} 关联页包含无效页 {linked}")
    index = _standards(result.setdefault("规范信息", {}), owners, gaps)
    for row in result.get("报告核心数据", []):
        _resolve(row, ("报告", row.get("报告组")), index, gaps)
    projects = defaultdict(Counter)
    for row in result.get("记录试验参数", []):
        group = row.get("记录组")
        if not _id(group):
            gaps.append("记录组号缺失")
            continue
        for item in row.get("试验项目", []):
            key = item.get("项目ID")
            if _id(key):
                projects[group][key] += 1
            if not _id(key) or projects[group][key] > 1:
                gaps.append(f"记录组 {group} 项目ID缺失或重复 {key!r}")
            _resolve(item, ("记录", group), index, gaps)
    return result, gaps
