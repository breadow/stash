"""Album and artist pages, opened from the song and artist names in the player bar.

Songs that came from SoundCloud get their pages from SoundCloud (that's where lesser-known artists are); the rest
from Deezer's public catalogue, with SoundCloud as the fallback when Deezer doesn't know the song or artist. Neither
needs a sign-in. Songs already in the library are marked and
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
            if a and not (a in da or da in a):
                continue  # same title, someone else's song (lesser-known artists are often not in the catalogue)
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


def deezer_album_page(title="", artist="", album="", album_id=None):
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


def deezer_artist_page(name="", artist_id=None, title=""):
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


# --------------------------------------------------------------------------- #
# SoundCloud: where lesser-known artists actually are
# --------------------------------------------------------------------------- #

SC_URL = re.compile(r"https?://(?:www\.|m\.)?soundcloud\.com/[^\s?#]+")
SC_KIND = {"album": "Album", "ep": "EP", "single": "Single", "compilation": "Compilation"}


def sc_url(text):
    """The SoundCloud link in a stored source (some have the track's description stuck on the end)."""
    m = SC_URL.search(text or "")
    return m.group(0).rstrip("/") if m else ""


def sc(path):
    """SoundCloud's own web API (the same one its site uses), with the key its site uses."""
    import json
    import urllib.error
    import websearch as W
    for fresh in (False, True):
        try:
            sep = "&" if "?" in path else "?"
            return json.loads(W._get(f"https://api-v2.soundcloud.com/{path}{sep}client_id={W._sc_client_id(fresh)}"))
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403) or fresh:
                raise


def _art(url, size):
    return (url or "").replace("-large.", f"-{size}.")


def _year(x):
    return (x.get("release_date") or x.get("display_date") or x.get("published_at") or x.get("created_at") or "")[:4]


def _sc_hit(t, album=""):
    user = t.get("user") or {}
    protocols = [c.get("format", {}).get("protocol", "") for c in (t.get("media") or {}).get("transcodings", [])]
    art = t.get("artwork_url") or user.get("avatar_url") or ""
    return {"source": "SoundCloud", "title": t.get("title") or "",
            "artist": (t.get("publisher_metadata") or {}).get("artist") or user.get("username") or "", "album": album,
            "duration": round((t.get("full_duration") or t.get("duration") or 0) / 1000),
            "url": t.get("permalink_url") or "",
            # DRM-only or 30-second-preview tracks download the YouTube match instead
            "locked": t.get("policy") == "SNIP" or (bool(protocols) and all("encrypted" in p for p in protocols)),
            "cover": _art(art, "t500x500"), "thumb": _art(art, "t200x200"), "preview": "", "sc_id": t.get("id")}


def _sc_tracks(tracks):
    """A playlist only sends the first few tracks in full; the rest come as ids, fetched here in order."""
    have = {t["id"]: t for t in tracks if t.get("title")}
    missing = [t["id"] for t in tracks if t["id"] not in have]
    for n in range(0, len(missing), 50):
        for t in sc("tracks?ids=" + ",".join(str(i) for i in missing[n:n + 50])):
            have[t["id"]] = t
    return [have[t["id"]] for t in tracks if t["id"] in have]


def _sc_count(n, word):
    n = int(n or 0)
    text = f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.1f}K".replace(".0K", "K") if n >= 1e3 else str(n)
    return f"{text} {word}{'' if n == 1 else 's'}"


