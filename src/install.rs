use std::{
    env, fs, io,
    path::{Path, PathBuf},
};
use windows::{
    Win32::{
        System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance, CoTaskMemFree, IPersistFile},
        UI::Shell::{
            FOLDERID_Desktop, FOLDERID_Programs, IShellLinkW, KF_FLAG_DEFAULT,
            SHGetKnownFolderPath, ShellLink,
        },
    },
    core::{HSTRING, Interface},
};
type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
pub fn media_ready() -> bool {
    ["ffmpeg", "ffprobe"].iter().all(|name| {
        crate::player::command(name)
            .arg("-version")
            .output()
            .is_ok_and(|o| o.status.success())
    })
}
fn shortcut(exe: &Path, link: &Path) -> Result<()> {
    unsafe {
        let obj: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER)?;
        obj.SetPath(&HSTRING::from(exe.as_os_str()))?;
        obj.SetWorkingDirectory(&HSTRING::from(exe.parent().unwrap().as_os_str()))?;
        obj.SetIconLocation(&HSTRING::from(exe.as_os_str()), 0)?;
        let file: IPersistFile = obj.cast()?;
        file.Save(&HSTRING::from(link.as_os_str()), true)?;
    }
    Ok(())
}
pub fn has_startup() -> bool {
    crate::player::command("reg.exe")
        .args([
            "query",
            r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run",
            "/v",
            "Stash",
        ])
        .output()
        .is_ok_and(|r| r.status.success())
}
pub fn link_app(exe: &Path, migrating: bool) -> Result<()> {
    for id in [FOLDERID_Programs, FOLDERID_Desktop] {
        let dir = unsafe {
            let raw = SHGetKnownFolderPath(&id, KF_FLAG_DEFAULT, None)?;
            let path = raw.to_string();
            CoTaskMemFree(Some(raw.0.cast()));
            PathBuf::from(path?)
        };
        let link = dir.join("Stash.lnk");
        if !migrating || link.exists() {
            shortcut(exe, &link)?;
        }
    }
    Ok(())
}
pub(crate) fn copy_app(src: &Path, dir: &Path) -> Result<PathBuf> {
    fs::create_dir_all(dir)?;
    let exe = dir.join("Stash.exe");
    if exe.is_file() && src.canonicalize()? == exe.canonicalize()? {
        return Ok(exe);
    }
    let mut tmp = tempfile::NamedTempFile::new_in(dir)?;
    io::copy(&mut fs::File::open(src)?, &mut tmp)?;
    tmp.as_file().sync_all()?;
    tmp.persist(&exe)?;
    Ok(exe)
}
pub fn install() -> Result<()> {
    use rfd::{MessageButtons, MessageDialog, MessageDialogResult};
    let ready = media_ready();
    let message = if ready {
        "Install Stash for your Windows account and create Desktop and Start menu shortcuts? Quit any running copy first."
    } else {
        "Stash requires FFmpeg. Install Gyan.FFmpeg with Windows Package Manager, accept its package and source agreements, then install Stash for this account?"
    };
    if MessageDialog::new()
        .set_title(concat!("Install Stash ", env!("CARGO_PKG_VERSION")))
        .set_description(message)
        .set_buttons(MessageButtons::YesNo)
        .show()
        != MessageDialogResult::Yes
    {
        return Ok(());
    }
    if !ready {
        crate::player::command("winget.exe")
            .args([
                "install",
                "--id",
                "Gyan.FFmpeg",
                "-e",
                "--scope",
                "user",
                "--silent",
                "--accept-package-agreements",
                "--accept-source-agreements",
                "--disable-interactivity",
            ])
            .status()?;
        if !media_ready() {
            return Err("Install FFmpeg and FFprobe, then try again.".into());
        }
    }
    let dir = PathBuf::from(env::var_os("LOCALAPPDATA").ok_or("Missing LocalAppData")?)
        .join("Programs/Stash");
    let exe = copy_app(&env::current_exe()?, &dir)?;
    link_app(&exe, false)?;
    std::process::Command::new(&exe)
        .current_dir(dir)
        .arg("--migrate")
        .arg("--from-setup")
        .spawn()?;
    Ok(())
}
pub fn backup_profile(dir: &Path) -> io::Result<()> {
    let dest = dir.join("before-v2");
    if dest.exists() || !dir.join("settings.json").exists() {
        return Ok(());
    }
    let tmp = tempfile::tempdir_in(dir)?;
    for file in ["settings.json", "meta.json", "favourites.json"] {
        if dir.join(file).is_file() {
            fs::copy(dir.join(file), tmp.path().join(file))?;
        }
    }
    fs::rename(tmp.path(), dest)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn isolated_upgrade() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let dir = tmp.path().join("Programs/Stash");
        fs::create_dir_all(&dir)?;
        fs::write(dir.join("Stash.exe"), "old")?;
        fs::write(dir.join("library.txt"), "unchanged")?;
        fs::write(
            dir.join("settings.json"),
            r#"{"volume":37,"repeat":"all","sort":["title",true],"hidden":["kind:SFX"],"fx":{"speed":1.25},"old_option":true}"#,
        )?;
        backup_profile(&dir)?;
        let settings: crate::profile::Settings = crate::profile::load(&dir.join("settings.json"))?;
        assert_eq!(settings.volume, 37.);
        assert_eq!(settings.fx.speed, 1.25);
        fs::write(dir.join("settings.json"), "{}")?;
        backup_profile(&dir)?;
        assert!(fs::read_to_string(dir.join("before-v2/settings.json"))?.contains("old_option"));
        let src = env::current_exe()?;
        let dest = copy_app(&src, &dir)?;
        assert_eq!(fs::metadata(dest.clone())?.len(), fs::metadata(src)?.len());
        assert_eq!(fs::read(dir.join("library.txt"))?, b"unchanged");
        unsafe {
            windows::Win32::System::Ole::OleInitialize(None)?;
        }
        let link = tmp.path().join("Stash.lnk");
        shortcut(&dest, &link)?;
        assert!(fs::metadata(link)?.len() > 100);
        Ok(())
    }
}
