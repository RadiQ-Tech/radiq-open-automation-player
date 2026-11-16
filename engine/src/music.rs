//! Music scheduling: the queue fills itself from the library, so there is no dead air.
//!
//! - A **category** is a set of folders (e.g. "Bongo" = D:\Music\Bongo); its songs are the library
//!   tracks inside them.
//! - An **hour clock** is a list of categories, played in turn through the hour and round again.
//! - The **grid** says which clock runs on which days and hours (the first rule that matches;
//!   otherwise `default_clock`; with no clock at all, any song of the library).
//! - A song isn't played again within `song_separation_minutes`, nor an artist within
//!   `artist_separation_minutes` (a category can have its own); when every song breaks a rule, the
//!   one played longest ago is taken.
//! - **Per song** (`songs.rs`): a rotation (rested songs are never picked; heavy ones come round
//!   sooner, light ones later) and a tempo; `max_same_tempo` keeps more than that many songs of one
//!   tempo from playing in a row, and `smooth_tempo` a slow song from going straight to a fast one
//!   (or back): a medium one comes between. A song can have a mood: `max_same_mood` keeps more than
//!   that many of one mood from playing in a row, and a clock's `moods` are preferred in its hours
//!   (other songs only when none is left). The rules count in this order: song, artist, the hour's
//!   moods, tempo, the mood run.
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

use crate::songs::Tempo;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Category {
    pub name: String,
    pub folders: Vec<String>,
    /// Its own separations (e.g. a few jingles that may come round every 20 minutes).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub song_separation_minutes: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub artist_separation_minutes: Option<u32>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct HourClock {
    pub name: String,
    /// Category names, in the order they play.
    pub slots: Vec<String>,
    /// Moods preferred in its hours (empty: any).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub moods: Vec<String>,
}

/// The most moods a clock can prefer.
pub const MAX_CLOCK_MOODS: usize = 8;

