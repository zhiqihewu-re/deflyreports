"""Provenance for DOCX native table cells; this is never sent as raw document XML."""


def word_grid_metadata(row, cells, table, row_number):
    tr = row._tr
    # An omitted/merged cell is not a visible empty field. python-docx may repeat
    # a vertically merged predecessor's text in a child row.
    if tr.xpath(
        "./w:trPr/w:gridBefore|./w:trPr/w:gridAfter|./w:tc/w:tcPr/w:gridSpan|./w:tc/w:tcPr/w:vMerge|./w:tc/w:tcPr/w:hMerge"
    ):
        return None
    if len(cells) != len(tr.tc_lst) or any(
        c._tc is not tc for c, tc in zip(cells, tr.tc_lst)
    ):
        return None
    states = []
    # For confidence about a cell's text/emptiness exclude runs carrying drawings,
    # fields, tracked changes, controls, nested tables, content controls, etc.
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    def ordinary(el):
        if el.tag in (w + "tcPr", w + "pPr", w + "rPr"):
            return not el.xpath(
                ".//*[local-name()='vanish' or local-name()='webHidden' or contains(local-name(),'Change')]"
            )
        return el.tag in {
            w + k for k in ("tc", "p", "r", "t", "tab", "br", "cr")
        } and all(ordinary(a) for a in el)

    for c in cells:
        states.append(
            ("text" if c.text.strip() else "word-empty-text")
            if ordinary(c._tc)
            else "unknown"
        )
    return dict(table=table, row=row_number, states=states)


def pdf_grid_metadata(rows, idx, values, table, xgrid):
    """Single-column native boxes only. Mark extent only if every covered row
    has no independent box at that column, and the end is an observed y-boundary.
    Opaque extraction/blank never proves an empty native PDF cell.
    """
    row = rows[idx]
    states = ["unknown"] * len(values)
    through = {}
    if len(row.cells) == len(values) == len(xgrid) - 1:
        tol = 0.2
        for j, (b, v) in enumerate(zip(row.cells, values)):
            if (
                not b
                or not v
                or abs(b[0] - xgrid[j]) > tol
                or abs(b[2] - xgrid[j + 1]) > tol
            ):
                continue
            states[j] = "text"
            ends = idx
            while ends + 1 < len(rows) and rows[ends + 1].bbox[1] < b[3] - tol:
                nxt = rows[ends + 1]
                if len(nxt.cells) != len(values) or nxt.cells[j] is not None:
                    break
                ends += 1
            boundary = (
                rows[ends + 1].bbox[1]
                if ends + 1 < len(rows)
                else max(r.bbox[3] for r in rows)
            )
            if ends > idx and abs(boundary - b[3]) <= tol:
                through[str(j + 1)] = ends + 1

    def box(b):
        return [round(x, 3) for x in b] if b is not None else None

    return dict(
        table=table,
        row=idx + 1,
        states=states,
        through=through,
        bounds=box(row.bbox),
        boxes=[box(b) for b in row.cells],
    )


def ruled_cells(binary, box, rows):
    """A table-wide OCR box alone cannot locate a cell. Require matching physical rules."""
    from PIL import Image

    from .documents import PDF_LOCK, pdfium

    if (
        not rows
        or len({len(r) for r in rows}) != 1
        or not rows[0]
        or len(box) != 4
        or not all(0 <= v <= 1 for v in box)
    ):
        return {}
    try:
        with PDF_LOCK:
            doc = pdfium.PdfDocument(binary)
            try:
                p = doc[0]
                image = p.render(scale=min(2, 2600 / max(p.get_size()))).to_pil().convert("L")
            finally:
                doc.close()
        x, y, right, bottom = [round(i * size) for i, size in zip(box, image.size * 2)]
        table = image.crop((x, y, right, bottom)).point(lambda a: 0 if a < 165 else 255)

        def lines(axis, count):
            size = table.size[axis]
            strip = table.resize((size, 1) if axis == 0 else (1, size), Image.Resampling.BOX)
            spans = []
            for n, v in enumerate(strip.tobytes()):
                if v > 80:
                    continue
                if not spans or n - spans[-1][1] > 2:
                    spans.append([n, n])
                else:
                    spans[-1][1] = n
            points = [(l + r) // 2 for l, r in spans]
            if len(points) != count + 1 or points[0] > size * 0.05 or points[-1] < size * 0.95:
                return []
            return [round((i + (x, y)[axis]) / image.size[axis], 6) for i in points]

        xs = lines(0, len(rows[0]))
        ys = lines(1, len(rows))
        if not xs or not ys:
            return {}
        return {
            i: [[xs[j], ys[i], xs[j + 1], ys[i + 1]] for j in range(len(row))]
            for i, row in enumerate(rows)
        }
    except (ValueError, IndexError, TypeError, OSError, RuntimeError):
        return {}


