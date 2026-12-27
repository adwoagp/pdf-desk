import io, os, sys
import pytest
import pymupdf as mu
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from pdfdesk.engine import PdfDoc


def png(w=60, h=40, color=(200, 30, 30)):
    pm = mu.Pixmap(mu.csRGB, mu.IRect(0, 0, w, h)); pm.set_rect(pm.irect, color)
    return pm.tobytes("png")


def build(pages=1, rotation=0):
    d = mu.open()
    for i in range(pages):
        p = d.new_page(width=600, height=800)
        p.insert_text((50, 100), f"Page {i+1} title", fontsize=20)
        for k in range(3):
            p.insert_text((50, 200 + k * 9), f"gypsy line{k} jumps", fontsize=12)
        p.insert_image(mu.Rect(300, 300, 420, 380), stream=png())
        if rotation: p.set_rotation(rotation)
    d.set_toc([[1, f"Chapter {i+1}", i+1] for i in range(pages)])
    return d.tobytes()


@pytest.fixture
def doc(): return PdfDoc(build(3))
