use std::{
    collections::HashSet,
    fs, io,
    os::windows::{fs::OpenOptionsExt, io::AsRawHandle},
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};
pub const KINDS: [&str; 5] = ["Songs", "Videos", "SFX", "Images", "Files"];
const UNSORTED: &str = "Unsorted";
fn string(p: &Path) -> String {
    p.to_string_lossy().into_owned()
}
fn slash(p: &Path) -> String {
    string(p).replace('\\', "/")
}

pub fn kind_for(path: impl Into<PathBuf>) -> &'static str {
    match path
        .into()
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase()
        .as_str()
    {
        "mp3" | "wav" | "flac" | "m4a" | "ogg" | "opus" | "aac" | "wma" => "Songs",
        "mp4" | "mkv" | "mov" | "webm" | "avi" | "m4v" => "Videos",
        "png" | "jpg" | "jpeg" | "webp" | "gif" | "bmp" | "psd" => "Images",
        _ => "Files",
    }
}
pub fn guess_genre(text: &str) -> &'static str {
    let t = text.to_lowercase();
    let word = |b: &u8| b.is_ascii_alphanumeric();
    for (genre, words) in include!("genres.in") {
        for w in words.split('|') {
            if t.match_indices(w).any(|(i, _)| {
                !i.checked_sub(1)
                    .and_then(|j| t.as_bytes().get(j))
                    .is_some_and(word)
                    && !t.as_bytes().get(i + w.len()).is_some_and(word)
            }) {
                return genre;
            }
        }
    }
    UNSORTED
}
pub fn clean(name: &str) -> io::Result<String> {
    let name: String = name
        .chars()
        .filter(|&c| c >= '\u{20}' && !r#"<>:"/\|?*"#.contains(c))
        .collect();
    let name = name.trim_matches([' ', '.']);
    if name.is_empty() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "That name can't be used for a file or folder.",
        ));
    }
    Ok(name.to_owned())
}
pub fn clean_path(category: &str) -> io::Result<String> {
    let parts = category
        .split(['\\', '/'])
        .filter(|s| !s.trim_matches([' ', '.']).is_empty())
        .map(clean)
        .collect::<io::Result<Vec<_>>>()?;
    if parts.is_empty() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "That name can't be used for a folder.",
        ));
    }
    Ok(parts.join("/"))
}

