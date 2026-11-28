//! RadiQ Online, linked directly: a station on RadiQ Player needs no RadiQ Desktop. The player uses the same
//! endpoints RadiQ Desktop does (`{api_url}/{station}/...`, the station's API key in `x-api-key`):
//!   GET  ads/desktop_api?recordings=1                         the ads (file_url to download; a program's studio_path)
//!   GET  event/desktop_api/blocks?scope=week&recordings=1&version=V   the week of breaks ("unchanged" when V is current)
//!   POST played/ads                                           proof of play (uuid each; kept until accepted or rejected)
//!   POST desktop/status                                       this PC and player, for RadiQ Online's support view
//!   GET  desktop/connection                                   the link test
//!   GET  program/desktop_api                                  the programs timetable (each play names the program on air)
//!   phone/...                                                 RadiQ OnAir (the studio phone): passed through for the window
//!                                                             (`phone`), and phone/sms-jobs/correct from the breaks' expected
//!                                                             air times (`correct_sms`), as RadiQ Desktop does from its countdown
//! A thread (`run`) syncs every `sync_minutes`, downloads and checks the ad files, keeps the week on this PC
//! (online/state.json) and makes today's and tomorrow's breaks the engine's own events (`source` "radiq-online",
//! `key` the date and break): they air with or without internet, and roll on after midnight from the copy here.
//! What they play is reported from the play log (`Online::played`; a mention's script `Online::aired`), held in online/plays.json until RadiQ
//! Online answers for it.
use std::collections::{BTreeMap, HashMap};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use chrono::{Datelike, Local, NaiveDate, NaiveDateTime, TimeZone, Timelike};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::schedule::Event;

/// The events made from RadiQ Online's breaks.
pub const SOURCE: &str = "radiq-online";
/// The events RadiQ Desktop adds (its RadiQ Player adapter): off while the direct link is on, or every ad would air twice.
pub const DESKTOP_SOURCE: &str = "radiq";
/// The address a new player (or one not linked yet) uses: RadiQ Online's demo server for now (the user, 2026-11-28:
/// releases point to the demo API). The live one is `LIVE_API`; a linked player keeps the address it was linked with.
pub const DEFAULT_API: &str = "https://api.demo.radiq.io/api";
/// RadiQ Online's live server: the default before 0.21.0 (`Config::load` moves an unlinked player off it).
pub const LIVE_API: &str = "https://api.radiq.io/api";
/// Proof of play sent at once, at most (the server takes 500).
const BATCH: usize = 200;
/// How long a play waits to be sent after it aired (a few go together).
const SEND_AFTER: Duration = Duration::from_secs(5);

fn default_api() -> String {
    DEFAULT_API.into()
}
fn default_sync_minutes() -> u32 {
    5
}
fn yes() -> bool {
    true
}

/// Settings › RadiQ Online (config.json `online`).
#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct OnlineConfig {
    #[serde(default)]
    pub enabled: bool,
    /// RadiQ Online's API, e.g. https://api.radiq.io/api.
    #[serde(default = "default_api")]
    pub api_url: String,
    /// The station's account id (as RadiQ Desktop's Settings › RadiQ Online calls it).
    #[serde(default)]
    pub station: String,
    /// Kept in config.json; the API never gives it back (`has_key`).
    #[serde(default)]
    pub api_key: String,
    #[serde(default = "default_sync_minutes")]
    pub sync_minutes: u32,
    /// Breaks start on the dot (fading out the song), else after the current song.
    #[serde(default = "yes")]
    pub hard_breaks: bool,
    /// Deletes the ad files in online/ads that nothing uses any more (an ad's old file, an ad removed in RadiQ
    /// Online), a day after they were found unused (`clear_unused`). On unless turned off.
    #[serde(default = "yes")]
    pub delete_unused: bool,
}

impl Default for OnlineConfig {
    fn default() -> Self {
        serde_json::from_str("{}").expect("defaults")
    }
}

impl OnlineConfig {
    pub fn validate(&self) -> Result<(), String> {
        let api = self.api_url.trim();
        if !(api.starts_with("https://") || api.starts_with("http://")) {
            return Err("api_url must start with https://".into());
        }
        if self.station.trim().contains(['/', ' ', '?', '#']) {
            return Err("station is the account id alone (no / or spaces)".into());
        }
        if self.enabled && (self.station.trim().is_empty() || self.api_key.trim().is_empty()) {
            return Err("to link, the station's account id and API key are needed".into());
        }
        if !(1..=60).contains(&self.sync_minutes) {
            return Err("sync_minutes is 1 to 60".into());
        }
        Ok(())
    }

    fn url(&self, path: &str) -> String {
        format!("{}/{}/{}", self.api_url.trim().trim_end_matches('/'), self.station.trim(), path)
    }
}

/// An ad as RadiQ Online sent it, and its file on this PC.
#[derive(Serialize, Deserialize, Clone, Debug, Default)]
pub struct Ad {
    pub id: u64,
    pub title: String,
    pub category: String,
    #[serde(default)]
    pub file_url: Option<String>,
    /// A program's recording on the studio PC (played from there, not downloaded).
    #[serde(default)]
    pub studio_path: Option<String>,
    /// The file it plays, once downloaded and checked (or the recording found).
    #[serde(default)]
    pub file: Option<String>,
    /// Why its file isn't ready.
    #[serde(default)]
    pub problem: Option<String>,
    /// Its client (RadiQ Online's id: `Stored::clients`).
    #[serde(default)]
    pub client: Option<u64>,
}

/// What is kept on this PC (online/state.json): it airs from this without internet.
#[derive(Serialize, Deserialize, Default)]
struct Stored {
    #[serde(default)]
    version: Option<String>,
    /// The week of breaks as sent: {id, day, date, time, events: [{ad_id, ad_title, transaction_detail_id, start_time, ...}]}.
    #[serde(default)]
    blocks: Vec<Value>,
    #[serde(default)]
    ads: BTreeMap<u64, Ad>,
    /// The station's clients (users/client/desktop_api), synced before the ads as RadiQ Bridge does: id -> client.
    #[serde(default)]
    clients: BTreeMap<u64, Client>,
    /// The last sync that reached RadiQ Online (ISO 8601).
    #[serde(default)]
    last_sync: Option<String>,
    /// The programs timetable.
    #[serde(default)]
    programs: Vec<Program>,
    /// The station's profile (radiostation/desktop_api): name, slogan, address, e-mail, phone, logo (its URL and
    /// the copy here).
    #[serde(default)]
    profile: Option<Value>,
}

/// A client of the station (an ad's advertiser): only what is shown here.
#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Client {
    pub name: String,
    #[serde(default)]
    pub phone: String,
    #[serde(default)]
    pub email: String,
}

/// A program of the timetable (RadiQ Online's: days "monday,tuesday,...", start/end "HH:MM"; an end not after the
/// start runs overnight). Only the presenters' names are kept here.
#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Program {
    pub id: u64,
    pub name: String,
    #[serde(default)]
    pub code: Option<String>,
    pub days: Vec<String>,
    pub start: String,
    pub end: String,
    #[serde(default)]
    pub presenters: Vec<String>,
}

const DAYS: [&str; 7] = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];

fn minutes(time: &str) -> Option<u32> {
    let mut parts = time.trim().splitn(3, ':');
    let h: u32 = parts.next()?.trim().parse().ok()?;
    let m: u32 = parts.next()?.get(..2)?.parse().ok()?;
    Some(h.min(23) * 60 + m.min(59))
}

fn length(start: u32, end: u32) -> u32 {
    if end > start { end - start } else { 1440 - start + end }
}

impl Program {
    fn from_online(p: &Value) -> Option<Program> {
        let days: Vec<String> = text(&p["days"]).split(',').map(|d| d.trim().to_lowercase()).filter(|d| DAYS.contains(&d.as_str())).collect();
        let presenters = p["presenters"].as_array().into_iter().flatten().filter_map(|u| {
            let shown = text(&u["display_name"]);
            let name = if shown.is_empty() { format!("{} {}", text(&u["first_name"]), text(&u["last_name"])).trim().to_string() } else { shown };
            (!name.is_empty()).then_some(name)
        }).collect();
        Some(Program {
            id: number(&p["id"])?,
            name: text(&p["name"]),
            code: Some(text(&p["code"])).filter(|c| !c.is_empty()),
            days,
            start: text(&p["start_time"]),
            end: text(&p["end_time"]),
            presenters,
        })
    }
}

/// The program on air at `at`, as RadiQ Online works it out (ProgramSchedule::onAir): overnight ones cover the next
/// morning, and when two overlap the shortest wins (a news bulletin inside a show).
pub fn on_air(programs: &[Program], at: NaiveDateTime) -> Option<&Program> {
    let minute = at.hour() * 60 + at.minute();
    let weekday = at.weekday().num_days_from_monday() as usize;
    let today = DAYS[weekday];
    let yesterday = DAYS[(weekday + 6) % 7];
    let mut best: Option<(&Program, u32)> = None;
    for p in programs {
        let (Some(start), Some(end)) = (minutes(&p.start), minutes(&p.end)) else { continue };
        let has = |d: &str| p.days.iter().any(|x| x == d);
        let on = if end > start { has(today) && minute >= start && minute < end } else { (has(today) && minute >= start) || (has(yesterday) && minute < end) };
        let long = length(start, end);
        if on && best.is_none_or(|(_, b)| long < b) {
            best = Some((p, long));
        }
    }
    best.map(|(p, _)| p)
}

/// What an event made from a break plays, to report it: the break's time and its ads in order.
#[derive(Clone, Debug)]
struct Link {
    break_time: String,
    entries: Vec<Entry>,
}

/// RadiQ OnAir's calls the window may make through the engine (the key stays here): (method, path pattern; `*` one part).
const PHONE: &[(&str, &str)] = &[
    ("GET", "phone/station-terms"), ("POST", "phone/station-terms"), ("POST", "phone/pairing"), ("GET", "phone/status"),
    ("GET", "phone/feed"), ("DELETE", "phone/devices/*"), ("GET", "phone/sms-settings"), ("PUT", "phone/sms-settings"),
    ("GET", "phone/sms-jobs"),
];

/// A break airs within this: its expected time goes to RadiQ Online (the client SMS goes the set minutes before it)...
const CORRECT_WINDOW: i64 = 20 * 60;
/// ...again only when it moves by more than this.
const CORRECT_DRIFT: i64 = 30;

#[derive(Clone, Debug)]
struct Entry {
    file: String,
    ad_id: u64,
    title: String,
    category: String,
    detail: Option<u64>,
    claimed: bool,
}

