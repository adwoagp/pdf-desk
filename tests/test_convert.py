import os, io, time, zipfile, subprocess
import pytest
import pymupdf as mu
from conftest import build, png
from test_engine import item, titles, reopen
from pdfdesk import convert, sheets, engine
from pdfdesk.engine import PdfDoc, PdfError, parse_ranges

def docx(text):
    b = io.BytesIO(); z = zipfile.ZipFile(b, "w")
    z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    z.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    z.writestr("word/document.xml", f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>')
    z.close(); return b.getvalue()
def table_pdf(ruled=True):
    m = mu.open(); p = m.new_page(); data = [["Item", "Qty", "Price"], ["Pipe DN 100", "12", "1.234,50"], ["Valve", "3", "99.95"]]
    for r, row in enumerate(data):
        for c, t in enumerate(row): p.insert_text((60 + 130 * c, 115 + 20 * r), t)
    if ruled:
        for r in range(4): p.draw_line((50, 100 + 20 * r), (440, 100 + 20 * r))
        for c in range(4): p.draw_line((50 + 130 * c, 100), (50 + 130 * c, 160))
    return PdfDoc(m.tobytes()), data

@pytest.mark.parametrize("ruled", [True, False])
def test_tables(ruled):
    d, data = table_pdf(ruled); got = sheets.tables(d); assert len(got) == 1 and got[0][1] == data
def test_numbers():
    f = sheets.number; assert (f("12"), f("1.234,50"), f("1,234.5"), f("99.95"), f("-3,5")) == (12, 1234.5, 1234.5, 99.95, -3.5)
    assert [f(x) for x in ("1.234", "1,234", "007", "12.05.2026", "", "a1")] == [None] * 6
def test_csv_separators():
    assert sheets.read_csv("a;b\n1,5;ä\n".encode("cp1252")) == [["a", "b"], ["1,5", "ä"]] and sheets.read_csv(b"a,b\n1,2\n") == [["a", "b"], ["1", "2"]]
def test_ranges():
    assert parse_ranges("1-3, 5,8-", 9) == [[0, 1, 2], [4], [7, 8]]
    for bad in ("0", "3-2", "x", "1,,2", "10", ""):
        with pytest.raises(PdfError): parse_ranges(bad, 9)

def test_text_file(tmp_path):
    p = tmp_path / "n.txt"; p.write_text("Grüße\tTab\n" + "long " * 60 + "\n" + "x" * 300 + "\n\n" + "line\n" * 100 + "日本 \x01", encoding="utf-8"); t = time.time(); d = convert.from_text(str(p))
    txt = "".join(d.page(i).get_text() for i in range(len(d))); assert "Grüße" in txt and txt.count("line") == 100 and txt.count("x") == 300 and len(d) >= 2 and d.dirty and d.title == "n.pdf"
    assert all(w[2] <= 595 - 50 for i in range(len(d)) for w in d.words(i)) and time.time() - t < 5

def test_page_tools(doc, tmp_path):
    doc.reverse(); assert titles(doc)[0] == "Page 3 title"; doc.undo()
    doc.interleave(PdfDoc(build(2)), True); assert titles(doc) == ["Page 1 title", "Page 2 title", "Page 2 title", "Page 1 title", "Page 3 title"]; doc.undo()
    doc.replace_page(2, PdfDoc(build(1))); assert titles(doc) == ["Page 1 title", "Page 2 title", "Page 1 title"]; doc.undo()
    out = doc.split_groups([(t, p) for t, p in doc.chapters()], str(tmp_path), "s"); assert [os.path.basename(o) for o in out] == [f"s - Chapter {i}.pdf" for i in (1, 2, 3)]
    assert len(doc.extract_pictures(str(tmp_path), "p")) >= 1
    with pytest.raises(PdfError): PdfDoc().chapters()
def test_bookmarks(doc):
    doc.add_bookmark("Middle", 1); assert [t[1] for t in doc.toc()] == ["Chapter 1", "Chapter 2", "Middle", "Chapter 3"]
    doc.rename_bookmark(2, "New"); assert doc.toc()[2][1:3] == ["New", 2]; doc.delete_bookmark(0); assert [t[1] for t in reopen(doc).toc()] == ["Chapter 2", "New", "Chapter 3"]
@pytest.mark.parametrize("rot", [0, 90])
def test_halve(rot):
    d = PdfDoc(build(1, rot)); w = d.page(0).rect.width; d.halve([0]); assert len(d) == 2 and all(abs(d.page(i).rect.width - w / 2) < 1 for i in (0, 1))
    a, b = (d.page(i).get_text() for i in (0, 1)); assert ("title" in a) != ("title" in b)
@pytest.mark.parametrize("rot", [0, 90])
def test_sheets(rot):
    d = PdfDoc(build(3, rot)); d.add_shape("rectangle", 0, (50, 500), (150, 600), (1, 0, 0)); two = d.sheets(2); assert len(two) == 2 and "Page 1 title" in two.page(0).get_text() and "Page 2 title" in two.page(0).get_text()
    a = d.sheets(1); assert [sorted((round(p.rect.width), round(p.rect.height))) for p in a.doc] == [[595, 842]] * 3 and len(d.sheets(4)) == 1
    assert (a.page(0).rect.width > a.page(0).rect.height) == bool(rot)

office = pytest.mark.skipif(not convert.has("Word"), reason="needs Office")
@office
def test_word_both_ways(tmp_path):
    p = tmp_path / "brief ä & 'x'.docx"; p.write_bytes(docx("Hallo Wörld")); d = convert.wait(convert.to_pdf(str(p))); assert "Hallo Wörld" in d.page(0).get_text() and d.path is None and d.dirty and d.title.startswith("brief")
    out = str(tmp_path / "back.docx"); convert.wait(convert.to_word(d, out)); assert "Hallo" in zipfile.ZipFile(out).read("word/document.xml").decode()
@office
def test_excel_both_ways(tmp_path):
    d, data = table_pdf(); out = str(tmp_path / "t.xlsx"); convert.wait(convert.to_excel(d, out)); e = convert.wait(convert.to_pdf(out)); assert "Pipe DN 100" in e.page(0).get_text() and "1234" in e.page(0).get_text()
@office
def test_csv(tmp_path):
    c = tmp_path / "c.csv"; c.write_text("Name;Wert\nRohr;1,5\n"); t = convert.wait(convert.to_pdf(str(c))).page(0).get_text(); assert "Rohr" in t and ";" not in t
@office
def test_slides_both_ways(tmp_path):
    out = str(tmp_path / "s.pptx"); convert.wait(convert.to_slides(PdfDoc(build(2)), out)); d = convert.wait(convert.to_pdf(out)); assert len(d) == 2 and abs(d.page(0).rect.width / d.page(0).rect.height - .75) < .02
@office
def test_damaged_office_file(tmp_path):
    p = tmp_path / "bad.xlsx"; p.write_bytes(b"PK\x03\x04 broken"); 
    with pytest.raises(PdfError): convert.wait(convert.to_pdf(str(p)))
@office
def test_cancel_cleans_up(tmp_path):
    p = tmp_path / "a.docx"; p.write_bytes(docx("x")); j = convert.to_pdf(str(p)); j.poll(); time.sleep(1.5); j.cancel(); assert not os.path.exists(j.folder)
    time.sleep(6); left = subprocess.run(["powershell", "-NoProfile", "-Command", f"@(Get-CimInstance Win32_Process -Filter 'Name=''WINWORD.EXE''' | ? {{ $_.CommandLine -match 'Embedding' -and $_.CreationDate -ge [DateTimeOffset]::FromUnixTimeSeconds({j.since}).LocalDateTime }}).Count"], capture_output=True, text=True).stdout.strip(); assert left == "0"
@pytest.mark.parametrize("rot", [0, 90])
def test_ocr(rot):
    langs = convert.ocr_languages()
    if not langs: pytest.skip("no OCR language")
    m = mu.open(); p = m.new_page(width=600, height=400); p.insert_text((60, 120), "Invoice number 4711", fontsize=28); pm = p.get_pixmap(dpi=200)
    s = mu.open(); q = s.new_page(width=600, height=400) if not rot else s.new_page(width=400, height=600); q.set_rotation(rot); q.insert_image(mu.Rect(0, 0, 600, 400) * q.derotation_matrix, pixmap=pm, rotate=rot); d = PdfDoc(s.tobytes())
    assert d.pages_without_text() == [0]; before = d.page(0).get_pixmap().samples; d.add_ocr(convert.wait(convert.ocr(d, [0], langs[0][0])))
    r = d.search(0, "Invoice"); assert r and d.search(0, "471") and d.page(0).get_pixmap().samples == before; v = r[0] * d.page(0).rotation_matrix; assert abs(v.x0 - 62) < 15 and 85 < v.y0 < 115 and v.width > v.height