// BY_HANDLE_FILE_INFORMATION is 13 DWORDs. FILE_READ_ATTRIBUTES works even on read-only media.
#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetFileInformationByHandle(h: *mut std::ffi::c_void, info: *mut [u32; 13]) -> i32;
}
pub fn file_id(p: &Path) -> io::Result<String> {
    let (_, id, _) = identity(p)?;
    Ok(format!("{id:x}-{}", p.metadata()?.len()))
}
fn identity(p: &Path) -> io::Result<(u32, u64, u32)> {
    let f = fs::OpenOptions::new()
        .access_mode(0x80)
        .share_mode(7)
        .open(p)?;
    let mut data = [0; 13];
    // The open handle and output buffer both outlive this synchronous call.
    if unsafe { GetFileInformationByHandle(f.as_raw_handle(), &mut data) } == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok((data[7], (data[11] as u64) << 32 | data[12] as u64, data[10]))
}
#[derive(Clone, Debug)]
pub struct Item {
    pub path: String,
    pub kind: String,
    pub category: String,
    pub mtime: f64,
    pub size: u64,
    pub linked: bool,
    pub fid: String,
    pub links: u32,
    pub name: String,
    pub title: String,
}
fn walk(base: &Path, recursive: bool, categories: bool, visit: &mut impl FnMut(&Path)) {
    let Ok(entries) = fs::read_dir(base) else {
        return;
    };
    let mut dirs = vec![];
    for e in entries.flatten() {
        let p = e.path();
        if p.is_dir() {
            if recursive
                && !e.file_type().is_ok_and(|f| f.is_symlink())
                && !is_junction(&p)
                && (!categories || !e.file_name().to_string_lossy().starts_with('.'))
            {
                dirs.push(p)
            }
        } else if !categories {
            visit(&p)
        }
    }
    for p in dirs {
        if categories {
            visit(&p)
        }
        walk(&p, true, categories, visit)
    }
}
fn is_junction(p: &Path) -> bool {
    use std::os::windows::fs::MetadataExt;
    fs::symlink_metadata(p).is_ok_and(|m| m.file_attributes() & 0x400 != 0)
}
pub fn categories(root: PathBuf, kind: &str) -> Vec<String> {
    let base = root.join(kind);
    let mut out = vec![];
    walk(&base, true, true, &mut |p| {
        out.push(slash(p.strip_prefix(&base).unwrap()))
    });
    out.sort_by_cached_key(|s| {
        s.to_lowercase()
            .split('/')
            .map(str::to_owned)
            .collect::<Vec<_>>()
    });
    out
}
pub fn scan(root: PathBuf, linked: Vec<PathBuf>) -> Vec<Item> {
    {
        let mut items = vec![];
        let mut seen = HashSet::new();
        let mut add = |p: &Path, kind: &str, category: String, external: bool, dedupe: bool| {
            let file = p
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .to_lowercase();
            if file.starts_with(['.', '~']) || matches!(file.as_str(), "desktop.ini" | "thumbs.db")
            {
                return;
            }
            let (Ok(m), Ok((dev, id, links))) = (p.metadata(), identity(p)) else {
                return;
            };
            if links > 1 && !seen.insert((dev, id)) && dedupe {
                return;
            }
            let name = p
                .file_stem()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned();
            let title = name
                .replace("_KLICKAUD", "")
                .replace('_', " ")
                .split_whitespace()
                .collect::<Vec<_>>()
                .join(" ");
            let mtime = m
                .modified()
                .unwrap_or(UNIX_EPOCH)
                .duration_since(UNIX_EPOCH)
                .map(|d| d.as_secs_f64())
                .unwrap_or_else(|e| -e.duration().as_secs_f64());
            items.push(Item {
                path: string(p),
                kind: kind.into(),
                category,
                mtime,
                size: m.len(),
                linked: external,
                fid: format!("{id:x}-{}", m.len()),
                links,
                name,
                title,
            });
        };
        for kind in KINDS {
            let base = root.join(kind);
            walk(&base, true, false, &mut |p| {
                let cat = slash(p.parent().unwrap().strip_prefix(&base).unwrap());
                add(
                    p,
                    kind,
                    if cat.is_empty() { UNSORTED.into() } else { cat },
                    false,
                    false,
                )
            })
        }
        walk(&root, false, false, &mut |p| {
            let file = string(p).to_lowercase();
            if ![".py", ".bat", ".lnk"].iter().any(|s| file.ends_with(s)) {
                add(p, kind_for(p), UNSORTED.into(), false, true)
            }
        });
        for base in linked {
            walk(&base, true, false, &mut |p| {
                let kind = kind_for(p);
                if kind == "Files" {
                    return;
                }
                let rel = p.parent().unwrap().strip_prefix(&base).unwrap();
                let cat = rel
                    .iter()
                    .next()
                    .or_else(|| base.file_name())
                    .unwrap_or_default()
                    .to_string_lossy();
                add(p, kind, cat.into_owned(), true, true)
            })
        }
        items.sort_by(|a, b| b.mtime.total_cmp(&a.mtime));
        items
    }
}
pub fn free_path(folder: PathBuf, filename: &str) -> io::Result<PathBuf> {
    fs::create_dir_all(&folder)?;
    let file = Path::new(filename);
    if file.file_name() != Some(file.as_os_str()) {
        return Err(io::Error::from(io::ErrorKind::InvalidInput));
    }
    let stem = file.file_stem().unwrap_or_default().to_string_lossy();
    let ext = &filename[stem.len()..];
    let mut target = folder.join(filename);
    let mut n = 2;
    while target.try_exists()? {
        target = folder.join(format!("{stem} ({n}){ext}"));
        n += 1
    }
    Ok(target)
}
pub fn same_file(root: PathBuf, path: PathBuf) -> io::Result<Vec<String>> {
    let id = identity(&path)?;
    let mut found = vec![];
    walk(&root, false, false, &mut |p| {
        if p != path && identity(p).ok() == Some(id) {
            found.push(string(p))
        }
    });
    Ok(found)
}
pub fn transfer(path: PathBuf, folder: PathBuf, op: &str) -> io::Result<(String, bool)> {
    {
        if op == "move" && path.parent() == Some(&folder) {
            return Ok((string(&path), false));
        }
        fs::create_dir_all(&folder)?;
        if op == "link" {
            let id = identity(&path)?;
            for e in fs::read_dir(&folder)?.flatten() {
                if identity(&e.path()).ok() == Some(id) {
                    return Ok((string(&e.path()), true));
                }
            }
        }
        let target = free_path(
            folder,
            &path.file_name().unwrap_or_default().to_string_lossy(),
        )?;
        if op == "link" && fs::hard_link(&path, &target).is_ok() {
            return Ok((string(&target), true));
        }
        if op == "move" {
            move_unique(&path, &target)?
        } else {
            let mut src = fs::File::open(&path)?;
            let mut out = fs::File::create_new(&target)?;
            if let Err(e) = io::copy(&mut src, &mut out) {
                drop(out);
                let _ = fs::remove_file(&target);
                return Err(e);
            }
            out.set_modified(if op == "copy" {
                SystemTime::now()
            } else {
                src.metadata()?.modified()?
            })?;
        }
        Ok((string(&target), false))
    }
}
#[link(name = "kernel32")]
unsafe extern "system" {
    fn MoveFileW(from: *const u16, to: *const u16) -> i32;
}
fn move_unique(from: &Path, to: &Path) -> io::Result<()> {
    use std::os::windows::ffi::OsStrExt;
    let wide = |p: &Path| p.as_os_str().encode_wide().chain([0]).collect::<Vec<_>>();
    let (a, b) = (wide(from), wide(to));
    if a[..a.len() - 1].contains(&0) || b[..b.len() - 1].contains(&0) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    // MoveFileW refuses to overwrite a destination that appeared since the name check.
    if unsafe { MoveFileW(a.as_ptr(), b.as_ptr()) } == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}
pub fn rename_to(src: PathBuf, dest: PathBuf) -> io::Result<()> {
    if src != dest {
        move_unique(&src, &dest)?
    }
    Ok(())
}
pub fn save_json(dest: PathBuf, data: &str) -> io::Result<()> {
    use std::io::Write;
    use std::sync::atomic::{AtomicU64, Ordering};
    static NEXT: AtomicU64 = AtomicU64::new(0);
    fs::create_dir_all(dest.parent().unwrap())?;
    let temp = dest.with_extension(format!(
        "{}.{}.tmp",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    ));
    let mut f = fs::File::create_new(&temp)?;
    let result = (|| {
        f.write_all(data.as_bytes())?;
        f.sync_all()?;
        drop(f);
        fs::rename(&temp, dest)
    })();
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result
}
