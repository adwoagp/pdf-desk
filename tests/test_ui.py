import os
import pytest
import pymupdf as mu
from conftest import build, png
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog
from PySide6.QtPrintSupport import QPrinter
from pdfdesk import window as W
from pdfdesk.engine import PdfDoc, NeedPassword

@pytest.fixture(scope="session")
def app():
    a = QApplication.instance() or QApplication([]); a.setStyle("Fusion"); return a

@pytest.fixture
def win(app, tmp_path, monkeypatch):
    w = W.MainWindow(QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)); w.data_dir = str(tmp_path / "data")
    w.errors, w.answers, w.asked = [], [], []
    monkeypatch.setattr(w, "error", w.errors.append)
    def ask(text, *b): w.asked.append(text); return w.answers.pop(0)
    monkeypatch.setattr(w, "ask", ask)
    w.resize(1200, 900); w.show(); yield w
    for i in range(w.tabs.count()): w.tabs.widget(i).view.cancel_editor(); w.tabs.widget(i).doc._saved = w.tabs.widget(i).doc._state
    w.close(); w.deleteLater(); app.sendPostedEvents(None, QEvent.DeferredDelete)

def add(win, pages=3, rot=0, data=None):
    d = PdfDoc(data or build(pages, rot)); t = win.add_doc(d); QTest.qWait(60); return d, t.view

def vp(v, p, x, y):
    """viewport position of an unrotated page point"""
    r = v.to_view(p, mu.Rect(x, y, x, y)); return QPoint(round(r.x()), round(r.y()))
def mouse(v, kind, pos, btn=Qt.LeftButton, held=Qt.LeftButton):
    QApplication.sendEvent(v.viewport(), QMouseEvent(kind, QPointF(pos), QPointF(v.viewport().mapToGlobal(pos)), btn, held, Qt.NoModifier))
def click(v, p, x, y): pos = vp(v, p, x, y); mouse(v, QEvent.MouseButtonPress, pos); mouse(v, QEvent.MouseButtonRelease, pos, held=Qt.NoButton)
def drag(v, p, a, b):
    s, e = vp(v, p, *a), vp(v, p, *b); mouse(v, QEvent.MouseButtonPress, s)
    for k in (.3, .6, 1): mouse(v, QEvent.MouseMove, s + (e - s) * k, Qt.NoButton)
    mouse(v, QEvent.MouseButtonRelease, e, held=Qt.NoButton)
