"""Line-preserving and auditable normalization of user Markdown. No DB or network access."""

import argparse, concurrent.futures, hashlib, json, re, unicodedata
from collections import Counter, defaultdict
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "std_md"
DEST = ROOT / ".runtime" / "clean_md"
VERSION = "md-2.2"
INLINE = re.compile(
    r"公众号[：:][\u4e00-\u9fa5]{2,16}[（(]免费下载[）)]\s*ID[：:][A-Za-z0-9_]+|更多精品资源关注微信公众号[：:][A-Za-z0-9_]+|本资料由微信公众号[A-Za-z0-9_]+整理(?:持续更新中)?"
)
GROUP = re.compile(
    r"^(?:群号[:：]\s*\d+|考.{1,10}加群|找规范加群\d*|扫码加群|扫码进群)$"
)


def promotion_table(line):
    if not line.startswith("<table") or not line.endswith("</table>"):
        return False
    if line.count("<table") != 1 or not (
        "群名" in line
        and "群号" in line
        and re.search(r"免费资料|分享群|加群学习", line)
    ):
        return False
    plain = re.sub("<[^>]*>", " ", line)
    return not re.search(
        r"[$%≤≥±℃]|(?:mm|kg|MPa|kN|试样|试件|应符合|不得|标准值|实测值|公式)", plain
    )


AD = re.compile(
    r"公众号|微信群|二维码.{0,10}(关注|加群|加入|下载)|扫一扫.{0,10}群|微信.{0,12}(关注|扫码|下载)|扫码.{0,10}(关注|免费|入群|进群|下载)|资源下载QQ群|免费(下载|领取).{0,20}(学习资料|本规范)|交流群|群内分享|关注后发送.{0,3}规范|回复.{0,3}规范.{0,3}即可下载|试验规范分享|官方微信|^微信\s?\d{5,}$"
)
PROTECT = re.compile(
    r"^(?:#*\s*)?\d+(?:\.\d+)*\s|^注|附录|表\s*\d|图\s*\d|[<>≥≤±$＝=℃%]|应|不得|严禁|必须|宜|不小于|不大于|试样|[0-9]\s*(?:mm|kg|MPa|mL|kN)"
)
WRAP = re.compile(
    r"</?(?:details|div|center|p|span|br|html|body|section)\s*/?>|<summary>[a-z_]+</summary>",
    re.I,
)
IMAGE = re.compile(
    r"!\[([^\]]*)\]\(([^)]+)\)|<img\b[^>]*?src=['\"]([^'\"]+)['\"][^>]*>", re.I
)
CODE = re.compile(
    r"^[#\s]*([A-Z]{2,7}(?:/[A-Z]{1,4})?\s*\d{1,8}(?:\.\d{1,4})?(?:-\d{4})?)"
)
OCR = re.compile(r"�|口口|(?<=\d)[oO](?=\d)|[\uE000-\uF8FF]")
TOKEN = re.compile(
    r"\d+(?:[.,]\d+)?|[a-zA-Z]+|[+–~±−\-≤≥<>≠%℃°/μ㎜Σ]|不得|严禁|应|不|宜|仅|除非|当|若|则|否则|必须"
)


def digest(data):
    return hashlib.sha256(
        data if isinstance(data, bytes) else data.encode()
    ).hexdigest()


def code(s):
    m = CODE.match(
        unicodedata.normalize("NFKC", s)
        .upper()
        .translate(str.maketrans("—－–−﹣_", "-----/"))
    )
    return re.sub(r"\s", "", m[1]) if m else ""


