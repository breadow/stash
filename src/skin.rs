use crate::library::Item;
use eframe::egui::*;
pub const TEXT: Color32 = Color32::from_rgb(246, 245, 243);
pub const GREEN: Color32 = Color32::from_rgb(127, 216, 192);
pub const BLACK: Color32 = Color32::from_rgb(8, 9, 12);
pub const FAINT: Color32 = Color32::from_rgb(164, 169, 179);
pub const LIGHT: Color32 = Color32::from_rgb(195, 198, 205);
pub fn rc(x: f32, y: f32, w: f32, h: f32) -> Rect {
    Rect::from_min_size(pos2(x, y), vec2(w.max(0.), h.max(0.)))
}
pub fn rgb(n: u32) -> Color32 {
    Color32::from_rgb((n >> 16) as u8, (n >> 8) as u8, n as u8)
}
pub fn alpha(c: Color32, a: u8) -> Color32 {
    {
        let f = |v: u8| ((v as u16 * a as u16 + 127) / 255) as u8;
        Color32::from_rgba_premultiplied(f(c.r()), f(c.g()), f(c.b()), a)
    }
}
pub fn white(a: u8) -> Color32 {
    Color32::from_rgba_premultiplied(a, a, a, a)
}
pub fn mix(c: Color32, d: Color32, f: f32) -> Color32 {
    let v = |a: u8, b: u8| (a as f32 + (b as f32 - a as f32) * f) as u8;
    Color32::from_rgb(v(c.r(), d.r()), v(c.g(), d.g()), v(c.b(), d.b()))
}
pub fn tile(t: &str) -> Color32 {
    rgb([
        0x31566b, 0x6b3f55, 0x4d6233, 0x735b2c, 0x46498a, 0x2c6a5f, 0x7c4a34, 0x5c437a,
    ][t.chars().map(|c| c as usize).sum::<usize>() % 8])
}
pub fn tint(c: Color32) -> Color32 {
    let [r, g, b, _] = c.to_array().map(|v| v as f32 / 255.);
    let lo = r.min(g).min(b);
    let hi = r.max(g).max(b);
    let d = hi - lo;
    if d < 0.005 {
        return rgb(0xd9d7d2);
    }
    let s = (d / (1. - (hi + lo - 1.).abs())).max(0.65);
    let f = |v: f32| ((0.68 + ((v - lo) / d - 0.5) * 0.64 * s) * 255.).round() as u8;
    Color32::from_rgb(f(r), f(g), f(b))
}
pub fn partner(c: Color32) -> Color32 {
    let [r, g, b, _] = c.to_array().map(|v| v as f32 / 255.);
    let lo = r.min(g).min(b);
    let hi = r.max(g).max(b);
    let d = hi - lo;
    if d == 0. {
        return c;
    }
    let h = if hi == r {
        (g - b) / d
    } else if hi == g {
        (b - r) / d + 2.
    } else {
        (r - g) / d + 4.
    };
    let h = (h + 0.66).rem_euclid(6.);
    let l = (hi + lo) / 2.;
    let a = (d * 0.525).min(l.min(1. - l));
    let f = |n: f32| {
        let k = (n + h * 2.).rem_euclid(12.);
        ((l - a * (k - 3.).min(9. - k).clamp(-1., 1.)) * 255.).round() as u8
    };
    Color32::from_rgb(f(0.), f(8.), f(4.))
}
pub fn fonts(ctx: &Context) {
    let mut defs = FontDefinitions::default();
    for (name, bytes) in [
        (
            "regular",
            include_bytes!("../assets/fonts/Inter-Regular.ttf").as_slice(),
        ),
        (
            "medium",
            include_bytes!("../assets/fonts/Inter-Medium.ttf").as_slice(),
        ),
        (
            "bold",
            include_bytes!("../assets/fonts/InterDisplay-ExtraBold.ttf").as_slice(),
        ),
        (
            "semi",
            include_bytes!("../assets/fonts/InterDisplay-SemiBold.ttf").as_slice(),
        ),
    ] {
        defs.font_data
            .insert(name.into(), FontData::from_static(bytes).into());
        let family = FontFamily::Name(name.into());
        let mut list = defs.families[&FontFamily::Proportional].clone();
        list.insert(0, name.into());
        defs.families.insert(family, list);
    }
    defs.families
        .get_mut(&FontFamily::Proportional)
        .unwrap()
        .insert(0, "regular".into());
    let symbols = std::fs::read(r"C:\Windows\Fonts\segmdl2.ttf")
        .or_else(|_| std::fs::read(r"C:\Windows\Fonts\SegoeIcons.ttf"));
    let mut list = defs.families[&FontFamily::Proportional].clone();
    if let Ok(bytes) = symbols {
        defs.font_data
            .insert("icons".into(), FontData::from_owned(bytes).into());
        list.insert(0, "icons".to_owned())
    }
    defs.families.insert(FontFamily::Name("icons".into()), list);
    ctx.set_fonts(defs);
    let mut style = Style {
        visuals: Visuals::dark(),
        ..Default::default()
    };
    style.visuals.override_text_color = Some(TEXT);
    style.visuals.window_fill = rgb(0x13151a);
    style.visuals.panel_fill = BLACK;
    style.visuals.selection.bg_fill = rgb(0x34514c);
    style.visuals.extreme_bg_color = rgb(0x1c1f26);
    style.spacing.button_padding = vec2(13., 8.);
    style.spacing.interact_size.y = 30.;
    style.visuals.widgets.inactive.corner_radius = CornerRadius::same(12);
    ctx.set_style(style)
}
pub fn font(size: f32, face: &'static str) -> FontId {
    FontId::new(
        size,
        FontFamily::Name(if face == "medium" { "regular" } else { face }.into()),
    )
}
#[allow(clippy::too_many_arguments)]
pub fn label(
    p: &Painter,
    x: f32,
    y: f32,
    width: f32,
    text: &str,
    size: f32,
    face: &'static str,
    c: Color32,
    align: f32,
) {
    if width < 1. || text.is_empty() {
        return;
    }
    let mut job = egui::text::LayoutJob::simple_singleline(text.to_owned(), font(size, face), c);
    job.wrap.max_width = width;
    job.wrap.max_rows = 1;
    job.wrap.break_anywhere = true;
    let g = p.layout_job(job);
    let pos = pos2(x - g.size().x * align, y - g.size().y * 0.5);
    p.galley(pos, g, c);
}
use eframe::egui;
pub fn txt(p: &Painter, x: f32, y: f32, w: f32, s: &str, n: f32, c: Color32) {
    label(p, x, y, w, s, n, "regular", c, 0.)
}
pub fn center(p: &Painter, r: Rect, s: &str, n: f32, c: Color32) {
    label(
        p,
        r.center().x,
        r.center().y,
        r.width(),
        s,
        n,
        "regular",
        c,
        0.5,
    )
}
pub fn sym(p: &Painter, x: f32, y: f32, s: &str, n: f32, c: Color32) {
    label(p, x, y, 48., s, n, "icons", c, 0.5)
}
pub fn fill(p: &Painter, r: Rect, rad: f32, color: Color32) {
    p.rect_filled(r, rad, color);
}
pub fn line(p: &Painter, x: f32, y: f32, x2: f32, y2: f32, c: Color32) {
    p.line_segment([pos2(x, y), pos2(x2, y2)], Stroke::new(1_f32, c));
}
pub fn gradient(p: &Painter, r: Rect, radius: f32, a: Color32, b: Color32, direction: (f32, f32)) {
    let mut mesh = Mesh::default();
    let radius = radius.min(r.width() * 0.5).min(r.height() * 0.5);
    let inner = r.shrink(radius);
    let blend = |q: Pos2| {
        let f = ((q.x - r.left()) / r.width() * direction.0
            + (q.y - r.top()) / r.height() * direction.1)
            .clamp(0., 1.);
        let comp = |x: u8, y: u8| (x as f32 * (1. - f) + y as f32 * f).round() as u8;
        Color32::from_rgba_premultiplied(
            comp(a.r(), b.r()),
            comp(a.g(), b.g()),
            comp(a.b(), b.b()),
            comp(a.a(), b.a()),
        )
    };
    mesh.colored_vertex(r.center(), blend(r.center()));
    for (i, origin) in [
        inner.right_bottom(),
        inner.left_bottom(),
        inner.left_top(),
        inner.right_top(),
    ]
    .iter()
    .enumerate()
    {
        for j in 0..=12 {
            let ang = (i as f32 + j as f32 / 12.) * std::f32::consts::FRAC_PI_2;
            let q = *origin + Vec2::angled(ang) * radius;
            mesh.colored_vertex(q, blend(q));
        }
    }
    let n = mesh.vertices.len() as u32 - 1;
    for k in 1..=n {
        mesh.add_triangle(0, k, 1 + k % n)
    }
    p.add(Shape::mesh(mesh));
}
pub fn glow(p: &Painter, at: Pos2, r: f32, c: Color32, strength: u8) {
    let mut m = Mesh::default();
    m.colored_vertex(at, alpha(c, strength));
    for f in [0.45, 1.0] {
        for n in 0..80 {
            let v = Vec2::angled(n as f32 * std::f32::consts::TAU / 80.);
            m.colored_vertex(
                at + v * (r * f),
                alpha(
                    c,
                    if f < 1. {
                        (strength as f32 * 0.38) as u8
                    } else {
                        0
                    },
                ),
            );
        }
    }
    for n in 1..=80 {
        let k = n % 80 + 1;
        m.add_triangle(0, n, k);
        m.add_triangle(n, n + 80, k);
        m.add_triangle(k, n + 80, k + 80)
    }
    p.add(Shape::mesh(m));
}
pub fn ambient(p: &Painter, r: Rect, c: Color32) {
    fill(p, r, 0., BLACK);
    for (x, y, rad, color, a) in [
        (0.88, 0.16, 0.55, c, 135),
        (0.4, 1.02, 0.52, partner(c), 112),
        (0.02, 0.05, 0.38, c, 78),
    ] {
        glow(
            p,
            pos2(r.width() * x, r.height() * y),
            r.width() * rad,
            color,
            a,
        )
    }
    fill(p, r, 0., alpha(BLACK, 48));
}
pub fn glass(p: &Painter, r: Rect, rad: f32) {
    fill(p, r, rad, alpha(rgb(0x06070a), 96));
    gradient(p, r, rad, white(22), white(9), (0., 1.));
    p.rect_stroke(r, rad, Stroke::new(1_f32, white(17)), StrokeKind::Inside);
}
pub fn lit(p: &Painter, r: Rect, c: Color32, rad: f32) {
    gradient(p, r, rad, alpha(c, 92), alpha(c, 12), (1., 0.));
    p.rect_stroke(r, rad, Stroke::new(1_f32, alpha(c, 56)), StrokeKind::Inside);
}
pub fn tile_art(p: &Painter, r: Rect, s: &str, rad: f32, size: f32) {
    let c = tile(s);
    let scale = |v: u8, k: f32| (v as f32 * k) as u8;
    let col = |k: f32| Color32::from_rgb(scale(c.r(), k), scale(c.g(), k), scale(c.b(), k));
    gradient(p, r, rad, col(1.25), col(0.74), (0.5, 0.5));
    let initials = s
        .split_whitespace()
        .filter_map(|s| s.chars().find(|c| c.is_alphanumeric()))
        .take(2)
        .collect::<String>()
        .to_uppercase();
    label(
        p,
        r.center().x,
        r.center().y,
        r.width(),
        if initials.is_empty() { "?" } else { &initials },
        size,
        "semi",
        white(215),
        0.5,
    )
}
pub fn button(ui: &mut Ui, r: Rect, s: &str, selected: bool) -> bool {
    let res = ui
        .allocate_rect(r, Sense::click())
        .on_hover_cursor(CursorIcon::PointingHand);
    let p = ui.painter();
    fill(
        p,
        r,
        r.height() / 2.,
        if selected {
            GREEN
        } else if res.hovered() {
            white(35)
        } else {
            white(17)
        },
    );
    center(p, r.shrink(5.), s, 13., if selected { BLACK } else { TEXT });
    res.clicked()
}
pub fn icon(ui: &mut Ui, r: Rect, s: &str, tip: &str, c: Color32) -> bool {
    let res = ui
        .allocate_rect(r, Sense::click())
        .on_hover_cursor(CursorIcon::PointingHand)
        .on_hover_text(tip);
    if res.hovered() {
        fill(ui.painter(), r, r.height() * 0.5, white(22))
    }
    sym(ui.painter(), r.center().x, r.center().y, s, 15., c);
    res.clicked()
}
pub fn slider(ui: &mut Ui, r: Rect, v: &mut f32, min: f32, max: f32) -> bool {
    let res = ui
        .allocate_rect(r, Sense::click_and_drag())
        .on_hover_cursor(CursorIcon::PointingHand);
    let bar = r.shrink2(vec2(6., 0.));
    let mut changed = false;
    if (res.dragged() || res.clicked())
        && let Some(pos) = res.interact_pointer_pos()
    {
        *v = min + (max - min) * ((pos.x - bar.left()) / bar.width()).clamp(0., 1.);
        changed = true;
    }
    let x = bar.left() + bar.width() * ((*v - min) / (max - min)).clamp(0., 1.);
    let y = r.center().y;
    let p = ui.painter();
    fill(p, rc(bar.left(), y - 2., bar.width(), 4.), 2., white(42));
    fill(p, rc(bar.left(), y - 2., x - bar.left(), 4.), 2., LIGHT);
    p.circle_filled(pos2(x, y), 6., TEXT);
    changed
}
pub fn clock(t: f64) -> String {
    let s = t.max(0.) as u64;
    format!("{}:{:02}", s / 60, s % 60)
}
pub fn size(n: u64) -> String {
    if n > 1 << 30 {
        format!("{:.1} GB", n as f64 / 1073741824.)
    } else {
        format!("{:.1} MB", n as f64 / 1048576.)
    }
}
pub fn age(i: &Item) -> String {
    let t = i.mtime as i64;
    let d = chrono::Local::now().timestamp() - t;
    if d < 3600 {
        format!("{} min ago", (d / 60).max(1))
    } else if d < 86400 {
        format!("{} h ago", d / 3600)
    } else if d < 1209600 {
        format!("{} d ago", d / 86400)
    } else {
        chrono::DateTime::from_timestamp(t, 0)
            .map(|v| {
                v.with_timezone(&chrono::Local)
                    .format("%d %b %Y")
                    .to_string()
            })
            .unwrap_or_default()
    }
}
