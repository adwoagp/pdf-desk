"""Find tables in PDF pages, and write simple .xlsx files. Standard library plus MuPDF only."""
import bisect
import csv
import io
import re
import zipfile
from xml.sax.saxutils import escape

_PLAIN = re.compile(r"-?(0|[1-9]\d{0,14})$")
_POINT = re.compile(r"-?(\d{1,3}(,\d{3})+\.\d+|\d+\.\d{1,2}|\d+\.\d{4,})$")
_COMMA = re.compile(r"-?(\d{1,3}(\.\d{3})+,\d+|\d+,\d{1,2}|\d+,\d{4,})$")


def number(text):
    """The value of an unambiguous number, else None ('1.234' could be either style, so it stays text)."""
    t = text.strip()
    if _PLAIN.match(t):
        return int(t)
    if _POINT.match(t):
        return float(t.replace(",", ""))
    if _COMMA.match(t):
        return float(t.replace(".", "").replace(",", "."))
    return None


def _col(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def xlsx(sheets):
    """Bytes of a workbook from [(name, rows of strings)]."""
    names, books, rels, types = set(), [], [], []
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n, (name, rows) in enumerate(sheets, 1):
            name = re.sub(r"[\[\]:*?/\\']", " ", name)[:28] or "Sheet"
            while name.lower() in names:
                name = f"{name[:24]} {n}"
            names.add(name.lower())
            widths, body = {}, []
            for r, row in enumerate(rows, 1):
                cells = []
                for c, text in enumerate(row):
                    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(text or ""))[:32000]
                    if not text:
                        continue
                    widths[c] = min(max(widths.get(c, 8), max(map(len, text.split("\n"))) + 2), 60)
                    v = number(text)
                    cells.append(f'<c r="{_col(c)}{r}"><v>{v!r}</v></c>' if v is not None else
                                 f'<c r="{_col(c)}{r}" t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>')
                body.append(f'<row r="{r}">{"".join(cells)}</row>')
            cols = "".join(f'<col min="{c + 1}" max="{c + 1}" width="{w}" customWidth="1"/>' for c, w in sorted(widths.items()))
            z.writestr(f"xl/worksheets/sheet{n}.xml",
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/'
                       f'spreadsheetml/2006/main">{f"<cols>{cols}</cols>" if cols else ""}<sheetData>{"".join(body)}</sheetData></worksheet>')
            books.append(f'<sheet name="{escape(name, {chr(34): "&quot;"})}" sheetId="{n}" r:id="rId{n}"/>')
            rels.append(f'<Relationship Id="rId{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                        f'worksheet" Target="worksheets/sheet{n}.xml"/>')
            types.append(f'<Override PartName="/xl/worksheets/sheet{n}.xml" ContentType="application/vnd.openxmlformats-'
                         'officedocument.spreadsheetml.worksheet+xml"/>')
        head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        rel = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
        z.writestr("xl/workbook.xml", f'{head}<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                   f'<sheets>{"".join(books)}</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", f'{head}<Relationships {rel}>{"".join(rels)}</Relationships>')
        z.writestr("_rels/.rels", f'{head}<Relationships {rel}><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
                   'officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("[Content_Types].xml", f'{head}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType='
                   f'"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>{"".join(types)}</Types>')
    return out.getvalue()


def decode(data):
    for enc in ("utf-8-sig", "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1")


def read_csv(data):
    text = decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:20000], ",;\t|")
    except csv.Error:
        dialect = csv.excel
    return list(csv.reader(io.StringIO(text), dialect))


# ---- tables in pages ------------------------------------------------------
def _cluster(values, tol=3):
    out = []
    for v in sorted(values):
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(g) / len(g) for g in out]


def _segments(page):
    hs, vs = [], []
    for d in page.get_drawings():
        for it in d["items"]:
            if it[0] == "l":
                (x0, y0), (x1, y1) = it[1], it[2]
                if abs(y0 - y1) < 1.5 and abs(x0 - x1) > 5:
                    hs.append((y0, min(x0, x1), max(x0, x1)))
                elif abs(x0 - x1) < 1.5 and abs(y0 - y1) > 5:
                    vs.append((x0, min(y0, y1), max(y0, y1)))
            elif it[0] == "re":
                r = it[1]
                if r.height < 3 and r.width > 5:
                    hs.append((r.y0, r.x0, r.x1))
                elif r.width < 3 and r.height > 5:
                    vs.append((r.x0, r.y0, r.y1))
                elif r.width > 5 and r.height > 5:
                    hs += [(r.y0, r.x0, r.x1), (r.y1, r.x0, r.x1)]
                    vs += [(r.x0, r.y0, r.y1), (r.x1, r.y0, r.y1)]
    return hs, vs


