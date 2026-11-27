"""Look and custom-painted widgets for Stash."""
import ctypes
import math
import os
import random
import time

from PyQt5.QtCore import QEasingCurve, QPointF, QRect, QRectF, QSize, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import (QBrush, QColor, QFont, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                         QRadialGradient)
from PyQt5.QtWidgets import (QAbstractButton, QComboBox, QFrame, QListView, QPushButton, QProxyStyle, QSizePolicy, QSlider, QStyle, QStyledItemDelegate,
                             QWidget)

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
QLineEdit#search {{{{ background:rgba(255,255,255,18); border:1px solid rgba(255,255,255,28); border-radius:22px; padding:11px 18px 11px 44px; font-size:15px; }}}}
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


def set_tint(accent):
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


def ui_font(px, weight=QFont.Normal, family=FONT):
    if family in FACES:
        family, weight = face(family, weight)
    f = QFont(family)
    f.setPixelSize(px)
    f.setWeight(weight)
    if family == ICONS:
        f.setStyleStrategy(QFont.NoSubpixelAntialias)
    return f


def rounded_path(rect, radius):
    path = QPainterPath()
    path.addRoundedRect(QRectF(rect), radius, radius)
    return path


def rounded(pm, w, h, radius):
    pm = pm.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    out = QPixmap(w, h)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setClipPath(rounded_path(QRect(0, 0, w, h), radius))
    p.drawPixmap((w - pm.width()) // 2, (h - pm.height()) // 2, pm)
    p.end()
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


def columns(width, mode):
    """[(key, label, x, width, right-aligned)] for a given list width."""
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
        p.fillRect(PAD, self.height() - 1, self.width() - 2 * PAD, 1, QColor(LINE))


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
        pm = win.row_cover(item, box.width(), box.height())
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
            p.drawText(r, Qt.AlignVCenter | (Qt.AlignRight if right else Qt.AlignLeft),
                       p.fontMetrics().elidedText(values[key], Qt.ElideRight, r.width()))
        p.restore()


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

    def __init__(self):
        super().__init__()
        self.track, self.state, self.text, self.pm, self.color = None, "idle", "", None, QColor(ACCENT)
        self.focused = False
        self.setFixedHeight(58)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    def set(self, track, state, text, color):
        if track.cover and (self.pm is None or self.track is None or self.track.key != track.key
                            or len(self.track.cover) != len(track.cover)):
            pm = QPixmap()
            self.pm = rounded(pm, 42, 42, 9) if pm.loadFromData(track.cover) else None
        elif not track.cover:
            self.pm = None
        self.track, self.state, self.text, self.color = track, state, text, color
        tip = {"have": "Already in your library: the tick shows it", "busy": "Downloading",
               "failed": text + " The button tries again"}.get(state, "The button downloads it")
        self.setToolTip(f"{track.label}" + chr(10) + f"Click to control {track.app} from the player" + chr(10) + tip)
        self.setAccessibleName(f"{track.label}: {tip}")
        self.update()

    def enterEvent(self, _):
        self.update()

    def leaveEvent(self, _):
        self.update()

    def on_button(self, pos):
        return pos.x() >= self.width() - 46

    def mouseMoveEvent(self, e):
        self.update()

    def mouseReleaseEvent(self, e):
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
        self.bass, self.energy = bass, energy
        if self.peaks:
            self.grow = min(1.0, self.grow + dt / 0.9)
        self.hover_mix += ((1.0 if self.hover is not None else 0.0) - self.hover_mix) * (1 - math.exp(-dt * 12))
        if bass > 0.62 and bass - self.last_bass > 0.10 and len(self.sparks) < 36:  # a kick: throw sparks
            x = self.shown * self.width()
            for _ in range(3):
                self.sparks.append([x, self.height() / 2, random.uniform(-46, 18), random.uniform(-58, 58),
                                    0.0, random.uniform(0.45, 0.95), random.uniform(1.0, 2.2)])
        self.last_bass += (bass - self.last_bass) * (1 - math.exp(-dt * 18))
        for s in self.sparks:
            s[0] += s[2] * dt
            s[1] += s[3] * dt
            s[3] *= 1 - 1.6 * dt
            s[4] += dt
        self.sparks = [s for s in self.sparks if s[4] < s[5]]
        self.update()
        return bool(self.sparks) or 0 < self.grow < 1 or abs(gap) > 0.0005 or 0.01 < self.hover_mix < 0.99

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
            near = math.exp(-((x - head) / 34.0) ** 2)
            if self.energy > 0.01:
                # the music pushes the bars around the playhead, with a ripple running through the played part
                bar += near * (5 + 17 * self.bass) * self.energy
                if x < head:
                    bar += 2.4 * self.energy * (0.5 + 0.5 * math.sin(self.clock * 5.2 - (head - x) * 0.035))
            bars.append((x, min(h - 8.0, bar), near))
        for x, bar, near in bars:  # soft light behind what has been played
            if x < head:
                p.setBrush(alpha(self.color, 22 + 60 * near * (0.4 + self.bass)))
                g = 3 + 3 * near
                p.drawRoundedRect(QRectF(x - g, mid - bar / 2 - g, self.BAR + 2 * g, bar + 2 * g), g, g)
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
            glow_spot(p, at, 30 + 18 * self.bass, self.color, 130 + 110 * self.bass)
            beam = QLinearGradient(0, 0, 0, h)
            for stop, a in ((0, 0), (0.5, 255), (1, 0)):
                beam.setColorAt(stop, QColor(255, 255, 255, a))
            p.fillRect(QRectF(at.x() - 0.8, 2, 1.6, h - 4), beam)
            p.setBrush(QColor("#ffffff"))
            rad = 4.2 + 2.2 * self.bass
            p.drawEllipse(at, rad, rad)
        for s in self.sparks:
            fade = 1 - s[4] / s[5]
            p.setBrush(alpha(mix(self.color, QColor("#ffffff"), 0.35), 230 * fade))
            p.drawEllipse(QPointF(s[0], s[1]), s[6] * fade, s[6] * fade)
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

    def light(self, wash, tint, color, cover):
        self.wash, self.tint, self.color, self.cover = wash, tint, color, cover
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        glass(p, self.rect(), 22)
        p.setClipPath(rounded_path(self.rect().adjusted(1, 1, -1, -1), 21))
        if self.cover is not None and self.cover.isVisible():
            # the cover throws its own light onto the glass around it
            g = self.cover.geometry()
            mid = QPointF(g.center())
            two = partner(self.color)
            glow_spot(p, mid + QPointF(-g.width() * 0.30, -g.height() * 0.25), 250, two, 120 + 100 * self.beat)
            glow_spot(p, mid + QPointF(g.width() * 0.25, g.height() * 0.30), 270, self.color, 150 + 105 * self.beat)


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

    DIALS = [("speed", "Speed", 50, 160), ("pitch", "Pitch", -12, 12), ("reverb", "Reverb", 0, 100),
             ("bass", "Bass", 0, 100), ("muffle", "Muffle", 0, 100), ("spin", "8D spin", 0, 100)]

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
        self.save_btn = QPushButton("Save a copy with this sound", objectName="primary")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.setFocusPolicy(Qt.NoFocus)
        self.save_btn.clicked.connect(self.save.emit)
        lay.addWidget(self.save_btn)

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
