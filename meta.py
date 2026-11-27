"""Song details and cover art. Stored in data/meta.json + data/art; the music files themselves are never changed.

Entries are keyed by file id, so they survive moves and renames, in Stash or in Explorer.
"""
import hashlib
import json
import os
import re
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from PyQt5.QtCore import QThread, pyqtSignal

import library as L

ART = L.DATA / "art"
JUNK_GENRES = {"music", "people & blogs", "entertainment", "gaming", "out on spotify", "film & animation"}


def http(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
    with urllib.request.urlopen(request, timeout=15) as r:
        return r.read(8_000_000)


def get_json(url):
    return json.loads(http(url))


def file_id(path):
    st = os.stat(path)
    return f"{st.st_ino:x}-{st.st_size}"


def save_art(data):
    """Square, 320px JPEG. Crops the middle out of 16:9 video thumbnails."""
    if not data:
        return ""
    ART.mkdir(parents=True, exist_ok=True)
    out = ART / (hashlib.sha1(data).hexdigest()[:20] + ".jpg")
    if not out.exists():
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", "-", "-frames:v", "1", "-vf",
                        "crop='min(iw,ih)':'min(iw,ih)',scale=320:320", "-q:v", "3", str(out)],
                       input=data, creationflags=subprocess.CREATE_NO_WINDOW, timeout=30,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out.name if out.exists() else ""


def norm(text):
    def bracket(m):  # "(Official Audio)" is noise, "(Frenchcore Remix)" is a different song
        return m.group() if re.search(r"mix|nightcore|sped|slow|rework|core|style|live|edit|intro|version", m.group()) else " "
    text = re.sub(r"[\(\[].*?[\)\]]", bracket, text.lower())
    text = re.sub(r"\b(feat|ft)\b.*", " ", text)
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


def source_of(url):
    host = urllib.parse.urlparse(url or "").netloc.lower()
    for key, name in (("spotify", "Spotify"), ("soundcloud", "SoundCloud"), ("youtu", "YouTube"), ("deezer", "Deezer")):
        if key in host:
            return name
    return ""


def youtube_id(url):
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", url or "")
    return m.group(1) if m else ""


def art_for_url(url):
    source = source_of(url)
    if source == "YouTube" and youtube_id(url):
        base = f"https://i.ytimg.com/vi/{youtube_id(url)}/"
        for name in ("maxresdefault.jpg", "mqdefault.jpg"):
            try:
                return http(base + name)
            except Exception:
                continue
    if source in ("SoundCloud", "Spotify"):
        api = "https://soundcloud.com/oembed?format=json&url=" if source == "SoundCloud" else \
            "https://open.spotify.com/oembed?url="
        thumb = get_json(api + urllib.parse.quote(url, safe="")).get("thumbnail_url")
        return http(thumb) if thumb else b""
    return b""


def deezer(query, limit=12):
    data = get_json(f"https://api.deezer.com/search?limit={limit}&q=" + urllib.parse.quote(query))
    return [{"title": t["title"], "artist": t["artist"]["name"], "album": t["album"]["title"],
             "duration": t["duration"], "cover": t["album"].get("cover_big") or "", "url": t["link"]}
            for t in data.get("data", [])]


def exact_match(artist, title, duration):
    """Only accept a catalogue hit when artist, title AND length agree, so remixes don't get the original's info."""
    for hit in deezer(f'artist:"{artist}" track:"{norm(title) or title}"', 8):
        a, b = norm(hit["artist"]), norm(artist)
        if a and (a in b or b in a) and norm(hit["title"]) == norm(title) and abs(hit["duration"] - duration) <= 3:
            return hit
    return None


