"""Main window: tabs, tool strips, side panels and file handling."""
import functools
import os

import pymupdf as mu
from PySide6.QtCore import QRectF, QSettings, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QKeySequence, QPageLayout, QPainter, QPixmap
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox, QProgressDialog, QPushButton,
                               QSpinBox, QSplitter, QStackedWidget, QStatusBar, QTabWidget, QToolButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from . import engine, fonts, theme
from .dialogs import FormDialog, MergeDialog, SignatureDialog
from .engine import NeedPassword, PdfDoc, PdfError, Style
from .recent import RecentFiles
from .view import MARKUPS, SHAPES, PageView, to_image

APP = "PDF Desk"
PDF = "PDF files (*.pdf)"
IMAGES = "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp)"
OPENABLE = f"PDFs and images (*.pdf {IMAGES[8:-1]});;{PDF};;{IMAGES}"


def guard(f):
    """Show PdfError as a message and use a wait cursor for slow work."""
    @functools.wraps(f)
    def run(self, *args):
        try:
            return f(self, *args)
        except PdfError as e:
            self.error(str(e))
    return run


class busy:
    def __enter__(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)

    def __exit__(self, *_):
        QApplication.restoreOverrideCursor()


class Thumbs(QListWidget):
    moved = Signal(list, int)

    def __init__(self, doc):
        super().__init__()
        self.doc = doc
        self.setIconSize(QSize(130, 170))
        self.setSpacing(4)
        self.setSelectionMode(QListWidget.ExtendedSelection)
        self.setDragDropMode(QListWidget.InternalMove)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setAccessibleName("Page thumbnails")
        self.timer = QTimer(self, interval=15, singleShot=True, timeout=self._render)
        self.verticalScrollBar().valueChanged.connect(lambda _: self.timer.start())
        self.refresh(None)

    def refresh(self, pages):
        if pages is None and self.count() != len(self.doc):
            row = self.currentRow()
            self.blockSignals(True)
            self.clear()
            blank = QPixmap(130, 170)
            blank.fill(Qt.transparent)
            for i in range(len(self.doc)):
                it = QListWidgetItem(QIcon(blank), str(i + 1))
                it.setSizeHint(QSize(160, 182))
                self.addItem(it)
            self.setCurrentRow(min(max(row, 0), self.count() - 1))
            self.blockSignals(False)
        for i in (range(self.count()) if pages is None else pages):
            if self.item(i):
                self.item(i).setData(Qt.UserRole, False)
        self.timer.start()

    def _render(self):
        area = self.viewport().rect()
        for i in range(self.count()):
            it = self.item(i)
            if not it.data(Qt.UserRole) and self.visualItemRect(it).intersects(area):
                try:
                    page = self.doc.page(i)
                    k = min(260 / page.rect.width, 340 / page.rect.height)
                    pm = QPixmap.fromImage(to_image(page.get_pixmap(matrix=mu.Matrix(k, k), alpha=False)))
                    qp = QPainter(pm)
                    qp.setPen(QColor("#b9c0ca"))
                    qp.drawRect(pm.rect().adjusted(0, 0, -1, -1))
                    qp.end()
                    ic = QIcon(pm)
                    ic.addPixmap(pm, QIcon.Selected)  # no colour tint on selected pages
                    it.setIcon(ic)
                except Exception:  # a broken page keeps its blank thumbnail
                    pass
                it.setData(Qt.UserRole, True)
                self.timer.start()
                return

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.timer.start()

    def selected(self):
        return sorted(self.row(i) for i in self.selectedItems())

    def dropEvent(self, e):
        if e.source() is not self:
            return e.ignore()
        pos = e.position().toPoint()
        it = self.itemAt(pos)
        before = self.count()
        if it:
            before = self.row(it) + (pos.y() > self.visualItemRect(it).center().y())
        e.setDropAction(Qt.IgnoreAction)
        e.accept()
        pages = self.selected()
        QTimer.singleShot(0, lambda: self.moved.emit(pages, before))


