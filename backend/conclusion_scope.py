"""Project only traceable facts to a report's text-only conclusion."""
import re
from collections import defaultdict


def page_targets(docs, records):
    targets = defaultdict(set)
    for doc in docs:
        for page in doc["pages"]:
            targets[page].add(doc["batch"])
    for i, pages in enumerate(records, 1):
        routes = [(doc["batch"], route["whole"]) for doc in docs
                  for (idx, _, _), route in doc["routes"].items() if idx == i]
        owners = {batch for batch, _ in routes}
        if len(owners) == 1 and any(whole for _, whole in routes):
            for page in pages:
                targets[page].update(owners)
    return targets


def owner(positions, targets):
    if isinstance(positions, str):
        positions = [positions]
    owners = set()
    for pos in positions or []:
        ids = re.findall(r"(?<![\d.])\d+\.\d+(?![\d.])", pos)
        if not ids or any(len(targets.get(p, ())) != 1 for p in ids):
            return None
        for page in ids:
            owners.update(targets[page])
    return next(iter(owners)) if len(owners) == 1 else None


def _compact(value):
    return "".join((value or "").split()).casefold()


def _same(value, unit, source):
    return bool(_compact(value)) and _compact(source) in {
        _compact(value), _compact(value + unit)
    }


def facts(doc, rows, direct, reject):
    fields = {"报告原值": "报告实测值", "记录原值": "记录原值", "复算值": "复算结果"}
    samples = {x["样品名称"].strip() for x in doc["core"] if x["样品名称"].strip()}
    for row in rows:
        for fact in row["明确不符合事实"]:
            source = fact["值来源"]
            value, unit = fact["值"], fact["单位"]
            if (source not in fields or not row["检测项目"].strip()
                    or not all(fact[k].strip() for k in ("位置", "适用要求", "依据来源", "值"))
                    or (samples and fact["样品"].strip() not in samples)
                    or not _same(value, unit, row[fields[source]])):
                reject("不符合事实的对象、值或依据未确认")
                continue
            pages = set(doc["pages"])
            if source != "报告原值":
                field = "记录表原值" if source == "记录原值" else "复算结果"
                matches = [r for r in direct if _same(value, unit, r.get(field))
                           and _compact(r.get("试验项目")) == _compact(row["检测项目"])
                           and _compact(r.get("子项名称")) == _compact(row["子项名称"])]
                if len(matches) != 1:
                    reject("不符合事实未匹配唯一直接记录")
                    continue
                pages.update(matches[0].get("来源页", []))
            refs = set(re.findall(r"(?<![\d.])\d+\.\d+(?![\d.])", fact["位置"]))
            if refs - pages:
                reject("不符合事实位置越组")
                continue
            yield dict(fact, 报告组=doc["id"], 检测项目=row["检测项目"], 子项名称=row["子项名称"])
