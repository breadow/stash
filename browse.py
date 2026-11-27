"""Album and artist pages, opened from the song and artist names in the player bar.

Everything comes from Deezer's public catalogue, which needs no sign-in. Songs already in the library are marked and
play straight away; the rest download (matched on YouTube by length, like any Deezer or Spotify song).
"""
import re
import urllib.parse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from PyQt5.QtCore import QRect, QRectF, QSize, Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem, QPushButton,
                             QScrollArea, QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

import meta as M
import ui

API = "https://api.deezer.com/"
_cache = {}


def api(path):
    data = M.get_json(API + path)
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(data["error"].get("message") or "Deezer didn't answer.")
    return data


def first_artist(name):
    return re.split(r",|&| x |\bfeat\.?|\bft\.?|\bwith\b", name or "", maxsplit=1)[0].strip()


def clock(sec):
    sec = int(sec or 0)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def find_track(title, artist, album=""):
    """The catalogue entry for a song, or None if nothing is convincing."""
    t, a = M.norm(title), M.norm(first_artist(artist))
    if not t:
        return None
    best = None
    for q in dict.fromkeys((f"{first_artist(artist)} {title}".strip(), title)):
        for d in api("search?limit=15&q=" + urllib.parse.quote(q)).get("data", []):
            dt, da = M.norm(d["title"]), M.norm(d["artist"]["name"])
            if not (t == dt or t in dt or dt in t):
                continue
            score = 4 * (dt == t) + 3 * (bool(a) and a == da) + (bool(a) and (a in da or da in a)) \
                + 2 * (bool(album) and M.norm(d["album"]["title"]) == M.norm(album))
            if best is None or score > best[0]:
                best = (score, d)
        if best and best[0] >= 7:
            break
    return best[1] if best and best[0] >= 4 else None


def find_artist_id(name, title=""):
    want = M.norm(first_artist(name))
    if title:
        d = find_track(title, name)
        if d and M.norm(d["artist"]["name"]) == want:
            return d["artist"]["id"]
    # Deezer's artist search ranks oddly (it can put a similar artist first), so go by exact name
    hits = api("search?limit=40&q=" + urllib.parse.quote(first_artist(name))).get("data", [])
    ids = Counter(d["artist"]["id"] for d in hits if M.norm(d["artist"]["name"]) == want)
    if ids:
        return ids.most_common(1)[0][0]
    for a in api("search/artist?limit=25&q=" + urllib.parse.quote(first_artist(name))).get("data", []):
        if M.norm(a["name"]) == want:
            return a["id"]
    return None


def _hit(t, album_title="", cover=""):
    al = t.get("album") or {}
    return {"source": "", "title": t.get("title") or "", "artist": (t.get("artist") or {}).get("name", ""),
            "album": album_title or al.get("title", ""), "duration": int(t.get("duration") or 0),
            "url": t.get("link") or "", "locked": True, "cover": cover or al.get("cover_big") or "",
            "thumb": al.get("cover_medium") or "", "deezer_id": t.get("id"), "preview": t.get("preview") or ""}


def album_page(title="", artist="", album="", album_id=None):
    if not album_id:
        d = find_track(title, artist, album)
        if d:
            album_id = d["album"]["id"]
        elif album:
            want = M.norm(album)
            for a in api("search/album?limit=10&q=" + urllib.parse.quote(f"{first_artist(artist)} {album}")).get("data", []):
                if M.norm(a["title"]) == want:
                    album_id = a["id"]
                    break
    if not album_id:
        raise LookupError("Couldn't work out which album this song is from.")
    a = api(f"album/{album_id}")
    cover = a.get("cover_big") or a.get("cover_medium") or ""
    tracks = []
    for n, t in enumerate((a.get("tracks") or {}).get("data", []), 1):
        h = _hit(t, a.get("title", ""), cover)
        h["num"] = n
        h["current"] = bool(title) and M.norm(h["title"]) == M.norm(title)
        tracks.append(h)
    kind = {"single": "Single", "ep": "EP", "compile": "Compilation"}.get(a.get("record_type"), "Album")
    bits = [b for b in ((a.get("release_date") or "")[:4], f"{len(tracks)} song{'' if len(tracks) == 1 else 's'}",
                        clock(a.get("duration")), a.get("label") or "") if b]
    return {"kind": "album", "id": album_id, "label": kind, "title": a.get("title", ""),
            "artist": (a.get("artist") or {}).get("name", ""), "artist_id": (a.get("artist") or {}).get("id"),
            "facts": "  ·  ".join(bits), "image": cover, "round": False, "tracks": tracks, "section": "Songs",
            "link": a.get("link", "")}


