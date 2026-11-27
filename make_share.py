"""Build Stash-share.zip on the Desktop: the app and an installer, nothing personal.

Settings, covers, favourites and the song list live in %LOCALAPPDATA%\\Stash, not here, so they never go in.
Only the files the app actually needs are shipped (worked out from its imports), and every one of them is checked
for personal details first (see private_problems): your Windows user name or folders, email addresses, keys/tokens,
where your music lives. If anything turns up, nothing is built.
"""
import json
import os
import re
import subprocess
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXTRA = ["VERSION", "stash.ico", "requirements.txt"]  # not Python, still needed
SHARE = ["Install Stash.bat", "install.ps1", "README.txt"]
# kept in git (the repo is public) but not shipped in the app zip
REPO_ONLY = ["README.md", ".gitignore", "publish.py", "make_share.py", "fonts/LICENSE.txt"]


def app_files():
    """stash.pyw and every module of ours it imports, directly or not. Nothing else from the folder."""
    todo, found = ["stash.pyw"], []
    while todo:
        name = todo.pop()
        if name in found:
            continue
        found.append(name)
        text = (HERE / name).read_text("utf-8")
        for mod in re.findall(r"^\s*(?:import|from)\s+([A-Za-z_]\w*)", text, re.M):
            if (HERE / f"{mod}.py").is_file() and f"{mod}.py" not in found:
                todo.append(f"{mod}.py")
    return sorted(found) + EXTRA


def fonts():
    return [f"fonts/{f.name}" for f in sorted((HERE / "fonts").iterdir()) if f.suffix.lower() == ".ttf"]


def shipped():
    """Everything that leaves this PC: the app zip, the installer zip and the public git repo."""
    return app_files() + fonts() + [f"share/{s}" for s in SHARE] + REPO_ONLY


# --------------------------------------------------------------------------- #
# Personal details guard
# --------------------------------------------------------------------------- #

def _personal_markers():
    """(what it is, text that must not appear) for this PC. The values themselves are never printed."""
    home = Path.home()
    marks = []
    user = os.environ.get("USERNAME", "")
    if len(user) >= 3:
        marks.append(("your Windows user name", user))
    marks.append(("your user folder path", str(home)))
    marks.append(("your user folder path", str(home).replace("\\", "/")))
    for var in ("LOCALAPPDATA", "APPDATA", "ONEDRIVE", "OneDriveConsumer"):
        if os.environ.get(var):
            marks.append((f"your real {var} folder", os.environ[var]))
    for cmd, what in ((["git", "config", "user.email"], "your git email"),):
        try:
            v = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True).stdout.strip()
            if v and not v.endswith("noreply.github.com"):
                marks.append((what, v))
        except OSError:
            pass
    try:  # where your music lives
        lib = json.loads((Path(os.environ["LOCALAPPDATA"]) / "Stash" / "settings.json").read_text("utf-8")).get("library")
        if lib:
            marks.append(("your library folder", lib))
    except (OSError, ValueError, KeyError):
        pass
    for f in (home / ".roblox_api_key", home / ".config" / "gh" / "hosts.yml"):
        try:  # keys kept in the user folder
            for line in f.read_text("utf-8").splitlines():
                line = line.strip().split(":")[-1].strip()
                if len(line) >= 16:
                    marks.append((f"a key from {f.name}", line))
        except OSError:
            pass
    return [(what, v) for what, v in marks if v]


SECRET_PATTERNS = [
    ("an email address", re.compile(r"[\w.+-]+@(?!users\.noreply\.github\.com)[\w-]+\.[\w.-]+")),
    ("a GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{20,}")),
    ("an API key", re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,})")),
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]
ALLOWED_EMAILS = set()  # no address of any kind belongs in what's shared


def private_problems(names, extra_text=None):
    """['file: what'] for anything personal in these files (paths relative to HERE) or in extra_text (e.g. release
    notes). Empty means safe to share."""
    marks = _personal_markers()
    problems = []
    texts = [(n, (HERE / n).read_bytes().decode("utf-8", "replace")) for n in names
             if (HERE / n).suffix.lower() not in (".ttf", ".ico")]
    if extra_text:
        texts.append(("release notes", extra_text))
    for name, text in texts:
        low = text.lower()
        for what, value in marks:
            if value.lower() in low:
                problems.append(f"{name}: contains {what}")
        for what, pattern in SECRET_PATTERNS:
            hits = [m for m in pattern.findall(text) if m.lower() not in ALLOWED_EMAILS]
            if hits:
                problems.append(f"{name}: contains {what}")
    for n in names:  # data files must never be shipped, whatever they contain
        if Path(n).name.lower() in ("settings.json", "meta.json", "favourites.json", "errors.log", "patchnotes.json",
                                    "sort_journal.json") or Path(n).suffix.lower() in (".mp3", ".m4a", ".wav", ".flac"):
            problems.append(f"{n}: is personal data")
    return sorted(set(problems))


def check_private(names, extra_text=None):
    problems = private_problems(names, extra_text)
    if problems:
        raise SystemExit("Stopped: personal details would be shared. Nothing was built or uploaded.\n  "
                         + "\n  ".join(problems)
                         + "\nRemove them (or the file) and try again.")


def build(target=None):
    target = Path(target or Path(os.environ["USERPROFILE"]) / "Desktop" / "Stash-share.zip")
    files = app_files() + fonts()
    check_private(files + [f"share/{s}" for s in SHARE])
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for name in SHARE:
            z.write(HERE / "share" / name, f"Stash/{name}")
        for name in files:
            z.write(HERE / name, f"Stash/app/{name}")
    return target


if __name__ == "__main__":
    out = build()
    print(f"{out}  ({out.stat().st_size / 1e6:.1f} MB)")
