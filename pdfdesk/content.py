"""Locate image placements inside a PDF page content stream."""
import re
from dataclasses import dataclass, field

import pymupdf

_WS = b"\x00\t\n\x0c\r "
_DELIM = b"()<>[]{}/%"
_REGULAR = re.compile(rb"[^\x00\t\n\x0c\r ()<>\[\]{}/%]+")
_NUM = re.compile(rb"[+-]?(\d+\.?\d*|\.\d+)$")
_EI = re.compile(rb"[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r ]|$)")


@dataclass
class Placement:
    start: int  # byte range of "/Name Do"
    end: int
    name: str
    ctm: pymupdf.Matrix
    gstates: list = field(default_factory=list)


def _tokens(data):
    """Yield (start, end, token) for names, numbers and operators; skip strings."""
    i, n = 0, len(data)
    while i < n:
        c = data[i:i + 1]
        if c in (b"<", b">"):
            if data[i:i + 2] in (b"<<", b">>"):
                yield i, i + 2, data[i:i + 2]
                i += 2
                continue
            if c == b"<":
                end = data.find(b">", i)
                end = n if end < 0 else end + 1
                yield i, end, b"()"
                i = end
                continue
            i += 1
        elif data[i] in _WS:
            i += 1
        elif c == b"%":
            while i < n and data[i] not in b"\r\n":
                i += 1
        elif c == b"(":
            start, depth = i, 0
            while i < n:
                ch = data[i]
                if ch == 0x5C:
                    i += 1
                elif ch == 0x28:
                    depth += 1
                elif ch == 0x29:
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
            i += 1
            yield start, i, b"()"
        elif c == b"/":
            m = _REGULAR.match(data, i + 1)
            end = m.end() if m else i + 1
            yield i, end, data[i:end]
            i = end
        elif data[i] in _DELIM:
            yield i, i + 1, c
            i += 1
        else:
            m = _REGULAR.match(data, i)
            tok = m.group()
            yield i, m.end(), tok
            i = m.end()
            if tok == b"ID":  # inline image data: jump past EI
                m = _EI.search(data, i)
                i = m.end() if m else n


def placements(data, names):
    """Every '/Name Do' for the given XObject names, with the active matrix."""
    out, stack, args = [], [], []
    ctm, gstates = pymupdf.Matrix(1, 0, 0, 1, 0, 0), []
    for start, end, tok in _tokens(data):
        if tok[:1] == b"/" or _NUM.match(tok) or tok in (b"()", b"[", b"]", b"<<", b">>"):
            args.append((start, end, tok))
            continue
        if tok == b"q":
            stack.append((pymupdf.Matrix(ctm), list(gstates)))
        elif tok == b"Q":
            if stack:
                ctm, gstates = stack.pop()
        elif tok == b"cm" and len(args) >= 6:
            ctm = pymupdf.Matrix(*[float(a[2]) for a in args[-6:]]) * ctm
        elif tok == b"gs" and args:
            gstates.append(args[-1][2].decode("latin1"))
        elif tok == b"Do" and args:
            name = args[-1][2][1:].decode("latin1")
            if name in names:
                out.append(Placement(args[-1][0], end, name, pymupdf.Matrix(ctm), list(gstates)))
        args = []
    return out
