import os, subprocess, sys, uuid
import pytest
from conftest import build
from test_ui import app, win, add
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog
from pdfdesk import single
ROOT = os.path.dirname(os.path.dirname(__file__))
CLIENT = "import sys; sys.path.insert(0, sys.argv[1]); from pdfdesk import single; print(single.claim(sys.argv[2:], wait=8))"

@pytest.fixture
def first(win, monkeypatch):
    prof = uuid.uuid4().hex; monkeypatch.setattr(single, "PROFILE", prof); monkeypatch.setenv("PDFDESK_PROFILE", prof)
    assert single.claim([]) is True
    s = single.listen(win, win.receive); assert s.isListening(); yield win; s.close(); single._k32.CloseHandle(single._mutex)

def files(tmp_path, n):
    out = []
    for i in range(n): p = tmp_path / f"döc {i} & x.pdf"; p.write_bytes(build(1)); out.append(str(p))
    return out
def launch(*paths, cwd=None): return subprocess.Popen([sys.executable, "-c", CLIENT, ROOT, *paths], stdout=subprocess.PIPE, text=True, cwd=cwd)
def finish(procs):
    for _ in range(200):
        if all(p.poll() is not None for p in procs): break
        QTest.qWait(50)
    return [p.communicate()[0].strip() for p in procs]

def test_simultaneous_launches_become_tabs(first, tmp_path):
    f = files(tmp_path, 6); assert finish([launch(p) for p in f]) == ["False"] * 6
    QTest.qWait(500); assert sorted(first.tabs.widget(i).doc.path for i in range(first.tabs.count())) == sorted(f)
def test_same_file_relative_path_and_plain_launch(first, tmp_path):
    f = files(tmp_path, 1); assert finish([launch(os.path.basename(f[0]), cwd=str(tmp_path)), launch(f[0]), launch()]) == ["False"] * 3
    QTest.qWait(300); assert first.tabs.count() == 1
def test_waits_for_open_dialog(first, tmp_path):
    d = QDialog(first); d.setModal(True); d.show(); assert finish([launch(files(tmp_path, 1)[0])]) == ["False"]
    QTest.qWait(300); assert first.tabs.count() == 0; d.close(); QTest.qWait(400); assert first.tabs.count() == 1
def test_minimised_window_returns(first, tmp_path):
    first.showMinimized(); QTest.qWait(100); finish([launch(files(tmp_path, 1)[0])]); QTest.qWait(300); assert not first.isMinimized() and first.tabs.count() == 1
def test_bad_file_does_not_stop_the_next(first, tmp_path):
    (tmp_path / "bad.pdf").write_bytes(b"x"); first.receive([str(tmp_path / "bad.pdf"), files(tmp_path, 1)[0]]); QTest.qWait(400)
    assert len(first.errors) == 1 and first.tabs.count() == 1
def test_garbage_message_is_ignored(first, tmp_path):
    r = subprocess.Popen([sys.executable, "-c", f"open(r'\\\\.\\pipe\\{single.name()}','r+b',buffering=0).write(b'nonsense\\n')"]); 
    while r.poll() is None: QTest.qWait(30)
    assert finish([launch(files(tmp_path, 1)[0])]) == ["False"]; QTest.qWait(300); assert first.tabs.count() == 1
