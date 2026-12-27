"""Colours and style sheet for the light and dark themes."""
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtCore import QPointF, QRectF, Qt

# accent fills buttons (with dark "on" text); ink is the readable shade for lines and text
LIGHT = dict(bg="#eef0f3", panel="#ffffff", text="#1c2430", dim="#5d6776", border="#d5d9e0", hover="#f0f6d2",
             accent="#ccff00", on="#1a2100", ink="#566f00", canvas="#dfe3e8", off="#a9b0ba")
DARK = dict(bg="#1d2024", panel="#272b30", text="#e7e9ec", dim="#a2abb7", border="#3b4148", hover="#363d22",
            accent="#ccff00", on="#1a2100", ink="#ccff00", canvas="#15171a", off="#5a616b")


def palette(c):
    p = QPalette()
    for role, key in ((QPalette.Window, "bg"), (QPalette.Base, "panel"), (QPalette.AlternateBase, "bg"),
                      (QPalette.Button, "panel"), (QPalette.WindowText, "text"), (QPalette.Text, "text"),
                      (QPalette.ButtonText, "text"), (QPalette.ToolTipBase, "panel"), (QPalette.ToolTipText, "text"),
                      (QPalette.Highlight, "accent"), (QPalette.HighlightedText, "on"), (QPalette.Link, "ink"),
                      (QPalette.PlaceholderText, "dim"), (QPalette.Mid, "border"), (QPalette.Dark, "border")):
        p.setColor(role, QColor(c[key]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(c["border"]).darker(115) if c is LIGHT else QColor("#666d76"))
    return p


def sheet(c):
    return """
    QMainWindow, QDialog {{ background:{bg}; }}
    #header, #strip, #side, #props {{ background:{panel}; }}
    #header {{ border-bottom:1px solid {border}; }}
    #strip {{ border-bottom:1px solid {border}; }}
    #update {{ background:{hover}; border-bottom:1px solid {border}; }}
    #props {{ border-left:1px solid {border}; }}
    #side {{ border-right:1px solid {border}; }}
    #header QToolButton, #strip QToolButton {{ border:0; border-radius:5px; padding:5px 8px; color:{text}; background:transparent; }}
    #header QToolButton:hover, #strip QToolButton:hover {{ background:{hover}; }}
    #strip QToolButton::menu-indicator, #header QToolButton::menu-indicator {{ image:none; }}
    #strip QToolButton:checked {{ background:{accent}; color:{on}; }}
    #header QToolButton#mode {{ padding:6px 10px; font-weight:600; color:{dim}; }}
    #header QToolButton#mode:checked {{ color:{ink}; background:{hover}; }}
    #header QToolButton:disabled, #strip QToolButton:disabled {{ color:{off}; }}
    QToolButton:focus, QPushButton:focus {{ outline:0; border:1px solid {ink}; }}
    QTabWidget::pane {{ border:0; }}
    QTabBar::tab {{ background:transparent; color:{dim}; padding:7px 12px; border:0; border-bottom:2px solid transparent; }}
    QTabBar::tab:selected {{ color:{text}; border-bottom:2px solid {ink}; }}
    QTabBar::tab:hover {{ color:{text}; }}
    #bottom {{ background:{panel}; border-top:1px solid {border}; }}
    #bottom QToolButton {{ border:0; border-radius:4px; padding:4px; background:transparent; color:{text}; }}
    #bottom QToolButton:hover {{ background:{hover}; }}
    #bottom QToolButton:checked {{ background:{accent}; }}
    QSlider::groove:horizontal {{ height:2px; background:{border}; }}
    QSlider::handle:horizontal {{ width:12px; height:12px; margin:-5px 0; border-radius:6px; background:{accent}; border:1px solid {ink}; }}
    QSlider::handle:horizontal:disabled {{ background:{panel}; border:1px solid {border}; }}
    QPushButton {{ background:{panel}; color:{text}; border:1px solid {border}; border-radius:5px; padding:6px 14px; }}
    QPushButton:hover {{ background:{hover}; }}
    QPushButton:default, QPushButton#primary {{ background:{accent}; color:{on}; border-color:{ink}; font-weight:600; }}
    QLineEdit {{ background:{panel}; color:{text}; border:1px solid {border}; border-radius:4px; padding:4px 6px; min-height:18px; }}
    QLineEdit:focus {{ border:1px solid {ink}; }}
    QListWidget, QTreeWidget {{ background:{panel}; color:{text}; border:0; outline:0; }}
    QListWidget::item:selected, QTreeWidget::item:selected {{ background:{hover}; color:{text}; border:1px solid {ink}; border-radius:4px; }}
    QCheckBox::indicator {{ width:13px; height:13px; border:1px solid {dim}; border-radius:3px; background:{panel}; }}
    QCheckBox::indicator:checked {{ background:{accent}; border:1px solid {ink}; }}
    QCheckBox:focus {{ color:{ink}; }}
    QListWidget#recent {{ background:transparent; }}
    QListWidget#recent::item {{ padding:4px; border-radius:6px; }}
    QListWidget#recent::item:hover {{ background:{hover}; }}
    QLabel#dim {{ color:{dim}; }}
    QLabel#heading {{ font-weight:600; }}
    QLabel#problem {{ color:#c0392b; }}
    QLabel#welcome {{ font-size:22px; font-weight:600; }}
    QToolTip {{ background:{panel}; color:{text}; border:1px solid {border}; padding:4px; }}
    """.format(**c)


def _shape(qp, name, n):
    """Icons the Windows font lacks: page layouts and double arrows, drawn in an n by n square."""
    pen = qp.pen()
    pen.setWidthF(n * 0.055)
    qp.setPen(pen)

    def page(x, y, w, h, lines=0):
        qp.drawRect(QRectF(x * n, y * n, w * n, h * n))
        for i in range(lines):
            ly = (y + h * (i + 1) / (lines + 1)) * n
            qp.drawLine(QPointF((x + w * .22) * n, ly), QPointF((x + w * .78) * n, ly))

    def arrow(x, way):
        qp.drawPolyline([QPointF((x - way * .12) * n, .22 * n), QPointF((x + way * .14) * n, .5 * n), QPointF((x - way * .12) * n, .78 * n)])
    if name == "single":
        page(.2, .1, .6, .8, 3)
    elif name == "scroll":
        page(.2, .08, .6, .38, 1)
        page(.2, .54, .6, .38, 1)
    elif name == "pair":
        page(.06, .16, .4, .68, 3)
        page(.54, .16, .4, .68, 3)
    elif name == "pairs":
        for x in (.06, .54):
            page(x, .08, .4, .38, 1)
            page(x, .54, .4, .38, 1)
    elif name in ("first", "last"):
        way = -1 if name == "first" else 1
        arrow(.36, way)
        arrow(.64, way)
    else:
        arrow(.5, -1 if name == "previous" else 1)


def icon(code, color, on, size=20, off=None):
    """An icon from the Windows symbol font."""
    fams = QFontDatabase.families()
    f = QFont("Segoe Fluent Icons" if "Segoe Fluent Icons" in fams else "Segoe MDL2 Assets")
    f.setPixelSize(size * 2)
    ic = QIcon()
    for mode, state, col in ((QIcon.Normal, QIcon.Off, color), (QIcon.Normal, QIcon.On, on),
                             (QIcon.Disabled, QIcon.Off, off or color)):
        pm = QPixmap(size * 2, size * 2)
        pm.fill(Qt.transparent)
        qp = QPainter(pm)
        qp.setRenderHint(QPainter.TextAntialiasing)
        qp.setFont(f)
        qp.setPen(QColor(col))
        if isinstance(code, str):
            qp.setRenderHint(QPainter.Antialiasing)
            _shape(qp, code, size * 2)
        else:
            qp.drawText(pm.rect(), Qt.AlignCenter, chr(code))
        qp.end()
        pm.setDevicePixelRatio(2)
        ic.addPixmap(pm, mode, state)
    return ic
