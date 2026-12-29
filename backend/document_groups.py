"""Project explicit document references into the page-based review pipeline."""
from collections import defaultdict
import re


_ADDRESS = re.compile(
    r"(?:(?:page(?:\s*id)?|p|页(?:面)?(?:\s*id)?)\s*[:#-]?\s*)?"
    r"0*([1-9][0-9]*)\s*[.。]\s*0*([1-9][0-9]*)", re.I
)
_PAGE_FIELDS = {"页ID", "来源页", "依据页", "所属页", "关联页"}


_PAGE_CHARS = str.maketrans(
    {**{n: n - 0xFEE0 for n in range(0xFF01, 0xFF5F)}, **dict.fromkeys("–—‑", "-")}
)


def page_addresses(frame, allowed):
    """Resolve explicit file.page aliases only in the dispatch copy of stage ②."""
    def parts(label):
        match = _ADDRESS.fullmatch(label.translate(_PAGE_CHARS).strip())
        return match.groups() if match else None

    index = defaultdict(set)
    for label in allowed:
        key = parts(label)
        if key:
            index[key].add(label)

    def visit(value, field=""):
        if isinstance(value, list):
            return [visit(item, field) for item in value]
        if isinstance(value, dict):
            # These are open dictionaries of transcribed values, not addresses.
            if field in ("相关参数及条件", "其他重要信息"):
                return value
            return {k: visit(v, k) for k, v in value.items()}
        if field in _PAGE_FIELDS and isinstance(value, str) and value not in allowed:
            candidates = index.get(parts(value))
            if candidates and len(candidates) == 1:
                return next(iter(candidates))
        return value

    return visit(frame)


def project_frame(raw, allowed):
    """Keep the model receipt intact. Only follow addresses declared by the model."""
    docs = defaultdict(list)
    pages = defaultdict(list)
    for doc in raw["文书身份"]:
        if doc["文书ID"]:
            docs[doc["文书ID"]].append(doc)
        for loc in doc["组成页"]:
            if loc["页ID"] in allowed:
                pages[loc["页ID"]].append(doc)

    targets = defaultdict(list)
    roles = defaultdict(list)
    links = defaultdict(list)
    parameters = defaultdict(list)
    remarks = defaultdict(list)
    for item in raw["记录试验参数"]:
        parameters[item["文书ID"]].append(item)
    for group in raw["报告审查组"]:
        address = group["报告组"]
        for key in group["主审文书"]:
            targets[key].append(address)
            roles[key].append(dict(角色="报告", 组号=address))
        for item in group["关联记录"]:
            key = item["文书ID"]
            links[key].append(dict(item, 报告组=address, 来源文书ID=key))
    for item in raw["未确认关联"]:
        key = item["文书ID"]
        remarks[key].append(item)
        for dest in item["可能关联文书"]:
            for address in targets.get(dest, []):
                links[key].append(dict(报告组=address, 来源文书ID=key, 用途="未确认",
                                       说明=item["关系线索"], 依据页=item["依据页"]))
    records = []
    for group in raw["记录审查组"]:
        address = group["记录组"]
        for key in dict.fromkeys(group["主审文书"]):
            roles[key].append(dict(角色="记录", 组号=address))
            for doc in docs.get(key, []):
                own = [p["页ID"] for p in doc["组成页"] if p["页ID"] in allowed]
                for j, trial in enumerate(parameters.get(key) or [dict(试验项目=[])]):
                    records.append(dict(
                        trial, 记录组=address, 文书ID=key, 所属页=own,
                        记录文书=doc["文书名称"], 文书编号=doc["文书编号"],
                        对象标识=doc["对象标识"], 报告关系=links[key] if not j else [],
                        未确认说明=remarks.get(key, []),
                    ))
    identities = []
    batches = {}
    for page, entries in pages.items():
        for doc in entries:
            key = doc["文书ID"]
            group_roles = roles.get(key, [])
            identities.append(dict(
                页ID=page, 文书ID=key, 文书名称=doc["文书名称"], 文书编号=doc["文书编号"],
                文书类型=doc["文书类型"], 审查归属=group_roles,
                关联页=[p["页ID"] for p in doc["组成页"] if p["页ID"] != page],
            ))
            batches[page] = "文书 " + key if len(entries) == 1 and key else "页" + page
    frame = dict(文书身份=identities, 规范信息=raw["规范信息"], 报告核心数据=raw["报告核心数据"],
                 记录试验参数=records)
    return frame, batches


