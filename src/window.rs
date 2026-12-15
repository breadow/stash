use crate::{
    app::{App, Dialog},
    desktop,
    library::{self, Item},
    network::Hit,
    paint,
    player::Fx,
    profile::View,
    skin::*,
    view,
};
use eframe::egui::*;
use std::{
    path::Path,
    time::{Duration, Instant},
};
fn scrolled(ui: &Ui, r: Rect, value: &mut f32, total: f32) {
    if ui.rect_contains_pointer(r) {
        *value -= ui.input(|i| i.smooth_scroll_delta.y)
    }
    *value = value.clamp(0., (total - r.height()).max(0.))
}
fn scrollthumb(ui: &mut Ui, r: Rect, value: &mut f32, total: f32) {
    let y = r.top();
    let h = r.height();
    let track = rc(r.right() - 6., y, 6., h);
    let t = (h / total.max(h)).min(1.);
    let size = (h * t).max(25.);
    let offset = if total > h {
        *value / (total - h) * (h - size)
    } else {
        0.
    };
    let res = ui.allocate_rect(track, Sense::click_and_drag());
    if (res.dragged() || res.clicked())
        && total > h
        && let Some(pt) = res.interact_pointer_pos()
    {
        *value = ((pt.y - y - size / 2.) / (h - size)).clamp(0., 1.) * (total - h)
    }
    fill(
        ui.painter(),
        rc(track.left(), y + offset, 6., size),
        3.,
        white(if res.hovered() { 76 } else { 34 }),
    );
}
pub fn art(p: &Painter, r: Rect, texture: Option<TextureId>, title: &str, radius: f32, size: f32) {
    if let Some(id) = texture {
        p.add(
            epaint::RectShape::filled(r, radius, Color32::WHITE)
                .with_texture(id, rc(0., 0., 1., 1.)),
        );
    } else {
        tile_art(p, r, title, radius, size)
    }
}
impl App {
    pub fn window(&mut self, ui: &mut Ui) {
        let rect = ui.ctx().screen_rect();
        let (w, h) = (rect.width(), rect.height());
        let painter = ui.painter().clone();
        let item = self.p.selected().cloned();
        let target = item
            .as_ref()
            .map(|i| tint(tile(&self.p.title(i))))
            .unwrap_or(GREEN);
        let f = if self.test {
            1.
        } else {
            (ui.input(|i| i.stable_dt) * 12.).min(1.)
        };
        if self.accent != target {
            self.accent = mix(self.accent, target, f);
            if self
                .accent
                .to_array()
                .iter()
                .zip(target.to_array())
                .all(|(&a, b)| a.abs_diff(b) < 7)
            {
                self.accent = target
            } else {
                ui.ctx().request_repaint()
            }
        }
        let c = self.accent;
        ambient(&painter, rect, c);
        let rail = rc(14., 10., 244., h - 124.);
        let detail = rc(w - 306., 10., 292., h - 124.);
        let bar = rc(14., h - 102., w - 28., 88.);
        glass(&painter, rail, 22.);
        glass(&painter, detail, 22.);
        glass(&painter, bar, 24.);
        self.rail(ui, rail);
        self.search_bar(ui, rc(274., 14., w - 596., 45.));
        self.table(ui, rc(274., 76., w - 596., h - 190.));
        self.details(ui, detail, item);
        self.playbar(ui, bar);
        if !self.notice.is_empty() && self.until > Instant::now() {
            let r = rc(w / 2. - 265., h - 156., 530., 38.);
            fill(&painter, r, 17., rgb(0x1c1f26));
            center(&painter, r.shrink(8.), &self.notice, 13., TEXT);
            if ui.allocate_rect(r, Sense::click()).clicked() {
                self.notice.clear()
            }
        }
    }
    fn rail(&mut self, ui: &mut Ui, r: Rect) {
        let mut entries = vec![];
        let mut y = r.top() + 12.;
        let visible = |i: &Item| {
            !self.p.settings.hidden.contains(&format!("kind:{}", i.kind))
                && !self.p.settings.hidden.iter().any(|s| {
                    s.strip_prefix(&format!("cat:{}:", i.kind))
                        .is_some_and(|v| {
                            i.category == v || i.category.starts_with(&format!("{v}/"))
                        })
                })
        };
        let counts = |kind: &str, folder: &str, fav: bool| {
            self.p
                .files
                .items
                .iter()
                .filter(|i| {
                    visible(i)
                        && (kind.is_empty() || i.kind == kind)
                        && (folder.is_empty()
                            || !i.linked
                                && (i.category == folder
                                    || i.category.starts_with(&format!("{folder}/"))))
                        && (!fav || self.p.is_fav(&i.path))
                })
                .map(|i| &i.fid)
                .collect::<std::collections::HashSet<_>>()
                .len()
        };
        for (key, glyph) in [("all", ""), ("recent", ""), ("fav", "")] {
            entries.push((
                y,
                40.,
                View::new(key, "", ""),
                glyph,
                0,
                counts("", "", key == "fav"),
            ));
            y += 40.;
        }
        for (k, glyph) in library::KINDS.into_iter().zip(["", "", "", "", ""]) {
            let v = View::new("kind", k, "");
            if self.p.settings.hidden.contains(&v.tag()) {
                continue;
            }
            y += 12.;
            entries.push((y, 40., v, glyph, 0, counts(k, "", false)));
            y += 40.;
            let mut cats = self.p.files.categories.get(k).cloned().unwrap_or_default();
            if self
                .p
                .files
                .items
                .iter()
                .any(|i| i.kind == k && i.category == "Unsorted" && !i.linked)
                && !cats.iter().any(|s| s == "Unsorted")
            {
                cats.push("Unsorted".into())
            }
            for folder in cats {
                let v = View::new("cat", k, &folder);
                let tag = v.tag();
                if self
                    .p
                    .settings
                    .hidden
                    .iter()
                    .any(|s| *s == tag || tag.starts_with(&format!("{s}/")))
                {
                    continue;
                }
                entries.push((
                    y,
                    32.,
                    v,
                    "",
                    folder.matches('/').count(),
                    counts(k, &folder, false),
                ));
                y += 32.;
            }
        }
        for path in &self.p.settings.linked_folders {
            let v = View::new("link", "", path);
            if !self.p.settings.hidden.contains(&v.tag()) {
                entries.push((
                    y,
                    40.,
                    v,
                    "",
                    0,
                    self.p
                        .files
                        .items
                        .iter()
                        .filter(|i| i.path.starts_with(path))
                        .count(),
                ));
                y += 40.
            }
        }
        let area = r.shrink2(vec2(10., 12.)).shrink2(vec2(0., 0.));
        let mut area = area;
        area.max.y -= if self.remote.is_empty() { 44. } else { 107. };
        scrolled(ui, area, &mut self.rail_scroll, y - r.top() - 12.);
        if y - r.top() - 12. > area.height() {
            let scroll = rc(area.right() - 2., area.top(), 6., area.height());
            scrollthumb(ui, scroll, &mut self.rail_scroll, y - r.top() - 12.);
        }
        let p = ui.painter().with_clip_rect(area);
        for (top, height, v, glyph, depth, count) in entries {
            let row = rc(
                area.left(),
                top - self.rail_scroll,
                area.width() + 4.,
                height,
            );
            if !row.intersects(area) {
                continue;
            }
            let resp = ui
                .allocate_rect(row.intersect(area), Sense::click())
                .on_hover_cursor(CursorIcon::PointingHand);
            let sel = (v == self.p.view
                || v.how == "kind" && self.p.view.how == "cat" && v.kind == self.p.view.kind)
                && !self.online;
            let mid = row.center().y;
            if sel && v.how != "cat" {
                lit(&p, row, self.accent, 12.)
            } else if resp.hovered() {
                fill(&p, row, 12., white(14))
            }
            let sub = v.how == "cat";
            let x = 66. + 16. * depth as f32;
            if !sub {
                sym(
                    &p,
                    45.,
                    mid,
                    glyph,
                    16.,
                    if sel { self.accent } else { LIGHT },
                )
            } else if depth > 0 {
                line(&p, x - 19., mid - 9., x - 19., mid + 9., white(33))
            }
            let title = if sub {
                v.folder.rsplit('/').next().unwrap().to_owned()
            } else {
                v.label()
            };
            label(
                &p,
                x,
                mid,
                212. - x,
                &title,
                14.,
                if sub { "regular" } else { "medium" },
                if sub && !sel {
                    mix(LIGHT, self.accent, 0.19)
                } else {
                    TEXT
                },
                0.,
            );
            if (count > 0 || matches!(v.how.as_str(), "all" | "kind")) && v.how != "recent" {
                label(
                    &p,
                    241.,
                    mid,
                    37.,
                    &count.to_string(),
                    12.,
                    "regular",
                    mix(FAINT, self.accent, 0.18),
                    1.,
                )
            }
            if resp.clicked() {
                self.open_view(v.clone())
            }
            resp.context_menu(|ui| {
                if matches!(v.how.as_str(), "kind" | "cat") {
                    if ui.button("New folder…").clicked() {
                        self.dialog = Dialog::Name("New folder".into(), v.clone());
                        self.draft.clear();
                        ui.close_menu()
                    }
                    if sub {
                        if ui.button("Rename folder…").clicked() {
                            self.draft = v.folder.rsplit('/').next().unwrap_or_default().into();
                            self.dialog = Dialog::Name("Rename folder".into(), v.clone());
                            ui.close_menu()
                        }
                        if ui.button("Delete folder…").clicked() {
                            self.dialog = Dialog::DeleteFolder(v.clone());
                            ui.close_menu()
                        }
                    }
                    if ui.button("Show in Explorer").clicked() {
                        desktop::open(&self.p.settings.library.join(&v.kind).join(&v.folder));
                        ui.close_menu()
                    }
                }
                if !v.tag().is_empty() && ui.button("Hide from sidebar").clicked() {
                    self.p.settings.hidden.insert(v.tag());
                    self.p.dirty = true;
                    self.open_view(View::new("all", "", ""));
                    self.scan();
                    ui.close_menu()
                }
                if v.how == "link" && ui.button("Unlink folder").clicked() {
                    self.p.settings.linked_folders.retain(|s| *s != v.folder);
                    self.p.dirty = true;
                    self.scan();
                    ui.close_menu()
                }
                if ui.button("Link another folder…").clicked() {
                    self.link();
                    ui.close_menu()
                }
            });
        }
        if let Some(t) = self.remote.first().cloned() {
            let row = rc(24., r.bottom() - 110., 224., 54.);
            let res = ui
                .allocate_rect(row, Sense::click())
                .on_hover_cursor(CursorIcon::PointingHand);
            if res.hovered() {
                fill(ui.painter(), row, 12., white(20))
            }
            txt(
                ui.painter(),
                34.,
                row.top() + 13.,
                170.,
                &t.hit.title,
                14.,
                TEXT,
            );
            txt(ui.painter(), 34., row.top() + 34., 170., &t.app, 12., LIGHT);
            if res.clicked() {
                if self.player.active() {
                    self.player.toggle()
                }
                self.remote_id = Some(t.app)
            }
            if icon(
                ui,
                rc(205., row.top() + 6., 36., 36.),
                "",
                "Download what's playing",
                self.accent,
            ) {
                self.grab()
            }
        }
        let settings = rc(24., r.bottom() - 50., 224., 40.);
        let res = ui
            .allocate_rect(settings, Sense::click())
            .on_hover_cursor(CursorIcon::PointingHand);
        if res.hovered() {
            fill(ui.painter(), settings, 12., white(16))
        }
        sym(ui.painter(), 45., settings.center().y, "", 16., LIGHT);
        label(
            ui.painter(),
            66.,
            settings.center().y,
            160.,
            "Settings",
            14.,
            "medium",
            mix(LIGHT, self.accent, 0.16),
            0.,
        );
        if res.clicked() {
            self.dialog = Dialog::Settings
        }
    }
    fn search_bar(&mut self, ui: &mut Ui, r: Rect) {
        let p = ui.painter().clone();
        fill(&p, r, 23., white(18));
        p.rect_stroke(r, 23., Stroke::new(1_f32, white(24)), StrokeKind::Inside);
        sym(
            &p,
            r.left() + 22.,
            r.center().y,
            "",
            16.,
            mix(FAINT, self.accent, 0.2),
        );
        let url = self.is_url();
        let tools = if url {
            270.
        } else if self.p.query.is_empty() {
            15.
        } else {
            80.
        };
        let input = rc(r.left() + 46., r.top(), r.width() - 46. - tools, r.height());
        let edit =
            TextEdit::singleline(&mut self.p.query)
                .font(font(15., "regular"))
                .frame(false)
                .vertical_align(Align::Center)
                .hint_text(
                    RichText::new("Search, or paste a YouTube / SoundCloud / Spotify link")
                        .color(mix(FAINT, self.accent, 0.24)),
                )
                .desired_width(input.width())
                .margin(Margin::symmetric(0, 11));
        let res = ui.put(input, edit);
        if self.focus && !self.test {
            res.request_focus();
            self.focus = false
        }
        if res.changed() {
            self.page.clear();
            self.history.clear();
            self.loading = false;
            self.online = false;
            self.search_id += 1;
            self.scroll = 0.;
            self.p.refilter();
            self.search_when = Some(Instant::now() + Duration::from_millis(650));
        }
        let enter = res.lost_focus() && ui.input(|i| i.key_pressed(Key::Enter));
        if url {
            if button(
                ui,
                rc(r.right() - 263., r.top() + 6., 60., 33.),
                if self.video_download { "Video" } else { "MP3" },
                false,
            ) {
                self.video_download = !self.video_download
            }
            let folder = rc(r.right() - 199., r.top() + 6., 85., 33.);
            ui.scope_builder(UiBuilder::new().max_rect(folder), |ui| {
                ComboBox::from_id_salt("folder")
                    .width(85.)
                    .selected_text(if self.dest.is_empty() {
                        "Auto"
                    } else {
                        &self.dest
                    })
                    .show_ui(ui, |ui| {
                        ui.selectable_value(&mut self.dest, String::new(), "Auto");
                        if let Some(v) = self.p.files.categories.get(if self.video_download {
                            "Videos"
                        } else {
                            "Songs"
                        }) {
                            for c in v {
                                ui.selectable_value(&mut self.dest, c.clone(), c);
                            }
                        }
                    });
            });
            if button(
                ui,
                rc(r.right() - 110., r.top() + 6., 100., 33.),
                "Download",
                true,
            ) || enter
            {
                self.download(
                    Hit {
                        url: self.p.query.trim().into(),
                        ..Default::default()
                    },
                    false,
                    self.video_download,
                )
            }
        } else if !self.p.query.is_empty() {
            if icon(
                ui,
                rc(r.right() - 76., r.top() + 5., 34., 34.),
                "",
                "Search online",
                LIGHT,
            ) || enter
            {
                self.search(self.p.query.clone(), false)
            }
            if icon(
                ui,
                rc(r.right() - 40., r.top() + 5., 34., 34.),
                "",
                "Clear",
                LIGHT,
            ) {
                self.open_view(self.p.view.clone())
            }
        }
    }
    pub fn art_for(&mut self, item: &Item) -> Option<TextureId> {
        let art = self.p.meta[&item.fid]["art"]
            .as_str()
            .unwrap_or_default()
            .to_owned();
        if !art.is_empty() {
            let path = self.p.dir.join("art").join(&art);
            return self.texture(&art, &path.to_string_lossy(), false);
        }
        if let Some(u) = self.p.meta[&item.fid]["cover_url"]
            .as_str()
            .filter(|url| url.starts_with("https://"))
            .map(str::to_owned)
        {
            return self.texture(&u, &u, true);
        }
        if self.test || item.kind == "Files" {
            return None;
        }
        self.texture(&item.fid, &item.path, false)
    }
    fn browse(&mut self, ui: &mut Ui, r: Rect) {
        let p = ui.painter().with_clip_rect(r);
        let x = r.left() + 12.;
        let w = r.width() - 30.;
        let artist = self.page.contains("artist:");
        let albums = self.results.iter().filter(|t| t.album_id != 0).fold(
            Vec::<Hit>::new(),
            |mut list, t| {
                if !list.iter().any(|a| a.album_id == t.album_id) {
                    list.push(t.clone())
                }
                list
            },
        );
        let shelves = artist && !albums.is_empty();
        let top = if shelves { 461. } else { 273. };
        let total = top + self.results.len() as f32 * 62.;
        scrolled(ui, r, &mut self.scroll, total);
        scrollthumb(ui, r, &mut self.scroll, total);
        let y = r.top() - self.scroll;
        ui.scope_builder(UiBuilder::new().max_rect(r), |ui| {
            ui.set_clip_rect(r);
            if button(ui, rc(x, y, 80., 31.), "‹  Back", false) {
                self.back();
                return;
            }
            let Some(h) = self.results.first().cloned() else {
                center(
                    &p,
                    r,
                    if self.loading {
                        "Loading…"
                    } else {
                        "No tracks found"
                    },
                    15.,
                    FAINT,
                );
                return;
            };
            let title = if artist { &h.artist } else { &h.album };
            let cover = self.texture(&h.cover, &h.cover, true);
            art(
                &p,
                rc(x, y + 43., 184., 184.),
                cover,
                title,
                if artist { 92. } else { 18. },
                55.,
            );
            let b = x + 208.;
            txt(
                &p,
                b,
                y + 64.,
                w - 208.,
                if artist { "ARTIST" } else { "ALBUM" },
                12.,
                FAINT,
            );
            label(&p, b, y + 102., w - 208., title, 29., "bold", TEXT, 0.);
            if !artist && button(ui, rc(b, y + 126., 185., 30.), &h.artist, false) {
                self.search(
                    format!(
                        "{}artist:{}",
                        if h.source == "SoundCloud" { "sc" } else { "" },
                        h.artist_id
                    ),
                    false,
                );
                return;
            }
            txt(
                &p,
                b,
                y + 174.,
                w - 208.,
                &format!("{}   ·   {} tracks", h.source, self.results.len()),
                14.,
                LIGHT,
            );
            if !artist && button(ui, rc(b, y + 193., 143., 34.), "Download all", true) {
                self.download_album()
            }
            if shelves {
                txt(&p, x, y + 259., w, "Albums", 19., TEXT);
                ui.scope_builder(UiBuilder::new().max_rect(rc(x, y + 277., w, 147.)), |ui| {
                    ui.shrink_clip_rect(rc(x, y + 277., w, 147.));
                    ScrollArea::horizontal().id_salt("albums").show(ui, |ui| {
                        ui.horizontal(|ui| {
                            for t in albums {
                                let (rect, res) =
                                    ui.allocate_exact_size(vec2(118., 136.), Sense::click());
                                if ui.is_rect_visible(rect) {
                                    let tex = self.texture(&t.cover, &t.cover, true);
                                    art(
                                        ui.painter(),
                                        rc(rect.left(), rect.top(), 112., 112.),
                                        tex,
                                        &t.album,
                                        12.,
                                        32.,
                                    );
                                    txt(
                                        ui.painter(),
                                        rect.left(),
                                        rect.top() + 125.,
                                        114.,
                                        &t.album,
                                        13.,
                                        TEXT,
                                    );
                                }
                                if res.clicked() {
                                    self.search(format!("album:{}", t.album_id), false);
                                    return;
                                }
                            }
                        });
                    });
                });
            }
            txt(
                &p,
                x,
                y + top - 21.,
                w,
                if artist { "Top tracks" } else { "Tracks" },
                19.,
                TEXT,
            );
            for n in 0..self.results.len() {
                let row = rc(x, y + top + 62. * n as f32, w, 58.);
                if row.intersects(r)
                    && let Some(hit) = self.results.get(n).cloned()
                {
                    self.hit_row(ui, &p, row, hit)
                }
            }
        });
    }
    fn table(&mut self, ui: &mut Ui, r: Rect) {
        if self.online && !self.page.is_empty() {
            self.browse(ui, r);
            return;
        }
        let (x, w) = (r.left(), r.width());
        let p = ui.painter().clone();
        let c = self.accent;
        let dim = mix(FAINT, c, 0.19);
        let title = if self.online {
            "Online".to_owned()
        } else {
            self.p.view.label()
        };
        glow(&p, pos2(x + 70., 100.), 88., c, 43);
        label(&p, x + 12., 99., w - 165., &title, 36., "bold", TEXT, 0.);
        let count = if self.online {
            self.results.len()
        } else {
            self.p.rows.len()
        };
        label(
            &p,
            r.right() - 12.,
            112.,
            180.,
            &format!("{count} item{}", if count == 1 { "" } else { "s" }),
            14.,
            "regular",
            dim,
            1.,
        );
        let video = self.p.view.kind == "Videos";
        let mode = if video {
            "video"
        } else if self.p.view.how == "cat" {
            "category"
        } else {
            "audio"
        };
        let cols = view::layout_columns(w as i32 - 10, mode);
        for &(key, heading, left, width, right) in &cols {
            let a = rc(x + left as f32, 136., width as f32, 29.);
            let selected = self.p.settings.sort.0 == key;
            let head = if selected {
                format!(
                    "{heading} {}",
                    if self.p.settings.sort.1 { "↓" } else { "↑" }
                )
            } else {
                heading.to_owned()
            };
            label(
                &p,
                if right { a.right() } else { a.left() },
                150.,
                a.width(),
                &head,
                12.,
                "regular",
                if selected { TEXT } else { dim },
                if right { 1. } else { 0. },
            );
            if ui
                .allocate_rect(a, Sense::click())
                .on_hover_cursor(CursorIcon::PointingHand)
                .clicked()
            {
                let s = &mut self.p.settings.sort;
                if selected && s.1 {
                    *s = Default::default()
                } else {
                    *s = (key.into(), selected)
                }
                self.p.dirty = true;
                self.p.refilter()
            }
        }
        gradient(
            &p,
            rc(x + 12., 164., w - 26., 1.),
            0.,
            alpha(c, 148),
            alpha(c, 0),
            (1., 0.),
        );
        let area = rc(x, 173., w, r.bottom() - 173.);
        let total = count as f32 * 62.;
        scrolled(ui, area, &mut self.scroll, total);
        scrollthumb(ui, area, &mut self.scroll, total);
        let p = p.with_clip_rect(area);
        if count == 0 {
            let y = area.center().y;
            if self.loading && self.online {
                center(&p, area, "Searching…", 14., dim)
            } else if self.p.query.is_empty() && !self.online {
                center(&p, rc(x, y - 16., w, 16.), "Nothing here yet.", 14., dim);
                center(
                    &p,
                    rc(x, y, w, 16.),
                    "Drop files onto this window to add them.",
                    14.,
                    dim,
                );
            } else {
                center(&p, area, "No matches", 14., dim)
            }
        }
        let first = (self.scroll / 62.) as usize;
        let end = count.min(first + (area.height() / 62.).ceil() as usize + 1);
        for n in first..end {
            let y = area.top() + n as f32 * 62. - self.scroll;
            let row = rc(x + 1., y + 2., w - 11., 58.);
            if self.online {
                if let Some(hit) = self.results.get(n).cloned() {
                    self.hit_row(ui, &p, row, hit)
                }
                continue;
            }
            let Some(&idx) = self.p.rows.get(n) else {
                break;
            };
            let item = self.p.files.items[idx].clone();
            let resp = ui.interact(
                row.intersect(area),
                Id::new(("song", &item.path)),
                Sense::click_and_drag(),
            );
            let selected = self.p.selected.contains(&item.path);
            if selected {
                lit(&p, row, c, 14.)
            } else if resp.hovered() {
                fill(&p, row, 14., white(14))
            }
            let title = self.p.title(&item);
            let fav = self.p.is_fav(&item.path);
            let cover = rc(x + 12., y + 9., if video { 74. } else { 44. }, 44.);
            let texture = self.art_for(&item);
            art(&p, cover, texture, &title, 10., 16.);
            let hover = resp.hovered()
                && ui.input(|i| i.pointer.hover_pos().is_some_and(|pos| cover.contains(pos)));
            if hover {
                fill(&p, cover, 10., alpha(BLACK, 146));
                sym(
                    &p,
                    cover.center().x,
                    cover.center().y,
                    if self.player.path == item.path && self.player.active() {
                        ""
                    } else {
                        ""
                    },
                    16.,
                    TEXT,
                )
            }
            if self.player.path == item.path && self.player.active() && !hover {
                fill(&p, cover, 10., alpha(BLACK, 123));
                for (j, level) in self.bars.iter().enumerate() {
                    let bar = 5. + *level as f32 * 19.;
                    fill(
                        &p,
                        rc(
                            cover.center().x - 11. + 5. * j as f32,
                            cover.center().y - bar / 2.,
                            3.,
                            bar,
                        ),
                        2.,
                        c,
                    )
                }
            }
            for &(key, _, left, width, right) in &cols {
                let m = &self.p.meta[&item.fid];
                let value = match key {
                    "title" => title.clone(),
                    "category" => item.category.replace('/', " › "),
                    "added" => age(&item),
                    "size" => size(item.size),
                    "length" => m["duration"]
                        .as_f64()
                        .filter(|d| *d > 0.)
                        .map(clock)
                        .unwrap_or_default(),
                    _ => m[key].as_str().unwrap_or_default().into(),
                };
                let mut left = x + left as f32;
                let mut width = width as f32;
                if key == "title" && fav {
                    sym(&p, left + 4., y + 31., "", 11., rgb(0xffd359));
                    left += 19.;
                    width -= 19.
                }
                label(
                    &p,
                    if right { left + width } else { left },
                    y + 31.,
                    width - 6.,
                    &value,
                    14.,
                    if key == "title" { "medium" } else { "regular" },
                    if key == "title" { TEXT } else { dim },
                    if right { 1. } else { 0. },
                );
            }
            if resp.clicked() {
                let m = ui.input(|i| i.modifiers);
                self.select(n, m.command, m.shift);
                if hover || resp.double_clicked() {
                    self.play(&item)
                }
            }
            if resp.secondary_clicked() && !selected {
                self.select(n, false, false)
            }
            if resp.drag_started() {
                if !selected {
                    self.select(n, false, false)
                }
                if let Err(e) = desktop::transfer(&self.p.selected, true) {
                    self.say(e)
                }
            }
            resp.context_menu(|ui| self.item_menu(ui, &item));
        }
    }
    fn item_menu(&mut self, ui: &mut Ui, i: &Item) {
        for action in [
            "Play / pause",
            "Song info…",
            "Toggle favourite",
            "Copy",
            "Show in Explorer",
            "Rename…",
            "Move to…",
            "Link to another folder…",
            "Delete…",
        ] {
            if ui.button(action).clicked() {
                match action {
                    "Play / pause" => self.play(i),
                    "Song info…" => self.info(i),
                    "Toggle favourite" => self.p.toggle(),
                    "Copy" => {
                        if let Err(e) = desktop::transfer(&self.p.selected, false) {
                            self.say(e)
                        }
                    }
                    "Show in Explorer" => desktop::reveal(Path::new(&i.path)),
                    "Rename…" => {
                        self.draft = i.name.clone();
                        self.dialog = Dialog::Name("Rename".into(), View::default())
                    }
                    "Delete…" => self.ask_delete(),
                    _ => {
                        self.draft = String::new();
                        self.dialog = Dialog::Move(action.starts_with("Link"))
                    }
                }
                ui.close_menu()
            }
        }
    }
    fn hit_row(&mut self, ui: &mut Ui, p: &Painter, row: Rect, hit: Hit) {
        let r = ui.allocate_rect(row.intersect(p.clip_rect()), Sense::click());
        let x = row.left() + 11.;
        let y = row.center().y;
        if r.hovered() {
            fill(p, row, 12., white(18))
        }
        let t = self.texture(&hit.cover, &hit.cover, true);
        art(p, rc(x, y - 22., 44., 44.), t, &hit.title, 10., 16.);
        txt(
            p,
            x + 58.,
            y - 10.,
            row.width() - 220.,
            &hit.title,
            14.,
            TEXT,
        );
        txt(
            p,
            x + 58.,
            y + 10.,
            row.width() - 220.,
            &format!(
                "{}   ·   {}   {}",
                hit.artist,
                hit.source,
                clock(hit.length)
            ),
            12.,
            LIGHT,
        );
        if r.double_clicked() {
            self.download(hit.clone(), false, false)
        } else if r.clicked() {
            self.download(hit.clone(), true, false)
        }
        if button(
            ui,
            rc(row.right() - 110., y - 16., 100., 32.),
            "Download",
            false,
        ) {
            self.download(hit.clone(), false, false)
        }
        r.context_menu(|ui| {
            if hit.artist_id > 0 && ui.button("View artist").clicked() {
                self.search(
                    format!(
                        "{}artist:{}",
                        if hit.source == "SoundCloud" { "sc" } else { "" },
                        hit.artist_id
                    ),
                    false,
                );
                ui.close_menu()
            }
            if hit.album_id > 0 && ui.button("View album").clicked() {
                self.search(format!("album:{}", hit.album_id), false);
                ui.close_menu()
            }
            if ui.button("Copy link").clicked() {
                ui.ctx().copy_text(hit.url.clone());
                ui.close_menu()
            }
        });
    }
}

