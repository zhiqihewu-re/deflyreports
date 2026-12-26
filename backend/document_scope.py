"""Document roles from original page titles, table structure and continuation cues."""

from pathlib import PurePath
import re
import unicodedata

ROLE = {"报告": "检测报告", "记录": "原始记录", "委托": "委托单", "任务": "任务单"}
TITLES = {
    "报告": r"(?:检测|试验|检验)报告(?:书)?",
    "记录": r"(?:(?:检验检测|试验检测|检测|检验|试验)?原始记录(?:表)?|(?:试验检测|检测|检验|试验)记录表)",
    "委托": r"(?:(?:检测|试验|检验)?委托(?:单|书|协议))",
    "任务": r"(?:(?:检测|试验|检验)?任务(?:分配)?单)",
}
EXACT = {
    "报告": "报告",
    "记录": "记录",
    "原始记录": "记录",
    "委托": "委托",
    "任务": "任务",
}


def _clean(t):
    return "".join(unicodedata.normalize("NFC", str(t)).split())


def filename_role(name):
    # Only an explicitly named whole file, never a keyword within a filename.
    name = _clean(PurePath(name).stem)
    name = re.sub(r"[(（][1-9]\d?[)）]$", "", name)
    if name in EXACT:
        return EXACT[name]
    matches = [role for role, pattern in TITLES.items() if re.fullmatch(pattern, name)]
    return matches[0] if len(matches) == 1 else ""


def title_role(lines):
    # A title must be a standalone cell, not a metadata label, footnote or reference.
    roles = set()
    for row in lines[:10]:
        parts = [_clean(c) for c in row["c"] if _clean(c)]
        if len(parts) != 1:
            continue
        t = parts[0]
        if re.search(
            r"附|详见|随|符合|要求|依据|共|交接|缺|未|说明|参照|样品编号|报告编号", t
        ):
            continue
        for role, pattern in TITLES.items():
            if re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9（）·()\-]{0,32}?" + pattern, t):
                roles.add(role)
    return next(iter(roles)) if len(roles) == 1 else ""


def page_readable(page):
    src = page.get("source", "")
    return bool(page.get("lines")) and not any(
        x in src for x in ("失败", "未解析", "扫描附件")
    )


# PDF pages are documents inside a container. Evidence is local to each page;
# a filename or a previous title must not suppress a later independent signal.
_TITLE_REFERENCE = re.compile(
    r"详见|参见|对照|随附|引用|参照|依据|填写说明|本报告|所附|已附|未附|有关|附表|附录|共[0-9一二三四五六七八九十百两]+页|见(?:该|本|原始|检测|记录|报告|委托)"
)
_TITLE_CHARS = re.compile(
    r"[\u3400-\u9fffA-Za-z0-9（）()【】\[\]·.．_+—－\-/／#*、:：]{1,90}"
)
_ROLE_FIELDS = {
    "报告": {
        "identifier": r"(?:检测|检验|试验)?报告(?:编号|号)",
        "value": r"(?:检测|检验|试验|报告)结果",
        "requirement": r"技术(?:指标|要求)|标准(?:指标|要求)|判定限值|技术限值|合格限值",
        "judgment": r"(?:(?:检测|检验|试验|单项|综合)?结论|(?:单项|合格)?判定)",
    },
    "记录": {
        "identifier": r"(?:(?:原始|检测|检验|试验)?记录(?:编号|号))",
        "single": r"(?:(?:试验|检测|测定|实测|各组)?单值|平行(?:值|测定值)|原始(?:读数|测量值)|实测读数)",
        "mean": r"(?:(?:实测|试验|组)?平均值|均值|修约值|计算值)",
        "raw": r"(?:原始(?:数据|测量数据)|试验数据|实测数据|量测读数|原始测量条件)",
    },
    "委托": {
        "identifier": r"委托(?:编号|号)",
        "scope": r"委托(?:范围|项目|内容|要求)",
        "party": r"委托方|送检人|受托(?:方|单位)",
    },
    "任务": {
        "identifier": r"任务(?:编号|号)",
        "scope": r"(?:任务|检验任务)(?:分配|项目|要求)",
        "party": r"任务(?:执行人|承接人|分配人)",
    },
}
_ROLE_FIELDS = {
    r: {k: re.compile(v) for k, v in f.items()} for r, f in _ROLE_FIELDS.items()
}
_TITLE_PATTERNS = {r: re.compile(p) for r, p in TITLES.items()}


