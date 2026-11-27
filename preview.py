"""30 second previews of songs that aren't in the library yet (online search results, album and artist pages).

Deezer gives a 30 second mp3 for every catalogue song, which plays straight from its URL. YouTube and SoundCloud
songs are looked up with yt-dlp: an m4a or mp3 stream plays directly (from about a third of the way in), anything
else (webm / opus, HLS) is cut into a short mp3 with ffmpeg first, because Windows' player can't play those.
DRM-locked SoundCloud songs can't be streamed at all, so the same song is found on Deezer, or else on YouTube.
Previews have their own player, so the main player's state is never touched.
"""
import os
import shutil
import subprocess
import tempfile
import time

from PyQt5.QtCore import QObject, QThread, QTimer, QUrl, pyqtSignal
from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer
from PyQt5.QtWidgets import QApplication

import meta as M

LENGTH = 30_000  # ms
CLIPS = os.path.join(tempfile.gettempdir(), "stash_previews")
PLAYABLE = ("m4a", "mp3", "mp4", "aac")


def key(h):
    """What identifies a hit (search results are rebuilt, so the dict itself can't be used)."""
    return h.get("url") or f"{h.get('artist', '')} - {h.get('title', '')}"


def _same_song(a, b):
    a, b = M.norm(a), M.norm(b)
    return bool(a and b) and (a in b or b in a)


def deezer_preview(h):
    """The 30 second mp3 of a song in Deezer's catalogue, or ''."""
    if h.get("preview"):
        return h["preview"]
    if h.get("deezer_id"):
        try:
            d = M.get_json(f"https://api.deezer.com/track/{h['deezer_id']}")
            if d.get("preview"):
                return d["preview"]
        except Exception:
            pass
    artist, title = h.get("artist", ""), h.get("title", "")
    if not title:
        return ""
    for q in (f'artist:"{artist}" track:"{M.norm(title) or title}"' if artist else "", f"{artist} {title}".strip()):
        if not q:
            continue
        try:
            for hit in M.deezer(q, 6):
                if hit.get("preview") and _same_song(hit["title"], title) and \
                        (not artist or _same_song(hit["artist"], artist) or _same_song(hit["title"], f"{artist} {title}")):
                    return hit["preview"]
        except Exception:
            pass
    return ""


def _ydl_info(target):
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True, "noprogress": True,
            "format": "bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best"}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(target, download=False)
    if info and info.get("entries") is not None:  # a search
        info = next(iter(info["entries"] or []), None)
    if not info or not info.get("url"):
        raise LookupError("No playable audio for this song.")
    return info


