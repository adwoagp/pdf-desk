"""PageView: draws pages and turns mouse and keyboard input into engine calls."""
from collections import OrderedDict

import pymupdf as mu
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractScrollArea, QInputDialog, QMenu, QPlainTextEdit, QToolTip

from .engine import COPY, PdfError, Style

GAP = 14
MAX_PIXELS = 14_000_000
CACHE_BYTES = 260_000_000
MARKUPS = ("highlight", "underline", "strikeout")
SHAPES = ("rectangle", "ellipse", "line", "arrow")
RUBBER = SHAPES + ("redact", "crop", "stamp", "place")


def to_image(pm):
    return QImage(pm.samples, pm.width, pm.height, pm.stride, QImage.Format_RGB888).copy()


class InlineEditor(QPlainTextEdit):
    done = Signal(bool)

    def __init__(self, parent, multiline):
        super().__init__(parent)
        self.multiline = multiline
        self.setObjectName("inlineEditor")
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth if multiline else QPlainTextEdit.NoWrap)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(1)

    def keyPressEvent(self, e):
        enter = e.key() in (Qt.Key_Return, Qt.Key_Enter)
        if e.key() == Qt.Key_Escape:
            self.done.emit(False)
        elif enter and (e.modifiers() & Qt.ControlModifier or
                        not self.multiline and not e.modifiers() & Qt.ShiftModifier):
            self.done.emit(True)
        else:
            super().keyPressEvent(e)