def _top(row, pos):
    b = row.get("box")
    if (
        isinstance(b, (list, tuple))
        and len(b) == 4
        and all(type(x) in (float, int) for x in b)
        and 0 <= b[1] <= b[3] <= 1
    ):
        return b[1] <= 0.19
    return pos < 6


def _structural_fields(lines):
    signals = {r: set() for r in ROLE}
    continuation = False
    for pos, row in enumerate(lines):
        cells = [_clean(c) for c in row.get("c", []) if _clean(c)]
        if not cells:
            continue
        top = _top(row, pos)
        table = len(cells) > 1 or isinstance(row.get("fieldGrid"), dict)
        for v in cells:
            if top and re.fullmatch(
                r"(?:续页|续表|接上页|续前页)(?:[（(][一二三四五六七八九十0-9]+[）)])?",
                v,
            ):
                continuation = True
            if top and v == "委托单位填写":
                signals["委托"].add("owner_form")
            # Standalone native cells are useful labels; do not scan narrative,
            # notes, or the first N lines joined together for generic keywords.
            if not table and not top:
                continue
            if len(v) > 55 or _TITLE_REFERENCE.search(v):
                continue
            label = re.sub(r"(?:[(（\[/／][^（）()\[\]]{0,12}[)）\]]?)$", "", v)
            for role, fields in _ROLE_FIELDS.items():
                for kind, pattern in fields.items():
                    if pattern.fullmatch(label) or (
                        top
                        and kind == "identifier"
                        and re.match(pattern.pattern + r"[:：][^。；！？]{1,28}$", v)
                    ):
                        signals[role].add(kind)
    strong = set()
    if {"value", "identifier"} <= signals["报告"] or {
        "value",
        "requirement",
        "judgment",
    } <= signals["报告"]:
        strong.add("报告")
    # Mean and single-value columns alone can be included in a printed
    # report. Require a distinct original-reading cue for structure-only role.
    if ("identifier" in signals["记录"] and len(signals["记录"]) >= 2) or {
        "single",
        "raw",
        "mean",
    } <= signals["记录"]:
        strong.add("记录")
    for r in ("委托", "任务"):
        if "owner_form" in signals[r] or len(signals[r]) >= 2:
            strong.add(r)
    return signals, strong, continuation


