//! The music library: the audio files in the music folders, with their tags and lengths, kept in
//! library.json. A scan runs in the background (at start and when asked); files that haven't changed
//! (same size and time) aren't read again.

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Instant, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::deck;
use crate::schedule::{is_playlist, is_sound};

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Track {
    pub path: String,
    #[serde(default)]
    pub title: Option<String>,
    #[serde(default)]
    pub artist: Option<String>,
    #[serde(default)]
    pub album: Option<String>,
    /// Length, when the file says it.
    #[serde(default)]
    pub seconds: Option<f64>,
    pub size: u64,
    /// Last change, seconds since 1970.
    pub modified: u64,
}

impl Track {
    /// "Artist - Title", the title alone, or the file name.
    pub fn display(&self) -> String {
        match (&self.artist, &self.title) {
            (Some(artist), Some(title)) => format!("{artist} - {title}"),
            (None, Some(title)) => title.clone(),
            _ => deck::title_of(&self.path),
        }
    }

    fn words(&self) -> String {
        [self.artist.as_deref(), self.title.as_deref(), self.album.as_deref(), Some(&self.path)]
            .into_iter()
            .flatten()
            .collect::<Vec<_>>()
            .join(" ")
            .to_lowercase()
    }

    fn to_json(&self) -> Value {
        json!({"path": self.path, "title": self.title, "artist": self.artist, "album": self.album,
               "seconds": self.seconds, "display": self.display()})
    }
}

#[derive(Default)]
struct Contents {
    tracks: Vec<Track>,
    /// Lower-case words of each track, for searching.
    words: Vec<String>,
    by_path: HashMap<String, usize>,
}

impl Contents {
    fn new(mut tracks: Vec<Track>) -> Self {
        tracks.sort_by_cached_key(|t| (t.artist.clone().unwrap_or_default().to_lowercase(), t.display().to_lowercase()));
        let words = tracks.iter().map(Track::words).collect();
        let by_path = tracks.iter().enumerate().map(|(i, t)| (key(&t.path), i)).collect();
        Contents { tracks, words, by_path }
    }
}

/// Paths compare without case on Windows (and with either slash).
pub fn key(path: &str) -> String {
    if cfg!(windows) { path.to_lowercase().replace('/', "\\") } else { path.to_string() }
}

/// Whether `path` is inside `folder` (or one of its subfolders).
fn inside(path_key: &str, folder: &str) -> bool {
    let folder = key(folder);
    let folder = folder.trim_end_matches(['\\', '/']);
    !folder.is_empty() && path_key.len() > folder.len() && path_key.starts_with(folder) && matches!(path_key.as_bytes()[folder.len()], b'\\' | b'/')
}

pub struct Library {
    data_dir: PathBuf,
    contents: Mutex<Contents>,
    pub scanning: AtomicBool,
    /// Files looked at in the scan under way.
    pub scanned: AtomicU64,
    last_scan: Mutex<Value>,
}

impl Library {
    pub fn load(data_dir: &Path) -> Arc<Library> {
        let tracks: Vec<Track> = std::fs::read_to_string(data_dir.join("library.json"))
            .ok()
            .and_then(|t| serde_json::from_str(&t).ok())
            .unwrap_or_default();
        Arc::new(Library {
            data_dir: data_dir.to_path_buf(),
            contents: Mutex::new(Contents::new(tracks)),
            scanning: AtomicBool::new(false),
            scanned: AtomicU64::new(0),
            last_scan: Mutex::new(Value::Null),
        })
    }

    /// The name shown for a file: its tags when it is in the library.
    pub fn display(&self, path: &str) -> Option<String> {
        let contents = self.contents.lock().ok()?;
        contents.by_path.get(&key(path)).map(|&i| contents.tracks[i].display())
    }

    pub fn track(&self, path: &str) -> Option<Track> {
        let contents = self.contents.lock().ok()?;
        contents.by_path.get(&key(path)).map(|&i| contents.tracks[i].clone())
    }

    /// The tracks inside `folders` (every track when `folders` is empty).
    pub fn tracks_under(&self, folders: &[String]) -> Vec<Track> {
        let contents = self.contents.lock().unwrap();
        contents.tracks.iter().filter(|t| folders.is_empty() || { let k = key(&t.path); folders.iter().any(|f| inside(&k, f)) }).cloned().collect()
    }

