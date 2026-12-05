"""Look and custom-painted widgets for Stash."""
import ctypes
import math
import os
import random
import time
import unicodedata

from PyQt5.QtCore import (QEasingCurve, QEvent, QMimeData, QObject, QPointF, QRect, QRectF, QSize, Qt, QUrl, QVariantAnimation,
                          pyqtSignal)
from PyQt5.QtGui import (QBrush, QColor, QDrag, QFont, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
                         QRadialGradient, QRawFont, QStaticText, QTransform)
from PyQt5.QtWidgets import (QAbstractButton, QApplication, QComboBox, QFrame, QListView, QMenu, QPushButton, QProxyStyle, QSizePolicy, QSlider, QStyle, QStyledItemDelegate,
                             QToolTip, QWidget)
from PyQt5.QtWidgets import QGraphicsDropShadowEffect, QGraphicsEffect

import library as L

BG, PANEL, RAISED, LINE = "#08090c", "#13151a", "#1c1f26", "#2a2e37"
TEXT, SOFT, DIM = "#f6f5f3", "#c3c6cd", "#a4a9b3"
ACCENT = "#7fd8c0"
FONT, DISPLAY = "text", "display"  # roles; ui_font picks the real face
FONTS = L.APP / "fonts"
HAVE_INTER = False
# Static Inter files, one per weight. Windows' own Segoe UI Variable is a variable font, and Qt 5 fakes
# its bold weights by smearing the regular one, which is what made the text look off.
FACES = {FONT: {QFont.Normal: "Inter", QFont.Medium: "Inter Medium", QFont.DemiBold: "Inter SemiBold",
                QFont.Bold: "Inter"},
         DISPLAY: {QFont.Normal: "Inter", QFont.Medium: "Inter Medium", QFont.DemiBold: "Inter Display SemiBold",
                   QFont.Bold: "Inter Display", QFont.ExtraBold: "Inter Display ExtraBold"}}
ICONS = "Segoe Fluent Icons"
PLAY, PAUSE, PREV, NEXT, VOLUME = chr(0xF5B0), chr(0xF8AE), chr(0xF8AC), chr(0xF8AD), chr(0xE767)
MUTED = chr(0xE74F)
SEARCH, STAR, STAR_OFF, DELETE, OPEN, INFO, DOWNLOAD = ("", "", "", "", "", "",
                                                        "")
KIND_ICON = {"Songs": "", "Videos": "", "SFX": "", "Images": "", "Files": "",
             "all": "", "recent": "", "fav": "", "link": ""}
KIND_NAME = {"SFX": "Sound FX"}
REPEAT_ALL, REPEAT_ONE, SOUND, GEAR = chr(0xE8EE), chr(0xE8ED), chr(0xE9E9), chr(0xE713)
STOP, TICK, RETRY, GLOBE, CHEVRON = chr(0xE71A), chr(0xE73E), chr(0xE72C), chr(0xE774), chr(0xE76C)


def load_fonts():
    """Call once the QApplication exists."""
    global HAVE_INTER
    from PyQt5.QtGui import QFontDatabase
    for f in sorted(FONTS.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))
    HAVE_INTER = "Inter" in QFontDatabase().families()


def face(role, weight):
    """(family, weight) for a role and weight, falling back to plain Segoe UI."""
    if not HAVE_INTER:
        return "Segoe UI", weight
    faces = FACES[role]
    best = min(faces, key=lambda w: abs(w - weight))
    return faces[best], best


def stylesheet():
    text, semi, medium = face(FONT, QFont.Normal)[0], face(FONT, QFont.DemiBold)[0], face(FONT, QFont.Medium)[0]
    head, big = face(DISPLAY, QFont.Bold)[0], face(DISPLAY, QFont.DemiBold)[0]
    return CSS.format(TEXTFACE=text, SEMI=semi, MEDIUM=medium, HEAD=head, BIG=big, BOLD="700")


CSS = f"""
* {{{{ font-family:'{{TEXTFACE}}','Segoe UI'; font-size:13px; color:{TEXT}; }}}}
QDialog, QMessageBox {{{{ background:{PANEL}; }}}}
QLineEdit {{{{ background:{RAISED}; border:1px solid transparent; border-radius:8px; padding:7px 10px;
            selection-background-color:#3b5f57; }}}}
QLineEdit#search {{{{ background:rgba(255,255,255,18); border:1px solid rgba(255,255,255,28); border-radius:22px; padding:11px 44px 11px 44px; font-size:15px; }}}}
QPushButton#searchclear {{{{ background:transparent; border:none; border-radius:14px; padding:0; color:{DIM};
                           font-family:'{ICONS}'; font-size:12px; }}}}
QPushButton#searchclear:hover {{{{ background:rgba(255,255,255,26); color:{TEXT}; }}}}
QPushButton#searchclear:pressed {{{{ background:rgba(255,255,255,16); }}}}
QLineEdit:focus {{{{ border-color:#4c525c; }}}}
QListWidget, QListView {{{{ background:transparent; border:none; outline:none; }}}}
QDialog QListWidget::item {{{{ padding:6px 8px; border-radius:8px; }}}}
QDialog QListWidget::item:hover {{{{ background:{PANEL}; }}}}
QDialog QListWidget::item:selected {{{{ background:{RAISED}; color:{TEXT}; }}}}
QPushButton {{{{ background:rgba(255,255,255,20); border:1px solid transparent; border-radius:16px; padding:8px 16px; }}}}
QPushButton:hover {{{{ background:rgba(255,255,255,36); }}}}
QPushButton:pressed {{{{ background:rgba(255,255,255,14); }}}}
QPushButton:focus {{{{ border-color:#5b626d; }}}}
QPushButton:checked {{{{ background:{TEXT}; color:{BG}; }}}}
QPushButton#primary {{{{ background:{ACCENT}; color:#0c1a16; font-family:'{{SEMI}}'; }}}}
QPushButton#primary:hover {{{{ background:#9ae6d1; }}}}
QPushButton#byline {{{{ background:transparent; color:{SOFT}; padding:2px 0; font-size:16px; border-radius:0; }}}}
QPushButton#byline:hover {{{{ color:{TEXT}; text-decoration:underline; }}}}
QPushButton#weblink {{{{ background:transparent; color:{SOFT}; padding:4px 12px; }}}}
QPushButton#weblink:hover {{{{ color:{TEXT}; text-decoration:underline; }}}}
QPushButton#quiet {{{{ background:transparent; color:{SOFT}; }}}}
QPushButton#quiet:hover {{{{ background:rgba(228,92,92,46); color:#ffb4ae; }}}}
QComboBox {{{{ background:rgba(255,255,255,20); border:1px solid rgba(255,255,255,26); border-radius:16px;
              padding:7px 34px 7px 14px; min-width:110px; }}}}
QComboBox:hover {{{{ background:rgba(255,255,255,34); }}}}
QComboBox:disabled {{{{ color:{DIM}; background:rgba(255,255,255,10); }}}}
QComboBox::drop-down {{{{ border:none; width:30px; }}}}
QComboBox::down-arrow {{{{ image:none; width:0; height:0; }}}}
QComboBox QLineEdit {{{{ border:none; background:transparent; padding:0; }}}}
QComboBox QAbstractItemView {{{{ background:{RAISED}; border:1px solid rgba(255,255,255,30); border-radius:12px; padding:6px;
                               outline:none; }}}}
QComboBox QAbstractItemView::item {{{{ padding:8px 12px; border-radius:8px; min-height:18px; color:{SOFT}; }}}}
QComboBox QAbstractItemView::item:hover {{{{ background:rgba(255,255,255,22); color:{TEXT}; }}}}
QComboBox QAbstractItemView::item:selected {{{{ background:rgba(255,255,255,30); color:{TEXT}; }}}}
QMenu#fancy {{{{ background:transparent; border:none; padding:8px; }}}}
QMenu#fancy::item {{{{ padding:8px 30px 8px 40px; }}}}
QMenu#fancy::separator {{{{ height:9px; }}}}
QMenu {{{{ background:{RAISED}; border:1px solid {LINE}; padding:6px; }}}}
QMenu::item {{{{ padding:7px 26px 7px 14px; border-radius:6px; }}}}
QMenu::item:selected {{{{ background:#343942; }}}}
QMenu::item:disabled {{{{ color:{DIM}; }}}}
QMenu::separator {{{{ height:1px; background:{LINE}; margin:5px 8px; }}}}
QToolTip {{{{ background:{RAISED}; color:{TEXT}; border:1px solid {LINE}; padding:4px; }}}}
QScrollBar:vertical {{{{ background:transparent; width:6px; }}}}
QScrollBar::handle:vertical {{{{ background:rgba(255,255,255,38); border-radius:3px; min-height:36px; }}}}
QScrollBar::handle:vertical:hover {{{{ background:rgba(255,255,255,80); }}}}
QScrollBar::add-line, QScrollBar::sub-line {{{{ height:0; }}}}
QScrollBar::add-page, QScrollBar::sub-page {{{{ background:transparent; }}}}
QLabel {{{{ background:transparent; }}}}
QLabel#dim {{{{ color:{DIM}; }}}}
QLabel#soft {{{{ color:{SOFT}; }}}}
QLabel#heading {{{{ font-family:'{{HEAD}}','Segoe UI'; font-size:36px; font-weight:{{BOLD}}; }}}}
QLabel#big {{{{ font-family:'{{BIG}}','Segoe UI'; font-size:21px; }}}}
QLabel#artist {{{{ font-size:14px; color:{SOFT}; }}}}
QLabel#nowtitle {{{{ font-family:'{{SEMI}}'; font-size:14px; }}}}
QSlider::groove:horizontal {{{{ height:4px; background:rgba(255,255,255,40); border-radius:2px; }}}}
QSlider::sub-page:horizontal {{{{ background:{SOFT}; border-radius:2px; }}}}
QSlider::handle:horizontal {{{{ background:{TEXT}; width:12px; height:12px; margin:-4px 0; border-radius:6px; }}}}
QPushButton#chip {{{{ background:rgba(255,255,255,14); border:1px solid rgba(255,255,255,22); border-radius:14px;
                    padding:6px 4px; font-size:12px; }}}}
QPushButton#chip:hover {{{{ background:rgba(255,255,255,30); }}}}
QPushButton#chip:checked {{{{ background:{TEXT}; color:{BG}; border-color:{TEXT}; font-family:'{{SEMI}}'; }}}}
QCheckBox {{{{ spacing:10px; padding:4px 0; }}}}
QCheckBox::indicator {{{{ width:16px; height:16px; border-radius:5px; border:1px solid rgba(255,255,255,70);
                        background:rgba(255,255,255,12); }}}}
QCheckBox::indicator:checked {{{{ background:{ACCENT}; border-color:{ACCENT}; }}}}
QLabel#toast {{{{ background:rgba(18,20,26,238); border:1px solid rgba(255,255,255,40); border-radius:15px;
                 padding:7px 16px; color:{TEXT}; }}}}
QLabel#dialoghead {{{{ font-family:'{{HEAD}}','Segoe UI'; font-size:28px; font-weight:{{BOLD}}; }}}}
QLabel#section {{{{ font-family:'{{SEMI}}'; font-size:11px; color:{DIM}; }}}}
QLabel#settitle {{{{ font-family:'{{MEDIUM}}'; font-size:14px; color:{TEXT}; }}}}
QLabel#key {{{{ font-family:'{{SEMI}}'; font-size:11px; color:{TEXT}; background:rgba(255,255,255,18);
               border:1px solid rgba(255,255,255,44); border-bottom:2px solid rgba(255,255,255,30); border-radius:6px;
               padding:2px 7px; }}}}
QLabel#plus {{{{ font-size:11px; }}}}
QPushButton#tab {{{{ background:rgba(255,255,255,14); border:1px solid rgba(255,255,255,24); border-radius:16px;
                   padding:7px 18px; margin-left:6px; }}}}
QPushButton#tab:hover {{{{ background:rgba(255,255,255,30); }}}}
QPushButton#tab:checked {{{{ background:{TEXT}; color:{BG}; border-color:{TEXT}; font-family:'{{SEMI}}'; }}}}
QScrollArea#notes, QWidget#notesbox {{{{ background:transparent; }}}}
QLabel#fxhead {{{{ font-family:'{{BIG}}','Segoe UI'; font-size:17px; }}}}
QLabel#fxvalue {{{{ font-family:'{{MEDIUM}}'; color:{TEXT}; }}}}
"""