def find(d, s, p=0): return next(t for t in d.text_items(p) if s in t.text)
def mid(r): return (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2

@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_edit_text_by_clicking(win, rot):
    d, v = add(win, 1, rot); win.set_mode("Edit"); win.tools["edit_text"].click()
    r = find(d, "title").rect; v.goto(0, r); click(v, 0, *mid(r)); assert v.editor and v.editor.toPlainText() == "Page 1 title"
    QTest.keyClicks(v.editor, "Typed text"); QTest.keyClick(v.editor, Qt.Key_Return)
    assert not v.editor and abs(find(d, "Typed text").rect.x0 - r.x0) < 1.5 and not win.errors

def test_edit_style_escape_and_move(win):
    d, v = add(win); win.pick_tool("edit_text"); r = find(d, "title").rect
    click(v, 0, *mid(r)); QTest.keyClicks(v.editor, "zzz"); QTest.keyClick(v.editor, Qt.Key_Escape); assert not d.dirty and find(d, "title")
    click(v, 0, *mid(r)); assert win.p_size.value() == 20; win.p_size.setValue(26); win.p_bold.click()
    click(v, 0, 500, 700); s = find(d, "title").style; assert s.size == 26 and s.bold
    r = find(d, "title").rect; x, y = mid(r); drag(v, 0, (x, y), (x + 60, y + 30)); n = find(d, "title").rect
    assert abs(n.x0 - r.x0 - 60) < 2 and abs(n.y0 - r.y0 - 30) < 2
    win.p_para.setChecked(True); click(v, 0, 80, 205); assert "line0" in v.editor.toPlainText() and "line2" in v.editor.toPlainText(); v.cancel_editor()

def test_add_text_then_save_commits(win, tmp_path):
    d, v = add(win); d.path = str(tmp_path / "o.pdf"); win.pick_tool("add_text"); click(v, 0, 100, 500)
    QTest.keyClicks(v.editor, "Hello there"); assert win.save(); assert "Hello there" in PdfDoc.open(d.path).page(0).get_text()

def test_image_select_move_resize_delete(win):
    d, v = add(win); win.pick_tool("image"); drag(v, 0, (360, 340), (300, 440)); r = d.images(0)[0].rect
    assert abs(r.x0 - 240) < 2 and abs(r.y0 - 400) < 2
    click(v, 0, *mid(r)); drag(v, 0, (r.x1, r.y1), (r.x1 + 60, r.y1 + 40)); q = d.images(0)[0].rect; assert abs(q.width - 180) < 4 and abs(q.x0 - r.x0) < 2
    click(v, 0, *mid(q)); QTest.keyClick(v, Qt.Key_Delete); assert not d.images(0) and not win.errors

@pytest.mark.parametrize("rot", [0, 90])
def test_comment_tools(win, rot, monkeypatch):
    d, v = add(win, 1, rot); monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a: ("my note", True)); r = find(d, "title").rect
    v.goto(0, r)
    for t in ("highlight", "underline", "strikeout"): win.pick_tool(t); drag(v, 0, (r.x0 + 2, mid(r)[1]), (r.x1 - 2, mid(r)[1]))
    win.pick_tool("note"); click(v, 0, 200, 60)
    for t in ("rectangle", "ellipse", "line", "arrow", "ink", "stamp"): win.pick_tool(t); drag(v, 0, (60, 130), (150, 180))
    kinds = sorted(a[1] for a in d.annots(0))
    assert kinds == sorted(["Highlight", "Underline", "StrikeOut", "Text", "Square", "Circle", "Line", "Line", "Ink", "Stamp"]) and not win.errors
    sq = next(a for a in d.annots(0) if a[1] == "Stamp"); win.pick_tool("select"); n = len(kinds)
    click(v, 0, *mid(sq[2])); assert v.sel; QTest.keyClick(v, Qt.Key_Delete); assert len(d.annots(0)) == n - 1

def test_select_copy_and_context(win):
    d, v = add(win); r = find(d, "title").rect; y = mid(r)[1]; drag(v, 0, (r.x0 + 2, y), (r.x1 - 2, y))
    old = QApplication.clipboard().text(); assert v.selected_text() == "Page 1 title"
    QTest.keyClick(v, Qt.Key_C, Qt.ControlModifier); got = QApplication.clipboard().text(); QApplication.clipboard().setText(old); assert got == "Page 1 title"
    v.redact_selection(); assert d.pending_redactions() == 1
    v.select_all(); assert "Page 3 title" in v.selected_text()

def test_redact_and_save_prompts(win, tmp_path):
    d, v = add(win); d.path = str(tmp_path / "r.pdf"); win.pick_tool("redact"); r = find(d, "title").rect
    drag(v, 0, (r.x0 - 2, r.y0), (r.x1 + 2, r.y1)); assert d.pending_redactions() == 1
    win.answers = ["Cancel"]; assert not win.save() and not os.path.exists(d.path)
    win.answers = ["Redact and save"]; assert win.save(); assert "title" not in PdfDoc.open(d.path).page(0).get_text()

def test_search_and_mark_all(win):
    d, v = add(win); t = win.tab; t.find.setText("title"); QTest.qWait(600); assert t.results.count() == 3 and "3 results" in t.found.text()
    t.next_hit(); assert v.hit == 1 and v.current == 1
    t.mark_hits(); win.answers = ["Redact"]; win.apply_redactions(); assert "title" not in d.text()

def test_forms_by_clicking(win):
    m = mu.open(); p = m.new_page()
    for i, k in enumerate((mu.PDF_WIDGET_TYPE_TEXT, mu.PDF_WIDGET_TYPE_CHECKBOX)):
        x = mu.Widget(); x.field_type = k; x.field_name = f"f{i}"; x.rect = mu.Rect(50, 50 + 50 * i, 200, 70 + 50 * i); p.add_widget(x)
    d, v = add(win, data=m.tobytes()); click(v, 0, 100, 60); QTest.keyClicks(v.editor, "Ana"); QTest.keyClick(v.editor, Qt.Key_Return)
    click(v, 0, 60, 110); vals = [w.field_value for w in d.widgets(0)]; assert vals[0] == "Ana" and vals[1] not in (False, "Off")
    click(v, 0, 60, 110); assert d.widgets(0)[1].field_value in (False, "Off", "")