#[derive(Default)]
struct Status {
    connected: Option<bool>,
    message: Option<String>,
    error: Option<String>,
    syncing: bool,
    last_sent: Option<String>,
    /// RadiQ Desktop's events turned off (the double-ads guard).
    desktop_off: usize,
    /// The day the events were last made for (they roll on after midnight).
    applied_for: Option<NaiveDate>,
    breaks: [usize; 2],
    /// What the sync is doing now ("ads", "profile", "programs", "week", "downloads"), for the first link's window.
    step: Option<&'static str>,
    /// Ad files downloaded so far in this sync, of how many.
    downloads: (usize, usize),
    /// Today's and tomorrow's ad breaks as made: (when, name, ads, hard), soonest first.
    upcoming: Vec<(NaiveDateTime, String, usize, bool)>,
    /// What the last sync brought that is new (today's and tomorrow's events), and when: the status bar says so.
    new_events: Vec<String>,
    new_at: Option<String>,
}

pub struct Online {
    dir: PathBuf,
    stored: Mutex<Stored>,
    links: Mutex<HashMap<String, Link>>,
    outbox: Mutex<Vec<Value>>,
    status: Mutex<Status>,
    /// (sync asked, send asked), and the thread's wake-up.
    wake: (Mutex<(bool, bool)>, Condvar),
    counter: AtomicU64,
    /// The client SMS corrections sent: (block, date) -> the air time told.
    corrected: Mutex<HashMap<(u64, String), NaiveDateTime>>,
    /// Today's proof of play, each with `sent` (RadiQ Online took it) or `error` (it refused it): online/today.json.
    today: Mutex<Vec<Value>>,
}

/// A break not on air this long after its time is told as not aired.
const MISSED_AFTER: i64 = 5 * 60;

fn today_only(rows: &mut Vec<Value>) {
    let day = Local::now().date_naive().to_string();
    rows.retain(|r| r["played_at"].as_str().is_some_and(|t| t.starts_with(&day)));
}

/// The plays reported on `day` (booking line/ad, break time), what `apply` keeps claimed; an earlier day's rows still
/// in the list are dropped first (a booking line repeats daily at the same break time).
fn reported_on(rows: &mut Vec<Value>, day: &str) -> std::collections::HashSet<(String, String)> {
    rows.retain(|r| r["played_at"].as_str().is_some_and(|t| t.starts_with(day)));
    rows.iter().map(|r| (text(&r["transaction_detail_id"]) + "/" + &text(&r["ad_id"]), text(&r["break_time"]))).collect()
}

fn read<T: for<'de> Deserialize<'de> + Default>(path: &Path) -> T {
    std::fs::read_to_string(path).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default()
}

fn write(path: &Path, value: &impl Serialize) {
    if let Ok(text) = serde_json::to_string(value) {
        let temp = path.with_extension("tmp");
        if std::fs::write(&temp, &text).is_ok() {
            // Windows refuses the rename while another program has the file open: tried again, else written in place
            for _ in 0..10 {
                if std::fs::rename(&temp, path).is_ok() {
                    return;
                }
                std::thread::sleep(Duration::from_millis(20));
            }
            let _ = std::fs::remove_file(&temp);
        }
        let _ = std::fs::write(path, text);
    }
}

fn iso_now() -> String {
    Local::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, false)
}

pub fn device() -> String {
    std::env::var("COMPUTERNAME").or_else(|_| std::env::var("HOSTNAME")).unwrap_or_else(|_| "studio".into())
}

impl Online {
    pub fn new(data_dir: &Path) -> Online {
        let dir = data_dir.join("online");
        let _ = std::fs::create_dir_all(dir.join("ads"));
        Online {
            stored: Mutex::new(read(&dir.join("state.json"))),
            outbox: Mutex::new(read(&dir.join("plays.json"))),
            dir,
            links: Mutex::new(HashMap::new()),
            status: Mutex::new(Status::default()),
            wake: (Mutex::new((true, true)), Condvar::new()),
            counter: AtomicU64::new(0),
            corrected: Mutex::new(HashMap::new()),
            today: Mutex::new({
                let mut rows: Vec<Value> = read(&data_dir.join("online").join("today.json"));
                today_only(&mut rows);
                rows
            }),
        }
    }

    /// Asks the thread to sync now (and send what waits).
    pub fn sync_soon(&self) {
        *self.wake.0.lock().unwrap() = (true, true);
        self.wake.1.notify_all();
    }

    fn send_soon(&self) {
        self.wake.0.lock().unwrap().1 = true;
        self.wake.1.notify_all();
    }

    fn save(&self) {
        write(&self.dir.join("state.json"), &*self.stored.lock().unwrap());
    }

    fn save_outbox(&self, outbox: &[Value]) {
        write(&self.dir.join("plays.json"), &outbox);
    }

    /// Another account linked: the station's profile goes until its own sync brings the new one.
    pub fn forget_station(&self) {
        self.stored.lock().unwrap().profile = None;
        self.save();
    }

    /// For GET /api/online.
    pub fn state_json(&self, config: &OnlineConfig) -> Value {
        let status = self.status.lock().unwrap();
        let stored = self.stored.lock().unwrap();
        let wanted = wanted_ads(&stored.blocks, Local::now().date_naive());
        let missing: Vec<&str> = stored.ads.values().filter(|a| wanted.contains(&a.id) && a.file.is_none())
            .map(|a| a.title.as_str()).collect();
        let booked = week_ads(&stored.blocks);
        json!({
            "enabled": config.enabled,
            "connected": if config.enabled { status.connected } else { None },
            "message": status.message,
            "error": if config.enabled { status.error.clone() } else { None },
            "syncing": status.syncing,
            "last_sync": stored.last_sync,
            "last_sent": status.last_sent,
            "version": stored.version,
            "breaks_today": status.breaks[0],
            "breaks_tomorrow": status.breaks[1],
            "clients": stored.clients.len(),
            "ads": stored.ads.len(),
            "ads_ready": stored.ads.values().filter(|a| a.file.is_some()).count(),
            // the ads booked this week (only these are downloaded) and how many of them are ready
            "ads_booked": booked.len(),
            "ads_booked_ready": stored.ads.values().filter(|a| booked.contains(&a.id) && a.file.is_some()).count(),
            "new_events": status.new_events,
            "new_at": status.new_at,
            "missing": missing,
            "plays_waiting": self.outbox.lock().unwrap().len(),
            "desktop_events_off": status.desktop_off,
            "programs": stored.programs.len(),
            "station": stored.profile.as_ref().map(|p| p["name"].clone()),
            "step": if status.syncing { status.step } else { None },
            "downloads": if status.syncing && status.downloads.1 > 0 { json!([status.downloads.0, status.downloads.1]) } else { Value::Null },
            "next_break": status.upcoming.iter().find(|b| b.0 >= Local::now().naive_local())
                .map(|b| json!({"at": b.0.format("%Y-%m-%dT%H:%M:%S").to_string(), "name": b.1, "ads": b.2, "hard": b.3})),
            "program_now": on_air(&stored.programs, Local::now().naive_local()).map(|p| json!({"id": p.id, "name": p.name, "start": p.start, "end": p.end, "presenters": p.presenters})),
        })
    }

    /// GET /api/online/ads: every ad RadiQ Online lists for the station, as kept on this PC (RadiQ Bridge's Ads window):
    /// its client, length (from its bookings), file and whether it is ready (or why not), its size and when it came,
    /// how often it is booked this week and when it plays next.
    pub fn ads_json(&self) -> Value {
        let stored = self.stored.lock().unwrap();
        let now = Local::now().naive_local();
        let mut seconds: HashMap<u64, f64> = HashMap::new();
        let mut booked: HashMap<u64, usize> = HashMap::new();
        let mut next: HashMap<u64, NaiveDateTime> = HashMap::new();
        for block in &stored.blocks {
            let at = NaiveDate::parse_from_str(block["date"].as_str().unwrap_or(""), "%Y-%m-%d").ok()
                .zip(parse_time(block["time"].as_str().unwrap_or("")))
                .map(|(d, t)| d.and_time(t));
            for event in block["events"].as_array().into_iter().flatten() {
                let Some(id) = number(&event["ad_id"]) else { continue };
                *booked.entry(id).or_default() += 1;
                if let Some(s) = event["ad_duration"].as_f64().or_else(|| event["ad_duration"].as_str().and_then(|s| s.trim().parse().ok())) {
                    seconds.insert(id, s);
                }
                let own = event["start_time"].as_str().and_then(parse_time).zip(at).map(|(t, at)| at.date().and_time(t)).or(at);
                if let Some(at) = own.filter(|at| *at >= now) {
                    next.entry(id).and_modify(|n| *n = (*n).min(at)).or_insert(at);
                }
            }
        }
        let ads: Vec<Value> = stored.ads.values().map(|ad| {
            let file = ad.file.as_deref().or(ad.studio_path.as_deref());
            let meta = file.and_then(|f| std::fs::metadata(f).ok());
            let here = ad.file.as_deref().is_some_and(|f| Path::new(f).is_file());
            let count = booked.get(&ad.id).copied().unwrap_or(0);
            let state = if here {
                "ready"
            } else if ad.problem.is_some() {
                "problem"
            } else if count == 0 {
                "not_booked"
            } else if ad.category == "program" && ad.studio_path.is_some() {
                "missing"   // a program's recording not found where RadiQ Online says it is
            } else {
                "waiting"   // booked: it downloads with the next sync
            };
            json!({
                "id": ad.id,
                "title": ad.title,
                "category": ad.category,
                "client": ad.client.and_then(|c| stored.clients.get(&c)).map(|c| c.name.clone()),
                "file": ad.file.clone().or_else(|| ad.studio_path.clone()),
                "state": state,
                "problem": ad.problem,
                "size": meta.as_ref().filter(|_| here).map(|m| m.len()),
                "downloaded": meta.as_ref().filter(|_| here).and_then(|m| m.modified().ok())
                    .map(|t| chrono::DateTime::<Local>::from(t).format("%Y-%m-%dT%H:%M:%S").to_string()),
                "seconds": seconds.get(&ad.id),
                "booked_week": count,
                "next": next.get(&ad.id).map(|t| t.format("%Y-%m-%dT%H:%M:%S").to_string()),
            })
        }).collect();
        json!({"ads": ads, "folder": self.dir.join("ads").to_string_lossy(), "last_sync": stored.last_sync})
    }

    /// GET /api/online/profile: the station's profile as synced (null before the first sync).
    pub fn profile_json(&self) -> Value {
        self.stored.lock().unwrap().profile.clone().unwrap_or(Value::Null)
    }

