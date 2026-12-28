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
        verified = card.get("refs")
        # Intersect explicitly supplied page IDs with verified references and review scope.
        # A displayed group range, a decimal in prose or a guessed page is never evidence.
        hits = {}
        for position in positions:
            if not isinstance(position, str):
                continue
            matches = re.finditer(
                r"(?:^|页(?:ID)?[ ：:]*)\s*([1-9]\d{0,3}\.[1-9]\d{0,3})(?![\d.])", position, re.I
            )
            for match in matches:
                ref = match[1]
                if isinstance(verified, (list, tuple)) and ref in verified and ref in scope:
                    hits.setdefault(ref, []).append(position[match.end():])
        targets = []
        field = raw.get("检测项目")
        for ref, fragments in hits.items():
            index, page = map(int, ref.split("."))
            quotes = re.findall("“([^”\n]{2,60})”", " ".join(fragments))
            label = field.strip() if isinstance(field, str) else ""
            if not label and len(quotes) == 1:
                label = quotes[0].strip()
            targets.append(Anchor(index - 1, page, label if 2 <= len(label) <= 96 else "", "weak_param"))
        if not targets:
            anchors.append(Anchor(-1, 0, reason="unresolvable_document"))
        else:
            anchors.append(targets[0] if len(targets) == 1 else targets)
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
        group = []
        targets = anchor if isinstance(anchor, list) and anchor and isinstance(anchor[0], Anchor) else [anchor]
        for anchor in targets:
            a = anchor if isinstance(anchor, Anchor) else Anchor(*anchor)
            cmd = command(number, rule, a)
            cmd["issue_number"] = number
            if not group:
                commands.append(cmd)
            else:
                group[0].setdefault("additional_locations", []).append(cmd)
            group.append(cmd)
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
                cmd["page_verified"] = True
                cmd["source_page"] = page.number + 1
                if cmd["location_status"] == "resolved":
                    groups[(page.number, tuple(cmd["bbox"]))].append((number, cmd))
                else:
                    # A source page can be verified even when the scan lacks a text layer.
                    # No fabricated coordinates or numerical matches.
                    missing.append(cmd)
            occupied = {}
            for (n, box), group in groups.items():
                page = doc[n]
                if n not in occupied:
                    occupied[n] = [pdf.Rect(b[:4]) for b in page.get_text("blocks")]
                draw(page, pdf.Rect(box), group, occupied[n])
            # Page notes carry the actual text without guessing a rectangle on scans.
            notes = defaultdict(list)
            for cmd in missing:
                notes[cmd["page_num"]].append(cmd)
            for page_num, entries in notes.items():
                page = doc[page_num]
                note = page.add_text_annot((8, 8), "\n\n".join(c["comment"] for c in entries))
                note.set_info(title="审查意见（页级，待核实）")
                note.update()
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
    locations = [v for cmd in commands for v in (cmd, *cmd.get("additional_locations", []))]
    result.setdefault("meta", {})["annotationCounts"] = {
        "issues": len(commands),
        "references": len(locations),
        "verifiedPages": sum(bool(v.get("page_verified")) for v in locations),
        "resolved": sum(v["location_status"] == "resolved" for v in locations),
        "pending": sum(v["location_status"] != "resolved" for v in locations),
    }
    if assets:
        result["annotated_pdf_url"] = result["annotated_pdf_urls"][0]["url"]
    result["annotation_status"] = (
        "complete"
        if all(v["location_status"] == "resolved" for v in locations)
        else "partial"
    )
    return assets