def sc_album_page(url="", playlist_id=None, title=""):
    """The album (or EP) a SoundCloud track is on, or the track itself with more from its uploader."""
    track = None
    if playlist_id:
        p = sc(f"playlists/{playlist_id}")
    else:
        got = sc("resolve?url=" + urllib.parse.quote(url))
        if got.get("kind") == "playlist":
            p = got
        else:
            track = got
            albums = sc(f"tracks/{track['id']}/albums?limit=5").get("collection", [])
            p = sc(f"playlists/{albums[0]['id']}") if albums else None
    if p is None:  # not on an album: the song as a single, then the newest from the same account
        user = track.get("user") or {}
        more = [t for t in sc(f"users/{user['id']}/tracks?limit=12").get("collection", []) if t["id"] != track["id"]]
        h = _sc_hit(track)
        h["current"] = True
        bits = [b for b in (_year(track), clock((track.get("full_duration") or track.get("duration") or 0) / 1000),
                            track.get("genre") or "", _sc_count(track.get("playback_count"), "play")) if b]
        return {"kind": "album", "id": f"sc:t{track['id']}", "label": "Single", "title": track.get("title", ""),
                "artist": user.get("username", ""), "artist_id": f"sc:{user['id']}", "facts": "  ·  ".join(bits),
                "image": h["cover"], "round": False, "tracks": [h] + [_sc_hit(t) for t in more[:10]],
                "section": f"This song, and more from {user.get('username', 'them')}",
                "link": track.get("permalink_url", "")}
    user = p.get("user") or {}
    tracks = _sc_tracks(p.get("tracks") or [])
    hits = []
    for n, t in enumerate(tracks, 1):
        h = _sc_hit(t, p.get("title", ""))
        h["num"] = n
        h["current"] = (track is not None and t["id"] == track["id"]) or (bool(title) and M.norm(h["title"]) == M.norm(title))
        hits.append(h)
    art = p.get("artwork_url") or (tracks[0].get("artwork_url") if tracks else "") or user.get("avatar_url") or ""
    kind = SC_KIND.get(p.get("set_type") or "", "Album" if p.get("is_album") else "Playlist")
    bits = [b for b in (_year(p), f"{len(hits)} song{'' if len(hits) == 1 else 's'}",
                        clock((p.get("duration") or 0) / 1000), p.get("label_name") or "") if b]
    return {"kind": "album", "id": f"sc:{p['id']}", "label": kind, "title": p.get("title", ""),
            "artist": user.get("username", ""), "artist_id": f"sc:{user['id']}", "facts": "  ·  ".join(bits),
            "image": _art(art, "t500x500"), "round": False, "tracks": hits, "section": "Songs",
            "link": p.get("permalink_url", "")}


def sc_find_user(name):
    """The SoundCloud account called exactly this, if there is one."""
    want = M.norm(first_artist(name))
    if not want:
        return None
    for u in sc("search/users?limit=20&q=" + urllib.parse.quote(first_artist(name))).get("collection", []):
        named = want in (M.norm(u.get("username", "")), M.norm(u.get("permalink", "").replace("-", " ")))
        if named and (u.get("track_count") or 0) > 0 and (u.get("followers_count") or 0) >= 10:
            return u["id"]  # a real, active account: empty namesakes are common
    return None


def sc_find_track(title, artist):
    """A SoundCloud upload of this song (for songs Deezer doesn't know)."""
    t, a = M.norm(title), M.norm(first_artist(artist))
    for x in sc("search/tracks?limit=15&q=" + urllib.parse.quote(f"{first_artist(artist)} {title}".strip())).get("collection", []):
        xt = M.norm(x.get("title", ""))
        by = M.norm((x.get("publisher_metadata") or {}).get("artist") or "") + " " + M.norm((x.get("user") or {}).get("username", ""))
        if (xt == t or xt.endswith(" " + t) or t in xt) and (not a or a in by or a in xt):
            return x
    return None


