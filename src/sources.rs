use regex::Regex;
use serde_json::Value;
use std::sync::LazyLock;
use url::Url;
pub fn detect_source(url: &str) -> &'static str {
    let parsed = Url::parse(url).ok();
    let host = parsed.as_ref().and_then(Url::host_str).unwrap_or_default();
    if url.to_ascii_lowercase().starts_with("spotify:") || host.contains("spotify.com") {
        "spotify"
    } else if host.contains("soundcloud.com") || host.contains("snd.sc") {
        "soundcloud"
    } else if host.contains("youtube.com") || host.contains("youtu.be") {
        "youtube"
    } else {
        "other"
    }
}
pub fn strip_playlist(url: &str) -> String {
    let Ok(mut u) = Url::parse(url) else {
        return url.into();
    };
    if u.query().is_none_or(str::is_empty) {
        return url.into();
    }
    let pairs: Vec<_> = u
        .query_pairs()
        .filter(|(k, v)| {
            !v.is_empty()
                && !matches!(
                    k.as_ref(),
                    "list" | "index" | "start_radio" | "pp" | "ab_channel"
                )
        })
        .map(|(k, v)| (k.into_owned(), v.into_owned()))
        .collect();
    u.set_query(None);
    if !pairs.is_empty() {
        u.query_pairs_mut().extend_pairs(pairs);
    }
    u.into()
}
fn entity(v: &Value, depth: usize, fallback: &mut Option<String>) -> Option<String> {
    if depth > 12 {
        return None;
    }
    if let Some(obj) = v.as_object() {
        if obj.contains_key("trackList")
            || ((obj.contains_key("name") || obj.contains_key("title"))
                && (obj.contains_key("artists") || obj.contains_key("subtitle")))
        {
            let mut t = v;
            if matches!(v["type"].as_str(), Some("album" | "playlist"))
                || v["title"].as_str().or(v["name"].as_str()).is_none()
            {
                t = v["trackList"]
                    .get(0)
                    .or_else(|| v["trackListItems"].get(0))
                    .unwrap_or(v)
            }
            if let Some(title) = t["title"]
                .as_str()
                .filter(|s| !s.is_empty())
                .or(t["name"].as_str())
            {
                let artists = t["artists"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(|a| a["name"].as_str())
                    .collect::<Vec<_>>()
                    .join(", ");
                let artist = t["subtitle"]
                    .as_str()
                    .filter(|s| !s.is_empty())
                    .unwrap_or(&artists);
                if !artist.is_empty() {
                    return Some(
                        format!("{artist} - {title}")
                            .trim_matches([' ', '-'])
                            .into(),
                    );
                }
                fallback.get_or_insert_with(|| title.to_owned());
            }
        }
        return obj
            .values()
            .find_map(|child| entity(child, depth + 1, fallback));
    }
    v.as_array()?
        .iter()
        .find_map(|child| entity(child, depth + 1, fallback))
}
pub fn spotify_title(html: &str) -> Option<String> {
    static SCRIPTS: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
            r#"(?s)<script[^>]*(?:id="__NEXT_DATA__"|type="application/json")[^>]*>(.*?)</script>"#,
        )
        .unwrap()
    });
    let mut fallback = None;
    for cap in SCRIPTS.captures_iter(html) {
        if let Ok(data) = serde_json::from_str(&cap[1])
            && let Some(s) = entity(&data, 0, &mut fallback)
        {
            return Some(s);
        }
    }
    fallback
}
pub fn norm(text: &str) -> String {
    static BRACKETS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[\(\[].*?[\)\]]").unwrap());
    static VARIANT: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new("mix|nightcore|sped|slow|rework|core|style|live|edit|intro|version").unwrap()
    });
    static FEAT: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\b(feat|ft)\b.*").unwrap());
    static SEP: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[^\w]+").unwrap());
    let text = text.to_lowercase();
    let text = BRACKETS.replace_all(&text, |c: &regex::Captures| {
        if VARIANT.is_match(&c[0]) {
            c[0].to_owned()
        } else {
            " ".to_owned()
        }
    });
    let text = FEAT.replace_all(&text, " ");
    SEP.replace_all(&text, " ").trim().into()
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn single_track() {
        assert_eq!(
            strip_playlist("https://youtu.be/x?list=foo&v=x&index=3&t=6#abc"),
            "https://youtu.be/x?v=x&t=6#abc"
        )
    }
    #[test]
    fn versions() {
        assert_eq!(
            norm("Sun (Frenchcore Remix) [Official] feat. Artist"),
            "sun frenchcore remix"
        )
    }
    #[test]
    fn embed() {
        assert_eq!(spotify_title(r#"<script id="__NEXT_DATA__">{"type":"album","trackList":[{"name":"Song","artists":[{"name":"Singer"}]}]}</script>"#).as_deref(),Some("Singer - Song"))
    }
}
