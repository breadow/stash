"""Build Stash-share.zip on the Desktop: the app and an installer, nothing personal.

Settings, covers, favourites and the song list live in %LOCALAPPDATA%\\Stash, not here, so they never go in.
"""
import os
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP_FILES = ["stash.pyw", "ui.py", "library.py", "meta.py", "workers.py", "listening.py", "fx.py", "updater.py", "VERSION",
             "ytmp3_core.py", "stash.ico", "requirements.txt"]
SHARE = ["Install Stash.bat", "install.ps1", "README.txt"]


def build(target=None):
    target = Path(target or Path(os.environ["USERPROFILE"]) / "Desktop" / "Stash-share.zip")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for name in SHARE:
            z.write(HERE / "share" / name, f"Stash/{name}")
        for name in APP_FILES:
            z.write(HERE / name, f"Stash/app/{name}")
        for font in sorted((HERE / "fonts").iterdir()):
            z.write(font, f"Stash/app/fonts/{font.name}")
    return target


if __name__ == "__main__":
    out = build()
    print(f"{out}  ({out.stat().st_size / 1e6:.1f} MB)")