class PageView(QAbstractScrollArea):
    pageChanged = Signal(int)
    zoomChanged = Signal(float)
    toolChanged = Signal(str)
    styleShown = Signal(object)      # Style of the text being edited
    cropChosen = Signal(int, object)
    linkClicked = Signal(str)
    failed = Signal(str)
    historyChanged = Signal()
    escaped = Signal()

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.zoom, self.fit = 1.0, "width"
        self.continuous, self.columns, self.span = True, 1, 1
        self.back, self.forward = [], []   # earlier and later views, for the bottom bar
        self.tool = "select"
        self.invert = False
        self.canvas = QColor("#e4e7eb")
        self.accent = QColor("#566f00")
        self.colors = {"highlight": (1, .87, .2), "underline": (.1, .55, .25), "strikeout": (.85, .1, .1),
                       "ink": (.1, .25, .8), "shape": (.85, .1, .1)}
        self.width_pt = 2.0
        self.filled = False
        self.stamp = "Approved"
        self.style_now = Style()
        self.style_touched = False
        self.paragraphs = False
        self.payload = None            # image bytes waiting to be placed
        self.payload_name = "Add image"
        self.hits, self.hit = [], -1
        self.current = 0
        self._cache = OrderedDict()    # page -> [scale, pixmap, stale]
        self._tile = None
        self._items = {}
        self._sel_words = None         # ((page, word), (page, word))
        self.sel = None                # selected object
        self._press = self._drag = self._mode = None
        self._stroke = []
        self._hover = None
        self.editor = None
        self._edit = None
        self._render_timer = QTimer(self, interval=0, singleShot=True, timeout=self._render_next)
        # Owned by the view: a free-standing timer could fire after the tab was closed and corrupt memory.
        self.fit_timer = QTimer(self, interval=0, singleShot=True, timeout=self.apply_fit)
        self._tile_timer = QTimer(self, interval=140, singleShot=True, timeout=self._render_tile)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFrameShape(QAbstractScrollArea.NoFrame)
        doc.listeners.append(self._changed)
        self.relayout()

    # ---- geometry --------------------------------------------------------
    @property
    def scale(self):
        return self.zoom * 96 / 72

    def relayout(self):
        # per page: top, width, height, rotation matrix, its inverse, left (top and left in pixels)
        self.geo = []
        for page in self.doc.doc:
            r = page.rect
            self.geo.append([0, r.width, r.height, mu.Matrix(page.rotation_matrix), mu.Matrix(page.derotation_matrix), 0])
        self._bars()

    def row(self, p):
        """The pages shown side by side with page p."""
        first = p - p % self.columns
        return range(first, min(first + self.columns, len(self.geo)))

    def set_layout(self, continuous, columns):
        """Scroll through all pages or show one row at a time, with one or two pages side by side."""
        self.commit_editor()
        page, self.continuous, self.columns = self.current, continuous, columns
        self._tile = None
        self._bars()
        if self.fit:
            self.apply_fit()
        self.goto(page, record=False)

    def _bars(self):
        s, y = self.scale, GAP
        rows = [self.row(p) for p in range(0, len(self.geo), self.columns)]
        if not self.continuous:
            rows = [self.row(self.current)]

        def width(row):
            return sum(round(self.geo[p][1] * s) for p in row) + GAP * (len(row) - 1)
        # A last odd page keeps its place on the left, as in a book.
        whole = max((width(r) for r in rows), default=1)
        self.span = whole + 2 * GAP
        for r in rows:
            full = width(r) if len(r) == self.columns else width(r) * 2 + GAP
            x = GAP + max(whole - full, 0) / 2
            for p in r:
                self.geo[p][0], self.geo[p][5] = y, x
                x += round(self.geo[p][1] * s) + GAP
            y += max(round(self.geo[p][2] * s) for p in r) + GAP
        vp = self.viewport()
        for bar, total, page in ((self.verticalScrollBar(), y, vp.height()),
                                 (self.horizontalScrollBar(), int(self.span), vp.width())):
            bar.setPageStep(page)
            bar.setSingleStep(48)
            bar.setRange(0, max(0, total - page))
        self.viewport().update()

    def page_rect(self, p):
        """Where page p is drawn, in viewport pixels."""
        top, w, h, _, _, left = self.geo[p]
        s, vw = self.scale, self.viewport().width()
        x = left + ((vw - self.span) / 2 if self.span <= vw else -self.horizontalScrollBar().value())
        return QRectF(round(x), top - self.verticalScrollBar().value(), round(w * s), round(h * s))

    def visible(self):
        if not self.continuous:
            return list(self.row(self.current)) if self.geo else []
        h = self.viewport().height()
        out = []
        top = self.verticalScrollBar().value()
        for p, g in enumerate(self.geo):
            if g[0] > top + h:
                break
            if g[0] + g[2] * self.scale >= top:
                out.append(p)
        return out

    def to_page(self, pos, p=None):
        """(page, unrotated point) under a viewport position. With p, clamp to that page."""
        pages = [p] if p is not None else self.visible()
        for q in pages:
            r = self.page_rect(q)
            if p is not None or r.contains(QPointF(pos)):
                x = min(max((pos.x() - r.x()) / self.scale, 0), self.geo[q][1])
                y = min(max((pos.y() - r.y()) / self.scale, 0), self.geo[q][2])
                return q, mu.Point(x, y) * self.geo[q][4]
        return None, None

    def to_view(self, p, rect):
        r = mu.Rect(rect) * self.geo[p][3]
        o, s = self.page_rect(p), self.scale
        return QRectF(o.x() + r.x0 * s, o.y() + r.y0 * s, r.width * s, r.height * s)

    # ---- navigation and zoom ---------------------------------------------
    def goto(self, p, rect=None, record=True):
        """Show page p, or a place on it. A jump to another page can be undone with view_back."""
        p = min(max(p, 0), len(self.geo) - 1)
        if record and p != self.current:
            self.back = (self.back + [self._place()])[-100:]
            self.forward = []
            self.historyChanged.emit()
        self._show(p)
        y = self.geo[p][0] - GAP // 2 if self.continuous else 0
        if rect is not None:
            r = mu.Rect(rect) * self.geo[p][3]
            y = self.geo[p][0] + r.y0 * self.scale - self.viewport().height() / 3
        self.verticalScrollBar().setValue(int(y))
        self._scrolled()
        if p != self.current and p in self.visible():  # near the end, several pages share the last position
            self.current = p
            self.pageChanged.emit(p)

    def _show(self, p):
        """Make p the current page; needed first when only one row is laid out."""
        if p != self.current:
            other_row = p not in self.row(self.current)
            self.current = p
            if not self.continuous and other_row:
                self._tile = None
                self.commit_editor()
                self._bars()
            self.pageChanged.emit(p)

    def _place(self):
        top = (self.verticalScrollBar().value() - self.geo[self.current][0]) / self.scale
        return self.current, top, self.zoom, self.fit

    def _travel(self, src, dst):
        if src:
            dst.append(self._place())
            page, top, zoom, fit = src.pop()
            page = min(page, len(self.geo) - 1)
            self.set_zoom(zoom, fit=fit)
            self._show(page)
            self.verticalScrollBar().setValue(round(self.geo[page][0] + top * self.scale))
            self._scrolled()
            self.historyChanged.emit()

    def view_back(self):
        self._travel(self.back, self.forward)

    def view_forward(self):
        self._travel(self.forward, self.back)

    def step(self, direction, at_end=False):
        """Next or previous page, or pair of pages. False at the first or last one."""
        row = self.row(self.current)
        p = row[-1] + 1 if direction > 0 else row[0] - 1
        if not 0 <= p < len(self.geo):
            return False
        self.goto(self.row(p)[0], record=False)
        if at_end:
            self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
        return True

    def set_zoom(self, zoom, anchor=None, fit=None):
        zoom = min(max(zoom, 0.1), 16)
        self.fit = fit
        anchor = anchor or QPoint(self.viewport().width() // 2, self.viewport().height() // 3)
        p, pt = self.to_page(anchor)
        if p is None and self.geo:
            p, pt = self.to_page(anchor, self.current)
        self.zoom = zoom
        self._bars()
        if p is not None and p < len(self.geo):
            v = pt * self.geo[p][3] * self.scale
            r = self.page_rect(p)
            self.verticalScrollBar().setValue(round(self.verticalScrollBar().value() + r.y() + v.y - anchor.y()))
            self.horizontalScrollBar().setValue(round(self.horizontalScrollBar().value() + r.x() + v.x - anchor.x()))
        self._tile = None
        self._place_editor()
        self.zoomChanged.emit(zoom)
        self._scrolled()

    def apply_fit(self):
        if not self.fit or not self.geo:
            return
        row = self.row(min(self.current, len(self.geo) - 1))
        w, h = sum(self.geo[p][1] for p in row), max(self.geo[p][2] for p in row)
        if len(row) < self.columns:
            w *= 2
        vw, vh = self.viewport().width() - (self.columns + 1) * GAP, self.viewport().height() - 2 * GAP
        z = vw / w if self.fit == "width" else min(vw / w, vh / h)
        page, at_top = self.current, self.verticalScrollBar().value() == 0
        self.set_zoom(z * 72 / 96, fit=self.fit)
        if at_top:
            self.verticalScrollBar().setValue(0)
        if self.fit == "page":
            self.goto(page, record=False)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.apply_fit() if self.fit else self._bars()

    def scrollContentsBy(self, dx, dy):
        self._scrolled()

    def _scrolled(self):
        self._place_editor()
        self._tile_timer.start()
        top, height = self.verticalScrollBar().value(), self.viewport().height()
        cur = 0
        for p in self.visible():  # the first page that is mostly in view, or fills half of the window
            start, size = self.geo[p][0], self.geo[p][2] * self.scale
            cur = p
            if min(start + size, top + height) - max(start, top) >= min(size, height) / 2:
                break
        cur = self.current if not self.continuous or self.current in self.row(cur) else self.row(cur)[0]
        if cur != self.current:
            self.current = cur
            self.pageChanged.emit(cur)
        self.viewport().update()

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.set_zoom(self.zoom * 1.0015 ** e.angleDelta().y(), e.position().toPoint())
            e.accept()
        elif not self.continuous and self._turn(-e.angleDelta().y()):
            e.accept()
        else:
            super().wheelEvent(e)

    def _turn(self, direction):
        """With one row at a time, scrolling past its end shows the next one."""
        bar = self.verticalScrollBar()
        if direction > 0 and bar.value() >= bar.maximum():
            return self.step(1)
        if direction < 0 and bar.value() <= bar.minimum():
            return self.step(-1, at_end=True)
        return False

    # ---- rendering -------------------------------------------------------
    def _target_scale(self, p):
        s = self.scale * self.devicePixelRatioF()
        area = self.geo[p][1] * self.geo[p][2] * s * s
        return s if area <= MAX_PIXELS else s * (MAX_PIXELS / area) ** 0.5

    def _pixmap(self, p, scale, clip=None):
        try:
            pm = self.doc.page(p).get_pixmap(matrix=mu.Matrix(scale, scale), clip=clip, alpha=False)
            img = to_image(pm)
        except Exception:  # an unreadable page must not stop the others from showing
            img = QImage(8, 8, QImage.Format_RGB888)
            img.fill(QColor("#f3d6d6"))
        if self.invert:
            img.invertPixels()
        return QPixmap.fromImage(img)

    def _render_next(self):
        vis = self.visible()
        want = vis + [p for p in ((vis[-1] + 1, vis[0] - 1) if vis else ()) if 0 <= p < len(self.geo)]
        for p in want:
            s = self._target_scale(p)
            c = self._cache.get(p)
            if c is None or c[2] or abs(c[0] - s) > 1e-6:
                self._cache[p] = [s, self._pixmap(p, s), False]
                self._cache.move_to_end(p)
                used = sum(v[1].width() * v[1].height() * 4 for v in self._cache.values())
                for q in list(self._cache):
                    if used <= CACHE_BYTES:
                        break
                    if q not in want:
                        v = self._cache.pop(q)
                        used -= v[1].width() * v[1].height() * 4
                self.viewport().update()
                self._render_timer.start()
                return

    def _render_tile(self):
        """At high zoom, render the visible part of the page sharply."""
        self._tile = None
        s = self.scale * self.devicePixelRatioF()
        for p in self.visible():
            if self._target_scale(p) < s - 1e-6:
                r = self.page_rect(p)
                v = r.intersected(QRectF(self.viewport().rect()))
                if v.height() < self.viewport().height() * 0.3:
                    continue
                k = 1 / self.scale
                clip = mu.Rect((v.x() - r.x()) * k, (v.y() - r.y()) * k, (v.right() - r.x()) * k, (v.bottom() - r.y()) * k)
                self._tile = (p, clip, self._pixmap(p, s, clip))
                self.viewport().update()
                return

    def _changed(self, pages):
        self._items.clear()
        self.sel = self._hover = self._sel_words = self._tile = None
        for p in (list(self._cache) if pages is None else pages):
            if p in self._cache:
                self._cache[p][2] = True
        if pages is None:
            for p in [p for p in self._cache if p >= len(self.doc)]:
                del self._cache[p]
            self.hits, self.hit = [], -1
            self.current = max(min(self.current, len(self.doc) - 1), 0)
            self.relayout()
            self._scrolled()
        self._tile_timer.start()
        self.viewport().update()

    def set_invert(self, on):
        self.invert = on
        self._cache.clear()
        self._tile = None
        self._tile_timer.start()
        self.viewport().update()

    def paintEvent(self, _):
        qp = QPainter(self.viewport())
        qp.setRenderHint(QPainter.SmoothPixmapTransform)
        qp.fillRect(self.viewport().rect(), self.canvas)
        todo = False
        for p in self.visible():
            r = self.page_rect(p)
            qp.fillRect(r.translated(0, 2).adjusted(-1, -1, 1, 1), QColor(0, 0, 0, 40))
            c = self._cache.get(p)
            if c:
                self._cache.move_to_end(p)
                qp.drawPixmap(r, c[1], QRectF(c[1].rect()))
            else:
                qp.fillRect(r, QColor("#111") if self.invert else Qt.white)
            todo |= c is None or c[2] or abs(c[0] - self._target_scale(p)) > 1e-6
            if self._tile and self._tile[0] == p:
                clip, s = self._tile[1], self.scale
                qp.drawPixmap(QRectF(r.x() + clip.x0 * s, r.y() + clip.y0 * s, clip.width * s, clip.height * s),
                              self._tile[2], QRectF(self._tile[2].rect()))
            self._overlay(qp, p)
        if todo:
            self._render_timer.start()

    def _overlay(self, qp, p):
        for i, (q, rect) in enumerate(self.hits):
            if q == p:
                qp.fillRect(self.to_view(p, rect), QColor(255, 120, 0, 130) if i == self.hit else QColor(255, 210, 0, 90))
        for q, rects in self.selected_rects().items():
            if q == p:
                for r in rects:
                    qp.fillRect(self.to_view(p, r), QColor(40, 110, 240, 80))
        pen = QPen(self.accent, 1.4)
        if self._hover and self._hover[0] == p and not self.editor:
            qp.setPen(QPen(self.accent, 1, Qt.DashLine))
            qp.drawRect(self.to_view(p, self._hover[1]).adjusted(-2, -1, 2, 1))
        if self.sel and self.sel["page"] == p:
            r = self.to_view(p, self.sel["rect"])
            if self._mode in ("move", "resize") and self._drag:
                r = self._dragged(r)
            qp.setPen(pen)
            qp.setBrush(Qt.NoBrush)
            qp.drawRect(r)
            if self.sel["kind"] == "image":
                qp.setBrush(Qt.white)
                for h in self._handles(r):
                    qp.drawRect(h)
        if self._mode == "rubber" and self._press[0] == p and self._drag:
            a, b = QPointF(self._press[2]), QPointF(self._drag)
            qp.setPen(pen)
            qp.setBrush(Qt.NoBrush)
            if self.tool in ("line", "arrow"):
                qp.drawLine(a, b)
            elif self.tool == "ellipse":
                qp.drawEllipse(QRectF(a, b).normalized())
            else:
                if self.tool == "redact":
                    qp.setBrush(QColor(0, 0, 0, 120))
                qp.drawRect(QRectF(a, b).normalized())
        if self._mode == "ink" and self._press[0] == p:
            qp.setRenderHint(QPainter.Antialiasing)
            qp.setPen(QPen(QColor.fromRgbF(*self.colors["ink"]), self.width_pt * self.scale, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            qp.drawPolyline([QPointF(x) for x in self._stroke])

    @staticmethod
    def _handles(r):
        return [QRectF(x - 4, y - 4, 8, 8) for x, y in ((r.left(), r.top()), (r.right(), r.top()),
                                                        (r.right(), r.bottom()), (r.left(), r.bottom()))]

    def _dragged(self, r):
        d = QPointF(self._drag) - QPointF(self._press[2])
        if self._mode == "move":
            return r.translated(d)
        i = self._corner
        fixed = [r.bottomRight(), r.bottomLeft(), r.topLeft(), r.topRight()][i]
        moving = [r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft()][i] + d
        w, h = max(abs(moving.x() - fixed.x()), 6), max(abs(moving.y() - fixed.y()), 6)
        if not QGuiApplication.keyboardModifiers() & Qt.ShiftModifier:  # Shift stretches freely
            k = max(w / r.width(), h / r.height())
            w, h = r.width() * k, r.height() * k
        x = fixed.x() - w if i in (0, 3) else fixed.x()
        y = fixed.y() - h if i in (0, 1) else fixed.y()
        return QRectF(x, y, w, h)

    def _view_to_rect(self, p, q):
        a = self.to_page_free(p, q.topLeft())
        return mu.Rect(a, self.to_page_free(p, q.bottomRight())).normalize()

    def to_page_free(self, p, pos):
        r = self.page_rect(p)
        return mu.Point((pos.x() - r.x()) / self.scale, (pos.y() - r.y()) / self.scale) * self.geo[p][4]

    # ---- cached page content ---------------------------------------------
    def items(self, kind, p):
        key = (kind, p, self.paragraphs)
        if key not in self._items:
            d = self.doc
            self._items[key] = {"text": lambda: d.text_items(p, self.paragraphs), "image": lambda: d.images(p),
                                "words": lambda: d.words(p), "annot": lambda: d.annots(p),
                                "widget": lambda: d.widgets(p), "link": lambda: d.page(p).get_links()}[kind]()
        return self._items[key]

    def _at(self, kind, p, pt):
        best = None
        for it in self.items(kind, p):
            r = mu.Rect(it[2] if kind == "annot" else it["from"] if kind == "link" else it.rect)
            if pt in r + (-2, -2, 2, 2) and (best is None or abs(r) <= best[0]):
                best = (abs(r), it)
        return best and best[1]

    # ---- text selection --------------------------------------------------
    def _word_at(self, p, pt):
        best, dist = None, 1e18
        for i, w in enumerate(self.items("words", p)):
            dx = max(w[0] - pt.x, 0, pt.x - w[2])
            dy = max(w[1] - pt.y, 0, pt.y - w[3])
            d = dx * dx + 9 * dy * dy
            if d < dist:
                best, dist = i, d
        return best, dist

    def _selected(self):
        """{page: [words]}"""
        if not self._sel_words:
            return {}
        a, b = sorted(self._sel_words)
        out = {}
        for p in range(a[0], b[0] + 1):
            words = self.items("words", p)
            lo = a[1] if p == a[0] else 0
            hi = b[1] if p == b[0] else len(words) - 1
            if words[lo:hi + 1]:
                out[p] = words[lo:hi + 1]
        return out

    def selected_rects(self):
        out = {}
        for p, words in self._selected().items():
            lines = OrderedDict()
            for w in words:
                key = (w[5], w[6])
                lines[key] = lines[key] | mu.Rect(w[:4]) if key in lines else mu.Rect(w[:4])
            out[p] = list(lines.values())
        return out

    def selected_text(self):
        out, last = "", None
        for p, words in self._selected().items():
            for w in words:
                key = (p, w[5], w[6])
                out += "" if last is None else " " if key == last else "\n"
                out += w[4]
                last = key
        return out

    def copy(self):
        text = self.selected_text()
        if text:
            if not self.doc.allows(COPY):
                self.failed.emit("The author does not allow copying from this PDF.")
            else:
                QGuiApplication.clipboard().setText(text)

    def select_all(self):
        last = len(self.geo) - 1
        self._sel_words = ((0, 0), (last, max(len(self.items("words", last)) - 1, 0)))
        self.viewport().update()

    def markup_selection(self, kind):
        rects = self.selected_rects()
        self._sel_words = None
        for p, r in rects.items():
            self._try(self.doc.add_markup, kind, p, r, self.colors[kind])

    def redact_selection(self):
        self._try(self.doc.mark_redactions, self.selected_rects())

    def _try(self, f, *args, **kw):
        try:
            return f(*args, **kw)
        except PdfError as e:
            self.failed.emit(str(e))

    # ---- tools -----------------------------------------------------------
    def set_tool(self, tool):
        self.commit_editor()
        self.tool = tool
        self.sel = self._hover = None
        if tool not in ("select",) + MARKUPS:
            self._sel_words = None
        shape = {"hand": Qt.OpenHandCursor, "add_text": Qt.IBeamCursor}.get(
            tool, Qt.CrossCursor if tool in RUBBER + ("ink", "note") else Qt.ArrowCursor)
        self.viewport().setCursor(QCursor(shape))
        self.toolChanged.emit(tool)
        self.viewport().update()

    def mousePressEvent(self, e):
        self.setFocus()
        pos = e.position().toPoint()
        if e.button() == Qt.MiddleButton or (e.button() == Qt.LeftButton and self.tool == "hand"):
            self._mode, self._press = "pan", (None, None, pos)
            self.viewport().setCursor(Qt.ClosedHandCursor)
            return
        if e.button() != Qt.LeftButton:
            return
        was_editing = self.editor is not None
        self.commit_editor()
        p, pt = self.to_page(pos)
        self._drag, self._mode = None, None
        self._press = (p, pt, pos)
        if p is None:
            self.sel = self._sel_words = None
            self.viewport().update()
            return
        t = self.tool
        if t in RUBBER:
            self._mode = "rubber"
        elif t == "ink":
            self._mode, self._stroke = "ink", [pos]
        elif t == "note":
            text, ok = QInputDialog.getMultiLineText(self, "Note", "Note text:")
            if ok and text.strip():
                self._try(self.doc.add_note, p, pt, text)
        elif t == "add_text":
            if not was_editing:
                self._open_editor("add", p, mu.Rect(pt, pt + (200, 20)), "", True, self.style_now)
        elif t == "edit_text":
            it = self._at("text", p, pt)
            self.sel = it and {"kind": "text", "page": p, "rect": it.rect, "item": it}
            self._mode = it and "move"
        elif t == "image":
            if self.sel and self.sel["kind"] == "image" and self.sel["page"] == p:
                for i, h in enumerate(self._handles(self.to_view(p, self.sel["rect"]))):
                    if h.adjusted(-3, -3, 3, 3).contains(QPointF(pos)):
                        self._mode, self._corner = "resize", i
                        return
            it = self._at("image", p, pt)
            self.sel = it and {"kind": "image", "page": p, "rect": it.rect, "item": it}
            self._mode = it and "move"
        else:
            self._press_select(p, pt)
        self.viewport().update()

    def _press_select(self, p, pt):
        self.sel = self._sel_words = None
        if self.tool == "select":
            w = self._at("widget", p, pt)
            if w:
                self._mode = "widget"
                return
            a = self._at("annot", p, pt)
            if a and self.doc.movable(a[1]):
                self.sel = {"kind": "annot", "page": p, "rect": a[2], "item": a}
                self._mode = "move"
                return
        i, _ = self._word_at(p, pt)
        self._mode = "words"
        self._anchor = None if i is None else (p, i)

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        if self._mode == "pan":
            d = pos - self._press[2]
            self._press = (None, None, pos)
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - d.y())
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - d.x())
            return
        if self._mode and e.buttons() & Qt.LeftButton:
            if self._drag is None and (pos - self._press[2]).manhattanLength() < 4:
                return
            self._drag = pos
            if self._mode == "ink":
                self._stroke.append(pos)
            elif self._mode == "words" and self._anchor:
                p, pt = self.to_page(pos)
                if p is not None:
                    i, _ = self._word_at(p, pt)
                    if i is not None:
                        self._sel_words = (self._anchor, (p, i))
            self.viewport().update()
            return
        self._hover_at(pos)

    def _hover_at(self, pos):
        p, pt = self.to_page(pos)
        hover, cursor, tip = None, None, ""
        if p is not None and self.tool in ("edit_text", "image"):
            it = self._at("text" if self.tool == "edit_text" else "image", p, pt)
            hover = it and (p, it.rect)
            cursor = Qt.IBeamCursor if it and self.tool == "edit_text" else Qt.SizeAllCursor if it else Qt.ArrowCursor
        elif self.tool in ("select",) + MARKUPS:
            cursor = Qt.ArrowCursor
            if p is not None:
                a = self._at("annot", p, pt)
                tip = a[3] if a else ""
                if self.tool == "select" and (self._at("widget", p, pt) or self._at("link", p, pt)):
                    cursor = Qt.PointingHandCursor
                elif self._word_at(p, pt)[1] < 1:
                    cursor = Qt.IBeamCursor
        if cursor is not None:
            self.viewport().setCursor(cursor)
        if tip:
            QToolTip.showText(self.viewport().mapToGlobal(pos), tip, self.viewport())
        else:
            QToolTip.hideText()
        if hover != self._hover:
            self._hover = hover
            self.viewport().update()

    def mouseReleaseEvent(self, e):
        mode, press, drag = self._mode, self._press, self._drag
        if mode == "pan":
            self._mode = None
            self.viewport().setCursor(Qt.OpenHandCursor if self.tool == "hand" else Qt.ArrowCursor)
            return
        if e.button() != Qt.LeftButton or not mode:
            return
        p = press[0]
        if mode == "rubber":
            self._finish_rubber(p, press[2], drag)
        elif mode == "ink":
            pts = [self.to_page_free(p, q) for q in self._stroke]
            self._try(self.doc.add_ink, p, [pts], self.colors["ink"], self.width_pt)
        elif mode in ("move", "resize"):
            self._finish_move(p, mode, drag)
        elif mode == "widget":
            self._click_widget(p, press[1], press[2])
        elif mode == "words":
            if self.tool in MARKUPS:
                self.markup_selection(self.tool)
            elif not drag:
                self._click(p, press[1])
        self._mode = self._drag = None
        self.viewport().update()

    def _finish_rubber(self, p, start, end):
        t = self.tool
        if end is None:
            if t not in ("stamp", "place"):
                return
            w, h = (170, 50) if t == "stamp" else self._payload_size()
            v = QRectF(start.x(), start.y(), w * self.scale, h * self.scale)
            v.translate(-v.width() / 2, -v.height() / 2)
            pr = self.page_rect(p)
            v.moveLeft(max(pr.left(), min(v.left(), pr.right() - v.width())))
            v.moveTop(max(pr.top(), min(v.top(), pr.bottom() - v.height())))
        else:
            v = QRectF(QPointF(start), QPointF(end)).normalized()
        a, b = self.to_page_free(p, QPointF(start)), self.to_page_free(p, QPointF(end or start))
        rect = self._view_to_rect(p, v)
        self._mode = None
        if t in ("line", "arrow"):
            self._try(self.doc.add_shape, t, p, a, b, self.colors["shape"], self.width_pt)
        elif rect.width < 3 or rect.height < 3:
            return
        elif t in SHAPES:
            self._try(self.doc.add_shape, t, p, rect.tl, rect.br, self.colors["shape"], self.width_pt,
                      self.colors["shape"] if self.filled else None)
        elif t == "redact":
            self._try(self.doc.mark_redactions, {p: [rect]})
        elif t == "stamp":
            self._try(self.doc.add_stamp, p, rect, self.stamp)
        elif t == "place" and self.payload:
            self._try(self.doc.add_image, p, rect, self.payload, self.payload_name)
            self.set_tool("image")
        elif t == "crop":
            self.cropChosen.emit(p, rect)

    def _payload_size(self):
        img = QImage.fromData(self.payload)
        w = 160 if self.payload_name == "Add signature" else min(img.width() * 72 / 96, 300)
        return w, w * img.height() / max(img.width(), 1)

    def _finish_move(self, p, mode, drag):
        s = self.sel
        if not drag:
            if s["kind"] == "text":
                it = s["item"]
                self.sel = None
                self._open_editor("text", p, it.rect, it.text, bool(it.lines), it.style, it)
            return
        old = self.to_view(p, s["rect"])
        new = self._view_to_rect(p, self._dragged(old))
        self._mode = None
        dx, dy = new.x0 - s["rect"].x0, new.y0 - s["rect"].y0
        if s["kind"] == "text":
            self._try(self.doc.move_text, s["item"], dx, dy)
        elif s["kind"] == "annot":
            self._try(self.doc.move_annot, p, s["item"][0], dx, dy)
        else:
            self._try(self.doc.place_image, s["item"], new)

    def _click(self, p, pt):
        link = self._at("link", p, pt)
        if link:
            if link["kind"] == mu.LINK_URI:
                self.linkClicked.emit(link["uri"])
            elif link.get("page", -1) >= 0:
                self.goto(link["page"])
            return
        a = self._at("annot", p, pt)
        if a:
            self.sel = {"kind": "annot", "page": p, "rect": a[2], "item": a}

    def mouseDoubleClickEvent(self, e):
        p, pt = self.to_page(e.position().toPoint())
        if p is None or self.tool != "select":
            return self.mousePressEvent(e)
        a = self._at("annot", p, pt)
        if a and a[1] == "Text":
            text, ok = QInputDialog.getMultiLineText(self, "Note", "Note text:", a[3])
            if ok:
                self._try(self.doc.set_note, p, a[0], text)
            return
        i, d = self._word_at(p, pt)
        if i is not None and d < 4:
            self._sel_words = ((p, i), (p, i))
            self._mode = None
            self.viewport().update()

    def keyPressEvent(self, e):
        ctrl = e.modifiers() & Qt.ControlModifier
        bar = self.verticalScrollBar()
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_selected()
        elif ctrl and e.key() == Qt.Key_C:
            self.copy()
        elif ctrl and e.key() == Qt.Key_A:
            self.select_all()
        elif e.key() == Qt.Key_Escape:
            busy = self.tool not in ("select", "hand") or self.sel or self._sel_words
            self._sel_words = None
            self.set_tool("select")
            if not busy:
                self.escaped.emit()
        elif e.key() == Qt.Key_Home:
            self.goto(0)
            bar.setValue(0)
        elif e.key() == Qt.Key_End:
            self.goto(len(self.geo) - 1)
            bar.setValue(bar.maximum())
        elif e.key() in (Qt.Key_PageDown, Qt.Key_Space, Qt.Key_PageUp):
            way = -1 if e.key() == Qt.Key_PageUp else 1
            if self.continuous or not self._turn(way):
                bar.setValue(bar.value() + way * int(bar.pageStep() * 0.9))
        else:
            super().keyPressEvent(e)

    def delete_selected(self):
        s = self.sel
        if not s:
            return
        if s["kind"] == "annot":
            self._try(self.doc.delete_annot, s["page"], s["item"][0])
        elif s["kind"] == "image":
            self._try(self.doc.delete_image, s["item"])
        else:
            self._try(self.doc.edit_text, s["item"], "")

    def contextMenuEvent(self, e):
        p, pt = self.to_page(e.pos())
        if p is None or self.editor:
            return
        menu = QMenu(self)
        if self._sel_words:
            menu.addAction("Copy", self.copy)
            menu.addSeparator()
            for kind in MARKUPS:
                menu.addAction(kind.capitalize(), lambda k=kind: self.markup_selection(k))
            menu.addSeparator()
            menu.addAction("Mark for redaction", self.redact_selection)
        kind = {"edit_text": "text", "image": "image"}.get(self.tool, "annot")
        it = self._at(kind, p, pt)
        if it is not None:
            self.sel = {"kind": kind, "page": p, "rect": it[2] if kind == "annot" else it.rect, "item": it}
            menu.addAction({"text": "Delete text", "image": "Delete image", "annot": "Delete comment"}[kind],
                           self.delete_selected)
        self.viewport().update()
        if not menu.isEmpty():
            menu.exec(e.globalPos())

    # ---- form fields -----------------------------------------------------
    def _click_widget(self, p, pt, pos):
        w = self._at("widget", p, pt)
        if not w or (w.field_flags or 0) & 1:
            return
        t = w.field_type
        if t == mu.PDF_WIDGET_TYPE_CHECKBOX:
            self._try(self.doc.set_field, p, w.xref, w.field_value in (False, None, "", "Off"))
        elif t == mu.PDF_WIDGET_TYPE_RADIOBUTTON:
            self._try(self.doc.set_field, p, w.xref, True)
        elif t in (mu.PDF_WIDGET_TYPE_COMBOBOX, mu.PDF_WIDGET_TYPE_LISTBOX):
            menu = QMenu(self)
            for c in w.choice_values or ():
                value, label = (c[0], c[1]) if isinstance(c, (tuple, list)) else (c, c)
                menu.addAction(label, lambda v=value: self._try(self.doc.set_field, p, w.xref, v))
            if not menu.isEmpty():
                menu.exec(self.viewport().mapToGlobal(pos))
        elif t == mu.PDF_WIDGET_TYPE_TEXT:
            multi = bool((w.field_flags or 0) & 4096)
            self._open_editor("field", p, w.rect, w.field_value or "", multi,
                              Style("Arial", w.text_fontsize or min(12, w.rect.height * 0.7)), w)

    # ---- inline editor ---------------------------------------------------
    def _open_editor(self, kind, p, rect, text, multiline, style, target=None):
        ed = InlineEditor(self.viewport(), multiline)
        self.editor = ed
        self._edit = {"kind": kind, "page": p, "rect": mu.Rect(rect), "target": target, "text": text, "style": style}
        self.style_touched = False
        ed.setPlainText(text)
        ed.selectAll()
        ed.textChanged.connect(self._place_editor)
        ed.done.connect(lambda ok: self.commit_editor() if ok else self.cancel_editor())
        if kind != "field":
            self.style_now = style
            self.styleShown.emit(style)
        self._place_editor()
        ed.show()
        ed.setFocus()

    def set_style(self, style):
        self.style_now = style
        self.style_touched = True
        if self.editor and self._edit["kind"] != "field":
            self._edit["style"] = style
            self._place_editor()

    def _place_editor(self):
        if not self.editor:
            return
        ed, info = self.editor, self._edit
        st = info["style"]
        f = QFont(st.family)
        f.setPixelSize(max(int(st.size * self.scale), 6))
        f.setBold(st.bold)
        f.setItalic(st.italic)
        if ed.font() != f:
            ed.setFont(f)
        c = QColor.fromRgbF(*st.color).name()
        css = f"#inlineEditor{{background:#fffef4;color:{c};border:1px solid {self.accent.name()};}}"
        if ed.styleSheet() != css:
            ed.setStyleSheet(css)
        r = self.to_view(info["page"], info["rect"])
        fm = ed.fontMetrics()
        lines = ed.toPlainText().split("\n")
        w = max(r.width() + 8, 60)
        if not ed.multiline or info["kind"] == "add":
            w = max(w, max(fm.horizontalAdvance(t) for t in lines) + 24)
        count = len(lines)
        if ed.multiline and info["kind"] != "add":
            count = sum(max(1, -(-fm.horizontalAdvance(t) // max(int(w) - 10, 1))) for t in lines)
        h = max(r.height() + 4, count * fm.lineSpacing() + 8)
        ed.setGeometry(int(r.x()) - 3, int(r.y()) - 2, int(w), int(h))

    def cancel_editor(self):
        if self.editor:
            ed, self.editor, self._edit = self.editor, None, None
            ed.hide()
            ed.deleteLater()
            self.setFocus()
            self.viewport().update()

    def commit_editor(self):
        if not self.editor:
            return
        text, info, touched = self.editor.toPlainText(), self._edit, self.style_touched
        self.cancel_editor()
        kind, p = info["kind"], info["page"]
        if kind == "add":
            self._try(self.doc.add_text, p, info["rect"].tl, text, info["style"])
        elif kind == "text":
            self._try(self.doc.edit_text, info["target"], text, info["style"] if touched else None)
        elif text != info["text"]:
            self._try(self.doc.set_field, p, info["target"].xref, text)
