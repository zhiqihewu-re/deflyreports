"""Resolve cited editions and assemble source material without deciding applicability."""

import json
import re
import unicodedata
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
    match = DATE_RANGE.fullmatch(unicodedata.normalize("NFKC", value).strip())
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
        ):
            candidates.append(key)
    return candidates[0] if len(candidates) == 1 else ""


def _pages(raw):
    # A single date may cite more than one page in the existing string field.
    return [s.strip() for s in re.split(r"[,，、;；]", raw) if s.strip()] or [""]


def resolve(info, batches):
    """Only share dates inside an identified batch. Keep ambiguous boundaries visible."""
    refs, periods = {}, {}
    invalid = []
    for item in info.get("试验日期", []):
        period = dates(item.get("日期原文"))
        page = item.get("来源页", "")
        if not period and item.get("日期原文"):
            invalid.append(page + " 试验日期格式不确定")
        if not period:
            continue
        for page in _pages(page):
            owner = batches.get(page, "")
            if isinstance(owner, tuple):
                if len(owner) != 1:
                    invalid.append(page + " 共享页的试验日期无法唯一归属")
                    continue
                owner = owner[0]
            periods.setdefault(owner, []).append((page, period))
    for item in info.get("规范号", []):
        raw = item.get("规范编号", "")
        if citation_absence(raw):
            continue
        code = citation_code(raw)
        for page in (p for raw in item.get("来源页") or [""] for p in _pages(raw)):
            owner = batches.get(page, "")
            for group in owner if isinstance(owner, tuple) else (owner,):
                refs.setdefault(code, {}).setdefault(group, set()).add(page)
    try:
        history = (
            standards.histories([c for c in refs if standards.CODE.fullmatch(c)])
            if refs
            else {}
        )
    except Exception:
        history = None
    rows, issues, gaps = [], [], invalid
    for code, groups in refs.items():
        entries = (history or {}).get(family(code), [])
        exact = [e for e in entries if standards.norm(e["std_code"]) == code]
        entry = exact[0] if len(exact) == 1 else {}
        since = iso(entry.get("implement_date"))
        successors = [
            iso(e.get("implement_date"))
            for e in entries
            if standards.norm(e.get("replaced_code") or "") == code
        ]
        until = min(filter(None, successors), default="")
        for batch, pages in groups.items():
            values = periods.get(batch, [])

            def check(values):
                if not standards.CODE.fullmatch(code):
                    return "编号无法解析", False
                if code == family(code):
                    return "未写版本年份", True
                if history is None:
                    return "查库失败", False
                if not values:
                    return "实施日期或试验日期未取得", False
                lo = min(v[0] for _, v in values).isoformat()
                hi = max(v[1] for _, v in values).isoformat()
                if until and lo >= until and len(successors) == 1 and len(exact) <= 1:
                    return "试验时已被替代", True
                if until and lo < until <= hi:
                    return "跨实施日，项目日期未确定", False
                if not entry:
                    return "目录未收录或版本不唯一", False
                if not since:
                    return "实施日期或试验日期未取得", False
                if hi < since:
                    return "试验时尚未实施", True
                if lo < since:
                    return "跨实施日，项目日期未确定", False
                if len(successors) > 1:
                    return "替代关系不唯一", False
                if (entry.get("is_superseded") or successors) and not until:
                    return "替代日期未取得", False
                return "符合", False

            def resolved(evidence):
                status, bad = check(evidence)
                target = code if status == "符合" else ""
                if bad:
                    target = _edition(code, entries, evidence)
                return status, bad, target

            status, _ = check(values)
            grouped = {}
            for page in sorted(pages):
                local = [(p, v) for p, v in values if p == page]
                evidence = (
                    local
                    if local and (status.startswith("跨") or family(code) == code)
                    else values
                )
                origins, days = grouped.setdefault(resolved(evidence), ([], {}))
                origins.append(page)
                days.update({(p, str(a), str(b)): None for p, (a, b) in evidence})
            for (status, bad, target), (origins, days) in grouped.items():
                basis = "、".join(" ".join(d) for d in days)
                rows.append(
                    dict(
                        规范编号=code,
                        检索适用规范号=target,
                        实施日期=since,
                        替代日期=until,
                        核查结果=status,
                        来源页=origins,
                        日期依据=basis,
                        批次=batch,
                    )
                )
                if bad:
                    issues.append(
                        dict(
                            问题描述=f"{code} {status}",
                            批次=batch,
                            原件位置=origins,
                            依据=f"{basis} 实施日期 {since} 替代日期 {until}",
                        )
                    )
                elif status != "符合":
                    gaps.append(
                        " · ".join(
                            filter(
                                None, [batch, "、".join(origins), code + " " + status]
                            )
                        )
                    )
    return rows, issues, gaps


def search_items(items, lane, rows, pages, batches):
    """Build lookup-only copies. Never transfer one group's amendment to another."""

    def selected(codes, scope):
        found = []
        for code in codes:
            relevant = [
                row
                for row in rows
                if row["规范编号"] == code
                and any(
                    p in row["来源页"] and row["批次"] == batches.get(p, "")
                    for p in scope
                )
            ]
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
                    )
                    else code
                )
                for row in relevant
            } or {code}
            if len(versions) == 1:
                target = versions.pop()
                if target and family(target) != target and target not in found:
                    found.append(target)
        return found

    queries = deepcopy(items)
    for item in queries:
        if lane == "A":
            scope = set(item.get("所属页", pages)) & set(pages)
            for trial in item.get("试验项目", []):
                trial["引用规范"] = selected(standards.trial_codes(trial), scope)
                trial["_resolved"] = True
        else:
            refs = [
                c
                for raw in item.get("判定依据", [])
                for c in standards.retrieval_codes(raw)
            ]
            item["判定依据"] = selected(refs, pages)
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
    return (
        list(grouped.values()),
        images,
        list(dict.fromkeys(warnings + gaps)),
    )


def confirmed_applicability(replies, materials, versions, pages):
    """Accept only a scoped edition and a quote found in its supplied text."""
    scope = set(pages)
    eligible = {
        standards.norm(row["检索适用规范号"])
        for row in versions
        if row["检索适用规范号"] and scope.intersection(row["来源页"])
    }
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
