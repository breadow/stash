"""Publish a new Stash version to GitHub. Copies that have the auto-update switched on pick it up by themselves.

    python publish.py                     bump 1.0.0 -> 1.0.1
    python publish.py minor               1.0.1 -> 1.1.0
    python publish.py 2.0.0 "What's new"  exact version, with release notes

Needs the GitHub CLI (gh), logged in once with:  gh auth login
"""
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import make_share

HERE = Path(__file__).resolve().parent
DIST = HERE / "dist"


def run(*cmd, capture=False):
    r = subprocess.run(cmd, cwd=HERE, text=True, capture_output=capture)
    if r.returncode:
        sys.exit(f"Failed: {' '.join(cmd)}\n{(r.stderr or '').strip()}")
    return (r.stdout or "").strip()


def bump(version, how):
    major, minor, patch = (int(x) for x in version.split("."))
    if re.fullmatch(r"\d+\.\d+\.\d+", how):
        return how
    return {"major": f"{major + 1}.0.0", "minor": f"{major}.{minor + 1}.0"}.get(how, f"{major}.{minor}.{patch + 1}")


def main():
    if not shutil.which("gh"):
        sys.exit("Install the GitHub CLI first:  winget install GitHub.cli   then:  gh auth login")
    how = sys.argv[1] if len(sys.argv) > 1 else "patch"
    notes = sys.argv[2] if len(sys.argv) > 2 else ""
    repo = json.loads(run("gh", "repo", "view", "--json", "nameWithOwner", capture=True))["nameWithOwner"]

    # point the updater at this repo
    up = HERE / "updater.py"
    text = up.read_text("utf-8")
    up.write_text(re.sub(r'^REPO = ".*?"', f'REPO = "{repo}"', text, count=1, flags=re.M), "utf-8")

    old = (HERE / "VERSION").read_text("utf-8").strip()
    new = bump(old, how)
    (HERE / "VERSION").write_text(new + "\n", "utf-8")

    DIST.mkdir(exist_ok=True)
    for f in DIST.glob("*.zip"):
        f.unlink()
    app_zip = DIST / "stash-app.zip"
    with zipfile.ZipFile(app_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for name in make_share.APP_FILES:
            z.write(HERE / name, name)
        for font in sorted((HERE / "fonts").iterdir()):
            z.write(font, f"fonts/{font.name}")
    setup_zip = make_share.build(DIST / "Stash-setup.zip")

    run("git", "add", "-A")
    if run("git", "status", "--porcelain", capture=True):
        run("git", "commit", "-q", "-m", f"Stash {new}")
    run("git", "push", "-q", "origin", "HEAD")
    run("gh", "release", "create", f"v{new}", str(app_zip), str(setup_zip), "--title", f"Stash {new}",
        "--notes", notes or f"Stash {new}. Installed copies update themselves; new people download Stash-setup.zip.")
    print(f"Published Stash {new}:  https://github.com/{repo}/releases/latest")


if __name__ == "__main__":
    main()
