use crate::library::Item;
use std::collections::{HashMap, HashSet};

type Column = (&'static str, &'static str, i32, i32, bool);
pub fn layout_columns(width: i32, mode: &str) -> Vec<Column> {
    let video = mode == "video";
    let mut x = 12 + if video { 74 } else { 44 } + 14;
    let mut fixed = vec![];
    let mut flex = vec![("title", "Title", 3)];
    if video {
        if width >= 520 {
            fixed.push(("category", "Folder", 130, false))
        }
        fixed.extend([("added", "Added", 92, false), ("size", "Size", 70, true)]);
    } else {
        if width >= 660 {
            fixed.push(if mode == "category" {
                ("added", "Added", 92, false)
            } else {
                ("category", "Category", 132, false)
            })
        }
        fixed.push(("length", "Length", 56, true));
        flex.push(("artist", "Artist", 2));
        if width >= 400 {
            flex.push(("album", "Album", 2))
        }
    }
    let room = (width - x - 12 - fixed.iter().map(|f| f.2).sum::<i32>()).max(120);
    let total = flex.iter().map(|f| f.2).sum::<i32>();
    let mut out = vec![];
    for (key, label, share) in flex {
        let w = room * share / total;
        out.push((key, label, x, w, false));
        x += w;
    }
    for (key, label, w, right) in fixed {
        out.push((key, label, x, w, right));
        x += w
    }
    out
}
struct Match {
    index: usize,
    local: bool,
    secondary: bool,
    blank: bool,
    number: f64,
    text: String,
}
#[allow(clippy::too_many_arguments)]
pub fn filter_rows(
    items: &[Item],
    metadata: &serde_json::Value,
    how: &str,
    kind: &str,
    folder: &str,
    words: Vec<String>,
    hidden: HashSet<String>,
    linked: Vec<String>,
    favs: HashSet<String>,
    root: &str,
    sort: (String, bool),
) -> Vec<usize> {
    let mut chosen = HashMap::new();
    let (key, down) = (sort.0.as_str(), sort.1);
    let mut rows: Vec<Match> = vec![];
    let prefix = format!("{root}\\");
    for (index, obj) in items.iter().enumerate() {
        let i = obj;
        let visible = match how {
            "kind" => i.kind == kind,
            "cat" => {
                !i.linked
                    && i.kind == kind
                    && (i.category == folder || i.category.starts_with(&format!("{folder}/")))
            }
            "link" => i.linked && i.path.starts_with(&format!("{folder}\\")),
            "fav" => favs.contains(
                &i.path
                    .strip_prefix(&prefix)
                    .map(|v| v.replace('\\', "/"))
                    .unwrap_or_else(|| i.path.clone()),
            ),
            _ => true,
        };
        if !visible {
            continue;
        }
        if !hidden.is_empty() {
            if i.linked {
                if linked.iter().any(|p| {
                    hidden.contains(&format!("link:{p}")) && i.path.starts_with(&format!("{p}\\"))
                }) {
                    continue;
                }
            } else {
                let mut path = format!("cat:{}:", i.kind);
                if hidden.contains(&format!("kind:{}", i.kind))
                    || i.category.split('/').any(|part| {
                        path.push_str(part);
                        let h = hidden.contains(&path);
                        path.push('/');
                        h
                    })
                {
                    continue;
                }
            }
        }
        let meta = metadata.get(&i.fid);
        let field = |name: &str| meta.and_then(|m| m.get(name));
        let text = |name: &str| {
            field(name)
                .and_then(|v| v.as_str().map(str::to_owned))
                .unwrap_or_default()
        };
        let mut secondary = false;
        if !words.is_empty() {
            let artist = text("artist");
            let hay = format!(
                "{} {} {} {} {} {} {} {}",
                i.title,
                i.name,
                i.kind,
                i.category,
                artist,
                text("title"),
                text("album"),
                text("genre")
            )
            .to_lowercase();
            if !words.iter().all(|w| hay.contains(w)) {
                continue;
            }
            let main = format!("{} {}", i.title, artist).to_lowercase();
            secondary = !words.iter().all(|w| main.contains(w))
        }
        let local = how == "cat" && i.category == folder;
        let number = match key {
            "added" => i.mtime,
            "size" => i.size as f64,
            "length" => field("duration")
                .and_then(|v| v.as_f64())
                .unwrap_or_default(),
            _ => 0.,
        };
        let value = match key {
            "title" => {
                let t = text("title");
                if t.is_empty() { i.title.clone() } else { t }
            }
            "artist" | "album" => text(key),
            "category" => i.category.clone(),
            _ => String::new(),
        }
        .to_lowercase();
        let row = Match {
            index,
            local,
            secondary,
            blank: number == 0. && value.is_empty(),
            number,
            text: value,
        };
        let slot = *chosen.entry(i.fid.clone()).or_insert(rows.len());
        if slot == rows.len() {
            rows.push(row)
        } else if local && !rows[slot].local {
            rows[slot] = row
        }
    }
    rows.sort_by_key(|m| (m.secondary, m.index));
    if how == "recent" {
        rows.truncate(60)
    }
    if !key.is_empty() {
        rows.sort_by(|a, b| {
            a.blank.cmp(&b.blank).then_with(|| {
                let order = a
                    .number
                    .total_cmp(&b.number)
                    .then_with(|| a.text.cmp(&b.text));
                if down { order.reverse() } else { order }
            })
        })
    }
    rows.into_iter().map(|m| m.index).collect()
}
