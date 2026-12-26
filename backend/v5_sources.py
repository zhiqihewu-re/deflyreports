"""Resolve cited editions and assemble source material without deciding applicability."""

import json
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from time import monotonic
from copy import deepcopy
from datetime import date
from pathlib import Path

from bs4 import BeautifulSoup
from sqlalchemy import func, select

from . import standards
from .documents import grid
from .library import ROOT_MD, Block, Doc
from .store import Session, db
from .v4_images import encode_image, render
from .v5_method_sources import (
    compact,
    method_order,
    section_layout,
    trial_terms,
)
from .v5_method_sources import terms as method_terms


def family(code):
    return re.sub(r"-\d{4}$", "", standards.norm(code))


def iso(value):
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        return ""


FULL_DATE = r"\d{4}(?:年\d{1,2}月\d{1,2}日?|-{1}\d{1,2}-\d{1,2}|/\d{1,2}/\d{1,2}|\.\d{1,2}\.\d{1,2})"
PART_DATE = r"(?:\d{1,2}月)?\d{1,2}日|\d{1,2}-\d{1,2}"
DATE_RANGE = re.compile(
    rf"({FULL_DATE})(?:\s*(?:至|到|[-–—~～])\s*({FULL_DATE}|{PART_DATE}))?"
)


def dates(value):
    """Parse a stated date or closed range, leaving invalid and uncertain text visible."""
    if not isinstance(value, str):
        return None
    text = unicodedata.normalize("NFKC", value).strip()
    text = re.sub(r"(?<=\d)\s+(?=[年月日])|(?<=[年月])\s+(?=\d)", "", text)
    match = DATE_RANGE.fullmatch(text)
    if not match:
        return None
    a = [int(n) for n in re.findall(r"\d+", match[1])]
    b = [int(n) for n in re.findall(r"\d+", match[2])] if match[2] else a
    try:
        start, end = date(*a), date(*(a[: 3 - len(b)] + b))
    except ValueError:
        return None
    return (start, end) if start <= end else None


def citation_code(value):
    code = unicodedata.normalize("NFKC", str(value)).strip()
    without_title = re.sub(
        r"《([^《》]+)》",
        lambda match: (
            match[1] if standards.CODE.fullmatch(standards.norm(match[1])) else ""
        ),
        code,
    ).strip()
    code = without_title or code
    wrappers = {"「": "」", "『": "』", "“": "”", '"': '"', "'": "'", "(": ")"}
    if len(code) > 1 and wrappers.get(code[0]) == code[-1]:
        code = code[1:-1]
    return standards.norm(code)


def citation_absence(value):
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", value).strip()
    if not value:
        return "原栏空白"
    if re.fullmatch(r"[/\\–—\-\s]+", value) or value in ("无", "不适用"):
        return "占位符，未列规范号"
    return ""


def published(code):
    with Session(db) as session:
        docs = list(
            session.scalars(
                select(Doc).where(
                    Doc.state == "已发布",
                    func.replace(func.upper(Doc.code), " ", "") == code,
                )
            )
        )
        if len(docs) != 1:
            return []
        doc = docs[0]
        return [
            dict(
                原文=block.text,
                出处=f"{doc.name} · {block.heading} · L{block.first}–{block.last}",
                文件=doc.name,
                条款=block.heading,
            )
            for block in session.scalars(
                select(Block).where(Block.doc == doc.id).order_by(Block.number)
            )
        ]


IMAGE = re.compile(r"!\[[^\]]*\]\(<?([^\s)>]+)>?(?:\s+[^)]*)?\)")


def image_source(filename, link):
    if ":" in link or link.startswith(("/", "\\")) or Path(filename).is_absolute():
        return None
    root = ROOT_MD.resolve()
    for base in ((root / filename).parent, root):
        path = (base / link.replace("\\", "/")).resolve()
        if (
            path.is_relative_to(root)
            and path.is_file()
            and path.suffix.lower() in (".jpg", ".jpeg", ".png")
        ):
            image = render(path, 1)
            return encode_image(image), image.size
    return None


def local_candidates(blocks, topics):
    """Sparse bigram cosine retrieval over only this published edition."""

    def grams(s):
        text = compact(s)
        return set(zip(text, text[1:]))

    queries = [grams(t) for t in topics if len(t) >= 2]
    if not queries:
        return []
    scores = []
    for i, b in enumerate(blocks):
        title = b.get("条款", "")
        body = b["原文"]
        terms = grams(title + " " + body)
        if not terms:
            continue
        score = max(len(q & terms) / (len(q) * len(terms)) ** 0.5 for q in queries)
        if score:
            scores.append((-score, i))
    return [i for _, i in sorted(scores)[:8]]


