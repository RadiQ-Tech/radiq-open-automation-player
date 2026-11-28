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
    /// Headphones: a second output for hearing songs while recording a voice track (part of its
    /// name, "null" for none with the timing kept); unset = none.
    #[serde(default)]
    pub preview_device: Option<String>,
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
    /// No sample above -1 dBFS (a look-ahead limiter on every file), so quiet files can be turned up
    /// further and loud MP3s don't clip.
    #[serde(default = "yes")]
    pub limiter: bool,
    /// A library song's mix point, when none is set by hand, is where its fade-out begins: the next
    /// song starts there instead of after a long fade (`auto_mix_db` under the song's loudness).
    #[serde(default = "yes")]
    pub auto_mix: bool,
    #[serde(default = "default_auto_mix_db")]
    pub auto_mix_db: f64,
    /// A library song whose intro starts quietly (a fade-in, a soft intro) starts this much sooner at
    /// most, so it has risen as the song before fades (seconds; 0: off). Its rise is measured at
    /// `auto_mix_db` under its loudness; it needs `auto_mix`.
    #[serde(default = "default_intro_overlap")]
    pub intro_overlap: f64,
    /// After a hard event (an ad break) that cut a song, the song carries on from where it was cut (a little before,
    /// faded in), unless little of it was left. Off by default.
    #[serde(default)]
    pub resume_after_break: bool,
    /// While the engine runs, Windows isn't let sleep (standby) or turn the screen off on its idle timer: a PC in
    /// standby plays nothing and fires no event. On by default.
    #[serde(default = "yes")]
    pub keep_awake: bool,
    /// Each event that plays something is checked this many minutes before it (every file there and decoding to its
    /// end; a RadiQ Online break's ads all downloaded); 0: off.
    #[serde(default = "default_break_check_minutes")]
    pub break_check_minutes: f64,
    /// A problem found then is also sent to the people the silence alarm tells (e-mail, SMS, webhook).
    #[serde(default = "yes")]
    pub break_check_alert: bool,
    /// Recordings of each break (`aircheck`).
    #[serde(default)]
    pub recordings: crate::aircheck::RecordConfig,
    /// Recordings of whole shows as they air (`aircheck::ShowConfig`).
    #[serde(default)]
    pub program_recordings: crate::aircheck::ShowConfig,
    /// The loudness files are brought to, in LUFS.
    #[serde(default = "default_loudness_target")]
    pub loudness_target: f64,
    /// What happens when the station goes silent while it should be playing.
    #[serde(default)]
    pub silence_alert: SilenceAlert,
    /// The on-air processor: "off", "gentle", "standard" or "loud".
    #[serde(default = "default_processor")]
    pub processor: String,
    /// Repeat: "off", "track" (the song on air again and again) or "playlist" (each item played goes
    /// back to the end of the queue).
    #[serde(default = "default_repeat")]
    pub repeat: String,
    /// The mic/line input (mic 1, the one voice tracks are recorded from)...
    #[serde(default)]
    pub input: InputConfig,
    /// ...and more at once (a guest's mic, a line in: up to 3 more), each opened on its own.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub more_inputs: Vec<InputConfig>,
    /// Streaming to an Icecast/Shoutcast server...
    #[serde(default)]
    pub stream: crate::stream::StreamConfig,
    /// ...and to more servers at once (up to 3 more).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub more_streams: Vec<crate::stream::StreamConfig>,
    /// RadiQ Online, linked directly (no RadiQ Desktop needed).
    #[serde(default)]
    pub online: crate::online::OnlineConfig,
    /// Backups of the data folder (backup.rs).
    #[serde(default)]
    pub backup: crate::backup::BackupConfig,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct InputConfig {
    /// What the station calls it ("Guest", "Phone"); empty: "Mic 2" and so on.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub name: String,
    /// Part of the input's name, "" for the default input, "test-tone" for a test tone; None = no input.
    #[serde(default)]
    pub device: Option<String>,
    /// The input's gain, in dB.
    #[serde(default)]
    pub gain_db: f64,
    /// How far the music dips while the mic is open, in dB (0 = not at all).
    #[serde(default = "default_mic_duck")]
    pub duck_db: f64,
    /// The noise gate's threshold (dBFS after the gain): quieter than this, the room is turned down
    /// 30 dB. None = no gate.
    #[serde(default)]
    pub gate_db: Option<f64>,
    /// The compressor: "off", "light", "medium" or "strong".
    #[serde(default = "default_compressor")]
    pub compressor: String,
    /// The equalizer: a bass cut (Hz, 40-300; None = off) against rumble and pops, and a presence
    /// lift around 3 kHz (dB, 0-9) for clarity.
    #[serde(default)]
    pub low_cut_hz: Option<f64>,
    #[serde(default)]
    pub presence_db: f64,
    /// The de-esser: "off", "light", "medium" or "strong".
    #[serde(default = "default_compressor")]
    pub de_esser: String,
}