# Secondary text takes a little of the cover's colour, so it sits in the light instead of on top of it.
_TINT = {"soft": QColor(SOFT), "dim": QColor(DIM)}


def soft():
    return QColor(_TINT["soft"])


def dim():
    return QColor(_TINT["dim"])


def accent():
    return QColor(_TINT.get("accent", QColor(ACCENT)))


def set_tint(accent):
    _TINT["accent"] = QColor(accent)
    white = QColor("#ffffff")
    s, d = mix(white, accent, 0.26), mix(white, accent, 0.34)
    s.setAlpha(222)
    d.setAlpha(158)
    _TINT["soft"], _TINT["dim"] = s, d


def css_color(c):
    return f"rgba({c.red()},{c.green()},{c.blue()},{c.alpha()})"


def size_text(n):
    return f"{n / 2**30:.1f} GB" if n > 2**30 else f"{n / 2**20:.1f} MB"


def age_text(t):
    d = time.time() - t
    if d < 3600:
        return f"{max(1, int(d // 60))} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 86400 * 14:
        return f"{int(d // 86400)} d ago"
    return time.strftime("%d %b %Y", time.localtime(t))


def clock(ms):
    s = max(0, ms) // 1000
    return f"{s // 60}:{s % 60:02d}"


def is_video(path):
    return os.path.splitext(path)[1].lower() in L.VIDEO


def is_audio(path):
    return os.path.splitext(path)[1].lower() in L.AUDIO


_fonts = {}


def ui_font(px, weight=QFont.Normal, family=FONT):
    # painted widgets ask for the same few fonts on every frame: build each once, hand out copies
    key = (px, weight, family, HAVE_INTER)
    f = _fonts.get(key)
    if f is None:
        fam, wt = face(family, weight) if family in FACES else (family, weight)
        f = _fonts[key] = QFont(fam)
        f.setPixelSize(px)
        f.setWeight(wt)
        if fam == ICONS:
            f.setStyleStrategy(QFont.NoSubpixelAntialias)
    return QFont(f)


def rounded_path(rect, radius):
    path = QPainterPath()
    path.addRoundedRect(QRectF(rect), radius, radius)
    return path


