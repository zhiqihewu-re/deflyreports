"""Native-only preview for explicitly requested batch grouping, plus shared grid helpers."""

import hashlib, json, re, os, uuid
import pdfplumber
from bs4 import BeautifulSoup
from .config import DATA
from .document_scope import filename_role, page_readable, title_role, pdf_page_roles
import pypdfium2 as pdfium
from threading import Lock

PDF_LOCK = Lock()


def clean(t):
    return (
        re.sub(r"\s+", "", str("" if t is None else t))
        .replace("—", "-")
        .replace("－", "-")
    )


def grid(html, *, fill_spans=False):
    table = BeautifulSoup(html, "html.parser")
    pending = {}
    for i, tr in enumerate(table.select("tr")):
        j = 0
        for el in tr.find_all(["th", "td"]):
            while (i, j) in pending:
                j += 1
            value = el.get_text(" ", strip=True) if fill_spans else clean(el.get_text())
            for y in range(min(100, int(el.get("rowspan", 1)))):
                for x in range(min(100, int(el.get("colspan", 1)))):
                    pending[i + y, j + x] = value if fill_spans or not x + y else ""
            j += 1
        yield [
            pending.get((i, c), "")
            for c in range(max([k for a, k in pending if a == i] + [0]) + 1)
        ]


def extract(i, p, digest):
    key = digest + f"-{i}-v3-native-fields-geometry-v3-page-roles1-without-ocr"
    cache = DATA / "pages" / key
    cache.parent.mkdir(exist_ok=True)
    if cache.exists():
        try:
            cached = json.loads(cache.read_text("utf8"))
            if (
                isinstance(cached, dict)
                and cached.get("lines")
                and cached.get("tableLayout")
            ):
                return cached
        except (OSError, ValueError):
            pass  # Rebuild from the original when cache data is damaged.
    lines = []
    physical_titles = set()
    source = "PDF"

    def norm(b):
        return [
            round(v / (p.width if j % 2 == 0 else p.height), 5) for j, v in enumerate(b)
        ]

    if p.chars:
        tables = [t for t in p.find_tables() if len(t.rows) >= 3]
        for table_no, t in enumerate(tables, 1):
            from .native_grid import pdf_grid_metadata

            rows = t.rows
            xgrid = sorted({b[0] for rr in rows for b in rr.cells if b} | {t.bbox[2]})
            for idx, (row, items) in enumerate(zip(rows, t.extract())):
                boxes = [b for b in row.cells if b]
                if not boxes:
                    continue
                cells = [clean(x) for x in items]
                if any(cells):
                    spans = {
                        str(col + 1): sum(
                            1
                            for later in rows[idx + 1 :]
                            if later.bbox[1] < box[3] - 0.2
                        )
                        for col, box in enumerate(row.cells)
                        if box and cells[col]
                    }
                    lines.append(
                        dict(
                            c=cells,
                            cellBoxes=[norm(b) if b else None for b in row.cells],
                            fieldGrid=pdf_grid_metadata(
                                rows, idx, cells, table_no, xgrid
                            ),
                            spans={k: n for k, n in spans.items() if n},
                            box=norm(
                                (
                                    min(b[0] for b in boxes),
                                    min(b[1] for b in boxes),
                                    max(b[2] for b in boxes),
                                    min(b[3] for b in boxes),
                                )
                            ),
                        )
                    )
        for a in p.extract_text_lines(return_chars=False):
            inside = [
                t
                for t in tables
                if t.bbox[1] <= (a["top"] + a["bottom"]) / 2 <= t.bbox[3]
                and t.bbox[0] <= a["x0"] + 5 <= t.bbox[2]
            ]
            if inside:
                # Native text lines inside a merged top cell can contain an
                # independent title that the table projection joins to other
                # labels. Retain only the role, not redundant header text.
                if a["top"] <= p.height * 0.19 and (
                    role := title_role([{"c": [clean(a["text"])]}])
                ):
                    if any(
                        x1 - x0 >= p.width * 0.36
                        and y1 - y0 >= max(1.7 * (a["bottom"] - a["top"]), 1)
                        and x0 - 1 <= a["x0"]
                        and a["x1"] <= x1 + 1
                        and y0 - 1 <= a["top"]
                        and a["bottom"] <= y1 + 1
                        for t in inside
                        for row in t.rows
                        for box in row.cells
                        if box
                        for x0, y0, x1, y1 in (box,)
                    ):
                        physical_titles.add(role)
                continue
            lines.append(
                dict(
                    c=[clean(a["text"])],
                    box=norm([a[k] for k in ("x0", "top", "x1", "bottom")]),
                    cellBoxes=[norm([a[k] for k in ("x0", "top", "x1", "bottom")])],
                )
            )
        lines.sort(key=lambda l: l["box"][1])
    if len("".join("".join(a["c"]) for a in lines)) < 60:
        return dict(
            source="原生文本不足，未调用 OCR"
            if lines
            else "原生文本不足，未解析（未调用 OCR）",
            lines=lines,
        )
    result = dict(
        source=source, lines=lines, tableLayout=True, fieldOrigin="pdf-native-grid-v1"
    )
    if physical_titles:
        result["nativeHeadingRoles"] = sorted(physical_titles)
    if lines:
        tmp = cache.with_suffix("." + uuid.uuid4().hex)
        tmp.write_text(json.dumps(result, ensure_ascii=False), "utf8")
        os.replace(tmp, cache)
    return result