def sc_artist_page(user_id=None, name="", url=""):
    uid = user_id
    if not uid and url:
        track = sc("resolve?url=" + urllib.parse.quote(url))
        uploader = (track.get("user") or {}) if track.get("kind") == "track" else (track.get("user") or {})
        want = M.norm(first_artist(name))
        # the uploader is often a label or a reposting account: prefer an account with the artist's own name
        if want and want not in (M.norm(uploader.get("username", "")), M.norm(uploader.get("permalink", "")) ):
            uid = sc_find_user(name)
        uid = uid or uploader.get("id")
    if not uid and name:
        uid = sc_find_user(name)
    if not uid:
        raise LookupError(f"Couldn't find {first_artist(name) or 'that artist'} on SoundCloud either.")
    with ThreadPoolExecutor(6) as pool:
        info, top, albums, lists, latest, related = pool.map(lambda p: sc(p), (
            f"users/{uid}", f"users/{uid}/toptracks?limit=10", f"users/{uid}/albums?limit=50",
            f"users/{uid}/playlists_without_albums?limit=30", f"users/{uid}/tracks?limit=10",
            f"users/{uid}/relatedartists?limit=12"))
    popular = top.get("collection") or []
    shelf = []
    for p in (albums.get("collection") or []) + (lists.get("collection") or []):
        kind = SC_KIND.get(p.get("set_type") or "", "Album" if p.get("is_album") else "Playlist")
        art = p.get("artwork_url") or (p.get("user") or {}).get("avatar_url") or ""
        shelf.append({"id": f"sc:{p['id']}", "title": p.get("title", ""),
                      "sub": "  ·  ".join(b for b in (_year(p), kind) if b), "image": _art(art, "t300x300")})
    bits = [_sc_count(info.get("followers_count"), "follower"), _sc_count(info.get("track_count"), "track"),
            info.get("city") or ""]
    return {"kind": "artist", "id": f"sc:{uid}", "label": "Artist on SoundCloud", "title": info.get("username", name),
            "facts": "  ·  ".join(b for b in bits if b), "image": _art(info.get("avatar_url"), "t500x500"),
            "round": True, "tracks": [_sc_hit(t) for t in (popular or latest.get("collection") or [])[:10]],
            "section": "Popular" if popular else "Latest uploads", "albums": shelf,
            "related": [{"id": f"sc:{r['id']}", "title": r.get("username", ""),
                         "sub": _sc_count(r.get("followers_count"), "follower"),
                         "image": _art(r.get("avatar_url"), "t300x300")} for r in related.get("collection", [])],
            "link": info.get("permalink_url", "")}


# --------------------------------------------------------------------------- #
# Which catalogue: SoundCloud for SoundCloud songs (and anything Deezer doesn't know), Deezer otherwise
# --------------------------------------------------------------------------- #

def album_page(title="", artist="", album="", album_id=None, url=""):
    if str(album_id or "").startswith("sc:t"):
        return sc_album_page(url=sc_track_url(album_id[4:]), title=title)
    if str(album_id or "").startswith("sc:"):
        return sc_album_page(playlist_id=album_id[3:], title=title)
    link = sc_url(url)
    if link and not album_id:
        try:
            return sc_album_page(url=link, title=title)
        except Exception:
            pass  # removed from SoundCloud, say: try the catalogue
    try:
        return deezer_album_page(title, artist, album, album_id)
    except LookupError:
        found = None if album_id or not title else sc_find_track(title, artist)
        if found:
            return sc_album_page(url=found["permalink_url"], title=title)
        raise


def sc_track_url(track_id):
    return sc(f"tracks/{track_id}").get("permalink_url", "")


def artist_page(name="", artist_id=None, title="", url=""):
    if str(artist_id or "").startswith("sc:"):
        return sc_artist_page(user_id=artist_id[3:])
    link = sc_url(url)
    if link and not artist_id:
        try:
            return sc_artist_page(name=name, url=link)
        except Exception:
            pass
    if title and not artist_id and not find_track(title, name):
        # the catalogue doesn't have this song by this artist, so a namesake there is likely someone else
        found = sc_find_track(title, name)
        if found:
            return sc_artist_page(name=name, url=found["permalink_url"])
    try:
        return deezer_artist_page(name, artist_id, title)
    except LookupError:
        if artist_id or not name:
            raise
        return sc_artist_page(name=name)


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


