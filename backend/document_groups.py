"""Project explicit document references into the page-based review pipeline."""
from collections import defaultdict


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
