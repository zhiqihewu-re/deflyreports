"""Address report text without re-evaluating the model’s decisions."""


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