/// A mood as the rules compare it: the same word in any case is one mood (never 0).
pub fn mood_key(mood: &str) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in mood.trim().to_lowercase().bytes() {
        hash = (hash ^ byte as u64).wrapping_mul(0x0100_0000_01b3);
    }
    hash.max(1)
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
    /// At most this many songs of one tempo in a row (0: no rule).
    #[serde(default)]
    pub max_same_tempo: u32,
    /// No slow song straight after a fast one, or fast after slow.
    #[serde(default)]
    pub smooth_tempo: bool,
    /// At most this many songs of one mood in a row (0: no rule).
    #[serde(default)]
    pub max_same_mood: u32,
    /// The music starts on its own when an hour clock's hours begin (on the week grid) and stops after
    /// them: outside them nothing is picked (not the default clock) and the player stops once what was
    /// queued has played. Timed events still play.
    #[serde(default)]
    pub start_stop: bool,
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
            if c.song_separation_minutes.into_iter().chain(c.artist_separation_minutes).any(|m| m > MAX_SEPARATION) {
                return Err(format!("category \"{}\": separations are 0 to {MAX_SEPARATION} minutes", c.name));
            }
        }
        if self.song_separation_minutes.max(self.artist_separation_minutes) > MAX_SEPARATION {
            return Err(format!("separations are 0 to {MAX_SEPARATION} minutes"));
        }
        if self.max_same_tempo > 10 {
            return Err("max_same_tempo is 0 (no rule) to 10".into());
        }
        if self.max_same_mood > 10 {
            return Err("max_same_mood is 0 (no rule) to 10".into());
        }
        for clock in &self.clocks {
            if clock.moods.len() > MAX_CLOCK_MOODS {
                return Err(format!("clock \"{}\": at most {MAX_CLOCK_MOODS} moods", clock.name));
            }
            if clock.moods.iter().any(|m| m.trim().is_empty() || m.chars().count() > crate::songs::MOOD_LENGTH) {
                return Err(format!("clock \"{}\": a mood is 1 to {} letters", clock.name, crate::songs::MOOD_LENGTH));
            }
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

    /// The rules for picking from `category` (its own separations, or the station's) after `tempos`
    /// (what played and is queued, the latest last; None for a song without a tempo).
    pub fn rules(&self, category: Option<&Category>, tempos: &[Option<Tempo>]) -> Rules {
        let run = match tempos.last() {
            Some(Some(t)) => Some((*t, tempos.iter().rev().take_while(|x| **x == Some(*t)).count() as u32)),
            _ => None,
        };
        Rules {
            song_minutes: category.and_then(|c| c.song_separation_minutes).unwrap_or(self.song_separation_minutes),
            artist_minutes: category.and_then(|c| c.artist_separation_minutes).unwrap_or(self.artist_separation_minutes),
            max_same_tempo: self.max_same_tempo,
            tempo_run: run,
            smooth_tempo: self.smooth_tempo,
            max_same_mood: 0,
            mood_run: None,
            hour_moods: [0; MAX_CLOCK_MOODS],
        }
    }

    /// Adds the mood rules to `rules`: the run of `moods` (what played and is queued, the latest
    /// last) and the moods of the clock that runs at `at`.
    pub fn with_moods(&self, mut rules: Rules, moods: &[Option<u64>], at: NaiveDateTime) -> Rules {
        rules.max_same_mood = self.max_same_mood;
        rules.mood_run = match moods.last() {
            Some(Some(m)) => Some((*m, moods.iter().rev().take_while(|x| **x == Some(*m)).count() as u32)),
            _ => None,
        };
        rules.hour_moods = [0; MAX_CLOCK_MOODS];
        if let Some(clock) = self.clock_at(at) {
            for (slot, mood) in rules.hour_moods.iter_mut().zip(&clock.moods) {
                *slot = mood_key(mood);
            }
        }
        rules
    }

    fn hour_clock(&self, name: &str) -> Option<&HourClock> {
        self.clocks.iter().find(|c| c.name.eq_ignore_ascii_case(name))
    }

    /// The clock that runs at `at` (with `start_stop`, only the week grid's: other hours have none).
    pub fn clock_at(&self, at: NaiveDateTime) -> Option<&HourClock> {
        self.grid_clock(at)
            .or(if self.start_stop { None } else { self.default_clock.as_deref() })
            .and_then(|name| self.hour_clock(name))
    }

    /// The clock the week grid gives `at` (not the default).
    fn grid_clock(&self, at: NaiveDateTime) -> Option<&str> {
        let day = at.weekday().number_from_monday();
        let hour = at.hour();
        self.grid
            .iter()
            .find(|r| (r.days.is_empty() || r.days.contains(&day)) && (r.hours.is_empty() || r.hours.contains(&hour)))
            .map(|r| r.clock.as_str())
            .filter(|name| self.hour_clock(name).is_some())
    }

    /// Music is due at `at`: always, or with `start_stop` only in the hours the week grid gives a clock.
    pub fn music_due(&self, at: NaiveDateTime) -> bool {
        !self.start_stop || self.grid_clock(at).is_some()
    }

    /// With `start_stop`, when the music due at `at` ends: the next hour, if it has no clock (a target the
    /// last songs are timed to).
    pub fn music_ends_after(&self, at: NaiveDateTime) -> Option<NaiveDateTime> {
        let next = at.date().and_hms_opt(at.hour(), 0, 0)? + chrono::Duration::hours(1);
        (self.start_stop && self.music_due(at) && !self.music_due(next)).then_some(next)
    }
}

/// The longest separation: a week.
const MAX_SEPARATION: u32 = 7 * 24 * 60;

/// A song that could be picked: its rotation's weight (0: rested), tempo and mood (`mood_key`).
pub struct Candidate<'a> {
    pub key: &'a str,
    pub artist: Option<&'a str>,
    pub weight: f64,
    pub tempo: Option<Tempo>,
    pub mood: Option<u64>,
}

