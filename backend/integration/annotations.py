"""Bind legacy annotations to accepted files and published issue order."""

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass

from ..print_report import PDF_LOCK, pdf
from .projection import PREFIX


@dataclass(frozen=True)
class Anchor:
    index: int
    page: int
    text: str = ""
    method: str = "strong_quote_page"
    reason: str = ""


def from_manifest(manifest):
    """Use original references only. Display locations may contain inferred group pages."""
    cards = manifest.get("result", {}).get("findings", [])
    if not cards:
        return []
    by_id = {}
    for card in cards:
        oid = card.get("opinionId")
        if oid is not None:
            by_id[oid] = None if oid in by_id else card
    scope = set(manifest["scope"])
    anchors = []
    for issue in manifest["report"]["issues"]:
        card = by_id.get(issue.get("key")) or {}
        raw = card.get("original") or {}
        pos = raw.get("原件位置") or []
        positions = pos if isinstance(pos, list) else [pos]
        refs = (
            list(dict.fromkeys(positions))
            if all(isinstance(x, str) for x in positions)
            else []
        )
        verified = card.get("refs")
        if (
            len(refs) != 1
            or not re.fullmatch(r"[1-9]\d{0,3}\.[1-9]\d{0,3}", refs[0])
            or refs[0] not in scope
            or not isinstance(verified, (list, tuple))
            or refs[0] not in verified
        ):
            anchors.append(Anchor(-1, 0, reason="unresolvable_document"))
            continue
        index, page = map(int, refs[0].split("."))
        # The reported field is a weak anchor, never treat issue prose or the basis as a quotation.
        field = raw.get("检测项目")
        field = field.strip() if isinstance(field, str) else ""
        anchors.append(
            Anchor(index - 1, page, field if len(field) >= 2 else "", "weak_param")
        )
    return anchors


def command(number, rule, a):
    return {
        "action": "box",
        "page_num": max(a.page - 1, 0),
        "bbox": [0, 0, 0, 0],
        "color": "red",
        "opacity": 0.3,
        "comment": f"问题{number}：" + rule["display_name"],
        "param_name": a.text if a.method == "weak_param" else "",
        "rule_id": "",
        "severity": "",
        "document_id": f"d{a.index + 1}" if a.index >= 0 else "",
        "location_status": "unresolved",
        "location_method": "",
        "confidence": "",
        "reason": a.reason or "quote_miss",
        "matched_row_text": "",
        "cell_slice_status": "",
        "fill_color": "",
        "ink_color": "",
        "category": "",
        "bbox_kind": "",
        "bbox_coverage_ratio": None,
        "anchor_verified": None,
        "merged_with": [],
    }


def spaced_hit(page, text):
    """Accept only CJK character spacing within one line, never across cells."""
    if not re.fullmatch(r"[一-鿿]{2,40}", text):
        return []
    possible = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            raw = "".join(s["text"] for s in line["spans"]).strip()
            if text in re.sub(r"[ \u3000]", "", raw):
                possible.append((raw, line))
    if len(possible) != 1:
        return []
    raw, line = possible[0]
    if (
        len(line["spans"]) != 1
        or line["dir"] != (1.0, 0.0)
        or not re.fullmatch("[ \u3000]?".join(text), raw)
    ):
        return []
    return page.search_for(raw)


def visible_match(page, rect, text, cache):
    """Reject invisible text layers and later objects covering the matched glyphs."""
    if page.number not in cache:
        cache[page.number] = (page.get_texttrace(), page.get_bboxlog())
    spans, objects = cache[page.number]
    chars = []
    for span in spans:
        if not rect.intersects(pdf.Rect(span["bbox"])):
            continue
        for code, _, _, bounds in span["chars"]:
            glyph = pdf.Rect(bounds)
            center = (glyph.tl + glyph.br) / 2
            if not rect.contains(center) or chr(code).isspace():
                continue
            if span["type"] == 3 or span["opacity"] < 0.1:
                return False
            if any(
                kind in {"fill-path", "fill-image", "fill-shade"}
                and pdf.Rect(box).contains(center)
                for kind, box in objects[span["seqno"] + 1 :]
            ):
                return False
            chars.append(chr(code))
    return "".join(chars) == "".join(text.split())