def _pdf_observation(page):
    if not page_readable(page):
        return None
    lines = page.get("lines", [])
    signals, strong, cont = _structural_fields(lines)
    strict = (
        {r for r in page.get("nativeHeadingRoles", ()) if r in ROLE}
        if (
            page.get("source") == "PDF"
            and page.get("fieldOrigin") == "pdf-native-grid-v1"
        )
        else set()
    )
    qualified = set()
    # PDF extraction can join the document number with the lab name and the
    # heading with a printed form code. Require two independent page signals.
    native = (
        page.get("source") == "PDF" and page.get("fieldOrigin") == "pdf-native-grid-v1"
    )
    if native:
        top_text = [
            re.sub(r"^第\d+页[，,]?共\d+页", "", _clean("".join(row.get("c", []))))
            for pos, row in enumerate(lines)
            if _top(row, pos)
        ]
        if any(
            re.search(r"记录编号[:：][A-Za-z0-9][A-Za-z0-9./_-]{3,40}$", t)
            and not _TITLE_REFERENCE.search(t)
            for t in top_text
        ):
            signals["记录"].add("identifier")
            # Common merged PDF header: pagination, form codes, title, lab,
            # record number. Inspect only the section before the lab field.
            if any(
                re.search(
                    r"(?:试验|检测|检验)(?:\d{4,12})?(?:原始记录表?|记录表)(?:[（(][^()（）]{1,14}[)）])?(?:[A-Z]{2,10}\d{3,12}){0,12}\d*$",
                    t.split("检测单位名称", 1)[0],
                )
                and "检测单位名称" in t
                and not _TITLE_REFERENCE.search(t)
                for t in top_text
            ):
                qualified.add("记录")
            if any(
                re.fullmatch(
                    r"[\u3400-\u9fff、（）()A-Za-z0-9·-]{1,50}记录表(?:[（(][^()（）]{1,12}[)）])?\d{0,12}",
                    t,
                )
                and not _TITLE_REFERENCE.search(t)
                for t in top_text
            ):
                qualified.add("记录")
            if "记录表" in top_text and any(
                t.endswith(("检测", "检验", "试验")) and not _TITLE_REFERENCE.search(t)
                for t in top_text
            ):
                qualified.add("记录")
    for pos, row in enumerate(lines):
        if not _top(row, pos):
            continue
        cells = [_clean(c) for c in row.get("c", []) if _clean(c)]
        if len(cells) != 1:
            continue
        t = cells[0]
        if not _TITLE_CHARS.fullmatch(t) or _TITLE_REFERENCE.search(t):
            continue
        if title := title_role([row]):
            strict.add(title)
        # A numbered heading or a heading joined to a subtitle by the PDF
        # parser can be recognized only with an independent structural cue.
        # An OCR-only/floating observation cannot grant this extra shortcut.
        if page.get("source") == "PDF":
            for role, pattern in _TITLE_PATTERNS.items():
                h = pattern.search(t)
                if not h:
                    continue
                prefix, suffix = t[: h.start()], t[h.end() :]
                if max(len(prefix), len(suffix)) > 43 or re.search(
                    r"^(?:中|内|外|按|为|见|等|及|与|或|共|名称|目录|合计|使用|附有|缺少|已检测|未检测)",
                    suffix,
                ):
                    continue
                qualified.add(role)
    weak = qualified | strict
    corroborated = {r for r in qualified if signals[r]}
    support = strict | corroborated
    if support:
        if len(support) != 1:
            return dict(
                role="",
                source="unconfirmed",
                conflict=True,
                weak=weak | strong,
                signals=signals,
                cont=cont,
            )
        role = next(iter(support))
        # A standalone report can carry record-related field names. Only
        # a second opposing candidate or an independent, stronger structural
        # identity conflicts with its unique heading.
        opposition = {
            r
            for r in strong - {role}
            if "identifier" in signals[r] or "owner_form" in signals[r]
        }
        if opposition:
            return dict(
                role="",
                source="unconfirmed",
                conflict=True,
                weak=weak | strong,
                signals=signals,
                cont=cont,
            )
        return dict(
            role=role,
            source="title",
            conflict=False,
            weak=weak,
            signals=signals,
            cont=cont,
        )
    if len(strong) == 1 and weak <= strong:
        return dict(
            role=next(iter(strong)),
            source="structure",
            conflict=False,
            weak=weak,
            signals=signals,
            cont=cont,
        )
    if native and not weak and not strong and not any(signals.values()):
        # A separate signature/equipment tail may continue a confirmed record.
        labels = {_clean(c).rstrip(":：") for row in lines for c in row.get("c", [])}
        if (
            any("主要仪器设备" in s for s in labels)
            and any("运行情况" in s for s in labels)
            and (
                {"检测", "复核"} <= labels
                or any(
                    re.fullmatch(r"检测[:：]复核[:：]日期[:：]年月日", s)
                    for s in labels
                )
            )
        ):
            signals["记录"].add("equipment_tail")
            cont = True
    return dict(
        role="",
        source="unconfirmed",
        conflict=len(strong) > 1 or bool(strong and weak - strong),
        weak=weak | strong,
        signals=signals,
        cont=cont,
    )


def pdf_page_roles(pages, declared=""):
    observed = [_pdf_observation(p) for p in pages]
    named_ok = bool(declared) and all(
        o is None
        or (
            not o["conflict"]
            and (not o["role"] or o["role"] == declared)
            and not (o["weak"] - {declared})
        )
        for o in observed
    )
    previous = None
    for o in observed:
        role = "附件"
        source = "unconfirmed"
        direct = o["role"] if o else ""
        conflict = bool(o and o["conflict"])
        trusted = False
        if conflict:
            previous = None
        elif direct:
            role, source, trusted = direct, o["source"], True
        elif o and previous and not o["weak"] - {previous["role"]}:
            prev_role = previous["role"]
            current = o["signals"][prev_role]
            shared = current & previous["signals"][prev_role]
            # Continuation must have a local page cue as well as adjacency.
            # Never cross unread or ambiguous pages or arbitrary record mentions.
            if not any(o["signals"][k] for k in ROLE if k != prev_role) and (
                len(shared) >= 2
                or (bool(shared) and o["cont"])
                or (
                    prev_role == "记录"
                    and "equipment_tail" in current
                    and "identifier" in previous["signals"]["记录"]
                )
            ):
                role, source, trusted = prev_role, "continuation", True
        if not trusted and not conflict and named_ok:
            role, source, trusted = declared, "filename", True
        yield dict(
            role=role,
            roleIdentified=trusted,
            roleSource=source,
            roleConflict=conflict,
        )
        previous = (
            {**o, "role": role}
            if o and trusted and source in ("title", "structure", "continuation")
            else None
        )