def cut_clip(url, start_s, headers=None, hls=False):
    """30 seconds of a stream from start_s, as an mp3 in the temp folder."""
    os.makedirs(CLIPS, exist_ok=True)
    out = os.path.join(CLIPS, f"clip_{os.getpid()}_{time.time_ns()}.mp3")
    base = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    agent = (headers or {}).get("User-Agent")
    if agent:  # only that one: passing all of yt-dlp's browser headers makes some CDNs refuse
        base += ["-user_agent", agent]
    seek = ["-ss", str(start_s)]
    tail = ["-t", str(LENGTH // 1000), "-vn", "-c:a", "libmp3lame", "-q:a", "4", out]
    # Seeking before the input is quick (it jumps), but finds nothing in an HLS playlist: there, read up to it.
    tries = ([base + ["-i", url] + seek + tail] if hls else
             [base + seek + ["-i", url] + tail, base + ["-i", url] + seek + tail])
    for cmd in tries:
        r = subprocess.run(cmd, capture_output=True, timeout=120,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not r.returncode and os.path.exists(out) and os.path.getsize(out) > 20_000:
            return out
    _remove(out)
    raise RuntimeError("Couldn't make a preview of this song.")


def from_ytdlp(target, duration=0, clip=False):
    """(source, start ms, is_clip) for a YouTube / SoundCloud page or a 'ytsearch1:' query."""
    info = _ydl_info(target)
    dur = info.get("duration") or duration or 0
    start = int(dur * 0.3) if dur > 75 else 0
    proto, ext = info.get("protocol") or "", (info.get("ext") or "").lower()
    # Windows' player stalls on YouTube's own servers (it gives up after ~10 s), so those are always cut
    if not clip and ext in PLAYABLE and proto in ("http", "https") and "googlevideo." not in info["url"]:
        return info["url"], start * 1000, False
    return cut_clip(info["url"], start, info.get("http_headers"), proto.startswith("m3u8")), 0, True


def resolve(h, clip=False):
    """(source, start ms, is_clip): a URL or a file the preview player can play."""
    source = h.get("source", "")
    if source in ("YouTube", "SoundCloud") and not h.get("locked") and h.get("url"):
        return from_ytdlp(h["url"], h.get("duration", 0), clip)
    # Deezer, album / artist pages (catalogue songs), and DRM-locked SoundCloud songs
    found = deezer_preview(h)
    if found:
        return found, 0, False
    q = f"{h.get('artist', '')} {h.get('title', '')}".strip()
    if not q:
        raise LookupError("Nothing to preview.")
    return from_ytdlp("ytsearch1:" + q, h.get("duration", 0), clip)


def download_audio(target):
    """The whole song as a file the player can play (m4a / mp3), in the temp folder."""
    import yt_dlp
    os.makedirs(CLIPS, exist_ok=True)
    base = os.path.join(CLIPS, f"full_{os.getpid()}_{time.time_ns()}")
    opts = {"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True, "playlist_items": "1",
            "format": "bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best", "outtmpl": base + ".%(ext)s"}
    problem = None
    for client in (None, "android"):  # without a JavaScript runtime YouTube only answers the android client
        try:
            run = dict(opts, extractor_args={"youtube": {"player_client": [client]}}) if client else opts
            with yt_dlp.YoutubeDL(run) as ydl:
                ydl.download([target])
            break
        except Exception as e:
            problem = e
    got = [os.path.join(CLIPS, f) for f in os.listdir(CLIPS)
           if f.startswith(os.path.basename(base) + ".") and not f.endswith(".part")]
    if not got:
        raise RuntimeError(str(problem or "Couldn't get this song."))
    path = got[0]
    if os.path.splitext(path)[1].lstrip(".").lower() in PLAYABLE:
        return path
    out = base + ".mp3"  # webm / opus: Windows' player can't play those
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", path, "-vn", "-c:a", "libmp3lame",
                        "-q:a", "4", out], capture_output=True, timeout=300,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _remove(path)
    if r.returncode or not os.path.exists(out):
        raise RuntimeError("Couldn't convert this song to play it.")
    return out


def full_song(h):
    """(file, 0, True): the whole song from the start. The song's own page for YouTube / SoundCloud uploads; for
    catalogue songs and DRM-locked SoundCloud ones, the same recording found on YouTube by its length."""
    if h.get("source") in ("YouTube", "SoundCloud") and not h.get("locked") and h.get("url"):
        return download_audio(h["url"]), 0, True
    import listening
    t = listening.Track(app="Deezer", title=h.get("title", ""), artist=h.get("artist", ""), album=h.get("album", ""),
                        duration=h.get("duration", 0), playing=False)
    try:
        hits, _ = listening.find(t)
    except Exception:
        hits = []
    target = hits[0][0] if hits else "ytsearch1:" + f"{h.get('artist', '')} {h.get('title', '')} audio".strip()
    return download_audio(target), 0, True


class Resolve(QThread):
    done = pyqtSignal(int, str, int, bool, str)  # token, source, start ms, is a temp clip, problem

    def __init__(self, token, hit, clip=False, full=False):
        super().__init__()
        self.token, self.hit, self.clip, self.full = token, hit, clip, full

    def run(self):
        try:
            src, start, is_clip = full_song(self.hit) if self.full else resolve(self.hit, self.clip)
            self.done.emit(self.token, src, start, is_clip, "")
        except Exception as e:
            self.done.emit(self.token, "", 0, False, str(e) or "Couldn't play a preview of this song.")


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


class Previewer(QObject):
    """One preview at a time. state: '' (nothing), 'loading' or 'playing'; key: the hit it's for."""
    changed = pyqtSignal()
    started = pyqtSignal()  # a preview is about to make sound: the main player should pause
    failed = pyqtSignal(str, str)  # title, problem

    def __init__(self, parent=None):
        super().__init__(parent)
        self.key, self.state, self.hit, self.token = "", "", None, 0
        self.start_ms, self.seek_to, self.clip = 0, None, ""
        self.full = False  # the whole song from the start, rather than a 30 second preview
        self.volume, self.muted = 80, False
        self.threads, self.old_clips = [], []
        self.player = QMediaPlayer(self)
        self.player.setNotifyInterval(100)
        self.player.positionChanged.connect(self.on_position)
        self.player.mediaStatusChanged.connect(self.on_status)
        self.player.stateChanged.connect(self.on_state)
        self.player.error.connect(self.on_error)
        self.ticker = QTimer(self, interval=33)  # spinners and the progress ring
        self.ticker.timeout.connect(self.changed)
        self.sweeper = QTimer(self, singleShot=True, interval=1500)
        self.sweeper.timeout.connect(self.sweep)
        shutil.rmtree(CLIPS, ignore_errors=True)  # clips left by a previous run
        app = QApplication.instance()
        if app:
            app.aboutToQuit.connect(self.shutdown)

    # ---- control ---------------------------------------------------------
    def status(self, h):
        """'loading' / 'playing' if this hit is the one previewing ('loading-full' / 'playing-full' when it's the
        whole song), else ''."""
        if not self.state or key(h) != self.key:
            return ""
        return self.state + ("-full" if self.full else "")

    def progress(self):
        if self.state != "playing":
            return 0.0
        if self.full:
            total = self.player.duration() or (self.hit or {}).get("duration", 0) * 1000
            return max(0.0, min(1.0, self.player.position() / total)) if total else 0.0
        return max(0.0, min(1.0, (self.player.position() - self.start_ms) / LENGTH))

    def toggle(self, h, full=False):
        if self.state and key(h) == self.key and self.full == full:
            self.stop()
        else:
            self.play(h, full=full)

    def play(self, h, clip=False, full=False):
        self.stop(quiet=True)
        self.token += 1
        self.full = full
        self.key, self.hit, self.state = key(h), dict(h), "loading"
        job = Resolve(self.token, self.hit, clip, full)
        job.done.connect(self.on_resolved)
        job.finished.connect(lambda: self.threads.remove(job))
        self.threads.append(job)
        job.start()
        self.ticker.start()
        self.started.emit()  # quiet the main player straight away, so the click feels answered
        self.changed.emit()

    def stop(self, quiet=False):
        self.token += 1
        was = self.state
        self.key, self.state, self.seek_to = "", "", None
        self.ticker.stop()
        if self.player.state() != QMediaPlayer.StoppedState or not self.player.media().isNull():
            self.player.stop()
            self.player.setMedia(QMediaContent())
        if self.clip:
            self.old_clips.append(self.clip)
            self.clip = ""
            self.sweeper.start()  # Media Foundation lets go of a file a moment after the media is cleared
        if was and not quiet:
            self.changed.emit()

    def set_volume(self, volume, muted):
        self.volume, self.muted = volume, muted
        if self.seek_to is None:
            self.player.setVolume(volume)
        self.player.setMuted(muted)

    def sweep(self):
        for f in list(self.old_clips):
            if f != self.clip:
                _remove(f)
                if not os.path.exists(f):
                    self.old_clips.remove(f)

    def shutdown(self):
        self.token += 1
        self.state = ""
        self.ticker.stop()
        self.sweeper.stop()
        if self.player.state() != QMediaPlayer.StoppedState or not self.player.media().isNull():
            self.player.stop()
            self.player.setMedia(QMediaContent())
        for job in list(self.threads):
            job.wait(3000)
        # the clips go on the next start if the player still holds one now
        for f in self.old_clips + [self.clip]:
            if f:
                _remove(f)

    # ---- player ----------------------------------------------------------
    def on_resolved(self, token, src, start, is_clip, problem):
        if token != self.token:  # stopped, or another song was picked meanwhile
            if is_clip:
                _remove(src)
            return
        if not src:
            title = (self.hit or {}).get("title", "")
            self.stop()
            return self.failed.emit(title, problem)
        self.clip = src if is_clip else ""
        self.start_ms = start
        self.seek_to = start or None
        url = QUrl.fromLocalFile(src) if is_clip else QUrl(src)
        self.player.setMedia(QMediaContent(url))
        self.player.setMuted(self.muted)
        self.player.setVolume(0 if self.seek_to else self.volume)  # silent until it's at the good part
        self.player.play()

    def on_status(self, status):
        if not self.state:
            return
        if self.seek_to is not None and status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia,
                                                   QMediaPlayer.BufferingMedia) and self.player.isSeekable():
            at, self.seek_to = self.seek_to, None
            self.player.setPosition(at)
            self.player.setVolume(self.volume)
        elif self.seek_to is not None and status == QMediaPlayer.BufferedMedia:  # can't seek: play from the start
            self.seek_to, self.start_ms = None, 0
            self.player.setVolume(self.volume)
        if status == QMediaPlayer.EndOfMedia:
            self.stop()
        elif status == QMediaPlayer.InvalidMedia:
            self.on_error()

    def on_state(self, state):
        if state == QMediaPlayer.StoppedState and self.state == "playing":
            self.stop()  # ran out

    def on_position(self, ms):
        # 'playing' once sound is actually coming out, so the spinner covers the buffering too
        if self.state == "loading" and self.seek_to is None and ms > self.start_ms \
                and self.player.state() == QMediaPlayer.PlayingState:
            self.state = "playing"
            self.ticker.stop()  # the spinner's done; the progress ring moves with the position from here
            self.started.emit()
        if self.state == "playing":
            if not self.full and ms >= self.start_ms + LENGTH:
                self.stop()
            else:
                self.changed.emit()

    def on_error(self, *_):
        if not self.state or not self.hit:
            return
        hit, streamed = self.hit, self.player.media().canonicalUrl().scheme().startswith("http")
        source = hit.get("source", "")
        if streamed and not self.full and source in ("YouTube", "SoundCloud") and not hit.get("locked"):
            return self.play(hit, clip=True)  # the stream didn't play here: cut a clip instead
        title = hit.get("title", "")
        self.stop()
        self.failed.emit(title, "Couldn't play a preview of this song.")
