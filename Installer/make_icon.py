"""Draws the Skets Trace PDF icon -> TracePDF.ico (16-256 px) and TracePDF.png (preview).

A PDF sheet with a folded corner and a red PDF band, laid over a blue offset sheet (the trace/overlay of a second
revision), with red and blue linework that do not quite agree (what the app finds). Run with the project's .venv Python.
"""
import io
import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen

HERE = Path(__file__).resolve().parent
BLUE, RED, INK = QColor("#1c7ed6"), QColor("#e03131"), QColor("#1b2733")


def sheet(x, y, w, h, fold):
    path = QPainterPath()
    path.moveTo(x, y)
    path.lineTo(x + w - fold, y)
    path.lineTo(x + w, y + fold)
    path.lineTo(x + w, y + h)
    path.lineTo(x, y + h)
    path.closeSubpath()
    return path


def draw(size=1024):
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 256, size / 256)

    # back sheet: the second revision, in blue, offset up and right
    back = sheet(70, 14, 158, 196, 34)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(28, 126, 214, 60))
    p.drawPath(back)
    p.setPen(QPen(BLUE, 8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(back)

    # front sheet: the PDF
    front = sheet(30, 42, 158, 200, 40)
    p.setPen(QPen(INK, 9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(QColor("#ffffff"))
    p.drawPath(front)
    fold = QPainterPath()
    fold.moveTo(148, 42)
    fold.lineTo(148, 82)
    fold.lineTo(188, 82)
    p.setBrush(QColor("#dbe4ec"))
    p.drawPath(fold)

    # linework: blue (revised) and red (earlier) slightly out of step, like an overlay
    p.setPen(QPen(BLUE, 7, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(54, 100), QPointF(128, 100))
    p.drawLine(QPointF(54, 124), QPointF(160, 124))
    p.setPen(QPen(RED, 7, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(60, 110), QPointF(140, 110))
    p.drawLine(QPointF(60, 134), QPointF(112, 134))

    # PDF band
    band = QPainterPath()
    band.addRoundedRect(QRectF(14, 160, 150, 64), 12, 12)
    p.setPen(Qt.NoPen)
    p.setBrush(RED)
    p.drawPath(band)
    font = QFont("Segoe UI", 1, QFont.Black)
    font.setPixelSize(46)
    p.setFont(font)
    p.setPen(QColor("#ffffff"))
    p.drawText(QRectF(14, 158, 150, 64), Qt.AlignCenter, "PDF")
    p.end()
    return image


def to_pil(image):
    buffer = QBuffer()
    buffer.open(QBuffer.ReadWrite)
    image.save(buffer, "PNG")
    return Image.open(io.BytesIO(bytes(buffer.data())))


# Installer page images (Inno Setup WizardImageFile / WizardSmallImageFile), one per display scaling 100-200 %.
WIZARD_SIZES = [(164, 314), (192, 386), (246, 459), (273, 556), (328, 604)]
SMALL_SIZES = [(55, 55), (64, 68), (83, 80), (92, 97), (110, 106)]


def wizard_image(w, h, logo):
    """Left panel of the Welcome / Finish pages: dark brand panel, the logo, the app name."""
    image = QImage(w, h, QImage.Format_RGB32)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    gradient = QLinearGradient(0, 0, 0, h)
    gradient.setColorAt(0, QColor("#1b2733"))
    gradient.setColorAt(1, QColor("#102a43"))
    p.fillRect(0, 0, w, h, gradient)
    side = int(w * 0.62)
    p.drawImage(QRectF((w - side) / 2, h * 0.2, side, side), logo)
    font = QFont("Segoe UI", 1, QFont.Bold)
    font.setPixelSize(max(12, int(w * 0.11)))
    p.setFont(font)
    p.setPen(QColor("#ffffff"))
    top = h * 0.2 + side + h * 0.05
    p.drawText(QRectF(0, top, w, w * 0.16), Qt.AlignCenter, "Skets Trace PDF")
    font.setPixelSize(max(9, int(w * 0.068)))
    font.setBold(False)
    p.setFont(font)
    p.setPen(QColor("#9fb0c0"))
    p.drawText(QRectF(0, top + w * 0.16, w, w * 0.12), Qt.AlignCenter, "Drawing review")
    p.end()
    return image


def small_image(w, h, logo):
    """Top-right corner of the other installer pages: the logo on white (the page header is white)."""
    image = QImage(w, h, QImage.Format_RGB32)
    image.fill(QColor("#ffffff"))
    p = QPainter(image)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    side = min(w, h) * 0.92
    p.drawImage(QRectF((w - side) / 2, (h - side) / 2, side, side), logo)
    p.end()
    return image


if __name__ == "__main__":
    app = QGuiApplication(sys.argv)
    logo = draw()
    big = to_pil(logo)
    big.resize((256, 256), Image.LANCZOS).save(HERE / "TracePDF.png")
    big.save(HERE / "TracePDF.ico", sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)])
    art = HERE / "art"
    art.mkdir(exist_ok=True)
    for w, h in WIZARD_SIZES:   # 24-bit BMP: every Inno Setup 6 version accepts it
        to_pil(wizard_image(w, h, logo)).convert("RGB").save(art / f"wizard-{w}x{h}.bmp")
    for w, h in SMALL_SIZES:
        to_pil(small_image(w, h, logo)).convert("RGB").save(art / f"small-{w}x{h}.bmp")
    print("TracePDF.ico and installer art written")
