"""Collect the applicable candidate text around a recorded trial's name."""

import re
import unicodedata
from itertools import zip_longest


NUMBER = r"\d+(?:\.\d+)*"
HEADING = re.compile(rf"^\s*#{{1,6}}\s+({NUMBER})(?:\s+|$)(.*)")
REFERENCE = re.compile(
    r"(?:[（(]\s*|\b(?:see|clause)\s+|(?:按照|参见|见|按)\s*)(\d+(?:\.\d+)+)(?![\d.])",
    re.I,
)
METHOD = re.compile(
    r"方法|测定|试验|分析|程序|检测|检验|determination|test|method", re.I
)
PROCEDURE = re.compile(
    r"步骤|操作|过程|计算|结果|修约|精密度|procedure|calculat|rounding", re.I
)
EQUIPMENT = re.compile(r"仪器|设备|器具|apparatus|equipment", re.I)


def compact(value):
    return re.sub(r"[\s()（）]", "", unicodedata.normalize("NFKC", value)).lower()


def terms(value):
    if not isinstance(value, str):
        return []
    values = []
    parts = re.split(r"[、，,；;]", value)
    compounds = [piece for part in parts for piece in re.split(r"以及|及|与|和", part)]
    for part in [*parts, *compounds]:
        normalized = compact(part)
        if len(normalized) >= 2:
            values.append(normalized)
        shorter = re.sub(r"(含量|测定|试验|检测)$", "", normalized)
        if shorter != normalized and len(shorter) >= 2:
            values.append(shorter)
    return list(dict.fromkeys(values))


def trial_terms(citations):
    topics = {}
    for row in citations:
        hints = terms(row.get("记录方法"))
        for topic in terms(row.get("关联项目")):
            topics.setdefault(topic, set()).update(hints)
    return topics


def section_layout(blocks):
    headings = {}
    boundaries = []
    for index, block in enumerate(blocks):
        match = HEADING.match(block["原文"].lstrip())
        if match:
            headings[index] = match.groups()
        if match or re.match(r"^#{1,6}\s", block["原文"].lstrip()):
            boundaries.append(index)
    bodies = {}
    for offset, index in enumerate(boundaries):
        if index in headings:
            end = (
                boundaries[offset + 1] if offset + 1 < len(boundaries) else len(blocks)
            )
            bodies[index] = tuple(range(index, end))
    return headings, bodies


def method_order(blocks, topics, layout=None, *, include_equipment=True):
    if not topics:
        return []
    headings, bodies = layout if layout is not None else section_layout(blocks)
    numbered = {}
    for index, (number, _) in headings.items():
        numbered.setdefault(number, index)
    ordered = list(headings)

    def descendants(index):
        number, _ = headings[index]
        return [
            other
            for other in ordered
            if other > index and headings[other][0].startswith(number + ".")
        ]

    groups = []
    if include_equipment and len(blocks) <= 160:
        for index, (_, title) in headings.items():
            child = descendants(index)
            if EQUIPMENT.search(title) and 1 <= len(child) <= 24:
                groups.append([piece for i in [index, *child] for piece in bodies[i]])
    matched = set()
    for topic, hints in topics.items():
        anchors = []
        for index, (_, title) in headings.items():
            cleaned = compact(title)
            if topic not in cleaned or not METHOD.search(cleaned):
                continue
            child = descendants(index)
            if not any(PROCEDURE.search(headings[i][1]) for i in child):
                continue
            anchors.append((not any(hint in cleaned for hint in hints), index, child))
        for _, anchor, child in sorted(anchors):
            if anchor in matched:
                continue
            matched.add(anchor)
            priorities = [i for i in child if PROCEDURE.search(headings[i][1])]
            immediate = [anchor, *priorities]
            copied = [piece for i in immediate for piece in bodies[i]]
            linked = []
            for piece in copied:
                for reference in REFERENCE.findall(blocks[piece]["原文"]):
                    target = numbered.get(reference)
                    if (
                        target is not None
                        and target not in child
                        and target != anchor
                        and target not in linked
                    ):
                        linked.append(target)
            # A procedure can invoke a common definition by name without
            # citing a clause number. Only look in preceding main chapters.
            chapter = int(headings[anchor][0].split(".")[0])
            procedure = compact(
                " ".join(
                    blocks[piece]["原文"] for i in priorities for piece in bodies[i]
                )
            )
            for index, (number, title) in headings.items():
                name = compact(title)
                if (
                    index < anchor
                    and int(number.split(".")[0]) < chapter
                    and 2 <= len(name) <= 14
                    and name in procedure
                    and index not in linked
                    and (
                        len(bodies[index]) > 1 or "\n" in blocks[index]["原文"].strip()
                    )
                ):
                    linked.append(index)
            tail = [piece for i in child if i not in immediate for piece in bodies[i]]
            # Introduce referenced reagent/equipment definitions next to the
            # leading procedure and formula, ahead of generic background.
            split = min(len(copied), len(priorities) + 1)
            groups.append(
                [
                    *copied[:split],
                    *(piece for i in linked for piece in bodies[i]),
                    *copied[split:],
                    *tail,
                ]
            )
    return list(
        dict.fromkeys(
            i for group in zip_longest(*groups) for i in group if i is not None
        )
    )