def placeholder(size, round_):
    """A quiet stand-in for a picture that's still on its way (initials would look like a real picture)."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    if round_:
        path.addEllipse(QRectF(0, 0, size, size))
    else:
        path.addRoundedRect(QRectF(0, 0, size, size), 16, 16)
    p.fillPath(path, QColor(255, 255, 255, 18))
    p.end()
    return pm


class Skeleton(QWidget):
    """Rows of soft pulsing blocks where the songs will appear, while a page loads."""
    ROWS, ROW_H = 6, 70

    def __init__(self):
        super().__init__()
        from PyQt5.QtCore import QElapsedTimer, QTimer
        self.setFixedHeight(self.ROWS * self.ROW_H + 4)
        self.clock = QElapsedTimer()
        self.timer = QTimer(self, interval=50)
        self.timer.timeout.connect(self.update)
        self.hide()

    def start(self):
        self.clock.start()
        self.timer.start()
        self.show()

    def stop(self):
        self.timer.stop()
        self.hide()

    def paintEvent(self, _):
        import math
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self.clock.elapsed() / 1000 if self.clock.isValid() else 0
        widths = (0.42, 0.3, 0.5, 0.36, 0.46, 0.28)
        for n in range(self.ROWS):
            # a slow wave runs down the rows
            a = int(14 + 10 * (0.5 + 0.5 * math.sin(t * 3.2 - n * 0.6)))
            c = QColor(255, 255, 255, a)
            top = n * self.ROW_H + 2
            box = QRectF(11, top + 10, 50, 50)
            path = QPainterPath()
            path.addRoundedRect(box, 9, 9)
            p.fillPath(path, c)
            w = self.width() - 200
            for y, h, frac in ((top + 18, 12, widths[n]), (top + 40, 10, widths[n] * 0.6)):
                bar = QPainterPath()
                bar.addRoundedRect(QRectF(box.right() + 14, y, max(40, w * frac), h), h / 2, h / 2)
                p.fillPath(bar, c)
            pill = QPainterPath()
            pill.addRoundedRect(QRectF(self.width() - 64, top + 25, 40, 12), 6, 6)
            p.fillPath(pill, c)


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
        hero.addWidget(self.cover, 0, Qt.AlignVCenter)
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
        words.addStretch()  # stretch above and below: the words sit centred beside the picture, loading or not
        hero.addLayout(words, 1)
        lay.addLayout(hero)
        lay.addSpacing(14)

        self.message = QLabel("", objectName="dim")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        self.songs_head = QLabel("", objectName="big")
        lay.addWidget(self.songs_head)
        self.skeleton = Skeleton()  # stand-in rows while a page loads
        lay.addWidget(self.skeleton)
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
        self.cover.setPixmap(placeholder(184, kind == "artist"))
        for w in (self.by, self.get_btn, self.songs, self.hint, self.albums_head, self.albums,
                  self.related_head, self.related):
            w.hide()
        self.songs_head.setText("Popular" if kind == "artist" else "Songs")
        self.songs_head.show()
        self.skeleton.start()
        self.facts.setText("Looking it up…")
        self.message.hide()
        self.verticalScrollBar().setValue(0)

    def failed(self, text):
        self.skeleton.stop()
        self.songs_head.hide()
        self.facts.setText("")
        self.message.setText(text)
        self.message.show()

    def show_page(self, page, can_go_back):
        self.skeleton.stop()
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
        # numbered album rows are shorter than rows with a cover; a page can mix both
        self.songs.setFixedHeight(sum(58 if (self.songs.item(n).data(Qt.UserRole) or {}).get("num") else 70
                                      for n in range(rows)) + 4)
        self.get_btn.setText(f"Download the {missing} you don't have" if missing < rows else
                             ("Download it" if rows == 1 else f"Download all {rows}"))
        self.get_btn.setVisible(bool(missing))

    def get_missing(self):
        if self.page:
            self.get_all.emit([h for h in self.page["tracks"] if not h.get("have")])
