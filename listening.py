"""What is playing right now in Spotify, a browser or another player, and finding the same track to download.

Windows already collects this for the volume flyout, so no logins or browser add-ons are needed.
"""
import asyncio
import re
import time
from dataclasses import dataclass, field

from PyQt5.QtCore import QThread, pyqtSignal

import meta as M
from workers import Download

APPS = [("spotify", "Spotify"), ("opera", "Opera"), ("brave", "Brave"), ("chrome", "Chrome"), ("firefox", "Firefox"),
        ("308046b0af4a39cb", "Firefox"), ("msedge", "Edge"), ("mullvad", "Mullvad Browser"), ("vivaldi", "Vivaldi"),
        ("foobar", "foobar2000"), ("vlc", "VLC"), ("zune", "Media Player"), ("tidal", "TIDAL"), ("deezer", "Deezer")]
BROWSERS = {"Opera", "Brave", "Chrome", "Firefox", "Edge", "Mullvad Browser", "Vivaldi"}
LONG = 15 * 60
# Words that mean "a different recording" unless the playing track has them too.
VARIANTS = ["live", "cover", "remix", "slowed", "sped", "nightcore", "instrumental", "remake", "karaoke", "reverb", "8d",
            "boosted", "loop", "hour", "acapella", "mashup", "edit", "tutorial", "reaction", "lesson", "guitar", "piano",
            "drum", "demo", "intro", "extended", "rework", "bootleg", "flip", "teaser", "snippet", "chopped", "hardstyle",
            "frenchcore", "phonk", "fl"]


@dataclass
class Track:
    app: str
    title: str
    artist: str
    album: str
    duration: float
    playing: bool
    cover: bytes = field(default=b"", repr=False)

    @property
    def key(self):
        return f"{self.app}|{self.title}|{self.artist}"

    @property
    def browser(self):
        return self.app in BROWSERS

    @property
    def label(self):
        return f"{self.artist} - {self.title}" if self.artist else self.title


class Listener(QThread):
    changed = pyqtSignal(list)
    snapshot = pyqtSignal(list)
    unavailable = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.active, self.wanted, self.covers = False, False, {}

    def run(self):
        try:
            asyncio.run(self.loop())
        except Exception as e:
            self.unavailable.emit(str(e))

    async def loop(self):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
        manager, last, polled = await Manager.request_async(), None, 0.0
        while True:
            now = time.monotonic()
            if self.wanted or (self.active and now - polled > 1.2):
                polled = now
                try:
                    tracks = await self.read(manager)
                except Exception:
                    tracks = []  # a player closed while we were reading it
                state = [(t.key, t.playing, len(t.cover)) for t in tracks]
                if self.wanted:
                    self.wanted = False
                    self.snapshot.emit(tracks)
                if state != last:
                    last = state
                    self.changed.emit(tracks)
            await asyncio.sleep(0.2)

    async def read(self, manager):
        out = []
        for s in manager.get_sessions():
            try:
                app_id = s.source_app_user_model_id.lower()
                p = await s.try_get_media_properties_async()
                end = s.get_timeline_properties().end_time.total_seconds()
                playing = int(s.get_playback_info().playback_status) == 4
            except Exception:
                continue
            app = next((name for key, name in APPS if key in app_id), s.source_app_user_model_id.split(".")[0][:18])
            title = " ".join((p.title or "").split())
            if not title or (app == "Spotify" and (not p.artist or title.lower() in ("advertisement", "spotify"))):
                continue
            artist = re.sub(r"\s*-\s*Topic$", "", (p.artist or "").strip())
            t = Track(app, title, artist, p.album_title or "", end, playing)
            t.cover = await self.cover(t.key, p.thumbnail)
            out.append(t)
        # what you can hear first; a music app wins a tie with a browser tab
        out.sort(key=lambda t: (not t.playing, t.browser))
        return out

    async def cover(self, key, ref):
        data, reads = self.covers.get(key, (b"", 0))
        if ref and reads < 3:  # players often publish the title before the new cover, so look a few times
            try:
                from winrt.windows.storage.streams import Buffer, InputStreamOptions
                stream = await ref.open_read_async()
                if 0 < stream.size < 8_000_000:
                    buf = Buffer(stream.size)
                    await stream.read_async(buf, stream.size, InputStreamOptions.READ_AHEAD)
                    data = bytes(buf)
            except Exception:
                pass
            if len(self.covers) > 60:
                self.covers.clear()
            self.covers[key] = (data, reads + 1)
        return data


