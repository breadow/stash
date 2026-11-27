"""Find a song on YouTube, SoundCloud and Deezer when it isn't in the library yet.

Results are ranked: the exact artist + title first, then the title alone, then the artist, then partial matches.
Live versions, covers, remixes and so on sink unless the search asks for them.
Spotify has no search that works without signing in, so Deezer stands in for the official release.
"""
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from PyQt5.QtCore import QThread, pyqtSignal

import listening
import meta as M

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/130.0 Safari/537.36", "Accept-Language": "en"}
_sc_id, _sc_lock = "", threading.Lock()


def _get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
        return r.read(8_000_000).decode("utf-8", "replace")


def _sc_client_id(fresh=False):
    """SoundCloud's web player key, read from its own scripts (yt-dlp does the same, just much slower)."""
    global _sc_id
    with _sc_lock:
        if _sc_id and not fresh:
            return _sc_id
        page = _get("https://soundcloud.com/")
        for src in reversed(re.findall(r'src="(https://a-v2\.sndcdn\.com/assets/[^"]+\.js)"', page)):
            m = re.search(r'client_id\s*:\s*"(\w{32})"', _get(src))
            if m:
                _sc_id = m.group(1)
                return _sc_id
    raise RuntimeError("SoundCloud search isn't available right now.")


def soundcloud(q):
    for fresh in (False, True):
        try:
            data = json.loads(_get("https://api-v2.soundcloud.com/search/tracks?limit=10&q=" + urllib.parse.quote(q)
                                   + "&client_id=" + _sc_client_id(fresh)))
            break
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403) or fresh:
                raise
    hits = []
    for t in data.get("collection", []):
        if t.get("policy") == "SNIP":  # only a 30 second preview is playable
            continue
        protocols = [c.get("format", {}).get("protocol", "") for c in (t.get("media") or {}).get("transcodings", [])]
        locked = bool(protocols) and all("encrypted" in p for p in protocols)
        user = t.get("user") or {}
        hits.append({"source": "SoundCloud", "title": t.get("title") or "",
                     "artist": (t.get("publisher_metadata") or {}).get("artist") or user.get("username") or "",
                     "album": "", "duration": round((t.get("full_duration") or t.get("duration") or 0) / 1000),
                     "url": t.get("permalink_url") or "", "locked": locked,
                     "cover": (t.get("artwork_url") or user.get("avatar_url") or "").replace("-large.", "-t500x500.")})
    return hits


def youtube(q):
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True, "noprogress": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        entries = ydl.extract_info(f"ytsearch10:{q}", download=False).get("entries") or []
    hits = []
    for e in entries:
        vid = M.youtube_id(e.get("url") or "") or e.get("id") or ""
        if not vid or not e.get("duration"):  # channels, playlists, live streams
            continue
        hits.append({"source": "YouTube", "title": e.get("title") or "",
                     "artist": re.sub(r"\s*-\s*Topic$", "", e.get("channel") or e.get("uploader") or ""),
                     "album": "", "duration": int(e["duration"]), "url": f"https://www.youtube.com/watch?v={vid}",
                     "topic": (e.get("channel") or "").endswith("- Topic"), "locked": False,
                     "cover": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"})
    return hits


def deezer(q):
    return [{**h, "source": "Deezer", "locked": True} for h in M.deezer(q, 8)]


def _variant(text):
    return {w for w in listening.VARIANTS if re.search(rf"\b{re.escape(w)}\b", text)}


def rank(query, hits):
    """Best first. Drops hits that share too few words with the search."""
    q = M.norm(query)
    words = set(q.split())
    if not words:
        return []
    wanted_variants = _variant(q)
    scored = []
    for n, h in enumerate(hits):
        title, artist = M.norm(h["title"]), M.norm(h["artist"])
        # "julie - flutter" uploaded by julie: the song name is "flutter"
        core = title[len(artist):].strip() if artist and title.startswith(artist + " ") else title
        everything = set(f"{title} {artist}".split())
        if q in (f"{artist} {core}", f"{core} {artist}") or (q == title and artist and artist in title):
            tier = 0
        elif q == core:
            tier = 1
        elif artist and q == artist:
            tier = 2
        elif words <= everything:
            tier = 3
        else:
            share = len(words & everything) / len(words)
            if share < 0.5:
                continue
            tier = 4 + (1 - share) * 2
        s = tier * 10
        s += 4 * len(_variant(title) - wanted_variants)  # a live take or a cover isn't the song
        s += 0.3 * h.get("order", n)
        if h["source"] == "Deezer" or h.get("topic"):
            s -= 1.5  # the official release
        if h["source"] == "SoundCloud" and h["locked"]:
            s += 1  # has to come from YouTube anyway
        scored.append((s, h))
    best, seen = [], set()
    for _, h in sorted(scored, key=lambda x: x[0]):
        same = (h["source"], M.norm(h["title"]), M.norm(h["artist"]), round(h["duration"] / 4))
        if same not in seen:  # Deezer lists one song once per album it's on
            seen.add(same)
            best.append(h)
    return best


class Search(QThread):
    found = pyqtSignal(str, list, str)  # query, hits (best first, with "bytes" for the cover), problem

    def __init__(self, query):
        super().__init__()
        self.query = query

    def run(self):
        q, hits, failed = self.query, [], []
        with ThreadPoolExecutor(3) as pool:
            jobs = {name: pool.submit(fn, q) for name, fn in (("YouTube", youtube), ("SoundCloud", soundcloud),
                                                              ("Deezer", deezer))}
            for name, job in jobs.items():
                try:
                    found = job.result()
                    for n, h in enumerate(found):
                        h["order"] = n
                    hits += found
                except Exception:
                    failed.append(name)
        hits = rank(q, hits)[:30]

        def cover(h):
            try:
                small = h["cover"].replace("500x500", "120x120").replace("-t500x500.", "-large.")
                h["bytes"] = M.http(small) if small else b""
            except Exception:
                h["bytes"] = b""
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(cover, hits))
        problem = ("Couldn't reach " + " or ".join(failed) + ". ") if failed else ""
        if not hits:
            problem += "Nothing found online either."
        self.found.emit(q, hits, problem.strip())


class Get(listening.Grab):
    """A Deezer hit or a DRM-locked SoundCloud track: find the same recording (same length) and download that."""

    def __init__(self, hit, lib):
        super().__init__(listening.Track(app=hit["source"], title=hit["title"], artist=hit["artist"],
                                         album=hit.get("album", ""), duration=hit["duration"], playing=False), lib)
        self.cover_url = hit.get("cover", "")

    def run(self):
        try:
            if self.cover_url:
                self.track = replace(self.track, cover=M.http(self.cover_url))
        except Exception:
            pass
        super().run()


def job_for(hit, lib):
    """The download job for a search hit."""
    if hit["locked"]:
        return Get(hit, lib)
    from workers import Download
    return Download(hit["url"], False, None, lib)
