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
//! - **Timing** (`timing`): near RadiQ's next event (and, if asked, the top of the hour) the songs are
//!   picked so the music reaches it on time: the song, or the two songs, of the clock's next slots
//!   that land nearest, then fillers (a category of jingles) for the last seconds. A little overrun is
//!   allowed: a hard event fades it out on time (`fit`).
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
fn yes() -> bool {
    true
}
fn default_overrun() -> f64 {
    10.0
}

/// Timing the music to RadiQ's events and the top of the hour.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Timing {
    /// Reach RadiQ's next event (hard or soft) on time.
    #[serde(default = "yes")]
    pub to_events: bool,
    /// Reach the top of every hour on time (its clock then starts at :00).
    #[serde(default)]
    pub to_hour: bool,
    /// A category of short items (jingles, IDs) that fill the last seconds.
    #[serde(default)]
    pub filler: Option<String>,
    /// How far the music may run past the target (a hard event fades it out there; a soft one waits).
    #[serde(default = "default_overrun")]
    pub max_overrun_seconds: f64,
}

impl Default for Timing {
    fn default() -> Self {
        serde_json::from_str("{}").expect("defaults")
    }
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
    #[serde(default)]
    pub timing: Timing,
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
        if let Some(filler) = self.timing.filler.as_deref() {
            if self.category(filler).is_none() {
                return Err(format!("timing: there is no category \"{filler}\" for the fillers"));
            }
        }
        if !(0.0..=60.0).contains(&self.timing.max_overrun_seconds) {
            return Err("timing: max_overrun_seconds is 0 to 60".into());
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
    let tier = best_tier(candidates, recent, at, song_minutes, artist_minutes);
    if tier.is_empty() {
        return None;
    }
    let choose_from = (tier.len() / 4).max(1);
    Some(tier[(seed % choose_from as u64) as usize])
}

/// The candidates that keep the most rules (both, the song rule, or none), longest unplayed first
/// (never played first).
pub fn best_tier(candidates: &[Candidate], recent: &[Recent], at: NaiveDateTime, song_minutes: u32, artist_minutes: u32) -> Vec<usize> {
    if candidates.is_empty() {
        return Vec::new();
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
    let Some(best) = scored.iter().map(|s| s.0).min() else { return Vec::new() };
    let mut tier: Vec<&(u8, Option<NaiveDateTime>, usize)> = scored.iter().filter(|s| s.0 == best).collect();
    tier.sort_by_key(|s| (s.1, s.2)); // None (never played) first, then the oldest
    tier.into_iter().map(|s| s.2).collect()
}

/// What to queue next when the music must reach a target `left` seconds after it starts.
#[derive(Debug, PartialEq)]
pub enum Fit {
    /// Far enough: the usual pick.
    Normal,
    /// This song of the slot's candidates.
    Song(usize),
    /// This filler.
    Filler(usize),
}

/// Underrun (music ending before the target) counts this much more than overrun: what comes after
/// it starts and is cut, or the event waits.
const UNDERRUN_WEIGHT: f64 = 3.0;
/// At most this many fillers in a row...
const MAX_FILLERS: usize = 3;
/// ...and each counts as this many seconds off: fewer fillers win a tie.
const FILLER_COST: f64 = 0.5;

/// Chooses what to queue next so the music reaches the target, `left` seconds from where it will
/// start: `songs` are the air times (seconds until the next item starts) of this slot's candidates
/// (`normal` the usual pick among them), `next` those of the slot after, `fillers` those of the
/// fillers. While another song can still follow the usual pick, the usual pick; nearer, the plan (one
/// song, two songs, then up to three fillers, or fillers only) that ends nearest the target, running
/// past it by at most `max_over` seconds (underrun weighs `UNDERRUN_WEIGHT` times more).
pub fn fit(left: f64, songs: &[f64], next: &[f64], fillers: &[f64], normal: Option<usize>, max_over: f64) -> Fit {
    if left <= 0.0 {
        return Fit::Normal;
    }
    let longest_next = next.iter().copied().fold(0.0, f64::max);
    if let Some(n) = normal {
        if left > songs[n] + longest_next.max(max_over) {
            return Fit::Normal;
        }
    }
    // the sums of up to MAX_FILLERS fillers, with the first of each
    // (sum, first filler, how many), fewest first for each sum
    let mut sums: Vec<(f64, Option<usize>, usize)> = vec![(0.0, None, 0)];
    let mut level: Vec<(f64, Option<usize>, usize)> = vec![(0.0, None, 0)];
    for count in 1..=MAX_FILLERS {
        let mut deeper = Vec::new();
        for (sum, first, _) in &level {
            for (j, f) in fillers.iter().enumerate().take(40) {
                deeper.push((sum + f, first.or(Some(j)), count));
            }
        }
        deeper.sort_by(|a, b| a.0.total_cmp(&b.0));
        deeper.dedup_by(|a, b| (a.0 - b.0).abs() < 0.05);
        sums.extend(deeper.iter().copied());
        level = deeper;
    }
    sums.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.2.cmp(&b.2)));
    sums.dedup_by(|a, b| (a.0 - b.0).abs() < 0.05);
    let cost_of = |total: f64| -> f64 {
        let over = total - left;
        if over >= 0.0 {
            if over <= max_over { over } else { f64::INFINITY }
        } else {
            -over * UNDERRUN_WEIGHT
        }
    };
    // the best way to fill `gap` with fillers: (cost, first filler)
    let fill = |gap: f64| -> (f64, Option<usize>) {
        let i = sums.partition_point(|s| s.0 <= gap);
        let below = sums[i.saturating_sub(1)];
        let mut best = (cost_of(left - gap + below.0) + FILLER_COST * below.2 as f64, below.1);
        if let Some(above) = sums.get(i) {
            let cost = cost_of(left - gap + above.0) + FILLER_COST * above.2 as f64;
            if cost < best.0 {
                best = (cost, above.1);
            }
        }
        best
    };
    let mut best = (f64::INFINITY, Fit::Normal);
    let consider = |cost: f64, choice: Fit, best: &mut (f64, Fit)| {
        if cost < best.0 - 1e-9 {
            *best = (cost, choice);
        }
    };
    // the usual pick first, so it wins a tie
    let order: Vec<usize> = normal.into_iter().chain((0..songs.len()).filter(|i| Some(*i) != normal)).collect();
    for &i in &order {
        let song = songs[i];
        consider(cost_of(song), Fit::Song(i), &mut best);
        if song < left {
            consider(fill(left - song).0, Fit::Song(i), &mut best);
            for &other in next {
                if song + other < left {
                    consider(fill(left - song - other).0, Fit::Song(i), &mut best);
                } else {
                    consider(cost_of(song + other), Fit::Song(i), &mut best);
                }
            }
        }
    }
    let (cost, first) = fill(left);
    if let Some(j) = first {
        consider(cost, Fit::Filler(j), &mut best);
    }
    best.1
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
    fn fitting() {
        let songs = [200.0, 180.0, 240.0, 150.0];
        let next = [210.0, 190.0];
        let fillers = [5.0, 10.0, 30.0];
        // far from the target: the usual pick
        assert_eq!(fit(900.0, &songs, &next, &fillers, Some(0), 10.0), Fit::Normal);
        assert_eq!(fit(-5.0, &songs, &next, &fillers, Some(0), 10.0), Fit::Normal);
        // 245 s left: the 240 s song, then a 5 s filler
        assert_eq!(fit(245.0, &songs, &next, &fillers, Some(0), 10.0), Fit::Song(2));
        // 390 s left: two songs, the usual pick and the next slot's 190 (a tie with 180 + 210: the
        // usual pick wins it)
        assert_eq!(fit(390.0, &songs, &next, &fillers, Some(0), 10.0), Fit::Song(0));
        // 420 s left after the usual 150 s pick: another song still fits after it
        assert_eq!(fit(420.0, &songs, &next, &fillers, Some(3), 10.0), Fit::Normal);
        // 40 s left: no song fits (all run past by more than 10 s): fillers (30 + 10)
        assert!(matches!(fit(40.0, &songs, &next, &fillers, Some(0), 10.0), Fit::Filler(_)));
        // 205 s left: the usual pick (200) then 5 s of filler beats the others
        assert_eq!(fit(205.0, &songs, &next, &fillers, Some(0), 10.0), Fit::Song(0));
        // no fillers, 195 s left: 200 runs 5 s past, better than 180 ending 15 s early (x3)
        assert_eq!(fit(195.0, &songs, &next, &[], Some(3), 10.0), Fit::Song(0));
        // 170 s left, nothing else: 180 runs 10 s past (allowed), better than 150 ending 20 s early
        assert_eq!(fit(170.0, &songs, &[], &[], Some(0), 10.0), Fit::Song(1));
        // with no overrun allowed: the song that ends nearest before
        assert_eq!(fit(170.0, &songs, &[], &[], Some(0), 0.0), Fit::Song(3));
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