def attach(raw, plan, reports, allowed):
    """Reference images accompany a request, without granting ownership or forwarding recursively."""
    by_id = defaultdict(list)
    for doc in raw["文书身份"]:
        by_id[doc["文书ID"]].append(doc)
    report_ids = {k for g in raw["报告审查组"] for k in g["主审文书"]}
    report_pages = {p for d in reports for p in d["pages"]}
    for role, groups in (("记录", plan["records"]), ("报告", reports)):
        for dest in groups:
            primary, references, notes = [], [], []
            for group in raw[role + "审查组"]:
                if group[role + "组"] != dest["id"]:
                    continue
                for key in group["主审文书"]:
                    primary.extend(by_id.get(key, []))
                for item in group["参考文书"]:
                    for source in by_id.get(item["文书ID"], []):
                        if role == "记录" and (item["文书ID"] in report_ids or any(
                            loc["页ID"] in report_pages for loc in source["组成页"]
                        )):
                            continue
                        references.append(dict(item, 文书=source))
                if group.get("组合说明"):
                    notes.append(group["组合说明"])
            dest["context"] = dict(主审文书=primary, 参考文书=references, 组合说明=notes)
            dest["referencePages"] = list(dict.fromkeys(
                loc["页ID"] for item in references for loc in item["文书"]["组成页"]
                if loc["页ID"] in allowed and loc["页ID"] not in dest["pages"]
            ))
            if role == "报告":
                plan["reports"][dest["batch"] - 1].update(
                    context=dest["context"], referencePages=dest["referencePages"])


def packet(group, data):
    if "context" in group:
        return {"审查资料": group["context"], **data}
    return data


def images(group):
    return group["pages"] + group.get("referencePages", [])


def comparison_sources(audit, report, allowed):
    """Use declared document links even when the technical call returned no rows."""
    sources, originals = [], []
    for i, rec in enumerate(audit["modelRouting"]["records"], 1):
        members = defaultdict(list)
        for item in rec["params"]:
            key = item.get("文书ID") or None
            for page in item.get("所属页", []):
                if page in allowed and page in rec["pages"] and page not in members[key]:
                    members[key].append(page)
        receipt = audit["sectionOutputs"].get(f"技术-{i}", {})
        raw = receipt.get("原始填写", []) if isinstance(receipt, dict) else []
        for (batch, purpose, number), route in report["routes"].items():
            if batch != i:
                continue
            key = route["relation"].get("来源文书ID") or None
            pages = members.get(key, [])
            # A legacy relation can refer to a single unnamed record group.
            if not pages or (not key and len(members) != 1):
                continue
            fields = []
            for row in raw if isinstance(raw, list) else ():
                owner = row.get("来源文书ID") if isinstance(row, dict) else None
                if (owner and owner == key) or (not owner and len(members) == 1):
                    fields.append(row)
            sources.append(dict(记录组=rec["id"], 来源文书ID=key or "", 用途=purpose,
                                关系序号=number, 来源页=pages, 原始填写=fields))
            if purpose == "直接记录":
                originals.extend(pages)
    return sources, list(dict.fromkeys(originals))


def comparison_packet(data, refs=None):
    """Keep original values separate from calculation notes and final results."""
    if refs is None:
        refs = {}

    def split(rows):
        raw, final, notes = [], [], []
        for number, row in enumerate(rows, 1):
            identity = {k: v for k, v in row.items()
                        if k not in ("核算说明", "记录表原值", "复算结果")}
            raw.append(dict(identity, 行号=number, 记录表原值=row.get("记录表原值", "")))
            if row.get("核算说明"):
                notes.append(dict(行号=number, 核算说明=row["核算说明"]))
            if row.get("复算结果"):
                ref = f"C{len(refs) + 1}"
                refs[ref] = row["复算结果"]
                final.append(dict(
                    identity, 行号=number, 复算引用=ref, 复算结果=refs[ref],
                    同行记录=dict(记录表原值=row.get("记录表原值", ""), 核算说明=row.get("核算说明", "")),
                ))
        return dict(核算结果=raw, 技术复算结果=final, 技术核算说明=notes)

    result = dict(data, **split(data["核算结果"]))
    for key in ("支撑资料", "用途未确定的关联资料"):
        if key in data:
            result[key] = [dict(item, **split(item["核算结果"])) for item in data[key]]
    return result


def resolve_calculations(row, refs):
    """Dereference only the model's selections within this report packet."""
    return "\n".join(refs.get(key, "") for key in row.get("复算引用", []))
