//! Loudness: every file's integrated loudness (EBU R128, LUFS) and peak, measured in the background
//! and kept in loudness.json, so each file plays at the same level (Config::normalize_loudness).
//!
//! Files about to play (RadiQ's events, the queue) are measured first, the library after. A file is
//! measured again only when it changes (size or time). A file not measured yet plays as it is.

use std::collections::{HashMap, HashSet, VecDeque};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::UNIX_EPOCH;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::deck;

/// A quiet file is never turned up more than this.
const MAX_BOOST_DB: f64 = 10.0;
/// ...nor so far that its loudest sample goes above this (a file is never cut more than its loudness
/// needs because of its peak: loud MP3s often decode above full scale).
const PEAK_CEILING_DB: f64 = -1.0;
/// With the limiter on, a quiet file may go this far past the ceiling: the limiter turns those
/// peaks down (more would be heard as pumping).
const MAX_LIMITING_DB: f64 = 6.0;
/// Nor down more than this.
const MAX_CUT_DB: f64 = 24.0;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Entry {
    pub path: String,
    pub size: u64,
    pub modified: u64,
    /// Integrated loudness; None for a silent file.
    pub lufs: Option<f64>,
    /// Loudest sample, 0-1.
    pub peak: f64,
    /// Where its fade-out begins, for each of `deck::FADE_DB` (seconds; None: it never got that
    /// loud). Entries measured before 0.12 have none and are measured again.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fades: Option<Vec<Option<f64>>>,
    /// Where its intro (or fade-in) has risen to within each of `deck::FADE_DB` of its loudness
    /// (seconds). Entries measured before these have none and are measured again.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rises: Option<Vec<Option<f64>>>,
    /// Its first sample above each of `deck::AUDIBLE_DB` (seconds).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub audible: Option<Vec<Option<f64>>>,
}

impl Entry {
    /// Where its fade-out begins at `db` under its loudness (the nearest of `deck::FADE_DB`).
    pub fn fade_at(&self, db: f64) -> Option<f64> {
        let i = deck::FADE_DB.iter().enumerate().min_by(|a, b| (a.1 - db).abs().total_cmp(&(b.1 - db).abs()))?.0;
        self.fades.as_ref()?.get(i).copied().flatten()
    }

    /// Where its intro has risen to `db` under its loudness (the nearest of `deck::FADE_DB`).
    pub fn rise_at(&self, db: f64) -> Option<f64> {
        let i = deck::FADE_DB.iter().enumerate().min_by(|a, b| (a.1 - db).abs().total_cmp(&(b.1 - db).abs()))?.0;
        self.rises.as_ref()?.get(i).copied().flatten()
    }

    /// Its first sample above `db` dBFS (the nearest of `deck::AUDIBLE_DB`): where silence trimming
    /// starts it.
    pub fn audible_at(&self, db: f64) -> Option<f64> {
        let i = deck::AUDIBLE_DB.iter().enumerate().min_by(|a, b| (a.1 - db).abs().total_cmp(&(b.1 - db).abs()))?.0;
        self.audible.as_ref()?.get(i).copied().flatten()
    }
}

fn key(path: &str) -> String {
    if cfg!(windows) { path.to_lowercase() } else { path.to_string() }
}

fn stamp(path: &str) -> Option<(u64, u64)> {
    let meta = std::fs::metadata(path).ok()?;
    let modified = meta.modified().ok().and_then(|m| m.duration_since(UNIX_EPOCH).ok()).map(|d| d.as_secs()).unwrap_or(0);
    Some((meta.len(), modified))
}

/// The gain (dB) that brings a file measured at `lufs` with `peak` to `target` (`limit`: the
/// limiter is on).
pub fn gain_db(lufs: Option<f64>, peak: f64, target: f64, limit: bool) -> f64 {
    let Some(lufs) = lufs else { return 0.0 };
    let mut gain = (target - lufs).clamp(-MAX_CUT_DB, MAX_BOOST_DB);
    if gain > 0.0 && peak > 0.0 {
        let past = if limit { MAX_LIMITING_DB } else { 0.0 };
        gain = gain.min((PEAK_CEILING_DB + past - 20.0 * peak.log10()).max(0.0));
    }
    gain
}

pub struct Loudness {
    file: PathBuf,
    cache: Mutex<HashMap<String, Entry>>,
    todo: Mutex<(VecDeque<String>, HashSet<String>)>,
    wake: Condvar,
    busy: AtomicBool,
}

impl Loudness {
    pub fn start(data_dir: &Path, log: impl Fn(&str) + Send + 'static) -> Arc<Loudness> {
        let file = data_dir.join("loudness.json");
        let entries: Vec<Entry> = std::fs::read_to_string(&file).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
        let loudness = Arc::new(Loudness {
            file,
            cache: Mutex::new(entries.into_iter().map(|e| (key(&e.path), e)).collect()),
            todo: Mutex::new((VecDeque::new(), HashSet::new())),
            wake: Condvar::new(),
            busy: AtomicBool::new(false),
        });
        let worker = loudness.clone();
        let _ = std::thread::Builder::new().name("radiq-loudness".into()).spawn(move || worker.work(log));
        loudness
    }