def pages(path):
    ext = path.suffix.lower()
    if ext == ".pdf":
        with path.open("rb") as src:
            digest = hashlib.file_digest(src, "sha256").hexdigest()
        with pdfplumber.open(path) as doc:
            if len(doc.pages) > 300:
                raise ValueError("PDF 超过 300 页")
            for i, p in enumerate(doc.pages):
                dimensions = None
                try:
                    from math import ceil

                    scale = min(2.5, 1800 / max(p.width, p.height))
                    dimensions = [ceil(x * scale) for x in (p.width, p.height)]
                    page_data = extract(i, p, digest)
                    yield dict(page_data, imageSize=dimensions)
                except Exception as exc:
                    yield dict(
                        source="页面解析失败 · " + type(exc).__name__,
                        lines=[],
                        imageSize=dimensions,
                    )
                p.close()
    elif ext in {".jpg", ".png", ".jpeg"}:
        yield {"source": "图像附件未解析（未调用 OCR）", "lines": []}
    else:
        from zipfile import ZipFile

        with ZipFile(path) as z:
            if sum(a.file_size for a in z.infolist()) > 80e6:
                raise ValueError("文件过大")
        if ext == ".xlsx":
            yield from workbook_pages(path)
        elif ext == ".docx":
            yield word_page(path)
        else:
            raise ValueError("格式不支持")


def batch_preview(path, name):
    output = []
    declared = filename_role(name)
    if path.suffix.lower() == ".pdf":
        # Analyze the whole set of leaf roles before applying a whole-file
        # filename fallback. Preserve native pages, cell order and anchors.
        leaves = []
        try:
            for leaf in pages(path):
                leaves.append(leaf)
        except Exception:
            leaves.append(dict(source="文件解析失败", lines=[]))
        for k, (leaf, typed) in enumerate(
            zip(leaves, pdf_page_roles(leaves, declared))
        ):
            for j, row in enumerate(leaf["lines"]):
                row["id"] = f"1.{k + 1}.{j + 1}"
            leaf.update(file=0, page=k + 1, **typed)
            output.append(leaf)
        return output
    prev, known = "附件", declared
    k = -1
    try:
        for k, page in enumerate(pages(path)):
            t = " ".join("".join(r["c"]) for r in page["lines"][:10])
            own_title = title_role(page["lines"]) if page_readable(page) else ""
            if own_title:
                known = own_title
            role = known or next(
                (
                    n
                    for n, pattern in [
                        ("记录", "记录表|记录编号|原始记录"),
                        ("任务", "任务分配单|任务编号"),
                        ("委托", "委托单(?!位)|委托协议"),
                        ("报告", "检测报告|报告编号|技术指标.*检测结果"),
                    ]
                    if re.search(pattern, t)
                ),
                prev,
            )
            if "委托单位填写" in t and not own_title:
                role = known = "委托"
            prev = role
            for j, row in enumerate(page["lines"]):
                row["id"] = f"1.{k + 1}.{row.get('sheetRow', j + 1)}"
            trusted = bool(known)
            origin = (
                "title"
                if own_title
                else "filename"
                if declared and role == declared
                else "parser"
            )
            page.update(roleSource=origin)
            page.update(file=0, page=k + 1, role=role, roleIdentified=trusted)
            output.append(page)
    except Exception:
        output.append(
            dict(
                file=0,
                page=k + 2,
                role=known or prev,
                roleIdentified=bool(known),
                source="文件解析失败",
                lines=[],
            )
        )
    return output