def test_page_buttons_and_undo(win, monkeypatch, tmp_path):
    d, v = add(win); win.set_mode("Pages"); t = win.tab; t.thumbs.clearSelection(); t.thumbs.item(1).setSelected(True)
    win.rotate_right(); assert d.page(1).rotation == 90
    win.undo(); assert d.page(1).rotation == 0; win.redo(); assert d.page(1).rotation == 90
    t.move_pages([0], 3); assert "Page 1" in d.page(2).get_text() and t.thumbs.selected() == [2]
    win.delete_pages(); assert len(d) == 2 == t.thumbs.count(); win.insert_blank(); win.duplicate(); assert len(d) == 4
    f = tmp_path / "i.pdf"; f.write_bytes(build(2)); monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a: ([str(f)], "")); win.insert_file(); assert len(d) == 6
    win.extract(); assert win.tabs.count() == 2 and len(win.doc) == 1 and not win.errors

def test_crop_tool(win):
    d, v = add(win); win.pick_tool("crop"); win.answers = ["All pages"]; drag(v, 0, (40, 60), (440, 360))
    assert all(abs(p.rect.width - 400) < 3 for p in d.doc) and v.tool == "select"; win.uncrop(); assert d.page(0).rect.width == 600

def test_dialog_actions(win, monkeypatch, tmp_path):
    d, v = add(win); reply = {}
    monkeypatch.setattr(W.FormDialog, "ask", classmethod(lambda c, *a, **k: {**{f[0]: (f[2]) for f in a[2]}, **reply}))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path)); monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "t.txt"), ""))
    win.watermark(); win.number_pages(); assert "DRAFT" in d.page(0).get_text() and "2 / 3" in d.text()
    win.compress(); win.split(); win.export_images(); win.export_text(); assert len(os.listdir(tmp_path)) >= 7
    reply["title"] = "T"; win.properties(); assert d.doc.metadata["title"] == "T"
    win.answers = ["Remove"]; win.scrub(); assert not d.doc.metadata["title"]; win.answers = ["Flatten"]; win.flatten()
    reply.update(user="a", user2="a"); win.protect(); assert d.encrypted; win.answers = ["Remove"]; win.unprotect(); assert not d.encrypted and not win.errors

def test_sign_and_place(win, monkeypatch):
    d, v = add(win); from pdfdesk.dialogs import SignatureDialog
    dlg = SignatureDialog(win, str(win.data_dir) + "/sig.png"); dlg.pad.strokes = [[QPointF(10, 10), QPointF(100, 60), QPointF(200, 20)]]; dlg.keep.setChecked(True); dlg.accept()
    assert dlg.png and os.path.exists(dlg.store); win.place(dlg.png, "Add signature"); click(v, 0, 200, 600); assert len(d.images(0)) == 2 and v.tool == "image"

def test_close_prompts_and_password_open(win, tmp_path, monkeypatch):
    d, v = add(win); d.rotate([0], 90); win.answers = ["Cancel"]; assert not win.close_tab(0); win.answers = ["Don't save"]; assert win.close_tab(0) and not win.doc
    e = PdfDoc(build(1)); e.protect("pw", "", 0); p = str(tmp_path / "e.pdf"); e.save(p); seq = [("bad", True), ("pw", True)]
    monkeypatch.setattr(QInputDialog, "getText", lambda *a: seq.pop(0)); win.open(p); assert win.doc and not seq
    win.open(p); assert win.tabs.count() == 1; (tmp_path / "x.pdf").write_bytes(b"no"); win.open(str(tmp_path / "x.pdf")); assert len(win.errors) == 1

def test_print_to_pdf(win, tmp_path):
    d, v = add(win); d.rotate([1], 90); pr = QPrinter(QPrinter.HighResolution); pr.setOutputFormat(QPrinter.PdfFormat); out = str(tmp_path / "p.pdf"); pr.setOutputFileName(out)
    win.print_pages(pr, [0, 1]); r = mu.open(out); assert len(r) == 2 and r[1].rect.width > r[1].rect.height
    pm = r[0].get_pixmap(alpha=False); assert any(b != 255 for b in pm.samples)