    /// The measurement of `path` if it is current (the file hasn't changed since).
    pub fn get(&self, path: &str) -> Option<Entry> {
        let entry = self.cache.lock().ok()?.get(&key(path)).cloned()?;
        let (size, modified) = stamp(path)?;
        (entry.size == size && entry.modified == modified).then_some(entry)
    }

    /// Asks for `files` to be measured (those not measured or changed); `soon` puts them first.
    pub fn request(&self, files: &[String], soon: bool) {
        let wanted: Vec<&String> = files.iter().filter(|f| deck_like(f) && self.get(f).is_none_or(|e| e.fades.is_none() || e.rises.is_none())).collect();
        if wanted.is_empty() {
            return;
        }
        let mut todo = self.todo.lock().unwrap();
        for file in wanted.into_iter().rev() {
            let k = key(file);
            if soon {
                if todo.1.contains(&k) {
                    todo.0.retain(|f| key(f) != k);
                }
                todo.0.push_front(file.clone());
            } else if !todo.1.contains(&k) {
                todo.0.push_back(file.clone());
            }
            todo.1.insert(k);
        }
        self.wake.notify_one();
    }

    /// Files waiting to be measured (with the one being measured).
    pub fn pending(&self) -> usize {
        self.todo.lock().map(|t| t.0.len()).unwrap_or(0) + self.busy.load(Ordering::Relaxed) as usize
    }

    pub fn to_json(&self, path: &str, target: f64, limit: bool) -> Value {
        match self.get(path) {
            Some(e) => json!({"lufs": e.lufs.map(|l| (l * 10.0).round() / 10.0), "peak": e.peak,
                              "gain_db": (gain_db(e.lufs, e.peak, target, limit) * 10.0).round() / 10.0}),
            None => Value::Null,
        }
    }

    fn work(&self, log: impl Fn(&str)) {
        let mut since_save = 0;
        loop {
            let next = {
                let mut todo = self.todo.lock().unwrap();
                loop {
                    if let Some(file) = todo.0.pop_front() {
                        todo.1.remove(&key(&file));
                        self.busy.store(true, Ordering::Relaxed);
                        break Some(file);
                    }
                    self.busy.store(false, Ordering::Relaxed);
                    if since_save > 0 {
                        break None;
                    }
                    todo = self.wake.wait(todo).unwrap();
                }
            };
            let Some(file) = next else {
                self.save();
                since_save = 0;
                continue;
            };
            let Some((size, modified)) = stamp(&file) else { continue };
            match deck::measure(&file) {
                Ok(deck::Measure { lufs, peak, fades, rises, audible }) => {
                    let entry = Entry { path: file.clone(), size, modified, lufs, peak, fades: Some(fades), rises: Some(rises), audible: Some(audible) };
                    self.cache.lock().unwrap().insert(key(&file), entry);
                    since_save += 1;
                    if since_save >= 25 {
                        self.save();
                        since_save = 0;
                    }
                }
                Err(error) => log(&format!("loudness: {error}")),
            }
        }
    }

    fn save(&self) {
        let entries: Vec<Entry> = self.cache.lock().unwrap().values().cloned().collect();
        if let Ok(text) = serde_json::to_string(&entries) {
            let _ = std::fs::write(&self.file, text);
        }
    }
}

/// Sound files only (a mention's script, a playlist or a missing file is not measured).
fn deck_like(path: &str) -> bool {
    crate::schedule::is_sound(path) && !crate::schedule::is_playlist(path) && Path::new(path).is_file()
}

#[cfg(test)]
mod tests {
    fn gain_db(lufs: Option<f64>, peak: f64, target: f64) -> f64 {
        super::gain_db(lufs, peak, target, false)
    }

    fn gain_db_limited(lufs: Option<f64>, peak: f64, target: f64) -> f64 {
        super::gain_db(lufs, peak, target, true)
    }

    #[test]
    fn gains() {
        assert_eq!(gain_db(Some(-10.0), 0.5, -16.0), -6.0); // loud: turned down
        assert_eq!(gain_db(Some(-20.0), 0.1, -16.0), 4.0); // quiet: turned up
        assert_eq!(gain_db(Some(-40.0), 0.01, -16.0), 10.0); // at most +10 dB
        assert!((gain_db(Some(-22.0), 0.5, -16.0) - (-1.0 - 20.0 * 0.5f64.log10())).abs() < 1e-9); // peak kept under -1 dBFS
        assert_eq!(gain_db(None, 0.0, -16.0), 0.0); // silent file: as it is
        assert_eq!(gain_db(Some(10.0), 1.0, -16.0), -24.0); // at most -24 dB
        assert_eq!(gain_db(Some(-10.0), 3.5, -16.0), -6.0); // a peak above full scale doesn't cut more
        assert_eq!(gain_db(Some(-20.0), 1.2, -16.0), 0.0); // ...nor make a boost a cut
        // with the limiter: up to 6 dB past the peak
        assert!((gain_db_limited(Some(-26.0), 0.9, -16.0) - (5.0 - 20.0 * 0.9f64.log10())).abs() < 1e-9);
        assert_eq!(gain_db_limited(Some(-20.0), 0.5, -16.0), 4.0); // within it: what the loudness needs
        assert_eq!(gain_db_limited(Some(-40.0), 0.01, -16.0), 10.0); // still at most +10 dB
        assert_eq!(gain_db_limited(Some(-10.0), 1.0, -16.0), -6.0); // a cut is the same
    }
}
