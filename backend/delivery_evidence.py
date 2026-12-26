"""R2.4 compatibility only. Read frozen evidence, never reopen source documents."""

from collections import defaultdict
from datetime import date
import re
from unicodedata import normalize


_PAGE = re.compile(r"[1-9]\d*\.[1-9]\d*")
_DATE = r"\d{4}(?:年\d{1,2}月\d{1,2}日?|[./-]\d{1,2}[./-]\d{1,2})"
_RANGE = re.compile(rf"({_DATE})(?:至|到|~|～|—|–|-)({_DATE})")


def _key(value):
    return (
        re.sub(r"\s+", "", normalize("NFKC", value))
        .translate(str.maketrans("—–−﹣", "----"))
        .upper()
    )


def _valid_date(value):
    try:
        return date(*map(int, re.findall(r"\d+", value)))
    except (TypeError, ValueError):
        return None


def _valid(field, value):
    if (
        not value
        or len(value) > 120
        or value in ("无", "未提供", "不详", "待定", "未取得")
        or not re.search(r"[\w\u3400-\u9fff]", value)
    ):
        return False
    if field == "签发日期":
        return bool(re.fullmatch(_DATE, value) and _valid_date(value))
    if field in ("检测区间", "试验日期"):
        if field == "试验日期" and re.fullmatch(_DATE, value):
            return bool(_valid_date(value))
        span = _RANGE.fullmatch(value)
        if not span:
            return False
        a, b = map(_valid_date, span.groups())
        return bool(a and b and a <= b)
    if field in ("报告编号", "管理编号", "样品编号"):
        return bool(re.fullmatch(r"[\w./()—–-]{1,72}", value))
    return not re.search(r"[。;:，!?]|\ufffd", value)


def _blank(state):
    return {"state": state, "fields": {}, "role": ""}


_PROFILE = (
    "报告编号",
    "样品名称",
    "规格型号",
    "等级",
    "样品编号",
    "委托单位",
    "工程名称",
    "工程部位",
    "用途",
    "签发日期",
    "检测区间",
)
_ROLE = {"报告": "检测报告", "记录": "原始记录", "委托": "委托单", "任务": "任务单"}
_FAILURE = {
    "scan": "扫描页无可用文字",
    "empty": "空白页",
    "unavailable": "原件或校验摘要不可用",
    "changed": "原件摘要不符",
    "failed": "原文提取失败",
    "pending": "结算未完成",
}
_MANAGEMENT = "系统将文书管理编号识别为规范引用"


