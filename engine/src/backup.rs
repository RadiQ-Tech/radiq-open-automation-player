//! Backups of what exists only on this PC, and restoring them (like RadiQ Desktop's).
//!
//! A backup is one zip (radiqplayer_backup_YYYY-MM-DD_HHMMSS.zip) in the backup folder (config `backup.folder`,
//! by default `backups` in the data folder; better another drive) with a manifest.json: when, why, the version,
//! the files. It holds the settings and schedules (every .json of the data folder: config with its keys, events,
//! queue, cues, songs, carts, music, plans, the window's...), the play log, and RadiQ Online's copy and the proof
//! of play not yet sent (online/). Media (voice tracks, downloaded ads, call recordings) only when asked: the ads
//! come back with the next sync. Each file's CRC is checked when the zip is read.
//!
//! Daily (`backup.daily`, on): one when the newest is a day old, 10 minutes after the engine starts. Kept: the
//! newest of each of the last 7 days, of each of the 4 weeks before, and 5 others (by hand, before a restore).
//!
//! A restore can't replace files the engine has open: it is staged (restore_pending.json) and applied at the next
//! start, before anything is read (`apply_pending`); a backup of the state then is made first, so it can be undone.
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

use chrono::{Datelike, Local, NaiveDateTime};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

const PREFIX: &str = "radiqplayer_backup_";
const PENDING: &str = "restore_pending.json";
const RESULT: &str = "restore_result.json";
const KEEP_DAILY: usize = 7;
const KEEP_WEEKLY: usize = 4;
const KEEP_OTHER: usize = 5;
/// Never in a backup: what is rebuilt, or of this run only.
const LEFT_OUT: &[&str] = &["engine.lock", "watchdog.lock", "window.alive", PENDING, RESULT, "window_watchdog.json"];
const MEDIA: &[&str] = &["voicetracks", "online/ads", "online/recordings"];

fn yes() -> bool {
    true
}

/// Settings › Options › Backup (config.json `backup`).
#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct BackupConfig {
    /// None: `backups` in the data folder.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub folder: Option<String>,
    #[serde(default = "yes")]
    pub daily: bool,
    /// Voice tracks, downloaded ads and call recordings too.
    #[serde(default)]
    pub include_media: bool,
}

impl Default for BackupConfig {
    fn default() -> Self {
        BackupConfig { folder: None, daily: true, include_media: false }
    }
}

pub fn folder(config: &BackupConfig, data_dir: &Path) -> PathBuf {
    match config.folder.as_deref().map(str::trim).filter(|f| !f.is_empty()) {
        Some(f) => PathBuf::from(f),
        None => data_dir.join("backups"),
    }
}

/// The files a backup holds, as paths inside the data folder ("events.json", "online/state.json"...).
fn collect(data_dir: &Path, media: bool, backups: &Path) -> Vec<String> {
    let mut out = Vec::new();
    let Ok(entries) = std::fs::read_dir(data_dir) else { return out };
    for entry in entries.flatten() {
        let path = entry.path();
        let name = entry.file_name().to_string_lossy().to_string();
        if path.is_file() {
            let keep = (name.ends_with(".json") || name.ends_with(".jsonl")) && !LEFT_OUT.contains(&name.as_str());
            if keep {
                out.push(name);
            }
        }
    }
    for (folder, wanted) in std::iter::once(("online", false)).chain(MEDIA.iter().map(|m| (*m, true))) {
        if wanted && !media {
            continue;
        }
        let dir = data_dir.join(folder);
        if dir.starts_with(backups) {
            continue;
        }
        let Ok(entries) = std::fs::read_dir(&dir) else { continue };
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            let ok = entry.path().is_file() && !name.ends_with(".part") && !name.ends_with(".tmp") && !name.ends_with(".headers")
                && !name.starts_with("checking-") && (wanted || name.ends_with(".json"));
            if ok {
                out.push(format!("{folder}/{name}"));
            }
        }
    }
    out.sort();
    out
}

