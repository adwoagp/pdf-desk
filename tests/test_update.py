import hashlib, http.server, json, os, threading, time
import pytest
from conftest import build
from test_ui import app, win, add
from PySide6.QtTest import QTest
from pdfdesk import update, __version__
from pdfdesk.engine import PdfDoc, PdfError
from pdfdesk.dialogs import AboutDialog
EXE = b"MZ" + os.urandom(700_000)

@pytest.fixture
def server(monkeypatch):
    class S: body = EXE; answer = None; status = 200; hits = []
    S.hits = []
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            S.hits.append((self.path, dict(self.headers))); b = json.dumps(S.answer).encode() if self.path == "/latest" else S.body
            self.send_response(S.status); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        def log_message(self, *a): pass
    h = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=h.serve_forever, daemon=True).start(); base = f"http://127.0.0.1:{h.server_port}"
    monkeypatch.setattr(update, "LATEST", base + "/latest"); monkeypatch.setattr(update, "FILES", base + "/dl/")
    def release(version="9.0.0", **asset):
        a = {"name": f"PDF-Desk-Setup-{version}.exe", "state": "uploaded", "size": len(EXE), "digest": "sha256:" + hashlib.sha256(EXE).hexdigest(), "browser_download_url": base + "/dl/x.exe", **asset}
        S.answer = {"tag_name": "v" + version, "draft": False, "prerelease": False, "assets": [a]}; return S.answer
    S.release = release; release(); yield S; h.shutdown()

def run(t):
    while (r := t.poll()) is None: time.sleep(.01)
    return r[0]
def settle(f):
    for _ in range(150):
        if f(): return True
        QTest.qWait(20)
    return False

def test_only_newer_and_trustworthy_releases(server):
    assert update.parse(server.release()).version == "9.0.0" and update.parse(server.release(__version__)) is None and update.parse(server.release("1.3.0")) is None
    assert update.number("v1.10.0") > update.number("1.9.9") and update.number("1.4.0-beta") is None
    for bad in ({"digest": None}, {"digest": "md5:1"}, {"browser_download_url": "https://evil.example/x.exe"}, {"name": "other.exe"}, {"size": 10**10}, {"state": "new"}): assert update.parse(server.release(**bad)) is None, bad
    assert update.parse({**server.release(), "prerelease": True}) is None and update.parse({}) is None
def test_download_is_verified(server, monkeypatch, tmp_path):
    monkeypatch.setattr(update.tempfile, "tempdir", str(tmp_path)); r = run(update.Check()); p = run(update.Download(r)); assert open(p, "rb").read() == EXE and p.endswith("PDF-Desk-Setup-9.0.0.exe")
    n = len(os.listdir(tmp_path / "pdfdesk-update"))
    for body in (EXE[:-1] + b"?", EXE[:1000], EXE + b"more"):
        server.body = body
        with pytest.raises(PdfError, match="not installed"): run(update.Download(r))
    assert len(os.listdir(tmp_path / "pdfdesk-update")) == n    # rejected files are gone
    assert all("PDF-Desk" == h["User-Agent"] for _, h in server.hits)
def test_offline_and_errors(server, monkeypatch):
    server.status = 404
    with pytest.raises(PdfError, match="Could not check"): run(update.Check())
    monkeypatch.setattr(update, "LATEST", "http://127.0.0.1:9/x")
    with pytest.raises(PdfError): run(update.Check())

def test_bar_later_and_daily(win, server):
    win.auto_check(); assert settle(lambda: win.update_bar.isVisible()) and "9.0.0" in win.update_text.text()
    win.later(); assert not win.update_bar.isVisible(); n = len(server.hits); win.auto_check(); QTest.qWait(300); assert len(server.hits) == n
    win.settings.setValue("update_last", str(time.time() - 90000)); win.auto_check(); assert settle(lambda: win.update_bar.isVisible())
    win.later(); win.settings.remove("update_last"); win.settings.setValue("update_check", "false"); n = len(server.hits); win.auto_check(); QTest.qWait(300); assert len(server.hits) == n
def test_background_failure_is_silent(win, server):
    server.status = 500; win.auto_check(); assert settle(lambda: win.checking is None) and not win.errors and not win.update_bar.isVisible()
def test_about_check(win, server):
    a = AboutDialog(win); a.show(); a.check.click(); assert settle(lambda: "9.0.0 is available" in a.status.text()); server.release(__version__); a.check.click(); assert settle(lambda: "latest version" in a.status.text())
    server.status = 500; a.check.click(); assert settle(lambda: "Could not check" in a.status.text()) and a.check.isEnabled(); a.auto.click(); assert win.settings.value("update_check") == "false"; a.check.click(); a.close(); QTest.qWait(400)
def test_install_flow_and_reopen(win, server, monkeypatch, tmp_path):
    started = []; monkeypatch.setattr(update, "installed", lambda: True); monkeypatch.setattr(update, "start_installer", started.append); monkeypatch.setattr(update.tempfile, "tempdir", str(tmp_path))
    p = str(tmp_path / "a.pdf"); open(p, "wb").write(build(1)); win.open(p); win.doc.rotate([0], 90); win.auto_check(); assert settle(lambda: win.release)
    win.answers = ["Cancel"]; win.install_update(); assert not started and win.tabs.count() == 1 and win.isVisible()
    win.answers = ["Don't save"]; win.install_update(); assert len(started) == 1 and os.path.exists(started[0]) and win.tabs.count() == 0
    win.show(); win.reopen_files(); QTest.qWait(200); assert win.doc.path == p; win.reopen_files(); assert not win.settings.value("reopen") and not win.errors
