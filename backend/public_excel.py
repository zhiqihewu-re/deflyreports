"""Workbook export of the public review."""
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink

from .public_report import CORE_FIELDS, CORE_VALUES, CORE_CHECKS, PROBLEM_FIELDS


def workbook(report, version):
    book = Workbook()
    book.remove(book.active)
    book.properties.identifier = version
    book.properties.creator = "Defly"
    written = {}
    full = report.get("fullText")
    reading = report.get("reading") or {}
    standard_issues = reading.get("standardIssues", [])
    continuation = []

    def sheet(name, headers, widths, rows):
        target = book.create_sheet(name)
        values = [headers, *rows]
        if name != "超长文本续行":
            # UTF-16 Excel cells have a hard capacity. Preserve every segment,
            # with the source sheet, issue identifier, cell and explicit order.
            for i, row in enumerate(values[1:], 2):
                short = list(row)
                for j, value in enumerate(row, 1):
                    if isinstance(value, str) and len(value.encode("utf-16-le")) > 65534:
                        short[j - 1] = value[:16000]
                        for start in range(16000, len(value), 16000):
                            continuation.append((name, row[10] if full and name == "问题清单" else "",
                                                 str(i), headers[j-1], str(start // 16000 + 1),
                                                 value[start:start + 16000]))
                values[i-1] = tuple(short)
        for i, row in enumerate(values, 1):
            for j, value in enumerate(row, 1):
                value = str(value) if value is not None else ""
                if len(value) > 32767:
                    raise ValueError("Excel 单元格超出容量")
                if value:
                    cell = target.cell(i, j, value)
                    cell.data_type = "s"
                    cell.alignment = Alignment(wrap_text=True, vertical="center")
                    if i == 1:
                        cell.font = Font(bold=True, color="17273F")
                        cell.fill = PatternFill("solid", fgColor="EDF4FF")
                    elif name == "问题清单" and j == 7 and full:
                        cell.font = Font(bold=True, color="17273F")
                    elif name == "问题清单" and j == 1:
                        color = {"虚假风险": "922A33", "不实风险": "922A33", "不规范行为": "84470C"}.get(value)
                        if color:
                            cell.font = Font(bold=True, color=color)
        for i, width in enumerate(widths, 1):
            target.column_dimensions[get_column_letter(i)].width = width
        target.freeze_panes = "A2"
        if len(values) > 1:
            target.auto_filter.ref = target.dimensions
        written[name] = values

    sheet("整体分析", ("项目", "内容"), (23, 82), [
        ("受审任务", report["name"]), ("审查状态", report["state"]), ("审查完成时间", report["completed"]),
        ("整体分析", report["overview"]), ("范围说明", report["bounds"]),
        *[("受审文件", doc["name"]) for doc in report["documents"]],
        *[("材料页数", f"{m['name']} {m['pages']} 页") for m in report["materials"]],
        *[(name, value) for profile in report["profiles"] for name, value in profile.items()],
        *[(section["title"] + " · 缺口", gap) for section in report["sections"] for gap in section.get("gaps", [])],
    ])
    grade, summary, location = PROBLEM_FIELDS
    ids = bool(report.get("paginated"))
    if full:
        sheet("问题清单", ("等级", "序号", "板块", "问题项", "检测项目", "子项名称", "问题说明",
                         "核查依据", "原件位置", "原文建议", "追溯编号", "原始位置", "补答前原文", "来源"),
              (16, 9, 22, 36, 32, 24, 64, 48, 35, 40, 20, 42, 48, 16), [
            (f.get("gradeLabel", f["grade"]), str(f.get("number", i)), report["sections"][f["section"] - 1]["title"],
             f["title"], f["project"], f["subproject"], f["detail"], f["basis"],
             f["location"]["text"], f["action"], f["key"], entry["location"]["text"],
             entry.get("initialDetail", ""), "模型审查")
            for i, entry in enumerate(report["issues"], 1)
            for f in [{**entry, **entry.get("display", {})}]
        ] + [
            ("", s["number"], report["sections"][1]["title"], "", "", "", s["detail"],
             s["basis"], s["location"]["text"], "", s["number"], s["location"]["text"], "", "规范核查")
            for s in standard_issues
        ])
        sheet("资料转交", ("板块", "转交记录"), (22, 100), [
            (s["title"], t) for s in report["sections"] for t in s.get("transfers", [])
        ])
        book["资料转交"].sheet_state = "hidden"
    else:
        sheet("问题清单", (grade, "审查板块", summary, "问题说明", "核查依据", location, "原文建议") + (("编号",) if ids else ()),
              (12, 20, 42, 55, 48, 35, 40) + ((20,) if ids else ()), [
            (f["grade"], report["sections"][f["section"] - 1]["title"], f["summary"], f["detail"],
             f["basis"], f["location"]["text"], f["action"]) + ((f["key"],) if ids else ()) for f in report["issues"]
        ])
    sheet("审查结论", ("项目", "报告编号", "内容", "原文位置"), (18, 24, 80, 36), [
        *[(r["kind"], r["report"], r["content"], "") for r in report["opinions"]],
        *[("原报告结论", r["report"], " · ".join(filter(None, (r["content"], r["conditions"]))), r["location"]["text"])
          for r in report["originals"]],
        *[("原文建议", "", action, "") for action in report["actions"]],
    ] or [("结论审查", "", report["sections"][4]["message"], "")])
    sheet("标准规范", ("规范编号", "模型引文比对" if full else "核查结果", "适用范围", "原文出处", "原文证据", "受审位置"), (24, 20, 32, 44, 66, 32), [
        (s["code"], r.get("status", "已核实适用"), r["purpose"] + (f" 第{r['group']}组" if full else "") + " · " + r["scope"], r["source"], r["quote"], r["location"]["text"])
        for s in report["standards"] for r in s["evidence"]
    ] + [(s["code"], "原件引用", "", "", "", "") for s in report["standards"] if not s["evidence"] or (ids and s["cited"])])
    versions = (report.get("reading") or {}).get("versionReview")
    if versions:
        sheet("规范版本核查", ("规范编号", "引用原文", "用途", "引用位置", "试验日期", "日期来源", "日期依据位置", "实施日期", "替代日期", "核查结果"),
              (24, 38, 18, 30, 32, 20, 38, 18, 18, 32), [
                  (group["code"], r["code"], r["field"], r["location"]["text"], r["period"], r["dateScope"],
                   r["dateSources"]["text"], r["effective"], r["replaced"], r["result"])
                  for group in versions["groups"] for r in group["references"]
              ])
    elif report.get("versionChecks"):
        sheet("规范版本核查", ("原引、版本状态及检索候选",), (110,), [(x,) for x in report["versionChecks"]])
    sheet("试验过程", ("核查说明",), (100,),
          [(note,) for note in report["technicalNotes"]] or [
              ("详见问题清单。" if any(issue["section"] == 3 for issue in report["issues"])
               else report["sections"][2]["message"],)
          ])
    if reading.get("excluded"):
        sheet("已排除疑点", ("模型原述",), (100,), [(item,) for item in reading["excluded"]])
    # Excel supports one link per cell. Keep every related opinion individually navigable.
    lookup = {issue["key"]: (i + 1, issue.get("number", i))
              for i, issue in enumerate(report["issues"], 1)}
    refs = [[lookup[key] for key in row.get("issues", []) if key in lookup] for row in report["core"]]
    columns = max(map(len, refs), default=0)
    labels = tuple("关联问题" if columns == 1 else f"关联问题 {i+1}" for i in range(columns))
    sheet("核心数据", (*CORE_FIELDS, *(label for label, _ in CORE_CHECKS), "原文位置", *labels),
          (27, 22, 22, 20, 20, 20, 42, 42, 32, 55, 35) + (18,) * columns, [
        tuple(r[k] for k in CORE_VALUES) + tuple(r[k] for _, k in CORE_CHECKS)
        + (r["location"]["text"],) + tuple(f"详见问题 {number}" for _, number in links)
        + ("",) * (columns - len(links))
        for r, links in zip(report["core"], refs, strict=True)
    ])
    for i, links in enumerate(refs, 2):
        for j, (target, _) in enumerate(links, 12):
            cell = book["核心数据"].cell(i, j)
            cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'问题清单'!A{target}")
            cell.font = Font(underline="single", color="204E87")

    if report["sections"][3].get("facts"):
        sheet("模型所列不符合事实", ("模型原述",), (110,), [(x,) for x in report["sections"][3]["facts"]])
    if continuation:
        sheet("超长文本续行", ("原表", "问题编号", "原行号", "字段", "片段序号", "接续原文"),
              (20, 22, 16, 24, 12, 96), continuation)
    output = BytesIO()
    try:
        book.save(output)
    finally:
        book.close()
    raw = output.getvalue()
    check = load_workbook(BytesIO(raw), read_only=True)
    try:
        if check.properties.identifier != version:
            raise ValueError("Excel 结果版本校验失败")
        for name, values in written.items():
            exported = list(check[name].iter_rows(max_row=len(values), max_col=len(values[0]), values_only=True))
            expected = [tuple(v or None for v in row) for row in values]
            if exported != expected:
                raise ValueError(f"Excel 正文回读与审查结果不一致：{name}")
    finally:
        check.close()
    return raw
