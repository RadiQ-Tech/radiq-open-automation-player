//! Recordings of each break (proof for clients): the program as it goes out (the mixer's own tap, `Cmd::RecordTap`),
//! kept a few seconds back in memory, written to an MP3 from `BEFORE` seconds before a break's first item to `AFTER`
//! seconds after its last, with a list of what played at which second beside it (`.json`). The engine says when a break
//! starts, what starts in it, and when it ends (`Engine::watch_aircheck`); this thread does the rest. Kept in
//! `recordings/<date>/` (or `RecordConfig::folder`) for `keep_days`.
//!
//! Program recordings (`ShowConfig`, the user 2026-11-28): a whole show as it airs (the morning show, 6 to 9), at the times
//! of the station's own list (`ShowConfig::shows`) or of RadiQ Online's programs timetable; for re-runs, podcasts, a
//! sponsor's proof. A second take beside the break's (a break inside a show is in both), from the same tap or from an
//! input (the desk's program out: a presenter on the desk's mic isn't in what the player plays), with the list of what
//! played in it. Kept in `program recordings/<date>/` (or `ShowConfig::folder`) for its own `keep_days`.

use std::collections::VecDeque;
use std::fs::File;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::mpsc;
use std::time::Duration;

use chrono::{Local, NaiveDate};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

const CHANNELS: usize = 2;
/// Seconds kept before a break's first item and after its last.
pub const BEFORE: f64 = 5.0;
pub const AFTER: f64 = 5.0;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct RecordConfig {
    #[serde(default = "yes")]
    pub enabled: bool,
    /// Days a recording is kept (then deleted).
    #[serde(default = "default_keep_days")]
    pub keep_days: u32,
    /// Where they go: empty for the data folder's `recordings`.
    #[serde(default)]
    pub folder: Option<String>,
    /// The MP3's bitrate (kbps).
    #[serde(default = "default_kbps")]
    pub kbps: u32,
}

fn yes() -> bool {
    true
}

fn default_keep_days() -> u32 {
    30
}

fn default_kbps() -> u32 {
    64
}

impl Default for RecordConfig {
    fn default() -> Self {
        RecordConfig { enabled: true, keep_days: default_keep_days(), folder: None, kbps: default_kbps() }
    }
}

impl RecordConfig {
    pub fn root(&self, data_dir: &Path) -> PathBuf {
        match self.folder.as_deref().map(str::trim).filter(|f| !f.is_empty()) {
            Some(folder) => PathBuf::from(folder),
            None => data_dir.join("recordings"),
        }
    }
}

/// A show of the station's own list: its name, start and end ("HH:MM"; an end before the start runs past midnight), and
/// the ISO weekdays it starts on (empty: every day).
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Show {
    pub name: String,
    pub start: String,
    pub end: String,
    #[serde(default)]
    pub days: Vec<u32>,
}

/// Program recordings' settings (config `program_recordings`).
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ShowConfig {
    /// Off unless turned on (hours of MP3 a day).
    #[serde(default)]
    pub enabled: bool,
    /// Also every program of RadiQ Online's timetable (when linked).
    #[serde(default = "yes")]
    pub timetable: bool,
    #[serde(default)]
    pub shows: Vec<Show>,
    /// What is recorded: empty for what the player plays (its own tap), else a sound input's name (the desk's output).
    #[serde(default)]
    pub source: String,
    #[serde(default = "default_show_days")]
    pub keep_days: u32,
    #[serde(default = "default_show_kbps")]
    pub kbps: u32,
    #[serde(default)]
    pub folder: Option<String>,
    /// Save a show in parts of this many minutes (0: one file for the whole show).
    #[serde(default)]
    pub split_minutes: u32,
}

fn default_show_days() -> u32 {
    14
}

fn default_show_kbps() -> u32 {
    128
}

impl Default for ShowConfig {
    fn default() -> Self {
        ShowConfig { enabled: false, timetable: true, shows: Vec::new(), source: String::new(), keep_days: default_show_days(),
                     kbps: default_show_kbps(), folder: None, split_minutes: 0 }
    }
}

impl ShowConfig {
    pub fn root(&self, data_dir: &Path) -> PathBuf {
        match self.folder.as_deref().map(str::trim).filter(|f| !f.is_empty()) {
            Some(folder) => PathBuf::from(folder),
            None => data_dir.join("program recordings"),
        }
    }
}

