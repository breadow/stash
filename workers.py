"""Background jobs: scanning, thumbnails, waveforms, downloads, file copies."""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from PyQt5.QtCore import QObject, QRunnable, QThread, pyqtSignal

import library as L
import meta as M

NOWIN = subprocess.CREATE_NO_WINDOW
CACHE = L.DATA / "cache"


def cache_file(path, ext):
    st = os.stat(path)
    digest = hashlib.sha1(f"{path}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8")).hexdigest()
    CACHE.mkdir(parents=True, exist_ok=True)
    return CACHE / (digest + ext)


class ScanThread(QThread):
    done = pyqtSignal(list)

    def __init__(self, lib):
        super().__init__()
        self.lib = lib

    def run(self):
        self.done.emit(self.lib.scan())


class CopyThread(QThread):
    """Adds files without freezing the window (clips can be gigabytes)."""
    progress = pyqtSignal(str)
    result = pyqtSignal(int, str)

    def __init__(self, lib, jobs):
        super().__init__()
        self.lib, self.jobs = lib, jobs

    def run(self):
        n, problem = 0, ""
        for path, kind, category in self.jobs:
            self.progress.emit(f"Adding {os.path.basename(path)}")
            try:
                self.lib.add_copy(path, kind, category)
                n += 1
            except Exception as e:
                problem = str(e)
        self.result.emit(n, problem)


class Signals(QObject):
    thumb = pyqtSignal(str, str)
    wave = pyqtSignal(str, object, object)
    fx = pyqtSignal(int, str, str, str)  # token, song, rendered file, problem
    exported = pyqtSignal(str, str)  # saved file, problem
    replaced = pyqtSignal(str, str, str)  # song, rendered replacement, problem