impl App {
    fn details(&mut self, ui: &mut Ui, r: Rect, selected: Option<Item>) {
        let p = ui.painter().with_clip_rect(r.shrink(1.));
        let x = r.left() + 20.;
        let w = r.width() - 40.;
        let Some(i) = selected else {
            glow(&p, pos2(x + w / 2., r.top() + 126.), 260., self.accent, 36);
            return;
        };
        let title = self.p.title(&i);
        let video = self.player.video && self.player.path == i.path;
        let side = if video {
            w
        } else {
            [252., 200., 150.]
                .into_iter()
                .find(|&n| r.height() - 390. >= n)
                .unwrap_or(110.)
        };
        let cover = rc(
            x,
            r.top() + 20.,
            side,
            if video { w * 9. / 16. } else { side },
        );
        glow(
            &p,
            cover.center(),
            249.,
            self.accent,
            (85. + self.bars[0] * 25.) as u8,
        );
        let id = if video {
            self.player.visual.as_ref().map(TextureHandle::id)
        } else {
            self.art_for(&i)
        };
        art(&p, cover, id, &title, 18., side * 0.294);
        let res = ui
            .allocate_rect(cover, Sense::click())
            .on_hover_cursor(CursorIcon::PointingHand);
        if res.double_clicked() && video {
            self.dialog = Dialog::Video
        } else if res.clicked() {
            self.play(&i)
        }
        let y = cover.bottom() + 29.;
        txt(&p, x, y, w, &title, 21., TEXT);
        let mut top = y + 36.;
        let dim = mix(FAINT, self.accent, 0.18);
        let meta = self.p.meta[&i.fid].clone();
        for (name, value) in [
            (
                "Artist",
                meta["artist"].as_str().unwrap_or_default().to_owned(),
            ),
            (
                "Album",
                meta["album"].as_str().unwrap_or_default().to_owned(),
            ),
            ("In", format!("{} / {}", i.kind, i.category)),
            ("Size", size(i.size)),
            ("Added", age(&i)),
            (
                "Length",
                meta["duration"]
                    .as_f64()
                    .filter(|d| *d > 0.)
                    .map(clock)
                    .unwrap_or_default(),
            ),
            ("Genre", meta["genre"].as_str().unwrap_or_default().into()),
        ] {
            if value.is_empty() || top > r.bottom() - 107. {
                continue;
            }
            txt(&p, x, top, 54., name, 14., dim);
            let id = match name {
                "Artist" => meta["artist_id"].as_u64(),
                "Album" => meta["album_id"].as_u64(),
                _ => None,
            };
            if matches!(name, "Artist" | "Album")
                && ui
                    .allocate_rect(rc(x + 55., top - 10., w - 55., 20.), Sense::click())
                    .on_hover_cursor(CursorIcon::PointingHand)
                    .clicked()
            {
                self.search(
                    id.filter(|id| *id > 0).map_or_else(
                        || value.clone(),
                        |id| {
                            format!(
                                "{}{}:{id}",
                                if meta["source"] == "SoundCloud" {
                                    "sc"
                                } else {
                                    ""
                                },
                                name.to_lowercase()
                            )
                        },
                    ),
                    false,
                )
            }
            txt(&p, x + 55., top, w - 55., &value, 14., TEXT);
            top += 22.
        }
        if let Some(url) = meta["info_url"]
            .as_str()
            .or_else(|| meta["url"].as_str())
            .filter(|s| s.starts_with("https://"))
            && button(ui, rc(x, r.bottom() - 132., w, 35.), "Open source", false)
        {
            ui.ctx().open_url(OpenUrl::new_tab(url));
        }
        let info = rc(x, r.bottom() - 92., w, 35.);
        if button(
            ui,
            info,
            if i.kind == "Songs" {
                "Song info…"
            } else {
                "File info…"
            },
            false,
        ) {
            self.info(&i)
        }
        let del = info.translate(vec2(0., 39.));
        let res = ui
            .allocate_rect(del, Sense::click())
            .on_hover_cursor(CursorIcon::PointingHand);
        center(
            &p,
            del,
            "Delete",
            13.,
            if res.hovered() { rgb(0xff8b8b) } else { LIGHT },
        );
        if res.clicked() {
            self.ask_delete()
        }
    }
    fn playbar(&mut self, ui: &mut Ui, r: Rect) {
        let p = ui.painter().clone();
        let y = r.center().y;
        let x = r.right();
        let c = self.accent;
        let tint = mix(LIGHT, c, 0.22);
        let remote = self.remote().cloned();
        let active = remote
            .as_ref()
            .map_or_else(|| self.player.active(), |t| t.playing);
        let (at, dur) = remote
            .as_ref()
            .map_or((self.player.pos(), self.player.duration), |t| {
                (t.at, t.hit.length)
            });
        let track = self.p.find(&self.player.path).cloned();
        let (title, artist) = if let Some(t) = &remote {
            (
                t.hit.title.clone(),
                format!("{}  ·  {}", t.app, t.hit.artist),
            )
        } else if let Some(i) = &track {
            (
                self.p.title(i),
                self.p.meta[&i.fid]["artist"]
                    .as_str()
                    .unwrap_or(&i.category)
                    .into(),
            )
        } else if self.player.preview {
            (self.preview_name.clone(), "Preview".into())
        } else {
            ("Nothing playing".into(), String::new())
        };
        if !artist.is_empty() {
            let img = track.as_ref().and_then(|t| self.art_for(t));
            art(&p, rc(32., y - 30., 60., 60.), img, &title, 12., 20.);
            if ui
                .allocate_rect(rc(30., y - 30., 250., 60.), Sense::click())
                .clicked()
                && let Some(t) = track
            {
                self.open_view(View::new("kind", &t.kind, ""));
                self.p.selected = vec![t.path];
            }
        }
        label(&p, 100., y - 8., 194., &title, 14., "medium", TEXT, 0.);
        txt(&p, 100., y + 12., 194., &artist, 12., tint);
        if icon(ui, rc(302., y - 18., 36., 36.), "", "Previous", tint) {
            self.skip(-1, false)
        }
        let play = rc(358., y - 24., 47., 47.);
        let res = ui
            .allocate_rect(play.expand(8.), Sense::click())
            .on_hover_cursor(CursorIcon::PointingHand);
        glow(
            &p,
            play.center(),
            56.,
            c,
            if res.hovered() { 98 } else { 54 },
        );
        let disc = play.expand(self.bars[0] as f32 * 1.6 + if res.hovered() { 1. } else { 0. });
        gradient(
            &p,
            disc,
            28.,
            mix(c, Color32::WHITE, 0.20),
            partner(c),
            (0.5, 0.5),
        );
        sym(&p, 381.5, y, if active { "" } else { "" }, 18., BLACK);
        if res.clicked() {
            self.toggle()
        }
        if icon(ui, rc(426., y - 18., 36., 36.), "", "Next", tint) {
            self.skip(1, false)
        }
        let wave = rc(526., y - 33., x - 826., 66.);
        let response = ui
            .allocate_rect(wave, Sense::click_and_drag())
            .on_hover_cursor(CursorIcon::PointingHand);
        let frac = |pos: Pos2| ((pos.x - wave.left()) / wave.width()).clamp(0., 1.) as f64;
        let hover = response.hover_pos().map(frac);
        if response.dragged() {
            self.seeking = response.interact_pointer_pos().map(frac)
        }
        if (response.clicked() || response.drag_stopped())
            && let Some(pt) = response.interact_pointer_pos()
        {
            let t = frac(pt) * dur;
            if let Some(tgt) = &remote {
                tgt.control("seek", t)
            } else if dur > 0.
                && !self.player.pending
                && let Err(e) = self.player.seek(t)
            {
                self.say(e)
            }
            self.seeking = None;
        }
        let dim = mix(FAINT, c, 0.18);
        label(&p, 502., y, 54., &clock(at), 14., "regular", dim, 0.5);
        label(
            &p,
            wave.right() + 26.,
            y,
            55.,
            &clock(dur),
            14.,
            "regular",
            dim,
            0.5,
        );
        let dt = ui.input(|i| i.stable_dt).min(0.1) as f64;
        (self.energy, self.bars) = paint::meter(
            dt,
            at * 1000. / self.player.tempo,
            self.player.tempo,
            active,
            self.energy,
            if remote.is_some() {
                &[]
            } else {
                &self.player.waves.1
            },
            self.bars,
        );
        let pos = self
            .seeking
            .unwrap_or(if dur > 0. { (at / dur).min(1.) } else { 0. });
        let peaks = &self.player.waves.0;
        let (shown, bass, grow, hover_mix, moving) = paint::advance_wave(
            dt,
            wave.width() as f64,
            self.wave.0,
            pos,
            self.wave.1,
            self.bars[0],
            self.wave.2,
            !peaks.is_empty() || remote.is_some(),
            self.wave.3,
            hover.is_some(),
        );
        self.wave = (shown, bass, grow, hover_mix);
        if moving {
            self.ctx.request_repaint()
        }
        let head = wave.left() + wave.width() * shown as f32;
        for (x, h) in paint::wave_bars(peaks, wave.width() as _, 66., grow) {
            let x = wave.left() + x as f32;
            let h = if remote.is_some() {
                8. + 6. * (x / 21.).sin().abs()
            } else {
                h as f32
            };
            let col = if x < head {
                mix(
                    partner(c),
                    c,
                    ((x - wave.left()) / (head - wave.left()).max(1.)).min(1.),
                )
            } else if hover.is_some_and(|f| x < wave.left() + wave.width() * f as f32) {
                alpha(c, (120. * hover_mix) as u8)
            } else {
                white(46)
            };
            fill(&p, rc(x, y - h / 2., 3., h), 1.5, col);
        }
        if dur > 0. {
            let at = pos2(head.clamp(wave.left() + 5., wave.right() - 5.), y);
            glow(&p, at, 22., c, 100);
            p.circle_filled(at, 4.2 + 0.8 * bass as f32, Color32::WHITE);
            if let Some(f) = hover {
                let bubble = rc(
                    wave.left() + wave.width() * f as f32 - 28.,
                    y - 33.,
                    56.,
                    19.,
                );
                fill(&p, bubble, 10., BLACK);
                center(&p, bubble, &clock(f * dur), 11., TEXT)
            }
        }
        let rep = &self.p.settings.repeat;
        if icon(
            ui,
            rc(x - 234., y - 17., 34., 34.),
            if rep == "one" { "" } else { "" },
            "Loop",
            if rep == "off" { tint } else { c },
        ) {
            self.p.settings.repeat = match rep.as_str() {
                "off" => "all",
                "all" => "one",
                _ => "off",
            }
            .into();
            self.p.dirty = true;
        }
        if icon(
            ui,
            rc(x - 194., y - 17., 34., 34.),
            "",
            "Sound effects",
            if self.p.settings.fx != Fx::default() {
                c
            } else {
                tint
            },
        ) {
            self.dialog = Dialog::Sound
        }
        if icon(
            ui,
            rc(x - 151., y - 17., 34., 34.),
            if self.player.muted { "" } else { "" },
            "Mute",
            tint,
        ) {
            self.player.muted = !self.player.muted;
            self.player.volume();
            self.p.dirty = true
        }
        if slider(
            ui,
            rc(x - 118., y - 15., 104., 30.),
            &mut self.player.volume,
            0.,
            100.,
        ) {
            self.player.muted = false;
            self.player.volume();
            self.p.dirty = true
        }
    }
}
