# Local routing metadata. Never concatenate skill descriptions.
V4_SKILLS = [
    (name, roles, "本地校验或定稿已覆盖")
    for name, roles in (
        ("卷内一致性", "通用"),
        ("时间逻辑", "通用"),
        ("试验分组", "框架"),
        ("原始量识别", "技术"),
        ("历史版本", "规范号"),
        ("方法分支", "技术"),
        ("仪器设备", "技术"),
        ("指标适用性", "核心"),
        ("独立复算", "技术"),
        ("离群与复测", "技术"),
        ("单位精度", "技术 核心"),
        ("跨页试件", "框架 技术"),
        ("结论边界", "结论"),
        ("分类依据", "分级"),
    )
]
V4_TOOLS = [
    ("文档", "原件位置索引", "通用 规范号 技术 核心", True),
    ("图像", "原件图片", "通用 框架 技术 核心", True),
    ("标准", "共享规范与版本检索", "规范号 技术 核心", True),
    ("标准", "本地章节补读", "技术 核心", True),
    *(
        ("数值", n, "技术", True)
        for n in (
            "calculator",
            "round_value",
            "screen_outliers",
            "convert_unit",
            "整组批量计算",
        )
    ),
]


def validate(d):
    if not d.profileName.strip():
        raise ValueError("方案名称不能为空")
    return d