/// Makes a backup now: its listing entry.
pub fn make(data_dir: &Path, config: &BackupConfig, reason: &str) -> Result<Value, String> {
    let folder = folder(config, data_dir);
    std::fs::create_dir_all(&folder).map_err(|e| format!("can't use the backup folder {}: {e}", folder.display()))?;
    let now = Local::now();
    let mut name = format!("{PREFIX}{}.zip", now.format("%Y-%m-%d_%H%M%S"));
    if folder.join(&name).exists() {
        let stamp = now.format("%Y-%m-%d_%H%M%S%.3f").to_string().replace('.', "_");
        name = format!("{PREFIX}{stamp}.zip");
        // several in one millisecond (a fast PC): never one over another
        let mut n = 2;
        while folder.join(&name).exists() {
            name = format!("{PREFIX}{stamp}_{n}.zip");
            n += 1;
        }
    }
    let files = collect(data_dir, config.include_media, &folder);
    let temp = folder.join(format!("{name}.part"));
    let result = (|| -> Result<Vec<Value>, String> {
        let file = std::fs::File::create(&temp).map_err(|e| e.to_string())?;
        let mut zip = zip::ZipWriter::new(std::io::BufWriter::new(file));
        let options = zip::write::SimpleFileOptions::default().compression_method(zip::CompressionMethod::Deflated);
        let mut listed = Vec::new();
        for rel in &files {
            // a file being replaced this moment: read again
            let mut data = None;
            for _ in 0..5 {
                if let Ok(d) = std::fs::read(data_dir.join(rel)) {
                    data = Some(d);
                    break;
                }
                std::thread::sleep(Duration::from_millis(30));
            }
            let Some(data) = data else { continue };
            zip.start_file(rel.as_str(), options).map_err(|e| e.to_string())?;
            zip.write_all(&data).map_err(|e| e.to_string())?;
            listed.push(json!({"path": rel, "size": data.len()}));
        }
        let manifest = json!({
            "app": "RadiQ Player", "version": crate::player::VERSION, "made_at": now.to_rfc3339_opts(chrono::SecondsFormat::Secs, false),
            "reason": reason, "device": crate::online::device(), "include_media": config.include_media, "files": listed,
        });
        zip.start_file("manifest.json", options).map_err(|e| e.to_string())?;
        zip.write_all(serde_json::to_string_pretty(&manifest).unwrap_or_default().as_bytes()).map_err(|e| e.to_string())?;
        zip.finish().map_err(|e| e.to_string())?.flush().map_err(|e| e.to_string())?;
        Ok(listed)
    })();
    match result {
        Ok(_) => {
            let path = folder.join(&name);
            std::fs::rename(&temp, &path).map_err(|e| e.to_string())?;
            prune(&folder, now.naive_local());
            entry(&path).ok_or_else(|| "the backup was made but can't be read back".to_string())
        }
        Err(e) => {
            let _ = std::fs::remove_file(&temp);
            Err(format!("the backup failed: {e}"))
        }
    }
}

fn manifest(path: &Path) -> Result<Value, String> {
    let file = std::fs::File::open(path).map_err(|e| e.to_string())?;
    let mut zip = zip::ZipArchive::new(file).map_err(|_| "not a backup (not a zip)".to_string())?;
    let mut text = String::new();
    zip.by_name("manifest.json").map_err(|_| "not a RadiQ Player backup (no manifest)".to_string())?
        .read_to_string(&mut text).map_err(|e| e.to_string())?;
    let value: Value = serde_json::from_str(&text).map_err(|_| "its manifest can't be read".to_string())?;
    if value["app"] != "RadiQ Player" {
        return Err("not a RadiQ Player backup".into());
    }
    Ok(value)
}

/// A backup as listed: {name, made_at, reason, version, files, size, include_media}.
fn entry(path: &Path) -> Option<Value> {
    let m = manifest(path).ok()?;
    Some(json!({
        "name": path.file_name()?.to_string_lossy(), "made_at": m["made_at"], "reason": m["reason"], "version": m["version"],
        "files": m["files"].as_array().map(|f| f.len()).unwrap_or(0), "include_media": m["include_media"],
        "size": std::fs::metadata(path).map(|x| x.len()).unwrap_or(0),
    }))
}

/// The backups in the folder, newest first.
pub fn list(folder: &Path) -> Vec<Value> {
    let mut found: Vec<Value> = std::fs::read_dir(folder)
        .into_iter()
        .flatten()
        .flatten()
        .filter(|e| { let n = e.file_name().to_string_lossy().to_string(); n.starts_with(PREFIX) && n.ends_with(".zip") })
        .filter_map(|e| entry(&e.path()))
        .collect();
    found.sort_by(|a, b| b["name"].as_str().cmp(&a["name"].as_str()));
    found
}

fn made_at(name: &str) -> Option<NaiveDateTime> {
    let stamp = name.strip_prefix(PREFIX)?.strip_suffix(".zip")?;
    NaiveDateTime::parse_from_str(stamp.get(..17)?, "%Y-%m-%d_%H%M%S").ok()
}