/// The rules a pick keeps.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Rules {
    pub song_minutes: u32,
    pub artist_minutes: u32,
    /// At most this many of one tempo in a row (0: no rule)...
    pub max_same_tempo: u32,
    /// ...and the tempo of the last songs, how many in a row.
    pub tempo_run: Option<(Tempo, u32)>,
    /// No jump from slow to fast or back.
    pub smooth_tempo: bool,
    /// At most this many of one mood in a row (0: no rule)...
    pub max_same_mood: u32,
    /// ...and the mood of the last songs (`mood_key`), how many in a row.
    pub mood_run: Option<(u64, u32)>,
    /// The hour's preferred moods (`mood_key`; 0 = none): none at all means any.
    pub hour_moods: [u64; MAX_CLOCK_MOODS],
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

/// Picks a song for `at`: of those that keep the most rules (`best_tier`), one of the quarter
/// rested longest (never played first), chosen with `seed`. Rested songs are never picked.
pub fn pick(candidates: &[Candidate], recent: &[Recent], at: NaiveDateTime, rules: &Rules, seed: u64) -> Option<usize> {
    let tier = best_tier(candidates, recent, at, rules);
    if tier.is_empty() {
        return None;
    }
    let choose_from = (tier.len() / 4).max(1);
    Some(tier[(seed % choose_from as u64) as usize])
}

