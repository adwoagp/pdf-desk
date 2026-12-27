"""Small dialogs used by the main window."""
import os

from PySide6.QtCore import QBuffer, QIODevice, QItemSelectionModel, QPointF, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QSpinBox,
                               QVBoxLayout, QWidget)

from . import recent

from . import AUTHOR, COPYRIGHT, __version__, update

RESOURCES = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _buttons(dlg, ok_text):
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText(ok_text)
    box.accepted.connect(dlg.accept)
    box.rejected.connect(dlg.reject)
    return box


class FormDialog(QDialog):
    """fields: (key, label, default[, extra]) with the widget chosen by the default's type.

    extra is a list of choices, a (lowest, highest) tuple for numbers, or "password".
    only: {key: (other key, value)} enables a field only while the other one has that value.
    """

    def __init__(self, parent, title, fields, ok_text="OK", note="", check=None, only=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(380)
        self.widgets, self.check = {}, check
        form = QFormLayout()
        for key, label, default, *opt in fields:
            if opt and isinstance(opt[0], list):
                w = QComboBox()
                w.addItems([str(o) for o in opt[0]])
                w.setCurrentText(str(default))
            elif isinstance(default, bool):
                w = QCheckBox(label)
                w.setChecked(default)
                label = ""
            elif isinstance(default, int):
                w = QSpinBox()
                w.setRange(*(opt[0] if opt else (1, 9999)))
                w.setValue(default)
            elif isinstance(default, float):
                w = QDoubleSpinBox()
                w.setRange(*(opt[0] if opt else (0, 9999)))
                w.setValue(default)
            else:
                w = QLineEdit(default)
                if opt and opt[0] == "password":
                    w.setEchoMode(QLineEdit.Password)
            self.widgets[key] = w
            form.addRow(label, w)
        for key, (other, value) in (only or {}).items():
            box, w = self.widgets[other], self.widgets[key]
            box.currentTextChanged.connect(lambda t, w=w, value=value: w.setEnabled(t == value))
            w.setEnabled(box.currentText() == value)
        lay = QVBoxLayout(self)
        if note:
            n = QLabel(note)
            n.setWordWrap(True)
            lay.addWidget(n)
        lay.addLayout(form)
        self.problem = QLabel()
        self.problem.setObjectName("problem")
        self.problem.setWordWrap(True)
        self.problem.hide()
        lay.addWidget(self.problem)
        lay.addWidget(_buttons(self, ok_text))

    def values(self):
        out = {}
        for k, w in self.widgets.items():
            out[k] = (w.currentText() if isinstance(w, QComboBox) else w.isChecked() if isinstance(w, QCheckBox)
                      else w.text() if isinstance(w, QLineEdit) else w.value())
        return out

    def accept(self):
        msg = self.check(self.values()) if self.check else None
        if msg:
            self.problem.setText(msg)
            self.problem.show()
        else:
            super().accept()

    @classmethod
    def ask(cls, *args, **kw):
        d = cls(*args, **kw)
        return d.values() if d.exec() else None


class AboutDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("About PDF Desk")

        def picture(name, size, about):
            w = QLabel()
            w.setPixmap(QIcon(os.path.join(RESOURCES, name)).pixmap(QSize(size, size)))
            w.setAccessibleName(about)
            return w

        def row(image, *labels):
            r, col = QHBoxLayout(), QVBoxLayout()
            col.addStretch()
            for x in labels:
                col.addWidget(x)
            col.addStretch()
            r.addWidget(image)
            r.addSpacing(8)
            r.addLayout(col, 1)
            return r
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(16)
        lay.addLayout(row(picture("app.png", 64, "PDF Desk"), QLabel("PDF Desk", objectName="welcome"),
                          QLabel(f"Version {__version__}", objectName="dim")))
        info = QLabel("A light PDF viewer and editor for Windows. View, edit, comment, sign, merge, split, protect and convert "
                      "PDFs. Your files stay on this PC.")
        info.setWordWrap(True)
        info.setMinimumWidth(400)
        lay.addWidget(info)
        lay.addLayout(row(picture("logo.png", 56, f"Logo of {AUTHOR}"), QLabel(f"Made by {AUTHOR}", objectName="heading"),
                          QLabel(COPYRIGHT, objectName="dim")))
        link = QLabel(f'Free software under the AGPL. <a href="{update.PROJECT}">Source code and licence</a><br>Built with MuPDF and Qt.')
        link.setOpenExternalLinks(True)
        lay.addWidget(link)
        self.auto = QCheckBox("Check for updates automatically")
        self.auto.setChecked(parent.settings.value("update_check", "true") == "true")
        self.auto.toggled.connect(lambda on: parent.settings.setValue("update_check", "true" if on else "false"))
        self.auto.setToolTip("Once a day, PDF Desk asks GitHub for the latest version number. Nothing about you or your files is sent.")
        self.check, self.status = QPushButton("Check for updates"), QLabel("", objectName="dim")
        self.status.setWordWrap(True)
        self.check.setAutoDefault(False)

        def report(text):
            self.status.setText(text)
            self.check.setEnabled(True)

        def ask():
            self.check.setEnabled(False)
            self.status.setText("Checking…")
            parent.check_updates(report)
        self.check.clicked.connect(ask)
        self.finished.connect(lambda _: setattr(parent, "report", None))
        lay.addWidget(self.auto)
        checks = QHBoxLayout()
        checks.addWidget(self.check)
        checks.addWidget(self.status, 1)
        lay.addLayout(checks)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        lay.addWidget(close)


class MergeDialog(QDialog):
    """Files to join, with first-page thumbnails. Entries are paths, or an already open PdfDoc."""

    def __init__(self, parent, pattern):
        super().__init__(parent)
        self.setWindowTitle("Merge files")
        self.resize(560, 620)
        self.pattern = pattern
        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setDragDropMode(QListWidget.InternalMove)
        self.list.setIconSize(QSize(84, 105))
        self.list.setSpacing(3)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setAccessibleName("Files to merge")
        row = QHBoxLayout()
        for text, slot in (("Add files…", self.add), ("Remove", self.remove), ("Move up", lambda: self.move(-1)),
                           ("Move down", lambda: self.move(1))):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, slot=slot: slot())
            row.addWidget(b)
        row.addStretch()
        self.problem = QLabel(objectName="problem")
        self.problem.hide()
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Files are joined from top to bottom. Drag to change the order."))
        lay.addWidget(self.list)
        lay.addLayout(row)
        lay.addWidget(self.problem)
        lay.addWidget(_buttons(self, "Merge"))
        self.docs, self.todo = {}, []
        self.timer = QTimer(self, interval=5, timeout=self._next)

    def add(self):
        self.add_paths(QFileDialog.getOpenFileNames(self, "Add files", "", self.pattern)[0])

    def add_paths(self, paths):
        for p in paths:
            self._row(os.path.basename(p), p, p)

    def add_doc(self, doc, name):
        key = f"open:{len(self.docs)}"
        self.docs[key] = doc
        self._row(name, key, doc.path or name)

    def _row(self, name, key, tip):
        it = QListWidgetItem(QIcon(recent.card()), name)
        it.setData(Qt.UserRole, key)
        it.setToolTip(tip)
        self.list.addItem(it)
        self.todo.append(it)
        self.problem.hide()
        self.timer.start()

    def _next(self):
        """One thumbnail at a time, so the dialog stays responsive."""
        if not self.todo:
            return self.timer.stop()
        it = self.todo.pop(0)
        if self.list.row(it) < 0:  # removed meanwhile
            return
        key = it.data(Qt.UserRole)
        pm, pages = recent.preview_doc(self.docs[key].doc) if key in self.docs else recent.preview(key)
        ic = QIcon(pm)
        ic.addPixmap(pm, QIcon.Selected)
        it.setIcon(ic)
        if pages:
            it.setText(f"{it.text()}\n{pages} page{'s' * (pages != 1)}")

    def remove(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))

    def move(self, step):
        rows = sorted((self.list.row(i) for i in self.list.selectedItems()), reverse=step > 0)
        if rows and 0 <= rows[0] + step < self.list.count():
            for r in rows:
                it = self.list.takeItem(r)
                self.list.insertItem(r + step, it)
                it.setSelected(True)
                self.list.setCurrentItem(it, QItemSelectionModel.NoUpdate)

    def entries(self):
        keys = [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]
        return [self.docs.get(k, k) for k in keys]

    def accept(self):
        if self.list.count() < 2:
            self.problem.setText("Add at least two files.")
            self.problem.show()
        else:
            super().accept()


