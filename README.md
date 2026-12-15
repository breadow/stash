# Stash

A Windows music and media library written in Rust. Search your library, play audio and video, organise favourites, preview tracks and export songs with effects.

## Windows 10 and 11, x64

1. Download [Stash-setup.zip](https://github.com/breadow/stash/releases/latest/download/Stash-setup.zip) and extract it.
2. Quit any running copy of Stash. Double-click **Install Stash.bat**.
3. Confirm the per-user installation. Setup offers to install FFmpeg through Windows Package Manager if needed.

The app and installer run without Python. They use FFmpeg and FFprobe. Open Stash with Ctrl+Alt+Space or use Ctrl+Alt+D to grab the current track.

## Upgrading from 1.4.3

If updates are enabled, let Stash download the update and restart it. The old updater runs a small compatibility launcher included only in stash-app.zip. It starts the native executable and redirects existing Desktop and Start menu shortcuts. If you disabled automatic updates, use the setup package above.

Your media stays where it is. Stash continues to use your existing profile and saves previous settings, favourites and metadata under %LOCALAPPDATA%\\Stash\\before-v2. Old pinned shortcuts may need re-pinning.

## Automatic updates

If you have **2.0.0**, run the setup above once. That version cannot download its own replacement. If asked, choose Yes to enable hourly updates.

Starting with 2.0.1, installed copies check GitHub on launch and then hourly by default. Change the interval or turn checks off in **Settings → Updates**. **Check now** works even when scheduled checks are off. Stash downloads the native executable in the background and checks its size and SHA-256 against GitHub's release metadata. Use **Restart now** or choose **Quit** in the tray to install. Closing the window to the tray keeps Stash running.

For maintainers, every stable release must include the Windows x64 binary as **Stash.exe**, alongside **Stash-setup.zip** for new installations and **stash-app.zip** for 1.x upgrades. Keep the native update entry point compatible with the previous version. Development copies under a Git checkout skip update checks.

## Build

Use a Windows x64 Rust GNU toolchain, MinGW-w64 GCC, windres, rustfmt, FFmpeg and FFprobe. Run local-build.cmd to test, build and verify local\\Stash.exe with generated media. Run gnu.cmd test --release catalogues -- --ignored --nocapture for optional online search checks.