/// "HH:MM" (or "HH:MM:SS") as minutes of the day.
pub fn minutes_of(time: &str) -> Option<u32> {
    let mut parts = time.trim().splitn(3, ':');
    let h: u32 = parts.next()?.trim().parse().ok()?;
    let m: u32 = parts.next()?.trim().get(..2)?.parse().ok()?;
    (h < 24 && m < 60).then_some(h * 60 + m)
}

/// A show on air at `at`: (its name, when this airing began, its length in minutes). Overnight ones cover the next
/// morning; when two cover `at`, the longest (the show, not a bulletin inside it).
pub fn show_at(shows: &[Show], at: chrono::NaiveDateTime) -> Option<(String, chrono::NaiveDateTime, u32)> {
    use chrono::{Datelike, Timelike};
    let minute = at.hour() * 60 + at.minute();
    let mut best: Option<(String, chrono::NaiveDateTime, u32)> = None;
    for s in shows {
        let (Some(start), Some(end)) = (minutes_of(&s.start), minutes_of(&s.end)) else { continue };
        if start == end {
            continue;
        }
        let long = if end > start { end - start } else { 1440 - start + end };
        let runs = |day: NaiveDate| s.days.is_empty() || s.days.contains(&day.weekday().number_from_monday());
        let today = at.date();
        let yesterday = today - chrono::Duration::days(1);
        let began = if end > start {
            (runs(today) && minute >= start && minute < end).then_some(today)
        } else if minute >= start && runs(today) {
            Some(today)
        } else if minute < end && runs(yesterday) {
            Some(yesterday)
        } else {
            None
        };
        if let Some(day) = began {
            let from = day.and_hms_opt(start / 60, start % 60, 0).unwrap_or(at);
            if best.as_ref().is_none_or(|b| long > b.2) {
                best = Some((s.name.trim().to_string(), from, long));
            }
        }
    }
    best
}

/// What the engine tells the recorder.
pub enum Msg {
    /// A break begins: its name, where its recording goes (`root`), its bitrate.
    Start { name: String, root: PathBuf, kbps: u32 },
    /// Something starts on air in it (its title, file, when; the play log's time).
    Item { title: String, file: String, start_time: String },
    /// The break is over: `AFTER` seconds more, then the file is finished.
    End,
    /// A program recording begins (`input`: an input's sound instead of the player's).
    ShowStart { name: String, root: PathBuf, kbps: u32, input: Option<rtrb::Consumer<f32>> },
    /// Something starts on air during it.
    ShowItem { title: String, file: String, start_time: String },
    /// It is over: finished at once.
    ShowEnd,
    /// The next part of it (`ShowConfig::split_minutes`): this one finished and the next begun at the same sample, from the
    /// same sound (an input stays open).
    ShowSplit { name: String, root: PathBuf, kbps: u32 },
}

struct Take {
    path: PathBuf,
    file: File,
    lame: mp3lame_encoder::Encoder,
    name: String,
    started: chrono::DateTime<Local>,
    items: Vec<Value>,
    frames: u64,
    /// Set at `End`: the frames still to write.
    tail: Option<u64>,
    out: Vec<u8>,
    pcm: Vec<i16>,
}

fn encoder(rate: u32, kbps: u32) -> Result<mp3lame_encoder::Encoder, String> {
    use mp3lame_encoder::Bitrate::*;
    let rate_kbps = match kbps {
        32 => Kbps32,
        48 => Kbps48,
        96 => Kbps96,
        128 => Kbps128,
        _ => Kbps64,
    };
    let mut b = mp3lame_encoder::Builder::new().ok_or("LAME didn't start")?;
    b.set_num_channels(2).map_err(|e| format!("{e:?}"))?;
    b.set_sample_rate(rate).map_err(|e| format!("{e:?}"))?;
    b.set_brate(rate_kbps).map_err(|e| format!("{e:?}"))?;
    b.set_quality(mp3lame_encoder::Quality::Good).map_err(|e| format!("{e:?}"))?;
    b.build().map_err(|e| format!("{e:?}"))
}

/// A name safe in a file name ("Ad break 12:00" -> "Ad break 12-00").
fn file_name(text: &str) -> String {
    let clean: String = text.chars().map(|c| if "\\/:*?\"<>|".contains(c) || c.is_control() { '-' } else { c }).collect();
    clean.trim().chars().take(60).collect()
}