def prepare(rows, selectors, lane, max_chars, items=(), fallback=()):
    data, images, gaps = [], [], []
    selected = {}
    for row in rows:
        code = standards.norm(row["原文检索版本"])
        if code:
            selected.setdefault(code, []).append(row)

    mandatory = {}
    sources, orders, chosen, topic_counts, bundled = {}, {}, {}, {}, {}
    report_topics = {
        topic
        for item in selectors
        for k in ("项目", "子项")
        if lane == "B" and isinstance(item.get(k), str)
        for topic in method_terms(re.split(r"[（(]", item[k], maxsplit=1)[0])
    }
    for code, citations in selected.items():
        try:
            blocks = published(code)
        except Exception:
            gaps.append(code + " 原文查询失败")
            continue
        if not blocks:
            gaps.append(code + " 缺少唯一发布的条文原文")
            continue
        terms = {
            str(item[k])
            for item in selectors
            for k in ("项目", "子项", "方法")
            if isinstance(item.get(k), str) and item[k].strip()
        }
        terms.update(
            term.strip()
            for row in citations
            if row.get("关联项目")
            for term in re.split(r"[、，,；;]", str(row["关联项目"]))
            if term.strip()
        )
        headings = (
            "设备",
            "试验",
            "方法",
            "计算",
            "结果",
            "修约",
            "取舍",
            "仪器",
            "步骤",
        )
        if lane == "B":
            headings = (
                "范围",
                "技术要求",
                "指标",
                "判定",
                "检验",
                "等级",
                "附录",
                "规格",
            )
        direct = {
            i
            for i, block in enumerate(blocks)
            if any(
                word in block["原文"] or word in block.get("条款", "") for word in terms
            )
        }
        headings_found = {
            i
            for i, block in enumerate(blocks)
            if any(word in block.get("条款", "") for word in headings)
        }
        titled = {
            i
            for i, block in enumerate(blocks)
            if compact(re.sub(r"^\s*\d+(?:\.\d+)*\s+", "", block.get("条款", "")))
            in report_topics
        }
        tables_by_topic = []
        if report_topics:
            for i, block in enumerate(blocks):
                if "<table" not in block["原文"].lower():
                    continue
                first = BeautifulSoup(block["原文"], "html.parser").find("tr")
                header = compact(first.get_text(" ", strip=True)) if first else ""
                matches = sum(topic in header for topic in report_topics)
                if matches:
                    tables_by_topic.append((-matches, i))
        hits = direct | headings_found
        nearby = {j for i in hits for j in (i - 1, i, i + 1) if 0 <= j < len(blocks)}
        method_context = lane == "A"
        topics = trial_terms(citations) if method_context else {}
        topic_counts[code] = len(topics)
        layout = section_layout(blocks) if method_context else ({}, {})
        bundled[code] = {i: span for span in layout[1].values() for i in span}
        ordered = method_order(blocks, topics, layout, include_equipment=lane == "A")
        table_order = [index for _, index in sorted(tables_by_topic)]
        if lane == "A":
            from .v51_method import prioritize

            by_id = {id(b): i for i, b in enumerate(blocks)}
            important = [
                by_id[id(b)] for b in prioritize(code, blocks, items) if id(b) in by_id
            ]
        else:
            important = product_sections(blocks, report_topics)
        supplement = (
            local_candidates(blocks, topics if method_context else report_topics)
            if code in fallback or not important
            else []
        )
        if important:
            # Do not inflate a reference into the entire chapter or consume
            # the budget on general-purpose headings from unrelated methods.
            for idx in important:
                bundled[code].pop(idx, None)
            headings_found.clear()
            nearby.clear()
            if lane == "A":
                ordered = []
                direct = {
                    i
                    for i in direct
                    if any(t in compact(blocks[i]["原文"]) for t in topics)
                }
        mandatory[code] = set(important)
        orders[code] = list(
            dict.fromkeys(
                [
                    *important,
                    *table_order,
                    *ordered,
                    *sorted(titled),
                    *supplement,
                    *sorted(direct),
                    *sorted(headings_found - direct),
                    *sorted(nearby - hits),
                ]
            )
        )
        sources[code] = blocks
        chosen[code] = {}

    def pick(code, allowance, essential=False):
        for i in orders[code]:
            if essential and i not in mandatory[code]:
                continue
            bundle = [j for j in bundled[code].get(i, (i,)) if j not in chosen[code]]
            count = sum(len(sources[code][piece]["原文"]) for piece in bundle)
            if 0 < count <= allowance:
                for piece in bundle:
                    if piece in orders[code]:
                        orders[code].remove(piece)
                    chosen[code][piece] = dict(sources[code][piece])
                return count
        return 0

    if sources:
        while True:
            before = max_chars
            for code in sources:
                max_chars -= pick(code, max_chars, True)
            if before == max_chars:
                break
        for code in sources:
            if mandatory[code].difference(chosen[code]):
                gaps.append(code + " 重点条文容量不足")
        # Reserve an initial opportunity for each standard, then share the remainder.
        weights = {
            code: max(1, min(5, topic_counts[code])) if lane == "A" else 3
            for code in sources
        }
        share = max_chars // sum(weights.values())
        for code in sources:
            remaining = share * weights[code]
            used = pick(code, remaining)
            max_chars -= used
            # Product texts carry grades and footnotes (B). Keep their share
            # available for adjacent blocks instead of only the first heading.
            while weights[code] > 1 and used:
                remaining -= used
                used = pick(code, remaining)
                max_chars -= used
        active = [*sources]
        while active and max_chars:
            eligible = []
            for code in active:
                remaining = pick(code, max_chars)
                if remaining:
                    max_chars -= remaining
                    eligible.append(code)
            active = eligible

    # Interleave images by source too. One standard containing a series of
    # illustrations cannot consume all available slots ahead of other standards.
    queues, image_markers = {}, {}
    for code, blocks in chosen.items():
        if orders[code] or not blocks:
            gaps.append(
                code + (" 容量内只提供部分条文" if blocks else " 容量内未取得条文")
            )
        queues[code] = {}
        for i in blocks:
            block = blocks[i]
            for link in IMAGE.findall(block["原文"]):
                identity = (block.get("文件", ""), link)
                queues[code].setdefault(identity, []).append((block, link))
    while any(queues.values()):
        for code, queue in queues.items():
            if queue:
                identity = next(iter(queue))
                parts = queue.pop(identity)
                if identity not in image_markers:
                    try:
                        asset = image_source(*identity) if len(images) < 6 else None
                    except (OSError, ValueError, RuntimeError):
                        asset = None
                    if asset:
                        marker = f"规范图 {len(images) + 1}"
                        images.append(
                            (f"{marker} {code} {parts[0][0]['出处']}", *asset)
                        )
                        image_markers[identity] = marker
                    else:
                        image_markers[identity] = (
                            "规范图未取得" if len(images) < 6 else "规范图超出本包容量"
                        )
                        gaps.append(parts[0][0]["出处"] + " " + image_markers[identity])
                for block, link in parts:
                    block.setdefault("关联图", {})[link] = image_markers[identity]
    for code, blocks in chosen.items():
        if blocks:
            if lane == "B":
                for block in blocks.values():
                    if "<table" not in block["原文"].lower():
                        continue
                    tables = []
                    for table in BeautifulSoup(block["原文"], "html.parser").find_all(
                        "table"
                    ):
                        try:
                            aligned = list(grid(str(table), fill_spans=True))
                        except ValueError:
                            continue
                        if aligned and any(aligned):
                            tables.append(
                                [
                                    row[:1] if len(set(row)) == 1 else row
                                    for row in aligned
                                ]
                            )
                    if tables:
                        block["表格对齐"] = tables
            entry = dict(标准号=code, 原文片段=list(blocks.values()))
            if lane == "B":
                entry["引用来源"] = ["报告侧引用"]
            data.append(entry)
    return data, images, gaps