def _grids(page):
    """Ruled tables as (x borders, y borders)."""
    hs, vs = _segments(page)
    if len(hs) + len(vs) > 6000:  # a drawing or map, not a table
        return []
    vs.sort()
    left = [v[0] for v in vs]
    group = list(range(len(hs) + len(vs)))

    def root(i):
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i
    for i, (y, x0, x1) in enumerate(hs):
        for k in range(bisect.bisect_left(left, x0 - 3), bisect.bisect_right(left, x1 + 3)):
            j, (_, y0, y1) = k + len(hs), vs[k]
            if y0 - 3 <= y <= y1 + 3:
                group[root(i)] = root(j)
    parts = {}
    for i in range(len(group)):
        parts.setdefault(root(i), []).append(i)
    out = []
    for ids in parts.values():
        ys = _cluster([hs[i][0] for i in ids if i < len(hs)])
        xs = _cluster([vs[i - len(hs)][0] for i in ids if i >= len(hs)])
        if len(xs) >= 3 and len(ys) >= 3:
            out.append((xs, ys))
    return sorted(out, key=lambda g: (g[1][0], g[0][0]))


def _join(words):
    """Words of one cell as text, line by line."""
    lines = []
    for w in sorted(words, key=lambda w: (w[1] + w[3]) / 2):
        mid = (w[1] + w[3]) / 2
        if lines and abs(mid - lines[-1][0]) < (w[3] - w[1]) * 0.5:
            lines[-1][1].append(w)
        else:
            lines.append((mid, [w]))
    return "\n".join(" ".join(w[4] for w in sorted(ws, key=lambda w: w[0])) for _, ws in lines)


def _text_rows(words):
    """Rows and columns guessed from the white space, for pages without ruled tables."""
    rows = []
    for w in sorted(words, key=lambda w: (w[1] + w[3]) / 2):
        mid = (w[1] + w[3]) / 2
        if rows and abs(mid - rows[-1][0]) < (w[3] - w[1]) * 0.5:
            rows[-1][1].append(w)
        else:
            rows.append((mid, [w]))
    split = []
    for _, ws in rows:
        cells = []
        for w in sorted(ws, key=lambda w: w[0]):
            if cells and w[0] - cells[-1][1] < (w[3] - w[1]) * 0.9:
                cells[-1][1] = w[2]
                cells[-1][2] += " " + w[4]
            else:
                cells.append([w[0], w[2], w[4]])
        split.append(cells)
    spans = []
    for x0, x1, _ in sorted(c for cells in split if len(cells) > 1 for c in cells):
        if spans and x0 < spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], x1)
        else:
            spans.append([x0, x1])
    out = []
    for cells in split:
        row = [""] * max(len(spans), 1)
        for x0, x1, text in cells:
            i = max((i for i, s in enumerate(spans) if s[0] <= x0 + 1), default=0)
            row[i] = f"{row[i]} {text}".strip()
        out.append(row)
    return out


def tables(doc):
    return [t for part in table_steps(doc) for t in part]


def table_steps(doc):
    """Per page, [(sheet name, rows)]: its ruled tables, or the text in columns where it has none."""
    for p in range(len(doc)):
        out = []
        page = doc.page(p)
        m = page.rotation_matrix
        words = []
        for w in doc.words(p):
            r = type(page.rect)(w[:4]) * m
            words.append((r.x0, r.y0, r.x1, r.y1, w[4]))
        grids = _grids(page) if not page.rotation else []
        for n, (xs, ys) in enumerate(grids, 1):
            cells = {}
            for w in words:
                x, y = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
                if xs[0] <= x <= xs[-1] and ys[0] <= y <= ys[-1]:
                    c, r = sum(x > v for v in xs) - 1, sum(y > v for v in ys) - 1
                    cells.setdefault((max(r, 0), max(c, 0)), []).append(w)
            if cells:
                rows = [[_join(cells.get((r, c), [])) for c in range(len(xs) - 1)] for r in range(len(ys) - 1)]
                out.append((f"Page {p + 1}" + (f" table {n}" if len(grids) > 1 else ""), rows))
        if not grids and words:
            out.append((f"Page {p + 1}", _text_rows(words)))
        yield out