impl Take {
    fn write(&mut self, samples: &[f32]) -> Result<(), String> {
        self.pcm.clear();
        self.pcm.extend(samples.iter().map(|s| (s.clamp(-1.0, 1.0) * 32767.0) as i16));
        self.out.clear();
        self.out.reserve(mp3lame_encoder::max_required_buffer_size(self.pcm.len() / CHANNELS));
        self.lame.encode_to_vec(mp3lame_encoder::InterleavedPcm(&self.pcm[..]), &mut self.out).map_err(|e| format!("{e:?}"))?;
        self.file.write_all(&self.out).map_err(|e| e.to_string())?;
        self.frames += (samples.len() / CHANNELS) as u64;
        Ok(())
    }

    /// Its `.json` (written when it starts and each minute too, so one cut short by a crash is still listed).
    fn about(&self, rate: u32, done: bool) -> Result<(), String> {
        let about = json!({
            "name": self.name,
            "started": self.started.format("%Y-%m-%dT%H:%M:%S%.3f").to_string(),
            "seconds": (self.frames as f64 / rate as f64 * 10.0).round() / 10.0,
            "items": self.items,
            "recording": !done,
        });
        std::fs::write(self.path.with_extension("json"), serde_json::to_string_pretty(&about).unwrap_or_default()).map_err(|e| e.to_string())
    }

    fn finish(mut self, rate: u32) -> Result<PathBuf, String> {
        self.out.clear();
        self.out.reserve(7200);
        self.lame.flush_to_vec::<mp3lame_encoder::FlushNoGap>(&mut self.out).map_err(|e| format!("{e:?}"))?;
        self.file.write_all(&self.out).map_err(|e| e.to_string())?;
        self.file.flush().map_err(|e| e.to_string())?;
        self.about(rate, true)?;
        Ok(self.path)
    }
}

