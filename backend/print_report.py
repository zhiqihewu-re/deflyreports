"""Searchable public review, retaining the original format for legacy receipts."""
from collections import Counter
from html import escape
from threading import Lock
import unicodedata

import pymupdf as pdf

from . import print_engine
from .public_report import CORE_FIELDS, CORE_VALUES, CORE_CHECKS, PROBLEM_FIELDS

PDF_LOCK = Lock()
ENGINE = "weasyprint"
TEMPLATE = "defly-long-4"
PAGED_TEMPLATE = "defly-paged-1"
PAGED_CSS = """
@page { size: 760pt 1075pt; margin: 32pt 29pt 42pt;
    @bottom-center { content: counter(page) " / " counter(pages); color: #586c87; font-size: 9pt; }
}
thead { display: table-header-group; }
tr { break-inside: avoid; }
html, body, table, th, td { font-variant-ligatures: none; }
"""
CSS = """
@page { size: 760pt 14000pt; margin: 26pt 29pt; }
body { margin: 0; font: 10.5pt/1.6 ReportSans; color: #17273f; }
h1,h2,h3,h4 { margin: 12pt 0 4pt; line-height: 1.35; color: #17273f; break-after: avoid; }
h1 { margin: 0; padding-bottom: 10pt; border-bottom: 1.5pt solid #195bd8; font-size: 20pt; }
h2 { font-size: 15pt; }
h3 { font-size: 12pt; }
h4 { font-size: 11pt; }
p { margin: 3pt 0 5pt; }
p,li,th,td,h1,h2,h3,h4,dt,dd { overflow-wrap: anywhere; white-space: pre-wrap; }
table { width: 100%; table-layout: fixed; border-collapse: collapse; margin: 4pt 0 9pt; font-size: 9pt; }
td,th { text-align: left; vertical-align: top; border: .55pt solid #dfe6f0; padding: 5pt 6pt; }
th { background: #edf4ff; color: #17273f; }
thead { display: table-row-group; }
ul { margin: 4pt 0 8pt; padding-left: 14pt; }
.brand { color: #195bd8; font-weight: bold; margin: 0 0 4pt; }
.major { font-weight: bold; color: #17273f; background: #edf4ff; border-left: 2pt solid #195bd8; padding: 6pt 9pt; }
.location, .profile th { color: #586c87; }
.profile { margin: 0 0 4pt; font-size: 10.5pt; }
.profile th, .profile td { border: 0; border-bottom: .55pt solid #dfe6f0; padding: 4pt 6pt 4pt 0; }
.profile th { background: transparent; font-weight: normal; }
.grade-虚假,.grade-不实 { color: #922a33; font-weight: bold; }
.grade-不规范 { color: #84470c; font-weight: bold; }
"""