    /// Tracks whose artist, title, album or path contain every word of `search`.
    pub fn search(&self, search: &str, offset: usize, limit: usize) -> Value {
        let words: Vec<String> = search.split_whitespace().map(str::to_lowercase).collect();
        let contents = self.contents.lock().unwrap();
        let matching: Vec<usize> = (0..contents.tracks.len()).filter(|&i| words.iter().all(|w| contents.words[i].contains(w.as_str()))).collect();
        let page: Vec<Value> = matching.iter().skip(offset).take(limit).map(|&i| contents.tracks[i].to_json()).collect();
        json!({
            "total": matching.len(),
            "count": contents.tracks.len(),
            "tracks": page,
            "scanning": self.scanning.load(Ordering::Acquire),
            "scanned": self.scanned.load(Ordering::Relaxed),
            "last_scan": *self.last_scan.lock().unwrap(),
        })
    }

    /// Scans `folders` in the background, unless a scan is already running. `log` gets a summary.
    /// `done` gets the summary and every track's path.
    pub fn scan(self: &Arc<Self>, folders: Vec<String>, done: impl Fn(&str, Vec<String>) + Send + 'static) -> bool {
        if self.scanning.swap(true, Ordering::AcqRel) {
            return false;
        }
        let library = self.clone();
        let started = std::thread::Builder::new().name("radiq-library".into()).spawn(move || {
            library.scanned.store(0, Ordering::Relaxed);
            let begun = Instant::now();
            let known: HashMap<String, Track> = {
                let contents = library.contents.lock().unwrap();
                contents.tracks.iter().map(|t| (key(&t.path), t.clone())).collect()
            };
            let mut files = Vec::new();
            let mut missing = Vec::new();
            for folder in &folders {
                if Path::new(folder).is_dir() {
                    walk(Path::new(folder), &mut files);
                } else {
                    missing.push(folder.clone());
                }
            }
            files.sort();
            files.dedup();
            let mut tracks = Vec::with_capacity(files.len());
            let (mut new, mut read_again) = (0, 0);
            for file in files {
                library.scanned.fetch_add(1, Ordering::Relaxed);
                let Ok(meta) = std::fs::metadata(&file) else { continue };
                let size = meta.len();
                let modified = meta.modified().ok().and_then(|m| m.duration_since(UNIX_EPOCH).ok()).map(|d| d.as_secs()).unwrap_or(0);
                let path = file.to_string_lossy().to_string();
                match known.get(&key(&path)) {
                    Some(track) if track.size == size && track.modified == modified => tracks.push(track.clone()),
                    old => {
                        if old.is_some() {
                            read_again += 1;
                        } else {
                            new += 1;
                        }
                        let (tags, seconds) = deck::read_tags(&path).unwrap_or_default();
                        tracks.push(Track { path, title: tags.title, artist: tags.artist, album: tags.album, seconds, size, modified });
                    }
                }
            }
            let gone = known.len() + new - tracks.len();
            if let Ok(text) = serde_json::to_string(&tracks) {
                let _ = std::fs::write(library.data_dir.join("library.json"), text);
            }
            let count = tracks.len();
            let paths: Vec<String> = tracks.iter().map(|t| t.path.clone()).collect();
            *library.contents.lock().unwrap() = Contents::new(tracks);
            let summary = json!({"tracks": count, "new": new, "changed": read_again, "gone": gone,
                                 "seconds": (begun.elapsed().as_secs_f64() * 10.0).round() / 10.0, "missing_folders": missing});
            done(&format!("library scanned: {count} tracks ({new} new, {read_again} changed, {gone} gone) in {:.1} s{}", begun.elapsed().as_secs_f64(),
                if missing.is_empty() { String::new() } else { format!("; folders not found: {}", missing.join(", ")) }), paths);
            *library.last_scan.lock().unwrap() = summary;
            library.scanning.store(false, Ordering::Release);
        });
        if started.is_err() {
            self.scanning.store(false, Ordering::Release);
        }
        started.is_ok()
    }
}

/// The audio files under `folder` (playlists, scripts and other files left out).
pub fn walk(folder: &Path, files: &mut Vec<PathBuf>) {
    let Ok(entries) = std::fs::read_dir(folder) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        let Ok(kind) = entry.file_type() else { continue };
        if kind.is_dir() {
            walk(&path, files);
        } else if kind.is_file() {
            let text = path.to_string_lossy();
            if path.extension().is_some() && is_sound(&text) && !is_playlist(&text) {
                files.push(path);
            }
        }
    }
}
