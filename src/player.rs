use crate::{audio, media};
use rodio::{OutputStream, OutputStreamHandle, Sink, Source};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    io::{BufReader, Read},
    os::windows::process::CommandExt,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    thread,
    time::Duration,
};
pub const PRESETS: [&str; 12] = [
    "Normal",
    "Nightcore",
    "Slowed",
    "Slowed + Reverb",
    "Vaporwave",
    "Bass boosted",
    "8D audio",
    "Lo-fi",
    "Muffled",
    "Radio",
    "Karaoke",
    "Higher key",
];
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Fx {
    pub speed: f64,
    pub pitch: i32,
    pub follow: bool,
    pub reverb: i32,
    pub bass: i32,
    pub muffle: i32,
    pub spin: i32,
    pub radio: i32,
    pub karaoke: i32,
}
impl Default for Fx {
    fn default() -> Self {
        Self {
            speed: 1.,
            pitch: 0,
            follow: true,
            reverb: 0,
            bass: 0,
            muffle: 0,
            spin: 0,
            radio: 0,
            karaoke: 0,
        }
    }
}
impl Fx {
    pub fn preset(n: usize) -> Self {
        let mut f = Self::default();
        match n {
            1 => {
                f.speed = 1.25;
                f.bass = 15
            }
            2 => f.speed = 0.85,
            3 => {
                f.speed = 0.82;
                f.reverb = 50
            }
            4 => {
                f.speed = 0.78;
                f.reverb = 45;
                f.muffle = 22
            }
            5 => f.bass = 70,
            6 => {
                f.spin = 55;
                f.reverb = 25
            }
            7 => {
                f.speed = 0.95;
                f.muffle = 48;
                f.reverb = 15
            }
            8 => {
                f.muffle = 82;
                f.reverb = 30
            }
            9 => f.radio = 70,
            10 => f.karaoke = 100,
            11 => {
                f.pitch = 3;
                f.follow = false
            }
            _ => {}
        }
        f
    }
    pub fn label(self) -> &'static str {
        (0..12)
            .find(|&i| self == Self::preset(i))
            .map(|i| PRESETS[i])
            .unwrap_or("Custom")
    }
    pub fn graph(self, hq: bool) -> String {
        audio::graph(
            self.speed.clamp(0.5, 1.6),
            self.pitch.clamp(-12, 12) as _,
            self.follow,
            self.reverb as _,
            self.bass as _,
            self.muffle as _,
            self.spin as _,
            self.radio as _,
            self.karaoke as _,
            hq,
        )
    }
    pub fn render(
        self,
        src: &str,
        dir: &Path,
        export: Option<(PathBuf, String)>,
    ) -> std::io::Result<PathBuf> {
        let hq = export.is_some();
        let graph = self.graph(hq);
        let (out, title) = if let Some((p, t)) = export {
            (p, Some(t))
        } else {
            let modified = std::fs::metadata(src)?.modified()?;
            let hash = format!("{:x}", Sha256::digest(format!("{src}{modified:?}{graph}")));
            (
                dir.join("cache/fx").join(format!("{}.wav", &hash[..20])),
                None,
            )
        };
        let room = if self.reverb > 0 {
            let p = dir.join("cache/room-v1.wav");
            if !p.is_file() {
                std::fs::create_dir_all(p.parent().unwrap())?;
                std::fs::write(&p, include_bytes!("../assets/room-v1.wav"))?
            }
            Some(p)
        } else {
            None
        };
        media::render_file(src.into(), out.clone(), graph, room, hq, title)?;
        Ok(out)
    }
}

