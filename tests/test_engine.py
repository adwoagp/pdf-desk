import os
import pytest
import pymupdf as mu
from conftest import build, png
from pdfdesk import engine, fonts
from pdfdesk.engine import PdfDoc, PdfError, NeedPassword, Style

def item(d, needle, p=0, para=False):
    return next(t for t in d.text_items(p, para) if needle in t.text)
def reopen(d, pw=""): return PdfDoc(d.output(), password=pw)
def dark(d, p, rect, dpi=72):
    """fraction of non-white pixels in the displayed rect"""
    pm = d.page(p).get_pixmap(clip=rect, alpha=False); s = pm.samples
    return sum(1 for i in range(0, len(s), 3) if s[i:i+3] != b"\xff\xff\xff") / max(1, len(s)//3)

def test_edit_line_keeps_tight_neighbours(doc):
    t = item(doc, "line1"); doc.edit_text(t, "gypsy CHANGED ÄÖ€ jumps")
    txt = reopen(doc).page(0).get_text()
    assert "gypsy CHANGED ÄÖ€ jumps" in txt and "line1" not in txt
    assert "gypsy line0 jumps" in txt and "gypsy line2 jumps" in txt
    n = item(doc, "CHANGED"); assert abs(n.spans[0]["origin"][1] - t.spans[0]["origin"][1]) < .1

@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_edit_and_add_on_rotated(rot):
    d = PdfDoc(build(1, rot)); t = item(d, "title")
    d.edit_text(t, "New title"); n = item(d, "New title")
    assert abs(n.rect.x0 - t.rect.x0) < 1 and n.dir == t.dir
    page = d.page(0); seen = mu.Point(150, 420)
    d.add_text(0, seen * page.derotation_matrix, "Upright", Style(size=20))
    r = item(d, "Upright").rect * d.page(0).rotation_matrix
    assert r.width > r.height and abs(r.x0 - 150) < 3 and abs(r.y0 - 420) < 6
    d.number_pages(); f = item(d, "1 / 1").rect * d.page(0).rotation_matrix
    assert f.y0 > d.page(0).rect.height - 45 and f.width > f.height

def test_rotated_text_line():
    m = mu.open(); p = m.new_page(); p.insert_text((100, 400), "Vertical words", fontsize=14, rotate=90)
    d = PdfDoc(m.tobytes()); t = item(d, "Vertical"); d.edit_text(t, "Vertical edited")
    n = item(d, "Vertical edited"); assert abs(n.dir[1] - t.dir[1]) < .01 and abs(n.rect.x0 - t.rect.x0) < 3
    assert len(d.text_items(0)) == 1

def test_mixed_style_line():
    m = mu.open(); p = m.new_page()
    p.insert_text((50, 100), "Label:", fontname="hebo", fontsize=12); p.insert_text((92, 100), " value here", fontname="helv", fontsize=12)
    d = PdfDoc(m.tobytes()); t = item(d, "Label")
    d.edit_text(t, t.text.replace("value", "price")); n = item(d, "price")
    assert "Bold" in n.spans[0]["font"] and "Bold" not in n.spans[-1]["font"]
    assert n.spans[0]["bbox"] == t.spans[0]["bbox"]

def test_restyle_move_delete_paragraph(doc):
    t = item(doc, "title"); doc.edit_text(t, t.text, Style("Times New Roman", 30, True, False, (1, 0, 0)))
    n = item(doc, "title"); assert n.style.family == "Times New Roman" and n.style.size == 30 and n.style.color == (1, 0, 0)
    doc.move_text(n, 20, 40); m = item(doc, "title"); assert abs(m.rect.x0 - n.rect.x0 - 20) < .5 and abs(m.rect.y0 - n.rect.y0 - 40) < .5
    doc.edit_text(m, ""); assert "title" not in doc.page(0).get_text()
    p = item(doc, "line0", para=True); doc.edit_text(p, "one two three four five six seven eight nine ten")
    assert "line1" not in doc.page(0).get_text() and item(doc, "one two").rect.x1 <= p.rect.x1 + 3 and "ten" in doc.page(0).get_text()

def test_edit_keeps_links_marks_images(doc):
    with doc.op("x"):
        doc.page(0).insert_link({"kind": mu.LINK_URI, "from": item(doc, "title").rect, "uri": "https://example.com"})
    doc.mark_redactions({0: [item(doc, "line2").rect]})
    doc.edit_text(item(doc, "title"), "Changed")
    assert doc.pending_redactions() == 1 and "line2" in doc.page(0).get_text()
    assert len(doc.page(0).get_links()) == 1 and len(doc.images(0)) == 1

def test_images(doc):
    i = doc.images(0)[0]; assert i.rect.round() == mu.IRect(300, 300, 420, 380)
    doc.place_image(i, (100, 500, 220, 580)); assert dark(doc, 0, (110, 510, 210, 570)) == 1 and dark(doc, 0, (300, 300, 420, 380)) == 0
    i = doc.images(0)[0]; assert i.rect.round() == mu.IRect(100, 500, 220, 580)
    doc.delete_image(i); assert dark(doc, 0, (100, 500, 220, 580)) == 0
    assert dark(doc, 1, (310, 310, 410, 370)) == 1      # other pages untouched

@pytest.mark.parametrize("rot", [0, 90, 270])
def test_add_image_rotated_upright(rot):
    d = PdfDoc(build(1, rot)); pm = mu.Pixmap(mu.csRGB, mu.IRect(0, 0, 40, 40)); pm.set_rect(pm.irect, (0, 0, 255)); pm.set_rect(mu.IRect(0, 0, 40, 20), (255, 0, 0))
    d.add_image(0, mu.Rect(200, 500, 300, 560) * d.page(0).derotation_matrix, pm.tobytes("png"))
    px = d.page(0).get_pixmap(alpha=False); assert px.pixel(250, 510)[0] > 200 and px.pixel(250, 550)[2] > 200

def test_comments_and_move(doc):
    doc.add_markup("highlight", 0, doc.search(0, "title"), (1, 1, 0)); doc.add_note(0, (400, 50), "hi")
    for k in ("rectangle", "ellipse", "line", "arrow"): doc.add_shape(k, 0, (100, 600), (200, 650), (1, 0, 0))
    doc.add_ink(0, [[(10, 10), (20, 30), (40, 20)]], (0, 0, 1)); doc.add_stamp(0, mu.Rect(300, 600, 450, 650), "Approved")
    a = doc.annots(0); assert len(a) == 8
    for xref, kind, r, _ in a:
        if doc.movable(kind):
            doc.move_annot(0, xref, 15, 25)
            assert any(k == kind and abs(q.x0 - r.x0 - 15) < 1.5 and abs(q.y0 - r.y0 - 25) < 1.5 for _, k, q, _ in doc.annots(0)), kind
    n = next(x for x in doc.annots(0) if x[1] == "Text"); doc.set_note(0, n[0], "bye")
    assert any(x[3] == "bye" for x in reopen(doc).annots(0)); doc.delete_annot(0, doc.annots(0)[0][0]); assert len(doc.annots(0)) == 7

def test_forms():
    m = mu.open(); p = m.new_page()
    def w(kind, name, y, **k):
        x = mu.Widget(); x.field_type = kind; x.field_name = name; x.rect = mu.Rect(50, y, 200, y + 20)
        for a, b in k.items(): setattr(x, a, b)
        p.add_widget(x)
    w(mu.PDF_WIDGET_TYPE_TEXT, "name", 50); w(mu.PDF_WIDGET_TYPE_CHECKBOX, "ok", 100); w(mu.PDF_WIDGET_TYPE_COMBOBOX, "c", 150, choice_values=["a", "b"])
    d = PdfDoc(m.tobytes()); f = {x.field_name: x.xref for x in d.widgets(0)}
    d.set_field(0, f["name"], "Zoë"); d.set_field(0, f["ok"], True); d.set_field(0, f["c"], "b")
    v = {x.field_name: x.field_value for x in reopen(d).widgets(0)}; assert v["name"] == "Zoë" and v["ok"] not in (False, "Off") and v["c"] == "b"
    d.flatten(); assert not d.widgets(0) and "Zoë" in d.page(0).get_text()

def titles(d): return [d.page(i).get_text().split("\n")[0] for i in range(len(d))]
def test_pages(doc, tmp_path):
    doc.move_pages([0], 3); assert titles(doc) == ["Page 2 title", "Page 3 title", "Page 1 title"]
    assert [(t[1], t[2]) for t in sorted(doc.toc(), key=lambda t: t[1])] == [("Chapter 1", 3), ("Chapter 2", 1), ("Chapter 3", 2)]
    doc.undo(); assert titles(doc)[0] == "Page 1 title"
    doc.move_pages([1, 2], 0); assert titles(doc)[2] == "Page 1 title"; doc.undo()
    doc.rotate([0], 90); assert doc.page(0).rect.width == 800
    doc.delete_pages([1]); assert titles(doc) == ["Page 1 title", "Page 3 title"]
    doc.duplicate([0, 1]); assert titles(doc) == ["Page 1 title"] * 2 + ["Page 3 title"] * 2
    doc.insert_blank(0); assert len(doc) == 5 and doc.page(0).get_text() == ""
    doc.insert_file(PdfDoc(build(2)), 1); assert titles(doc)[1:3] == ["Page 1 title", "Page 2 title"]
    with pytest.raises(PdfError): doc.delete_pages(range(len(doc)))
    assert titles(doc.extract([2, 1])) == ["Page 2 title", "Page 1 title"]
    out = doc.split(3, str(tmp_path), "s"); assert [len(PdfDoc.open(o)) for o in out] == [3, 3, 1]
    assert len(PdfDoc.merge([PdfDoc.open(o) for o in out])) == 7

def test_crop(doc):
    doc.crop([0], (40, 80, 300, 320)); assert doc.page(0).rect.round() == mu.IRect(0, 0, 260, 240)
    t = item(doc, "title"); assert abs(t.rect.x0 - 10) < 1
    doc.edit_text(t, "Cropped"); assert abs(item(doc, "Cropped").rect.x0 - 10) < 1
    doc.crop([0], (0, 0, 200, 100)); doc.uncrop([0]); assert doc.page(0).rect.width == 600

def test_redaction_is_permanent(doc):
    r = item(doc, "line1").rect; r = mu.Rect(r.x0, r.y0 + 5, r.x1, r.y1 - 5)
    doc.add_note(0, (60, 205), "line1 secret"); doc.mark_redactions({0: [r, mu.Rect(300, 300, 360, 340)]})
    doc.apply_redactions(); data = doc.output(); d = PdfDoc(data)
    raw = b"".join(d.doc.xref_stream(x) or b"" for x in range(1, d.doc.xref_length()) if d.doc.xref_is_stream(x))
    raw += b"".join(d.doc.xref_object(x).encode() for x in range(1, d.doc.xref_length()))
    assert "line1" not in d.page(0).get_text() and b"line1 secret" not in raw and not d.annots(0) and d.pending_redactions() == 0
    pm = mu.Pixmap(d.doc, d.page(0).get_images()[0][0]); assert pm.pixel(2, 2)[:3] != (200, 30, 30)
    doc.undo(); assert "line1" in doc.page(0).get_text()

def test_password_survives_edit(doc, tmp_path):
    doc.protect("usr", "own", engine.PRINT); doc.edit_text(item(doc, "title"), "Secret edit"); p = str(tmp_path / "a.pdf"); doc.save(p)
    with pytest.raises(NeedPassword): PdfDoc.open(p)
    with pytest.raises(NeedPassword): PdfDoc.open(p, "bad")
    u = PdfDoc.open(p, "usr"); assert not u.is_owner and "Secret edit" in u.page(0).get_text()
    with pytest.raises(PdfError): u.edit_text(item(u, "Secret"), "x")
    with pytest.raises(PdfError): u.text()
    with pytest.raises(PdfError): u.unprotect()
    with pytest.raises(PdfError): u.extract([0])
    assert not u.unlock("nope") and u.unlock("own"); u.unprotect(); assert not reopen(u).encrypted
    u.undo(); assert u.encrypted and u.is_owner
def test_restricted_without_open_password(doc):
    doc.protect("", "own", engine.PRINT); u = reopen(doc); assert not u.is_owner and not u.allows(engine.MODIFY) and u.allows(engine.PRINT)

def test_undo_redo_dirty(doc, tmp_path):
    assert not doc.dirty; doc.rotate([0], 90); assert doc.dirty; doc.undo(); assert not doc.dirty; doc.redo(); assert doc.dirty and doc.page(0).rotation == 90
    doc.save(str(tmp_path / "x.pdf")); assert not doc.dirty; doc.undo(); assert doc.dirty
def test_failed_op_rolls_back(doc):
    with pytest.raises(PdfError):
        with doc.op("Boom") as d: d.delete_page(0); raise RuntimeError("no")
    assert len(doc) == 3 and not doc.dirty and doc.undo_name is None
def test_failed_save_keeps_original(doc, tmp_path):
    p = tmp_path / "x.pdf"; p.write_bytes(b"original"); doc.rotate([0], 90)
    with open(p, "rb"):
        with pytest.raises(PdfError): doc.save(str(p))
    assert p.read_bytes() == b"original" and doc.dirty and len(os.listdir(tmp_path)) == 1

def test_watermark_compress_export(doc, tmp_path):
    doc.watermark("DRAFT"); assert "DRAFT" in doc.page(2).get_text()
    import random; random.seed(1); pm = mu.Pixmap(mu.csRGB, 1500, 1500, random.randbytes(1500*1500*3), False)
    doc.add_image(0, mu.Rect(50, 400, 250, 600), pm.tobytes("png")); a, b = doc.compress(); assert b < a / 3
    out = doc.export_images(str(tmp_path), "p", 72, "jpg"); assert len(out) == 3 and mu.Pixmap(out[0]).width == 600
    assert "Page 3 title" in doc.text()
def test_font_subsetting_keeps_file_small_and_looks_same(doc):
    doc.edit_text(item(doc, "title"), "Subset ÄÖÜ check"); data = doc.output(); assert len(data) < 120_000, len(data)
    d = PdfDoc(data); assert d.page(0).get_pixmap().samples == doc.page(0).get_pixmap().samples
    d.edit_text(item(d, "Subset"), "Zebra quick xyz"); assert "Zebra quick xyz" in reopen(d).page(0).get_text()
def test_hidden_info_and_metadata(doc):
    doc.set_metadata({"author": "Me"}); assert reopen(doc).doc.metadata["author"] == "Me"; doc.remove_hidden_info(); assert not reopen(doc).doc.metadata["author"]
def test_bad_files(tmp_path):
    for n, b in (("a.pdf", b"garbage"), ("b.pdf", b""), ("c.png", b"nope")):
        (tmp_path / n).write_bytes(b)
        with pytest.raises(PdfError): PdfDoc.open(str(tmp_path / n))
    with pytest.raises(PdfError): PdfDoc.open(str(tmp_path / "missing.pdf"))
    (tmp_path / "ok.png").write_bytes(png()); assert len(PdfDoc.open(str(tmp_path / "ok.png"))) == 1
