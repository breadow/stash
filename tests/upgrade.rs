use sha2::{Digest, Sha256};
use std::{fs, io, os::windows::fs::OpenOptionsExt, process::Command, thread, time::Duration};
#[test]
fn windows_replacement_waits_for_quit() -> io::Result<()> {
    let tmp = tempfile::tempdir()?;
    let dir = tmp.path();
    let target = dir.join("Stash.exe");
    let next = dir.join("Stash.next.exe");
    fs::copy(env!("CARGO_BIN_EXE_stash"), &next)?;
    let checksum = format!("{:x}", Sha256::digest(fs::read(&next)?));
    fs::write(&target, b"old version")?;
    fs::write(dir.join("settings.json"), b"preserve")?;
    let handle = fs::OpenOptions::new()
        .read(true)
        .share_mode(1)
        .open(&target)?;
    let mut helper = Command::new(&next)
        .arg("--finish-update")
        .arg(&checksum)
        .current_dir(dir)
        .spawn()?;
    thread::sleep(Duration::from_millis(700));
    assert!(helper.try_wait()?.is_none());
    assert_eq!(fs::read(&target)?, b"old version");
    drop(handle);
    for _ in 0..100 {
        if let Some(status) = helper.try_wait()? {
            assert!(status.success());
            assert_eq!(fs::read(dir.join("settings.json"))?, b"preserve");
            assert_eq!(format!("{:x}", Sha256::digest(fs::read(target)?)), checksum);
            return Ok(());
        }
        thread::sleep(Duration::from_millis(100));
    }
    helper.kill()?;
    panic!("Update did not complete");
}
