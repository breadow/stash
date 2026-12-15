#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod app;
mod audio;
mod desktop;
mod dialogs;
mod events;
mod install;
mod library;
mod media;
mod network;
mod paint;
mod player;
mod profile;
mod skin;
mod sources;
mod update;
mod view;
mod window;

use eframe::egui;
use std::{fs, path::PathBuf};
fn main() -> eframe::Result<()> {
    let test = std::env::args().any(|a| a == "--verify");
    unsafe {
        let _ = windows::Win32::System::Ole::OleInitialize(None);
    }
    if std::env::args().nth(1).as_deref() == Some("--finish-update") {
        if let Err(e) = update::finish() {
            update::error(&e.to_string());
        }
        return Ok(());
    }
    if !test && std::env::args().any(|a| a == "--install") {
        if let Err(e) = install::install() {
            rfd::MessageDialog::new()
                .set_title("Stash setup")
                .set_description(format!(
                    "Could not finish installation. Quit Stash and try again. {e}"
                ))
                .show();
        }
        return Ok(());
    }
    let migrate = !test && std::env::args().any(|a| a == "--migrate");
    if !test && !install::media_ready() {
        rfd::MessageDialog::new().set_title("Stash").set_description("Stash needs FFmpeg and FFprobe to play and inspect media. Install FFmpeg, or place both executables next to Stash.exe.").show();
        return Ok(());
    }
    let hidden = !test && std::env::args().any(|a| a == "--hidden");
    if !test && desktop::already_running() {
        return Ok(());
    }
    let dir = if test {
        std::env::current_dir().unwrap().join("target/verify")
    } else {
        PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap()).join("Stash")
    };
    fs::create_dir_all(&dir).unwrap();
    let mut s = profile::Settings::default();
    if test {
        let _ = fs::remove_file(dir.join("passed.txt"));
        s.library = dir.join("Music");
        for (index, file) in [
            "Pop/Amber_Sun.wav",
            "House/Signal_KLICKAUD.wav",
            "House/Night/Winter.wav",
        ]
        .iter()
        .enumerate()
        {
            let path = s.library.join("Songs").join(file);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            let status = player::command("ffmpeg")
                .args([
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=8000:cl=mono",
                    "-t",
                    "1",
                ])
                .arg(&path)
                .status()
                .unwrap();
            assert!(status.success());
            fs::File::options()
                .write(true)
                .open(path)
                .unwrap()
                .set_modified(
                    std::time::UNIX_EPOCH
                        + std::time::Duration::from_secs(1700000000 + index as u64),
                )
                .unwrap();
        }
        let clip = dir.join("test.mp4");
        assert!(
            player::command("ffmpeg")
                .args([
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=320x180:rate=24:duration=3",
                    "-c:v",
                    "libx264",
                    "-an"
                ])
                .arg(clip)
                .status()
                .unwrap()
                .success()
        );
        s.muted = true;
        s.pause_others = false;
        profile::save(&dir.join("settings.json"), &s).unwrap();
        profile::save(
            &dir.join("favourites.json"),
            &["Songs/House/Night/Winter.wav"],
        )
        .unwrap();
        profile::save(&dir.join("meta.json"), &serde_json::json!({})).unwrap();
    } else if !dir.join("settings.json").exists() {
        let result=rfd::MessageDialog::new().set_title("Welcome to Stash").set_description("Where should Stash keep your stuff?\n\nStash keeps your songs, videos, sound effects, images and files in one folder. You can also choose an existing library.").set_buttons(rfd::MessageButtons::YesNoCancelCustom(format!("Use {}",s.library.display()),"Choose a folder…".into(),"Cancel".into())).show();
        match result {
            rfd::MessageDialogResult::Custom(v) if v.starts_with("Choose") => {
                let Some(path) = rfd::FileDialog::new().pick_folder() else {
                    return Ok(());
                };
                s.library = path;
            }
            rfd::MessageDialogResult::Custom(v) if v.starts_with("Use") => {}
            rfd::MessageDialogResult::Yes => {}
            rfd::MessageDialogResult::No => {
                let Some(path) = rfd::FileDialog::new().pick_folder() else {
                    return Ok(());
                };
                s.library = path;
            }
            _ => return Ok(()),
        }
        if let Err(e) = profile::save(&dir.join("settings.json"), &s) {
            rfd::MessageDialog::new()
                .set_description(e.to_string())
                .show();
            return Ok(());
        }
    }
    if !test && let Err(e) = install::backup_profile(&dir) {
        rfd::MessageDialog::new()
            .set_title("Stash")
            .set_description(format!("Couldn't back up your settings. {e}"))
            .show();
        return Ok(());
    }
    let mut profile = match profile::Profile::open(dir) {
        Ok(p) => p,
        Err(e) => {
            rfd::MessageDialog::new()
                .set_title("Stash")
                .set_description(format!("Couldn't open this profile. {e}"))
                .show();
            return Ok(());
        }
    };
    if !test {
        profile.settings.startup = install::has_startup();
        if profile.settings.update_minutes==0&&std::env::args().any(|a|a=="--from-setup")&&rfd::MessageDialog::new().set_title("Stash updates").set_description("Automatic updates are off. Check hourly and install verified updates when you quit Stash?").set_buttons(rfd::MessageButtons::YesNo).show()==rfd::MessageDialogResult::Yes{
        profile.settings.update_minutes=60;profile.dirty=true;
        }
        if migrate && let Ok(exe) = std::env::current_exe() {
            if let Err(e) = install::link_app(&exe, true) {
                rfd::MessageDialog::new()
                    .set_description(format!(
                        "Stash was upgraded, but a shortcut could not be updated. {e}"
                    ))
                    .show();
            }
            if profile.settings.startup {
                let _ = desktop::startup(true);
            }
        }
    }
    let icon = desktop::icon();
    let icon = egui::IconData {
        width: icon.width(),
        height: icon.height(),
        rgba: icon.into_raw(),
    };
    let title = if test {
        "Stash test"
    } else {
        "Stash · Music Library"
    };
    let viewport = egui::ViewportBuilder::default()
        .with_title(title)
        .with_icon(icon)
        .with_inner_size([1380., 820.])
        .with_min_inner_size([1120., 660.])
        .with_drag_and_drop(true);
    let options = eframe::NativeOptions {
        viewport,
        persist_window: false,
        ..Default::default()
    };

    eframe::run_native(
        title,
        options,
        Box::new(move |cc| Ok(Box::new(app::App::new(&cc.egui_ctx, profile, test, hidden)))),
    )
}
