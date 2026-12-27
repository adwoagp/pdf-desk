"""PdfDoc: every operation on a document, with undo and safe saving. No Qt here.

Coordinates are unrotated page points with the origin at the top left.
"""
import hashlib
import os
import statistics
import tempfile
import warnings
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

import pymupdf as mu

from . import content, fonts

warnings.filterwarnings("ignore", message="Annot.rect")
mu.TOOLS.mupdf_display_errors(False)
mu.TOOLS.mupdf_display_warnings(False)

UNDO_BUDGET = 600 * 1024 * 1024
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")
STAMPS = {"Approved": mu.STAMP_Approved, "Not approved": mu.STAMP_NotApproved, "Draft": mu.STAMP_Draft,
          "Final": mu.STAMP_Final, "Confidential": mu.STAMP_Confidential, "For comment": mu.STAMP_ForComment,
          "Expired": mu.STAMP_Expired, "Top secret": mu.STAMP_TopSecret}
MODIFY, COPY, PRINT = mu.PDF_PERM_MODIFY, mu.PDF_PERM_COPY, mu.PDF_PERM_PRINT
ANNOTATE, FORM, ASSEMBLE = mu.PDF_PERM_ANNOTATE, mu.PDF_PERM_FORM, mu.PDF_PERM_ASSEMBLE
_ERRORS = (RuntimeError, ValueError, mu.mupdf.FzErrorBase)
_TEXT_FLAGS = mu.TEXT_PRESERVE_WHITESPACE | mu.TEXT_MEDIABOX_CLIP
_MARKUP = {"highlight": "add_highlight_annot", "underline": "add_underline_annot",
           "strikeout": "add_strikeout_annot"}


class PdfError(Exception):
    """A problem to show to the user as is."""


class NeedPassword(PdfError):
    pass


@dataclass
class Style:
    family: str = "Arial"
    size: float = 12
    bold: bool = False
    italic: bool = False
    color: tuple = (0, 0, 0)


@dataclass
class TextItem:
    """A line of text, or a paragraph made of several lines."""
    page: int
    rect: mu.Rect
    text: str
    spans: list = field(default_factory=list)
    dir: tuple = (1, 0)
    lines: list = field(default_factory=list)  # only for paragraphs

    @property
    def style(self):
        first = self.lines[0] if self.lines else self
        s = max(first.spans, key=lambda s: len(s["text"]))
        family, bold, italic, _ = fonts.match(s["font"], s["flags"])
        return Style(family, round(s["size"], 2), bold, italic, _rgb(s["color"]))


@dataclass
class ImageItem:
    page: int
    index: int
    rect: mu.Rect


def _rgb(value):
    return tuple(((value >> s) & 255) / 255 for s in (16, 8, 0))


def _add(p, d, k):
    return mu.Point(p[0] + d[0] * k, p[1] + d[1] * k)


def parse_ranges(text, count):
    """'1-3, 5, 8-' -> [[0, 1, 2], [4], [7, ...]]"""
    out = []
    for part in text.replace(";", ",").split(","):
        a, dash, b = (x.strip() for x in part.partition("-"))
        try:
            lo = int(a) if a else 1
            hi = (int(b) if b else count) if dash else lo
        except ValueError:
            lo = hi = 0
        if not part.strip() or not 1 <= lo <= hi <= count:
            raise PdfError(f"“{part.strip()}” is not a page range. Use pages from 1 to {count}, for example 1-3, 5.")
        out.append(list(range(lo - 1, hi)))
    return out


def unique_path(path):
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = f"{stem} ({n}){ext}"
        n += 1
    return path


