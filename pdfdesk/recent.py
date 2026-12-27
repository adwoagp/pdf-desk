"""Start screen grid of recently opened files, shown as first-page thumbnails."""
import os

import pymupdf as mu
from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QListWidget, QListWidgetItem

from . import theme
from .convert import OFFICE
from .view import to_image

COLUMNS, SHOWN = 5, 10
CELL, THUMB = QSize(156, 196), QSize(120, 150)
LOCK, PAGE, CLOUD = 0xE72E, 0xE7C3, 0xE753
CLOUD_ONLY = 0x1000 | 0x400000  # offline, or OneDrive would have to download it first


def card(img=None, symbol=None):
    """A page with a border: the first page, or a symbol when it cannot be shown."""
    k = 2
    pm = QPixmap(THUMB * k)
    pm.fill(Qt.transparent)
    qp = QPainter(pm)
    qp.setRenderHint(QPainter.SmoothPixmapTransform)
    size = img.size().scaled(THUMB * k - QSize(4, 4), Qt.KeepAspectRatio) if img else QSize(108, 146) * k
    r = QRectF((pm.width() - size.width()) / 2, pm.height() - size.height() - 2, size.width(), size.height())
    qp.fillRect(r, Qt.white)
    if img:
        qp.drawImage(r, img)
    elif symbol:
        ic = theme.icon(symbol, "#7a8391", "#7a8391", 32).pixmap(QSize(64, 64))
        qp.drawPixmap(QRectF(r.center().x() - 32, r.center().y() - 32, 64, 64), ic, QRectF(ic.rect()))
    qp.setPen(QColor("#b9c0ca"))
    qp.drawRect(r)
    qp.end()
    pm.setDevicePixelRatio(k)
    return pm


def preview_doc(doc):
    """(thumbnail, number of pages) of an open document."""
    page = doc[0]
    k = min(2 * THUMB.width() / page.rect.width, 2 * THUMB.height() / page.rect.height)
    return card(to_image(page.get_pixmap(matrix=mu.Matrix(k, k), alpha=False))), doc.page_count


def preview(path):
    """(thumbnail, number of pages or None) of a file. Nothing is written to disk."""
    try:
        if os.stat(path).st_file_attributes & CLOUD_ONLY:
            return card(symbol=CLOUD), None
        if path.lower().endswith(OFFICE):  # only known after converting
            return card(symbol=PAGE), None
        with mu.open(path) as doc:
            return (card(symbol=LOCK), None) if doc.needs_pass else preview_doc(doc)
    except Exception:  # damaged or unreadable: the file name is still useful
        return card(symbol=PAGE), None


def first_page(path):
    return preview(path)[0]


class RecentFiles(QListWidget):
    def __init__(self):
        super().__init__(objectName="recent")
        self.setViewMode(QListWidget.IconMode)
        self.setMovement(QListWidget.Static)
        self.setResizeMode(QListWidget.Adjust)
        self.setIconSize(THUMB)
        self.setGridSize(CELL)
        self.setTextElideMode(Qt.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Recently opened files")
        self.cache = {}
        self.timer = QTimer(self, interval=10, timeout=self._next)

    def show_files(self, paths):
        self.clear()
        for p in paths[:SHOWN]:
            it = QListWidgetItem(QIcon(card()), os.path.basename(p))
            it.setData(Qt.UserRole, p)
            it.setToolTip(p)
            it.setSizeHint(CELL - QSize(8, 8))
            it.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            self.addItem(it)
        self.todo = list(range(self.count()))
        self.updateGeometry()
        self.timer.start()

    def _next(self):
        """One thumbnail at a time, so the window stays responsive."""
        if not self.todo:
            return self.timer.stop()
        it = self.item(self.todo.pop(0))
        path = it.data(Qt.UserRole)
        try:
            key = path, os.path.getmtime(path)
        except OSError:
            return
        if key not in self.cache:
            self.cache[key] = first_page(path)
        ic = QIcon(self.cache[key])
        ic.addPixmap(self.cache[key], QIcon.Selected)
        it.setIcon(ic)

    def sizeHint(self):
        n = max(self.count(), 1)
        return QSize(min(n, COLUMNS) * CELL.width() + 28, -(-n // COLUMNS) * CELL.height() + 6)

    def minimumSizeHint(self):
        return QSize(CELL.width() * 2, CELL.height() + 6)
