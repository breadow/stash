"""File-system side of Stash. The folders ARE the library: <Kind>/<Category>/file."""
import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

APP = Path(__file__).resolve().parent
# settings, covers and cache; kept out of OneDrive. STASH_DATA lets a test run use a scratch folder.
DATA = Path(os.environ.get("STASH_DATA") or Path(os.environ["LOCALAPPDATA"]) / "Stash")


def has_library_setting():
    try:
        return bool(json.loads((DATA / "settings.json").read_text("utf-8")).get("library"))
    except (OSError, ValueError):
        return False


def _library_folder():
    """Where the music and videos live. Change "library" in settings.json to point somewhere else."""
    try:
        chosen = json.loads((DATA / "settings.json").read_text("utf-8")).get("library")
    except (OSError, ValueError):
        chosen = None
    return Path(chosen) if chosen else Path.home() / "Music" / "Stash"


ROOT = _library_folder()
KINDS = ["Songs", "Videos", "SFX", "Images", "Files"]
UNSORTED = "Unsorted"

EXTS = {
    "Songs": {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".opus", ".aac", ".wma"},
    "Videos": {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"},
    "Images": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".psd"},
}
IGNORED = {"desktop.ini", "thumbs.db"}
AUDIO = EXTS["Songs"]
VIDEO = EXTS["Videos"]

# First match wins, so specific styles come before broad ones.
GENRE_WORDS = [
    ("Frenchcore", ["frenchcore"]),
    ("Hardtekk", ["hardtekk", "hardtek", "tekk"]),
    ("Hardstyle & Jumpstyle", ["hardstyle", "jumpstyle", "rawstyle", "hardcore"]),
    ("Nightcore & Sped Up", ["nightcore", "sped up", "sped-up", "speed up"]),
    ("Funk & Phonk", ["phonk", "funk", "montagem"]),
    ("Drum & Bass", ["drum & bass", "drum and bass", "drum n bass", "dnb", "liquicity", "jungle"]),
    ("Rap", ["hip hop", "hip-hop", "hiphop", "rap", "trap", "screw", "playboi carti",
             "ken carson", "soulja boy", "drake", "bladee", "yung lean", "lil b"]),
    ("Game OST", ["banjo", "soundtrack", "ost", "video game"]),
    ("Electronic", ["electronic", "edm", "techno", "trance", "house", "dubstep"]),
    ("Pop & Rock", ["pop", "rock", "metal", "indie", "alternative"]),
]


def guess_genre(text):
    text = text.lower()
    for genre, words in GENRE_WORDS:
        for word in words:
            # whole words only, so "rap" does not match "rapture"
            if re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text):
                return genre
    return UNSORTED


def kind_for(path):
    ext = os.path.splitext(path)[1].lower()
    return next((k for k, e in EXTS.items() if ext in e), "Files")


def clean(name):
    name = "".join(c for c in name if c not in '<>:"/\\|?*' and ord(c) > 31).strip(" .")
    if not name:
        raise ValueError("That name can't be used for a file or folder.")
    return name


def clean_path(category):
    """A folder path inside a kind, like "Gym/Warm-up", made safe part by part."""
    parts = [clean(p) for p in re.split(r"[\\/]+", category) if p.strip(" .")]
    if not parts:
        raise ValueError("That name can't be used for a folder.")
    return "/".join(parts)


@dataclass
class Item:
    path: str
    kind: str
    category: str
    mtime: float
    size: int
    linked: bool = False
    fid: str = ""
    links: int = 1

    # name and title are read for every row on every paint and every search: worked out once per path
    @property
    def name(self):
        got = self.__dict__.get("_names")
        if got is None or got[0] != self.path:
            name = os.path.splitext(os.path.basename(self.path))[0]
            got = self.__dict__["_names"] = (self.path, name,
                                             " ".join(name.replace("_KLICKAUD", "").replace("_", " ").split()))
        return got[1]

    @property
    def title(self):
        self.name
        return self.__dict__["_names"][2]


def _load(name, default):
    try:
        return json.loads((DATA / name).read_text("utf-8"))
    except (OSError, ValueError):
        return default


def _save(name, value):
    DATA.mkdir(exist_ok=True)
    tmp = DATA / (name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, DATA / name)