def artist_page(name="", artist_id=None, title=""):
    artist_id = artist_id or find_artist_id(name, title)
    if not artist_id:
        raise LookupError(f"Couldn't find {first_artist(name) or 'that artist'} in the catalogue.")
    with ThreadPoolExecutor(4) as pool:
        info, top, albums, related = pool.map(lambda p: api(p), (
            f"artist/{artist_id}", f"artist/{artist_id}/top?limit=10", f"artist/{artist_id}/albums?limit=100",
            f"artist/{artist_id}/related?limit=12"))
    shelf, seen = [], set()
    for al in sorted(albums.get("data", []), key=lambda x: x.get("release_date") or "", reverse=True):
        key = M.norm(al.get("title", ""))
        if key in seen:
            continue
        seen.add(key)
        kind = {"single": "Single", "ep": "EP", "compile": "Compilation"}.get(al.get("record_type"), "Album")
        shelf.append({"id": al["id"], "title": al.get("title", ""), "sub": f"{(al.get('release_date') or '')[:4]}  ·  {kind}",
                      "image": al.get("cover_medium") or ""})
    fans = int(info.get("nb_fan") or 0)
    fan_text = f"{fans / 1e6:.1f}M fans" if fans >= 1e6 else f"{fans / 1e3:.0f}K fans" if fans >= 1e3 else f"{fans} fans"
    return {"kind": "artist", "id": artist_id, "label": "Artist", "title": info.get("name", name),
            "facts": "  ·  ".join(b for b in (fan_text, f"{info.get('nb_album') or len(shelf)} releases") if b),
            "image": info.get("picture_big") or info.get("picture_medium") or "", "round": True,
            "tracks": [_hit(t) for t in top.get("data", [])], "section": "Popular", "albums": shelf,
            "related": [{"id": r["id"], "title": r.get("name", ""), "sub": f"{int(r.get('nb_fan') or 0):,} fans",
                         "image": r.get("picture_medium") or ""} for r in related.get("data", [])],
            "link": info.get("link", "")}


class Load(QThread):
    """Builds a page (with its pictures) off the UI thread."""
    done = pyqtSignal(object, object, str)  # request, page or None, problem

    def __init__(self, request):
        super().__init__()
        self.request = request

    def run(self):
        kind, args = self.request
        key = (kind, tuple(sorted(args.items())))
        try:
            page = _cache.get(key) or (album_page if kind == "album" else artist_page)(**args)
            urls = {page["image"]} | {h["thumb"] for h in page["tracks"]} | \
                {x["image"] for x in page.get("albums", []) + page.get("related", [])}
            have = page.setdefault("pictures", {})

            def fetch(u):
                try:
                    have[u] = M.http(u)
                except Exception:
                    pass
            with ThreadPoolExecutor(10) as pool:
                list(pool.map(fetch, [u for u in urls if u and u not in have]))
            _cache[key] = page
            self.done.emit(self.request, page, "")
        except Exception as e:
            self.done.emit(self.request, None, str(e) or type(e).__name__)


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #

def _pix(data, size, round_=False, radius=10):
    pm = QPixmap()
    if not data or not pm.loadFromData(data):
        return None
    if not round_:
        return ui.rounded(pm, size, size, radius)
    pm = pm.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    out = QPixmap(size, size)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addEllipse(QRectF(0, 0, size, size))
    p.setClipPath(path)
    p.drawPixmap((size - pm.width()) // 2, (size - pm.height()) // 2, pm)
    p.end()
    return out


class Tile(QStyledItemDelegate):
    """An album or an artist on a shelf: picture and two lines."""
    W, H = 156, 206

    def __init__(self, parent, round_=False):
        super().__init__(parent)
        self.round = round_

    def sizeHint(self, *_):
        return QSize(self.W, self.H)

    def paint(self, p, opt, index):
        x = index.data(Qt.UserRole) or {}
        pm = index.data(Qt.UserRole + 1)
        hover = opt.state & QStyle.State_MouseOver
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRect(opt.rect).adjusted(4, 2, -4, -2)
        if hover:
            p.fillPath(ui.rounded_path(r, 14), QColor(255, 255, 255, 16))
        box = QRect(r.left() + 8, r.top() + 8, r.width() - 16, r.width() - 16)
        if pm is not None:
            p.drawPixmap(box, pm)
        else:
            ui.initials_tile(p, box, x.get("title", "?"), box.width() // 2 if self.round else 10, 30)
        p.setFont(ui.ui_font(13, QFont.DemiBold))
        p.setPen(QColor(ui.TEXT))
        tr = QRect(r.left() + 8, box.bottom() + 8, r.width() - 16, 20)
        align = Qt.AlignHCenter if self.round else Qt.AlignLeft
        p.drawText(tr, align | Qt.AlignVCenter, p.fontMetrics().elidedText(x.get("title", ""), Qt.ElideRight, tr.width()))
        p.setFont(ui.ui_font(12))
        p.setPen(ui.dim())
        p.drawText(tr.translated(0, 19), align | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(x.get("sub", ""), Qt.ElideRight, tr.width()))
        p.restore()


class Shelf(QListWidget):
    """A sideways row of tiles; the mouse wheel scrolls it sideways."""
    picked = pyqtSignal(object)

    def __init__(self, round_=False):
        super().__init__()
        self.setFlow(QListView.LeftToRight)
        self.setWrapping(False)
        self.setItemDelegate(Tile(self, round_))
        self.setFixedHeight(Tile.H + 16)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollMode(QListWidget.ScrollPerPixel)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.round = round_
        self.itemClicked.connect(lambda it: self.picked.emit(it.data(Qt.UserRole)))

    def fill(self, things, pictures):
        self.clear()
        for x in things:
            it = QListWidgetItem(x["title"])
            it.setData(Qt.UserRole, x)
            it.setData(Qt.UserRole + 1, _pix(pictures.get(x["image"]), Tile.W - 24, self.round, 10))
            it.setToolTip(x["title"])
            self.addItem(it)

    def wheelEvent(self, e):
        bar = self.horizontalScrollBar()
        if bar.maximum() and abs(e.angleDelta().y()) > abs(e.angleDelta().x()):
            bar.setValue(bar.value() - e.angleDelta().y())
            e.accept()
        else:
            e.ignore()  # nothing to scroll sideways: let the page scroll


class Page(QScrollArea):
    """One album or artist. The window answers `have` (is a song in the library?) and acts on the signals."""
    back = pyqtSignal()
    open_album = pyqtSignal(object)  # album id
    open_artist = pyqtSignal(object)  # artist id
    act = pyqtSignal(object)  # a song: play it if it's in the library, otherwise preview it
    get_all = pyqtSignal(list)

    def __init__(self, have):
        super().__init__()
        self.have, self.page = have, None
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea { background:transparent; border:none; }")
        self.viewport().setAutoFillBackground(False)
        body = QWidget(objectName="browsebody")
        body.setAutoFillBackground(False)
        body.setStyleSheet("QWidget#browsebody { background:transparent; }")  # not the buttons inside
        self.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(12, 4, 16, 24)
        lay.setSpacing(10)

        self.back_btn = QPushButton("‹  Back", objectName="weblink")
        self.back_btn.setCursor(Qt.PointingHandCursor)
        self.back_btn.clicked.connect(self.back)
        lay.addWidget(self.back_btn, 0, Qt.AlignLeft)

        hero = QHBoxLayout()
        hero.setSpacing(24)
        self.cover = QLabel()
        self.cover.setFixedSize(184, 184)
        hero.addWidget(self.cover, 0, Qt.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addStretch()
        self.kind = QLabel("", objectName="soft")
        self.kind.setStyleSheet("font-size:12px; letter-spacing:2px;")
        self.title = QLabel("", objectName="heading")
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.PlainText)
        self.by = QPushButton("", objectName="byline")
        self.by.setCursor(Qt.PointingHandCursor)
        self.by.clicked.connect(lambda: self.page and self.page.get("artist_id") and self.open_artist.emit(self.page["artist_id"]))
        self.facts = QLabel("", objectName="dim")
        self.facts.setWordWrap(True)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.get_btn = QPushButton("", objectName="primary")
        self.get_btn.setCursor(Qt.PointingHandCursor)
        self.get_btn.clicked.connect(self.get_missing)
        buttons.addWidget(self.get_btn)
        buttons.addStretch()
        for w in (self.kind, self.title):
            words.addWidget(w)
        words.addWidget(self.by, 0, Qt.AlignLeft)
        words.addWidget(self.facts)
        words.addSpacing(10)
        words.addLayout(buttons)
        hero.addLayout(words, 1)
        lay.addLayout(hero)
        lay.addSpacing(14)

        self.message = QLabel("", objectName="dim")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        self.songs_head = QLabel("", objectName="big")
        lay.addWidget(self.songs_head)
        self.songs = QListWidget()
        self.songs.setItemDelegate(ui.HitRow(self.songs, buttons=True))  # the window sets its status()
        self.songs.setMouseTracking(True)
        self.hit_buttons = ui.HitButtons(self.songs)
        self.songs.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.songs.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.songs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.songs.itemDoubleClicked.connect(lambda it: self.act.emit(it.data(Qt.UserRole)))
        lay.addWidget(self.songs)
        self.hint = QLabel("Double-click a song to play it, or to hear a preview if it isn't in your library yet.",
                           objectName="dim")
        lay.addWidget(self.hint)
        lay.addSpacing(10)
        self.albums_head = QLabel("Albums and singles", objectName="big")
        self.albums = Shelf()
        self.albums.picked.connect(lambda x: self.open_album.emit(x["id"]))
        self.related_head = QLabel("Fans also like", objectName="big")
        self.related = Shelf(round_=True)
        self.related.picked.connect(lambda x: self.open_artist.emit(x["id"]))
        for w in (self.albums_head, self.albums, self.related_head, self.related):
            lay.addWidget(w)
        lay.addStretch()

    # ---- states ---------------------------------------------------------
    def loading(self, kind, title, can_go_back):
        self.page = None
        self.back_btn.setVisible(True)
        self.back_btn.setText("‹  Back" if can_go_back else "‹  Back to library")
        self.kind.setText(kind.upper())
        self.title.setText(title or "…")
        self.cover.setPixmap(ui.tile_pixmap(title or "?", 184, 184, 92 if kind == "artist" else 16, 54))
        for w in (self.by, self.get_btn, self.songs_head, self.songs, self.hint, self.albums_head, self.albums,
                  self.related_head, self.related):
            w.hide()
        self.facts.setText("Looking it up…")
        self.message.hide()
        self.verticalScrollBar().setValue(0)

    def failed(self, text):
        self.facts.setText("")
        self.message.setText(text)
        self.message.show()

    def show_page(self, page, can_go_back):
        self.page = page
        self.back_btn.setText("‹  Back" if can_go_back else "‹  Back to library")
        pics = page.get("pictures", {})
        self.kind.setText(page["label"].upper())
        self.title.setText(page["title"])
        pm = _pix(pics.get(page["image"]), 184, page["round"], 16)
        self.cover.setPixmap(pm or ui.tile_pixmap(page["title"], 184, 184, 92 if page["round"] else 16, 54))
        self.by.setText(page.get("artist", ""))
        self.by.setVisible(bool(page.get("artist")))
        self.facts.setText(page["facts"])
        self.songs_head.setText(page["section"])
        self.songs.clear()
        for h in page["tracks"]:
            it = QListWidgetItem(h["title"])
            it.setData(Qt.UserRole, h)
            # album pages number their songs; an artist's songs show their own album cover
            it.setData(Qt.UserRole + 1, None if h.get("num") else _pix(pics.get(h["thumb"]), 50, False, 9))
            self.songs.addItem(it)
        for w in (self.songs_head, self.songs, self.hint):
            w.setVisible(bool(page["tracks"]))
        self.refresh()
        for head, shelf, key in ((self.albums_head, self.albums, "albums"), (self.related_head, self.related, "related")):
            things = page.get(key) or []
            shelf.fill(things, pics)
            head.setVisible(bool(things))
            shelf.setVisible(bool(things))
        current = next((n for n, h in enumerate(page["tracks"]) if h.get("current")), None)
        if current is not None:
            self.songs.setCurrentRow(current)

    def refresh(self):
        """Mark what's in the library (call again after a download or a rescan)."""
        if not self.page:
            return
        missing = 0
        for n in range(self.songs.count()):
            it = self.songs.item(n)
            h = it.data(Qt.UserRole)
            h["have"] = bool(self.have(h))
            missing += not h["have"]
            it.setData(Qt.UserRole, h)
        rows = self.songs.count()
        row_h = 58 if self.page["kind"] == "album" else 70
        self.songs.setFixedHeight(rows * row_h + 4)
        self.get_btn.setText(f"Download the {missing} you don't have" if missing < rows else
                             ("Download it" if rows == 1 else f"Download all {rows}"))
        self.get_btn.setVisible(bool(missing))

    def get_missing(self):
        if self.page:
            self.get_all.emit([h for h in self.page["tracks"] if not h.get("have")])