def test_views_zoom_invert_theme(win):
    d, v = add(win, 30); assert v.verticalScrollBar().value() == 0
    for z in (.1, 1, 8, 16): v.set_zoom(z); QTest.qWait(220)
    assert v._tile and sum(c[1].width() * c[1].height() * 4 for c in v._cache.values()) < 400e6
    win.fit("page"); v.goto(20); QTest.qWait(100); assert v.current == 20 and win.page_box.value() == 21; win.b_invert.click(); win.toggle_theme(); QTest.qWait(50); assert not win.errors

def test_big_document_is_quick(win):
    import time; m = mu.open()
    for i in range(2000): m.new_page()
    b = m.tobytes(); t = time.time(); d, v = add(win, data=b); v.goto(1500); QTest.qWait(50); el = time.time() - t; print("open 2000 pages", el); assert el < 4

def test_restricted_file_reports(win):
    d = PdfDoc(build(1)); d.protect("", "own", 4); b = d.output(); d, v = add(win, data=b); win.rotate_right(); assert "restricted" in win.errors[0]
    win.pick_tool("edit_text"); click(v, 0, *mid(find(d, "title").rect)); QTest.keyClicks(v.editor, "x"); v.commit_editor(); assert len(win.errors) == 2 and find(d, "title")

def test_start_screen_lists_recent_files(win, tmp_path, app):
    paths = []
    for n in "abc": p = str(tmp_path / f"{n}.pdf"); open(p, "wb").write(build(1)); paths.append(p); win.open(p)
    while win.tabs.count(): win.close_tab(0)
    os.remove(paths[0]); again = W.MainWindow(win.settings); again.resize(1000, 700); again.show(); QTest.qWait(50)
    assert again.recent.isVisible() and [again.recent.item(i).data(Qt.UserRole) for i in range(again.recent.count())] == [paths[2], paths[1]]
    r = again.recent.visualItemRect(again.recent.item(1)); QTest.mouseClick(again.recent.viewport(), Qt.LeftButton, Qt.NoModifier, r.center())
    assert again.tabs.count() == 1 and again.doc.path == paths[1]; again.close(); again.deleteLater()

def test_recent_thumbnails(win, tmp_path):
    from pdfdesk import recent
    d = PdfDoc(build(1)); d.save(str(tmp_path / "ok.pdf")); d.protect("pw", "", 0); d.save(str(tmp_path / "locked.pdf")); (tmp_path / "bad.pdf").write_bytes(b"x")
    img = {n: recent.first_page(str(tmp_path / f"{n}.pdf")).toImage() for n in ("ok", "locked", "bad")}
    red = lambda i: any(i.pixelColor(x, y).red() > 180 and i.pixelColor(x, y).green() < 60 for x in range(0, i.width(), 3) for y in range(0, i.height(), 3))
    assert red(img["ok"]) and not red(img["locked"]) and img["locked"] != img["bad"]
    os.remove(tmp_path / "ok.pdf")                      # the thumbnail does not keep the file locked
    win.settings.setValue("recent", [str(tmp_path / "locked.pdf"), str(tmp_path / "bad.pdf")]); win.sync()
    for _ in range(250):
        if not win.recent.timer.isActive(): break
        QTest.qWait(20)
    assert win.recent.count() == 2 and not win.recent.timer.isActive() and win.recent.item(0).text() == "locked.pdf"
    ten = [str(tmp_path / f"{i}.pdf") for i in range(10)]
    for p in ten: open(p, "wb").write(build(1))
    win.settings.setValue("recent", ten); win.sync(); QTest.qWait(300); g = win.recent
    assert g.visualItemRect(g.item(4)).top() == g.visualItemRect(g.item(0)).top() and g.verticalScrollBar().maximum() == 0

def test_cut_and_paste_between_documents(win):
    a, va = add(win, 3); ta = win.tab; b, vb = add(win, 1); assert not win.b_paste.isEnabled()
    win.tabs.setCurrentWidget(ta); ta.thumbs.clearSelection(); ta.thumbs.item(1).setSelected(True); ta.thumbs.item(2).setSelected(True)
    QTest.keyClick(ta.thumbs, Qt.Key_X, Qt.ControlModifier); assert len(a) == 1
    win.tabs.setCurrentIndex(1); assert win.b_paste.isEnabled(); win.paste_pages(); assert len(b) == 3 and "Page 3" in b.page(2).get_text()
    a.undo(); assert len(a) == 3; win.tabs.setCurrentIndex(0); win.select_pages(0, 1); win.cut_pages(); assert "at least one" in win.errors[0] and len(win.page_clip) == 2