    /// GET /api/online/programs: the timetable as synced, and the one on air now.
    pub fn programs_json(&self) -> Value {
        let stored = self.stored.lock().unwrap();
        json!({
            "programs": stored.programs,
            "now": on_air(&stored.programs, Local::now().naive_local()).map(|p| p.id),
        })
    }

    /// The program on air at a moment (its name), for the proof of play.
    fn program_at(&self, at: NaiveDateTime) -> Option<String> {
        on_air(&self.stored.lock().unwrap().programs, at).map(|p| p.name.clone())
    }

    /// The timetable's programs as shows to record (`aircheck::show_at`: the longest covering a moment, so a bulletin
    /// inside a show doesn't cut its recording in three).
    pub fn shows(&self) -> Vec<crate::aircheck::Show> {
        self.stored.lock().unwrap().programs.iter().map(|p| crate::aircheck::Show {
            name: p.name.clone(),
            start: p.start.clone(),
            end: p.end.clone(),
            days: p.days.iter().filter_map(|d| DAYS.iter().position(|x| x == d).map(|i| i as u32 + 1)).collect(),
        }).filter(|s| !s.days.is_empty()).collect()
    }

    /// Mentions read on air (a script shown at `at`): each reported as aired then, as RadiQ Desktop does.
    pub fn aired(&self, key: &str, at: NaiveDateTime) {
        let rows: Vec<Value> = {
            let mut links = self.links.lock().unwrap();
            let Some(link) = links.get_mut(key) else { return };
            let when = Local.from_local_datetime(&at).single().map(|t| t.to_rfc3339_opts(chrono::SecondsFormat::Millis, false)).unwrap_or_else(iso_now);
            let break_time = link.break_time.clone();
            let program = self.program_at(at);
            link.entries.iter_mut().filter(|e| !e.claimed).map(|entry| {
                entry.claimed = true;
                self.row(entry, &break_time, &when, "aired", program.clone())
            }).collect()
        };
        if rows.is_empty() {
            return;
        }
        self.add_today(&rows);
        let mut outbox = self.outbox.lock().unwrap();
        outbox.extend(rows);
        self.save_outbox(&outbox);
        drop(outbox);
        self.send_soon();
    }

    fn add_today(&self, rows: &[Value]) {
        let mut today = self.today.lock().unwrap();
        today_only(&mut today);
        for row in rows {
            let mut row = row.clone();
            row["sent"] = json!(false);
            today.push(row);
        }
        write(&self.dir.join("today.json"), &*today);
    }

    /// RadiQ Online's answer for some plays: accepted ones `sent`, refused ones with their `error`.
    fn mark_today(&self, accepted: &std::collections::HashSet<String>, refused: &HashMap<String, String>) {
        let mut today = self.today.lock().unwrap();
        let mut changed = false;
        for row in today.iter_mut() {
            let Some(uuid) = row["uuid"].as_str().map(String::from) else { continue };
            if accepted.contains(&uuid) && row["sent"] != json!(true) {
                row["sent"] = json!(true);
                changed = true;
            } else if let Some(error) = refused.get(&uuid) {
                row["error"] = json!(error);
                changed = true;
            }
        }
        if changed {
            write(&self.dir.join("today.json"), &*today);
        }
    }

    /// GET /api/online/today: today's ads that aired (newest first; `sent`, or `error` when refused) and the breaks
    /// gone by without them ("missed"), with the counts.
    /// GET /api/online/today. `pending`: (break key, file lower-cased) of missed ads queued or on screen to air late
    /// (`Engine::online_today`): listed as queued, not missed.
    pub fn today_json(&self, pending: &std::collections::HashSet<(String, String)>) -> Value {
        let now = Local::now().naive_local();
        let day = now.date().to_string();
        let mut today = self.today.lock().unwrap().clone();
        today_only(&mut today);
        let client_of = {
            let stored = self.stored.lock().unwrap();
            let names: HashMap<u64, String> = stored.ads.values()
                .filter_map(|a| Some((a.id, stored.clients.get(&a.client?)?.name.clone()))).collect();
            move |ad: &Value| number(ad).and_then(|id| names.get(&id).cloned())
        };
        // what aired, as reported (a restart doesn't make a break that aired look missed)
        let aired: std::collections::HashSet<(String, String)> = today.iter()
            .map(|r| (text(&r["transaction_detail_id"]) + "/" + &text(&r["ad_id"]), text(&r["break_time"]))).collect();
        let mut missed = Vec::new();
        for (key, link) in self.links.lock().unwrap().iter() {
            let mut parts = key.split(' ');
            if parts.next() != Some(day.as_str()) {
                continue;
            }
            let Some(at) = key.rsplit(' ').next().and_then(crate::schedule::parse_time).map(|t| now.date().and_time(t)) else { continue };
            if (now - at).num_seconds() < MISSED_AFTER {
                continue;
            }
            for e in &link.entries {
                let id = (e.detail.map(|d| d.to_string()).unwrap_or_default() + "/" + &e.ad_id.to_string(), link.break_time.clone());
                if !e.claimed && !aired.contains(&id) {
                    let queued = pending.contains(&(key.clone(), e.file.to_lowercase()));
                    missed.push(json!({"at": at.format("%Y-%m-%dT%H:%M:%S").to_string(), "title": e.title, "category": e.category,
                                       "client": client_of(&json!(e.ad_id)), "break_time": link.break_time,
                                       "status": if queued { "queued" } else { "missed" },
                                       "key": key, "ad_id": e.ad_id, "detail": e.detail}));
                }
            }
        }
        let count = |f: &dyn Fn(&Value) -> bool| today.iter().filter(|r| f(r)).count();
        let counts = json!({
            "played": count(&|r| r["status"] == "played"),
            "aired": count(&|r| r["status"] == "aired"),
            "missed": missed.iter().filter(|m| m["status"] == "missed").count(),
            "queued": missed.iter().filter(|m| m["status"] == "queued").count(),
            "waiting": count(&|r| r["sent"] != json!(true) && r["error"].is_null()),
            "refused": count(&|r| !r["error"].is_null()),
        });
        let mut plays: Vec<Value> = today.iter().map(|r| json!({
            "at": r["played_at"], "title": r["title"], "category": r["category"], "status": r["status"], "break_time": r["break_time"],
            "program": r["program"], "sent": r["sent"], "error": r["error"], "client": client_of(&r["ad_id"]),
        })).collect();
        plays.extend(missed);
        plays.sort_by(|a, b| b["at"].as_str().unwrap_or("").get(..19).cmp(&a["at"].as_str().unwrap_or("").get(..19)));
        json!({"date": day, "plays": plays, "counts": counts})
    }

    fn row(&self, entry: &Entry, break_time: &str, played_at: &str, status: &str, program: Option<String>) -> Value {
        let n = self.counter.fetch_add(1, Ordering::Relaxed);
        let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
        json!({
            "uuid": format!("rp-{:x}-{:x}-{n}", hash(&device()), nanos),
            "ad_id": entry.ad_id,
            "title": entry.title,
            "category": entry.category,
            "program": program,
            "played_at": played_at,
            "status": status,
            "device": device(),
            "transaction_detail_id": entry.detail,
            "break_time": break_time,
            "player": "radiqplayer",
        })
    }

    /// The check before a break (`Engine::check_breaks`): its ads' titles by file, and those booked in it that can't air
    /// (not downloaded yet, or their file refused: left out of the break's event).
    pub fn break_contents(&self, key: &str) -> (HashMap<String, String>, Vec<String>) {
        let titles = self.links.lock().unwrap().get(key)
            .map(|l| l.entries.iter().map(|e| (e.file.to_lowercase(), e.title.clone())).collect()).unwrap_or_default();
        let mut parts = key.splitn(3, ' ');
        let (Some(day), Some(block_id), Some(kind)) = (parts.next(), parts.next(), parts.next()) else { return (titles, Vec::new()) };
        if !kind.starts_with("break") {
            return (titles, Vec::new());
        }
        let stored = self.stored.lock().unwrap();
        let left_out = stored.blocks.iter()
            .find(|b| b["date"].as_str() == Some(day) && text(&b["id"]) == block_id)
            .map(|b| b["events"].as_array().cloned().unwrap_or_default().iter().filter_map(|e| {
                let id = number(&e["ad_id"])?;
                match stored.ads.get(&id) {
                    Some(ad) if matches!(ad.category.as_str(), "program" | "mention") => None,
                    Some(ad) if ad.file.is_some() => None,
                    Some(ad) => Some(if ad.title.is_empty() { text(&e["ad_title"]) } else { ad.title.clone() }),
                    None => Some(text(&e["ad_title"])).filter(|t| !t.is_empty()).or(Some(format!("ad {id}"))),
                }
            }).collect())
            .unwrap_or_default();
        (titles, left_out)
    }

    /// The RadiQ Online name of the ad whose file this is (a break recording's items: "DSTV Bampa to Bampa", not
    /// "27-1742627232_DSTV - Bampa to bampa Jingle - Mastered 2").
    pub fn ad_title(&self, file: &str) -> Option<String> {
        let file = file.to_lowercase();
        self.stored.lock().unwrap().ads.values()
            .find(|a| a.file.as_deref().or(a.studio_path.as_deref()).is_some_and(|f| f.to_lowercase() == file))
            .map(|a| a.title.clone()).filter(|t| !t.is_empty())
    }

    /// A break's ad not yet reported (missed): its file, category and title, to air late (`Engine::play_missed`).
    pub fn unreported(&self, key: &str, ad_id: u64, detail: Option<u64>) -> Option<(String, String, String)> {
        let links = self.links.lock().unwrap();
        let entry = links.get(key)?.entries.iter().find(|e| !e.claimed && e.ad_id == ad_id && (detail.is_none() || e.detail == detail))?;
        Some((entry.file.clone(), entry.category.clone(), entry.title.clone()))
    }

    /// A play of an event made from a break: queued for RadiQ Online (proof of play).
    pub fn played(&self, key: &str, file: &str, start: &str) {
        let row = {
            let mut links = self.links.lock().unwrap();
            let Some(link) = links.get_mut(key) else { return };
            let same = |e: &Entry| e.file.eq_ignore_ascii_case(file);
            let index = link.entries.iter().position(|e| same(e) && !e.claimed).or_else(|| link.entries.iter().position(same));
            let Some(index) = index else { return };
            let entry = &mut link.entries[index];
            entry.claimed = true;
            let started = NaiveDateTime::parse_from_str(start, "%Y-%m-%dT%H:%M:%S%.f").unwrap_or_else(|_| Local::now().naive_local());
            let played_at = Local.from_local_datetime(&started).single()
                .map(|t| t.to_rfc3339_opts(chrono::SecondsFormat::Millis, false))
                .unwrap_or_else(iso_now);
            let entry = entry.clone();
            self.row(&entry, &link.break_time, &played_at, "played", self.program_at(started))
        };
        self.add_today(std::slice::from_ref(&row));
        let mut outbox = self.outbox.lock().unwrap();
        outbox.push(row);
        self.save_outbox(&outbox);
        drop(outbox);
        self.send_soon();
    }
}