def _edition(code, entries, evidence):
    """Return a unique documented edition valid throughout this date range."""
    if not evidence or not entries:
        return ""
    lo = min(a for _, (a, _) in evidence).isoformat()
    hi = max(b for _, (_, b) in evidence).isoformat()
    # A change of prefix is valid only through an explicit replacement.
    candidates = []
    for entry in entries:
        key = standards.norm(entry["std_code"])
        since = iso(entry.get("implement_date"))
        if not since or since > lo or family(key) == key:
            continue
        successors = [
            iso(r.get("implement_date"))
            for r in entries
            if standards.norm(r.get("replaced_code") or "") == key
        ]
        if successors and min(successors) <= hi:
            continue
        if not successors and entry.get("is_superseded"):
            continue
        if (
            family(key) == family(code)
            or standards.norm(entry.get("replaced_code") or "") == code
            or any(
                standards.norm(e["std_code"]) == code
                and standards.norm(e.get("replaced_code") or "") == key
                for e in entries
            )
        ):
            candidates.append(key)
    return candidates[0] if len(candidates) == 1 else ""


def _pages(raw):
    # A single date may cite more than one page in the existing string field.
    return [s.strip() for s in re.split(r"[,，、;；]", raw) if s.strip()] or [""]


_TITLE_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="edition-title")
_COMMON = {
    "全部", "全组", "本组", "通用", "公共", "所有项目", "全部项目",
    "整份报告", "整份记录", "本报告", "本记录", "全报告", "全记录", "同组公共",
    "全项", "全项目", "全样", "全样品", "全样品检测", "全部检测项目", "本次试验", "整份文书",
    "本组全部项目", "本报告全部项目", "本记录全部项目",
}


class _Titles:
    """One budget per resolve, including queue, connect and catalog overhead."""

    def __init__(self):
        self.cache = {}
        self.remaining = 2.0
        self.stop = ""

    def find(self, code, title):
        key = (code, title)
        if key in self.cache:
            return self.cache[key]
        if self.stop:
            return "", (), self.stop
        if len(self.cache) >= 5:
            return "", (), "题名补查超过五项"
        started = monotonic()
        future = _TITLE_POOL.submit(standards.title_candidates, title, started + self.remaining)
        try:
            codes, histories = future.result(timeout=max(0, self.remaining - (monotonic() - started)))
            if monotonic() >= started + self.remaining:
                raise TimeoutError
        except Exception as exc:
            future.cancel()
            self.stop = "题名补查超时" if isinstance(exc, TimeoutError) else "题名补查失败"
            return "", (), self.stop
        finally:
            self.remaining -= monotonic() - started
        if len(codes) > 3:
            result = "", (), "题名候选超过三项"
        elif not codes:
            result = "", (), "目录无完整同名项"
        else:
            result = codes, histories, ""
        self.cache[key] = result
        return result


def _scope(value):
    s = compact(value or "")
    if s in _COMMON:
        return ""
    return re.sub(r"(?<=.)(?:试验|检测|检验)$", "", s)