def rounded(pm, w, h, radius, dpr=1.0):
    """Cover cropped to a rounded w x h. With dpr, made at the screen's real pixel size, so painting never rescales it."""
    w2, h2 = (w, h) if dpr == 1 else (max(1, round(w * dpr)), max(1, round(h * dpr)))
    pm = pm.scaled(w2, h2, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    out = QPixmap(w2, h2)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setClipPath(rounded_path(QRect(0, 0, w2, h2), radius * w2 / w))
    p.drawPixmap((w2 - pm.width()) // 2, (h2 - pm.height()) // 2, pm)
    p.end()
    if dpr != 1:
        out.setDevicePixelRatio(dpr)
    return out


TILES = ["#31566b", "#6b3f55", "#4d6233", "#735b2c", "#46498a", "#2c6a5f", "#7c4a34", "#5c437a"]


def tile_color(text):
    return QColor(TILES[sum(map(ord, text)) % len(TILES)])


def initials_tile(p, rect, text, radius, px):
    """Stand-in cover when a song has no artwork."""
    base = tile_color(text)
    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0, base.lighter(125))
    grad.setColorAt(1, base.darker(135))
    p.fillPath(rounded_path(rect, radius), grad)
    words = ["".join(c for c in w if c.isalnum()) for w in text.split()]
    label = "".join(w[0] for w in words if w)[:2].upper() or "?"
    p.setFont(ui_font(px, QFont.DemiBold, DISPLAY))
    p.setPen(QColor(255, 255, 255, 215))
    p.drawText(rect, Qt.AlignCenter, label)


def tile_pixmap(text, w, h, radius, px):
    pm = QPixmap(w, h)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    initials_tile(p, QRect(0, 0, w, h), text, radius, px)
    p.end()
    return pm


def accent_from(pm):
    """The most characterful colour in a cover, lifted until it reads on near-black."""
    img = pm.scaled(24, 24, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).toImage()
    buckets = {}
    for x in range(24):
        for y in range(24):
            c = QColor(img.pixel(x, y))
            h, s, l, _ = c.getHslF()
            if h < 0 or l < 0.1 or l > 0.93:
                continue
            weight = s * (1 - abs(l - 0.5))
            b = buckets.setdefault(int(h * 12) % 12, [0, 0, 0])
            b[0] += weight
            b[1] += h * weight
            b[2] += s * weight
    if not buckets:
        return QColor("#d9d7d2")
    total, h, s = max(buckets.values())
    if total < 6:  # basically a black-and-white cover
        return QColor("#d9d7d2")
    return QColor.fromHslF(min(1, h / total), min(0.95, max(0.68, s / total * 1.25)), 0.68)


def wash_from(pm):
    """A soft blurred version of a cover: shrink hard, then let smooth scaling do the blur."""
    tiny = pm.scaled(10, 10, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return tiny.scaled(90, 90, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def alpha(color, a):
    c = QColor(color)
    c.setAlpha(int(max(0, min(255, a))))
    return c


def partner(color):
    """A neighbouring hue, so glows blend between two colours instead of being flat."""
    h, s, l, _ = color.getHslF()
    if s < 0.12 or h < 0:
        return QColor(color)
    return QColor.fromHslF((h + 0.11) % 1.0, min(1.0, s * 1.05), l)


def mix(a, b, t):
    return QColor(*(int(x + (y - x) * t) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))


_noise = None


def noise():
    """Faint grain: stops big dark gradients from showing bands."""
    global _noise
    if _noise is None:
        raw = os.urandom(128 * 128)
        img = QImage(128, 128, QImage.Format_ARGB32)
        for i, v in enumerate(raw):
            img.setPixel(i % 128, i // 128, QColor(255, 255, 255, v % 7).rgba())
        _noise = QPixmap.fromImage(img)
    return _noise


def glow_spot(p, center, radius, color, strength):
    g = QRadialGradient(QPointF(center), radius)
    g.setColorAt(0, alpha(color, strength))
    g.setColorAt(0.45, alpha(color, strength * 0.38))
    g.setColorAt(1, alpha(color, 0))
    p.fillRect(QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2), g)


def ambient(size, wash, color):
    """The light behind the whole window, rendered small and scaled up."""
    w, h = max(1, size.width() // 4), max(1, size.height() // 4)
    pm = QPixmap(w, h)
    pm.fill(QColor(BG))
    p = QPainter(pm)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    if wash:
        p.setOpacity(0.20)
        p.drawPixmap(QRect(-w // 6, -h // 4, w + w // 3, h + h // 2), wash)
        p.setOpacity(1)
    two = partner(color)
    glow_spot(p, QPointF(w * 0.88, h * 0.16), w * 0.55, color, 135)
    glow_spot(p, QPointF(w * 0.40, h * 1.02), w * 0.52, two, 112)
    glow_spot(p, QPointF(w * 0.02, h * 0.05), w * 0.38, color, 78)
    p.fillRect(pm.rect(), QColor(8, 9, 12, 48))
    p.end()
    out = pm.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    p = QPainter(out)
    p.drawTiledPixmap(out.rect(), noise())
    p.end()
    return out


def glass(p, rect, radius, fill=14, edge=44):
    """Frosted panel: thin white fill, light catching the top edge."""
    r = QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5)
    body = QLinearGradient(r.topLeft(), r.bottomLeft())
    body.setColorAt(0, QColor(255, 255, 255, fill + 8))
    body.setColorAt(1, QColor(255, 255, 255, max(0, fill - 5)))
    path = rounded_path(r, radius)
    p.fillPath(path, QColor(6, 7, 10, 96))
    p.fillPath(path, body)
    rim = QLinearGradient(r.topLeft(), r.bottomLeft())
    rim.setColorAt(0, QColor(255, 255, 255, edge))
    rim.setColorAt(0.4, QColor(255, 255, 255, 16))
    rim.setColorAt(1, QColor(255, 255, 255, 10))
    p.setPen(QPen(QBrush(rim), 1))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)


class CachedShadow(QGraphicsDropShadowEffect):
    """A drop shadow that keeps its last result. Qt blurs again every time anything under the widget repaints
    (each frame of scrolling the list, for the big heading's glow); this only blurs when the widget itself changed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._key, self._out = None, None

    def draw(self, p):
        if self.blurRadius() <= 0 and self.offset().isNull():
            return super().draw(p)
        pm, at = self.sourcePixmap(Qt.DeviceCoordinates, QGraphicsEffect.PadToEffectiveBoundingRect)
        if pm.isNull():
            return
        key = (pm.toImage(), pm.devicePixelRatioF(), self.color().rgba(), self.blurRadius(), self.offset())
        if self._key is None or key[1:] != self._key[1:] or key[0] != self._key[0]:
            out = QPixmap(pm.size())
            out.setDevicePixelRatio(pm.devicePixelRatioF())
            out.fill(Qt.transparent)
            q = QPainter(out)
            # Qt's own drawing, shifted so the spot it would paint at lands on our pixmap's corner.
            # (It resets the world transform, so the shift goes in the window / viewport mapping instead.)
            q.setWindow(QRect(at.x(), at.y(), 1000, 1000))
            q.setViewport(QRect(0, 0, 1000, 1000))
            super().draw(q)
            q.end()
            self._key, self._out = key, out
        t = p.worldTransform()
        p.setWorldTransform(QTransform())
        p.drawPixmap(at, self._out)
        p.setWorldTransform(t)


class Glass(QFrame):
    def __init__(self, radius=22):
        super().__init__()
        self.radius = radius

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        glass(p, self.rect(), self.radius)


def lit_row(p, rect, color, radius):
    """Selected entry: colour pours in from the left and fades out."""
    r = QRectF(rect)
    g = QLinearGradient(r.topLeft(), r.topRight())
    g.setColorAt(0, alpha(color, 92))
    g.setColorAt(0.55, alpha(color, 30))
    g.setColorAt(1, alpha(color, 12))
    path = rounded_path(r, radius)
    p.fillPath(path, g)
    rim = QLinearGradient(r.topLeft(), r.topRight())
    rim.setColorAt(0, alpha(color, 170))
    rim.setColorAt(0.6, alpha(color, 30))
    rim.setColorAt(1, alpha(color, 10))
    p.setPen(QPen(QBrush(rim), 1))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)


def app_icon():
    icon = QIcon()
    for px in (16, 32, 64, 256):
        pm = QPixmap(px, px)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(px / 64, px / 64)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(RAISED))
        p.drawRoundedRect(2, 2, 60, 60, 14, 14)
        p.setBrush(QColor(ACCENT))
        for i, h in enumerate((18, 36, 26, 42, 14)):
            p.drawRoundedRect(11 + i * 9, 32 - h // 2, 6, h, 3, 3)
        p.end()
        icon.addPixmap(pm)
    return icon


def dark_titlebar(widget):
    """Windows 11: dark caption in the same colour as the window."""
    try:
        hwnd, dwm = int(widget.winId()), ctypes.windll.dwmapi
        c = QColor(BG)
        for attr, value in ((20, 1), (35, c.red() | c.green() << 8 | c.blue() << 16)):
            v = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), attr, ctypes.byref(v), 4)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# Columns: one layout shared by the header and the rows
# --------------------------------------------------------------------------- #

PAD, COVER, ROW_H = 12, 44, 62


_columns = {}


def columns(width, mode):
    """[(key, label, x, width, right-aligned)] for a given list width. Asked for by every row painted: remembered."""
    out = _columns.get((width, mode))
    if out is None:
        if len(_columns) > 400:
            _columns.clear()
        out = _columns[width, mode] = _layout_columns(width, mode)
    return out


def _layout_columns(width, mode):
    cover_w = 74 if mode == "video" else COVER
    x0 = PAD + cover_w + 14
    if mode == "video":
        fixed = [("category", "Folder", 130, False), ("added", "Added", 92, False), ("size", "Size", 70, True)]
        flex = [("title", "Title", 1.0)]
        if width < 520:
            fixed.pop(0)
    else:
        last = ("added", "Added", 92, False) if mode == "category" else ("category", "Category", 132, False)
        fixed = [last, ("length", "Length", 56, True)]
        flex = [("title", "Title", 1.5), ("artist", "Artist", 1.0), ("album", "Album", 1.0)]
        if width < 660:
            fixed.pop(0)
        if width < 400:
            flex.pop()
    room = max(120, width - x0 - PAD - sum(f[2] for f in fixed))
    total, x, out = sum(f[2] for f in flex), x0, []
    for key, label, share in flex:
        w = int(room * share / total)
        out.append((key, label, x, w, False))
        x += w
    for key, label, w, right in fixed:
        out.append((key, label, x, w, right))
        x += w
    return out


class Header(QWidget):
    sort = pyqtSignal(str)

    def __init__(self, win):
        super().__init__()
        self.win, self.hover = win, None
        self.setFixedHeight(30)
        self.setMouseTracking(True)

    def cols(self):
        return columns(self.win.list.viewport().width(), self.win.mode())

    def at(self, x):
        return next((c[0] for c in self.cols() if c[2] <= x < c[2] + c[3]), None)

    def mouseMoveEvent(self, e):
        self.hover = self.at(e.x())
        self.setCursor(Qt.PointingHandCursor if self.hover else Qt.ArrowCursor)
        self.update()

    def leaveEvent(self, e):
        self.hover = None
        self.update()

    def mouseReleaseEvent(self, e):
        key = self.at(e.x())
        if key and e.button() == Qt.LeftButton:
            self.sort.emit(key)

    def paintEvent(self, _):
        p = QPainter(self)
        key, down = self.win.sort_by
        for k, label, x, w, right in self.cols():
            on = k == key
            p.setFont(ui_font(12, QFont.DemiBold if on else QFont.Normal))
            p.setPen((QColor(TEXT) if on or k == self.hover else dim()))
            text = label + (("  ↓" if down else "  ↑") if on else "")
            p.drawText(QRect(x, 0, w - 10 if not right else w, self.height()),
                       Qt.AlignVCenter | (Qt.AlignRight if right else Qt.AlignLeft), text)
        # the rule under the titles takes the song's colour like the rest, strongest on the left, fading out
        c = QColor(getattr(self.win, "accent", None) or accent())
        g = QLinearGradient(PAD, 0, self.width() - PAD, 0)
        g.setColorAt(0, alpha(c, 150))
        g.setColorAt(0.5, alpha(c, 60))
        g.setColorAt(1, alpha(c, 0))
        p.fillRect(PAD, self.height() - 1, self.width() - 2 * PAD, 1, QBrush(g))


class Row(QStyledItemDelegate):
    def __init__(self, win):
        super().__init__(win)
        self.win = win

    def sizeHint(self, option, index):
        return QSize(100, ROW_H)

    def cover_rect(self, rect):
        w = 74 if self.win.mode() == "video" else COVER
        return QRect(rect.left() + PAD, rect.top() + (ROW_H - COVER) // 2, w, COVER)

    def paint(self, p, opt, index):
        item, win = index.data(Qt.UserRole), self.win
        picked, hover = opt.state & QStyle.State_Selected, opt.state & QStyle.State_MouseOver
        active = item.path == win.current
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if picked:
            lit_row(p, opt.rect.adjusted(2, 2, -3, -2), win.accent, 14)
        elif hover:
            p.fillPath(rounded_path(opt.rect.adjusted(2, 2, -3, -2), 14), QColor(255, 255, 255, 16))
        box = self.cover_rect(opt.rect)
        dpr = p.device().devicePixelRatioF()
        pm = win.row_cover(item, box.width(), box.height(), dpr)
        if pm:
            p.drawPixmap(box, pm)
        elif is_audio(item.path):
            initials_tile(p, box, win.title(item), 9, 16)
        else:
            p.fillPath(rounded_path(box, 9), QColor(RAISED))
            p.setFont(ui_font(17, family=ICONS))
            p.setPen(dim())
            p.drawText(box, Qt.AlignCenter, KIND_ICON.get(item.kind, KIND_ICON["Files"]))
        playing = active and win.playing()
        playable = is_audio(item.path) or is_video(item.path)
        if active or (hover and playable):
            p.fillPath(rounded_path(box, 9), QColor(0, 0, 0, 150))
            if active:
                glow_spot(p, box.center(), 26, win.accent, 80 + 120 * win.bars[0])
            if playing and not (hover and win.over_cover):
                p.setPen(Qt.NoPen)
                p.setBrush(win.accent)
                for i in range(5):
                    h = 4 + 20 * win.bars[i]
                    p.drawRoundedRect(QRectF(box.center().x() - 13 + i * 5.6, box.center().y() + 0.5 - h / 2, 3.4, h), 1.7, 1.7)
            else:
                p.setFont(ui_font(16, family=ICONS))
                p.setPen(QColor("#ffffff"))
                p.drawText(box, Qt.AlignCenter, PAUSE if playing else PLAY)
        m = win.meta.get(item.fid)
        sec = m.get("duration") or 0
        values = {"title": win.title(item), "artist": m.get("artist") or "", "album": m.get("album") or "",
                  "category": item.category.replace("/", " › ") if not item.linked
                  else os.path.basename(os.path.dirname(item.path)),
                  "added": age_text(item.mtime), "size": size_text(item.size),
                  "length": clock(sec * 1000) if sec and is_audio(item.path) else ""}
        for key, _, x, w, right in columns(opt.rect.width(), win.mode()):
            r = QRect(opt.rect.left() + x, opt.rect.top(), w - (0 if right else 14), ROW_H)
            if key == "title":
                if win.lib.is_fav(item.path):
                    p.setFont(ui_font(11, family=ICONS))
                    p.setPen(QColor(win.accent if active else "#e8c468"))
                    p.drawText(QRect(r.left(), r.top(), 16, ROW_H), Qt.AlignVCenter | Qt.AlignLeft, STAR)
                    r.setLeft(r.left() + 19)
                if item.fid in win.multi and not item.linked:
                    p.setFont(ui_font(11, family=ICONS))
                    p.setPen(dim())
                    p.drawText(QRect(r.left(), r.top(), 16, ROW_H), Qt.AlignVCenter | Qt.AlignLeft, chr(0xE71B))
                    r.setLeft(r.left() + 19)
                p.setFont(ui_font(14, QFont.Medium))
                p.setPen(win.accent if active else QColor(TEXT))
            else:
                p.setFont(ui_font(13))
                p.setPen((soft() if key in ("artist", "album") else dim()))
            # Measuring, cutting and laying out text is most of what painting a row costs, so each cell's text is
            # laid out once (QStaticText) and placed where drawText(rect, AlignVCenter | Left/Right) would put it.
            ek = (values[key], r.width(), key == "title", dpr)
            got = _cells.get(ek)
            if got is None:
                if len(_cells) > 20000:
                    _cells.clear()
                fm = p.fontMetrics()
                text = fm.elidedText(values[key], Qt.ElideRight, r.width())
                st = None
                raw = _raw.get(ek[2:])
                if raw is None:
                    raw = _raw[ek[2:]] = QRawFont.fromFont(p.font())
                # text needing other fonts (emoji, symbols, fancy letters) is placed a hair differently: drawText
                if all(raw.supportsCharacter(ord(c)) and unicodedata.category(c)[0] not in "MC" for c in text):
                    st = QStaticText(text)
                    st.setTextFormat(Qt.PlainText)
                    st.prepare(QTransform(), p.font())
                got = _cells[ek] = (st, text, st.size().width() if st else 0, fm.height())
            st, text, tw, th = got
            if st is None:
                p.drawText(r, Qt.AlignVCenter | (Qt.AlignRight if right else Qt.AlignLeft), text)
            else:
                p.drawStaticText(QPointF(r.right() + 1 - tw if right else r.left(), r.top() + (ROW_H - th) / 2), st)
        p.restore()


_cells = {}  # (text, width, title font?, dpr) -> (laid-out text or None, text cut to fit, width, height), for Row
_raw = {}  # (title font?, dpr) -> QRawFont: which characters the font itself has


class RailRow(QStyledItemDelegate):
    """Sidebar entry: icon, name, count."""
    def __init__(self, win):
        super().__init__(win)
        self.win = win

    KEY, COUNT, ICON, LEVEL = Qt.UserRole, Qt.UserRole + 1, Qt.UserRole + 2, Qt.UserRole + 3

    def sizeHint(self, option, index):
        if index.data(self.KEY) is None:
            return QSize(10, 12)
        return QSize(10, 40 if index.data(self.LEVEL) == 0 else 32)

    def paint(self, p, opt, index):
        if index.data(self.KEY) is None:
            return
        picked, hover = opt.state & QStyle.State_Selected, opt.state & QStyle.State_MouseOver
        top = index.data(self.LEVEL) == 0
        count = index.data(self.COUNT)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = opt.rect.adjusted(0, 1, 0, -1)
        level = index.data(self.LEVEL) or 0
        indent = 16 * max(0, level - 1)
        if getattr(self.win, "drop_row", None) == index.row():
            lit_row(p, r, self.win.accent, 12)
            p.setPen(QPen(self.win.accent, 1.4, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawPath(rounded_path(QRectF(r).adjusted(1, 1, -1, -1), 11))
        elif picked:
            lit_row(p, r, self.win.accent, 12)
        elif hover:
            p.fillPath(rounded_path(r, 12), QColor(255, 255, 255, 16))
        if level > 1:  # a thin guide shows which folder a subfolder sits in
            p.fillRect(QRectF(r.left() + 46 + indent - 16 - 8, r.top() + 6, 1, r.height() - 12), QColor(255, 255, 255, 30))
        if top:
            p.setFont(ui_font(15, family=ICONS))
            p.setPen(self.win.accent if picked else soft())
            p.drawText(QRect(r.left() + 10, r.top(), 22, r.height()), Qt.AlignCenter, index.data(self.ICON))
        cr = QRect(r.right() - 48, r.top(), 38, r.height())
        if count is not None:
            p.setFont(ui_font(12))
            p.setPen(dim())
            p.drawText(cr, Qt.AlignVCenter | Qt.AlignRight, str(count))
        p.setFont(ui_font(14 if top else 13, QFont.Medium if top else QFont.Normal))
        p.setPen((QColor(TEXT) if picked or top else soft()))
        tr = QRect(r.left() + 42 + indent, r.top(), cr.left() - r.left() - 42 - indent + (12 if count is not None else 44),
                   r.height())
        p.drawText(tr, Qt.AlignVCenter | Qt.AlignLeft,
                   p.fontMetrics().elidedText(index.data(Qt.DisplayRole), Qt.ElideRight, tr.width()))
        p.restore()


class IconButton(QPushButton):
    def __init__(self, glyph, tip, px=15, size=36):
        super().__init__()
        self.glyph, self.px, self.disc, self.pulse, self.lit = glyph, px, None, 0.0, None
        self.setFixedSize(size, size)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        color = soft()
        if self.disc:
            mid, edge = QPointF(self.rect().center()) + QPointF(0.5, 0.5), self.width() / 2
            glow_spot(p, mid, edge, self.disc, min(255, 90 + 165 * self.pulse + (40 if self.underMouse() else 0)))
            rad = edge * (0.62 + 0.05 * self.pulse)
            g = QLinearGradient(mid - QPointF(rad, rad), mid + QPointF(rad, rad))
            g.setColorAt(0, self.disc.lighter(118))
            g.setColorAt(1, partner(self.disc))
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawEllipse(mid, rad, rad)
            color = QColor("#101214")
        elif self.lit is not None:  # a switch that is on: coloured, with a little light under it
            glow_spot(p, QPointF(self.rect().center()), self.width() * 0.55, self.lit, 110 if self.underMouse() else 70)
            color = mix(self.lit, QColor("#ffffff"), 0.25)
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawEllipse(QPointF(self.width() / 2, self.height() - 4.5), 2, 2)
        elif self.underMouse():
            color = QColor(TEXT)
        p.setFont(ui_font(self.px, family=ICONS))
        p.setPen(color)
        p.drawText(self.rect(), Qt.AlignCenter, self.glyph)


class ListenRow(QWidget):
    """One thing that is playing elsewhere, with a download button."""
    get = pyqtSignal(object)
    show_it = pyqtSignal(object)
    pick = pyqtSignal(object)  # clicked the song itself: control it from the player bar
    toggle = pyqtSignal(object)  # double-clicked it: play / pause

    def __init__(self):
        super().__init__()
        self.track, self.state, self.text, self.pm, self.color = None, "idle", "", None, QColor(ACCENT)
        self.focused, self.path, self.press = False, "", None  # path: the library file, once it's downloaded
        self.setFixedHeight(58)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    def set(self, track, state, text, color, path=""):
        if track.cover and (self.pm is None or self.track is None or self.track.key != track.key
                            or len(self.track.cover) != len(track.cover)):
            pm = QPixmap()
            self.pm = rounded(pm, 42, 42, 9) if pm.loadFromData(track.cover) else None
        elif not track.cover:
            self.pm = None
        self.track, self.state, self.text, self.color = track, state, text, color
        self.path = path if state == "have" and path and os.path.isfile(path) else ""
        tip = {"have": "Already in your library: the tick shows it. Drag the song into another app", "busy": "Downloading",
               "failed": text + " The button tries again"}.get(state, "The button downloads it")
        self.setToolTip(f"{track.label}" + chr(10) + f"Click to control {track.app} from the player, double-click to "
                        "play / pause" + chr(10) + tip)
        self.setAccessibleName(f"{track.label}: {tip}")
        self.update()

    def enterEvent(self, _):
        self.update()

    def leaveEvent(self, _):
        self.update()

    def on_button(self, pos):
        return pos.x() >= self.width() - 46

    def mousePressEvent(self, e):
        self.press = e.pos() if e.button() == Qt.LeftButton else None

    def mouseMoveEvent(self, e):
        self.update()
        if (self.press is not None and e.buttons() & Qt.LeftButton and self.path
                and (e.pos() - self.press).manhattanLength() >= QApplication.startDragDistance()):
            self.press = None
            self.drag_out()

    def drag_out(self):
        """Downloaded: the song drags out like one from the list, straight into an editor or a folder."""
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(self.path)])
        drag = QDrag(self)
        drag.setMimeData(mime)
        if self.pm:
            drag.setPixmap(self.pm)
            drag.setHotSpot(self.pm.rect().center())
        self.ignore_release = True  # a drag isn't a click
        drag.exec_(Qt.CopyAction | Qt.LinkAction, Qt.CopyAction)  # never moves the library file
        self.ignore_release = False
        self.update()

    def mouseDoubleClickEvent(self, e):
        self.press = None
        if e.button() == Qt.LeftButton and self.track and not self.on_button(e.pos()):
            self.toggle.emit(self.track)
            self.ignore_release = True

    def mouseReleaseEvent(self, e):
        self.press = None
        if getattr(self, "ignore_release", False):  # the second half of a double-click
            self.ignore_release = False
            return
        if e.button() == Qt.LeftButton and self.rect().contains(e.pos()) and self.track:
            if not self.on_button(e.pos()):
                self.pick.emit(self.track)
            elif self.state == "have":
                self.show_it.emit(self.track)
            elif self.state != "busy":
                self.get.emit(self.track)

    def paintEvent(self, _):
        t = self.track
        if not t:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.focused:  # this is what the player bar is controlling
            lit_row(p, QRectF(self.rect()).adjusted(0.5, 1.5, -0.5, -1.5), self.color, 13)
        elif self.underMouse():
            p.fillPath(rounded_path(self.rect().adjusted(0, 1, 0, -1), 13), QColor(255, 255, 255, 16))
        p.setOpacity(1.0 if t.playing or self.focused else 0.6)
        box = QRect(8, 8, 42, 42)
        if self.pm:
            p.drawPixmap(box, self.pm)
        else:
            initials_tile(p, box, t.title, 9, 15)
        w = self.width() - 60 - 44
        p.setFont(ui_font(13, QFont.DemiBold))
        p.setPen(QColor(TEXT))
        p.drawText(QRect(60, 10, w, 19), Qt.AlignVCenter, p.fontMetrics().elidedText(t.title, Qt.ElideRight, w))
        sub = self.text if self.state in ("busy", "failed") else f"{t.app}  ·  {t.artist}" if t.artist else t.app
        p.setFont(ui_font(12))
        p.setPen(QColor("#ffb4ae") if self.state == "failed" else self.color if self.state == "busy" else dim())
        p.drawText(QRect(60, 29, w, 18), Qt.AlignVCenter, p.fontMetrics().elidedText(sub, Qt.ElideRight, w))
        p.setOpacity(1)
        mid = QPointF(self.width() - 24, self.height() / 2)
        if self.state == "idle":
            glow_spot(p, mid, 26 if self.underMouse() else 20, self.color, 150)
            p.setPen(Qt.NoPen)
            p.setBrush(self.color)
            p.drawEllipse(mid, 14, 14)
        glyph = {"idle": DOWNLOAD, "have": chr(0xE73E), "busy": chr(0xE895), "failed": chr(0xE72C)}[self.state]
        p.setFont(ui_font(13, family=ICONS))
        p.setPen(QColor("#0c0e11") if self.state == "idle" else self.color)
        p.drawText(QRectF(mid.x() - 14, mid.y() - 14, 28, 28), Qt.AlignCenter, glyph)


class Wave(QWidget):
    seek = pyqtSignal(float)
    STEP, BAR = 5, 3

    def __init__(self):
        super().__init__()
        self.color = QColor(ACCENT)
        self.peaks, self.target, self.shown = b"", 0.0, 0.0
        self.grow, self.bass, self.energy, self.duration = 0.0, 0.0, 0.0, 0
        self.sparks, self.hover, self.hover_mix, self.last_bass, self.clock = [], None, 0.0, 0.0, 0.0
        self.setMinimumHeight(66)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Song position")

    # -- state -------------------------------------------------------------
    def load(self, peaks):
        self.peaks, self.grow = peaks, 0.0
        self.update()

    def clear(self):
        self.peaks, self.target, self.shown, self.grow = b"", 0.0, 0.0, 0.0
        self.sparks.clear()
        self.update()

    def tick(self, dt, pos, bass, energy):
        """One animation frame. Returns True while something is still moving."""
        self.clock += dt
        self.target = pos
        gap = self.target - self.shown
        if abs(gap) * self.width() < 3:
            self.shown = self.target  # normal playback: exact, never lagging behind the music
        else:
            self.shown += gap * (1 - math.exp(-dt * 14))  # seek: glide there
        # the beat only breathes through the playhead, smoothed so it never flickers
        self.bass += (bass - self.bass) * (1 - math.exp(-dt * 6))
        self.energy = energy
        if self.peaks:
            self.grow = min(1.0, self.grow + dt / 0.9)
        self.hover_mix += ((1.0 if self.hover is not None else 0.0) - self.hover_mix) * (1 - math.exp(-dt * 12))
        self.update()
        return 0 < self.grow < 1 or abs(gap) > 0.0005 or 0.01 < self.hover_mix < 0.99

    # -- painting ----------------------------------------------------------
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        w, h, mid = self.width(), self.height(), self.height() / 2
        cols = max(1, w // self.STEP)
        head = self.shown * w
        two = partner(self.color)
        lit = QLinearGradient(0, 0, max(40, head), 0)
        lit.setColorAt(0, two)
        lit.setColorAt(0.75, self.color)
        lit.setColorAt(1, mix(self.color, QColor("#ffffff"), 0.45))
        rest = QColor(255, 255, 255, 46)
        n, room = len(self.peaks), h - 22
        bars = []
        for i in range(cols):
            v = self.peaks[i * n // cols] / 255 if n else 0.0
            x = i * self.STEP
            # bars rise one after another when a song loads
            t = min(1.0, max(0.0, self.grow * 1.8 - 0.8 * i / cols))
            ease = 1 - (1 - t) ** 3
            bar = max(3.0, v * v * room * ease)
            bars.append((x, min(h - 8.0, bar), 0.0))
        p.setBrush(rest)
        for x, bar, _ in bars:
            if x + self.BAR > head:
                p.drawRoundedRect(QRectF(x, mid - bar / 2, self.BAR, bar), 1.5, 1.5)
        if self.hover is not None and self.hover * w > head:
            p.save()
            p.setClipRect(QRectF(head, 0, self.hover * w - head, h))
            p.setBrush(alpha(self.color, 120 * self.hover_mix))
            for x, bar, _ in bars:
                if head - 4 < x < self.hover * w:
                    p.drawRoundedRect(QRectF(x, mid - bar / 2, self.BAR, bar), 1.5, 1.5)
            p.restore()
        # played bars are clipped at the exact playhead, so colour fills a bar pixel by pixel
        p.save()
        p.setClipRect(QRectF(0, 0, head, h))
        p.setBrush(lit)
        for x, bar, _ in bars:
            if x < head:
                p.drawRoundedRect(QRectF(x, mid - bar / 2, self.BAR, bar), 1.5, 1.5)
        p.restore()
        if n:
            at = QPointF(min(w - 5.0, max(5.0, head)), mid)
            # The glow has to fade out inside the widget: a radius that fits the height, and dimmer near either end,
            # or its edge gets cut off in a hard line.
            radius = min(mid - 3, 22.0)
            edge = max(0.0, min(1.0, min(at.x(), w - at.x()) / radius))
            glow_spot(p, at, radius, self.color, (80 + 50 * self.bass) * edge)
            beam = QLinearGradient(0, 0, 0, h)
            for stop, a in ((0.15, 0), (0.5, 170), (0.85, 0)):
                beam.setColorAt(stop, QColor(255, 255, 255, a))
            p.fillRect(QRectF(at.x() - 0.6, 2, 1.2, h - 4), beam)
            p.setBrush(QColor("#ffffff"))
            rad = 4.2 + 0.8 * self.bass
            p.drawEllipse(at, rad, rad)
        if self.hover is not None and self.duration > 0 and n:
            text = clock(int(self.hover * self.duration))
            p.setFont(ui_font(11, QFont.DemiBold))
            tw = p.fontMetrics().horizontalAdvance(text) + 14
            x = min(w - tw, max(0, self.hover * w - tw / 2))
            p.setOpacity(self.hover_mix)
            p.setBrush(QColor(12, 13, 17, 225))
            p.drawRoundedRect(QRectF(x, 0, tw, 18), 9, 9)
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(x, 0, tw, 18), Qt.AlignCenter, text)

    def frac(self, e):
        return min(1.0, max(0.0, e.x() / max(1, self.width())))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.seek.emit(self.frac(e))

    def mouseMoveEvent(self, e):
        self.hover = self.frac(e)
        if e.buttons() & Qt.LeftButton:
            self.seek.emit(self.hover)
        self.seek_hover()

    def seek_hover(self):
        self.window().wake()

    def leaveEvent(self, _):
        self.hover = None
        self.seek_hover()


class Details(QFrame):
    """Right-hand panel, lit by the selected cover."""

    def __init__(self):
        super().__init__()
        self.wash, self.tint, self.color, self.cover, self.beat = None, QColor(PANEL), QColor(ACCENT), None, 0.0
        self.glows, self.glows_key = None, None

    def light(self, wash, tint, color, cover):
        self.wash, self.tint, self.color, self.cover = wash, tint, color, cover
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        glass(p, self.rect(), 22)
        if self.cover is not None and self.cover.isVisible():
            # the cover throws its own light onto the glass around it, pulsing with the beat
            g = self.cover.geometry()
            dpr = self.devicePixelRatioF()
            key = (self.size(), g, self.color.rgba(), dpr)
            if key != self.glows_key:
                # Both glows are drawn once at full strength and then faded with opacity, which comes out the same
                # as drawing them at the beat's strength: the panel repaints ~30 times a second while music plays.
                mid, two = QPointF(g.center()), partner(self.color)
                self.glows = []
                for at, radius, color in ((mid + QPointF(-g.width() * 0.30, -g.height() * 0.25), 250, two),
                                          (mid + QPointF(g.width() * 0.25, g.height() * 0.30), 270, self.color)):
                    pm = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
                    pm.setDevicePixelRatio(dpr)
                    pm.fill(Qt.transparent)
                    q = QPainter(pm)
                    q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
                    q.setClipPath(rounded_path(self.rect().adjusted(1, 1, -1, -1), 21))
                    glow_spot(q, at, radius, color, 255)
                    q.end()
                    self.glows.append(pm)
                self.glows_key = key
            for pm, strength in zip(self.glows, (120 + 100 * self.beat, 150 + 105 * self.beat)):
                p.setOpacity(min(255, strength) / 255)
                p.drawPixmap(0, 0, pm)


class _JumpStyle(QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, data=None):
        if hint == QStyle.SH_Slider_AbsoluteSetButtons:
            return Qt.LeftButton  # a click puts the handle right there, and the drag carries on from it
        return super().styleHint(hint, option, widget, data)


class Toggle(QAbstractButton):
    """On/off switch that slides."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(46, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.color = QColor(ACCENT)
        self.pos_ = 0.0
        self.slide = QVariantAnimation(self, duration=160)
        self.slide.setEasingCurve(QEasingCurve.OutCubic)
        self.slide.valueChanged.connect(self._moved)
        self.toggled.connect(self._go)

    def _moved(self, v):
        self.pos_ = float(v)
        self.update()

    def _go(self, on):
        self.slide.stop()
        self.slide.setStartValue(self.pos_)
        self.slide.setEndValue(1.0 if on else 0.0)
        self.slide.start()

    def set_quietly(self, on):
        self.blockSignals(True)
        self.setChecked(on)
        self.blockSignals(False)
        self.slide.stop()
        self.pos_ = 1.0 if on else 0.0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        t = self.pos_
        if t > 0.02:
            glow_spot(p, QPointF(r.right() - 10, r.center().y()), 24, self.color, 90 * t)
        p.setPen(QPen(mix(QColor(255, 255, 255, 70), self.color, t), 1))
        p.setBrush(mix(QColor(255, 255, 255, 22), self.color, t))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.left() + 3 + t * (r.width() - d - 6)
        p.setPen(Qt.NoPen)
        p.setBrush(mix(QColor(SOFT), QColor("#101214"), t))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))

    def sizeHint(self):
        return QSize(46, 26)


class Dropdown(QComboBox):
    """Combo box that looks like one: a chevron, and a roomy rounded menu."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setView(QListView())  # lets the stylesheet pad the menu entries
        self.view().window().setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMaxVisibleItems(12)

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setFont(ui_font(10, family=ICONS))
        p.setPen((soft() if self.isEnabled() else dim()))
        p.drawText(QRect(self.width() - 30, 0, 18, self.height()), Qt.AlignCenter, chr(0xE70D))


class SideButton(QPushButton):
    """Flat sidebar entry with an icon, for things that aren't places (Settings)."""

    def __init__(self, glyph, text):
        super().__init__(text)
        self.glyph = glyph
        self.color = QColor(ACCENT)
        self.badge = False  # a little dot: something is waiting in there
        self.setFixedHeight(40)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0, 1, 0, -1)
        hover = self.underMouse()
        if hover:
            p.fillPath(rounded_path(r, 12), QColor(255, 255, 255, 16))
        p.setFont(ui_font(15, family=ICONS))
        p.setPen(self.color if hover else soft())
        p.drawText(QRect(10, 0, 22, self.height()), Qt.AlignCenter, self.glyph)
        if self.badge:
            glow_spot(p, QPointF(29, 13), 9, self.color, 160)
            p.setPen(Qt.NoPen)
            p.setBrush(mix(self.color, QColor("#ffffff"), 0.3))
            p.drawEllipse(QPointF(29, 13), 3.2, 3.2)
        p.setFont(ui_font(14, QFont.Medium))
        p.setPen((QColor(TEXT) if hover else soft()))
        p.drawText(QRect(42, 0, self.width() - 50, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text())


class JumpSlider(QSlider):
    """Clicking the track jumps straight there, instead of creeping a step at a time."""

    def __init__(self, orientation=Qt.Horizontal, parent=None):
        super().__init__(orientation, parent)
        self._jump = _JumpStyle()
        self.setStyle(self._jump)


class FxPanel(QFrame):
    """Pop-up for the listening effects: presets plus the dials behind them."""
    changed = pyqtSignal(dict)
    save = pyqtSignal()
    replace = pyqtSignal()
    revert = pyqtSignal()

    DIALS = [("speed", "Speed", 50, 160), ("pitch", "Pitch", -12, 12), ("reverb", "Reverb", 0, 100),
             ("bass", "Bass", 0, 100), ("muffle", "Muffle", 0, 100), ("spin", "8D spin", 0, 100),
             ("radio", "Radio", 0, 100), ("karaoke", "Karaoke", 0, 100)]

    def __init__(self, presets, parent=None):
        from PyQt5.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QVBoxLayout
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(380)
        self.color = QColor(ACCENT)
        self.fx, self.quiet = {}, False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(QLabel("Sound", objectName="fxhead"))
        self.state = QLabel("", objectName="dim")
        top.addWidget(self.state)
        top.addStretch()
        reset = QPushButton("Reset", objectName="quiet")
        reset.setCursor(Qt.PointingHandCursor)
        reset.setFocusPolicy(Qt.NoFocus)
        reset.clicked.connect(lambda: self.pick("Normal"))
        top.addWidget(reset)
        lay.addLayout(top)
        chips = QGridLayout()
        chips.setSpacing(6)
        self.chips = {}
        for n, (name, _) in enumerate(presets):
            b = QPushButton(name, objectName="chip")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _, name=name: self.pick(name))
            chips.addWidget(b, n // 3, n % 3)
            self.chips[name] = b
        lay.addLayout(chips)
        lay.addSpacing(6)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        self.sliders, self.values = {}, {}
        for row, (key, label, lo, hi) in enumerate(self.DIALS):
            grid.addWidget(QLabel(label, objectName="dim"), row, 0)
            sl = JumpSlider(Qt.Horizontal)
            sl.setRange(lo, hi)
            sl.setFocusPolicy(Qt.NoFocus)
            sl.setCursor(Qt.PointingHandCursor)
            sl.valueChanged.connect(lambda v, key=key: self.dial(key, v))
            grid.addWidget(sl, row, 1)
            val = QLabel("", objectName="fxvalue")
            val.setFixedWidth(54)
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(val, row, 2)
            self.sliders[key], self.values[key] = sl, val
        lay.addLayout(grid)
        self.keep = QPushButton("Keep original pitch when changing speed", objectName="chip")
        self.keep.setCheckable(True)
        self.keep.setFocusPolicy(Qt.NoFocus)
        self.keep.setCursor(Qt.PointingHandCursor)
        self.keep.toggled.connect(lambda on: self.dial("follow", not on))
        lay.addWidget(self.keep)
        lay.addSpacing(2)
        keep = QHBoxLayout()
        keep.setSpacing(8)
        self.save_btn = QPushButton("Save as new", objectName="primary")
        self.save_btn.setToolTip("Save a separate copy with this sound. The song itself stays as it is.")
        self.save_btn.clicked.connect(self.save.emit)
        self.replace_btn = QPushButton("Replace song")
        self.replace_btn.setToolTip("Bake this sound into the song itself.\n"
                                    "The original is kept, so you can put it back any time.")
        self.replace_btn.clicked.connect(self.replace.emit)
        for b in (self.save_btn, self.replace_btn):
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            keep.addWidget(b, 1)
        lay.addLayout(keep)
        self.revert_btn = QPushButton("", objectName="chip")
        self.revert_btn.setCursor(Qt.PointingHandCursor)
        self.revert_btn.setFocusPolicy(Qt.NoFocus)
        self.revert_btn.clicked.connect(self.revert.emit)
        self.revert_btn.hide()
        lay.addWidget(self.revert_btn)

    def set_edited(self, what):
        """what: e.g. "Nightcore" when the playing song is an edited version with its original kept, else ""."""
        self.revert_btn.setText(f"↺  Revert to original  (now: {what})" if what else "")
        self.revert_btn.setVisible(bool(what))
        self.adjustSize()

    @staticmethod
    def show_value(key, v):
        if key == "speed":
            return f"{v / 100:.2f}x"
        if key == "pitch":
            return f"{v:+d} st" if v else "0"
        return f"{v}%" if v else "Off"

    def set_fx(self, fx, name):
        """Show these settings without sending them back out."""
        self.quiet = True
        self.fx = dict(fx)
        for key, sl in self.sliders.items():
            v = int(round(fx[key] * 100)) if key == "speed" else fx[key]
            sl.setValue(v)
            self.values[key].setText(self.show_value(key, v))
        self.keep.setChecked(not fx["follow"])
        self.mark(name)
        self.quiet = False

    def mark(self, name):
        for n, b in self.chips.items():
            b.setChecked(n == name)
        self.state.setText("" if name in self.chips else "  Custom")

    def pick(self, name):
        import fx as FX
        self.set_fx(FX.preset(name), name)
        self.changed.emit(dict(self.fx))

    def dial(self, key, v):
        if key in self.values:
            self.values[key].setText(self.show_value(key, v))
        if self.quiet:
            return
        self.fx[key] = v / 100 if key == "speed" else v
        import fx as FX
        self.mark(FX.name_of(self.fx))
        self.changed.emit(dict(self.fx))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded_path(r, 20)
        p.fillPath(path, QColor(17, 19, 24, 248))
        p.setClipPath(path)
        glow_spot(p, QPointF(r.width() * 0.15, 0), 220, self.color, 70)
        glow_spot(p, QPointF(r.width() * 0.95, r.height()), 240, partner(self.color), 50)
        p.setClipping(False)
        glass(p, self.rect(), 20, fill=6, edge=60)


# --------------------------------------------------------------------------- #
# Right-click menus and search results
# --------------------------------------------------------------------------- #

class Menu(QMenu):
    """Rounded menu with an icon per entry and quiet shortcut hints.

    add("Copy file", slot, COPY, "Ctrl+C") / add(..., danger=True) for destructive entries.
    """
    def __init__(self, parent=None, title=""):
        super().__init__(title, parent)
        self.setObjectName("fancy")
        self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

    def add(self, text, slot, glyph="", shortcut="", danger=False):
        a = self.addAction(text.replace("&", "&&") + (f"\t{shortcut}" if shortcut else ""), slot)
        a.setProperty("glyph", glyph)
        a.setProperty("danger", danger)
        return a

    def sub(self, text, glyph=""):
        m = self.addMenu(text.replace("&", "&&"))
        m.menuAction().setProperty("glyph", glyph)
        return m

    def addMenu(self, what):
        """Submenus look the same as their parent."""
        if isinstance(what, str):
            m = Menu(self, what)
            super().addMenu(m)
            return m
        return super().addMenu(what)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        for n in range(3):  # soft shadow
            p.fillPath(rounded_path(r.adjusted(-n, -n + 1, n, n + 1), 14 + n), QColor(0, 0, 0, 34 - 10 * n))
        p.fillPath(rounded_path(r, 14), QColor(24, 26, 32, 250))
        glass(p, r, 14, fill=8, edge=40)
        tint, active = accent(), self.activeAction()
        for a in self.actions():
            if not a.isVisible():
                continue
            g = QRectF(self.actionGeometry(a))
            if a.isSeparator():
                p.fillRect(QRectF(g.left() + 10, g.center().y(), g.width() - 20, 1), QColor(255, 255, 255, 22))
                continue
            on, danger = a.isEnabled(), bool(a.property("danger"))
            p.setOpacity(1 if on else 0.38)
            if a is active and on:
                if danger:
                    p.fillPath(rounded_path(g, 9), QColor(228, 92, 92, 52))
                else:
                    lit_row(p, g, tint, 9)
            text, _, keys = a.text().partition("\t")
            text = text.replace("&&", "\0").replace("&", "").replace("\0", "&")
            colour = QColor("#ffb4ae") if danger else QColor(TEXT)
            glyph = a.property("glyph") or ""
            if glyph:
                p.setFont(ui_font(14, family=ICONS))
                p.setPen(colour if danger else (tint if a is active and on else soft()))
                p.drawText(QRectF(g.left() + 8, g.top(), 24, g.height()), Qt.AlignCenter, glyph)
            p.setFont(ui_font(13, QFont.Medium if a is active else QFont.Normal))
            p.setPen(colour)
            p.drawText(g.adjusted(40, 0, -12, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
            if keys:
                p.setFont(ui_font(11))
                p.setPen(dim())
                p.drawText(g.adjusted(0, 0, -14, 0), Qt.AlignVCenter | Qt.AlignRight, keys)
            if a.menu():
                p.setFont(ui_font(10, family=ICONS))
                p.setPen(dim())
                p.drawText(g.adjusted(0, 0, -12, 0), Qt.AlignVCenter | Qt.AlignRight, chr(0xE76C))
        p.setOpacity(1)


def source_icon(p, rect, source):
    """A small drawn logo for where a song comes from. rect: a square. False if there's no logo for it."""
    r = QRectF(rect)
    x, y, w = r.left(), r.top(), r.width()
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    if source == "YouTube":  # red rounded box, white play triangle
        p.setBrush(QColor("#ff0033"))
        p.drawRoundedRect(QRectF(x, y + w * 0.17, w, w * 0.66), w * 0.2, w * 0.2)
        p.setBrush(QColor("#ffffff"))
        p.drawPolygon(QPolygonF([QPointF(x + w * 0.4, y + w * 0.34), QPointF(x + w * 0.4, y + w * 0.66),
                                 QPointF(x + w * 0.68, y + w * 0.5)]))
    elif source == "SoundCloud":  # orange disc, white cloud with the stripes in front
        p.setBrush(QColor("#ff5500"))
        p.drawEllipse(r)
        p.setBrush(QColor("#ffffff"))
        base = y + w * 0.66
        cloud = QPainterPath()
        cloud.addEllipse(QRectF(x + w * 0.42, y + w * 0.32, w * 0.34, w * 0.34))
        cloud.addEllipse(QRectF(x + w * 0.62, y + w * 0.44, w * 0.22, w * 0.22))
        cloud.addRect(QRectF(x + w * 0.5, y + w * 0.5, w * 0.24, base - (y + w * 0.5)))
        p.drawPath(cloud.simplified())
        for n, top in enumerate((0.48, 0.42, 0.38)):
            p.drawRect(QRectF(x + w * (0.2 + n * 0.09), y + w * top, w * 0.05, base - (y + w * top)))
    elif source == "Deezer":  # the equaliser bars
        colours = ["#a238ff", "#c64bd9", "#e95c9a", "#ff7a59", "#ffb340"]
        heights = [0.36, 0.56, 0.78, 0.5, 0.66]
        bw = w / 6.2
        for n, (c, hgt) in enumerate(zip(colours, heights)):
            p.setBrush(QColor(c))
            p.drawRoundedRect(QRectF(x + n * bw * 1.25, y + w * (0.9 - hgt), bw, w * hgt), bw / 3, bw / 3)
    elif source == "Spotify":  # green disc, three arcs
        p.setBrush(QColor("#1ed760"))
        p.drawEllipse(r)
        for n, (top, thick) in enumerate(((0.3, 0.1), (0.46, 0.085), (0.6, 0.07))):
            p.setPen(QPen(QColor("#0a0a0a"), w * thick, Qt.SolidLine, Qt.RoundCap))
            span = 0.62 - n * 0.08
            p.drawArc(QRectF(x + w * (0.5 - span / 2), y + w * top, w * span, w * 0.5), 35 * 16, 110 * 16)
    elif source == "have":  # a tick for "already yours"
        p.setPen(QPen(accent(), w * 0.14, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(x + w * 0.18, y + w * 0.52), QPointF(x + w * 0.42, y + w * 0.74),
                                  QPointF(x + w * 0.84, y + w * 0.28)]))
    else:
        p.restore()
        return False
    p.restore()
    return True


def badge_width(p, text):
    return p.fontMetrics().horizontalAdvance(text) + 16 + 18


def draw_badge(p, rect, text, colour, icon):
    """Pill with a logo then the name. Falls back to the name alone when there's no logo."""
    p.fillPath(rounded_path(rect, rect.height() / 2), alpha(colour, 36))
    has_icon = source_icon(p, QRectF(rect.left() + 7, rect.top() + (rect.height() - 14) / 2, 14, 14), icon)
    p.setPen(colour)
    p.drawText(rect.adjusted(25 if has_icon else 0, 0, -8 if has_icon else 0, 0),
               (Qt.AlignLeft if has_icon else Qt.AlignHCenter) | Qt.AlignVCenter, text)


SOURCE_COLOURS = {"YouTube": "#ff6b6b", "SoundCloud": "#ff9b4a", "Deezer": "#b78cff", "Spotify": "#4fd88a"}


class HitRow(QStyledItemDelegate):
    """A song in a list: cover (or track number), title, artist and album, a badge and the length.

    Item data: Qt.UserRole = the hit dict, Qt.UserRole + 1 = a 50px cover pixmap (or None).
    Hit keys used: title, artist, album, duration, source (badge), locked, num (track number instead of a cover),
    have (in the library: badge instead of the source), current (the song you came from: accent title).
    expect: the length of the song being matched; hits that agree get a tick.
    buttons: a preview and a download button at the right end of each row (clicks: HitButtons).
      status(hit) -> (download state, preview state, preview progress 0..1) says what they show:
      download '' / 'busy' / 'done' / 'failed', preview '' / 'loading' / 'playing'.
    """
    SIZE, GAP = 34, 6

    def __init__(self, parent=None, expect=0, buttons=False, status=None, cover_click=False, cover_action="preview"):
        super().__init__(parent)
        self.expect, self.buttons = expect, buttons
        self.cover_click = cover_click  # the cover (or track number) is a button too
        self.cover_action = cover_action  # 'preview': the 30 s preview (search); 'full': the whole song (album / artist)
        self.status = status or (lambda h: ("", "", 0.0))
        self.hot = None  # (row, slot) under the mouse

    def button_rects(self, r):
        """slot -> rect, for a row's (already inset) rect."""
        s = self.SIZE
        get = QRect(r.right() - 10 - s, r.top() + (r.height() - s) // 2, s, s)
        rects = {"preview": get.translated(-s - self.GAP, 0), "get": get}
        if self.cover_click:
            rects["cover"] = self.cover_rect(r)
        return rects

    @staticmethod
    def cover_rect(r):
        return QRect(r.left() + 9, r.top() + (r.height() - 50) // 2, 50, 50)

    def spec(self, h, slot):
        """(action or '' when it can't be clicked, glyph, tooltip, look) for one of a row's buttons."""
        got, heard, _ = self.status(h)
        if slot == "cover" and self.cover_action == "full":
            if h.get("have"):
                return "play", PLAY, "Play", ""
            return {"loading-full": ("full", "", "Getting the song… (click to stop)", "loading"),
                    "playing-full": ("full", STOP, "Stop", "playing")}.get(
                heard, ("full", PLAY, "Play the whole song from the start", ""))
        if slot == "cover":
            slot = "preview"
        if slot == "preview":
            if h.get("have"):
                return "play", PLAY, "Play", ""
            return {"loading": ("preview", "", "Stop loading the preview", "loading"),
                    "playing": ("preview", STOP, "Stop preview", "playing")}.get(
                heard, ("preview", PLAY, "Play preview", ""))
        if h.get("have") or got == "done":
            return "", TICK, "In your library", "done"
        return {"busy": ("", "", "Downloading…", "busy"),
                "failed": ("get", RETRY, "Couldn't download it. Click to try again", "failed")}.get(
            got, ("get", DOWNLOAD, "Download", ""))

    def paint_buttons(self, p, r, h, row, lit=False):
        """lit: the row is picked or under the mouse, so its download button fills in."""
        _, _, progress = self.status(h)
        for slot, rect in self.button_rects(r).items():
            if slot == "cover":
                continue  # drawn over the cover in paint()
            action, glyph, _, look = self.spec(h, slot)
            hot = bool(action) and self.hot == (row, slot)
            c = QRectF(rect)
            # download: filled like the sidebar's download buttons, on the row in play (a whole column would shout)
            primary = action == "get" and not look and (lit or hot)
            if primary:
                p.setPen(Qt.NoPen)
                p.setBrush(accent().lighter(115) if hot else accent())
            elif look == "playing":
                p.setPen(Qt.NoPen)
                p.setBrush(alpha(accent(), 70 if hot else 46))
            elif look == "done":
                p.setPen(Qt.NoPen)
                p.setBrush(alpha(accent(), 34))
            elif look == "failed":
                p.setPen(QPen(QColor(255, 140, 130, 110 if hot else 70), 1))
                p.setBrush(QColor(228, 92, 92, 70 if hot else 40))
            elif look == "busy":
                p.setPen(Qt.NoPen)
                p.setBrush(Qt.NoBrush)
            else:
                p.setPen(QPen(QColor(255, 255, 255, 80 if hot else 44), 1))
                p.setBrush(QColor(255, 255, 255, 46 if hot else 18))
            p.drawEllipse(c.adjusted(0.5, 0.5, -0.5, -0.5))
            ring = c.adjusted(2.5, 2.5, -2.5, -2.5)
            if look in ("loading", "busy"):  # spinner
                p.setPen(QPen(QColor(255, 255, 255, 30), 2))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(ring)
                p.setPen(QPen(accent(), 2, Qt.SolidLine, Qt.RoundCap))
                p.drawArc(ring, int(-(time.monotonic() * 360) % 360 * 16), 100 * 16)
            elif look == "playing" and progress > 0:
                p.setPen(QPen(accent(), 2, Qt.SolidLine, Qt.RoundCap))
                p.setBrush(Qt.NoBrush)
                p.drawArc(ring, 90 * 16, int(-progress * 360 * 16))
            if glyph:
                p.setFont(ui_font({PLAY: 13, STOP: 12, DOWNLOAD: 15}.get(glyph, 14), family=ICONS))
                p.setPen(QColor("#0c1a16") if primary else
                         accent().lighter(115) if look == "done" or (action == "get" and not look) else
                         QColor("#ffb4ae") if look == "failed" else
                         QColor(TEXT) if hot or look == "playing" else QColor(SOFT))
                # the play triangle looks off-centre when it's centred on its box
                p.drawText(c.translated(1 if glyph == PLAY else 0, 0), Qt.AlignCenter, glyph)

    def paint_number_button(self, p, box, h, row):
        """Play / stop where a track number was, with a spinner or progress ring around it."""
        _, _, progress = self.status(h)
        action, glyph, _, look = self.spec(h, "cover")
        p.save()
        ring = QRectF(box.center().x() - 13, box.center().y() - 13, 26, 26)
        if look in ("loading", "playing"):
            p.setPen(QPen(QColor(255, 255, 255, 40), 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(ring)
            p.setPen(QPen(accent(), 2, Qt.SolidLine, Qt.RoundCap))
            if look == "loading":
                p.drawArc(ring, int(-(time.monotonic() * 360) % 360 * 16), 100 * 16)
            elif progress > 0:
                p.drawArc(ring, 90 * 16, int(-progress * 360 * 16))
        if glyph:
            p.setFont(ui_font(12 if glyph == PLAY else 11, family=ICONS))
            p.setPen(QColor(TEXT))
            p.drawText(ring.translated(1 if glyph == PLAY else 0, 0), Qt.AlignCenter, glyph)
        p.restore()

    def paint_cover_button(self, p, box, h, row):
        """Play / stop over the cover while it's under the mouse or its preview is on, with progress around it."""
        _, heard, progress = self.status(h)
        action, glyph, _, look = self.spec(h, "cover")
        hot = self.hot == (row, "cover")
        if not (hot or look in ("loading", "playing")):
            return
        p.save()
        p.fillPath(rounded_path(QRectF(box), 9), QColor(0, 0, 0, 150 if hot else 120))
        ring = QRectF(box).adjusted(10, 10, -10, -10)
        if look == "loading":
            p.setPen(QPen(QColor(255, 255, 255, 40), 2.5))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(ring)
            p.setPen(QPen(accent(), 2.5, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(ring, int(-(time.monotonic() * 360) % 360 * 16), 100 * 16)
        elif look == "playing" and progress > 0:
            p.setPen(QPen(QColor(255, 255, 255, 40), 2.5))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(ring)
            p.setPen(QPen(accent(), 2.5, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(ring, 90 * 16, int(-progress * 360 * 16))
        if glyph:
            p.setFont(ui_font(15 if glyph == PLAY else 13, family=ICONS))
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(box).translated(1.5 if glyph == PLAY else 0, 0), Qt.AlignCenter, glyph)
        p.restore()

    def sizeHint(self, option, index):
        return QSize(10, 58 if (index.data(Qt.UserRole) or {}).get("num") else 70)

    def paint(self, p, opt, index):
        h = index.data(Qt.UserRole) or {}
        pm = index.data(Qt.UserRole + 1)
        picked, hover = opt.state & QStyle.State_Selected, opt.state & QStyle.State_MouseOver
        tint = accent()
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRect(opt.rect).adjusted(2, 2, -6, -2)
        if picked:
            lit_row(p, r, tint, 12)
        elif hover:
            p.fillPath(rounded_path(r, 12), QColor(255, 255, 255, 14))
        num = h.get("num")
        box = QRect(r.left() + 9, r.top() + (r.height() - 50) // 2, 50, 50)
        if num:
            box = QRect(r.left() + 6, r.top(), 34, r.height())
            look = self.spec(h, "cover")[3] if self.cover_click else ""
            if self.cover_click and (self.hot == (index.row(), "cover") or look in ("loading", "playing")):
                self.paint_number_button(p, box, h, index.row())  # the number turns into play / stop
            else:
                p.setFont(ui_font(14, QFont.Medium))
                p.setPen(tint if h.get("current") else dim())
                p.drawText(box, Qt.AlignCenter, str(num))
        elif pm is not None and not pm.isNull():
            p.drawPixmap(box, pm)
        else:
            initials_tile(p, box, h.get("title", "?"), 9, 16)
        if self.cover_click and not num:
            self.paint_cover_button(p, box, h, index.row())
        # right column: a badge, and the length
        if h.get("have"):
            badge, c = "In library", tint
        else:
            badge, c = h.get("source", ""), QColor(SOURCE_COLOURS.get(h.get("source", ""), SOFT))
        icon = "have" if h.get("have") else h.get("source", "")
        p.setFont(ui_font(11, QFont.DemiBold))
        pill_w = badge_width(p, badge) if badge else 0
        right = r.right() - 12
        if self.buttons:
            right = self.button_rects(r)["preview"].left() - 16
            self.paint_buttons(p, r, h, index.row(), bool(picked or hover))
            p.setFont(ui_font(11, QFont.DemiBold))
        d = int(h.get("duration") or 0)
        if num:  # one line: badge, then the length beside it
            length_w = 44
            if badge:
                draw_badge(p, QRectF(right - length_w - 10 - pill_w, r.top() + (r.height() - 22) / 2, pill_w, 22),
                           badge, c, icon)
            if d:
                p.setFont(ui_font(12))
                p.setPen(dim())
                p.drawText(QRect(right - length_w, r.top(), length_w, r.height()), Qt.AlignRight | Qt.AlignVCenter,
                           f"{d // 60}:{d % 60:02d}")
            reserve = length_w + (pill_w + 10 if badge else 0)
        else:
            if badge:
                draw_badge(p, QRectF(right - pill_w, r.top() + 11, pill_w, 22), badge, c, icon)
            if d:
                match = self.expect and abs(d - self.expect) <= 3
                p.setFont(ui_font(12, QFont.Medium if match else QFont.Normal))
                p.setPen(tint if match else dim())
                p.drawText(QRect(right - 120, r.top() + 36, 120, 20), Qt.AlignRight | Qt.AlignVCenter,
                           ("✓ " if match else "") + f"{d // 60}:{d % 60:02d}")
            reserve = max(pill_w, 70)
        x = box.right() + 14
        w = right - reserve - 12 - x
        top = r.top() + (r.height() - 42) // 2
        p.setFont(ui_font(14, QFont.DemiBold))
        p.setPen(tint if h.get("current") else QColor(TEXT))
        p.drawText(QRect(x, top, w, 22), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(h.get("title", ""), Qt.ElideRight, w))
        bits = [b for b in (h.get("artist"), "" if num else h.get("album")) if b]
        if h.get("locked") and not h.get("have") and h.get("source"):
            bits.append("audio from YouTube")
        p.setFont(ui_font(12))
        p.setPen(soft() if picked else dim())
        p.drawText(QRect(x, top + 22, w, 20), Qt.AlignVCenter,
                   p.fontMetrics().elidedText("  ·  ".join(bits), Qt.ElideRight, w))
        p.restore()


class HitButtons(QObject):
    """Clicks, hover and tooltips for the buttons a HitRow(buttons=True) paints.

    clicked(action, hit): action is 'preview', 'play' (a song that's in the library) or 'get'.
    A double-click on a button counts as a second click, and isn't passed on as a double-click on the row.
    """
    clicked = pyqtSignal(str, object)

    def __init__(self, view):
        super().__init__(view)
        self.view, self.down = view, None
        view.setMouseTracking(True)
        view.viewport().installEventFilter(self)

    def at(self, pos):
        """(index, slot, spec) under pos; slot is None off the buttons."""
        d, index = self.view.itemDelegate(), self.view.indexAt(pos)
        if not index.isValid() or not getattr(d, "buttons", False):
            return index, None, None
        h = index.data(Qt.UserRole) or {}
        r = QRect(self.view.visualRect(index)).adjusted(2, 2, -6, -2)
        for slot, rect in d.button_rects(r).items():
            if rect.adjusted(-3, -3, 3, 3).contains(pos):
                return index, slot, d.spec(h, slot)
        return index, None, None

    def set_hot(self, hot):
        d = self.view.itemDelegate()
        if getattr(d, "hot", None) != hot:
            d.hot = hot
            self.view.viewport().update()
        if hot:
            self.view.viewport().setCursor(Qt.PointingHandCursor)
        else:
            self.view.viewport().unsetCursor()

    def eventFilter(self, obj, e):
        t = e.type()
        if t == QEvent.Leave:
            self.set_hot(None)
            return False
        if t not in (QEvent.MouseMove, QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease,
                     QEvent.ToolTip):
            return False
        index, slot, spec = self.at(e.pos())
        live = bool(slot and spec[0])
        if t == QEvent.ToolTip:
            if slot:
                QToolTip.showText(e.globalPos(), spec[2], self.view.viewport())
                return True
            return False
        if t == QEvent.MouseMove:
            self.set_hot((index.row(), slot) if live else None)
            return bool(self.down)  # no drag-selecting from a button
        if e.button() != Qt.LeftButton:
            return False
        if t in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            if not live:
                return False
            self.down = (index.row(), slot)
            self.view.setCurrentIndex(index)
            return True
        if self.down:  # release
            was, self.down = self.down, None
            if live and was == (index.row(), slot):
                self.clicked.emit(spec[0], index.data(Qt.UserRole) or {})
            return True
        return False


class LinkChip(QAbstractButton):
    """A quiet pill that's clearly a button: an icon, a line of text and a chevron."""

    def __init__(self, glyph, text="", parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.setText(text)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def sizeHint(self):
        w = self.fontMetrics().horizontalAdvance(self.text()) if self.text() else 0
        return QSize(min(14 + 18 + 10 + w + 12 + 12 + 14, 2000), 34)

    def setText(self, text):
        super().setText(text)
        self.updateGeometry()

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        hot, down = self.underMouse(), self.isDown()
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded_path(r, r.height() / 2)
        p.fillPath(path, QColor(255, 255, 255, 16 if down else 30 if hot else 14))
        p.setPen(QPen(alpha(accent(), 120 if hot else 70), 1))
        p.drawPath(path)
        x = 14
        p.setFont(ui_font(15, family=ICONS))
        p.setPen(accent())
        p.drawText(QRect(x, 0, 18, self.height()), Qt.AlignCenter, self.glyph)
        x += 18 + 10
        p.setFont(self.font())
        p.setPen(QColor(TEXT) if hot else soft())
        tw = self.width() - x - 12 - 12 - 14
        p.drawText(QRect(x, 0, tw, self.height()), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(self.text(), Qt.ElideRight, tw))
        p.setFont(ui_font(10, family=ICONS))
        p.setPen(QColor(TEXT) if hot else dim())
        p.drawText(QRect(self.width() - 14 - 12, 0, 12, self.height()), Qt.AlignCenter, CHEVRON)