fn hash(text: &str) -> u32 {
    text.bytes().fold(2166136261u32, |h, b| (h ^ b as u32).wrapping_mul(16777619))
}

fn curl() -> Command {
    let mut command = Command::new("curl");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000); // no console window
    }
    command
}

/// A request to RadiQ Online: (HTTP code, body).
fn request(config: &OnlineConfig, method: &str, path: &str, body: Option<&Value>, seconds: u32) -> Result<(u16, String), String> {
    let mut command = curl();
    // -L: a server may move a path (Laravel answers one ending in "/" with 301 to it without), as RadiQ Bridge's requests
    // follow; a POST stays a POST
    command.args(["-s", "-S", "-L", "--max-redirs", "5", "--post301", "--post302", "--post303", "-m", &seconds.to_string(), "-X", method,
                  "-w", "\n%{http_code}", "-H", "Accept: application/json"]);
    command.args(["-H", &format!("x-api-key: {}", config.api_key.trim()), "-H", "X-RadiQ-Client: RadiQ Player"]);
    if body.is_some() {
        command.args(["-H", "Content-Type: application/json", "--data-binary", "@-"]);
    }
    command.arg(config.url(path));
    command.stdin(if body.is_some() { Stdio::piped() } else { Stdio::null() }).stdout(Stdio::piped()).stderr(Stdio::piped());
    let mut child = command.spawn().map_err(|e| format!("can't run curl: {e}"))?;
    if let (Some(body), Some(mut stdin)) = (body, child.stdin.take()) {
        let _ = stdin.write_all(body.to_string().as_bytes());
    }
    let out = child.wait_with_output().map_err(|e| format!("curl: {e}"))?;
    if !out.status.success() {
        let error = String::from_utf8_lossy(&out.stderr).trim().trim_start_matches("curl: ").to_string();
        return Err(if error.is_empty() { "can't reach RadiQ Online".into() } else { format!("can't reach RadiQ Online: {error}") });
    }
    let text = String::from_utf8_lossy(&out.stdout).to_string();
    let (body, code) = text.rsplit_once('\n').unwrap_or(("", text.as_str()));
    Ok((code.trim().parse().unwrap_or(0), body.to_string()))
}

/// A JSON answer, or what went wrong (401: the key).
fn get_json(config: &OnlineConfig, path: &str, seconds: u32) -> Result<Value, String> {
    let (code, body) = request(config, "GET", path, None, seconds)?;
    match code {
        200..=299 => serde_json::from_str(&body).map_err(|_| "RadiQ Online's answer wasn't JSON (is the address right?)".to_string()),
        401 | 403 => Err("RadiQ Online refused the API key".into()),
        404 => Err("RadiQ Online doesn't know this station (check the account id and address)".into()),
        _ => Err(format!("RadiQ Online answered {code}")),
    }
}

/// RadiQ OnAir through the engine (`/api/online/phone/...`): RadiQ Online's answer and its HTTP code, for the calls in
/// PHONE only. The pairing gets the QR code's link (radiqphone://pair?api=&station=&code=, as RadiQ Desktop's), the
/// terms' acceptance this PC's name.
pub fn phone(config: &OnlineConfig, method: &str, path: &str, query: &str, body: Option<&Value>) -> (u16, Value) {
    if !config.enabled {
        return (409, json!({"error": "RadiQ Online isn't linked (Settings › Options › RadiQ Online)"}));
    }
    let parts: Vec<&str> = path.split('/').collect();
    let allowed = PHONE.iter().any(|(m, p)| {
        let pattern: Vec<&str> = p.split('/').collect();
        *m == method && pattern.len() == parts.len()
            && pattern.iter().zip(&parts).all(|(a, b)| *a == "*" && !b.is_empty() && b.chars().all(|c| c.is_alphanumeric() || c == '-') || a == b)
    });
    if !allowed {
        return (404, json!({"error": "not a RadiQ OnAir call"}));
    }
    let mut body = body.cloned();
    if method == "POST" && path == "phone/station-terms" {
        if let Some(Value::Object(o)) = body.as_mut() {
            o.insert("computer".into(), json!(device().chars().take(100).collect::<String>()));
        }
    }
    let target = if query.is_empty() { path.to_string() } else { format!("{path}?{query}") };
    match request(config, method, &target, body.as_ref().or(if method == "GET" || method == "DELETE" { None } else { Some(&Value::Null) }).filter(|b| !b.is_null()), 30) {
        Err(e) => (502, json!({"error": e})),
        Ok((code, text)) => {
            let mut answer: Value = serde_json::from_str(&text).unwrap_or_else(|_| json!({"message": format!("RadiQ Online answered {code}")}));
            if !(200..300).contains(&code) {
                let message = answer["message"].as_str().map(String::from).unwrap_or_else(|| format!("RadiQ Online answered {code}"));
                answer["error"] = json!(if code == 401 || code == 403 { "RadiQ Online refused the API key".to_string() } else { message });
                return (if code == 0 { 502 } else { code }, answer);
            }
            if method == "POST" && path == "phone/pairing" {
                if let Some(code) = answer["code"].as_str() {
                    answer["link"] = json!(pairing_link(config, code));
                }
            }
            (200, answer)
        }
    }
}

/// An alarm's SMS sent by the studio phone (the SMS service "onair"): RadiQ Online queues it for the paired phone
/// (POST phone/alert-sms), which sends it within seconds and reports it in the OnAir Phone feed.
pub fn alert_sms(config: &OnlineConfig, numbers: &[String], text: &str) -> Result<(), String> {
    if !config.enabled {
        return Err("the OnAir Phone sends through RadiQ Online, which isn't linked (Settings › Options › RadiQ Online)".into());
    }
    let body = json!({"numbers": numbers, "text": text.chars().take(480).collect::<String>()});
    let (code, text) = request(config, "POST", "phone/alert-sms", Some(&body), 20)?;
    match code {
        200..=299 => Ok(()),
        401 | 403 => Err("RadiQ Online refused the API key".into()),
        404 => Err("RadiQ Online can't send alarms by the OnAir Phone yet (it needs updating)".into()),
        _ => Err(serde_json::from_str::<Value>(&text).ok().and_then(|v| v["message"].as_str().map(String::from))
            .unwrap_or_else(|| format!("RadiQ Online answered {code}"))),
    }
}

/// What the phone's QR code holds: radiqphone://pair?api=...&station=...&code=... (it pairs at {api}/{station}/phone/pair).
pub fn pairing_link(config: &OnlineConfig, code: &str) -> String {
    let enc = |s: &str| s.bytes().map(|b| if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) { (b as char).to_string() } else { format!("%{b:02X}") }).collect::<String>();
    format!("radiqphone://pair?api={}&station={}&code={}", enc(config.api_url.trim().trim_end_matches('/')), enc(config.station.trim()), enc(code))
}

/// A call's recording (GET phone/recordings/{call}), saved in online/recordings: its path.
pub fn recording(config: &OnlineConfig, dir: &Path, call: &str) -> Result<String, (u16, String)> {
    if !config.enabled {
        return Err((409, "RadiQ Online isn't linked".into()));
    }
    if call.is_empty() || !call.chars().all(|c| c.is_alphanumeric() || c == '-' || c == '_') {
        return Err((400, "not a call".into()));
    }
    let folder = dir.join("recordings");
    let _ = std::fs::create_dir_all(&folder);
    let temp = folder.join(format!("{call}.part"));
    let headers = folder.join(format!("{call}.headers"));
    let out = curl()
        .args(["-s", "-S", "-L", "-m", "120", "-w", "%{http_code}", "-H", "Accept: application/json", "-H"])
        .arg(format!("x-api-key: {}", config.api_key.trim()))
        .arg("-D").arg(&headers).arg("-o").arg(&temp)
        .arg(config.url(&format!("phone/recordings/{call}")))
        .stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped())
        .output()
        .map_err(|e| (500, format!("can't run curl: {e}")))?;
    let head = std::fs::read_to_string(&headers).unwrap_or_default();
    let _ = std::fs::remove_file(&headers);
    let code: u16 = String::from_utf8_lossy(&out.stdout).trim().parse().unwrap_or(0);
    if !out.status.success() || code != 200 {
        let _ = std::fs::remove_file(&temp);
        return Err(match code {
            404 => (404, "This call has no recording".into()),
            0 => (502, format!("can't reach RadiQ Online: {}", String::from_utf8_lossy(&out.stderr).trim().trim_start_matches("curl: "))),
            401 | 403 => (502, "RadiQ Online refused the API key".into()),
            _ => (502, format!("RadiQ Online answered {code}")),
        });
    }
    // its kind from the file name RadiQ Online gives (content-disposition), else .m4a
    let extension = head.lines().filter(|l| l.to_lowercase().starts_with("content-disposition"))
        .filter_map(|l| l.split("filename=").nth(1)).map(|n| n.trim().trim_matches(['"', ';']).to_string())
        .filter_map(|n| Path::new(&n).extension().map(|e| e.to_string_lossy().to_lowercase()))
        .find(|e| e.chars().all(|c| c.is_ascii_alphanumeric()) && e.len() <= 5)
        .unwrap_or_else(|| "m4a".into());
    let path = folder.join(format!("{call}.{extension}"));
    std::fs::rename(&temp, &path).map_err(|e| (500, e.to_string()))?;
    Ok(path.to_string_lossy().to_string())
}

/// The breaks airing in the next 20 minutes: RadiQ Online moves their clients' SMS to the time each is expected now
/// (phone/sms-jobs/correct {block, date, air_in}); told once, then only when it moves by more than 30 s.
pub fn correct_sms(engine: &crate::player::Engine, config: &OnlineConfig) {
    let now = Local::now().naive_local();
    for (key, air) in engine.online_air_times(now + chrono::Duration::seconds(CORRECT_WINDOW)) {
        // the key: "{date} {block} break {time}"
        let mut parts = key.split(' ');
        let (Some(date), Some(block), Some("break")) = (parts.next(), parts.next().and_then(|b| b.parse::<u64>().ok()), parts.next()) else { continue };
        let air_in = (air - now).num_seconds();
        if !(0..=CORRECT_WINDOW).contains(&air_in) {
            continue;
        }
        let id = (block, date.to_string());
        {
            let told = engine.online.corrected.lock().unwrap();
            if told.get(&id).is_some_and(|t| (air - *t).num_seconds().abs() <= CORRECT_DRIFT) {
                continue;
            }
        }
        match request(config, "POST", "phone/sms-jobs/correct", Some(&json!({"block": block, "date": date, "air_in": air_in})), 20) {
            Ok((200..=299, _)) => {
                let mut told = engine.online.corrected.lock().unwrap();
                told.insert(id, air);
                if told.len() > 500 {
                    let day = now.date().to_string();
                    told.retain(|(_, d), _| *d >= day);
                }
            }
            // RadiQ Online without OnAir Phone (404): nothing to correct; told so it isn't asked every 10 s
            Ok((404, _)) => {
                engine.online.corrected.lock().unwrap().insert(id, air);
            }
            _ => {}
        }
    }
}