def workbook_pages(path):
    """Keep native row IDs and merge anchors, even on sparsely formatted sheets."""
    from openpyxl import load_workbook
    from openpyxl.utils import coordinate_to_tuple, range_boundaries
    from xml.sax import make_parser
    from xml.sax.handler import ContentHandler, feature_namespaces
    from zipfile import ZipFile

    class Layout(ContentHandler):
        def __init__(self):
            super().__init__()
            self.merges = {}
            self.formulas = {}
            self.column = 0
            self.cell = None

        def startElementNS(self, name, qname, attrs):
            tag = name[1]
            if tag == "mergeCell":
                ref = attrs[(None, "ref")]
                col, row, _, _ = range_boundaries(ref)
                self.merges.setdefault(row, {})[str(col)] = ref
            elif tag == "c":
                self.cell = attrs.get((None, "r"))
            elif tag in ("f", "v", "is") and self.cell:
                row, col = coordinate_to_tuple(self.cell)
                self.column = max(self.column, col)
                if tag == "f":
                    self.formulas.setdefault(row, []).append(col)

    book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        with ZipFile(path) as archive:
            for sheet in book:
                layout = Layout()
                parser = make_parser()
                parser.setFeature(feature_namespaces, True)
                parser.setContentHandler(layout)
                with archive.open(sheet._worksheet_path) as src:
                    parser.parse(src)
                lines = []
                # Excel exports often style all 16384 columns. Restrict to actual
                # value cells, never a fixed row or column cutoff.
                sheet.reset_dimensions()
                for row, values in enumerate(
                    sheet.iter_rows(values_only=True, max_col=layout.column or None), 1
                ):
                    formulas = layout.formulas.get(row, [])
                    if not any(v is not None for v in values) and not formulas:
                        continue
                    cells = [clean(v) for v in values]
                    missing = [
                        c for c in formulas if c > len(cells) or not cells[c - 1]
                    ]
                    for c in missing:
                        cells.extend([""] * max(0, c - len(cells)))
                        cells[c - 1] = "[公式无缓存值]"
                    # Preserve trailing empty columns inside the used range so
                    # blank data fields remain aligned with preceding headers.
                    lines.append(
                        dict(
                            c=cells,
                            box=None,
                            sheetRow=row,
                            fieldGrid=dict(
                                row=row,
                                merged=layout.merges.get(row, {}),
                                formulas=formulas,
                                uncached=missing,
                            ),
                        )
                    )
                yield dict(
                    source=sheet.title,
                    fieldOrigin="xlsx",
                    lines=lines,
                    merges={str(k): v for k, v in layout.merges.items()},
                )
    finally:
        book.close()


def word_page(path):
    from docx import Document
    from docx.table import Table
    from .native_grid import word_grid_metadata

    lines = []
    table = 0
    for block in Document(path).iter_inner_content():
        if not isinstance(block, Table):
            if block.text:
                lines.append(dict(c=[clean(block.text)], box=None))
            continue
        table += 1
        anchors = {}
        for number, row in enumerate(block.rows, 1):
            cells = row.cells
            meta = word_grid_metadata(row, cells, table, number)
            if meta is None:
                # A covered position repeats the anchor in python-docx. Record
                # the relationship rather than inventing independent readings.
                covered = {}
                for col, cell in enumerate(cells, row.grid_cols_before + 1):
                    anchor = anchors.setdefault(cell._tc, (number, col))
                    if anchor != (number, col):
                        covered[str(col)] = list(anchor)
                meta = dict(table=table, row=number, merged=covered)
            else:
                for col, cell in enumerate(cells, 1):
                    anchors[cell._tc] = (number, col)
            values = (
                [""] * row.grid_cols_before
                + [clean(c.text) for c in cells]
                + [""] * row.grid_cols_after
            )
            for col in meta.get("merged", {}):
                values[int(col) - 1] = ""
            lines.append(dict(c=values, box=None, fieldGrid=meta))
    return dict(source="Word", lines=lines, fieldOrigin="word-native-grid-v1")
