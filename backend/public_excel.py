"""Workbook export of the public review."""
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .public_report import CORE_FIELDS, CORE_VALUES, CORE_CHECKS, PROBLEM_FIELDS


def workbook(report, version):
    book = Workbook()
    book.remove(book.active)
    book.properties.identifier = version
    book.properties.creator = "Defly"
    written = {}

    def sheet(name, headers, widths, rows):
        target = book.create_sheet(name)
        values = [headers, *rows]
        for i, row in enumerate(values, 1):
            for j, value in enumerate(row, 1):
                value = str(value) if value is not None else ""
                if len(value) > 32767:
                    raise ValueError("Excel 单元格超出容量")
                if value:
                    cell = target.cell(i, j, value)
                    cell.data_type = "s"
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
                    if i == 1:
                        cell.font = Font(bold=True, color="17273F")
                        cell.fill = PatternFill("solid", fgColor="EDF4FF")
                    elif name == "问题清单" and j == 1:
                        color = {"虚假": "922A33", "不实": "922A33", "不规范": "84470C"}.get(value)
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
    sheet("问题清单", (grade, "审查板块", summary, "问题说明", "核查依据", location, "处置建议") + (("编号",) if ids else ()),
          (12, 20, 42, 55, 48, 35, 40) + ((20,) if ids else ()), [
        (f["grade"], report["sections"][f["section"] - 1]["title"], f["summary"], f["detail"],
         f["basis"], f["location"]["text"], f["action"]) + ((f["key"],) if ids else ()) for f in report["issues"]
    ])
    sheet("结论与处置建议", ("项目", "报告编号", "内容", "原文位置"), (18, 24, 80, 36), [
        *[(r["kind"], r["report"], r["content"], "") for r in report["opinions"]],
        *[("原报告结论", r["report"], " · ".join(filter(None, (r["content"], r["conditions"]))), r["location"]["text"])
          for r in report["originals"]],
        *[("处置建议", "", action, "") for action in report["actions"]],
    ] or [("结论审查", "", report["sections"][4]["message"], "")])
    sheet("标准规范", ("规范编号", "核查结果", "适用范围", "原文出处", "原文证据", "受审位置"), (24, 20, 32, 44, 66, 32), [
        (s["code"], "已核实适用", r["purpose"] + " · " + r["scope"], r["source"], r["quote"], r["location"]["text"])
        for s in report["standards"] for r in s["evidence"]
    ] + [(s["code"], "原件引用", "", "", "", "") for s in report["standards"] if not s["evidence"] or (ids and s["cited"])])
    if report.get("versionChecks"):
        sheet("规范版本核查", ("原引、版本状态及检索候选",), (110,), [(x,) for x in report["versionChecks"]])
    sheet("试验过程", ("核查说明",), (100,),
          [(note,) for note in report["technicalNotes"]] or [
              ("详见问题清单。" if any(issue["section"] == 3 for issue in report["issues"])
               else report["sections"][2]["message"],)
          ])
    sheet("核心数据", (*CORE_FIELDS, *(label for label, _ in CORE_CHECKS), "原文位置"),
          (27, 22, 22, 20, 20, 20, 42, 42, 32, 55, 35), [
        tuple(r[k] for k in CORE_VALUES) + tuple(r[k] for _, k in CORE_CHECKS)
        + (r["location"]["text"],) for r in report["core"]
    ])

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