/// POST /api/online/test: the link with these settings (RadiQ Desktop's check: "successfully connected").
pub fn test(config: &OnlineConfig) -> Value {
    if config.station.trim().is_empty() || config.api_key.trim().is_empty() {
        return json!({"connected": false, "message": "Fill in the account id and the API key"});
    }
    match get_json(config, "desktop/connection", 15) {
        Ok(answer) => {
            let message = answer["message"].as_str().unwrap_or("").to_string();
            let ok = message.to_lowercase().contains("successfully connected");
            json!({"connected": ok, "message": if ok { message } else if message.is_empty() { "RadiQ Online answered, but not as expected".into() } else { message }})
        }
        Err(e) => json!({"connected": false, "message": e}),
    }
}

/// The ads today's and tomorrow's breaks hold.
/// The ads booked anywhere in the week held (only these are downloaded).
fn week_ads(blocks: &[Value]) -> std::collections::HashSet<u64> {
    blocks.iter().flat_map(|b| b["events"].as_array().cloned().unwrap_or_default()).filter_map(|e| number(&e["ad_id"])).collect()
}

/// "15:35" or "15:35:00".
fn parse_time(text: &str) -> Option<chrono::NaiveTime> {
    chrono::NaiveTime::parse_from_str(text, "%H:%M:%S").or_else(|_| chrono::NaiveTime::parse_from_str(text, "%H:%M")).ok()
}

fn wanted_ads(blocks: &[Value], today: NaiveDate) -> std::collections::HashSet<u64> {
    let dates = [today.to_string(), (today + chrono::Duration::days(1)).to_string()];
    blocks
        .iter()
        .filter(|b| b["date"].as_str().is_some_and(|d| dates.iter().any(|x| x == d)))
        .flat_map(|b| b["events"].as_array().cloned().unwrap_or_default())
        .filter_map(|e| number(&e["ad_id"]))
        .collect()
}

fn number(value: &Value) -> Option<u64> {
    value.as_u64().or_else(|| value.as_str().and_then(|s| s.trim().parse().ok()))
}

fn text(value: &Value) -> String {
    match value {
        Value::String(s) => s.trim().to_string(),
        Value::Null => String::new(),
        other => other.to_string(),
    }
}

/// "09:30" or "09:30:15" -> "HH:MM:SS".
fn clock_time(text: &str) -> Option<String> {
    crate::schedule::parse_time(text).map(|t| t.format("%H:%M:%S").to_string())
}

