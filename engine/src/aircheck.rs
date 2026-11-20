//! Recordings of each break (proof for clients): the program as it goes out (the mixer's own tap, `Cmd::RecordTap`),
//! kept a few seconds back in memory, written to an MP3 from `BEFORE` seconds before a break's first item to `AFTER`
//! seconds after its last, with a list of what played at which second beside it (`.json`). The engine says when a break
//! starts, what starts in it, and when it ends (`Engine::watch_aircheck`); this thread does the rest. Kept in
//! `recordings/<date>/` (or `RecordConfig::folder`) for `keep_days`.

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

/// What the engine tells the recorder.
pub enum Msg {
    /// A break begins: its name, where its recording goes (`root`), its bitrate.
    Start { name: String, root: PathBuf, kbps: u32 },
    /// Something starts on air in it (its title, file, when; the play log's time).
    Item { title: String, file: String, start_time: String },
    /// The break is over: `AFTER` seconds more, then the file is finished.
    End,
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

    fn finish(mut self, rate: u32) -> Result<PathBuf, String> {
        self.out.clear();
        self.out.reserve(7200);
        self.lame.flush_to_vec::<mp3lame_encoder::FlushNoGap>(&mut self.out).map_err(|e| format!("{e:?}"))?;
        self.file.write_all(&self.out).map_err(|e| e.to_string())?;
        self.file.flush().map_err(|e| e.to_string())?;
        let about = json!({
            "name": self.name,
            "started": self.started.format("%Y-%m-%dT%H:%M:%S%.3f").to_string(),
            "seconds": (self.frames as f64 / rate as f64 * 10.0).round() / 10.0,
            "items": self.items,
        });
        std::fs::write(self.path.with_extension("json"), serde_json::to_string_pretty(&about).unwrap_or_default()).map_err(|e| e.to_string())?;
        Ok(self.path)
    }
}

/// The recorder: reads the program from `ring` (interleaved stereo at `rate`) and the engine's messages.
pub fn run(rate: u32, mut ring: rtrb::Consumer<f32>, messages: mpsc::Receiver<Msg>, log: impl Fn(&str)) {
    let keep = (BEFORE * rate as f64) as usize * CHANNELS;
    let mut back: VecDeque<f32> = VecDeque::with_capacity(keep + rate as usize * CHANNELS);
    let mut take: Option<Take> = None;
    let mut chunk = Vec::with_capacity(rate as usize * CHANNELS);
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
                    let started = Local::now() - chrono::Duration::milliseconds((back.len() / CHANNELS) as i64 * 1000 / rate as i64);
                    let folder = root.join(started.format("%Y-%m-%d").to_string());
                    let path = folder.join(format!("{} {}.mp3", started.format("%H%M%S"), file_name(&name)));
                    let opened = std::fs::create_dir_all(&folder).map_err(|e| e.to_string())
                        .and_then(|_| File::create(&path).map_err(|e| e.to_string()))
                        .and_then(|file| encoder(rate, kbps).map(|lame| (file, lame)));
                    match opened {
                        Ok((file, lame)) => {
                            let mut t = Take { path, file, lame, name, started, items: Vec::new(), frames: 0, tail: None, out: Vec::new(), pcm: Vec::new() };
                            let (a, b) = back.as_slices();
                            let ok = t.write(a).and_then(|_| t.write(b));
                            back.clear();
                            match ok {
                                Ok(()) => take = Some(t),
                                Err(e) => log(&format!("break recording: {e}")),
                            }
                        }
                        Err(e) => log(&format!("break recording: {}: {e}", path.display())),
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
                Err(mpsc::TryRecvError::Empty) => break,
                Err(mpsc::TryRecvError::Disconnected) => return,
            }
        }
        chunk.clear();
        while let Ok(s) = ring.pop() {
            chunk.push(s);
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
pub fn list(root: &Path, day: NaiveDate) -> Vec<Value> {
    let folder = root.join(day.format("%Y-%m-%d").to_string());
    let mut found: Vec<Value> = std::fs::read_dir(&folder).into_iter().flatten().flatten()
        .filter(|e| e.path().extension().is_some_and(|x| x.eq_ignore_ascii_case("json")))
        .filter_map(|e| {
            let mut about: Value = serde_json::from_str(&std::fs::read_to_string(e.path()).ok()?).ok()?;
            let mp3 = e.path().with_extension("mp3");
            if !mp3.exists() {
                return None;
            }
            about["file"] = json!(mp3.to_string_lossy());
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