def _projects(info, batches):
    """Match actual project names to their cited methods or decision standards."""
    by_code = {}
    for item in info.get("记录试验参数", []):
        groups = {batches.get(p) for p in item.get("所属页", [])}
        if len(groups) != 1:
            continue
        group = groups.pop()
        for trial in item.get("试验项目", []):
            for code in standards.trial_codes(trial):
                by_code.setdefault((group, code), set()).add(trial.get("项目名称", ""))
    for item in info.get("报告核心数据", []):
        for trial in item.get("检测项目", []):
            for p in _pages(trial.get("来源页", "")):
                group = batches.get(p)
                for ref in item.get("判定依据", []):
                    for code in standards.retrieval_codes(ref):
                        by_code.setdefault((group, code), set()).add(trial.get("项目名称", ""))
    return by_code


# B used the same field for field labels and object names. Treat a bare
# test-date heading as page-local evidence only. C1 scope is always explicit.
_TEST_LABEL = re.compile(r"(?:试验|检测|检验)+(?:起止|开始|结束)?(?:日期|时间|时段|期)(?:全项)?")
_OTHER_EVENT = re.compile(r"委托|受理|出具|签发|校准|标定|出厂|生产|制作|成型|制样|[收送取采]样|报告日期")
_CLOCK = r"\d{1,2}[:时]\d{1,2}分?(?:[:分]\d{1,2}秒?)?"


def _periods(info, batches, gaps):
    periods, clues = {}, {}
    for item in info.get("试验日期", []):
        start, end = item.get("开始日期原文"), item.get("结束日期原文")
        raw = item.get("起止日期原文") or (f"{start}至{end}" if start and end else "")
        if not raw or re.fullmatch(rf"{_CLOCK}\s*[至到–—~～-]\s*{_CLOCK}", raw):
            raw = item.get("日期原文") or ""
        period = dates(raw)
        level = item.get("适用层级")
        label = compact(item.get("原栏目") or (item.get("适用范围") if level is None else "") or "")
        scope = _scope(item.get("适用范围") if level is None else item.get("适用对象原文"))
        shared = bool(label and not scope)
        reason = ""
        if _OTHER_EVENT.search(label):
            reason = "非试验日期或混合栏"
        elif level is None:
            if _TEST_LABEL.fullmatch(label):
                scope, shared = "", False
            elif label in {"未确认", "不明", "未知", "未明确", "[]"}:
                reason = "日期范围未确认"
        elif level == "整份文书" and not item.get("适用对象原文"):
            scope, shared = "", True
        elif level != "特定对象" or not scope:
            reason = "日期范围未确认"
        for page in _pages(item.get("来源页", "")):
            owner = batches.get(page)
            if not owner or isinstance(owner, tuple):
                gaps.append(page + " 试验日期无法唯一归属")
                continue
            if reason:
                clues.setdefault(owner, []).append((page, f"{page} {label} {raw} {reason}"))
                continue
            if not period:
                gaps.append(page + " 试验日期格式不确定")
            periods.setdefault(owner, []).append((page, scope, period, shared))
    return periods, clues


def _evidence(periods, origins, scope):
    target = _scope(scope)
    matched = [(p, v) for p, s, v, _ in periods if s and s == target]
    local = [(p, v) for p, s, v, shared in periods if not s and not shared and p in origins]
    common = [(p, v) for p, s, v, shared in periods if not s and shared]
    values = matched or common or local
    if not target and values:
        # Do not silently share a global version across incompatible project periods.
        if not all(v for _, v in values):
            return []
        lo = min(v[0] for _, v in values)
        hi = max(v[1] for _, v in values)
        if any(s and (not v or v[0] < lo or v[1] > hi) for _, s, v, _ in periods):
            return []
    return values if all(v for _, v in values) else []


def _window(code, entries, evidence):
    exact = [e for e in entries if standards.norm(e["std_code"]) == code]
    entry = exact[0] if len(exact) == 1 else {}
    since = iso(entry.get("implement_date"))
    successors = [
        e for e in entries if standards.norm(e.get("replaced_code") or "") == code
    ]
    until = iso(successors[0].get("implement_date")) if len(successors) == 1 else ""
    if not standards.CODE.fullmatch(code):
        status = "编号无法解析"
    elif family(code) == code:
        status = "未写版本年份"
    elif not evidence:
        status = "实施日期或试验日期未取得"
    else:
        lo = min(a for _, (a, _) in evidence).isoformat()
        hi = max(b for _, (_, b) in evidence).isoformat()
        if len(exact) > 1 or len(successors) > 1:
            status = "目录版本或替代关系不唯一"
        elif until and lo >= until:
            status = "试验时已被替代"
        elif (until and lo < until <= hi) or (since and lo < since <= hi):
            status = "跨实施日，项目日期未确定"
        elif not entry:
            status = "目录未收录或版本不唯一"
        elif not since:
            status = "实施日期或试验日期未取得"
        elif hi < since:
            status = "试验时尚未实施"
        elif (entry.get("is_superseded") or successors) and not until:
            status = "替代日期未取得"
        else:
            status = "符合"
    return entry, since, until, status


def _named_edition(titles, code, title, evidence):
    codes, groups, warning = titles.find(code, title)
    if warning:
        return "", [], warning
    candidates = []
    for candidate in codes:
        entries = groups.get(family(candidate), [])
        entry, _, _, status = _window(candidate, entries, evidence)
        if status == "符合" and standards.title_key(entry.get("std_name")) == title:
            candidates.append((candidate, entries))
        elif status not in ("试验时尚未实施", "试验时已被替代"):
            return "", [], "同名候选试验期不明确"
    if len(candidates) != 1:
        return "", [], "试验期同名候选未唯一确定"
    return (*candidates[0], "")


