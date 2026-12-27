"""Small dialogs used by the main window."""
import os

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton, QSpinBox,
                               QVBoxLayout, QWidget)


def _buttons(dlg, ok_text):
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText(ok_text)
    box.accepted.connect(dlg.accept)
    box.rejected.connect(dlg.reject)
    return box


class FormDialog(QDialog):
    """fields: (key, label, default[, options]) with the widget chosen by the default's type."""

    def __init__(self, parent, title, fields, ok_text="OK", note="", check=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(380)
        self.widgets, self.check = {}, check
        form = QFormLayout()
        for key, label, default, *opt in fields:
            if opt and isinstance(opt[0], (list, tuple)):
                w = QComboBox()
                w.addItems([str(o) for o in opt[0]])
                w.setCurrentText(str(default))
            elif isinstance(default, bool):
                w = QCheckBox(label)
                w.setChecked(default)
                label = ""
            elif isinstance(default, int):
                w = QSpinBox()
                w.setRange(*(opt or (1, 9999)))
                w.setValue(default)
            elif isinstance(default, float):
                w = QDoubleSpinBox()
                w.setRange(*(opt or (0, 9999)))
                w.setValue(default)
            else:
                w = QLineEdit(default)
                if opt and opt[0] == "password":
                    w.setEchoMode(QLineEdit.Password)
            self.widgets[key] = w
            form.addRow(label, w)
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


class MergeDialog(QDialog):
    def __init__(self, parent, pattern):
        super().__init__(parent)
        self.setWindowTitle("Merge files")
        self.resize(520, 360)
        self.pattern = pattern
        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setDragDropMode(QListWidget.InternalMove)
        add, remove = QPushButton("Add files…"), QPushButton("Remove")
        add.clicked.connect(self.add)
        remove.clicked.connect(lambda: [self.list.takeItem(self.list.row(i)) for i in self.list.selectedItems()])
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch()
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("PDFs, Office files, images and text are joined from top to bottom. Drag to change the order."))
        lay.addWidget(self.list)
        lay.addLayout(row)
        lay.addWidget(_buttons(self, "Merge"))

    def add(self):
        for p in QFileDialog.getOpenFileNames(self, "Add files", "", self.pattern)[0]:
            self.list.addItem(p)

    def paths(self):
        return [self.list.item(i).text() for i in range(self.list.count())]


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