def words(text):
    return set(re.findall(r"\w+", text.lower()))


def score(track, hit):
    """How sure we are that a search hit is this exact recording. None means no."""
    name = hit.get("title") or ""
    by = f"{hit.get('channel') or ''} {hit.get('uploader') or ''}"
    length = hit.get("duration") or 0
    want, got = M.norm(track.title), M.norm(name)
    if not want:
        want, got = track.title.lower(), name.lower()
    same = want == got or track.title.lower().strip() == name.lower().strip()
    need = words(want)
    have = words(got) | words(name)
    if not need or len(need & have) / len(need) < 0.85:
        return None
    off = abs(length - track.duration) if length and track.duration else None
    if off is not None and off > (4 if track.browser else 7):
        return None
    artists = [a for a in re.split(r"\s*(?:,|&| x | feat\.? | ft\.? |;)\s*", track.artist, flags=re.I) if a.strip()]
    by_artist = any(words(a) and words(a) <= (words(name) | words(by)) for a in artists)
    # no artist in sight: only believe an identical title of identical length
    if not by_artist and not (same and off is not None and off <= 2):
        return None
    if off is None and not (by_artist and same):
        return None
    points = 3.0 * by_artist + 2.0 * same + (0 if off is None else 3 - 0.4 * off)
    told = words(track.title) | words(track.album)
    strange = [v for v in VARIANTS if v in words(name) and v not in told]
    points -= 4 * len(strange)
    if "official" in words(name) and "audio" in words(name) or "topic" in words(by):
        points += 1.5
    points -= 0.08 * len(have - need - words(track.artist))
    return points


def find(track):
    """Matching uploads as [(url, title)], most convincing first. Empty when nothing is convincing."""
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True, "noprogress": True}
    query = track.label if not (track.browser and track.artist.lower() in track.title.lower()) else track.title
    searches = [f"ytsearch10:{query}", f"scsearch6:{query}"]
    if not track.browser:
        searches.insert(1, f"ytsearch8:{query} official audio")
    found, errors = {}, 0
    for search in searches:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                hits = ydl.extract_info(search, download=False).get("entries") or []
        except Exception:
            errors += 1
            continue
        for rank, hit in enumerate(hits):
            s = score(track, hit) if hit else None
            if s is None or s < 2.5:
                continue
            s -= 0.1 * rank
            if search.startswith("sc") and not track.browser:
                s -= 2  # labels often only put previews there
            url = hit.get("webpage_url") or hit.get("url")
            if url and s > found.get(url, (-9,))[0]:
                found[url] = (s, hit.get("title") or "")
        if found and max(found.values())[0] >= 5:
            break
    if errors == len(searches):
        raise RuntimeError("Couldn't reach YouTube or SoundCloud.")
    return [(u, v[1]) for u, v in sorted(found.items(), key=lambda kv: -kv[1][0])]


class Grab(Download):
    """Find the playing track, then download it like a pasted link."""

    def __init__(self, track, lib):
        super().__init__("", False, None, lib)
        self.track = track

    def run(self):
        t = self.track
        try:
            self.progress.emit("Finding the song")
            hits = find(t)
        except Exception as e:
            self.failed.emit(str(e)[:200])
            return
        if not hits:
            self.failed.emit("Couldn't find an exact match, so nothing was downloaded.")
            return
        self.hint = f"{t.label} {t.album}"
        if not t.browser:  # music apps give clean details: use them instead of the upload's title
            self.nice_name = t.label
            self.extra = {"title": t.title, "artist": t.artist, "album": t.album}
        if t.cover:
            try:
                art = M.save_art(t.cover)
                if art:
                    self.extra["art"] = art
            except Exception:
                pass
        self.expect, problem = t.duration, None
        for url, _ in hits[:3]:
            self.url = url
            try:
                path, extra = self.fetch()
            except Exception as e:
                problem = e
                continue
            self.finished_ok.emit(path, extra)
            return
        text = re.sub(r"\[[0-9;]*m", "", str(problem)).replace("ERROR:", "").strip()
        self.failed.emit("Found it, but the download failed: " + (text.splitlines() or ["unknown error"])[0][:160])