/// Keeps the newest of each of the last 7 days, of each of the 4 weeks before, and the 5 newest others.
fn prune(folder: &Path, now: NaiveDateTime) {
    let mut daily = Vec::new();
    let mut other = Vec::new();
    for b in list(folder) {
        let name = b["name"].as_str().unwrap_or("").to_string();
        if b["reason"] == "daily" { daily.push(name) } else { other.push(name) }
    }
    let mut keep = std::collections::HashSet::new();
    let mut days = std::collections::HashSet::new();
    let mut weeks = std::collections::HashSet::new();
    for name in &daily {
        let Some(at) = made_at(name) else { continue };
        let age = (now.date() - at.date()).num_days();
        if age < KEEP_DAILY as i64 && days.insert(at.date()) {
            keep.insert(name.clone());
        } else if age < (KEEP_DAILY + 7 * KEEP_WEEKLY) as i64 && weeks.insert(at.date().iso_week().week() + 100 * at.year() as u32) && !days.contains(&at.date()) {
            keep.insert(name.clone());
        }
    }
    keep.extend(other.iter().take(KEEP_OTHER).cloned());
    for name in daily.iter().chain(other.iter()) {
        if !keep.contains(name) {
            let _ = std::fs::remove_file(folder.join(name));
        }
    }
}

/// The newest backup's time (RadiQ Online's status report).
pub fn last(config: &BackupConfig, data_dir: &Path) -> Option<String> {
    list(&folder(config, data_dir)).first().and_then(|b| b["made_at"].as_str().map(String::from))
}

/// Restores `name` at the next start: checked now (every file read, its CRC), then a backup of the state now.
pub fn stage_restore(data_dir: &Path, config: &BackupConfig, name: &str) -> Result<Value, String> {
    if name.contains(['/', '\\']) || !name.starts_with(PREFIX) {
        return Err("not a backup's name".into());
    }
    let path = folder(config, data_dir).join(name);
    let m = manifest(&path)?;
    check(&path)?;
    make(data_dir, config, "before restore")?;
    std::fs::write(data_dir.join(PENDING), json!({"path": path.to_string_lossy(), "asked_at": Local::now().to_rfc3339()}).to_string())
        .map_err(|e| e.to_string())?;
    Ok(json!({"staged": name, "made_at": m["made_at"], "restart": true}))
}

/// Every file of the zip reads back (the zip checks each one's CRC).
fn check(path: &Path) -> Result<(), String> {
    let file = std::fs::File::open(path).map_err(|e| e.to_string())?;
    let mut zip = zip::ZipArchive::new(file).map_err(|e| e.to_string())?;
    for i in 0..zip.len() {
        let mut f = zip.by_index(i).map_err(|e| e.to_string())?;
        std::io::copy(&mut f, &mut std::io::sink()).map_err(|e| format!("the backup is damaged ({e})"))?;
    }
    Ok(())
}

/// At the start, before anything is read: a staged restore put in place. Its result is kept (restore_result.json).
pub fn apply_pending(data_dir: &Path) {
    let pending = data_dir.join(PENDING);
    let Ok(text) = std::fs::read_to_string(&pending) else { return };
    let _ = std::fs::remove_file(&pending);
    let path = serde_json::from_str::<Value>(&text).ok().and_then(|v| v["path"].as_str().map(PathBuf::from));
    let result = (|| -> Result<usize, String> {
        let path = path.as_ref().ok_or("no backup named")?;
        manifest(path)?;
        let file = std::fs::File::open(path).map_err(|e| e.to_string())?;
        let mut zip = zip::ZipArchive::new(file).map_err(|e| e.to_string())?;
        let mut count = 0;
        for i in 0..zip.len() {
            let mut f = zip.by_index(i).map_err(|e| e.to_string())?;
            let Some(rel) = f.enclosed_name() else { continue };
            if rel == Path::new("manifest.json") || f.is_dir() {
                continue;
            }
            let target = data_dir.join(&rel);
            if let Some(parent) = target.parent() {
                std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
            }
            let mut data = Vec::new();
            f.read_to_end(&mut data).map_err(|e| e.to_string())?;
            let temp = target.with_extension("restoring");
            std::fs::write(&temp, &data).map_err(|e| format!("{}: {e}", rel.display()))?;
            std::fs::rename(&temp, &target).map_err(|e| format!("{}: {e}", rel.display()))?;
            count += 1;
        }
        Ok(count)
    })();
    let name = path.as_ref().and_then(|p| p.file_name()).map(|n| n.to_string_lossy().to_string());
    let value = match result {
        Ok(files) => json!({"ok": true, "name": name, "files": files, "at": Local::now().to_rfc3339()}),
        Err(e) => json!({"ok": false, "name": name, "error": e, "at": Local::now().to_rfc3339()}),
    };
    let _ = std::fs::write(data_dir.join(RESULT), value.to_string());
}

