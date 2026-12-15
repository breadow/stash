use crate::{
    app::{App, Dialog, Event},
    desktop, library, network,
    player::{self, Fx, PRESETS},
    profile::View,
    skin::*,
};
use eframe::egui::*;
use serde_json::json;
use std::{
    fs,
    path::Path,
    time::{Duration, Instant},
};
fn entry(ui: &mut Ui, r: Rect, v: &mut String, hint: &str) -> Response {
    fill(ui.painter(), r, 9., rgb(0x1c1f26));
    ui.put(
        r.shrink2(vec2(12., 5.)),
        TextEdit::singleline(v)
            .frame(false)
            .desired_width(r.width() - 24.)
            .font(font(14., "regular"))
            .hint_text(hint)
            .vertical_align(Align::Center),
    )
}
impl App {
    pub fn dialogs(&mut self, ctx: &Context) {
        let d = self.dialog.clone();
        if d == Dialog::None {
            return;
        }
        let screen = ctx.screen_rect();
        let size = match d {
            Dialog::Settings => vec2(740., 540.),
            Dialog::Sound => vec2(380., 509.),
            Dialog::Info => vec2(880., 730_f32.min(screen.height() - 16.)),
            Dialog::Video => vec2(960., 590.),
            _ => vec2(450., 215.),
        };
        let mut modal = Modal::new(Id::new("stash_modal"))
            .frame(Frame::NONE)
            .backdrop_color(alpha(Color32::BLACK, 110));
        if d == Dialog::Sound {
            modal = modal
                .area(
                    Area::new(Id::new("sound_modal"))
                        .order(Order::Foreground)
                        .anchor(Align2::RIGHT_BOTTOM, vec2(-82., -104.))
                        .movable(false)
                        .sense(Sense::hover()),
                )
                .backdrop_color(Color32::TRANSPARENT)
        }
        let response = modal.show(ctx, |ui| {
            ui.set_min_size(size);
            ui.set_max_size(size);
            let r = Rect::from_min_size(ui.min_rect().min, size);
            let p = ui.painter().clone();
            fill(
                &p,
                r,
                if d == Dialog::Sound { 22. } else { 10. },
                rgb(0x13151a),
            );
            match d.clone() {
                Dialog::Sound => self.sound(ui, r),
                Dialog::Settings => self.settings(ui, r),
                Dialog::Info => self.info_panel(ui, r),
                Dialog::Video => {
                    if let Some(tex) = &self.player.visual {
                        p.image(
                            tex.id(),
                            rc(r.left(), r.top(), 960., 540.),
                            rc(0., 0., 1., 1.),
                            Color32::WHITE,
                        );
                    }
                    if button(
                        ui,
                        rc(r.left() + 26., r.bottom() - 43., 94., 34.),
                        if self.player.active() {
                            "Pause"
                        } else {
                            "Play"
                        },
                        false,
                    ) {
                        self.toggle()
                    }
                    let mut value = self.player.pos() as f32;
                    if slider(
                        ui,
                        rc(r.left() + 135., r.bottom() - 43., 680., 34.),
                        &mut value,
                        0.,
                        self.player.duration.max(1.) as f32,
                    ) {
                        let _ = self.player.seek(value as f64);
                    }
                    if button(
                        ui,
                        rc(r.right() - 112., r.bottom() - 43., 94., 34.),
                        "Done",
                        true,
                    ) {
                        self.dialog = Dialog::None
                    }
                }
                _ => self.prompt(ui, r, d.clone()),
            }
        });
        if response.should_close() && self.dialog == d {
            self.dialog = Dialog::None;
            self.p.dirty = true
        }
    }
    fn prompt(&mut self, ui: &mut Ui, r: Rect, d: Dialog) {
        let x = r.left() + 22.;
        let y = r.top();
        let p = ui.painter().clone();
        let (head, detail, action) = match &d {
            Dialog::Delete => (
                "Move to Recycle Bin?",
                format!(
                    "{} selected file(s) will be removed from disk.",
                    self.p.selected.len()
                ),
                "Delete",
            ),
            Dialog::DeleteFolder(v) => (
                "Delete folder?",
                format!("Move {} and its contents to the Recycle Bin?", v.label()),
                "Delete",
            ),
            Dialog::Replace => (
                "Replace song?",
                "The original will be kept so you can restore it later.".into(),
                "Replace",
            ),
            Dialog::Quit => ("Quit Stash?", "Active downloads will stop.".into(), "Quit"),
            Dialog::Move(link) => (
                if *link {
                    "Link to another folder"
                } else {
                    "Move to folder"
                },
                "Use / to create nested folders.".into(),
                "Done",
            ),
            Dialog::Name(name, _) => (name.as_str(), String::new(), "Done"),
            _ => return,
        };
        label(&p, x, y + 32., 404., head, 21., "bold", TEXT, 0.);
        txt(&p, x, y + 73., 408., &detail, 14., LIGHT);
        if d == Dialog::Delete {
            let g = p.layout(
                self.delete_warning.clone(),
                font(13., "regular"),
                LIGHT,
                400.,
            );
            p.galley(pos2(x, y + 93.), g, LIGHT);
        }
        let mut enter = false;
        if matches!(d, Dialog::Move(_) | Dialog::Name(_, _)) {
            let res = entry(ui, rc(x, y + 93., 406., 36.), &mut self.draft, "Name");
            res.request_focus();
            enter = ui.input(|i| i.key_pressed(Key::Enter));
        }
        if button(
            ui,
            rc(r.right() - 220., y + 159., 90., 35.),
            "Cancel",
            false,
        ) {
            self.dialog = Dialog::None
        }
        if button(ui, rc(r.right() - 121., y + 159., 99., 35.), action, true) || enter {
            let result = (|| -> std::io::Result<()> {
                match d {
                    Dialog::Delete => self.delete(),
                    Dialog::Quit => {
                        self.quit = true;
                        self.ctx.send_viewport_cmd(ViewportCommand::Close)
                    }
                    Dialog::Replace => self.export(true),
                    Dialog::DeleteFolder(v) => {
                        let path = self.p.folder(&v.kind, &v.folder)?;
                        trash::delete(path).map_err(std::io::Error::other)?;
                        self.open_view(View::new("kind", &v.kind, ""));
                        self.scan()
                    }
                    Dialog::Move(link) => {
                        let k = self
                            .p
                            .selected()
                            .map(|i| i.kind.clone())
                            .unwrap_or_default();
                        self.p
                            .move_items(&k, &self.draft, if link { "link" } else { "move" })?;
                        self.scan()
                    }
                    Dialog::Name(name, v) => {
                        match name.as_str() {
                            "Rename" => self.p.rename(&self.draft)?,
                            "Rename folder" => {
                                self.p.rename_dir(&v, &self.draft)?;
                                self.open_view(View::new("kind", &v.kind, ""));
                            }
                            _ => {
                                let cat =
                                    library::clean_path(&format!("{}/{}", v.folder, self.draft))?;
                                fs::create_dir_all(self.p.folder(&v.kind, &cat)?)?
                            }
                        }
                        self.scan()
                    }
                    _ => {}
                }
                Ok(())
            })();
            if let Err(e) = result {
                self.say(e)
            }
            self.dialog = Dialog::None;
        }
    }
    fn sound(&mut self, ui: &mut Ui, r: Rect) {
        let p = ui.painter().clone();
        let x = r.left() + 20.;
        let y = r.top();
        gradient(&p, r, 22., rgb(0x1b1c21), rgb(0x101114), (0., 1.));
        glow(
            &p.with_clip_rect(r.shrink(1.)),
            pos2(x + 24., y + 3.),
            230.,
            self.accent,
            32,
        );
        txt(&p, x, y + 36., 136., "Sound", 17., TEXT);
        let mut fx = self.p.settings.fx;
        if button(ui, rc(x + 273., y + 19., 66., 31.), "Reset", false) {
            fx = Fx::default()
        }
        for (i, title) in PRESETS.iter().enumerate() {
            let boxr = rc(
                x + (i % 3) as f32 * 115.,
                y + 63. + (i / 3) as f32 * 35.,
                109.,
                29.,
            );
            let res = ui
                .allocate_rect(boxr, Sense::click())
                .on_hover_cursor(CursorIcon::PointingHand);
            let selected = fx == Fx::preset(i);
            fill(
                &p,
                boxr,
                15.,
                if selected {
                    TEXT
                } else if res.hovered() {
                    white(38)
                } else {
                    white(15)
                },
            );
            p.rect_stroke(boxr, 15., Stroke::new(1_f32, white(25)), StrokeKind::Inside);
            center(&p, boxr, title, 12., if selected { BLACK } else { TEXT });
            if res.clicked() {
                fx = Fx::preset(i)
            }
        }
        let mut values = [
            (fx.speed * 100.) as f32,
            fx.pitch as _,
            fx.reverb as _,
            fx.bass as _,
            fx.muffle as _,
            fx.spin as _,
            fx.radio as _,
            fx.karaoke as _,
        ];
        for (i, key) in [
            "Speed", "Pitch", "Reverb", "Bass", "Muffle", "8D spin", "Radio", "Karaoke",
        ]
        .iter()
        .enumerate()
        {
            let at = y + 221. + 25. * i as f32;
            let v = &mut values[i];
            let (lo, hi) = match i {
                0 => (50., 160.),
                1 => (-12., 12.),
                _ => (0., 100.),
            };
            txt(&p, x, at, 62., key, 14., FAINT);
            slider(ui, rc(x + 59., at - 12., 220., 24.), v, lo, hi);
            *v = v.round();
            let disp = if i == 0 {
                format!("{:.2}x", *v / 100.)
            } else if i == 1 {
                format!("{}", *v as i32)
            } else if *v == 0. {
                "Off".to_string()
            } else {
                format!("{}%", *v as i32)
            };
            label(
                &p,
                r.right() - 20.,
                at,
                62.,
                &disp,
                14.,
                "regular",
                TEXT,
                1.,
            );
        }
        fx.speed = values[0] as f64 / 100.;
        fx.pitch = values[1] as _;
        fx.reverb = values[2] as _;
        fx.bass = values[3] as _;
        fx.muffle = values[4] as _;
        fx.spin = values[5] as _;
        fx.radio = values[6] as _;
        fx.karaoke = values[7] as _;
        if button(
            ui,
            rc(x, y + 415., 340., 29.),
            "Keep original pitch when changing speed",
            !fx.follow,
        ) {
            fx.follow = !fx.follow
        }
        if fx != self.p.settings.fx {
            self.p.settings.fx = fx;
            self.p.dirty = true;
            self.fx_at = Some(Instant::now() + Duration::from_millis(260))
        }
        if button(ui, rc(x, y + 456., 165., 35.), "Save as new", true) {
            self.export(false);
            self.dialog = Dialog::None
        }
        let selected = self
            .p
            .find(&self.player.path)
            .or_else(|| self.p.selected())
            .cloned();
        let original = selected
            .as_ref()
            .and_then(|i| self.p.meta[&i.fid]["original"].as_str())
            .map(str::to_owned);
        if button(
            ui,
            rc(x + 174., y + 456., 166., 35.),
            if original.is_some() {
                "Restore original"
            } else {
                "Replace song"
            },
            false,
        ) {
            if let (Some(fid), Some(i)) = (original, selected) {
                let src = self.p.dir.join("originals").join(format!("{fid}.mp3"));
                self.player.reset();
                let res = (|| -> std::io::Result<()> {
                    let mut tmp =
                        tempfile::NamedTempFile::new_in(Path::new(&i.path).parent().unwrap())?;
                    std::io::copy(&mut fs::File::open(src)?, &mut tmp)?;
                    tmp.persist(&i.path)?;
                    Ok(())
                })();
                if res.is_ok() {
                    let mut meta = self.p.meta[&i.fid].clone();
                    meta["original"] = json!(null);
                    self.fields_from_download(&i.path, meta);
                }
                self.after(res);
                self.dialog = Dialog::None
            } else {
                self.dialog = Dialog::Replace
            }
        }
    }
    fn settings(&mut self, ui: &mut Ui, r: Rect) {
        let p = ui.painter().clone();
        let x = r.left() + 28.;
        let y = r.top();
        let c = self.accent;
        fill(&p, r, 10., BLACK);
        glow(&p.with_clip_rect(r), pos2(x + 50., y), 345., c, 66);
        glow(&p.with_clip_rect(r), r.right_bottom(), 340., partner(c), 45);
        label(&p, x, y + 40., 310., "Settings", 28., "bold", TEXT, 0.);
        for (i, title) in ["Settings", "Patch notes"].iter().enumerate() {
            let a = rc(
                r.right() - 233. + i as f32 * 94.,
                y + 23.,
                if i == 0 { 88. } else { 111. },
                33.,
            );
            let on = self.notes_open == (i == 1);
            fill(&p, a, 17., if on { TEXT } else { white(16) });
            center(&p, a, title, 13., if on { BLACK } else { TEXT });
            if ui.allocate_rect(a, Sense::click()).clicked() {
                self.notes_open = i == 1;
                if self.notes_open && self.notes.is_empty() {
                    self.notes = "Loading…".into();
                    self.job(|| {
                        Event::Notes(
                            network::json_url(
                                "https://api.github.com/repos/breadow/stash/releases",
                            )
                            .ok()
                            .and_then(|v| {
                                v.as_array().map(|rs| {
                                    rs.iter()
                                        .map(|r| {
                                            format!(
                                                "{}\n{}\n",
                                                r["tag_name"].as_str().unwrap_or_default(),
                                                r["body"].as_str().unwrap_or_default()
                                            )
                                        })
                                        .collect::<Vec<_>>()
                                        .join("\n")
                                })
                            })
                            .unwrap_or_else(|| "Couldn't load patch notes.".into()),
                        )
                    })
                }
            }
        }
        let area = rc(x, y + 71., 684., 394.);
        ui.scope_builder(UiBuilder::new().max_rect(area), |ui| {
            ScrollArea::vertical()
                .id_salt(if self.notes_open { "notes" } else { "settings" })
                .max_height(area.height())
                .auto_shrink([false, false])
                .show(ui, |ui| {
                    self.settings_body(ui, c);
                });
        });
        if button(
            ui,
            rc(r.right() - 138., r.bottom() - 57., 110., 35.),
            "Done",
            true,
        ) {
            self.save();
            self.dialog = Dialog::None
        }
    }
    fn settings_body(&mut self, ui: &mut Ui, c: Color32) {
        ui.set_min_width(666.);
        if self.notes_open {
            ui.label(&self.notes);
            return;
        }
        let (bounds, _) = ui.allocate_exact_size(vec2(668., 888.), Sense::hover());
        let x = bounds.left();
        let y = bounds.top();
        let p = ui.painter().clone();
        let dim = mix(FAINT, c, 0.2);
        for (top, h, s) in [
            (0., 232., "LIBRARY"),
            (262., 216., "GENERAL"),
            (508., 97., "UPDATES"),
            (635., 175., "KEYBOARD SHORTCUTS"),
        ] {
            txt(&p, x + 4., y + 17. + top, 440., s, 11., dim);
            glass(&p, rc(x, y + top + 30., 668., h), 16.);
        }
        for (dy,name,desc) in [(55.,"Library folder",self.p.settings.library.display().to_string()),
(136.,"Hidden from the sidebar",if self.p.settings.hidden.is_empty(){"Nothing hidden yet. Right-click a type or folder on the left to hide it.".to_owned()}else{self.p.settings.hidden.iter().cloned().collect::<Vec<_>>().join(", ")}),
(200.,"Linked folders","Show another folder (like your clips) here without moving anything into the library.".into()),
(319.,"Start with Windows","Stash waits in the tray, so the hotkey works straight away.".into()),
(383.,"Pause Spotify and the browser when Stash plays","So two songs never play over each other.".into()),
(448.,"When you close the window","Choose what happens to playback and downloads.".into()),
(566.,"Check for updates",self.updates.status.clone()),
(692.,"Open Stash","Global shortcut. Changes take effect after restart.".into()),
(762.,"Download what's playing","Save the track playing in Spotify or your browser.".into())]{
 txt(&p,x+18.,y+dy,490.,name,14.,TEXT);let gal=p.layout(desc,font(13.,"regular"),dim,if dy==55.{426.}else if dy==566.{300.}else{462.});p.galley(pos2(x+18.,y+dy+11.),gal,dim);
 }
        let intervals = crate::update::INTERVALS;
        let minutes = &mut self.p.settings.update_minutes;
        let current = intervals
            .iter()
            .find(|(n, _)| n == minutes)
            .map(|(_, label)| *label)
            .unwrap_or("Custom");
        ui.scope_builder(
            UiBuilder::new().max_rect(rc(x + 334., y + 561., 164., 35.)),
            |ui| {
                ComboBox::from_id_salt("updates")
                    .width(161.)
                    .selected_text(current)
                    .show_ui(ui, |ui| {
                        for (n, label) in intervals {
                            if ui.selectable_value(minutes, n, label).changed() {
                                self.p.dirty = true;
                            }
                        }
                    });
            },
        );
        let ready = self.updates.ready();
        let label = if ready {
            "Restart now"
        } else if self.updates.busy() {
            "Checking…"
        } else {
            "Check now"
        };
        if button(ui, rc(x + 509., y + 559., 143., 35.), label, ready) {
            if ready {
                if self.downloads == 0 {
                    self.updates.restart = true;
                    self.close()
                } else {
                    self.updates.status = "Wait for active downloads before restarting.".into()
                }
            } else {
                self.updates.start(true, ui.ctx())
            }
        }
        for offset in [114., 177., 355., 419., 733.] {
            line(&p, x + 18., y + offset, x + 650., y + offset, white(20))
        }
        if button(ui, rc(x + 485., y + 57., 67., 35.), "Open", false) {
            desktop::open(&self.p.settings.library)
        }
        if button(ui, rc(x + 560., y + 57., 93., 35.), "Change…", false) {
            self.change_root()
        }
        if !self.p.settings.hidden.is_empty()
            && button(ui, rc(x + 553., y + 127., 100., 35.), "Show all", false)
        {
            self.p.settings.hidden.clear();
            self.p.dirty = true;
            self.scan()
        }
        if button(
            ui,
            rc(x + 532., y + 200., 121., 35.),
            "Link a folder…",
            false,
        ) {
            self.link()
        }
        for (idx, on) in [self.p.settings.startup, self.p.settings.pause_others]
            .into_iter()
            .enumerate()
        {
            let a = rc(x + 608., y + 316. + idx as f32 * 64., 46., 26.);
            fill(&p, a, 13., if on { c } else { TEXT });
            p.circle_filled(
                pos2(a.left() + if on { 33. } else { 13. }, a.center().y),
                10.,
                if on { TEXT } else { LIGHT },
            );
            if ui
                .allocate_rect(a, Sense::click())
                .on_hover_cursor(CursorIcon::PointingHand)
                .clicked()
            {
                if idx == 0 {
                    match desktop::startup(!on) {
                        Ok(()) => self.p.settings.startup = !on,
                        Err(e) => self.say(e),
                    }
                } else {
                    self.p.settings.pause_others = !on
                }
                self.p.dirty = true
            }
        }
        let close = &mut self.p.settings.close_action;
        if button(
            ui,
            rc(x + 462., y + 441., 190., 35.),
            match close.as_str() {
                "quit" => "Quit Stash",
                "minimise" => "Minimise to the taskbar",
                _ => "Hide in the tray",
            },
            false,
        ) {
            *close = match close.as_str() {
                "quit" => "tray",
                "tray" => "minimise",
                _ => "quit",
            }
            .into();
            self.p.dirty = true
        }
        for (top, value) in [
            (689., &mut self.p.settings.hotkey),
            (759., &mut self.p.settings.grab_hotkey),
        ] {
            if entry(ui, rc(x + 468., y + top, 182., 34.), value, "Shortcut").changed() {
                self.p.dirty = true
            }
        }
    }
    fn info_panel(&mut self, ui: &mut Ui, r: Rect) {
        let Some(i) = self.p.selected().cloned() else {
            self.dialog = Dialog::None;
            return;
        };
        let p = ui.painter().clone();
        let x = r.left() + 28.;
        let y = r.top();
        let b = x + 282.;
        let color = rgb(0x13151a);
        fill(&p, r, 9., color);
        let title = self.p.title(&i);
        let art = if let Some(path) = self.cover.clone() {
            self.texture(&path, &path, path.starts_with("https://"))
        } else {
            self.art_for(&i)
        };
        crate::window::art(&p, rc(x, y + 24., 250., 250.), art, &title, 18., 74.);
        txt(&p, x, y + 302., 250., &title, 21., TEXT);
        let m = &self.p.meta[&i.fid];
        let a = m["streams"]
            .as_array()
            .and_then(|v| v.iter().find(|a| a["codec_type"] == "audio"))
            .unwrap_or(&serde_json::Value::Null);
        let path = Path::new(&i.path);
        let mut format = path
            .extension()
            .unwrap_or_default()
            .to_string_lossy()
            .to_uppercase();
        if let Some(rate) = a["sample_rate"]
            .as_str()
            .and_then(|s| s.parse::<f32>().ok())
        {
            format.push_str(&format!(" · {} kHz", rate / 1000.));
        }
        match a["channels"].as_u64() {
            Some(1) => format.push_str(" · mono"),
            Some(2) => format.push_str(" · stereo"),
            _ => {}
        }

        for (n, (k, v)) in [
            ("Length", clock(m["duration"].as_f64().unwrap_or_default())),
            (
                "Quality",
                format!(
                    "{} kbps",
                    m["bit_rate"]
                        .as_u64()
                        .unwrap_or_else(|| m["bit_rate"].as_f64().unwrap_or_default() as u64)
                        / 1000
                ),
            ),
            ("Format", format),
            ("Size", size(i.size)),
            ("Added", age(&i)),
            ("In", format!("{} / {}", i.kind, i.category)),
            (
                "File",
                path.file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .into_owned(),
            ),
        ]
        .iter()
        .enumerate()
        {
            let row = y + 341. + 23. * n as f32;
            txt(&p, x, row, 54., k, 13., FAINT);
            txt(
                &p,
                x + 55.,
                row,
                195.,
                v.lines().next().unwrap_or(""),
                13.,
                TEXT,
            );
        }
        let folder = path.parent().unwrap_or(Path::new("")).to_string_lossy();
        let short = if folder.chars().count() > 28 {
            format!(
                "{}…{}",
                folder.chars().take(12).collect::<String>(),
                folder
                    .chars()
                    .skip(folder.chars().count() - 14)
                    .collect::<String>()
            )
        } else {
            folder.into_owned()
        };
        txt(&p, x + 55., y + 496., 195., &short, 13., TEXT);
        if button(ui, rc(x, y + 510., 154., 32.), "Show in Explorer", false) {
            desktop::reveal(Path::new(&i.path))
        }
        txt(&p, b, y + 31., 200., "DETAILS", 11., FAINT);
        txt(
            &p,
            b,
            y + 54.,
            538.,
            "Saved in Stash only. The music file itself is never changed.",
            14.,
            FAINT,
        );
        for (n, (k, title, hint)) in [
            ("title", "Title", "Title"),
            ("artist", "Artist", "Unknown"),
            ("album", "Album", "None"),
            ("genre", "Genre", "None"),
        ]
        .iter()
        .enumerate()
        {
            let row = y + 75. + 43. * n as f32;
            txt(&p, b, row + 17., 51., title, 13., FAINT);
            let mut val = self.fields[*k].as_str().unwrap_or_default().to_owned();
            if entry(ui, rc(b + 53., row, 489., 35.), &mut val, hint).changed() {
                self.fields[*k] = json!(val)
            }
        }
        if button(ui, rc(b + 46., y + 249., 131., 34.), "Change cover…", false)
            && let Some(path) = rfd::FileDialog::new()
                .add_filter("Cover", &["jpg", "png", "jpeg", "webp"])
                .pick_file()
        {
            self.cover = Some(path.to_string_lossy().into_owned())
        }
        if (self.cover.is_some()
            || self.fields["art"].is_string()
            || self.fields["cover_url"].is_string())
            && button(ui, rc(b + 369., y + 249., 154., 34.), "Remove cover", false)
        {
            self.cover = Some(String::new());
            self.fields["art"] = json!(null);
            self.fields["cover_url"] = json!(null)
        }
        if button(
            ui,
            rc(b + 186., y + 249., 177., 34.),
            "Use the file's own tags",
            false,
        ) {
            self.fields = player::probe(&i.path);
            self.cover = None
        }
        txt(&p, b, y + 317., 380., "LOOK IT UP ONLINE", 11., FAINT);
        txt(
            &p,
            b,
            y + 340.,
            540.,
            "Pick a release to fill in the details and cover. Review everything before saving.",
            13.,
            FAINT,
        );
        let res = entry(
            ui,
            rc(b, y + 377., 457., 45.),
            &mut self.info_query,
            "Search",
        );
        if button(ui, rc(b + 466., y + 377., 76., 45.), "Search", false)
            || res.lost_focus() && ui.input(|i| i.key_pressed(Key::Enter))
        {
            self.search(self.info_query.clone(), true)
        }
        let results = rc(b, y + 431., 540., r.height() - 502.);
        if self.loading {
            center(&p, results, "Searching…", 14., FAINT)
        }
        ui.scope_builder(UiBuilder::new().max_rect(results), |ui| {
            ScrollArea::vertical()
                .max_height(results.height())
                .show(ui, |ui| {
                    for hit in self.results.clone() {
                        if ui.selectable_label(false, hit.name()).clicked() {
                            for (k, v) in hit.meta().as_object().unwrap() {
                                self.fields[k] = v.clone()
                            }
                            if !hit.cover.is_empty() {
                                self.cover = Some(hit.cover);
                            }
                        }
                    }
                });
        });
        if button(
            ui,
            rc(r.right() - 224., r.bottom() - 55., 76., 35.),
            "Cancel",
            false,
        ) {
            self.dialog = Dialog::None
        }
        if button(
            ui,
            rc(r.right() - 140., r.bottom() - 55., 112., 35.),
            "Save",
            true,
        ) {
            if let Some(src) = self.cover.as_ref().filter(|s| !s.is_empty()) {
                let name = format!("cover-{}.jpg", i.fid);
                let dir = self.p.dir.join("art");
                let out = dir.join(&name);
                let result = (|| -> network::Result<()> {
                    fs::create_dir_all(dir)?;
                    if src.starts_with("https://") {
                        network::art(src, &out)?
                    } else {
                        image::open(src)?.thumbnail(900, 900).to_rgb8().save(&out)?
                    }
                    Ok(())
                })();
                if let Err(e) = result {
                    self.say(e);
                    return;
                }
                self.fields["art"] = json!(name);
                self.art.remove(&name);
                self.art_queue.remove(&name);
            }
            self.fields["edited"] = json!(true);
            self.p.meta[&i.fid] = self.fields.clone();
            self.p.dirty = true;
            self.dialog = Dialog::None;
            self.p.refilter();
            self.save()
        }
    }
}