fn default_repeat() -> String {
    "off".into()
}

fn default_processor() -> String {
    "off".into()
}

fn default_compressor() -> String {
    "off".into()
}

fn default_mic_duck() -> f64 {
    -12.0
}

impl Default for InputConfig {
    fn default() -> Self {
        serde_json::from_str("{}").expect("defaults")
    }
}

impl InputConfig {
    pub fn validate(&self) -> Result<(), String> {
        if self.name.chars().count() > 30 {
            return Err("name is at most 30 letters".into());
        }
        if !(-20.0..=40.0).contains(&self.gain_db) {
            return Err("gain_db is -20 to 40".into());
        }
        if !(-60.0..=0.0).contains(&self.duck_db) {
            return Err("duck_db is -60 to 0".into());
        }
        if self.gate_db.is_some_and(|g| !(-80.0..=-10.0).contains(&g)) {
            return Err("gate_db is -80 to -10 (or null: no gate)".into());
        }
        if !crate::micfx::COMPRESSORS.contains(&self.compressor.as_str()) {
            return Err("compressor is off, light, medium or strong".into());
        }
        let (low, high) = crate::micfx::LOW_CUT_RANGE;
        if self.low_cut_hz.is_some_and(|hz| !(low..=high).contains(&hz)) {
            return Err(format!("low_cut_hz is {low} to {high} (or null: off)"));
        }
        if !(0.0..=crate::micfx::PRESENCE_MAX_DB).contains(&self.presence_db) {
            return Err(format!("presence_db is 0 to {}", crate::micfx::PRESENCE_MAX_DB));
        }
        if !crate::micfx::DE_ESSERS.contains(&self.de_esser.as_str()) {
            return Err("de_esser is off, light, medium or strong".into());
        }
        Ok(())
    }
}

/// Dead air: the output quieter than `threshold_db` for `seconds` while playing (not paused or
/// stopped, and with the sound card there).
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct SilenceAlert {
    #[serde(default = "yes")]
    pub enabled: bool,
    #[serde(default = "default_alert_seconds")]
    pub seconds: f64,
    #[serde(default = "default_alert_db")]
    pub threshold_db: f64,
    /// Skip the song that is silent (stuck, or a long silence inside it).
    #[serde(default = "yes")]
    pub skip: bool,
    /// Also watched once the music clocks stop the music (no hour clock now): nothing is on air then either.
    #[serde(default = "yes")]
    pub when_clocks_stop: bool,
    /// Played when there is nothing left to play: a file, a playlist or a folder (a song from it).
    #[serde(default)]
    pub fallback: Option<String>,
    /// Called when the silence starts and when the sound is back: a POST of JSON, or a GET when the
    /// address has {message} in it (e.g. a Telegram bot's sendMessage?chat_id=...&text={message}).
    #[serde(default)]
    pub webhook: Option<String>,
    /// The station's public stream, listened to like a listener does: silence there (or the stream
    /// down) while playing raises the alarm too.
    #[serde(default)]
    pub listen_url: Option<String>,
    /// Alerts sent directly (the webhook's message by e-mail and SMS).
    #[serde(default)]
    pub email: crate::alerts::Email,
    #[serde(default)]
    pub sms: crate::alerts::Sms,
}

fn default_alert_seconds() -> f64 {
    10.0
}

fn default_alert_db() -> f64 {
    -50.0
}

impl Default for SilenceAlert {
    fn default() -> Self {
        serde_json::from_str("{}").expect("defaults")
    }
}

impl SilenceAlert {
    pub fn validate(&self) -> Result<(), String> {
        if !(2.0..=600.0).contains(&self.seconds) {
            return Err("seconds is 2 to 600".into());
        }
        if !(-90.0..=-10.0).contains(&self.threshold_db) {
            return Err("threshold_db is -90 to -10".into());
        }
        if let Some(hook) = self.webhook.as_deref().filter(|h| !h.is_empty()) {
            if !(hook.starts_with("http://") || hook.starts_with("https://")) {
                return Err("the webhook must start with http:// or https://".into());
            }
        }
        if let Some(url) = self.listen_url.as_deref().filter(|u| !u.trim().is_empty()) {
            if !(url.starts_with("http://") || url.starts_with("https://")) || url.trim().contains(' ') {
                return Err("the stream to listen to must start with http:// or https://".into());
            }
        }
        self.email.validate()?;
        self.sms.validate()?;
        Ok(())
    }
}