def _rows(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _sort(pages):
    return sorted(pages, key=lambda p: tuple(map(int, p.split("."))))


def _refs(value):
    if not isinstance(value, list):
        value = [value]
    return {s.strip() for s in value if isinstance(s, str) and _PAGE.fullmatch(s.strip())}


def _reference_notes(info, standards, pages, owners):
    citations = defaultdict(set)
    for r in _rows(info.get("规范号")):
        if isinstance(r.get("规范编号"), str):
            citations[r["规范编号"]].update(_refs(r.get("来源页")))
    for row in standards:
        raw = row.get("规范编号")
        if raw:
            original = next((k for k in citations if _key(raw) == _key(k)), raw)
            citations[original].update(_refs(row.get("来源页")))
    notes = []
    for raw, refs in sorted(citations.items()):
        code = _key(raw)
        if not code:
            continue
        evidence = []
        used_as_standard = set()
        management = set()
        for p in _sort(refs & pages.keys()):
            fields = pages[p]["fields"]
            if any(code in _key(x) for x in fields.get("标准引用", [])):
                used_as_standard.add(p)
            codes = fields.get("管理编号", [])
            if len(codes) == 1 and code == _key(codes[0]):
                management.add(p)
                evidence.append(f"{p} 管理编号 {codes[0]}")
        invalid = any(
            _key(x.get("规范编号", "")) == code and x.get("核查结果") == "编号无法解析"
            for x in standards
        )
        if not invalid and not evidence:
            continue
        # Different pages may intentionally cite a standard with this identifier.
        # Only explain the observed management occurrences; never drop other uses.
        confirmed = (
            bool(evidence)
            and refs == (used_as_standard | management)
            and not (used_as_standard & management)
        )
        keep = bool(used_as_standard) or any(
            _key(x.get("规范编号", "")) == code and x.get("核查结果") == "符合"
            for x in standards
        )
        if confirmed:
            refs = management
        involved = {g for p in refs for g in owners.get(p, ())}
        notes.append(
            dict(
                original=raw,
                keepReference=keep,
                purpose=_MANAGEMENT
                if confirmed
                else "编号用途证据不足，是否属于规范引用待核",
                pages=_sort(refs & pages.keys()),
                reportGroup=next(iter(involved))
                if len(involved) == 1 and all(owners.get(p) for p in refs)
                else None,
                evidence=evidence,
            )
        )
    return notes


def _profiles(frame, audit, pages, roles):
    # Report groups are the actual routing boundaries, not the order of model blocks.
    direct = {}
    owners = defaultdict(set)
    links = defaultdict(set)
    ids = defaultdict(set)
    for i, g in enumerate(_rows(audit.get("关联范围")), 1):
        keys = _refs(g.get("报告页")) & pages.keys()
        if not keys:
            continue
        direct[i] = keys
        for p in keys | (_refs(g.get("关联页")) & pages.keys()):
            owners[p].add(i)
    for row in _rows(frame.get("文书身份")):
        p = row.get("页ID")
        if p not in pages:
            continue
        if row.get("文书编号") and roles[p] == "检测报告":
            ids[p].add(row["文书编号"])
        for q in _refs(row.get("关联页")) & pages.keys():
            links[p].add(q)
            links[q].add(p)
    # General-only jobs have no routing groups. Only explicit report IDs can join pages.
    if not direct:
        by_id = defaultdict(set)
        for p in _sort(pages):
            if roles[p] != "检测报告":
                continue
            numbers = pages[p]["fields"].get("报告编号", [])
            key = ("id", numbers[0]) if len(numbers) == 1 else ("page", p)
            by_id[key].add(p)
        for i, keys in enumerate(by_id.values(), 1):
            direct[i] = keys
            for p in keys:
                owners[p].add(i)
    for p in pages:
        if roles[p] not in ("委托单", "任务单"):
            continue
        owners[p].update(i for i, keys in direct.items() if links[p] & keys)
    evidence = {}
    for i, keys in direct.items():
        evidence[i] = {
            _key(v)
            for p in keys
            for v in ids[p] | set(pages[p]["fields"].get("报告编号", []))
        }
    frame_fields = defaultdict(list)
    for block in _rows(frame.get("报告核心数据")):
        anchors = {
            p for t in _rows(block.get("检测项目")) for p in _refs(t.get("来源页"))
        }
        code = _key(block.get("报告编号") or "")
        by_number = {i for i, s in evidence.items() if code and code in s}
        candidates = (
            {i for i, keys in direct.items() if anchors and anchors <= keys}
            if anchors
            else by_number
        )
        if len(candidates) != 1 or (by_number and not candidates <= by_number):
            continue
        i = next(iter(candidates))
        if code and evidence[i] and code not in evidence[i]:
            continue
        source = anchors or {
            p
            for p in direct[i]
            if any(
                _key(v) == code
                for v in ids[p] | set(pages[p]["fields"].get("报告编号", []))
            )
        }
        frame_fields[i].append((source, block))
    reports = []
    sources = []
    for i, keys in direct.items():
        own = {p for p in keys if owners[p] == {i} and roles[p] == "检测报告"}
        candidates = defaultdict(list)
        notes = []
        if own != keys:
            notes.append("报告页身份或归属冲突，冲突页未用于主档。")
        for p in _sort(pages):
            if p not in own and not (
                owners[p] == {i} and roles[p] in ("委托单", "任务单") and links[p] & own
            ):
                continue
            for field, values in pages[p]["fields"].items():
                if p not in own and field not in (
                    "委托单位",
                    "工程名称",
                    "工程部位",
                    "用途",
                    "样品编号",
                ):
                    continue
                for v in values:
                    candidates[field].append((v, {p}))
        # Core identity and sample attributes may survive a scan, but supplementary
        # details and dates require native, labelled evidence on assigned pages.
        for anchors, block in frame_fields[i]:
            if not anchors or not anchors <= own:
                continue
            for k in _PROFILE[:5]:
                value = block.get(k)
                if isinstance(value, str) and _valid(k, value.strip()):
                    candidates[k].append((value.strip(), anchors))
        for p in _sort(own):
            for value in ids[p]:
                if _valid("报告编号", value):
                    candidates["报告编号"].append((value, {p}))
        profile = {}
        fields = {}
        for k in _PROFILE:
            pairs = candidates[k]
            values = {_key(v) for v, _ in pairs}
            if len(values) > 1:
                notes.append(
                    k
                    + "来源冲突，已省略（"
                    + "、".join(_sort({p for _, refs in pairs for p in refs}))
                    + "）。"
                )
            elif len(values) == 1:
                profile[k] = pairs[0][0]
                fields[k] = _sort({p for _, refs in pairs for p in refs})
        reports.append(profile)
        sources.append(dict(group=i, pages=_sort(keys), fields=fields, notes=notes))
    return reports, sources, owners


def projection(evidence, scope, context, frame, audit, standards, groups):
    pages = {
        p: evidence["pages"].get(p, _blank("unavailable"))
        for p in _sort(p for p in scope if _PAGE.fullmatch(p))
    }
    roles = {}
    role_pages = defaultdict(list)
    notes = (
        ["交付原文核对未完成，原文证据不足。"]
        if evidence.get("status") == "failed"
        else []
    )
    failures = defaultdict(list)
    for doc in context["documents"]:
        for source in doc["sources"]:
            p = source["page"]
            if p not in pages:
                continue
            data = pages[p]
            choices = {
                _ROLE.get(r, r)
                for r in [
                    source.get("declared"),
                    source.get("detected"),
                    source.get("adopted"),
                    data["role"],
                    *source["framework"],
                ]
                if r and r not in ("待确认", "未知", "续页", "附件")
            }
            aliases = {
                "试验记录": "原始记录",
                "试验原始记录": "原始记录",
                "原始记录表": "原始记录",
                "任务分配单": "任务单",
                "检验报告": "检测报告",
                "试验报告": "检测报告",
            }
            choices = {aliases.get(k, k) for k in choices}
            if len(choices) > 1:
                notes.append(f"{p} 页角色冲突，未用于主档。")
                roles[p] = "身份待核"
            else:
                roles[p] = next(iter(choices), "身份待核")
            role_pages[roles[p]].append(p)
            if data["state"] != "ok":
                failures[data["state"]].append(p)
    for p in _sort(pages.keys() - roles.keys()):
        roles[p] = "身份待核"
        role_pages["身份待核"].append(p)
        notes.append(p + " 未取得页身份，待核实。")
    for state, refs in sorted(failures.items()):
        notes.append(
            "、".join(_sort(refs))
            + " · "
            + _FAILURE.get(state, "原文不可用")
            + "，原文证据不足。"
        )
    reports, sources, owners = _profiles(frame, audit, pages, roles)
    info = frame.get("规范信息") or {}
    refs = _reference_notes(info, standards, pages, owners)
    dates = []
    for row in _rows(info.get("试验日期")):
        if row.get("日期原文") and _refs(row.get("来源页")) & pages.keys():
            dates.append(row["日期原文"])
    for group in groups:
        keys = _refs(group["group"].get("页")) & pages.keys()
        group["trialDates"] = [
            {"page": p, "date": d}
            for p in _sort(keys)
            if roles[p] == "原始记录"
            for d in pages[p]["fields"].get("试验日期", [])
        ]
    return dict(
        reports=reports,
        reportSources=sources,
        referenceNotes=refs,
        evidenceNotes=notes,
        documentRoles=[
            dict(role=role, pages=_sort(refs)) for role, refs in role_pages.items()
        ],
        dates=list(dict.fromkeys(dates)),
    )


def cited_references(values, notes):
    excluded = {
        _key(x["original"])
        for x in notes
        if x["purpose"] == _MANAGEMENT and not x["keepReference"]
    }
    return [v for v in values if _key(v) not in excluded]
