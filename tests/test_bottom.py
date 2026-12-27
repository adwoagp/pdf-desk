import pytest
from conftest import build
from test_ui import app, win, add, find, mid, click
from test_dialogs import crashes
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from pdfdesk import window as W

def wheel(v, dy): p = QPointF(300, 300); QApplication.sendEvent(v.viewport(), QWheelEvent(p, QPointF(v.viewport().mapToGlobal(p.toPoint())), QPoint(), QPoint(0, dy), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))

def test_layouts(win, crashes):
    d, v = add(win, 5); one, scroll, pair, pairs = win.b_layouts; assert scroll.isChecked()
    one.click(); QTest.qWait(60); assert v.visible() == [0] and one.isChecked() and not scroll.isChecked()
    pair.click(); QTest.qWait(60); assert v.visible() == [0, 1]; a, b = v.page_rect(0), v.page_rect(1); assert a.top() == b.top() and a.right() < b.left() and a.left() >= 0 and b.right() <= v.viewport().width()
    pairs.click(); win.fit("page"); QTest.qWait(60); assert v.page_rect(2).top() > v.page_rect(0).bottom() and v.page_rect(4).left() == v.page_rect(0).left()
    _, w = add(win, 3); assert (w.continuous, w.columns) == (True, 2)      # remembered

@pytest.mark.parametrize("layout", [0, 1, 2, 3])
def test_editing_works_in_every_layout(win, layout, crashes):
    d, v = add(win, 4); win.b_layouts[layout].click(); v.goto(3); QTest.qWait(60); win.pick_tool("edit_text"); r = find(d, "title", 3).rect; v.goto(3, r); click(v, 3, *mid(r)); assert v.editor
    QTest.keyClicks(v.editor, "Edited"); QTest.keyClick(v.editor, Qt.Key_Return); assert find(d, "Edited", 3) and v.current == 3 and not win.errors

@pytest.mark.parametrize("layout,start", [(0, 1), (1, 1), (2, 2), (3, 2)])
def test_arrows(win, layout, start):
    d, v = add(win, 5); win.b_layouts[layout].click(); assert not win.b_prev.isEnabled() and not win.b_first.isEnabled()
    win.b_next.click(); assert v.current == start and win.page_box.value() == start + 1; win.b_prev.click(); assert v.current == 0
    win.b_last.click(); assert v.current == 4 and not win.b_next.isEnabled() and not win.b_last.isEnabled(); win.b_first.click(); assert v.current == 0
def test_arrows_reach_the_end_when_zoomed_out(win):
    d, v = add(win, 8); v.set_zoom(.15); seen = [v.current]
    while win.b_next.isEnabled() and len(seen) < 20: win.b_next.click(); seen.append(v.current)
    assert seen == list(range(8))

def test_wheel_turns_pages(win):
    d, v = add(win, 3); win.b_layouts[0].click(); win.fit("page"); QTest.qWait(30); wheel(v, -120); assert v.current == 1; wheel(v, 120); assert v.current == 0; wheel(v, 120); assert v.current == 0
    v.set_zoom(2); wheel(v, -120); assert v.current == 0 and v.verticalScrollBar().value() > 0; v.verticalScrollBar().setValue(10**6); wheel(v, -120); assert v.current == 1 and v.verticalScrollBar().value() < 20
    wheel(v, 120); assert v.current == 0 and v.verticalScrollBar().value() == v.verticalScrollBar().maximum(); QTest.keyClick(v, Qt.Key_End); assert v.current == 2; QTest.keyClick(v, Qt.Key_Home); assert v.current == 0

def test_back_and_forward(win):
    d, v = add(win, 6); assert not win.b_back.isEnabled(); v.set_zoom(1.5); v.verticalScrollBar().setValue(300); v.goto(4); assert win.b_back.isEnabled(); v.set_zoom(.7)
    win.b_back.click(); assert v.current == 0 and abs(v.verticalScrollBar().value() - 300) <= 2 and v.zoom == 1.5 and win.b_forward.isEnabled() and not win.b_back.isEnabled()
    win.b_forward.click(); assert v.current == 4 and v.zoom == .7; v.goto(1); d.delete_pages([4, 5]); win.b_back.click(); assert v.current == 3

def test_zoom_controls(win):
    d, v = add(win, 2); win.zoom_slider.setValue(0); assert v.zoom == pytest.approx(.1); win.zoom_slider.setValue(1000); assert v.zoom == pytest.approx(16)
    v.set_zoom(1.25); assert win.zoom_box.currentText() == "125%"; e = win.zoom_box.lineEdit()
    for t, z in (("80", .8), ("66,5 %", .665), ("abc", .665), ("5", .1)): e.setText(t); QTest.keyClick(e, Qt.Key_Return); assert v.zoom == pytest.approx(z), t
    assert win.zoom_box.currentText() == "10%"; win.zoom_box.setCurrentText("Fit page"); win._zoom_typed(); assert v.fit == "page"

def test_full_screen(win, crashes):
    d, v = add(win, 2); win.set_mode("Edit"); QTest.keyClick(win, Qt.Key_F11); QTest.qWait(150); assert win.isFullScreen() and not win.strip.isVisible() and not win.header.isVisible() and not win.tab.side.isVisible() and win.bottom.isVisible() and not win.props.isVisible()
    QTest.keyClick(v, Qt.Key_Escape); QTest.qWait(150); assert not win.isFullScreen() and win.strip.isVisible() and win.tab.side.isVisible() and win.props.isVisible()
    win.b_full.click(); QTest.qWait(100); win.close_tab(0); QTest.qWait(100); assert not win.isFullScreen() and win.header.isVisible()

def test_clear_all(win, tmp_path):
    p = tmp_path / "a.pdf"; p.write_bytes(build(1)); win.open(str(p)); win.close_tab(0); assert win.b_clear.isVisible(); win.b_clear.click(); assert not win.recent.isVisible() and not win.b_clear.isVisible() and p.exists()

def test_tab_closed_right_after_opening(win, crashes):
    """The delayed fit must not run on a view that is already gone: that corrupted memory."""
    from PySide6.QtCore import QEvent
    from pdfdesk.engine import PdfDoc
    for _ in range(5):
        win.add_doc(PdfDoc(build(1))); win.close_tab(0); QApplication.sendPostedEvents(None, QEvent.DeferredDelete); QTest.qWait(5)