def _resolve_row(ref, entries, evidence, titles, available):
    code = ref["规范编号"]
    entry, since, until, status = _window(code, entries, evidence)
    title = "" if citation_absence(ref["题名"]) else standards.title_key(ref["题名"])
    if title in ("未填写", "未取得", "不可辨认", "未注明", "未提供"):
        title = ""
    supported = title and title in standards.title_key(ref["引用原文"])
    title_state = "原文可见" if supported else ("原文未见提取题名" if title else "未列题名")
    if not supported:
        title = ""
    number_status = status if available else "查库失败"
    known = standards.title_key(entry.get("std_name"))
    conflict = bool(title and known and title != known)
    target, source, warning = "", "", ""
    if not available:
        status = "查库失败"
    elif conflict:
        status = "编号与题名不符"
    elif status == "符合":
        target, source = code, "原引版本"
    elif status in ("未写版本年份", "试验时尚未实施", "试验时已被替代") or (
        title and status == "目录未收录或版本不唯一"
    ):
        candidate = _edition(code, entries, evidence)
        if candidate:
            match, _, _, state = _window(candidate, entries, evidence)
            if state == "符合" and (not title or title == standards.title_key(match.get("std_name"))):
                target = candidate
                source = "同号历版" if family(code) == family(target) else "明确替代关系"
    title_candidate = ""
    if available and not target and title and (evidence or conflict) and status in (
        "编号与题名不符", "目录未收录或版本不唯一", "未写版本年份", "编号无法解析"
    ):
        target, entries, warning = _named_edition(titles, code, title, evidence)
        title_candidate = target
        if conflict and number_status not in ("试验时尚未实施", "试验时已被替代"):
            target = ""
            warning = warning or "原文题名与编号冲突，保留两路候选"
        if target:
            source = "完整题名与试验日期"
    chosen = next((e for e in entries if standards.norm(e["std_code"]) == target), {})
    current = entry.get("is_current")
    basis = "、".join(dict.fromkeys(f"{p} {a} {b}" for p, (a, b) in evidence))
    return dict(
        ref, 题名核对=title_state, 编号版本核查=number_status, 题名候选=title_candidate,
        检索适用规范号=target, 实施日期=since, 替代日期=until,
        核查结果=status, 日期依据=basis, 目录题名=entry.get("std_name") or "",
        现行状态="未知" if current is None else ("现行" if current else "非现行"),
        候选来源=source, 候选说明=warning, 检索实施日期=iso(chosen.get("implement_date")),
        确认状态="试验期版本匹配，项目适用性另核" if source == "原引版本" else (
            "候选取文，项目适用性另核" if target else "未确定试验期版本"
        ),
    )


def _issue(row, evidence):
    code, status = row["规范编号"], row["核查结果"]
    if status not in ("试验时已被替代", "试验时尚未实施"):
        return None
    if code not in standards.retrieval_codes(row["引用原文"]) or not row["实施日期"]:
        return None
    lo = min(a for _, (a, _) in evidence)
    hi = max(b for _, (_, b) in evidence)
    period = str(lo) if lo == hi else f"{lo} 至 {hi}"
    event = row["实施日期"] + " 实施" if status.endswith("尚未实施") else row["替代日期"] + " 被替代"
    scope = "的".join(filter(None, [row["批次"], row["适用范围"]]))
    return dict(
        问题描述=f"{scope}引用的 {code} 于 {event}，试验日期为 {period}，该版{status}。",
        批次=row["批次"], 原件位置=row["来源页"],
        依据=f"{row['栏位']}「{row['引用原文']}」，日期依据 {row['日期依据']}，目录记载 {event}。",
    )


# A timed-out lookup can finish in its worker, but must not mutate a packet
# that has already been sent. Only publish complete copies at safe boundaries.
checkpoint = ContextVar("lookup_checkpoint", default=None)


def _complete_citations(row, refs, history, evidence):
    code = row["规范编号"]
    if not code or code != family(code) or not standards.CODE.fullmatch(code):
        return
    matches = [
        r for r in refs if r["规范编号"] != code and family(r["规范编号"]) == code
        and r["规范编号"] in standards.retrieval_codes(r["引用原文"])
        and (not _scope(r["适用范围"]) or _scope(r["适用范围"]) == _scope(row["适用范围"]))
    ]
    row["同卷完整引用"] = [
        {k: r[k] for k in ("规范编号", "来源页", "批次")} for r in matches
    ]
    if row["检索适用规范号"] or history is None:
        return
    local = {r["规范编号"] for r in matches if r["批次"] == row["批次"]}
    if len(local) > 1:
        row["候选说明"] = row["候选说明"] or "同组完整引用版本不唯一"
    elif len(local) == 1:
        candidate = local.pop()
        entry, since, _, state = _window(candidate, history.get(code, []), evidence)
        if not entry or (evidence and state != "符合"):
            return
        if row["题名核对"] == "原文可见" and (
            standards.title_key(row["题名"]) != standards.title_key(entry.get("std_name"))
        ):
            return
        row.update(检索适用规范号=candidate, 候选来源="同组完整引用", 检索实施日期=since,
                   确认状态="候选取文，项目适用性另核" if evidence else "仅取文，试验期未确认")