def locate(page, anchor, cmd, cache=None):
    text = anchor.text.strip()
    if not text:
        cmd["reason"] = "unverified_quote"
        return
    hits = page.search_for(text)
    spaced = False
    if not hits and anchor.method == "weak_param":
        hits = spaced_hit(page, text)
        spaced = bool(hits)
    if len(hits) > 1:
        cmd.update(location_status="needs_review", reason="ambiguous")
        return
    if not hits:
        return
    rect = hits[0]
    # MuPDF substring searches must not turn 15 into a hit on 115 or 15.2.
    if (text[0].isdigit() or text[-1].isdigit()) and any(
        pdf.Rect(w[:4]).intersects(rect)
        and (w[0] < rect.x0 - 0.5 or w[2] > rect.x1 + 0.5)
        for w in page.get_text("words")
    ):
        cmd.update(reason="value_guard_miss", anchor_verified=False)
        return
    matched = page.get_textbox(rect + (-0.25, -0.25, 0.25, 0.25)).strip()
    if (
        (re.sub(r"[ \u3000]", "", matched) if spaced else matched) != text
        or rect.is_empty
        or not (page.rect * page.derotation_matrix).contains(rect)
        or not visible_match(page, rect, text, cache if cache is not None else {})
    ):
        cmd.update(reason="unverified_quote", anchor_verified=False)
        return
    if anchor.method == "weak_param":
        # A substring of another parameter (e.g. strength vs flexural strength) is unsafe.
        normalized = [
            re.sub(r"[ \u3000]", "", line.strip())
            for line in page.get_text().splitlines()
        ]
        expected = re.sub(r"[ \u3000]", "", text)
        lines = [line for line in normalized if expected in line]
        if lines != [expected]:
            cmd.update(location_status="needs_review", reason="ambiguous")
            return
    cmd.update(
        bbox=list(rect),
        location_status="resolved",
        location_method=anchor.method,
        confidence="low",
        reason="",
        bbox_kind="region",
        anchor_verified=True,
    )


def draw(page, rect, group, occupied):
    numbers = [str(n) for n, _ in group]
    lead = group[0][1]
    label = "问题" + "/".join(numbers)
    for n, cmd in group:
        cmd["merged_with"] = [v for v in numbers if v != str(n)]
    lead["comment"] = label + "：" + lead["comment"].split("：", 1)[1]
    note = page.add_rect_annot(rect)
    note.set_colors(stroke=(0.8, 0.05, 0.08))
    note.set_border(width=1.1)
    note.set_info(content=lead["comment"])
    note.update()
    # Fit a visible numbered label only into whitespace. The annotation retains the full comment.
    width = 9 * (len(label) + 1)
    bounds = page.rect * page.derotation_matrix
    for x, y in [
        (rect.x1 + 4, rect.y0),
        (rect.x0 - width - 4, rect.y0),
        (rect.x0, rect.y0 - 17),
        (rect.x0, rect.y1 + 3),
    ]:
        box = pdf.Rect(x, y, x + width, y + 14)
        if bounds.contains(box) and not any(box.intersects(b) for b in occupied):
            page.insert_text(
                (x + 2, y + 10),
                label,
                fontsize=9,
                fontname="china-s",
                color=(0.8, 0.05, 0.08),
            )
            occupied.append(box)
            break


