"""Stash - quick-access library for songs, videos, sound effects and edit files."""
import ctypes
import html
import json
import math
import random
import re
import os
import subprocess
import sys
import shutil
import time
import traceback
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
os.environ["QT_MULTIMEDIA_PREFERRED_PLUGINS"] = "windowsmediafoundation"  # DirectShow can't open most MP4s
# Background threads (tag reading, downloads, web searches, the listener) share Python's lock with the window.
# At the default 5 ms, Windows' coarse timer turns each wait for it into ~15 ms, so painting stutters whenever
# one of them is busy. A short interval hands the lock back to the window at once.
sys.setswitchinterval(0.0005)


def refresh_path():
    """Pick up tools installed since this login (ffmpeg, deno): Explorer hands apps a stale PATH."""
    import winreg
    have = os.environ.get("PATH", "").split(os.pathsep)
    extra = [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Links")]
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, key) as k:
                extra += winreg.QueryValueEx(k, "Path")[0].split(os.pathsep)
        except OSError:
            pass
    low = {h.lower().rstrip("\\") for h in have}
    add = [os.path.expandvars(e) for e in extra if e and os.path.expandvars(e).lower().rstrip("\\") not in low]
    os.environ["PATH"] = os.pathsep.join(have + [a for a in add if os.path.isdir(a)])


refresh_path()

import updater  # noqa: E402  (before anything else, so a downloaded update is in place first)
try:
    if updater.apply_staged():
        updater.relaunch()
        sys.exit(0)
except Exception:
    pass  # a failed update must never stop Stash from starting

from PyQt5.QtCore import (QAbstractListModel, QAbstractNativeEventFilter, QByteArray, QEvent, QEventLoop, QFile,
                          QFileSystemWatcher, QMimeData, QModelIndex, QEasingCurve, QPoint, QPointF, QPropertyAnimation, QSize, Qt,
                          QThread, QThreadPool, QTimer, QUrl, QVariantAnimation, pyqtSignal)
from PyQt5 import sip
from PyQt5.QtGui import QColor, QDrag, QPalette, QDesktopServices, QIcon, QPainter, QPixmap
from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer
from PyQt5.QtMultimediaWidgets import QVideoWidget
from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from PyQt5.QtWidgets import (QApplication, QFrame, QScrollArea, QSizePolicy, QStackedWidget, QDialog, QFileDialog, QGraphicsDropShadowEffect, QGridLayout, QHBoxLayout,
                             QInputDialog, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMenu,
                             QMessageBox, QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget)

import fx as FX
import library as L
import listening
import meta as M
import browse
import preview
import ui
import websearch as WS
from ui import (Dropdown, FxPanel, SideButton, Toggle, Details, Glass, Header, IconButton, ListenRow, RailRow, Row, Wave, age_text, app_icon, clock, dark_titlebar,
                is_audio, is_video, rounded, size_text)
from workers import CopyThread, Download, ScanThread, Signals, ThumbJob, WaveJob

SERVER = "stash-library-" + os.environ.get("USERNAME", "user") + (
    "-" + str(abs(hash(os.environ["STASH_DATA"])) % 10**8) if os.environ.get("STASH_DATA") else "")


def release_when(r):
    """("3 hours ago", "Thursday 27 November 2026, 14:32") for a release: relative while it's recent, the date after
    that. The exact local time is for the tooltip. Notes saved by older versions only have the day."""
    import calendar
    stamp = r.get("published") or ""
    try:
        t = calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))
        exact = time.strftime("%A %d %B %Y, %H:%M", time.localtime(t)).replace(" 0", " ")
        precise = True
    except ValueError:
        try:
            t = calendar.timegm(time.strptime(r.get("date", ""), "%Y-%m-%d"))
        except ValueError:
            return r.get("date", ""), ""
        exact = time.strftime("%A %d %B %Y", time.gmtime(t)).replace(" 0", " ")
        precise = False
    ago = time.time() - t
    days = (time.localtime().tm_yday - time.localtime(t).tm_yday) % 366 if ago < 86400 * 2 else int(ago // 86400)
    if precise and ago < 60:
        when = "Just now"
    elif precise and ago < 3600:
        n = int(ago // 60)
        when = f"{n} minute{'' if n == 1 else 's'} ago"
    elif precise and ago < 86400 and days == 0:
        n = int(ago // 3600)
        when = f"{n} hour{'' if n == 1 else 's'} ago"
    elif days <= 1 and ago < 86400 * 2:
        when = "Today" if days == 0 else "Yesterday"
    elif ago < 86400 * 7:
        when = f"{int(ago // 86400)} days ago"
    elif ago < 86400 * 28:
        n = int(ago // (86400 * 7))
        when = f"{n} week{'' if n == 1 else 's'} ago"
    else:
        when = time.strftime("%d %b %Y", time.localtime(t)).lstrip("0")
    return when, exact


class InfoDialog(QDialog):
    """Song info: everything known about one song, its details to edit, and an online lookup that fills them in.

    Nothing is saved while it's open. After Save, self.changes holds Meta.edit's arguments (Window.find_info
    applies them). The music file itself is never changed."""
    COVER = 250
    orphans = []  # lookups still running when a window closed: kept alive until they finish

    def __init__(self, win, item):
        super().__init__(win)
        self.win, self.item = win, item
        self.hits, self.thumbs, self.thread, self.fetch, self.want = [], {}, None, None, None
        self.match = None         # the online release that was picked
        self.art = None           # None: keep the cover; bytes: a new image; str: an art file name ("" = no cover)
        self.art_pm = None        # preview of self.art
        self.art_small = False    # self.art is only the search thumbnail (the full cover is still coming)
        self.forget_match = False
        self.changes = None
        m = self.m = win.meta.get(item.fid)
        facts = M.file_facts(item.path)
        self.expect = int(m.get("duration") or facts["duration"] or 0)
        self.start = {"title": win.title(item), "artist": win.artist(item),
                      "album": m.get("album") or "", "genre": m.get("genre") or ""}
        self.setWindowTitle("Song info")
        dark_titlebar(self)
        self.setStyleSheet("QPushButton#primary:disabled { background:rgba(127,216,192,46); color:rgba(246,245,243,90); }")
        self.resize(880, 730)
        self.setMinimumSize(760, 620)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 20)
        outer.setSpacing(16)
        cols = QHBoxLayout()
        cols.setSpacing(32)
        outer.addLayout(cols, 1)

        # ---- left: the song as it will look, and everything known about the file
        side = QWidget()
        side.setFixedWidth(self.COVER)
        left = QVBoxLayout(side)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(3)
        self.p_art = QLabel()
        self.p_art.setFixedSize(self.COVER, self.COVER)
        left.addWidget(self.p_art)
        left.addSpacing(12)
        self.p_title = QLabel("", objectName="big")
        self.p_title.setWordWrap(True)
        self.p_artist = QLabel("", objectName="soft")
        self.p_artist.setWordWrap(True)
        self.p_album = QLabel("", objectName="dim")
        self.p_album.setWordWrap(True)
        for lab in (self.p_title, self.p_artist, self.p_album):
            lab.setTextFormat(Qt.PlainText)
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            left.addWidget(lab)
        left.addSpacing(14)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        fm = self.fontMetrics()
        room = self.COVER - 70

        def link(url, text):
            text = fm.elidedText(text, Qt.ElideRight, room)
            return (f'<a href="{html.escape(url, True)}" style="color:{ui.SOFT}; text-decoration:underline;">'
                    f'{html.escape(text)}</a>')

        def short(url):
            return re.sub(r"^https?://(www\.)?", "", url).rstrip("/")

        rate, ch = facts["rate"], facts["channels"]
        fmt = " · ".join(x for x in (
            facts["format"] + (f" ({facts['codec']})" if facts["codec"] else ""),
            f"{rate / 1000:g} kHz" if rate else "",
            {1: "mono", 2: "stereo"}.get(ch, f"{ch} channels" if ch else "")) if x)
        bitrate = m.get("bitrate") or facts["bitrate"]
        added = time.strftime("%d %b %Y", time.localtime(item.mtime)).lstrip("0")
        if time.time() - item.mtime < 86400 * 14:
            added += f"  ({age_text(item.mtime)})"
        url, info_url = m.get("url") or "", m.get("info_url") or ""
        kept = (m.get("original") or {}).get("backup", "")
        rows = [("Edited", f"{m.get('edited')} · original kept, Revert to original in the right-click menu"
                 if kept and os.path.exists(kept) else "", kept),
                ("Length", clock(self.expect * 1000) if self.expect else "", ""),
                ("Quality", f"{bitrate} kbps" if bitrate else "", ""),
                ("Format", fmt, ""),
                ("Year", facts["year"], ""),
                ("Size", size_text(item.size), ""),
                ("Added", added, time.strftime("%A %d %B %Y, %H:%M", time.localtime(item.mtime))),
                ("In", f"{item.kind} / {item.category}" if not item.linked
                 else Path(item.path).parent.name + " (linked)", ""),
                ("From", link(url, (M.source_of(url) or "Link") + " · " + short(url)) if url.startswith("http") else "",
                 url),
                ("Matched", link(info_url, (M.source_of(info_url) or "Link") + " · " + short(info_url))
                 if info_url.startswith("http") and info_url != url else "", info_url),
                ("File", fm.elidedText(Path(item.path).name, Qt.ElideMiddle, room) + "\n"
                 + fm.elidedText(os.path.normpath(Path(item.path).parent), Qt.ElideMiddle, room),
                 os.path.normpath(item.path))]
        n = 0
        for key, value, tip in rows:
            if not value:
                continue
            k, v = QLabel(key, objectName="dim"), QLabel(value)
            v.setWordWrap(True)
            v.setToolTip(tip)
            if value.startswith("<a "):
                v.setTextFormat(Qt.RichText)
                v.setOpenExternalLinks(True)
                v.setTextInteractionFlags(Qt.TextBrowserInteraction)
            else:
                v.setTextFormat(Qt.PlainText)
                v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(k, n, 0, Qt.AlignTop)
            grid.addWidget(v, n, 1)
            n += 1
        left.addLayout(grid)
        reveal = QPushButton("Show in Explorer", objectName="weblink")
        reveal.setStyleSheet("padding-left:0;")
        reveal.clicked.connect(lambda: win.reveal(item.path))
        row = QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 0)
        row.addWidget(reveal)
        row.addStretch()
        left.addLayout(row)
        left.addStretch()
        cols.addWidget(side, 0, Qt.AlignTop)

        # ---- right: the details to edit, and the online lookup that can fill them in
        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(QLabel("DETAILS", objectName="section"))
        hint = QLabel("Saved in Stash only. The music file itself is never changed.", objectName="dim")
        hint.setWordWrap(True)
        right.addWidget(hint)
        right.addSpacing(4)
        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        form.setColumnStretch(1, 1)
        self.fields = {}
        for n, (key, label, empty) in enumerate((("title", "Title", item.title), ("artist", "Artist", "Unknown"),
                                                 ("album", "Album", "None"), ("genre", "Genre", "None"))):
            e = QLineEdit(self.start[key])
            e.setPlaceholderText(empty)
            e.setCursorPosition(0)
            e.textChanged.connect(self.refresh)
            e.returnPressed.connect(self.save)
            self.fields[key] = e
            form.addWidget(QLabel(label, objectName="dim"), n, 0)
            form.addWidget(e, n, 1)
        right.addLayout(form)
        right.addSpacing(2)
        art_row = QHBoxLayout()
        art_row.setSpacing(8)
        art_row.addSpacing(fm.horizontalAdvance("Artist") + 14)
        b_cover = QPushButton("Change cover…")
        b_cover.clicked.connect(self.pick_cover)
        self.b_nocover = QPushButton("Remove cover")
        self.b_nocover.clicked.connect(self.remove_cover)
        b_tags = QPushButton("Use the file's own tags")
        b_tags.setToolTip("Go back to the title, artist, album, genre and cover written in the file")
        b_tags.clicked.connect(self.use_tags)
        for b in (b_cover, self.b_nocover, b_tags):
            art_row.addWidget(b)
        art_row.addStretch()
        right.addLayout(art_row)
        right.addSpacing(18)
        right.addWidget(QLabel("LOOK IT UP ONLINE", objectName="section"))
        sub = QLabel("Pick a release to fill in the details and cover above. Nothing is saved until you press Save."
                     + (f" ✓ marks the same length as yours ({self.expect // 60}:{self.expect % 60:02d})."
                        if self.expect else ""), objectName="dim")
        sub.setWordWrap(True)
        right.addWidget(sub)
        right.addSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.query = QLineEdit((win.artist(item) + " " + win.title(item)).strip(), objectName="search")
        first = re.split(r",|&| x |\bfeat\.?|\bft\.?", win.artist(item), maxsplit=1)[0]
        self.alt = " ".join((first + " " + re.sub(r"[\(\[].*?[\)\]]", " ", win.title(item))).split())
        self.query.setPlaceholderText("Artist and title, or a Spotify / SoundCloud / YouTube link")
        self.query.setCursorPosition(0)
        glass = QLabel(ui.SEARCH, self.query)
        glass.setStyleSheet(f"font-family:'{ui.ICONS}'; font-size:16px; color:{ui.DIM};")
        glass.setGeometry(17, 12, 20, 20)
        glass.setAttribute(Qt.WA_TransparentForMouseEvents)
        go = QPushButton("Search")
        go.setMinimumHeight(44)
        go.clicked.connect(self.search)
        self.query.returnPressed.connect(self.search)
        top.addWidget(self.query, 1)
        top.addWidget(go)
        right.addLayout(top)
        right.addSpacing(4)
        self.list = QListWidget()
        self.list.setItemDelegate(ui.HitRow(self.list, self.expect))
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.itemClicked.connect(lambda it: self.pick(self.list.row(it)))
        self.list.installEventFilter(self)
        self.list.setMinimumHeight(150)
        right.addWidget(self.list, 1)
        self.empty = QLabel("", self.list, objectName="dim")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.found = QLabel("", objectName="dim")
        right.addWidget(self.found)
        cols.addLayout(right, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.note = QLabel("", objectName="soft")
        self.note.setWordWrap(True)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.save_btn = QPushButton("Save", objectName="primary")
        self.save_btn.setMinimumWidth(96)
        self.save_btn.clicked.connect(self.save)
        for b in (go, cancel, self.save_btn, b_cover, self.b_nocover, b_tags, reveal):
            b.setAutoDefault(False)
            b.setDefault(False)
            b.setCursor(Qt.PointingHandCursor)
        bottom.addWidget(self.note, 1)
        bottom.addWidget(cancel)
        bottom.addWidget(self.save_btn)
        outer.addLayout(bottom)
        self.refresh()
        self.fields["title"].setFocus()
        self.search()

    # ---- what the song will look like after Save
    def values(self):
        return {k: e.text().strip() for k, e in self.fields.items()}

    def cover_preview(self, title):
        c = self.COVER
        if self.art is None:
            pm = self.win.cover(self.item, c, 18)
        else:
            pm = rounded(self.art_pm, c, c, 18) if self.art_pm and not self.art_pm.isNull() else None
        return pm or ui.tile_pixmap(title, c, c, 18, c * 3 // 10)

    def refresh(self, *_):
        v = self.values()
        title = v["title"] or self.item.title
        self.p_title.setText(title)
        self.p_artist.setText(v["artist"])
        self.p_artist.setVisible(bool(v["artist"]))
        self.p_album.setText("  ·  ".join(x for x in (v["album"], v["genre"]) if x))
        self.p_album.setVisible(bool(self.p_album.text()))
        self.p_art.setPixmap(self.cover_preview(title))
        has_cover = bool(self.m.get("art")) if self.art is None else bool(self.art)
        self.b_nocover.setVisible(has_cover)
        changed = [k for k in ("title", "artist", "album", "genre") if v[k] != self.start[k]]
        if self.art is not None:
            changed.append("cover")
        what = ", ".join(changed[:-1]) + (" and " if len(changed) > 1 else "") + (changed[-1] if changed else "")
        if self.match:
            src = self.match.get("source") or M.source_of(self.match.get("url")) or "the catalogue"
            text = f"Filled in from {src}" + (f": {what} will change." if changed else ". Nothing differs from now.")
        elif changed or self.forget_match:
            text = " ".join(x for x in (what[:1].upper() + what[1:] + " will change." if changed else "",
                                        "The online match will be forgotten." if self.forget_match else "") if x)
        else:
            text = ""
        self.note.setText(text)
        self.save_btn.setEnabled(bool(changed or self.match or self.forget_match))

    # ---- cover
    def pick_cover(self, *_):
        path, _ = QFileDialog.getOpenFileName(self, "Pick a cover image", str(Path.home() / "Pictures"),
                                              "Images (*.jpg *.jpeg *.png *.webp *.bmp *.gif)")
        if not path:
            return
        try:
            data = Path(path).read_bytes()
        except OSError as e:
            return self.note.setText(f"Couldn't read that image: {e}")
        pm = QPixmap()
        if not pm.loadFromData(data):
            return self.note.setText("That file isn't an image Stash can read.")
        self.art, self.art_pm, self.art_small, self.want = data, pm, False, None
        self.refresh()

    def remove_cover(self, *_):
        self.art, self.art_pm, self.art_small, self.want = "", None, False, None
        self.refresh()

    def use_tags(self, *_):
        """Back to what's written in the file: its tags, its embedded cover, no online match."""
        tags = M.read_tags(self.item.path)
        for k, e in self.fields.items():
            e.setText(tags.get(k) or (self.item.title if k == "title" else ""))
            e.setCursorPosition(0)
        name = tags.get("art") or ""
        if name:  # the cover inside the file
            self.art, self.art_small = name, False
            self.art_pm = QPixmap(str(M.ART / name))
            if self.art == (self.m.get("art") or ""):
                self.art = None  # the same cover as now
        else:  # none inside: the one from where it was downloaded, like when it was first added
            self.art, self.art_pm, self.art_small = None, None, False
            if (self.m.get("url") or "").startswith("http"):
                self.get_cover({"url": self.m["url"], "cover": ""})
        self.match = None
        self.forget_match = bool(self.m.get("info_url"))
        self.list.clearSelection()
        self.refresh()

    # ---- online lookup
    def eventFilter(self, obj, e):
        if obj is self.list and e.type() == QEvent.Resize:
            self.empty.setGeometry(20, 0, self.list.width() - 40, self.list.height())
        elif obj is self.list and e.type() == QEvent.KeyPress and e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.pick(self.list.currentRow())
            return True
        return super().eventFilter(obj, e)

    def search(self, *_):
        if self.thread and self.thread.isRunning():
            return
        self.found.setText("")
        self.empty.setText("Searching…")
        self.list.clear()
        self.hits = []
        self.thread = M.LookupThread(self.query.text(), self.alt)
        self.thread.found.connect(self.show_hits)
        self.thread.start()

    def show_hits(self, hits, problem):
        self.hits = hits
        problem = problem or "No matches."
        if "Try just" not in problem:
            problem += "\nTry just the artist and title, or paste a link."
        self.empty.setText("" if hits else problem)
        if hits:
            n = len(hits)
            same = sum(1 for h in hits if self.expect and abs((h["duration"] or 0) - self.expect) <= 3)
            self.found.setText(f"{n} result{'' if n == 1 else 's'}" + (f", {same} the same length" if same else "")
                               + ". Click one to fill in the details.")
        for h in hits:
            h.setdefault("source", M.source_of(h.get("url", "")) or "Deezer")
            data = h.pop("bytes", b"")
            self.thumbs[h.get("url", "")] = data
            pm = QPixmap()
            it = QListWidgetItem(h["title"])
            it.setData(Qt.UserRole, h)
            it.setData(Qt.UserRole + 1, rounded(pm, 50, 50, 9) if pm.loadFromData(data) else None)
            it.setToolTip(h.get("url", ""))
            self.list.addItem(it)
        if hits:  # the keyboard starts on the best guess (the first one that's the same length); picking is up to you
            best = next((n for n, h in enumerate(hits) if self.expect and abs((h["duration"] or 0) - self.expect) <= 3), 0)
            from PyQt5.QtCore import QItemSelectionModel
            self.list.setCurrentRow(best, QItemSelectionModel.NoUpdate)

    def pick(self, row):
        """Fill the details and cover from a result. Nothing is saved yet."""
        if not 0 <= row < len(self.hits):
            return
        h = self.match = self.hits[row]
        self.forget_match = False
        for k in ("title", "artist", "album"):
            if h.get(k):
                self.fields[k].setText(h[k])
                self.fields[k].setCursorPosition(0)
        pm = QPixmap()
        small = self.thumbs.get(h.get("url", ""), b"")
        if small and pm.loadFromData(small):
            self.art, self.art_pm, self.art_small = small, pm, True
        else:
            self.art, self.art_pm, self.art_small = None, None, False
        self.refresh()
        self.get_cover(h)

    def get_cover(self, hit):
        """Fetch a full-size cover in the background; it becomes the new cover unless something else is chosen first."""
        if self.fetch and self.fetch.isRunning():
            self.fetch.found.disconnect()
            InfoDialog.orphans.append(self.fetch)
            self.fetch.finished.connect(lambda t=self.fetch: InfoDialog.orphans.remove(t))
        self.want = hit.get("url", "")
        self.fetch = M.CoverThread(hit)
        self.fetch.found.connect(self.on_cover)
        self.fetch.start()

    def on_cover(self, url, data):
        if url != self.want or not data:
            return
        self.want = None
        pm = QPixmap()
        if pm.loadFromData(data):
            import hashlib
            same = hashlib.sha1(data).hexdigest()[:20] + ".jpg" == self.m.get("art")  # how M.save_art names it
            self.art, self.art_pm, self.art_small = (None, None, False) if same else (data, pm, False)
            self.refresh()

    # ---- closing
    def save(self, *_):
        if not self.save_btn.isEnabled():
            return
        v = self.values()
        fields = {k: v[k] for k in v if v[k] != self.start[k]}
        if self.forget_match and not self.match:
            fields["info_url"] = ""
        art = None if self.art_small else self.art  # only the thumbnail so far: Meta.edit fetches the full cover
        self.changes = {"fields": fields, "art": art, "match": self.match}
        self.accept()

    def done(self, code):
        for t in (self.thread, self.fetch):
            if t and t.isRunning():  # don't wait for the network: let it finish on its own
                t.found.disconnect()
                InfoDialog.orphans.append(t)
                t.finished.connect(lambda t=t: InfoDialog.orphans.remove(t))
        super().done(code)


class Model(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.UserRole:
            return self.rows[index.row()]
        if role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            return self.rows[index.row()].title
        if role == Qt.ToolTipRole:
            return self.rows[index.row()].path

    def flags(self, index):
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def mimeTypes(self):
        return ["text/uri-list"]

    def mimeData(self, indexes):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(self.rows[i.row()].path) for i in indexes])
        return mime

    def supportedDragActions(self):
        return Qt.CopyAction | Qt.LinkAction  # dragging out never moves the library file


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callbacks):
        super().__init__()
        self.callbacks = callbacks

    def nativeEventFilter(self, kind, message):
        if bytes(kind) == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam in self.callbacks:
                QTimer.singleShot(0, self.callbacks[msg.wParam])
                return True, 0
        return False, 0


def register_hotkey(text, number=0xB17):
    mods = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}
    value, vk = 0x4000, None  # 0x4000: no auto-repeat
    for part in text.lower().replace(" ", "").split("+"):
        if part in mods:
            value |= mods[part]
        elif part == "space":
            vk = 0x20
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part[:1] == "f" and part[1:].isdigit():
            vk = 0x6F + int(part[1:])
    return bool(vk and value & 0xF and ctypes.windll.user32.RegisterHotKey(None, number, value, vk))


class UpdateCheck(QThread):
    done = pyqtSignal(str, str)

    def run(self):
        self.done.emit(*updater.check())


class NotesLoad(QThread):
    done = pyqtSignal(list, str)

    def run(self):
        self.done.emit(*updater.release_notes())


class SettingsDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Settings")
        self.setFixedWidth(740)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 22)
        outer.setSpacing(0)
        top = QHBoxLayout()
        self.head = QLabel("Settings", objectName="dialoghead")
        top.addWidget(self.head)
        top.addStretch()
        self.tabs = []
        for n, name in enumerate(("Settings", "Patch notes")):
            b = QPushButton(name, objectName="tab")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _, n=n: self.show_page(n))
            top.addWidget(b)
            self.tabs.append(b)
        outer.addLayout(top)
        outer.addSpacing(14)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)
        # scrolls like the patch notes, so a short screen never squashes the rows into each other
        page = QWidget(objectName="notesbox")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(0)
        self.set_scroll = QScrollArea(objectName="notes")
        self.set_scroll.setWidgetResizable(True)
        self.set_scroll.setFrameShape(QFrame.NoFrame)
        self.set_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.set_scroll.setWidget(page)
        self.set_page = page
        self.pages.addWidget(self.set_scroll)
        self.notes_loaded, self.notes_thread = False, None

        # -- Library
        card = self.card(lay, "Library")
        self.folder = self.row(card, "Library folder", str(L.ROOT))
        self.add_buttons(self.folder, ("Open", lambda: os.startfile(str(L.ROOT))), ("Change…", win.move_library))
        self.line(card)
        self.hidden_row = self.row(card, "Hidden from the sidebar", "")
        self.show_all = QPushButton("Show all")
        self.show_all.setCursor(Qt.PointingHandCursor)
        self.show_all.clicked.connect(lambda: win.unhide())
        self.hidden_row.controls.addWidget(self.show_all)
        self.line(card)
        self.linked = self.row(card, "Linked folders", "")
        self.add_buttons(self.linked, ("Link a folder…", lambda: (self.hide(), win.link_folder(), self.refresh())))

        # -- General
        card = self.card(lay, "General")
        r = self.row(card, "Start with Windows", "Stash waits in the tray, so the hotkey works straight away.")
        self.autostart = Toggle()
        self.autostart.toggled.connect(self.set_autostart)
        r.controls.addWidget(self.autostart)
        self.line(card)
        r = self.row(card, "Pause Spotify and the browser when Stash plays",
                     "So two songs never play over each other. When Stash is quiet, its player controls them instead.")
        self.pause_others = Toggle()
        self.pause_others.toggled.connect(lambda on: (win.lib.settings.__setitem__("pause_others", on),
                                                      win.lib.save_settings()))
        r.controls.addWidget(self.pause_others)
        self.line(card)
        r = self.row(card, "When you close the window",
                     "Hidden in the tray, Stash keeps the hotkey and downloads going. Minimised, it stays on the "
                     "taskbar and keeps playing. Quit closes it completely.")
        self.close_pick = Dropdown()
        for label, key in CLOSE_CHOICES:
            self.close_pick.addItem(label, key)
        self.close_pick.setCurrentIndex(max(0, self.close_pick.findData(win.close_action())))
        self.close_pick.currentIndexChanged.connect(
            lambda _: (win.lib.settings.__setitem__("close_action", self.close_pick.currentData()),
                       win.lib.save_settings()))
        r.controls.addWidget(self.close_pick)

        # -- Updates
        card = self.card(lay, "Updates")
        dev = updater.is_dev_copy()
        r = self.row(card, "Check for updates", f"You have Stash {updater.current_version()}" +
                     ("  ·  your copy is the source, so it only publishes" if dev else ""))
        self.freq = Dropdown()
        self.freq.setMinimumWidth(190)
        for label, minutes in updater.FREQUENCIES:
            self.freq.addItem(label, minutes)
        self.freq.setCurrentIndex(max(0, self.freq.findData(win.update_minutes())))
        self.freq.currentIndexChanged.connect(lambda _: win.set_update_minutes(self.freq.currentData()))
        r.controls.addWidget(self.freq)
        self.line(card)
        self.status_row = self.row(card, "", "")
        self.check = QPushButton("Check now")
        self.check.setCursor(Qt.PointingHandCursor)
        self.check.clicked.connect(win.check_updates)
        self.restart_btn = QPushButton("Restart now", objectName="primary")
        self.restart_btn.setCursor(Qt.PointingHandCursor)
        self.restart_btn.clicked.connect(lambda: win.restart_app(hidden=False))
        self.status_row.controls.addWidget(self.check)
        self.status_row.controls.addWidget(self.restart_btn)

        # -- Shortcuts
        card = self.card(lay, "Keyboard shortcuts")
        hot, grab = win.lib.settings.get("hotkey", "Ctrl+Alt+Space"), win.lib.settings.get("grab_hotkey", "Ctrl+Alt+D")
        keys = [(hot, "Open or hide Stash"), (grab, "Download what's playing"), ("Space", "Play / pause"),
                ("Ctrl+Enter", "Show in Explorer"), ("Ctrl+C", "Copy the file"), ("Ctrl+D", "Favourite"),
                ("F2", "Rename"), ("Del", "Delete"), ("Ctrl+F", "Search"), ("Esc", "Hide Stash")]
        grid = QGridLayout()
        grid.setContentsMargins(0, 12, 0, 6)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        grid.setColumnMinimumWidth(0, 150)
        grid.setColumnMinimumWidth(2, 150)
        for n, (combo, what) in enumerate(keys):
            r, c = n // 2, (n % 2) * 2
            caps = QHBoxLayout()
            caps.setSpacing(3)
            for i, part in enumerate(combo.split("+")):
                if i:
                    caps.addWidget(QLabel("+", objectName="plus"))
                cap = QLabel(part, objectName="key")
                cap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                caps.addWidget(cap)
            caps.addStretch()
            holder = QWidget()
            holder.setLayout(caps)
            caps.setContentsMargins(0, 0, 0, 0)
            grid.addWidget(holder, r, c)
            what_label = QLabel(what, objectName="soft")
            what_label.setMinimumWidth(what_label.sizeHint().width())
            grid.addWidget(what_label, r, c + 1)
        card.addLayout(grid)
        tip = QLabel("Drag any song or clip straight from the list into your video editor.", objectName="dim")
        tip.setContentsMargins(0, 4, 0, 10)
        card.addWidget(tip)

        lay.addStretch()

        # -- Patch notes
        notes = QWidget()
        nl = QVBoxLayout(notes)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(8)
        self.notes_state = QLabel("", objectName="dim")
        self.notes_state.setContentsMargins(4, 0, 0, 0)
        nl.addWidget(self.notes_state)
        scroll = QScrollArea(objectName="notes")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.notes_box = QWidget(objectName="notesbox")
        self.notes_lay = QVBoxLayout(self.notes_box)
        self.notes_lay.setContentsMargins(0, 0, 8, 0)
        self.notes_lay.setSpacing(12)
        self.notes_lay.addStretch()
        scroll.setWidget(self.notes_box)
        nl.addWidget(scroll, 1)
        self.pages.addWidget(notes)

        outer.addSpacing(18)
        done = QPushButton("Done", objectName="primary")
        done.setCursor(Qt.PointingHandCursor)
        done.setMinimumWidth(110)
        done.clicked.connect(self.accept)
        outer.addWidget(done, 0, Qt.AlignRight)
        dark_titlebar(self)
        self.show_page(0)
        self.refresh()

    # -- tabs
    def show_page(self, n):
        self.pages.setCurrentIndex(n)
        for i, b in enumerate(self.tabs):
            b.setChecked(i == n)
        self.head.setText(("Settings", "Patch notes")[n])
        if n == 1 and not self.notes_loaded and not (self.notes_thread and self.notes_thread.isRunning()):
            self.notes_state.setText("Loading the patch notes…")
            self.notes_thread = NotesLoad(self)
            self.notes_thread.done.connect(self.show_notes)
            self.notes_thread.start()

    def show_notes(self, releases, problem):
        self.notes_loaded = bool(releases)
        self.notes_state.setText(problem)
        self.notes_state.setVisible(bool(problem))
        while self.notes_lay.count() > 1:
            w = self.notes_lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        have, staged = updater.parse(updater.current_version()), updater.staged_version()
        for n, r in enumerate(releases):
            box = Glass(16)
            bl = QVBoxLayout(box)
            bl.setContentsMargins(20, 16, 20, 16)
            bl.setSpacing(8)
            row = QHBoxLayout()
            row.setSpacing(10)
            row.addWidget(QLabel(f"Stash {r['version']}", objectName="settitle"))
            v = updater.parse(r["version"])
            badge = ("You have this" if v == have else
                     "Downloaded, installs soon" if staged and v == updater.parse(staged) else
                     "New" if v > have else "")
            if badge:
                tag = QLabel(badge, objectName="key")
                row.addWidget(tag)
            row.addStretch()
            when, exact = release_when(r)
            stamp = QLabel(when, objectName="dim")
            stamp.setToolTip(exact)
            row.addWidget(stamp)
            bl.addLayout(row)
            lines = []
            for line in r["notes"].splitlines():
                line = line.strip()
                if not line:
                    continue
                if line[:2] in ("- ", "* ", "• "):
                    line = "•   " + line[2:].strip()
                lines.append(line.replace("**", ""))
            body = QLabel("".join(f'<div style="margin-bottom:6px">{html.escape(x)}</div>' for x in lines)
                          or "Small fixes.", objectName="soft")
            body.setWordWrap(True)
            body.setTextFormat(Qt.RichText)
            bl.addWidget(body)
            self.notes_lay.insertWidget(n, box)
        self.win.tint_labels(self)

    # -- building blocks
    def card(self, lay, title):
        lay.addSpacing(10)
        lab = QLabel(title.upper(), objectName="section")
        lab.setContentsMargins(4, 0, 0, 6)
        lay.addWidget(lab)
        box = Glass(16)
        inner = QVBoxLayout(box)
        inner.setContentsMargins(18, 6, 16, 6)
        inner.setSpacing(0)
        lay.addWidget(box)
        return inner

    def row(self, card, title, sub):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 12, 0, 12)
        h.setSpacing(14)
        words = QVBoxLayout()
        words.setSpacing(3)
        w.title = QLabel(title, objectName="settitle")
        w.sub = QLabel(sub, objectName="dim")
        w.sub.setWordWrap(True)
        w.sub.setTextFormat(Qt.PlainText)
        words.addWidget(w.title)
        words.addWidget(w.sub)
        h.addLayout(words, 1)
        w.controls = QHBoxLayout()
        w.controls.setSpacing(8)
        h.addLayout(w.controls)
        card.addWidget(w)
        return w

    def add_buttons(self, row, *buttons):
        for text, fn in buttons:
            b = QPushButton(text)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            row.controls.addWidget(b)

    def line(self, card):
        f = QFrame()
        f.setFixedHeight(1)
        f.setStyleSheet("background:rgba(255,255,255,18);")
        card.addWidget(f)

    def set_autostart(self, on):
        set_autostart(on)
        self.win.say("Stash will start with Windows" if on else "Stash won't start with Windows", 2500)

    # -- state
    def refresh(self):
        self.folder.sub.setText(str(L.ROOT))
        links = [f for f in self.win.lib.settings.get("linked_folders", [])]
        self.linked.sub.setText("\n".join(links) if links else
                                "Show another folder (like your clips) here without moving anything into the library.")
        hidden = self.win.hidden_list()
        self.hidden_row.sub.setText(", ".join(self.win.hidden_name(e) for e in hidden) if hidden else
                                    "Nothing. Right-click a type or folder on the left to hide it.")
        self.show_all.setVisible(bool(hidden))
        self.autostart.set_quietly(autostart_on())
        self.pause_others.set_quietly(self.win.lib.settings.get("pause_others", True))
        accent = self.win.accent
        self.autostart.color = self.pause_others.color = accent
        self.win.tint_labels(self)
        self.show_state()

    def show_state(self):
        status, text = self.win.update_state
        title, sub = {
            "staged": (f"Stash {text} is ready", "It installs itself next time Stash is hidden, or restart now."),
            "latest": ("You're up to date", "Stash checks again by itself."),
            "checking": ("Checking…", "Looking for a newer version."),
            "dev": ("Updates are off here", "This copy is the source code, so it never replaces itself."),
            "error": ("Couldn't check just now", text),
        }.get(status, ("Updates", "Stash looks for new versions on GitHub."))
        self.status_row.title.setText(title)
        self.status_row.sub.setText(sub)
        self.restart_btn.setVisible(status == "staged")
        self.check.setVisible(status != "staged")
        self.check.setEnabled(status != "checking")

    def fit_page(self):
        """The settings page keeps the full height its rows need, so a short window scrolls instead of squashing
        them (wrapped descriptions otherwise get squeezed into each other)."""
        lay, w = self.set_page.layout(), self.set_scroll.viewport().width()
        need = lay.heightForWidth(w) if lay.hasHeightForWidth() and w > 0 else -1
        need = max(need, lay.minimumSize().height(), 0 if need > 0 else self.set_page.sizeHint().height())
        if self.set_page.minimumHeight() != need:
            self.set_page.setMinimumHeight(need)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.fit_page)
        QTimer.singleShot(0, self.update)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, self.fit_page)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(ui.BG))
        ui.glow_spot(p, QPointF(self.width() * 0.1, 0), 340, self.win.accent, 70)
        ui.glow_spot(p, QPointF(self.width(), self.height()), 380, ui.partner(self.win.accent), 45)