def compose(report):
    paged = report.get("paginated")
    full = report.get("fullText")
    parts = []
    expected = []

    def value(text):
        text = str(text or "")
        if text:
            expected.append("".join(text.split()))
        # Use distinct font runs for hyphens that share a glyph in ReportSans.
        # A distinct font run preserves both code points in PDF text extraction.
        rendered = escape(text)
        if full:
            for ch in ("\u2010", "\u2011"):
                rendered = rendered.replace(ch, f'<span style="font-family: DejaVu Sans">{ch}</span>')
        return rendered

    def element(tag, text, css=""):
        if text:
            parts.append(f'<{tag} class="{css}">{value(text)}</{tag}>')

    def table(headers, widths, rows, grades=()):
        if not rows:
            return
        parts.append("<table><colgroup>" + "".join(f'<col style="width:{w}%">' for w in widths)
                     + "</colgroup><thead><tr>" + "".join(f"<th>{value(h)}</th>" for h in headers)
                     + "</tr></thead><tbody>")
        def split_cell(cell, width):
            if not paged or not cell:
                return [cell]
            # Bound even a single table row with many explicit line breaks.
            chunks, current = [], ""
            for ch in cell:
                if len(current) >= width * 12 or current.count("\n") >= 18:
                    chunks.append(current)
                    current = ""
                current += ch
            return [*chunks, current]
        for i, row in enumerate(rows):
            columns = [split_cell(cell, width) for cell, width in zip(row, widths)]
            for j in range(max(map(len, columns))):
                cells = []
                for k, column in enumerate(columns):
                    cell = column[j] if j < len(column) else ""
                    if grades and j and k in (0, 2) and len(column) == 1:
                        cell = column[0]
                    cells.append(f"<td>{value(cell) if cell else ('' if j else '—')}</td>")
                if grades:
                    cells[0] = cells[0].replace("<td>", f'<td class="grade-{escape(grades[i], quote=True)}">', 1)
                parts.append("<tr>" + "".join(cells) + "</tr>")
        parts.append("</tbody></table>")

    def issue(item):
        if full:
            element("h4", item["grade"] + " · " + item["key"])
            element("p", item["listSummary"])
            element("p", item["notice"], "location")
            element("p", "核查依据　" + item["basis"] if item["basis"] else "")
            element("p", item["location"]["text"], "location")
            return
        parts.append(f'<h4><span class="grade-{escape(item["grade"], quote=True)}">{value(item["grade"])}</span> · {value(item["summary"])}</h4>')
        if item["detail"] and item["detail"] != item["summary"]:
            element("p", item["detail"])
        if item["basis"]:
            element("p", "核查依据　" + item["basis"])
        element("p", item["location"]["text"], "location")

    def sentences(items):
        return "\n".join(s for s in items if s)

    def metadata(fields, wide=False):
        values = [(label, content) for label, content in fields if content]
        if not values:
            return
        parts.append('<table class="profile"><colgroup><col style="width:15%"><col style="width:35%">'
                     '<col style="width:15%"><col style="width:35%"></colgroup><tbody>')
        index = 0
        while index < len(values):
            label, content = values[index]
            index += 1
            if wide or label == "工程名称" or index == len(values) or values[index][0] == "工程名称":
                parts.append(f'<tr><th>{value(label)}</th><td colspan="3">{value(content)}</td></tr>')
            else:
                second, other = values[index]
                index += 1
                parts.append(f"<tr><th>{value(label)}</th><td>{value(content)}</td>"
                             f"<th>{value(second)}</th><td>{value(other)}</td></tr>")
        parts.append("</tbody></table>")

    element("p", "Defly", "brand")
    element("h1", report["name"] + " 审查意见")
    element("h2", "受审材料信息")
    for profile in report["profiles"]:
        metadata(profile.items())
    metadata([
        ("受审文件", "、".join(doc["name"] for doc in report["documents"])),
        ("材料页数", " · ".join(f"{m['name']} {m['pages']} 页" for m in report["materials"])),
        ("审查完成时间", report["completed"]),
        ("材料引用规范", "、".join(row["code"] for row in report["standards"] if row["cited"])),
    ], wide=True)
    element("h2", "审查概述")
    element("p", report["overview"], "major")
    element("p", report["bounds"])
    element("h2", "问题分级表")
    table(report["problemColumns"] if full else PROBLEM_FIELDS, (13, 63, 24), [
        (item["grade"] + ("\n" + item["key"] if full else ""),
         item["listSummary"] + ("\n" + item["notice"] if item["notice"] else "") if full
         else item.get("listSummary", item["summary"]), item["location"]["text"]) for item in report["issues"]
    ], [item["grade"] for item in report["issues"]])
    if not report["issues"]:
        element("p", report["empty"])
    element("h2", "审查明细")
    for n, section in enumerate(report["sections"], 1):
        items = [item for item in report["issues"] if item["section"] == n]
        element("h3", "一二三四五"[n - 1] + "、" + section["title"])
        for fact in section.get("facts", []):
            element("p", fact)
        for transfer in section.get("transfers", []):
            element("p", transfer, "location")
        for gap in section.get("gaps", []):
            element("p", "范围说明　" + gap, "location")
        if n == 2 and not report["generalOnly"]:
            element("p", sentences([report["standardSummary"], *[
                " · ".join(dict.fromkeys(filter(None, (
                    item["summary"], item["detail"], item["basis"], item["location"]["text"],
                )))) for item in items
            ]]))
            items = []
            if report.get("versionChecks"):
                element("h4", "原件引用与版本核查")
                for check in report["versionChecks"]:
                    element("p", check)
            element("h4", "模型引文与系统比对" if full else "正确适用规范")
            confirmed = [s for s in report["standards"] if s["evidence"]]
            if not confirmed:
                element("p", "模型未提供规范引文。" if full else "未取得经规范原文确认的适用规范。")
            element("p", "、".join(standard["code"] for standard in confirmed))
            if paged:
                for standard in confirmed:
                    for row in standard["evidence"]:
                        element("p", " · ".join(filter(None, [standard["code"], row.get("status"), row["purpose"],
                                f"第{row['group']}组" if full else "", row["scope"],
                                row["source"], row["quote"], row["location"]["text"]])))
        elif n == 3:
            for note in report["technicalNotes"]:
                element("p", note)
        elif n == 4 and report["core"]:
            table(CORE_FIELDS, (25, 15, 15, 15, 15, 15), [
                [row[key] for key in CORE_VALUES] for row in report["core"]
            ])
            for row in report["core"]:
                element("h4", row["item"])
                for label, field in CORE_CHECKS:
                    if row[field]:
                        element("p", label + "　" + row[field])
                element("p", row["location"]["text"], "location")
        elif n == 5:
            if full:
                for row in report["originals"]:
                    element("p", " · ".join(filter(None, ["原报告结论", row["report"], row["content"],
                                                          row["conditions"], row["location"]["text"]])))
            opinions = [item["content"] for item in report["opinions"]]
            conclusion = sentences([
                *["　".join(filter(None, (item["report"] if len(opinions) > 1 else "", item["content"])))
                  for item in report["opinions"]],
                *[item["detail"] or item["summary"] for item in items
                  if item["detail"] not in opinions and item["summary"] not in opinions],
            ])
            element("p", conclusion or section["message"])
            continue
        if not items and (
            n == 1 or n == 2 and report["generalOnly"] or n == 3 and not report["technicalNotes"]
            or n == 4 and not report["core"]
        ):
            element("p", section["message"])
        for item in items:
            issue(item)
    style = print_engine.FONT_CSS + CSS + (PAGED_CSS if paged else "")
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><style>' + style + "</style><body>" + "".join(parts) + "</body></html>", expected


