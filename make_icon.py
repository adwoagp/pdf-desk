"""Draws app.ico and app.png."""
import sys
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPolygonF
app = QGuiApplication(sys.argv)
im = QImage(256, 256, QImage.Format_ARGB32); im.fill(Qt.transparent)
p = QPainter(im); p.setRenderHint(QPainter.Antialiasing); p.setPen(Qt.NoPen)
p.setBrush(QColor("#ccff00")); p.drawRoundedRect(QRectF(8, 8, 240, 240), 48, 48)
p.setBrush(QColor("white")); p.drawPolygon(QPolygonF([QPointF(*q) for q in ((70, 44), (150, 44), (192, 86), (192, 212), (70, 212))]))
p.setBrush(QColor("#b9c4a0")); p.drawPolygon(QPolygonF([QPointF(*q) for q in ((150, 44), (192, 86), (150, 86))]))
p.setBrush(QColor("#1a2100"))
for y, w in ((112, 88), (138, 88), (164, 52)): p.drawRoundedRect(QRectF(88, y, w, 11), 5, 5)
p.end(); im.save("app.ico"); im.save("app.png")
