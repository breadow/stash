use crate::{
    library::{self, Item, KINDS},
    player::Fx,
    view,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    collections::{HashMap, HashSet},
    fs, io,
    path::{Path, PathBuf},
};

#[derive(Serialize, Deserialize, Clone)]
#[serde(default)]
pub struct Settings {
    pub library: PathBuf,
    pub volume: f32,
    pub muted: bool,
    pub hotkey: String,
    pub grab_hotkey: String,
    pub linked_folders: Vec<String>,
    pub hidden: HashSet<String>,
    pub sort: (String, bool),
    pub repeat: String,
    pub fx: Fx,
    pub pause_others: bool,
    pub close_action: String,
    pub startup: bool,
    pub resume_path: String,
    pub resume_at: f64,
    pub update_minutes: u32,
    #[serde(flatten)]
    extra: HashMap<String, Value>,
}
impl Default for Settings {
    fn default() -> Self {
        Self {
            library: PathBuf::from(std::env::var_os("USERPROFILE").unwrap_or_default())
                .join("Music/Stash"),
            volume: 50.,
            muted: false,
            hotkey: "Ctrl+Alt+Space".into(),
            grab_hotkey: "Ctrl+Alt+D".into(),
            linked_folders: vec![],
            hidden: HashSet::new(),
            sort: ("".into(), false),
            repeat: "off".into(),
            fx: Fx::default(),
            pause_others: true,
            close_action: "tray".into(),
            startup: false,
            resume_path: String::new(),
            resume_at: 0.,
            update_minutes: 60,
            extra: HashMap::new(),
        }
    }
}
pub fn load<T: serde::de::DeserializeOwned + Default>(p: &Path) -> io::Result<T> {
    match fs::read(p) {
        Ok(b) => Ok(serde_json::from_slice(&b)?),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(T::default()),
        Err(e) => Err(e),
    }
}
pub fn save(p: &Path, value: &impl Serialize) -> io::Result<()> {
    library::save_json(p.into(), &serde_json::to_string_pretty(value)?)
}
#[derive(Clone, Default, PartialEq)]
pub struct View {
    pub how: String,
    pub kind: String,
    pub folder: String,
}
impl View {
    pub fn new(how: &str, kind: &str, folder: &str) -> Self {
        Self {
            how: how.into(),
            kind: kind.into(),
            folder: folder.into(),
        }
    }
    pub fn label(&self) -> String {
        match self.how.as_str() {
            "kind" => {
                if self.kind == "SFX" {
                    "Sound FX".into()
                } else {
                    self.kind.clone()
                }
            }
            "cat" => self.folder.replace('/', " › "),
            "fav" => "Favourites".into(),
            "recent" => "Recent".into(),
            "link" => Path::new(&self.folder)
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned(),
            _ => "Everything".into(),
        }
    }
    pub fn tag(&self) -> String {
        match self.how.as_str() {
            "cat" => format!("cat:{}:{}", self.kind, self.folder),
            "kind" => format!("kind:{}", self.kind),
            "link" => format!("link:{}", self.folder),
            _ => String::new(),
        }
    }
}
pub struct Inventory {
    pub items: Vec<Item>,
    pub categories: HashMap<String, Vec<String>>,
}
impl Inventory {
    pub fn scan(s: &Settings) -> Self {
        let linked = s
            .linked_folders
            .iter()
            .filter(|p| !s.hidden.contains(&format!("link:{p}")))
            .map(PathBuf::from)
            .collect();
        let items = library::scan(s.library.clone(), linked);
        let categories = KINDS
            .iter()
            .map(|k| (k.to_string(), library::categories(s.library.clone(), k)))
            .collect();
        Self { items, categories }
    }
}
pub struct Profile {
    pub dir: PathBuf,
    pub settings: Settings,
    pub favs: HashSet<String>,
    pub meta: Value,
    pub files: Inventory,
    pub rows: Vec<usize>,
    pub view: View,
    pub query: String,
    pub selected: Vec<String>,
    pub recent: Option<String>,
    pub dirty: bool,
}
impl Profile {
    pub fn open(dir: PathBuf) -> io::Result<Self> {
        let settings: Settings = load(&dir.join("settings.json"))?;
        let mut meta: Value = load(&dir.join("meta.json"))?;
        if !meta.is_object() {
            meta = json!({})
        }
        let favs = load(&dir.join("favourites.json"))?;
        for k in KINDS {
            fs::create_dir_all(settings.library.join(k))?
        }
        fs::create_dir_all(dir.join("cache"))?;
        let mut profile = Self {
            dir,
            settings,
            favs,
            meta,
            files: Inventory {
                items: vec![],
                categories: HashMap::new(),
            },
            rows: vec![],
            view: View::new("kind", "Songs", ""),
            query: String::new(),
            selected: vec![],
            recent: None,
            dirty: false,
        };
        profile.refilter();
        Ok(profile)
    }
    pub fn save(&self) -> io::Result<()> {
        save(&self.dir.join("settings.json"), &self.settings)?;
        save(&self.dir.join("favourites.json"), &self.favs)?;
        save(&self.dir.join("meta.json"), &self.meta)
    }
    pub fn key(&self, p: &str) -> String {
        Path::new(p)
            .strip_prefix(&self.settings.library)
            .map(|q| q.to_string_lossy().replace('\\', "/"))
            .unwrap_or_else(|_| p.into())
    }
    pub fn is_fav(&self, p: &str) -> bool {
        self.favs.contains(&self.key(p))
    }
    pub fn toggle(&mut self) {
        let on = !self.selected.iter().all(|s| self.is_fav(s));
        for p in &self.selected {
            let k = self.key(p);
            if on {
                self.favs.insert(k);
            } else {
                self.favs.remove(&k);
            }
        }
        self.dirty = true;
        self.refilter()
    }
    pub fn refilter(&mut self) {
        let q = if self.query.starts_with("http") || self.query.starts_with("spotify:") {
            vec![]
        } else {
            self.query
                .to_lowercase()
                .split_whitespace()
                .map(str::to_owned)
                .collect()
        };
        self.rows = view::filter_rows(
            &self.files.items,
            &self.meta,
            &self.view.how,
            &self.view.kind,
            &self.view.folder,
            q,
            self.settings.hidden.clone(),
            self.settings.linked_folders.clone(),
            self.favs.clone(),
            &self.settings.library.to_string_lossy(),
            self.settings.sort.clone(),
        );
        self.selected
            .retain(|p| self.rows.iter().any(|&n| self.files.items[n].path == *p));
        if self.selected.is_empty()
            && let Some(i) = self.rows.first()
        {
            self.selected.push(self.files.items[*i].path.clone());
        }
    }
    pub fn choose(&mut self, v: View) {
        self.view = v;
        self.selected.clear();
        self.refilter()
    }
    pub fn selected(&self) -> Option<&Item> {
        self.find(self.selected.first()?)
    }
    pub fn find(&self, p: &str) -> Option<&Item> {
        self.files.items.iter().find(|i| i.path == p)
    }
    pub fn title(&self, i: &Item) -> String {
        self.meta[&i.fid]["title"]
            .as_str()
            .filter(|s| !s.is_empty())
            .unwrap_or(&i.title)
            .into()
    }
    pub fn folder(&self, kind: &str, cat: &str) -> io::Result<PathBuf> {
        if !KINDS.contains(&kind) {
            return Err(io::Error::other("Unknown library type"));
        }
        Ok(self
            .settings
            .library
            .join(kind)
            .join(library::clean_path(cat)?.replace('/', "\\")))
    }
    pub fn renamed(&mut self, old: &str, new: &str) {
        let a = self.key(old);
        let b = self.key(new);
        if self.favs.remove(&a) {
            self.favs.insert(b);
        }
        for path in &mut self.selected {
            if path == old {
                *path = new.to_string();
            }
        }
        if self.settings.resume_path == old {
            self.settings.resume_path = new.to_string()
        }
        self.dirty = true;
    }
    pub fn rename(&mut self, name: &str) -> io::Result<()> {
        let Some(item) = self.selected().cloned() else {
            return Ok(());
        };
        let old = Path::new(&item.path);
        let mut stem = library::clean(name)?;
        if let Some(ext) = old.extension() {
            stem.push('.');
            stem.push_str(&ext.to_string_lossy())
        }
        let new = old.with_file_name(stem);
        library::rename_to(old.into(), new.clone())?;
        self.renamed(&item.path, &new.to_string_lossy());
        Ok(())
    }
    pub fn move_items(&mut self, kind: &str, folder: &str, op: &str) -> io::Result<()> {
        let dir = self.folder(kind, folder)?;
        for p in self.selected.clone() {
            let mode = if op == "move" && self.find(&p).is_some_and(|i| i.linked) {
                "copy"
            } else {
                op
            };
            let (new, _) = library::transfer(p.clone().into(), dir.clone(), mode)?;
            if mode == "move" {
                self.renamed(&p, &new)
            }
        }
        Ok(())
    }
    pub fn rename_dir(&mut self, v: &View, name: &str) -> io::Result<()> {
        let old = self.folder(&v.kind, &v.folder)?;
        let new = old.with_file_name(library::clean(name)?);
        library::rename_to(old.clone(), new.clone())?;
        let prefix = self.key(&old.to_string_lossy()) + "/";
        let replace = self.key(&new.to_string_lossy()) + "/";
        self.favs = self
            .favs
            .iter()
            .map(|s| {
                if s.starts_with(&prefix) {
                    s.replacen(&prefix, &replace, 1)
                } else {
                    s.clone()
                }
            })
            .collect();
        self.dirty = true;
        Ok(())
    }
    pub fn link_dir(&mut self, p: PathBuf) -> io::Result<()> {
        if self.settings.library.starts_with(&p) || p.starts_with(&self.settings.library) {
            return Err(io::Error::other("This folder overlaps the library."));
        }
        let p = p.to_string_lossy().into_owned();
        if !self.settings.linked_folders.contains(&p) {
            self.settings.linked_folders.push(p);
            self.dirty = true;
        }
        Ok(())
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn nested_library() -> io::Result<()> {
        let d = tempfile::tempdir()?;
        let s = Settings {
            library: d.path().join("media"),
            ..Default::default()
        };
        save(&d.path().join("settings.json"), &s)?;
        let mut p = Profile::open(d.path().into())?;
        let a = p.folder("Songs", "Gym/Night")?;
        fs::create_dir_all(&a)?;
        fs::write(a.join("winter_test.mp3"), "track")?;
        p.files = Inventory::scan(&s);
        p.refilter();
        p.toggle();
        p.rename("Ice")?;
        p.files = Inventory::scan(&s);
        p.refilter();
        p.move_items("Songs", "Relax", "link")?;
        p.files = Inventory::scan(&s);
        p.refilter();
        assert_eq!(p.files.items.len(), 2);
        assert_eq!(p.rows.len(), 1);
        p.choose(View::new("fav", "", ""));
        assert_eq!(p.selected().unwrap().title, "Ice");
        p.save()?;
        assert_eq!(Profile::open(d.path().into())?.favs, p.favs);
        Ok(())
    }
}