class DocTab(QSplitter):
    """One open document: side panel plus page view."""

    def __init__(self, doc, window):
        super().__init__(Qt.Horizontal)
        self.doc, self.window_, self.asked_signed = doc, window, False
        self.view = PageView(doc)
        self.thumbs = Thumbs(doc)
        self.outline = QTreeWidget()
        self.outline.setHeaderHidden(True)
        self.outline.itemClicked.connect(lambda it, _: self.view.goto(it.data(0, Qt.UserRole)))
        self.find = QLineEdit(placeholderText="Search in document")
        self.find.setClearButtonEnabled(True)
        self.found = QLabel("", objectName="dim")
        self.results = QListWidget()
        self.results.setWordWrap(True)
        self.results.currentRowChanged.connect(self.show_hit)
        self.redact_hits = QPushButton("Mark all for redaction")
        self.redact_hits.clicked.connect(self.mark_hits)
        self.redact_hits.hide()
        search = QWidget()
        lay = QVBoxLayout(search)
        for w in (self.find, self.found, self.results, self.redact_hits):
            lay.addWidget(w)
        self.side = QTabWidget(objectName="side")
        self.side.setDocumentMode(True)
        self.side.addTab(self.thumbs, "Pages")
        self.side.addTab(self.outline, "Outline")
        self.side.addTab(search, "Search")
        self.addWidget(self.side)
        self.addWidget(self.view)
        self.setStretchFactor(1, 1)
        self.setSizes([210, 900])
        self._search_timer = QTimer(self, interval=0, timeout=self._search_step)
        self._type_timer = QTimer(self, interval=300, singleShot=True, timeout=self.start_search)
        self.find.textChanged.connect(lambda _: self._type_timer.start())
        self.find.returnPressed.connect(self.next_hit)
        self.thumbs.itemClicked.connect(lambda it: self.view.goto(self.thumbs.row(it)))
        self.thumbs.moved.connect(self.move_pages)
        self.thumbs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.thumbs.customContextMenuRequested.connect(self.page_menu)
        self.view.pageChanged.connect(self._sync_thumb)
        doc.listeners.append(self._changed)
        self.load_outline()

    def _changed(self, pages):
        self.thumbs.refresh(pages)
        if pages is None:
            self.load_outline()
            self.results.clear()
            self.found.clear()
            self.redact_hits.hide()
            self._search_timer.stop()

    def _sync_thumb(self, p):
        if len(self.thumbs.selectedItems()) <= 1:
            self.thumbs.setCurrentRow(p)

    def load_outline(self):
        self.outline.clear()
        parents = [self.outline.invisibleRootItem()]
        for level, title, page, *_ in self.doc.toc():
            it = QTreeWidgetItem([title.strip() or "Untitled"])
            it.setData(0, Qt.UserRole, max(page - 1, 0))
            parents = parents[:level]
            parents[-1].addChild(it)
            parents.append(it)
        self.outline.expandToDepth(0)
        if not self.outline.topLevelItemCount():
            it = QTreeWidgetItem(["This PDF has no outline"])
            it.setDisabled(True)
            self.outline.addTopLevelItem(it)

    def move_pages(self, pages, before):
        at = self.view._try(self.doc.move_pages, pages, before)
        if at is not None:
            self.thumbs.clearSelection()
            for i in range(at, at + len(pages)):
                self.thumbs.item(i).setSelected(True)
            self.view.goto(at)

    def target_pages(self):
        return self.thumbs.selected() or [self.view.current]

    def page_menu(self, pos):
        m, w = QMenu(self), self.window_
        for label, f in (("Rotate right", w.rotate_right), ("Rotate left", w.rotate_left), ("Duplicate", w.duplicate),
                         ("Extract to new PDF", w.extract), ("Insert blank page after", w.insert_blank),
                         ("Insert file after…", w.insert_file), (None, None), ("Delete", w.delete_pages)):
            m.addAction(label, f) if label else m.addSeparator()
        m.exec(self.thumbs.mapToGlobal(pos))

    # ---- search ----------------------------------------------------------
    def start_search(self):
        self._type_timer.stop()
        self.query = self.find.text().strip()
        self.results.clear()
        self.redact_hits.hide()
        self.view.hits, self.view.hit, self._at = [], -1, 0
        self.found.setText("")
        self.view.viewport().update()
        self._search_timer.start() if self.query else self._search_timer.stop()

    def _search_step(self):
        for _ in range(4):
            if self._at >= len(self.doc):
                self._search_timer.stop()
                n = len(self.view.hits)
                self.found.setText(f"{n} result{'s' * (n != 1)}" if n else "Nothing found")
                self.redact_hits.setVisible(n > 0)
                return
            p = self._at
            self._at += 1
            rects = self.doc.search(p, self.query)
            if rects:
                words = self.doc.words(p)
            for r in rects:
                line = " ".join(w[4] for w in words if w[1] < (r.y0 + r.y1) / 2 < w[3] and w[0] < r.x1 + 90 and w[2] > r.x0 - 60)
                self.view.hits.append((p, r))
                self.results.addItem(f"{p + 1}:  {line}")
            if rects and self.view.hit < 0:
                self.results.setCurrentRow(0)
        self.found.setText(f"Searching page {self._at} of {len(self.doc)}…")
        self.view.viewport().update()

    def show_hit(self, i):
        if 0 <= i < len(self.view.hits):
            self.view.hit = i
            self.view.goto(*self.view.hits[i])

    def next_hit(self):
        if self._type_timer.isActive() or getattr(self, "query", None) != self.find.text().strip():
            return self.start_search()
        if self.results.count():
            self.results.setCurrentRow((self.results.currentRow() + 1) % self.results.count())

    def mark_hits(self):
        marks = {}
        for p, r in self.view.hits:
            marks.setdefault(p, []).append(r)
        self.view._try(self.doc.mark_redactions, marks)


