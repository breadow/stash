use reqwest::blocking::Client;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{
    env,
    fs::{File, OpenOptions},
    io::{self, Read, Write},
    os::windows::fs::OpenOptionsExt,
    path::{Path, PathBuf},
    process::Command,
    sync::mpsc::{self, Receiver, TryRecvError},
    thread,
    time::{Duration, Instant},
};

const VERSION: &str = env!("CARGO_PKG_VERSION");
const API: &str = "https://api.github.com/repos/breadow/stash/releases/latest";
const MAX: u64 = 160 * 1024 * 1024;
const NEXT: &str = "Stash.next.exe";
type Result<T> = std::result::Result<T, Box<dyn std::error::Error + Send + Sync>>;
pub const INTERVALS: [(u32, &str); 6] = [
    (0, "Off"),
    (15, "Every 15 minutes"),
    (30, "Every 30 minutes"),
    (60, "Every hour"),
    (360, "Every 6 hours"),
    (1440, "Once a day"),
];

#[derive(Debug)]
struct Release {
    version: String,
    url: String,
    hash: String,
    size: u64,
}
fn version(s: &str) -> Result<[u32; 3]> {
    let mut v = [0; 3];
    let mut fields = s.split('.');
    for n in &mut v {
        let f = fields.next().ok_or("Missing version")?;
        *n = f.parse()?;
        if n.to_string() != f {
            return Err("Invalid version".into());
        }
    }
    if fields.next().is_some() {
        return Err("Invalid version".into());
    }
    Ok(v)
}
fn parse(doc: &Value, current: &str) -> Result<Option<Release>> {
    if doc["draft"] != false || doc["prerelease"] != false {
        return Ok(None);
    }
    let tag = doc["tag_name"].as_str().ok_or("Missing release tag")?;
    let new = tag.strip_prefix('v').ok_or("Invalid tag")?;
    if version(new)? <= version(current)? {
        return Ok(None);
    }
    let url = format!("https://github.com/breadow/stash/releases/download/{tag}/Stash.exe");
    let a = doc["assets"]
        .as_array()
        .and_then(|v| {
            v.iter()
                .find(|a| a["name"] == "Stash.exe" && a["state"] == "uploaded")
        })
        .ok_or("No native update available")?;
    if a["browser_download_url"] != url {
        return Err("Unexpected update URL".into());
    }
    let hash = a["digest"]
        .as_str()
        .and_then(|s| s.strip_prefix("sha256:"))
        .filter(|s| s.len() == 64 && s.bytes().all(|c| c.is_ascii_hexdigit()))
        .ok_or("Missing update checksum")?;
    let size = a["size"]
        .as_u64()
        .filter(|n| (2..=MAX).contains(n))
        .ok_or("Invalid update size")?;
    Ok(Some(Release {
        version: new.into(),
        url,
        hash: hash.to_ascii_lowercase(),
        size,
    }))
}
fn client() -> Result<Client> {
    Ok(Client::builder()
        .user_agent(concat!("Stash/", env!("CARGO_PKG_VERSION")))
        .https_only(true)
        .connect_timeout(Duration::from_secs(12))
        .timeout(Duration::from_secs(180))
        .build()?)
}
fn stage(dir: &Path, release: &Release, mut input: impl Read) -> Result<()> {
    let mut tmp = tempfile::NamedTempFile::new_in(dir)?;
    let mut h = Sha256::new();
    let mut buf = [0; 65536];
    let mut total = 0;
    loop {
        let n = input.read(&mut buf)?;
        if n == 0 {
            break;
        }
        total += n as u64;
        if total > release.size {
            return Err("Update too large".into());
        }
        h.update(&buf[..n]);
        tmp.write_all(&buf[..n])?;
    }
    if total != release.size || format!("{:x}", h.finalize()) != release.hash {
        return Err("Update checksum mismatch".into());
    }
    tmp.as_file().sync_all()?;
    tmp.persist(dir.join(NEXT))?;
    Ok(())
}
fn check(dir: &Path) -> Result<Option<Release>> {
    let http = client()?;
    let doc = http.get(API).send()?.error_for_status()?.json()?;
    let Some(release) = parse(&doc, VERSION)? else {
        return Ok(None);
    };
    let input = http.get(&release.url).send()?.error_for_status()?;
    stage(dir, &release, input)?;
    Ok(Some(release))
}
fn locked(path: &Path, hash: &str) -> Result<File> {
    let mut file = OpenOptions::new().read(true).share_mode(1).open(path)?;
    if file.metadata()?.len() > MAX {
        return Err("Invalid update size".into());
    }
    let mut h = Sha256::new();
    io::copy(&mut file, &mut h)?;
    if format!("{:x}", h.finalize()) != hash {
        return Err("Update file changed".into());
    }
    Ok(file)
}
fn launch(dir: &Path, release: &Release, restart: bool) -> Result<()> {
    let path = dir.join(NEXT);
    let _guard = locked(&path, &release.hash)?;
    let mut cmd = Command::new(path);
    cmd.current_dir(dir)
        .arg("--finish-update")
        .arg(&release.hash);
    if restart {
        cmd.arg("--restart");
    }
    cmd.spawn()?;
    Ok(())
}
// The verified new binary runs beside the existing one until Windows releases it.
pub fn finish() -> Result<()> {
    let src = env::current_exe()?;
    if src.file_name().is_none_or(|v| v != NEXT) {
        return Err("Invalid update location".into());
    }
    let dir = src.parent().ok_or("No update folder")?;
    let hash = env::args().nth(2).ok_or("Missing checksum")?;
    let _guard = locked(&src, &hash)?;
    let target = dir.join("Stash.exe");
    let deadline = Instant::now() + Duration::from_secs(30);
    thread::sleep(Duration::from_millis(350));
    loop {
        match OpenOptions::new().read(true).share_mode(0).open(&target) {
            Ok(file) => {
                drop(file);
                match crate::install::copy_app(&src, dir) {
                    Ok(_) => break,
                    Err(e) if Instant::now() >= deadline => return Err(e.to_string().into()),
                    Err(_) => thread::sleep(Duration::from_millis(250)),
                }
            }
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Err(e.into()),
            Err(e) if Instant::now() >= deadline => return Err(e.into()),
            Err(_) => thread::sleep(Duration::from_millis(150)),
        }
    }

    if env::args().any(|a| a == "--restart") {
        Command::new(target).current_dir(dir).spawn()?;
    }
    Ok(())
}
pub struct Updates {
    dir: Option<PathBuf>,
    last: Option<Instant>,
    rx: Option<Receiver<Result<Option<Release>>>>,
    pending: Option<Release>,
    pub status: String,
    pub restart: bool,
    manual: bool,
}
impl Updates {
    pub fn new(test: bool) -> Self {
        let dir = env::current_exe()
            .ok()
            .filter(|p| {
                !test
                    && p.file_name()
                        .is_some_and(|s| s.eq_ignore_ascii_case("Stash.exe"))
            })
            .and_then(|p| p.parent().map(Path::to_path_buf))
            .filter(|p| !p.ancestors().any(|d| d.join(".git").exists()));
        Self {
            dir,
            last: None,
            rx: None,
            pending: None,
            status: format!("Stash {VERSION}"),
            restart: false,
            manual: false,
        }
    }
    pub fn ready(&self) -> bool {
        self.pending.is_some()
    }
    pub fn busy(&self) -> bool {
        self.rx.is_some()
    }
    pub fn start(&mut self, manual: bool, ctx: &eframe::egui::Context) {
        if self.busy() || self.ready() {
            return;
        }
        self.last = Some(Instant::now());
        let Some(dir) = self.dir.clone() else {
            self.status = "Local build · Updates disabled".into();
            return;
        };
        self.status = "Checking for updates…".into();
        self.manual = manual;
        let (tx, rx) = mpsc::channel();
        self.rx = Some(rx);
        let ctx = ctx.clone();
        thread::spawn(move || {
            let _ = tx.send(check(&dir));
            ctx.request_repaint();
        });
    }
    pub fn poll(&mut self, minutes: u32, ctx: &eframe::egui::Context) -> bool {
        if let Some(rx) = &self.rx {
            let result = match rx.try_recv() {
                Ok(r) => r,
                Err(TryRecvError::Empty) => return false,
                Err(_) => Err("Check interrupted".into()),
            };
            self.rx = None;
            if minutes == 0 && !self.manual {
                self.status = format!("Stash {VERSION}");
                return false;
            }
            match result {
                Ok(Some(r)) => {
                    self.status = format!("{} ready · Installs on quit", r.version);
                    self.pending = Some(r);
                    return true;
                }
                Ok(None) => self.status = format!("Stash {VERSION} · Up to date"),
                Err(_) => self.status = "Couldn’t verify an update. Try again later.".into(),
            }
        }
        if self.dir.is_some()
            && minutes > 0
            && self
                .last
                .is_none_or(|t| t.elapsed() >= Duration::from_secs(minutes.max(15) as u64 * 60))
        {
            self.start(false, ctx)
        }
        false
    }
    pub fn exit(&self) {
        if let (Some(dir), Some(release)) = (&self.dir, &self.pending)
            && let Err(e) = launch(dir, release, self.restart)
        {
            error(&e.to_string())
        }
    }
}
pub fn error(message: &str) {
    rfd::MessageDialog::new()
        .set_title("Stash update")
        .set_description(format!(
            "Couldn't finish the update. Reopen Stash or run setup again. {message}"
        ))
        .show();
}
#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::fs;
    fn manifest() -> Value {
        json!({"tag_name":"v2.0.10","draft":false,"prerelease":false,"assets":[{"name":"Stash.exe","state":"uploaded","size":7,"digest":format!("sha256:{:x}",Sha256::digest(b"MZstash")),"browser_download_url":"https://github.com/breadow/stash/releases/download/v2.0.10/Stash.exe"}]})
    }
    #[test]
    fn only_new_stable_releases() {
        let mut m = manifest();
        assert!(parse(&m, "2.0.9").unwrap().is_some());
        for current in ["2.0.10", "3.0.0"] {
            assert!(parse(&m, current).unwrap().is_none())
        }
        for key in ["draft", "prerelease"] {
            m[key] = json!(true);
            assert!(parse(&m, "2.0.1").unwrap().is_none());
            m[key] = json!(false);
        }
        for bad in ["v2.0.2-beta", "v3", "v1.2.3.4", "v3.0.1/../../bad"] {
            m["tag_name"] = json!(bad);
            assert!(parse(&m, "2.0.1").is_err())
        }
    }
    #[test]
    fn reject_untrusted_assets() {
        for (field, bad) in [
            ("size", json!(MAX + 1)),
            (
                "browser_download_url",
                json!("https://example.org/Stash.exe"),
            ),
            ("digest", json!(null)),
            ("name", json!("stash-app.zip")),
        ] {
            let mut m = manifest();
            m["assets"][0][field] = bad;
            assert!(parse(&m, "2.0.1").is_err())
        }
    }
    #[test]
    fn validated_staging_is_atomic() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let path = dir.path().join(NEXT);
        let r = parse(&manifest(), "2.0.1")?.unwrap();
        fs::write(&path, b"old")?;
        for bytes in [&b"MZ"[..], b"MZbogus", b"MZstash!"] {
            assert!(stage(dir.path(), &r, bytes).is_err());
            assert_eq!(fs::read(&path)?, b"old")
        }
        stage(dir.path(), &r, &b"MZstash"[..])?;
        drop(locked(&path, &r.hash)?);
        fs::write(&path, b"tampered")?;
        assert!(launch(dir.path(), &r, false).is_err());
        Ok(())
    }
    #[test]
    fn preferences() {
        assert_eq!(crate::profile::Settings::default().update_minutes, 60);
        let old: crate::profile::Settings =
            serde_json::from_value(json!({"update_minutes":0})).unwrap();
        assert_eq!(old.update_minutes, 0);
        let mut s = Updates::new(true);
        s.dir = Some(PathBuf::new());
        s.poll(0, &Default::default());
        assert!(!s.busy());
    }
    #[test]
    #[ignore = "Checks the public GitHub release and verifies the native asset without installing it"]
    fn public_release() -> Result<()> {
        let http = client()?;
        let doc = http.get(API).send()?.error_for_status()?.json()?;
        let release = parse(&doc, "2.0.0")?.ok_or("No update")?;
        let tmp = tempfile::tempdir()?;
        stage(
            tmp.path(),
            &release,
            http.get(&release.url).send()?.error_for_status()?,
        )?;
        drop(locked(&tmp.path().join(NEXT), &release.hash)?);
        Ok(())
    }
}