def save(p, text):
    p.parent.mkdir(exist_ok=True, parents=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_bytes(text.encode())
    tmp.replace(p)


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.errors = []
        self.shape = []

    def handle_starttag(self, t, attrs):
        if t in ("table", "tr", "td", "th"):
            self.stack.append(t)
            a = dict(attrs)
            shape = (t, a.get("rowspan", "1"), a.get("colspan", "1"))
            self.shape.append(shape)
            if not all(str(v).isdigit() and int(v) > 0 for v in shape[1:]):
                self.errors.append(self.getpos())

    def handle_endtag(self, t):
        if t in ("table", "tr", "td", "th") and (
            not self.stack or self.stack.pop() != t
        ):
            self.errors.append(self.getpos())


def validate(raw, clean, changes):
    if len(raw) != len(clean):
        raise ValueError("行数变化")
    protected = hashlib.sha256()
    counts = Counter()
    table = Tables()
    math = False
    bad = []
    for i, (before, after) in enumerate(zip(raw, clean), 1):
        if i in changes:
            if changes[i]["removed"] != before:
                raise ValueError(f"无授权变动 {i}")
            if changes[i]["reason"] == "行内推广":
                if INLINE.sub("", before) != after:
                    raise ValueError(f"技术段落变动 {i}")
                before = after
            elif after != "":
                raise ValueError(f"误改 {i}")
            if changes[i]["reason"] == "推广表" and not promotion_table(before.strip()):
                raise ValueError("表格误删")
            if changes[i]["reason"] in ("推广", "推广图注") and PROTECT.search(before):
                raise ValueError(f"技术误删 {i}")
            if not after:
                continue
        if before != after:
            raise ValueError(f"第{i}行内容发生变化")
        # Full, line-specific equality subsumes exact equality of every token, including formula separators.
        protected.update(f"{i}\0{before}\n".encode())
        if not before:
            continue
        s = before.lstrip("# ").strip()
        if s and s[0].isdigit() and re.match(r"\d+(?:\.\d+)*\s", s):
            counts["clauses"] += 1
        if s.startswith(("注", "脚注", "[^", "表注")):
            counts["notes"] += 1
        if "<" in before and re.search(r"</?(?:table|t[hrd])\b", before, re.I):
            table.feed(before + "\n")
        if "$" in before:
            signs = re.findall(r"(?<!\\)\$\$?", before)
            if signs.count("$$") % 2:
                math = not math
            if signs.count("$") % 2:
                bad.append(i)
            counts["inlineDelimiters"] += signs.count("$")
            counts["blockDelimiters"] += signs.count("$$")
    table.close()
    return dict(
        counts,
        protected_lines=len(raw) - len(changes),
        protected_sha=protected.hexdigest(),
        htmlCells=sum(v[0] in ("td", "th") for v in table.shape),
        spans=sum(v[1:] != ("1", "1") for v in table.shape),
        tableShape=digest(str(table.shape)),
        sourceHtmlErrors=len(table.errors) + len(table.stack),
        sourceMathErrors=len(bad) + int(math),
    ), bad


def clean_text(raw, path):
    lines = raw.splitlines()
    output = lines.copy()
    edits = {}
    pictures = []
    suspects = []
    name = code(path.stem)
    header = next((c for s in lines[:24] if "-" in (c := code(s))), "")
    chosen = header or name
    seen = Counter()
    math = False
    table = 0
    toc = False
    headings = set()
    for idx, line in enumerate(lines):
        if not line:
            continue
        if OCR.search(line):
            suspects.append(idx + 1)
        s = line.strip()
        ad = False
        reason = ""
        if "<" in line:
            table += line.lower().count("<table")
        blocked = table > 0 or math or "$" in line
        if "<" in line:
            table = max(0, table - line.lower().count("</table>"))
        if line.count("$$") % 2:
            math = not math
        if not blocked:
            if WRAP.fullmatch(s):
                reason = "HTML包装"
            elif len(s) < 180 and AD.search(s) and not PROTECT.search(s):
                reason = "推广"
            elif s in ("试验人", "之家", "试验人之家") and AD.search(
                " ".join(lines[max(0, idx - 12) : idx])
            ):
                reason = "推广图注"
            elif (
                len(s) < 48
                and chosen
                and "-" in chosen
                and code(s) == chosen
                and re.sub(
                    r"\s",
                    "",
                    s.lstrip("# ").translate(str.maketrans("—－–−﹣_", "-----/")),
                )
                == chosen
            ):
                seen[s] += 1
                if seen[s] > 1:
                    reason = "重复本标准页眉"
            elif re.fullmatch(
                r"[·•]\s*\d{1,4}\s*[·•]|第\s*\d+\s*页\s*共\s*\d+\s*页", s
            ):
                reason = "独立页脚"
            if re.fullmatch(r"#*\s*(?:目\s*[次录]|contents)", s, re.I):
                toc = True
            elif toc and s.startswith("#"):
                toc = False
            elif toc and re.fullmatch(
                r"[^<>$]{1,130}(?:\.{3,}|…{2,})\s*[（(]?\d+[)）]?", s
            ):
                if s in headings:
                    reason = "重复目录项"
                headings.add(s)
        if "![" in line or "<img" in line:
            for m in IMAGE.finditer(line):
                target = m[2] or m[3]
                window = " ".join(lines[max(0, idx - 4) : idx])
                ad = bool(
                    AD.search(window)
                    and not PROTECT.search(window)
                    and not m[1]
                    and not blocked
                    and IMAGE.fullmatch(s)
                    and not re.search("图|公式|设备|试样", window)
                )
                if ad:
                    reason = "推广图片"
                kind = (
                    "推广"
                    if ad
                    else "公式"
                    if "$" in window
                    else "设备"
                    if re.search("设备|仪器", window)
                    else "技术图或用途不明"
                )
                exists = (
                    target.startswith("images/")
                    and ".." not in target
                    and (SOURCE / "images").exists()
                    and (SOURCE / target).is_file()
                )
                pictures.append(
                    dict(line=idx + 1, target=target, kind=kind, missing=not exists)
                )
        if not math and not table and promotion_table(s):
            reason = "推广表"
        if not blocked and GROUP.fullmatch(s):
            reason = "推广群"
        if "公众号" in line and INLINE.search(line):
            reason = "行内推广"
        if reason:
            output[idx] = INLINE.sub("", line) if reason == "行内推广" else ""
            edits[idx + 1] = dict(reason=reason, removed=line, after=output[idx])
    # Keep a final empty line addressable by splitlines even when its content is removed.
    text = "\n".join(output) + "\n"
    checks, bad = validate(lines, text.splitlines(), edits)
    quality = dict(
        **checks,
        ruleVersion=VERSION,
        code=chosen,
        headerCode=header,
        filenameCode=name,
        conflict=bool(header and name and name != header),
        lines=len(lines),
        images=len(pictures),
        adImages=sum(p["kind"] == "推广" for p in pictures),
        missingTechnical=sum(p["kind"] != "推广" and p["missing"] for p in pictures),
        ocr=len(suspects),
        removed=len(edits),
        reasons=dict(Counter(a["reason"] for a in edits.values())),
        cleaned_hash=digest(text),
        lineMap="identity",
        validated=True,
    )
    return (
        text,
        quality,
        dict(diff=edits, pictures=pictures, ocrLines=suspects, mathLines=bad),
    )


def process(path):
    try:
        data = path.read_bytes()
        text, summary, audit = clean_text(data.decode("utf-8-sig"), path)
        summary.update(file=path.name, original_hash=digest(data))
        save(DEST / "clean" / path.name, text)
        save(
            DEST / "quality" / (path.name + ".json"),
            json.dumps(dict(summary=summary, **audit), ensure_ascii=False),
        )
        return summary
    except Exception as exc:
        return dict(file=path.name, validated=False, error=str(exc))


def checked(path: Path):
    f = DEST / "quality" / (path.name + ".json")
    try:
        summary = json.loads(f.read_bytes())["summary"]
        text = (DEST / "clean" / path.name).read_bytes().decode()
        if (
            not summary["validated"]
            or summary["ruleVersion"] != VERSION
            or digest(path.read_bytes()) != summary["original_hash"]
            or digest(text) != summary["cleaned_hash"]
        ):
            raise ValueError("校验失败")
        return text, summary
    except Exception as exc:
        raise ValueError(f"未通过清洗校验 {path.name}") from exc


def run(sample=False):
    paths = sorted(SOURCE.glob("*.md"))
    if sample:
        paths = list(
            dict.fromkeys(
                [
                    p
                    for p in paths
                    if code(p.stem)
                    in {
                        "GB175-2023",
                        "GB/T17671-2021",
                        "GB/T5224-2023",
                        "GB/T21839-2019",
                        "GB/T1345-2026",
                    }
                ]
                + paths[::230]
            )
        )
    with concurrent.futures.ProcessPoolExecutor(max_workers=5) as workers:
        rows = list(workers.map(process, paths, chunksize=3))
    summary = dict(
        version=VERSION, files=len(rows), passed=sum(r["validated"] for r in rows)
    )
    for field in (
        "removed",
        "images",
        "adImages",
        "missingTechnical",
        "ocr",
        "sourceHtmlErrors",
        "sourceMathErrors",
        "conflict",
        "spans",
        "htmlCells",
        "clauses",
        "notes",
        "blockDelimiters",
        "inlineDelimiters",
    ):
        summary[field] = sum(r.get(field, 0) for r in rows)
    for key in ("original_hash", "cleaned_hash", "code"):
        groups = defaultdict(list)
        for r in rows:
            if r.get(key):
                groups[r[key]].append(r["file"])
        summary["duplicates_" + key] = {k: v for k, v in groups.items() if len(v) > 1}
    print({k: v for k, v in summary.items() if not isinstance(v, dict)}, flush=True)
    save(
        DEST / ("sample.json" if sample else "summary.json"),
        json.dumps(dict(**summary, documents=rows), ensure_ascii=False, indent=2),
    )
    if summary["passed"] != len(rows):
        raise ValueError(str([r for r in rows if not r["validated"]][:3]))


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--sample", action="store_true")
    run(cli.parse_args().sample)