/// The last restore's result (GET /api/backups), if any.
pub fn last_restore(data_dir: &Path) -> Option<Value> {
    std::fs::read_to_string(data_dir.join(RESULT)).ok().and_then(|t| serde_json::from_str(&t).ok())
}

/// The daily backup: 10 minutes after the start, then whenever the newest is a day old.
pub fn run(engine: Arc<crate::player::Engine>) {
    let started = Instant::now();
    loop {
        std::thread::sleep(Duration::from_secs(60));
        if started.elapsed() < Duration::from_secs(600) {
            continue;
        }
        let config = engine.config.lock().unwrap().backup.clone();
        if !config.daily {
            continue;
        }
        let newest = list(&folder(&config, &engine.data_dir)).into_iter().find_map(|b| b["name"].as_str().and_then(made_at));
        if newest.is_some_and(|at| Local::now().naive_local() - at < chrono::Duration::hours(24)) {
            continue;
        }
        match make(&engine.data_dir, &config, "daily") {
            Ok(b) => engine.log(&format!("backup made: {}", b["name"].as_str().unwrap_or(""))),
            Err(e) => engine.log(&format!("backup: {e}")),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backup_and_restore() {
        let dir = std::env::temp_dir().join(format!("radiq_backup_unit_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("online/ads")).unwrap();
        std::fs::write(dir.join("events.json"), "[1]").unwrap();
        std::fs::write(dir.join("playlog.jsonl"), "{}\n").unwrap();
        std::fs::write(dir.join("engine.log"), "log").unwrap();
        std::fs::write(dir.join("engine.lock"), "").unwrap();
        std::fs::write(dir.join("online/plays.json"), "[]").unwrap();
        std::fs::write(dir.join("online/ads/1-a.mp3"), "mp3").unwrap();
        let config = BackupConfig::default();
        let made = make(&dir, &config, "manual").unwrap();
        assert_eq!(made["files"], 3, "{made}"); // events.json, playlog.jsonl, online/plays.json
        let name = made["name"].as_str().unwrap().to_string();
        std::thread::sleep(Duration::from_millis(5)); // not in the same millisecond (a fast PC)
        let media = make(&dir, &BackupConfig { include_media: true, ..Default::default() }, "manual").unwrap();
        assert_eq!(media["files"], 4);
        std::fs::write(dir.join("events.json"), "[2]").unwrap();
        stage_restore(&dir, &config, &name).unwrap();
        assert!(stage_restore(&dir, &config, "../x.zip").is_err());
        std::thread::sleep(Duration::from_millis(5));
        apply_pending(&dir);
        assert_eq!(std::fs::read_to_string(dir.join("events.json")).unwrap(), "[1]");
        assert_eq!(last_restore(&dir).unwrap()["ok"], true);
        assert_eq!(list(&folder(&config, &dir)).len(), 3, "manual, media, before restore");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn pruned() {
        let dir = std::env::temp_dir().join(format!("radiq_backup_prune_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let now = NaiveDateTime::parse_from_str("2026-11-17 12:00:00", "%Y-%m-%d %H:%M:%S").unwrap();
        let write = |at: NaiveDateTime, reason: &str| {
            let path = dir.join(format!("{PREFIX}{}.zip", at.format("%Y-%m-%d_%H%M%S")));
            let mut zip = zip::ZipWriter::new(std::fs::File::create(&path).unwrap());
            zip.start_file("manifest.json", zip::write::SimpleFileOptions::default()).unwrap();
            zip.write_all(json!({"app": "RadiQ Player", "reason": reason, "files": []}).to_string().as_bytes()).unwrap();
            zip.finish().unwrap();
        };
        for day in 0..60 {
            write(now - chrono::Duration::days(day), "daily");
            write(now - chrono::Duration::days(day) - chrono::Duration::hours(1), "daily");
        }
        for n in 0..8 {
            write(now - chrono::Duration::minutes(n * 3 + 1), "manual");
        }
        prune(&dir, now);
        let left = list(&dir);
        let daily = left.iter().filter(|b| b["reason"] == "daily").count();
        assert_eq!(left.iter().filter(|b| b["reason"] == "manual").count(), 5);
        assert!((7 + 3..=7 + 5).contains(&daily), "a week of days, then about 4 weeks: {daily}");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
