# Stash

A Windows music and media library written in Rust. Search your library, play audio and video, organise favourites, preview tracks and export songs with effects.

## Windows 10 and 11, x64

1. Download [Stash-setup.zip](https://github.com/breadow/stash/releases/latest/download/Stash-setup.zip) and extract it.
2. Quit any running copy of Stash. Double-click **Install Stash.bat**.
3. Confirm the per-user installation. Setup offers to install FFmpeg through Windows Package Manager if needed.

The app and installer run without Python. They use FFmpeg and FFprobe. Open Stash with Ctrl+Alt+Space or use Ctrl+Alt+D to grab the current track.

## Upgrading from 1.4.3

If updates are enabled, let Stash download the update and restart it. The old updater runs a small compatibility launcher included only in stash-app.zip. It starts the native executable and redirects existing Desktop and Start menu shortcuts. If you disabled automatic updates, use the setup package above.

Your media stays where it is. Stash continues to use your existing profile and saves previous settings, favourites and metadata under %LOCALAPPDATA%\\Stash\\before-v2. Old pinned shortcuts may need re-pinning. Version 2.0.0 links to new releases in Settings. Future upgrades require running setup manually.

## Build

Use a Windows x64 Rust GNU toolchain, MinGW-w64 GCC, windres, rustfmt, FFmpeg and FFprobe. Run local-build.cmd to test, build and verify local\\Stash.exe with generated media. Run gnu.cmd test --release catalogues -- --ignored --nocapture for optional online search checks.