class Library:
    def __init__(self):
        for kind in KINDS:
            (ROOT / kind).mkdir(parents=True, exist_ok=True)
        self.settings = {"library": str(ROOT), "hotkey": "Ctrl+Alt+Space", "linked_folders": [], "volume": 50,
                         **_load("settings.json", {})}
        self.favs = set(_load("favourites.json", []))

    def save_settings(self):
        _save("settings.json", self.settings)

    _keys = {}

    @staticmethod
    def key(path):
        # asked for by every list row on every paint (is it a favourite?): remember the answer
        k = (ROOT, str(path))
        got = Library._keys.get(k)
        if got is None:
            try:
                got = Path(path).relative_to(ROOT).as_posix()
            except ValueError:
                got = str(path)
            if len(Library._keys) > 50000:
                Library._keys.clear()
            Library._keys[k] = got
        return got

    def is_fav(self, path):
        return self.key(path) in self.favs

    def toggle_fav(self, path):
        self.favs ^= {self.key(path)}
        _save("favourites.json", sorted(self.favs))

    def _rekey(self, old, new):
        if self.key(old) in self.favs:
            self.favs.discard(self.key(old))
            self.favs.add(self.key(new))
            _save("favourites.json", sorted(self.favs))

    @staticmethod
    def folder(kind, category):
        return ROOT / kind / Path(*category.split("/"))

    def categories(self, kind):
        """Every folder inside a kind, subfolders too, as paths like "Gym/Warm-up"."""
        base, out = ROOT / kind, []
        for folder, dirs, _ in os.walk(base):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            rel = Path(folder).relative_to(base)
            if rel.parts:
                out.append(rel.as_posix())
        return sorted(out, key=lambda c: [p.lower() for p in c.split("/")])

    def scan(self):
        items, seen = [], set()

        def add(path, kind, category, linked=False, dedupe=True):
            name = os.path.basename(path)
            if name.lower() in IGNORED or name.startswith((".", "~")):
                return
            try:
                st = os.stat(path)
            except OSError:
                return
            if st.st_nlink > 1:
                # A song linked into several folders shows in each of them. Loose old names in the root
                # (kept alive for After Effects projects) and outside folders still show only once.
                if dedupe and (st.st_dev, st.st_ino) in seen:
                    return
                seen.add((st.st_dev, st.st_ino))
            items.append(Item(path, kind, category, st.st_mtime, st.st_size, linked,
                              f"{st.st_ino:x}-{st.st_size}", st.st_nlink))

        for kind in KINDS:
            base = ROOT / kind
            for folder, _, files in os.walk(base):
                rel = Path(folder).relative_to(base).parts
                for f in files:
                    add(os.path.join(folder, f), kind, "/".join(rel) if rel else UNSORTED, dedupe=False)
        for entry in os.scandir(ROOT):  # loose files, e.g. from running ytmp3.py directly
            if entry.is_file() and not entry.name.lower().endswith((".py", ".bat", ".lnk")):
                add(entry.path, kind_for(entry.path), UNSORTED)
        hidden = set(self.settings.get("hidden", []))
        for base in self.settings["linked_folders"]:
            if f"link:{base}" in hidden:
                continue
            for folder, _, files in os.walk(base):
                rel = Path(folder).relative_to(base).parts
                for f in files:
                    kind = kind_for(f)
                    if kind != "Files":
                        add(os.path.join(folder, f), kind, rel[0] if rel else Path(base).name, True)
        items.sort(key=lambda i: i.mtime, reverse=True)
        return items

    @staticmethod
    def free_path(folder, filename):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        stem, ext = os.path.splitext(filename)
        target, n = folder / filename, 2
        while target.exists():
            target, n = folder / f"{stem} ({n}){ext}", n + 1
        return target

    def same_file(self, path):
        """Other names of this file in the library root (kept alive for old After Effects projects)."""
        me = os.stat(path)
        return [e.path for e in os.scandir(ROOT) if e.is_file() and e.path != str(path)
                and (os.stat(e.path).st_dev, os.stat(e.path).st_ino) == (me.st_dev, me.st_ino)]

    def move(self, path, kind, category):
        folder = self.folder(kind, clean_path(category))
        if Path(path).parent == folder:
            return path
        target = self.free_path(folder, os.path.basename(path))
        os.rename(path, target)
        self._rekey(path, target)
        return str(target)

    def rename(self, path, stem):
        src = Path(path)
        target = src.with_name(clean(stem) + src.suffix)
        if target == src:
            return path
        if target.exists() and target.name.lower() != src.name.lower():
            raise FileExistsError("Something with that name already exists there.")
        src.rename(target)
        self._rekey(path, target)
        return str(target)

    def add_copy(self, path, kind=None, category=None):
        kind = kind or kind_for(path)
        category = category or (guess_genre(os.path.basename(path)) if kind == "Songs" else UNSORTED)
        target = self.free_path(self.folder(kind, clean_path(category)), os.path.basename(path))
        shutil.copy2(path, target)
        now = time.time()
        os.utime(target, (now, now))  # show up under Recent
        return str(target)

    def link(self, path, kind, category):
        """Put the same file in another folder too: a hard link, so it takes no extra space and both stay in sync.
        Falls back to a copy when the file is on another drive. Returns (new path, linked?)."""
        folder = self.folder(kind, clean_path(category))
        folder.mkdir(parents=True, exist_ok=True)
        me = os.stat(path)
        for e in os.scandir(folder):  # already there
            if e.is_file() and (os.stat(e.path).st_dev, os.stat(e.path).st_ino) == (me.st_dev, me.st_ino):
                return e.path, True
        target = self.free_path(folder, os.path.basename(path))
        try:
            os.link(path, target)
            return str(target), True
        except OSError:
            shutil.copy2(path, target)
            return str(target), False

    def rename_folder(self, kind, category, name):
        old = self.folder(kind, category)
        new = old.with_name(clean(name))
        if new == old:
            return category
        if new.exists() and new.name.lower() != old.name.lower():
            raise FileExistsError("There's already a folder with that name there.")
        old.rename(new)
        before, after = f"{kind}/{category}/", f"{kind}/{new.relative_to(ROOT / kind).as_posix()}/"
        moved = {f for f in self.favs if f.startswith(before)}
        if moved:
            self.favs = (self.favs - moved) | {after + f[len(before):] for f in moved}
            _save("favourites.json", sorted(self.favs))
        return new.relative_to(ROOT / kind).as_posix()
