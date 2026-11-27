"""
Download a single song as MP3 from YouTube, SoundCloud, or Spotify.

- Playlists / albums / mixes are ignored: only the first (or linked) track is taken.
- Spotify audio is DRM protected, so the track's title + artist are read from
  Spotify and the matching audio is fetched from YouTube instead.

Usage:
    python ytmp3.py                 # prompts for a URL
    python ytmp3.py <url> [url ...]
"""

import json
import os
import re
import shutil
import sys
import urllib.parse
import urllib.request

import yt_dlp

OUTPUT_DIR = str(__import__("library").ROOT)  # the Stash library, when run on its own
AUDIO_QUALITY = "192"

SPOTIFY_RE = re.compile(
    r"(?:open\.spotify\.com/(?:intl-[a-z-]+/)?|spotify:)(track|album|playlist)[/:]([A-Za-z0-9]+)"
)
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


# --------------------------------------------------------------------------- #
# URL handling
# --------------------------------------------------------------------------- #

def detect_source(url):
    host = urllib.parse.urlparse(url).netloc.lower()
    if url.lower().startswith("spotify:") or "spotify.com" in host:
        return "spotify"
    if "soundcloud.com" in host or "snd.sc" in host:
        return "soundcloud"
    if "youtube.com" in host or "youtu.be" in host:
        return "youtube"
    return "other"


def strip_playlist(url):
    """Drop playlist/mix/radio parameters so only the linked video is downloaded."""
    parts = urllib.parse.urlsplit(url)
    if not parts.query:
        return url
    drop = {"list", "index", "start_radio", "pp", "ab_channel"}
    kept = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query) if k not in drop]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(kept)))


# --------------------------------------------------------------------------- #
# Spotify -> "artist - title" search query
# --------------------------------------------------------------------------- #

def _http_get(url):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "identity",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read().decode("utf-8", "replace")


def _first_track(entity):
    """Pull (title, artist) out of a Spotify embed entity, first track if it's a set."""
    if not isinstance(entity, dict):
        return None

    tracks = entity.get("trackList") or entity.get("trackListItems") or []
    if entity.get("type") in ("album", "playlist") and tracks:
        entity = tracks[0]
    elif not entity.get("title") and not entity.get("name") and tracks:
        entity = tracks[0]

    title = entity.get("title") or entity.get("name")
    artist = entity.get("subtitle")
    if not artist:
        artists = entity.get("artists") or []
        artist = ", ".join(a.get("name", "") for a in artists if isinstance(a, dict)).strip(", ")
    if not title:
        return None
    return title, (artist or "")


def _find_entity(node, depth=0, fallback=None):
    """The embed payload moves around between Spotify releases, so search for it.

    A hit with an artist name wins immediately; a title-only hit is kept as a
    fallback in case nothing better turns up.
    """
    if depth > 12:
        return None, fallback

    if isinstance(node, dict):
        named = "title" in node or "name" in node
        if "trackList" in node or (named and ("subtitle" in node or "artists" in node)):
            found = _first_track(node)
            if found:
                if found[1]:
                    return found, fallback
                fallback = fallback or found
        children = node.values()
    elif isinstance(node, list):
        children = node
    else:
        return None, fallback

    for value in children:
        found, fallback = _find_entity(value, depth + 1, fallback)
        if found:
            return found, fallback
    return None, fallback


def spotify_query(url):
    """Return a 'Artist - Title' search string for a Spotify track/album/playlist URL."""
    match = SPOTIFY_RE.search(url)
    if not match:
        raise ValueError("Could not recognise that Spotify link.")
    kind, spotify_id = match.group(1), match.group(2)

    # The embed page carries the metadata as JSON and needs no API credentials.
    try:
        html = _http_get(f"https://open.spotify.com/embed/{kind}/{spotify_id}")
        best = None
        for blob in re.findall(
            r'<script[^>]*(?:id="__NEXT_DATA__"|type="application/json")[^>]*>(.*?)</script>',
            html,
            re.DOTALL,
        ):
            try:
                data = json.loads(blob)
            except json.JSONDecodeError:
                continue
            found, fallback = _find_entity(data)
            best = found or best or fallback
            if found:
                break
        if best:
            title, artist = best
            return f"{artist} - {title}".strip(" -")
    except Exception:
        pass

    # Fallback: oEmbed gives at least the title (albums/playlists give their own name).
    clean = f"https://open.spotify.com/{kind}/{spotify_id}"
    data = json.loads(_http_get(
        "https://open.spotify.com/oembed?url=" + urllib.parse.quote(clean, safe="")
    ))
    title = data.get("title")
    if not title:
        raise ValueError("Could not read the track name from Spotify.")
    return title


# --------------------------------------------------------------------------- #
# Download
# --------------------------------------------------------------------------- #

def build_opts(player_client=None):
    opts = {
        "format": "bestaudio/best",
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": AUDIO_QUALITY,
            },
            {"key": "FFmpegMetadata"},
        ],
        "outtmpl": os.path.join(OUTPUT_DIR, "%(title)s.%(ext)s"),
        # Never expand a playlist, mix or album - one song only.
        "noplaylist": True,
        "playlist_items": "1",
        "default_search": "ytsearch1",
        "windowsfilenames": True,
        "noprogress": False,
        "quiet": False,
    }
    if player_client:
        opts["extractor_args"] = {"youtube": {"player_client": [player_client]}}
    return opts


def download(raw_url):
    url = raw_url.strip()
    if not url:
        return False

    source = detect_source(url)
    target = url
    label = url

    if source == "spotify":
        print("Reading track info from Spotify...")
        query = spotify_query(url)
        print(f"  -> {query}")
        print("  Spotify audio is DRM protected; fetching the match from YouTube.")
        target = f"ytsearch1:{query} audio"
        label = query
    else:
        target = strip_playlist(url)
        if target != url:
            print("Playlist parameters stripped - downloading the linked track only.")

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    print(f"Downloading to: {OUTPUT_DIR}")

    # Without a JavaScript runtime installed, YouTube's normal clients get
    # rejected (403 / "format is not available"), so fall back to the android
    # client, which still works but tops out around 96 kbps.
    is_youtube = source in ("spotify", "youtube") or target.startswith("ytsearch")
    attempts = [None, "android"] if is_youtube else [None]

    last_error = None
    for index, client in enumerate(attempts):
        if client:
            print(f"Retrying with the '{client}' client (lower quality)...")
        try:
            with yt_dlp.YoutubeDL(build_opts(client)) as ydl:
                ydl.download([target])
            print("Done.\n")
            return True
        except Exception as error:
            last_error = error
            if index == len(attempts) - 1:
                break

    print(f"Failed ({label}): {last_error}")
    return False


def main():
    if not shutil.which("ffmpeg"):
        print("Warning: ffmpeg was not found on PATH. MP3 conversion will fail.\n")
    if not any(shutil.which(runtime) for runtime in ("deno", "node", "bun")):
        print(
            "Note: no JavaScript runtime found, so YouTube downloads fall back to a\n"
            "      lower-quality stream. Install Deno (winget install DenoLand.Deno)\n"
            "      for full-quality audio.\n"
        )

    urls = sys.argv[1:]
    if not urls:
        entered = input("Enter a YouTube / SoundCloud / Spotify URL: ").strip()
        urls = [entered] if entered else []

    if not urls:
        print("No URL given.")
        return 1

    failures = sum(0 if download(u) else 1 for u in urls)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