class _Pad(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(480, 170)
        self.strokes = []
        self.setCursor(Qt.CrossCursor)

    def mousePressEvent(self, e):
        self.strokes.append([e.position()])

    def mouseMoveEvent(self, e):
        if self.strokes:
            self.strokes[-1].append(e.position())
            self.update()

    def draw(self, qp, k=1.0):
        qp.setRenderHint(QPainter.Antialiasing)
        qp.setPen(QPen(QColor("#10204a"), 2.6 * k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for s in self.strokes:
            qp.drawPolyline([QPointF(p.x() * k, p.y() * k) for p in s])

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.fillRect(self.rect(), Qt.white)
        qp.setPen(QColor("#c5cad3"))
        qp.drawRect(self.rect().adjusted(0, 0, -1, -1))
        qp.drawLine(24, 130, self.width() - 24, 130)
        self.draw(qp)


def png_bytes(img):
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


class SignatureDialog(QDialog):
    """Draw a signature, or pick an image of one. Result in .png"""

    def __init__(self, parent, store):
        super().__init__(parent)
        self.setWindowTitle("Signature")
        self.png, self.store = None, store
        self.pad = _Pad()
        clear, image = QPushButton("Clear"), QPushButton("Use an image…")
        clear.clicked.connect(lambda: (self.pad.strokes.clear(), self.pad.update()))
        image.clicked.connect(self.pick)
        row = QHBoxLayout()
        row.addWidget(clear)
        row.addWidget(image)
        if os.path.exists(store):
            saved = QPushButton("Use saved signature")
            saved.clicked.connect(self.use_saved)
            forget = QPushButton("Forget it")
            forget.clicked.connect(lambda: (os.remove(store), saved.hide(), forget.hide()))
            row.addWidget(saved)
            row.addWidget(forget)
        row.addStretch()
        self.keep = QCheckBox("Remember this signature on this PC")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Sign with the mouse or a pen. Then click the page to place it."))
        lay.addWidget(self.pad)
        lay.addLayout(row)
        lay.addWidget(self.keep)
        lay.addWidget(_buttons(self, "Place on page"))

    def pick(self):
        path = QFileDialog.getOpenFileName(self, "Signature image", "", "Images (*.png *.jpg *.jpeg *.bmp)")[0]
        img = QImage(path) if path else QImage()
        if not img.isNull():
            self.finish(img)

    def use_saved(self):
        with open(self.store, "rb") as f:
            self.png = f.read()
        super().accept()

    def accept(self):
        if any(len(s) > 1 for s in self.pad.strokes):
            k = 3
            img = QImage(self.pad.size() * k, QImage.Format_ARGB32)
            img.fill(Qt.transparent)
            qp = QPainter(img)
            self.pad.draw(qp, k)
            qp.end()
            xs = [p.x() * k for s in self.pad.strokes for p in s]
            ys = [p.y() * k for s in self.pad.strokes for p in s]
            box = QRect(int(min(xs)) - 8, int(min(ys)) - 8, int(max(xs) - min(xs)) + 16, int(max(ys) - min(ys)) + 16)
            self.finish(img.copy(box.intersected(img.rect())))

    def finish(self, img):
        self.png = png_bytes(img)
        if self.keep.isChecked():
            os.makedirs(os.path.dirname(self.store), exist_ok=True)
            with open(self.store, "wb") as f:
                f.write(self.png)
        super().accept()
