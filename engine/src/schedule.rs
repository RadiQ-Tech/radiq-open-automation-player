//! Timed events: what plays at a set time, on which days, and whether it waits for the song.

use chrono::{Datelike, Duration, NaiveDate, NaiveDateTime, NaiveTime};
use serde::{Deserialize, Serialize};
use std::path::Path;

fn yes() -> bool {
    true
}

/// One more time an event runs at, on its own days (empty = every day).
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Slot {
    pub time: String,
    #[serde(default)]
    pub days: Vec<u32>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Event {
    #[serde(default)]
    pub id: u64,
    pub name: String,
    /// "HH:MM" or "HH:MM:SS", local time.
    pub time: String,
    /// ISO weekdays it runs on (1 = Monday ... 7 = Sunday); empty = every day.
    #[serde(default)]
    pub days: Vec<u32>,
    /// More times it runs, each on its own days (e.g. 07:00 Mon-Fri and 09:00 Sat-Sun).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub more_times: Vec<Slot>,
    /// First and last day it runs ("YYYY-MM-DD"), if limited.
    #[serde(default)]
    pub start_date: Option<String>,
    #[serde(default)]
    pub end_date: Option<String>,
    /// Audio files and playlists (.m3u / .m3u8 / .pls), played in order. Files that aren't sound (a
    /// presenter's PDF script) and an empty list make a "screen" event: it is listed with its countdown
    /// but plays nothing and leaves what is playing alone.
    #[serde(default)]
    pub files: Vec<String>,
    /// Hard: starts exactly on time, fading out what is playing. Soft: plays after the current song.
    #[serde(default = "yes")]
    pub hard: bool,
    #[serde(default = "yes")]
    pub enabled: bool,
    /// Free label, e.g. "jingle" or "program" (RadiQ's category).
    #[serde(default)]
    pub category: Option<String>,
    /// Who made it, e.g. "radiq"; events made in the player's own window have none.
    #[serde(default)]
    pub source: Option<String>,
    /// Its maker's own name for it (RadiQ Online: the date and the break), to find it again.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub key: Option<String>,
    /// A title per file (RadiQ Online: the ads'), shown on a script's tabs.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub titles: Option<Vec<String>>,
}

pub fn parse_time(text: &str) -> Option<NaiveTime> {
    let text = text.trim();
    NaiveTime::parse_from_str(text, "%H:%M:%S")
        .or_else(|_| NaiveTime::parse_from_str(text, "%H:%M"))
        .ok()
}

fn parse_date(text: &Option<String>) -> Option<NaiveDate> {
    text.as_deref().and_then(|t| NaiveDate::parse_from_str(t.trim(), "%Y-%m-%d").ok())
}

impl Event {
    /// Made by RadiQ Online: directly (`online::SOURCE`) or through RadiQ Bridge ("radiq"). Only these get what is about
    /// ads (the check before a break, break recordings); a station's own (Local) events play the same but get none of it
    /// (the user, 2026-11-27: ads go through RadiQ Online).
    pub fn from_radiq(&self) -> bool {
        matches!(self.source.as_deref(), Some(crate::online::SOURCE) | Some("radiq"))
    }

    /// Its times, each with its days: the first (`time`, `days`), then `more_times`.
    pub fn slots(&self) -> Vec<(&str, &[u32])> {
        std::iter::once((self.time.as_str(), self.days.as_slice())).chain(self.more_times.iter().map(|s| (s.time.as_str(), s.days.as_slice()))).collect()
    }

    /// Within its first and last day.
    fn in_dates(&self, day: NaiveDate) -> bool {
        if parse_date(&self.start_date).is_some_and(|start| day < start) {
            return false;
        }
        if parse_date(&self.end_date).is_some_and(|end| day > end) {
            return false;
        }
        true
    }

    /// Its next start at or after `from`, of any of its times, looking a week ahead.
    pub fn next_at_or_after(&self, from: NaiveDateTime) -> Option<NaiveDateTime> {
        self.slots()
            .into_iter()
            .filter_map(|(time, days)| {
                let time = parse_time(time)?;
                (0..=7)
                    .map(|d| from.date() + Duration::days(d))
                    .filter(|day| (days.is_empty() || days.contains(&day.weekday().number_from_monday())) && self.in_dates(*day))
                    .map(|day| day.and_time(time))
                    .find(|at| *at >= from)
            })
            .min()
    }

    /// Checks an event before it is saved.
    pub fn validate(&self) -> Result<(), String> {
        for (time, days) in self.slots() {
            if parse_time(time).is_none() {
                return Err(format!("time \"{time}\" is not HH:MM or HH:MM:SS"));
            }
            if days.iter().any(|d| !(1..=7).contains(d)) {
                return Err("days are 1 (Monday) to 7 (Sunday)".into());
            }
        }
        for (name, date) in [("start_date", &self.start_date), ("end_date", &self.end_date)] {
            if date.is_some() && parse_date(date).is_none() {
                return Err(format!("{name} is not YYYY-MM-DD"));
            }
        }
        if let (Some(start), Some(end)) = (parse_date(&self.start_date), parse_date(&self.end_date)) {
            if end < start {
                return Err("end_date is before start_date".into());
            }
        }
        Ok(())
    }
}

fn extension(path: &str) -> Option<String> {
    Path::new(path).extension().and_then(|e| e.to_str()).map(|e| e.to_lowercase())
}

/// False for a file that is clearly not sound (a .pdf or .docx script, an image...): an event doesn't
/// try to play it. A file with no extension is tried.
pub fn is_sound(path: &str) -> bool {
    const SOUND: &[&str] = &[
        "mp3", "mp2", "mp1", "wav", "wave", "flac", "ogg", "oga", "opus", "aac", "m4a", "mp4", "alac", "aif", "aiff",
        "aifc", "caf", "wma", "mka", "webm",
    ];
    match extension(path) {
        None => true,
        Some(ext) => SOUND.contains(&ext.as_str()),
    }
}

/// What an event plays: its files with playlists opened, minus anything that isn't sound.
pub fn sounds(files: &[String]) -> Vec<String> {
    expand(files).into_iter().filter(|f| is_sound(f)).collect()
}

pub fn is_playlist(path: &str) -> bool {
    matches!(extension(path).as_deref(), Some("m3u") | Some("m3u8") | Some("pls"))
}

/// The audio files an event or queue entry plays: playlists are opened (one level), their relative
/// paths taken from the playlist's folder.
pub fn expand(files: &[String]) -> Vec<String> {
    let mut out = Vec::new();
    for file in files {
        if !is_playlist(file) {
            out.push(file.clone());
            continue;
        }
        let Ok(bytes) = std::fs::read(file) else { continue };
        let text = String::from_utf8_lossy(&bytes);
        let folder = Path::new(file).parent().map(|p| p.to_path_buf()).unwrap_or_default();
        let pls = file.to_lowercase().ends_with(".pls");
        for line in text.lines() {
            let line = line.trim().trim_start_matches('\u{feff}');
            let entry = if pls {
                match line.split_once('=') {
                    Some((key, value)) if key.to_lowercase().starts_with("file") => value.trim(),
                    _ => continue,
                }
            } else {
                if line.is_empty() || line.starts_with('#') {
                    continue;
                }
                line
            };
            let path = Path::new(entry);
            let full = if path.is_absolute() || entry.contains(":\\") || entry.starts_with("\\\\") {
                entry.to_string()
            } else {
                folder.join(path).to_string_lossy().to_string()
            };
            out.push(full);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn event(time: &str, days: Vec<u32>) -> Event {
        Event {
            id: 1,
            name: "Break".into(),
            time: time.into(),
            days,
            more_times: vec![],
            start_date: None,
            end_date: None,
            files: vec!["a.mp3".into()],
            hard: true,
            enabled: true,
            category: None,
            source: None,
            key: None,
            titles: None,
        }
    }

    fn at(text: &str) -> NaiveDateTime {
        NaiveDateTime::parse_from_str(text, "%Y-%m-%d %H:%M:%S").unwrap()
    }

    #[test]
    fn next_start_today_or_on_its_next_day() {
        // 2026-11-11 is a Wednesday (3)
        assert_eq!(event("09:30", vec![]).next_at_or_after(at("2026-11-11 09:00:00")), Some(at("2026-11-11 09:30:00")));
        assert_eq!(event("09:30", vec![]).next_at_or_after(at("2026-11-11 10:00:00")), Some(at("2026-11-12 09:30:00")));
        assert_eq!(event("09:30:15", vec![5]).next_at_or_after(at("2026-11-11 10:00:00")), Some(at("2026-11-13 09:30:15")));
    }

    #[test]
    fn dates_limit_the_days() {
        let mut e = event("09:30", vec![]);
        e.start_date = Some("2026-11-12".into());
        e.end_date = Some("2026-11-12".into());
        assert_eq!(e.next_at_or_after(at("2026-11-11 00:00:00")), Some(at("2026-11-12 09:30:00")));
        assert_eq!(e.next_at_or_after(at("2026-11-12 10:00:00")), None);
    }

    #[test]
    fn more_times_each_on_their_days() {
        // 07:00 Mon-Fri and 09:00:30 Sat-Sun; 2026-11-13 is a Friday
        let mut e = event("07:00", vec![1, 2, 3, 4, 5]);
        e.more_times.push(Slot { time: "09:00:30".into(), days: vec![6, 7] });
        e.more_times.push(Slot { time: "18:00".into(), days: vec![] });
        assert_eq!(e.next_at_or_after(at("2026-11-13 06:00:00")), Some(at("2026-11-13 07:00:00")));
        assert_eq!(e.next_at_or_after(at("2026-11-13 07:00:01")), Some(at("2026-11-13 18:00:00")));
        assert_eq!(e.next_at_or_after(at("2026-11-13 18:00:01")), Some(at("2026-11-14 09:00:30")));
        assert_eq!(e.next_at_or_after(at("2026-11-14 09:00:31")), Some(at("2026-11-14 18:00:00")));
        e.end_date = Some("2026-11-13".into());
        assert_eq!(e.next_at_or_after(at("2026-11-13 18:00:01")), None, "the dates hold for every time");
        e.more_times[0].time = "9 o'clock".into();
        assert!(e.validate().is_err());
    }

    #[test]
    fn validation() {
        assert!(event("25:00", vec![]).validate().is_err());
        assert!(event("09:30", vec![8]).validate().is_err());
        assert!(event("09:30", vec![1, 7]).validate().is_ok());
        let mut screen = event("09:30", vec![]);
        screen.files.clear();
        assert!(screen.validate().is_ok());
        let mut dated = event("09:30", vec![]);
        dated.start_date = Some("2026-12-01".into());
        dated.end_date = Some("2026-11-30".into());
        assert!(dated.validate().is_err(), "an end before the start");
        dated.end_date = Some("2026-12-01".into());
        assert!(dated.validate().is_ok(), "one day");
    }

    #[test]
    fn scripts_are_not_played() {
        assert!(is_sound(r"D:\ads\Ad.MP3") && is_sound(r"C:\RadiQ\x.m4a") && is_sound("noext"));
        assert!(!is_sound(r"C:\RadiQ\files\Mention.pdf") && !is_sound("script.docx"));
        let files = sounds(&["script.pdf".into(), "ad.mp3".into()]);
        assert_eq!(files, vec!["ad.mp3".to_string()]);
    }

    #[test]
    fn playlists_expand_with_relative_paths() {
        let dir = std::env::temp_dir().join(format!("radiq_pl_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let list = dir.join("break.m3u");
        std::fs::write(&list, "#EXTM3U\n#EXTINF:30,Ad\nad one.mp3\nD:\\ads\\two.mp3\n\n").unwrap();
        let files = expand(&[list.to_string_lossy().to_string(), "song.mp3".into()]);
        assert_eq!(files.len(), 3);
        assert!(files[0].ends_with("ad one.mp3") && files[0].contains("radiq_pl_"));
        assert_eq!(files[1], "D:\\ads\\two.mp3");
        assert_eq!(files[2], "song.mp3");
        std::fs::remove_dir_all(dir).ok();
    }
}