def write_atomic(path, data):
    """Write beside the target, then swap in, so a failure keeps the old file."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix="~pdfdesk", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise PdfError(f"Could not save “{os.path.basename(path)}”. It may be open in another program, "
                       f"or the folder may be read-only.") from e


class PdfDoc:
    def __init__(self, data=None, path=None, password=""):
        self.path = path
        self.title = None  # suggested file name while there is no path
        self._undo, self._redo = [], []
        self._state = self._saved = self._counter = 0
        self._fonts_added = False
        self.listeners = []  # called with a set of page numbers, or None for everything
        if data is None:
            self.doc = mu.open()
            self.doc.new_page()
            self._owner, self._password = True, ""
        else:
            self._load(data, password)

    # ---- opening ---------------------------------------------------------
    @classmethod
    def open(cls, path, password=""):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            raise PdfError(f"Could not open “{os.path.basename(path)}”: {e.strerror}.") from e
        if path.lower().endswith(IMAGE_TYPES):
            try:
                with mu.open(stream=data, filetype=os.path.splitext(path)[1][1:]) as img:
                    doc = cls(img.convert_to_pdf())
            except _ERRORS as e:
                raise PdfError(f"“{os.path.basename(path)}” is not a readable image.") from e
            doc._saved = -1
            return doc
        return cls(data, path, password)

    @classmethod
    def from_text(cls, text, title=None):
        """A4 pages with the text in a fixed-width font."""
        path = fonts.path_for("Consolas")
        font, size, margin, leading = fonts.load(path), 10, 56, 13
        doc = cls()
        page = doc.doc[0]
        y, width = margin, page.rect.width - 2 * margin
        for line in doc._wrap(text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4), font, size, width):
            while line or line == "":
                n = len(line)
                while font.text_length(line[:n], size) > width:  # a single word longer than the line
                    n -= max(1, n // 20)
                if y + leading > page.rect.height - margin:
                    page = doc.doc.new_page()
                    y = margin
                y += leading
                clean = "".join(c if c.isprintable() else " " for c in line[:n])
                doc._draw(page, mu.Point(margin, y), (1, 0), clean, font, {"fontfile": path}, size, (0, 0, 0), lenient=True)
                line = line[n:] or None
        doc.title, doc._saved = title, -1
        return doc

    def _load(self, data, password):
        try:
            doc = mu.open(stream=data, filetype="pdf")
        except _ERRORS as e:
            raise PdfError("This file is damaged or is not a PDF.") from e
        locked = doc.needs_pass  # reading this again after authenticating would drop the key
        level = doc.authenticate(password) if (locked or doc.metadata.get("encryption")) else 4
        if locked and not level:
            raise NeedPassword("This password is not correct." if password else "This PDF needs a password.")
        if doc.page_count == 0:
            raise PdfError("This PDF has no pages, or is too damaged to read.")
        self.doc, self._password = doc, password
        self._owner = bool(level & 4)

    @property
    def encrypted(self):
        return bool(self.doc.metadata and self.doc.metadata.get("encryption"))

    @property
    def is_owner(self):
        return not self.encrypted or self._owner

    def allows(self, *perms):
        return self.is_owner or any(self.doc.permissions & p for p in perms)

    def unlock(self, password):
        """Try the owner password to lift restrictions."""
        if self.doc.authenticate(password) & 4:
            self._owner, self._password = True, password
            return True
        self.doc.authenticate(self._password)
        return False

    def _require_copy(self):
        self._require(COPY)

    @staticmethod
    def matrix(k):
        return mu.Matrix(k, k)

    def _require(self, *perms):
        if not self.allows(*perms):
            raise PdfError("The author restricted this PDF. Unlock it with the owner password first "
                           "(Protect → Unlock).")

    @property
    def signed(self):
        return self.doc.get_sigflags() in (1, 3)

    # ---- undo ------------------------------------------------------------
    @property
    def dirty(self):
        return self._state != self._saved

    def _snapshot(self, name):
        data = self.doc.tobytes(encryption=mu.PDF_ENCRYPT_KEEP)
        return name, data, self._password, self._state, self._fonts_added

    def _restore(self, snap):
        _, data, password, self._state, self._fonts_added = snap
        self._load(data, password)

    @contextmanager
    def op(self, name, pages=None, need=(MODIFY,)):
        self._require(*need)
        snap = self._snapshot(name)
        try:
            yield self.doc
        except Exception as e:
            self._restore(snap)
            self._notify(None)
            if isinstance(e, PdfError):
                raise
            raise PdfError(f"{name} failed and was rolled back: {e}") from e
        self._undo.append(snap)
        while len(self._undo) > 2 and sum(len(s[1]) for s in self._undo) > UNDO_BUDGET:
            self._undo.pop(0)
        self._redo.clear()
        self._counter += 1
        self._state = self._counter
        self._notify(pages)

    def _notify(self, pages):
        for f in list(self.listeners):
            f(pages)

    undo_name = property(lambda self: self._undo[-1][0] if self._undo else None)
    redo_name = property(lambda self: self._redo[-1][0] if self._redo else None)

    def _step(self, src, dst):
        if src:
            snap = src.pop()
            dst.append(self._snapshot(snap[0]))
            self._restore(snap)
            self._notify(None)

    def undo(self):
        self._step(self._undo, self._redo)

    def redo(self):
        self._step(self._redo, self._undo)

    # ---- saving ----------------------------------------------------------
    def output(self):
        """Final bytes: unused objects dropped, new fonts reduced to used glyphs."""
        opts = dict(encryption=mu.PDF_ENCRYPT_KEEP, garbage=3, deflate=True)
        if self._fonts_added and len(self) <= 300:
            try:
                copy = mu.open(stream=self.doc.tobytes(encryption=mu.PDF_ENCRYPT_KEEP), filetype="pdf")
                if self.encrypted:
                    copy.authenticate(self._password)
                copy.subset_fonts()
                data = copy.tobytes(**opts)
                check = mu.open(stream=data, filetype="pdf")
                if self.encrypted:
                    check.authenticate(self._password)
                if all(a.get_text() == b.get_text() for a, b in zip(self.doc, check)):
                    return data
            except _ERRORS:
                pass
        return self.doc.tobytes(**opts)

    def save(self, path=None):
        path = path or self.path
        if not path:
            raise PdfError("Choose a file name first.")
        write_atomic(path, self.output())
        self.path, self._saved = path, self._state

    # ---- reading ---------------------------------------------------------
    def __len__(self):
        return self.doc.page_count

    def page(self, pno):
        return self.doc[pno]

    def toc(self):
        return self.doc.get_toc()

    def words(self, pno):
        return self.doc[pno].get_text("words", flags=_TEXT_FLAGS, sort=False)

    def search(self, pno, text):
        return self.doc[pno].search_for(text)

    def text(self, pages=None):
        self._require(COPY)
        return "\n\f\n".join(self.doc[p].get_text(sort=True) for p in (pages or range(len(self))))

    def text_items(self, pno, paragraphs=False):
        out = []
        for block in self.doc[pno].get_text("dict", flags=_TEXT_FLAGS)["blocks"]:
            lines = []
            for ln in block.get("lines", ()):
                spans = [s for s in ln["spans"] if s["text"]]
                while spans and not spans[-1]["text"].strip():
                    spans.pop()
                while spans and not spans[0]["text"].strip():
                    spans.pop(0)
                if spans:
                    rect = mu.Rect(spans[0]["bbox"])
                    for s in spans[1:]:
                        rect |= mu.Rect(s["bbox"])
                    lines.append(TextItem(pno, rect, "".join(s["text"] for s in spans), spans, tuple(ln["dir"])))
            if not paragraphs:
                out += lines
            elif lines:
                rect, text = mu.Rect(lines[0].rect), lines[0].text.rstrip()
                for ln in lines[1:]:
                    rect |= ln.rect
                    nxt = ln.text.strip()
                    if text.endswith("-") and nxt[:1].islower():
                        text = text[:-1] + nxt
                    else:
                        text += " " + nxt
                out.append(TextItem(pno, rect, text, lines[0].spans, lines[0].dir, lines))
        return out

    # ---- text editing ----------------------------------------------------
    def _strip_text(self, page, item_spans):
        """Remove exactly these spans; leave neighbours, marks, links and art alone."""
        marks = [mu.Rect(a.rect) for a in page.annots(types=[mu.PDF_ANNOT_REDACT])]
        for a in list(page.annots(types=[mu.PDF_ANNOT_REDACT])):
            page.delete_annot(a)
        links = page.get_links()
        for direction, s in item_spans:
            q = mu.recover_quad(direction, s)
            # A thin band through the middle of the glyphs. MuPDF drops every character the
            # band touches, so it must not reach into the lines above and below.
            def at(a, b, k):
                return mu.Point(a.x + (b.x - a.x) * k, a.y + (b.y - a.y) * k)
            width = abs(q.ur - q.ul) or 1
            e = min(0.05 * s["size"] / width, 0.2)
            tl, tr, bl, br = at(q.ul, q.ur, e), at(q.ul, q.ur, 1 - e), at(q.ll, q.lr, e), at(q.ll, q.lr, 1 - e)
            page.add_redact_annot(mu.Quad(at(tl, bl, .48), at(tr, br, .48), at(tl, bl, .6), at(tr, br, .6)),
                                  fill=False, cross_out=False)
        page.apply_redactions(images=mu.PDF_REDACT_IMAGE_NONE, graphics=mu.PDF_REDACT_LINE_ART_NONE,
                              text=mu.PDF_REDACT_TEXT_REMOVE)
        left = {(ln["kind"], tuple(ln["from"])) for ln in page.get_links()}
        for ln in links:
            if (ln["kind"], tuple(ln["from"])) not in left:
                page.insert_link(ln)
        for r in marks:
            self._mark(page, r)

    def _embedded(self, page, span):
        """The span's own font if it is embedded and trustworthy for re-use."""
        for xref, ext, _, base, *_ in page.get_fonts():
            if base.split("+")[-1] == span["font"] and ext not in ("n/a", ""):
                buf = self.doc.extract_font(xref)[3]
                if not buf:
                    continue
                try:
                    f = mu.Font(fontbuffer=buf)
                    want = span["bbox"][2] - span["bbox"][0]
                    got = f.text_length(span["text"], span["size"])
                    # Subset fonts can map characters to the wrong glyphs; matching widths rule that out.
                    if fonts.covers(f, span["text"]) and want and abs(got - want) / want < 0.03:
                        return f, buf
                except _ERRORS:
                    pass
        return None

    def _span_font(self, page, span, text, style=None):
        """Pick (Font, {'fontfile'|'fontbuffer'}) that can show text."""
        if style:
            path = fonts.path_for(style.family, style.bold, style.italic)
            return fonts.load(path), {"fontfile": path}
        family, bold, italic, exact = fonts.match(span["font"], span["flags"])
        path = fonts.path_for(family, bold, italic)
        if exact and fonts.covers(fonts.load(path), text):
            return fonts.load(path), {"fontfile": path}
        own = self._embedded(page, span)
        if own and fonts.covers(own[0], text):
            return own[0], {"fontbuffer": own[1]}
        return fonts.load(path), {"fontfile": path}

    def _draw(self, page, pos, direction, text, font, src, size, color, opacity=1, lenient=False, hidden=None):
        """Draw text from pos along direction; return the end position."""
        text = text.replace("\t", "    ").replace("\u00a0", " ")
        runs = []
        for c in text:
            f, s = font, src
            if not (c.isspace() or font.has_glyph(ord(c))):
                for p in fonts.fallback_paths():
                    if fonts.load(p).has_glyph(ord(c)):
                        f, s = fonts.load(p), {"fontfile": p}
                        break
                else:
                    if not lenient:
                        raise PdfError(f"No installed font can show the character “{c}”.")
                    c = "?"
            if runs and runs[-1][1] is f:
                runs[-1][0] += c
            else:
                runs.append([c, f, s])
        for run, f, s in runs:
            if run.strip():
                key = s.get("fontfile") or hashlib.md5(s["fontbuffer"]).hexdigest()
                name = "PD" + hashlib.md5(key.encode()).hexdigest()[:10]
                xref = page.insert_font(fontname=name, **s)
                kind, ref = self.doc.xref_get_key(xref, "ToUnicode")
                done = self.doc.__dict__.setdefault("_pd_mapped", set())
                if kind == "xref" and xref not in done:
                    done.add(xref)
                    self.doc.update_stream(int(ref.split()[0]), fonts.to_unicode(f))
                dx, dy = direction
                morph = None if abs(dy) < 1e-4 and dx > 0 else (pos, mu.Matrix(dx, -dy, dy, dx, 0, 0))
                if hidden:  # invisible text, stretched to the width of the word on the scan
                    morph = (pos, mu.Matrix(hidden, 0, 0, 1, 0, 0) * mu.Matrix(dx, -dy, dy, dx, 0, 0))
                page.insert_text(pos, run, fontname=name, fontsize=size, color=color, morph=morph,
                                 render_mode=3 if hidden else 0, fill_opacity=opacity, stroke_opacity=opacity)
                self._fonts_added = True
            pos = _add(pos, direction, f.text_length(run, size))
        return pos

    def _redraw_line(self, page, item, new, style=None, shift=(0, 0)):
        """Plan the runs for an edited line; returns (spans to strip, function that draws)."""
        old = item.text
        owner = [i for i, s in enumerate(item.spans) for _ in s["text"]]
        p = 0
        while p < min(len(old), len(new)) and old[p] == new[p]:
            p += 1
        e = 0
        while e < min(len(old), len(new)) - p and old[-1 - e] == new[-1 - e]:
            e += 1
        mid = owner[p - 1] if p else owner[0]
        styles = owner[:p] + [mid] * (len(new) - p - e) + (owner[len(old) - e:] if e else [])
        first = 0
        if not style and shift == (0, 0):  # spans before the first change can stay untouched
            first = owner[min(p, len(old) - 1)]
            if mid < first:
                first = mid
        runs = []
        for c, i in zip(new, styles):
            if i < first:
                continue
            if runs and runs[-1][1] == i:
                runs[-1][0] += c
            else:
                runs.append([c, i])
        plan = [(t, i, *self._span_font(page, item.spans[i], t, style)) for t, i in runs]
        ux, uy = item.dir

        def along(pt):
            return pt[0] * ux + pt[1] * uy

        def draw(pg):
            pos, prev = None, None
            for text, i, font, src in plan:
                s = item.spans[i]
                origin = _add(s["origin"], shift, 1)
                if pos is None:
                    pos = origin
                elif prev is not None:  # keep the original gap and baseline offset between spans
                    ps = item.spans[prev]
                    end = along(ps["origin"]) + self._width(ps, item.dir)
                    gap = along(s["origin"]) - end if i == prev + 1 else 0
                    pos = _add(pos, item.dir, gap if abs(gap) > 0.5 else 0)
                    pos = _add(origin, item.dir, along(pos) - along(origin))
                prev = i
                pos = self._draw(pg, pos, item.dir, text, font, src, style.size if style else s["size"],
                                 style.color if style else _rgb(s["color"]), s.get("alpha", 255) / 255)
        return [(item.dir, s) for s in item.spans[first:]], draw

    @staticmethod
    def _width(span, direction):
        q = mu.recover_quad(direction, span)
        return abs(q.ur - q.ul)

    def edit_text(self, item, new, style=None):
        """Replace a line or paragraph. An empty text deletes it."""
        new = new.replace("\r", "")
        if new == item.text and (style is None or style == item.style):
            return
        if style == item.style:
            style = None
        with self.op("Edit text" if new.strip() else "Delete text", {item.page}) as doc:
            page = doc[item.page]
            if not new.strip():
                self._strip_text(page, self._spans(item))
            elif item.lines or "\n" in new:
                self._rewrap(page, item, new, style)
            else:
                spans, draw = self._redraw_line(page, item, new, style)
                self._strip_text(page, spans)
                draw(page)

    @staticmethod
    def _spans(item):
        return [(ln.dir, s) for ln in (item.lines or [item]) for s in ln.spans]

    def _rewrap(self, page, item, new, style):
        lines = item.lines or [item]
        lead_span = max(lines[0].spans, key=lambda s: len(s["text"]))
        font, src = self._span_font(page, lead_span, new.replace("\n", ""), style)
        size = style.size if style else lead_span["size"]
        color = style.color if style else _rgb(lead_span["color"])
        d = lines[0].dir
        normal = (-d[1], d[0])

        def down(ln):
            o = ln.spans[0]["origin"]
            return o[0] * normal[0] + o[1] * normal[1]
        gaps = [g for a, b in zip(lines, lines[1:]) if (g := down(b) - down(a)) > size * 0.5]
        leading = statistics.median(gaps) if gaps else size * 1.2
        if style and gaps:
            leading *= size / lead_span["size"]
        limit = max((sum(self._width(s, ln.dir) for s in ln.spans) for ln in lines), default=0) + 0.5
        start = mu.Point(lines[0].spans[0]["origin"])
        if len(lines) > 1:  # drop a first-line indent so every line shares the left edge
            left = min(ln.spans[0]["origin"][0] * d[0] + ln.spans[0]["origin"][1] * d[1] for ln in lines)
            start = _add(start, d, left - (start.x * d[0] + start.y * d[1]))
        out = self._wrap(new, font, size, limit if item.lines else None)
        self._strip_text(page, self._spans(item))
        for i, text in enumerate(out):
            self._draw(page, _add(start, normal, i * leading), d, text, font, src, size, color)

    @staticmethod
    def _wrap(text, font, size, limit):
        out = []
        for para in text.split("\n"):
            cur = ""
            for word in para.split(" "):
                trial = f"{cur} {word}" if cur else word
                if cur and limit and font.text_length(trial, size) > limit:
                    out.append(cur)
                    cur = word
                else:
                    cur = trial
            out.append(cur)
        return out

    def move_text(self, item, dx, dy):
        with self.op("Move text", {item.page}) as doc:
            page = doc[item.page]
            draws = [self._redraw_line(page, ln, ln.text, None, (dx, dy)) for ln in (item.lines or [item])]
            self._strip_text(page, self._spans(item))
            for _, draw in draws:
                draw(page)

    def add_text(self, pno, point, text, style):
        """Add upright (as seen) text whose first line's top left is at point."""
        if not text.strip():
            return
        with self.op("Add text", {pno}) as doc:
            page = doc[pno]
            self._put(page, point, text, style)

    def _put(self, page, point, text, style, opacity=1):
        m = page.derotation_matrix
        d = (m.a, m.b)
        normal = (-d[1], d[0])
        path = fonts.path_for(style.family, style.bold, style.italic)
        font = fonts.load(path)
        for i, line in enumerate(text.split("\n")):
            pos = _add(point, normal, style.size * (0.95 + 1.2 * i))
            self._draw(page, pos, d, line, font, {"fontfile": path}, style.size, style.color, opacity)

    def pages_without_text(self):
        return [p for p in range(len(self)) if not self.doc[p].get_text().strip()]

    def add_ocr(self, found):
        """found: {page: [(rect as seen, text)]}. Adds invisible, searchable text."""
        path = fonts.path_for("Arial")
        font = fonts.load(path)
        with self.op("Recognise text", set(found)):
            for p, words in found.items():
                page = self.doc[p]
                m = page.derotation_matrix
                for (x0, y0, x1, y1), text in words:
                    size = max((y1 - y0) * 0.95, 1)
                    natural = font.text_length(text, size)
                    if natural > 0:
                        self._draw(page, mu.Point(x0, y1 - (y1 - y0) * 0.12) * m, (m.a, m.b), text, font, {"fontfile": path},
                                   size, (0, 0, 0), lenient=True, hidden=(x1 - x0) / natural)

    # ---- images ----------------------------------------------------------
    def _placements(self, page):
        names = {i[7] for i in page.get_images(full=True) if i[9] == 0}
        data = page.read_contents() if names else b""
        return data, content.placements(data, names)

    def images(self, pno):
        page = self.doc[pno]
        t = page.transformation_matrix
        return [ImageItem(pno, i, mu.Rect(0, 0, 1, 1) * (p.ctm * t))
                for i, p in enumerate(self._placements(page)[1])]

    def _set_contents(self, page, data):
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, "<<>>")
        self.doc.update_stream(xref, data)
        page.set_contents(xref)

    def _edit_image(self, item, rect):
        page = self.doc[item.page]
        if not page.is_wrapped:
            page.wrap_contents()
        data, found = self._placements(page)
        p = found[item.index]
        data = data[:p.start] + b" " * (p.end - p.start) + data[p.end:]
        if rect:
            t = page.transformation_matrix
            old = mu.Rect(0, 0, 1, 1) * (p.ctm * t)
            sx, sy = rect.width / old.width, rect.height / old.height
            a = mu.Matrix(sx, 0, 0, sy, rect.x0 - old.x0 * sx, rect.y0 - old.y0 * sy)
            m = p.ctm * t * a * ~t
            gs = "".join(f"{g} gs " for g in p.gstates)
            data += ("\nq %s%.5f %.5f %.5f %.5f %.5f %.5f cm /%s Do Q\n" % (gs, *m, p.name)).encode("latin1")
        self._set_contents(page, data)

    def place_image(self, item, rect):
        rect = mu.Rect(rect)
        if rect.width < 2 or rect.height < 2:
            return
        with self.op("Move image", {item.page}):
            self._edit_image(item, rect)

    def delete_image(self, item):
        with self.op("Delete image", {item.page}):
            self._edit_image(item, None)

    def add_image(self, pno, rect, data, name="Add image"):
        with self.op(name, {pno}) as doc:
            page = doc[pno]
            page.insert_image(rect, stream=data, rotate=page.rotation, keep_proportion=True)

    # ---- comments --------------------------------------------------------
    def annots(self, pno):
        skip = (mu.PDF_ANNOT_LINK, mu.PDF_ANNOT_POPUP, mu.PDF_ANNOT_WIDGET)
        return [(a.xref, a.type[1], mu.Rect(a.rect), a.info.get("content", ""))
                for a in self.doc[pno].annots() if a.type[0] not in skip]

    def add_markup(self, kind, pno, rects, color):
        if not rects:
            return
        with self.op(kind.capitalize(), {pno}, (ANNOTATE,)) as doc:
            page = doc[pno]  # keep a reference: annotations die with their page object
            a = getattr(page, _MARKUP[kind])(rects)
            a.set_colors(stroke=color)
            a.update()

    def add_note(self, pno, point, text):
        with self.op("Add note", {pno}, (ANNOTATE,)) as doc:
            page = doc[pno]
            page.add_text_annot(point, text, icon="Comment").update()

    def add_shape(self, kind, pno, p1, p2, color, width=1.5, fill=None):
        with self.op(f"Add {kind}", {pno}, (ANNOTATE,)) as doc:
            page = doc[pno]
            if kind in ("line", "arrow"):
                a = page.add_line_annot(p1, p2)
                if kind == "arrow":
                    a.set_line_ends(mu.PDF_ANNOT_LE_NONE, mu.PDF_ANNOT_LE_OPEN_ARROW)
            else:
                r = mu.Rect(p1, p2).normalize()
                a = page.add_rect_annot(r) if kind == "rectangle" else page.add_circle_annot(r)
            a.set_border(width=width)
            a.set_colors(stroke=color, fill=fill) if fill else a.set_colors(stroke=color)
            a.update()

    def add_ink(self, pno, strokes, color, width=2):
        strokes = [[(float(x), float(y)) for x, y in s] for s in strokes if len(s) > 1]
        if not strokes:
            return
        with self.op("Draw", {pno}, (ANNOTATE,)) as doc:
            page = doc[pno]
            a = page.add_ink_annot(strokes)
            a.set_border(width=width)
            a.set_colors(stroke=color)
            a.update()

    def add_stamp(self, pno, rect, name):
        with self.op("Add stamp", {pno}, (ANNOTATE,)) as doc:
            page = doc[pno]
            a = page.add_stamp_annot(rect, stamp=STAMPS[name])
            if page.rotation:
                a.set_rotation(page.rotation)
                a.update()

    def delete_annot(self, pno, xref):
        with self.op("Delete comment", {pno}, (ANNOTATE,)) as doc:
            page = doc[pno]
            page.delete_annot(page.load_annot(xref))

    def set_note(self, pno, xref, text):
        with self.op("Edit note", {pno}, (ANNOTATE,)) as doc:
            page = doc[pno]
            a = page.load_annot(xref)
            a.set_info(content=text)
            a.update()

    def movable(self, kind):
        return kind in ("Text", "Square", "Circle", "Stamp", "FreeText", "Line", "Ink", "FileAttachment", "Redact")

    def move_annot(self, pno, xref, dx, dy):
        with self.op("Move comment", {pno}, (ANNOTATE,)) as doc:
            page = doc[pno]
            a = page.load_annot(xref)
            kind = a.type[1]
            if kind in ("Line", "Ink"):
                v, colors, border, ends, info = a.vertices, a.colors, a.border, a.line_ends, a.info
                if kind == "Line":
                    new = page.add_line_annot(*[(x + dx, y + dy) for x, y in v[:2]])
                    if ends:
                        new.set_line_ends(*ends)
                else:
                    new = page.add_ink_annot([[(x + dx, y + dy) for x, y in s] for s in v])
                new.set_border(width=max(border.get("width", 1), 0))
                new.set_colors(stroke=colors.get("stroke") or (0, 0, 0))
                new.set_info(content=info.get("content", ""))
                new.update()
                page.delete_annot(page.load_annot(xref))
            elif kind == "Redact":
                r = mu.Rect(a.rect)
                page.delete_annot(a)
                self._mark(page, r + (dx, dy, dx, dy))
            else:
                a.set_rect(mu.Rect(a.rect) + (dx, dy, dx, dy))
                if kind != "Stamp":
                    a.update()

    # ---- forms -----------------------------------------------------------
    def widgets(self, pno):
        return list(self.doc[pno].widgets() or ())

    def set_field(self, pno, xref, value):
        with self.op("Fill form", None, (FORM, ANNOTATE, MODIFY)) as doc:
            page = doc[pno]
            for w in page.widgets():
                if w.xref == xref:
                    w.field_value = value
                    w.update()
                    return
            raise PdfError("This form field no longer exists.")

    def flatten(self):
        with self.op("Flatten") as doc:
            doc.bake()

    # ---- pages -----------------------------------------------------------
    _PAGES = (ASSEMBLE, MODIFY)

    def rotate(self, pages, angle):
        with self.op("Rotate pages", None, self._PAGES) as doc:
            for p in pages:
                doc[p].set_rotation((doc[p].rotation + angle) % 360)

    def delete_pages(self, pages):
        if len(set(pages)) >= len(self):
            raise PdfError("A PDF needs at least one page.")
        with self.op("Delete pages", None, self._PAGES) as doc:
            doc.delete_pages(sorted(set(pages)))

    def move_pages(self, pages, before):
        """Move pages so they land in front of the page now at index `before`."""
        pages = sorted(set(pages))
        rest = [p for p in range(len(self)) if p not in pages]
        cut = sum(1 for p in rest if p < before)
        order = rest[:cut] + pages + rest[cut:]
        if order == list(range(len(self))):
            return None
        with self.op("Reorder pages", None, self._PAGES) as doc:
            doc.select(order)
        return cut

    def insert_blank(self, at):
        r = self.doc[min(max(at - 1, 0), len(self) - 1)].rect
        with self.op("Insert page", None, self._PAGES) as doc:
            doc.new_page(at, width=r.width, height=r.height)

    def duplicate(self, pages):
        with self.op("Duplicate pages", None, self._PAGES) as doc:
            for p in sorted(pages, reverse=True):
                doc.fullcopy_page(p, p + 1 if p + 1 < doc.page_count else -1)

    def insert_file(self, other, at):
        other._require(COPY)
        with self.op("Insert pages", None, self._PAGES) as doc:
            doc.insert_pdf(other.doc, start_at=at)

    def crop(self, pages, rect):
        """Crop pages to rect (given in the coordinates of each page)."""
        with self.op("Crop pages", None, self._PAGES) as doc:
            for p in pages:
                page = doc[p]
                box = page.cropbox
                r = (mu.Rect(rect) + (box.x0, box.y0, box.x0, box.y0)) & box
                if r.width < 10 or r.height < 10:
                    raise PdfError("The crop area is too small.")
                page.set_cropbox(r)

    def uncrop(self, pages):
        with self.op("Reset crop", None, self._PAGES) as doc:
            for p in pages:
                doc.xref_set_key(doc[p].xref, "CropBox", "null")

    def extract(self, pages):
        """A new, unprotected document holding copies of these pages."""
        self._require(COPY)
        new = mu.open()
        for p in pages:
            new.insert_pdf(self.doc, from_page=p, to_page=p)
        return PdfDoc(new.tobytes(garbage=3, deflate=True))

    def replace_page(self, pno, other):
        other._require(COPY)
        with self.op("Replace page", None, self._PAGES) as doc:
            doc.insert_pdf(other.doc, start_at=pno + 1 if pno + 1 < len(self) else -1)
            doc.delete_page(pno)

    def reverse(self):
        with self.op("Reverse order", None, self._PAGES) as doc:
            doc.select(list(range(len(self)))[::-1])

    def interleave(self, other, backwards=False):
        """Mix in the pages of another file one by one, as when front and back were scanned separately."""
        other._require(COPY)
        n = len(self)
        with self.op("Mix pages", None, self._PAGES) as doc:
            doc.insert_pdf(other.doc)
            a, b = list(range(n)), list(range(n, len(self)))
            b = b[::-1] if backwards else b
            order = [p for i in range(max(len(a), len(b))) for p in (a[i:i + 1] + b[i:i + 1])]
            doc.select(order)

    def halve(self, pages):
        """Split pages down the middle, as seen: left half first."""
        with self.op("Split pages in half", None, self._PAGES) as doc:
            for p in sorted(pages, reverse=True):
                doc.fullcopy_page(p, p + 1 if p + 1 < doc.page_count else -1)
                for q, left in ((p, True), (p + 1, False)):
                    page = doc[q]
                    w, h, box = page.rect.width, page.rect.height, page.cropbox
                    r = mu.Rect(0 if left else w / 2, 0, w / 2 if left else w, h) * page.derotation_matrix
                    page.set_cropbox((r + (box.x0, box.y0, box.x0, box.y0)) & box)

    def _flat_copy(self):
        self._require(COPY)
        src = mu.open(stream=self.extract(range(len(self))).output(), filetype="pdf")
        src.bake()
        for page in src:
            if page.rotation:
                page.remove_rotation()
        return mu.open(stream=src.tobytes(), filetype="pdf")

    def sheets(self, per):
        """A new document on A4 with `per` pages (1, 2 or 4) on each sheet. Comments become part of the page."""
        src, out = self._flat_copy(), mu.open()
        short, long = 595, 842
        cols, rows = {1: (1, 1), 2: (2, 1), 4: (2, 2)}[per]
        for i in range(0, len(src), per):
            first = src[i].rect
            wide = first.width > first.height
            w, h = (long, short) if wide != (per == 2) else (short, long)
            c, r = (rows, cols) if per == 2 and wide else (cols, rows)
            page = out.new_page(width=w, height=h)
            gap = 0 if per == 1 else 12
            cw, ch = (w - gap * (c + 1)) / c, (h - gap * (r + 1)) / r
            for k in range(min(per, len(src) - i)):
                x, y = gap + (k % c) * (cw + gap), gap + (k // c) * (ch + gap)
                if src[i + k].get_contents():
                    page.show_pdf_page(mu.Rect(x, y, x + cw, y + ch), src, i + k)
        doc = PdfDoc(out.tobytes(garbage=3, deflate=True))
        doc._saved = -1
        return doc

    # ---- outline ---------------------------------------------------------
    def add_bookmark(self, title, pno):
        toc = self.doc.get_toc(simple=False)
        at = next((i for i, t in enumerate(toc) if t[0] == 1 and t[2] > pno + 1), len(toc))
        with self.op("Add bookmark", None) as doc:
            doc.set_toc(toc[:at] + [[1, title, pno + 1]] + toc[at:], collapse=0)

    def rename_bookmark(self, index, title):
        toc = self.doc.get_toc(simple=False)
        toc[index][1] = title
        with self.op("Rename bookmark", None) as doc:
            doc.set_toc(toc, collapse=0)

    def delete_bookmark(self, index):
        """Deletes the bookmark and those under it."""
        toc = self.doc.get_toc(simple=False)
        end = next((i for i in range(index + 1, len(toc)) if toc[i][0] <= toc[index][0]), len(toc))
        with self.op("Delete bookmark", None) as doc:
            doc.set_toc(toc[:index] + toc[end:], collapse=0)

    def chapters(self):
        """[(title, pages)] from the top level of the outline."""
        starts = sorted({(t[2] - 1, t[1]) for t in self.doc.get_toc() if t[0] == 1 and t[2] > 0})
        starts = [s for i, s in enumerate(starts) if i == 0 or s[0] != starts[i - 1][0]]
        if not starts:
            raise PdfError("This PDF has no outline to split by.")
        if starts[0][0] > 0:
            starts.insert(0, (0, "Start"))
        ends = [s[0] for s in starts[1:]] + [len(self)]
        return [(title, list(range(p, e))) for (p, title), e in zip(starts, ends)]

    def split(self, every, folder, stem):
        return self.split_groups([(f"{i // every + 1:03d}", range(i, min(i + every, len(self))))
                                  for i in range(0, len(self), every)], folder, stem)

    def split_groups(self, groups, folder, stem):
        """groups: [(name, pages)], one file each."""
        self._require(COPY)
        out = []
        for name, pages in groups:
            part = self.extract(pages)
            name = "".join(" " if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in name).strip(" .")[:80]
            path = unique_path(os.path.join(folder, f"{stem} - {name}.pdf"))
            write_atomic(path, part.output())
            out.append(path)
        return out

    @staticmethod
    def merge(docs):
        new = mu.open()
        for d in docs:
            d._require(COPY)
            new.insert_pdf(d.doc)
        doc = PdfDoc(new.tobytes(garbage=3, deflate=True))
        doc._saved = -1
        return doc

    # ---- redaction -------------------------------------------------------
    @staticmethod
    def _mark(page, rect):
        a = page.add_redact_annot(rect, fill=(0, 0, 0), cross_out=False)
        a.set_colors(stroke=(0.85, 0.1, 0.1))
        a.update()

    def mark_redactions(self, marks):
        """marks: {page number: [rects]}"""
        marks = {p: r for p, r in marks.items() if r}
        if marks:
            with self.op("Mark for redaction", set(marks)) as doc:
                for p, rects in marks.items():
                    page = doc[p]
                    for r in rects:
                        self._mark(page, r)

    def pending_redactions(self):
        return sum(len(list(p.annots(types=[mu.PDF_ANNOT_REDACT]))) for p in self.doc)

    def apply_redactions(self):
        """Permanently remove everything under the marks."""
        with self.op("Apply redactions") as doc:
            for page in doc:
                areas = [mu.Rect(a.rect) for a in page.annots(types=[mu.PDF_ANNOT_REDACT])]
                if not areas:
                    continue
                for a in list(page.annots()):  # comments may quote what they cover
                    if a.type[0] != mu.PDF_ANNOT_REDACT and any(mu.Rect(a.rect).intersects(r) for r in areas):
                        page.delete_annot(a)
                for w in list(page.widgets() or ()):
                    if any(mu.Rect(w.rect).intersects(r) for r in areas):
                        page.delete_widget(w)
                page.apply_redactions(images=mu.PDF_REDACT_IMAGE_PIXELS,
                                      graphics=mu.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                                      text=mu.PDF_REDACT_TEXT_REMOVE)

    def remove_hidden_info(self):
        with self.op("Remove hidden information") as doc:
            doc.scrub(redactions=False, remove_links=False, reset_fields=False, reset_responses=False,
                      clean_pages=False)

    # ---- protection and output -------------------------------------------
    def protect(self, user_pw, owner_pw, perms):
        if not self.is_owner:
            self._require()
        if not (user_pw or owner_pw):
            raise PdfError("Enter at least one password.")
        owner_pw = owner_pw or user_pw
        with self.op("Set password", None) as doc:
            data = doc.tobytes(encryption=mu.PDF_ENCRYPT_AES_256, user_pw=user_pw, owner_pw=owner_pw,
                               permissions=perms | mu.PDF_PERM_ACCESSIBILITY)
            self._load(data, owner_pw)

    def unprotect(self):
        if not self.is_owner:
            self._require()
        with self.op("Remove password", None) as doc:
            self._load(doc.tobytes(encryption=mu.PDF_ENCRYPT_NONE), "")

    def watermark(self, text, size=60, color=(0.6, 0.6, 0.6), opacity=0.35, angle=45, pages=None):
        import math
        path = fonts.path_for("Arial", True)
        font = fonts.load(path)
        with self.op("Add watermark") as doc:
            for p in (pages if pages is not None else range(len(self))):
                page = doc[p]
                w = font.text_length(text, size)
                rad = math.radians(angle)
                d = (math.cos(rad), -math.sin(rad))
                c = mu.Point(page.rect.width / 2, page.rect.height / 2)
                start = _add(_add(c, d, -w / 2), (-d[1], d[0]), size * 0.35)
                m = page.derotation_matrix
                v = (d[0] * m.a + d[1] * m.c, d[0] * m.b + d[1] * m.d)
                self._draw(page, start * m, v, text, font, {"fontfile": path}, size, color, opacity)

    def number_pages(self, pattern="{n} / {total}", where="bottom center", start=1, size=10):
        path = fonts.path_for("Arial")
        font = fonts.load(path)
        vert, horiz = where.split()
        with self.op("Add page numbers") as doc:
            total = len(self) + start - 1
            for i, page in enumerate(doc):
                text = pattern.replace("{n}", str(i + start)).replace("{total}", str(total))
                r, w = page.rect, font.text_length(text, size)
                x = {"left": 36, "center": (r.width - w) / 2, "right": r.width - 36 - w}[horiz]
                y = 30 if vert == "top" else r.height - 24
                m = page.derotation_matrix
                self._draw(page, mu.Point(x, y) * m, (m.a, m.b), text, font, {"fontfile": path}, size, (0, 0, 0))

    def compress(self, dpi=150, quality=75):
        """Shrink images above dpi. Returns (bytes before, bytes after)."""
        before = len(self.output())
        with self.op("Reduce file size") as doc:
            doc.rewrite_images(dpi_threshold=dpi + 20, dpi_target=dpi, quality=quality)
        return before, len(self.output())

    def export_images(self, folder, stem, dpi=150, fmt="png", pages=None):
        self._require(COPY)
        out = []
        for p in (pages if pages is not None else range(len(self))):
            path = unique_path(os.path.join(folder, f"{stem} - {p + 1:03d}.{fmt}"))
            write_atomic(path, self.doc[p].get_pixmap(dpi=dpi).tobytes("jpeg" if fmt == "jpg" else fmt))
            out.append(path)
        return out

    def extract_pictures(self, folder, stem, smallest=32):
        """Save every embedded picture once, in its original format where possible."""
        self._require(COPY)
        out, seen = [], set()
        for page in self.doc:
            for xref, mask, w, h, *_ in page.get_images(full=True):
                if xref in seen or w < smallest or h < smallest:
                    continue
                seen.add(xref)
                img = self.doc.extract_image(xref)
                data, ext = img.get("image"), img.get("ext", "png")
                if mask or not data or ext not in ("png", "jpeg", "jpg", "tiff", "bmp", "gif"):
                    pm = mu.Pixmap(self.doc, xref)
                    if pm.colorspace is None or pm.colorspace.n > 3:
                        pm = mu.Pixmap(mu.csRGB, pm)
                    if mask and not pm.alpha:
                        try:
                            pm = mu.Pixmap(pm, mu.Pixmap(self.doc, mask))
                        except _ERRORS:  # a mask of another size: keep the picture without it
                            pass
                    data, ext = pm.tobytes("png"), "png"
                path = unique_path(os.path.join(folder, f"{stem} - picture {len(out) + 1:03d}.{'jpg' if ext == 'jpeg' else ext}"))
                write_atomic(path, data)
                out.append(path)
        return out

    def set_metadata(self, values):
        with self.op("Edit properties", set()) as doc:
            doc.set_metadata({**doc.metadata, **values})