class Window(QWidget):
    def __init__(self, lib):
        super().__init__()
        self.lib, self.items, self.current = lib, [], None
        self.jobs, self.thumbs, self.pending = [], {}, set()
        self.meta, self.covers, self.meta_thread, self.tried = M.Meta(), {}, None, set()
        self.probes, self.probed = [], {}
        self.accent, self.looks = QColor(ui.ACCENT), {}
        self.heard, self.grabs = [], {}
        self.listener = listening.Listener()
        self.listener.changed.connect(self.on_heard)
        self.listener.snapshot.connect(self.on_snapshot)
        self.listener.refused.connect(self.on_refused)
        self.notify = lambda title, text: None
        self.muted = False
        self.lamp, self.lamp_from, self.lamp_to = (None, QColor(ui.ACCENT)), QColor(ui.ACCENT), QColor(ui.ACCENT)
        self.back, self.back_old, self.fade = None, None, 1.0
        self.fader = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=520)
        self.fader.setEasingCurve(QEasingCurve.OutCubic)
        self.fader.valueChanged.connect(self.on_fade)
        self.bars, self.over_cover, self.press = [0.0] * 5, False, None
        self.bands, self.energy, self.at_ms, self.at_time, self.last_tick, self.frame = b"", 0.0, 0.0, 0.0, 0.0, 0
        self.sort_by = tuple(lib.settings.get("sort") or ("", False))
        self.view_key = ("kind", "Songs")
        self.setObjectName("root")
        self.fx = FX.full(lib.settings.get("fx"))
        self.repeat = lib.settings.get("repeat") if lib.settings.get("repeat") in ("off", "one", "all") else "off"
        self.media_tempo, self.fx_token, self.wanted, self.seek_after, self.fx_panel = 1.0, 0, None, None, None
        # pausing other players: what's allowed to play alongside Stash, and when we last paused what
        self.local_on, self.left_play, self.alongside, self.sent_pause = False, 0.0, set(), {}
        self.server, self.tray, self.settings_dialog, self.updating = None, None, None, None
        # the player bar can drive Spotify, a browser tab or any other player Windows knows about
        self.last_active, self.remote_key, self.remote_shown, self.local_peaks = "local", None, None, b""
        self.remote_app = None  # an outside player picked from the sidebar: the bar sticks to it
        self.remote_loop = None  # key of an outside song Stash keeps looping itself (for players that can't)
        self.multi, self.drop_row = set(), None  # songs that sit in more than one folder; folder under a drag
        self.update_state = ("staged", updater.staged_version()) if updater.staged_version() else ("", "")
        if updater.is_dev_copy():
            self.update_state = ("dev", "This is your development copy, so it doesn't update itself. "
                                        "Publish new versions with publish.py.")
        self.setWindowTitle("Stash")
        self.setAcceptDrops(True)
        self.resize(1380, 820)
        self.setMinimumSize(1120, 660)
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(3)
        self.sig = Signals()
        self.sig.thumb.connect(self.on_thumb)
        self.sig.wave.connect(self.on_wave)
        self.sig.fx.connect(self.on_fx)
        self.sig.exported.connect(self.on_exported)
        self.sig.replaced.connect(self.on_replaced)
        self.fx_timer = QTimer(self, singleShot=True, interval=260)  # wait for a dragged dial to settle
        self.fx_timer.timeout.connect(self.reload_fx)
        self.build()
        self.make_player()
        self.anim = QTimer(self, interval=15)
        self.anim.setTimerType(Qt.PreciseTimer)
        self.anim.timeout.connect(self.animate)
        self.watcher = QFileSystemWatcher(self)
        self.rescan_timer = QTimer(self, singleShot=True, interval=600)
        self.rescan_timer.timeout.connect(self.rescan)
        self.watcher.directoryChanged.connect(lambda *_: self.rescan_timer.start())
        self.scanner, self.rescan_again = None, False
        self.rescan()
        self.listener.start()
        seen = lib.settings.get("last_version")
        if seen != updater.current_version():
            if seen and not updater.is_dev_copy():
                QTimer.singleShot(2500, lambda: self.say(
                    f"Updated to Stash {updater.current_version()}. See what's new in Settings → Patch notes.", 10000))
            lib.settings["last_version"] = updater.current_version()
        self.quiet_timer = QTimer(self, interval=60_000)  # while an update waits: is now a good moment?
        self.quiet_timer.timeout.connect(self.update_if_idle)
        if self.update_state[0] == "staged":
            self.quiet_timer.start()
        self.remote_loop_timer = QTimer(self, interval=250)
        self.remote_loop_timer.timeout.connect(self.keep_looping)
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(lambda: self.check_updates(quiet=True))
        self.set_update_minutes(self.update_minutes(), save=False)
        if self.update_minutes():
            QTimer.singleShot(30_000, lambda: self.check_updates(quiet=True))  # soon after starting

    # ---- layout ----------------------------------------------------------
    def build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 14)
        outer.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(12)
        outer.addLayout(top, 1)

        side = Glass()
        side.setFixedWidth(244)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 12, 6, 10)
        self.rail = QListWidget()
        self.rail.setItemDelegate(RailRow(self))
        self.rail.setMouseTracking(True)
        self.rail.setFocusPolicy(Qt.NoFocus)
        self.rail.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.rail.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rail.currentItemChanged.connect(self.on_rail)
        self.rail.setContextMenuPolicy(Qt.CustomContextMenu)
        self.rail.customContextMenuRequested.connect(self.rail_menu)
        self.rail.setAcceptDrops(True)
        self.rail.viewport().setAcceptDrops(True)
        sl.addWidget(self.rail, 1)
        self.listen_title = QLabel("Listening now", objectName="soft")
        self.listen_title.setContentsMargins(10, 6, 0, 2)
        self.listen_title.hide()
        sl.addWidget(self.listen_title)
        self.listen_rows = [ListenRow(), ListenRow()]
        for row in self.listen_rows:
            row.hide()
            row.get.connect(self.grab)
            row.show_it.connect(self.show_grabbed)
            row.pick.connect(self.pick_remote)
            row.toggle.connect(self.toggle_remote)
            sl.addWidget(row)
        sl.addSpacing(4)
        self.settings_btn = SideButton(ui.GEAR, "Settings")
        self.settings_btn.clicked.connect(self.open_settings)
        sl.addWidget(self.settings_btn)
        top.addWidget(side)

        mid = QVBoxLayout()
        mid.setSpacing(8)
        mid.setContentsMargins(4, 4, 4, 0)
        top.addLayout(mid, 1)
        self.search = QLineEdit(objectName="search")
        self.search.setPlaceholderText("Search, or paste a YouTube / SoundCloud / Spotify link")
        self.search.textChanged.connect(self.on_text)
        glass = self.search_icon = QLabel(ui.SEARCH, self.search)
        glass.setStyleSheet(f"font-family:'{ui.ICONS}'; font-size:16px; color:{ui.DIM};")
        glass.setGeometry(17, 12, 20, 20)
        glass.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.search_clear = QPushButton(chr(0xE711), self.search, objectName="searchclear")
        self.search_clear.setCursor(Qt.ArrowCursor)
        self.search_clear.setFocusPolicy(Qt.NoFocus)
        self.search_clear.setToolTip("Clear (Esc)")
        self.search_clear.clicked.connect(lambda: (self.search.clear(), self.search.setFocus()))
        self.search_clear.hide()
        self.search.textChanged.connect(lambda t: self.search_clear.setVisible(bool(t)))
        mid.addWidget(self.search)

        self.getbar = Glass(20)
        g = QHBoxLayout(self.getbar)
        g.setContentsMargins(16, 10, 10, 10)
        g.addWidget(QLabel("Download as", objectName="soft"))
        self.getcat = Dropdown()
        self.getcat.setEditable(True)
        self.as_song, self.as_video = QPushButton("Song"), QPushButton("Video")
        for b in (self.as_song, self.as_video):
            b.setCheckable(True)
            b.setAutoExclusive(True)
            g.addWidget(b)
        self.as_song.setChecked(True)
        self.as_video.toggled.connect(self.fill_getcat)
        g.addSpacing(6)
        g.addWidget(QLabel("into", objectName="soft"))
        g.addWidget(self.getcat)
        g.addStretch()
        go = QPushButton("Download", objectName="primary")
        go.clicked.connect(self.start_download)
        g.addWidget(go)
        self.getbar.hide()
        mid.addWidget(self.getbar)

        # the library list, or an album / artist page opened from the player bar
        self.pages = QStackedWidget()
        libpage = QWidget()
        lib_lay = QVBoxLayout(libpage)
        lib_lay.setContentsMargins(0, 0, 0, 0)
        lib_lay.setSpacing(8)
        self.pages.addWidget(libpage)
        self.browse = browse.Page(self.in_library)
        self.browse.back.connect(self.browse_back)
        self.browse.open_album.connect(lambda i: self.open_page("album", album_id=i))
        self.browse.open_artist.connect(lambda i: self.open_page("artist", artist_id=i))
        self.browse.act.connect(self.browse_act)
        self.browse.get_all.connect(self.browse_get_all)
        self.pages.addWidget(self.browse)
        mid.addWidget(self.pages, 1)
        self.history, self.page_jobs = [], []
        # downloads: one queue for everything (search results, album / artist pages, pasted links), several at once
        self.dl_queue, self.dl_running, self.dl_keys, self.dl_saved, self.dl_failed = [], {}, set(), [], 0
        self.bar_click = QTimer(self, singleShot=True, interval=QApplication.doubleClickInterval())
        self.bar_click.timeout.connect(self.bar_clicked)
        self.bar_target = None

        title = QHBoxLayout()
        title.setContentsMargins(12, 10, 12, 2)
        self.heading = QLabel("", objectName="heading")
        self.summary = QLabel("", objectName="dim")
        self.halo = ui.CachedShadow(self.heading)  # blurs once, not on every frame of scrolling under it
        self.halo.setOffset(0, 0)
        self.halo.setBlurRadius(60)
        self.halo.setColor(self.accent)
        self.heading.setGraphicsEffect(self.halo)
        self.ring = QGraphicsDropShadowEffect(self.search)
        self.ring.setOffset(0, 0)
        self.ring.setBlurRadius(0)
        self.ring.setColor(self.accent)
        self.search.setGraphicsEffect(self.ring)
        title.addWidget(self.heading)
        title.addStretch()
        title.addWidget(self.summary, 0, Qt.AlignBottom)
        lib_lay.addLayout(title)

        self.model = Model()
        self.list = QListView()
        self.list.setModel(self.model)
        self.list.setItemDelegate(Row(self))
        self.list.setSelectionMode(QListView.ExtendedSelection)
        self.list.setDragEnabled(True)
        self.list.setDragDropMode(QListView.DragOnly)
        self.list.setMouseTracking(True)
        self.list.setUniformItemSizes(True)
        self.list.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)  # keeps header and rows aligned
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.menu)
        self.list.doubleClicked.connect(self.on_double)
        self.list.installEventFilter(self)
        self.list.viewport().installEventFilter(self)
        self.search.installEventFilter(self)
        self.rail.viewport().installEventFilter(self)  # drops onto folders (needs the list to exist first)
        self.scroller = QPropertyAnimation(self.list.verticalScrollBar(), b"value", self)
        self.scroller.setDuration(260)
        self.scroller.setEasingCurve(QEasingCurve.OutCubic)
        self.scroll_to = 0
        self.header = Header(self)
        self.header.sort.connect(self.on_sort)
        # while searching: a way to look online too, right under the heading where it's seen
        self.webhint = ui.LinkChip(ui.GLOBE)
        self.webhint.clicked.connect(lambda: self.update_web(force=True))
        self.webhint.hide()
        hint_row = QHBoxLayout()
        hint_row.setContentsMargins(10, 0, 12, 4)
        hint_row.addWidget(self.webhint)
        hint_row.addStretch()
        lib_lay.addLayout(hint_row)
        lib_lay.addWidget(self.header)
        lib_lay.addWidget(self.list, 1)

        # songs that aren't in the library yet, from YouTube / SoundCloud / Deezer
        self.webbox = QWidget()
        wb = QVBoxLayout(self.webbox)
        wb.setContentsMargins(0, 0, 0, 0)
        wb.setSpacing(6)
        wh = QHBoxLayout()
        wh.setContentsMargins(12, 4, 4, 0)
        self.webtitle = QLabel("Not in your library. Found online:", objectName="soft")
        self.webnote = QLabel("", objectName="dim")
        wh.addWidget(self.webtitle)
        wh.addSpacing(10)
        wh.addWidget(self.webnote, 1)
        wb.addLayout(wh)
        # each result has its own preview and download buttons; previews have their own player
        self.previewer = preview.Previewer(self)
        self.previewer.changed.connect(self.on_preview_changed)
        self.previewer.started.connect(self.on_preview_started)
        self.previewer.failed.connect(lambda t, m: self.say(f"{t}: {m}" if t else m, 8000))
        self.web_state = {}  # hit key -> download state: 'busy' / 'done' / 'failed'
        self.preview_web = False  # the preview playing came from the online results (not an album page)
        self.hit_tick = QTimer(self, interval=33)
        self.hit_tick.timeout.connect(self.on_preview_changed)
        self.web = QListWidget(objectName="web")
        self.web.setItemDelegate(ui.HitRow(self.web, buttons=True, status=self.hit_status, cover_click=True))
        self.web.setMouseTracking(True)
        self.web.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.web.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.web.itemDoubleClicked.connect(lambda it: self.web_get(it.data(Qt.UserRole) or {}))
        self.web_buttons = ui.HitButtons(self.web)
        self.web_buttons.clicked.connect(lambda act, h: self.hit_action(act, h, web=True))
        self.browse.songs.itemDelegate().status = self.hit_status
        self.browse.hit_buttons.clicked.connect(lambda act, h: self.hit_action(act, h, web=False))
        wb.addWidget(self.web, 1)
        self.webbox.hide()
        lib_lay.addWidget(self.webbox, 1)
        self.web_hits, self.web_query, self.web_shown, self.web_cache, self.web_threads = [], "", "", {}, []
        self.web_timer = QTimer(self, singleShot=True, interval=550)
        self.web_timer.timeout.connect(self.web_search)

        panel = self.details = Details()
        panel.setFixedWidth(292)
        panel.setMinimumHeight(420)  # otherwise a big cover stops the window from shrinking
        d = QVBoxLayout(panel)
        d.setContentsMargins(20, 20, 20, 18)
        d.setSpacing(4)
        self.video = QVideoWidget()
        self.video.setFixedSize(252, 142)
        self.video.hide()
        d.addWidget(self.video)
        self.art = QLabel()
        self.art.setFixedSize(252, 252)
        d.addWidget(self.art)
        d.addSpacing(12)
        self.d_title = QLabel("", objectName="big")
        self.d_artist = QLabel("", objectName="artist")
        for lab in (self.d_title, self.d_artist):
            lab.setWordWrap(True)
            lab.setTextFormat(Qt.PlainText)
            lab.setMaximumWidth(252)
            d.addWidget(lab)
        d.addSpacing(10)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(5)
        grid.setColumnStretch(1, 1)
        self.facts = []
        for n in range(10):
            k, v = QLabel("", objectName="dim"), QLabel("")
            v.setTextFormat(Qt.PlainText)
            v.setWordWrap(True)
            grid.addWidget(k, n, 0, Qt.AlignTop)
            grid.addWidget(v, n, 1)
            self.facts.append((k, v))
        d.addLayout(grid)
        d.addStretch()
        self.b_find = QPushButton("Song info…")
        self.b_find.setToolTip("See everything about this song, edit its title, artist, album, genre and cover, "
                               "or match it with an online release")
        self.b_find.clicked.connect(self.find_info)
        self.b_open = QPushButton("Open source page")
        self.b_open.clicked.connect(self.open_source)
        self.b_del = QPushButton("Delete", objectName="quiet")
        self.b_del.clicked.connect(self.recycle)
        for button in (self.b_find, self.b_open, self.b_del):
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            d.addWidget(button)
        top.addWidget(panel)
        self.list.selectionModel().selectionChanged.connect(lambda *_: self.show_details())
        self.empty = QLabel("", self.list, objectName="dim")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents)

        bar = Glass(24)
        b = QHBoxLayout(bar)
        b.setContentsMargins(14, 6, 20, 6)
        b.setSpacing(6)
        self.nowart = QLabel()
        self.nowart.setFixedSize(60, 60)
        b.addWidget(self.nowart)
        b.addSpacing(6)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.now, self.nowsub = QLabel("Nothing playing", objectName="nowtitle"), QLabel("", objectName="dim")
        words.addStretch()
        for lab in (self.now, self.nowsub):
            lab.setFixedWidth(196)
            lab.setTextFormat(Qt.PlainText)
            words.addWidget(lab)
        words.addStretch()
        b.addLayout(words)
        self.bar_labels = (self.nowart, self.now, self.nowsub)
        for w in self.bar_labels:  # click: album / artist page. Double-click: play / pause
            w.installEventFilter(self)
            w.setCursor(Qt.PointingHandCursor)
        prev, nxt = IconButton(ui.PREV, "Previous"), IconButton(ui.NEXT, "Next")
        self.playbtn = IconButton(ui.PLAY, "Play / pause", 18, 76)
        self.playbtn.disc = QColor(ui.TEXT)
        prev.clicked.connect(lambda: self.step(-1))
        nxt.clicked.connect(lambda: self.step(1))
        self.playbtn.clicked.connect(self.toggle)
        for w in (prev, self.playbtn, nxt):
            b.addWidget(w)
        b.addSpacing(10)
        self.t_now, self.t_end = QLabel("0:00", objectName="dim"), QLabel("0:00", objectName="dim")
        self.t_now.setFixedWidth(38)
        self.t_now.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.t_end.setFixedWidth(38)
        self.wave = Wave()
        self.wave.seek.connect(self.seek_to)
        b.addWidget(self.t_now)
        b.addSpacing(4)
        b.addWidget(self.wave, 1)
        b.addSpacing(4)
        b.addWidget(self.t_end)
        b.addSpacing(10)
        self.loopbtn = IconButton(ui.REPEAT_ALL, "Loop", 15, 34)
        self.loopbtn.clicked.connect(self.cycle_repeat)
        b.addWidget(self.loopbtn)
        self.fxbtn = IconButton(ui.SOUND, "Sound effects", 15, 34)
        self.fxbtn.clicked.connect(self.open_fx)
        b.addWidget(self.fxbtn)
        b.addSpacing(4)
        self.mute = IconButton(ui.VOLUME, "Mute", 15, 32)
        self.mute.clicked.connect(self.toggle_mute)
        b.addWidget(self.mute)
        vol = ui.JumpSlider(Qt.Horizontal)
        vol.setFixedWidth(92)
        vol.setRange(0, 100)
        vol.setValue(self.lib.settings["volume"])
        vol.setToolTip("Preview volume")
        vol.setFocusPolicy(Qt.NoFocus)
        vol.valueChanged.connect(self.set_volume)
        b.addWidget(vol)
        outer.addWidget(bar)
        self.bar = bar
        self.show_switches()
        # messages float above the player bar only while there is something to say
        self.status = QLabel("", self, objectName="toast")
        self.status.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.status.hide()
        self.status_timer = QTimer(self, singleShot=True)
        self.status_timer.timeout.connect(self.hide_status)
        dark_titlebar(self)
        ui.set_tint(self.accent)
        self.tint_labels(self)

    def say(self, text, ms=6000):
        self.status.setText(text)
        self.place_status()
        self.status.show()
        self.status.raise_()
        self.status_timer.start(ms) if ms else self.status_timer.stop()

    def hide_status(self):
        self.status_timer.stop()
        self.status.hide()

    def place_status(self):
        s = self.status
        s.setMaximumWidth(self.width() - 80)
        s.adjustSize()
        s.move((self.width() - s.width()) // 2, self.bar.geometry().top() - s.height() - 10)

    # ---- library ---------------------------------------------------------
    def rescan(self):
        if self.scanner and self.scanner.isRunning():
            self.rescan_again = True
            return
        self.scanner = ScanThread(self.lib)
        self.scanner.done.connect(self.on_scan)
        self.scanner.finished.connect(self.scan_finished)
        self.scanner.start()

    def scan_finished(self):
        if hasattr(self, "pages") and self.pages.currentIndex() == 1:
            self.browse.refresh()  # a download may have just landed
        if self.rescan_again:
            self.rescan_again = False
            self.rescan_timer.start()

    def on_scan(self, items):
        self.items = items
        seen, self.multi = set(), set()
        for i in items:
            if not i.linked and i.links > 1:
                (self.multi if i.fid in seen else seen).add(i.fid)
        want = {str(L.ROOT)} | {str(L.ROOT / k) for k in L.KINDS}
        want |= {str(L.ROOT / k / c) for k in L.KINDS for c in self.lib.categories(k)}
        want |= {f for f in self.lib.settings["linked_folders"] if os.path.isdir(f)}
        have = set(self.watcher.directories())
        if have - want:
            self.watcher.removePaths(list(have - want))
        if want - have:
            self.watcher.addPaths(list(want - have))
        self.fill_rail()
        self.refilter()
        self.load_meta()
        self.show_heard()
        if not getattr(self, "resumed", False):
            self.resumed = True
            self.resume()
        then, self.after_scan = getattr(self, "after_scan", None), None
        if then:
            then()

    # ---- song info -------------------------------------------------------
    def load_meta(self):
        if self.meta_thread and self.meta_thread.isRunning():
            return
        todo = [(i.path, i.fid) for i in self.items if is_audio(i.path) and not i.linked
                and not self.meta.get(i.fid).get("done") and i.fid not in self.tried]
        if todo:
            self.tried |= {fid for _, fid in todo}
            self.meta_thread = M.MetaThread(self.meta, todo)
            self.meta_thread.updated.connect(self.on_meta)
            self.meta_thread.finished.connect(lambda: QTimer.singleShot(0, self.load_meta))
            self.meta_thread.start()

    def on_meta(self, fid):
        self.list.viewport().update()
        if any(i.fid == fid for i in self.selected()):
            self.show_details()
        for i in self.items:
            if i.fid == fid and i.path == self.current:
                self.show_now(i)

    def title(self, item):
        return self.meta.get(item.fid).get("title") or item.title

    def artist(self, item):
        return self.meta.get(item.fid).get("artist") or ""

    def cover(self, item, size, radius=10, dpr=1.0):
        name = self.meta.get(item.fid).get("art")
        if not name:
            return None
        key = (name, size) if dpr == 1 else (name, size, dpr)  # list rows: made at the screen's pixel size
        if key not in self.covers:
            pm = QPixmap(str(M.ART / name))
            self.covers[key] = None if pm.isNull() else rounded(pm, size, size, radius, dpr)
        return self.covers[key]

    def row_cover(self, item, w, h, dpr=1.0):
        if is_audio(item.path):
            return self.cover(item, h, 9 if h < 50 else 12, dpr) if w == h else (self.cover(item, w, 9, dpr) or self.cover(item, h, 9, dpr))
        if item.kind not in ("Videos", "Images") and not is_video(item.path):
            return None
        pm = self.thumb(item)
        if not pm:
            return None
        key = (item.path, w) if dpr == 1 else (item.path, w, dpr)
        if key not in self.covers:
            self.covers[key] = rounded(pm, w, h, 9, dpr)
        return self.covers[key]

    def look(self, item):
        """(blurred cover, accent colour, tile tint) for an item."""
        name = self.meta.get(item.fid).get("art")
        key = name or item.path
        if key not in self.looks:
            pm = QPixmap(str(M.ART / name)) if name else (self.thumbs.get(item.path) or QPixmap())
            if pm.isNull():
                tint = ui.tile_color(self.title(item)) if is_audio(item.path) else QColor(ui.PANEL)
                return None, QColor(ui.ACCENT), tint  # not cached: art may still arrive
            self.looks[key] = (ui.wash_from(pm), ui.accent_from(pm), QColor(ui.PANEL))
        return self.looks[key]

    def shine(self, item):
        """Fade the window's light over to this item's colours."""
        wash, color, tint = self.look(item)
        if not wash and is_audio(item.path):
            h, s, l, _ = tint.getHslF()
            color = QColor.fromHslF(max(0, h), max(0.65, s), 0.68)
        if self.lamp[0] is wash and self.lamp_to == color and self.back:
            return
        self.lamp, self.lamp_from, self.lamp_to = (wash, color), QColor(self.accent), color
        self.back_old = self.back
        self.back = ui.ambient(self.size(), wash, color)
        self.fader.stop()
        self.fader.start()

    def on_fade(self, t):
        self.fade = float(t)
        self.accent = ui.mix(self.lamp_from, self.lamp_to, self.fade)
        self.wave.color = self.playbtn.disc = self.accent
        self.settings_btn.color = self.accent
        self.show_switches()
        self.halo.setColor(ui.alpha(self.accent, 255))
        self.ring.setColor(ui.alpha(self.accent, 190))
        ui.set_tint(self.accent)
        if self.fade >= 1:
            self.back_old = None
            self.show_heard()
            self.tint_labels(self)
            if self.settings_dialog and self.settings_dialog.isVisible():
                self.tint_labels(self.settings_dialog)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        if not self.back or self.back.size() != self.size():
            self.back = ui.ambient(self.size(), *self.lamp)
            self.back_old = None
        if self.back_old and self.fade < 1:
            p.drawPixmap(0, 0, self.back_old)
            p.setOpacity(self.fade)
        p.drawPixmap(0, 0, self.back)

    def glide(self, delta):
        """Wheel scrolling that eases instead of jumping."""
        bar = self.list.verticalScrollBar()
        running = self.scroller.state() == QPropertyAnimation.Running
        target = (self.scroll_to if running else bar.value()) - delta
        self.scroll_to = max(bar.minimum(), min(bar.maximum(), target))
        self.scroller.stop()
        self.scroller.setStartValue(bar.value())
        self.scroller.setEndValue(self.scroll_to)
        self.scroller.start()

    def mode(self):
        how, what = self.view_key
        if how == "link" or (how in ("kind", "cat") and (what if how == "kind" else what[0]) in ("Videos", "Images", "Files")):
            return "video"
        return "category" if how == "cat" else "song"

    def playing(self):
        return self.player.state() == QMediaPlayer.PlayingState

    def wake(self):
        if not self.anim.isActive():
            self.last_tick = time.perf_counter()
            self.anim.start()

    def position(self):
        """Smooth position in ms: the player only reports now and then, so run our own clock in between."""
        if self.playing():
            return self.at_ms + (time.perf_counter() - self.at_time) * 1000
        return self.at_ms

    def animate(self):
        now = time.perf_counter()
        dt = min(0.1, now - self.last_tick)
        self.last_tick = now
        self.frame += 1
        r = self.remote() if self.heard else None
        if r:
            on, ms, dur = r.playing, r.now() * 1000, r.duration * 1000
            if self.frame % 8 == 0:
                self.t_now.setText(clock(int(ms)))
                self.t_end.setText(clock(int(dur)))
        else:
            on, ms, dur = self.playing(), self.position(), self.player.duration()
        self.energy += ((1.0 if on else 0.0) - self.energy) * (1 - math.exp(-dt * 7))
        goal = [0.0] * 5
        if on and self.bands and not r:
            # blend neighbouring analysis frames so 30 per second looks continuous
            f = max(0.0, ms * self.media_tempo / 1000 * 30)  # analysis is of the original song
            last = len(self.bands) // 5 - 1
            a, b, t = min(int(f), last), min(int(f) + 1, last), f % 1
            goal = [(self.bands[a * 5 + i] * (1 - t) + self.bands[b * 5 + i] * t) / 255 for i in range(5)]
        for i, g in enumerate(goal):
            self.bars[i] += (g - self.bars[i]) * (1 - math.exp(-dt * (34 if g > self.bars[i] else 9)))  # snap up, fall soft
        if not self.isVisible() or self.isMinimized():
            self.anim.stop()
            return
        bass = self.bars[0]
        self.wave.duration = dur
        moving = self.wave.tick(dt, min(1.0, ms / dur) if dur > 0 else self.wave.target, bass, self.energy)
        self.playbtn.pulse = bass
        self.playbtn.update()
        if self.frame % 2 == 0:
            index = self.current_index()
            if index is not None:
                self.list.update(index)
            rows = self.selected()
            beat = bass if rows and rows[0].path == self.current else 0.0
            if abs(beat - self.details.beat) > 0.02:
                self.details.beat = beat
                self.details.update()
        if not on and not moving and self.energy < 0.01 and max(self.bars) < 0.01:
            self.bars, self.energy = [0.0] * 5, 0.0
            self.anim.stop()

    def current_index(self):
        rows, n = self.model.rows, getattr(self, "row_hint", 0)
        if not (n < len(rows) and rows[n].path == self.current):
            n = next((k for k, i in enumerate(rows) if i.path == self.current), None)
            if n is None:
                return None
            self.row_hint = n
        return self.model.index(n)

    def on_sort(self, key):
        now, down = self.sort_by
        first = key in ("added", "size", "length")  # biggest / newest first for these
        self.sort_by = (key, first) if key != now else (key, not first) if down == first else ("", False)
        self.lib.settings["sort"] = list(self.sort_by)
        self.refilter()

    def sort_rows(self, rows):
        key, down = self.sort_by
        if not key:
            return rows
        def value(i):
            m = self.meta.get(i.fid)
            return {"title": self.title(i).lower(), "artist": (m.get("artist") or "").lower(),
                    "album": (m.get("album") or "").lower(), "category": i.category.lower(),
                    "added": i.mtime, "size": i.size, "length": m.get("duration") or 0}[key]
        full = sorted((i for i in rows if value(i)), key=value, reverse=down)
        return full + [i for i in rows if not value(i)]  # blanks always last

    def on_double(self, index):
        # a click on the cover has already played it
        if not self.over_cover:
            self.play(index.data(Qt.UserRole))

    def step(self, by):
        r = self.remote()
        if r:
            self.last_active = "remote"
            return self.listener.send(r.app_id, "next" if by > 0 else "previous")
        rows = [i for i in self.model.rows if is_audio(i.path) or is_video(i.path)]
        if not rows:
            return
        at = next((n for n, i in enumerate(rows) if i.path == self.current), None)
        item = rows[0] if at is None else rows[(at + by) % len(rows)]
        self.list.setCurrentIndex(self.model.index(self.model.rows.index(item)))
        if item.path != self.current:
            self.play(item)

    def show_now(self, item):
        self.now.setText(self.now.fontMetrics().elidedText(self.title(item), Qt.ElideRight, 194))
        self.now.setToolTip(self.title(item))
        sub = self.artist(item) or item.category
        if is_audio(item.path) and not FX.is_plain(self.fx):
            sub += "  ·  " + FX.name_of(self.fx)
        self.nowsub.setText(self.nowsub.fontMetrics().elidedText(sub, Qt.ElideRight, 194))
        pm = self.row_cover(item, 60, 60)
        self.nowart.setPixmap(pm or ui.tile_pixmap(self.title(item), 60, 60, 12, 20))
        self.shine(item)

    def art_side(self):
        """Cover shrinks on short windows so the details below it always fit."""
        return next((n for n in (252, 200, 150) if self.details.height() - 390 >= n), 110)

    def show_details(self):
        rows = self.selected()
        playing_video = bool(self.current and is_video(self.current))
        self.video.setVisible(playing_video)
        self.art.setVisible(bool(rows) and not playing_video)
        item = rows[0] if rows else None
        audio = bool(item and is_audio(item.path))
        m = self.meta.get(item.fid) if item else {}
        self.b_open.setVisible(bool(m.get("info_url") or m.get("url")))
        self.b_find.setVisible(audio and len(rows) == 1)
        self.b_del.setVisible(bool(rows))
        facts = []
        if not item:
            self.d_title.setText("")
            self.d_artist.hide()
            self.details.light(None, QColor(ui.PANEL), self.accent, None)
        else:
            wash, color, tint = self.look(item)
            if not wash and audio:
                color = tint.lighter(170)
            self.details.light(wash, tint, color, self.art)
            if not self.playing():  # while something plays, the light stays with it
                self.shine(item)
            if audio:
                side = self.art_side()
                self.art.setFixedSize(side, side)
                # made at the screen's pixel size, so the panel's repaints (many a second while music plays)
                # don't rescale it every time
                pm = self.cover(item, side, 18, self.art.devicePixelRatioF()) or \
                    ui.tile_pixmap(self.title(item), side, side, 18, side * 3 // 10)
            else:
                self.art.setFixedSize(252, 142)
                small = self.thumb(item) if item.kind != "Files" else None
                pm = rounded(small, 252, 142, 16, self.art.devicePixelRatioF()) if small else QPixmap()
            self.art.setPixmap(pm)
            one = len(rows) == 1
            self.d_title.setText(self.title(item) if one else f"{len(rows)} selected")
            self.d_artist.setText(self.artist(item) if one else "")
            self.d_artist.setVisible(bool(self.d_artist.text()))
            self.b_del.setText("Delete" if one else f"Delete {len(rows)} files")
            if one:
                length, pixels = self.probed.get(item.path, ("", ""))
                if m.get("duration"):
                    length = clock(m["duration"] * 1000)
                facts = [("Album", m.get("album")), ("Genre", m.get("genre")),
                         ("In", f"{item.kind} / {item.category}" if not item.linked
                          else Path(item.path).parent.name + " (linked)"),
                         ("Length", length), ("Video", pixels),
                         ("Quality", f"{m['bitrate']} kbps" if m.get("bitrate") else ""),
                         ("Size", size_text(item.size)), ("Added", age_text(item.mtime)),
                         ("From", M.source_of(m.get("url"))),
                         ("Edited", f"{m['edited']} (original kept)" if self.edited(item) else "")]
                if item.kind in ("Videos", "Images") and item.path not in self.probed:
                    self.probed[item.path] = ("", "")
                    t = M.ProbeThread(item.path)
                    t.found.connect(self.on_probe)
                    t.finished.connect(lambda t=t: self.probes.remove(t))
                    self.probes.append(t)
                    t.start()
            else:
                facts = [("Size", size_text(sum(i.size for i in rows)))]
        facts = [(k, v) for k, v in facts if v]
        for n, (k, v) in enumerate(self.facts):
            k.setVisible(n < len(facts))
            v.setVisible(n < len(facts))
            if n < len(facts):
                k.setText(facts[n][0])
                v.setText(facts[n][1])

    def on_probe(self, path, length, pixels):
        self.probed[path] = (length, pixels)
        rows = self.selected()
        if rows and rows[0].path == path:
            self.show_details()

    def open_source(self, *_):
        for i in self.selected()[:1]:
            m = self.meta.get(i.fid)
            url = m.get("url") or m.get("info_url") or ""
            if url.startswith("http"):
                QDesktopServices.openUrl(QUrl(url))

    def find_info(self, *_):
        rows = [i for i in self.selected() if is_audio(i.path)]
        if not rows:
            return
        dialog = InfoDialog(self, rows[0])
        if dialog.exec_() == QDialog.Accepted and dialog.changes:
            try:
                self.meta.edit(rows[0].fid, **dialog.changes)
            except Exception as e:
                self.say(f"Couldn't save that: {e}")
            self.refilter()
            self.show_details()
            if rows[0].path == self.current:
                self.show_now(rows[0])

    def fill_rail(self):
        scroll = self.rail.verticalScrollBar().value()
        self.rail.blockSignals(True)
        self.rail.clear()

        def add(text, key, count=None, icon="", level=0):
            it = QListWidgetItem(text)
            it.setData(RailRow.KEY, key)
            it.setData(RailRow.COUNT, count)
            it.setData(RailRow.ICON, icon)
            it.setData(RailRow.LEVEL, level)
            if key is None:
                it.setFlags(Qt.NoItemFlags)
            else:
                it.setToolTip(text)
            self.rail.addItem(it)
            if key is not None and key == self.view_key:
                self.rail.setCurrentItem(it)

        shown = [i for i in self.items if not self.is_hidden(i)]
        add("Everything", ("all", None), len({i.fid for i in shown}), ui.KIND_ICON["all"])
        add("Recent", ("recent", None), None, ui.KIND_ICON["recent"])
        add("Favourites", ("fav", None), sum(self.lib.is_fav(i.path) for i in shown), ui.KIND_ICON["fav"])
        for kind in L.KINDS:
            if self.hidden_key(("kind", kind)):
                continue
            mine = [i for i in shown if i.kind == kind]
            add("", None)
            add(ui.KIND_NAME.get(kind, kind), ("kind", kind), len({i.fid for i in mine}), ui.KIND_ICON[kind])
            counts = {c: set() for c in self.lib.categories(kind)}
            for i in mine:
                if not i.linked:
                    parts = i.category.split("/")
                    for d in range(1, len(parts) + 1):  # a folder counts what's in its subfolders too
                        counts.setdefault("/".join(parts[:d]), set()).add(i.fid)
            for c in sorted(counts, key=lambda c: (c.split("/")[0] == L.UNSORTED, [p.lower() for p in c.split("/")])):
                if not self.hidden_key(("cat", (kind, c))):
                    add(c.split("/")[-1], ("cat", (kind, c)), len(counts[c]), "", 1 + c.count("/"))
        for folder in self.lib.settings["linked_folders"]:
            if self.hidden_key(("link", folder)):
                continue
            n = sum(i.linked and i.path.startswith(folder + os.sep) for i in self.items)
            add("", None)
            add(f"{Path(folder).name} folder", ("link", folder), n, ui.KIND_ICON["link"])
        if not self.rail.currentItem():  # what was open got hidden or deleted
            self.view_key = ("all", None) if self.hidden_key(("kind", "Songs")) else ("kind", "Songs")
            self.rail.setCurrentRow(next(n for n in range(self.rail.count())
                                                if self.rail.item(n).data(RailRow.KEY) == self.view_key))
        self.rail.verticalScrollBar().setValue(scroll)
        self.rail.blockSignals(False)

    def view_name(self):
        how, what = self.view_key
        return {"all": "Everything", "recent": "Recent", "fav": "Favourites"}.get(how) or (
            ui.KIND_NAME.get(what, what) if how == "kind" else what[1].split("/")[-1] if how == "cat"
            else f"{Path(what).name} folder")

    def on_rail(self, item, _=None):
        self.close_browse()
        if item and item.data(Qt.UserRole):
            self.view_key = tuple(item.data(Qt.UserRole))
            self.refilter()

    def in_view(self, i):
        how, what = self.view_key
        if how == "fav":
            return self.lib.is_fav(i.path)
        if how == "kind":
            return i.kind == what
        if how == "cat":
            kind, cat = what
            return i.kind == kind and not i.linked and (i.category == cat or i.category.startswith(cat + "/"))
        if how == "link":
            return i.linked and i.path.startswith(what + os.sep)
        return True

    def refilter(self):
        keep = {i.path for i in self.selected()}
        scroll = self.list.verticalScrollBar().value()
        words = [] if self.is_url() else self.search.text().lower().split()
        rows = []
        for i in self.items:
            if not self.in_view(i) or self.is_hidden(i):
                continue
            m = self.meta.get(i.fid)
            hay = (f"{i.title} {i.name} {i.kind} {i.category} {m.get('artist', '')} {m.get('title', '')} "
                   f"{m.get('album', '')} {m.get('genre', '')}").lower()
            if all(w in hay for w in words):
                rows.append(i)
        # a song kept in two folders shows once (in a folder view, the copy that's right there)
        here = self.view_key[1][1] if self.view_key[0] == "cat" else None
        pick = {}
        for i in rows:
            if i.fid not in pick or (i.category == here and pick[i.fid].category != here):
                pick[i.fid] = i
        rows = [i for i in rows if pick[i.fid] is i]
        if words:  # name matches first, then newest
            rows.sort(key=lambda i: not all(w in f"{i.title} {self.artist(i)}".lower() for w in words))
        if self.view_key[0] == "recent":
            rows = rows[:60]
        rows = self.sort_rows(rows)
        self.model.set_rows(rows)
        self.heading.setText(self.view_name())
        sec = sum(self.meta.get(i.fid).get("duration") or 0 for i in rows if is_audio(i.path))
        total = f"{sec // 3600} h {sec % 3600 // 60} min" if sec >= 3600 else f"{sec // 60} min"
        self.summary.setText(f"{len(rows)} item{'' if len(rows) == 1 else 's'}" + (f", {total}" if sec >= 60 else ""))
        self.header.update()
        sel = self.list.selectionModel()
        kept = [n for n, i in enumerate(rows) if i.path in keep]
        if kept and not words:
            for n in kept:
                sel.select(self.model.index(n), sel.Select)
            sel.setCurrentIndex(self.model.index(kept[0]), sel.NoUpdate)
            self.list.verticalScrollBar().setValue(scroll)
        elif rows:  # while searching, the best match is the one picked (Space, Ctrl+Enter and the details act on it)
            self.list.setCurrentIndex(self.model.index(0))
        self.empty.setText("" if rows else ("Nothing matches that search." if words else
                                            "Nothing here yet.\nDrop files onto this window to add them."))
        self.empty.resize(self.list.size())
        self.show_details()
        self.update_web(rows)

    # ---- web search (songs you don't have yet) ---------------------------
    def update_web(self, rows=None, force=False):
        """No library match: look online by itself. Some matches: offer to look online."""
        if not hasattr(self, "webbox"):
            return
        q = "" if self.is_url() else " ".join(self.search.text().split())
        if rows is None:
            rows = self.model.rows
        if len(q) < 2:
            self.web_timer.stop()
            self.web_shown = ""
            if self.preview_web and self.webbox.isVisible():
                self.previewer.stop()  # its row is going away
            for w in (self.webbox, self.webhint):
                w.hide()
            for w in (self.list, self.header):
                w.show()
            return
        online = force or not rows or self.web_shown == q
        self.webhint.setText(f"Not it? Search YouTube, SoundCloud and Deezer for “{q}”")
        self.webhint.setVisible(not online)
        self.webbox.setVisible(online)
        for w in (self.list, self.header):
            w.setVisible(bool(rows))
        self.webtitle.setText("Found online:" if rows else "Not in your library. Found online:")
        if not online:
            return
        self.web_shown = q
        if q in self.web_cache:
            self.web_timer.stop()
            if q != self.web_query:
                self.on_web(q, *self.web_cache[q])
        elif q != self.web_query or not self.web_timer.isActive():
            self.web_query = q
            self.web_hits = []
            self.web.clear()
            self.webnote.setText("Searching…")
            self.web_timer.start(0 if force else 550)

    def web_search(self):
        q = self.web_query
        job = WS.Search(q)
        job.found.connect(self.on_web)
        job.finished.connect(lambda: self.web_threads.remove(job))
        self.web_threads.append(job)
        job.start()

    def on_web(self, q, hits, problem):
        if hits or not problem.startswith("Couldn't"):
            self.web_cache[q] = (hits, problem)
        if q != self.web_shown:
            return  # the search changed while this one ran
        self.web_query = q
        self.web_hits = hits
        self.web.clear()
        self.webnote.setText(problem or f"{len(hits)} result{'' if len(hits) == 1 else 's'}, best match first")
        for h in hits:
            it = QListWidgetItem(h["title"])
            pm = QPixmap()
            it.setData(Qt.UserRole, h)
            it.setData(Qt.UserRole + 1, rounded(pm, 50, 50, 9) if h.get("bytes") and pm.loadFromData(h["bytes"]) else None)
            it.setToolTip(h["url"])
            self.web.addItem(it)
        if hits:
            self.web.setCurrentRow(0)

    def web_get(self, h):
        """Download one online result (its row shows the progress)."""
        if h:
            self.queue_download(lambda: WS.job_for(h, self.lib), h["title"], preview.key(h))

    # ---- downloads: one queue, a few at a time -----------------------------
    MAX_DOWNLOADS = 4  # finding, downloading and converting a song takes ~7 s; four at once keeps the line moving

    def queue_download(self, make, label, key=None, check=None):
        """make() -> a Download-like job (finished_ok, failed, progress). key: a search-result row to keep up to date.
        check() -> True when it turns out not to be needed any more (already in the library by the time it's up)."""
        if key is not None:
            if key in self.dl_keys or self.web_state.get(key) == "done":
                return
            self.dl_keys.add(key)
            self.set_hit_state(key, "busy")
        if not self.dl_running and not self.dl_queue:
            self.dl_saved, self.dl_failed = [], 0  # a fresh batch
        self.dl_queue.append((make, label, key, check))
        self.pump_downloads()

    def pump_downloads(self):
        while self.dl_queue and len(self.dl_running) < self.MAX_DOWNLOADS:
            make, label, key, check = self.dl_queue.pop(0)
            if check and check():
                if key is not None:
                    self.dl_keys.discard(key)
                    self.set_hit_state(key, "done")
                continue
            job = make()
            self.dl_running[job] = [label, ""]
            job.progress.connect(lambda t, job=job: self.dl_progress(job, t))
            job.finished_ok.connect(self.on_downloaded)
            job.finished_ok.connect(lambda path, *_, label=label: self.dl_saved.append(os.path.basename(path)))
            job.failed.connect(lambda m, label=label, key=key: self.dl_fail(label, key, m))
            if key is not None:
                job.finished_ok.connect(lambda *_, key=key: self.set_hit_state(key, "done"))

            def done(job=job, key=key):
                self.dl_running.pop(job, None)
                self.dl_keys.discard(key)
                if job in self.jobs:
                    self.jobs.remove(job)
                self.pump_downloads()
            job.finished.connect(done)
            self.jobs.append(job)
            job.start()
        self.show_downloads()

    def dl_progress(self, job, text):
        if job in self.dl_running:
            self.dl_running[job][1] = text
            self.show_downloads()

    def dl_fail(self, label, key, problem):
        self.dl_failed += 1
        if key is not None:
            self.set_hit_state(key, "failed")
        self.say(f"{label}: {problem}", 12000)

    def show_downloads(self):
        running, waiting = list(self.dl_running.values()), len(self.dl_queue)
        if not running:
            if len(self.dl_saved) > 1:  # a batch just finished (a single song says "Saved …" itself)
                failed = f", {self.dl_failed} couldn't be downloaded" if self.dl_failed else ""
                self.say(f"Downloaded {len(self.dl_saved)} songs{failed}.", 9000)
            return
        if len(running) == 1 and not waiting:
            label, text = running[0]
            return self.say(f"{label}: {text}" if text else f"Getting {label}", 0)
        names = ", ".join(r[0] for r in running[:2]) + (f" and {len(running) - 2} more" if len(running) > 2 else "")
        bits = [f"Downloading {len(running)} at once: {names}"]
        if waiting:
            bits.append(f"{waiting} waiting")
        if self.dl_saved:
            bits.append(f"{len(self.dl_saved)} done")
        self.say("  ·  ".join(bits), 0)

    # ---- per-row buttons on online results and album / artist pages --------
    def hit_status(self, h):
        return self.web_state.get(preview.key(h), ""), self.previewer.status(h), self.previewer.progress()

    def set_hit_state(self, k, state):
        self.web_state[k] = state
        self.on_preview_changed()

    def hit_action(self, act, h, web):
        if act == "preview":
            self.preview_web = web
            self.previewer.toggle(h)
        elif act == "play":  # in the library already (album / artist pages)
            self.browse_act(h)
        elif act == "full":  # album / artist pages: the whole song from the start
            # a double-click on the picture arrives as two clicks: the second one mustn't stop what the first started
            last = getattr(self, "full_click", (None, 0.0))
            now = time.monotonic()
            self.full_click = (preview.key(h), now)
            if last[0] == preview.key(h) and now - last[1] < QApplication.doubleClickInterval() / 1000:
                return
            self.browse_act(h)
        elif act == "get":
            self.web_get(h) if web else self.browse_get_all([h])

    def on_preview_started(self):
        """A preview is about to play: the main player makes way (and lends it its volume)."""
        self.previewer.set_volume(self.player.volume(), self.player.isMuted())
        if self.player.state() == QMediaPlayer.PlayingState:
            self.player.pause()

    def on_preview_changed(self):
        # download spinners turn (the previewer ticks its own spinner and progress ring)
        busy = "busy" in self.web_state.values()
        if busy and not self.hit_tick.isActive():
            self.hit_tick.start()
        elif not busy:
            self.hit_tick.stop()
        for v in (self.web, self.browse.songs):
            if v.isVisible():
                v.viewport().update()

    def thumb(self, item):
        if item.path in self.thumbs:
            return self.thumbs[item.path]
        if item.path not in self.pending:
            self.pending.add(item.path)
            self.pool.start(ThumbJob(item.path, self.sig))
        return None

    def on_thumb(self, path, file):
        self.pending.discard(path)
        pm = QPixmap(file) if file else QPixmap()
        self.thumbs[path] = pm if not pm.isNull() else None
        self.list.viewport().update()
        if any(i.path == path for i in self.selected()[:1]):
            self.show_details()

    # ---- preview ---------------------------------------------------------
    def make_player(self):
        self.player = QMediaPlayer(self)
        self.player.setNotifyInterval(60)
        self.player.setVolume(self.lib.settings["volume"])
        self.player.setMuted(self.muted)
        self.player.setVideoOutput(self.video)
        self.player.positionChanged.connect(self.on_position)
        self.player.stateChanged.connect(self.on_state)
        self.player.mediaStatusChanged.connect(self.on_media_status)
        self.player.error.connect(self.on_player_error)

    def play(self, item, at=0, autoplay=True):
        if not item:
            return
        if item.path == self.current and autoplay:
            if self.remote() is None:
                return self.toggle()  # the bar is on this song already: play / pause it
            # the bar was steering Spotify / the browser (picked from Last played): playing your own song takes it
            # back, rather than play / pausing the other app
            self.last_active, self.remote_app, self.remote_shown = "local", None, None
            self.show_now(item)
            if not self.player.media().isNull() or self.wanted or self.seek_after:
                if self.wanted:
                    self.wanted = (self.wanted[0], True, self.wanted[2])
                elif self.seek_after:
                    self.seek_after = (self.seek_after[0], True)
                else:
                    self.player.play()
                return self.refresh_bar()
            self.current = None  # nothing loaded any more: start it again below
        if os.path.splitext(item.path)[1].lower() not in L.AUDIO | L.VIDEO:
            os.startfile(item.path)
            return
        self.current = item.path
        self.last_active, self.remote_shown = "local", None
        self.show_details()
        self.wave.clear()
        self.bands, self.at_ms, self.at_time = b"", 0.0, time.perf_counter()
        self.show_now(item)
        self.pool.start(WaveJob(item.path, self.sig), 1)
        self.load_media(item.path, at, autoplay)
        if not autoplay:
            self.at_ms, self.at_time = float(at) / self.media_tempo, time.perf_counter()
            dur = (self.meta.get(item.fid).get("duration") or 0) * 1000
            self.t_now.setText(clock(int(at)))
            if dur:
                self.wave.target = self.wave.shown = min(1.0, at / dur)
        self.list.viewport().update()

    def unload(self, paths):
        """Windows can't move or rename a file the player has open."""
        if self.current in paths:
            # Clearing the media is not enough: Media Foundation only lets go when the player is destroyed.
            old, self.current = self.player, None
            old.blockSignals(True)
            old.stop()
            old.setMedia(QMediaContent())
            sip.delete(old)
            self.make_player()
            self.on_state(QMediaPlayer.StoppedState)
            self.video.hide()
            self.now.setText("Nothing playing")
            self.nowsub.setText("")
            self.nowart.clear()
            self.wave.clear()
            self.bands, self.at_ms = b"", 0.0
            self.media_tempo, self.wanted, self.seek_after = 1.0, None, None
            self.fx_token += 1

    # ---- sound effects and looping -----------------------------------------
    def load_media(self, path, at, autoplay, live=False):
        """Play a song from `at` ms (original timing), through the current effect if there is one.
        live: the song is already playing, so pick the position up when the effect is ready."""
        self.fx_token += 1
        if is_audio(path) and not FX.is_plain(self.fx):
            if not FX.cached(path, self.fx).exists():
                self.say(f"Applying {FX.name_of(self.fx)}…", 0)
            if not live:
                self.player.setMedia(QMediaContent())  # the last song stops now, not when the effect is ready
                self.media_tempo, self.at_ms, self.at_time = 1.0, 0.0, time.perf_counter()
            self.wanted = (at, autoplay, live)
            self.pool.start(FX.FxJob(self.fx_token, path, self.fx, self.sig), 2)
        else:
            self.set_media(path, 1.0, at, autoplay)

    def on_fx(self, token, path, out, problem):
        if token != self.fx_token or path != self.current or not self.wanted:
            return
        at, autoplay, live = self.wanted
        self.wanted = None
        if live:  # it kept playing while the effect was made
            at, autoplay = self.position() * self.media_tempo, self.playing() or autoplay
        if out:
            self.hide_status()
            self.set_media(out, FX.tempo(self.fx), at, autoplay)
        else:
            self.say("Couldn't apply the effect, playing it as is. " + problem)
            self.set_media(path, 1.0, at, autoplay)

    def set_media(self, file, tempo, at, autoplay):
        self.media_tempo = tempo
        start = int(max(0, at) / tempo)
        self.player.setMedia(QMediaContent(QUrl.fromLocalFile(file)))
        self.at_ms, self.at_time = float(start), time.perf_counter()
        if start > 500:
            self.seek_after = (start, autoplay)  # Media Foundation ignores seeks until the file is open
            QTimer.singleShot(1500, self.do_seek)
        else:
            self.seek_after = None
            if autoplay:
                self.player.play()
        self.wake()

    def do_seek(self):
        if self.seek_after:
            start, autoplay = self.seek_after
            self.seek_after = None
            self.player.setPosition(start)
            self.at_ms, self.at_time = float(start), time.perf_counter()
            if autoplay:
                self.player.play()

    def on_media_status(self, status):
        if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            self.do_seek()
        elif status == QMediaPlayer.EndOfMedia and self.current:
            QTimer.singleShot(0, self.ended)

    def ended(self):
        if self.repeat == "one":
            self.player.setPosition(0)
            self.player.play()
        elif self.repeat == "all":
            rows = [i for i in self.model.rows if is_audio(i.path) or is_video(i.path)]
            if len(rows) == 1 and rows[0].path == self.current:
                self.player.setPosition(0)
                self.player.play()
            else:
                self.step(1)

    SMTC_REPEAT = {"off": 0, "one": 1, "all": 2}

    def remote_repeat(self, r):
        """Loop shown for an outside player: what we last asked for (players are slow to report it),
        Stash's own song loop, or what the player says it's set to."""
        hold = getattr(self, "repeat_hold", None)
        if hold and hold[0] == r.app_id and time.time() - hold[2] < 6:
            return hold[1]
        if self.remote_loop == r.key or (r.can_repeat and r.repeat == 1):
            return "one"
        return "all" if r.can_repeat and r.repeat == 2 else "off"

    def cycle_repeat(self, *_):
        r = self.remote() if self.heard else None
        if r:
            now = self.remote_repeat(r)
            if r.can_repeat:  # off -> loop the playlist -> loop this song -> off
                mode = {"off": "all", "all": "one", "one": "off"}[now]
            else:  # nothing to loop but the song itself
                mode = "off" if now != "off" else "one"
            if mode == "one" and not (r.can_repeat or r.can_seek):
                return self.say(f"{r.app} doesn't let other apps loop or rewind it.", 3500)
            if r.can_repeat:
                self.listener.send(r.app_id, "repeat", self.SMTC_REPEAT[mode])
                r.repeat = self.SMTC_REPEAT[mode]
                self.repeat_hold = (r.app_id, mode, time.time())
                QTimer.singleShot(2500, lambda a=r.app_id, m=mode: self.check_repeat(a, m, retry=True))
            # Players don't always do as asked (Spotify sometimes says yes and ignores it), so for one song
            # Stash also rewinds it itself just before the end.
            self.remote_loop = r.key if mode == "one" and r.can_seek else None
            self.listener.listen_always = bool(self.remote_loop)
            self.remote_loop_timer.start() if self.remote_loop else self.remote_loop_timer.stop()
            self.say({"off": f"{r.app}: loop off", "all": f"{r.app}: looping the playlist",
                      "one": f"Looping {r.title}"}[mode], 2500)
            return self.show_switches()
        # Stash's own song: off -> loop the list -> loop this song -> off
        self.repeat = {"off": "all", "all": "one", "one": "off"}[self.repeat]
        self.lib.settings["repeat"] = self.repeat
        self.lib.save_settings()
        self.show_switches()
        self.say({"off": "Loop off: stops after this song", "all": "Looping the list: plays on through this view",
                  "one": "Looping this song"}[self.repeat], 2500)

    def check_repeat(self, app_id, mode, retry):
        """Did the player really switch its loop? Ask once more if not, then say so."""
        t = next((t for t in self.heard if t.app_id == app_id), None)
        if not t or not t.can_repeat or t.repeat == self.SMTC_REPEAT[mode]:
            return
        hold = getattr(self, "repeat_hold", None)
        if not hold or hold[1] != mode:
            return  # changed again since
        if retry:
            self.listener.send(app_id, "repeat", self.SMTC_REPEAT[mode])
            self.repeat_hold = (app_id, mode, time.time())
            QTimer.singleShot(2500, lambda: self.check_repeat(app_id, mode, retry=False))
        elif mode == "all":
            self.repeat_hold = None
            self.show_switches()
            self.say(f"{t.app} didn't switch on playlist loop. Turn it on in {t.app} itself.", 5000)
        elif mode == "off":
            self.repeat_hold = None
            self.show_switches()
            self.say(f"{t.app} didn't switch its loop off. Turn it off in {t.app} itself.", 5000)
        else:
            self.repeat_hold = None  # loop one still works: Stash rewinds the song itself
            self.show_switches()

    def show_switches(self):
        r = self.remote() if self.heard else None
        mode = self.remote_repeat(r) if r else self.repeat
        self.loopbtn.glyph = ui.REPEAT_ONE if mode == "one" else ui.REPEAT_ALL
        self.loopbtn.lit = self.accent if mode != "off" else None
        tip = {"off": "Loop: off", "all": "Loop: the list", "one": "Loop: this song"}[mode]
        self.loopbtn.setToolTip((f"{r.app} · " if r else "") + tip + "  (click to change)")
        plain = FX.is_plain(self.fx)
        self.fxbtn.lit = None if plain else self.accent
        self.fxbtn.setToolTip("Sound effects" if plain else f"Sound: {FX.name_of(self.fx)}")
        self.loopbtn.update()
        self.fxbtn.update()
        if self.fx_panel:
            self.fx_panel.color = self.accent
            self.fx_panel.update()

    def open_fx(self, *_):
        if not self.fx_panel:
            self.fx_panel = FxPanel(FX.PRESETS, self)
            self.fx_panel.changed.connect(self.on_fx_changed)
            self.fx_panel.save.connect(self.save_fx_copy)
            self.fx_panel.replace.connect(self.replace_fx)
            self.fx_panel.revert.connect(lambda: self.revert_fx(self.fx_song()))
        panel = self.fx_panel
        panel.set_fx(self.fx, FX.name_of(self.fx))
        song = self.fx_song()
        panel.set_edited(self.meta.get(song.fid).get("edited", "") if song and self.edited(song) else "")
        panel.color = self.accent
        panel.adjustSize()
        at = self.fxbtn.mapToGlobal(QPoint(self.fxbtn.width() // 2, 0))
        screen = QApplication.screenAt(at) or QApplication.primaryScreen()
        room = screen.availableGeometry()
        x = min(room.right() - panel.width() - 8, max(room.left() + 8, at.x() - panel.width() // 2))
        panel.move(x, max(room.top() + 8, at.y() - panel.height() - 12))
        panel.show()

    def on_fx_changed(self, fx):
        self.fx = FX.full(fx)
        self.lib.settings["fx"] = self.fx
        self.show_switches()
        item = next((i for i in self.items if i.path == self.current), None)
        if item:
            self.show_now(item)
        self.fx_timer.start()

    def reload_fx(self):
        self.lib.save_settings()
        if self.current and is_audio(self.current):
            self.load_media(self.current, self.position() * self.media_tempo, self.playing(), live=True)
            if FX.is_plain(self.fx):
                self.hide_status()

    def fx_song(self):
        """The song the sound panel acts on: the one playing, else the selected one."""
        return next((i for i in self.items if i.path == self.current and is_audio(i.path)), None) or \
            next((i for i in self.selected() if is_audio(i.path)), None)

    def edited(self, item):
        """True when this song is an edited version and its original is still kept."""
        h = self.meta.get(item.fid).get("original") if item else None
        return bool(h and os.path.exists(h.get("backup", "")))

    def replace_fx(self):
        if FX.is_plain(self.fx):
            return self.say("Pick an effect first, then replace the song with it.")
        item = self.fx_song()
        if not item:
            return self.say("Play or select a song first.")
        name = FX.name_of(self.fx)
        again = " It's already an edited version: the very first original is the one kept." if self.edited(item) else ""
        if QMessageBox.question(self, "Stash", f"Replace “{self.title(item)}” with the {name} version?\n\n"
                                "The original is kept, so you can put it back any time with Revert to original "
                                f"(in this panel, the right-click menu or Song info).{again}") != QMessageBox.Yes:
            return
        if self.fx_panel:
            self.fx_panel.hide()
        self.replacing = (item.path, name, dict(self.fx))
        self.say(f"Making the {name} version of {self.title(item)}…", 0)
        self.pool.start(FX.ReplaceJob(item.path, self.fx, self.sig), 2)

    def on_replaced(self, orig, made, problem):
        path, name, fx = getattr(self, "replacing", None) or (None, "", {})
        self.replacing = None
        if problem or not made or path != orig:
            return self.say("Couldn't replace the song. " + problem, 12000)
        if not os.path.exists(orig):
            return self.say("The song moved while its new version was being made, so nothing was replaced.", 12000)
        old_fid = M.file_id(orig)
        info = dict(self.meta.get(old_fid))
        history = dict(info.get("original") or {})
        keep_first = bool(history) and os.path.exists(history.get("backup", ""))
        fav = self.lib.is_fav(orig)
        resume = (self.position() * self.media_tempo, self.playing()) if self.current == orig else None
        folder, stem = Path(orig).parent, Path(orig).stem
        target = Path(orig) if orig.lower().endswith(".mp3") else L.Library.free_path(folder, stem + ".mp3")
        done = []

        def go():
            if keep_first:  # the true original is already safe: this in-between version can go
                if not QFile(orig).moveToTrash():
                    raise PermissionError("Windows wouldn't recycle the previous edit")
            else:
                store = FX.ORIGINALS / f"{int(time.time())}-{old_fid}"
                store.mkdir(parents=True, exist_ok=True)
                backup = store / os.path.basename(orig)
                shutil.move(orig, backup)
                history.update({"backup": str(backup), "name": os.path.basename(orig), "when": time.time(),
                                "edits": []})
            shutil.move(made, target)
            done.append(True)
        self.attempt(go, [orig])
        if not done:
            return
        history["edits"] = history.get("edits", []) + [{"name": name, "fx": fx}]
        label = " + ".join(e["name"] for e in history["edits"])
        new_fid = M.file_id(str(target))
        with self.meta.lock:
            self.meta.data.pop(old_fid, None)
            self.meta.data[new_fid] = {**info, "original": history, "edited": label}
        self.meta.save()
        if fav and str(target) != orig:
            self.lib.toggle_fav(str(target))
        # the effect is in the song now: listening through it again would double it
        self.on_fx_changed(FX.PLAIN)
        if self.fx_panel:
            self.fx_panel.set_fx(self.fx, FX.name_of(self.fx))
        self.say(f"Replaced with the {name} version. Revert to original puts it back.", 9000)
        if resume:
            self.after_scan = lambda: self.play(next((i for i in self.items if i.path == str(target)), None),
                                                resume[0] * (1 / max(0.01, FX.tempo(fx))), resume[1])

    def revert_fx(self, item):
        if not item:
            return self.say("Play or select a song first.")
        info = dict(self.meta.get(item.fid))
        history = info.get("original") or {}
        backup = history.get("backup", "")
        if not os.path.exists(backup):
            return self.say("There's no kept original for this song.")
        if QMessageBox.question(self, "Stash", f"Put back the original “{self.title(item)}”?\n\nThe edited version "
                                f"({info.get('edited', 'edited')}) goes to the Recycle Bin.") != QMessageBox.Yes:
            return
        folder = Path(item.path).parent
        dest = folder / history.get("name", os.path.basename(backup))
        resume = (self.position() * self.media_tempo, self.playing()) if self.current == item.path else None
        done = []

        def go():
            if not QFile(item.path).moveToTrash():
                raise PermissionError("Windows wouldn't recycle the edited version")
            target = dest if not dest.exists() else L.Library.free_path(folder, dest.name)
            shutil.move(backup, target)
            done.append(target)
            try:
                os.rmdir(os.path.dirname(backup))
            except OSError:
                pass
        self.attempt(go, [item.path])
        if not done:
            return
        restored = {k: v for k, v in info.items() if k not in ("original", "edited")}
        with self.meta.lock:
            self.meta.data.pop(item.fid, None)
            self.meta.data[M.file_id(str(done[0]))] = restored
        self.meta.save()
        if self.lib.is_fav(item.path) and str(done[0]) != item.path:
            self.lib.toggle_fav(item.path)
            self.lib.toggle_fav(str(done[0]))
        if self.fx_panel:
            self.fx_panel.set_edited("")
        self.say(f"Put back the original {self.title(item)}.", 8000)
        if resume:
            self.after_scan = lambda: self.play(next((i for i in self.items if i.path == str(done[0])), None),
                                                resume[0], resume[1])

    def save_fx_copy(self):
        if FX.is_plain(self.fx):
            return self.say("Pick an effect first, then save a copy with it.")
        item = next((i for i in self.items if i.path == self.current and is_audio(i.path)), None) or \
            next((i for i in self.selected() if is_audio(i.path)), None)
        if not item:
            return self.say("Play or select a song first.")
        name = FX.name_of(self.fx)
        label = name if name != "Custom" else "Edit"
        folder = Path(item.path).parent if not item.linked else L.ROOT / "Songs" / L.UNSORTED
        target = L.Library.free_path(folder, f"{Path(item.path).stem} ({label}).mp3")
        if self.fx_panel:
            self.fx_panel.hide()
        self.say(f"Saving {target.name}…", 0)
        self.pool.start(FX.ExportJob(item.path, self.fx, target, f"{self.title(item)} ({label})", self.sig), 2)

    def on_exported(self, path, problem):
        if path:
            self.say(f"Saved {os.path.basename(path)}  ·  it's in the same folder as the original", 8000)
            self.rescan()
        else:
            self.say("Couldn't save the copy. " + problem)

    def toggle(self, *_):
        r = self.remote()
        if r:
            self.last_active = "remote"
            self.listener.send(r.app_id, "play_pause")
            r.position, r.updated, r.playing = r.now(), time.time(), not r.playing  # show it now, confirm later
            return self.refresh_bar()
        if self.current is None:
            rows = self.selected()
            if rows:
                self.play(rows[0])
        elif self.player.state() == QMediaPlayer.PlayingState:
            self.player.pause()
        elif self.wanted:  # effect still being made: just flip whether it starts playing
            at, autoplay, live = self.wanted
            self.wanted = (at, not autoplay, live)
        elif self.seek_after:
            self.seek_after = (self.seek_after[0], not self.seek_after[1])
        else:
            self.player.play()

    def on_state(self, state):
        on = state == QMediaPlayer.PlayingState
        self.playbtn.glyph = ui.PAUSE if on else ui.PLAY
        self.playbtn.update()
        self.at_ms, self.at_time = float(self.player.position()), time.perf_counter()
        self.wake()  # it stops itself once everything has settled
        self.list.viewport().update()
        was, self.local_on = self.local_on, on
        if was and not on:
            self.left_play = time.time()
        if on:
            self.last_active, self.remote_app = "local", None
            if hasattr(self, "previewer"):
                self.previewer.stop()  # a song from the library takes over from a preview
            # The next song starting on its own isn't a reason to pause anything: whatever plays now was started
            # again by you while Stash played (a video, say), so it may keep going.
            next_song = time.time() - self.left_play < 3
            if self.lib.settings.get("pause_others", True) and not next_song:
                for t in self.heard:
                    if t.playing and t.app_id not in self.alongside:
                        self.listener.send(t.app_id, "pause")
                        self.sent_pause[t.app_id] = time.time()
                        t.position, t.updated, t.playing = t.now(), time.time(), False
        elif state == QMediaPlayer.PausedState and not self.wanted and not self.seek_after:
            self.alongside = set()  # you paused Stash: next time it plays, it takes over again
        self.refresh_bar()

    def on_player_error(self, *_):
        if self.current:
            self.say("Can't preview this file here, but you can still drag it out.")

    def on_position(self, ms):
        now = time.perf_counter()
        error = ms - self.position()
        # small drift is corrected gently, a seek or stall is taken as is
        self.at_ms = self.position() + error * 0.15 if self.playing() and abs(error) < 180 else float(ms)
        self.at_time = now
        self.t_now.setText(clock(ms))
        self.t_end.setText(clock(self.player.duration()))
        self.wake()

    def on_wave(self, path, peaks, bands):
        if path == self.current:
            self.bands, self.local_peaks = bands, peaks
            if not self.remote_shown:
                self.wave.load(peaks)
            self.wake()

    def seek_to(self, f):
        r = self.remote()
        if r:
            if r.duration <= 0:
                return self.say(f"{r.app} hasn't said how long this song is, so Stash can't jump around in it.", 3000)
            # Ask even when the player says it can't seek: browsers drop that flag for a moment while a new song
            # loads, and the player itself tells us (on_refused) if it really won't.
            self.listener.send(r.app_id, "seek", f * r.duration)
            r.position, r.updated = f * r.duration, time.time()
            self.seek_hold = (r.key, r.position, r.updated)
            return self.wake()
        ms = int(f * self.player.duration())
        self.player.setPosition(ms)
        self.at_ms, self.at_time = float(ms), time.perf_counter()
        self.wake()

    def on_refused(self, app_id, action):
        r = self.remote()
        if action == "seek" and r and r.app_id == app_id:
            self.seek_hold = None  # let the bar go back to where the song really is
            hint = " Reloading the tab usually fixes that." if r.browser else ""
            self.say(f"{r.app} wouldn't jump to that spot.{hint}", 3500)
            self.wake()

    def toggle_mute(self, *_):
        self.muted = not self.muted
        self.player.setMuted(self.muted)
        self.mute.glyph = ui.MUTED if self.muted else ui.VOLUME
        self.mute.update()
        if hasattr(self, "previewer"):
            self.previewer.set_volume(self.player.volume(), self.muted)

    def set_volume(self, v):
        if self.muted:
            self.toggle_mute()
        self.player.setVolume(v)
        self.lib.settings["volume"] = v
        if hasattr(self, "previewer"):
            self.previewer.set_volume(v, self.muted)

    # ---- listening now ---------------------------------------------------
    def on_heard(self, tracks):
        hold = getattr(self, "seek_hold", None)
        if hold:  # some players only report a new position once they play again: trust where we sent them
            key, pos, when = hold
            t = next((t for t in tracks if t.key == key), None)
            if t and t.updated < when and time.time() - when < 600:
                t.position, t.updated = pos, when
            else:
                self.seek_hold = None
        if self.playing():
            # Something you started again while Stash plays is meant to play alongside it: don't pause it again
            # when Stash moves on to another song.
            before = {t.app_id for t in self.heard if t.playing}
            for t in tracks:
                if t.playing and t.app_id not in before and time.time() - self.sent_pause.get(t.app_id, 0) > 2.5:
                    self.alongside.add(t.app_id)
        self.heard = tracks
        self.show_heard()
        self.refresh_bar()

    # ---- the bar as a remote for Spotify / the browser ------------------------
    def remote(self):
        """The outside player the bar is showing, or None while it's Stash's own song."""
        if self.playing() or self.wanted or self.seek_after:
            return None
        if self.remote_app:
            picked = [t for t in self.heard if t.app_id == self.remote_app]
            if picked:
                return next((t for t in picked if t.playing), picked[0])
        live = next((t for t in self.heard if t.playing), None)
        if live:
            return live
        if self.last_active == "remote" and self.heard:
            return next((t for t in self.heard if t.key == self.remote_key), self.heard[0])
        return None

    def keep_looping(self):
        """Stand-in loop for players that can't loop on request: rewind just before the end."""
        t = next((t for t in self.heard if t.key == self.remote_loop), None)
        app, end, rescued = getattr(self, "loop_seen", (None, 0.0, 0.0))
        if not t:
            # The player got to the next song first (Stash was busy for a moment): go back once.
            if app and abs(time.time() - end) < 5 and time.time() - rescued > 6 and any(
                    x.app_id == app and x.playing for x in self.heard):
                self.listener.send(app, "previous")
                self.loop_seen = (app, end, time.time())
                return
            if time.time() - rescued < 6:
                return  # give "previous" a moment to bring it back
            # a different song is on now: the loop was for that one only
            self.remote_loop, self.loop_seen = None, (None, 0.0, 0.0)
            self.listener.listen_always = False
            self.remote_loop_timer.stop()
            return self.show_switches()
        if t.playing and t.duration:
            self.loop_seen = (t.app_id, time.time() + t.duration - t.now(), rescued)
        if t.playing and t.duration > 5 and t.now() >= t.duration - 1.0:
            self.listener.send(t.app_id, "seek", 0)
            t.position, t.updated = 0.0, time.time()
            self.seek_hold = (t.key, 0.0, t.updated)

    def refresh_bar(self):
        self.show_switches()
        for row in self.listen_rows:  # keep the highlight on whatever the bar is controlling
            focus = self.remote() if self.heard else None
            now = bool(row.track and focus and focus.key == row.track.key)
            if now != row.focused:
                row.focused = now
                row.update()
        r = self.remote()
        if not r:
            self.followed = None
        elif r.key != getattr(self, "followed", None) and self.follow(r):
            self.followed = r.key  # once per song, so picking something else in the list sticks
        if r:
            self.remote_key, self.last_active = r.key, "remote"  # stays the target until Stash plays something
            if self.remote_shown != (r.key, len(r.cover)):
                self.show_remote(r)
            self.playbtn.glyph = ui.PAUSE if r.playing else ui.PLAY
            self.playbtn.setToolTip(f"Play / pause {r.app}")
            self.playbtn.update()
            self.wake()
        elif self.remote_shown:
            self.remote_shown = None
            self.playbtn.setToolTip("Play / pause")
            item = next((i for i in self.items if i.path == self.current), None)
            if item:
                self.show_now(item)
                self.wave.load(self.local_peaks)
                dur = self.player.duration()
                self.t_now.setText(clock(int(self.position())))
                self.t_end.setText(clock(dur) if dur > 0 else "0:00")
            else:
                self.now.setText("Nothing playing")
                self.nowsub.setText("")
                self.nowart.clear()
                self.wave.clear()
                self.t_now.setText("0:00")
                self.t_end.setText("0:00")
            self.playbtn.glyph = ui.PAUSE if self.playing() else ui.PLAY
            self.playbtn.update()
            self.wake()

    def pick_remote(self, t):
        """A song in the sidebar was clicked: the player bar controls that app from now on."""
        if self.playing():
            self.player.pause()  # Stash's own song makes way
        self.remote_app, self.remote_key, self.last_active = t.app_id, t.key, "remote"
        self.refresh_bar()
        self.show_heard()
        self.say(f"Player now controls {t.app}", 2000)

    # ---- album and artist pages ------------------------------------------
    def bar_song(self):
        """(title, artist, album, source link) of the song the player bar shows, or None."""
        r = self.remote()
        if r:
            title, artist = r.title, r.artist
            if r.browser and " - " in title and (not artist or M.norm(artist) in M.norm(title)):
                artist, title = title.split(" - ", 1)  # "Artist - Title" uploaded by the artist's channel
            return title, artist, r.album, ""
        item = next((i for i in self.items if i.path == self.current), None)
        if item and is_audio(item.path):
            m = self.meta.get(item.fid)
            return self.title(item), self.artist(item), m.get("album", ""), m.get("url") or m.get("info_url") or ""
        return None

    def bar_clicked(self):
        song = self.bar_song()
        if not song:
            return
        title, artist, album, link = song
        if self.bar_target == "artist":
            if not artist and not browse.sc_url(link):  # a SoundCloud song's uploader will do
                return self.say("No artist is known for this song. Use Song info to add one.")
            self.open_page("artist", fresh=True, name=artist, title=title, url=link)
        else:
            self.open_page("album", fresh=True, title=title, artist=artist, album=album, url=link)

    def open_page(self, kind, fresh=False, **args):
        if fresh:
            self.history = []
        self.history.append((kind, args))
        self.load_page()

    def load_page(self):
        kind, args = self.history[-1]
        guess = args.get("name") if kind == "artist" else (args.get("album") or args.get("title"))
        self.browse.loading(kind, guess or "", len(self.history) > 1)
        self.pages.setCurrentIndex(1)
        job = browse.Load((kind, args))
        job.done.connect(self.on_page)
        job.finished.connect(lambda: self.page_jobs.remove(job))
        self.page_jobs.append(job)
        job.start()

    def on_page(self, request, page, problem):
        if not self.history or self.history[-1] != request:
            return  # moved on while it loaded
        if page is None:
            return self.browse.failed(problem)
        self.browse.show_page(page, len(self.history) > 1)

    def browse_back(self):
        if self.history:
            self.history.pop()
        if self.history:
            self.load_page()
        else:
            self.close_browse()

    def close_browse(self):
        if not hasattr(self, "pages"):
            return  # still building the window
        self.history = []
        if self.pages.currentIndex() == 1:
            self.pages.setCurrentIndex(0)

    def in_library(self, h):
        return self.owned(listening.Track(app="Deezer", title=h["title"], artist=h["artist"], album=h.get("album", ""),
                                          duration=h.get("duration", 0), playing=False))

    def browse_act(self, h):
        item = self.in_library(h)
        if item:
            return self.play(item)
        self.preview_web = False
        self.previewer.toggle(h, full=True)  # not in the library: the whole song, from the start

    def browse_get_all(self, hits):
        for h in hits:
            self.queue_download(lambda h=h: WS.job_for(h, self.lib), h["title"], preview.key(h),
                                check=lambda h=h: bool(self.in_library(h)))

    def toggle_remote(self, t):
        """A song in the sidebar was double-clicked: play / pause it there."""
        if self.remote_key != t.key or self.remote() is None:
            self.pick_remote(t)
        self.toggle()

    def show_remote(self, t):
        self.remote_shown = (t.key, len(t.cover))
        self.now.setText(self.now.fontMetrics().elidedText(t.title, Qt.ElideRight, 194))
        self.now.setToolTip(f"{t.label}  ({t.app})")
        sub = f"{t.app}  ·  {t.artist}" if t.artist else t.app
        self.nowsub.setText(self.nowsub.fontMetrics().elidedText(sub, Qt.ElideRight, 194))
        pm = QPixmap()
        art = pm.loadFromData(t.cover) if t.cover else False
        self.nowart.setPixmap(rounded(pm, 60, 60, 12) if art else ui.tile_pixmap(t.title, 60, 60, 12, 20))
        # no waveform for someone else's audio: an even strip that still shows progress
        rng = random.Random(t.key)
        self.wave.load(bytes(int(150 + 50 * math.sin(i / 9) + rng.randint(-25, 25)) for i in range(700)))
        key = ("remote", t.key, len(t.cover))
        if key not in self.looks:
            self.looks[key] = (ui.wash_from(pm), ui.accent_from(pm)) if art else (None, None)
        wash, color = self.looks[key]
        if color is None:
            h, s, l, _ = ui.tile_color(t.title).getHslF()
            color = QColor.fromHslF(max(0, h), max(0.65, s), 0.68)
        if not (self.lamp[0] is wash and self.lamp_to == color and self.back):
            self.lamp, self.lamp_from, self.lamp_to = (wash, color), QColor(self.accent), color
            self.back_old = self.back
            self.back = ui.ambient(self.size(), wash, color)
            self.fader.stop()
            self.fader.start()

    def show_heard(self):
        shown = self.heard[:2]
        self.listen_title.setVisible(bool(shown))
        self.listen_title.setText("Listening now" if any(t.playing for t in shown) else "Last played")
        for row, t in zip(self.listen_rows, shown + [None, None]):
            row.setVisible(t is not None)
            if t:
                state, text = self.grabs.get(t.key, ("idle", ""))
                if state == "have" and not os.path.exists(text):
                    self.grabs.pop(t.key)  # deleted or moved since: look again
                    state = "idle"
                item = self.owned(t) if state == "idle" else None
                if item:
                    state = "have"
                path = item.path if item else text if state == "have" else ""
                focus = self.remote() if self.heard else None
                row.focused = bool(focus and focus.key == t.key)
                row.set(t, state, text, self.accent, path)

    def owned(self, t):
        """The library item for a track, if we already have it."""
        title, artist = M.norm(t.title), M.norm(t.artist)
        if not title:
            return None
        # Runs every second while another player plays, so each song's normalised names are kept and only
        # worked out again when its info changes (Meta hands out a new dict on every change).
        memo = self.__dict__.setdefault("owned_memo", {})
        for i in self.items:
            m, got = self.meta.get(i.fid), memo.get(i.path)
            if got is None or got[0] is not i or (got[1] is not m and (m or got[1])):
                song = not i.linked and is_audio(i.path)
                got = memo[i.path] = (i, m, song) + ((M.norm(self.title(i)), M.norm(self.artist(i)), M.norm(i.title),
                                                       M.norm(i.name)) if song else ())
            if not got[2]:
                continue
            mine, by = got[3], got[4]
            if t.browser and title in (got[5], got[6], f"{by} {mine}".strip()):
                return i
            if mine == title and artist and by and (by in artist or artist in by):
                return i
        return None

    def heard_item(self, t):
        """The library item for a song playing elsewhere, if it's downloaded."""
        return self.owned(t) or next((i for i in self.items if i.path == self.grabs.get(t.key, ("", ""))[1]), None)

    def follow(self, t):
        """The song playing in Spotify / the browser is picked in the list when it's in there, like Stash's own song,
        so it can be dragged out straight away. False while it isn't in the list (not downloaded yet, or filtered out)."""
        item = self.heard_item(t) if hasattr(self, "model") else None
        if not item or item not in self.model.rows:
            return False
        index = self.model.index(self.model.rows.index(item))
        self.list.setCurrentIndex(index)
        self.list.scrollTo(index)
        return True

    def bar_file(self):
        """The file behind the song the player bar shows, when there is one."""
        r = self.remote()
        item = self.heard_item(r) if r else next((i for i in self.items if i.path == self.current), None)
        return item.path if item and os.path.isfile(item.path) else ""

    def bar_drag(self):
        path = self.bar_file()
        if not path:
            return False
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(path)])
        drag = QDrag(self.nowart)
        drag.setMimeData(mime)
        pm = self.nowart.pixmap()
        if pm and not pm.isNull():
            drag.setPixmap(pm)
            drag.setHotSpot(pm.rect().center())
        drag.exec_(Qt.CopyAction | Qt.LinkAction, Qt.CopyAction)  # never moves the library file
        return True

    def show_grabbed(self, t):
        item = self.heard_item(t)
        if item:
            self.search.clear()
            self.view_key = ("all", None)
            self.fill_rail()
            self.refilter()
            if item in self.model.rows:
                index = self.model.index(self.model.rows.index(item))
                self.list.setCurrentIndex(index)
                self.list.scrollTo(index, QListView.PositionAtCenter)

    def grab(self, t, quiet=False):
        if self.grabs.get(t.key, ("",))[0] == "busy":
            return
        if t.duration > listening.LONG:
            if quiet:
                return self.notify("Not downloaded", f"{t.title} is {clock(int(t.duration * 1000))} long, so it's probably "
                                                     "not a song. Use the button in Stash if you want it.")
            if QMessageBox.question(self, "Stash", f"“{t.title}” is {clock(int(t.duration * 1000))} long, so it may not be a "
                                                   "song. Download it anyway?") != QMessageBox.Yes:
                return
        self.grabs[t.key] = ("busy", "Finding the song")
        self.show_heard()
        job = listening.Grab(t, self.lib)

        def progress(text):
            self.grabs[t.key] = ("busy", text)
            self.show_heard()

        def done(path, extra):
            self.grabs[t.key] = ("have", path)
            self.on_downloaded(path, extra)
            self.show_heard()
            if quiet:
                self.notify("Saved to Stash", f"{Path(path).stem}" + chr(10) + f"in {Path(path).parent.name}")

        def failed(text):
            self.grabs[t.key] = ("failed", text)
            self.show_heard()
            self.say(f"{t.label}: {text}", 12000)
            if quiet:
                self.notify("Not downloaded", f"{t.label}" + chr(10) + text)
        job.progress.connect(progress)
        job.finished_ok.connect(done)
        job.failed.connect(failed)
        job.finished.connect(lambda: self.jobs.remove(job))
        self.jobs.append(job)
        job.start()
        if quiet:
            self.notify("Finding this song", t.label)

    def grab_current(self):
        """Global hotkey: save whatever is playing without opening the window."""
        self.listener.wanted = True

    def on_snapshot(self, tracks):
        t = next((t for t in tracks if t.playing), None)
        if not t:
            return self.notify("Nothing is playing", "Start a song in Spotify or your browser first.")
        if self.owned(t):
            return self.notify("Already in Stash", t.label)
        self.grab(t, quiet=True)

    # ---- downloads and adding --------------------------------------------
    def is_url(self):
        t = self.search.text().strip().lower()
        return t.startswith(("http://", "https://", "spotify:", "www."))

    def place_clear(self):
        """The search box's clear button sits inside its right end."""
        b, s = self.search_clear, self.search
        b.setGeometry(s.width() - 28 - 9, (s.height() - 28) // 2, 28, 28)

    def on_text(self, *_):
        if self.search.text():
            self.close_browse()
        url = self.is_url()
        if url and not self.getbar.isVisible():
            self.fill_getcat()
        self.getbar.setVisible(url)
        self.refilter()

    def fill_getcat(self, *_):
        kind = "Videos" if self.as_video.isChecked() else "Songs"
        self.getcat.clear()
        self.getcat.addItem("Auto" if kind == "Songs" else L.UNSORTED)
        self.getcat.addItems([c.replace("/", " › ") for c in self.lib.categories(kind) if c != L.UNSORTED])

    def run_job(self, job):
        job.progress.connect(lambda t: self.say(t, 0))
        job.finished.connect(lambda: self.jobs.remove(job))
        self.jobs.append(job)
        job.start()

    def start_download(self, *_):
        if not self.is_url():
            return
        cat = self.getcat.currentText().strip()
        try:
            cat = None if cat in ("", "Auto") else L.clean_path(cat.replace(" › ", "/"))
        except ValueError as e:
            return self.say(str(e))
        url = self.search.text().strip()
        url = "https://" + url if url.startswith("www.") else url
        video = self.as_video.isChecked()
        self.search.clear()
        self.queue_download(lambda: Download(url, video, cat, self.lib), url.split("//")[-1][:60])

    def on_downloaded(self, path, extra):
        if extra:
            self.meta.put(M.file_id(path), extra)
        rel = Path(path).relative_to(L.ROOT)
        self.say(f"Saved {rel.name} to {rel.parent}", 9000)
        self.rescan()

    def add_files(self, jobs):
        if not jobs:
            return self.say("Nothing to add. Drop files rather than folders.")
        job = CopyThread(self.lib, jobs)

        def done(n, problem):
            self.say(f"Added {n} file{'' if n == 1 else 's'}. Originals left where they were."
                     + (f" Problem: {problem}" if problem else ""), 9000)
            self.rescan()
        job.result.connect(done)
        self.run_job(job)

    # ---- actions ---------------------------------------------------------
    def selected(self):
        return [i.data(Qt.UserRole) for i in self.list.selectionModel().selectedIndexes()]

    def attempt(self, fn, paths):
        self.unload(paths)
        for left in range(25, -1, -1):
            try:
                fn()
                break
            except Exception as e:
                # a preview or thumbnail can hold the file for a moment longer
                if isinstance(e, PermissionError) and left:
                    QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
                    time.sleep(0.1)
                    continue
                QMessageBox.warning(self, "Stash", f"That didn't work:\n{e}")
                break
        self.rescan()

    def copy_files(self):
        rows = self.selected()
        if rows:
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(i.path) for i in rows])
            QApplication.clipboard().setMimeData(mime)
            self.say(f"Copied {len(rows)} file{'s' if len(rows) > 1 else ''}. Paste into a folder or chat.")

    def copy_path(self):
        QApplication.clipboard().setText("\n".join(os.path.normpath(i.path) for i in self.selected()))
        self.say("Path copied. Paste it into an Import dialog.")

    def reveal(self, path):
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')

    def favourite(self):
        for i in self.selected():
            self.lib.toggle_fav(i.path)
        self.fill_rail()
        self.refilter()

    def rename(self):
        rows = self.selected()
        if len(rows) == 1:
            name, ok = QInputDialog.getText(self, "Rename", "New name", text=rows[0].name)
            if ok and name.strip():
                self.attempt(lambda: self.lib.rename(rows[0].path, name), [rows[0].path])

    def move_to(self, rows, kind, category=None):
        if category is None:
            category, ok = QInputDialog.getText(self, "New folder", f"Name for the new folder in {kind}")
            if not ok or not category.strip():
                return
        linked = [(i.path, kind, category) for i in rows if i.linked]
        if linked:
            self.add_files(linked)
        own = [i.path for i in rows if not i.linked]
        if own:
            self.attempt(lambda: [self.lib.move(p, kind, category) for p in own if os.path.exists(p)], own)

    def recycle(self, *_):
        rows = self.selected()
        if not rows:
            return
        what = f"“{self.title(rows[0])}”" if len(rows) == 1 else f"these {len(rows)} files"
        text = f"Send {what} to the Recycle Bin?"
        linked = [i for i in rows if i.linked]
        if linked:
            folder = Path(linked[0].path).parent
            text += f"\n\n{'They are' if len(linked) > 1 else 'It is'} your original file{'s' if len(linked) > 1 else ''}" \
                    f" in {folder}" + (" and other folders" if len({Path(i.path).parent for i in linked}) > 1 else "") + "."
        picked = {i.path for i in rows}
        also = sorted({f"{j.kind} › {j.category.replace('/', ' › ')}" for i in rows for j in self.items
                       if j.fid == i.fid and j.path not in picked and not j.linked})
        if also:
            text += f"\n\nIt's also in {', '.join(also[:3])}, and stays there."
        old = [p for i in rows if i.links > 1 and os.path.exists(i.path) for p in self.lib.same_file(i.path)]
        if old:
            text += "\n\nWarning: an After Effects project or other file uses " \
                    + ", ".join(sorted({os.path.basename(p) for p in old})) + ". Deleting will break that link."
        box = QMessageBox(QMessageBox.Question, "Stash", text, QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.No if old else QMessageBox.Yes)
        if box.exec_() != QMessageBox.Yes:
            return
        paths = [i.path for i in rows] + old

        def go():
            bad = [os.path.basename(p) for p in paths if os.path.exists(p) and not QFile(p).moveToTrash()]
            if bad:
                raise PermissionError("Windows wouldn't recycle: " + ", ".join(bad[:5])
                                      + ". Another program may have it open.")
            self.say(f"Sent {len(rows)} file{'s' if len(rows) > 1 else ''} to the Recycle Bin.")
        at = self.list.currentIndex().row()
        self.attempt(go, paths)
        gone = {p for p in paths if not os.path.exists(p)}
        self.items = [i for i in self.items if i.path not in gone]
        self.fill_rail()
        self.refilter()
        if self.model.rows:
            self.list.setCurrentIndex(self.model.index(max(0, min(at, len(self.model.rows) - 1))))

    def menu(self, pos):
        rows = self.selected()
        if not rows:
            return
        linked = any(i.linked for i in rows)
        m = ui.Menu(self)
        now = self.current == rows[0].path and self.playing()
        m.add("Pause" if now else "Play", lambda: self.play(rows[0]), ui.PAUSE if now else ui.PLAY)
        fav = all(self.lib.is_fav(i.path) for i in rows)
        m.add("Remove from favourites" if fav else "Add to favourites", self.favourite,
              chr(0xE735) if fav else chr(0xE734), "Ctrl+D")
        m.addSeparator()
        m.add("Copy file", self.copy_files, chr(0xE8C8), "Ctrl+C")
        m.add("Copy path", self.copy_path, chr(0xE71B), "Ctrl+Shift+C")
        m.add("Show in Explorer", lambda: self.reveal(rows[0].path), chr(0xE838), "Ctrl+Enter")
        m.addSeparator()
        sub = m.sub("Copy into library" if linked else "Move to", chr(0xE8DE))
        audio = all(os.path.splitext(i.path)[1].lower() in L.AUDIO for i in rows)
        first = rows[0].kind
        for kind in [first] + [k for k in (["Songs", "SFX"] if audio else L.KINDS) if k != first]:
            ks = sub.addMenu(kind)
            for c in self.lib.categories(kind):
                label = "      " * c.count("/") + c.split("/")[-1]
                ks.addAction(label.replace("&", "&&"), lambda k=kind, c=c: self.move_to(rows, k, c))
            ks.addSeparator()
            ks.addAction("New folder…", lambda k=kind: self.move_to(rows, k))
        if not linked:
            also = m.sub("Also put in (link)", chr(0xE71B))
            for kind in [first] + [k for k in (["Songs", "SFX"] if audio else L.KINDS) if k != first]:
                ks = also.addMenu(kind)
                for c in self.lib.categories(kind):
                    label = "      " * c.count("/") + c.split("/")[-1]
                    ks.addAction(label.replace("&", "&&"), lambda k=kind, c=c: self.link_to(rows, k, c))
        m.addSeparator()
        m.add("Rename", self.rename, chr(0xE8AC), "F2").setEnabled(len(rows) == 1)
        if is_audio(rows[0].path) and len(rows) == 1:
            m.add("Song info…", self.find_info, chr(0xE946))
            if self.edited(rows[0]):
                m.add(f"Revert to original (undo {self.meta.get(rows[0].fid).get('edited', 'edit')})",
                      lambda: self.revert_fx(rows[0]), chr(0xE7A7))
        m.addSeparator()
        m.add("Delete" if len(rows) == 1 else f"Delete {len(rows)} items", self.recycle, chr(0xE74D), "Del",
              danger=True)
        m.exec_(self.list.viewport().mapToGlobal(pos))

    def link_to(self, rows, kind, category):
        n, copied, problem = 0, 0, ""
        for i in rows:
            try:
                _, hard = self.lib.link(i.path, kind, category)
                n += 1
                copied += not hard
            except Exception as e:
                problem = str(e)
        where = category.split("/")[-1]
        if n:
            self.say(f"{n} song{'s' if n > 1 else ''} now also in {where}"
                     + (f" ({copied} copied, as they were on another drive)" if copied else
                        ". Same file in both places, so it takes no extra space") + (f". Problem: {problem}" if problem else ""),
                     8000)
        elif problem:
            self.say("Couldn't link: " + problem)
        self.rescan()

    # ---- folders in the sidebar ------------------------------------------------
    def rail_menu(self, pos):
        it = self.rail.itemAt(pos)
        key = it.data(RailRow.KEY) if it else None
        how, what = key if key else ("", None)
        m = ui.Menu(self)
        if how == "cat":
            kind, cat = what
            name = cat.split("/")[-1]
            m.add(f"New folder inside {name}…", lambda: self.new_folder(kind, cat), chr(0xE8F4))
            if cat != L.UNSORTED:
                m.add("Rename…", lambda: self.rename_folder(kind, cat), chr(0xE8AC))
            m.add("Show in Explorer", lambda: os.startfile(str(self.lib.folder(kind, cat))), chr(0xE838))
            m.add("Hide from sidebar", lambda: self.hide_entry(key), chr(0xED1A))
            if cat != L.UNSORTED:
                m.addSeparator()
                m.add("Delete folder…", lambda: self.delete_folder(kind, cat), chr(0xE74D), danger=True)
        elif how == "kind":
            m.add(f"New folder in {ui.KIND_NAME.get(what, what)}…", lambda: self.new_folder(what, ""), chr(0xE8F4))
            m.add("Show in Explorer", lambda: os.startfile(str(L.ROOT / what)), chr(0xE838))
            m.add("Hide from sidebar", lambda: self.hide_entry(key), chr(0xED1A))
        elif how == "link":
            m.add("Show in Explorer", lambda: os.startfile(what), chr(0xE838))
            m.add("Hide from sidebar", lambda: self.hide_entry(key), chr(0xED1A))
        else:
            m.add("New folder in Songs…", lambda: self.new_folder("Songs", ""), chr(0xE8F4))
        self.add_unhide_menu(m)
        m.exec_(self.rail.viewport().mapToGlobal(pos))

    # ---- hiding things from the sidebar ---------------------------------------
    @staticmethod
    def hide_id(key):
        how, what = key
        return f"cat:{what[0]}:{what[1]}" if how == "cat" else f"{how}:{what}"

    def hidden_list(self):
        return self.lib.settings.setdefault("hidden", [])

    def hidden_key(self, key):
        """Hidden itself, or inside something hidden (a subfolder of a hidden folder or type)."""
        hidden = self.hidden_list()
        if not hidden:
            return False
        how, what = key
        if how == "kind":
            return f"kind:{what}" in hidden
        if how == "cat":
            kind, cat = what
            parts = cat.split("/")
            return f"kind:{kind}" in hidden or any(f"cat:{kind}:{'/'.join(parts[:d])}" in hidden
                                                   for d in range(1, len(parts) + 1))
        return self.hide_id(key) in hidden

    def is_hidden(self, i):
        if not self.hidden_list():
            return False
        if i.linked:
            return any(i.path.startswith(f + os.sep) for f in self.lib.settings["linked_folders"]
                       if self.hidden_key(("link", f)))
        return self.hidden_key(("cat", (i.kind, i.category)))

    def hidden_name(self, entry):
        how, _, rest = entry.partition(":")
        if how == "kind":
            return ui.KIND_NAME.get(rest, rest)
        if how == "cat":
            kind, _, cat = rest.partition(":")
            return f"{ui.KIND_NAME.get(kind, kind)} › {cat.replace('/', ' › ')}"
        return f"{Path(rest).name} folder"

    def hide_entry(self, key):
        entry = self.hide_id(key)
        if entry not in self.hidden_list():
            self.hidden_list().append(entry)
            self.lib.save_settings()
        self.fill_rail()
        self.refilter()
        self.say(f"Hid {self.hidden_name(entry)}. Right-click the sidebar to show it again.", 5000)
        if self.settings_dialog:
            self.settings_dialog.refresh()

    def unhide(self, entry=None):
        hidden = self.hidden_list()
        back = [e for e in ([entry] if entry else list(hidden)) if e in hidden]
        for e in back:
            hidden.remove(e)
        self.lib.save_settings()
        if any(e.startswith("link:") for e in back):
            self.rescan()  # hidden outside folders weren't being read
        self.fill_rail()
        self.refilter()
        if self.settings_dialog:
            self.settings_dialog.refresh()

    def add_unhide_menu(self, m):
        hidden = self.hidden_list()
        if not hidden:
            return
        m.addSeparator()
        sub = m.sub(f"Show hidden ({len(hidden)})", chr(0xE7B3)) if isinstance(m, ui.Menu) else \
            m.addMenu(f"Show hidden ({len(hidden)})")
        for e in hidden:
            sub.addAction(self.hidden_name(e).replace("&", "&&"), lambda e=e: self.unhide(e))
        if len(hidden) > 1:
            sub.addSeparator()
            sub.addAction("Show everything", self.unhide)

    def in_folder(self, kind, cat):
        return [i.path for i in self.items if i.kind == kind and not i.linked
                and (i.category == cat or i.category.startswith(cat + "/"))]

    def new_folder(self, kind, parent):
        where = parent.split("/")[-1] if parent else ui.KIND_NAME.get(kind, kind)
        name, ok = QInputDialog.getText(self, "New folder", f"Name for the new folder in {where}")
        if not ok or not name.strip():
            return
        try:
            cat = L.clean_path(f"{parent}/{name}" if parent else name)
        except ValueError as e:
            return self.say(str(e))
        self.lib.folder(kind, cat).mkdir(parents=True, exist_ok=True)
        self.view_key = ("cat", (kind, cat))
        self.rescan()
        self.say("Folder made. Drag songs onto it to move them there, or hold Ctrl as you drop to keep them in both places.",
                 9000)

    def rename_folder(self, kind, cat):
        name, ok = QInputDialog.getText(self, "Rename folder", "New name", text=cat.split("/")[-1])
        if not ok or not name.strip():
            return

        def go():
            self.release_watch(self.lib.folder(kind, cat))
            new = self.lib.rename_folder(kind, cat, name)
            how, what = self.view_key
            if how == "cat" and what[0] == kind and (what[1] == cat or what[1].startswith(cat + "/")):
                self.view_key = ("cat", (kind, new + what[1][len(cat):]))
        self.attempt(go, self.in_folder(kind, cat))

    def delete_folder(self, kind, cat):
        inside = self.in_folder(kind, cat)
        n = len({i.fid for i in self.items if i.path in inside})
        name = cat.split("/")[-1]
        text = f"Delete the folder “{name}”" + (f" and the {n} file{'s' if n != 1 else ''} in it" if n else "") \
            + "? It goes to the Recycle Bin."
        elsewhere = {i.fid for i in self.items if i.path in inside} & \
            {i.fid for i in self.items if i.path not in inside and not i.linked}
        if elsewhere:
            text += f"\n\n{len(elsewhere)} of them {'is' if len(elsewhere) == 1 else 'are'} also in other folders and stay there."
        box = QMessageBox(QMessageBox.Question, "Stash", text, QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.No if n else QMessageBox.Yes)
        if box.exec_() != QMessageBox.Yes:
            return
        folder = self.lib.folder(kind, cat)

        def go():
            self.release_watch(folder)
            if not QFile(str(folder)).moveToTrash():
                raise PermissionError("Windows wouldn't recycle that folder. Another program may have a file in it open.")
            how, what = self.view_key
            if how == "cat" and what[0] == kind and (what[1] == cat or what[1].startswith(cat + "/")):
                parent = cat.rsplit("/", 1)[0] if "/" in cat else None
                self.view_key = ("cat", (kind, parent)) if parent else ("kind", kind)
            self.say(f"Sent “{name}” to the Recycle Bin.")
        self.attempt(go, inside)

    def release_watch(self, folder):
        """Windows won't rename or delete a folder that is being watched for changes. The rescan watches it again."""
        mine = [d for d in self.watcher.directories() if Path(d) == folder or folder in Path(d).parents]
        if mine:
            self.watcher.removePaths(mine)

    def set_drop_row(self, row):
        if row != self.drop_row:
            self.drop_row = row
            self.rail.viewport().update()

    def rail_drag(self, e):
        """Songs dragged onto a folder move there; with Ctrl held they stay where they are as well (linked)."""
        t = e.type()
        if t == QEvent.DragLeave:
            self.set_drop_row(None)
            return True
        inside = e.source() is self.list
        if isinstance(e.source(), ListenRow) or e.source() is self.nowart:
            e.ignore()  # already in the library: dropping it on a folder would only add a copy
            return True
        if not inside and not e.mimeData().hasUrls():
            return False
        it = self.rail.itemAt(e.pos())
        key = it.data(RailRow.KEY) if it else None
        target = None
        if key and key[0] == "kind":
            target = (key[1], L.UNSORTED)
        elif key and key[0] == "cat":
            target = tuple(key[1])
        link = bool(e.keyboardModifiers() & Qt.ControlModifier)
        if t == QEvent.DragEnter:
            e.accept()
            return True
        if t == QEvent.DragMove:
            if not target:
                self.set_drop_row(None)
                e.ignore()
                return True
            e.setDropAction(Qt.LinkAction if link else Qt.CopyAction)
            e.accept()
            row = self.rail.row(it)
            if row != self.drop_row or link != getattr(self, "drop_link", None):
                self.drop_link = link
                name = target[1].split("/")[-1] if key[0] == "cat" else ui.KIND_NAME.get(target[0], target[0])
                verb = "Keep in both: also put" if link else ("Move" if inside else "Add")
                self.say(f"{verb} {'them' if inside and len(self.selected()) > 1 else 'it'} into {name}"
                         + ("" if link else "   ·   hold Ctrl to keep it in both places"), 2500)
            self.set_drop_row(row)
            return True
        # drop
        self.set_drop_row(None)
        if not target:
            e.ignore()
            return True
        e.setDropAction(Qt.LinkAction if link else Qt.CopyAction)
        e.accept()
        kind, cat = target
        if inside:
            rows = self.selected()
            QTimer.singleShot(0, lambda: self.link_to(rows, kind, cat) if link else self.move_to(rows, kind, cat))
        else:
            files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile() and os.path.isfile(u.toLocalFile())]
            if link:
                QTimer.singleShot(0, lambda: self.link_files(files, kind, cat))
            else:
                self.add_files([(f, kind, cat) for f in files])
        return True

    def link_files(self, files, kind, cat):
        class Dummy:  # link_to only needs .path
            def __init__(self, path):
                self.path = path
        self.link_to([Dummy(f) for f in files], kind, cat)

    def link_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Show another folder in Stash (files stay where they are)")
        if not folder:
            return
        folder = os.path.normpath(folder)
        p = Path(folder)
        if p == L.ROOT or L.ROOT in p.parents or p in L.ROOT.parents:
            return self.say("That folder overlaps the library, so it can't be linked.")
        if folder not in self.lib.settings["linked_folders"]:
            self.lib.settings["linked_folders"].append(folder)
            self.lib.save_settings()
            self.rescan()

    # ---- events ----------------------------------------------------------
    def eventFilter(self, obj, e):
        if obj in getattr(self, "bar_labels", ()):  # the player bar's song drags out like one from the list
            if e.type() == QEvent.MouseButtonPress and e.button() == Qt.LeftButton:
                self.bar_press, self.bar_dragged = e.globalPos(), False
            elif e.type() == QEvent.MouseMove and e.buttons() & Qt.LeftButton and getattr(self, "bar_press", None) \
                    and (e.globalPos() - self.bar_press).manhattanLength() >= QApplication.startDragDistance():
                self.bar_press = None
                self.bar_dragged = self.bar_drag()
                return True
            elif e.type() == QEvent.MouseButtonRelease and getattr(self, "bar_dragged", False):
                self.bar_dragged = False  # a drag isn't a click: no album page
                return True
        if e.type() in (QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease) \
                and obj in getattr(self, "bar_labels", ()) and e.button() == Qt.LeftButton:
            if e.type() == QEvent.MouseButtonDblClick:
                self.bar_click.stop()
                self.toggle()
            else:  # wait out the double-click time, so a double-click doesn't also open a page
                self.bar_target = "artist" if obj is self.nowsub else "album"
                self.bar_click.start()
            return True
        if e.type() == QEvent.Resize and obj is self.list:
            self.empty.resize(self.list.size())
            self.header.update()
        if obj is self.list.viewport():
            return self.list_mouse(e)
        if obj is self.rail.viewport() and e.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.DragLeave, QEvent.Drop):
            return self.rail_drag(e)
        if obj is self.search and e.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self.ring.setBlurRadius(38 if e.type() == QEvent.FocusIn else 0)
        if obj is self.search and e.type() == QEvent.Resize:
            self.place_clear()
        if e.type() != QEvent.KeyPress:
            return super().eventFilter(obj, e)
        key, ctrl, shift = e.key(), bool(e.modifiers() & Qt.ControlModifier), bool(e.modifiers() & Qt.ShiftModifier)
        rows = self.selected()
        typing = obj is self.search
        if key in (Qt.Key_Return, Qt.Key_Enter):
            # Enter never plays anything: in the search box it downloads a pasted link or looks online
            if typing and self.is_url():
                self.start_download()
            elif ctrl and rows:
                self.reveal(rows[0].path)
            elif typing and self.webhint.isVisible():
                self.update_web(force=True)
        elif key == Qt.Key_Escape:
            if self.pages.currentIndex() == 1 and not self.search.text():
                self.browse_back()
            else:
                # Esc only ever puts Stash away, even when closing the window is set to quit
                self.search.clear() if self.search.text() else \
                    (self.close() if self.close_action() == "tray" else self.showMinimized())
        elif typing and key in (Qt.Key_Down, Qt.Key_Up, Qt.Key_PageDown, Qt.Key_PageUp):
            QApplication.sendEvent(self.list if self.list.isVisible() else self.web, e)
        elif ctrl and key == Qt.Key_C and not (typing and self.search.hasSelectedText()):
            self.copy_path() if shift else self.copy_files()
        elif ctrl and key == Qt.Key_D:
            self.favourite()
        elif ctrl and key == Qt.Key_F:
            self.search.setFocus()
            self.search.selectAll()
        elif ctrl and key == Qt.Key_V and not typing:
            self.search.setFocus()
            self.search.selectAll()
            self.search.paste()
        elif key == Qt.Key_F2:
            self.rename()
        elif key == Qt.Key_Delete and not (typing and (self.search.hasSelectedText() or
                                                       self.search.cursorPosition() < len(self.search.text()))):
            self.recycle()
        elif key == Qt.Key_Space and not (typing and self.search.text()):
            self.toggle()  # in an empty search box a space is never wanted, so it's pause there too
        elif not typing and not ctrl and e.text() and e.text().isprintable():
            self.search.setFocus()
            self.search.insert(e.text())
        else:
            return super().eventFilter(obj, e)
        return True

    def list_mouse(self, e):
        """Clicking a cover plays it. Dragging from a cover still drags the file."""
        if e.type() == QEvent.Wheel and e.angleDelta().y() and not e.modifiers():
            self.glide(e.angleDelta().y() * 1.3)
            return True
        if e.type() in (QEvent.MouseMove, QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
            index = self.list.indexAt(e.pos())
            over = False
            if index.isValid():
                item = index.data(Qt.UserRole)
                over = (is_audio(item.path) or is_video(item.path)) and \
                    self.list.itemDelegate().cover_rect(self.list.visualRect(index)).contains(e.pos())
            if over != self.over_cover:
                self.over_cover = over
                self.list.viewport().setCursor(Qt.PointingHandCursor if over else Qt.ArrowCursor)
                self.list.viewport().update()
            plain = e.modifiers() == Qt.NoModifier
            # Ctrl+click toggles on press, which would unselect the song you're about to Ctrl+drag. Wait and see:
            # a drag takes the selection along, a plain Ctrl+click still toggles on release.
            sel = self.list.selectionModel()
            if e.type() == QEvent.MouseButtonPress:
                self.ctrl_press = None
                if e.button() == Qt.LeftButton and e.modifiers() == Qt.ControlModifier and index.isValid() \
                        and sel.isSelected(index):
                    self.ctrl_press = (e.pos(), index)
                    return True
            elif getattr(self, "ctrl_press", None):
                pos, pressed = self.ctrl_press
                if e.type() == QEvent.MouseMove and e.buttons() & Qt.LeftButton:
                    if (e.pos() - pos).manhattanLength() >= QApplication.startDragDistance():
                        self.ctrl_press = None
                        self.list.startDrag(Qt.CopyAction | Qt.LinkAction)
                    return True
                if e.type() == QEvent.MouseButtonRelease:
                    self.ctrl_press = None
                    sel.select(pressed, sel.Toggle)
                    sel.setCurrentIndex(pressed, sel.NoUpdate)
                    return True
            if e.type() == QEvent.MouseButtonPress:
                self.press = (e.pos(), index.row()) if over and plain and e.button() == Qt.LeftButton else None
            elif e.type() == QEvent.MouseButtonRelease and self.press:
                pos, row = self.press
                self.press = None
                if over and row == index.row() and (e.pos() - pos).manhattanLength() < QApplication.startDragDistance():
                    self.play(index.data(Qt.UserRole))
        return False

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and e.source() is None:
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        files = [u.toLocalFile() for u in urls if u.isLocalFile()]
        e.setDropAction(Qt.CopyAction)
        e.accept()
        if urls and not files:
            self.search.setText(urls[0].toString())
            self.search.setFocus()
            return
        how, what = self.view_key
        jobs = []
        for f in files:
            if not os.path.isfile(f) or L.ROOT in Path(f).resolve().parents:
                continue
            kind, category = L.kind_for(f), None
            # dropping while a category is open files it there, when the type fits
            if how == "cat" and (what[0] in (kind, "Files") or (what[0] == "SFX" and kind == "Songs")):
                kind, category = what
            elif how == "kind" and what == "SFX" and kind == "Songs":
                kind = "SFX"
            jobs.append((f, kind, category))
        self.add_files(jobs)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.status.isVisible():
            self.place_status()
        QTimer.singleShot(0, self.show_details)

    def summon(self):
        if self.isVisible() and self.isActiveWindow():
            return self.close()
        if self.lib.settings["linked_folders"]:
            self.rescan()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        if not self.isVisible():
            self.setWindowOpacity(0)
            self.opener = QPropertyAnimation(self, b"windowOpacity", self)
            self.opener.setDuration(150)
            self.opener.setStartValue(0.0)
            self.opener.setEndValue(1.0)
            self.opener.start(QPropertyAnimation.DeleteWhenStopped)
        self.show()
        self.wake()
        self.raise_()
        self.activateWindow()
        ctypes.windll.user32.SetForegroundWindow(wintypes.HWND(int(self.winId())))
        self.search.setFocus()
        self.search.selectAll()

    def showEvent(self, e):
        super().showEvent(e)
        self.listener.active = True

    def close_action(self):
        got = self.lib.settings.get("close_action", "tray")
        return got if got in {k for _, k in CLOSE_CHOICES} else "tray"

    def quit_app(self):
        """Close Stash completely (the tray's Quit, or closing the window when that's the setting)."""
        busy = len(getattr(self, "dl_running", {})) + len(getattr(self, "dl_queue", []))
        if busy and QMessageBox.question(
                self, "Stash", f"{busy} download{'s are' if busy > 1 else ' is'} still going. Quit anyway?\n\n"
                "They'll stop, and you can start them again later.") != QMessageBox.Yes:
            return False
        self.lib.save_settings()
        self.meta.save()
        if getattr(self, "tray", None):
            self.tray.hide()
        os._exit(0)  # don't hang on a download thread that is mid-transfer

    def closeEvent(self, e):
        how = self.close_action()
        if how == "quit":
            e.ignore()
            self.quit_app()
            return
        if how == "minimise":
            e.ignore()
            self.lib.save_settings()
            self.showMinimized()  # keeps playing, like any music app
            return
        self.listener.active = False
        self.player.pause()
        self.lib.save_settings()
        self.hide()
        e.ignore()
        QTimer.singleShot(1500, self.update_if_idle)

    def tint_labels(self, root):
        """Labels styled from the stylesheet can't follow the accent by themselves: give them the tint."""
        soft, dim = ui.css_color(ui.soft()), ui.css_color(ui.dim())
        for lab in root.findChildren(QLabel):
            color = {"dim": dim, "section": dim, "plus": dim, "soft": soft, "artist": soft}.get(lab.objectName())
            if color:
                lab.setStyleSheet(f"color:{color};")
        if root is self:
            self.search_icon.setStyleSheet(f"font-family:'{ui.ICONS}'; font-size:16px; color:{dim};")
            pal = self.search.palette()
            pal.setColor(QPalette.PlaceholderText, ui.dim())
            self.search.setPalette(pal)
            for w in (self.list.viewport(), self.rail.viewport(), self.header, self.details):
                w.update()

    # ---- settings and updates ----------------------------------------------
    def open_settings(self, *_):
        if not self.settings_dialog:
            self.settings_dialog = SettingsDialog(self)
        d = self.settings_dialog
        d.refresh()
        # sized and placed the first time only: resizing the hidden window again on a scaled display left a white
        # strip at the bottom when it was reopened. After that it opens where and how it was left.
        if not getattr(d, "placed", False):
            d.placed = True
            room = (self.screen() or QApplication.primaryScreen()).availableGeometry()
            want = d.set_page.sizeHint().height() + 150
            d.resize(d.width(), max(420, min(want, int(room.height() * 0.9))))
            c = self.geometry().center()
            d.move(max(room.left(), min(c.x() - d.width() // 2, room.right() - d.width())),
                   max(room.top(), min(c.y() - d.height() // 2, room.bottom() - d.height())))
        d.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def update_minutes(self):
        return int(self.lib.settings.get("update_minutes", 60))

    def set_update_minutes(self, minutes, save=True):
        self.lib.settings["update_minutes"] = int(minutes)
        if save:
            self.lib.save_settings()
        self.update_timer.stop()
        if minutes and updater.enabled():
            self.update_timer.start(int(minutes) * 60_000)

    def check_updates(self, *_, quiet=False):
        if self.updating and self.updating.isRunning():
            return
        if self.update_state[0] == "dev":
            return self.settings_dialog and self.settings_dialog.show_state()
        if not quiet:
            self.update_state = ("checking", "")
            if self.settings_dialog:
                self.settings_dialog.show_state()
        self.updating = UpdateCheck(self)
        self.updating.done.connect(lambda status, text: self.on_update(status, text, quiet))
        self.updating.start()

    def on_update(self, status, text, quiet):
        was = self.update_state
        if quiet and status == "error":
            status, text = was if was[0] in ("staged", "latest") else (status, text)
        self.update_state = (status, text)
        if self.settings_dialog:
            self.settings_dialog.show_state()
        self.settings_btn.badge = status == "staged"
        self.settings_btn.update()
        if status == "staged":
            self.quiet_timer.start()
            self.update_if_idle()

    def idle(self):
        """Nobody is using Stash right now: hidden, silent, nothing downloading or being made. Only then may an
        update restart it, so nothing you're listening to or waiting for is cut off."""
        busy = (self.playing() or self.wanted or self.seek_after
                or any(j.isRunning() for j in self.jobs)
                or self.dl_queue or self.dl_running  # downloads still waiting their turn count too
                or self.previewer.state  # a preview, or a whole song from an album / artist page
                or self.remote_loop  # Stash is keeping Spotify / a browser song on loop itself
                or getattr(self, "replacing", None)  # a song being replaced with its edited version
                or self.pool.activeThreadCount()  # effects being applied, covers and waveforms being made
                or any(j.isRunning() for j in self.page_jobs + self.web_threads))
        dialogs = self.settings_dialog and self.settings_dialog.isVisible()
        return not self.isVisible() and not busy and not dialogs

    def update_if_idle(self):
        if self.update_state[0] == "staged" and self.idle():
            self.restart_app(hidden=True)

    def restart_app(self, hidden=False):
        self.save_resume()
        self.lib.save_settings()
        if self.tray:
            self.tray.hide()
        if self.server:
            self.server.close()  # or the new copy would think this one is still running
        updater.relaunch(["--hidden"] if hidden else [])
        os._exit(0)

    # ---- coming back exactly as we were after a restart -----------------------
    RESUME = L.DATA / "resume.json"

    def save_resume(self):
        rows = self.selected()
        state = {"time": time.time(), "current": self.current, "pos": self.position() * self.media_tempo,
                 "view": list(self.view_key), "selected": rows[0].path if rows else None,
                 "search": self.search.text(), "scroll": self.list.verticalScrollBar().value(),
                 "geometry": bytes(self.saveGeometry()).hex()}
        try:
            self.RESUME.write_text(json.dumps(state), "utf-8")
        except OSError:
            pass

    def resume(self):
        try:
            state = json.loads(self.RESUME.read_text("utf-8"))
            self.RESUME.unlink()
        except (OSError, ValueError):
            return
        if time.time() - state.get("time", 0) > 3600:
            return
        try:
            self.restoreGeometry(QByteArray.fromHex(state["geometry"].encode()))
            how, what = state["view"]
            key = (how, tuple(what) if isinstance(what, list) else what)
            for n in range(self.rail.count()):
                if self.rail.item(n).data(RailRow.KEY) == key:
                    self.rail.setCurrentRow(n)
            if state.get("search"):
                self.search.setText(state["search"])
            rows = self.model.rows
            pick = next((n for n, i in enumerate(rows) if i.path == state.get("selected")), None)
            if pick is not None:
                self.list.setCurrentIndex(self.model.index(pick))
            QTimer.singleShot(0, lambda: self.list.verticalScrollBar().setValue(state.get("scroll", 0)))
            item = next((i for i in self.items if i.path == state.get("current")), None)
            if item:
                self.play(item, at=state.get("pos", 0), autoplay=False)  # right where it was, waiting for Space
        except Exception:
            pass

    def move_library(self, *_):
        chosen = QFileDialog.getExistingDirectory(self if self.isVisible() else None, "Choose your library folder",
                                                  str(L.ROOT))
        if chosen and Path(os.path.normpath(chosen)) != L.ROOT:
            self.lib.save_settings()
            set_library(Path(os.path.normpath(chosen)))
            self.restart_app()


STARTUP = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Stash.lnk"


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_on():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "Stash")
        return True
    except OSError:
        return STARTUP.exists()  # older versions used a Startup-folder shortcut


def set_autostart(on):
    """A Run entry in the registry: instant, unlike making a shortcut (which needed PowerShell)."""
    import winreg
    STARTUP.unlink(missing_ok=True)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            exe = pythonw if pythonw.exists() else Path(sys.executable)
            winreg.SetValueEx(k, "Stash", 0, winreg.REG_SZ, f'"{exe}" "{Path(__file__).resolve()}" --hidden')
        else:
            try:
                winreg.DeleteValue(k, "Stash")
            except OSError:
                pass


def first_run():
    """No library chosen yet (a fresh install): ask where songs should live."""
    default = Path.home() / "Music" / "Stash"
    box = QMessageBox()
    box.setWindowTitle("Welcome to Stash")
    box.setIcon(QMessageBox.NoIcon)
    box.setText("Where should Stash keep your stuff?")
    box.setInformativeText(
        "Stash keeps your songs, videos and sound effects in one folder, with Songs, Videos, SFX, Images "
        "and Files sorted into genre folders inside it.\n\n"
        "Already have a folder of songs? Choose it and they will show up straight away "
        "(loose files appear under Unsorted). Nothing gets deleted.")
    use = box.addButton(f"Use {default}", QMessageBox.AcceptRole)
    pick = box.addButton("Choose a folder…", QMessageBox.ActionRole)
    box.setDefaultButton(use)
    box.exec_()
    folder = default
    if box.clickedButton() is pick:
        chosen = QFileDialog.getExistingDirectory(None, "Choose your library folder", str(Path.home()))
        if chosen:
            folder = Path(os.path.normpath(chosen))
    set_library(folder)


def set_library(folder):
    L.DATA.mkdir(parents=True, exist_ok=True)
    settings = L._load("settings.json", {})
    settings["library"] = str(folder)
    L._save("settings.json", settings)
    L.ROOT = Path(folder)


def log_error(*error):
    """One bad event should never take the whole app down."""
    L.DATA.mkdir(exist_ok=True)
    with open(L.DATA / "errors.log", "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S") + chr(10) + "".join(traceback.format_exception(*error)))


APP_ID = "Stash.Library"
CLOSE_CHOICES = [("Hide in the tray", "tray"), ("Minimise to the taskbar", "minimise"), ("Quit Stash", "quit")]


def launch_command():
    """How Windows should start Stash again (pinned taskbar button, jump list): the windowless Python, this file."""
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe")
    return f'"{quiet if quiet.exists() else exe}" "{Path(__file__).resolve()}"'


def taskbar_identity(widget):
    """Tell the taskbar this window is Stash, not Python.

    Without this, right-clicking the taskbar button says "Python" with Python's icon, and pinning it pins
    pythonw.exe (which opens nothing). These per-window properties give the button Stash's name and icon, and make a
    pinned button start stash.pyw. Plain ctypes, so it works without pywin32."""
    from ctypes import wintypes, POINTER, byref, c_void_p, c_ulong, c_ushort, Structure, Union, HRESULT, WINFUNCTYPE

    class GUID(Structure):
        _fields_ = [("a", c_ulong), ("b", c_ushort), ("c", c_ushort), ("d", ctypes.c_ubyte * 8)]

    class PROPERTYKEY(Structure):
        _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

    class _Value(Union):
        _fields_ = [("pwszVal", wintypes.LPWSTR), ("raw", ctypes.c_ulonglong * 2)]

    class PROPVARIANT(Structure):
        _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort), ("value", _Value)]

    def guid(text):
        g = GUID()
        ctypes.oledll.ole32.CLSIDFromString(text, byref(g))
        return g

    fmtid = guid("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}")  # System.AppUserModel.*
    iid = guid("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")  # IPropertyStore
    store = c_void_p()
    shell = ctypes.windll.shell32
    shell.SHGetPropertyStoreForWindow.argtypes = [wintypes.HWND, POINTER(GUID), POINTER(c_void_p)]
    shell.SHGetPropertyStoreForWindow.restype = HRESULT
    shell.SHGetPropertyStoreForWindow(int(widget.winId()), byref(iid), byref(store))
    vtable = ctypes.cast(ctypes.cast(store, POINTER(c_void_p))[0], POINTER(c_void_p))
    set_value = WINFUNCTYPE(HRESULT, c_void_p, POINTER(PROPERTYKEY), POINTER(PROPVARIANT))(vtable[6])
    commit = WINFUNCTYPE(HRESULT, c_void_p)(vtable[7])
    release = WINFUNCTYPE(c_ulong, c_void_p)(vtable[2])
    icon = Path(__file__).resolve().with_name("stash.ico")
    try:
        # the ID goes last: the relaunch details have to be in place when Windows reads it
        for pid, text in ((2, launch_command()), (3, f"{icon},0"), (4, "Stash"), (5, APP_ID)):
            v = PROPVARIANT()
            v.vt = 31  # VT_LPWSTR
            v.value.pwszVal = text
            set_value(store, byref(PROPERTYKEY(fmtid, pid)), byref(v))
        commit(store)
    finally:
        release(store)


def stamp_shortcuts():
    """Give Stash's own shortcuts (Desktop, Start menu, the folder next to the app) Stash's taskbar ID.

    A shortcut without it starts Stash on a second taskbar button instead of the pinned one, and Windows can't tie
    the two together. Only shortcuts that open this stash.pyw are touched. Plain ctypes COM, no pywin32 needed."""
    from ctypes import wintypes, POINTER, byref, c_void_p, c_ulong, c_ushort, c_int, Structure, Union, HRESULT, \
        WINFUNCTYPE

    class GUID(Structure):
        _fields_ = [("a", c_ulong), ("b", c_ushort), ("c", c_ushort), ("d", ctypes.c_ubyte * 8)]

    class PROPERTYKEY(Structure):
        _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

    class _Value(Union):
        _fields_ = [("pwszVal", wintypes.LPWSTR), ("raw", ctypes.c_ulonglong * 2)]

    class PROPVARIANT(Structure):
        _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort), ("value", _Value)]

    def guid(text):
        g = GUID()
        ctypes.oledll.ole32.CLSIDFromString(text, byref(g))
        return g

    def method(obj, n, *args):
        vtable = ctypes.cast(ctypes.cast(obj, POINTER(c_void_p))[0], POINTER(c_void_p))
        return WINFUNCTYPE(HRESULT, c_void_p, *args)(vtable[n])

    me = str(Path(__file__).resolve()).lower()
    places = [Path(__file__).resolve().parent.parent, Path.home() / "Desktop", Path.home() / "OneDrive" / "Desktop",
              Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"]
    key = PROPERTYKEY(guid("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"), 5)  # System.AppUserModel.ID
    ole = ctypes.oledll.ole32
    ole.CoInitialize(None)
    for lnk in places:
        lnk = lnk / "Stash.lnk"
        if not lnk.is_file():
            continue
        link, persist, props = c_void_p(), c_void_p(), c_void_p()
        try:
            ole.CoCreateInstance(byref(guid("{00021401-0000-0000-C000-000000000046}")), None, 1,
                                 byref(guid("{000214F9-0000-0000-C000-000000000046}")), byref(link))  # IShellLinkW
            method(link, 0, POINTER(GUID), POINTER(c_void_p))(
                link, byref(guid("{0000010b-0000-0000-C000-000000000046}")), byref(persist))  # IPersistFile
            method(persist, 5, wintypes.LPCWSTR, wintypes.DWORD)(persist, str(lnk), 2)  # Load, read/write
            args = ctypes.create_unicode_buffer(2048)
            method(link, 10, wintypes.LPWSTR, c_int)(link, args, 2048)  # GetArguments
            if me not in args.value.lower():
                continue  # someone else's "Stash"
            target = ctypes.create_unicode_buffer(2048)
            method(link, 3, wintypes.LPWSTR, c_int, c_void_p, wintypes.DWORD)(link, target, 2048, None, 0)  # GetPath
            # Windows hands a shortcut's taskbar ID to every window of the program it starts. When that program is a
            # Python shared with other apps (FriendTrace, say), they would all land on Stash's button. So only a
            # Python of Stash's own (its .venv) gets the ID, and a shared one has it taken off again.
            own = Path(target.value).resolve().is_relative_to(Path(__file__).resolve().parent) if target.value else False
            method(link, 0, POINTER(GUID), POINTER(c_void_p))(
                link, byref(guid("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")), byref(props))  # IPropertyStore
            have = PROPVARIANT()
            method(props, 5, POINTER(PROPERTYKEY), POINTER(PROPVARIANT))(props, byref(key), byref(have))
            stamped = have.vt == 31 and have.value.pwszVal == APP_ID
            if stamped == own:
                continue  # already right (the value is small and stays allocated; not worth freeing)
            v = PROPVARIANT()  # VT_EMPTY: removes the ID
            if own:
                v.vt = 31
                v.value.pwszVal = APP_ID
            method(props, 6, POINTER(PROPERTYKEY), POINTER(PROPVARIANT))(props, byref(key), byref(v))
            method(props, 7)(props)  # Commit
            method(persist, 6, wintypes.LPCWSTR, wintypes.BOOL)(persist, None, True)  # Save in place
        except OSError:
            pass  # a locked or odd shortcut: leave it
        finally:
            for obj in (props, persist, link):
                if obj:
                    WINFUNCTYPE(c_ulong, c_void_p)(ctypes.cast(ctypes.cast(obj, POINTER(c_void_p))[0],
                                                               POINTER(c_void_p))[2])(obj)


def main():
    sys.excepthook = log_error
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    sock = QLocalSocket()
    sock.connectToServer(SERVER)
    if sock.waitForConnected(250):  # already running: just bring it up
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
        sock.write(b"show")
        sock.waitForBytesWritten(500)
        return 0
    QLocalServer.removeServer(SERVER)
    server = QLocalServer()
    server.listen(SERVER)
    ui.load_fonts()
    app.setFont(ui.ui_font(13))
    app.setStyleSheet(ui.stylesheet())
    icon = app_icon()
    app.setWindowIcon(icon)
    if not L.has_library_setting():
        first_run()
    lib = L.Library()
    win = Window(lib)
    win.server = server
    try:
        taskbar_identity(win)
    except Exception:
        log_error(*sys.exc_info())  # cosmetic: Stash still works, the taskbar just says Python

    def stamp():
        try:
            stamp_shortcuts()
        except Exception:
            log_error(*sys.exc_info())
    QTimer.singleShot(3000, stamp)  # after the window is up: it's a few file reads

    def incoming():
        server.nextPendingConnection().close()
        if not (win.isVisible() and win.isActiveWindow()):
            win.summon()
    server.newConnection.connect(incoming)

    hook = HotkeyFilter({0xB17: win.summon, 0xB18: win.grab_current})
    app.installNativeEventFilter(hook)
    hot = lib.settings["hotkey"]
    ok = register_hotkey(hot)
    grab_key = lib.settings.setdefault("grab_hotkey", "Ctrl+Alt+D")
    grab_ok = register_hotkey(grab_key, 0xB18)

    tray = QSystemTrayIcon(icon)
    tray.setToolTip(f"Stash  ({hot})" if ok else "Stash")
    menu = QMenu()
    menu.addAction("Open", win.summon)
    menu.addAction("Download what's playing" + (chr(9) + grab_key if grab_ok else ""), win.grab_current)
    menu.addAction("Open library folder", lambda: os.startfile(str(L.ROOT)))
    menu.addAction("Link another folder…", lambda: (win.show(), win.link_folder()))
    menu.addAction("Settings…", lambda: (win.summon(), win.open_settings()))
    menu.addSeparator()

    menu.addAction("Quit", win.quit_app)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda r: win.summon() if r == QSystemTrayIcon.Trigger else None)
    tray.show()
    win.tray = tray
    win.notify = lambda title, text: tray.showMessage(title, text, icon, 4000)
    if not ok:
        win.say(f'{hot} is used by another app. Change "hotkey" in settings.json (%LOCALAPPDATA%/Stash).', 0)
    elif not grab_ok:
        win.say(f'{grab_key} is used by another app. Change "grab_hotkey" in settings.json (%LOCALAPPDATA%/Stash).', 0)
    if "--hidden" not in sys.argv:
        win.summon()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
