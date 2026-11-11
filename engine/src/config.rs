//! The engine's settings, kept in config.json in its data folder.

use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

fn default_listen() -> String {
    "127.0.0.1:9310".into()
}
fn default_crossfade() -> f64 {
    2.0
}
fn default_volume() -> u32 {
    100
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Config {
    /// Where the API listens. 127.0.0.1 = this PC only.
    #[serde(default = "default_listen")]
    pub listen: String,
    /// Sound output: part of its name, "null" for none, or empty for the default.
    #[serde(default)]
    pub device: Option<String>,
    /// Overlap between songs, in seconds (0 = gapless).
    #[serde(default = "default_crossfade")]
    pub crossfade_seconds: f64,
    /// When set, API calls must send it in the X-RadiQ-Key header.
    #[serde(default)]
    pub password: Option<String>,
    /// Master volume, 0-100.
    #[serde(default = "default_volume")]
    pub volume: u32,
    /// Delay of the sound card that Windows doesn't report, in ms: added to the latency it does report,
    /// so the play log and hard events match the sound. tools/latency_test.py measures it.
    #[serde(default)]
    pub output_delay_ms: f64,
    /// After a restart (a crash, a power cut, the PC starting), play on if it was playing.
    #[serde(default = "yes")]
    pub resume_on_start: bool,
    /// Drop the silence at the start and end of every file, so songs, ads and breaks follow tightly.
    #[serde(default = "yes")]
    pub trim_silence: bool,
    /// Quieter than this (dBFS) is silence.
    #[serde(default = "default_silence_db")]
    pub silence_db: f64,
    /// The music library's folders (scanned with their subfolders).
    #[serde(default)]
    pub music_folders: Vec<String>,
    /// Play every file at the same loudness (each is measured once, EBU R128).
    #[serde(default = "yes")]
    pub normalize_loudness: bool,
    /// The loudness files are brought to, in LUFS.
    #[serde(default = "default_loudness_target")]
    pub loudness_target: f64,
}

fn default_loudness_target() -> f64 {
    -16.0
}

fn default_silence_db() -> f64 {
    -45.0
}

fn yes() -> bool {
    true
}

impl Default for Config {
    fn default() -> Self {
        Config { listen: default_listen(), device: None, crossfade_seconds: default_crossfade(), password: None, volume: default_volume(), output_delay_ms: 0.0, resume_on_start: true, trim_silence: true, silence_db: default_silence_db(), music_folders: Vec::new(), normalize_loudness: true, loudness_target: default_loudness_target() }
    }
}

impl Config {
    pub fn load(dir: &Path) -> Config {
        std::fs::read_to_string(dir.join("config.json"))
            .ok()
            .and_then(|text| serde_json::from_str(&text).ok())
            .unwrap_or_default()
    }

    pub fn save(&self, dir: &Path) {
        if let Ok(text) = serde_json::to_string_pretty(self) {
            let _ = std::fs::write(dir.join("config.json"), text);
        }
    }
}

/// Where the engine keeps its settings, schedule and play log when not told otherwise.
pub fn default_data_dir() -> PathBuf {
    if cfg!(windows) {
        if let Ok(appdata) = std::env::var("APPDATA") {
            return PathBuf::from(appdata).join("RadiQ Player");
        }
    }
    let home = std::env::var("HOME").map(PathBuf::from).unwrap_or_else(|_| PathBuf::from("."));
    if cfg!(target_os = "macos") {
        home.join("Library").join("Application Support").join("RadiQ Player")
    } else {
        home.join(".local").join("share").join("radiq-player")
    }
}