def resolve(info, batches):
    """Audit citations independently of lookup copies and model applicability."""
    rows, issues, gaps = [], [], []
    periods, clues = _periods(info, batches, gaps)
    projects = _projects(info, batches)
    refs = {}
    for item in info.get("规范号", []):
        raw = item.get("规范编号", "")
        missing = citation_absence(raw)
        if missing and not (item.get("引用ID") and item.get("题名")):
            continue
        code = "" if missing else citation_code(raw)
        if code.endswith("-") and standards.CODE.fullmatch(code[:-1]) and family(code[:-1]) == code[:-1]:
            code = code[:-1]  # Preserve the incomplete form in 原编号.
        fields = {k: (item.get(k) or "").strip() for k in ("题名", "引用原文", "用途", "栏位", "适用范围")}
        if isinstance(item.get("引用ID"), str):
            fields["引用ID"] = item["引用ID"]
        sources = item.get("来源页") or [""]
        for part in ([sources] if isinstance(sources, str) else sources):
            for p in _pages(part):
                group = batches.get(p)
                if not group or isinstance(group, tuple):
                    gaps.append(f"{p} {code} 规范来源无法唯一归属")
                    continue
                key = (group, code, *fields.values())
                ref = refs.setdefault(key, dict(批次=group, 规范编号=code, 原编号=raw, 来源页=[], **fields))
                if p not in ref["来源页"]:
                    ref["来源页"].append(p)
    codes = {r["规范编号"] for r in refs.values() if standards.CODE.fullmatch(r["规范编号"])}
    try:
        history = standards.histories(sorted(codes)) if codes else {}
    except Exception:
        history = None
    titles = _Titles()
    for ref in refs.values():
        if checkpoint.get():
            checkpoint.get()((list(rows), list(issues), list(gaps)))
        group, code = ref["批次"], ref["规范编号"]
        schedule = periods.get(group, [])
        scopes = {ref["适用范围"]}
        if not _scope(ref["适用范围"]):
            named = {s for _, s, _, _ in schedule if s}
            names = projects.get((group, code), set()) - {""}
            if any(_scope(name) in named for name in names):
                scopes = names
        for scope in sorted(scopes):
            evidence = _evidence(schedule, ref["来源页"], scope)
            row = _resolve_row(dict(ref, 适用范围=scope), (history or {}).get(family(code), []),
                               evidence, titles, history is not None)
            _complete_citations(row, refs.values(), history, evidence)
            if scope != ref["适用范围"]:
                row["按项目拆分"] = True
            row["日期线索"] = [v for p, v in clues.get(group, []) if p in ref["来源页"]]
            rows.append(row)
            issue = _issue(row, evidence)
            if issue:
                issues.append(issue)
            elif row["核查结果"] != "符合":
                reason = " · ".join(filter(None, [code + " " + row["核查结果"], row["候选说明"]]))
                gaps.append(" · ".join([group, "、".join(row["来源页"]), reason]))
    return rows, issues, list(dict.fromkeys(gaps))


def _decision_only(row):
    use = row.get("用途", "")
    return "判定" in use and not re.search(r"方法|(?:试验|检测|检验)依据", use)


def search_items(items, lane, rows, pages, batches):
    """Build lookup-only copies. Never transfer one group's amendment to another."""

    def selected(codes, scope, projects, ids):
        found = []
        local = [
            row for row in rows
            if any(p in row["来源页"] and row["批次"] == batches.get(p, "") for p in scope)
        ]
        if ids is not None:
            local = [row for row in local if row.get("引用ID") in ids]
            codes = list(dict.fromkeys(row["规范编号"] for row in local))
        for code in codes:
            relevant = [row for row in local if row["规范编号"] == code]
            incomplete = bool(code) and family(code) == code
            if incomplete:
                relevant.extend(
                    row for row in local
                    if row["规范编号"] != code and family(row["规范编号"]) == code
                    and row["规范编号"] in standards.retrieval_codes(row.get("引用原文", ""))
                )
            specific = [row for row in relevant if _scope(row.get("适用范围")) in projects]
            if specific:
                relevant = specific
            elif relevant and projects:
                common = [row for row in relevant if not _scope(row.get("适用范围"))]
                if common:
                    relevant = common
                elif incomplete or any(
                    row.get("按项目拆分") or row["核查结果"] in ("编号与题名不符", "跨实施日，项目日期未确定")
                    for row in relevant
                ):
                    continue
                else:
                    # The trial itself cites the number. A different object's
                    # edition cannot validate it or supply a correction.
                    relevant = [dict(row, 检索适用规范号="", 核查结果="项目范围未匹配",
                                     候选来源="仅参考项目原引") for row in relevant]
            if relevant:
                if lane == "B":
                    relevant = [r for r in relevant if "方法" not in r.get("用途", "")
                                or "判定" in r["用途"]]
                elif not projects:
                    relevant = [r for r in relevant if not _decision_only(r)]
                if not relevant:
                    continue
            # If ② has no evidence (e.g. a catalog outage), keep the explicit
            # cited text available. Never assume the latest edition.
            versions = {
                row["检索适用规范号"]
                or (
                    ""
                    if row["核查结果"]
                    in (
                        "试验时已被替代",
                        "试验时尚未实施",
                        "跨实施日，项目日期未确定",
                        "未写版本年份",
                        "编号与题名不符",
                        "编号无法解析",
                        "目录未收录或版本不唯一",
                        "目录版本或替代关系不唯一",
                        "替代日期未取得",
                    )
                    else row["规范编号"] if incomplete else code
                )
                for row in relevant
            } or {code}
            if len(versions) == 1:
                target = versions.pop()
                if target and family(target) != target and target not in found:
                    found.append(target)
                    for row in relevant or [{}]:
                        note = dict(
                            原引=code or row.get("题名", ""), 用途=row.get("用途", ""),
                            项目=row.get("适用范围", ""),
                            版本核查=row.get("核查结果", "版本未核实"),
                            来源=("同组完整引用" if incomplete and row.get("规范编号") != code
                                else row.get("候选来源") or "仅参考原引"),
                            来源页=row.get("来源页", []), 批次=row.get("批次", ""),
                            检索方向="方法" if lane == "A" else "判定",
                        )
                        if row.get("引用ID"):
                            note["引用ID"] = row["引用ID"]
                        if lane == "A" and _decision_only(row):
                            note["待核方法"] = sorted(projects)
                        notes = lookup.setdefault(target, [])
                        if note not in notes:
                            notes.append(note)
        return found

    queries = deepcopy(items)
    for item in queries:
        lookup = {}
        if lane == "A":
            scope = set(item.get("所属页", pages)) & set(pages)
            for trial in item.get("试验项目", []):
                names = {_scope(trial.get(k)) for k in ("项目名称", "项目ID", "试验方法")} - {""}
                trial["引用规范"] = selected(
                    standards.trial_codes(trial), scope, names, trial.get("规范引用ID")
                )
                trial["_resolved"] = True
        else:
            refs = [
                c
                for raw in item.get("判定依据", [])
                for c in standards.retrieval_codes(raw)
            ]
            names = {_scope(t.get("项目名称")) for t in item.get("检测项目", [])} - {""}
            item["判定依据"] = list(dict.fromkeys(
                code for name in sorted(names or {""})
                for code in selected(refs, pages, {name} if name else set(), item.get("判定依据引用ID"))
            ))
        item["_editionNotes"] = lookup
    return queries


