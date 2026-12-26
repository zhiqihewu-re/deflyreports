"""Legacy V5.0 workbook export."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from .agents import compact


def workbook(result):
    audit = result["professionalReview"]
    book = Workbook(write_only=True)

    def sheet(name, fields, items):
        ws = book.create_sheet(name)
        ws.freeze_panes = "A2"
        ws.append(fields)
        for item in items:
            cells = []
            for field in fields:
                value = item.get(field)
                if value is None or value == "":
                    cells.append(None)
                    continue
                cell = WriteOnlyCell(
                    ws,
                    ILLEGAL_CHARACTERS_RE.sub(
                        "",
                        compact(value)
                        if isinstance(value, (dict, list))
                        else str(value),
                    ),
                )
                cell.data_type = "s"
                cells.append(cell)
            ws.append(cells)

    sheet("板块与执行状态", ["section", "state", "count", "gaps"], audit["sections"])
    sheet(
        "原图派发",
        ["页ID", "识别角色", "采用角色", "状态", "关联页"],
        audit.get("页角色", []),
    )
    sheet("缺图", ["页", "来源", "状态", "阶段"], audit.get("未取到页", []))
    sheet(
        "五板块问题",
        [
            "编号",
            "板块",
            "核查维度",
            "对应行号",
            "③结果编号",
            "问题维度",
            "问题描述",
            "原文位置",
            "原文证据",
            "原件事实",
            "方法要求",
            "排除合规解释的依据",
            "证据校验提示",
            "规范依据",
            "影响",
            "整改建议",
            "分类",
            "分类理由",
            "分类关联",
            "分类直接证据",
        ],
        [
            dict(
                card["original"],
                编号=card["opinionId"],
                板块=card["section"],
                分类=card["kind"],
                分类理由=card.get("reason"),
                分类关联=card.get("related"),
                分类直接证据=card.get("classificationEvidence"),
            )
            for card in result["findings"]
        ],
    )
    sheet(
        "规范引用",
        [
            "位置",
            "引用规范",
            "引用原栏",
            "目录检索规范号",
            "栏内序号",
            "用途",
            "关联项目",
            "试验日期原文",
            "试验起日",
            "试验止日",
            "日期栏名称",
            "日期来源",
            "日期证据原文",
            "日期栏位原文",
            "日期核查状态",
            "引用版实施日期",
            "实施日核查",
            "实施日核查依据",
            "过渡条款状态",
            "试验日候选版本",
            "试验期版本分段",
            "原文检索版本",
            "核查结果",
            "适用性",
        ],
        audit["standardRows"],
    )
    sheet(
        "记录识读与模型核算",
        [
            "项目",
            "样品",
            "批次",
            "龄期",
            "测次",
            "单位",
            "位置",
            "原件状态",
            "记录值",
            "模型核算值",
            "代入式复算值",
            "一致性",
            "原始读数",
            "计算式",
            "记录结果原文",
            "记录结果位置",
            "原值证据校核",
            "关键输入",
            "设备核查",
            "依据状态",
            "依据",
            "来源",
            "结果编号",
            "试验项目",
            "结果类型",
            "结果用途",
            "算术检查",
        ],
        audit["modelResults"],
    )
    if audit.get("technicalRecordFacts"):
        sheet(
            "记录原图独立取证",
            ["技术组", "页ID", "位置", "试验项目", "原件状态", "原文"],
            audit["technicalRecordFacts"],
        )
    if audit.get("technicalEquipment"):
        sheet(
            "设备核查",
            [
                "技术组",
                "项目",
                "覆盖试验项目",
                "设备归属证据",
                "设备类别",
                "记录方法",
                "设备要求",
                "设备依据状态",
                "规范位置",
                "原件设备原文",
                "原件页ID",
                "原件位置",
                "设备证据状态",
                "替代与条件",
                "替代凭据状态",
                "替代条件核对",
                "核查状态",
            ],
            audit["technicalEquipment"],
        )
    if audit.get("technicalMethods"):
        sheet(
            "过程核查",
            [
                "技术组",
                "项目",
                "记录方法",
                "记录要点与位置",
                "适用条款与条件",
                "记录要点与适用条款与条件",
                "核查说明",
                "核查状态",
            ],
            audit["technicalMethods"],
        )
    if audit.get("technicalSamples"):
        sheet(
            "样品核查",
            [
                "技术组",
                "项目",
                "样品",
                "批次",
                "取样与制样",
                "样品状态",
                "试验条件",
                "原件位置",
                "方法要求",
                "核查状态",
                "说明",
            ],
            audit["technicalSamples"],
        )
    if audit.get("technicalParameters"):
        sheet(
            "参数核查",
            [
                "技术组",
                "项目",
                "位置",
                "原始输入",
                "取舍与异常",
                "修约与依据",
                "核查状态",
                "说明",
            ],
            audit["technicalParameters"],
        )
    sheet(
        "技术待核事项",
        ["技术组", "核查维度", "位置", "说明", "来源"],
        audit.get("technicalPending", []),
    )
    if audit.get("technicalEvidenceWarnings"):
        sheet(
            "技术意见证据提示",
            [
                "技术组",
                "核查维度",
                "问题描述",
                "原文位置",
                "原件事实",
                "方法要求",
                "偏差核对",
                "校验缺口",
            ],
            audit["technicalEvidenceWarnings"],
        )
    if audit.get("技术分包"):
        sheet("技术分包", ["主审记录页", "派发记录页"], audit["技术分包"])
    if audit.get("corePageChecks"):
        sheet(
            "报告页核查",
            ["页ID", "页面状态", "对应行号", "原图定位"],
            audit["corePageChecks"],
        )
    if audit.get("coreReverseChecks"):
        sheet(
            "记录结果回查",
            ["结果编号", "状态", "对应行号", "依据或原因"],
            audit["coreReverseChecks"],
        )
    sheet(
        "报告逐行核对",
        [
            "编号",
            "检测项目",
            "样品",
            "位置",
            "龄期",
            "单位",
            "要求类型",
            "规范要求",
            "分项方法依据",
            "报告指标",
            "报告原件状态",
            "报告值",
            "记录位置",
            "原件状态",
            "记录值",
            "模型位置",
            "模型核算值",
            "模型来源",
            "核算依据状态",
            "指标填报状态",
            "实测符合性状态",
            "模型实测符合性状态",
            "报告数值对照填报限值",
            "报告数值对照正确限值",
            "记录数值对照正确限值",
            "错录核对",
            "原值一致性校验",
            "模型错录核对",
            "单项结论",
            "审查意见",
            "③结果编号",
            "使用分量",
            "核算执行状态",
            "报告页ID",
            "对应检索锚点",
        ],
        audit["coreRows"],
    )
    sheet(
        "结论意见",
        [
            "原结论",
            "位置",
            "审查结果",
            "审查意见",
            "判定范围",
            "实测与依据",
            "判定影响",
            "更正或复验",
            "回执额外字段",
        ],
        audit.get("conclusionOpinions", []),
    )
    sheet(
        "前序结论影响",
        ["问题编号", "影响判断", "实际相符时", "实际偏离时", "更正或复验"],
        audit.get("conclusionImpacts", []),
    )
    output = BytesIO()
    book.save(output)
    return output.getvalue()

