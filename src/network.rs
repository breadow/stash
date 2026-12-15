use crate::{library, media, player, sources};
use regex::Regex;
use reqwest::blocking::Client;
use rustypipe::{client::RustyPipe, model::VideoItem, param::StreamFilter};
use serde_json::{Value, json};
use std::{
    collections::HashSet,
    path::{Path, PathBuf},
    sync::{LazyLock, Mutex},
    time::Duration,
};
pub type Result<T> = std::result::Result<T, Box<dyn std::error::Error + Send + Sync>>;
#[derive(Clone, Default, Debug)]
pub struct Hit {
    pub title: String,
    pub artist: String,
    pub album: String,
    pub url: String,
    pub cover: String,
    pub preview: String,
    pub source: String,
    pub length: f64,
    pub album_id: u64,
    pub artist_id: u64,
}
impl Hit {
    pub fn name(&self) -> String {
        if self.artist.is_empty() {
            self.title.clone()
        } else {
            format!("{} - {}", self.artist, self.title)
        }
    }
    pub fn meta(&self) -> Value {
        json!({"cover_url":self.cover,"source":self.source,"title":self.title,"artist":self.artist,"album":self.album,"url":self.url,"duration":self.length,"album_id":self.album_id,"artist_id":self.artist_id})
    }
}
static HTTP: LazyLock<Client> = LazyLock::new(|| {
    Client::builder()
        .user_agent(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
        )
        .timeout(Duration::from_secs(20))
        .build()
        .unwrap()
});
fn text(url: &str) -> Result<String> {
    Ok(HTTP.get(url).send()?.error_for_status()?.text()?)
}
pub fn json_url(url: &str) -> Result<Value> {
    Ok(HTTP.get(url).send()?.error_for_status()?.json()?)
}
fn strval(v: &Value) -> String {
    v.as_str().unwrap_or_default().to_owned()
}
pub fn art(url: &str, out: &Path) -> Result<()> {
    if !url.starts_with("https://") {
        return Err("No cover available".into());
    }
    let bytes = HTTP.get(url).send()?.error_for_status()?.bytes()?;
    let img = image::load_from_memory(&bytes)?.thumbnail(900, 900);
    std::fs::create_dir_all(out.parent().unwrap())?;
    img.to_rgb8().save(out)?;
    Ok(())
}
fn encode(s: &str) -> String {
    url::form_urlencoded::byte_serialize(s.as_bytes()).collect()
}
pub fn deezer(q: &str) -> Result<Vec<Hit>> {
    let url = if let Some(id) = q.strip_prefix("album:").and_then(|v| v.parse::<u64>().ok()) {
        format!("https://api.deezer.com/album/{id}")
    } else if let Some(id) = q
        .strip_prefix("artist:")
        .and_then(|v| v.parse::<u64>().ok())
    {
        format!("https://api.deezer.com/artist/{id}/top?limit=60")
    } else {
        format!("https://api.deezer.com/search?limit=30&q={}", encode(q))
    };
    let obj = json_url(&url)?;
    let album = obj["tracks"]["data"].is_array();
    let rows = if album {
        &obj["tracks"]["data"]
    } else {
        &obj["data"]
    };
    Ok(rows
        .as_array()
        .ok_or("Catalogue unavailable")?
        .iter()
        .map(|v| {
            let a = if album { &obj } else { &v["album"] };
            Hit {
                source: "Deezer".into(),
                url: strval(&v["link"]),
                title: strval(&v["title"]),
                artist: strval(&v["artist"]["name"]),
                album: strval(&a["title"]),
                cover: strval(&a["cover_big"]),
                preview: strval(&v["preview"]),
                length: v["duration"].as_f64().unwrap_or_default(),
                artist_id: v["artist"]["id"].as_u64().unwrap_or(0),
                album_id: a["id"].as_u64().unwrap_or(0),
            }
        })
        .collect())
}
fn rt() -> &'static tokio::runtime::Runtime {
    static RT: LazyLock<tokio::runtime::Runtime> = LazyLock::new(|| {
        tokio::runtime::Builder::new_multi_thread()
            .worker_threads(2)
            .enable_all()
            .build()
            .unwrap()
    });
    &RT
}
fn pipe() -> &'static RustyPipe {
    static PIPE: LazyLock<RustyPipe> = LazyLock::new(|| {
        RustyPipe::builder()
            .no_storage()
            .build()
            .expect("YouTube client")
    });
    &PIPE
}
fn youtube(q: &str) -> Result<Vec<Hit>> {
    let results = rt().block_on(async {
        tokio::time::timeout(
            Duration::from_secs(24),
            pipe().query().search::<VideoItem, _>(q),
        )
        .await
    })??;
    Ok(results
        .items
        .items
        .into_iter()
        .filter(|v| !v.is_live && !v.is_upcoming)
        .take(16)
        .map(|v| Hit {
            source: "YouTube".into(),
            title: v.name,
            artist: v.channel.map(|c| c.name).unwrap_or_default(),
            url: format!("https://www.youtube.com/watch?v={}", v.id),
            cover: format!("https://i.ytimg.com/vi/{}/hqdefault.jpg", v.id),
            length: v.duration.unwrap_or_default() as _,
            ..Default::default()
        })
        .collect())
}
fn sc_key() -> Result<String> {
    static KEY: Mutex<String> = Mutex::new(String::new());
    let mut key = KEY.lock().unwrap();
    if !key.is_empty() {
        return Ok(key.clone());
    }
    let html = text("https://soundcloud.com/")?;
    let js = Regex::new(r#"https://a-v2\.sndcdn\.com/assets/[^"]+?\.js"#)?;
    let re = Regex::new(r#"client_id\s*:\s*"([A-Za-z0-9]{32})""#)?;
    for u in js.find_iter(&html).collect::<Vec<_>>().iter().rev().take(8) {
        if let Ok(s) = text(u.as_str())
            && let Some(c) = re.captures(&s)
        {
            *key = c[1].to_owned();
            return Ok(key.clone());
        }
    }
    Err("SoundCloud is unavailable".into())
}
fn sc_hit(v: &Value) -> Hit {
    Hit {
        artist_id: v["user"]["id"].as_u64().unwrap_or_default(),
        title: strval(&v["title"]),
        artist: strval(&v["user"]["username"]),
        url: strval(&v["permalink_url"]),
        cover: strval(&v["artwork_url"]).replace("-large.", "-t500x500."),
        source: "SoundCloud".into(),
        length: v["duration"].as_f64().unwrap_or(0.) / 1000.,
        ..Default::default()
    }
}
fn soundcloud(q: &str) -> Result<Vec<Hit>> {
    let obj = json_url(&format!(
        "https://api-v2.soundcloud.com/search/tracks?q={}&limit=14&client_id={}",
        encode(q),
        sc_key()?
    ))?;
    Ok(obj["collection"]
        .as_array()
        .ok_or("No tracks")?
        .iter()
        .map(sc_hit)
        .collect())
}
fn rank(q: &str, results: &mut Vec<Hit>) {
    let q = sources::norm(q);
    let words = q.split_whitespace().collect::<HashSet<_>>();
    let mut seen = HashSet::new();
    results.retain(|h| {
        let t = sources::norm(&h.title);
        let a = sources::norm(&h.artist);
        let all = format!("{t} {a}");
        let terms = all.split_whitespace().collect::<HashSet<_>>();
        !t.is_empty()
            && words.intersection(&terms).count() * 2 >= words.len()
            && seen.insert((h.source.clone(), t, a, (h.length / 4.).round() as i64))
    });
    results.sort_by_cached_key(|h| {
        let title = sources::norm(&h.title);
        let artist = sources::norm(&h.artist);
        let core = title.strip_prefix(&format!("{artist} ")).unwrap_or(&title);
        let mut score = if q == format!("{artist} {core}") || q == format!("{core} {artist}") {
            0
        } else if core == q {
            10
        } else if q == artist {
            20
        } else {
            30
        };
        for word in [
            "live",
            "cover",
            "remix",
            "slowed",
            "sped",
            "nightcore",
            "instrumental",
            "karaoke",
            "reverb",
            "boosted",
            "loop",
            "extended",
            "tutorial",
        ] {
            if title.split_whitespace().any(|s| s == word) && !words.contains(word) {
                score += 4;
            }
        }
        score - if h.source == "Deezer" { 2 } else { 0 }
    });
}
pub fn search(q: &str) -> Result<Vec<Hit>> {
    if let Some(id) = q
        .strip_prefix("scartist:")
        .and_then(|s| s.parse::<u64>().ok())
    {
        let v = json_url(&format!(
            "https://api-v2.soundcloud.com/users/{id}/tracks?limit=50&client_id={}",
            sc_key()?
        ))?;
        return Ok(v["collection"]
            .as_array()
            .ok_or("No tracks found")?
            .iter()
            .map(sc_hit)
            .collect());
    }
    if let Some(id) = q
        .strip_prefix("scalbum:")
        .and_then(|s| s.parse::<u64>().ok())
    {
        let v = json_url(&format!(
            "https://api-v2.soundcloud.com/playlists/{id}?client_id={}",
            sc_key()?
        ))?;
        return Ok(v["tracks"]
            .as_array()
            .ok_or("No tracks found")?
            .iter()
            .filter(|t| t["title"].is_string())
            .map(|t| Hit {
                album: strval(&v["title"]),
                album_id: id,
                ..sc_hit(t)
            })
            .collect());
    }
    if q.starts_with("album:") || q.starts_with("artist:") {
        return deezer(q);
    }
    let (tx, rx) = std::sync::mpsc::channel();
    for f in [youtube as fn(&str) -> Result<Vec<Hit>>, deezer, soundcloud] {
        let tx = tx.clone();
        let q = q.to_owned();
        std::thread::spawn(move || {
            let _ = tx.send(f(&q));
        });
    }
    drop(tx);
    let mut hits = vec![];
    let mut issue = String::new();
    while let Ok(result) =
        rx.recv_timeout(Duration::from_secs(if hits.is_empty() { 22 } else { 3 }))
    {
        match result {
            Ok(m) => hits.extend(m),
            Err(e) => issue = e.to_string(),
        }
    }
    rank(q, &mut hits);
    if hits.is_empty() && !issue.is_empty() {
        return Err(issue.into());
    }
    Ok(hits)
}
fn spotify(url: &str) -> Result<String> {
    let re = Regex::new(
        r"(?:open\.spotify\.com/(?:intl-[a-z-]+/)?|spotify:)(track|album|playlist)[/:]([A-Za-z0-9]+)",
    )?;
    let m = re
        .captures(url)
        .ok_or("Could not recognise that Spotify link.")?;
    let path = format!("{}/{}", &m[1], &m[2]);
    if let Ok(s) = text(&format!("https://open.spotify.com/embed/{path}"))
        && let Some(title) = sources::spotify_title(&s)
    {
        return Ok(title);
    }
    let v = json_url(&format!(
        "https://open.spotify.com/oembed?url={}",
        encode(&format!("https://open.spotify.com/{path}"))
    ))?;
    Ok(v["title"].as_str().ok_or("No track name found")?.to_owned())
}
fn resolve(hit: &mut Hit, video: bool) -> Result<(String, Option<String>)> {
    let mut id = String::new();
    match sources::detect_source(&hit.url) {
        "youtube" => {
            let url = sources::strip_playlist(&hit.url);
            let re = Regex::new(r"(?:v=|youtu\.be/|shorts/|embed/|live/)([\w-]{11})")?;
            id = re.captures(&url).ok_or("Choose a single YouTube video")?[1].to_owned();
        }
        "spotify" => {
            let name = spotify(&hit.url)?;
            let (a, t) = name.split_once(" - ").unwrap_or(("", &name));
            hit.title = t.to_owned();
            hit.artist = a.into();
        }
        "soundcloud" => {
            let key = sc_key()?;
            let mut v = json_url(&format!(
                "https://api-v2.soundcloud.com/resolve?url={}&client_id={key}",
                encode(&hit.url)
            ))?;
            if let Some(first) = v["tracks"].get(0) {
                v = first.clone()
            }
            *hit = sc_hit(&v);
            if !video
                && let Some(stream) = v["media"]["transcodings"].as_array().and_then(|all| {
                    all.iter()
                        .filter(|t| {
                            t["snipped"] != true && t["format"]["mime_type"] == "audio/mpeg"
                        })
                        .max_by_key(|t| t["format"]["protocol"] == "progressive")
                })
            {
                let endpoint = strval(&stream["url"]);
                if endpoint.starts_with("https://api-v2.soundcloud.com/") {
                    let o = json_url(&format!(
                        "{endpoint}?client_id={key}&track_authorization={}",
                        encode(&strval(&v["track_authorization"]))
                    ))?;
                    if let Some(link) = o["url"].as_str() {
                        return Ok((link.to_owned(), None));
                    }
                }
            }
        }
        _ => {}
    }
    if id.is_empty() {
        if hit.title.is_empty() {
            return Err("No track to look up".into());
        }
        let name = hit.name();
        let mut matches = youtube(&format!("{name} audio"))?;
        rank(&name, &mut matches);
        let found = matches
            .iter()
            .find(|x| hit.length == 0. || (hit.length - x.length).abs() <= 10.)
            .ok_or("No recording with a matching length was found.")?;
        id = found.url.split("v=").last().unwrap_or_default().into();
    }
    let p = rt().block_on(async {
        tokio::time::timeout(Duration::from_secs(40), pipe().query().player(&id)).await
    })??;
    if hit.title.is_empty() {
        hit.title = p.details.name.clone().unwrap_or_else(|| id.clone());
        hit.artist = p.details.channel_name.clone().unwrap_or_default();
    }
    if hit.length > 0.
        && p.details.duration > 0
        && (hit.length - p.details.duration as f64).abs() > 10.
    {
        return Err("The recording has a different duration.".into());
    }
    hit.length = p.details.duration as f64;
    if hit.cover.is_empty() {
        hit.cover = format!("https://i.ytimg.com/vi/{id}/hqdefault.jpg")
    }
    let filter = StreamFilter::new().video_max_res(1080);
    if video {
        let (v, a) = p.select_video_audio_stream(&filter);
        Ok((
            v.ok_or("No playable video stream")?.url.clone(),
            a.map(|a| a.url.clone()),
        ))
    } else if let Some(a) = p.select_audio_stream(&filter) {
        Ok((a.url.clone(), None))
    } else {
        Ok((
            p.select_video_stream(&filter)
                .ok_or("No audio found")?
                .url
                .clone(),
            None,
        ))
    }
}
pub fn download(
    mut hit: Hit,
    video: bool,
    preview: bool,
    root: &Path,
    category: &str,
) -> Result<(PathBuf, Hit)> {
    let (url, second) = if preview && !hit.preview.is_empty() {
        (hit.preview.clone(), None)
    } else {
        resolve(&mut hit, video)?
    };
    if !url.starts_with("https://") || second.as_ref().is_some_and(|s| !s.starts_with("https://")) {
        return Err("Source unavailable".into());
    }
    let name = library::clean(&hit.name())?
        .chars()
        .take(145)
        .collect::<String>();
    let ext = if video { "mp4" } else { "mp3" };
    let dir = if preview {
        root.join("previews")
    } else {
        root.join(if video { "Videos" } else { "Songs" })
            .join(if category.is_empty() {
                if video {
                    "Unsorted".into()
                } else {
                    library::guess_genre(&name).to_owned()
                }
            } else {
                library::clean_path(category)?.replace('/', "\\")
            })
    };
    std::fs::create_dir_all(&dir)?;
    let tmp = tempfile::Builder::new()
        .prefix(".stash-")
        .tempdir_in(&dir)?;
    let path = tmp.path().join(format!("track.{ext}"));
    if preview {
        let start = if hit.length > 75. && hit.preview.is_empty() {
            hit.length * 0.3
        } else {
            0.
        };
        media::clip(url, start, String::new(), false, path.clone())?;
    } else {
        let mut cmd = player::command("ffmpeg");
        cmd.args([
            "-nostdin",
            "-v",
            "error",
            "-rw_timeout",
            "25000000",
            "-i",
            &url,
        ]);
        if let Some(second) = second {
            cmd.args(["-i", &second, "-map", "0:v:0", "-map", "1:a:0"]);
        }
        if video {
            cmd.args([
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
            ]);
        } else {
            cmd.args(["-vn", "-c:a", "libmp3lame", "-b:a", "192k"]);
        }
        for (k, v) in [
            ("title", &hit.title),
            ("artist", &hit.artist),
            ("album", &hit.album),
        ] {
            cmd.arg("-metadata").arg(format!("{k}={v}"));
        }
        if !cmd.arg(&path).status()?.success() {
            return Err("Could not read or convert this stream.".into());
        }
    }
    let target = library::free_path(dir, &format!("{name}.{ext}"))?;
    library::rename_to(path, target.clone())?;
    Ok((target, hit))
}

pub fn match_tags(tags: &Value) -> Option<Hit> {
    let (artist, title, duration) = (
        tags["artist"].as_str()?,
        tags["title"].as_str()?,
        tags["duration"].as_f64()?,
    );
    if artist.is_empty() || title.is_empty() || duration <= 0. {
        return None;
    }
    let candidates = deezer(&format!("artist:\"{artist}\" track:\"{title}\"")).ok()?;
    candidates.into_iter().find(|h| {
        sources::norm(&h.artist) == sources::norm(artist)
            && sources::norm(&h.title) == sources::norm(title)
            && (duration - h.length).abs() <= 3.
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    #[ignore = "Requires internet access to public music catalogues"]
    fn catalogues() {
        let q = "Daft Punk One More Time";
        for (name, source) in [
            ("Deezer", deezer as fn(&str) -> Result<Vec<Hit>>),
            ("YouTube", youtube),
            ("SoundCloud", soundcloud),
        ] {
            let rows = source(q).unwrap_or_else(|e| panic!("{name}: {e}"));
            assert!(!rows.is_empty());
            println!("{name} results {}", rows.len());
            if name == "Deezer" {
                let first = &rows[0];
                assert!(
                    !deezer(&format!("album:{}", first.album_id))
                        .unwrap()
                        .is_empty()
                );
                assert!(
                    !deezer(&format!("artist:{}", first.artist_id))
                        .unwrap()
                        .is_empty()
                );
            }
        }
    }
}