/// A file's address as curl takes it: RadiQ Online sends them as stored, with spaces and other characters in the
/// file name (".../1742627232_DSTV - Bampa to bampa Jingle - Mastered 2.mp3"), which curl refuses ("Malformed input
/// to a URL function"); RadiQ Bridge's requests encodes them. Each byte outside what a URL may hold becomes %XX; what
/// is already encoded (%20...) stays as it is.
fn web_url(url: &str) -> String {
    let mut out = String::with_capacity(url.len());
    for byte in url.trim().bytes() {
        if byte.is_ascii_alphanumeric() || b"-._~:/?#[]@!$&'()*+,;=%".contains(&byte) {
            out.push(byte as char);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

/// The file an ad's download is kept as in online/ads ("{id}-{name}"), when it is there already.
fn kept_file(dir: &Path, id: u64, url: &str) -> Option<PathBuf> {
    let path = dir.join(format!("{id}-{}", file_name(url)?));
    path.is_file().then_some(path)
}

/// An earlier RadiQ's ad files (RadiQ Bridge's or the older RadiQ app's `files/ads`, POST /api/online/import-ads
/// {ads: [{id, url, file}]}) copied into online/ads under the names a download would get, each checked like a download,
/// so the first sync uses them instead of downloading them: (copied, already here, refused or missing).
pub fn import_files(dir: &Path, ads: &[Value]) -> (usize, usize, Vec<String>) {
    let folder = dir.join("ads");
    let _ = std::fs::create_dir_all(&folder);
    let (mut copied, mut had, mut problems) = (0, 0, Vec::new());
    for ad in ads {
        let (Some(id), Some(url), Some(file)) = (number(&ad["id"]), ad["url"].as_str(), ad["file"].as_str()) else { continue };
        let Some(name) = file_name(url).map(|n| format!("{id}-{n}")) else { continue };
        if folder.join(&name).is_file() {
            had += 1;
            continue;
        }
        let checking = folder.join(format!("checking-{name}"));
        let result = std::fs::copy(file, &checking).map_err(|e| e.to_string()).and_then(|_| check_file(&checking));
        match result.and_then(|()| std::fs::rename(&checking, folder.join(&name)).map_err(|e| e.to_string())) {
            Ok(()) => copied += 1,
            Err(e) => {
                let _ = std::fs::remove_file(&checking);
                let shown = Path::new(file).file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_else(|| file.to_string());
                problems.push(format!("{shown}: {e}"));
            }
        }
    }
    (copied, had, problems)
}

/// The file name a download is kept under (the URL's last part, made safe).
fn file_name(url: &str) -> Option<String> {
    let last = url.split(['?', '#']).next()?.rsplit('/').next()?;
    let decoded = percent_decode(last);
    let clean: String = decoded.chars().map(|c| if c.is_alphanumeric() || " -_.()".contains(c) { c } else { '_' }).collect();
    let clean = clean.trim().trim_matches('.').to_string();
    (!clean.is_empty()).then_some(clean)
}

fn percent_decode(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let Ok(b) = u8::from_str_radix(&text[i + 1..i + 3], 16) {
                out.push(b);
                i += 3;
                continue;
            }
        }
        out.push(if bytes[i] == b'+' { b' ' } else { bytes[i] });
        i += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

/// A downloaded file is usable: audio that decodes, or a PDF script (a mention).
fn check_file(path: &Path) -> Result<(), String> {
    let size = std::fs::metadata(path).map(|m| m.len()).unwrap_or(0);
    if size == 0 {
        return Err("the download is empty".into());
    }
    if path.extension().is_some_and(|e| e.eq_ignore_ascii_case("pdf")) {
        let mut head = [0u8; 5];
        use std::io::Read;
        let ok = std::fs::File::open(path).and_then(|mut f| f.read_exact(&mut head)).is_ok() && &head == b"%PDF-";
        return if ok { Ok(()) } else { Err("the download isn't a PDF".into()) };
    }
    let info = crate::deck::probe(&path.to_string_lossy()).map_err(|e| format!("the download isn't audio that plays ({e})"))?;
    if info.frames == Some(0) {
        return Err("the download has no sound".into());
    }
    Ok(())
}

/// The station's logo into online/ (an image, else nothing).
fn fetch_logo(url: &str, dir: &Path, name: &str) -> Result<String, String> {
    let temp = dir.join(format!("{name}.part"));
    let out = curl().args(["-s", "-f", "-L", "-m", "60", "-o"]).arg(&temp).arg(web_url(url)).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
        .status().map_err(|e| e.to_string())?;
    let mut head = [0u8; 12];
    let image = out.success() && std::fs::File::open(&temp).and_then(|mut f| { use std::io::Read; f.read(&mut head) }).is_ok()
        && (head.starts_with(&[0x89, b'P', b'N', b'G']) || head.starts_with(&[0xFF, 0xD8]) || head.starts_with(b"GIF8")
            || (head.starts_with(b"RIFF") && &head[8..12] == b"WEBP") || head.starts_with(b"<svg") || head.starts_with(b"<?xml"));
    if !image {
        let _ = std::fs::remove_file(&temp);
        return Err("not an image".into());
    }
    let path = dir.join(name);
    std::fs::rename(&temp, &path).map_err(|e| e.to_string())?;
    Ok(path.to_string_lossy().to_string())
}

/// Downloads an ad's file into online/ads (a temporary name until it is checked).
fn download(url: &str, dir: &Path, name: &str) -> Result<PathBuf, String> {
    let path = dir.join(name);
    let temp = dir.join(format!("{name}.part"));
    let out = curl()
        .args(["-s", "-S", "-f", "-L", "--retry", "2", "-m", "600", "-o"])
        .arg(&temp)
        .arg(web_url(url))
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .output()
        .map_err(|e| format!("can't run curl: {e}"))?;
    if !out.status.success() {
        let _ = std::fs::remove_file(&temp);
        let error = String::from_utf8_lossy(&out.stderr).trim().trim_start_matches("curl: ").to_string();
        return Err(format!("download failed: {error}"));
    }
    // checked under its own name (the decoder goes by the extension)
    let checking = dir.join(format!("checking-{name}"));
    let _ = std::fs::rename(&temp, &checking);
    match check_file(&checking) {
        Ok(()) => {
            std::fs::rename(&checking, &path).map_err(|e| e.to_string())?;
            Ok(path)
        }
        Err(e) => {
            let _ = std::fs::remove_file(&checking);
            Err(e)
        }
    }
}

/// The events today's and tomorrow's breaks make (`key` set), with what each plays for the proof of play.
fn desired(stored: &Stored, today: NaiveDate, hard: bool) -> (Vec<Event>, HashMap<String, Link>, [usize; 2]) {
    let mut events = Vec::new();
    let mut links = HashMap::new();
    let mut breaks = [0usize; 2];
    for (n, date) in [today, today + chrono::Duration::days(1)].into_iter().enumerate() {
        let day = date.to_string();
        let weekday = date.weekday().number_from_monday();
        for block in stored.blocks.iter().filter(|b| b["date"].as_str() == Some(day.as_str())) {
            let Some(time) = clock_time(&text(&block["time"])) else { continue };
            let block_id = text(&block["id"]);
            let mut jingles = Vec::new();
            // mentions read at the same time go on one screen (a tab each)
            let mut mentions: BTreeMap<String, Vec<Entry>> = BTreeMap::new();
            for e in block["events"].as_array().cloned().unwrap_or_default() {
                let Some(ad) = number(&e["ad_id"]).and_then(|id| stored.ads.get(&id)) else { continue };
                let entry = Entry {
                    file: ad.file.clone().unwrap_or_default(),
                    ad_id: ad.id,
                    title: if ad.title.is_empty() { text(&e["ad_title"]) } else { ad.title.clone() },
                    category: ad.category.clone(),
                    detail: number(&e["transaction_detail_id"]),
                    claimed: false,
                };
                match ad.category.as_str() {
                    // a program from its recording on this PC, at its own time in the break
                    "program" => {
                        let Some(file) = ad.file.clone() else { continue };
                        let at = clock_time(&text(&e["start_time"])).unwrap_or_else(|| time.clone());
                        let key = format!("{day} {block_id} program {} {at}", ad.id);
                        links.insert(key.clone(), Link { break_time: time[..5].to_string(), entries: vec![entry] });
                        events.push(event(&key, &ad.title, &at, weekday, &day, vec![file], true, "program"));
                    }
                    // a mention is read by the presenter: its script shown on screen at its time
                    "mention" => {
                        if ad.file.is_some() {
                            let at = clock_time(&text(&e["start_time"])).unwrap_or_else(|| time.clone());
                            mentions.entry(at).or_default().push(entry);
                        }
                    }
                    _ => {
                        if ad.file.is_some() {
                            jingles.push(entry);
                        }
                    }
                }
            }
            for (at, entries) in mentions {
                let key = format!("{day} {block_id} mention {at}");
                let files = entries.iter().map(|e| e.file.clone()).collect();
                let name = if entries.len() == 1 { format!("Mention: {}", entries[0].title) } else { format!("Mentions {}", &at[..5]) };
                let mut made = event(&key, &name, &at, weekday, &day, files, true, "mention");
                made.titles = Some(entries.iter().map(|e| e.title.clone()).collect());
                events.push(made);
                links.insert(key, Link { break_time: time[..5].to_string(), entries });
            }
            if !jingles.is_empty() {
                let key = format!("{day} {block_id} break {time}");
                let files = jingles.iter().map(|e| e.file.clone()).collect();
                events.push(event(&key, &format!("Ad break {}", &time[..5]), &time, weekday, &day, files, hard, "jingle"));
                links.insert(key, Link { break_time: time[..5].to_string(), entries: jingles });
                breaks[n] += 1;
            }
        }
    }
    (events, links, breaks)
}

#[allow(clippy::too_many_arguments)]
fn event(key: &str, name: &str, time: &str, weekday: u32, day: &str, files: Vec<String>, hard: bool, category: &str) -> Event {
    Event {
        id: 0,
        name: name.to_string(),
        time: time.to_string(),
        days: vec![weekday],
        more_times: Vec::new(),
        start_date: Some(day.to_string()),
        end_date: Some(day.to_string()),
        files,
        hard,
        enabled: true,
        category: Some(category.to_string()),
        source: Some(SOURCE.to_string()),
        key: Some(key.to_string()),
        titles: None,
    }
}

/// The thread: syncs every `sync_minutes` (or when asked), sends the proof of play, and rolls the breaks on
/// after midnight.
pub fn run(engine: Arc<crate::player::Engine>) {
    let online = &engine.online;
    // at once, from the copy on this PC: today's breaks and what each should have had (Ads today's missed ones right
    // after a start, and without internet), before the first sync
    {
        let config = engine.config.lock().unwrap().online.clone();
        if config.enabled && !online.stored.lock().unwrap().blocks.is_empty() {
            apply(&engine, &config);
        }
    }
    let mut next_sync = Instant::now();
    let mut next_status = Instant::now();
    loop {
        let (sync_asked, send_asked) = {
            let guard = online.wake.0.lock().unwrap();
            let (mut guard, _) = online.wake.1.wait_timeout_while(guard, Duration::from_secs(10), |w| !w.0 && !w.1).unwrap();
            std::mem::take(&mut *guard)
        };
        let config = engine.config.lock().unwrap().online.clone();
        if !config.enabled {
            next_sync = Instant::now();
            continue;
        }
        let today = Local::now().date_naive();
        if sync_asked || Instant::now() >= next_sync {
            sync(&engine, &config);
            next_sync = Instant::now() + Duration::from_secs(config.sync_minutes as u64 * 60);
        } else if online.status.lock().unwrap().applied_for != Some(today) {
            apply(&engine, &config); // after midnight: tomorrow's breaks from the copy here
        }
        if send_asked {
            std::thread::sleep(SEND_AFTER); // a few plays go together
        }
        if !online.outbox.lock().unwrap().is_empty() && (send_asked || sync_asked || Instant::now() >= next_status) {
            send_plays(&engine, &config);
        }
        if Instant::now() >= next_status {
            next_status = Instant::now() + Duration::from_secs(60);
            post_status(&engine, &config);
        }
        correct_sms(&engine, &config);
    }
}

fn set_error(engine: &crate::player::Engine, error: Option<String>, connected: Option<bool>) {
    let mut status = engine.online.status.lock().unwrap();
    if error.is_some() && status.error != error {
        engine.log(&format!("RadiQ Online: {}", error.as_deref().unwrap_or("")));
    }
    status.error = error;
    if connected.is_some() {
        status.connected = connected;
    }
}

/// How long a file must stay unused before it is deleted (RadiQ Bridge's: a day; the tests set it shorter).
fn unused_grace() -> chrono::Duration {
    let seconds = std::env::var("RADIQ_UNUSED_GRACE_SECONDS").ok().and_then(|s| s.parse().ok()).unwrap_or(24 * 3600);
    chrono::Duration::seconds(seconds)
}

/// After a sync (its events made): the files in online/ads that no ad RadiQ Online lists and nothing the engine may
/// play names are noted (online/unused.json, when first found), and deleted once unused for `unused_grace`, as
/// RadiQ Bridge's "Delete ad files no longer used". With no ads on this PC nothing is deleted. Returns how many went.
pub fn clear_unused(engine: &crate::player::Engine) -> usize {
    let online = &engine.online;
    let key = |p: &str| p.replace('/', "\\").to_lowercase();
    let mut used: std::collections::HashSet<String> = {
        let stored = online.stored.lock().unwrap();
        if stored.ads.is_empty() {
            return 0;
        }
        stored.ads.values().filter_map(|a| a.file.as_deref()).map(key).collect()
    };
    used.extend(engine.files_in_use().iter().map(|f| key(f)));
    let path = online.dir.join("unused.json");
    let before: BTreeMap<String, String> = std::fs::read_to_string(&path).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
    let now = Local::now().naive_local();
    let mut unused = BTreeMap::new();
    let mut deleted = 0;
    for entry in std::fs::read_dir(online.dir.join("ads")).into_iter().flatten().flatten() {
        let file = entry.path();
        if !file.is_file() {
            continue;
        }
        let name = file.to_string_lossy().to_string();
        if used.contains(&key(&name)) {
            continue;
        }
        let since = before.get(&name).cloned().unwrap_or_else(|| now.format("%Y-%m-%dT%H:%M:%S").to_string());
        let due = NaiveDateTime::parse_from_str(&since, "%Y-%m-%dT%H:%M:%S").map(|t| now - t >= unused_grace()).unwrap_or(false);
        if due && std::fs::remove_file(&file).is_ok() {
            engine.log(&format!("RadiQ Online: deleted an ad file no longer used: {}", entry.file_name().to_string_lossy()));
            deleted += 1;
            continue;
        }
        unused.insert(name, since); // not yet a day, or open elsewhere: next sync
    }
    if unused != before {
        write(&path, &unused);
    }
    deleted
}

/// Fetches the ads and the week, downloads what's missing, and makes the events.
pub fn sync(engine: &crate::player::Engine, config: &OnlineConfig) {
    let online = &engine.online;
    online.status.lock().unwrap().syncing = true;
    let result = fetch(engine, config);
    {
        let mut status = online.status.lock().unwrap();
        status.step = None;
        status.downloads = (0, 0);
    }
    match result {
        Ok(message) => {
            online.stored.lock().unwrap().last_sync = Some(iso_now());
            online.save();
            online.status.lock().unwrap().message = Some(message);
            set_error(engine, None, Some(true));
        }
        Err(e) => {
            let reached = !e.starts_with("can't reach");
            set_error(engine, Some(e), Some(reached));
        }
    }
    let new_before = online.status.lock().unwrap().new_at.clone();
    apply(engine, config); // from the copy here, synced or not
    {
        // what this sync brought, in its message ("1 new: Ad break 15:35")
        let mut status = online.status.lock().unwrap();
        if status.new_at != new_before && !status.new_events.is_empty() {
            let names = status.new_events.iter().take(3).cloned().collect::<Vec<_>>().join(", ");
            let more = status.new_events.len().saturating_sub(3);
            let line = format!(", {} new: {names}{}", status.new_events.len(), if more > 0 { format!(" and {more} more") } else { String::new() });
            if let Some(message) = status.message.as_mut() {
                message.push_str(&line);
            }
        }
    }
    if online.status.lock().unwrap().error.is_none() && config.delete_unused {
        let deleted = clear_unused(engine);
        if deleted > 0 {
            if let Some(message) = online.status.lock().unwrap().message.as_mut() {
                message.push_str(&format!(", {deleted} old ad file{} deleted", if deleted == 1 { "" } else { "s" }));
            }
        }
    }
    online.status.lock().unwrap().syncing = false; // done: the state, the events and the files all as this sync left them
    post_status(engine, config);
}

fn fetch(engine: &crate::player::Engine, config: &OnlineConfig) -> Result<String, String> {
    let online = &engine.online;
    let step = |name: &'static str| online.status.lock().unwrap().step = Some(name);
    // the station's profile, and its logo when it changed
    step("profile");
    match get_json(config, "radiostation/desktop_api", 30) {
        Ok(answer) => {
            let p = &answer["radio_station"];
            if p.is_object() {
                let logo_url = Some(text(&p["logo"])).filter(|u| u.starts_with("http"));
                let old = online.stored.lock().unwrap().profile.clone().unwrap_or_default();
                let mut logo_file = old["logo_file"].as_str().filter(|f| Path::new(f).is_file() && old["logo"] == json!(logo_url)).map(String::from);
                if logo_file.is_none() {
                    if let Some(url) = &logo_url {
                        let name = format!("logo.{}", file_name(url).and_then(|n| Path::new(&n).extension().map(|e| e.to_string_lossy().to_lowercase()))
                            .filter(|e| ["png", "jpg", "jpeg", "gif", "webp", "svg"].contains(&e.as_str())).unwrap_or_else(|| "png".into()));
                        logo_file = fetch_logo(url, &online.dir, &name).ok();
                    }
                }
                online.stored.lock().unwrap().profile = Some(json!({
                    "name": text(&p["radio_station"]), "slogan": text(&p["slogan"]), "address": text(&p["address"]),
                    "email": text(&p["email"]), "phone_number": text(&p["phone_number"]), "logo": logo_url, "logo_file": logo_file,
                }));
            }
        }
        Err(e) => engine.log(&format!("RadiQ Online: the station's profile: {e}")),
    }
    // the clients, before the ads (each ad is a client's), as RadiQ Bridge syncs them; the ads go on without them
    step("clients");
    match get_json(config, "users/client/desktop_api", 60) {
        Ok(answer) => {
            if let Some(list) = answer["clients"].as_array() {
                online.stored.lock().unwrap().clients = list.iter().filter_map(|c| {
                    let name = Some(text(&c["display_name"])).filter(|n| !n.is_empty())
                        .unwrap_or_else(|| text(&c["user"]["name"]));
                    Some((number(&c["id"])?, Client { name, phone: text(&c["user"]["phone_number"]), email: text(&c["user"]["email"]) }))
                }).collect();
            }
        }
        Err(e) => engine.log(&format!("RadiQ Online: the clients: {e}")),
    }
    // the ads
    step("ads");
    let answer = get_json(config, "ads/desktop_api?recordings=1", 60)?;
    let list = answer["ads"].as_array().ok_or("RadiQ Online sent no ads list")?;
    {
        let mut stored = online.stored.lock().unwrap();
        let mut ads = BTreeMap::new();
        for a in list {
            let Some(id) = number(&a["id"]) else { continue };
            let old = stored.ads.remove(&id);
            let file_url = Some(text(&a["file_url"])).filter(|u| !u.is_empty());
            let studio_path = Some(text(&a["studio_path"])).filter(|p| !p.is_empty());
            let mut ad = Ad { id, title: text(&a["title"]), category: text(&a["category"]).to_lowercase(), file_url, studio_path, file: None, problem: None, client: number(&a["client_id"]) };
            if let Some(path) = &ad.studio_path {
                if Path::new(path).is_file() { ad.file = Some(path.clone()) } else { ad.problem = Some(format!("the recording isn't on this PC: {path}")) }
            } else if let Some(old) = old.filter(|o| o.file_url == ad.file_url && o.file.as_deref().is_some_and(|f| Path::new(f).is_file())) {
                ad.file = old.file;
            } else if let Some(kept) = ad.file_url.as_deref().and_then(|url| kept_file(&online.dir.join("ads"), id, url)) {
                ad.file = Some(kept.to_string_lossy().to_string()); // already here (imported from an earlier RadiQ)
            }
            ads.insert(id, ad);
        }
        stored.ads = ads;
    }
    // the week of breaks (only what changed since the version held)
    step("week");
    let version = online.stored.lock().unwrap().version.clone();
    let path = format!("event/desktop_api/blocks?scope=week&recordings=1{}", version.as_ref().map(|v| format!("&version={v}")).unwrap_or_default());
    let week = get_json(config, &path, 60)?;
    let changed = !week["unchanged"].as_bool().unwrap_or(false);
    if changed {
        let blocks = week["blocks"].as_array().cloned().ok_or("RadiQ Online sent no breaks")?;
        let mut stored = online.stored.lock().unwrap();
        stored.blocks = blocks;
        stored.version = week["version"].as_str().map(String::from);
    }
    // the programs timetable (the ads go on without it)
    step("programs");
    match get_json(config, "program/desktop_api", 60) {
        Ok(answer) => {
            if let Some(list) = answer["programs"].as_array() {
                online.stored.lock().unwrap().programs = list.iter().filter_map(Program::from_online).collect();
            }
        }
        Err(e) => engine.log(&format!("RadiQ Online: the programs timetable: {e}")),
    }
    online.save();
    // the files today's and tomorrow's breaks need, then the rest of the week's
    let today = Local::now().date_naive();
    let (soon, later): (Vec<Ad>, Vec<Ad>) = {
        let stored = online.stored.lock().unwrap();
        let wanted = wanted_ads(&stored.blocks, today);
        let week: std::collections::HashSet<u64> = stored.blocks.iter().flat_map(|b| b["events"].as_array().cloned().unwrap_or_default()).filter_map(|e| number(&e["ad_id"])).collect();
        stored.ads.values().filter(|a| a.file.is_none() && a.file_url.is_some() && a.studio_path.is_none() && week.contains(&a.id)).cloned().partition(|a| wanted.contains(&a.id))
    };
    let mut failed = 0;
    let mut fetched = 0;
    step("downloads");
    online.status.lock().unwrap().downloads = (0, soon.len() + later.len());
    for ad in soon.into_iter().chain(later) {
        let url = ad.file_url.clone().unwrap_or_default();
        let Some(name) = file_name(&url) else { continue };
        let name = format!("{}-{name}", ad.id); // two ads with one file name stay apart
        let result = download(&url, &online.dir.join("ads"), &name);
        let mut stored = online.stored.lock().unwrap();
        if let Some(entry) = stored.ads.get_mut(&ad.id) {
            match result {
                Ok(path) => {
                    entry.file = Some(path.to_string_lossy().to_string());
                    entry.problem = None;
                    fetched += 1;
                }
                Err(e) => {
                    engine.log(&format!("RadiQ Online: {} ({}): {e}", ad.title, url));
                    entry.problem = Some(e);
                    failed += 1;
                }
            }
        }
        drop(stored);
        online.status.lock().unwrap().downloads.0 += 1;
    }
    online.save();
    let stored = online.stored.lock().unwrap();
    let mut message = format!("{} clients, {} ads, {} breaks this week{}, {} programs", stored.clients.len(), stored.ads.len(), stored.blocks.len(), if changed { "" } else { " (unchanged)" }, stored.programs.len());
    if fetched > 0 {
        message.push_str(&format!(", {fetched} downloaded"));
    }
    if failed > 0 {
        message.push_str(&format!(", {failed} couldn't be downloaded (tried again next sync)"));
    }
    Ok(message)
}

/// Makes today's and tomorrow's breaks the engine's events (only what changed), from the copy on this PC.
pub fn apply(engine: &crate::player::Engine, config: &OnlineConfig) {
    let online = &engine.online;
    let today = Local::now().date_naive();
    let (events, links, breaks) = desired(&online.stored.lock().unwrap(), today, config.hard_breaks);
    let midnight = today.and_hms_opt(0, 0, 0).unwrap_or_default();
    let mut upcoming: Vec<(NaiveDateTime, String, usize, bool)> = events.iter().filter(|e| e.category.as_deref() == Some("jingle"))
        .filter_map(|e| Some((e.next_at_or_after(midnight)?, e.name.clone(), e.files.len(), e.hard))).collect();
    upcoming.sort();
    {
        // what was already reported stays claimed: from the lists before, and (after a restart) today's reported plays.
        // Only today's: the list in memory still holds an earlier day's until the first play of the day, and a booking
        // line repeats daily at the same break time (an engine running since Saturday had Monday's 12:00 break and
        // 10:30 mention claimed by Saturday's plays: not listed as missed, and the mention read never reported).
        let day = today.to_string();
        let reported = reported_on(&mut online.today.lock().unwrap(), &day);
        let mut kept = online.links.lock().unwrap();
        let mut links = links;
        for (key, link) in links.iter_mut() {
            if let Some(old) = kept.get(key) {
                for (entry, was) in link.entries.iter_mut().zip(old.entries.iter()) {
                    entry.claimed = was.claimed && was.file == entry.file;
                }
            }
            if key.starts_with(&day) {
                for entry in link.entries.iter_mut() {
                    let id = (entry.detail.map(|d| d.to_string()).unwrap_or_default() + "/" + &entry.ad_id.to_string(), link.break_time.clone());
                    entry.claimed |= reported.contains(&id);
                }
            }
        }
        *kept = links;
    }
    let (desktop_off, new_events) = engine.set_online_events(events);
    let mut status = online.status.lock().unwrap();
    if !new_events.is_empty() {
        status.new_at = Some(iso_now());
        status.new_events = new_events;
    }
    status.applied_for = Some(today);
    status.breaks = breaks;
    status.upcoming = upcoming;
    status.desktop_off += desktop_off;
}

/// Sends the proof of play waiting (oldest first); a row leaves once RadiQ Online accepts or rejects it.
pub fn send_plays(engine: &crate::player::Engine, config: &OnlineConfig) {
    let online = &engine.online;
    loop {
        let batch: Vec<Value> = online.outbox.lock().unwrap().iter().take(BATCH).cloned().collect();
        if batch.is_empty() {
            return;
        }
        let answer = match request(config, "POST", "played/ads", Some(&json!({"plays": batch})), 60) {
            Ok((200..=299, body)) => serde_json::from_str::<Value>(&body).unwrap_or(Value::Null),
            Ok((code, _)) => {
                set_error(engine, Some(format!("RadiQ Online refused the proof of play ({code})")), Some(true));
                return;
            }
            Err(e) => {
                set_error(engine, Some(e), Some(false));
                return;
            }
        };
        let mut done: std::collections::HashSet<String> = answer["accepted"].as_array().into_iter().flatten().filter_map(|u| u.as_str().map(String::from)).collect();
        let accepted = done.clone();
        let mut refused = HashMap::new();
        for r in answer["rejected"].as_array().into_iter().flatten() {
            if let Some(uuid) = r["uuid"].as_str() {
                engine.log(&format!("RadiQ Online refused a play ({uuid}): {}", text(&r["error"])));
                done.insert(uuid.to_string());
                refused.insert(uuid.to_string(), text(&r["error"]));
            }
        }
        online.mark_today(&accepted, &refused);
        let mut outbox = online.outbox.lock().unwrap();
        let before = outbox.len();
        outbox.retain(|row| !row["uuid"].as_str().is_some_and(|u| done.contains(u)));
        let sent = before - outbox.len();
        online.save_outbox(&outbox);
        drop(outbox);
        if sent == 0 {
            return; // answered for none: sending again now would get the same answer
        }
        online.status.lock().unwrap().last_sent = Some(iso_now());
        set_error(engine, None, Some(true));
    }
}

/// This PC and its player, for RadiQ Online's support view (like RadiQ Desktop's report).
pub fn post_status(engine: &crate::player::Engine, config: &OnlineConfig) {
    let online = &engine.online;
    let (recordings, last_sync) = {
        let stored = online.stored.lock().unwrap();
        let recordings: Vec<Value> = stored
            .ads
            .values()
            .filter_map(|a| {
                let path = a.studio_path.as_ref()?;
                let found = Path::new(path).is_file();
                let seconds = found.then(|| crate::deck::read_tags(path).ok().and_then(|(_, s)| s)).flatten().map(|s| s.round() as u64);
                Some(json!({"ad_id": a.id, "path": path, "found": found, "seconds": seconds}))
            })
            .collect();
        (recordings, stored.last_sync.clone())
    };
    let body = json!({
        "device": device(),
        "app_version": format!("RadiQ Player {}", crate::player::VERSION),
        "os": std::env::consts::OS,
        "player": {"name": "radiqplayer", "version": crate::player::VERSION, "connected": true},
        "last_ad_sync": last_sync,
        "last_backup": crate::backup::last(&engine.config.lock().unwrap().backup.clone(), &engine.data_dir),
        "plays_waiting": online.outbox.lock().unwrap().len(),
        "send_play_logs": true,
        "recordings": recordings,
    });
    match request(config, "POST", "desktop/status", Some(&body), 30) {
        Ok((200..=299, _)) => {}
        Ok((401 | 403, _)) => set_error(engine, Some("RadiQ Online refused the API key".into()), Some(true)),
        Ok(_) | Err(_) => {} // the sync says what's wrong
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn web_url_encodes_spaces_once() {
        assert_eq!(web_url("https://s3.example.com/ads/1742627232_DSTV - Bampa 2.mp3"), "https://s3.example.com/ads/1742627232_DSTV%20-%20Bampa%202.mp3");
        assert_eq!(web_url("https://x/a%20b.mp3?x=1&y=2"), "https://x/a%20b.mp3?x=1&y=2", "already encoded: as it is");
        assert_eq!(web_url("https://x/Fundi  VETA \"ñ\".mp3"), "https://x/Fundi%20%20VETA%20%22%C3%B1%22.mp3");
    }

    #[test]
    fn earlier_days_plays_dont_claim_todays_breaks() {
        // an engine running since Saturday: Saturday's 12:00 break and 10:30 mention still in the list on Monday
        let row = |at: &str, detail: u64, ad: u64, time: &str| json!({"played_at": at, "transaction_detail_id": detail, "ad_id": ad, "break_time": time});
        let mut rows = vec![
            row("2026-11-21T12:00:00.000+03:00", 375, 27, "12:00"),
            row("2026-11-21T12:05:56.000+03:00", 372, 28, "10:30"),
            row("2026-11-23T09:00:00.000+03:00", 375, 27, "09:00"),
        ];
        let reported = reported_on(&mut rows, "2026-11-23");
        assert_eq!(reported.len(), 1);
        assert!(reported.contains(&("375/27".to_string(), "09:00".to_string())));
        assert!(!reported.contains(&("375/27".to_string(), "12:00".to_string())), "Saturday's 12:00 isn't Monday's");
        assert!(!reported.contains(&("372/28".to_string(), "10:30".to_string())), "nor its mention");
        assert_eq!(rows.len(), 1, "the earlier day's rows leave the list");
    }

    #[test]
    fn breaks_become_events() {
        let mut stored = Stored::default();
        let file = |n: &str| Some(format!("C:/ads/{n}.mp3"));
        stored.ads.insert(1, Ad { id: 1, title: "Soda".into(), category: "jingle".into(), file: file("soda"), ..Default::default() });
        stored.ads.insert(2, Ad { id: 2, title: "Bank".into(), category: "jingle".into(), file: file("bank"), ..Default::default() });
        stored.ads.insert(3, Ad { id: 3, title: "Not here".into(), category: "jingle".into(), ..Default::default() });
        stored.ads.insert(4, Ad { id: 4, title: "Show".into(), category: "program".into(), file: file("show"), ..Default::default() });
        stored.ads.insert(5, Ad { id: 5, title: "Read me".into(), category: "mention".into(), file: Some("C:/ads/m.pdf".into()), ..Default::default() });
        let today = NaiveDate::from_ymd_opt(2026, 11, 17).unwrap();
        stored.blocks = vec![
            json!({"id": 7, "day": "Tue", "date": "2026-11-17", "time": "09:30", "events": [
                {"ad_id": 2, "transaction_detail_id": 21}, {"ad_id": "1", "transaction_detail_id": 11}, {"ad_id": 3},
                {"ad_id": 5}, {"ad_id": 4, "start_time": "09:31:00"}]}),
            json!({"id": 8, "day": "Wed", "date": "2026-11-18", "time": "10:00:00", "events": [{"ad_id": 1}]}),
            json!({"id": 9, "day": "Thu", "date": "2026-11-19", "time": "10:00", "events": [{"ad_id": 1}]}),
        ];
        let (events, links, breaks) = desired(&stored, today, true);
        assert_eq!(breaks, [1, 1]);
        assert_eq!(events.len(), 4, "{events:?}");
        let mention = events.iter().find(|e| e.category.as_deref() == Some("mention")).unwrap();
        assert_eq!((mention.name.as_str(), mention.time.as_str(), mention.titles.clone()), ("Mention: Read me", "09:30:00", Some(vec!["Read me".to_string()])));
        let first = events.iter().find(|e| e.category.as_deref() == Some("jingle")).unwrap();
        assert_eq!((first.name.as_str(), first.time.as_str(), first.days.clone()), ("Ad break 09:30", "09:30:00", vec![2]));
        assert_eq!(first.files, vec!["C:/ads/bank.mp3".to_string(), "C:/ads/soda.mp3".to_string()], "in the break's order; one not downloaded left out");
        assert_eq!((first.start_date.as_deref(), first.end_date.as_deref(), first.source.as_deref()), (Some("2026-11-17"), Some("2026-11-17"), Some(SOURCE)));
        let program = events.iter().find(|e| e.category.as_deref() == Some("program")).unwrap();
        assert_eq!((program.time.as_str(), program.files.clone()), ("09:31:00", vec!["C:/ads/show.mp3".to_string()]));
        let link = &links[first.key.as_ref().unwrap()];
        assert_eq!((link.break_time.as_str(), link.entries[0].detail, link.entries[1].ad_id), ("09:30", Some(21), 1));
        assert_eq!(events.last().unwrap().days, vec![3]);
    }

    #[test]
    fn program_on_air() {
        let p = |id, days: &[&str], start: &str, end: &str| Program { id, name: format!("p{id}"), days: days.iter().map(|d| d.to_string()).collect(), start: start.into(), end: end.into(), ..Default::default() };
        let programs = vec![p(1, &["monday", "tuesday"], "06:00", "10:00"), p(2, &["monday"], "08:00", "08:15"), p(3, &["monday"], "23:00", "02:00")];
        let at = |d: u32, t: &str| NaiveDate::from_ymd_opt(2026, 11, d).unwrap().and_time(crate::schedule::parse_time(t).unwrap());
        // 2026-11-16 is a Monday
        assert_eq!(on_air(&programs, at(16, "07:00")).map(|p| p.id), Some(1));
        assert_eq!(on_air(&programs, at(16, "08:05")).map(|p| p.id), Some(2), "the shortest wins");
        assert_eq!(on_air(&programs, at(16, "10:00")).map(|p| p.id), None, "the end is not in it");
        assert_eq!(on_air(&programs, at(16, "23:30")).map(|p| p.id), Some(3));
        assert_eq!(on_air(&programs, at(17, "01:30")).map(|p| p.id), Some(3), "overnight: Monday's show on Tuesday morning");
        assert_eq!(on_air(&programs, at(17, "08:05")).map(|p| p.id), Some(1));
        // one time, weekdays and the weekend apart (a station's On Target and Safari Bonanza, 09:00-11:00)
        let weekdays = ["monday", "tuesday", "wednesday", "thursday", "friday"];
        let station = vec![p(2, &[&weekdays[..], &["sunday"]].concat(), "09:00", "11:00"), p(10, &["saturday"], "09:00", "11:00"),
                           p(8, &weekdays, "23:00", "01:00")];
        assert_eq!(on_air(&station, at(20, "09:30")).map(|p| p.id), Some(2), "Friday: the weekday program");
        assert_eq!(on_air(&station, at(21, "09:30")).map(|p| p.id), Some(10), "Saturday: the weekend one");
        assert_eq!(on_air(&station, at(22, "09:30")).map(|p| p.id), Some(2), "Sunday");
        assert_eq!(on_air(&station, at(21, "00:30")).map(|p| p.id), Some(8), "Friday night's program on Saturday at 00:30");
        assert_eq!(on_air(&station, at(22, "00:30")).map(|p| p.id), None, "not on Sunday at 00:30 (no Saturday night)");
        let from = Program::from_online(&json!({"id": 9, "name": "Breakfast", "code": "", "days": "Monday, friday,xyz", "start_time": "06:00:00",
            "end_time": "10:00", "presenters": [{"display_name": "Asha", "email": "a@x"}, {"display_name": "", "first_name": "Juma", "last_name": "Ali"}]})).unwrap();
        assert_eq!((from.days.clone(), from.presenters.clone(), from.code.clone()), (vec!["monday".to_string(), "friday".to_string()], vec!["Asha".to_string(), "Juma Ali".to_string()], None));
    }

    #[test]
    fn phone_calls_allowed() {
        let off = OnlineConfig::default();
        assert_eq!(phone(&off, "GET", "phone/status", "", None).0, 409, "not linked");
        let c = OnlineConfig { enabled: true, station: "st".into(), api_key: "k".into(), api_url: "http://127.0.0.1:1/api".into(), ..Default::default() };
        assert_eq!(phone(&c, "GET", "phone/pair", "", None).0, 404, "the phone's own calls aren't the station's");
        assert_eq!(phone(&c, "DELETE", "phone/devices/../x", "", None).0, 404);
        assert_eq!(phone(&c, "POST", "ads/desktop_api", "", None).0, 404);
        assert_eq!(phone(&c, "DELETE", "phone/devices/ab-12", "", None).0, 502, "allowed: nothing listens there");
        assert_eq!(pairing_link(&c, "AB12-CD34"), "radiqphone://pair?api=http%3A%2F%2F127.0.0.1%3A1%2Fapi&station=st&code=AB12-CD34");
    }

    #[test]
    fn names_and_checks() {
        assert_eq!(file_name("https://s3.x/ads/My%20Ad%2B1.mp3?sig=1").as_deref(), Some("My Ad_1.mp3"));
        assert_eq!(file_name("https://s3.x/").as_deref(), None);
        assert_eq!(clock_time("9:05").as_deref(), Some("09:05:00"));
        let mut c = OnlineConfig { enabled: true, station: "abc".into(), api_key: "k".into(), ..Default::default() };
        assert!(c.validate().is_ok());
        assert_eq!(c.url("ads/desktop_api"), "https://api.demo.radiq.io/api/abc/ads/desktop_api");
        c.station = "a/b".into();
        assert!(c.validate().is_err());
        c.station = "abc".into();
        c.api_key = String::new();
        assert!(c.validate().is_err());
    }
}