def verify_paged(document, expected):
    def compact(value):
        return "".join(unicodedata.normalize("NFKC", value).split()).replace("\u00ad", "")
    # Use PDF content-stream order. Plain text extraction can interleave cells
    # with adjacent columns and includes repeated running headers and footers.
    body = []
    for page in document:
        chars = []
        for run in page.get_texttrace():
            for code, glyph, _, box in run["chars"]:
                char = chr(code)
                if not char.isspace():
                    if glyph == 0 or char == "\ufffd" or not page.rect.contains(pdf.Point((box[0]+box[2])/2, (box[1]+box[3])/2)):
                        raise ValueError("分页 PDF 正文缺字或超出页面")
                    if box[1] < page.rect.height - 40:
                        chars.append(char)
        if not chars:
            raise ValueError("分页 PDF 正文为空")
        body.extend(chars)
    rendered = compact("".join(body))
    for value, count in Counter(map(compact, expected)).items():
        if value and rendered.count(value) < count:
            raise ValueError("分页 PDF 正文回读与审查结果不一致")


def build_pdf(report, version):
    html, expected = compose(report)
    raw = print_engine.render(html)
    with PDF_LOCK, pdf.open(stream=raw, filetype="pdf") as source, pdf.open() as output:
        if report.get("paginated"):
            source.set_metadata({"title": "检测报告审查意见", "subject": version, "producer": PAGED_TEMPLATE})
            payload = source.tobytes(garbage=3, deflate=True)
            with pdf.open(stream=payload, filetype="pdf") as check:
                verify_paged(check, expected)
            return payload
        clips = []
        for page in source:
            # The renderer lays out bounded strips. Remove empty space and join
            # their vector content into a single page within the PDF size limit.
            boxes = [pdf.Rect(word[:4]) for word in page.get_text("words")]
            boxes.extend(drawing["rect"] for drawing in page.get_drawings()
                         if not drawing["rect"].is_empty and drawing["rect"] != page.rect)
            if boxes:
                top = max(0, min(box.y0 for box in boxes) - 8)
                bottom = min(page.rect.height, max(box.y1 for box in boxes) + 8)
                clips.append((page.number, pdf.Rect(0, top, page.rect.width, bottom)))
            if any(glyph == 0 and not chr(code).isspace()
                   for run in page.get_texttrace() for code, glyph, *_ in run["chars"]):
                raise ValueError("正文缺字")
        if not clips:
            raise ValueError("正文为空")
        height = sum(clip.height for _, clip in clips) + 28
        ratio = min(1, 14300 / height)
        sheet = output.new_page(width=clips[0][1].width * ratio, height=height * ratio)
        y = 14 * ratio
        for index, clip in clips:
            bottom = y + clip.height * ratio
            sheet.show_pdf_page(pdf.Rect(0, y, clip.width * ratio, bottom), source, index, clip=clip)
            y = bottom
        output.set_metadata({"title": "检测报告审查意见", "subject": version, "producer": TEMPLATE})
        body = "".join(sheet.get_text().split())
        if "�" in body or any(body.count(value) < n for value, n in Counter(expected).items() if value):
            raise ValueError("单页 PDF 正文回读与审查结果不一致")
        return output.tobytes(garbage=3, deflate=True)
