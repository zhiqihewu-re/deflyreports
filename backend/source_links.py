"""Lookup-only links between clauses. Never modify the reviewer's values or citations."""
import re
import unicodedata
from collections import defaultdict

from . import standards


def text(raw):
    return unicodedata.normalize("NFKC", raw)


def linked_parts(blocks, seeds):
    """Follow unambiguous local table, formula and clause references once."""
    index = defaultdict(set)
    for i, block in enumerate(blocks):
        body = text(block["原文"])
        for match in re.finditer(r"(?m)^[# *]*(表\s*(?:[A-Z]\.)?\d+(?:\.\d+)*)(?=\s|$)", body):
            index[standards.norm(match[1])].add(i)
        for number in re.findall(r"\\tag\s*\{[.…( ]*(\d+(?:\.\d+)*)[) ]*\}", body):
            index["式" + number].add(i)
        match = re.match(r"^[# *]*(\d+(?:\.\d+)+)\s", body)
        if match:
            index[match[1]].add(i)
    extra = {}
    for i in seeds:
        body = text(blocks[i]["原文"])
        extra[i] = None
        refs = re.findall(r"表\s*(?:[A-Z]\.)?\d+(?:\.\d+)*|(?:公式|式)\s*\(\s*\d+(?:\.\d+)*\s*\)", body)
        refs += re.findall(r"(?:按|见|符合|根据)\s*(\d+(?:\.\d+)+)(?=\s|的|条|规定|执行)", body)
        for ref in refs:
            hits = index.get(standards.norm(ref.replace("公", "").replace("(", "").replace(")", "")))
            if hits and len(hits) == 1:
                extra[next(iter(hits))] = None
    for i in list(extra):
        for j in range(i + 1, len(blocks)):
            if not re.match(r"^(?:<table|续表|表注|注[:：\d ]|式中|其中[:：]|\$\$|!\[)", blocks[j]["原文"].lstrip()):
                break
            extra[j] = None
    return list(extra)


def background(block):
    return bool(re.fullmatch(r"(?:目\s*录|前\s*言|引\s*言|(?:2\s*)?规范性引用文件)", block.get("条款", "").strip()))


def rounding(block):
    return bool(re.match(r"^\d+(?:\.\d+)*\s+[^。]{0,24}修约", block.get("条款", "")))


def supplements(items, sources, chosen, published, catalog, gaps):
    """Only the same document's product clauses and one explicit rounding reference."""
    parents = {}
    for item in items:
        for code, origin in item.get("_productSources", {}).items():
            if code in sources or code in parents:
                continue
            try:
                blocks = published(code)
            except Exception:
                gaps.append(code + " 同文书补充条文查询失败")
                continue
            parts = {i: b for i, b in enumerate(blocks) if rounding(b)}
            if parts:
                parents[code] = parts
                yield code, parts, origin

    targets = defaultdict(list)
    for code, parts in chosen.items():
        for block in parts.values():
            if background(block):
                continue
            for line in re.split(r"[。；\n]", block["原文"]):
                if "<td" in line or "<table" in line or not re.search(r"修约[^。；]{0,35}(?:按|符合|依据|执行)|(?:按|符合|依据)[^。；]{0,55}修约", line):
                    continue
                for ref in standards.retrieval_codes(line, prose=True):
                    if ref not in sources and ref not in parents:
                        targets[ref].append(code + " · " + block["出处"])
    seen = set()
    for ref, origins in targets.items():
        try:
            dated = bool(re.search(r"-\d{4}$", ref))
            codes = [ref] if dated else catalog(ref)
            if len(codes) != 1:
                gaps.append(ref + " 修约引用未取得唯一发布版本")
                continue
            code = codes[0]
            if code in sources or code in parents or code in seen:
                continue
            seen.add(code)
            blocks = published(code)
            seeds = [i for i, b in enumerate(blocks) if not background(b) and re.match(r"^\d", b.get("条款", ""))
                     and ("修约间隔" in b["原文"] or rounding(b))]
            indices = linked_parts(blocks, seeds)
            if not indices:
                gaps.append(code + " 未定位修约条文")
                continue
            note = "明示版本" if dated else "无年代号，唯一发布候选，适用期未确认"
            yield code, {i: blocks[i] for i in sorted(indices)}, [note, *dict.fromkeys(origins)]
        except Exception:
            gaps.append(ref + " 修约引用查询失败")