def lookup_link(url):
    """Details for a pasted Spotify / SoundCloud / YouTube link."""
    source = source_of(url)
    if source == "Spotify":
        import ytmp3_core as core
        artist, _, title = core.spotify_query(url).partition(" - ")
        info = {"artist": artist if title else "", "title": title or artist}
    elif source == "SoundCloud":
        d = get_json("https://soundcloud.com/oembed?format=json&url=" + urllib.parse.quote(url, safe=""))
        info = {"artist": d.get("author_name", ""), "title": d.get("title", "").rsplit(" by ", 1)[0]}
    elif source == "YouTube":
        d = get_json("https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe=""))
        info = {"artist": d.get("author_name", ""), "title": d.get("title", "")}
    else:
        raise ValueError("Paste a Spotify, SoundCloud or YouTube link.")
    return {**info, "album": "", "duration": 0, "cover": "", "url": url}


def read_tags(path):
    """Everything that can be read locally, without the network."""
    info = {"artist": "", "title": "", "album": "", "genre": "", "url": "", "art": "", "duration": 0, "bitrate": 0}
    try:
        from mutagen import File
        f = File(path)
        if f is None:
            return info
        info["duration"] = int(getattr(f.info, "length", 0) or 0)
        info["bitrate"] = int((getattr(f.info, "bitrate", 0) or 0) / 1000)
        tags = f.tags
        if hasattr(tags, "getall"):  # ID3
            def text(name):
                frame = tags.get(name)
                return str(frame.text[0]).strip() if frame and getattr(frame, "text", None) else ""
            info.update(artist=text("TPE1"), title=text("TIT2"), album=text("TALB"), genre=text("TCON"))
            for frame in list(tags.getall("TXXX")) + list(tags.getall("COMM")):
                value = str(frame.text[0]) if frame.text else ""
                if source_of(value):
                    info["url"] = value
                    break
            pics = tags.getall("APIC")
            if pics:
                info["art"] = save_art(pics[0].data)
    except Exception:
        pass
    parts = []
    for a in re.split(r"\s*[,，]\s*", info["artist"]):  # yt-dlp sometimes repeats the artist
        if a and a.lower() not in [p.lower() for p in parts]:
            parts.append(a)
    info["artist"] = ", ".join(parts)
    if info["genre"].lower() in JUNK_GENRES:
        info["genre"] = ""
    stem = " ".join(os.path.splitext(os.path.basename(path))[0].replace("_KLICKAUD", "").replace("_", " ").split())
    # On YouTube the "artist" tag is only the uploader, and untagged files have none: trust "Artist - Title".
    if source_of(info["url"]) in ("YouTube", "") or not info["artist"]:
        left, dash, right = (info["title"] or stem).partition(" - ")
        tag = norm(info["artist"])
        if dash and right.strip() and "nightcore" not in left.lower() and not left.lower().startswith("main title") \
                and "banjo" not in right.lower() and (not tag or tag not in norm(left)):
            info["artist"], info["title"] = left.strip(), right.strip()
        elif dash and tag and tag in norm(left):
            info["title"] = right.strip()
    return info


class Meta:
    def __init__(self):
        self.lock = threading.Lock()
        try:
            self.data = json.loads((L.DATA / "meta.json").read_text("utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def get(self, fid):
        return self.data.get(fid) or {}

    def put(self, fid, info):
        with self.lock:
            self.data[fid] = {**self.data.get(fid, {}), **info}

    def save(self):
        with self.lock:
            L._save("meta.json", self.data)

    def build(self, path, online=True):
        info = read_tags(path)
        done = True
        if online:
            try:
                hit = None
                if info["artist"] and info["title"] and info["duration"]:
                    hit = exact_match(info["artist"], info["title"], info["duration"])
                if hit:
                    info["title"] = hit["title"]
                    info["album"] = info["album"] or hit["album"]
                    info["art"] = info["art"] or save_art(http(hit["cover"]))
                if not info["art"] and info["url"]:
                    info["art"] = save_art(art_for_url(info["url"]))
            except urllib.error.HTTPError as e:
                done = e.code in (401, 403, 404, 410)  # gone for good; anything else is worth retrying
            except Exception:
                done = False  # offline: retry next launch
        info["done"] = done
        return info

    def apply_choice(self, fid, choice):
        art = save_art(http(choice["cover"])) if choice["cover"] else save_art(art_for_url(choice["url"]))
        info = {k: choice[k] for k in ("artist", "title", "album")}
        info["info_url"] = choice["url"]
        info["done"] = True
        if art:
            info["art"] = art
        self.put(fid, info)
        self.save()


class MetaThread(QThread):
    updated = pyqtSignal(str)

    def __init__(self, meta, todo):
        super().__init__()
        self.meta, self.todo = meta, todo

    def run(self):
        def one(job):
            path, fid = job
            try:
                fresh = self.meta.build(path)
                old = self.meta.get(fid)
                # never overwrite something the user picked by hand or a download already knew
                self.meta.put(fid, {**fresh, **{k: v for k, v in old.items() if v and k != "done"}})
                self.updated.emit(fid)
            except Exception:
                pass
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(one, self.todo))
        self.meta.save()


class LookupThread(QThread):
    found = pyqtSignal(list, str)

    def __init__(self, query):
        super().__init__()
        self.query = query

    def run(self):
        try:
            q = self.query.strip()
            hits = [lookup_link(q)] if q.startswith("http") else deezer(q)
            for h in hits:
                try:
                    h["bytes"] = http(h["cover"].replace("500x500", "120x120")) if h["cover"] else art_for_url(h["url"])
                except Exception:
                    h["bytes"] = b""
            self.found.emit(hits, "" if hits else "No matches. Try just the artist and title, or paste a link.")
        except Exception as e:
            self.found.emit([], f"Lookup failed: {e}")


class ProbeThread(QThread):
    """Length, resolution and frame rate for the details panel."""
    found = pyqtSignal(str, str, str)

    def __init__(self, path):
        super().__init__()
        self.path = path

    def run(self):
        length = text = ""
        try:
            raw = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                  "stream=width,height,avg_frame_rate:format=duration", "-of", "json", self.path],
                                 creationflags=subprocess.CREATE_NO_WINDOW, timeout=15, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
            d = json.loads(raw)
            sec = float(d.get("format", {}).get("duration") or 0)
            length = f"{int(sec) // 60}:{int(sec) % 60:02d}" if sec else ""
            s = (d.get("streams") or [{}])[0]
            if s.get("width"):
                text = f"{s['width']} × {s['height']}"
                a, _, b = (s.get("avg_frame_rate") or "0/1").partition("/")
                if sec and float(b or 1) and float(a):
                    text += f", {float(a) / float(b or 1):.0f} fps"
        except Exception:
            pass
        self.found.emit(self.path, length, text)