def retrieve(items, lane):
    citations, selectors = [], []

    def cite(codes, project, method=""):
        for code in codes:
            citations.append(
                dict(
                    原文检索版本=code,
                    关联项目=project,
                    记录方法=method,
                )
            )

    for item in items:
        if lane == "A":
            for t in item.get("试验项目", []):
                project = t.get("项目名称", "")
                method = t.get("试验方法", "")
                selectors.append(dict(项目=project, 方法=method))
                for value in t.get("相关参数及条件", {}).values():
                    selectors.append(dict(方法=value))
                cite(standards.trial_codes(t), project, method)
        else:
            # Build local search terms only. The approved report JSON remains intact.
            for t in item.get("检测项目", []):
                selectors.append(
                    dict(
                        项目=standards.applicability(t.get("项目名称")),
                        子项=standards.applicability(t.get("子项名称")),
                    )
                )
                for term in standards.applicability(t.get("相关条件")).split():
                    if term not in ("/", "—", "-"):
                        selectors.append(dict(方法=term))
            for key in ("样品名称", "等级", "规格型号"):
                if item.get(key) and item[key] not in ("/", "—", "-"):
                    selectors.append(dict(方法=item[key]))
            for name, value in item.get("其他重要信息", {}).items():
                if re.search(
                    "类别|品种|规格|等级|牌号|型号|尺寸|直径|条件|环境|级配|厚度|材料|代号|类型|筛孔|公称|用途",
                    name,
                ):
                    selectors.append(dict(方法=standards.applicability(value)))
            for raw in item.get("判定依据", []):
                cite(standards.retrieval_codes(raw), "")
    if not citations:
        return [], [], ["未取得规范编号"]
    try:
        indexed, warnings = structured(items, lane)
    except Exception as error:
        indexed, warnings = [], ["结构化资料检索异常 " + type(error).__name__]
    grouped = {}
    used = 0
    if lane == "A":
        # Keep each formula with all variable definitions and applicability.
        # Reserve those across every method before equipment or step lists.
        supplements = [r for r in indexed if "原文片段" in r]
        indexed = [
            {
                **{k: r[k] for k in ("标准号", "关联项目", "记录方法")},
                key: [v],
                "出处": {key: r["出处"][key]},
            }
            for key in ("公式及条件", "修约", "步骤", "设备")
            for r in indexed
            for v in r.get(key, [])
        ]
        # Keep specific test conditions ahead of long step/equipment lists.
        pos = next(
            (i for i, r in enumerate(indexed) if "步骤" in r or "设备" in r),
            len(indexed),
        )
        indexed[pos:pos] = supplements
    for row in indexed:
        code = standards.norm(row["标准号"])
        if not any(r["原文检索版本"] == code for r in citations):
            warnings.append(code + " 与引用版本不一致")
            continue
        if lane == "A" and "原文片段" not in row:
            fragments = [
                dict(
                    原文=json.dumps(
                        {k: v for k, v in row.items() if k != "出处"},
                        ensure_ascii=False,
                        separators=(",", ":"),
                        default=str,
                    ),
                    出处=json.dumps(row["出处"], ensure_ascii=False, default=str),
                )
            ]
        else:
            fragments = row["原文片段"]
        for fragment in fragments:
            size = len(fragment["原文"])
            if used + size > 16000:
                warnings.append(code + " 结构化资料容量不足，部分记录未纳入")
                continue
            dest = grouped.setdefault(code, dict(标准号=code, 原文片段=[]))
            if lane == "B":
                dest["引用来源"] = ["报告侧引用"]
            dest["原文片段"].append(fragment)
            used += size
    if checkpoint.get():
        partial = deepcopy(grouped)
        partial_warnings = list(warnings)
        _annotate(partial, items, lane, partial_warnings)
        checkpoint.get()((list(partial.values()), [], partial_warnings))
    try:
        fallback = {
            r["原文检索版本"]
            for r in citations
            if r["原文检索版本"] not in grouped
            or any(r["原文检索版本"] in m for m in warnings)
        }
        entries, images, gaps = prepare(
            citations, selectors, lane, 32000 - used, items, fallback
        )
    except Exception as exc:
        entries, images, gaps = [], [], ["正文检索异常 " + type(exc).__name__]
    for entry in entries:
        code = entry["标准号"]
        if code in grouped:
            grouped[code]["原文片段"].extend(entry["原文片段"])
        else:
            grouped[code] = entry
    removed = _annotate(grouped, items, lane, gaps)
    if removed:
        images = [image for image in images if not any(image[0].startswith(code + " · ") for code in removed)]
    return (
        list(grouped.values()),
        images,
        list(dict.fromkeys(warnings + gaps)),
    )