def appendix(doc, missing, original):
    reasons = {
        "ambiguous": "多处或非独立命中",
        "quote_miss": "未找到原文",
        "unverified_quote": "缺少可靠的原文锚点",
        "value_guard_miss": "数值与原文不一致",
    }
    for i, cmd in enumerate(missing):
        if i % 20 == 0:
            page = doc.new_page(width=595, height=842)
            page.insert_text(
                (35, 49), "未定位问题清单", fontname="china-s", fontsize=16
            )
        y = 80 + 36 * (i % 20)
        title = cmd["comment"].replace("\n", " ")
        page.insert_text(
            (35, y),
            title[:49] + ("…" if len(title) > 49 else ""),
            fontname="china-s",
            fontsize=10,
        )
        page.insert_text(
            (35, y + 14),
            f"{'原件' if original else '转换件'}第 {cmd['page_num'] + 1} 页 · "
            + reasons.get(cmd["reason"], "请人工核实"),
            fontname="china-s",
            fontsize=9,
            color=(0.32, 0.36, 0.42),
        )


def annotate(key, folder, sources, anchors, result, converted=False):
    assets = {}
    commands = result["annotation_commands"]
    if not anchors:
        return assets
    if len(anchors) != len(result["rule_summary"]):
        raise ValueError("定位指令与审查条目不一致")
    files = defaultdict(list)
    for number, (anchor, rule) in enumerate(
        zip(anchors, result["rule_summary"], strict=True), 1
    ):
        a = anchor if isinstance(anchor, Anchor) else Anchor(*anchor)
        cmd = command(number, rule, a)
        commands.append(cmd)
        if (
            not 0 <= a.index < len(sources)
            or not 1 <= a.page <= sources[a.index]["pages"]
        ):
            cmd.update(reason="unresolvable_document", document_id="")
        elif not sources[a.index]["original"] and not converted:
            cmd.update(reason="unverified_quote")
        else:
            files[a.index].append((number, a, cmd))
    for index, items in sorted(files.items()):
        source = sources[index]
        raw = (folder / f"{index}.pdf").read_bytes()
        if hashlib.sha256(raw).hexdigest() != source["pdf_sha256"]:
            raise ValueError("标注源文件版本不一致")
        groups = defaultdict(list)
        missing = []
        with PDF_LOCK, pdf.open(stream=raw, filetype="pdf") as doc:
            if len(doc) != source["pages"]:
                raise ValueError("标注页数不一致")
            cache = {}
            for number, a, cmd in items:
                page = doc[cmd["page_num"]]
                locate(page, a, cmd, cache)
                if cmd["location_status"] == "resolved":
                    groups[(page.number, tuple(cmd["bbox"]))].append((number, cmd))
                else:
                    missing.append(cmd)
            occupied = {}
            for (n, box), group in groups.items():
                page = doc[n]
                if n not in occupied:
                    occupied[n] = [pdf.Rect(b[:4]) for b in page.get_text("blocks")]
                draw(page, pdf.Rect(box), group, occupied[n])
            appendix(doc, missing, source["original"])
            body = doc.tobytes(garbage=3, deflate=True)
            with pdf.open(stream=body, filetype="pdf") as check:
                if len(check) != source["pages"] + (len(missing) + 19) // 20:
                    raise ValueError("标注附录页数不一致")
                for (n, box), group in groups.items():
                    p = check[n]
                    if not any(
                        note.type[0] == pdf.PDF_ANNOT_SQUARE
                        and note.info["content"] == group[0][1]["comment"]
                        and max(
                            abs(a - b)
                            for a, b in zip(
                                note.rect + note.rect_delta, box, strict=True
                            )
                        )
                        < 0.1
                        for note in p.annots()
                    ):
                        raise ValueError("标注回读失败")
            assets[str(index)] = body
        result["annotated_pdf_urls"].append(
            {
                "filename": source["name"],
                "url": f"{PREFIX}/annotated-pdf/{key}?doc={index}",
            }
        )
    if assets:
        result["annotated_pdf_url"] = result["annotated_pdf_urls"][0]["url"]
    result["annotation_status"] = (
        "complete"
        if all(c["location_status"] == "resolved" for c in commands)
        else "partial"
    )
    return assets