class MainWindow(QMainWindow):
    MODES = ("View", "Edit", "Comment", "Pages", "Protect")

    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings or QSettings("PDF Desk", "PDF Desk")
        self.data_dir = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
        self.setWindowTitle(APP)
        self.setAcceptDrops(True)
        self.resize(1280, 860)
        self.dark = self.settings.value("dark", "false") == "true"
        self.icons, self.tools, self.doc_widgets = [], {}, []
        self.incoming = []
        self.incoming_timer = QTimer(self, interval=100, timeout=self._open_incoming)
        self._build()
        self.apply_theme()
        if g := self.settings.value("geometry"):
            self.restoreGeometry(g)
        self.set_mode("View")
        self.sync()

    # ---- construction ----------------------------------------------------
    def _button(self, code, text, slot=None, key=None, tip=None, checkable=False, under=True, needs_doc=True):
        b = QToolButton()
        b.setText(text)
        b.setIconSize(QSize(20, 20))
        b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon if under else Qt.ToolButtonIconOnly)
        b.setCheckable(checkable)
        b.setAccessibleName(text)
        tip = tip or text
        if key:
            seq = QKeySequence(key)
            a = QAction(self)
            a.setShortcut(seq)
            a.triggered.connect(lambda: b.isEnabled() and b.click())
            self.addAction(a)
            tip += f" ({seq.toString(QKeySequence.NativeText)})"
        b.setToolTip(tip)
        if slot:
            b.clicked.connect(lambda: slot())
        self.icons.append((b, code))
        if needs_doc:
            self.doc_widgets.append(b)
        return b

    def _tool(self, name, code, text, tip=None):
        b = self._button(code, text, lambda: self.pick_tool(name), tip=tip, checkable=True)
        self.tools[name] = b
        return b

    def _build(self):
        B, T = self._button, self._tool
        header = QWidget(objectName="header")
        h = QHBoxLayout(header)
        h.setContentsMargins(8, 4, 8, 4)
        self.b_save = B(0xE74E, "Save", self.save, "Ctrl+S", under=False)
        self.b_undo = B(0xE7A7, "Undo", self.undo, "Ctrl+Z", under=False)
        self.b_redo = B(0xE7A6, "Redo", self.redo, "Ctrl+Y", under=False)
        for b in (B(0xE8E5, "Open", self.open_dialog, "Ctrl+O", under=False, needs_doc=False), self.b_save,
                  B(0xE792, "Save as", self.save_as, "Ctrl+Shift+S", under=False),
                  B(0xE749, "Print", self.print_, "Ctrl+P", under=False), self.b_undo, self.b_redo):
            h.addWidget(b)
        h.addSpacing(16)
        self.modes, group = {}, QButtonGroup(self)
        for m in self.MODES:
            b = QToolButton(objectName="mode", text=m, checkable=True)
            b.clicked.connect(lambda _, m=m: self.set_mode(m))
            group.addButton(b)
            self.modes[m] = b
            h.addWidget(b)
        h.addStretch()
        self.b_theme = B(0xE793, "Dark mode", self.toggle_theme, under=False, needs_doc=False)
        h.addWidget(self.b_theme)
        self.b_menu = B(0xE712, "More", under=False, needs_doc=False)
        self.b_menu.setPopupMode(QToolButton.InstantPopup)
        h.addWidget(self.b_menu)

        self.b_invert = B(0xE708, "Dark pages", lambda: self.view.set_invert(self.b_invert.isChecked()), checkable=True,
                          tip="Show pages with inverted colours. The file is not changed.")
        strips = {
            "View": [T("select", 0xE8B0, "Select", "Select text, comments and form fields"), T("hand", 0xE7C2, "Pan"), None,
                     B(0xE71F, "Zoom out", lambda: self.zoom(1 / 1.2), "Ctrl+-"),
                     B(0xE8A3, "Zoom in", lambda: self.zoom(1.2), "Ctrl++"),
                     B(0xE9A6, "Fit width", lambda: self.fit("width"), "Ctrl+0"),
                     B(0xE7C3, "Fit page", lambda: self.fit("page"), "Ctrl+9"), None,
                     B(0xE721, "Search", self.search, "Ctrl+F"), self.b_invert],
            "Edit": [T("edit_text", 0xE70F, "Edit text", "Click text to change it, or drag it to move it"),
                     T("add_text", 0xE8D2, "Add text", "Click the page and type"),
                     T("image", 0xE8B9, "Edit image", "Click an image to move, resize or delete it"),
                     B(0xE710, "Add image", self.add_image), None,
                     B(0xE8FD, "Page numbers", self.number_pages), B(0xE8EC, "Watermark", self.watermark), None,
                     B(0xE81E, "Flatten", self.flatten, tip="Make form fields and comments part of the page")],
            "Comment": [T("highlight", 0xE7E6, "Highlight", "Drag over text"), T("underline", 0xE8DC, "Underline", "Drag over text"),
                        T("strikeout", 0xEDE0, "Strikeout", "Drag over text"), None,
                        T("note", 0xE90A, "Note", "Click where the note should go"), T("ink", 0xEE56, "Draw"), None,
                        T("rectangle", 0xE739, "Rectangle"), T("ellipse", 0xEA3A, "Ellipse"),
                        T("line", 0xE738, "Line"), T("arrow", 0xE72A, "Arrow"), None,
                        T("stamp", 0xEB95, "Stamp"), B(0xE8AC, "Sign", self.sign, tip="Draw or choose a signature")],
            "Pages": [B(0xE7A7, "Rotate left", self.rotate_left), B(0xE7A6, "Rotate right", self.rotate_right),
                      B(0xE74D, "Delete", self.delete_pages, tip="Delete the selected pages"), None,
                      B(0xE710, "Blank page", self.insert_blank), B(0xE8B5, "Insert file", self.insert_file),
                      B(0xE8C8, "Duplicate", self.duplicate), B(0xE8DE, "Extract", self.extract, tip="Copy the selected pages to a new PDF"), None,
                      T("crop", 0xE7A8, "Crop", "Drag the area to keep"), B(0xE777, "Reset crop", self.uncrop), None,
                      B(0xE8F4, "Merge", self.merge, needs_doc=False), B(0xE8C6, "Split", self.split)],
            "Protect": [T("redact", 0xE7C1, "Mark", "Drag over anything to mark it for permanent removal"),
                        B(0xE74D, "Apply redactions", self.apply_redactions), None,
                        B(0xE72E, "Password", self.protect), B(0xE785, "Unlock", self.unprotect, tip="Remove the password or lift restrictions"), None,
                        B(0xE894, "Remove hidden info", self.scrub, tip="Remove metadata, attachments, scripts and hidden text"), None,
                        B(0xE73F, "Reduce size", self.compress), B(0xE8B9, "Export images", self.export_images),
                        B(0xE8A5, "Export text", self.export_text)],
        }
        self.strip = QStackedWidget(objectName="strip")
        for m in self.MODES:
            w = QWidget()
            lay = QHBoxLayout(w)
            lay.setContentsMargins(8, 3, 8, 3)
            lay.setSpacing(2)
            for b in strips[m]:
                lay.addSpacing(14) if b is None else lay.addWidget(b)
            lay.addStretch()
            self.strip.addWidget(w)
        self.strip.setFixedHeight(62)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.welcome = QWidget()
        lay = QVBoxLayout(self.welcome)
        lay.addStretch()
        lay.addWidget(QLabel("Open a PDF to start", objectName="welcome"), alignment=Qt.AlignHCenter)
        lay.addWidget(QLabel("You can also drop files or images anywhere in this window.", objectName="dim"), alignment=Qt.AlignHCenter)
        row = QHBoxLayout()
        row.addStretch()
        for text, slot, name in (("Open…", self.open_dialog, "primary"), ("New blank PDF", self.new, ""), ("Merge files…", self.merge, "")):
            b = QPushButton(text, objectName=name)
            b.clicked.connect(lambda _, s=slot: s())
            row.addWidget(b)
        row.addStretch()
        lay.addSpacing(10)
        lay.addLayout(row)
        self.recent = RecentFiles()
        self.recent.itemClicked.connect(lambda it: self.open(it.data(Qt.UserRole)))
        self.recent.itemActivated.connect(lambda it: self.open(it.data(Qt.UserRole)))
        self.recent_label = QLabel("Recently opened", objectName="heading")
        lay.addSpacing(18)
        lay.addWidget(self.recent_label, alignment=Qt.AlignHCenter)
        lay.addWidget(self.recent, alignment=Qt.AlignHCenter)
        lay.addStretch()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.welcome)
        self.stack.addWidget(self.tabs)

        mid = QWidget()
        m = QHBoxLayout(mid)
        m.setContentsMargins(0, 0, 0, 0)
        m.setSpacing(0)
        m.addWidget(self.stack, 1)
        m.addWidget(self._properties())
        root = QWidget()
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(header)
        v.addWidget(self.strip)
        v.addWidget(mid, 1)
        self.setCentralWidget(root)

        bar = QStatusBar()
        self.setStatusBar(bar)
        self.page_box = QSpinBox()
        self.page_box.setAccessibleName("Page number")
        self.page_box.setButtonSymbols(QSpinBox.NoButtons)
        self.page_box.setFixedWidth(56)
        self.page_box.editingFinished.connect(lambda: self.view and self.view.goto(self.page_box.value() - 1))
        self.page_total = QLabel()
        self.zoom_label = QToolButton()
        self.zoom_label.setPopupMode(QToolButton.InstantPopup)
        zm = QMenu(self)
        for z in (50, 75, 100, 125, 150, 200, 400, 800):
            zm.addAction(f"{z}%", lambda z=z: self.view and self.view.set_zoom(z / 100))
        self.zoom_label.setMenu(zm)
        self.doc_widgets += [self.page_box, self.zoom_label]
        self.page_word = QLabel("Page")
        for w in (self.page_word, self.page_box, self.page_total, self.zoom_label):
            bar.addPermanentWidget(w)

        menu = QMenu(self)
        for label, f in (("New blank PDF", self.new), ("Merge files…", self.merge), (None, None),
                         ("Document properties…", self.properties), ("Clear recent files", self.clear_recent)):
            menu.addAction(label, f) if label else menu.addSeparator()
        self.b_menu.setMenu(menu)
        for key, f in (("Ctrl+W", lambda: self.view and self.close_tab(self.tabs.currentIndex())), ("Ctrl+N", self.new),
                       ("F3", lambda: self.tab and self.tab.next_hit()), ("Ctrl+Shift+Z", self.redo),
                       ("Ctrl+=", lambda: self.view and self.zoom(1.2))):
            a = QAction(self)
            a.setShortcut(QKeySequence(key))
            a.triggered.connect(lambda _=0, f=f: f())
            self.addAction(a)

    def _properties(self):
        self.props = QWidget(objectName="props")
        self.props.setFixedWidth(230)
        lay = QVBoxLayout(self.props)
        self.p_title = QLabel("", objectName="heading")
        self.p_hint = QLabel("", objectName="dim")
        self.p_hint.setWordWrap(True)
        self.p_font = QComboBox()
        self.p_font.addItems(list(fonts.families()))
        self.p_font.setMinimumWidth(10)
        self.p_size = QDoubleSpinBox(minimum=2, maximum=400, value=12, decimals=1)
        self.p_bold, self.p_italic = QCheckBox("Bold"), QCheckBox("Italic")
        self.p_para = QCheckBox("Whole paragraph")
        self.p_color = QPushButton("Change…")
        self.p_width = QDoubleSpinBox(minimum=0.5, maximum=40, value=2, decimals=1)
        self.p_fill = QCheckBox("Fill shape")
        self.p_stamp = QComboBox()
        self.p_stamp.addItems(list(engine.STAMPS))
        self.form = QFormLayout()
        self.rows = {"font": ("Font", self.p_font), "size": ("Size", self.p_size), "bold": ("", self.p_bold),
                     "italic": ("", self.p_italic), "color": ("Colour", self.p_color), "width": ("Width", self.p_width),
                     "fill": ("", self.p_fill), "stamp": ("Text", self.p_stamp), "para": ("", self.p_para)}
        for label, w in self.rows.values():
            self.form.addRow(label, w)
            w.setAccessibleName(label or w.text())
        lay.addWidget(self.p_title)
        lay.addWidget(self.p_hint)
        lay.addLayout(self.form)
        lay.addStretch()
        self.color = (0, 0, 0)
        self.p_font.currentTextChanged.connect(self._style_edited)
        self.p_size.valueChanged.connect(self._style_edited)
        self.p_bold.toggled.connect(self._style_edited)
        self.p_italic.toggled.connect(self._style_edited)
        self.p_color.clicked.connect(self._pick_color)
        self.p_width.valueChanged.connect(lambda v: self.view and setattr(self.view, "width_pt", v))
        self.p_fill.toggled.connect(lambda v: self.view and setattr(self.view, "filled", v))
        self.p_stamp.currentTextChanged.connect(lambda v: self.view and setattr(self.view, "stamp", v))
        self.p_para.toggled.connect(self._para)
        return self.props

    HINTS = {
        "edit_text": ("Edit text", "Click text to change it. Drag to move it. Press Enter to finish, Esc to cancel.",
                      ("font", "size", "bold", "italic", "color", "para")),
        "add_text": ("Add text", "Click the page and type. Click elsewhere to finish.", ("font", "size", "bold", "italic", "color")),
        "image": ("Edit image", "Click an image, then drag it or its corners. Hold Shift to stretch. Delete removes it.", ()),
        "place": ("Place", "Click to place it, or drag to choose the size.", ()),
        "highlight": ("Highlight", "Drag over text.", ("color",)), "underline": ("Underline", "Drag over text.", ("color",)),
        "strikeout": ("Strikeout", "Drag over text.", ("color",)),
        "note": ("Note", "Click where the note should go. Double-click a note later to change it.", ()),
        "ink": ("Draw", "Draw on the page.", ("color", "width")),
        "line": ("Line", "Drag from start to end.", ("color", "width")), "arrow": ("Arrow", "Drag from start to tip.", ("color", "width")),
        "rectangle": ("Rectangle", "Drag on the page.", ("color", "width", "fill")),
        "ellipse": ("Ellipse", "Drag on the page.", ("color", "width", "fill")),
        "stamp": ("Stamp", "Click to place it, or drag to choose the size.", ("stamp",)),
        "redact": ("Redaction", "Drag over content to mark it. Nothing is removed until you press Apply redactions.", ()),
        "crop": ("Crop", "Drag the area to keep. Cropping hides the rest; it does not delete it.", ()),
    }

    def _tool_changed(self, tool):
        for name, b in self.tools.items():
            b.setChecked(name == tool)
        title, hint, rows = self.HINTS.get(tool, ("", "", ()))
        mode = self.MODES[self.strip.currentIndex()]
        # Always present in these modes, so picking a tool does not change the zoom.
        self.props.setVisible(self.view is not None and (bool(title) or mode in ("Edit", "Comment")))
        if not title:
            title, hint = "Options", "Choose a tool above."
        self.p_title.setText(title)
        self.p_hint.setText(hint)
        for key, (_, w) in self.rows.items():
            self.form.setRowVisible(w, key in rows)
        if self.view and tool in self.HINTS:
            self.color = (self.view.style_now.color if "font" in rows else self.view.colors.get(self._color_key(tool), (0, 0, 0)))
            self._show_color()

    @staticmethod
    def _color_key(tool):
        return "shape" if tool in SHAPES else tool

    def _show_color(self):
        pm = QPixmap(28, 16)
        pm.fill(QColor.fromRgbF(*self.color))
        self.p_color.setIcon(QIcon(pm))
        self.p_color.setIconSize(QSize(28, 16))

    def _pick_color(self):
        c = QColorDialog.getColor(QColor.fromRgbF(*self.color), self, "Colour")
        if c.isValid() and self.view:
            self.color = (c.redF(), c.greenF(), c.blueF())
            self._show_color()
            if self.view.tool in ("edit_text", "add_text"):
                self._style_edited()
            else:
                self.view.colors[self._color_key(self.view.tool)] = self.color

    def _style_edited(self, *_):
        if self.view:
            self.view.set_style(Style(self.p_font.currentText(), self.p_size.value(), self.p_bold.isChecked(),
                                      self.p_italic.isChecked(), self.color))

    def _show_style(self, s):
        for w in (self.p_font, self.p_size, self.p_bold, self.p_italic):
            w.blockSignals(True)
        self.p_font.setCurrentText(s.family)
        self.p_size.setValue(s.size)
        self.p_bold.setChecked(s.bold)
        self.p_italic.setChecked(s.italic)
        for w in (self.p_font, self.p_size, self.p_bold, self.p_italic):
            w.blockSignals(False)
        self.color = s.color
        self._show_color()

    def _para(self, on):
        if self.view:
            self.view.commit_editor()
            self.view.paragraphs = on

    # ---- state -----------------------------------------------------------
    @property
    def tab(self):
        return self.tabs.currentWidget()

    @property
    def view(self):
        return self.tab.view if self.tab else None

    @property
    def doc(self):
        return self.tab.doc if self.tab else None

    def apply_theme(self):
        c = self.theme = theme.DARK if self.dark else theme.LIGHT
        app = QApplication.instance()
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark if self.dark else Qt.ColorScheme.Light)
        app.setPalette(theme.palette(c))
        app.setStyleSheet(theme.sheet(c))
        for b, code in self.icons:
            b.setIcon(theme.icon(code, c["text"], c["on"]))
        for i in range(self.tabs.count()):
            self._theme_view(self.tabs.widget(i).view)

    def _theme_view(self, v):
        v.canvas, v.accent = QColor(self.theme["canvas"]), QColor(theme.LIGHT["ink"])  # pages are white in both themes
        v.viewport().update()

    def toggle_theme(self):
        self.dark = not self.dark
        self.settings.setValue("dark", "true" if self.dark else "false")
        self.apply_theme()

    def set_mode(self, m):
        self.modes[m].setChecked(True)
        self.strip.setCurrentIndex(self.MODES.index(m))
        if self.view:
            self.view.set_tool("select")
            if m == "Pages":
                self.tab.side.setCurrentIndex(0)

    def pick_tool(self, name):
        if self.view:
            self.view.set_tool(name)

    def sync(self, *_):
        d = self.doc
        for w in self.doc_widgets:
            w.setEnabled(d is not None)
        for w in (self.page_word, self.page_box, self.zoom_label):
            w.setVisible(d is not None)
        self.stack.setCurrentWidget(self.tabs if d else self.welcome)
        if not d:
            self.setWindowTitle(APP)
            self.page_total.setText("")
            self.zoom_label.setText("")
            self.load_recent()
            self._tool_changed("")
            return
        self.b_save.setEnabled(d.dirty or not d.path)
        for b, name, word in ((self.b_undo, d.undo_name, "Undo"), (self.b_redo, d.redo_name, "Redo")):
            b.setEnabled(bool(name))
            b.setToolTip(f"{word} {name.lower()}" if name else word)
        self.page_box.setRange(1, len(d))
        self.page_box.setValue(self.view.current + 1)
        self.page_total.setText(f"of {len(d)}  ")
        self.zoom_label.setText(f"{self.view.zoom * 100:.0f}%")
        for i in range(self.tabs.count()):
            t = self.tabs.widget(i)
            self.tabs.setTabText(i, ("● " if t.doc.dirty else "") + self.name(t.doc))
            self.tabs.setTabToolTip(i, t.doc.path or "Not saved yet")
        self.setWindowTitle(f"{self.name(d)}{' (unsaved changes)' if d.dirty else ''} - {APP}")

    @staticmethod
    def name(d):
        return os.path.basename(d.path) if d.path else "Untitled.pdf"

    def _tab_changed(self, _):
        self.sync()
        if self.view:
            self.b_invert.setChecked(self.view.invert)
            self.p_para.setChecked(self.view.paragraphs)
            self._tool_changed(self.view.tool)

    def error(self, text):
        QMessageBox.warning(self, APP, text)

    def ask(self, text, *buttons):
        """Return the text of the chosen button. The last one cancels."""
        box = QMessageBox(QMessageBox.Question, APP, text, parent=self)
        made = {box.addButton(b, QMessageBox.RejectRole if b == buttons[-1] else QMessageBox.AcceptRole): b for b in buttons}
        box.exec()
        return made.get(box.clickedButton(), buttons[-1])

    def done(self, text):
        self.statusBar().showMessage(text, 6000)

    # ---- files -----------------------------------------------------------
    def add_doc(self, doc):
        tab = DocTab(doc, self)
        v = tab.view
        v.failed.connect(self.error)
        v.pageChanged.connect(self.sync)
        v.zoomChanged.connect(self.sync)
        v.toolChanged.connect(self._tool_changed)
        v.styleShown.connect(self._show_style)
        v.cropChosen.connect(self.crop)
        v.linkClicked.connect(self.open_link)
        doc.listeners.append(self.sync)
        self._theme_view(v)
        self.tabs.setCurrentIndex(self.tabs.addTab(tab, self.name(doc)))
        self.sync()
        QTimer.singleShot(0, v.apply_fit)
        v.setFocus()
        return tab

    def load(self, path):
        """Open a file, asking for a password when needed. None if cancelled."""
        pw = ""
        note = ""
        while True:
            try:
                with busy():
                    return PdfDoc.open(path, pw)
            except NeedPassword as e:
                note = str(e)
            pw, ok = QInputDialog.getText(self, "Password", f"{os.path.basename(path)}\n{note}", QLineEdit.Password)
            if not ok:
                return None

    @guard
    def open(self, path):
        path = os.path.abspath(path)
        for i in range(self.tabs.count()):
            p = self.tabs.widget(i).doc.path
            if p and os.path.normcase(p) == os.path.normcase(path):
                self.tabs.setCurrentIndex(i)
                return
        doc = self.load(path)
        if doc:
            self.add_doc(doc)
            if doc.path:
                self.remember(doc.path)

    def receive(self, paths):
        """Open files sent by another launch, and come to the front."""
        self.incoming += paths
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()
        self.incoming_timer.start(0)

    def _open_incoming(self):
        # A dialog is asking something about the current document: wait until it is answered.
        if QApplication.activeModalWidget() or QApplication.activePopupWidget():
            return self.incoming_timer.start(100)
        self.incoming_timer.stop()
        if self.incoming:
            self.open(self.incoming.pop(0))
            self.incoming_timer.start(0)

    def open_dialog(self):
        for p in QFileDialog.getOpenFileNames(self, "Open", "", OPENABLE)[0]:
            self.open(p)

    def new(self):
        self.add_doc(PdfDoc())

    def _recent(self):
        r = self.settings.value("recent") or []
        return [r] if isinstance(r, str) else list(r)

    def remember(self, path):
        self.settings.setValue("recent", ([path] + [p for p in self._recent() if p != path])[:12])

    def load_recent(self):
        self.recent.show_files([p for p in self._recent() if os.path.exists(p)])
        self.recent.setVisible(self.recent.count() > 0)
        self.recent_label.setVisible(self.recent.count() > 0)

    def clear_recent(self):
        self.settings.remove("recent")
        self.load_recent()

    def _ready_to_save(self):
        d = self.doc
        n = d.pending_redactions()
        if n and d.dirty:
            c = self.ask(f"{n} area{'s are' if n > 1 else ' is'} marked for redaction, but the content is still in the file.",
                         "Redact and save", "Save without redacting", "Cancel")
            if c == "Cancel":
                return False
            if c == "Redact and save":
                d.apply_redactions()
        if d.signed and d.dirty and not self.tab.asked_signed:
            if self.ask("This PDF has a digital signature. Saving your changes will make it invalid.", "Save anyway", "Cancel") == "Cancel":
                return False
            self.tab.asked_signed = True
        return True

    def save(self):
        """True when saved."""
        if not self.view:
            return False
        self.view.commit_editor()
        if not self.doc.path:
            return self.save_as()
        try:
            if not self._ready_to_save():
                return False
            with busy():
                self.doc.save()
        except PdfError as e:
            self.error(str(e))
            return False
        self.sync()
        self.done("Saved")
        return True

    def save_as(self):
        self.view.commit_editor()
        try:
            if not self._ready_to_save():
                return False
            path = QFileDialog.getSaveFileName(self, "Save as", self.doc.path or "Untitled.pdf", PDF)[0]
            if not path:
                return False
            with busy():
                self.doc.save(path)
        except PdfError as e:
            self.error(str(e))
            return False
        self.remember(path)
        self.sync()
        self.done("Saved")
        return True

    def close_tab(self, i):
        tab = self.tabs.widget(i)
        self.tabs.setCurrentIndex(i)
        tab.view.commit_editor()
        if tab.doc.dirty:
            c = self.ask(f"Save changes to “{self.name(tab.doc)}”?", "Save", "Don't save", "Cancel")
            if c == "Cancel" or c == "Save" and not self.save():
                return False
        tab.doc.listeners.clear()
        tab._search_timer.stop()
        self.tabs.removeTab(i)
        tab.deleteLater()
        self.sync()
        return True

    def closeEvent(self, e):
        while self.tabs.count():
            if not self.close_tab(self.tabs.currentIndex()):
                return e.ignore()
        if self.incoming:  # files arrived while closing: stay and show them
            return e.ignore()
        self.settings.setValue("geometry", self.saveGeometry())
        e.accept()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if u.isLocalFile() and u.toLocalFile().lower().endswith((".pdf",) + engine.IMAGE_TYPES):
                self.open(u.toLocalFile())

    def open_link(self, uri):
        url = QUrl(uri)
        if url.scheme() not in ("http", "https", "mailto"):
            return self.error(f"This link was not opened because it is not a web or mail address:\n{uri}")
        if self.ask(f"Open this link?\n{uri}", "Open", "Cancel") == "Open":
            QDesktopServices.openUrl(url)

    # ---- view actions ----------------------------------------------------
    def undo(self):
        if self.view:
            self.view.commit_editor()
            self.doc.undo()

    def redo(self):
        if self.view:
            self.view.commit_editor()
            self.doc.redo()

    def zoom(self, k):
        self.view.set_zoom(self.view.zoom * k)

    def fit(self, mode):
        self.view.fit = mode
        self.view.apply_fit()

    def search(self):
        if self.tab:
            self.tab.side.setCurrentIndex(2)
            self.tab.find.setFocus()
            self.tab.find.selectAll()

    @guard
    def print_(self):
        self.view.commit_editor()
        self.doc._require(engine.PRINT)
        printer = QPrinter(QPrinter.HighResolution)
        printer.setDocName(self.name(self.doc))
        dlg = QPrintDialog(printer, self)
        dlg.setOption(QPrintDialog.PrintPageRange)
        dlg.setOption(QPrintDialog.PrintCurrentPage)
        dlg.setMinMax(1, len(self.doc))
        if not dlg.exec():
            return
        pages = range(len(self.doc))
        if printer.printRange() == QPrinter.PageRange:
            pages = range(max(printer.fromPage(), 1) - 1, min(printer.toPage(), len(self.doc)))
        elif printer.printRange() == QPrinter.CurrentPage:
            pages = [self.view.current]
        self.print_pages(printer, list(pages))

    def print_pages(self, printer, pages):
        prog = QProgressDialog("Printing…", "Cancel", 0, len(pages), self)
        prog.setWindowModality(Qt.WindowModal)
        qp = None
        for n, p in enumerate(pages):
            prog.setValue(n)
            if prog.wasCanceled():
                printer.abort()
                break
            page = self.doc.page(p)
            r = page.rect
            printer.setPageOrientation(QPageLayout.Landscape if r.width > r.height else QPageLayout.Portrait)
            if qp is None:
                qp = QPainter()
                if not qp.begin(printer):
                    raise PdfError("The printer could not be started.")
            else:
                printer.newPage()
            dpi = min(printer.resolution(), 300)
            img = to_image(page.get_pixmap(dpi=dpi, alpha=False))
            area = printer.pageRect(QPrinter.DevicePixel)
            full = printer.resolution() / 72
            k = min(area.width() / (r.width * full), area.height() / (r.height * full), 1)
            w, h = r.width * full * k, r.height * full * k
            qp.drawImage(QRectF((area.width() - w) / 2, (area.height() - h) / 2, w, h), img)
        if qp:
            qp.end()
        prog.setValue(len(pages))

    # ---- edit actions ----------------------------------------------------
    @guard
    def add_image(self):
        path = QFileDialog.getOpenFileName(self, "Add image", "", IMAGES)[0]
        if path:
            pm = QPixmap(path)
            if pm.isNull():
                raise PdfError("This image could not be read.")
            with open(path, "rb") as f:
                self.place(f.read(), "Add image")

    def place(self, data, name):
        self.view.payload, self.view.payload_name = data, name
        self.view.set_tool("place")

    def sign(self):
        d = SignatureDialog(self, os.path.join(self.data_dir, "signature.png"))
        if d.exec() and d.png:
            self.place(d.png, "Add signature")

    @guard
    def number_pages(self):
        v = FormDialog.ask(self, "Page numbers", [
            ("pattern", "Text", "{n} / {total}"),
            ("where", "Position", "bottom center", [f"{a} {b}" for a in ("bottom", "top") for b in ("left", "center", "right")]),
            ("start", "First number", 1), ("size", "Size", 10.0, (4, 72))],
            "Add", "{n} is the page number and {total} is the number of pages.")
        if v:
            with busy():
                self.doc.number_pages(**v)

    @guard
    def watermark(self):
        v = FormDialog.ask(self, "Watermark", [("text", "Text", "DRAFT"), ("size", "Size", 60.0, (6, 400)),
                                               ("opacity", "Opacity %", 35, (5, 100)), ("angle", "Angle", 45, (-90, 90))],
                           "Add", check=lambda v: None if v["text"].strip() else "Enter some text.")
        if v:
            with busy():
                self.doc.watermark(v["text"], v["size"], opacity=v["opacity"] / 100, angle=v["angle"])

    @guard
    def flatten(self):
        if self.ask("Make all form fields and comments a fixed part of the pages?", "Flatten", "Cancel") == "Flatten":
            self.doc.flatten()

    # ---- page actions ----------------------------------------------------
    @guard
    def rotate_left(self):
        self.doc.rotate(self.tab.target_pages(), -90)

    @guard
    def rotate_right(self):
        self.doc.rotate(self.tab.target_pages(), 90)

    @guard
    def delete_pages(self):
        self.doc.delete_pages(self.tab.target_pages())

    @guard
    def insert_blank(self):
        at = self.tab.target_pages()[-1] + 1
        self.doc.insert_blank(at)
        self.view.goto(at)

    @guard
    def insert_file(self):
        at = self.tab.target_pages()[-1] + 1
        for path in QFileDialog.getOpenFileNames(self, "Insert file", "", OPENABLE)[0]:
            other = self.load(path)
            if other:
                self.doc.insert_file(other, at)
                at += len(other)

    @guard
    def duplicate(self):
        self.doc.duplicate(self.tab.target_pages())

    @guard
    def extract(self):
        new = self.doc.extract(self.tab.target_pages())
        new._saved = -1
        self.add_doc(new)

    @guard
    def crop(self, p, rect):
        n = len(self.doc)
        sel = self.tab.target_pages()
        opts = ["This page"] + ([f"{len(sel)} selected pages"] if len(sel) > 1 else []) + (["All pages"] if n > 1 else [])
        c = self.ask("Crop which pages?", *opts, "Cancel") if n > 1 else "This page"
        if c != "Cancel":
            self.doc.crop([p] if c == "This page" else range(n) if c == "All pages" else sel, rect)
            self.view.set_tool("select")

    @guard
    def uncrop(self):
        self.doc.uncrop(self.tab.target_pages())

    @guard
    def merge(self):
        d = MergeDialog(self, OPENABLE)
        if self.doc and self.doc.path:
            d.list.addItem(self.doc.path)
        if d.exec() and d.paths():
            docs = [self.load(p) for p in d.paths()]
            if all(docs):
                with busy():
                    new = PdfDoc.merge(docs)
                self.add_doc(new)

    @guard
    def split(self):
        v = FormDialog.ask(self, "Split", [("every", "Pages per file", 1, (1, max(len(self.doc) - 1, 1)))], "Choose folder…")
        folder = v and QFileDialog.getExistingDirectory(self, "Save the parts in")
        if folder:
            with busy():
                out = self.doc.split(v["every"], folder, os.path.splitext(self.name(self.doc))[0])
            self.done(f"Created {len(out)} files")

    # ---- protect and output ----------------------------------------------
    @guard
    def apply_redactions(self):
        n = self.doc.pending_redactions()
        if not n:
            raise PdfError("Nothing is marked yet. Choose Mark and drag over the content to remove.")
        if self.ask(f"Permanently remove the content under {n} mark{'s' * (n != 1)}?\n\nYou can undo this until you close the "
                    "document. Once saved, the file no longer contains it. The document title, outline and other pages "
                    "are not checked for the same words.", "Redact", "Cancel") == "Redact":
            with busy():
                self.doc.apply_redactions()

    @guard
    def protect(self):
        if not self.doc.is_owner:
            raise PdfError("Unlock this PDF with its owner password first.")

        def check(v):
            if not (v["user"] or v["owner"]):
                return "Enter at least one password."
            if v["user"] != v["user2"] or v["owner"] != v["owner2"]:
                return "The repeated password does not match."
            if not v["owner"] and not all(v[k] for k in ("print", "copy", "modify", "annotate")):
                return "Restrictions need an owner password."
        v = FormDialog.ask(self, "Password", [
            ("user", "Password to open", "", "password"), ("user2", "Repeat", "", "password"),
            ("owner", "Owner password", "", "password"), ("owner2", "Repeat", "", "password"),
            ("print", "Allow printing", True), ("copy", "Allow copying", True), ("modify", "Allow editing", True),
            ("annotate", "Allow comments and form filling", True)], "Set password",
            "The owner password is only needed to restrict what readers may do. A lost password cannot be recovered.", check)
        if v:
            P = engine
            perms = (P.PRINT | mu.PDF_PERM_PRINT_HQ) * v["print"] | P.COPY * v["copy"] | \
                (P.MODIFY | P.ASSEMBLE) * v["modify"] | (P.ANNOTATE | P.FORM) * v["annotate"]
            self.doc.protect(v["user"], v["owner"], perms)
            self.done("Password set. It takes effect when you save.")

    @guard
    def unprotect(self):
        if not self.doc.encrypted:
            raise PdfError("This PDF has no password.")
        if not self.doc.is_owner:
            pw, ok = QInputDialog.getText(self, "Unlock", "Owner password:", QLineEdit.Password)
            if not ok:
                return
            if not self.doc.unlock(pw):
                raise PdfError("This password is not correct.")
        if self.ask("Remove the password and all restrictions from this PDF?", "Remove", "Keep password") == "Remove":
            self.doc.unprotect()

    @guard
    def scrub(self):
        if self.ask("Remove metadata, attachments, scripts and hidden text? In scanned documents this also removes "
                    "the searchable text layer.", "Remove", "Cancel") == "Remove":
            with busy():
                self.doc.remove_hidden_info()

    @guard
    def compress(self):
        v = FormDialog.ask(self, "Reduce size", [("quality", "Images", "Balanced (150 dpi)",
                                                  ["High quality (220 dpi)", "Balanced (150 dpi)", "Smallest (96 dpi)"])], "Reduce",
                           "Large images are scaled down. Text and drawings stay sharp.")
        if v:
            dpi, q = {"H": (220, 85), "B": (150, 75), "S": (96, 55)}[v["quality"][0]]
            with busy():
                a, b = self.doc.compress(dpi, q)
            if b >= a:
                self.doc.undo()
                self.done("This PDF is already as small as it can get at this quality")
            else:
                self.done(f"Reduced from {a / 1e6:.1f} MB to {b / 1e6:.1f} MB. Save to keep it.")

    @guard
    def export_images(self):
        v = FormDialog.ask(self, "Export images", [("fmt", "Format", "png", ["png", "jpg"]), ("dpi", "Resolution (dpi)", 150, (36, 600)),
                                                   ("sel", "Only the selected pages", False)], "Choose folder…")
        folder = v and QFileDialog.getExistingDirectory(self, "Save the images in")
        if folder:
            with busy():
                out = self.doc.export_images(folder, os.path.splitext(self.name(self.doc))[0], v["dpi"], v["fmt"],
                                             self.tab.target_pages() if v["sel"] else None)
            self.done(f"Exported {len(out)} images")

    @guard
    def export_text(self):
        text = self.doc.text()
        if not text.strip():
            raise PdfError("This PDF has no text. It is probably a scan.")
        path = QFileDialog.getSaveFileName(self, "Export text", os.path.splitext(self.name(self.doc))[0] + ".txt", "Text (*.txt)")[0]
        if path:
            engine.write_atomic(path, text.encode("utf-8-sig"))
            self.done("Text exported")

    @guard
    def properties(self):
        if not self.doc:
            return
        m = self.doc.doc.metadata
        keys = ("title", "author", "subject", "keywords")
        r = self.doc.page(self.view.current).rect
        note = f"{len(self.doc)} pages, {r.width / 72 * 25.4:.0f} × {r.height / 72 * 25.4:.0f} mm, {m.get('format') or 'PDF'}, " \
               f"{'protected with a password' if self.doc.encrypted else 'no password'}"
        v = FormDialog.ask(self, "Document properties", [(k, k.capitalize(), m.get(k) or "") for k in keys], "Apply", note)
        if v and any(v[k] != (m.get(k) or "") for k in keys):
            self.doc.set_metadata(v)