/// The candidates (not rested) that keep the most rules: breaking the song rule counts most, then
/// the artist rule, the hour's moods, the tempo rule and the mood run. Never played first, then the longest rested: the minutes
/// since each last played times its rotation's weight.
pub fn best_tier(candidates: &[Candidate], recent: &[Recent], at: NaiveDateTime, rules: &Rules) -> Vec<usize> {
    let (song_minutes, artist_minutes) = (rules.song_minutes, rules.artist_minutes);
    if candidates.is_empty() {
        return Vec::new();
    }
    let mut last_song: std::collections::HashMap<&str, NaiveDateTime> = std::collections::HashMap::new();
    let mut last_artist: std::collections::HashMap<String, NaiveDateTime> = std::collections::HashMap::new();
    for r in recent {
        // the time nearest `at` (planned songs can be after it)
        let nearer = |t: &mut NaiveDateTime| {
            if (at - r.at).abs() < (at - *t).abs() {
                *t = r.at;
            }
        };
        nearer(last_song.entry(r.key.as_str()).or_insert(r.at));
        if let Some(artist) = &r.artist {
            nearer(last_artist.entry(artist_key(artist)).or_insert(r.at));
        }
    }
    // before or after `at` (a song planned for later counts as near too)
    let minutes_since = |t: Option<&NaiveDateTime>| t.map(|t| (at - *t).num_minutes().abs());
    // (rules broken, rested: None for never played, else minutes x weight, index)
    let scored: Vec<(u8, Option<f64>, usize)> = candidates
        .iter()
        .enumerate()
        .filter(|(_, c)| c.weight > 0.0)
        .map(|(i, c)| {
            let song = last_song.get(c.key);
            let song_ok = minutes_since(song).is_none_or(|m| m >= song_minutes as i64);
            let artist_ok = c.artist.map(artist_key).filter(|a| !a.is_empty()).and_then(|a| last_artist.get(&a).copied()).is_none_or(|t| (at - t).num_minutes().abs() >= artist_minutes as i64);
            let tempo_ok = match (c.tempo, rules.tempo_run) {
                (Some(t), Some((run, count))) => {
                    let jump = matches!((run, t), (Tempo::Slow, Tempo::Fast) | (Tempo::Fast, Tempo::Slow));
                    (rules.max_same_tempo == 0 || t != run || count < rules.max_same_tempo) && !(rules.smooth_tempo && jump)
                }
                _ => true,
            };
            let any_mood = rules.hour_moods.iter().all(|m| *m == 0);
            let hour_ok = any_mood || c.mood.is_some_and(|m| rules.hour_moods.contains(&m));
            let run_ok = match (c.mood, rules.mood_run) {
                (Some(m), Some((run, count))) => rules.max_same_mood == 0 || m != run || count < rules.max_same_mood,
                _ => true,
            };
            let broken = 16 * u8::from(!song_ok) + 8 * u8::from(!artist_ok) + 4 * u8::from(!hour_ok) + 2 * u8::from(!tempo_ok) + u8::from(!run_ok);
            let rested = song.map(|t| (at - *t).num_seconds().max(0) as f64 / 60.0 * c.weight);
            (broken, rested, i)
        })
        .collect();
    let Some(best) = scored.iter().map(|s| s.0).min() else { return Vec::new() };
    let mut tier: Vec<&(u8, Option<f64>, usize)> = scored.iter().filter(|s| s.0 == best).collect();
    // never played first (in order), then the longest rested
    tier.sort_by(|a, b| match (a.1, b.1) {
        (None, None) => a.2.cmp(&b.2),
        (None, Some(_)) => std::cmp::Ordering::Less,
        (Some(_), None) => std::cmp::Ordering::Greater,
        (Some(x), Some(y)) => y.total_cmp(&x).then(a.2.cmp(&b.2)),
    });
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

    fn song<'a>(key: &'a str, artist: &'a str) -> Candidate<'a> {
        Candidate { key, artist: Some(artist), weight: 1.0, tempo: None, mood: None }
    }

    fn rules(song_minutes: u32, artist_minutes: u32) -> Rules {
        Rules { song_minutes, artist_minutes, max_same_tempo: 0, tempo_run: None, smooth_tempo: false, max_same_mood: 0, mood_run: None, hour_moods: [0; MAX_CLOCK_MOODS] }
    }

    #[test]
    fn separation() {
        let c = [song("a", "X"), song("b", "x "), song("c", "Y")];
        // a played 1 h ago, artist X 10 min ago (b): only c keeps both rules
        let r = [recent("a", "X", at(9, 0)), recent("b", "X", at(9, 50))];
        for seed in 0..8 {
            assert_eq!(pick(&c, &r, at(10, 0), &rules(180, 30), seed), Some(2));
        }
        // c too played 5 min ago: nothing keeps both; nothing keeps the song rule; the oldest is a
        let r = [recent("a", "X", at(9, 0)), recent("b", "X", at(9, 50)), recent("c", "Y", at(9, 55))];
        assert_eq!(pick(&c, &r, at(10, 0), &rules(180, 30), 0), Some(0));
        // never played comes first
        let r = [recent("a", "Z", at(1, 0))];
        assert_eq!(pick(&c[..2], &r, at(10, 0), &rules(180, 30), 0), Some(1));
        assert_eq!(pick(&[], &r, at(10, 0), &rules(180, 30), 0), None);
    }

    #[test]
    fn rotation_and_tempo() {
        // a played 60 min ago, b 100 min ago: b is rested longer...
        let r = [recent("a", "X", at(8, 20)), recent("b", "Y", at(7, 40))];
        let mut c = [song("a", "X"), song("b", "Y")];
        assert_eq!(best_tier(&c, &r, at(9, 20), &rules(30, 0)), vec![1, 0]);
        // ...unless a is heavy (60 x 2 = 120 > 100), or b light (100 x 0.5 = 50 < 60)
        c[0].weight = 2.0;
        assert_eq!(best_tier(&c, &r, at(9, 20), &rules(30, 0)), vec![0, 1]);
        c[0].weight = 1.0;
        c[1].weight = 0.5;
        assert_eq!(best_tier(&c, &r, at(9, 20), &rules(30, 0)), vec![0, 1]);
        // rested: never picked, even when nothing else is left
        c[1].weight = 0.0;
        assert_eq!(best_tier(&c, &r, at(9, 20), &rules(30, 0)), vec![0]);
        c[0].weight = 0.0;
        assert_eq!(pick(&c, &r, at(9, 20), &rules(30, 0), 0), None);
        // tempo: after two slow songs (at most 2 in a row) a slow one waits for a fast one...
        let mut c = [song("s", "A"), song("f", "B"), song("n", "C")];
        c[0].tempo = Some(Tempo::Slow);
        c[1].tempo = Some(Tempo::Fast);
        let after_slow = Rules { max_same_tempo: 2, tempo_run: Some((Tempo::Slow, 2)), ..rules(0, 0) };
        assert_eq!(best_tier(&c, &[], at(9, 0), &after_slow), vec![1, 2]);
        // ...but after one it is fine, and the song rule counts more than the tempo rule
        assert_eq!(best_tier(&c, &[], at(9, 0), &Rules { tempo_run: Some((Tempo::Slow, 1)), ..after_slow }), vec![0, 1, 2]);
        let r = [recent("f", "B", at(8, 59)), recent("n", "C", at(8, 59))];
        assert_eq!(best_tier(&c, &r, at(9, 0), &Rules { song_minutes: 30, ..after_slow }), vec![0]);
        // the run is counted from what played and is queued
        let setup = Setup { max_same_tempo: 2, ..Setup::default() };
        let slow = Some(Tempo::Slow);
        assert_eq!(setup.rules(None, &[Some(Tempo::Fast), slow, slow]).tempo_run, Some((Tempo::Slow, 2)));
        assert_eq!(setup.rules(None, &[slow, None]).tempo_run, None);
    }

    #[test]
    fn smooth_tempo_changes() {
        // a slow, a medium, a fast song and one without a tempo, none played
        let keys = ["s", "m", "f", "n"];
        let mut c: Vec<Candidate> = keys.iter().map(|k| Candidate { key: k, artist: None, weight: 1.0, tempo: None, mood: None }).collect();
        (c[0].tempo, c[1].tempo, c[2].tempo) = (Some(Tempo::Slow), Some(Tempo::Medium), Some(Tempo::Fast));
        let smooth = Rules { smooth_tempo: true, tempo_run: Some((Tempo::Slow, 1)), ..rules(0, 0) };
        // after a slow song: not the fast one
        assert_eq!(best_tier(&c, &[], at(9, 0), &smooth), vec![0, 1, 3]);
        // after a fast one: not the slow one; after a medium one (or a song without a tempo) any
        assert_eq!(best_tier(&c, &[], at(9, 0), &Rules { tempo_run: Some((Tempo::Fast, 1)), ..smooth }), vec![1, 2, 3]);
        assert_eq!(best_tier(&c, &[], at(9, 0), &Rules { tempo_run: Some((Tempo::Medium, 1)), ..smooth }), vec![0, 1, 2, 3]);
        assert_eq!(best_tier(&c, &[], at(9, 0), &Rules { tempo_run: None, ..smooth }), vec![0, 1, 2, 3]);
        // off: any
        assert_eq!(best_tier(&c, &[], at(9, 0), &Rules { smooth_tempo: false, ..smooth }), vec![0, 1, 2, 3]);
        // with both tempo rules: after two slow ones (at most 2), only medium and none
        let both = Rules { max_same_tempo: 2, tempo_run: Some((Tempo::Slow, 2)), ..smooth };
        assert_eq!(best_tier(&c, &[], at(9, 0), &both), vec![1, 3]);
        assert!(Setup { smooth_tempo: true, ..Setup::default() }.rules(None, &[]).smooth_tempo);
    }

    #[test]
    fn moods() {
        let (love, party) = (Some(mood_key("Love")), Some(mood_key("party")));
        assert_eq!(mood_key(" LOVE "), mood_key("love"));
        // two love songs, a party one and one without a mood, none played
        let keys = ["l1", "l2", "p", "n"];
        let mut c: Vec<Candidate> = keys.iter().map(|k| Candidate { key: k, artist: None, weight: 1.0, tempo: None, mood: None }).collect();
        (c[0].mood, c[1].mood, c[2].mood) = (love, love, party);
        // at most 2 of one mood in a row: after two love songs, not a third
        let setup = Setup { max_same_mood: 2, ..Setup::default() };
        let run = setup.with_moods(rules(0, 0), &[party, love, love], at(9, 0));
        assert_eq!(run.mood_run, Some((mood_key("love"), 2)));
        assert_eq!(best_tier(&c, &[], at(9, 0), &run), vec![2, 3]);
        assert_eq!(best_tier(&c, &[], at(9, 0), &setup.with_moods(run, &[love], at(9, 0))), vec![0, 1, 2, 3]);
        // a clock preferring love songs at night: those first, the others when none is left
        let night: Setup = serde_json::from_value(serde_json::json!({
            "clocks": [{"name": "Night", "slots": [], "moods": ["love"]}],
            "grid": [{"hours": [22, 23], "clock": "Night"}]
        })).unwrap();
        assert_eq!(night.validate(), Ok(()));
        let late = night.with_moods(rules(0, 0), &[], at(22, 30));
        assert_eq!(best_tier(&c, &[], at(22, 30), &late), vec![0, 1]);
        assert_eq!(best_tier(&c[2..], &[], at(22, 30), &late), vec![0, 1]);
        assert_eq!(best_tier(&c, &[], at(10, 0), &night.with_moods(rules(0, 0), &[], at(10, 0))), vec![0, 1, 2, 3]);
        // the song rule still counts more than the hour's mood
        let r = [recent("l1", "A", at(22, 0)), recent("l2", "B", at(22, 10))];
        assert_eq!(best_tier(&c, &r, at(22, 30), &Rules { song_minutes: 60, ..late }), vec![2, 3]);
        // ...and the hour's mood more than the mood run
        let both = Setup { max_same_mood: 1, ..night.clone() }.with_moods(rules(0, 0), &[love], at(22, 30));
        assert_eq!(best_tier(&c, &[], at(22, 30), &both), vec![0, 1]);
        let mut wrong = night.clone();
        wrong.clocks[0].moods = vec!["x".into(); MAX_CLOCK_MOODS + 1];
        assert!(wrong.validate().is_err());
        assert!(Setup { max_same_mood: 11, ..Setup::default() }.validate().is_err());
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
            "categories": [{"name": "Bongo", "folders": ["D:\\Music\\Bongo"]}, {"name": "Gospel", "folders": [], "song_separation_minutes": 20}],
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
        // a category's own separation, or the station's
        assert_eq!(setup.rules(setup.category("gospel"), &[]).song_minutes, 20);
        assert_eq!(setup.rules(setup.category("Bongo"), &[]).song_minutes, 180);
        assert_eq!(setup.rules(setup.category("Bongo"), &[]).artist_minutes, 30);
        let mut wrong = setup.clone();
        wrong.categories[0].artist_separation_minutes = Some(MAX_SEPARATION + 1);
        assert!(wrong.validate().is_err());
        assert!(Setup::default().clock_at(at(1, 0)).is_none());
        // starting and stopping by the clocks: other hours have no clock (not the default), and the music
        // due in the grid's hours ends at the first hour without one
        assert!(setup.music_due(at(12, 0)) && setup.music_ends_after(at(8, 30)).is_none());
        let mut own = setup.clone();
        own.start_stop = true;
        assert!(own.clock_at(at(12, 0)).is_none());
        assert_eq!(own.clock_at(at(7, 30)).map(|c| c.name.as_str()), Some("Day"));
        assert!(own.music_due(at(6, 0)) && own.music_due(at(8, 59)) && !own.music_due(at(9, 0)) && !own.music_due(at(5, 59)));
        assert_eq!(own.music_ends_after(at(8, 30)), Some(at(9, 0)));
        assert_eq!(own.music_ends_after(at(7, 30)), None); // 8 o'clock has a clock too
        assert_eq!(own.music_ends_after(at(12, 0)), None);
    }
}
