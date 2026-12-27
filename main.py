import os
import sys
import traceback

from pdfdesk import single


def selftest(out):
    """Exercise the bundled libraries; used to check a packaged build."""
    from pdfdesk.engine import PdfDoc, Style
    d = PdfDoc()
    d.add_text(0, (72, 72), "Self test", Style("Times New Roman", 20))
    d.edit_text(d.text_items(0)[0], "Edited \u00e4\u00f6\u20ac")
    d.add_stamp(0, (72, 200, 220, 250), "Approved")
    d.watermark("DRAFT")
    d.mark_redactions({0: d.search(0, "Edited")})
    d.apply_redactions()
    d.protect("a", "b", 4)
    e = PdfDoc(d.output(), password="b")
    text = e.page(0).get_text()
    ok = "Edited" not in text and "DRAFT" in text and "\u20ac" in text and e.encrypted
    with open(out, "w") as f:
        f.write("ok" if ok else "failed: " + ascii(text))


def main():
    if sys.argv[1:2] == ["--selftest"]:
        return selftest(sys.argv[2])
    paths = [p for p in sys.argv[1:] if os.path.exists(p)]
    if not single.claim(paths):
        return 0  # opened as tabs in the window that is already there
    from PySide6.QtCore import QSettings
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from pdfdesk.window import APP, MainWindow
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setOrganizationName(APP)
    app.setStyle("Fusion")
    app.setWindowIcon(QIcon(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.ico")))

    def crash(kind, value, tb):
        QMessageBox.critical(None, APP, "Something went wrong. Your document is still open.\n\n"
                             + "".join(traceback.format_exception(kind, value, tb))[-1500:])
    sys.excepthook = crash
    win = MainWindow(QSettings(APP, APP + single.PROFILE))
    win.show()
    win.receive(paths)
    single.listen(win, win.receive)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