fn default_auto_mix_db() -> f64 {
    15.0
}

fn default_break_check_minutes() -> f64 {
    10.0
}

fn default_intro_overlap() -> f64 {
    4.0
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
        Config { listen: default_listen(), device: None, preview_device: None, crossfade_seconds: default_crossfade(), password: None, volume: default_volume(), output_delay_ms: 0.0, resume_on_start: true, trim_silence: true, silence_db: default_silence_db(), music_folders: Vec::new(), normalize_loudness: true, limiter: true, auto_mix: true, auto_mix_db: default_auto_mix_db(), intro_overlap: default_intro_overlap(), resume_after_break: false, keep_awake: true, break_check_minutes: default_break_check_minutes(), break_check_alert: true, recordings: Default::default(), program_recordings: Default::default(), loudness_target: default_loudness_target(), silence_alert: SilenceAlert::default(), processor: default_processor(), repeat: default_repeat(), input: InputConfig::default(), more_inputs: Vec::new(), stream: crate::stream::StreamConfig::default(), more_streams: Vec::new(), online: crate::online::OnlineConfig::default(), backup: crate::backup::BackupConfig::default() }
    }
}

impl Config {
    pub fn load(dir: &Path) -> Config {
        let mut config: Config = std::fs::read_to_string(dir.join("config.json"))
            .ok()
            .and_then(|text| serde_json::from_str(&text).ok())
            .unwrap_or_default();
        // a player not linked yet that kept the old default (the live server) uses the current one (the demo server);
        // a linked player keeps the address it was linked with
        if !config.online.enabled && config.online.api_url.trim().trim_end_matches('/') == crate::online::LIVE_API {
            config.online.api_url = crate::online::DEFAULT_API.into();
        }
        config
    }

    pub fn save(&self, dir: &Path) {
        if let Ok(text) = serde_json::to_string_pretty(self) {
            let _ = std::fs::write(dir.join("config.json"), text);
        }
    }
}

/// Run from cargo's target folder (engine/target/release, target-test...): a development build, which keeps
/// its own data folder, so what is tried while developing never shows in the player installed on the same PC.
/// The window run from the source code does the same (window/window_watchdog.py DEVELOPMENT).
pub fn development_build() -> bool {
    let Ok(exe) = std::env::current_exe() else { return false };
    exe.ancestors().any(|dir| {
        dir.file_name().and_then(|n| n.to_str()).is_some_and(|n| n == "target" || n.starts_with("target-"))
            && dir.parent().is_some_and(|project| project.join("Cargo.toml").exists())
    })
}

/// Where the engine keeps its settings, schedule and play log when not told otherwise.
pub fn default_data_dir() -> PathBuf {
    let dev = development_build();
    let name = if dev { "RadiQ Player (development)" } else { "RadiQ Player" };
    if cfg!(windows) {
        if let Ok(appdata) = std::env::var("APPDATA") {
            return PathBuf::from(appdata).join(name);
        }
    }
    let home = std::env::var("HOME").map(PathBuf::from).unwrap_or_else(|_| PathBuf::from("."));
    if cfg!(target_os = "macos") {
        home.join("Library").join("Application Support").join(name)
    } else {
        home.join(".local").join("share").join(if dev { "radiq-player-dev" } else { "radiq-player" })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Not linked with the old default (the live server): the demo server now; linked: kept.
    #[test]
    fn unlinked_player_moves_to_the_current_default() {
        let dir = std::env::temp_dir().join(format!("radiq-config-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("config.json"), r#"{"online": {"enabled": false, "api_url": "https://api.radiq.io/api/"}}"#).unwrap();
        assert_eq!(Config::load(&dir).online.api_url, crate::online::DEFAULT_API);
        std::fs::write(dir.join("config.json"), r#"{"online": {"enabled": true, "api_url": "https://api.radiq.io/api", "station": "s"}}"#).unwrap();
        assert_eq!(Config::load(&dir).online.api_url, crate::online::LIVE_API);
        std::fs::write(dir.join("config.json"), r#"{"online": {"enabled": false, "api_url": "https://radiq.example/api"}}"#).unwrap();
        assert_eq!(Config::load(&dir).online.api_url, "https://radiq.example/api");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