pub fn command(exe: &str) -> Command {
    let program = if matches!(exe, "ffmpeg" | "ffprobe") {
        let name = format!("{exe}.exe");
        let winget = std::env::var_os("LOCALAPPDATA")
            .map(|p| PathBuf::from(p).join(r"Microsoft\WinGet\Links").join(&name));
        std::env::current_exe()
            .ok()
            .map(|p| p.with_file_name(&name))
            .into_iter()
            .chain(winget)
            .find(|p| p.is_file())
            .unwrap_or(name.into())
    } else {
        exe.into()
    };
    let mut cmd = Command::new(program);
    cmd.creation_flags(0x08000000)
        .stdin(Stdio::null())
        .stderr(Stdio::null());
    cmd
}
pub fn probe(path: &str) -> Value {
    let Ok(o)=command("ffprobe").args(["-v","error","-show_entries","format=duration,bit_rate:format_tags=artist,title,album,genre:stream=codec_type,codec_name,sample_rate,channels,width,height","-of","json",path]).output()else{return json!({})};
    let v: Value = serde_json::from_slice(&o.stdout).unwrap_or_default();
    let mut tags = json!({});
    if let Some(map) = v["format"]["tags"].as_object() {
        for (k, t) in map {
            tags[k.to_lowercase()] = t.clone();
        }
    }
    for field in ["duration", "bit_rate"] {
        tags[field] = json!(
            v["format"][field]
                .as_str()
                .and_then(|s| s.parse::<f64>().ok())
                .unwrap_or_default()
        );
    }
    tags["streams"] = v["streams"].clone();
    tags["scanned"] = json!(true);
    tags
}
pub fn length(path: &str) -> f64 {
    probe(path)["duration"].as_f64().unwrap_or_default()
}
struct Pcm {
    pipe: BufReader<std::process::ChildStdout>,
    child: Child,
}
impl Iterator for Pcm {
    type Item = i16;
    fn next(&mut self) -> Option<i16> {
        let mut v = [0; 2];
        self.pipe.read_exact(&mut v).ok()?;
        Some(i16::from_le_bytes(v))
    }
}
impl Source for Pcm {
    fn current_frame_len(&self) -> Option<usize> {
        None
    }
    fn channels(&self) -> u16 {
        2
    }
    fn sample_rate(&self) -> u32 {
        44100
    }
    fn total_duration(&self) -> Option<Duration> {
        None
    }
}
impl Drop for Pcm {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
pub struct Player {
    audio: Option<(OutputStream, OutputStreamHandle)>,
    sink: Option<Sink>,
    pub path: String,
    pub src: String,
    pub duration: f64,
    pub offset: f64,
    pub tempo: f64,
    pub volume: f32,
    pub muted: bool,
    pub paused: bool,
    pub video: bool,
    pub frames: Option<mpsc::Receiver<(f64, Vec<u8>)>>,
    pub next_frame: Option<(f64, Vec<u8>)>,
    pub pixels: Option<Vec<u8>>,
    pub visual: Option<eframe::egui::TextureHandle>,
    pub waves: (Vec<u8>, Vec<u8>),
    pub state_id: u64,
    pub pending: bool,
    pub preview: bool,
    elapsed: Duration,
    cancelled: Arc<AtomicBool>,
    started: std::time::Instant,
}
impl Player {
    pub fn new(volume: f32) -> Self {
        Self {
            audio: None,
            sink: None,
            path: String::new(),
            src: String::new(),
            duration: 0.,
            offset: 0.,
            tempo: 1.,
            volume,
            muted: false,
            paused: true,
            video: false,
            frames: None,
            next_frame: None,
            pixels: None,
            visual: None,
            waves: (vec![], vec![]),
            state_id: 0,
            pending: false,
            preview: false,
            elapsed: Duration::ZERO,
            cancelled: Arc::new(AtomicBool::new(false)),
            started: std::time::Instant::now(),
        }
    }
    pub fn pos(&self) -> f64 {
        let seconds = if self.video && self.sink.as_ref().is_some_and(Sink::empty) {
            if self.paused {
                self.elapsed.as_secs_f64()
            } else {
                self.started.elapsed().as_secs_f64()
            }
        } else {
            self.sink.as_ref().map_or(0., |s| s.get_pos().as_secs_f64())
        };
        self.offset + seconds * self.tempo
    }
    pub fn active(&self) -> bool {
        self.sink.is_some() && !self.paused
    }
    pub fn ended(&self) -> bool {
        self.active()
            && self.sink.as_ref().is_some_and(Sink::empty)
            && (!self.video || self.pos() >= self.duration)
    }
    pub fn stop(&mut self) {
        self.cancelled.store(true, Ordering::Release);
        self.frames = None;
        self.next_frame = None;
        self.pixels = None;
        self.visual = None;
        if let Some(s) = self.sink.take() {
            s.stop()
        }
        self.paused = true;
        self.state_id += 1;
        self.pending = false;
    }
    pub fn reset(&mut self) {
        self.stop();
        self.path.clear();
        self.src.clear();
        self.waves = (vec![], vec![]);
        self.offset = 0.;
        self.duration = 0.;
        self.video = false;
        self.preview = false
    }
    pub fn volume(&self) {
        if let Some(s) = &self.sink {
            s.set_volume(if self.muted { 0. } else { self.volume / 100. })
        }
    }
    pub fn toggle(&mut self) {
        if let Some(s) = self.sink.as_ref() {
            if self.paused {
                self.started = std::time::Instant::now() - self.elapsed;
                s.play()
            } else {
                self.elapsed = self.started.elapsed();
                s.pause()
            }
            self.paused = !self.paused;
        }
    }
    pub fn seek(&mut self, at: f64) -> Result<(), String> {
        let pause = self.paused;
        self.open(at, pause)
    }
    pub fn open(&mut self, at: f64, pause: bool) -> Result<(), String> {
        let id = self.state_id;
        self.stop();
        self.state_id = id;
        if self.audio.is_none() {
            self.audio = Some(OutputStream::try_default().map_err(|e| e.to_string())?);
        }
        let sink = Sink::try_new(&self.audio.as_ref().unwrap().1).map_err(|e| e.to_string())?;
        let from = format!("{:.4}", at / self.tempo);
        let mut child = command("ffmpeg")
            .args([
                "-v", "error", "-ss", &from, "-i", &self.src, "-vn", "-ac", "2", "-ar", "44100",
                "-f", "s16le", "pipe:1",
            ])
            .stdout(Stdio::piped())
            .spawn()
            .map_err(|e| format!("FFmpeg: {e}"))?;
        if pause {
            sink.pause()
        }
        sink.set_volume(if self.muted { 0. } else { self.volume / 100. });
        sink.append(Pcm {
            pipe: BufReader::with_capacity(32768, child.stdout.take().unwrap()),
            child,
        });
        self.sink = Some(sink);
        self.offset = at;
        self.paused = pause;
        self.elapsed = Duration::ZERO;
        self.started = std::time::Instant::now();
        if self.video {
            let (tx, rx) = mpsc::sync_channel(4);
            self.frames = Some(rx);
            let src = self.path.clone();
            self.cancelled = Arc::new(AtomicBool::new(false));
            let cancel = self.cancelled.clone();
            thread::spawn(move || {
                let Ok(mut proc)=command("ffmpeg").args(["-v","error","-ss",&from,"-i",&src,"-an","-vf","fps=24,scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2","-pix_fmt","rgb24","-f","rawvideo","pipe:1"]).stdout(Stdio::piped()).spawn()else{return};
                let mut pipe = proc.stdout.take().unwrap();
                let mut n = 0;
                while !cancel.load(Ordering::Acquire) {
                    let mut bytes = vec![0; 640 * 360 * 3];
                    if pipe.read_exact(&mut bytes).is_err()
                        || tx.send((at + n as f64 / 24., bytes)).is_err()
                    {
                        break;
                    }
                    n += 1;
                }
                let _ = proc.kill();
                let _ = proc.wait();
            });
        }
        Ok(())
    }
    pub fn frame(&mut self, ctx: &eframe::egui::Context) {
        let at = self.pos();
        if let Some(rx) = &self.frames {
            loop {
                if self.next_frame.is_none() {
                    self.next_frame = rx.try_recv().ok()
                }
                if !self.next_frame.as_ref().is_some_and(|(t, _)| *t <= at) {
                    break;
                }
                self.pixels = self.next_frame.take().map(|(_, p)| p);
            }
            if let Some(p) = self.pixels.take() {
                let img = eframe::egui::ColorImage::from_rgb([640, 360], &p);
                if let Some(t) = &mut self.visual {
                    t.set(img, Default::default())
                } else {
                    self.visual = Some(ctx.load_texture("video", img, Default::default()))
                }
            }
        }
    }
}
impl Drop for Player {
    fn drop(&mut self) {
        self.stop()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn export_every_preset() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path();
        let file = dir.join("in.wav");
        assert!(
            command("ffmpeg")
                .args([
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=1",
                    "-ac",
                    "2"
                ])
                .arg(&file)
                .status()
                .unwrap()
                .success()
        );
        for (i, name) in PRESETS.iter().enumerate() {
            let fx = Fx::preset(i);
            let out = fx
                .render(
                    file.to_str().unwrap(),
                    dir,
                    Some((dir.join(format!("{i}.mp3")), name.to_string())),
                )
                .unwrap_or_else(|e| panic!("{name}: {e}"));
            let tags = probe(out.to_str().unwrap());
            assert!(tags["duration"].as_f64().unwrap() > 0.5, "{name}");
            assert_eq!(tags["title"], *name);
        }
    }
}
