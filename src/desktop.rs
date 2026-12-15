use crate::{network::Hit, player::command};
use eframe::egui;
use std::{
    path::Path,
    sync::mpsc::{self, Receiver},
    thread,
    time::Duration,
};
use tray_icon::{
    MouseButton, MouseButtonState, TrayIcon, TrayIconBuilder, TrayIconEvent,
    menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem},
};
use windows::{
    Media::Control::*,
    Win32::{
        System::{Com::IDataObject, Ole::*},
        UI::{Input::KeyboardAndMouse::*, Shell::*, WindowsAndMessaging::*},
    },
    core::{HSTRING, w},
};

pub fn icon() -> image::RgbaImage {
    image::load_from_memory(include_bytes!("../assets/stash.ico"))
        .unwrap()
        .into_rgba8()
}
pub fn tray() -> Option<TrayIcon> {
    let menu = Menu::new();
    for (id, title) in [
        ("show", "Open"),
        ("grab", "Download what's playing"),
        ("root", "Open library folder"),
        ("link", "Link another folder…"),
        ("settings", "Settings…"),
        ("quit", "Quit"),
    ] {
        if id == "quit" {
            menu.append(&PredefinedMenuItem::separator()).ok()?
        }
        menu.append(&MenuItem::with_id(id, title, true, None))
            .ok()?;
    }
    let img = icon();
    let icon = tray_icon::Icon::from_rgba(img.to_vec(), img.width(), img.height()).ok()?;
    TrayIconBuilder::new()
        .with_icon(icon)
        .with_tooltip("Stash  (Ctrl+Alt+Space)")
        .with_menu_on_left_click(false)
        .with_menu(Box::new(menu))
        .build()
        .ok()
}
pub fn tray_action() -> Option<String> {
    if let Ok(msg) = MenuEvent::receiver().try_recv() {
        return Some(msg.id.0);
    }
    while let Ok(e) = TrayIconEvent::receiver().try_recv() {
        if matches!(
            e,
            TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            }
        ) {
            return Some("show".into());
        }
    }
    None
}
pub fn already_running() -> bool {
    unsafe {
        if let Ok(wnd) = FindWindowW(None, w!("Stash · Music Library")) {
            let _ = ShowWindow(wnd, SW_RESTORE);
            let _ = SetForegroundWindow(wnd);
            true
        } else {
            false
        }
    }
}
pub fn reveal(path: &Path) {
    let _ = command("explorer.exe")
        .arg(format!("/select,{}", path.display()))
        .spawn();
}
pub fn open(path: &Path) {
    unsafe {
        let _ = ShellExecuteW(
            None,
            w!("open"),
            &HSTRING::from(path.as_os_str()),
            None,
            None,
            SW_SHOW,
        );
    }
}
pub fn startup(on: bool) -> std::io::Result<()> {
    let mut reg = command("reg.exe");
    reg.arg(if on { "add" } else { "delete" }).args([
        r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run",
        "/v",
        "Stash",
        "/f",
    ]);
    if on {
        reg.args([
            "/t",
            "REG_SZ",
            "/d",
            &format!("\"{}\" --hidden", std::env::current_exe()?.display()),
        ]);
    }
    if !reg.output()?.status.success() {
        return Err(std::io::Error::other("Could not update Start with Windows"));
    }
    Ok(())
}
pub fn transfer(paths: &[String], drag: bool) -> windows::core::Result<()> {
    unsafe {
        let ids: Vec<_> = paths
            .iter()
            .map(|s| ILCreateFromPathW(&HSTRING::from(s.as_str())).cast_const())
            .filter(|p| !p.is_null())
            .collect();
        if ids.is_empty() {
            return Ok(());
        }
        let items = SHCreateShellItemArrayFromIDLists(&ids);
        for ptr in ids {
            ILFree(Some(ptr))
        }
        let data: IDataObject = items?.BindToHandler(None, &BHID_DataObject)?;
        if drag {
            SHDoDragDrop(None, &data, None, DROPEFFECT_COPY | DROPEFFECT_LINK)?;
        } else {
            OleSetClipboard(&data)?;
        }
        Ok(())
    }
}
fn key(text: &str) -> Option<(HOT_KEY_MODIFIERS, u32)> {
    let mut mods = MOD_NOREPEAT;
    let mut key = None;
    for part in text.to_ascii_lowercase().replace(' ', "").split('+') {
        match part {
            "ctrl" => mods |= MOD_CONTROL,
            "shift" => mods |= MOD_SHIFT,
            "alt" => mods |= MOD_ALT,
            "win" => mods |= MOD_WIN,
            "space" => key = Some(32),
            s if s.len() == 1 && s.as_bytes()[0].is_ascii_alphanumeric() => {
                key = Some(s.as_bytes()[0].to_ascii_uppercase() as u32)
            }
            s if s.starts_with('f') => {
                if let Ok(n @ 1..=24) = s[1..].parse::<u32>() {
                    key = Some(0x6f + n)
                }
            }
            _ => return None,
        }
    }
    if mods == MOD_NOREPEAT {
        return None;
    }
    Some((mods, key?))
}
pub fn hotkeys(ctx: egui::Context, hot: String, grab: String) -> Receiver<String> {
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || unsafe {
        for (id, s) in [(1, hot), (2, grab)] {
            if !key(&s).is_some_and(|(m, k)| RegisterHotKey(None, id, m, k).is_ok()) {
                let _ = tx.send(format!(
                    "{s} is unavailable. Check for another running copy."
                ));
            }
        }
        let mut msg = MSG::default();
        while GetMessageW(&mut msg, None, 0, 0).0 > 0 {
            if msg.message == WM_HOTKEY {
                if tx
                    .send(if msg.wParam.0 == 1 {
                        "show".into()
                    } else {
                        "grab".into()
                    })
                    .is_err()
                {
                    break;
                }
                ctx.request_repaint()
            }
        }
    });
    rx
}
#[derive(Clone)]
pub struct Remote {
    pub session: GlobalSystemMediaTransportControlsSession,
    pub hit: Hit,
    pub app: String,
    pub playing: bool,
    pub at: f64,
}
impl Remote {
    pub fn control(&self, action: &'static str, pos: f64) {
        let s = self.session.clone();
        thread::spawn(move || {
            let op = match action {
                "pause" => s.TryPauseAsync(),
                "prev" => s.TrySkipPreviousAsync(),
                "next" => s.TrySkipNextAsync(),
                "seek" => s.TryChangePlaybackPositionAsync((pos * 1e7) as i64),
                _ => s.TryTogglePlayPauseAsync(),
            };
            if let Ok(op) = op {
                let _ = op.get();
            }
        });
    }
}
fn get_remote(s: GlobalSystemMediaTransportControlsSession) -> windows::core::Result<Remote> {
    let info = s.TryGetMediaPropertiesAsync()?.get()?;
    let line = s.GetTimelineProperties()?;
    let app = s.SourceAppUserModelId()?.to_string();
    let lower = app.to_lowercase();
    let app = [
        "Spotify", "Chrome", "Edge", "Firefox", "Brave", "Opera", "VLC", "Tidal", "Deezer",
        "Vivaldi",
    ]
    .into_iter()
    .find(|v| lower.contains(&v.to_lowercase()))
    .map(str::to_owned)
    .unwrap_or(app);
    let hit = Hit {
        title: info.Title()?.to_string(),
        artist: info.Artist()?.to_string(),
        album: info.AlbumTitle()?.to_string(),
        length: line.EndTime()?.Duration as f64 / 1e7,
        source: app.clone(),
        ..Default::default()
    };
    let playing = s.GetPlaybackInfo()?.PlaybackStatus()?
        == GlobalSystemMediaTransportControlsSessionPlaybackStatus::Playing;
    Ok(Remote {
        session: s,
        hit,
        app,
        playing,
        at: line.Position()?.Duration as f64 / 1e7,
    })
}
pub fn sessions(ctx: egui::Context) -> Receiver<Vec<Remote>> {
    let (tx, rx) = mpsc::sync_channel(1);
    thread::spawn(move || {
        let Ok(manager) =
            GlobalSystemMediaTransportControlsSessionManager::RequestAsync().and_then(|r| r.get())
        else {
            return;
        };
        loop {
            let mut tracks = vec![];
            if let Ok(all) = manager.GetSessions() {
                for i in 0..all.Size().unwrap_or(0) {
                    if let Ok(t) = all.GetAt(i).and_then(get_remote)
                        && !t.hit.title.is_empty()
                    {
                        tracks.push(t)
                    }
                }
            }
            tracks.sort_by_key(|t| !t.playing);
            if tx.send(tracks).is_err() {
                break;
            }
            ctx.request_repaint();
            thread::sleep(Duration::from_millis(950));
        }
    });
    rx
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn hotkey() {
        assert_eq!(key("Ctrl+Alt+Space").unwrap().1, 32);
        assert_eq!(key("Shift+F12").unwrap().1, 123);
        assert!(key("D").is_none())
    }
}
