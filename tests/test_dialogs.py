"""These open the real dialogs. Only Windows' own file and print windows are replaced."""
import os, sys
import pytest
from conftest import build
from test_ui import app, win, add
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QFileDialog, QLineEdit, QMessageBox, QSpinBox, QToolButton
from pdfdesk import window as W
from pdfdesk.dialogs import FormDialog, MergeDialog
from pdfdesk.engine import PdfDoc

@pytest.fixture
def crashes(monkeypatch):
    seen = []; monkeypatch.setattr(sys, "excepthook", lambda k, v, t: seen.append(repr(v))); yield seen; assert not seen

@pytest.fixture
def dialogs(app):
    """Answers every dialog that opens: respond(dialog) -> None. Records the titles."""
    class D: respond = staticmethod(lambda d: d.reject()); seen = []; tries = 0; last = None
    D.seen = []
    def tick():
        d = QApplication.activeModalWidget()
        if isinstance(d, QDialog) and type(d).__name__ != "QProgressDialog": 
            D.seen.append(d.windowTitle()); D.tries = D.tries + 1 if D.last is d else 0; D.last = d
            d.done(0) if D.tries > 5 else D.respond(d)  # never hang on a dialog that will not close
    t = QTimer(interval=30, timeout=tick); t.start(); yield D; t.stop()

@pytest.fixture
def files(monkeypatch, tmp_path):
    out = tmp_path / "out"; out.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(out)); monkeypatch.setattr(W.QPrintDialog, "exec", lambda s: 0)
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a: ([], "")); monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: ("", "")); monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: ("", ""))
    return out

def test_every_dialog_accepted_with_its_defaults(win, dialogs, files, crashes):
    d, v = add(win, 4); dialogs.respond = lambda x: x.accept()
    for f, name in ((win.split, "Split"), (win.watermark, "Watermark"), (win.number_pages, "Page numbers"), (win.export_images, "Export images"), (win.compress, "Reduce size")):
        f(); assert dialogs.seen[-1] == name and not win.errors, name
    names = sorted(os.listdir(files)); assert len(names) == 8 and "Untitled - 004.pdf" in names and "Untitled - 004.png" in names
    assert "DRAFT" in d.page(0).get_text() and "2 / 4" in d.text()

def test_split_dialog_values(win, dialogs, files, crashes):
    d, v = add(win, 5)
    def two(x): assert isinstance(x.widgets["every"], QSpinBox) and x.widgets["every"].maximum() == 4; x.widgets["every"].setValue(2); x.accept()
    dialogs.respond = two; win.split(); assert len(os.listdir(files)) == 3
    def bad(x):
        x.widgets["mode"].setCurrentIndex(1); assert x.widgets["ranges"].isEnabled() and not x.widgets["every"].isEnabled()
        x.widgets["ranges"].setText("9"); x.accept(); assert x.isVisible() and "not a page range" in x.problem.text(); x.widgets["ranges"].setText("2-3"); x.accept()
    dialogs.respond = bad; win.split(); assert "Untitled - pages 2-3.pdf" in os.listdir(files)

def test_password_dialog(win, dialogs, files, crashes, monkeypatch):
    d, v = add(win, 1)
    def fill(x):
        x.widgets["user"].setText("a"); x.accept(); assert "does not match" in x.problem.text(); x.widgets["user2"].setText("a"); x.accept()
    dialogs.respond = fill; win.protect(); assert d.encrypted

def test_real_question_box(win, dialogs, crashes):
    d, v = add(win, 1); real = W.MainWindow.ask
    dialogs.respond = lambda b: next(x for x in b.buttons() if x.text() == "Two").click(); assert real(win, "Q?", "One", "Two", "Cancel") == "Two"
    dialogs.respond = lambda b: QTest.keyClick(b, Qt.Key_Escape); assert real(win, "Q?", "One", "Two", "Cancel") == "Cancel"

def test_every_button_and_menu_entry(win, dialogs, files, crashes, monkeypatch):
    """Press everything with a document open, cancelling each dialog."""
    monkeypatch.setattr(win, "ask", lambda t, *b: b[-1])
    for m in win.MODES:
        page = win.strip.widget(win.MODES.index(m)); buttons = page.findChildren(QToolButton); assert buttons
        for b in buttons:
            if not win.view or len(win.doc) != 4: add(win, 4)
            win.set_mode(m); b.click(); QTest.qWait(1); assert not crashes, (m, b.text(), crashes)
            for a in (b.menu().actions() if b.menu() else ()):
                if a.isSeparator(): continue
                if not win.view or len(win.doc) != 4: add(win, 4)
                a.trigger(); QTest.qWait(1); assert not crashes, (m, a.text(), crashes)
    for a in win.b_menu.menu().actions(): a.trigger(); assert not crashes, a.text()

def test_merge_dialog_thumbnails(win, dialogs, files, crashes, tmp_path, monkeypatch):
    a, b, c = (str(tmp_path / n) for n in ("a.pdf", "b.pdf", "c.docx")); open(a, "wb").write(build(2)); open(b, "wb").write(build(3)); open(c, "wb").write(b"x")
    m = MergeDialog(win, "x"); m.add_paths([a, b, c]); QTest.qWait(200); t = [m.list.item(i).text() for i in range(3)]
    assert t[0] == "a.pdf\n2 pages" and t[1] == "b.pdf\n3 pages" and t[2] == "c.docx" and m.list.item(0).toolTip() == a and not m.list.item(0).icon().isNull()
    m.list.setCurrentRow(0); m.move(1); assert m.entries()[:2] == [b, a]; m.list.setCurrentRow(2); m.remove(); assert m.entries() == [b, a]
    m.list.setCurrentRow(0); m.remove(); m.accept(); assert m.result() == 0 and "two files" in m.problem.text()
    # the open document joins with its unsaved changes
    d, v = add(win, 1); d.watermark("UNSAVED"); monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *k: ([a], ""))
    def ok(x): x.add(); x.accept()
    dialogs.respond = ok; win.merge(); assert win.tabs.count() == 2 and len(win.doc) == 3 and "UNSAVED" in win.doc.page(0).get_text() and not win.errors

def test_about(win, crashes):
    from pdfdesk import __version__; from pdfdesk.dialogs import AboutDialog; from PySide6.QtWidgets import QLabel
    a = AboutDialog(win); labels = a.findChildren(QLabel); text = " ".join(x.text() for x in labels); assert "Made by Genta Prekazi" in text and __version__ in text
    assert sum(not x.pixmap().isNull() for x in labels) == 2 and win.b_menu.menu().actions()[-1].text() == "About PDF Desk"
