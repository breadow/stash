use crate::{
    desktop::{self, Remote},
    library::{self, Item},
    network::{self, Hit},
    player::{self, Fx, Player},
    profile::{Inventory, Profile, View},
    skin::*,
};
use eframe::egui::*;
use serde_json::{Value, json};
use std::{
    collections::{HashMap, HashSet},
    fs, io,
    path::{Path, PathBuf},
    sync::mpsc::{self, Receiver, Sender},
    thread,
    time::{Duration, Instant},
};

#[derive(Clone, PartialEq, Default)]
pub enum Dialog {
    #[default]
    None,
    Settings,
    Sound,
    Info,
    Name(String, View),
    Delete,
    DeleteFolder(View),
    Move(bool),
    Video,
    Replace,
    Quit,
}
pub enum Event {
    Inventory(u64, Inventory),
    Probed,
    Matched(String, Hit),
    Meta(String, Value),
    Wave(u64, Vec<u8>, Vec<u8>),
    Ready(u64, Result<PathBuf, String>, f64, bool),
    Results(u64, Result<Vec<Hit>, String>),
    Download(bool, u64, Result<(PathBuf, Hit), String>),
    Message(String),
    Artwork(String, Option<ColorImage>),
    Imported(Result<usize, String>),
    Export(String, PathBuf, bool, Result<(), String>),
    Notes(String),
}
pub struct App {
    pub updates: crate::update::Updates,
    pub ctx: Context,
    pub p: Profile,
    pub player: Player,
    pub dialog: Dialog,
    pub draft: String,
    pub fields: Value,
    pub cover: Option<String>,
    pub scroll: f32,
    pub rail_scroll: f32,
    pub focus: bool,
    pub test: bool,
    pub hidden: bool,
    pub quit: bool,
    pub delete_warning: String,
    pub history: Vec<(String, Vec<Hit>, bool, f32)>,
    pub page: String,
    pub probing: bool,
    pub capture: usize,
    pub step: u32,
    pub remote: Vec<Remote>,
    pub remote_id: Option<String>,
    pub results: Vec<Hit>,
    pub online: bool,
    pub search_id: u64,
    pub loading: bool,
    pub downloads: usize,
    pub preview_id: u64,
    pub preview_name: String,
    pub preview_hit: Option<Hit>,
    pub video_download: bool,
    pub dest: String,
    pub scan_id: u64,
    pub scanning: bool,
    pub last_scan: Instant,
    pub last_write: Instant,
    pub notice: String,
    pub until: Instant,
    pub info_query: String,
    pub notes: String,
    pub notes_open: bool,
    pub fx_at: Option<Instant>,
    pub tx: Sender<Event>,
    pub rx: Receiver<Event>,
    pub hot: Option<Receiver<String>>,
    pub sessions: Option<Receiver<Vec<Remote>>>,
    pub tray: Option<tray_icon::TrayIcon>,
    pub art: HashMap<String, TextureHandle>,
    pub art_queue: HashSet<String>,
    pub accent: Color32,
    pub energy: f64,
    pub bars: [f64; 5],
    pub wave: (f64, f64, f64, f64),
    pub search_when: Option<Instant>,
    pub resume: bool,
    pub seeking: Option<f64>,
    pub edit_index: usize,
}
impl App {
    pub fn new(ctx: &Context, p: Profile, test: bool, hidden: bool) -> Self {
        fonts(ctx);
        let (tx, rx) = mpsc::channel();
        let now = Instant::now();
        let tray = if test { None } else { desktop::tray() };
        let hot = (!test).then(|| {
            desktop::hotkeys(
                ctx.clone(),
                p.settings.hotkey.clone(),
                p.settings.grab_hotkey.clone(),
            )
        });
        let sessions = (!test).then(|| desktop::sessions(ctx.clone()));
        let mut player = Player::new(p.settings.volume);
        player.muted = p.settings.muted;
        let mut app = Self {
            ctx: ctx.clone(),
            updates: crate::update::Updates::new(test),
            p,
            player,
            dialog: Dialog::None,
            draft: String::new(),
            fields: Value::Null,
            cover: None,
            scroll: 0.,
            rail_scroll: 0.,
            focus: true,
            test,
            hidden,
            quit: false,
            step: 0,
            delete_warning: String::new(),
            history: vec![],
            page: String::new(),
            probing: false,
            capture: 0,
            remote: vec![],
            remote_id: None,
            results: vec![],
            online: false,
            search_id: 0,
            loading: false,
            downloads: 0,
            preview_id: 0,
            preview_name: String::new(),
            preview_hit: None,
            video_download: false,
            dest: String::new(),
            scan_id: 0,
            scanning: false,
            last_scan: now,
            last_write: now,
            notice: String::new(),
            until: now,
            info_query: String::new(),
            notes: String::new(),
            notes_open: false,
            fx_at: None,
            tx,
            rx,
            hot,
            sessions,
            tray,
            art: HashMap::new(),
            art_queue: HashSet::new(),
            accent: GREEN,
            energy: 0.,
            bars: [0.; 5],
            wave: (0., 0., 0., 0.),
            search_when: None,
            resume: true,
            seeking: None,
            edit_index: 0,
        };
        app.scan();
        app
    }
    pub fn job(&self, f: impl FnOnce() -> Event + Send + 'static) {
        let tx = self.tx.clone();
        let ctx = self.ctx.clone();
        thread::spawn(move || {
            let _ = tx.send(f());
            ctx.request_repaint();
        });
    }
    pub fn say(&mut self, msg: impl ToString) {
        self.notice = msg.to_string();
        self.until = Instant::now() + Duration::from_secs(6);
    }
    pub fn scan(&mut self) {
        self.scan_id += 1;
        let n = self.scan_id;
        self.scanning = true;
        self.last_scan = Instant::now();
        let s = self.p.settings.clone();
        self.job(move || Event::Inventory(n, Inventory::scan(&s)));
    }
    pub fn after(&mut self, r: io::Result<()>) {
        match r {
            Ok(()) => self.scan(),
            Err(e) => self.say(e),
        }
    }
    pub fn link(&mut self) {
        if let Some(dir) = rfd::FileDialog::new()
            .set_title("Link a folder")
            .pick_folder()
        {
            let r = self.p.link_dir(dir);
            self.after(r)
        }
    }
    pub fn change_root(&mut self) {
        if let Some(dir) = rfd::FileDialog::new()
            .set_directory(&self.p.settings.library)
            .pick_folder()
        {
            for k in library::KINDS {
                if let Err(e) = fs::create_dir_all(dir.join(k)) {
                    self.say(e);
                    return;
                }
            }
            self.player.reset();
            self.p.settings.library = dir;
            self.p.settings.resume_path.clear();
            self.p.dirty = true;
            self.p.files.items.clear();
            self.p.refilter();
            self.scan()
        }
    }
    pub fn import(&mut self, files: Vec<PathBuf>) {
        if files.is_empty() {
            return;
        }
        let root = self.p.settings.library.clone();
        let view = self.p.view.clone();
        self.say("Adding files…");
        self.job(move || {
            Event::Imported(
                (|| -> io::Result<usize> {
                    let mut todo = files;
                    let mut count = 0;
                    while let Some(path) = todo.pop() {
                        if path.is_dir() {
                            if path.is_symlink()
                                || root.starts_with(&path)
                                || path.starts_with(&root)
                            {
                                continue;
                            }
                            for e in fs::read_dir(path)?.flatten() {
                                todo.push(e.path())
                            }
                            continue;
                        }
                        let k = library::kind_for(path.clone());
                        let kind = if view.kind == "SFX" && k == "Songs" {
                            "SFX"
                        } else {
                            k
                        };
                        let cat = if view.how == "cat" && kind == view.kind {
                            &view.folder
                        } else if kind == "Songs" {
                            library::guess_genre(
                                &path.file_name().unwrap_or_default().to_string_lossy(),
                            )
                        } else {
                            "Unsorted"
                        };
                        library::transfer(
                            path,
                            root.join(kind).join(cat.replace('/', "\\")),
                            "copy",
                        )?;
                        count += 1;
                    }
                    Ok(count)
                })()
                .map_err(|e| e.to_string()),
            )
        })
    }
    pub fn info(&mut self, item: &Item) {
        self.fields = self.p.meta[&item.fid].clone();
        if !self.fields.is_object() {
            self.fields = json!({})
        }
        self.page.clear();
        self.history.clear();
        self.fields["title"] = json!(self.p.title(item));
        self.info_query = self.p.title(item);
        self.cover = None;
        self.dialog = Dialog::Info;
        self.results.clear();
        self.online = false;
        self.search_id += 1;
        self.loading = false;
        if !self.test {
            self.search(self.info_query.clone(), true)
        }
    }
    pub fn select(&mut self, pos: usize, ctrl: bool, shift: bool) {
        let path = self.p.files.items[self.p.rows[pos]].path.clone();
        if shift {
            let a = self.edit_index.min(pos);
            let b = self.edit_index.max(pos).min(self.p.rows.len() - 1);
            self.p.selected = self.p.rows[a..=b]
                .iter()
                .map(|i| self.p.files.items[*i].path.clone())
                .collect();
        } else {
            self.edit_index = pos;
            if ctrl {
                if self.p.selected.contains(&path) {
                    self.p.selected.retain(|p| p != &path)
                } else {
                    self.p.selected.push(path)
                }
            } else {
                self.p.selected = vec![path]
            }
        }
    }
    pub fn open_view(&mut self, v: View) {
        self.history.clear();
        self.page.clear();
        self.online = false;
        self.scroll = 0.;
        self.p.query.clear();
        self.search_id += 1;
        self.search_when = None;
        self.loading = false;
        self.edit_index = 0;
        self.p.choose(v)
    }
    pub fn back(&mut self) {
        if let Some((page, results, online, scroll)) = self.history.pop() {
            self.page = page;
            self.results = results;
            self.online = online;
            self.scroll = scroll;
            self.loading = false;
            self.search_id += 1;
        } else {
            self.open_view(self.p.view.clone())
        }
    }
    pub fn search(&mut self, q: String, info: bool) {
        if !info
            && (q.starts_with("album:")
                || q.starts_with("artist:")
                || q.starts_with("scartist:")
                || q.starts_with("scalbum:"))
        {
            self.history.push((
                self.page.clone(),
                std::mem::take(&mut self.results),
                self.online,
                self.scroll,
            ));
            self.page = q.clone();
        } else {
            self.page.clear();
            self.history.clear()
        }
        if q.trim().is_empty() {
            return;
        }
        self.loading = true;
        self.results.clear();
        self.search_id += 1;
        self.online = !info;
        self.scroll = 0.;
        self.search_when = None;
        let n = self.search_id;
        self.job(move || {
            Event::Results(
                n,
                (if info {
                    network::deezer(&q)
                } else {
                    network::search(&q)
                })
                .map_err(|e| e.to_string()),
            )
        })
    }
    pub fn download(&mut self, h: Hit, preview: bool, video: bool) {
        if preview {
            self.preview_id += 1;
            if self.preview_name == h.name() {
                self.preview_name.clear();
                if self.player.preview {
                    self.player.reset()
                }
                return;
            }
            self.preview_name = h.name();
            self.preview_hit = Some(h.clone());
        } else {
            self.downloads += 1;
        }
        let n = self.preview_id;
        let root = if preview {
            self.p.dir.join("cache")
        } else {
            self.p.settings.library.clone()
        };
        let cat = self.dest.clone();
        self.say(if preview {
            "Preparing preview…"
        } else {
            "Starting download…"
        });
        self.job(move || {
            Event::Download(
                preview,
                n,
                network::download(h, video, preview, &root, &cat).map_err(|e| e.to_string()),
            )
        })
    }
    pub fn download_album(&mut self) {
        let tracks: Vec<_> = self
            .results
            .iter()
            .filter(|h| {
                !self
                    .p
                    .files
                    .items
                    .iter()
                    .any(|i| self.p.meta[&i.fid]["url"] == h.url && !h.url.is_empty())
            })
            .cloned()
            .collect();
        if tracks.is_empty() {
            self.say("Already in your library");
            return;
        }
        self.say(format!("Downloading {} tracks…", tracks.len()));
        self.downloads += tracks.len();
        let tx = self.tx.clone();
        let ctx = self.ctx.clone();
        let root = self.p.settings.library.clone();
        let cat = self.dest.clone();
        thread::spawn(move || {
            for h in tracks {
                let result =
                    network::download(h, false, false, &root, &cat).map_err(|e| e.to_string());
                if tx.send(Event::Download(false, 0, result)).is_err() {
                    break;
                }
                ctx.request_repaint();
            }
        });
    }
    pub fn grab(&mut self) {
        if let Some(t) = self
            .remote
            .iter()
            .find(|t| t.playing)
            .or(self.remote.first())
        {
            self.download(t.hit.clone(), false, false)
        } else {
            self.say("No song is playing in another app.")
        }
    }
    pub fn remote(&self) -> Option<&Remote> {
        self.remote_id
            .as_ref()
            .and_then(|id| self.remote.iter().find(|r| &r.app == id))
    }
    pub fn play(&mut self, item: &Item) {
        if self.player.path == item.path && self.remote_id.is_none() && !self.player.pending {
            self.toggle();
            return;
        }
        self.start(item, 0., false)
    }
    pub fn start(&mut self, item: &Item, at: f64, pause: bool) {
        let kind = library::kind_for(item.path.clone());
        if !matches!(kind, "Songs" | "Videos") {
            desktop::open(Path::new(&item.path));
            return;
        }
        self.preview_id += 1;
        self.preview_name.clear();
        self.remote_id = None;
        self.player.reset();
        self.player.path = item.path.clone();
        self.player.video = kind == "Videos";
        self.wave = (0., 0., 0., 0.);
        self.player.duration = self.p.meta[&item.fid]["duration"].as_f64().unwrap_or(0.);
        self.prepare(at, pause);
    }
    pub fn prepare(&mut self, at: f64, pause: bool) {
        self.player.stop();
        let n = self.player.state_id;
        self.player.pending = true;
        let path = self.player.path.clone();
        if !pause && self.p.settings.pause_others {
            for r in &self.remote {
                if r.playing {
                    r.control("pause", 0.)
                }
            }
        }
        let fx = if self.player.video || self.player.preview {
            Fx::default()
        } else {
            self.p.settings.fx
        };
        self.player.tempo = fx.speed;
        self.player.offset = at;
        let dir = self.p.dir.clone();
        let wav = path.clone();
        if self.player.waves.0.is_empty() {
            self.job(move || {
                let (p, b) = crate::media::waveform(wav.into()).unwrap_or_default();
                Event::Wave(n, p, b)
            })
        }
        let duration = self.player.duration;
        self.job(move || {
            let duration = if duration > 0. {
                duration
            } else {
                player::length(&path)
            };
            let src = if fx == Fx::default() {
                Ok(PathBuf::from(path))
            } else {
                fx.render(&path, &dir, None).map_err(|e| e.to_string())
            };
            Event::Ready(n, src, duration, pause)
        })
    }
    pub fn toggle(&mut self) {
        if let Some(r) = self.remote() {
            r.control("toggle", 0.);
            return;
        }
        if self.player.pending {
            return;
        }
        if self.player.path.is_empty() {
            if let Some(i) = self.p.selected().cloned() {
                self.play(&i)
            }
        } else if self.player.ended() {
            self.replay(0., false)
        } else {
            self.player.toggle()
        }
    }
    pub fn replay(&mut self, at: f64, pause: bool) {
        if let Err(e) = self.player.open(at, pause) {
            self.say(e);
            self.player.reset()
        }
    }
    pub fn skip(&mut self, by: isize, auto: bool) {
        if let Some(r) = self.remote() {
            r.control(if by > 0 { "next" } else { "prev" }, 0.);
            return;
        }
        if auto && self.player.preview {
            self.player.reset();
            self.preview_name.clear();
            return;
        }
        if auto && self.p.settings.repeat == "one" {
            self.replay(0., false);
            return;
        }
        let playable = self
            .p
            .rows
            .iter()
            .copied()
            .filter(|&i| {
                matches!(
                    library::kind_for(self.p.files.items[i].path.clone()),
                    "Songs" | "Videos"
                )
            })
            .collect::<Vec<_>>();
        let n = playable.len() as isize;
        let next = playable
            .iter()
            .position(|i| self.p.files.items[*i].path == self.player.path)
            .map_or(0, |i| i as isize + by);
        if n == 0 || auto && next >= n && self.p.settings.repeat != "all" {
            self.player.reset();
            return;
        }
        let item = self.p.files.items[playable[next.rem_euclid(n) as usize]].clone();
        self.p.selected = vec![item.path.clone()];
        self.start(&item, 0., false)
    }
    pub fn export(&mut self, replace: bool) {
        let Some(i) = self
            .p
            .find(&self.player.path)
            .or_else(|| self.p.selected())
            .cloned()
        else {
            return;
        };
        if library::kind_for(i.path.clone()) != "Songs" {
            self.say("Choose a song first.");
            return;
        }
        let fx = self.p.settings.fx;
        let dir = self.p.dir.clone();
        let name = format!("{} ({})", i.name, fx.label());
        let folder = if i.linked {
            self.p.settings.library.join("Songs/Unsorted")
        } else {
            Path::new(&i.path).parent().unwrap().into()
        };
        if replace && (i.linked || !i.path.to_lowercase().ends_with(".mp3")) {
            self.say("Use Save as new for linked files or non-MP3 audio.");
            return;
        }
        if replace {
            self.player.reset();
        }
        self.say("Rendering song…");
        self.job(move || {
            let dest = if replace {
                PathBuf::from(&i.path)
            } else {
                match library::free_path(folder, &format!("{name}.mp3")) {
                    Ok(p) => p,
                    Err(e) => return Event::Message(e.to_string()),
                }
            };
            let r = (|| -> io::Result<()> {
                if replace {
                    let backup = dir.join("originals").join(format!("{}.mp3", i.fid));
                    fs::create_dir_all(backup.parent().unwrap())?;
                    if !backup.exists() {
                        let mut tmp = tempfile::NamedTempFile::new_in(backup.parent().unwrap())?;
                        io::copy(&mut fs::File::open(&i.path)?, &mut tmp)?;
                        tmp.persist_noclobber(backup)?;
                    }
                }
                fx.render(&i.path, &dir, Some((dest.clone(), name)))?;
                Ok(())
            })();
            Event::Export(i.fid, dest, replace, r.map_err(|e| e.to_string()))
        })
    }
    pub fn show(&mut self) {
        self.hidden = false;
        for cmd in [
            ViewportCommand::Visible(true),
            ViewportCommand::Minimized(false),
            ViewportCommand::Focus,
        ] {
            self.ctx.send_viewport_cmd(cmd)
        }
        self.focus = true
    }
    pub fn close(&mut self) {
        if self.downloads > 0 {
            self.dialog = Dialog::Quit;
            self.show();
            return;
        }
        self.quit = true;
        self.ctx.send_viewport_cmd(ViewportCommand::Close)
    }
    pub fn action(&mut self, s: &str) {
        match s {
            "show" => self.show(),
            "grab" => self.grab(),
            "quit" => self.close(),
            "settings" => {
                self.show();
                self.dialog = Dialog::Settings
            }
            "root" => desktop::open(&self.p.settings.library),
            "link" => self.link(),
            other => self.say(other),
        }
    }
    pub fn save(&mut self) {
        let s = &mut self.p.settings;
        s.volume = self.player.volume;
        s.muted = self.player.muted;
        if !self.player.preview {
            s.resume_path = self.player.path.clone();
            s.resume_at = self.player.pos();
        }
        if let Err(e) = self.p.save() {
            self.say(e)
        } else {
            self.p.dirty = false;
        }
        self.last_write = Instant::now()
    }
}
