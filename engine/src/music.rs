//! Music scheduling: the queue fills itself from the library, so there is no dead air.
//!
//! - A **category** is a set of folders (e.g. "Bongo" = D:\Music\Bongo); its songs are the library
//!   tracks inside them.
//! - An **hour clock** is a list of categories, played in turn through the hour and round again.
//! - The **grid** says which clock runs on which days and hours (the first rule that matches;
//!   otherwise `default_clock`; with no clock at all, any song of the library).
//! - A song isn't played again within `song_separation_minutes`, nor an artist within
//!   `artist_separation_minutes`; when every song breaks a rule, the one played longest ago is taken.
//!
//! Kept in music.json in the data folder. RadiQ's events still come first: they cut in as before,
//! and the music goes on after them.

use chrono::{Datelike, NaiveDateTime, Timelike};
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Category {
    pub name: String,
    pub folders: Vec<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct HourClock {
    pub name: String,
    /// Category names, in the order they play.
    pub slots: Vec<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Rule {
    /// ISO weekdays (1 = Monday ... 7 = Sunday); empty = every day.
    #[serde(default)]
    pub days: Vec<u32>,
    /// Hours 0-23; empty = every hour.
    #[serde(default)]
    pub hours: Vec<u32>,
    pub clock: String,
}

fn default_song_separation() -> u32 {
    180
}
fn default_artist_separation() -> u32 {
    30
}
fn default_keep_queued() -> usize {
    2
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Setup {
    /// Fill the queue when it runs low (while playing).
    #[serde(default)]
    pub enabled: bool,
    #[serde(default)]
    pub categories: Vec<Category>,
    #[serde(default)]
    pub clocks: Vec<HourClock>,
    #[serde(default)]
    pub grid: Vec<Rule>,
    #[serde(default)]
    pub default_clock: Option<String>,
    #[serde(default = "default_song_separation")]
    pub song_separation_minutes: u32,
    #[serde(default = "default_artist_separation")]
    pub artist_separation_minutes: u32,
    /// Songs kept waiting in the queue.
    #[serde(default = "default_keep_queued")]
    pub keep_queued: usize,
}

impl Default for Setup {
    fn default() -> Self {
        serde_json::from_str("{}").expect("defaults")
    }
}

impl Setup {
    pub fn validate(&self) -> Result<(), String> {
        let mut names = std::collections::HashSet::new();
        for c in &self.categories {
            if c.name.trim().is_empty() {
                return Err("a category has no name".into());
            }
            if !names.insert(c.name.to_lowercase()) {
                return Err(format!("two categories are called \"{}\"", c.name));
            }
        }
        for clock in &self.clocks {
            if let Some(slot) = clock.slots.iter().find(|s| self.category(s).is_none()) {
                return Err(format!("clock \"{}\": there is no category \"{slot}\"", clock.name));
            }
        }
        let clocks = self.grid.iter().map(|r| &r.clock).chain(self.default_clock.iter());
        for name in clocks {
            if self.hour_clock(name).is_none() {
                return Err(format!("there is no clock \"{name}\""));
            }
        }
        for rule in &self.grid {
            if rule.days.iter().any(|d| !(1..=7).contains(d)) {
                return Err("days are 1 (Monday) to 7 (Sunday)".into());
            }
            if rule.hours.iter().any(|h| *h > 23) {
                return Err("hours are 0 to 23".into());
            }
        }
        if !(1..=20).contains(&self.keep_queued) {
            return Err("keep_queued is 1 to 20".into());
        }
        Ok(())
    }

    pub fn category(&self, name: &str) -> Option<&Category> {
        self.categories.iter().find(|c| c.name.eq_ignore_ascii_case(name))
    }

    fn hour_clock(&self, name: &str) -> Option<&HourClock> {
        self.clocks.iter().find(|c| c.name.eq_ignore_ascii_case(name))
    }

    /// The clock that runs at `at`.
    pub fn clock_at(&self, at: NaiveDateTime) -> Option<&HourClock> {
        let day = at.weekday().number_from_monday();
        let hour = at.hour();
        self.grid
            .iter()
            .find(|r| (r.days.is_empty() || r.days.contains(&day)) && (r.hours.is_empty() || r.hours.contains(&hour)))
            .map(|r| r.clock.as_str())
            .or(self.default_clock.as_deref())
            .and_then(|name| self.hour_clock(name))
    }
}

/// A song that could be picked.
pub struct Candidate<'a> {
    pub key: &'a str,
    pub artist: Option<&'a str>,
}

/// What played (or is queued) recently: a file's key, its artist and when.
pub struct Recent {
    pub key: String,
    pub artist: Option<String>,
    pub at: NaiveDateTime,
}

/// Lower-case, so "Diamond" and "DIAMOND " are one artist.
pub fn artist_key(artist: &str) -> String {
    artist.trim().to_lowercase()
}

/// Picks a song for `at`. Songs that keep both rules come first, then those that keep the song rule,
/// then the rest; within that, one of the quarter played longest ago (never played first), chosen
/// with `seed`.
pub fn pick(candidates: &[Candidate], recent: &[Recent], at: NaiveDateTime, song_minutes: u32, artist_minutes: u32, seed: u64) -> Option<usize> {
    if candidates.is_empty() {
        return None;
    }
    let mut last_song: std::collections::HashMap<&str, NaiveDateTime> = std::collections::HashMap::new();
    let mut last_artist: std::collections::HashMap<String, NaiveDateTime> = std::collections::HashMap::new();
    for r in recent {
        let song = last_song.entry(r.key.as_str()).or_insert(r.at);
        *song = (*song).max(r.at);
        if let Some(artist) = &r.artist {
            let seen = last_artist.entry(artist_key(artist)).or_insert(r.at);
            *seen = (*seen).max(r.at);
        }
    }
    let minutes_since = |t: Option<&NaiveDateTime>| t.map(|t| (at - *t).num_minutes());
    let scored: Vec<(u8, Option<NaiveDateTime>, usize)> = candidates
        .iter()
        .enumerate()
        .map(|(i, c)| {
            let song = last_song.get(c.key);
            let song_ok = minutes_since(song).is_none_or(|m| m >= song_minutes as i64);
            let artist_ok = c.artist.map(artist_key).filter(|a| !a.is_empty()).and_then(|a| last_artist.get(&a).copied()).is_none_or(|t| (at - t).num_minutes() >= artist_minutes as i64);
            let tier = match (song_ok, artist_ok) {
                (true, true) => 0,
                (true, false) => 1,
                _ => 2,
            };
            (tier, song.copied(), i)
        })
        .collect();
    let best = scored.iter().map(|s| s.0).min()?;
    let mut tier: Vec<&(u8, Option<NaiveDateTime>, usize)> = scored.iter().filter(|s| s.0 == best).collect();
    tier.sort_by_key(|s| (s.1, s.2)); // None (never played) first, then the oldest
    let choose_from = (tier.len() / 4).max(1);
    Some(tier[(seed % choose_from as u64) as usize].2)
}

/// A seed that changes on every call.
pub fn seed() -> u64 {
    use std::sync::atomic::{AtomicU64, Ordering};
    static COUNT: AtomicU64 = AtomicU64::new(0);
    let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(0);
    let mut x = nanos ^ COUNT.fetch_add(0x9E37_79B9_7F4A_7C15, Ordering::Relaxed);
    // splitmix64
    x = (x ^ (x >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    x ^ (x >> 31)
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::NaiveDate;

    fn at(h: u32, m: u32) -> NaiveDateTime {
        NaiveDate::from_ymd_opt(2026, 11, 11).unwrap().and_hms_opt(h, m, 0).unwrap() // a Wednesday
    }

    fn recent(key: &str, artist: &str, t: NaiveDateTime) -> Recent {
        Recent { key: key.into(), artist: Some(artist.into()), at: t }
    }

    #[test]
    fn separation() {
        let c = [Candidate { key: "a", artist: Some("X") }, Candidate { key: "b", artist: Some("x ") }, Candidate { key: "c", artist: Some("Y") }];
        // a played 1 h ago, artist X 10 min ago (b): only c keeps both rules
        let r = [recent("a", "X", at(9, 0)), recent("b", "X", at(9, 50))];
        for seed in 0..8 {
            assert_eq!(pick(&c, &r, at(10, 0), 180, 30, seed), Some(2));
        }
        // c too played 5 min ago: nothing keeps both; nothing keeps the song rule; the oldest is a
        let r = [recent("a", "X", at(9, 0)), recent("b", "X", at(9, 50)), recent("c", "Y", at(9, 55))];
        assert_eq!(pick(&c, &r, at(10, 0), 180, 30, 0), Some(0));
        // never played comes first
        let r = [recent("a", "Z", at(1, 0))];
        assert_eq!(pick(&c[..2], &r, at(10, 0), 180, 30, 0), Some(1));
        assert_eq!(pick(&[], &r, at(10, 0), 180, 30, 0), None);
    }

    #[test]
    fn grid() {
        let setup: Setup = serde_json::from_value(serde_json::json!({
            "categories": [{"name": "Bongo", "folders": ["D:\\Music\\Bongo"]}, {"name": "Gospel", "folders": []}],
            "clocks": [{"name": "Day", "slots": ["Bongo", "bongo", "Gospel"]}, {"name": "Sunday", "slots": ["Gospel"]}],
            "grid": [{"days": [7], "clock": "Sunday"}, {"hours": [6, 7, 8], "clock": "day"}],
            "default_clock": "Sunday"
        })).unwrap();
        assert_eq!(setup.validate(), Ok(()));
        assert_eq!(setup.clock_at(at(7, 30)).map(|c| c.name.as_str()), Some("Day"));
        assert_eq!(setup.clock_at(at(12, 0)).map(|c| c.name.as_str()), Some("Sunday")); // the default
        let sunday = NaiveDate::from_ymd_opt(2026, 11, 15).unwrap().and_hms_opt(7, 0, 0).unwrap();
        assert_eq!(setup.clock_at(sunday).map(|c| c.name.as_str()), Some("Sunday"));
        let mut wrong = setup.clone();
        wrong.clocks[0].slots.push("Taarab".into());
        assert!(wrong.validate().unwrap_err().contains("Taarab"));
        assert_eq!(Setup::default().keep_queued, 2);
        assert!(Setup::default().clock_at(at(1, 0)).is_none());
    }
}
