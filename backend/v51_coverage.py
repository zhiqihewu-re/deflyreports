"""Read-only delivery projection. Called only AFTER run_review has returned."""

import json
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256

from .v5_review import SECTIONS


def stable(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


ROLES = {"通用": 1, "框架": 2, "规范号": 2, "技术": 3, "核心": 4, "结论": 5}
FAILED = "覆盖核对未完成，请核对原始交付结果"


def note(output, n, key, msg):
    section = output["sections"][n - 1] if n else None
    if section:
        section["gaps" if key == "pending" else key].append(msg)
    output[key].append((section["section"] if section else "分级") + " · " + msg)


def base(a):
    sections = [
        {
            "section": s["section"],
            "count": s["count"],
            "state": "未开展",
            "gaps": [],
            "warnings": [],
            "reviewed": [],
        }
        for s in a["sections"]
    ]
    return {
        "schema": 2,
        "status": "ok",
        "execution": "已完成",
        "sections": sections,
        "items": [],
        "reviewed": [],
        "pending": [],
        "warnings": [],
        "excluded": [],
    }


def execution(a, pages, estimate):
    out = base(a)
    only = a["generalOnly"]
    selected = set(
        estimate["pages"] if "pages" in estimate else estimate["imageScopes"]["通用"]
    )
    roles = {
        f"{p['file'] + 1}.{p['page']}": p.get("declaredRole") or p.get("role")
        for p in pages
    }
    outside = roles.keys() - selected
    out["excluded"] = sorted(outside)
    if only:
        out["excluded"].append("专业审查（板块②至⑤）")
    failures = set()
    completed = {(r["role"], r["batch"]) for r in a["completed"]}
    requests = defaultdict(list)
    for r in a["requestStates"]:
        requests[r["role"], r["batch"]].append(r)
    expected = {("通用", 1): selected}
    supplements = {}
    if not only:
        expected["框架", 1] = selected
        plan = a["modelRouting"]
        for role, key in (("技术", "records"), ("核心", "reports")):
            for i, row in enumerate(plan[key], 1):
                # A referenced page is an expected image in this request. It
                # does not become a primary owner for dates or result sources.
                expected[role, i] = set(row["pages"]).union(row.get("referencePages", []))
        for tech in a.get("technicalGroups", []):
            extra, owner = tech.get("补充批次"), tech.get("组")
            if extra and ("技术", owner) in expected and ("技术", extra) not in expected:
                expected["技术", extra] = expected["技术", owner]
                supplements[extra] = owner
        for row in plan["notes"]:
            note(out, row["section"], "pending", row["source"] + " · " + row["reason"])
        for i in range(1, a["conclusionBatches"] + 1):
            expected["结论", i] = set()
    if a.get("classificationRequested", a["classificationStatus"] != "无正式问题，未派发"):
        expected["分级", 1] = set()
    for key in requests.keys() | completed:
        expected.setdefault(key, set())
    for (role, i), targets in sorted(expected.items()):
        n = ROLES.get(role, 0)
        group = (
            {"技术": "记录组", "核心": "报告组"}.get(role, role + "批次") + " " + str(i)
        )
        if role == "技术" and i in supplements:
            group = f"记录组 {supplements[i]} 补充批次 {i}"
        sent = {
            p
            for r in requests[role, i]
            if r.get("sentAt") or r.get("state") in ("已返回", "复用回执")
            for p in r.get("images", [])
        }
        received = (role, i) in completed and a["sectionOutputs"].get(f"{role}-{i}")
        missing = sorted(targets - sent)
        if missing:
            failures.add(n)
            note(out, n, "pending", group + " · 未确认派发 " + "、".join(missing))
        if sent - targets or sent - selected:
            failures.add(n)
            note(out, n, "pending", group + " · 派发范围不符，需核实授权清单")
        if not received:
            failures.add(n)
            note(
                out,
                n,
                "pending",
                group + " " + "、".join(sorted(targets)) + " · 未取得有效回执",
            )
        else:
            accepted = targets & sent & selected
            if accepted or not targets:
                note(
                    out, n, "reviewed", group + " 已回执 " + "、".join(sorted(accepted))
                )
    for e in a["errors"]:
        role, i, msg = e["stage"], e["batch"], e["message"]
        if role == "规范原文":
            continue
        n = ROLES.get(role, 0)
        if "未取得用量" in msg:
            note(out, n, "warnings", msg)
            continue
        if (role, i) in expected and (role, i) not in completed:
            continue
        if not n or any(
            s in msg
            for s in (
                "组处理异常",
                "核算结果组装异常",
                "截断",
                "回执",
                "未分发",
                "转图失败",
                "格式异常",
                "未取得文本",
                "未取得列表",
                "未取得对象",
                "本地核查异常",
                "未取得唯一结论",
            )
        ):
            failures.add(n)
        note(
            out,
            n,
            "pending",
            msg
            if role == "规范号" or msg.startswith("记录组 ")
            else f"{role}第 {i} 组 · {msg}",
        )
    for n, s in enumerate(out["sections"], 1):
        if only and n > 1:
            s["state"] = "未选择"
        elif n in failures:
            s["state"] = "部分完成" if s["reviewed"] else "未完成"
        elif s["reviewed"]:
            s["state"] = "已完成"
    out["execution"] = "部分完成" if failures else "已完成"
    return out


def build(out, a):
    plan = a["modelRouting"]
    out["dispatch"] = dict(
        reports=[
            {k: r[k] for k in ("id", "pages", "referencePages", "direct", "support", "uncertain") if k in r}
            for r in plan["reports"]
        ],
        records=[
            {k: r[k] for k in ("id", "pages", "referencePages", "relations", "remarks") if k in r}
            for r in plan["records"]
        ],
        notes=plan["notes"],
    )
    for src in a["sources"]:
        n, i = src["板块"], src["组"]
        for gap in src["缺口"]:
            note(
                out,
                n,
                "warnings",
                ("报告组 " if n == 4 else "记录组 ") + str(i) + " · " + gap,
            )
    from .review_summary import new_coverage

    return new_coverage(out, a)


def seal(out):
    for part in [out, *out["sections"]]:
        for k in ("pending", "reviewed", "excluded", "warnings", "gaps"):
            if k in part:
                # Two indistinguishable expected rows remain two unresolved rows.
                part[k] = sorted(part[k] if k in ("pending", "gaps") else set(part[k]))
    out["items"].sort(key=stable)
    out["version"] = sha256(stable(out).encode()).hexdigest()
    return out


def input_digest(a, pages, estimate):
    """Fingerprint the evidence, excluding request clocks, charges and secrets."""

    def canonical(value):
        if isinstance(value, list):
            return sorted((canonical(x) for x in value), key=stable)
        if isinstance(value, dict):
            return {k: canonical(v) for k, v in value.items()}
        return value

    data = {
        key: a.get(key)
        for key in (
            "generalOnly",
            "completed",
            "errors",
            "coreRows",
            "modelResults",
            "sources",
            "standardRows",
            "页角色",
            "classificationStatus",
        )
    }
    data["technical"] = [
        {k: v for k, v in g.items() if k not in ("开始", "就绪", "结束")}
        for g in a["technicalGroups"]
    ]
    data["outputs"] = a["sectionOutputs"]
    data["requests"] = [
        {k: r.get(k) for k in ("role", "batch", "images", "state")}
        | {"sent": bool(r.get("sentAt"))}
        for r in a["requestStates"]
    ]
    data["scope"] = {k: estimate.get(k) for k in ("pages", "imageScopes", "unreadable")}
    data["modelRouting"] = a.get("modelRouting")
    data["pages"] = [
        {k: p.get(k) for k in ("file", "page", "role", "declaredRole")} for p in pages
    ]
    return sha256(stable(canonical(data)).encode()).hexdigest()


def deliver(result, estimate):
    """Keep execution and the immutable raw audit available even if matching fails."""
    a = result["professionalReview"]
    out = None
    try:
        out = execution(a, result["pages"], estimate)
        out["inputDigest"] = input_digest(a, result["pages"], estimate)
        return seal(build(deepcopy(out), a))
    except Exception as exc:  # noqa: BLE001 - never turn a delivery failure into a review failure
        # Independent of base/build/seal. No retry, no reading or writing outside
        # the result. Keep verified execution details even on serialization failure.
        if out is None:
            requests = a.get("requestStates")
            failed = a.get("classificationFallback") or (
                isinstance(requests, list)
                and any(
                    isinstance(r, dict) and r.get("state") not in ("已返回", "复用回执")
                    for r in requests
                )
            )
            original = a.get("sections")
            sections = []
            for i, title in enumerate(SECTIONS):
                row = (
                    original[i]
                    if isinstance(original, list) and i < len(original)
                    else {}
                )
                count = row.get("count", 0) if isinstance(row, dict) else 0
                sections.append(
                    {
                        "section": title,
                        "count": count,
                        "state": "执行状态待核",
                        "gaps": [FAILED],
                        "warnings": [],
                        "reviewed": [],
                    }
                )
            out = {
                "schema": 2,
                "sections": sections,
                "execution": "部分完成" if failed else "已完成",
                "pending": [],
                "items": [],
                "warnings": [],
                "reviewed": [],
                "excluded": [],
            }
        out.update(status="failed", failure=type(exc).__name__)
        out["pending"].append(FAILED)
        out["version"] = sha256(
            json.dumps(
                out, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf8", "backslashreplace")
        ).hexdigest()
        return out