class ThumbJob(QRunnable):
    def __init__(self, path, signals):
        super().__init__()
        self.path, self.signals = path, signals

    def run(self):
        out = ""
        try:
            target = cache_file(self.path, ".l.jpg")
            if not target.exists():
                vf = "scale=384:216:force_original_aspect_ratio=increase,crop=384:216"
                video = os.path.splitext(self.path)[1].lower() in L.VIDEO
                for seek in ([["-ss", "1"], []] if video else [[]]):
                    subprocess.run(["ffmpeg", "-v", "error", "-y", *seek, "-i", self.path, "-frames:v", "1",
                                    "-vf", vf, str(target)], creationflags=NOWIN, timeout=20,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    if target.exists():
                        break
            out = str(target) if target.exists() else ""
        except Exception:
            pass
        self.signals.thumb.emit(self.path, out)


class WaveJob(QRunnable):
    """Waveform plus a 30-per-second loudness track for five frequency bands (bass first)."""
    POINTS, RATE, FPS, WINDOW = 700, 8000, 30, 512
    EDGES = (30, 130, 320, 800, 1800, 3900)

    def __init__(self, path, signals):
        super().__init__()
        self.path, self.signals = path, signals

    def analyse(self):
        import numpy as np
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", self.path, "-vn", "-ac", "1", "-ar", str(self.RATE),
                              "-f", "s16le", "-"], creationflags=NOWIN, timeout=120, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
        pcm = np.frombuffer(raw[: len(raw) // 2 * 2], dtype=np.int16)
        if not len(pcm):
            return b"", b""
        # RMS, not peak: loud masters peak everywhere, which would hide the drops
        cuts = np.linspace(0, len(pcm), self.POINTS + 1).astype(int)
        rms = np.array([np.sqrt(np.mean(np.square(pcm[a:max(a + 1, b)].astype(np.float32))))
                        for a, b in zip(cuts[:-1], cuts[1:])])
        peaks = (255 * rms / (rms.max() or 1)).astype(np.uint8)
        frames = max(1, len(pcm) * self.FPS // self.RATE)
        starts = (np.arange(frames) * self.RATE // self.FPS)
        padded = np.concatenate([pcm, np.zeros(self.WINDOW, np.int16)])
        hann = np.hanning(self.WINDOW).astype(np.float32)
        hz = np.fft.rfftfreq(self.WINDOW, 1 / self.RATE)
        masks = [(hz >= a) & (hz < b) for a, b in zip(self.EDGES[:-1], self.EDGES[1:])]
        out = np.zeros((frames, 5), np.float32)
        for at in range(0, frames, 2000):  # in chunks, so long videos stay light on memory
            s = starts[at:at + 2000]
            block = padded[s[:, None] + np.arange(self.WINDOW)].astype(np.float32) * hann
            mag = np.abs(np.fft.rfft(block, axis=1))
            for n, m in enumerate(masks):
                out[at:at + 2000, n] = mag[:, m].mean(axis=1)
        low, high = np.percentile(out, 20, axis=0), np.percentile(out, 97, axis=0)
        out = np.clip((out - low) / np.maximum(high - low, 1), 0, 1) ** 0.8
        return peaks.tobytes(), (255 * out).astype(np.uint8).tobytes()

    def run(self):
        peaks = bands = b""
        try:
            target = cache_file(self.path, ".beat")
            if target.exists():
                data = target.read_bytes()
            else:
                p, b = self.analyse()
                data = p + b
                if data:
                    target.write_bytes(data)
            peaks, bands = data[:self.POINTS], data[self.POINTS:]
        except Exception:
            pass
        self.signals.wave.emit(self.path, peaks, bands)


class _Log:
    def debug(self, m):
        pass
    info = warning = error = debug


class Download(QThread):
    progress = pyqtSignal(str)
    finished_ok = pyqtSignal(str, dict)
    failed = pyqtSignal(str)

    def __init__(self, url, want_video, category, lib):
        super().__init__()
        self.url, self.want_video, self.category, self.lib = url.strip(), want_video, category, lib
        self.hint, self.nice_name, self.extra, self.expect = "", "", {}, 0

    def _opts(self, tmp, client):
        opts = {
            "outtmpl": os.path.join(tmp, "%(title).150B.%(ext)s"), "noplaylist": True, "playlist_items": "1",
            "windowsfilenames": True, "quiet": True, "no_warnings": True, "noprogress": True,
            "logger": _Log(), "progress_hooks": [self._hook], "updatetime": False,
        }
        if self.want_video:
            # H.264 + AAC first: After Effects and the built-in preview both read it
            opts.update({"format": "bv*[vcodec^=avc1][height<=1080]+ba[ext=m4a]/b[ext=mp4][height<=1080]/"
                                   "bv*[height<=1080]+ba/b",
                         "merge_output_format": "mp4"})
        else:
            opts.update({"format": "bestaudio/best", "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"},
                {"key": "FFmpegMetadata"}]})
        if client:
            opts["extractor_args"] = {"youtube": {"player_client": [client]}}
        return opts

    def _hook(self, d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                self.progress.emit(f"Downloading {100 * d['downloaded_bytes'] / total:.0f}%")
        elif d.get("status") == "finished":
            self.progress.emit("Converting")

    def fetch(self):
        """Download into the library. Returns (path, details) or raises."""
        tmp = tempfile.mkdtemp(prefix="stash_")
        try:
            import yt_dlp
            import ytmp3_core as core
            source, query = core.detect_source(self.url), ""
            if source == "spotify":
                self.progress.emit("Reading Spotify track")
                query = core.spotify_query(self.url)
                target = f"ytsearch1:{query} audio"
            else:
                target = core.strip_playlist(self.url)
            self.progress.emit("Starting download")
            info, error = None, None
            for client in ([None, "android"] if source in ("spotify", "youtube") else [None]):
                try:
                    with yt_dlp.YoutubeDL(self._opts(tmp, client)) as ydl:
                        info = ydl.extract_info(target, download=True)
                    error = None
                    break
                except Exception as e:
                    error = e
            if error and source == "soundcloud" and "drm" in str(error).lower():
                # SoundCloud only streams this track encrypted, so get the same song from YouTube instead
                self.progress.emit("SoundCloud track is DRM locked, finding it on YouTube")
                link = M.lookup_link(self.url)
                query = f"{link['artist']} - {link['title']}".strip(" -")
                if not query:
                    raise error
                source, error = "youtube_match", None
                for client in (None, "android"):
                    try:
                        with yt_dlp.YoutubeDL(self._opts(tmp, client)) as ydl:
                            info = ydl.extract_info(f"ytsearch1:{query} audio", download=True)
                        error = None
                        break
                    except Exception as e:
                        error = e
            if error:
                raise error
            wanted = L.VIDEO if self.want_video else {".mp3"}
            files = [p for p in Path(tmp).iterdir() if p.suffix.lower() in wanted]
            if not files:
                raise RuntimeError("Nothing was downloaded.")
            made = max(files, key=lambda p: p.stat().st_size)
            if self.expect:
                from mutagen import File
                got = getattr(getattr(File(str(made)), "info", None), "length", 0)
                if abs(got - self.expect) > 10:  # e.g. a 30-second preview
                    raise RuntimeError(f"The upload was only {int(got)} seconds long." if got < self.expect
                                       else "The upload was a different length.")
            if info and info.get("entries"):
                info = next(iter(info["entries"]), {})
            info = info or {}
            kind, category = ("Videos" if self.want_video else "Songs"), self.category
            if not category:
                words = [info.get("genre") or "", " ".join(info.get("genres") or []), query, self.hint,
                         info.get("title") or "", info.get("artist") or "", info.get("uploader") or "",
                         " | ".join((info.get("tags") or [])[:8])]
                category = L.UNSORTED if self.want_video else L.guess_genre(" | ".join(words))
            final = self.lib.free_path(L.ROOT / kind / category, (L.clean(self.nice_name)[:150] + made.suffix) if self.nice_name else made.name)
            shutil.move(str(made), final)
            now = time.time()
            os.utime(final, (now, now))
            extra = dict(self.extra)
            if extra and self.url:
                extra["url"] = self.url
            if not self.want_video and source in ("spotify", "youtube_match"):
                artist, _, title = query.partition(" - ")
                extra = {"url": self.url, "artist": artist if title else "", "title": title or artist}
                try:
                    extra["art"] = M.save_art(M.art_for_url(self.url))
                except Exception:
                    pass
            return str(final), extra
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def run(self):
        try:
            self.finished_ok.emit(*self.fetch())
        except Exception as e:
            msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR:", "").strip()
            self.failed.emit(msg.splitlines()[0][:220] if msg else type(e).__name__)
