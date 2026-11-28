"""What is playing right now in Spotify, a browser or another player, and finding the same track to download.

Windows already collects this for the volume flyout, so no logins or browser add-ons are needed.
"""
import asyncio
import re
import threading
import time
from dataclasses import dataclass, field, replace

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
    app_id: str = ""
    position: float = 0.0  # seconds, as of `updated`
    updated: float = 0.0  # time.time() of that position
    can_seek: bool = False
    can_next: bool = False
    can_prev: bool = False
    repeat: int = 0  # the player's own loop setting: 0 off, 1 this song, 2 the list
    can_repeat: bool = False

    def now(self):
        """Where the song is this instant: players only report now and then, so run the clock in between."""
        pos = self.position + (max(0.0, time.time() - self.updated) if self.playing and self.updated else 0.0)
        return min(pos, self.duration) if self.duration else pos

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
    refused = pyqtSignal(str, str)  # app id, action: the player said no

    def __init__(self):
        super().__init__()
        self.active, self.wanted, self.covers = False, False, {}
        self.commands, self.poke, self.lock = [], False, threading.Lock()
        self.listen_always = False  # keep reading while hidden (when Stash is the remote for something)

    def send(self, app_id, action, value=None):
        """play_pause / next / previous / pause / seek (seconds), for the player with this app id."""
        with self.lock:
            if action == "seek":
                # Dragging along the bar asks for dozens of seeks a second. Only the newest one matters, and flooding
                # a browser with the rest can wedge its media controls until the page is reloaded.
                self.commands = [c for c in self.commands if not (c[0] == app_id and c[1] == "seek")]
            self.commands.append((app_id, action, value))
        self.poke = True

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
            while self.commands:
                with self.lock:
                    job = self.commands.pop(0)
                await self.command(manager, *job)
            if self.wanted or self.poke or ((self.active or self.listen_always) and now - polled > 1.0):
                polled, self.poke = now, False
                try:
                    tracks = await self.read(manager)
                except Exception:
                    tracks = []  # a player closed while we were reading it
                state = [(t.key, t.playing, len(t.cover), round(t.position), t.can_seek, t.can_next, t.repeat)
                         for t in tracks]
                if self.wanted:
                    self.wanted = False
                    self.snapshot.emit(tracks)
                if state != last:
                    last = state
                    self.changed.emit(tracks)
            await asyncio.sleep(0.1)

    async def command(self, manager, app_id, action, value):
        for s in manager.get_sessions():
            if s.source_app_user_model_id != app_id:
                continue
            try:
                if action == "play_pause":
                    await s.try_toggle_play_pause_async()
                elif action == "pause":
                    await s.try_pause_async()
                elif action == "next":
                    await s.try_skip_next_async()
                elif action == "previous":
                    await s.try_skip_previous_async()
                elif action == "repeat":
                    from winrt.windows.media import MediaPlaybackAutoRepeatMode
                    await s.try_change_auto_repeat_mode_async(MediaPlaybackAutoRepeatMode(value))
                elif action == "seek":
                    ok = await s.try_change_playback_position_async(int(value * 10_000_000))  # 100 ns steps
                    if not ok and not any(c[0] == app_id and c[1] == "seek" for c in self.commands):
                        self.refused.emit(app_id, action)  # only the last of a burst is worth a message
            except Exception:
                pass
            await asyncio.sleep(0.05 if action == "seek" else 0.15)  # give the player a moment before we read it
            self.poke = True
            return

    async def read(self, manager):
        out = []
        for s in manager.get_sessions():
            try:
                app_id = s.source_app_user_model_id.lower()
                p = await s.try_get_media_properties_async()
                tl = s.get_timeline_properties()
                end = tl.end_time.total_seconds()
                info = s.get_playback_info()
                playing = int(info.playback_status) == 4
                ctl = info.controls
            except Exception:
                continue
            app = next((name for key, name in APPS if key in app_id), s.source_app_user_model_id.split(".")[0][:18])
            title = " ".join((p.title or "").split())
            if not title or (app == "Spotify" and (not p.artist or title.lower() in ("advertisement", "spotify"))):
                continue
            artist = re.sub(r"\s*-\s*Topic$", "", (p.artist or "").strip())
            t = Track(app, title, artist, p.album_title or "", end, playing)
            t.app_id = s.source_app_user_model_id
            try:
                t.position = tl.position.total_seconds()
                t.updated = tl.last_updated_time.timestamp()
                if t.updated < 946684800:  # never set: treat the position as current
                    t.updated = time.time()
                t.can_seek = bool(ctl.is_playback_position_enabled) and end > 0
                t.can_next, t.can_prev = bool(ctl.is_next_enabled), bool(ctl.is_previous_enabled)
                t.can_repeat = bool(ctl.is_repeat_enabled)
                t.repeat = int(info.auto_repeat_mode or 0) if t.can_repeat else 0
            except Exception:
                pass
            t.cover = await self.cover(t.key, p.thumbnail)
            out.append(t)
        # what you can hear first; a music app wins a tie with a browser tab
        # A steady order, so rows don't swap places when something starts or stops: music apps (Spotify) on top,
        # then browser tabs, the playing tab first. (What's playing is looked up by state, not by position.)
        out.sort(key=lambda t: (t.browser, not t.playing if t.browser else 0, t.app.lower()))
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
    """(matching uploads as [(url, title)] most convincing first, loose). Empty when nothing is convincing.

    loose: nothing had the length the player reported, so the match is on exact title and artist alone.
    Browsers get the length wrong for some songs (a locked SoundCloud track only plays a 30 second preview),
    and that alone shouldn't stop the real song from being found."""
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True, "noprogress": True}
    query = track.label if not (track.browser and track.artist.lower() in track.title.lower()) else track.title
    searches = [f"ytsearch10:{query}", f"scsearch6:{query}"]
    if not track.browser:
        searches.insert(1, f"ytsearch8:{query} official audio")
    def run(search):
        """All searches go out at once (each takes a second or two). SoundCloud goes through its own search API:
        yt-dlp's scsearch can take half a minute. Tracks SoundCloud only streams with DRM can't be downloaded."""
        if search.startswith("sc"):
            import websearch
            return [{"title": h["title"], "uploader": h["artist"], "duration": h["duration"], "url": h["url"]}
                    for h in websearch.soundcloud(query)[:6] if not h["locked"]]
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(search, download=False).get("entries") or []

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(len(searches)) as pool:
        pending = [(search, pool.submit(run, search)) for search in searches]
        results = []
        for search, job in pending:
            try:
                results.append((search, job.result()))
            except Exception:
                results.append((search, None))
    found, errors, seen = {}, 0, []
    for search, hits in results:
        if hits is None:
            errors += 1
            continue
        seen += [(search, rank, hit) for rank, hit in enumerate(hits) if hit]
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
    loose = False
    if not found and track.duration:
        loose = True
        blind = replace(track, duration=0)  # with no length, score() wants the exact title by the same artist
        for search, rank, hit in seen:
            s = score(blind, hit)
            if s is None or s < 4.5 or (hit.get("duration") or 0) < 60:  # never a preview or a snippet
                continue
            s -= 0.1 * rank + (1.5 if search.startswith("sc") else 0)  # SoundCloud copies are often locked too
            url = hit.get("webpage_url") or hit.get("url")
            if url and s > found.get(url, (-9,))[0]:
                found[url] = (s, hit.get("title") or "")
    return [(u, v[1]) for u, v in sorted(found.items(), key=lambda kv: -kv[1][0])], loose


class Grab(Download):
    """Find the playing track, then download it like a pasted link."""

    def __init__(self, track, lib):
        super().__init__("", False, None, lib)
        self.track = track

    def run(self):
        t = self.track
        try:
            self.progress.emit("Finding the song")
            hits, loose = find(t)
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
        self.expect, problem = (0 if loose else t.duration), None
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
