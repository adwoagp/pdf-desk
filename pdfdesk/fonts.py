"""Find Windows fonts by family, and match PDF font names to them."""
import functools
import os
import re
import winreg

import pymupdf

_ALIASES = {
    "helvetica": "arial", "helv": "arial", "helveticaneue": "arial", "liberationsans": "arial",
    "times": "timesnewroman", "timesroman": "timesnewroman", "tiro": "timesnewroman",
    "liberationserif": "timesnewroman", "courier": "couriernew", "cour": "couriernew",
    "liberationmono": "couriernew",
}


def _norm(name):
    name = re.sub(r"[^a-z0-9]", "", name.lower())
    return re.sub(r"(ps)?(mt)?$", "", name) or name


@functools.lru_cache(None)
def families():
    """{family: {(bold, italic): path}} for installed TrueType/OpenType fonts."""
    out = {}
    base = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            key = winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts")
        except OSError:
            continue
        with key:
            for i in range(winreg.QueryInfoKey(key)[1]):
                label, path, _ = winreg.EnumValue(key, i)
                if not isinstance(path, str) or not path.lower().endswith((".ttf", ".otf")):
                    continue
                path = path if os.path.isabs(path) else os.path.join(base, path)
                words = re.sub(r"\s*\(.*?\)\s*$", "", label).split()
                bold = italic = False
                while len(words) > 1 and words[-1].lower() in ("bold", "italic", "regular", "oblique"):
                    w = words.pop().lower()
                    bold |= w == "bold"
                    italic |= w in ("italic", "oblique")
                if os.path.exists(path):
                    out.setdefault(" ".join(words), {}).setdefault((bold, italic), path)
    return dict(sorted(out.items(), key=lambda kv: kv[0].lower()))


@functools.lru_cache(None)
def _by_norm():
    return {_norm(f): f for f in families()}


def match(pdf_name, flags=0):
    """(family, bold, italic, exact) for a PDF font name and span flags."""
    name = pdf_name.split("+", 1)[-1]
    low = name.lower()
    bold = bool(flags & 16) or "bold" in low
    italic = bool(flags & 2) or "italic" in low or "oblique" in low
    stem = _norm(re.split(r"[-,]", name)[0])
    stem = re.sub(r"(bold|italic|oblique|regular)+$", "", stem) or stem
    alias = _ALIASES.get(stem, stem)
    if alias in _by_norm():
        return _by_norm()[alias], bold, italic, True
    generic = "couriernew" if flags & 8 else "timesnewroman" if flags & 4 else "arial"
    return _by_norm().get(generic, next(iter(families()))), bold, italic, False


def path_for(family, bold=False, italic=False):
    faces = families().get(family) or families()[_by_norm()["arial"]]
    for key in ((bold, italic), (bold, False), (False, italic), (False, False)):
        if key in faces:
            return faces[key]
    return next(iter(faces.values()))


@functools.lru_cache(64)
def load(path):
    return pymupdf.Font(fontfile=path)


def covers(font, text):
    return all(c.isspace() or font.has_glyph(ord(c)) for c in text)


@functools.lru_cache(64)
def to_unicode(font):
    """A ToUnicode map that prefers plain characters.

    MuPDF's own map turns the shared space/hyphen glyphs into no-break space and soft
    hyphen, which breaks searching and copying in other programs.
    """
    chars = {}
    for cp in sorted(font.valid_codepoints()):
        gid = font.has_glyph(cp)
        if gid and gid not in chars and cp < 0x110000 and not 0xD800 <= cp < 0xE000:
            chars[gid] = cp
    rows = ["<%04X> <%s>" % (g, chr(c).encode("utf-16-be").hex().upper()) for g, c in sorted(chars.items())]
    body = "\n".join("%d beginbfchar\n%s\nendbfchar" % (len(rows[i:i + 100]), "\n".join(rows[i:i + 100]))
                     for i in range(0, len(rows), 100))
    return ("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
            "/CIDSystemInfo <</Registry (Adobe) /Ordering (UCS) /Supplement 0>> def\n"
            "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
            "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n" + body +
            "\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n").encode()


def fallback_paths():
    for fam in ("Arial", "Segoe UI", "Segoe UI Symbol", "Segoe UI Emoji", "Malgun Gothic", "SimSun-ExtB"):
        if fam in families():
            yield path_for(fam)
