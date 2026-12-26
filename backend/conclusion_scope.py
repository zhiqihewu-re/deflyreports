"""Address report text without re-evaluating the model’s decisions."""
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
    """Legacy addresses only. Numeric values inside prose are never addresses."""
    if isinstance(positions, str):
        positions = [positions]
    batches = set()
    for page in positions or []:
        if not isinstance(page, str) or len(targets.get(page, ())) != 1:
            return None
        batches.update(targets[page])
    return next(iter(batches)) if len(batches) == 1 else None


def reports(original, docs):
    """① may identify several reports independently of extraction."""
    pages = original.get("关联报告页")
    if not isinstance(pages, list) or not pages:
        return set()
    if pages == ["全卷"]:
        return {doc["batch"] for doc in docs}
    if "全卷" in pages:
        return set()
    result = set()
    for page in pages:
        targets = [doc["batch"] for doc in docs if page in doc["pages"]]
        if len(targets) == 1:
            result.add(targets[0])
    return result


def includes(doc, address):
    """Group-wide statements need explicit whole-group scope."""
    i, project = address
    return any(
        idx == i and (route["whole"] or
                      (isinstance(project, str) and project in route["selected"]))
        for (idx, _, _), route in doc["routes"].items()
    )


def facts(doc, rows, direct, reject):
    """Forward each explicit fact with the containing row, never as a new issue."""
    for row in rows:
        context = {k: v for k, v in row.items() if k != "明确不符合事实"}
        for fact in row.get("明确不符合事实", []):
            yield dict(fact, 报告组=doc["id"], 检测项目=row.get("检测项目", ""),
                       子项名称=row.get("子项名称", ""), 对应审查行=context)
