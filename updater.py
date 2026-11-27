"""Self-update from GitHub Releases.

A newer release is downloaded into %LOCALAPPDATA%\\Stash\\update\\staged while Stash runs, and copied over the
app the next time it starts, before anything else is imported. So a running copy never mixes old and new files.
A copy that is a git checkout (the one you develop in) never updates itself.
Plain standard library on purpose: this runs before PyQt is even imported.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO = "breadow/stash"  # filled in by publish.py
ASSET = "stash-app.zip"
APP = Path(__file__).resolve().parent
DATA = Path(os.environ.get("STASH_DATA") or Path(os.environ["LOCALAPPDATA"]) / "Stash")
STAGED = DATA / "update" / "staged"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FREQUENCIES = [("Off", 0), ("Every 15 minutes", 15), ("Every 30 minutes", 30), ("Every hour", 60),
               ("Every 6 hours", 360), ("Once a day", 1440)]


def current_version():
    try:
        return (APP / "VERSION").read_text("utf-8").strip()
    except OSError:
        return "0.0.0"


def parse(v):
    out = []
    for part in v.strip().lstrip("vV").split("."):
        digits = "".join(c for c in part if c.isdigit())
        out.append(int(digits or 0))
    return tuple(out + [0] * (3 - len(out)))


def is_dev_copy():
    return (APP / ".git").exists()


def enabled():
    return not is_dev_copy() and "/" in REPO and not REPO.startswith("OWNER/")


def staged_version():
    try:
        return json.loads((STAGED / "ready.json").read_text("utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return None


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Stash-updater", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def check(download=True):
    """('dev'|'off'|'latest'|'staged'|'error', version or message). Safe to call from a thread."""
    if is_dev_copy():
        return "dev", "This is your development copy, so it doesn't update itself."
    if not enabled():
        return "off", "Updates aren't set up for this copy."
    try:
        release = json.loads(_get(f"https://api.github.com/repos/{REPO}/releases/latest"))
        latest = release["tag_name"].lstrip("vV")
        have = max(parse(current_version()), parse(staged_version() or "0"))
        if parse(latest) <= have:
            return ("staged", staged_version()) if staged_version() and parse(staged_version()) > parse(current_version()) \
                else ("latest", current_version())
        if not download:
            return "available", latest
        asset = next(a for a in release.get("assets", []) if a["name"] == ASSET)
        data = _get(asset["browser_download_url"], timeout=120)
        _stage(data, latest)
        return "staged", latest
    except StopIteration:
        return "error", "The newest release has no app download attached."
    except Exception as e:  # offline, rate limited, GitHub hiccup: try again next time
        return "error", f"Couldn't check for updates ({e.__class__.__name__})."


def _stage(data, version):
    DATA.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="stash-update-", dir=DATA))
    try:
        zpath = work / ASSET
        zpath.write_bytes(data)
        out = work / "files"
        with zipfile.ZipFile(zpath) as z:
            names = z.namelist()
            if "stash.pyw" not in names:
                raise ValueError("not a Stash update")
            for name in names:
                target = (out / name).resolve()
                if out.resolve() not in target.parents:  # nothing may land outside the folder
                    raise ValueError("bad path in update")
            z.extractall(out)
        (out / "ready.json").write_text(json.dumps({"version": version}), "utf-8")
        if STAGED.exists():
            shutil.rmtree(STAGED, ignore_errors=True)
        STAGED.parent.mkdir(parents=True, exist_ok=True)
        os.replace(out, STAGED)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def apply_staged():
    """Copy a downloaded update over the app. Returns True when files changed and Stash should relaunch."""
    if is_dev_copy() or not staged_version():
        return False
    if parse(staged_version()) <= parse(current_version()):
        shutil.rmtree(STAGED, ignore_errors=True)
        return False
    old_reqs = (APP / "requirements.txt").read_bytes() if (APP / "requirements.txt").exists() else b""
    for src in STAGED.rglob("*"):
        if src.is_file() and src.name != "ready.json":
            dest = APP / src.relative_to(STAGED)
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(src, dest)
            except OSError:
                pass  # a font in use, say: the old one is fine until next time
    new_reqs = (APP / "requirements.txt").read_bytes() if (APP / "requirements.txt").exists() else b""
    if new_reqs and new_reqs != old_reqs:
        python = Path(sys.executable).with_name("python.exe")
        subprocess.run([str(python if python.exists() else sys.executable), "-m", "pip", "install", "--quiet",
                        "--disable-pip-version-check", "-r", str(APP / "requirements.txt")],
                       creationflags=NOWIN, timeout=900, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    shutil.rmtree(STAGED, ignore_errors=True)
    return True


def relaunch(extra_args=()):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    args = [a for a in sys.argv[1:] if a not in extra_args] + list(extra_args)
    subprocess.Popen([str(pythonw if pythonw.exists() else sys.executable), str(APP / "stash.pyw"), *args],
                     creationflags=NOWIN, cwd=str(APP))


NOTES = DATA / "patchnotes.json"


def release_notes():
    """([{version, date, notes}] newest first, problem). Saved each time, so they still show when offline."""
    if not ("/" in REPO and not REPO.startswith("OWNER/")):
        return [], "Patch notes aren't set up for this copy."
    try:
        data = json.loads(_get(f"https://api.github.com/repos/{REPO}/releases?per_page=20"))
        out = [{"version": r["tag_name"].lstrip("vV"), "date": (r.get("published_at") or "")[:10],
                "published": r.get("published_at") or "",  # exact UTC time, e.g. 2026-11-27T14:32:05Z
                "notes": (r.get("body") or "").strip()} for r in data if not r.get("draft")]
        DATA.mkdir(parents=True, exist_ok=True)
        NOTES.write_text(json.dumps(out), "utf-8")
        return out, ""
    except Exception:
        try:
            return json.loads(NOTES.read_text("utf-8")), "Offline, so these are the notes from last time."
        except (OSError, ValueError):
            return [], "Couldn't load the patch notes right now. Try again in a bit."
