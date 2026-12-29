"""Bounded report-side cross-checks from previously retrieved method text."""

FIELD = "检测依据候选原文（非判定依据）"
MAX_CHARS = 6000


def _methods(audit, doc, pages):
    """Only an explicit, date-verified, whole-document citation in this edition."""
    rows = [r for r in audit["standardRows"] if r["批次"] == "文书 " + doc]
    if any("判定" in r.get("用途", "") for r in rows):
        return {}
    return {
        r["规范编号"]: r for r in rows
        if r.get("用途") == "方法" and r.get("引用ID")
        and r.get("来源页") and set(r["来源页"]).issubset(pages)
        and not r.get("适用范围") and not r.get("适用对象原文")
        and r.get("核查结果") == "符合" and r.get("候选来源") == "原引版本"
        and r.get("检索适用规范号") == r.get("规范编号") and r.get("规范编号")
    }


def _measures(rec, projects, ref):
    # Only readings independently named on the linked record and report.
    for item in rec["params"]:
        for trial in item["试验项目"]:
            if ref not in trial.get("规范引用ID", []):
                continue
            for project in projects:
                if not trial.get("项目名称") or trial["项目名称"] != project.get("项目名称"):
                    continue
                for name in trial.get("测定子项", []):
                    if len(name) >= 2 and name in project.get("子项名称", ""):
                        yield name


def method_candidates(audit, report):
    """Never populate 判定资料, the applicability ledger or the standards lookup."""
    owners = report.get("context", {}).get("主审文书", [])
    if report.get("material") or len(owners) != 1 or len(report["core"]) != 1:
        return {}
    core, owner = report["core"][0], owners[0].get("文书ID")
    projects = core.get("检测项目", [])
    sample = core.get("样品名称", "").strip()
    if (not owner or len(sample) < 2 or core.get("判定依据") or core.get("判定依据引用ID")
            or any(p.get("判定依据引用ID") for p in projects)):
        return {}
    cited = _methods(audit, owner, report["pages"])
    # A method standard merely mentioning the material is insufficient.
    # Require the complete product name in its verified catalog title.
    codes = {code for code, row in cited.items() if sample in row.get("目录题名", "")}
    if not codes:
        return {}

    records = audit["modelRouting"]["records"]
    groups = {s["组"]: s["资料"] for s in audit["sources"] if s["板块"] == 3}
    candidates, seen = [], set()
    remaining = MAX_CHARS
    for (batch, use, _), route in report["routes"].items():
        if use != "直接记录" or not route["whole"]:
            continue
        doc = route["relation"].get("来源文书ID")
        pages = route["relation"].get("依据页", [])
        rec = records[batch - 1]
        if (not doc or {p.get("文书ID") for p in rec["params"]} != {doc}
                or not pages or not set(pages).issubset(rec["pages"])):
            continue
        methods = _methods(audit, doc, rec["pages"])
        for entry in groups.get(batch, []):
            code = entry["标准号"]
            if code not in codes or code not in methods:
                continue
            ref = methods[code]["引用ID"]
            if not any(n.get("引用ID") == ref and n.get("批次") == "文书 " + doc
                       and n.get("来源") == "原引版本" for n in entry.get("检索依据", [])):
                continue
            terms = set(_measures(rec, projects, ref))
            # Only complete tables from the source text; no generated
            # calculation summaries, extracted single rows or chopped cells.
            fragments = []
            for frag in entry["原文片段"]:
                body, source = frag["原文"], frag["出处"]
                if (not source or (code, source) in seen or body.lstrip().startswith(("{", "["))
                        or "<table" not in body or body.count("<table") != body.count("</table>")
                        or not any(term in body for term in terms)):
                    continue
                if len(body) + len(source) > remaining:
                    continue
                seen.add((code, source))
                remaining -= len(body) + len(source)
                fragments.append(dict(出处=source, 原文=body))
            if fragments:
                candidates.append(dict(标准号=code, 报告引用ID=cited[code]["引用ID"],
                                       记录引用ID=ref, 记录文书ID=doc, 原文片段=fragments))
    return {FIELD: candidates} if candidates else {}