def test_split_modes(win, tmp_path, monkeypatch):
    d, v = add(win, 5); monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path)); reply = {}
    monkeypatch.setattr(W.FormDialog, "ask", classmethod(lambda c, *a, **k: {**{f[0]: f[2] for f in a[2]}, **reply}))
    reply.update(mode="Page ranges", ranges="1-2, 5"); win.split(); assert sorted(os.listdir(tmp_path)) == ["Untitled - page 5.pdf", "Untitled - pages 1-2.pdf"]
    reply.update(mode="Chapters of the outline"); win.split(); assert len(os.listdir(tmp_path)) == 7 and not win.errors

def test_file_tab(win, tmp_path, monkeypatch):
    assert win.modes["File"].isChecked() and not win.b_save.isEnabled(); d, v = add(win); assert win.modes["View"].isChecked()
    d.path = str(tmp_path / "a.pdf"); d.rotate([0], 90); monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "copy.pdf"), ""))
    win.save_copy(); assert d.dirty and len(PdfDoc.open(str(tmp_path / "copy.pdf"))) == 3 and d.path.endswith("a.pdf")
    e, _ = add(win); e.path = str(tmp_path / "b.pdf"); e.rotate([0], 90); win.save_all(); assert not d.dirty and not e.dirty
    win.remember(d.path); m = win.b_recent.menu(); win._fill_recent(m); assert m.actions()[0].text() == "a.pdf"; win.close_all(); assert win.tabs.count() == 0

def test_more_page_tools(win, tmp_path, monkeypatch):
    d, v = add(win); f = tmp_path / "o.pdf"; f.write_bytes(build(1)); monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(f), ""))
    win.reverse(); win.replace_page(); win.answers = ["Last to first"]; win.interleave(); assert len(d) == 4; win.halve(); assert len(d) == 5
    win.sheets(2); assert win.tabs.count() == 2 and "2 per sheet" in win.tabs.tabText(1); monkeypatch.setattr(QInputDialog, "getText", lambda *a: ("Mark", True)); win.tab.add_bookmark(); assert win.doc.toc()[0][1] == "Mark" and not win.errors

def test_text_and_excel(win, tmp_path, monkeypatch):
    p = tmp_path / "n.txt"; p.write_text("hello text"); win.open(str(p)); assert "hello" in win.doc.page(0).get_text() and win.tabs.tabText(0).endswith("n.pdf")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "x.xlsx"), "")); win.answers = ["Close"]; win.to_excel(); assert (tmp_path / "x.xlsx").exists() and not win.errors
    u = PdfDoc(build(1)); u.protect("", "own", 4); add(win, data=u.output()); win.to_excel(); win.to_word(); win.copy_pages(); assert len(win.errors) == 3

def test_conversion_progress_and_cancel(win):
    from PySide6.QtCore import QTimer; from PySide6.QtWidgets import QProgressDialog
    class J:
        n = 0; cancelled = False
        def poll(self): self.n += 1; return "done" if self.n == 3 else None
        def cancel(self): self.cancelled = True
    j = J(); assert win.run_job(j, "x") == "done" and not j.cancelled
    k = J(); k.n = 10; QTimer.singleShot(250, lambda: win.findChildren(QProgressDialog)[-1].cancel()); assert win.run_job(k, "x") is None and k.cancelled

def test_strip_fits_narrow_window(win):
    add(win)
    for m in win.MODES:
        win.set_mode(m); win.resize(700, 600); QTest.qWait(20); assert win.width() <= 950, m
        page = win.strip.currentWidget(); last = max(b.geometry().right() for b in page.findChildren(W.QToolButton)); assert last <= win.width(), m
        assert all(b.toolTip() for b in page.findChildren(W.QToolButton))
        win.resize(1600, 800); QTest.qWait(20); assert page.findChildren(W.QToolButton)[0].toolButtonStyle() == Qt.ToolButtonTextUnderIcon