/// A new take at `root/<date>/HHMMSS name.mp3`, begun `back_frames` before now.
fn open_take(root: &Path, name: String, kbps: u32, rate: u32, back_frames: usize) -> Result<Take, String> {
    let started = Local::now() - chrono::Duration::milliseconds(back_frames as i64 * 1000 / rate as i64);
    let folder = root.join(started.format("%Y-%m-%d").to_string());
    let path = folder.join(format!("{} {}.mp3", started.format("%H%M%S"), file_name(&name)));
    std::fs::create_dir_all(&folder).map_err(|e| format!("{}: {e}", folder.display()))?;
    let file = File::create(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    let lame = encoder(rate, kbps)?;
    Ok(Take { path, file, lame, name, started, items: Vec::new(), frames: 0, tail: None, out: Vec::new(), pcm: Vec::new() })
}

fn end_show(show: &mut Option<(Take, Option<rtrb::Consumer<f32>>)>, rate: u32, log: &impl Fn(&str)) {
    if let Some((t, _)) = show.take() {
        match t.finish(rate) {
            Ok(path) => log(&format!("program recorded: {}", path.display())),
            Err(e) => log(&format!("program recording: {e}")),
        }
    }
}

/// The recorder: reads the program from `ring` (interleaved stereo at `rate`) and the engine's messages.
pub fn run(rate: u32, mut ring: rtrb::Consumer<f32>, messages: mpsc::Receiver<Msg>, log: impl Fn(&str)) {
    let keep = (BEFORE * rate as f64) as usize * CHANNELS;
    let mut back: VecDeque<f32> = VecDeque::with_capacity(keep + rate as usize * CHANNELS);
    let mut take: Option<Take> = None;
    let mut show: Option<(Take, Option<rtrb::Consumer<f32>>)> = None;
    let mut chunk = Vec::with_capacity(rate as usize * CHANNELS);
    let mut heard = Vec::with_capacity(rate as usize * CHANNELS);
    let mut saved = std::time::Instant::now();
    loop {
        // the engine's news first
        loop {
            match messages.try_recv() {
                Ok(Msg::Start { name, root, kbps }) => {
                    if let Some(t) = take.as_mut() {
                        // another break while this one is recorded (or in its last seconds): one recording, both named
                        t.tail = None;
                        if !t.name.split(" + ").any(|n| n == name) {
                            t.name = format!("{} + {name}", t.name);
                        }
                        continue;
                    }
                    match open_take(&root, name, kbps, rate, back.len() / CHANNELS) {
                        Ok(mut t) => {
                            let (a, b) = back.as_slices();
                            let ok = t.write(a).and_then(|_| t.write(b));
                            back.clear();
                            match ok {
                                Ok(()) => take = Some(t),
                                Err(e) => log(&format!("break recording: {e}")),
                            }
                        }
                        Err(e) => log(&format!("break recording: {e}")),
                    }
                }
                Ok(Msg::Item { title, file, start_time }) => {
                    if let Some(t) = take.as_mut() {
                        let at = chrono::NaiveDateTime::parse_from_str(&start_time, "%Y-%m-%dT%H:%M:%S%.f").ok();
                        let offset = at.map(|at| (at - t.started.naive_local()).num_milliseconds() as f64 / 1000.0);
                        t.items.push(json!({"title": title, "file": file, "start_time": start_time, "at_seconds": offset}));
                    }
                }
                Ok(Msg::End) => {
                    if let Some(t) = take.as_mut() {
                        t.tail = Some((AFTER * rate as f64) as u64);
                    }
                }
                Ok(Msg::ShowStart { name, root, kbps, input }) => {
                    end_show(&mut show, rate, &log);
                    match open_take(&root, name, kbps, rate, 0) {
                        Ok(t) => {
                            if let Err(e) = t.about(rate, false) {
                                log(&format!("program recording: {e}"));
                            }
                            log(&format!("program recording: {}", t.path.display()));
                            saved = std::time::Instant::now();
                            show = Some((t, input));
                        }
                        Err(e) => log(&format!("program recording: {e}")),
                    }
                }
                Ok(Msg::ShowItem { title, file, start_time }) => {
                    if let Some((t, _)) = show.as_mut() {
                        let at = chrono::NaiveDateTime::parse_from_str(&start_time, "%Y-%m-%dT%H:%M:%S%.f").ok();
                        let offset = at.map(|at| (at - t.started.naive_local()).num_milliseconds() as f64 / 1000.0);
                        t.items.push(json!({"title": title, "file": file, "start_time": start_time, "at_seconds": offset}));
                    }
                }
                Ok(Msg::ShowEnd) => end_show(&mut show, rate, &log),
                Ok(Msg::ShowSplit { name, root, kbps }) => {
                    if let Some((old, input)) = show.take() {
                        match old.finish(rate) {
                            Ok(path) => log(&format!("program recorded: {}", path.display())),
                            Err(e) => log(&format!("program recording: {e}")),
                        }
                        match open_take(&root, name, kbps, rate, 0) {
                            Ok(t) => {
                                let _ = t.about(rate, false);
                                log(&format!("program recording: {}", t.path.display()));
                                saved = std::time::Instant::now();
                                show = Some((t, input));
                            }
                            Err(e) => log(&format!("program recording: {e}")),
                        }
                    }
                }
                Err(mpsc::TryRecvError::Empty) => break,
                Err(mpsc::TryRecvError::Disconnected) => {
                    end_show(&mut show, rate, &log);
                    return;
                }
            }
        }
        chunk.clear();
        while let Ok(s) = ring.pop() {
            chunk.push(s);
        }
        // the program recording: the player's sound, or its input's
        heard.clear();
        if let Some((t, input)) = show.as_mut() {
            let part: &[f32] = match input.as_mut() {
                Some(input) => {
                    while let Ok(s) = input.pop() {
                        heard.push(s);
                    }
                    &heard
                }
                None => &chunk,
            };
            if !part.is_empty() {
                if let Err(e) = t.write(part) {
                    log(&format!("program recording: {e}"));
                }
            }
            if saved.elapsed() >= Duration::from_secs(60) {   // its length and list kept up to date (a crash loses little)
                saved = std::time::Instant::now();
                let _ = t.about(rate, false);
            }
        }
        if chunk.is_empty() {
            std::thread::sleep(Duration::from_millis(50));
            continue;
        }
        match take.as_mut() {
            Some(t) => {
                let mut part = &chunk[..];
                if let Some(tail) = t.tail {
                    let frames = (part.len() / CHANNELS) as u64;
                    if frames >= tail {
                        part = &part[..tail as usize * CHANNELS];
                    }
                    t.tail = Some(tail.saturating_sub(frames));
                }
                if let Err(e) = t.write(part) {
                    log(&format!("break recording: {e}"));
                }
                if t.tail == Some(0) {
                    if let Some(t) = take.take() {
                        match t.finish(rate) {
                            Ok(path) => log(&format!("break recorded: {}", path.display())),
                            Err(e) => log(&format!("break recording: {e}")),
                        }
                    }
                }
            }
            None => {
                back.extend(chunk.iter().copied());
                while back.len() > keep {
                    back.drain(..back.len() - keep);
                }
            }
        }
    }
}

/// The recordings of one day, oldest first: each `{file, name, started, seconds, items}`.
/// A take still marked recording whose .json hasn't been rewritten for this long was cut short (it is rewritten each
/// minute while it records).
const STALE: Duration = Duration::from_secs(150);

pub fn list(root: &Path, day: NaiveDate) -> Vec<Value> {
    let folder = root.join(day.format("%Y-%m-%d").to_string());
    let mut found: Vec<Value> = std::fs::read_dir(&folder).into_iter().flatten().flatten()
        .filter(|e| e.path().extension().is_some_and(|x| x.eq_ignore_ascii_case("json")))
        .filter_map(|e| {
            let about_written = e.metadata().and_then(|m| m.modified()).ok();
            let mut about: Value = serde_json::from_str(&std::fs::read_to_string(e.path()).ok()?).ok()?;
            let mp3 = e.path().with_extension("mp3");
            if !mp3.exists() {
                return None;
            }
            about["file"] = json!(mp3.to_string_lossy());
            // still marked recording but its .json not kept up: cut short (the engine stopped or restarted in it); its
            // length is to the MP3's last write (closed then, so its time is right)
            if about["recording"].as_bool() == Some(true) && about_written.is_some_and(|w| w.elapsed().is_ok_and(|e| e > STALE)) {
                if let Some(written) = std::fs::metadata(&mp3).and_then(|m| m.modified()).ok() {
                    let last = chrono::DateTime::<Local>::from(written).naive_local();
                    let started = about["started"].as_str().and_then(|s| chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%dT%H:%M:%S%.f").ok());
                    if let Some(started) = started {
                        let seconds = ((last - started).num_milliseconds() as f64 / 1000.0).max(about["seconds"].as_f64().unwrap_or(0.0));
                        about["seconds"] = json!((seconds * 10.0).round() / 10.0);
                    }
                }
                about["recording"] = json!(false);
                about["cut_short"] = json!(true);
            }
            Some(about)
        })
        .collect();
    found.sort_by(|a, b| a["started"].as_str().cmp(&b["started"].as_str()));
    found
}

/// Deletes the days older than `keep_days` (folders named by date).
pub fn prune(root: &Path, keep_days: u32) -> usize {
    let oldest = Local::now().date_naive() - chrono::Duration::days(keep_days as i64);
    let mut gone = 0;
    for entry in std::fs::read_dir(root).into_iter().flatten().flatten() {
        let name = entry.file_name().to_string_lossy().to_string();
        if let Ok(day) = NaiveDate::parse_from_str(&name, "%Y-%m-%d") {
            if day < oldest && std::fs::remove_dir_all(entry.path()).is_ok() {
                gone += 1;
            }
        }
    }
    gone
}

#[cfg(test)]
mod tests {
    use super::*;

    fn show(name: &str, start: &str, end: &str, days: &[u32]) -> Show {
        Show { name: name.into(), start: start.into(), end: end.into(), days: days.to_vec() }
    }

    fn at(day: u32, time: &str) -> chrono::NaiveDateTime {
        // November 2026: the 16th is a Monday
        chrono::NaiveDateTime::parse_from_str(&format!("2026-11-{day:02} {time}:00"), "%Y-%m-%d %H:%M:%S").unwrap()
    }

    #[test]
    fn the_show_on_air() {
        let shows = vec![show("Morning", "06:00", "09:00", &[1, 2, 3, 4, 5]), show("News", "07:00", "07:15", &[]),
                         show("Night", "22:00", "02:00", &[1])];
        let name = |a| show_at(&shows, a).map(|(n, from, _)| (n, from.format("%d %H:%M").to_string()));
        assert_eq!(name(at(16, "06:00")), Some(("Morning".into(), "16 06:00".into())));
        assert_eq!(name(at(16, "07:05")), Some(("Morning".into(), "16 06:00".into())), "the longest: a bulletin doesn't cut the show");
        assert_eq!(name(at(16, "09:00")), None, "the end is not in it");
        assert_eq!(name(at(21, "07:05")), Some(("News".into(), "21 07:00".into())), "Saturday: no Morning, the bulletin");
        assert_eq!(name(at(16, "23:00")), Some(("Night".into(), "16 22:00".into())));
        assert_eq!(name(at(17, "01:30")), Some(("Night".into(), "16 22:00".into())), "overnight: Monday's show on Tuesday morning");
        assert_eq!(name(at(17, "22:30")), None, "Night is Monday's only");
        assert_eq!(minutes_of("25:00"), None);
        assert_eq!(minutes_of("6:30"), Some(390));
    }
}