def _annotate(grouped, items, lane, gaps):
    removed = set()
    for item in items:
        for code, notes in item.get("_editionNotes", {}).items():
            if code in grouped:
                provenance = grouped[code].setdefault("检索依据", [])
                for note in notes:
                    if note not in provenance:
                        provenance.append(note)
    if lane == "A":
        for code, material in list(grouped.items()):
            notes = material.get("检索依据", [])
            if notes and all(n.get("待核方法") for n in notes):
                topics = {t for n in notes for t in n["待核方法"] if len(t) >= 2}
                if not any(_method_evidence(block, topics) for block in material["原文片段"]):
                    gaps.append(code + " 判定依据未取得对应方法或规范性附录")
                    del grouped[code]
                    removed.add(code)
    return removed


def _method_evidence(block, topics):
    text = compact(block.get("出处", "") + block.get("原文", ""))
    return any(t in text for t in topics) and bool(
        re.search(r"试验方法|测定方法|规范性附录|附录.{0,8}规范性|公式及条件|试验步骤|试验程序|按下式", text)
    )


def confirmed_applicability(replies, materials, versions, pages):
    """Accept only a scoped edition and a quote found in its supplied text."""
    scope = set(pages)
    eligible = {}
    for row in versions:
        if (not row.get("检索适用规范号") or not scope.intersection(row["来源页"])
                or row.get("确认状态") == "仅取文，试验期未确认"):
            continue
        code = standards.norm(row["检索适用规范号"])
        eligible.setdefault(code, set()).add(_scope(row.get("适用范围")))
    fragments = {}
    for material in materials:
        code = standards.norm(material["标准号"])
        if code not in eligible:
            continue
        for fragment in material["原文片段"]:
            source = fragment["出处"].strip()
            original = fragment["原文"].strip()
            if source and not source.startswith("{") and not original.startswith("{"):
                fragments.setdefault((code, source), []).append(re.sub(r"\s+", "", original))

    accepted = []
    for row in replies:
        code = standards.norm(row["规范编号"])
        source = row["出处"].strip()
        original = row["原文引文"].strip()
        quote = re.sub(r"\s+", "", original)
        applies_to = row["适用范围"].strip()
        if len(quote) < 8 or not applies_to:
            continue
        # If different projects received different editions, a quote cannot
        # transfer confirmation to a project covered only by another edition.
        allowed = eligible.get(code, set())
        if "" not in allowed and any(
            project and project not in allowed and project in compact(applies_to)
            for names in eligible.values() for project in names
        ) and not any(name in compact(applies_to) for name in allowed):
            continue
        if not any(quote in block for block in fragments.get((code, source), ())):
            continue
        approved = dict(规范编号=code, 适用范围=applies_to, 出处=source, 原文引文=original)
        if approved not in accepted:
            accepted.append(approved)
    return accepted


def structured(items, lane):
    if lane == "A":
        from .v51_method import methods

        return methods(items)
    from .v51_product import product

    return product(items)


def product_sections(blocks, topics):
    # Rank within the explicitly cited edition. Keep tables, notes and
    # neighboring non-heading continuations attached to matching clauses.
    selected = []
    for i, b in enumerate(blocks):
        heading = re.sub(r"^\s*\d+(?:\.\d+)*\s+", "", b.get("条款", ""))
        name = compact(heading)
        if len(name) < 2 or not any(name in t or t in name for t in topics):
            continue
        selected.append(i)
        for j in range(i + 1, min(i + 5, len(blocks))):
            text = blocks[j]["原文"].lstrip()
            if re.match(r"^#|\d+(?:\.\d+)+\s+", text):
                break
            if text.startswith(("表", "注", "!", "<table")) or blocks[j].get(
                "条款"
            ) == b.get("条款"):
                selected.append(j)
    return list(dict.fromkeys(selected))
