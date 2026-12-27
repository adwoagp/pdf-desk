"""Draws logo.png, the GP monogram of the author. Replace logo.png with any square image to use another logo."""
import sys
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen

app = QGuiApplication(sys.argv)
im = QImage(512, 512, QImage.Format_ARGB32)
im.fill(Qt.transparent)
p = QPainter(im)
p.setRenderHint(QPainter.Antialiasing)
p.setPen(Qt.NoPen)
p.setBrush(QColor("#1d2024"))
p.drawEllipse(QRectF(8, 8, 496, 496))
p.setBrush(Qt.NoBrush)
p.setPen(QPen(QColor("#ccff00"), 12))
p.drawEllipse(QRectF(26, 26, 460, 460))
pen = QPen(QColor("#ccff00"), 38, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin)
p.setPen(pen)
g = QPainterPath()  # G: an open ring whose bar runs to the stem of the P
ring = QRectF(100, 176, 160, 160)
g.arcMoveTo(ring, 48)
g.arcTo(ring, 48, 312)
g.lineTo(QPointF(186, 256))
p.drawPath(g)
p.setPen(QPen(QColor("#ffffff"), 38, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin))
q = QPainterPath(QPointF(312, 396))  # P
q.lineTo(312, 176)
q.lineTo(352, 176)
q.arcTo(QRectF(302, 176, 104, 104), 90, -180)
q.lineTo(312, 280)
p.drawPath(q)
p.end()
im.save("logo.png")
