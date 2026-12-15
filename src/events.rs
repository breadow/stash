use crate::{
    app::{App, Dialog, Event},
    desktop, library, network, player,
    profile::View,
    skin::*,
};
use eframe::egui::*;
use serde_json::json;
use std::{
    fs,
    path::{Path, PathBuf},
    time::{Duration, Instant},
};
impl App {
    pub fn texture(&mut self, key: &str, path: &str, remote: bool) -> Option<TextureId> {
        if let Some(t) = self.art.get(key) {
            return Some(t.id());
        }
        if path.is_empty() || !self.art_queue.insert(key.into()) {
            return None;
        }
        let key = key.to_string();
        let src = path.to_string();
        let dir = self.p.dir.clone();
        self.job(move || {
            use sha2::{Digest, Sha256};
            let cache = dir
                .join("cache")
                .join(format!("{:x}.jpg", Sha256::digest(key.as_bytes())));
            let p = if remote {
                if !cache.exists() {
                    let _ = network::art(&src, &cache);
                }
                cache
            } else if library::kind_for(src.clone()) == "Images" {
                src.into()
            } else {
                if !cache.exists() {
                    let video = library::kind_for(src.clone()) == "Videos";
                    let _ = crate::media::thumbnail(src.into(), cache.clone(), video);
                }
                cache
            };
            let img = image::open(p).ok().map(|m| {
                let im = m.thumbnail(620, 620).into_rgba8();
                ColorImage::from_rgba_unmultiplied([im.width() as usize, im.height() as usize], &im)
            });
            Event::Artwork(key, img)
        });
        None
    }
    fn event(&mut self, e: Event) {
        match e {
            Event::Inventory(n, files) if n == self.scan_id => {
                self.scanning = false;
                self.p.files = files;
                if let Some(path) = self.p.recent.take()
                    && let Some(i) = self.p.find(&path).cloned()
                {
                    self.p.selected = vec![path];
                    self.p.view = View::new("kind", &i.kind, "");
                    self.p.query.clear();
                    self.online = false;
                    self.scroll = 0.;
                }
                self.p.refilter();
                if self.resume {
                    self.resume = false;
                    if let Some(i) = self.p.find(&self.p.settings.resume_path).cloned() {
                        self.start(&i, self.p.settings.resume_at, true)
                    }
                }
                if !self.probing {
                    let work: Vec<_> = self
                        .p
                        .files
                        .items
                        .iter()
                        .filter(|i| {
                            self.p.meta[&i.fid]["scanned"] != true
                                && matches!(i.kind.as_str(), "Songs" | "SFX" | "Videos")
                        })
                        .take(200)
                        .map(|i| (i.fid.clone(), i.path.clone()))
                        .collect();
                    if !work.is_empty() {
                        self.probing = true;
                        let tx = self.tx.clone();
                        let ctx = self.ctx.clone();
                        let offline = self.test;
                        std::thread::spawn(move || {
                            let mut tagged = vec![];
                            for (id, path) in work {
                                let data = player::probe(&path);
                                if !offline
                                    && data["artist"].is_string()
                                    && data["title"].is_string()
                                {
                                    tagged.push((id.clone(), data.clone()));
                                }
                                if tx.send(Event::Meta(id, data)).is_err() {
                                    break;
                                }
                                ctx.request_repaint()
                            }
                            let _ = tx.send(Event::Probed);
                            ctx.request_repaint();
                            for (id, tags) in tagged {
                                if let Some(hit) = network::match_tags(&tags) {
                                    if tx.send(Event::Matched(id, hit)).is_err() {
                                        break;
                                    }
                                    ctx.request_repaint()
                                }
                            }
                        });
                    }
                }
            }
            Event::Matched(id, hit) => {
                let info = &mut self.p.meta[&id];
                if info.is_object()
                    && info["edited"] != true
                    && info["source"].as_str().is_none_or(|s| s.is_empty())
                {
                    let fields = hit.meta();
                    for key in ["album", "album_id", "artist_id", "source", "cover_url"] {
                        if info[key].is_null() || info[key] == "" {
                            info[key] = fields[key].clone();
                        }
                    }
                    info["info_url"] = json!(hit.url);
                    self.p.dirty = true;
                    self.p.refilter();
                }
            }
            Event::Probed => {
                self.probing = false;
                self.p.refilter()
            }
            Event::Meta(id, mut tags) => {
                if let Some(map) = self.p.meta[&id].as_object() {
                    for (k, v) in map {
                        if !matches!(k.as_str(), "scanned" | "streams" | "duration" | "bit_rate")
                            && !v.is_null()
                            && v != ""
                        {
                            tags[k] = v.clone()
                        }
                    }
                }
                self.p.meta[id] = tags;
                self.p.dirty = true;
            }
            Event::Wave(n, p, b) if n == self.player.state_id => {
                self.player.waves = (p, b);
                self.wave.2 = 0.;
            }
            Event::Ready(n, r, dur, pause) if n == self.player.state_id => {
                self.player.pending = false;
                self.player.duration = dur;
                match r {
                    Ok(p) => {
                        self.player.src = p.to_string_lossy().into_owned();
                        self.replay(self.player.offset.min(dur.max(0.)), pause)
                    }
                    Err(e) => {
                        self.say(e);
                        self.player.reset()
                    }
                }
            }
            Event::Results(id, r) if id == self.search_id => {
                self.loading = false;
                match r {
                    Ok(hits) => self.results = hits,
                    Err(e) => self.say(e),
                }
            }
            Event::Download(preview, id, r) => {
                if !preview {
                    self.downloads = self.downloads.saturating_sub(1);
                }
                if preview && id != self.preview_id {
                    return;
                }
                match r {
                    Ok((path, hit)) if preview => {
                        self.preview_hit = Some(hit);
                        self.player.reset();
                        self.remote_id = None;
                        self.player.path = path.to_string_lossy().into_owned();
                        self.player.preview = true;
                        self.prepare(0., false);
                        self.notice.clear()
                    }
                    Ok((path, hit)) => {
                        let path = path.to_string_lossy().into_owned();
                        let meta = hit.meta();
                        self.fields_from_download(&path, meta);
                        self.p.recent = Some(path);
                        self.scan();
                        self.say(format!("Saved {}", hit.title))
                    }
                    Err(e) => {
                        if preview {
                            self.preview_name.clear()
                        }
                        self.say(e)
                    }
                }
            }
            Event::Artwork(key, Some(img)) => {
                if self.art.len() >= 180 {
                    self.art.clear();
                    self.art_queue.clear()
                }
                self.art.insert(
                    key.clone(),
                    self.ctx.load_texture(key, img, TextureOptions::LINEAR),
                );
            }
            Event::Imported(r) => {
                match r {
                    Ok(n) => self.say(format!("Added {n} items")),
                    Err(e) => self.say(e),
                }
                self.scan()
            }
            Event::Export(fid, path, replaced, r) => match r {
                Ok(()) => {
                    let name = path.to_string_lossy();
                    let mut info = self.p.meta[&fid].clone();
                    if !info.is_object() {
                        info = json!({})
                    }
                    if replaced {
                        info["original"] = json!(fid);
                        self.p.settings.fx = Default::default()
                    } else {
                        info["title"] =
                            json!(path.file_stem().unwrap_or_default().to_string_lossy());
                    }
                    info["scanned"] = json!(false);
                    self.fields_from_download(&name, info);
                    self.p.recent = Some(name.into_owned());
                    self.scan();
                    self.say("Saved song")
                }
                Err(e) => self.say(e),
            },
            Event::Message(s) => self.say(s),
            Event::Notes(s) => self.notes = s,
            _ => {}
        }
    }
    pub fn fields_from_download(&mut self, p: &str, meta: serde_json::Value) {
        if let Ok(fid) = library::file_id(Path::new(p)) {
            self.p.meta[&fid] = meta;
            self.p.dirty = true;
        }
    }
    pub fn poll(&mut self) {
        if self.updates.poll(self.p.settings.update_minutes, &self.ctx) {
            self.say("Update ready. Quit Stash to install or restart from Settings.")
        }
        while let Ok(e) = self.rx.try_recv() {
            self.event(e)
        }
        if let Some(rx) = &self.hot
            && let Ok(s) = rx.try_recv()
        {
            self.action(&s)
        }
        if let Some(s) = desktop::tray_action() {
            self.action(&s)
        }
        if let Some(rx) = &self.sessions
            && let Ok(items) = rx.try_recv()
        {
            self.remote = items;
            if self.remote_id.is_none() && !self.player.active() && self.player.path.is_empty() {
                self.remote_id = self
                    .remote
                    .iter()
                    .find(|t| t.playing)
                    .map(|t| t.app.clone());
            }
        }
        if !self.test
            && self.dialog == Dialog::None
            && !self.scanning
            && self.last_scan.elapsed() > Duration::from_secs(7)
        {
            self.scan()
        }
        if self.p.dirty && self.last_write.elapsed() > Duration::from_secs(2) {
            self.save()
        }
        if self.fx_at.is_some_and(|t| Instant::now() >= t) {
            self.fx_at = None;
            if !self.player.path.is_empty() && !self.player.video && !self.player.preview {
                self.prepare(
                    self.player.pos(),
                    self.player.paused && !self.player.pending,
                )
            }
        }
        if self.player.ended() {
            self.skip(1, true)
        }
        self.player.frame(&self.ctx);
        if self.search_when.is_some_and(|t| Instant::now() >= t) {
            self.search_when = None;
            if self.p.rows.is_empty() && !self.p.query.is_empty() && !self.is_url() {
                self.search(self.p.query.clone(), false)
            }
        }
    }
    pub fn is_url(&self) -> bool {
        let q = self.p.query.trim();
        q.starts_with("https://") || q.starts_with("http://") || q.starts_with("spotify:")
    }
    pub fn ask_delete(&mut self) {
        if self.p.selected.is_empty() {
            return;
        }
        let mut warning = String::new();
        let mut others = std::collections::BTreeSet::new();
        for i in self.p.selected.iter().filter_map(|p| self.p.find(p)) {
            if i.linked && warning.is_empty() {
                warning = format!(
                    "This includes original files in {}.",
                    Path::new(&i.path).parent().unwrap().display()
                );
            }
            if i.links > 1
                && let Ok(paths) =
                    library::same_file(self.p.settings.library.clone(), i.path.clone().into())
            {
                others.extend(paths.into_iter().filter(|p| !self.p.selected.contains(p)));
            }
        }
        if !others.is_empty() {
            warning.push_str(&format!(
                " {} other linked paths will remain on disk.",
                others.len()
            ))
        }
        self.delete_warning = warning;
        self.dialog = Dialog::Delete;
    }
    pub fn delete(&mut self) {
        let files = self.p.selected.clone();
        if files.contains(&self.player.path) {
            self.player.reset()
        }
        match trash::delete_all(&files) {
            Ok(()) => {
                for f in files {
                    self.p.favs.remove(&self.p.key(&f));
                }
                self.p.dirty = true;
                self.scan()
            }
            Err(e) => self.say(e),
        }
    }
    pub fn keys(&mut self, ctx: &Context) {
        let ctrl = ctx.input(|i| i.modifiers.command);
        let key = |k| ctx.input(|i| i.key_pressed(k));
        if key(Key::Escape) {
            if self.dialog != Dialog::None {
                self.dialog = Dialog::None
            } else if self.online || !self.p.query.is_empty() {
                self.back()
            } else if self.tray.is_some() {
                self.hidden = true;
                ctx.send_viewport_cmd(ViewportCommand::Visible(false))
            }
            return;
        }
        if self.dialog != Dialog::None {
            return;
        }
        if ctrl && key(Key::F) {
            self.focus = true
        }
        if ctrl && key(Key::D) {
            self.grab()
        }
        if ctx.wants_keyboard_input() && !self.p.query.is_empty() {
            return;
        }
        if key(Key::Space) {
            ctx.input_mut(|i| {
                i.events
                    .retain(|e| !matches!(e,EventInput::Text(s) if s==" "))
            });
            self.toggle()
        }
        if key(Key::Delete) {
            self.ask_delete()
        }
        if ctrl && key(Key::A) {
            self.p.selected = self
                .p
                .rows
                .iter()
                .map(|n| self.p.files.items[*n].path.clone())
                .collect()
        }
        if ctrl && key(Key::C) && ctx.input(|i| i.modifiers.shift) {
            ctx.copy_text(self.p.selected.join("\r\n"))
        } else if ctrl
            && key(Key::C)
            && let Err(e) = desktop::transfer(&self.p.selected, false)
        {
            self.say(e)
        }
        if key(Key::F2)
            && let Some(i) = self.p.selected()
        {
            self.draft = i.name.clone();
            self.dialog = Dialog::Name("Rename".into(), View::default())
        }
        if key(Key::Enter)
            && self.p.query.is_empty()
            && let Some(i) = self.p.selected().cloned()
        {
            self.play(&i)
        }
        if !self.p.rows.is_empty() && (key(Key::ArrowUp) || key(Key::ArrowDown)) {
            let i = self
                .p
                .rows
                .iter()
                .position(|n| self.p.selected.contains(&self.p.files.items[*n].path))
                .unwrap_or(0);
            let i = if key(Key::ArrowUp) {
                i.saturating_sub(1)
            } else {
                (i + 1).min(self.p.rows.len() - 1)
            };
            self.select(i, false, false);
            let y = i as f32 * 62.;
            self.scroll = self
                .scroll
                .min(y)
                .max(y - ctx.screen_rect().height() + 350.);
        }
    }
    fn verify(&mut self, ctx: &Context) {
        if self.quit {
            return;
        }
        if self.scanning || (self.probing && self.capture >= 2) {
            return;
        }
        self.step += 1;
        if self.capture < 11 && self.step == 12 {
            ctx.send_viewport_cmd(ViewportCommand::Screenshot(Default::default()))
        }
        if let Some(img) = ctx.input(|i| {
            i.events.iter().find_map(|e| {
                if let EventInput::Screenshot { image, .. } = e {
                    Some(image.clone())
                } else {
                    None
                }
            })
        }) {
            let bytes = img
                .pixels
                .iter()
                .flat_map(Color32::to_array)
                .collect::<Vec<_>>();
            image::save_buffer(
                self.p.dir.join(
                    [
                        "native.png",
                        "effects.png",
                        "settings.png",
                        "info.png",
                        "filtered.png",
                        "compact.png",
                        "artist.png",
                        "album.png",
                        "favourites.png",
                        "videos.png",
                        "wide.png",
                    ][self.capture],
                ),
                &bytes,
                img.width() as _,
                img.height() as _,
                image::ColorType::Rgba8,
            )
            .unwrap();
            self.step = 0;
            self.capture += 1;
            match self.capture {
                1 => {
                    assert_eq!(self.p.rows.len(), 3);
                    self.dialog = Dialog::Sound;
                    return;
                }
                2 => {
                    self.dialog = Dialog::Settings;
                    return;
                }
                3 => {
                    let item = self.p.selected().unwrap().clone();
                    let m = &self.p.meta[&item.fid];
                    assert_eq!(m["duration"], 1.);
                    assert!(m["bit_rate"].as_f64().unwrap() >= 128000.);
                    self.info(&item);
                    return;
                }
                4 => {
                    self.dialog = Dialog::None;
                    self.p.query = "signal".into();
                    self.p.refilter();
                    return;
                }
                5 => {
                    assert_eq!(self.p.rows.len(), 1);
                    self.open_view(View::new("cat", "Songs", "House"));
                    ctx.send_viewport_cmd(ViewportCommand::InnerSize(vec2(1120., 660.)));
                    return;
                }
                6 => {
                    assert_eq!(self.p.rows.len(), 2);
                    ctx.send_viewport_cmd(ViewportCommand::InnerSize(vec2(1380., 820.)));
                    self.online = true;
                    self.page = "artist:1".into();
                    self.results = (1..5)
                        .map(|n| network::Hit {
                            artist: "Test artist".into(),
                            title: format!("Track {n}"),
                            album: format!("Album {n}"),
                            source: "Deezer".into(),
                            artist_id: 1,
                            album_id: n,
                            ..Default::default()
                        })
                        .collect();
                    return;
                }
                7 => {
                    self.history
                        .push((self.page.clone(), self.results.clone(), true, self.scroll));
                    self.page = "album:1".into();
                    return;
                }
                8 => {
                    self.back();
                    assert_eq!(self.page, "artist:1");
                    self.open_view(View::new("fav", "", ""));
                    assert_eq!(self.p.rows.len(), 1);
                    let n = self.p.rows[0];
                    self.p.files.items[n].linked = true;
                    self.ask_delete();
                    assert!(self.delete_warning.contains("original"));
                    self.dialog = Dialog::None;
                    self.p.files.items[n].linked = false;
                    return;
                }
                9 => {
                    self.open_view(View::new("kind", "Videos", ""));
                    return;
                }
                10 => {
                    assert!(self.p.rows.is_empty());
                    self.open_view(View::new("kind", "Songs", ""));
                    ctx.send_viewport_cmd(ViewportCommand::InnerSize(vec2(1580., 880.)));
                    return;
                }
                _ => {}
            }
            self.p.query = "signal".into();
            self.p.refilter();
            assert_eq!(self.p.rows.len(), 1);
            let item = self.p.selected().unwrap().clone();
            self.play(&item);
            self.p.query.clear();
            self.p.refilter();
        }
        if self.capture == 11
            && self.player.active()
            && self.player.pos() > 0.06
            && !self.player.waves.0.is_empty()
        {
            self.player.toggle();
            assert!(self.player.paused);
            self.player.seek(0.5).unwrap();
            self.player.toggle();
            assert!(self.player.active());
            self.player.reset();
            self.capture = 12;
            self.player.path = self.p.dir.join("test.mp4").to_string_lossy().into_owned();
            self.player.video = true;
            self.prepare(0., false);
            return;
        }
        if self.capture == 12 && self.player.visual.is_some() && self.player.pos() > 0.16 {
            self.player.toggle();
            let before = self.player.pos();
            assert!(before > 0.1);
            self.player.seek(1.).unwrap();
            assert!(self.player.paused);
            self.capture = 13;
            return;
        }
        if self.capture == 13 && self.player.visual.is_some() {
            assert_eq!(self.player.pos(), 1.);
            self.player.toggle();
            assert!(self.player.active());
            fs::write(self.p.dir.join("passed.txt"),"Eleven captures, silent video playback and seeking, waveform, album and artist navigation, linked deletion warning, favourites, metadata, library, filtering, playback, pause, seek and resume passed").unwrap();
            self.close()
        }
        assert!(
            self.step < 700,
            "Timed out during verification {}",
            self.capture
        );
        ctx.request_repaint_after(Duration::from_millis(16))
    }
}
use eframe::egui::Event as EventInput;
impl eframe::App for App {
    fn update(&mut self, ctx: &Context, _: &mut eframe::Frame) {
        self.poll();
        if self.hidden && self.step == 0 && self.tray.is_some() {
            ctx.send_viewport_cmd(ViewportCommand::Visible(false));
            self.step = 1;
        }
        if ctx.input(|i| i.viewport().close_requested()) && !self.quit {
            if self.p.settings.close_action == "quit" || self.tray.is_none() {
                if self.downloads > 0 {
                    ctx.send_viewport_cmd(ViewportCommand::CancelClose);
                    self.close()
                }
            } else {
                ctx.send_viewport_cmd(ViewportCommand::CancelClose);
                if self.p.settings.close_action == "minimise" {
                    ctx.send_viewport_cmd(ViewportCommand::Minimized(true))
                } else {
                    self.hidden = true;
                    ctx.send_viewport_cmd(ViewportCommand::Visible(false))
                }
            }
        }
        self.keys(ctx);
        let dropped = ctx.input(|i| {
            i.raw
                .dropped_files
                .iter()
                .filter_map(|f| f.path.clone())
                .collect::<Vec<PathBuf>>()
        });
        self.import(dropped);
        CentralPanel::default()
            .frame(Frame::NONE.fill(BLACK))
            .show(ctx, |ui| {
                if self.dialog != Dialog::None {
                    ui.disable();
                    ui.set_opacity(1.);
                }
                self.window(ui);
            });
        self.dialogs(ctx);
        if self.test {
            self.verify(ctx)
        }
        ctx.request_repaint_after(Duration::from_millis(
            if self.player.active() || self.energy > 0.01 || self.loading {
                16
            } else {
                150
            },
        ));
    }
    fn on_exit(&mut self, _: Option<&eframe::glow::Context>) {
        self.save();
        self.player.reset();
        self.updates.exit();
    }
}
