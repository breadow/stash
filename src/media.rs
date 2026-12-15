use std::{
    fs,
    io::{self, Read},
    os::windows::process::CommandExt,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::atomic::{AtomicU64, Ordering},
    thread,
    time::{Duration, Instant, SystemTime},
};

fn ffmpeg() -> Command {
    let mut cmd = crate::player::command("ffmpeg");
    cmd.creation_flags(0x08000000)
        .args(["-hide_banner", "-loglevel", "error", "-nostdin", "-y"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped());
    cmd
}
fn execute(cmd: &mut Command, timeout: u64) -> io::Result<Vec<u8>> {
    let mut child = cmd.spawn()?;
    let mut err = child.stderr.take().unwrap();
    let mut output = child.stdout.take();
    // Drain both pipes while the decoder is running, including on large videos.
    let errors = thread::spawn(move || {
        let mut bytes = Vec::new();
        let _ = err.read_to_end(&mut bytes);
        bytes
    });
    let data = thread::spawn(move || {
        let mut bytes = Vec::new();
        if let Some(out) = output.as_mut() {
            out.read_to_end(&mut bytes)?;
        }
        Ok::<_, io::Error>(bytes)
    });
    let start = Instant::now();
    let status = loop {
        if let Some(s) = child.try_wait()? {
            break s;
        }
        if start.elapsed() >= Duration::from_secs(timeout) {
            let _ = child.kill();
            let _ = child.wait();
            return Err(io::Error::new(io::ErrorKind::TimedOut, "ffmpeg timed out"));
        }
        thread::sleep(Duration::from_millis(15))
    };
    let err = errors.join().unwrap_or_default();
    if !status.success() {
        return Err(io::Error::other(
            String::from_utf8_lossy(&err)
                .lines()
                .last()
                .unwrap_or("ffmpeg failed")
                .to_owned(),
        ));
    }
    data.join()
        .map_err(|_| io::Error::other("ffmpeg output unavailable"))?
}
pub fn waveform(path: PathBuf) -> io::Result<(Vec<u8>, Vec<u8>)> {
    let bytes = {
        execute(
            ffmpeg()
                .arg("-i")
                .arg(path)
                .args(["-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"])
                .stdout(Stdio::piped()),
            120,
        )
    }?;
    Ok(crate::audio::spectrum(&bytes))
}
pub fn thumbnail(path: PathBuf, target: PathBuf, video: bool) -> io::Result<()> {
    {
        for seek in [true, false] {
            if seek && !video {
                continue;
            }
            let mut cmd = ffmpeg();
            if seek {
                cmd.args(["-ss", "1"]);
            }
            let result = execute(
                cmd.arg("-i")
                    .arg(&path)
                    .args([
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=384:216:force_original_aspect_ratio=increase,crop=384:216",
                    ])
                    .arg(&target),
                20,
            );
            if result.is_ok() && target.exists() {
                return Ok(());
            }
        }
        Err(io::Error::other("No thumbnail available"))
    }
}
pub fn clip(
    url: String,
    seconds: f64,
    agent: String,
    hls: bool,
    out: PathBuf,
) -> io::Result<String> {
    {
        for early in [true, false] {
            if early && hls {
                continue;
            }
            let mut cmd = ffmpeg();
            if !agent.is_empty() {
                cmd.arg("-user_agent").arg(&agent);
            }
            let seek = ["-ss", &seconds.to_string()];
            if early {
                cmd.args(seek);
            }
            cmd.arg("-i").arg(&url);
            if !early {
                cmd.args(seek);
            }
            let res = execute(
                cmd.args(["-t", "30", "-vn", "-c:a", "libmp3lame", "-q:a", "4"])
                    .arg(&out),
                120,
            );
            if res.is_ok() && out.metadata().is_ok_and(|m| m.len() > 20_000) {
                return Ok(out.to_string_lossy().into_owned());
            }
        }
        let _ = fs::remove_file(out);
        Err(io::Error::other("Couldn't make a preview of this song."))
    }
}
fn trim_cache(keep: &Path) {
    let Ok(entries) = fs::read_dir(keep.parent().unwrap()) else {
        return;
    };
    let mut old: Vec<_> = entries
        .flatten()
        .filter_map(|entry| {
            let path = entry.path();
            let stem = path.file_stem()?.to_str()?;
            if path == keep
                || path.extension()? != "wav"
                || stem.len() != 20
                || !stem.bytes().all(|b| b.is_ascii_hexdigit())
            {
                return None;
            }
            Some((entry.metadata().ok()?.modified().ok()?, path))
        })
        .collect();
    old.sort_unstable_by_key(|x| std::cmp::Reverse(x.0));
    for (_, p) in old.into_iter().skip(5) {
        let _ = fs::remove_file(p);
    }
}
pub fn render_file(
    src: PathBuf,
    out: PathBuf,
    graph: String,
    room: Option<PathBuf>,
    export: bool,
    title: Option<String>,
) -> io::Result<()> {
    {
        if !export && out.is_file() {
            if let Ok(f) = fs::OpenOptions::new().write(true).open(&out) {
                let _ = f.set_modified(SystemTime::now());
            }
            return Ok(());
        }
        let parent = out.parent().ok_or(io::ErrorKind::InvalidInput)?;
        fs::create_dir_all(parent)?;
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let ext = if export { "mp3" } else { "wav" };
        let part = parent.join(format!(
            ".stash-{}-{}.part.{ext}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        let mut cmd = ffmpeg();
        let replacing = src == out;
        cmd.arg("-i").arg(src);
        if let Some(room) = room {
            cmd.arg("-i").arg(room);
        }
        cmd.arg("-filter_complex")
            .arg(graph)
            .args(["-map", "[out]"]);
        if export {
            cmd.args([
                "-map",
                "0:v?",
                "-c:v",
                "copy",
                "-disposition:v",
                "attached_pic",
                "-map_metadata",
                "0",
                "-id3v2_version",
                "3",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "320k",
            ]);
            if let Some(name) = title.filter(|s| !s.is_empty()) {
                cmd.arg("-metadata").arg(format!("title={name}"));
            }
        } else {
            cmd.args(["-c:a", "pcm_s16le", "-ar", "44100"]);
        }
        let result = execute(cmd.arg(&part), 300).and_then(|_| {
            if export && !replacing {
                crate::library::rename_to(part.clone(), out.clone())
            } else {
                fs::rename(&part, &out)
            }
        });
        if result.is_err() {
            let _ = fs::remove_file(part);
        } else if !export {
            trim_cache(&out);
        }
        result
    }
}
