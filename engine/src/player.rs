//! The control side: the playlist, crossfades, timed events and the play log. A control thread
//! looks at it every 10 ms; the API calls into it. It tells the mixer what to play and exactly
//! when (in frames), so the timing does not depend on how quickly this thread runs.

use std::collections::{HashMap, VecDeque};
use std::io::Write;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration as StdDuration, Instant};

use chrono::{Duration, Local, NaiveDateTime, TimeZone, Timelike};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::audio::{Clock, Cmd, DeckShared, Live, Mixer, Note, Voice, CHANNELS};
use crate::config::Config;
use crate::deck;
use crate::library::{self, Library};
use crate::loudness::{self, Loudness};
use crate::music::{self, Candidate, Recent, Setup};
use crate::plans;
use crate::preview::Preview;
use crate::schedule::{self, expand, sounds, Event};

pub const VERSION: &str = env!("CARGO_PKG_VERSION");
/// Decks are opened this far ahead of their start so their decoder has filled some audio.
const LEAD_SECONDS: f64 = 0.15;
/// A hard event fades out what was playing over this long, ending as it starts.
const HARD_FADE_SECONDS: f64 = 0.5;

/// Seconds as m:ss.s (for the log).
fn minutes_seconds(seconds: f64) -> String {
    let s = seconds.max(0.0);
    format!("{}:{:04.1}", (s / 60.0).floor() as u64, s % 60.0)
}
/// A song a break cut carries on this much before where it was cut, faded in over `RESUME_FADE_SECONDS`; not when
/// less than `RESUME_LEFT_SECONDS` of it was left (the next song instead); from its start when cut in its first seconds.
const RESUME_BACK_SECONDS: f64 = 2.0;
const RESUME_FADE_SECONDS: f64 = 1.5;
const RESUME_LEFT_SECONDS: f64 = 30.0;
/// Stop and Next fade out over this long.
const QUICK_FADE_SECONDS: f64 = 0.3;
/// A soft event this close after the moment the next item would start plays instead of it.
const SOFT_EARLY_SECONDS: f64 = 1.0;
/// The next deck is opened this long before a mix point (its decoder fills ahead meanwhile).
const MIX_PREPARE_SECONDS: f64 = 3.0;
/// A song with a quiet intro starts at most this much sooner (the setting's range), and only when its
/// intro is at least this long.
const INTRO_OVERLAP_MAX: f64 = 8.0;
const INTRO_MIN_SECONDS: f64 = 0.5;
/// A jingle button starts this long after it is pressed (time to decode its first audio).
const CART_LEAD_SECONDS: f64 = 0.1;
/// Jingles that can play at once.
const MAX_CARTS_PLAYING: usize = 6;

/// A jingle button.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Cart {
    /// 1-48: its place on its group's wall.
    pub button: u32,
    pub name: String,
    pub file: String,
    /// e.g. "#2563eb", for the window.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub color: Option<String>,
    /// Its own volume, dB (-30 to +10), on top of the jingles' volume and the loudness correction.
    #[serde(default, skip_serializing_if = "is_zero")]
    pub volume_db: f64,
    /// How far the music dips while it plays (dB, -40 to 0); unset: the jingles' dip.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub duck_db: Option<f64>,
    /// Plays again and again (without a gap) until it is stopped.
    #[serde(default, rename = "loop", skip_serializing_if = "std::ops::Not::not")]
    pub looping: bool,
}

fn is_zero(value: &f64) -> bool {
    *value == 0.0
}

/// A page of jingle buttons: "Radio jingles", a program's own...
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CartGroup {
    pub name: String,
    #[serde(default)]
    pub carts: Vec<Cart>,
    /// This group's jingles' volume (dB, -30 to +10); unset: `Carts::volume_db`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub volume_db: Option<f64>,
    /// How far the music dips under this group's jingles (dB, -40 to 0); unset: `Carts::duck_db`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub duck_db: Option<f64>,
    /// The RadiQ Online program it is for (its id): the window shows it while that program is on air.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub program: Option<u64>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Carts {
    /// How far the music dips while a jingle plays, in dB (0 = not at all).
    #[serde(default = "default_duck_db")]
    pub duck_db: f64,
    /// The volume of all jingles, dB (-30 to +10).
    #[serde(default)]
    pub volume_db: f64,
    #[serde(default)]
    pub groups: Vec<CartGroup>,
    /// Before groups: the buttons, now the first group's (read, and accepted from the API).
    #[serde(default, skip_serializing)]
    pub carts: Vec<Cart>,
}

/// Groups of jingle buttons at most.
const MAX_CART_GROUPS: usize = 20;

fn default_duck_db() -> f64 {
    -8.0
}

impl Default for Carts {
    fn default() -> Self {
        Carts { duck_db: default_duck_db(), volume_db: 0.0, groups: Vec::new(), carts: Vec::new() }.normalized()
    }
}

impl Carts {
    /// Buttons given the old way (`carts`, without groups) become the first group's; there is always one.
    pub fn normalized(mut self) -> Self {
        if !self.carts.is_empty() || self.groups.is_empty() {
            let carts = std::mem::take(&mut self.carts);
            if self.groups.is_empty() {
                self.groups.push(CartGroup { name: "Radio jingles".into(), carts, volume_db: None, duck_db: None, program: None });
            } else {
                self.groups[0].carts = carts;
            }
        }
        for (i, group) in self.groups.iter_mut().enumerate() {
            if group.name.trim().is_empty() {
                group.name = format!("Group {}", i + 1);
            }
            group.carts.sort_by_key(|c| c.button);
        }
        self
    }

    fn validate(&self) -> Result<(), String> {
        if !(-40.0..=0.0).contains(&self.duck_db) {
            return Err("duck_db is -40 to 0".into());
        }
        if !(-30.0..=10.0).contains(&self.volume_db) {
            return Err("volume_db is -30 to 10".into());
        }
        if self.groups.len() > MAX_CART_GROUPS {
            return Err(format!("{MAX_CART_GROUPS} groups at most"));
        }
        for group in &self.groups {
            if group.volume_db.is_some_and(|v| !(-30.0..=10.0).contains(&v)) {
                return Err(format!("{}: volume_db is -30 to 10", group.name));
            }
            if group.duck_db.is_some_and(|d| !(-40.0..=0.0).contains(&d)) {
                return Err(format!("{}: duck_db is -40 to 0", group.name));
            }
            let mut seen = std::collections::HashSet::new();
            for cart in &group.carts {
                let at = format!("button {} of {}", cart.button, group.name);
                if !(1..=48).contains(&cart.button) {
                    return Err("buttons are 1 to 48".into());
                }
                if !seen.insert(cart.button) {
                    return Err(format!("{at} is set twice"));
                }
                if cart.file.trim().is_empty() {
                    return Err(format!("{at} has no file"));
                }
                if !(-30.0..=10.0).contains(&cart.volume_db) {
                    return Err(format!("{at}: volume_db is -30 to 10"));
                }
                if cart.duck_db.is_some_and(|d| !(-40.0..=0.0).contains(&d)) {
                    return Err(format!("{at}: duck_db is -40 to 0"));
                }
            }
        }
        Ok(())
    }

    /// A group's (1 = the first) jingle volume and music dip, dB: its own, else the shared ones.
    fn levels(&self, group: u32) -> (f64, f64) {
        let own = self.groups.get((group as usize).saturating_sub(1));
        (own.and_then(|g| g.volume_db).unwrap_or(self.volume_db), own.and_then(|g| g.duck_db).unwrap_or(self.duck_db))
    }

    fn find(&self, group: u32, button: u32) -> Option<&Cart> {
        self.groups.get((group as usize).checked_sub(1)?)?.carts.iter().find(|c| c.button == button)
    }

    fn label(&self, group: u32, button: u32) -> String {
        match self.groups.get((group as usize).saturating_sub(1)) {
            Some(g) if group > 1 => format!("Jingle button {button} ({})", g.name),
            _ => format!("Jingle button {button}"),
        }
    }

    fn duck_level(&self) -> f32 {
        10f32.powf(self.duck_db as f32 / 20.0)
    }
}

/// The mic/line input (see Config::input).
struct InputSide {
    shared: Arc<crate::input::LiveShared>,
    running: Option<crate::input::Running>,
    error: Option<String>,
    /// The recording ring's reading end (taken by the recorder while it records).
    record: Option<rtrb::Consumer<f32>>,
    recorder: Option<Recorder>,
}

/// The headphones output and a voice track recorded with the songs around it.
#[derive(Default)]
struct PreviewSide {
    out: Option<Preview>,
    /// The device setting it was opened for.
    opened_for: Option<String>,
    error: Option<String>,
    /// The song before plays; the recording starts when it gets to `Talk::at`.
    talk: Option<Talk>,
    /// The song after, played on POST /api/voicetracks/next.
    after: Option<String>,
    /// When the recording and the song after started.
    rec_started: Option<Instant>,
    next_started: Option<Instant>,
    /// Hearing a voice track in its place (POST /api/voicetracks/listen).
    rehearsal: Option<Rehearsal>,
}

/// A voice track heard between its songs on the headphones, as it will go on air: the song before's end
/// (BEFORE), the voice track (AFTER) from `overlap_before` before that song ends, then the song after's start
/// (BEFORE again) from `overlap_after` before the voice track ends.
struct Rehearsal {
    voice: String,
    after: Option<String>,
    overlap_after: f64,
    /// How long the song after is heard.
    after_seconds: f64,
    stage: Stage,
}

enum Stage {
    /// The song before plays; the voice track starts when it gets to `at` seconds (or by `deadline`).
    Before { at: f64, deadline: Instant },
    /// The voice track plays; `estimate` its length until its decoder knows it.
    Voice { deck: Arc<DeckShared>, estimate: f64, rate: f64 },
    /// The song after plays (since then: the headphones take a moment to start it).
    After(Instant),
}

struct Talk {
    /// Seconds into the song before's preview.
    at: f64,
    name: String,
    /// It starts by then even if the song didn't play.
    deadline: Instant,
}

/// A voice track being recorded.
struct Recorder {
    path: std::path::PathBuf,
    stop: Arc<AtomicBool>,
    thread: std::thread::JoinHandle<(rtrb::Consumer<f32>, Result<u64, String>)>,
}

/// The dead-air watch (see Config::silence_alert).
#[derive(Default)]
struct SilenceWatch {
    watching: bool,
    /// Silence is counted from here at the earliest (when playing started, or the card came back).
    from: u64,
    /// The alarm: since when it has been silent.
    since: Option<u64>,
    acted: u64,
    /// The music clocks stopped the music (not Stop): still watched (`SilenceAlert::when_clocks_stop`).
    clocks_stopped: bool,
}

/// A jingle on air (or, looping, its next round scheduled).
struct CartPlaying {
    deck: Arc<DeckShared>,
    group: u32,
    button: u32,
    file: String,
    title: String,
    /// Looping: what its next round opens with, until the next round is scheduled (then None).
    again: Option<Cart>,
    /// Stopped by hand: fading out, not played again.
    stopping: bool,
    /// The volume (dB: the jingles' and its own) it was opened with: a change while it plays turns it
    /// by the difference.
    opened_db: f64,
}

/// Events are prepared this long before their time (hard ones are then placed to the frame).
const PREPARE_SECONDS: i64 = 3;
/// An event whose time passed less than this ago (e.g. the engine was busy starting) still runs.
const LATE_GRACE_SECONDS: i64 = 5;
/// A RadiQ Online break or program that comes with a sync after its time (booked a few minutes before it, and the
/// sync is every few minutes) is still played, at once, if it is no later than this; later it counts as missed.
const ARRIVED_LATE_SECONDS: i64 = 5 * 60;
const PLAYED_KEPT: usize = 2000;
/// Streaming servers at once.
const MAX_STREAMS: usize = 4;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct QueueItem {
    /// A voice track (see VoiceTrack).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub voice: Option<VoiceTrack>,
    pub id: u64,
    pub file: String,
    pub title: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub event_id: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub event_name: Option<String>,
    /// The music category it was picked from (music scheduling).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub category: Option<String>,
    /// Picked by the music scheduler (not added by hand).
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub auto: bool,
    /// A song a break cut, carrying on after it: where in the file it starts again (seconds), faded in.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub resume: Option<f64>,
}

/// How a voice track sits between two songs.
#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq)]
pub struct VoiceTrack {
    /// It starts this long before the song before it ends (which goes on under it, dipped).
    #[serde(default = "default_overlap_before")]
    pub overlap_before: f64,
    /// The song after it starts this long before it ends.
    #[serde(default)]
    pub overlap_after: f64,
}

fn default_overlap_before() -> f64 {
    2.0
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Played {
    pub file: String,
    pub title: String,
    /// When it started on air, local time to the millisecond.
    pub start_time: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub event_id: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub event_name: Option<String>,
    /// The music category it was picked from (music scheduling).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub category: Option<String>,
    /// Carried on after a break that cut it: from this far into the song (seconds).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub resumed: Option<f64>,
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum PlayState {
    Stopped,
    Playing,
    Paused,
}

/// A script dip lifts by itself after this, if nothing lifts it before (the window closed or gone).
const SCRIPT_DIP_MAX: StdDuration = StdDuration::from_secs(15 * 60);

struct Active {
    deck: Arc<DeckShared>,
    item: QueueItem,
    /// The frame it was asked to start at.
    at: u64,
    /// Fading out or stopped: no longer what is on air.
    outgoing: bool,
    /// The next item has been scheduled after it.
    followed: bool,
    /// Where the next item starts over it (frames in the file at the engine's rate): its mix point,
    /// set by hand or found at the start of its fade-out.
    mix: Option<u64>,
}

struct State {
    play: PlayState,
    queue: VecDeque<QueueItem>,
    active: Vec<Active>,
    events: Vec<Event>,
    /// Each event's last occurrence that ran.
    fired: HashMap<u64, NaiveDateTime>,
    /// RadiQ Online events that came after their time (`set_online_events`), played at once by `run_schedule`.
    arrived_late: Vec<(u64, NaiveDateTime)>,
    played: VecDeque<Played>,
    next_id: u64,
    last_error: Option<String>,
    cmds: rtrb::Producer<Cmd>,
    notes: rtrb::Consumer<Note>,
    /// The play state last written to state.json.
    saved_play: Option<PlayState>,
    /// `Clock::paused_frames` when last seen: what was paused since moves the items waiting to start.
    paused_seen: u64,
    /// Repeat track: the copy of the song on air put first in the queue (its id; kept after it
    /// starts, harmless then), and the deck it was put there for (once per deck).
    repeat_copy: Option<u64>,
    repeated_deck: Option<u64>,
    /// This PC's output muted (the volume kept; the stream goes on). Not kept after a restart.
    muted: bool,
    /// Music scheduling: the hour being filled and the next slot of its clock.
    music_hour: Option<NaiveDateTime>,
    /// With the music started and stopped by the clocks: whether it was due at the last tick (None: off).
    music_due: Option<bool>,
    music_slot: usize,
    carts_playing: Vec<CartPlaying>,
    silence: SilenceWatch,
    stream_watch: StreamWatch,
    /// The queue was changed by hand since the last tick (see `refit`).
    edited: bool,
    /// Songs taken out of the queue by hand, and when: the scheduler leaves them out for a while.
    removed: VecDeque<(String, NaiveDateTime)>,
    /// Planned hours (voice tracking ahead).
    plans: plans::Plans,
    /// Scripts to read on air (screen events: a mention's PDF...), newest last; the window shows each at its time.
    scripts: VecDeque<Value>,
    /// The music dipped while a script is read (dB), and when it comes back up by itself if nothing lifts it.
    script_dip: Option<(f64, Instant)>,
    /// The check before each break (`check_breaks`): the problems found in what comes in the next minutes.
    break_checks: Vec<Value>,
    /// A break is being recorded (`watch_aircheck`); when old recordings were last deleted.
    recording_break: bool,
    /// The events in the break being recorded (another one joining it is named too).
    recording_events: Vec<u64>,
    recordings_pruned: Option<Instant>,
    /// The show being recorded now (`watch_shows`).
    show: Option<ShowNow>,
}

/// A program recording under way: which airing (`key`: its name and start), and how to close its input.
struct ShowNow {
    /// The airing (name and start); `part` the part of it now (`ShowConfig::split_minutes`).
    key: String,
    part: i64,
    name: String,
    since: String,
    /// When it ends (its start + its length).
    until: String,
    /// Ends the input's thread (an input recorded instead of the player's sound).
    stop: Option<std::sync::mpsc::Sender<()>>,
}

/// What the music scheduler picks with (`Engine::picker`, `Engine::pick`).
struct Picker {
    setup: Setup,
    /// RadiQ's events: the timeline goes through them and they are targets.
    events: Vec<(NaiveDateTime, bool, f64)>,
    /// What played and is coming, for the separation rules.
    recent: Vec<Recent>,
    /// The tempo of the music before, in order, for the tempo rule...
    tempos: Vec<Option<crate::songs::Tempo>>,
    /// ...and its mood (`music::mood_key`), for the mood rule.
    moods: Vec<Option<u64>>,
    fillers: Vec<library::Track>,
}

/// The public stream's watch (see SilenceAlert::listen_url).
#[derive(Default)]
struct StreamWatch {
    /// Watching since (playing, with a stream to listen to).
    from: Option<Instant>,
    /// The alarm: when it was raised, and how long it had been quiet then.
    alarm: Option<(Instant, StdDuration)>,
}

pub struct Engine {
    pub clock: Arc<Clock>,
    pub data_dir: PathBuf,
    pub output_name: Mutex<String>,
    /// The sound card is gone: nothing plays (and nothing is logged as played) until it is back.
    pub output_lost: AtomicBool,
    /// A loss of the sound card asked for by a test (--debug), in seconds.
    pub simulated_loss: Mutex<Option<f64>>,
    /// It was playing when it last stopped (state.json, read at start).
    was_playing: bool,
    pub config: Mutex<Config>,
    /// The output and its delay as the engine started with them (they change only at a restart).
    started_output: (Option<String>, f64),
    /// The API's address as the engine started with it (a new one applies at the next start).
    started_listen: String,
    /// RadiQ Desktop's last request (its adapter sends `X-RadiQ-Client`): when, from where, refused or not.
    pub radiq_contact: Mutex<Option<RadiqContact>>,
    pub library: Arc<Library>,
    pub loudness: Arc<Loudness>,
    /// RadiQ Online, linked directly (online.rs).
    pub online: crate::online::Online,
    pub music: Mutex<Setup>,
    carts: Mutex<Carts>,
    /// Mic 1 (voice tracks are recorded from it)...
    input: Mutex<InputSide>,
    /// ...and mics 2 to 4.
    more_inputs: [Mutex<InputSide>; crate::audio::MAX_INPUTS - 1],
    /// Each streaming server's state (as many as are set up) and the threads of those turned on.
    stream_shared: Mutex<Vec<Arc<crate::stream::StreamShared>>>,
    streamers: Mutex<Vec<crate::stream::Streamer>>,
    /// The break recorder's messages (`aircheck::run`), once it runs.
    aircheck: Mutex<Option<std::sync::mpsc::Sender<crate::aircheck::Msg>>>,
    /// Why a program recording isn't from its input (it couldn't be opened), for the window.
    show_note: Arc<Mutex<Option<String>>>,
    /// Listening to the station's public stream: the address, the threshold and the listener.
    listener: Mutex<Option<(String, f64, Arc<crate::alerts::Listening>)>>,
    /// The title on air, for the streams (a server that connects later gets it too).
    on_air_title: Mutex<Option<String>>,
    /// How fast the wall clock runs against the steady clock the sound card is timed by.
    wall: Mutex<WallRate>,
    /// Cue points set by hand.
    pub cues: crate::cues::Cues,
    /// Rotation and tempo set by hand, for music scheduling.
    pub songs: crate::songs::Songs,
    /// Lengths of files outside the library (read once), in seconds.
    lengths: Mutex<HashMap<String, f64>>,
    preview: Mutex<PreviewSide>,
    state: Mutex<State>,
}

/// "127.0.0.1:9310" -> ("127.0.0.1", 9310); no port: 9310.
pub fn split_listen(listen: &str) -> (String, u16) {
    match listen.rsplit_once(':') {
        Some((host, port)) => (host.to_string(), port.parse().unwrap_or(9310)),
        None => (listen.to_string(), 9310),
    }
}

/// RadiQ Desktop's last request to the API (Options › RadiQ connection shows it).
#[derive(Clone)]
pub struct RadiqContact {
    pub at: chrono::DateTime<Local>,
    pub from: String,
    /// Refused: a wrong or missing password.
    pub refused: bool,
}

/// The wall clock's rate against `Instant`. They differ while the system corrects its time (NTP
/// slews the wall clock by up to ~0.05%; macOS more): an event aimed 3 s ahead with the clocks as
/// they are now would be a few milliseconds off the wall clock when it plays. Measured over the last
/// ~10 s; a jump of the wall clock (the time set by hand) starts the measure again.
struct WallRate {
    samples: VecDeque<(Instant, chrono::DateTime<Local>)>,
    rate: f64,
}

impl WallRate {
    const EVERY: StdDuration = StdDuration::from_millis(500);
    const SPAN: StdDuration = StdDuration::from_secs(10);
    /// More than this far from 1 is not a slew but a jump.
    const MAX_OFF: f64 = 0.002;

    fn new() -> Self {
        WallRate { samples: VecDeque::new(), rate: 1.0 }
    }

    fn sample(&mut self, now: Instant, wall: chrono::DateTime<Local>) {
        if self.samples.back().is_some_and(|(at, _)| now.duration_since(*at) < Self::EVERY) {
            return;
        }
        if let Some((at, w)) = self.samples.back() {
            let steady = now.duration_since(*at).as_secs_f64();
            let walled = (wall - *w).num_nanoseconds().unwrap_or(0) as f64 / 1e9;
            if steady <= 0.0 || (walled / steady - 1.0).abs() > Self::MAX_OFF * 10.0 {
                // the wall clock jumped: measure again from here
                self.samples.clear();
                self.rate = 1.0;
            }
        }
        self.samples.push_back((now, wall));
        while self.samples.len() > 2 && now.duration_since(self.samples[1].0) >= Self::SPAN {
            self.samples.pop_front();
        }
        let (at, w) = self.samples[0];
        let steady = now.duration_since(at).as_secs_f64();
        if steady >= 2.0 {
            let walled = (wall - w).num_nanoseconds().unwrap_or(0) as f64 / 1e9;
            let rate = walled / steady;
            self.rate = if (rate - 1.0).abs() <= Self::MAX_OFF { rate } else { 1.0 };
        }
    }
}

pub type ApiResult = Result<Value, (u16, String)>;

fn bad(message: impl Into<String>) -> (u16, String) {
    (400, message.into())
}

impl Engine {
    pub fn new(clock: Arc<Clock>, cmds: rtrb::Producer<Cmd>, notes: rtrb::Consumer<Note>, data_dir: PathBuf, config: Config, output_name: String) -> Arc<Engine> {
        let events: Vec<Event> = std::fs::read_to_string(data_dir.join("events.json")).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
        let queue: VecDeque<QueueItem> = std::fs::read_to_string(data_dir.join("queue.json")).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
        let next_id = events.iter().map(|e| e.id).chain(queue.iter().map(|q| q.id)).max().unwrap_or(0) + 1;
        let played = read_played(&data_dir);
        let was_playing = std::fs::read_to_string(data_dir.join("state.json"))
            .ok()
            .and_then(|t| serde_json::from_str::<Value>(&t).ok())
            .and_then(|v| v["playing"].as_bool())
            .unwrap_or(false);
        let library = Library::load(&data_dir);
        let cues = crate::cues::Cues::load(&data_dir);
        let songs = crate::songs::Songs::load(&data_dir);
        let plans = plans::load(&data_dir);
        let log_dir = data_dir.clone();
        let loudness = Loudness::start(&data_dir, move |message| log_line(&log_dir, message));
        let music: Setup = std::fs::read_to_string(data_dir.join("music.json")).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
        let carts: Carts = std::fs::read_to_string(data_dir.join("carts.json")).ok().and_then(|t| serde_json::from_str::<Carts>(&t).ok())
            .map(Carts::normalized).unwrap_or_default();
        let duck = carts.duck_level();
        let side = |c: &crate::config::InputConfig| {
            let side = InputSide { shared: crate::input::LiveShared::new(c.gain_db, c.duck_db), running: None, error: None, record: None, recorder: None };
            side.shared.set_processing(c);
            side
        };
        let input = side(&config.input);
        let more_inputs = std::array::from_fn(|i| Mutex::new(side(&config.more_inputs.get(i).cloned().unwrap_or_default())));
        let started_output = (config.device.clone(), config.output_delay_ms);
        let started_listen = config.listen.clone();
        let engine = Arc::new(Engine {
            started_output,
            started_listen,
            radiq_contact: Mutex::new(None),
            stream_shared: Mutex::new(Vec::new()),
            streamers: Mutex::new(Vec::new()),
            aircheck: Mutex::new(None),
            show_note: Arc::new(Mutex::new(None)),
            listener: Mutex::new(None),
            on_air_title: Mutex::new(None),
            input: Mutex::new(input),
            more_inputs,
            carts: Mutex::new(carts),
            library,
            loudness,
            online: crate::online::Online::new(&data_dir),
            music: Mutex::new(music),
            clock,
            data_dir,
            output_name: Mutex::new(output_name),
            output_lost: AtomicBool::new(false),
            simulated_loss: Mutex::new(None),
            was_playing,
            config: Mutex::new(config),
            wall: Mutex::new(WallRate::new()),
            cues,
            songs,
            lengths: Mutex::new(HashMap::new()),
            preview: Mutex::new(PreviewSide::default()),
            state: Mutex::new(State {
                play: PlayState::Stopped,
                queue,
                active: Vec::new(),
                events,
                fired: HashMap::new(),
                arrived_late: Vec::new(),
                played,
                next_id,
                last_error: None,
                cmds,
                notes,
                saved_play: None,
                paused_seen: 0,
                repeat_copy: None,
                repeated_deck: None,
                muted: false,
                music_hour: None,
                music_due: None,
                music_slot: 0,
                carts_playing: Vec::new(),
                silence: SilenceWatch::default(),
                stream_watch: StreamWatch::default(),
                edited: false,
                removed: VecDeque::new(),
                plans,
                scripts: VecDeque::new(),
                script_dip: None,
                break_checks: Vec::new(),
                recording_break: false,
                recording_events: Vec::new(),
                recordings_pruned: None,
                show: None,
            }),
        });
        let volume = engine.config.lock().unwrap().volume;
        engine.send(&mut engine.lock(), Cmd::Master(volume as f32 / 100.0));
        engine.send(&mut engine.lock(), Cmd::Duck(duck));
        let limit = engine.config.lock().unwrap().limiter;
        engine.send(&mut engine.lock(), Cmd::Limit(limit));
        let preset = engine.processor_preset();
        engine.send(&mut engine.lock(), Cmd::Process(preset));
        engine.clock.set_silence_db(engine.config.lock().unwrap().silence_alert.threshold_db);
        // events whose time is already past when the engine starts don't run late
        {
            let mut st = engine.lock();
            let now = Local::now().naive_local();
            let past: Vec<(u64, NaiveDateTime)> = st
                .events
                .iter()
                .filter_map(|e| e.next_at_or_after(now - Duration::seconds(LATE_GRACE_SECONDS + 3600)).filter(|at| *at < now - Duration::seconds(LATE_GRACE_SECONDS)).map(|at| (e.id, at)))
                .collect();
            st.fired.extend(past);
        }
        engine
    }

    pub fn start(self: &Arc<Self>) {
        self.start_aircheck();
        // the input: started now, and again when it fails (every 2 s)
        self.start_input();
        self.start_stream();
        self.update_listener();
        let watcher = self.clone();
        let _ = std::thread::Builder::new().name("radiq-input-watch".into()).spawn(move || loop {
            std::thread::sleep(StdDuration::from_secs(2));
            for i in 0..crate::audio::MAX_INPUTS {
                let lost = {
                    let input = watcher.side(i).lock().unwrap();
                    input.shared.lost.load(Ordering::Acquire) || (input.running.is_none() && input.error.is_some())
                };
                if lost && watcher.input_config(i).is_some_and(|c| c.device.is_some()) {
                    watcher.start_input_if(i, true);
                }
            }
        });
        let engine = self.clone();
        std::thread::Builder::new()
            .name("radiq-control".into())
            .spawn(move || {
                let mut next = Instant::now();
                let mut awake = None;
                loop {
                    engine.tick();
                    let wanted = engine.config.lock().map(|c| c.keep_awake).unwrap_or(true);
                    if awake != Some(wanted) {
                        awake = Some(wanted);
                        keep_awake(wanted);
                        engine.log(if wanted { "this PC is kept awake (no standby, screen on) while the engine runs" } else { "Windows may let this PC sleep again" });
                    }
                    next += StdDuration::from_millis(10);
                    let now = Instant::now();
                    if next > now {
                        std::thread::sleep(next - now);
                    } else {
                        next = now;
                    }
                }
            })
            .expect("start the control thread");
    }

    /// The sound card stopped (or isn't there): from now nothing plays until `output_back`.
    pub fn output_gone(&self, why: &str) {
        if !self.output_lost.swap(true, Ordering::AcqRel) {
            let message = format!("sound output lost: {why}");
            self.log(&message);
            self.lock().last_error = Some(message);
        }
    }

    /// Before the mixer goes back on a sound card: what an event set aside while the card was gone
    /// is dropped (it never played), and the mixer jumps to now so the schedule stays on time.
    pub fn prepare_output(&self, mixer: &mut Mixer) {
        let mut st = self.lock();
        let mut i = 0;
        while i < st.active.len() {
            let a = &st.active[i];
            if a.outgoing && a.deck.started_at().is_none() {
                let a = st.active.remove(i);
                self.send(&mut st, Cmd::Stop { id: a.deck.id });
                a.deck.stop.store(true, Ordering::Release);
                self.log(&format!("not played (the sound card was gone): {}", a.item.title));
            } else {
                i += 1;
            }
        }
        mixer.resync();
    }

    pub fn take_simulated_loss(&self) -> Option<f64> {
        self.simulated_loss.lock().ok().and_then(|mut s| s.take())
    }

    /// The mixer is playing on `name` again.
    pub fn output_back(&self, name: &str) {
        *self.output_name.lock().unwrap() = name.to_string();
        if self.output_lost.swap(false, Ordering::AcqRel) {
            self.log(&format!("sound output back: {name}"));
            let mut st = self.lock();
            if st.last_error.as_deref().is_some_and(|e| e.starts_with("sound output lost")) {
                st.last_error = None;
            }
        }
    }

    fn lock(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn send(&self, st: &mut State, cmd: Cmd) {
        if st.cmds.push(cmd).is_err() {
            self.log("the mixer's command queue is full");
        }
    }

    pub fn log(&self, message: &str) {
        log_line(&self.data_dir, message);
    }

    /// The loudness correction for `file` (dB; 0 when it isn't measured yet or normalizing is off),
    /// and whether the limiter is on.
    fn gain_for(&self, file: &str) -> (f64, bool) {
        let (on, target, limit) = self.config.lock().map(|c| (c.normalize_loudness, c.loudness_target, c.limiter)).unwrap_or((false, 0.0, true));
        if !on {
            return (0.0, limit);
        }
        (self.loudness.get(file).map(|e| loudness::gain_db(e.lufs, e.peak, target, limit)).unwrap_or(0.0), limit)
    }

    /// How `file` is played: silence trimming, loudness, limiter and its cue points; and its mix point
    /// (seconds in the file): set by hand, or (`auto_mix`, a library song only) where its fade-out
    /// begins.
    fn how_to_open(&self, file: &str) -> (deck::Open, Option<f64>) {
        let (silence, auto_mix) = self
            .config
            .lock()
            .map(|c| (c.trim_silence.then(|| 10f32.powf(c.silence_db as f32 / 20.0)), c.auto_mix.then_some(c.auto_mix_db)))
            .unwrap_or((None, None));
        let (gain_db, limit) = self.gain_for(file);
        let cue = self.cues.get(file);
        let start = cue.cue_in.unwrap_or(0.0);
        let found = cue.mix.or_else(|| {
            let db = auto_mix?;
            self.library.track(file)?;
            let at = self.loudness.get(file)?.fade_at(db)?;
            (at > start + 1.0 && cue.cue_out.is_none_or(|out| at < out)).then_some(at)
        });
        // after parts cut out, the mix point comes that much sooner
        let mix = found.map(|m| m - cue.cut_before(m));
        let gain_db = gain_db + cue.gain_db.unwrap_or(0.0);
        let how = deck::Open {
            silence,
            gain: 10f32.powf(gain_db as f32 / 20.0),
            limit,
            cue_in: start,
            cue_out: cue.cue_out,
            seek: false,
            cuts: cue.cuts.iter().map(|c| (c[0], c[1])).collect(),
            envelope: cue.envelope.iter().map(|p| (p[0], p[1])).collect(),
        };
        (how, mix)
    }

    /// How much sooner `file` starts because its intro starts quietly (seconds; 0 for most): from
    /// where it starts on air (its cue in, its leading silence trimmed) until it has risen to
    /// `auto_mix_db` under its loudness, at most `intro_overlap`. Library songs only, as automatic mix
    /// points; less than half a second counts as none.
    fn intro_lead(&self, file: &str) -> f64 {
        let Ok((db, most, trim)) = self.config.lock().map(|c| (c.auto_mix_db, if c.auto_mix { c.intro_overlap } else { 0.0 }, c.trim_silence.then_some(c.silence_db))) else {
            return 0.0;
        };
        if most <= 0.0 || self.library.track(file).is_none() {
            return 0.0;
        }
        let Some(entry) = self.loudness.get(file) else { return 0.0 };
        let Some(rise) = entry.rise_at(db) else { return 0.0 };
        let cue = self.cues.get(file);
        let mut start = cue.cue_in.unwrap_or(0.0);
        if let Some(audible) = trim.and_then(|t| entry.audible_at(t)) {
            start = start.max(audible);
        }
        let lead = (rise - start) - (cue.cut_before(rise) - cue.cut_before(start));
        if lead < INTRO_MIN_SECONDS {
            return 0.0;
        }
        lead.min(most)
    }

    /// `intro_lead` for the item after one that plays `air` seconds before it starts: none around a
    /// voice track, and at most half of `air` (a short jingle isn't run over from its start).
    fn lead_after(&self, next: Option<&QueueItem>, this_voice: bool, air: f64) -> f64 {
        match next {
            Some(q) if q.voice.is_none() && q.resume.is_none() && !this_voice => self.intro_room(&q.file).min(air / 2.0).max(0.0),
            _ => 0.0,
        }
    }

    /// `intro_lead`, within what the song before allows: its end is known when its decoder gets
    /// there, a ring ahead, and the next must start after that (its crossfade included).
    fn intro_room(&self, file: &str) -> f64 {
        let crossfade = self.config.lock().map(|c| c.crossfade_seconds).unwrap_or(0.0);
        let room = (deck::RING_SECONDS as f64 - 2.0 - crossfade).max(0.0);
        self.intro_lead(file).min(room)
    }

    /// A song's seconds on air as the music scheduler counts them when fitting: from when it starts
    /// (sooner by its quiet intro) until the next starts.
    fn fit_seconds(&self, file: &str) -> f64 {
        let air = self.air_seconds(file);
        (air - self.intro_room(file).min(air / 2.0)).max(0.0)
    }

    /// Measures the files of the events and the queue (at start), first.
    pub fn measure_upcoming(&self) {
        let files: Vec<String> = {
            let st = self.lock();
            st.events.iter().flat_map(|e| sounds(&e.files)).chain(st.queue.iter().map(|q| q.file.clone())).collect()
        };
        self.loudness.request(&files, true);
    }

    fn crossfade_frames(&self) -> u64 {
        let seconds = self.config.lock().map(|c| c.crossfade_seconds).unwrap_or(0.0);
        let limit = deck::RING_SECONDS as f64 - 2.0;
        self.clock.frames(seconds.clamp(0.0, limit))
    }

    // --- time ---

    /// The engine frame that reaches the speakers at a local date and time.
    pub fn frame_of(&self, at: NaiveDateTime) -> u64 {
        let target = Local.from_local_datetime(&at).earliest().unwrap_or_else(Local::now);
        let rate = self.wall.lock().unwrap().rate;
        let now_wall = Local::now();
        let now = Instant::now();
        // wall seconds from now, in steady seconds
        let ahead = (target - now_wall).num_nanoseconds().unwrap_or(0) as f64 / 1e9 / rate;
        let instant = if ahead >= 0.0 {
            now + StdDuration::from_secs_f64(ahead)
        } else {
            now.checked_sub(StdDuration::from_secs_f64(-ahead)).unwrap_or(now)
        };
        self.clock.frame_at(instant)
    }

    /// The local time a frame reached (or reaches) the speakers.
    pub fn time_of(&self, frame: u64) -> chrono::DateTime<Local> {
        let instant = self.clock.instant_of(frame);
        let rate = self.wall.lock().unwrap().rate;
        let now = Instant::now();
        let now_wall = Local::now();
        let nanos = |d: StdDuration| Duration::nanoseconds((d.as_secs_f64() * rate * 1e9) as i64);
        if instant >= now {
            now_wall + nanos(instant - now)
        } else {
            now_wall - nanos(now - instant)
        }
    }

    fn new_id(st: &mut State) -> u64 {
        st.next_id += 1;
        st.next_id - 1
    }

    fn item(&self, st: &mut State, file: &str, event: Option<&Event>) -> QueueItem {
        QueueItem {
            id: Self::new_id(st),
            file: file.to_string(),
            title: self.library.display(file).unwrap_or_else(|| deck::title_of(file)),
            event_id: event.map(|e| e.id),
            event_name: event.map(|e| e.name.clone()),
            category: None,
            voice: None,
            auto: false,
            resume: None,
        }
    }

    // --- the control loop ---

    pub fn tick(&self) {
        self.wall.lock().unwrap().sample(Instant::now(), Local::now());
        self.watch_preview();
        let mut st = self.lock();
        self.drain_notes(&mut st);
        self.loop_carts(&mut st);
        self.watch_script_dip(&mut st);
        self.watch_aircheck(&mut st);
        self.watch_shows(&mut st);
        // a pause moved the mixer's waiting items later by as much (see Mixer::render): these too
        let paused = self.clock.paused_frames.load(Ordering::Acquire);
        let held = paused - st.paused_seen;
        st.paused_seen = paused;
        if held > 0 {
            for a in st.active.iter_mut().filter(|a| a.deck.started_at().is_none()) {
                a.at += held;
            }
        }
        self.run_schedule(&mut st);
        self.start_stop_music(&mut st);
        if st.play == PlayState::Playing {
            self.refit(&mut st);
            self.fill(&mut st);
            self.advance(&mut st);
        }
        self.watch_silence(&mut st);
        self.watch_stream(&mut st);
        if st.saved_play != Some(st.play) {
            st.saved_play = Some(st.play);
            let playing = st.play == PlayState::Playing;
            let _ = std::fs::write(self.data_dir.join("state.json"), json!({"playing": playing}).to_string());
        }
    }

    /// Scans the music folders in the background (at start, and when asked or the folders change).
    pub fn scan_library(self: &Arc<Self>) -> ApiResult {
        let folders = self.config.lock().map(|c| c.music_folders.clone()).unwrap_or_default();
        let engine = self.clone();
        let started = self.library.scan(folders, move |message, paths| {
            engine.log(message);
            engine.loudness.request(&paths, false);
        });
        Ok(json!({"scanning": true, "started": started}))
    }

    pub fn library_folders(&self) -> Value {
        json!(self.config.lock().map(|c| c.music_folders.clone()).unwrap_or_default())
    }

    pub fn set_library_folders(self: &Arc<Self>, folders: Vec<String>) -> ApiResult {
        let folders: Vec<String> = folders.into_iter().map(|f| f.trim().to_string()).filter(|f| !f.is_empty()).collect();
        {
            let mut config = self.config.lock().unwrap();
            config.music_folders = folders.clone();
            config.save(&self.data_dir);
        }
        self.log(&format!("music folders: {}", if folders.is_empty() { "none".to_string() } else { folders.join(", ") }));
        self.scan_library()?;
        Ok(json!({"folders": folders}))
    }

    /// At start: plays on if the engine was playing when it stopped (resume_on_start).
    pub fn resume_if_playing(&self) {
        if self.was_playing && self.config.lock().map(|c| c.resume_on_start).unwrap_or(false) {
            self.log("it was playing when it stopped: playing on");
            let _ = self.play();
        }
    }

    fn drain_notes(&self, st: &mut State) {
        let mut played = Vec::new();
        while let Ok(note) = st.notes.pop() {
            match note {
                Note::Started { id, frame } => {
                    if let Some(cart) = st.carts_playing.iter().find(|c| c.deck.id == id) {
                        if !cart.deck.failed.load(Ordering::Acquire) {
                            played.push(Played {
                                file: cart.file.clone(),
                                title: cart.title.clone(),
                                start_time: stamp(self.time_of(frame)),
                                event_id: None,
                                event_name: None,
                                category: Some(self.carts.lock().unwrap().label(cart.group, cart.button)),
                                resumed: None,
                            });
                        }
                        continue;
                    }
                    if let Some(active) = st.active.iter().find(|a| a.deck.id == id) {
                        if active.deck.failed.load(Ordering::Acquire) {
                            continue;
                        }
                        played.push(Played {
                            file: active.item.file.clone(),
                            title: active.item.title.clone(),
                            start_time: stamp(self.time_of(frame)),
                            event_id: active.item.event_id,
                            event_name: active.item.event_name.clone(),
                            category: active.item.category.clone(),
                            resumed: active.item.resume,
                        });
                    }
                }
                Note::Ended { id, .. } => {
                    if let Some(i) = st.carts_playing.iter().position(|c| c.deck.id == id) {
                        let cart = st.carts_playing.remove(i);
                        if cart.deck.failed.load(Ordering::Acquire) {
                            let error = format!("could not play {}", cart.file);
                            self.log(&error);
                            st.last_error = Some(error);
                        }
                        continue;
                    }
                    if let Some(i) = st.active.iter().position(|a| a.deck.id == id) {
                        let active = st.active.remove(i);
                        let short = active.deck.underruns.load(Ordering::Relaxed);
                        if short > 0 {
                            self.log(&format!("{}: {} frames not ready in time (started {:?}, consumed {}, pushed {})", active.item.title, short,
                                active.deck.started_at(), active.deck.consumed.load(Ordering::Relaxed), active.deck.pushed.load(Ordering::Relaxed)));
                        }
                        if active.deck.failed.load(Ordering::Acquire) {
                            let error = format!("could not play {}", active.item.file);
                            self.log(&error);
                            st.last_error = Some(error);
                        }
                    }
                }
                Note::Release(voice) => drop(voice), // its ring buffer is freed here, not on the audio thread
                Note::ReleaseLive(live) => drop(live),
                Note::ReleaseTaps(taps) => drop(taps),
            }
        }
        for play in played {
            self.log(&format!("on air: {} ({})", play.title, play.file));
            self.aircheck_item(st, &play);
            if st.show.is_some() {
                let title = self.online.ad_title(&play.file).unwrap_or_else(|| play.title.clone());
                self.tell_aircheck(crate::aircheck::Msg::ShowItem { title, file: play.file.clone(), start_time: play.start_time.clone() });
            }
            // a break from RadiQ Online: its proof of play
            if let Some(key) = play.event_id.and_then(|id| st.events.iter().find(|e| e.id == id))
                .filter(|e| e.source.as_deref() == Some(crate::online::SOURCE)).and_then(|e| e.key.clone()) {
                self.online.played(&key, &play.file, &play.start_time);
            }
            if !play.category.as_deref().is_some_and(|c| c.starts_with("Jingle button")) {
                *self.on_air_title.lock().unwrap() = Some(play.title.clone());
                for shared in self.stream_shared.lock().unwrap().iter() {
                    shared.set_title(&play.title);
                }
            }
            if let Ok(line) = serde_json::to_string(&play) {
                if let Ok(mut file) = std::fs::OpenOptions::new().create(true).append(true).open(self.data_dir.join("playlog.jsonl")) {
                    let _ = writeln!(file, "{line}");
                }
            }
            st.played.push_back(play);
            while st.played.len() > PLAYED_KEPT {
                st.played.pop_front();
            }
        }
    }

    /// Starts the next item when nothing is on air, and schedules the next song to the frame
    /// where the current one ends (minus the crossfade).
    fn advance(&self, st: &mut State) {
        let now = self.clock.now_frame();
        let lead = self.clock.frames(LEAD_SECONDS);
        let current = st.active.iter().rposition(|a| !a.outgoing);
        let Some(i) = current else {
            self.start_next(st, now + lead, 0);
            return;
        };
        if !st.active[i].followed {
            self.repeat_track(st, i);
        }
        if st.active[i].followed || st.queue.is_empty() {
            return;
        }
        let deck = st.active[i].deck.clone();
        let Some(start) = deck.started_at() else { return };
        // its mix point, as an engine frame (once the decoder knows where in the file it began)
        let mix_at = st.active[i].mix.zip(deck.first_frame()).map(|(mix, first)| start + mix.saturating_sub(first));
        let next_is_voice = st.queue.front().is_some_and(|q| q.voice.is_some()) || st.active[i].item.voice.is_some();
        let whole = Self::plays_whole(&st.active[i].item);
        if let Some(mix_at) = mix_at.filter(|_| !next_is_voice && !whole) {
            let fade = self.crossfade_frames().max(self.clock.frames(QUICK_FADE_SECONDS));
            // before the end (with its usual crossfade), and near enough to prepare the next deck
            let before_end = deck.final_length().is_none_or(|length| mix_at + self.crossfade_frames().min(length / 2) < start + length);
            if before_end {
                // a next song with a quiet intro starts sooner, to have risen as this one fades
                let air = self.clock.seconds(mix_at.saturating_sub(start));
                let intro = self.clock.frames(self.lead_after(st.queue.front(), st.active[i].item.voice.is_some(), air));
                if mix_at.saturating_sub(intro) > now + self.clock.frames(MIX_PREPARE_SECONDS) {
                    return;
                }
                let at = mix_at.max(now + lead);
                self.send(st, Cmd::Fade { id: deck.id, at, frames: fade as u32, to: 0.0, stop: true });
                let at = mix_at.saturating_sub(intro).max(now + lead);
                self.fire_soft_due(st, at);
                // an ad waits until the song has faded out (it isn't started under it)
                let at = if st.queue.front().is_some_and(Self::plays_whole) { (mix_at + fade).max(now + lead) } else { at };
                st.active[i].followed = true;
                if !self.start_next(st, at, 0) {
                    st.active[i].followed = false;
                }
                return;
            }
        }
        let Some(length) = deck.final_length() else { return };
        let end = start + length;
        // a voice track starts over the song's end (not faded: it dips under it), and the song after
        // a voice track starts over its end; otherwise the crossfade
        let (fade, at) = match (st.queue.front().and_then(|q| q.voice), st.active[i].item.voice) {
            (Some(next), _) => (0, end.saturating_sub(self.clock.frames(next.overlap_before).min(length))),
            (None, Some(this)) => (0, end.saturating_sub(self.clock.frames(this.overlap_after).min(length))),
            // an ad (any timed event's item) is heard to its last sound: the next starts as it ends
            _ if whole => (0, end),
            _ => {
                let fade = self.crossfade_frames().min(length / 2);
                let air = self.clock.seconds(end.saturating_sub(fade).saturating_sub(start));
                let intro = self.clock.frames(self.lead_after(st.queue.front(), false, air));
                (fade, end.saturating_sub(fade).saturating_sub(intro))
            }
        };
        let at = at.max(now + lead);
        if fade > 0 {
            self.send(st, Cmd::Fade { id: deck.id, at: end - fade, frames: fade as u32, to: 0.0, stop: true });
        }
        self.fire_soft_due(st, at);
        // an ad waits until the song has faded out (it isn't started under it)
        let at = if fade > 0 && st.queue.front().is_some_and(Self::plays_whole) { end.max(now + lead) } else { at };
        st.active[i].followed = true;
        if !self.start_next(st, at, 0) {
            st.active[i].followed = false;
        }
    }

    /// Dead air: raises the alarm when the output has been silent too long while playing, skips the
    /// silent song, plays the fallback when nothing is left, and calls the webhook.
    fn watch_silence(&self, st: &mut State) {
        let alert = self.config.lock().map(|c| c.silence_alert.clone()).unwrap_or_default();
        let now = self.clock.now_frame();
        let stopped_by_clocks = st.silence.clocks_stopped && st.play == PlayState::Stopped && alert.when_clocks_stop;
        let watching = alert.enabled && (st.play == PlayState::Playing || stopped_by_clocks) && !self.output_lost.load(Ordering::Acquire);
        if !watching {
            st.silence.watching = false;
            if let Some(since) = st.silence.since.take() {
                self.log(&format!("silence alarm off (not playing) after {:.0} s", self.clock.seconds(now.saturating_sub(since))));
            }
            return;
        }
        if !st.silence.watching {
            st.silence.watching = true;
            st.silence.from = now;
        }
        let last = self.clock.last_loud().max(st.silence.from);
        let silent = now.saturating_sub(last);
        let limit = self.clock.frames(alert.seconds);
        match st.silence.since {
            None if silent >= limit => {
                st.silence.since = Some(last);
                st.silence.acted = now;
                let mut message = format!("silence: nothing on air for {:.0} s", self.clock.seconds(silent));
                if stopped_by_clocks {
                    message.push_str(" (the music stopped on its own: no hour clock now)");
                }
                self.log(&message);
                st.last_error = Some(message.clone());
                self.send_alerts(&alert, "silence", &message, self.clock.seconds(silent));
                if !stopped_by_clocks {
                    // skipping or the fallback would play music the clocks stopped
                    self.act_on_silence(st, &alert);
                }
            }
            Some(since) if last > since => {
                let seconds = self.clock.seconds(last.saturating_sub(since));
                st.silence.since = None;
                let message = format!("sound back on air after {seconds:.0} s of silence");
                self.log(&message);
                if st.last_error.as_deref().is_some_and(|e| e.starts_with("silence")) {
                    st.last_error = None;
                }
                self.send_alerts(&alert, "sound_back", &message, seconds);
            }
            Some(_) if now.saturating_sub(st.silence.acted) >= limit => {
                st.silence.acted = now;
                self.act_on_silence(st, &alert);
            }
            _ => {}
        }
    }

    fn act_on_silence(&self, st: &mut State, alert: &crate::config::SilenceAlert) {
        let on_air = st.active.iter().any(|a| !a.outgoing);
        if alert.skip && on_air {
            self.log("silence: skipping the silent song");
            self.next_in(st);
        }
        let will_play = st.active.iter().any(|a| !a.outgoing) || !st.queue.is_empty();
        if !will_play {
            if let Some(file) = self.fallback_file(st, alert) {
                self.log(&format!("silence: nothing left to play, playing the fallback {file}"));
                for file in expand(std::slice::from_ref(&file)) {
                    let item = self.item(st, &file, None);
                    st.queue.push_back(QueueItem { category: Some("Fallback".into()), ..item });
                }
                self.save_queue(st);
            }
        }
    }

    /// The fallback's file: itself, or a song of the folder (not the one it played last).
    fn fallback_file(&self, st: &State, alert: &crate::config::SilenceAlert) -> Option<String> {
        let fallback = alert.fallback.as_deref().map(str::trim).filter(|f| !f.is_empty())?;
        if !std::path::Path::new(fallback).is_dir() {
            return Some(fallback.to_string());
        }
        let mut files = Vec::new();
        library::walk(std::path::Path::new(fallback), &mut files);
        let files: Vec<String> = files.into_iter().map(|f| f.to_string_lossy().to_string()).collect();
        let last = st.played.iter().rev().take(20).map(|p| library::key(&p.file)).collect::<std::collections::HashSet<_>>();
        let fresh: Vec<&String> = files.iter().filter(|f| !last.contains(&library::key(f))).collect();
        let pool: Vec<&String> = if fresh.is_empty() { files.iter().collect() } else { fresh };
        if pool.is_empty() {
            self.log(&format!("silence: the fallback folder {fallback} has no audio files"));
            return None;
        }
        Some(pool[(music::seed() % pool.len() as u64) as usize].clone())
    }

    /// The stream listener follows the setup: started, restarted or stopped.
    fn update_listener(&self) {
        let alert = self.config.lock().map(|c| c.silence_alert.clone()).unwrap_or_default();
        let wanted = alert.listen_url.as_deref().map(str::trim).filter(|u| alert.enabled && !u.is_empty()).map(|u| (u.to_string(), alert.threshold_db));
        let mut listener = self.listener.lock().unwrap();
        if listener.as_ref().map(|(u, t, _)| (u.clone(), *t)) == wanted {
            return;
        }
        if let Some((_, _, old)) = listener.take() {
            old.stop();
        }
        if let Some((url, threshold)) = wanted {
            self.log(&format!("listening to the stream {}", url.split('?').next().unwrap_or_default()));
            let data_dir = self.data_dir.clone();
            *listener = Some((url.clone(), threshold, crate::alerts::listen(url, threshold, move |m| log_line(&data_dir, m))));
        }
    }

    /// The public stream: raises the alarm when listeners hear silence (or nothing: the stream is
    /// down) for the alarm's seconds while playing; only alerts (the engine's own output is fine).
    fn watch_stream(&self, st: &mut State) {
        let listening = self.listener.lock().unwrap().as_ref().map(|(_, _, l)| l.clone());
        let alert = self.config.lock().map(|c| c.silence_alert.clone()).unwrap_or_default();
        let (Some(listening), true) = (listening, st.play == PlayState::Playing && alert.enabled) else {
            st.stream_watch.from = None;
            if st.stream_watch.alarm.take().is_some() {
                self.log("stream alarm off (not playing)");
            }
            return;
        };
        let from = *st.stream_watch.from.get_or_insert_with(Instant::now);
        let quiet = listening.since_loud().map_or(from.elapsed(), |d| d.min(from.elapsed()));
        match st.stream_watch.alarm {
            None if quiet.as_secs_f64() >= alert.seconds => {
                st.stream_watch.alarm = Some((Instant::now(), quiet));
                let message = if listening.connected.load(Ordering::Acquire) {
                    format!("stream silent: listeners hear nothing for {:.0} s", quiet.as_secs_f64())
                } else {
                    let why = listening.error.lock().unwrap().clone().unwrap_or_else(|| "no answer".into());
                    format!("stream down: it can't be heard for {:.0} s ({why})", quiet.as_secs_f64())
                };
                self.log(&message);
                st.last_error = Some(message.clone());
                self.send_alerts(&alert, "stream_silence", &message, quiet.as_secs_f64());
            }
            // heard loud again since the alarm was raised
            Some((raised, before)) if listening.since_loud().is_some_and(|d| d < raised.elapsed()) => {
                let seconds = (before + raised.elapsed()).saturating_sub(quiet).as_secs_f64();
                st.stream_watch.alarm = None;
                let message = format!("sound back on the stream after {seconds:.0} s");
                self.log(&message);
                if st.last_error.as_deref().is_some_and(|e| e.starts_with("stream silent") || e.starts_with("stream down")) {
                    st.last_error = None;
                }
                self.send_alerts(&alert, "stream_back", &message, seconds);
            }
            _ => {}
        }
    }

    fn stream_watch_state(&self, st: &State) -> Value {
        let listener = self.listener.lock().unwrap();
        let Some((_, _, l)) = listener.as_ref() else { return json!({"listening": false}) };
        let quiet = match (st.stream_watch.from, l.since_loud()) {
            (Some(from), loud) => loud.map_or(from.elapsed(), |d| d.min(from.elapsed())).as_secs_f64(),
            _ => 0.0,
        };
        json!({"listening": true, "connected": l.connected.load(Ordering::Acquire), "level_db": l.level_db(),
               "error": l.error.lock().unwrap().clone(), "alarm": st.stream_watch.alarm.is_some(),
               "silent_seconds": (quiet * 10.0).round() / 10.0})
    }

    /// An alert's text: the PC named.
    fn alert_text(message: &str) -> (String, String) {
        let pc = std::env::var("COMPUTERNAME").or_else(|_| std::env::var("HOSTNAME")).unwrap_or_default();
        let text = if pc.is_empty() { format!("RadiQ Player: {message}") } else { format!("RadiQ Player ({pc}): {message}") };
        (text, pc)
    }

    /// Sends an alert everywhere it is set up (the webhook, e-mail, SMS), in the background.
    fn send_alerts(&self, alert: &crate::config::SilenceAlert, event: &str, message: &str, seconds: f64) {
        let (text, pc) = Self::alert_text(message);
        let data_dir = self.data_dir.clone();
        if alert.webhook.as_deref().is_some_and(|h| !h.trim().is_empty()) {
            let (alert, event, text, pc, data_dir) = (alert.clone(), event.to_string(), text.clone(), pc.clone(), data_dir.clone());
            let _ = std::thread::Builder::new().name("radiq-webhook".into()).spawn(move || {
                if let Err(e) = Self::call_webhook(&alert, &event, &text, &pc, seconds) {
                    log_line(&data_dir, &format!("webhook: {e}"));
                }
            });
        }
        if alert.email.is_set() {
            let (email, text, data_dir) = (alert.email.clone(), text.clone(), data_dir.clone());
            let _ = std::thread::Builder::new().name("radiq-email".into()).spawn(move || {
                if let Err(e) = crate::alerts::send_email(&email, &text, &text) {
                    log_line(&data_dir, &format!("alert e-mail: {e}"));
                }
            });
        }
        if alert.sms.is_set() {
            let (sms, data_dir, online) = (alert.sms.clone(), data_dir.clone(), self.online_config());
            let _ = std::thread::Builder::new().name("radiq-sms".into()).spawn(move || {
                if let Err(e) = Self::send_sms(&sms, &online, &text) {
                    log_line(&data_dir, &format!("alert SMS: {e}"));
                }
            });
        }
    }

    fn online_config(&self) -> crate::online::OnlineConfig {
        self.config.lock().map(|c| c.online.clone()).unwrap_or_default()
    }

    /// An alarm's SMS: through the SMS service, or by the studio phone (OnAir Phone, through RadiQ Online).
    fn send_sms(sms: &crate::alerts::Sms, online: &crate::online::OnlineConfig, text: &str) -> Result<(), String> {
        if sms.provider == "onair" {
            crate::online::alert_sms(online, &sms.numbers(), text)
        } else {
            crate::alerts::send_sms(sms, text)
        }
    }

    /// Sends a test alert everywhere it is set up and waits for each: "sent" or what went wrong.
    pub fn test_alerts(&self) -> Value {
        let alert = self.config.lock().map(|c| c.silence_alert.clone()).unwrap_or_default();
        let (text, pc) = Self::alert_text("a test alert (the silence alarm's setup works)");
        let outcome = |r: Result<(), String>| match r {
            Ok(()) => json!("sent"),
            Err(e) => json!(e),
        };
        let online = self.online_config();
        std::thread::scope(|scope| {
            let hook = alert.webhook.as_deref().is_some_and(|h| !h.trim().is_empty()).then(|| scope.spawn(|| Self::call_webhook(&alert, "test", &text, &pc, 0.0)));
            let email = alert.email.is_set().then(|| scope.spawn(|| crate::alerts::send_email(&alert.email, &text, &text)));
            let sms = alert.sms.is_set().then(|| scope.spawn(|| Self::send_sms(&alert.sms, &online, &text)));
            let join = |h: Option<std::thread::ScopedJoinHandle<Result<(), String>>>| match h {
                None => Value::Null,
                Some(h) => outcome(h.join().unwrap_or_else(|_| Err("failed".into()))),
            };
            let answer = json!({"webhook": join(hook), "email": join(email), "sms": join(sms)});
            self.log(&format!("test alert: {answer}"));
            answer
        })
    }

    /// Calls the webhook (curl, 10 s at most).
    fn call_webhook(alert: &crate::config::SilenceAlert, event: &str, text: &str, pc: &str, seconds: f64) -> Result<(), String> {
        let hook = alert.webhook.clone().unwrap_or_default();
        let body = json!({"event": event, "message": text, "seconds": (seconds * 10.0).round() / 10.0,
                          "time": Local::now().format("%Y-%m-%dT%H:%M:%S").to_string(), "pc": pc}).to_string();
        {
            let mut command = std::process::Command::new("curl");
            command.args(["-s", "-S", "-m", "10", "-o", if cfg!(windows) { "NUL" } else { "/dev/null" }, "-w", "%{http_code}"]);
            if hook.contains("{message}") {
                command.arg(hook.replace("{message}", &url_encode(text)));
            } else {
                command.args(["-X", "POST", "-H", "Content-Type: application/json", "--data-binary", &body, &hook]);
            }
            #[cfg(windows)]
            {
                use std::os::windows::process::CommandExt;
                command.creation_flags(0x0800_0000); // no console window
            }
            let shown = hook.split('?').next().unwrap_or_default().to_string();
            match command.output() {
                Ok(out) => {
                    let code = String::from_utf8_lossy(&out.stdout).to_string();
                    if code.starts_with('2') {
                        Ok(())
                    } else {
                        Err(format!("{shown}: answer {code} {}", String::from_utf8_lossy(&out.stderr).trim()).trim().to_string())
                    }
                }
                Err(e) => Err(format!("{shown}: can't run curl: {e}")),
            }
        }
    }

    /// Music scheduling: tops the queue up to `keep_queued` songs from the clock of the hour each
    /// will play in, or from that hour's plan when one was made (voice tracking ahead).
    fn fill(&self, st: &mut State) {
        let setup = match self.music.lock() {
            Ok(setup) if setup.enabled && st.queue.len() < setup.keep_queued => setup.clone(),
            _ => return,
        };
        let now = Local::now().naive_local();
        // RadiQ's events of the next hours, for the timeline and as targets
        let events = self.upcoming_events(st, now, now + Duration::hours(3));
        // when the next song added would start: after what's on air and what's queued
        let (_, mut at) = self.timeline(st, now, &events);
        // made when something has to be picked (not while a plan is being queued)
        let mut picker: Option<Picker> = None;
        while st.queue.len() < setup.keep_queued {
            if !setup.music_due(at) {
                break; // started and stopped by the clocks: nothing after their hours
            }
            let hour = at.date().and_hms_opt(at.hour(), 0, 0).unwrap_or(at);
            if st.music_hour != Some(hour) {
                st.music_hour = Some(hour);
                st.music_slot = 0;
                self.drop_old_plans(st, now);
            }
            if let Some((item, next_voice)) = self.take_planned(st, hour, at, &events) {
                at = through_events(at, self.air(&item.file, item.voice, next_voice), &events);
                self.loudness.request(std::slice::from_ref(&item.file), true);
                st.queue.push_back(item);
                self.save_queue(st);
                continue;
            }
            if picker.is_none() {
                picker = Some(self.picker(st, &setup, events.clone(), at, now, None));
            }
            let Some(p) = picker.as_mut() else { return };
            let Some((track, category)) = self.pick(p, at, &mut st.music_slot) else {
                return; // the library is empty
            };
            at = through_events(at, self.air_seconds(&track.path), &events);
            let mut item = self.item(st, &track.path, None);
            item.category = category;
            item.auto = true;
            self.loudness.request(std::slice::from_ref(&track.path), true);
            st.queue.push_back(item);
            self.save_queue(st);
        }
    }

    /// What the music rules remember when picking from `at`: what played, what's on air and queued
    /// (as now), songs taken out by hand, and the songs of the plans (but `skip`'s) at their planned
    /// times; and the tempo run.
    /// Music started and stopped by the hour clocks (`Setup::start_stop`): playing when a clock's hours
    /// begin (if stopped: pressing Stop in them isn't undone), and stopped once what was queued has played
    /// after them (the last songs are timed to their end).
    fn start_stop_music(&self, st: &mut State) {
        let now = Local::now().naive_local();
        let (due, clock) = match self.music.lock() {
            Ok(setup) if setup.enabled && setup.start_stop => (setup.music_due(now), setup.clock_at(now).map(|c| c.name.clone())),
            _ => {
                st.music_due = None;
                return;
            }
        };
        let was = st.music_due.replace(due);
        if due && was != Some(true) && st.play == PlayState::Stopped {
            st.play = PlayState::Playing;
            st.silence.clocks_stopped = false;
            self.send(st, Cmd::Pause(false));
            self.log(&format!("music starts on its own: the {} clock's hours", clock.unwrap_or_default()));
        }
        if !due && st.queue.iter().any(|q| q.auto) {
            // what the clocks picked and is still waiting (after Stop, or held up past their end) isn't played
            let before = st.queue.len();
            st.queue.retain(|q| !q.auto);
            self.log(&format!("no hour clock now: {} song(s) it picked taken out of the queue", before - st.queue.len()));
            self.save_queue(st);
        }
        if !due && st.play == PlayState::Playing && st.active.is_empty() && st.queue.is_empty() {
            st.play = PlayState::Stopped;
            st.silence.clocks_stopped = true;
            self.log("music stops on its own: no hour clock now");
        }
    }

    fn picker(&self, st: &mut State, setup: &Setup, events: Vec<(NaiveDateTime, bool, f64)>, at: NaiveDateTime, now: NaiveDateTime, skip: Option<NaiveDateTime>) -> Picker {
        // what played and what's waiting, for the separation rules (the longest of any category)
        let longest = setup
            .categories
            .iter()
            .flat_map(|c| [c.song_separation_minutes, c.artist_separation_minutes])
            .flatten()
            .chain([setup.song_separation_minutes, setup.artist_separation_minutes])
            .max()
            .unwrap_or(0) as i64;
        let since = at - Duration::minutes(longest);
        let artist_of = |file: &str| self.library.track(file).and_then(|t| t.artist);
        let mut recent: Vec<Recent> = st
            .played
            .iter()
            .rev()
            .filter_map(|p| NaiveDateTime::parse_from_str(&p.start_time, "%Y-%m-%dT%H:%M:%S%.3f").ok().map(|t| (p, t)))
            .take_while(|(_, t)| *t >= since)
            .map(|(p, t)| Recent { key: library::key(&p.file), artist: artist_of(&p.file), at: t })
            .collect();
        for file in st.active.iter().map(|a| &a.item.file).chain(st.queue.iter().map(|q| &q.file)) {
            recent.push(Recent { key: library::key(file), artist: artist_of(file), at: now });
        }
        // songs taken out of the queue by hand count as just played (they don't come straight back)
        st.removed.retain(|(_, t)| *t >= now - Duration::minutes(longest.max(60)));
        for (key, _) in &st.removed {
            recent.push(Recent { key: key.clone(), artist: None, at: now });
        }
        // the songs planned for the hours around it, not queued yet, when they are expected
        let reach = Duration::minutes(longest) + Duration::hours(1);
        for (hour, plan) in st.plans.iter().filter(|(h, _)| Some(**h) != skip && **h + reach > at && **h < at + reach) {
            let hour_events = self.upcoming_events(st, *hour, *hour + Duration::hours(1));
            let (starts, _) = self.plan_starts(*hour, &plan.items, &hour_events);
            for (item, start) in plan.items.iter().zip(starts).skip(plan.taken).filter(|(i, _)| i.voice.is_none()) {
                recent.push(Recent { key: library::key(&item.file), artist: artist_of(&item.file), at: start });
            }
        }
        // the tempo of the music that played and is waiting, in order (not RadiQ's events, not the
        // jingle buttons), for the tempo rule; for a plan, then the hour before's plan
        let mut files: Vec<String> = st
            .played
            .iter()
            .rev()
            .filter(|p| p.event_id.is_none() && !p.category.as_deref().is_some_and(|c| c.starts_with("Jingle button")))
            .take(12)
            .map(|p| p.file.clone())
            .collect::<Vec<String>>()
            .into_iter()
            .rev()
            .chain(st.active.iter().filter(|a| !a.outgoing && a.item.event_id.is_none() && a.deck.started_at().is_none()).map(|a| a.item.file.clone()))
            .chain(st.queue.iter().filter(|q| q.event_id.is_none() && q.voice.is_none()).map(|q| q.file.clone()))
            .collect();
        if let Some(before) = skip.and_then(|h| st.plans.get(&(h - Duration::hours(1)))) {
            files.extend(before.items.iter().filter(|i| i.voice.is_none()).map(|i| i.file.clone()));
        }
        let tempos = files.iter().map(|file| self.songs.get(file).tempo).collect();
        let moods = files.iter().map(|file| self.songs.get(file).mood.as_deref().map(music::mood_key)).collect();
        let fillers: Vec<library::Track> = setup
            .timing
            .filler
            .as_deref()
            .and_then(|name| setup.category(name))
            .map(|c| self.library.tracks_under(&c.folders))
            .unwrap_or_default();
        Picker { setup: setup.clone(), events, recent, tempos, moods, fillers }
    }

    /// The scheduler's next song for `at`: from the clock's slots from `slot` round (a slot whose
    /// category is empty is passed), near a target the one that gets there on time (or a filler);
    /// any song when there is no clock. None when the library is empty.
    fn pick(&self, p: &mut Picker, at: NaiveDateTime, slot: &mut usize) -> Option<(library::Track, Option<String>)> {
        let setup = &p.setup;
        let slots: Vec<Option<&music::Category>> = match setup.clock_at(at) {
            Some(clock) if !clock.slots.is_empty() => {
                let n = clock.slots.len();
                (0..n).map(|k| setup.category(&clock.slots[(*slot + k) % n])).collect()
            }
            _ => Vec::new(),
        };
        let target = self.target_after(at, &setup.timing, &p.events, setup.music_ends_after(at));
        let mut chosen = None;
        for (k, category) in slots.iter().enumerate() {
            let Some(category) = category else { continue };
            let tracks = self.library.tracks_under(&category.folders);
            let rules = setup.with_moods(setup.rules(Some(category), &p.tempos), &p.moods, at);
            let Some(normal) = self.choose(&tracks, &p.recent, at, &rules) else { continue };
            // near a target: the song (or filler) that gets there on time
            let fitted = target.and_then(|target| {
                let next = slots.iter().skip(k + 1).chain(slots.iter().take(k + 1)).flatten().map(|c| self.library.tracks_under(&c.folders)).find(|t| !t.is_empty()).unwrap_or_default();
                self.fit_to(target, at, &tracks, &normal, &next, &p.fillers, &p.recent, &rules, setup)
            });
            match fitted {
                Some(Err(filler)) => chosen = Some((filler, setup.timing.filler.clone())),
                Some(Ok(song)) => {
                    *slot += k + 1;
                    chosen = Some((song, Some(category.name.clone())));
                }
                None => {
                    *slot += k + 1;
                    chosen = Some((normal, Some(category.name.clone())));
                }
            }
            break;
        }
        if chosen.is_none() {
            // no clock, or its categories are empty: any song, so there is no dead air
            let tracks = self.library.tracks_under(&[]);
            chosen = self.choose(&tracks, &p.recent, at, &setup.with_moods(setup.rules(None, &p.tempos), &p.moods, at)).map(|t| (t, None));
        }
        let (track, category) = chosen?;
        p.recent.push(Recent { key: library::key(&track.path), artist: track.artist.clone(), at });
        let song = self.songs.get(&track.path);
        p.tempos.push(song.tempo);
        p.moods.push(song.mood.as_deref().map(music::mood_key));
        Some((track, category))
    }

    /// The next item of `hour`'s plan for the queue (and the voice track after it, if one is), when
    /// it has one left. When the hour's music starts late (the engine was off or stopped), what was
    /// planned to be over by `at` is passed.
    fn take_planned(&self, st: &mut State, hour: NaiveDateTime, at: NaiveDateTime, events: &[(NaiveDateTime, bool, f64)]) -> Option<(QueueItem, Option<VoiceTrack>)> {
        let plan = st.plans.get(&hour)?;
        if plan.taken >= plan.items.len() {
            return None;
        }
        if plan.taken == 0 {
            let (mut starts, end) = self.plan_starts(hour, &plan.items, events);
            starts.push(end);
            let passed = starts.windows(2).take_while(|w| w[1] <= at).count();
            if passed > 0 {
                self.log(&format!("plan of {}: the music started late, {passed} item(s) passed", plans::hour_text(hour)));
            } else {
                self.log(&format!("plan of {}: queued", plans::hour_text(hour)));
            }
            st.plans.get_mut(&hour)?.taken = passed;
        }
        let id = Self::new_id(st);
        let plan = st.plans.get_mut(&hour)?;
        let planned = plan.items.get(plan.taken)?.clone();
        plan.taken += 1;
        let next_voice = plan.items.get(plan.taken).and_then(|i| i.voice);
        plans::save(&self.data_dir, &st.plans);
        let item = QueueItem { id, file: planned.file, title: planned.title, event_id: None, event_name: None, category: planned.category, voice: planned.voice, auto: false, resume: None };
        Some((item, next_voice))
    }

    /// When each of a plan's items is expected to start (the hour at its top, RadiQ's `events` between),
    /// and when it ends.
    fn plan_starts(&self, hour: NaiveDateTime, items: &[plans::PlanItem], events: &[(NaiveDateTime, bool, f64)]) -> (Vec<NaiveDateTime>, NaiveDateTime) {
        let mut at = hour;
        let mut starts = Vec::with_capacity(items.len());
        for (i, item) in items.iter().enumerate() {
            starts.push(start_after_events(at, events));
            let next_voice = items.get(i + 1).and_then(|n| n.voice);
            at = through_events(at, self.air(&item.file, item.voice, next_voice), events);
        }
        (starts, at)
    }

    /// Plans of hours over for more than an hour are let go.
    fn drop_old_plans(&self, st: &mut State, now: NaiveDateTime) {
        let before = st.plans.len();
        st.plans.retain(|hour, _| *hour + Duration::hours(2) > now);
        if st.plans.len() != before {
            plans::save(&self.data_dir, &st.plans);
        }
    }

    /// When each queued item is expected to start, and when an item added after them would: after what
    /// is on air (until the next starts: its mix point, or its end less the crossfade or a voice
    /// track's overlap), each item in turn, and RadiQ's `events` between (hard ones cut, soft ones
    /// follow; one set for an item's start plays before it).
    fn timeline(&self, st: &State, now: NaiveDateTime, events: &[(NaiveDateTime, bool, f64)]) -> (Vec<NaiveDateTime>, NaiveDateTime) {
        let mut at = now;
        if let Some(a) = st.active.iter().rev().find(|a| !a.outgoing) {
            let start = a.deck.started_at().unwrap_or(a.at);
            let length = a.deck.final_length().unwrap_or_else(|| a.deck.length_hint.load(Ordering::Acquire));
            let end = start + length;
            let overlap = |seconds: f64| end.saturating_sub(self.clock.frames(seconds).min(length));
            let followed = |at: u64| {
                let intro = self.lead_after(st.queue.front(), false, self.clock.seconds(at.saturating_sub(start)));
                at.saturating_sub(self.clock.frames(intro))
            };
            let next = match (st.queue.front().and_then(|q| q.voice), a.item.voice, a.mix.zip(a.deck.first_frame())) {
                (Some(v), _, _) => overlap(v.overlap_before),
                (None, Some(v), _) => overlap(v.overlap_after),
                (None, None, _) if Self::plays_whole(&a.item) => end,
                // an ad after a song: once the song has faded
                (None, None, mix) if st.queue.front().is_some_and(Self::plays_whole) => match mix {
                    Some((mix, first)) => (start + mix.saturating_sub(first) + self.crossfade_frames().max(self.clock.frames(QUICK_FADE_SECONDS))).min(end),
                    None => end,
                },
                (None, None, Some((mix, first))) => followed(start + mix.saturating_sub(first)),
                (None, None, None) => followed(end.saturating_sub(self.crossfade_frames().min(length / 2))),
            };
            let ends = self.time_of(next).naive_local().max(now);
            at = through_events(now, seconds_between(now, ends), events);
        }
        let mut starts = Vec::with_capacity(st.queue.len());
        for (i, q) in st.queue.iter().enumerate() {
            starts.push(start_after_events(at, events));
            let next_voice = st.queue.get(i + 1).and_then(|n| n.voice);
            let air = if Self::plays_whole(q) { self.air_whole(&q.file) } else if q.voice.is_none() && next_voice.is_none()
                && st.queue.get(i + 1).is_some_and(Self::plays_whole) {
                self.air_faded(&q.file)
            } else {
                let air = self.air(&q.file, q.voice, next_voice) - q.resume.unwrap_or(0.0);
                // the next starts sooner when its intro is quiet
                air - self.lead_after(st.queue.get(i + 1), q.voice.is_some(), air)
            };
            at = through_events(at, air, events);
        }
        (starts, at)
    }

    /// After the queue was changed by hand: when a target (RadiQ's next event, the top of the hour)
    /// is near, the songs the scheduler picked at the end of the queue are taken back, so `fill`
    /// picks them again to reach it on time.
    fn refit(&self, st: &mut State) {
        if !std::mem::take(&mut st.edited) {
            return;
        }
        let setup = match self.music.lock() {
            Ok(setup) if setup.enabled && (setup.timing.to_events || setup.timing.to_hour || setup.start_stop) => setup.clone(),
            _ => return,
        };
        let timing = setup.timing.clone();
        let picked = st.queue.iter().rev().take_while(|q| q.auto).count();
        if picked == 0 {
            return;
        }
        let now = Local::now().naive_local();
        let events = self.upcoming_events(st, now, now + Duration::hours(3));
        let (starts, _) = self.timeline(st, now, &events);
        let first = starts[st.queue.len() - picked];
        let Some(target) = self.target_after(first, &timing, &events, setup.music_ends_after(first)) else { return };
        if seconds_between(first, target) > 2.0 * FIT_REACH_SECONDS {
            return;
        }
        for _ in 0..picked {
            // the clock goes back a slot for each song (fillers didn't move it on)
            if let Some(q) = st.queue.pop_back() {
                if q.category != timing.filler {
                    st.music_slot = st.music_slot.saturating_sub(1);
                }
            }
        }
        self.log(&format!("queue changed by hand: {picked} picked item(s) taken back to time the music to {}", target.format("%H:%M:%S")));
        self.save_queue(st);
    }

    /// The next moment the music must reach on time after `at` (seconds away): RadiQ's next event
    /// and/or the top of the hour, as `timing` asks, and `end` (where the clocks' hours end).
    fn target_after(&self, at: NaiveDateTime, timing: &music::Timing, events: &[(NaiveDateTime, bool, f64)], end: Option<NaiveDateTime>) -> Option<NaiveDateTime> {
        let event = events.iter().map(|e| e.0).filter(|t| *t > at).filter(|_| timing.to_events).min();
        let hour = timing.to_hour.then(|| at.date().and_hms_opt(at.hour(), 0, 0).map(|h| h + Duration::hours(1))).flatten();
        event.into_iter().chain(hour).chain(end).min()
    }

    /// Near `target`: what to queue so the music gets there on time (Ok a song, Err a filler);
    /// None when it is still far (the usual pick).
    #[allow(clippy::too_many_arguments)]
    fn fit_to(
        &self,
        target: NaiveDateTime,
        at: NaiveDateTime,
        tracks: &[library::Track],
        normal: &library::Track,
        next: &[library::Track],
        fillers: &[library::Track],
        recent: &[Recent],
        rules: &music::Rules,
        setup: &Setup,
    ) -> Option<Result<library::Track, library::Track>> {
        let left = seconds_between(at, target);
        // two long songs can't reach it yet: don't measure anything
        if left <= 0.0 || left > 2.0 * FIT_REACH_SECONDS {
            return None;
        }
        // this slot's songs that keep the most rules (the usual pick among them), the next slot's,
        // and the fillers (not one that is already waiting)
        let keys: Vec<String> = tracks.iter().map(|t| library::key(&t.path)).collect();
        let candidates = self.candidates(tracks, &keys);
        let mut songs: Vec<&library::Track> = music::best_tier(&candidates, recent, at, rules)
            .into_iter()
            .map(|i| &tracks[i])
            .filter(|t| t.path != normal.path)
            .take(FIT_CANDIDATES - 1)
            .collect();
        songs.insert(0, normal);
        let song_air: Vec<f64> = songs.iter().map(|t| self.fit_seconds(&t.path)).collect();
        let next_air: Vec<f64> = next.iter().take(FIT_CANDIDATES).map(|t| self.fit_seconds(&t.path)).collect();
        let last = recent.last().map(|r| r.key.clone());
        let fillers: Vec<&library::Track> = fillers.iter().filter(|f| Some(library::key(&f.path)) != last && self.songs.get(&f.path).rotation.weight() > 0.0).take(40).collect();
        let filler_air: Vec<f64> = fillers.iter().map(|t| self.fit_seconds(&t.path)).collect();
        match music::fit(left, &song_air, &next_air, &filler_air, Some(0), setup.timing.max_overrun_seconds) {
            music::Fit::Normal => None,
            music::Fit::Song(i) => Some(Ok(songs[i].clone())),
            music::Fit::Filler(j) => Some(Err(fillers[j].clone())),
        }
    }

    /// Seconds from when `file` starts until the next item starts: to its mix point, or to its end
    /// (cue out) less the crossfade.
    fn air_seconds(&self, file: &str) -> f64 {
        self.air(file, None, None)
    }

    /// An item from a timed event (RadiQ's ads and programs, the station's own events) is played whole:
    /// no crossfade, no mix point and no quiet intro after it starting early over its end. Songs are
    /// mixed as set; an ad faded with them lost its last seconds.
    fn plays_whole(item: &QueueItem) -> bool {
        item.event_id.is_some() && item.voice.is_none()
    }

    /// `air` for an item played whole: from its start (cue in, leading silence) to its end (cue out).
    fn air_whole(&self, file: &str) -> f64 {
        let length = self.length_of(file);
        let (how, _) = self.how_to_open(file);
        let end = how.cue_out.unwrap_or(length).min(length);
        let mut start = how.cue_in.min(end);
        if let Some(audible) = how.silence.and_then(|_| self.config.lock().ok().map(|c| c.silence_db)).and_then(|db| self.loudness.get(file)?.audible_at(db)) {
            start = start.max(audible.min(end));
        }
        (end - start).max(0.0)
    }

    /// `air` for a song with an ad after it: the ad waits until it has faded out (from its mix point over the
    /// crossfade, else its end).
    fn air_faded(&self, file: &str) -> f64 {
        let length = self.length_of(file);
        let (how, mix) = self.how_to_open(file);
        let end = how.cue_out.unwrap_or(length).min(length);
        let whole = self.air_whole(file);
        let start = end - whole;
        let crossfade = self.config.lock().map(|c| c.crossfade_seconds).unwrap_or(0.0);
        match mix {
            Some(m) if m + crossfade.min((end - start) / 2.0) < end => ((m + crossfade.max(QUICK_FADE_SECONDS)).min(end) - start).max(0.0),
            _ => whole,
        }
    }

    /// `air_seconds` for a queued item: when it is a voice track (`own`), the next item starts its
    /// `overlap_after` before it ends; before one (`next`), that one starts `overlap_before` before
    /// it ends (no crossfade, no mix point, as `advance` does).
    fn air(&self, file: &str, own: Option<VoiceTrack>, next: Option<VoiceTrack>) -> f64 {
        let length = self.length_of(file);
        let (how, mix) = self.how_to_open(file);
        let end = how.cue_out.unwrap_or(length).min(length);
        let mut start = how.cue_in.min(end);
        // leading silence trimmed: it starts at its first audible sample (when measured)
        if let Some(audible) = how.silence.and_then(|_| self.config.lock().ok().map(|c| c.silence_db)).and_then(|db| self.loudness.get(file)?.audible_at(db)) {
            start = start.max(audible.min(end));
        }
        if let Some(overlap) = next.map(|v| v.overlap_before).or(own.map(|v| v.overlap_after)) {
            return (end - start - overlap).max(0.0);
        }
        let crossfade = self.config.lock().map(|c| c.crossfade_seconds).unwrap_or(0.0);
        let fade = crossfade.min((end - start) / 2.0);
        match mix {
            Some(m) if m + fade < end => (m - start).max(0.0),
            _ => (end - start - fade).max(0.0),
        }
    }

    /// A file's length in seconds: the library's, or read from the file once (210 s when it can't be).
    fn length_of(&self, file: &str) -> f64 {
        if let Some(seconds) = self.library.track(file).and_then(|t| t.seconds) {
            return seconds;
        }
        if let Some(seconds) = self.lengths.lock().unwrap().get(file) {
            return *seconds;
        }
        let seconds = deck::probe(file).ok().and_then(|info| info.frames.map(|f| f as f64 / info.rate.max(1) as f64)).unwrap_or(210.0);
        self.lengths.lock().unwrap().insert(file.to_string(), seconds);
        seconds
    }

    /// RadiQ's events that play something, from `from` to `until`, not run yet: (when, hard, seconds
    /// they play), in order.
    fn upcoming_events(&self, st: &State, from: NaiveDateTime, until: NaiveDateTime) -> Vec<(NaiveDateTime, bool, f64)> {
        let mut out = Vec::new();
        for event in st.events.iter().filter(|e| e.enabled) {
            let files = sounds(&event.files);
            if files.is_empty() {
                continue;
            }
            let mut air = None;
            let mut next = event.next_at_or_after(from);
            while let Some(when) = next.filter(|t| *t <= until) {
                if st.fired.get(&event.id) != Some(&when) {
                    // played whole; a soft one also waits for the song before it to fade out
                    let seconds = *air.get_or_insert_with(|| files.iter().map(|f| self.air_whole(f)).sum::<f64>());
                    let wait = if event.hard { 0.0 } else { self.config.lock().map(|c| c.crossfade_seconds).unwrap_or(0.0) };
                    out.push((when, event.hard, seconds + wait));
                }
                next = event.next_at_or_after(when + Duration::seconds(1));
            }
        }
        out.sort_by_key(|e| e.0);
        out
    }

    fn choose(&self, tracks: &[library::Track], recent: &[Recent], at: NaiveDateTime, rules: &music::Rules) -> Option<library::Track> {
        let keys: Vec<String> = tracks.iter().map(|t| library::key(&t.path)).collect();
        let candidates = self.candidates(tracks, &keys);
        music::pick(&candidates, recent, at, rules, music::seed()).map(|i| tracks[i].clone())
    }

    /// `tracks` as the music rules see them (`keys` their library keys): artist, rotation, tempo.
    fn candidates<'a>(&self, tracks: &'a [library::Track], keys: &'a [String]) -> Vec<Candidate<'a>> {
        tracks
            .iter()
            .zip(keys)
            .map(|(t, k)| {
                let song = self.songs.get(&t.path);
                Candidate { key: k, artist: t.artist.as_deref(), weight: song.rotation.weight(), tempo: song.tempo, mood: song.mood.as_deref().map(music::mood_key) }
            })
            .collect()
    }

    /// Opens the first playable item of the queue to start at `at`. False when the queue ran out.
    fn start_next(&self, st: &mut State, at: u64, fade_in: u32) -> bool {
        while let Some(item) = st.queue.pop_front() {
            // the music scheduler's picks aren't repeated: it picks the next ones itself (copies of them kept the queue
            // full, so it never picked again and the same few songs came round)
            let copy = (self.repeat_mode() == "playlist" && Self::repeatable(&item) && !item.auto).then(|| item.clone());
            if self.start_item(st, item, at, fade_in) {
                if let Some(copy) = copy {
                    let id = Self::new_id(st);
                    st.queue.push_back(QueueItem { id, auto: false, resume: None, ..copy });
                }
                self.save_queue(st);
                return true;
            }
        }
        self.save_queue(st);
        false
    }

    fn start_item(&self, st: &mut State, item: QueueItem, at: u64, fade_in: u32) -> bool {
        let id = Self::new_id(st);
        let (mut how, mix) = self.how_to_open(&item.file);
        let mut fade_in = fade_in;
        if let Some(from) = item.resume {
            how.cue_in = how.cue_in.max(from);
            how.seek = true;   // quick to start far into the file; positions are still counted from where it lands
            fade_in = fade_in.max(self.clock.frames(RESUME_FADE_SECONDS) as u32);
        }
        match deck::open(id, &item.file, self.clock.rate, how.clone()) {
            Ok((shared, ring)) => {
                shared.gain_millibels.store((20.0 * how.gain.log10() as f64 * 100.0).round() as i64, Ordering::Relaxed);
                let mut voice = Voice::new(shared.clone(), ring, at, fade_in);
                voice.talk = item.voice.is_some();
                self.send(st, Cmd::Start { voice });
                let mix = mix.map(|m| (m * self.clock.rate as f64).round() as u64);
                st.active.push(Active { deck: shared, item, at, outgoing: false, followed: false, mix });
                true
            }
            Err(error) => {
                self.log(&format!("skipped: {error}"));
                st.last_error = Some(error);
                false
            }
        }
    }

    /// Takes back decks scheduled to start at or after `from` that haven't started: their items go
    /// back to the front of the queue, in order.
    fn unschedule(&self, st: &mut State, from: u64) {
        let mut taken = Vec::new();
        let mut i = 0;
        while i < st.active.len() {
            let a = &st.active[i];
            if !a.outgoing && a.deck.started_at().is_none() && a.at >= from {
                let a = st.active.remove(i);
                self.send(st, Cmd::Stop { id: a.deck.id });
                a.deck.stop.store(true, Ordering::Release);
                taken.push(a.item);
            } else {
                i += 1;
            }
        }
        for item in taken.into_iter().rev() {
            st.queue.push_front(item);
        }
        // whatever they followed is the end of the line again
        if let Some(last) = st.active.iter_mut().rev().find(|a| !a.outgoing) {
            last.followed = false;
        }
    }

    fn run_schedule(&self, st: &mut State) {
        let now = Local::now().naive_local();
        // RadiQ Online's events that came after their time: at once (hard: what plays fades; soft: after it)
        for (id, at) in std::mem::take(&mut st.arrived_late) {
            let Some(event) = st.events.iter().find(|e| e.id == id && e.enabled).cloned() else { continue };
            if st.fired.get(&id) == Some(&at) {
                continue;
            }
            if event.hard {
                self.fire_hard(st, &event, now);
            } else {
                self.fire_soft(st, &event, now);
            }
            st.fired.insert(id, at);
        }
        let due: Vec<(Event, NaiveDateTime)> = st
            .events
            .iter()
            .filter(|e| e.enabled)
            .filter_map(|e| e.next_at_or_after(now - Duration::seconds(LATE_GRACE_SECONDS)).map(|at| (e.clone(), at)))
            .filter(|(e, at)| *at <= now + Duration::seconds(PREPARE_SECONDS) && st.fired.get(&e.id) != Some(at))
            .collect();
        let mut due = due;
        due.sort_by_key(|(_, at)| *at); // stable: events at the same moment in the list's order
        for (event, at) in due {
            if event.hard {
                self.fire_hard(st, &event, at);
            } else if at <= now {
                self.fire_soft(st, &event, at);
            }
        }
    }

    /// Starts an event exactly at `at`: what is playing fades out to end there.
    fn fire_hard(&self, st: &mut State, event: &Event, at: NaiveDateTime) {
        st.fired.insert(event.id, at);
        let files = sounds(&event.files);
        if files.is_empty() {
            // a screen event (a presenter's script) or a playlist with nothing in it: what is playing goes on
            self.show_script(st, event, at);
            return;
        }
        let now = self.clock.now_frame();
        let start = self.frame_of(at).max(now + self.clock.frames(LEAD_SECONDS));
        let fade = self.clock.frames(HARD_FADE_SECONDS);
        // another event set for the same moment that hasn't started: this one plays right after it
        let same_time = st
            .active
            .iter()
            .find(|a| !a.outgoing && a.deck.started_at().is_none() && a.item.event_id.is_some_and(|id| id != event.id) && a.at.abs_diff(start) <= fade)
            .map(|a| a.item.event_id);
        if same_time.is_some() {
            // after every event of this moment already in (the list's order: they fire in it)
            let after = self.block_queued(st, event.id, at);
            let items: Vec<QueueItem> = files.iter().map(|f| self.item(st, f, Some(event))).collect();
            for (n, item) in items.into_iter().enumerate() {
                st.queue.insert(after + n, item);
            }
            self.log(&format!("event \"{}\" (hard) plays after the event set for the same time", event.name));
            self.save_queue(st);
            return;
        }
        // what would start from the fade on goes back to the queue; what starts before it (an earlier
        // event that is still to start) plays and is faded out like what is playing now
        let carry_on = self.cut_song(st, start.saturating_sub(fade));
        self.unschedule(st, start.saturating_sub(fade));
        let fading: Vec<u64> = st.active.iter().filter(|a| !a.outgoing).map(|a| a.deck.id).collect();
        for id in fading {
            self.send(st, Cmd::Fade { id, at: start.saturating_sub(fade), frames: fade as u32, to: 0.0, stop: true });
        }
        for a in st.active.iter_mut() {
            a.outgoing = true;
        }
        let mut items: Vec<QueueItem> = files.iter().map(|f| self.item(st, f, Some(event))).collect();
        let first = items.remove(0);
        if let Some(song) = carry_on {
            st.queue.push_front(song);   // after the break's other items
        }
        for item in items.into_iter().rev() {
            st.queue.push_front(item);
        }
        st.play = PlayState::Playing;
        self.send(st, Cmd::Pause(false));
        self.log(&format!("event \"{}\" ({}) starts at {}", event.name, if event.hard { "hard" } else { "now" }, stamp(self.time_of(start))));
        if !self.start_item(st, first, start, 0) {
            self.start_next(st, start, 0);
        }
        self.save_queue(st);
    }

    /// With `resume_after_break` on: the song on air that a break starting to fade at `cut` cuts, to carry on after
    /// it: a song (not an event's item, a voice track or a song already carrying on that is nearly done), started,
    /// with at least `RESUME_LEFT_SECONDS` left; from `RESUME_BACK_SECONDS` before the cut (its start if that is
    /// within its first seconds). Positions in the file come from the deck's first frame (cue in, trimmed silence).
    fn cut_song(&self, st: &mut State, cut: u64) -> Option<QueueItem> {
        if !self.config.lock().map(|c| c.resume_after_break).unwrap_or(false) {
            return None;
        }
        let rate = self.clock.rate as f64;
        let a = st.active.iter().rev().find(|a| !a.outgoing && a.item.event_id.is_none() && a.item.voice.is_none())?;
        let started = a.deck.started_at()?;
        if started >= cut {
            return None;
        }
        let length = a.deck.final_length().unwrap_or_else(|| a.deck.length_hint.load(Ordering::Acquire));
        let left = self.clock.seconds((started + length).saturating_sub(cut));
        if left < RESUME_LEFT_SECONDS {
            self.log(&format!("{}: {:.0} s of it left when the break began, the next song after it", a.item.title, left));
            return None;
        }
        let first = a.deck.first_frame().unwrap_or(0);
        let at = (first + (cut - started)) as f64 / rate;
        let from = at - RESUME_BACK_SECONDS;
        let (item, title) = (a.item.clone(), a.item.title.clone());
        let id = Self::new_id(st);
        let resume = (from > RESUME_BACK_SECONDS * 2.0).then_some((from * 1000.0).round() / 1000.0);
        self.log(&format!("{title}: cut by the break at {}, carries on after it from {}", minutes_seconds(at), minutes_seconds(resume.unwrap_or(0.0))));
        Some(QueueItem { id, resume, ..item })
    }

    /// Soft events due less than `SOFT_EARLY_SECONDS` after `at` (the frame the next item would start)
    /// play instead of it: otherwise a song would start a moment before one and it would wait for the
    /// whole song (RadiQ takes a play up to 120 s early).
    fn fire_soft_due(&self, st: &mut State, at: u64) {
        let until = self.time_of(at).naive_local() + Duration::milliseconds((SOFT_EARLY_SECONDS * 1000.0) as i64);
        let from = Local::now().naive_local() - Duration::seconds(LATE_GRACE_SECONDS);
        let due: Vec<(Event, NaiveDateTime)> = st
            .events
            .iter()
            .filter(|e| e.enabled && !e.hard)
            .filter_map(|e| e.next_at_or_after(from).map(|t| (e.clone(), t)))
            .filter(|(e, t)| *t <= until && st.fired.get(&e.id) != Some(t))
            .collect();
        let mut due = due;
        due.sort_by_key(|(_, t)| *t);
        for (event, t) in due {
            self.fire_soft(st, &event, t);
        }
    }

    /// A screen event: its scripts (files that aren't sound: a mention's PDF...) for the window to show at `at`.
    /// A mention from RadiQ Online is reported as aired only once the presenter has read it (`script_read`: the
    /// window's Done reading); one nobody read is missed (`Online::today_json`).
    fn show_script(&self, st: &mut State, event: &Event, at: NaiveDateTime) {
        let files: Vec<&String> = event.files.iter().filter(|f| !f.trim().is_empty() && !schedule::is_playlist(f)).collect();
        if files.is_empty() {
            self.log(&format!("event \"{}\" has nothing to play", event.name));
            return;
        }
        if event.source.as_deref() == Some("radiq") {
            // RadiQ Bridge's mention: it opens the script on its own screen (and the mic), as with every player
            return;
        }
        let id = Self::new_id(st);
        let titles: Vec<String> = event.titles.clone().filter(|t| t.len() == files.len()).unwrap_or_else(|| {
            files.iter().map(|f| std::path::Path::new(f).file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or_default()).collect()
        });
        st.scripts.push_back(json!({
            "id": id, "event_id": event.id, "name": event.name, "files": files, "titles": titles,
            "at": at.format("%Y-%m-%dT%H:%M:%S").to_string(), "category": event.category, "source": event.source,
            "key": event.key, "read": false,
        }));
        while st.scripts.len() > 20 {
            st.scripts.pop_front();
        }
        self.log(&format!("event \"{}\": a script to read on air ({})", event.name, files.len()));
    }

    /// The check before each break, every 15 s (a thread of its own, `main.rs`): each enabled RadiQ Online event
    /// (`Event::from_radiq`; not the station's own) that plays something due within `break_check_minutes`: every file there and decoding to its end (`deck::check`, kept until the file
    /// changes), and a RadiQ Online break's booked ads all in it (`Online::break_contents`). The problems go in the
    /// status (`break_checks`); each new one is logged and sent once to the silence alarm's people
    /// (`break_check_alert`); an ad not downloaded asks RadiQ Online again (a sync).
    pub fn check_breaks(engine: Arc<Engine>) {
        let mut checked: HashMap<String, (Option<std::time::SystemTime>, u64, Result<f64, String>)> = HashMap::new();
        let mut told: std::collections::HashSet<String> = std::collections::HashSet::new();
        let mut synced: std::collections::HashSet<String> = std::collections::HashSet::new();
        loop {
            let (minutes, alert_on, alert) = engine.config.lock().map(|c| (c.break_check_minutes, c.break_check_alert, c.silence_alert.clone()))
                .unwrap_or((0.0, false, Default::default()));
            if minutes <= 0.0 {
                engine.lock().break_checks.clear();
                std::thread::sleep(StdDuration::from_secs(15));
                continue;
            }
            let now = Local::now().naive_local();
            let until = now + Duration::seconds((minutes * 60.0) as i64);
            let coming: Vec<(Event, NaiveDateTime)> = engine.lock().events.iter().filter(|e| e.enabled && !e.files.is_empty() && e.from_radiq())
                .filter_map(|e| e.next_at_or_after(now).filter(|at| *at <= until).map(|at| (e.clone(), at))).collect();
            let mut found = Vec::new();
            for (event, at) in coming {
                let online = event.source.as_deref() == Some(crate::online::SOURCE);
                let (titles, left_out) = match (&event.key, online) {
                    (Some(key), true) => engine.online.break_contents(key),
                    _ => (HashMap::new(), Vec::new()),
                };
                let mut problems = Vec::new();
                for file in expand(&event.files) {
                    let meta = std::fs::metadata(&file).ok();
                    let stamp = (meta.as_ref().and_then(|m| m.modified().ok()), meta.as_ref().map(|m| m.len()).unwrap_or(0));
                    let sound = !sounds(std::slice::from_ref(&file)).is_empty();
                    let result = match checked.get(&file) {
                        Some((modified, len, result)) if (*modified, *len) == stamp => result.clone(),
                        _ => {
                            let result = if sound {
                                deck::check(&file)
                            } else if meta.is_none() {
                                Err("the file is missing".to_string())
                            } else if stamp.1 == 0 {
                                Err("the file is empty".to_string())
                            } else {
                                Ok(0.0)
                            };
                            checked.insert(file.clone(), (stamp.0, stamp.1, result.clone()));
                            result
                        }
                    };
                    if let Err(reason) = result {
                        let title = titles.get(&file.to_lowercase()).cloned()
                            .or_else(|| engine.library.display(&file)).unwrap_or_else(|| deck::title_of(&file));
                        problems.push(json!({"title": title, "file": file, "reason": reason}));
                    }
                }
                for title in &left_out {
                    problems.push(json!({"title": title, "file": null, "reason": "it isn't downloaded yet (left out of the break)"}));
                }
                if problems.is_empty() {
                    continue;
                }
                let at_text = at.format("%Y-%m-%dT%H:%M:%S").to_string();
                let mut new = Vec::new();
                for p in &problems {
                    let id = format!("{} {} {} {}", event.id, at_text, p["title"], p["reason"]);
                    if told.insert(id) {
                        new.push(format!("{}: {}", p["title"].as_str().unwrap_or(""), p["reason"].as_str().unwrap_or("")));
                    }
                }
                if !new.is_empty() {
                    let message = format!("{} at {} can't play everything: {}", event.name, at.format("%H:%M"), new.join("; "));
                    engine.log(&format!("check before the break: {message}"));
                    if alert_on {
                        engine.send_alerts(&alert, "break_problem", &message, (at - now).num_seconds() as f64);
                    }
                }
                if !left_out.is_empty() && synced.insert(format!("{} {}", event.id, at_text)) {
                    engine.online.sync_soon();   // the ad may download now
                }
                found.push(json!({"event_id": event.id, "name": event.name, "at": at_text,
                                  "in_seconds": (at - now).num_seconds(), "online": online, "problems": problems}));
            }
            engine.lock().break_checks = found;
            std::thread::sleep(StdDuration::from_secs(15));
        }
    }

    /// The break recorder: its own copy of the program (5 s of ring), its thread (`aircheck::run`).
    fn start_aircheck(&self) {
        let (producer, consumer) = rtrb::RingBuffer::<f32>::new(self.clock.rate as usize * CHANNELS * 5);
        let (sender, receiver) = std::sync::mpsc::channel();
        let (rate, data_dir) = (self.clock.rate, self.data_dir.clone());
        let started = std::thread::Builder::new().name("radiq-aircheck".into())
            .spawn(move || crate::aircheck::run(rate, consumer, receiver, move |m| log_line(&data_dir, m)));
        if started.is_ok() {
            *self.aircheck.lock().unwrap() = Some(sender);
            self.send(&mut self.lock(), Cmd::RecordTap(Box::new(producer)));
        }
    }

    /// Whether an item is part of a break to record: a RadiQ Online break's (`Event::from_radiq`), not a program's recording;
    /// a station's own (Local) events aren't recorded.
    fn recorded(&self, st: &State, event_id: Option<u64>) -> bool {
        event_id.and_then(|id| st.events.iter().find(|e| e.id == id)).is_some_and(|e| e.from_radiq() && e.category.as_deref() != Some("program"))
    }

    fn tell_aircheck(&self, msg: crate::aircheck::Msg) {
        if let Some(sender) = self.aircheck.lock().unwrap().as_ref() {
            let _ = sender.send(msg);
        }
    }

    /// A break's items starting (`drain_notes`): the recording begins with the first (`aircheck::BEFORE` earlier).
    fn aircheck_item(&self, st: &mut State, play: &Played) {
        let config = self.config.lock().map(|c| c.recordings.clone()).unwrap_or_default();
        if !config.enabled || !self.recorded(st, play.event_id) {
            return;
        }
        if !st.recording_break {
            st.recording_events.clear();
        }
        // the break's first item starts the recording; another break's item joining it adds that break's name
        if !st.recording_break || play.event_id.is_some_and(|id| !st.recording_events.contains(&id)) {
            st.recording_break = true;
            st.recording_events.extend(play.event_id);
            let name = play.event_name.clone().unwrap_or_else(|| "Break".into());
            self.tell_aircheck(crate::aircheck::Msg::Start { name, root: config.root(&self.data_dir), kbps: config.kbps });
        }
        let title = self.online.ad_title(&play.file).unwrap_or_else(|| play.title.clone());
        self.tell_aircheck(crate::aircheck::Msg::Item { title, file: play.file.clone(), start_time: play.start_time.clone() });
    }

    /// Each tick: the break over (nothing of it on air or about to start) ends its recording (`aircheck::AFTER` later);
    /// old recordings deleted every hour.
    fn watch_aircheck(&self, st: &mut State) {
        if st.recording_break {
            let going = st.active.iter().any(|a| !a.deck.finished.load(Ordering::Acquire) && !a.outgoing && self.recorded(st, a.item.event_id))
                || st.queue.front().is_some_and(|q| self.recorded(st, q.event_id) && st.active.iter().any(|a| !a.outgoing && a.deck.started_at().is_none()));
            if !going {
                st.recording_break = false;
                self.tell_aircheck(crate::aircheck::Msg::End);
            }
        }
        if st.recordings_pruned.is_none_or(|t| t.elapsed() >= StdDuration::from_secs(3600)) {
            st.recordings_pruned = Some(Instant::now());
            let config = self.config.lock().map(|c| c.recordings.clone()).unwrap_or_default();
            let gone = crate::aircheck::prune(&config.root(&self.data_dir), config.keep_days.max(1));
            if gone > 0 {
                self.log(&format!("break recordings: {gone} day(s) older than {} days deleted", config.keep_days));
            }
            let shows = self.config.lock().map(|c| c.program_recordings.clone()).unwrap_or_default();
            let gone = crate::aircheck::prune(&shows.root(&self.data_dir), shows.keep_days.max(1));
            if gone > 0 {
                self.log(&format!("program recordings: {gone} day(s) older than {} days deleted", shows.keep_days));
            }
        }
    }

    /// The shows to record: the station's own list, and RadiQ Online's timetable when it is linked (and so asked).
    fn shows(&self, config: &crate::aircheck::ShowConfig) -> Vec<crate::aircheck::Show> {
        let mut shows = config.shows.clone();
        if config.timetable && self.config.lock().map(|c| c.online.enabled).unwrap_or(false) {
            shows.extend(self.online.shows());
        }
        shows
    }

    /// Each tick: the show on air now (`aircheck::show_at`) recorded from its start to its end; a new airing (another
    /// show, or the same the next day) ends the one before. Turned off, the one under way ends.
    fn watch_shows(&self, st: &mut State) {
        let config = self.config.lock().map(|c| c.program_recordings.clone()).unwrap_or_default();
        let found = if config.enabled { crate::aircheck::show_at(&self.shows(&config), Local::now().naive_local()) } else { None };
        let key = found.as_ref().map(|(name, from, _)| format!("{name}|{from}"));
        // its part now, and the part's name, start and end
        let split = config.split_minutes as i64;
        let part_of = |name: &str, from: chrono::NaiveDateTime, minutes: u32| {
            let long = minutes as i64;
            let part = if split > 0 && long > split { (Local::now().naive_local() - from).num_minutes().clamp(0, long - 1) / split } else { 0 };
            let (begin, end) = if split > 0 && long > split {
                (from + Duration::minutes(part * split), from + Duration::minutes(((part + 1) * split).min(long)))
            } else {
                (from, from + Duration::minutes(long))
            };
            let title = if split > 0 && long > split { format!("{name} (part {})", part + 1) } else { name.to_string() };
            (part, title, begin.format("%Y-%m-%dT%H:%M:%S").to_string(), end.format("%Y-%m-%dT%H:%M:%S").to_string())
        };
        if st.show.as_ref().map(|s| &s.key) == key.as_ref() {
            // the same airing: its next part (the sound goes on into a new file at the same sample)
            if let (Some(now), Some((name, from, minutes))) = (st.show.as_mut(), found.as_ref()) {
                let (part, title, since, until) = part_of(name, *from, *minutes);
                if part != now.part {
                    self.tell_aircheck(crate::aircheck::Msg::ShowSplit { name: title.clone(), root: config.root(&self.data_dir), kbps: config.kbps });
                    self.log(&format!("program recording: \"{title}\""));
                    (now.part, now.name, now.since, now.until) = (part, title, since, until);
                }
            }
            return;
        }
        if let Some(old) = st.show.take() {
            if let Some(stop) = old.stop {
                let _ = stop.send(());
            }
            self.tell_aircheck(crate::aircheck::Msg::ShowEnd);
            self.log(&format!("program recording: \"{}\" over", old.name));
        }
        let (Some((show_name, from, minutes)), Some(key)) = (found, key) else { return };
        let (part, name, since, until) = part_of(&show_name, from, minutes);
        let root = config.root(&self.data_dir);
        let source = config.source.trim().to_string();
        *self.show_note.lock().unwrap() = None;
        if source.is_empty() {
            self.tell_aircheck(crate::aircheck::Msg::ShowStart { name: name.clone(), root, kbps: config.kbps, input: None });
            self.log(&format!("program recording: \"{name}\" (what the player plays)"));
            st.show = Some(ShowNow { key, part, name, since, until, stop: None });
            return;
        }
        // an input (the desk's program out): opened in a thread of its own (it can take a moment), which then starts the
        // take; it can't be opened: the player's own sound instead, and why
        let Some(sender) = self.aircheck.lock().unwrap().clone() else { return };
        let (stop_tx, stop_rx) = std::sync::mpsc::channel::<()>();
        let (rate, data_dir, note, kbps) = (self.clock.rate, self.data_dir.clone(), self.show_note.clone(), config.kbps);
        let take_name = name.clone();
        let _ = std::thread::Builder::new().name("radiq-show-input".into()).spawn(move || {
            let (live, _unused) = rtrb::RingBuffer::<f32>::new(CHANNELS * 64);
            let (record, consumer) = rtrb::RingBuffer::<f32>::new(rate as usize * CHANNELS * 4);
            let shared = crate::input::LiveShared::new(0.0, 0.0);
            shared.recording.store(true, Ordering::Relaxed);
            match crate::input::start(&source, rate, crate::input::Rings { live, record }, shared) {
                Ok(running) => {
                    log_line(&data_dir, &format!("program recording: \"{take_name}\" from the input \"{}\"", running.name));
                    let _ = sender.send(crate::aircheck::Msg::ShowStart { name: take_name, root, kbps, input: Some(consumer) });
                    let _ = stop_rx.recv();   // until the show is over (or the engine ends)
                    running.stop();
                }
                Err(e) => {
                    let why = format!("the input \"{source}\" couldn't be opened ({e}): recording what the player plays instead");
                    log_line(&data_dir, &format!("program recording: \"{take_name}\": {why}"));
                    *note.lock().unwrap() = Some(why);
                    let _ = sender.send(crate::aircheck::Msg::ShowStart { name: take_name, root, kbps, input: None });
                }
            }
        });
        st.show = Some(ShowNow { key, part, name, since, until, stop: Some(stop_tx) });
    }

    /// GET /api/program-recordings?date=YYYY-MM-DD (today by default): that day's program recordings, the days kept, the
    /// settings, the show being recorded now, the next one, and the PC's inputs (to record the desk's output).
    pub fn program_recordings(&self, query: &str) -> ApiResult {
        let config = self.config.lock().map(|c| c.program_recordings.clone()).unwrap_or_default();
        let root = config.root(&self.data_dir);
        let day = query.split('&').find_map(|p| p.strip_prefix("date="))
            .map(|d| chrono::NaiveDate::parse_from_str(d, "%Y-%m-%d").map_err(|_| bad("date is YYYY-MM-DD")))
            .transpose()?.unwrap_or_else(|| Local::now().date_naive());
        let mut days: Vec<String> = std::fs::read_dir(&root).into_iter().flatten().flatten()
            .map(|e| e.file_name().to_string_lossy().to_string())
            .filter(|n| chrono::NaiveDate::parse_from_str(n, "%Y-%m-%d").is_ok()).collect();
        days.sort();
        let now = self.lock().show.as_ref().map(|s| json!({"name": s.name, "since": s.since, "until": s.until}));
        // the next airing to record, a week ahead (each minute's start)
        let shows = self.shows(&config);
        let here = Local::now().naive_local();
        let next = (1..=7 * 24 * 60).map(|m| here + Duration::minutes(m)).find_map(|at| {
            crate::aircheck::show_at(&shows, at).filter(|(_, from, _)| *from > here)
                .map(|(name, from, long)| json!({"name": name, "at": from.format("%Y-%m-%dT%H:%M:%S").to_string(), "minutes": long}))
        });
        let linked = self.config.lock().map(|c| c.online.enabled).unwrap_or(false);
        let default_folder = crate::aircheck::ShowConfig { folder: None, ..config.clone() }.root(&self.data_dir);
        Ok(json!({"date": day.to_string(), "folder": root.to_string_lossy(), "default_folder": default_folder.to_string_lossy(), "days": days,
                  "recordings": crate::aircheck::list(&root, day), "settings": config, "now": now,
                  "next": if config.enabled { next } else { None }, "note": self.show_note.lock().unwrap().clone(),
                  "linked": linked, "timetable": if linked { self.online.shows() } else { Vec::new() },
                  "inputs": crate::input::list_inputs()}))
    }

    /// POST /api/program-recordings/settings `{enabled, timetable, shows: [{name, start, end, days}], source, keep_days,
    /// kbps, folder, split_minutes}`. Takes effect at the next tick (a show on air now starts recording at once).
    pub fn set_program_recordings(&self, body: &Value) -> ApiResult {
        let mut config = self.config.lock().map(|c| c.program_recordings.clone()).unwrap_or_default();
        if let Some(on) = body.get("enabled") {
            config.enabled = on.as_bool().ok_or_else(|| bad("enabled is true or false"))?;
        }
        if let Some(on) = body.get("timetable") {
            config.timetable = on.as_bool().ok_or_else(|| bad("timetable is true or false"))?;
        }
        if let Some(shows) = body.get("shows") {
            let shows: Vec<crate::aircheck::Show> = serde_json::from_value(shows.clone())
                .map_err(|_| bad("shows is a list of {name, start, end, days}"))?;
            for s in &shows {
                if s.name.trim().is_empty() {
                    return Err(bad("each show needs a name"));
                }
                let (Some(start), Some(end)) = (crate::aircheck::minutes_of(&s.start), crate::aircheck::minutes_of(&s.end)) else {
                    return Err(bad(format!("{}: its start and end are HH:MM", s.name.trim())));
                };
                if start == end {
                    return Err(bad(format!("{}: it ends when it starts", s.name.trim())));
                }
                if s.days.iter().any(|d| !(1..=7).contains(d)) {
                    return Err(bad(format!("{}: days are 1 (Monday) to 7 (Sunday)", s.name.trim())));
                }
            }
            config.shows = shows.into_iter().map(|s| crate::aircheck::Show { name: s.name.trim().to_string(), ..s }).collect();
        }
        if let Some(source) = body.get("source") {
            config.source = match source {
                Value::Null => String::new(),
                Value::String(s) => s.trim().to_string(),
                _ => return Err(bad("source is an input's name, or empty for what the player plays")),
            };
        }
        if let Some(days) = body.get("keep_days") {
            config.keep_days = days.as_u64().filter(|d| (1..=365).contains(d)).ok_or_else(|| bad("keep_days is 1 to 365"))? as u32;
        }
        if let Some(kbps) = body.get("kbps") {
            config.kbps = kbps.as_u64().filter(|k| [64, 96, 128].contains(k)).ok_or_else(|| bad("kbps is 64, 96 or 128"))? as u32;
        }
        if let Some(split) = body.get("split_minutes") {
            config.split_minutes = split.as_u64().filter(|m| *m <= 240)
                .ok_or_else(|| bad("split_minutes is 0 (one file a show) to 240"))? as u32;
        }
        if let Some(folder) = body.get("folder") {
            config.folder = match folder {
                Value::Null => None,
                Value::String(f) if f.trim().is_empty() => None,
                Value::String(f) => {
                    std::fs::create_dir_all(f.trim()).map_err(|e| bad(format!("{}: {e}", f.trim())))?;
                    Some(f.trim().to_string())
                }
                _ => return Err(bad("folder is a path, or null for the data folder")),
            };
        }
        {
            let mut c = self.config.lock().unwrap();
            c.program_recordings = config;
            c.save(&self.data_dir);
        }
        self.log("program recordings: settings changed");
        self.program_recordings("")
    }

    /// GET /api/recordings?date=YYYY-MM-DD (today by default): that day's break recordings, oldest first, and the days kept.
    pub fn recordings(&self, query: &str) -> ApiResult {
        let config = self.config.lock().map(|c| c.recordings.clone()).unwrap_or_default();
        let root = config.root(&self.data_dir);
        let day = query.split('&').find_map(|p| p.strip_prefix("date="))
            .map(|d| chrono::NaiveDate::parse_from_str(d, "%Y-%m-%d").map_err(|_| bad("date is YYYY-MM-DD")))
            .transpose()?.unwrap_or_else(|| Local::now().date_naive());
        let mut days: Vec<String> = std::fs::read_dir(&root).into_iter().flatten().flatten()
            .map(|e| e.file_name().to_string_lossy().to_string())
            .filter(|n| chrono::NaiveDate::parse_from_str(n, "%Y-%m-%d").is_ok()).collect();
        days.sort();
        Ok(json!({"date": day.to_string(), "folder": root.to_string_lossy(), "days": days,
                  "recordings": crate::aircheck::list(&root, day), "settings": config}))
    }

    /// POST /api/recordings/settings `{enabled, keep_days, folder, kbps}`.
    pub fn set_recordings(&self, body: &Value) -> ApiResult {
        let mut config = self.config.lock().map(|c| c.recordings.clone()).unwrap_or_default();
        if let Some(on) = body.get("enabled") {
            config.enabled = on.as_bool().ok_or_else(|| bad("enabled is true or false"))?;
        }
        if let Some(days) = body.get("keep_days") {
            config.keep_days = days.as_u64().filter(|d| (1..=730).contains(d)).ok_or_else(|| bad("keep_days is 1 to 730"))? as u32;
        }
        if let Some(kbps) = body.get("kbps") {
            config.kbps = kbps.as_u64().filter(|k| [32, 48, 64, 96, 128].contains(k)).ok_or_else(|| bad("kbps is 32, 48, 64, 96 or 128"))? as u32;
        }
        if let Some(folder) = body.get("folder") {
            config.folder = match folder {
                Value::Null => None,
                Value::String(f) if f.trim().is_empty() => None,
                Value::String(f) => {
                    std::fs::create_dir_all(f.trim()).map_err(|e| bad(format!("{}: {e}", f.trim())))?;
                    Some(f.trim().to_string())
                }
                _ => return Err(bad("folder is a path, or null for the data folder")),
            };
        }
        {
            let mut c = self.config.lock().unwrap();
            c.recordings = config;
            c.save(&self.data_dir);
        }
        self.log("break recordings: settings changed");
        self.recordings("")
    }

    /// GET /api/online/today, with the missed ads queued to air late (or their script on screen, not read) marked.
    pub fn online_today(&self) -> Value {
        let pending = {
            let st = self.lock();
            let key_of = |id: Option<u64>| id.and_then(|id| st.events.iter().find(|e| e.id == id))
                .filter(|e| e.source.as_deref() == Some(crate::online::SOURCE)).and_then(|e| e.key.clone());
            let mut pending = std::collections::HashSet::new();
            for item in st.queue.iter().chain(st.active.iter().filter(|a| !a.outgoing && a.deck.started_at().is_none()).map(|a| &a.item)) {
                if let Some(key) = key_of(item.event_id) {
                    pending.insert((key, item.file.to_lowercase()));
                }
            }
            for script in st.scripts.iter().filter(|s| s["read"] != json!(true)) {
                if let Some(key) = script["key"].as_str() {
                    for file in script["files"].as_array().into_iter().flatten().filter_map(|f| f.as_str()) {
                        pending.insert((key.to_string(), file.to_lowercase()));
                    }
                }
            }
            pending
        };
        self.online.today_json(&pending)
    }

    /// POST /api/online/missed/play `{plays: [{key, ad_id, detail}], now}`: RadiQ Online ads a break went without, aired
    /// late: as items of their own break's event (named "... (late)"), so each is played whole and reported to RadiQ Online
    /// as played when it starts (the break's time, the real time it aired). `now`: at once (what is playing fades, as a
    /// hard event); else next, after what is on air. A mention's script is shown again (reported at Done reading). One
    /// already reported, queued or on screen is passed over (409 when nothing is left).
    pub fn play_missed(&self, body: &Value) -> ApiResult {
        let asked = body["plays"].as_array().filter(|p| !p.is_empty()).ok_or_else(|| bad("plays: the missed ads to play"))?;
        let now_too = body["now"].as_bool().unwrap_or(false);
        let pending = self.online_today()["plays"].as_array().cloned().unwrap_or_default().into_iter()
            .filter(|p| p["status"] == "queued").map(|p| (p["key"].as_str().unwrap_or("").to_string(), p["ad_id"].as_u64(), p["detail"].as_u64())).collect::<Vec<_>>();
        let mut st = self.lock();
        let now = Local::now().naive_local();
        // by break, in the order asked
        let mut breaks: Vec<(Event, Vec<String>, Vec<String>)> = Vec::new();
        let mut passed = 0;
        for play in asked {
            let key = play["key"].as_str().unwrap_or("").to_string();
            let ad_id = play["ad_id"].as_u64().ok_or_else(|| bad("each play needs its key and ad_id"))?;
            let detail = play["detail"].as_u64();
            let Some((file, _category, _title)) = self.online.unreported(&key, ad_id, detail) else { passed += 1; continue };
            if pending.iter().any(|(k, a, d)| *k == key && *a == Some(ad_id) && (detail.is_none() || *d == detail)) {
                passed += 1;
                continue;
            }
            let Some(event) = st.events.iter().find(|e| e.key.as_deref() == Some(key.as_str()) && e.source.as_deref() == Some(crate::online::SOURCE)).cloned() else {
                passed += 1;
                continue;
            };
            let sound = !crate::schedule::sounds(std::slice::from_ref(&file)).is_empty();
            let slot = match breaks.iter().position(|(e, _, _)| e.id == event.id) {
                Some(i) => i,
                None => {
                    breaks.push((event, Vec::new(), Vec::new()));
                    breaks.len() - 1
                }
            };
            if sound { breaks[slot].1.push(file) } else { breaks[slot].2.push(file) }
        }
        if breaks.is_empty() {
            return Err((409, "nothing to play: already played, queued or no longer in today's breaks".to_string()));
        }
        let (mut queued, mut shown) = (0, 0);
        let mut later: Vec<QueueItem> = Vec::new();
        let mut first_now: Option<Event> = None;
        for (event, files, scripts) in breaks {
            let mut late = event.clone();
            late.name = format!("{} (late)", event.name);
            if !scripts.is_empty() {
                shown += scripts.len();
                self.show_script(&mut st, &Event { files: scripts, ..late.clone() }, now);
            }
            if files.is_empty() {
                continue;
            }
            queued += files.len();
            self.log(&format!("{}: {} missed ad(s) to air late, {}", event.name, files.len(), if now_too { "now" } else { "next" }));
            if now_too && first_now.is_none() {
                first_now = Some(Event { files, hard: true, ..late });   // through a hard start, now
            } else {
                later.extend(files.iter().map(|f| self.item(&mut st, f, Some(&late))).collect::<Vec<_>>());   // each its own break's
            }
        }
        // after the first break's items (with "now"), before a song the break cut (carrying on)
        let mut at = 0;
        if let Some(event) = first_now {
            let before = st.fired.get(&event.id).copied();
            self.fire_hard(&mut st, &event, now);
            match before {
                Some(at) => {
                    st.fired.insert(event.id, at);
                }
                None => {
                    st.fired.remove(&event.id);
                }
            }
            at = st.queue.iter().take_while(|q| q.event_id == Some(event.id)).count();
        }
        for (n, item) in later.into_iter().enumerate() {
            st.queue.insert(at + n, item);
        }
        self.save_queue(&st);
        Ok(json!({"queued": queued, "shown": shown, "passed": passed, "now": now_too}))
    }

    /// POST /api/scripts/{id}/read: the presenter read it (Done reading). A RadiQ Online mention is reported as
    /// aired then, at the time it was shown; once (a second read changes nothing). 404 for a script not kept.
    pub fn script_read(&self, id: u64) -> ApiResult {
        let (key, at, name) = {
            let mut st = self.lock();
            let script = st.scripts.iter_mut().find(|s| s["id"].as_u64() == Some(id)).ok_or((404, "no such script".to_string()))?;
            if script["read"] == json!(true) {
                return Ok(json!({"read": true, "reported": false}));
            }
            script["read"] = json!(true);
            let at = script["at"].as_str().and_then(|t| NaiveDateTime::parse_from_str(t, "%Y-%m-%dT%H:%M:%S").ok());
            let online = script["source"].as_str() == Some(crate::online::SOURCE);
            (script["key"].as_str().filter(|_| online).map(String::from), at, script["name"].as_str().unwrap_or("").to_string())
        };
        self.log(&format!("script read: {name}"));
        let reported = match (key, at) {
            (Some(key), Some(at)) => {
                self.online.aired(&key, at);
                true
            }
            _ => false,
        };
        Ok(json!({"read": true, "reported": reported}))
    }

    /// POST /api/scripts/dip `{db}`: the music down by `db` (-60 to 0; -60 silent) while a script is read, until
    /// `{db: 0}` (Done reading). Lifted by itself after `SCRIPT_DIP_MAX` (a window gone while it was down). Jingle
    /// buttons and the mic aren't dipped.
    pub fn set_script_dip(&self, body: &Value) -> ApiResult {
        let db = body["db"].as_f64().ok_or_else(|| bad("db (-60 to 0) is needed".to_string()))?;
        if !(-60.0..=0.0).contains(&db) {
            return Err(bad("db must be between -60 and 0".to_string()));
        }
        let mut st = self.lock();
        let level = if db <= -60.0 { 0.0 } else { 10f64.powf(db / 20.0) as f32 };
        self.send(&mut st, Cmd::ScriptDuck(level));
        let was = st.script_dip.map(|d| d.0);
        st.script_dip = (db < 0.0).then(|| (db, Instant::now() + SCRIPT_DIP_MAX));
        if was.is_none() && db < 0.0 {
            self.log(&format!("the music dips {db:.0} dB while a script is read"));
        } else if was.is_some() && db >= 0.0 {
            self.log("the music back up: the script was read");
        }
        Ok(json!({"db": st.script_dip.map(|d| d.0)}))
    }

    /// Each tick: a script dip nothing lifted comes back up by itself.
    fn watch_script_dip(&self, st: &mut State) {
        if st.script_dip.is_some_and(|d| Instant::now() >= d.1) {
            st.script_dip = None;
            self.send(st, Cmd::ScriptDuck(1.0));
            self.log("the music back up by itself: a script dip held too long");
        }
    }

    /// GET /api/scripts: the scripts shown lately (newest last).
    pub fn scripts(&self) -> Value {
        json!(self.lock().scripts.iter().cloned().collect::<Vec<_>>())
    }

    /// Puts an event's files next in the queue: they play when the current song ends.
    fn fire_soft(&self, st: &mut State, event: &Event, at: NaiveDateTime) {
        st.fired.insert(event.id, at);
        let files = sounds(&event.files);
        if files.is_empty() {
            self.show_script(st, event, at);
            return;
        }
        self.unschedule(st, 0);
        // after the events of the same moment queued before it (they fire in the list's order)
        let after = self.block_queued(st, event.id, at);
        let items: Vec<QueueItem> = files.iter().map(|f| self.item(st, f, Some(event))).collect();
        for (n, item) in items.into_iter().enumerate() {
            st.queue.insert(after + n, item);
        }
        st.play = PlayState::Playing;
        self.send(st, Cmd::Pause(false));
        self.log(&format!("event \"{}\" (soft) queued next", event.name));
        self.save_queue(st);
    }

    /// How many items at the queue's front belong to other events that fired for the same moment `at`:
    /// an event of that moment goes after them, so a block plays in the list's order.
    fn block_queued(&self, st: &State, id: u64, at: NaiveDateTime) -> usize {
        st.queue
            .iter()
            .take_while(|q| q.event_id.is_some_and(|other| other != id && st.fired.get(&other) == Some(&at)))
            .count()
    }

    fn save_queue(&self, st: &State) {
        if let Ok(text) = serde_json::to_string_pretty(&st.queue) {
            let _ = std::fs::write(self.data_dir.join("queue.json"), text);
        }
    }

    fn save_events(&self, st: &State) {
        if let Ok(text) = serde_json::to_string_pretty(&st.events) {
            let _ = std::fs::write(self.data_dir.join("events.json"), text);
        }
    }

    // --- the API ---

    pub fn status(&self) -> Value {
        let mic = self.mic_json(); // before the state's lock (start_input takes them the other way)
        let mics = self.mics_json();
        let stream = self.stream_json();
        let streams = self.streams_json();
        let st = self.lock();
        let now_frame = self.clock.now_frame();
        let on_air = st.active.iter().filter(|a| a.deck.started_at().is_some_and(|s| s <= now_frame) && !a.deck.finished.load(Ordering::Acquire)).filter(|a| !a.outgoing).last()
            .or_else(|| st.active.iter().filter(|a| a.deck.started_at().is_some()).last());
        let now = on_air.map(|a| {
            let start = a.deck.started_at().unwrap_or(now_frame);
            let length = a.deck.final_length().unwrap_or_else(|| a.deck.length_hint.load(Ordering::Acquire));
            // paused: what it has played stands still (its start moves on with the pause, buffer by buffer)
            let position = if st.play == PlayState::Paused { a.deck.consumed.load(Ordering::Relaxed) } else { now_frame.saturating_sub(start) }
                .min(length.max(1));
            json!({
                "id": a.item.id, "file": a.item.file, "title": a.item.title,
                "event_id": a.item.event_id, "event_name": a.item.event_name,
                "started": stamp(self.time_of(start)),
                "position": self.clock.seconds(position), "duration": self.clock.seconds(length),
                "remaining": self.clock.seconds(length.saturating_sub(position)),
                "gain_db": a.deck.gain_millibels.load(Ordering::Relaxed) as f64 / 100.0,
                "resumed": a.item.resume,
            })
        });
        let scheduled = st.active.iter().find(|a| !a.outgoing && a.deck.started_at().is_none());
        let next = scheduled.map(|a| &a.item).or_else(|| st.queue.front()).map(|i| json!({"id": i.id, "file": i.file, "title": i.title, "resume": i.resume}));
        let wall = Local::now().naive_local();
        let next_event = st.events.iter().filter(|e| e.enabled).filter_map(|e| e.next_at_or_after(wall).map(|at| (at, e))).min_by_key(|(at, _)| *at)
            .map(|(at, e)| json!({"id": e.id, "name": e.name, "at": at.format("%Y-%m-%dT%H:%M:%S").to_string(), "hard": e.hard, "in_seconds": (at - wall).num_milliseconds() as f64 / 1000.0}));
        let config = self.config.lock().unwrap().clone();
        let music = self.music.lock().unwrap().clone();
        // the jingles playing, [group, button] each
        let mut carts_on: Vec<[u32; 2]> = st.carts_playing.iter().filter(|c| !c.stopping).map(|c| [c.group, c.button]).collect();
        carts_on.dedup();
        json!({
            "name": "RadiQ Player",
            "version": VERSION,
            "pid": std::process::id(),
            "state": match st.play { PlayState::Playing => "playing", PlayState::Paused => "paused", PlayState::Stopped => "stopped" },
            "output": *self.output_name.lock().unwrap(),
            "output_lost": self.output_lost.load(Ordering::Acquire),
            "sample_rate": self.clock.rate,
            "underruns": self.clock.underruns.load(Ordering::Relaxed),
            "limiting_db": self.clock.limiting_db(),
            "processor": {"preset": crate::processor::PRESETS[self.processor_preset()], "reduction_db": self.clock.processor_db()},
            "limiter": config.limiter,
            "time": Local::now().format("%Y-%m-%dT%H:%M:%S%.3f").to_string(),
            "now_playing": now,
            "next": next,
            "queue_length": st.queue.len(),
            "next_event": next_event,
            "crossfade_seconds": config.crossfade_seconds,
            "volume": config.volume,
            "muted": st.muted,
            "repeat": config.repeat,
            "output_delay_ms": config.output_delay_ms,
            "level_db": self.clock.level_db(),
            "silence": self.silence_state(&st),
            "mic": mic,
            "mics": mics,
            "preview": self.preview_json(),
            "stream": stream,
            "streams": streams,
            "carts_playing": carts_on,
            "script_dip_db": st.script_dip.map(|d| d.0),
            "break_checks": st.break_checks,
            "program_recording": st.show.as_ref().map(|s| json!({"name": s.name, "since": s.since, "until": s.until})),
            "program_recordings_on": self.config.lock().map(|c| c.program_recordings.enabled).unwrap_or(false),
            "music": {
                "enabled": music.enabled,
                "clock": music.clock_at(wall).map(|c| c.name.clone()),
            },
            "last_error": st.last_error,
            "script": st.scripts.back().map(|s| json!({"id": s["id"], "at": s["at"]})),
        })
    }

    /// Ends the engine on purpose (exit code 0: the watchdog doesn't restart it). The play state is
    /// kept, so the next start plays on if it was playing; with `stop` (the window closed, the engine
    /// shut down) it is kept as stopped, so the next start waits for Play.
    pub fn quit(&self, stop: bool) -> ApiResult {
        if stop {
            let mut st = self.lock();
            st.play = PlayState::Stopped;
            st.silence.clocks_stopped = false;
            st.saved_play = Some(PlayState::Stopped);
            let _ = std::fs::write(self.data_dir.join("state.json"), json!({"playing": false}).to_string());
        }
        self.log(if stop { "quit (asked through the API): the next start waits for Play" } else { "quit (asked through the API)" });
        std::thread::spawn(|| {
            std::thread::sleep(StdDuration::from_millis(200));
            std::process::exit(0);
        });
        Ok(json!({"quitting": true}))
    }

    /// For tests (--debug): holds the state locked forever, so the engine stops answering.
    pub fn hang(self: &Engine) -> ApiResult {
        self.log("hanging (asked through POST /api/debug/hang)");
        let _held = self.lock();
        loop {
            std::thread::sleep(StdDuration::from_secs(3600));
        }
    }

    pub fn play(&self) -> ApiResult {
        let mut st = self.lock();
        st.play = PlayState::Playing;
        self.send(&mut st, Cmd::Pause(false));
        Ok(json!({"state": "playing"}))
    }

    pub fn pause(&self) -> ApiResult {
        let mut st = self.lock();
        if st.play == PlayState::Playing {
            st.play = PlayState::Paused;
            self.send(&mut st, Cmd::Pause(true));
        }
        Ok(json!({"state": "paused"}))
    }

    pub fn stop(&self) -> ApiResult {
        let mut st = self.lock();
        st.play = PlayState::Stopped;
        st.silence.clocks_stopped = false;   // stopped on purpose: not watched
        self.unschedule(&mut st, 0);
        let fade = self.clock.frames(QUICK_FADE_SECONDS) as u32;
        let now = self.clock.now_frame();
        let ids: Vec<u64> = st.active.iter().map(|a| a.deck.id).collect();
        for id in ids {
            self.send(&mut st, Cmd::Fade { id, at: now, frames: fade, to: 0.0, stop: true });
        }
        for a in st.active.iter_mut() {
            a.outgoing = true;
        }
        self.send(&mut st, Cmd::Pause(false));
        self.save_queue(&st);
        Ok(json!({"state": "stopped"}))
    }

    pub fn next(&self) -> ApiResult {
        let mut st = self.lock();
        let started = self.next_in(&mut st);
        Ok(json!({"started": started}))
    }

    fn next_in(&self, st: &mut State) -> bool {
        let mut st = st;
        self.unschedule(&mut st, 0);
        self.drop_repeat_copy(st);
        let now = self.clock.now_frame();
        let fade = self.clock.frames(QUICK_FADE_SECONDS);
        let ids: Vec<u64> = st.active.iter().filter(|a| !a.outgoing).map(|a| a.deck.id).collect();
        for id in ids {
            self.send(&mut st, Cmd::Fade { id, at: now, frames: fade as u32, to: 0.0, stop: true });
        }
        for a in st.active.iter_mut() {
            a.outgoing = true;
        }
        st.play = PlayState::Playing;
        self.send(&mut st, Cmd::Pause(false));
        self.start_next(&mut st, now + self.clock.frames(LEAD_SECONDS), 0)
    }

    pub fn silence(&self) -> Value {
        let alert = self.config.lock().unwrap().silence_alert.clone();
        let mut answer = serde_json::to_value(&alert).unwrap_or_default();
        // the password and the API key stay in config.json
        answer["email"]["has_password"] = json!(!alert.email.password.is_empty());
        answer["email"].as_object_mut().map(|o| o.remove("password"));
        answer["sms"]["has_api_key"] = json!(!alert.sms.api_key.is_empty());
        answer["sms"].as_object_mut().map(|o| o.remove("api_key"));
        answer["state"] = self.silence_state(&self.lock());
        answer
    }

    fn silence_state(&self, st: &State) -> Value {
        let now = self.clock.now_frame();
        let silent = if st.silence.watching { now.saturating_sub(self.clock.last_loud().max(st.silence.from)) } else { 0 };
        json!({"alarm": st.silence.since.is_some(), "silent_seconds": (self.clock.seconds(silent) * 10.0).round() / 10.0,
               "stream": self.stream_watch_state(st)})
    }

    pub fn set_silence(&self, mut alert: crate::config::SilenceAlert) -> ApiResult {
        alert.validate().map_err(bad)?;
        self.clock.set_silence_db(alert.threshold_db);
        {
            let mut config = self.config.lock().unwrap();
            // not sent (the API doesn't give them back): kept
            if alert.email.password.is_empty() {
                alert.email.password = config.silence_alert.email.password.clone();
            }
            if alert.sms.api_key.is_empty() && alert.sms.provider == config.silence_alert.sms.provider {
                alert.sms.api_key = config.silence_alert.sms.api_key.clone();
            }
            config.silence_alert = alert;
            config.save(&self.data_dir);
        }
        self.log("silence alert setup changed");
        self.update_listener();
        Ok(self.silence())
    }

    /// The queue; while playing, each item with `starts_at`, when it is expected on air.
    pub fn queue(&self) -> Value {
        let st = self.lock();
        let now = Local::now().naive_local();
        let starts = (st.play == PlayState::Playing).then(|| {
            let events = self.upcoming_events(&st, now, now + Duration::hours(3));
            self.timeline(&st, now, &events).0
        });
        let items: Vec<Value> = st
            .queue
            .iter()
            .enumerate()
            .map(|(i, q)| {
                let mut item = json!(q);
                item["seconds"] = json!(((self.length_of(&q.file) - q.resume.unwrap_or(0.0)).max(0.0) * 10.0).round() / 10.0);
                if let Some(at) = starts.as_ref().and_then(|s| s.get(i)) {
                    item["starts_at"] = json!(at.format("%Y-%m-%dT%H:%M:%S%.3f").to_string());
                }
                item
            })
            .collect();
        json!(items)
    }

    /// Adds files (playlists are opened) at the end, or next when `next` is set.
    #[allow(dead_code)]
    pub fn queue_add(&self, files: &[String], next: bool) -> ApiResult {
        self.queue_insert(files, next, None, None)
    }

    /// Adds `files` at the end, first (`next`), or after the queued or playing item `after`; as voice
    /// tracks with `voice`.
    pub fn queue_insert(&self, files: &[String], next: bool, after: Option<u64>, voice: Option<VoiceTrack>) -> ApiResult {
        if files.is_empty() {
            return Err(bad("no files"));
        }
        if let Some(v) = voice {
            if !(0.0..=30.0).contains(&v.overlap_before) || !(0.0..=30.0).contains(&v.overlap_after) {
                return Err(bad("overlaps are 0 to 30 s"));
            }
        }
        let expanded = expand(&with_folders(files));
        if expanded.is_empty() {
            return Err(bad("no audio files there"));
        }
        self.loudness.request(&expanded, true);
        let mut st = self.lock();
        let items: Vec<QueueItem> = expanded
            .iter()
            .map(|f| {
                let mut item = self.item(&mut st, f, None);
                if voice.is_some() {
                    item.voice = voice;
                    item.category = Some("Voice track".into());
                }
                item
            })
            .collect();
        let count = items.len();
        if let Some(after) = after {
            // after a deck on air or about to start: what is scheduled after it comes back to the queue
            let in_active = st.active.iter().any(|a| a.item.id == after);
            if in_active {
                self.unschedule(&mut st, 0);
            }
            let position = match st.queue.iter().position(|q| q.id == after) {
                Some(i) => i + 1,
                None if in_active => 0,
                None => return Err((404, format!("{after} is not in the queue"))),
            };
            for (k, item) in items.into_iter().enumerate() {
                st.queue.insert(position + k, item);
            }
            st.edited = true;
            self.save_queue(&st);
            return Ok(json!({"added": count}));
        }
        if next {
            self.unschedule(&mut st, 0);
            for item in items.into_iter().rev() {
                st.queue.push_front(item);
            }
        } else {
            st.queue.extend(items);
        }
        st.edited = true;
        self.save_queue(&st);
        Ok(json!({"added": count}))
    }

    /// Plays a queued item now: what is on air fades out quickly and it starts (as Next), playing
    /// from a stop or a pause too.
    pub fn queue_play(&self, id: u64) -> ApiResult {
        let mut st = self.lock();
        // an item already scheduled to start comes back to the queue first
        self.unschedule(&mut st, 0);
        let Some(i) = st.queue.iter().position(|q| q.id == id) else {
            return Err((404, "not in the queue".into()));
        };
        if let Some(item) = st.queue.remove(i) {
            self.log(&format!("played now by hand: {}", item.title));
            st.queue.push_front(item);
        }
        st.edited = true;
        let started = self.next_in(&mut st);
        Ok(json!({"started": started}))
    }

    /// The engine log's lines after byte `after` (none: the last `limit`), and where it ends now (to
    /// ask for what comes next).
    pub fn log_lines(&self, after: Option<u64>, limit: usize) -> ApiResult {
        use std::io::{Read, Seek, SeekFrom};
        let limit = limit.clamp(1, 2000);
        let path = self.data_dir.join("engine.log");
        let Ok(mut file) = std::fs::File::open(&path) else {
            return Ok(json!({"lines": [], "end": 0}));
        };
        let end = file.metadata().map(|m| m.len()).unwrap_or(0);
        // a log made new (smaller than where the reader was): from its start
        let from = match after {
            Some(a) if a <= end => a,
            Some(_) => 0,
            None => end.saturating_sub(256 * 1024),
        };
        let from = from.max(end.saturating_sub(4 * 1024 * 1024));
        let mut bytes = Vec::new();
        if file.seek(SeekFrom::Start(from)).is_ok() {
            let _ = file.take(end - from).read_to_end(&mut bytes);
        }
        let text = String::from_utf8_lossy(&bytes);
        let mut lines: Vec<&str> = text.lines().collect();
        // a tail read starts in the middle of a line: that part is left out
        if after.is_none() && from > 0 && !lines.is_empty() {
            lines.remove(0);
        }
        // a line still being written (no newline yet) waits for the next read
        let mut through = end;
        if !text.ends_with('\n') {
            if let Some(last) = lines.pop() {
                through = end - last.len() as u64;
            }
        }
        let skip = lines.len().saturating_sub(limit);
        let lines: Vec<Value> = lines[skip..]
            .iter()
            .map(|line| match line.get(..23).filter(|t| t.as_bytes().get(4) == Some(&b'-')) {
                Some(time) => json!({"time": time, "text": line[23..].trim_start()}),
                None => json!({"time": null, "text": line}),
            })
            .collect();
        Ok(json!({"lines": lines, "end": through}))
    }

    /// A line in the engine log from the window (it opened, for example).
    pub fn log_from_window(&self, body: &Value) -> ApiResult {
        let Some(message) = body["message"].as_str().map(str::trim).filter(|m| !m.is_empty()) else {
            return Err(bad("message is missing"));
        };
        let message: String = message.chars().filter(|c| !c.is_control()).take(200).collect();
        self.log(&format!("window: {message}"));
        Ok(json!({"logged": true}))
    }

    pub fn queue_remove(&self, id: u64) -> ApiResult {
        let mut st = self.lock();
        let Some(i) = st.queue.iter().position(|q| q.id == id) else {
            return Err((404, "not in the queue".into()));
        };
        if let Some(item) = st.queue.remove(i) {
            st.removed.push_back((library::key(&item.file), Local::now().naive_local()));
            if st.removed.len() > 50 {
                st.removed.pop_front();
            }
        }
        st.edited = true;
        self.save_queue(&st);
        Ok(json!({"removed": id}))
    }

    pub fn queue_clear(&self) -> ApiResult {
        let mut st = self.lock();
        self.unschedule(&mut st, 0);
        st.queue.clear();
        self.save_queue(&st);
        Ok(json!({"cleared": true}))
    }

    /// The events, each with its next start (`next_at`, `in_seconds`; null when it won't run again) and
    /// `plays: false` for a screen event.
    pub fn events(&self) -> Value {
        let st = self.lock();
        let wall = Local::now().naive_local();
        let list: Vec<Value> = st
            .events
            .iter()
            .map(|e| {
                let mut value = json!(e);
                let next = if e.enabled { e.next_at_or_after(wall) } else { None };
                value["next_at"] = json!(next.map(|at| at.format("%Y-%m-%dT%H:%M:%S").to_string()));
                value["in_seconds"] = json!(next.map(|at| (at - wall).num_milliseconds() as f64 / 1000.0));
                value["plays"] = json!(e.files.iter().any(|f| schedule::is_playlist(f) || schedule::is_sound(f)));
                value
            })
            .collect();
        json!(list)
    }

    pub fn add_event(&self, mut event: Event) -> ApiResult {
        event.validate().map_err(bad)?;
        if event.source.as_deref() == Some(crate::online::DESKTOP_SOURCE) && self.config.lock().unwrap().online.enabled {
            return Err((409, "this player gets its ad breaks from RadiQ Online directly (Settings › RadiQ Online): RadiQ Bridge's \
                              would air every ad twice. Turn off RadiQ Bridge's link to this player".into()));
        }
        if event.source.as_deref() == Some(crate::online::SOURCE) {
            return Err(bad("events from RadiQ Online are made by the player itself"));
        }
        self.loudness.request(&sounds(&event.files), true);
        let mut st = self.lock();
        event.id = Self::new_id(&mut st);
        let id = event.id;
        // a time already passed today waits for its next day
        let now = Local::now().naive_local();
        if let Some(at) = event.next_at_or_after(now - Duration::seconds(LATE_GRACE_SECONDS)) {
            if at < now {
                st.fired.insert(id, at);
            }
        }
        st.events.push(event);
        self.save_events(&st);
        Ok(json!({"id": id}))
    }

    /// Changes an event: it keeps its id (and who made it and its category, if the change leaves them out).
    /// Its time is looked at afresh: a new time already passed today waits for its next day.
    pub fn update_event(&self, id: u64, mut event: Event) -> ApiResult {
        event.validate().map_err(bad)?;
        self.loudness.request(&sounds(&event.files), true);
        let mut st = self.lock();
        let Some(old) = st.events.iter().position(|e| e.id == id) else {
            return Err((404, "no such event".into()));
        };
        if st.events[old].source.as_deref() == Some(crate::online::SOURCE) {
            return Err((409, "this break comes from RadiQ Online: change it there (the next sync brings it)".into()));
        }
        event.id = id;
        if event.source.is_none() {
            event.source = st.events[old].source.clone();
        }
        if event.category.is_none() {
            event.category = st.events[old].category.clone();
        }
        st.fired.remove(&id);
        let now = Local::now().naive_local();
        if let Some(at) = event.next_at_or_after(now - Duration::seconds(LATE_GRACE_SECONDS)) {
            if at < now {
                st.fired.insert(id, at);
            }
        }
        st.events[old] = event;
        self.save_events(&st);
        Ok(json!({"id": id}))
    }

    /// Puts the events in this order (ids; any left out keep their order after them). Events set for the
    /// same moment play in the list's order.
    pub fn order_events(&self, ids: &[u64]) -> ApiResult {
        let mut st = self.lock();
        let mut rest = std::mem::take(&mut st.events);
        let mut ordered = Vec::with_capacity(rest.len());
        for id in ids {
            if let Some(i) = rest.iter().position(|e| e.id == *id) {
                ordered.push(rest.remove(i));
            }
        }
        ordered.extend(rest);
        st.events = ordered;
        self.save_events(&st);
        Ok(json!({"ids": st.events.iter().map(|e| e.id).collect::<Vec<_>>()}))
    }

    /// RadiQ Online's breaks as the engine's events (`source` online::SOURCE, found again by `key`): the ones
    /// unchanged keep their id, changed ones are updated, the rest added or removed. While the link is on, RadiQ
    /// Desktop's events are turned off (they would air every ad twice); returns how many were.
    /// Every file the engine may still play or show: its events', the queue's, what is on air, the jingles playing and
    /// the scripts (RadiQ Online's unused ad files are never these).
    pub fn files_in_use(&self) -> std::collections::HashSet<String> {
        let st = self.lock();
        let mut files: std::collections::HashSet<String> = st.events.iter().flat_map(|e| e.files.iter().cloned()).collect();
        files.extend(st.queue.iter().map(|q| q.file.clone()));
        files.extend(st.active.iter().map(|a| a.item.file.clone()));
        files.extend(st.carts_playing.iter().map(|c| c.file.clone()));
        for script in &st.scripts {
            files.extend(script["files"].as_array().into_iter().flatten().filter_map(|f| f.as_str().map(String::from)));
        }
        files
    }

    /// Returns RadiQ Desktop's events turned off, and the names of the new events (today's and tomorrow's, with their time).
    pub fn set_online_events(&self, wanted: Vec<Event>) -> (usize, Vec<String>) {
        let mut files = Vec::new();
        let mut new_events = Vec::new();
        let mut st = self.lock();
        let now = Local::now().naive_local();
        let mut changed = false;
        let wanted_keys: std::collections::HashSet<String> = wanted.iter().filter_map(|e| e.key.clone()).collect();
        let before = st.events.len();
        let gone: Vec<u64> = st.events.iter()
            .filter(|e| e.source.as_deref() == Some(crate::online::SOURCE) && !e.key.as_ref().is_some_and(|k| wanted_keys.contains(k)))
            .map(|e| e.id).collect();
        st.events.retain(|e| !gone.contains(&e.id));
        for id in &gone {
            st.fired.remove(id);
        }
        changed |= st.events.len() != before;
        for mut event in wanted {
            let found = st.events.iter().position(|e| e.source.as_deref() == Some(crate::online::SOURCE) && e.key == event.key);
            match found {
                Some(i) => {
                    event.id = st.events[i].id;
                    if st.events[i] != event {
                        files.extend(sounds(&event.files));
                        st.events[i] = event;
                        changed = true;
                    }
                }
                None => {
                    event.id = Self::new_id(&mut st);
                    // a break whose time already passed: played at once if it came only just late (booked shortly
                    // before its time), else not (it is missed: Ads today plays it late by hand)
                    let next = event.next_at_or_after(now - Duration::seconds(ARRIVED_LATE_SECONDS));
                    match next {
                        Some(at) if at < now && event.enabled => {
                            st.arrived_late.push((event.id, at));
                            self.log(&format!("RadiQ Online: new: \"{}\" at {}, {} s ago: it plays now", event.name, at.format("%H:%M:%S"), (now - at).num_seconds()));
                            new_events.push(format!("{} (now)", event.name));
                        }
                        Some(at) if at.date() <= now.date() + Duration::days(1) => {
                            self.log(&format!("RadiQ Online: new: \"{}\" at {}", event.name, at.format("%Y-%m-%d %H:%M")));
                            let day = if at.date() == now.date() { "" } else { " tomorrow" };
                            let name = if event.name.contains(&at.format("%H:%M").to_string()) { event.name.clone() } else { format!("{} {}", event.name, at.format("%H:%M")) };
                            new_events.push(format!("{name}{day}"));
                        }
                        _ => {
                            if let Some(at) = event.next_at_or_after(now - Duration::days(1)).filter(|at| *at < now) {
                                st.fired.insert(event.id, at);
                            }
                        }
                    }
                    files.extend(sounds(&event.files));
                    st.events.push(event);
                    changed = true;
                }
            }
        }
        let mut desktop_off = 0;
        for event in st.events.iter_mut().filter(|e| e.source.as_deref() == Some(crate::online::DESKTOP_SOURCE) && e.enabled) {
            event.enabled = false;
            desktop_off += 1;
        }
        if desktop_off > 0 {
            changed = true;
            self.log(&format!("RadiQ Online is linked directly: {desktop_off} of RadiQ Bridge's events turned off (every ad would air twice)"));
        }
        if changed {
            self.save_events(&st);
        }
        drop(st);
        self.loudness.request(&files, true);
        (desktop_off, new_events)
    }

    /// The link turned off: its breaks go (RadiQ Desktop's events, turned off by it, come back on).
    fn drop_online_events(&self) {
        let mut st = self.lock();
        let gone: Vec<u64> = st.events.iter().filter(|e| e.source.as_deref() == Some(crate::online::SOURCE)).map(|e| e.id).collect();
        st.events.retain(|e| !gone.contains(&e.id));
        for id in &gone {
            st.fired.remove(id);
        }
        let mut back = 0;
        for event in st.events.iter_mut().filter(|e| e.source.as_deref() == Some(crate::online::DESKTOP_SOURCE) && !e.enabled) {
            event.enabled = true;
            back += 1;
        }
        if !gone.is_empty() || back > 0 {
            self.save_events(&st);
            self.log(&format!("RadiQ Online unlinked: {} of its breaks removed{}", gone.len(),
                              if back > 0 { format!(", {back} of RadiQ Bridge's events back on") } else { String::new() }));
        }
    }

    /// RadiQ Online's breaks coming before `until` and when each is expected on air: a hard one at its time; a soft
    /// one once queued where the queue's timeline has it, before that at the first song's end from its time.
    pub fn online_air_times(&self, until: NaiveDateTime) -> Vec<(String, NaiveDateTime)> {
        let st = self.lock();
        let now = Local::now().naive_local();
        let playing = st.play == PlayState::Playing;
        let (starts, end) = if playing {
            let events = self.upcoming_events(&st, now, now + Duration::hours(3));
            self.timeline(&st, now, &events)
        } else {
            (Vec::new(), now)
        };
        let mut out = Vec::new();
        for event in st.events.iter().filter(|e| e.enabled && e.source.as_deref() == Some(crate::online::SOURCE) && e.category.as_deref() == Some("jingle")) {
            let Some(key) = event.key.clone() else { continue };
            // already on air: nothing to correct
            if st.active.iter().any(|a| a.item.event_id == Some(event.id) && a.deck.started_at().is_some_and(|s| s <= self.clock.now_frame())) {
                continue;
            }
            if let Some(i) = st.queue.iter().position(|q| q.event_id == Some(event.id)) {
                if let Some(at) = starts.get(i) {
                    out.push((key, *at));
                }
                continue;
            }
            let Some(at) = event.next_at_or_after(now) else { continue };
            if at > until || st.fired.get(&event.id) == Some(&at) {
                continue;
            }
            let expected = if event.hard || !playing { at } else { starts.iter().chain(std::iter::once(&end)).copied().find(|s| *s >= at).unwrap_or(at) };
            out.push((key, expected));
        }
        out
    }

    /// /api/online/phone/...: RadiQ OnAir through the engine (online::phone).
    pub fn online_phone(&self, method: &str, path: &str, query: &str, body: &str) -> ApiResult {
        let config = self.config.lock().unwrap().online.clone();
        let body: Option<Value> = if body.trim().is_empty() { None } else { Some(serde_json::from_str(body).map_err(|e| bad(e.to_string()))?) };
        let (code, answer) = crate::online::phone(&config, method, path, query, body.as_ref());
        if code == 200 { Ok(answer) } else { Err((code, answer["error"].as_str().unwrap_or("RadiQ Online refused it").to_string())) }
    }

    /// GET /api/online/phone/recordings/{call}: a call's recording saved on this PC, to play or queue.
    pub fn online_recording(&self, call: &str) -> ApiResult {
        let config = self.config.lock().unwrap().online.clone();
        let path = crate::online::recording(&config, &self.data_dir.join("online"), call)?;
        Ok(json!({"path": path}))
    }

    /// GET /api/backups: the settings, the folder's backups (newest first), the last restore's result.
    pub fn backups_json(&self) -> Value {
        let config = self.config.lock().unwrap().backup.clone();
        let folder = crate::backup::folder(&config, &self.data_dir);
        json!({
            "folder": folder.to_string_lossy(), "custom_folder": config.folder, "daily": config.daily,
            "include_media": config.include_media, "backups": crate::backup::list(&folder),
            "last_restore": crate::backup::last_restore(&self.data_dir),
        })
    }

    /// POST /api/backups: {folder (empty: the data folder's), daily, include_media}.
    pub fn set_backup(&self, mut backup: crate::backup::BackupConfig) -> ApiResult {
        backup.folder = backup.folder.map(|f| f.trim().to_string()).filter(|f| !f.is_empty());
        if let Some(f) = &backup.folder {
            let path = std::path::Path::new(f);
            if !path.is_absolute() {
                return Err(bad("the backup folder is a full path (e.g. D:\\RadiQ backups)"));
            }
            std::fs::create_dir_all(path).map_err(|e| bad(format!("can't use {f}: {e}")))?;
        }
        {
            let mut config = self.config.lock().unwrap();
            config.backup = backup;
            config.save(&self.data_dir);
        }
        Ok(self.backups_json())
    }

    /// POST /api/backups/make.
    pub fn make_backup(&self) -> ApiResult {
        let config = self.config.lock().unwrap().backup.clone();
        let made = crate::backup::make(&self.data_dir, &config, "manual").map_err(|e| (500, e))?;
        self.log(&format!("backup made: {}", made["name"].as_str().unwrap_or("")));
        Ok(made)
    }

    /// POST /api/backups/restore {name}: staged for the next start (the window restarts the engine).
    pub fn restore_backup(&self, body: &Value) -> ApiResult {
        let name = body["name"].as_str().ok_or_else(|| bad("name: the backup to restore"))?;
        let config = self.config.lock().unwrap().backup.clone();
        let staged = crate::backup::stage_restore(&self.data_dir, &config, name).map_err(bad)?;
        self.log(&format!("restore of {name} staged: it is put in place when the engine starts again"));
        Ok(staged)
    }

    /// GET /api/online: the settings (the key never given back: `has_key`) and the link's state.
    pub fn online_json(&self) -> Value {
        let config = self.config.lock().unwrap().online.clone();
        let mut answer = serde_json::to_value(&config).unwrap_or_default();
        answer["has_key"] = json!(!config.api_key.is_empty());
        answer.as_object_mut().map(|o| o.remove("api_key"));
        answer["state"] = self.online.state_json(&config);
        answer
    }

    /// POST /api/online: saves the settings (a key left out is kept) and syncs at once when linked.
    pub fn set_online(&self, mut online: crate::online::OnlineConfig) -> ApiResult {
        let (was, other_account) = {
            let config = self.config.lock().unwrap();
            if online.api_key.trim().is_empty() {
                online.api_key = config.online.api_key.clone();
            }
            (config.online.enabled, config.online.api_url != online.api_url || config.online.station != online.station)
        };
        online.validate().map_err(bad)?;
        {
            let mut config = self.config.lock().unwrap();
            config.online = online.clone();
            config.save(&self.data_dir);
        }
        if other_account {
            self.online.forget_station(); // another station's name and logo aren't shown for this one
        }
        if online.enabled {
            self.log(if was { "RadiQ Online settings changed" } else { "RadiQ Online linked directly" });
            self.online.sync_soon();
        } else if was {
            self.drop_online_events();
        }
        Ok(self.online_json())
    }

    /// POST /api/online/test: these settings (or the saved ones; the saved key when none is given) reach the station.
    pub fn test_online(&self, body: &Value) -> ApiResult {
        let mut online = self.config.lock().unwrap().online.clone();
        if body.is_object() && !body.as_object().unwrap().is_empty() {
            let mut given: crate::online::OnlineConfig = serde_json::from_value(body.clone()).map_err(|e| bad(e.to_string()))?;
            if given.api_key.trim().is_empty() {
                given.api_key = online.api_key.clone();
            }
            online = given;
        }
        Ok(crate::online::test(&online))
    }

    /// POST /api/online/import-ads {ads: [{id, url, file}]}: an earlier RadiQ's ad files copied in (`online::import_files`),
    /// so linking with its account doesn't download them again.
    pub fn import_online_ads(&self, body: &Value) -> ApiResult {
        let ads = body["ads"].as_array().ok_or_else(|| bad("ads: a list of {id, url, file}"))?;
        let (copied, had, problems) = crate::online::import_files(&self.data_dir.join("online"), ads);
        self.log(&format!("RadiQ Online: an earlier RadiQ's ad files: {copied} copied, {had} here already, {} not used", problems.len()));
        for problem in problems.iter().take(20) {
            self.log(&format!("RadiQ Online: not imported: {problem}"));
        }
        Ok(json!({"copied": copied, "had": had, "problems": problems}))
    }

    pub fn sync_online(&self) -> ApiResult {
        if !self.config.lock().unwrap().online.enabled {
            return Err((409, "RadiQ Online isn't linked (Settings › RadiQ Online)".into()));
        }
        self.online.sync_soon();
        Ok(json!({"syncing": true}))
    }

    pub fn delete_event(&self, id: u64) -> ApiResult {
        let mut st = self.lock();
        if st.events.iter().any(|e| e.id == id && e.source.as_deref() == Some(crate::online::SOURCE)) {
            return Err((409, "this break comes from RadiQ Online: change it there (the next sync brings it)".into()));
        }
        let before = st.events.len();
        st.events.retain(|e| e.id != id);
        if st.events.len() == before {
            return Err((404, "no such event".into()));
        }
        st.fired.remove(&id);
        self.save_events(&st);
        Ok(json!({"deleted": id}))
    }

    /// Runs an event now, as a hard start.
    pub fn run_event(&self, id: u64) -> ApiResult {
        let mut st = self.lock();
        let event = st.events.iter().find(|e| e.id == id).cloned().ok_or((404, "no such event".to_string()))?;
        let now = Local::now().naive_local();
        let mut now_event = event.clone();
        now_event.hard = true;
        self.fire_hard(&mut st, &now_event, now);
        // its scheduled time today still runs
        st.fired.remove(&id);
        if let Some(at) = event.next_at_or_after(now - Duration::seconds(LATE_GRACE_SECONDS)) {
            if at <= now {
                st.fired.insert(id, at);
            }
        }
        Ok(json!({"running": id}))
    }

    /// The latest plays, newest first.
    pub fn played(&self, limit: usize) -> Value {
        let st = self.lock();
        json!(st.played.iter().rev().take(limit).cloned().collect::<Vec<_>>())
    }

    /// Mic `i` (0 = mic 1).
    fn side(&self, i: usize) -> &Mutex<InputSide> {
        if i == 0 { &self.input } else { &self.more_inputs[i - 1] }
    }

    /// Mic `i`'s setup, if it is set up (mic 1 always is).
    fn input_config(&self, i: usize) -> Option<crate::config::InputConfig> {
        let c = self.config.lock().unwrap();
        if i == 0 { Some(c.input.clone()) } else { c.more_inputs.get(i - 1).cloned() }
    }

    /// What mic `i` is called: its name, or "Mic 2" and so on.
    fn mic_name(i: usize, config: &crate::config::InputConfig) -> String {
        if config.name.trim().is_empty() { format!("Mic {}", i + 1) } else { config.name.trim().to_string() }
    }

    /// The on-air processor's preset (an index in `processor::PRESETS`).
    fn processor_preset(&self) -> usize {
        let name = self.config.lock().map(|c| c.processor.clone()).unwrap_or_default();
        crate::processor::PRESETS.iter().position(|p| *p == name).unwrap_or(0)
    }

    /// (Re)starts every input from the config; the mics stay as they were (open or closed).
    pub fn start_input(&self) {
        for i in 0..crate::audio::MAX_INPUTS {
            self.start_input_if(i, false);
        }
    }

    /// (Re)starts mic `i`; `failed_only`: only if it is still failed once it is this call's turn. A mic
    /// no longer set up is stopped and closed.
    fn start_input_if(&self, i: usize, failed_only: bool) {
        // one start at a time (the retry thread and a settings change could meet)
        static STARTING: Mutex<()> = Mutex::new(());
        let _turn = STARTING.lock().unwrap_or_else(|p| p.into_inner());
        let side = self.side(i);
        if failed_only {
            let input = side.lock().unwrap();
            if !(input.shared.lost.load(Ordering::Acquire) || input.running.is_none()) {
                return;
            }
        }
        let set_up = self.input_config(i);
        let config = set_up.clone().unwrap_or_default();
        let shared = {
            let mut input = side.lock().unwrap();
            if let Some(running) = input.running.take() {
                running.stop();
            }
            input.shared.set(config.gain_db, config.duck_db);
            input.shared.set_processing(&config);
            input.shared.lost.store(false, Ordering::Release);
            if set_up.is_none() {
                input.shared.open.store(false, Ordering::Release);
            }
            input.shared.clone()
        };
        let Some(device) = config.device.clone() else {
            self.send(&mut self.lock(), Cmd::Live(i, None));
            side.lock().unwrap().error = None;
            return;
        };
        let (producer, consumer) = rtrb::RingBuffer::<f32>::new(self.clock.rate as usize * CHANNELS);
        // voice tracks are recorded from mic 1 only
        let record_size = if i == 0 { self.clock.rate as usize * CHANNELS * 10 } else { CHANNELS };
        let (record_producer, record_consumer) = rtrb::RingBuffer::<f32>::new(record_size);
        shared.recording.store(false, Ordering::Release);
        let rings = crate::input::Rings { live: producer, record: record_producer };
        let label = if i == 0 { "input".to_string() } else { format!("input {}", i + 1) };
        match crate::input::start(&device, self.clock.rate, rings, shared.clone()) {
            Ok(running) => {
                if i == 0 {
                    side.lock().unwrap().record = Some(record_consumer);
                }
                self.send(&mut self.lock(), Cmd::Live(i, Some(Live::new(consumer, shared))));
                let had_error = {
                    let mut input = side.lock().unwrap();
                    let had = input.error.take();
                    self.log(&format!("{label}: {}", running.name));
                    input.running = Some(running);
                    had
                };
                if had_error.is_some() {
                    self.log(&format!("{label} back"));
                }
            }
            Err(error) => {
                let mut input = side.lock().unwrap();
                if input.error.as_deref() != Some(error.as_str()) {
                    self.log(&format!("{label}: {error}"));
                }
                input.error = Some(error);
            }
        }
    }

    /// The streaming servers set up: the first (`stream`), then `more_streams`.
    fn stream_configs(&self) -> Vec<crate::stream::StreamConfig> {
        let c = self.config.lock().unwrap();
        std::iter::once(c.stream.clone()).chain(c.more_streams.iter().cloned()).collect()
    }

    /// (Re)starts streaming to every server turned on (and stops the others): each gets its own copy
    /// of the program, encoder and connection.
    pub fn start_stream(&self) {
        static STARTING: Mutex<()> = Mutex::new(());
        let _turn = STARTING.lock().unwrap_or_else(|p| p.into_inner());
        let configs = self.stream_configs();
        let old = std::mem::take(&mut *self.streamers.lock().unwrap());
        for streamer in old {
            streamer.stop();
        }
        let title = self.on_air_title.lock().unwrap().clone();
        let shared: Vec<Arc<crate::stream::StreamShared>> = configs
            .iter()
            .map(|_| {
                let s = Arc::new(crate::stream::StreamShared::default());
                if let Some(t) = &title {
                    s.set_title(t);
                }
                s
            })
            .collect();
        let mut producers = Vec::new();
        let mut started = Vec::new();
        for (config, state) in configs.into_iter().zip(&shared) {
            if !config.enabled {
                continue;
            }
            let (producer, consumer) = rtrb::RingBuffer::<f32>::new(self.clock.rate as usize * CHANNELS * 5);
            producers.push(producer);
            let data_dir = self.data_dir.clone();
            started.push(crate::stream::start(config, self.clock.rate, consumer, state.clone(), move |m| log_line(&data_dir, m)));
        }
        *self.stream_shared.lock().unwrap() = shared;
        self.send(&mut self.lock(), Cmd::Taps(Box::new(producers)));
        *self.streamers.lock().unwrap() = started;
    }

    /// Each server's state, in the order they are set up.
    fn streams_json(&self) -> Vec<Value> {
        let configs = self.stream_configs();
        let shared = self.stream_shared.lock().unwrap().clone();
        configs
            .iter()
            .enumerate()
            .map(|(i, config)| {
                let state = shared.get(i).filter(|_| config.enabled);
                json!({
                    "enabled": config.enabled,
                    "server": config.server(),
                    "format": config.format,
                    "connected": state.is_some_and(|s| s.connected.load(Ordering::Acquire)),
                    "since": state.and_then(|s| s.since.lock().unwrap().clone()),
                    "bytes": state.map(|s| s.bytes.load(Ordering::Relaxed)).unwrap_or(0),
                    "error": state.and_then(|s| s.error.lock().unwrap().clone()),
                    "listeners": state.and_then(|s| *s.listeners.lock().unwrap()).map(|l| l.0),
                    "peak_listeners": state.and_then(|s| *s.listeners.lock().unwrap()).and_then(|l| l.1),
                })
            })
            .collect()
    }

    /// The first server's state (as before there were several).
    fn stream_json(&self) -> Value {
        let mut first = self.streams_json().into_iter().next().unwrap_or_default();
        if let Some(map) = first.as_object_mut() {
            map.remove("server");
        }
        first
    }

    /// A server's setup for the API: the password left out.
    fn stream_setup_json(config: &crate::stream::StreamConfig) -> Value {
        let mut answer = serde_json::to_value(config).unwrap_or_default();
        answer["password_set"] = json!(!config.password.is_empty());
        if let Some(map) = answer.as_object_mut() {
            map.remove("password");
        }
        answer
    }

    /// Every streaming server's setup (no passwords) and state.
    pub fn streams(&self) -> Value {
        let states = self.streams_json();
        let list: Vec<Value> = self
            .stream_configs()
            .iter()
            .zip(states)
            .map(|(config, state)| {
                let mut answer = Self::stream_setup_json(config);
                answer["state"] = state;
                answer
            })
            .collect();
        json!({"servers": list})
    }

    /// Saves the streaming servers (1 to 4; a missing password keeps the one saved for the same server,
    /// or for that place in the list) and (re)starts them.
    pub fn set_streams(self: &Arc<Self>, value: Value) -> ApiResult {
        let list = value.get("servers").and_then(|s| s.as_array()).cloned().ok_or_else(|| bad("servers is a list of streaming servers"))?;
        if list.is_empty() || list.len() > MAX_STREAMS {
            return Err(bad(format!("1 to {MAX_STREAMS} servers")));
        }
        let old = self.stream_configs();
        let mut configs = Vec::new();
        for (i, mut server) in list.into_iter().enumerate() {
            let keep_password = server.get("password").is_none_or(|p| p.is_null());
            if keep_password {
                server["password"] = json!("");
            }
            let mut config: crate::stream::StreamConfig = serde_json::from_value(server).map_err(|e| (400, format!("server {}: bad JSON: {e}", i + 1)))?;
            if keep_password {
                // the same server's password (it may have moved in the list), else the one in its place
                let same = |o: &&crate::stream::StreamConfig| {
                    o.kind == config.kind && o.host == config.host && o.port == config.port && (o.kind != "icecast" || o.mount == config.mount)
                };
                config.password = old.iter().find(same).or(old.get(i)).map(|o| o.password.clone()).unwrap_or_default();
            }
            config.validate().map_err(|e| bad(format!("server {}: {e}", i + 1)))?;
            configs.push(config);
        }
        {
            let mut c = self.config.lock().unwrap();
            c.stream = configs.remove(0);
            c.more_streams = configs;
            c.save(&self.data_dir);
        }
        self.log("streaming servers changed");
        let engine = self.clone();
        let _ = std::thread::Builder::new().name("radiq-stream-start".into()).spawn(move || engine.start_stream());
        Ok(self.streams())
    }

    /// The (first) streaming server's setup (the password left out) and its state.
    pub fn stream(&self) -> Value {
        let config = self.config.lock().unwrap().stream.clone();
        let mut answer = Self::stream_setup_json(&config);
        answer["state"] = self.stream_json();
        answer
    }

    /// Saves the streaming setup and (re)starts it; a missing password keeps the one saved.
    pub fn set_stream(self: &Arc<Self>, mut value: Value) -> ApiResult {
        let old = self.config.lock().unwrap().stream.clone();
        if value.get("password").is_none_or(|p| p.is_null()) {
            value["password"] = json!(old.password);
        }
        let config: crate::stream::StreamConfig = serde_json::from_value(value).map_err(|e| (400, format!("bad JSON: {e}")))?;
        config.validate().map_err(bad)?;
        {
            let mut c = self.config.lock().unwrap();
            c.stream = config;
            c.save(&self.data_dir);
        }
        self.log("stream setup changed");
        // in the background: ending a connection attempt can take a few seconds
        let engine = self.clone();
        let _ = std::thread::Builder::new().name("radiq-stream-start".into()).spawn(move || engine.start_stream());
        Ok(self.stream())
    }

    /// Starts recording a voice track from the input (heard on air or not: the mic doesn't have to
    /// be open) into the data folder's voicetracks folder.
    // --- the preview output (headphones): hearing the songs around a voice track ---

    /// The preview output, opened (again) for the device set; 409 when none is.
    fn preview_out<'a>(&self, side: &'a mut PreviewSide) -> Result<&'a mut Preview, (u16, String)> {
        let wanted = self.config.lock().unwrap().preview_device.clone();
        let Some(wanted) = wanted else {
            side.out = None;
            return Err((409, "no headphones output is set (Options › Sound › Output › Headphones)".into()));
        };
        let stale = side.out.as_ref().is_none_or(|p| p.shared.lost.load(Ordering::Acquire)) || side.opened_for.as_deref() != Some(wanted.as_str());
        if stale {
            side.out = None;
            match Preview::open(&wanted, self.clock.rate) {
                Ok(preview) => {
                    self.log(&format!("headphones output: {} ({} Hz)", preview.name, preview.rate));
                    side.out = Some(preview);
                    side.opened_for = Some(wanted);
                    side.error = None;
                }
                Err(e) => {
                    side.error = Some(e.clone());
                    return Err((409, format!("headphones output: {e}")));
                }
            }
        }
        side.out.as_mut().ok_or((500, "no headphones output".into()))
    }

    /// Plays `file` from `from` seconds in the file (at least its cue in) in a slot of the preview
    /// output, with its cue points and loudness as on air; `raw`: from `from` whatever the cue points
    /// and with nothing trimmed (to hear around them). `seconds`: only that long.
    fn preview_file(&self, side: &mut PreviewSide, slot: usize, file: &str, from: f64, raw: bool, seconds: Option<f64>) -> Result<Arc<DeckShared>, (u16, String)> {
        let (mut how, _) = self.how_to_open(file);
        if raw {
            how.cue_in = from.max(0.0);
            how.cue_out = None;
            how.silence = None;
            how.cuts.clear();
            how.envelope.clear();
        } else {
            how.cue_in = how.cue_in.max(from);
        }
        if let Some(seconds) = seconds {
            let until = how.cue_in + seconds;
            how.cue_out = Some(how.cue_out.map_or(until, |out| out.min(until)));
        }
        how.seek = true;
        let preview = self.preview_out(side)?;
        let (deck, ring) = deck::open(0, file, preview.rate, how).map_err(|e| (404, e))?;
        preview.play(slot, deck.clone(), ring).map_err(|e| (500, e))?;
        Ok(deck)
    }

    /// Where a file's sound ends (its cue out, else its length), in seconds in the file.
    fn end_of(&self, file: &str) -> f64 {
        let length = self.length_of(file);
        self.cues.get(file).cue_out.unwrap_or(length).min(length)
    }

    /// POST /api/preview: plays a file on the headphones (`from` seconds; negative: before its end;
    /// `raw`: whatever its cue points; `seconds`: only that long).
    pub fn preview(&self, body: &Value) -> ApiResult {
        let file = body["file"].as_str().filter(|f| !f.is_empty()).ok_or_else(|| bad("file is missing"))?.to_string();
        let from = body["from"].as_f64().unwrap_or(0.0);
        let raw = body["raw"].as_bool().unwrap_or(false);
        let seconds = match &body["seconds"] {
            Value::Null => None,
            v => Some(v.as_f64().filter(|s| *s > 0.0 && *s <= 600.0).ok_or_else(|| bad("seconds is more than 0, at most 600"))?),
        };
        let end = if raw { self.length_of(&file) } else { self.end_of(&file) };
        let mut start = if from < 0.0 { (end + from).max(0.0) } else { from };
        if !raw {
            start = start.max(self.cues.get(&file).cue_in.unwrap_or(0.0));
        }
        let mut side = self.preview.lock().unwrap();
        side.rehearsal = None;
        if let Some(out) = side.out.as_mut() {
            out.stop(crate::preview::AFTER);
        }
        self.preview_file(&mut side, crate::preview::BEFORE, &file, start, raw, seconds)?;
        Ok(json!({"file": file, "from": (start * 1000.0).round() / 1000.0}))
    }

    /// POST /api/voicetracks/listen: hears a voice track (`file`) on the headphones as it will go on air:
    /// the last `lead` seconds of `before`, the voice track from `overlap_before` before that ends, then
    /// `after` from `overlap_after` before the voice track ends (heard for `lead` seconds). Without
    /// `before` the voice track starts at once.
    pub fn listen_voice(&self, body: &Value) -> ApiResult {
        let file = body["file"].as_str().filter(|f| !f.is_empty()).ok_or_else(|| bad("file is missing"))?.to_string();
        let before = body["before"].as_str().filter(|f| !f.is_empty()).map(String::from);
        let after = body["after"].as_str().filter(|f| !f.is_empty()).map(String::from);
        let lead = body["lead"].as_f64().unwrap_or(10.0);
        let overlap_before = body["overlap_before"].as_f64().unwrap_or(2.0);
        let overlap_after = body["overlap_after"].as_f64().unwrap_or(0.0);
        if !(1.0..=30.0).contains(&lead) || !(0.0..=30.0).contains(&overlap_before) || !(0.0..=30.0).contains(&overlap_after) {
            return Err(bad("lead is 1 to 30 s, overlap_before and overlap_after 0 to 30 s"));
        }
        if !std::path::Path::new(&file).is_file() {
            return Err((404, format!("{file} isn't there")));
        }
        let mut side = self.preview.lock().unwrap();
        side.talk = None;
        if let Some(out) = side.out.as_mut() {
            out.stop(crate::preview::BEFORE);
            out.stop(crate::preview::AFTER);
        }
        let mut rehearsal = Rehearsal { voice: file.clone(), after, overlap_after, after_seconds: lead.max(5.0),
                                        stage: Stage::Before { at: 0.0, deadline: Instant::now() } };
        let voice_in = match &before {
            Some(before) => {
                let end = self.end_of(before);
                let from = (end - lead).max(self.cues.get(before).cue_in.unwrap_or(0.0));
                self.preview_file(&mut side, crate::preview::BEFORE, before, from, false, None)?;
                let at = (end - overlap_before - from).max(0.0);
                rehearsal.stage = Stage::Before { at, deadline: Instant::now() + StdDuration::from_secs_f64(at + 3.0) };
                at
            }
            None => {
                rehearsal.stage = self.start_rehearsed_voice(&mut side, &file)?;
                0.0
            }
        };
        side.rehearsal = Some(rehearsal);
        Ok(json!({"listening": file, "voice_in": (voice_in * 10.0).round() / 10.0}))
    }

    fn start_rehearsed_voice(&self, side: &mut PreviewSide, file: &str) -> Result<Stage, (u16, String)> {
        let cue_in = self.cues.get(file).cue_in.unwrap_or(0.0);
        let deck = self.preview_file(side, crate::preview::AFTER, file, 0.0, false, None)?;
        let rate = side.out.as_ref().map(|p| p.rate as f64).unwrap_or(48000.0);
        Ok(Stage::Voice { deck, estimate: (self.end_of(file) - cue_in).max(0.0), rate })
    }

    /// Each tick: moves a voice track heard in its place on (see `Rehearsal`).
    fn watch_rehearsal(&self) {
        let mut side = self.preview.lock().unwrap();
        let Some(mut rehearsal) = side.rehearsal.take() else { return };
        let played = |side: &PreviewSide, slot| side.out.as_ref().and_then(|p| p.seconds(slot));
        let next = match &rehearsal.stage {
            Stage::Before { at, deadline } => {
                let heard = played(&side, crate::preview::BEFORE);
                if heard.is_some_and(|s| s >= *at) || (heard.is_none() && Instant::now() >= *deadline) {
                    match self.start_rehearsed_voice(&mut side, &rehearsal.voice.clone()) {
                        Ok(stage) => Some(stage),
                        Err((_, e)) => {
                            side.error = Some(format!("listening: {e}"));
                            return;
                        }
                    }
                } else {
                    None
                }
            }
            Stage::Voice { deck, estimate, rate } => {
                let length = deck.final_length().map(|f| f as f64 / rate).unwrap_or(*estimate);
                let heard = played(&side, crate::preview::AFTER);
                let due = heard.map_or(deck.finished.load(Ordering::Acquire), |s| s >= length - rehearsal.overlap_after);
                match (&rehearsal.after, due) {
                    (_, false) => None,
                    // nothing after: it ends with the voice track
                    (None, true) if heard.is_none() => return,
                    (None, true) => None,
                    (Some(after), true) => {
                        let (how, _) = self.how_to_open(after);
                        let seconds = rehearsal.after_seconds;
                        if let Err((_, e)) = self.preview_file(&mut side, crate::preview::BEFORE, &after.clone(), how.cue_in, false, Some(seconds)) {
                            side.error = Some(format!("listening: {e}"));
                            return;
                        }
                        Some(Stage::After(Instant::now()))
                    }
                }
            }
            // the song after plays out by itself: heard until then
            Stage::After(since) if played(&side, crate::preview::BEFORE).is_none() && since.elapsed() > StdDuration::from_millis(500) => return,
            Stage::After(_) => None,
        };
        if let Some(stage) = next {
            rehearsal.stage = stage;
        }
        side.rehearsal = Some(rehearsal);
    }

    pub fn preview_stop(&self) -> ApiResult {
        let mut side = self.preview.lock().unwrap();
        if let Some(out) = side.out.as_mut() {
            out.stop(crate::preview::BEFORE);
            out.stop(crate::preview::AFTER);
        }
        side.talk = None;
        side.rehearsal = None;
        Ok(json!({"stopped": true}))
    }

    fn preview_json(&self) -> Value {
        let side = self.preview.lock().unwrap();
        let seconds = |slot| side.out.as_ref().and_then(|p| p.seconds(slot)).map(|s| (s * 100.0).round() / 100.0);
        let talk_in = side.talk.as_ref().map(|t| {
            let played = side.out.as_ref().and_then(|p| p.seconds(crate::preview::BEFORE)).unwrap_or(0.0);
            ((t.at - played).max(0.0) * 10.0).round() / 10.0
        });
        json!({
            "device": side.out.as_ref().map(|p| p.name.clone()),
            "error": side.error,
            "before": seconds(crate::preview::BEFORE),
            "after": seconds(crate::preview::AFTER),
            "talk_in": talk_in,
            // hearing a voice track in its place: "before" (the song before), "voice", "after" (the song after)
            "listening": side.rehearsal.as_ref().map(|r| match r.stage { Stage::Before { .. } => "before", Stage::Voice { .. } => "voice", Stage::After(_) => "after" }),
        })
    }

    /// Each tick: starts the recording waiting for the song before to reach its talk point.
    fn watch_preview(&self) {
        self.watch_rehearsal();
        let name = {
            let mut side = self.preview.lock().unwrap();
            let Some(talk) = side.talk.as_ref() else { return };
            let played = side.out.as_ref().and_then(|p| p.seconds(crate::preview::BEFORE));
            // there, or the song stopped (or never started) for longer than it should have taken
            let due = played.is_some_and(|s| s >= talk.at) || (played.is_none() && Instant::now() >= talk.deadline);
            if !due {
                return;
            }
            side.talk.take().map(|t| t.name)
        };
        if let Some(name) = name {
            let started = self.start_recording(&name);
            let mut side = self.preview.lock().unwrap();
            match started {
                Ok(_) => side.rec_started = Some(Instant::now()),
                Err((_, e)) => {
                    side.error = Some(format!("recording: {e}"));
                    if let Some(out) = side.out.as_mut() {
                        out.stop(crate::preview::BEFORE);
                    }
                }
            }
        }
    }

    /// POST /api/voicetracks/next: the song after starts on the headphones (as it will on air,
    /// that far into the voice track).
    pub fn preview_next(&self) -> ApiResult {
        let mut side = self.preview.lock().unwrap();
        let file = side.after.clone().ok_or_else(|| (409, "no song after was given when recording started".to_string()))?;
        if side.rec_started.is_none() {
            return Err((409, "not recording yet".into()));
        }
        let (how, _) = self.how_to_open(&file);
        self.preview_file(&mut side, crate::preview::AFTER, &file, how.cue_in, false, None)?;
        side.next_started = Some(Instant::now());
        Ok(json!({"playing": file}))
    }

    /// POST /api/voicetracks/record: records at once, or with `before` (a file) plays its last `lead`
    /// seconds on the headphones and starts recording `overlap_before` before it ends (as the voice
    /// track will start on air); `after`, the song after, plays on POST /api/voicetracks/next.
    pub fn record_voice(&self, body: &Value) -> ApiResult {
        let name = body["name"].as_str().unwrap_or("").to_string();
        let after = body["after"].as_str().filter(|f| !f.is_empty()).map(String::from);
        let Some(before) = body["before"].as_str().filter(|f| !f.is_empty()).map(String::from) else {
            let answer = self.start_recording(&name)?;
            let mut side = self.preview.lock().unwrap();
            side.rec_started = Some(Instant::now());
            side.next_started = None;
            side.after = after;
            return Ok(answer);
        };
        let lead = body["lead"].as_f64().unwrap_or(8.0);
        let overlap = body["overlap_before"].as_f64().unwrap_or(2.0);
        if !(1.0..=30.0).contains(&lead) || !(0.0..=30.0).contains(&overlap) {
            return Err(bad("lead is 1 to 30 s, overlap_before 0 to 30 s"));
        }
        {
            let input = self.input.lock().unwrap();
            if input.recorder.is_some() {
                return Err((409, "already recording".into()));
            }
            if input.running.is_none() {
                return Err((409, input.error.clone().unwrap_or_else(|| "no input is set (POST /api/input)".into())));
            }
        }
        let end = self.end_of(&before);
        let from = (end - lead).max(self.cues.get(&before).cue_in.unwrap_or(0.0));
        let at = (end - overlap - from).max(0.0);
        let mut side = self.preview.lock().unwrap();
        if side.talk.is_some() {
            return Err((409, "already waiting to record".into()));
        }
        side.rehearsal = None;
        self.preview_file(&mut side, crate::preview::BEFORE, &before, from, false, None)?;
        side.talk = Some(Talk { at, name, deadline: Instant::now() + StdDuration::from_secs_f64(at + 3.0) });
        side.after = after;
        side.rec_started = None;
        side.next_started = None;
        self.log(&format!("voice track: hearing the end of {before}, recording in {at:.1} s"));
        Ok(json!({"waiting": true, "talk_in": (at * 10.0).round() / 10.0}))
    }

    fn start_recording(&self, name: &str) -> ApiResult {
        let mut input = self.input.lock().unwrap();
        if input.recorder.is_some() {
            return Err((409, "already recording".into()));
        }
        if input.running.is_none() {
            return Err((409, input.error.clone().unwrap_or_else(|| "no input is set (POST /api/input)".into())));
        }
        let Some(mut ring) = input.record.take() else { return Err((409, "the input isn't ready".into())) };
        let folder = self.data_dir.join("voicetracks");
        std::fs::create_dir_all(&folder).map_err(|e| (500, e.to_string()))?;
        let clean: String = name.chars().map(|c| if c.is_alphanumeric() || " -_.".contains(c) { c } else { '_' }).collect();
        let stem = format!("{} {}", Local::now().format("%Y-%m-%d %H%M%S"), clean.trim()).trim().to_string();
        let path = folder.join(format!("{stem}.wav"));
        while ring.pop().is_ok() {} // nothing old
        let stop = Arc::new(AtomicBool::new(false));
        let (rate, file, done) = (self.clock.rate, path.clone(), stop.clone());
        let thread = std::thread::Builder::new()
            .name("radiq-recorder".into())
            .spawn(move || {
                let result = write_wav(&file, rate, &mut ring, &done);
                (ring, result)
            })
            .map_err(|e| (500, e.to_string()))?;
        input.shared.recording.store(true, Ordering::Release);
        input.recorder = Some(Recorder { path: path.clone(), stop, thread });
        drop(input);
        self.log(&format!("recording a voice track: {}", path.display()));
        Ok(json!({"recording": true, "file": path.to_string_lossy()}))
    }

    /// Ends the recording: the file and its length.
    pub fn stop_recording(&self) -> ApiResult {
        {
            // still waiting to start: called off
            let mut side = self.preview.lock().unwrap();
            if side.talk.take().is_some() {
                if let Some(out) = side.out.as_mut() {
                    out.stop(crate::preview::BEFORE);
                    out.stop(crate::preview::AFTER);
                }
                side.after = None;
                return Ok(json!({"cancelled": true}));
            }
        }
        let recorder = {
            let mut input = self.input.lock().unwrap();
            input.shared.recording.store(false, Ordering::Release);
            input.recorder.take().ok_or((409, "not recording".to_string()))?
        };
        recorder.stop.store(true, Ordering::Release);
        let (ring, result) = recorder.thread.join().map_err(|_| (500, "the recorder failed".to_string()))?;
        {
            let mut input = self.input.lock().unwrap();
            if input.record.is_none() && input.running.is_some() {
                input.record = Some(ring); // unless the input was started again meanwhile
            }
        }
        let frames = result.map_err(|e| (500, e))?;
        let seconds = frames as f64 / self.clock.rate as f64;
        self.log(&format!("voice track recorded: {} ({seconds:.1} s)", recorder.path.display()));
        // the song after started this long before the recording ended: the voice track's overlap_after
        let overlap_after = {
            let mut side = self.preview.lock().unwrap();
            let overlap = side.rec_started.zip(side.next_started).map(|(r, n)| (seconds - n.duration_since(r).as_secs_f64()).clamp(0.0, 30.0));
            if let Some(out) = side.out.as_mut() {
                out.stop(crate::preview::BEFORE);
                out.stop(crate::preview::AFTER);
            }
            (side.rec_started, side.next_started, side.after) = (None, None, None);
            overlap.map(|o| (o * 10.0).round() / 10.0)
        };
        Ok(json!({"file": recorder.path.to_string_lossy(), "seconds": (seconds * 100.0).round() / 100.0, "overlap_after": overlap_after}))
    }

    /// The voice tracks recorded (newest first), and the recording under way.
    pub fn voice_tracks(&self) -> Value {
        let folder = self.data_dir.join("voicetracks");
        let mut files: Vec<(std::time::SystemTime, Value)> = std::fs::read_dir(&folder)
            .map(|entries| {
                entries
                    .flatten()
                    .filter(|e| e.path().extension().is_some_and(|x| x.eq_ignore_ascii_case("wav")))
                    .map(|e| {
                        let path = e.path().to_string_lossy().to_string();
                        let seconds = deck::read_tags(&path).ok().and_then(|(_, s)| s);
                        let modified = e.metadata().and_then(|m| m.modified()).unwrap_or(std::time::UNIX_EPOCH);
                        (modified, json!({"file": path, "name": e.path().file_stem().map(|s| s.to_string_lossy().to_string()), "seconds": seconds}))
                    })
                    .collect()
            })
            .unwrap_or_default();
        files.sort_by(|a, b| b.0.cmp(&a.0));
        let input = self.input.lock().unwrap();
        json!({
            "recording": input.recorder.as_ref().map(|r| r.path.to_string_lossy().to_string()),
            "files": files.into_iter().map(|(_, v)| v).collect::<Vec<_>>(),
        })
    }

    /// Deletes a voice track recorded here (a WAV in the data folder's voicetracks folder, nothing else);
    /// refused (409) while it is recorded, on air, in the queue or in a plan (voice tracking ahead).
    pub fn delete_voice_track(&self, body: &Value) -> ApiResult {
        let file = body["file"].as_str().map(str::trim).filter(|f| !f.is_empty()).ok_or((400, "give the file".to_string()))?;
        let folder = std::fs::canonicalize(self.data_dir.join("voicetracks")).map_err(|_| (404, "no voice tracks".to_string()))?;
        let path = std::fs::canonicalize(file).map_err(|_| (404, "no such file".to_string()))?;
        if path.parent() != Some(folder.as_path()) || !path.extension().is_some_and(|x| x.eq_ignore_ascii_case("wav")) {
            return Err((400, "only voice tracks recorded here can be deleted".into()));
        }
        let same = |other: &str| std::fs::canonicalize(other).is_ok_and(|p| p == path);
        if self.input.lock().unwrap().recorder.as_ref().is_some_and(|r| same(&r.path.to_string_lossy())) {
            return Err((409, "it is being recorded".into()));
        }
        {
            let st = self.lock();
            if st.active.iter().any(|a| same(&a.item.file)) {
                return Err((409, "it is on air".into()));
            }
            if st.queue.iter().any(|q| same(&q.file)) {
                return Err((409, "it is in the queue: take it out first".into()));
            }
            if st.plans.values().any(|plan| plan.items.iter().any(|i| same(&i.file))) {
                return Err((409, "it is in a voice-tracking plan: take it out of the plan first".into()));
            }
        }
        std::fs::remove_file(&path).map_err(|e| (500, e.to_string()))?;
        self.cues.set(file, crate::cues::Cue::default());   // its cue points go with it (kept by the path given)
        self.log(&format!("voice track deleted: {file}"));
        Ok(json!({"deleted": file}))
    }

    /// The plans made (voice tracking ahead), in order of their hours.
    pub fn plans(&self) -> Value {
        let st = self.lock();
        let list: Vec<Value> = st
            .plans
            .iter()
            .map(|(hour, plan)| {
                let voice = plan.items.iter().filter(|i| i.voice.is_some()).count();
                json!({
                    "hour": plans::hour_text(*hour), "made": plan.made, "items": plan.items.len(),
                    "voice_tracks": voice, "taken": plan.taken, "on_air": plan.taken > 0,
                })
            })
            .collect();
        json!(list)
    }

    /// One hour's plan, with when each item is expected to start (RadiQ's events between).
    pub fn plan(&self, hour: NaiveDateTime) -> ApiResult {
        let st = self.lock();
        self.plan_json(&st, hour)
    }

    fn plan_json(&self, st: &State, hour: NaiveDateTime) -> ApiResult {
        let plan = st.plans.get(&hour).ok_or_else(|| (404, format!("there is no plan for {}", plans::hour_text(hour))))?;
        let events = self.upcoming_events(st, hour, hour + Duration::hours(1));
        let (starts, end) = self.plan_starts(hour, &plan.items, &events);
        let ms = |t: NaiveDateTime| t.format("%Y-%m-%dT%H:%M:%S%.3f").to_string();
        let items: Vec<Value> = plan
            .items
            .iter()
            .zip(&starts)
            .enumerate()
            .map(|(i, (item, start))| {
                json!({
                    "index": i, "file": item.file, "title": item.title, "category": item.category, "voice": item.voice,
                    "artist": self.library.track(&item.file).and_then(|t| t.artist),
                    "starts_at": ms(*start), "length": (self.length_of(&item.file) * 10.0).round() / 10.0,
                    "taken": i < plan.taken,
                })
            })
            .collect();
        Ok(json!({
            "hour": plans::hour_text(hour), "made": plan.made, "taken": plan.taken, "on_air": plan.taken > 0,
            "ends_at": ms(end), "over_by": (seconds_between(hour + Duration::hours(1), end) * 10.0).round() / 10.0,
            "items": items,
        }))
    }

    /// Makes `hour`'s plan: the songs the scheduler picks for it (its clock, the rules, timed to the
    /// hour and RadiQ's events as set), from what played and is planned around it.
    pub fn make_plan(&self, hour: NaiveDateTime, replace: bool) -> ApiResult {
        let setup = self.music.lock().map(|s| s.clone()).map_err(|_| (500, "music settings unreadable".to_string()))?;
        let now = Local::now().naive_local();
        if hour <= now {
            return Err(bad("that hour has begun: a plan is for an hour to come"));
        }
        let mut st = self.lock();
        if let Some(plan) = st.plans.get(&hour) {
            if plan.taken > 0 {
                return Err((409, "that hour's plan is on air".into()));
            }
            if !replace {
                return Err((409, format!("there is a plan for {} (\"replace\": true makes it again)", plans::hour_text(hour))));
            }
        }
        let end = hour + Duration::hours(1);
        let events = self.upcoming_events(&st, hour, end);
        let mut picker = self.picker(&mut st, &setup, events, hour, now, Some(hour));
        let mut at = hour;
        let mut slot = 0;
        let mut items = Vec::new();
        while items.len() < plans::MAX_ITEMS {
            let left = seconds_between(at, end);
            // timed to the hour: what's left past the last song is the next hour's to fill
            if left <= 0.0 || (setup.timing.to_hour && left < 20.0) {
                break;
            }
            let Some((track, category)) = self.pick(&mut picker, at, &mut slot) else { break };
            at = through_events(at, self.air_seconds(&track.path), &picker.events);
            let title = self.library.display(&track.path).unwrap_or_else(|| deck::title_of(&track.path));
            items.push(plans::PlanItem { file: track.path, title, category, voice: None });
        }
        if items.is_empty() {
            return Err((409, "the library is empty: nothing to plan".into()));
        }
        self.log(&format!("plan of {} made: {} songs", plans::hour_text(hour), items.len()));
        st.plans.insert(hour, plans::Plan { made: stamp(Local::now()), items, taken: 0 });
        self.drop_old_plans(&mut st, now);
        plans::save(&self.data_dir, &st.plans);
        self.plan_json(&st, hour)
    }

    /// Saves `hour`'s plan as edited (voice tracks put in, songs taken out, moved or swapped).
    pub fn save_plan(&self, hour: NaiveDateTime, mut items: Vec<plans::PlanItem>) -> ApiResult {
        let now = Local::now().naive_local();
        if hour <= now {
            return Err(bad("that hour has begun: a plan is for an hour to come"));
        }
        plans::check_items(&mut items, |f| self.library.display(f).unwrap_or_else(|| deck::title_of(f))).map_err(bad)?;
        let mut st = self.lock();
        if st.plans.get(&hour).is_some_and(|p| p.taken > 0) {
            return Err((409, "that hour's plan is on air".into()));
        }
        let made = st.plans.get(&hour).map(|p| p.made.clone()).unwrap_or_else(|| stamp(Local::now()));
        let voice = items.iter().filter(|i| i.voice.is_some()).count();
        self.log(&format!("plan of {} saved: {} items, {voice} voice track(s)", plans::hour_text(hour), items.len()));
        st.plans.insert(hour, plans::Plan { made, items, taken: 0 });
        plans::save(&self.data_dir, &st.plans);
        self.plan_json(&st, hour)
    }

    /// Makes the plans of `count` hours from `hour` (each from what is planned before it); an hour
    /// with a plan is passed unless `replace`, one on air always. What was made or passed, by hour.
    pub fn make_plans(&self, hour: NaiveDateTime, count: u32, replace: bool) -> ApiResult {
        if !(1..=24).contains(&count) {
            return Err(bad("hours is 1 to 24"));
        }
        let mut made = Vec::new();
        for k in 0..count as i64 {
            let at = hour + Duration::hours(k);
            match self.make_plan(at, replace) {
                Ok(plan) => made.push(json!({"hour": plans::hour_text(at), "made": true, "items": plan["items"].as_array().map(|i| i.len())})),
                Err((code, why)) if code == 409 => made.push(json!({"hour": plans::hour_text(at), "made": false, "why": why})),
                Err(e) => return Err(e),
            }
        }
        Ok(json!({"hours": made}))
    }

    /// Another song in place of the song at `index` of `hour`'s plan: from the same category, by the
    /// rules, with the rest of the plan (and what is around it) counted.
    pub fn repick_plan(&self, hour: NaiveDateTime, index: usize) -> ApiResult {
        let setup = self.music.lock().map(|s| s.clone()).map_err(|_| (500, "music settings unreadable".to_string()))?;
        let now = Local::now().naive_local();
        let mut st = self.lock();
        let plan = st.plans.get(&hour).ok_or_else(|| (404, format!("there is no plan for {}", plans::hour_text(hour))))?;
        if plan.taken > 0 {
            return Err((409, "that hour's plan is on air".into()));
        }
        let item = plan.items.get(index).ok_or_else(|| bad(format!("the plan has no item {index}")))?.clone();
        if item.voice.is_some() {
            return Err(bad("that is a voice track, not a song"));
        }
        let items = plan.items.clone();
        let events = self.upcoming_events(&st, hour, hour + Duration::hours(1));
        let (starts, _) = self.plan_starts(hour, &items, &events);
        let at = starts[index];
        let mut picker = self.picker(&mut st, &setup, events, at, now, Some(hour));
        // the plan's other songs, when they play; the tempo run up to it
        let artist_of = |file: &str| self.library.track(file).and_then(|t| t.artist);
        for (k, (other, start)) in items.iter().zip(&starts).enumerate() {
            if k != index && other.voice.is_none() {
                picker.recent.push(Recent { key: library::key(&other.file), artist: artist_of(&other.file), at: *start });
            }
        }
        picker.tempos.extend(items[..index].iter().filter(|i| i.voice.is_none()).map(|i| self.songs.get(&i.file).tempo));
        picker.moods.extend(items[..index].iter().filter(|i| i.voice.is_none()).map(|i| self.songs.get(&i.file).mood.as_deref().map(music::mood_key)));
        let category = item.category.as_deref().and_then(|name| setup.category(name));
        let tracks: Vec<library::Track> = self
            .library
            .tracks_under(category.map(|c| c.folders.as_slice()).unwrap_or(&[]))
            .into_iter()
            .filter(|t| library::key(&t.path) != library::key(&item.file))
            .collect();
        let rules = setup.with_moods(setup.rules(category, &picker.tempos), &picker.moods, at);
        let track = self.choose(&tracks, &picker.recent, at, &rules).ok_or_else(|| (409, "no other song to pick in that category".to_string()))?;
        let title = self.library.display(&track.path).unwrap_or_else(|| deck::title_of(&track.path));
        self.log(&format!("plan of {}: item {index} picked again: {} in place of {}", plans::hour_text(hour), track.path, item.file));
        if let Some(plan) = st.plans.get_mut(&hour) {
            plan.items[index] = plans::PlanItem { file: track.path, title, category: item.category, voice: None };
        }
        plans::save(&self.data_dir, &st.plans);
        self.plan_json(&st, hour)
    }

    pub fn delete_plan(&self, hour: NaiveDateTime) -> ApiResult {
        let mut st = self.lock();
        st.plans.remove(&hour).ok_or_else(|| (404, format!("there is no plan for {}", plans::hour_text(hour))))?;
        plans::save(&self.data_dir, &st.plans);
        self.log(&format!("plan of {} deleted", plans::hour_text(hour)));
        Ok(json!({"deleted": plans::hour_text(hour)}))
    }

    fn mic_json(&self) -> Value {
        self.mic_json_of(0)
    }

    /// Each mic set up: its number, name and state.
    fn mics_json(&self) -> Vec<Value> {
        (0..crate::audio::MAX_INPUTS)
            .filter_map(|i| self.input_config(i).map(|c| (i, c)))
            .map(|(i, c)| {
                let mut state = self.mic_json_of(i);
                state["mic"] = json!(i + 1);
                state["name"] = json!(Self::mic_name(i, &c));
                state
            })
            .collect()
    }

    fn mic_json_of(&self, i: usize) -> Value {
        let input = self.side(i).lock().unwrap();
        json!({
            "open": input.shared.open.load(Ordering::Relaxed),
            "level_db": input.shared.level_db(),
            "input": input.running.as_ref().map(|r| r.name.clone()),
            "error": input.error,
            "recording": input.recorder.is_some(),
            "compressor_db": input.shared.reduction_db(),
            "de_esser_db": input.shared.deessing_db(),
            "gate_open": input.shared.gate_open.load(Ordering::Relaxed),
        })
    }

    pub fn input(&self) -> Value {
        let config = self.config.lock().unwrap().input.clone();
        let mut answer = serde_json::to_value(&config).unwrap_or_default();
        answer["state"] = self.mic_json();
        answer["devices"] = json!(crate::input::list_inputs());
        answer
    }

    pub fn set_input(&self, config: crate::config::InputConfig) -> ApiResult {
        config.validate().map_err(bad)?;
        let old = self.input_config(0);
        {
            let mut c = self.config.lock().unwrap();
            c.input = config;
            c.save(&self.data_dir);
        }
        self.apply_input(0, old);
        Ok(self.input())
    }

    /// Mic `i`'s setup changed from `old`: a new input is started, else its settings are used at once.
    fn apply_input(&self, i: usize, old: Option<crate::config::InputConfig>) {
        let new = self.input_config(i);
        if new.as_ref().map(|c| &c.device) != old.as_ref().map(|c| &c.device) {
            self.start_input_if(i, false);
        } else if let Some(c) = new {
            let input = self.side(i).lock().unwrap();
            input.shared.set(c.gain_db, c.duck_db);
            input.shared.set_processing(&c);
        }
    }

    /// Every mic set up (as `GET /api/input`), and this PC's inputs.
    pub fn inputs(&self) -> Value {
        let list: Vec<Value> = (0..crate::audio::MAX_INPUTS)
            .filter_map(|i| self.input_config(i).map(|c| (i, c)))
            .map(|(i, c)| {
                let mut answer = serde_json::to_value(&c).unwrap_or_default();
                answer["mic"] = json!(i + 1);
                answer["state"] = self.mic_json_of(i);
                answer
            })
            .collect();
        json!({"inputs": list, "devices": crate::input::list_inputs()})
    }

    /// Saves the mics (1 to 4: the first is mic 1) and starts what changed; a mic taken away is closed.
    pub fn set_inputs(&self, value: Value) -> ApiResult {
        let list = value.get("inputs").and_then(|s| s.as_array()).cloned().ok_or_else(|| bad("inputs is a list of mic/line inputs"))?;
        if list.is_empty() || list.len() > crate::audio::MAX_INPUTS {
            return Err(bad(format!("1 to {} inputs", crate::audio::MAX_INPUTS)));
        }
        let mut configs = Vec::new();
        for (i, item) in list.into_iter().enumerate() {
            let config: crate::config::InputConfig = serde_json::from_value(item).map_err(|e| (400, format!("mic {}: bad JSON: {e}", i + 1)))?;
            config.validate().map_err(|e| bad(format!("mic {}: {e}", i + 1)))?;
            configs.push(config);
        }
        let old: Vec<Option<crate::config::InputConfig>> = (0..crate::audio::MAX_INPUTS).map(|i| self.input_config(i)).collect();
        {
            let mut c = self.config.lock().unwrap();
            c.input = configs.remove(0);
            c.more_inputs = configs;
            c.save(&self.data_dir);
        }
        for (i, old) in old.into_iter().enumerate() {
            self.apply_input(i, old);
        }
        self.log("mic/line inputs changed");
        Ok(self.inputs())
    }

    /// Opens or closes mic `mic` (1 to 4; talk-over: the music dips while it is open).
    pub fn set_mic(&self, mic: usize, open: bool) -> ApiResult {
        let Some(config) = mic.checked_sub(1).filter(|i| *i < crate::audio::MAX_INPUTS).and_then(|i| self.input_config(i)) else {
            return Err((404, format!("there is no mic {mic} (POST /api/inputs)")));
        };
        let input = self.side(mic - 1).lock().unwrap();
        if open && input.running.is_none() {
            return Err((409, input.error.clone().unwrap_or_else(|| "no input is set (POST /api/input)".into())));
        }
        if input.shared.open.swap(open, Ordering::AcqRel) != open {
            drop(input);
            let name = if mic == 1 { "mic".to_string() } else { Self::mic_name(mic - 1, &config) };
            self.log(&format!("{name} {}", if open { "open" } else { "closed" }));
        }
        Ok(json!({"open": open, "mic": mic}))
    }

    /// The jingle groups and their buttons, each with `playing`, `position` and `remaining` (seconds)
    /// when it plays; `carts` is the first group's (as before groups).
    pub fn carts(&self) -> Value {
        let carts = self.carts.lock().unwrap().clone();
        let st = self.lock();
        let now = self.clock.now_frame();
        let groups: Vec<Value> = carts
            .groups
            .iter()
            .enumerate()
            .map(|(g, group)| {
                let group_no = g as u32 + 1;
                let list: Vec<Value> = group
                    .carts
                    .iter()
                    .map(|cart| {
                        let mut value = serde_json::to_value(cart).unwrap_or_default();
                        // the round on air (a looping one's next round may be scheduled already)
                        let mine = |c: &&CartPlaying| c.group == group_no && c.button == cart.button && !c.stopping;
                        let playing = st.carts_playing.iter().filter(mine).find(|c| c.deck.started_at().is_some_and(|s| s <= now))
                            .or_else(|| st.carts_playing.iter().find(mine));
                        value["playing"] = json!(playing.is_some());
                        if let Some(p) = playing {
                            let start = p.deck.started_at().unwrap_or(now);
                            let length = p.deck.final_length().unwrap_or_else(|| p.deck.length_hint.load(Ordering::Acquire));
                            let position = now.saturating_sub(start).min(length);
                            value["position"] = json!(self.clock.seconds(position));
                            value["remaining"] = json!(self.clock.seconds(length.saturating_sub(position)));
                        }
                        value
                    })
                    .collect();
                let (volume_db, duck_db) = carts.levels(group_no);
                json!({"name": group.name, "carts": list, "volume_db": volume_db, "duck_db": duck_db, "program": group.program})
            })
            .collect();
        let first = groups.first().and_then(|g| g.get("carts").cloned()).unwrap_or(json!([]));
        json!({"duck_db": carts.duck_db, "volume_db": carts.volume_db, "groups": groups, "carts": first})
    }

    pub fn set_carts(&self, carts: Carts) -> ApiResult {
        let carts = carts.normalized();
        carts.validate().map_err(bad)?;
        let text = serde_json::to_string_pretty(&carts).map_err(|e| (500, e.to_string()))?;
        std::fs::write(self.data_dir.join("carts.json"), text).map_err(|e| (500, format!("can't save carts.json: {e}")))?;
        let duck = carts.duck_level();
        self.loudness.request(&carts.groups.iter().flat_map(|g| g.carts.iter().map(|c| c.file.clone())).collect::<Vec<_>>(), true);
        let mut st = self.lock();
        self.send(&mut st, Cmd::Duck(duck));
        // the jingles playing take the new volume and dip at once (in 50 ms); a looping one's next round too
        let fade = self.clock.frames(0.05) as u32;
        let now = self.clock.now_frame();
        let mut changes = Vec::new();
        for c in st.carts_playing.iter_mut().filter(|c| !c.stopping) {
            let Some(cart) = carts.find(c.group, c.button) else { continue };
            let (volume_db, duck_db) = carts.levels(c.group);
            let to = 10f32.powf((volume_db + cart.volume_db - c.opened_db) as f32 / 20.0);
            let dip = 10f32.powf(cart.duck_db.unwrap_or(duck_db) as f32 / 20.0);
            if c.again.is_some() {
                c.again = Some(cart.clone());
            }
            changes.push((c.deck.id, to, dip));
        }
        for (id, to, dip) in changes {
            self.send(&mut st, Cmd::Fade { id, at: now, frames: fade, to, stop: false });
            self.send(&mut st, Cmd::VoiceDuck { id, duck: Some(dip) });
        }
        drop(st);
        *self.carts.lock().unwrap() = carts;
        Ok(self.carts())
    }

    /// Plays a jingle button of a group (1 = the first) now, over the music (which dips). Pressing it
    /// again while it plays starts it again from the top.
    pub fn play_cart(&self, group: u32, button: u32) -> ApiResult {
        let (cart, volume_db, duck_db) = {
            let carts = self.carts.lock().unwrap();
            let missing = if group == 1 { format!("no jingle on button {button}") } else { format!("no jingle on button {button} of group {group}") };
            let cart = carts.find(group, button).cloned().ok_or((404, missing))?;
            let (volume_db, duck_db) = carts.levels(group);
            (cart, volume_db, duck_db)
        };
        let mut st = self.lock();
        self.stop_cart_in(&mut st, group, button);
        if st.carts_playing.iter().filter(|c| !c.stopping).count() >= MAX_CARTS_PLAYING {
            return Err((409, format!("{MAX_CARTS_PLAYING} jingles are playing already")));
        }
        let at = self.clock.now_frame() + self.clock.frames(CART_LEAD_SECONDS);
        self.open_cart(&mut st, group, &cart, volume_db, duck_db, at).map_err(|e| (422, e))?;
        Ok(json!({"playing": button, "group": group}))
    }

    /// Opens a jingle's deck to start at frame `at`, at its volume, dipping the music by its dip.
    fn open_cart(&self, st: &mut State, group: u32, cart: &Cart, volume_db: f64, duck_db: f64, at: u64) -> Result<(), String> {
        let id = Self::new_id(st);
        let (mut how, _) = self.how_to_open(&cart.file);
        how.gain *= 10f32.powf((volume_db + cart.volume_db) as f32 / 20.0);
        let (shared, ring) = deck::open(id, &cart.file, self.clock.rate, how.clone()).inspect_err(|e| {
            self.log(&format!("jingle button {}: {e}", cart.button));
        })?;
        shared.gain_millibels.store((20.0 * how.gain.log10() as f64 * 100.0).round() as i64, Ordering::Relaxed);
        let mut voice = Voice::new(shared.clone(), ring, at, 0);
        voice.cart = true;
        voice.duck = Some(10f32.powf(cart.duck_db.unwrap_or(duck_db) as f32 / 20.0));
        self.send(st, Cmd::Start { voice });
        let title = if cart.name.trim().is_empty() { deck::title_of(&cart.file) } else { cart.name.clone() };
        st.carts_playing.push(CartPlaying { deck: shared, group, button: cart.button, file: cart.file.clone(), title,
                                            again: cart.looping.then(|| cart.clone()), stopping: false,
                                            opened_db: volume_db + cart.volume_db });
        Ok(())
    }

    /// Looping jingles: once a round's length is known, the next round is scheduled where it ends.
    fn loop_carts(&self, st: &mut State) {
        let carts = self.carts.lock().unwrap().clone();
        let due: Vec<(usize, u64)> = st.carts_playing.iter().enumerate()
            .filter(|(_, c)| c.again.is_some() && !c.stopping && !c.deck.failed.load(Ordering::Acquire))
            .filter_map(|(i, c)| Some((i, c.deck.started_at()? + c.deck.final_length()?)))
            .collect();
        let now = self.clock.now_frame();
        for (i, end) in due {
            let Some(cart) = st.carts_playing[i].again.take() else { continue };
            let group = st.carts_playing[i].group;
            // a round too short to open the next in time isn't looped (it would pile up)
            if st.carts_playing[i].deck.final_length().is_some_and(|l| l < self.clock.frames(0.2)) {
                continue;
            }
            let (volume_db, duck_db) = carts.levels(group);
            let _ = self.open_cart(st, group, &cart, volume_db, duck_db, end.max(now + self.clock.frames(CART_LEAD_SECONDS)));
        }
    }

    /// Stops a jingle button of a group (all of them when `which` is None), with a short fade.
    pub fn stop_cart(&self, which: Option<(u32, u32)>) -> ApiResult {
        let mut st = self.lock();
        let mut buttons: Vec<(u32, u32)> = st.carts_playing.iter().filter(|c| !c.stopping).map(|c| (c.group, c.button))
            .filter(|b| which.is_none_or(|x| x == *b)).collect();
        buttons.sort();
        buttons.dedup();
        for (g, b) in &buttons {
            self.stop_cart_in(&mut st, *g, *b);
        }
        Ok(json!({"stopped": buttons.iter().map(|(g, b)| [*g, *b]).collect::<Vec<_>>()}))
    }

    fn stop_cart_in(&self, st: &mut State, group: u32, button: u32) {
        let fade = self.clock.frames(0.1) as u32;
        let now = self.clock.now_frame();
        let mut ids = Vec::new();
        for c in st.carts_playing.iter_mut().filter(|c| c.group == group && c.button == button) {
            c.stopping = true;
            c.again = None;
            // a next round not started yet doesn't start at all
            ids.push((c.deck.id, c.deck.started_at().is_none()));
        }
        for (id, waiting) in ids {
            self.send(st, if waiting { Cmd::Stop { id } } else { Cmd::Fade { id, at: now, frames: fade, to: 0.0, stop: true } });
        }
    }

    /// The music setup, with the number of songs in each category and the clock running now.
    pub fn music(&self) -> Value {
        let setup = self.music.lock().unwrap().clone();
        let mut answer = serde_json::to_value(&setup).unwrap_or_default();
        if let Some(categories) = answer["categories"].as_array_mut() {
            for (value, category) in categories.iter_mut().zip(&setup.categories) {
                value["tracks"] = json!(if category.folders.is_empty() { 0 } else { self.library.tracks_under(&category.folders).len() });
            }
        }
        answer["clock_now"] = json!(setup.clock_at(Local::now().naive_local()).map(|c| c.name.clone()));
        answer
    }

    /// The songs of the library in these folders (a category not saved yet: counted as it is added).
    pub fn count_songs(&self, folders: &[String]) -> Value {
        json!({"tracks": if folders.is_empty() { 0 } else { self.library.tracks_under(folders).len() },
               "scanning": self.library.scanning.load(std::sync::atomic::Ordering::Acquire)})
    }

    pub fn set_music(&self, setup: Setup) -> ApiResult {
        setup.validate().map_err(bad)?;
        let text = serde_json::to_string_pretty(&setup).map_err(|e| (500, e.to_string()))?;
        std::fs::write(self.data_dir.join("music.json"), text).map_err(|e| (500, format!("can't save music.json: {e}")))?;
        *self.music.lock().unwrap() = setup;
        {
            let mut st = self.lock();
            st.music_hour = None;
        }
        self.log("music setup changed");
        Ok(self.music())
    }

    pub fn set_music_enabled(&self, on: bool) -> ApiResult {
        let mut setup = self.music.lock().unwrap().clone();
        setup.enabled = on;
        self.set_music(setup)
    }

    pub fn set_volume(&self, volume: u32) -> ApiResult {
        let volume = volume.min(100);
        {
            let mut config = self.config.lock().unwrap();
            config.volume = volume;
            config.save(&self.data_dir);
        }
        let mut st = self.lock();
        if !st.muted {
            self.send(&mut st, Cmd::Master(volume as f32 / 100.0));
        }
        Ok(json!({"volume": volume, "muted": st.muted}))
    }

    /// Mutes this PC's output, or turns it back to the volume (the stream and the meters go on).
    pub fn set_muted(&self, muted: bool) -> ApiResult {
        let volume = self.config.lock().unwrap().volume;
        let mut st = self.lock();
        if st.muted != muted {
            st.muted = muted;
            self.log(if muted { "output muted" } else { "output unmuted" });
        }
        self.send(&mut st, Cmd::Master(if muted { 0.0 } else { volume as f32 / 100.0 }));
        Ok(json!({"muted": muted, "volume": volume}))
    }

    fn repeat_mode(&self) -> String {
        self.config.lock().map(|c| c.repeat.clone()).unwrap_or_default()
    }

    /// Songs and the like repeat; RadiQ's events (ads, programs) and voice tracks don't.
    fn repeatable(item: &QueueItem) -> bool {
        item.event_id.is_none() && item.voice.is_none()
    }

    /// Repeat track: the song on air (active `i`) is put first in the queue again, once per deck.
    fn repeat_track(&self, st: &mut State, i: usize) {
        let deck = st.active[i].deck.id;
        // only once it is on air (one scheduled after it isn't repeated before it starts)
        if self.repeat_mode() != "track" || st.repeated_deck == Some(deck) || !Self::repeatable(&st.active[i].item)
            || st.active[i].deck.started_at().is_none() {
            return;
        }
        st.repeated_deck = Some(deck);
        let id = Self::new_id(st);
        let copy = QueueItem { id, auto: false, resume: None, ..st.active[i].item.clone() };
        st.queue.push_front(copy);
        st.repeat_copy = Some(id);
        self.save_queue(st);
    }

    /// Takes the repeat-track copy out of the queue (Next by hand, repeat changed); scheduled to
    /// start but not started yet, it is taken back first.
    fn drop_repeat_copy(&self, st: &mut State) {
        if let Some(id) = st.repeat_copy.take() {
            if st.active.iter().any(|a| a.item.id == id && !a.outgoing && a.deck.started_at().is_none()) {
                self.unschedule(st, 0);
            }
            st.queue.retain(|q| q.id != id);
            self.save_queue(st);
        }
    }

    /// Repeat: "off", "track" or "playlist".
    pub fn set_repeat(&self, mode: &str) -> ApiResult {
        if !["off", "track", "playlist"].contains(&mode) {
            return Err(bad("repeat is off, track or playlist"));
        }
        {
            let mut config = self.config.lock().unwrap();
            config.repeat = mode.to_string();
            config.save(&self.data_dir);
        }
        let mut st = self.lock();
        if mode != "track" {
            // the song on air's copy goes (waiting, or scheduled and not started yet)
            self.drop_repeat_copy(&mut st);
            st.repeated_deck = None;
        }
        self.log(&format!("repeat: {mode}"));
        Ok(json!({"repeat": mode}))
    }

    pub fn set_crossfade(&self, seconds: f64) -> ApiResult {
        let limit = deck::RING_SECONDS as f64 - 2.0;
        if !(0.0..=limit).contains(&seconds) {
            return Err(bad(format!("crossfade is 0 to {limit} seconds")));
        }
        let mut config = self.config.lock().unwrap();
        config.crossfade_seconds = seconds;
        config.save(&self.data_dir);
        Ok(json!({"crossfade_seconds": seconds}))
    }

    /// A file's cue points: those set by hand, the mix point it would play with (also the automatic
    /// one), its length (when known) and where its fade-out begins.
    /// A file's rotation, tempo and mood (music scheduling).
    pub fn song_rules(&self, file: &str) -> Value {
        let song = self.songs.get(file);
        json!({"file": file, "rotation": song.rotation, "tempo": song.tempo, "mood": song.mood})
    }

    /// The moods given to songs and those the clocks prefer, each once.
    pub fn moods(&self) -> Value {
        let mut moods = self.songs.moods();
        let setup = self.music.lock().unwrap().clone();
        for mood in setup.clocks.iter().flat_map(|c| c.moods.iter()) {
            if !moods.iter().any(|m| m.eq_ignore_ascii_case(mood.trim())) {
                moods.push(mood.trim().to_string());
            }
        }
        moods.sort_by_key(|m| m.to_lowercase());
        json!({"moods": moods})
    }

    /// Sets `files`' `rotation`, `tempo` and/or `mood` (null or "" clears them); what isn't given stays.
    pub fn set_song_rules(&self, body: &Value) -> ApiResult {
        let files: Vec<String> = body["files"].as_array().map(|a| a.iter().filter_map(|f| f.as_str().map(String::from)).collect()).unwrap_or_default();
        if files.is_empty() {
            return Err(bad("files is a list of files"));
        }
        let rotation = match body.get("rotation") {
            None | Some(Value::Null) => None,
            Some(v) => Some(serde_json::from_value::<crate::songs::Rotation>(v.clone()).map_err(|_| bad("rotation is rested, light, normal, heavy or power"))?),
        };
        let tempo = match body.get("tempo") {
            None => None,
            Some(Value::Null) => Some(None),
            Some(v) => Some(Some(serde_json::from_value::<crate::songs::Tempo>(v.clone()).map_err(|_| bad("tempo is slow, medium, fast or null"))?)),
        };
        let mood = match body.get("mood") {
            None => None,
            Some(Value::Null) => Some(None),
            Some(Value::String(m)) => Some(crate::songs::clean_mood(m).map_err(bad)?),
            Some(_) => return Err(bad("mood is a word, or null")),
        };
        if rotation.is_none() && tempo.is_none() && mood.is_none() {
            return Err(bad("nothing to change: give rotation, tempo and/or mood"));
        }
        self.songs.set(&files, rotation, tempo, mood);
        self.log(&format!("song rules set for {} file(s)", files.len()));
        Ok(json!({"updated": files.len()}))
    }

    pub fn cue_points(&self, file: &str) -> ApiResult {
        if file.trim().is_empty() {
            return Err(bad("file is missing"));
        }
        self.loudness.request(&[file.to_string()], true);
        let (cue, source) = self.cues.get_with_source(file);
        let (_, mix) = self.how_to_open(file);
        let length = deck::probe(file).ok().and_then(|info| info.frames.map(|f| f as f64 / info.rate.max(1) as f64));
        let db = self.config.lock().map(|c| c.auto_mix_db).unwrap_or(15.0);
        let fade = self.loudness.get(file).and_then(|e| e.fade_at(db));
        let rise = self.loudness.get(file).and_then(|e| e.rise_at(db));
        let round = |v: Option<f64>| v.map(|s| (s * 1000.0).round() / 1000.0);
        Ok(json!({
            "file": file,
            "cue_in": cue.cue_in, "mix": cue.mix, "cue_out": cue.cue_out, "gain_db": cue.gain_db,
            "cuts": cue.cuts, "envelope": cue.envelope,
            "plays_with_mix": round(mix),
            "source": source.name(),
            "auto_mix": cue.mix.is_none() && mix.is_some(),
            "fade_at": round(fade),
            "rise_at": round(rise),
            "intro_overlap": round(Some(self.intro_lead(file))),
            "in_library": self.library.track(file).is_some(),
            "length": round(length),
        }))
    }

    /// Sets a file's cue points (all three: one left out or null is cleared).
    pub fn set_cue_points(&self, body: &Value) -> ApiResult {
        let file = body["file"].as_str().map(str::trim).filter(|f| !f.is_empty()).ok_or_else(|| bad("file is missing"))?;
        let point = |key: &str| -> Result<Option<f64>, (u16, String)> {
            match &body[key] {
                Value::Null => Ok(None),
                v => v.as_f64().map(Some).ok_or_else(|| bad(format!("{key} is seconds, or null"))),
            }
        };
        let gain = match &body["gain_db"] {
            Value::Null => None,
            v => Some(v.as_f64().ok_or_else(|| bad("gain_db is dB, or null"))?).filter(|g| *g != 0.0),
        };
        // the cuts and the drawn level: left out, they stay as they were; null or [] clears them
        let old = self.cues.get(file);
        let pairs = |key: &str, old: Vec<[f64; 2]>| -> Result<Vec<[f64; 2]>, (u16, String)> {
            match body.get(key) {
                None => Ok(old),
                Some(Value::Null) => Ok(Vec::new()),
                Some(v) => serde_json::from_value(v.clone()).map_err(|_| bad(format!("{key} is a list of [seconds, seconds or dB] pairs"))),
            }
        };
        let mut cue = crate::cues::Cue {
            cue_in: point("cue_in")?,
            mix: point("mix")?,
            cue_out: point("cue_out")?,
            gain_db: gain,
            cuts: pairs("cuts", old.cuts)?,
            envelope: pairs("envelope", old.envelope)?,
            plain: false,
        };
        cue.tidy();
        let length = deck::probe(file).ok().and_then(|info| info.frames.map(|f| f as f64 / info.rate.max(1) as f64));
        cue.check(length).map_err(bad)?;
        self.log(&format!("cue points of {file}: in {:?}, mix {:?}, out {:?}, level {:?} dB, {} cut(s), {} level point(s)", cue.cue_in, cue.mix, cue.cue_out, cue.gain_db, cue.cuts.len(), cue.envelope.len()));
        self.cues.set(file, cue);
        self.cue_points(file)
    }

    /// Cue points brought from another player (the window reads RadioBOSS's database): `cues`, a list
    /// of {file, cue_in, mix, cue_out} in seconds. A file with points of its own keeps them unless
    /// `replace`; its level, cuts and drawn level always stay. Files not found and points that don't
    /// fit are counted, not saved.
    pub fn import_cues(&self, body: &Value) -> ApiResult {
        let Some(items) = body["cues"].as_array() else {
            return Err(bad("cues is a list of {file, cue_in, mix, cue_out}"));
        };
        if items.len() > 100_000 {
            return Err(bad("at most 100000 files at once"));
        }
        let replace = body["replace"].as_bool().unwrap_or(false);
        let from = body["from"].as_str().unwrap_or("another player").chars().take(40).collect::<String>();
        let (mut imported, mut kept, mut missing, mut refused, mut by_name) = (0, 0, 0, 0, 0);
        let mut problems: Vec<String> = Vec::new();
        let point = |item: &Value, key: &str| item[key].as_f64().filter(|v| v.is_finite() && *v > 0.0);
        // the music library by file name: points from another PC (RadioBOSS's database copied over) name the
        // songs where they were there; a song is found here by its name when one file in the library has it
        let mut names: HashMap<String, Vec<String>> = HashMap::new();
        for track in self.library.tracks_under(&[]) {
            if let Some(name) = std::path::Path::new(&track.path).file_name().and_then(|n| n.to_str()) {
                names.entry(name.to_lowercase()).or_default().push(track.path.clone());
            }
        }
        for item in items {
            let Some(given) = item["file"].as_str().map(str::trim).filter(|f| !f.is_empty()) else {
                refused += 1;
                continue;
            };
            let mut file = given.to_string();
            if !std::path::Path::new(&file).is_file() {
                // a Windows path's name, from any PC (backslashes or slashes)
                let name = given.rsplit(['\\', '/']).next().unwrap_or(given).to_lowercase();
                match names.get(&name).map(Vec::as_slice) {
                    Some([only]) if std::path::Path::new(only).is_file() => {
                        file = only.clone();
                        by_name += 1;
                    }
                    _ => {
                        missing += 1;
                        continue;
                    }
                }
            }
            let file = file.as_str();
            let own = self.cues.own(file);
            if own.as_ref().is_some_and(|c| c.cue_in.is_some() || c.mix.is_some() || c.cue_out.is_some()) && !replace {
                kept += 1;
                continue;
            }
            let old = own.unwrap_or_default();
            let cue = crate::cues::Cue { cue_in: point(item, "cue_in"), mix: point(item, "mix"), cue_out: point(item, "cue_out"), plain: false, ..old };
            if cue.cue_in.is_none() && cue.mix.is_none() && cue.cue_out.is_none() {
                refused += 1;
                continue;
            }
            if let Err(error) = cue.check(Some(self.length_of(file))) {
                refused += 1;
                if problems.len() < 10 {
                    problems.push(format!("{file}: {error}"));
                }
                continue;
            }
            self.cues.set(file, cue);
            imported += 1;
        }
        self.log(&format!("cue points from {from}: {imported} imported ({by_name} found by name), {kept} kept (set here), {missing} not found, {refused} refused"));
        Ok(json!({"imported": imported, "by_name": by_name, "kept": kept, "missing": missing, "refused": refused, "problems": problems}))
    }

    /// The sound settings (Options in the window): the output, its delay, playing on after a restart,
    /// silence trimming and loudness.
    pub fn settings(&self) -> Value {
        let c = self.config.lock().unwrap();
        let restart = (c.device.clone(), c.output_delay_ms) != self.started_output;
        json!({
            "device": c.device,
            "output_delay_ms": c.output_delay_ms,
            "resume_on_start": c.resume_on_start,
            "trim_silence": c.trim_silence,
            "silence_db": c.silence_db,
            "normalize_loudness": c.normalize_loudness,
            "limiter": c.limiter,
            "processor": c.processor,
            "auto_mix": c.auto_mix,
            "auto_mix_db": c.auto_mix_db,
            "intro_overlap": c.intro_overlap,
            "resume_after_break": c.resume_after_break,
            "keep_awake": c.keep_awake,
            "break_check_minutes": c.break_check_minutes,
            "break_check_alert": c.break_check_alert,
            "loudness_target": c.loudness_target,
            "crossfade_seconds": c.crossfade_seconds,
            "preview_device": c.preview_device,
            "restart_needed": restart,
        })
    }

    /// How RadiQ Desktop (or another program) reaches the API: the port, whether other PCs may, whether a
    /// password is set (never the password itself), what applies after a restart, and RadiQ's last contact.
    pub fn connection(&self) -> Value {
        let c = self.config.lock().unwrap();
        let (host, port) = split_listen(&c.listen);
        let contact = self.radiq_contact.lock().unwrap().clone();
        json!({
            "listen": c.listen,
            "port": port,
            "allow_network": host != "127.0.0.1" && host != "localhost",
            "password_set": c.password.as_deref().is_some_and(|p| !p.is_empty()),
            "listening_on": self.started_listen,
            "restart_needed": c.listen != self.started_listen,
            "radiq": contact.map(|r| json!({
                "at": r.at.format("%Y-%m-%dT%H:%M:%S").to_string(),
                "seconds_ago": (Local::now() - r.at).num_milliseconds() as f64 / 1000.0,
                "from": r.from,
                "refused": r.refused,
            })),
        })
    }

    /// Changes the port, other PCs allowed or not (both at the next start) and the password (at once: ""
    /// removes it). Whatever isn't sent stays.
    pub fn set_connection(&self, body: &Value) -> ApiResult {
        let Some(fields) = body.as_object() else {
            return Err(bad("send a JSON object"));
        };
        let port = match fields.get("port") {
            None => None,
            Some(v) => match v.as_u64() {
                Some(p) if (1024..=65535).contains(&p) => Some(p as u16),
                _ => return Err(bad("port is 1024 to 65535")),
            },
        };
        let network = match fields.get("allow_network") {
            None => None,
            Some(v) => Some(v.as_bool().ok_or_else(|| bad("allow_network is true or false"))?),
        };
        let password = match fields.get("password") {
            None => None,
            Some(Value::Null) => Some(None),
            Some(Value::String(p)) if p.is_empty() => Some(None),
            Some(Value::String(p)) if p.trim() != p || p.len() > 100 => {
                return Err(bad("the password can't start or end with a space, and is at most 100 characters"))
            }
            Some(Value::String(p)) => Some(Some(p.clone())),
            Some(_) => return Err(bad("password is text (\"\" removes it)")),
        };
        {
            let mut c = self.config.lock().unwrap();
            let (host, old_port) = split_listen(&c.listen);
            let local = host == "127.0.0.1" || host == "localhost";
            let host = match network {
                Some(true) => "0.0.0.0",
                Some(false) => "127.0.0.1",
                None if local => "127.0.0.1",
                None => host.as_str(),
            };
            c.listen = format!("{host}:{}", port.unwrap_or(old_port));
            if let Some(p) = &password {
                c.password = p.clone();
            }
            c.save(&self.data_dir);
        }
        let mut what = Vec::new();
        if port.is_some() || network.is_some() {
            what.push("address");
        }
        if password.is_some() {
            what.push("password");
        }
        self.log(&format!("connection settings changed ({})", what.join(", ")));
        Ok(self.connection())
    }

    /// Notes a request from RadiQ Desktop (the API, before or after the password is checked).
    pub fn radiq_seen(&self, from: String, refused: bool) {
        let first = self.radiq_contact.lock().unwrap().is_none();
        *self.radiq_contact.lock().unwrap() = Some(RadiqContact { at: Local::now(), from: from.clone(), refused });
        if first {
            self.log(&format!("RadiQ Bridge connected from {from}{}", if refused { " (refused: wrong or missing password)" } else { "" }));
        }
    }

    /// Changes the settings given (the others stay). The output and its delay apply at the next start.
    pub fn set_settings(&self, body: &Value) -> ApiResult {
        let Some(fields) = body.as_object() else {
            return Err(bad("send a JSON object"));
        };
        let number = |key: &str, low: f64, high: f64| -> Result<Option<f64>, (u16, String)> {
            match fields.get(key) {
                None => Ok(None),
                Some(v) => match v.as_f64() {
                    Some(n) if (low..=high).contains(&n) => Ok(Some(n)),
                    _ => Err(bad(format!("{key} is {low} to {high}"))),
                },
            }
        };
        let flag = |key: &str| -> Result<Option<bool>, (u16, String)> {
            match fields.get(key) {
                None => Ok(None),
                Some(v) => v.as_bool().map(Some).ok_or_else(|| bad(format!("{key} is true or false"))),
            }
        };
        let device = match fields.get("device") {
            None => None,
            Some(Value::Null) => Some(None),
            Some(Value::String(name)) if name.trim().is_empty() => Some(None),
            Some(Value::String(name)) => Some(Some(name.trim().to_string())),
            Some(_) => return Err(bad("device is a name, or null for the default output")),
        };
        let preview_device = match fields.get("preview_device") {
            None => None,
            Some(Value::Null) => Some(None),
            Some(Value::String(name)) if name.trim().is_empty() => Some(None),
            Some(Value::String(name)) => Some(Some(name.trim().to_string())),
            Some(_) => return Err(bad("preview_device is a name, or null for none")),
        };
        let delay = number("output_delay_ms", 0.0, 1000.0)?;
        let silence_db = number("silence_db", -90.0, -20.0)?;
        let target = number("loudness_target", -30.0, -6.0)?;
        let limit = deck::RING_SECONDS as f64 - 2.0;
        let crossfade = number("crossfade_seconds", 0.0, limit)?;
        let (resume, trim, normalize) = (flag("resume_on_start")?, flag("trim_silence")?, flag("normalize_loudness")?);
        let limiter = flag("limiter")?;
        let processor = match fields.get("processor") {
            None => None,
            Some(Value::String(p)) if crate::processor::PRESETS.contains(&p.as_str()) => Some(p.clone()),
            Some(_) => return Err(bad("processor is off, gentle, standard or loud")),
        };
        let auto_mix = flag("auto_mix")?;
        let auto_mix_db = number("auto_mix_db", 6.0, 30.0)?;
        let intro_overlap = number("intro_overlap", 0.0, INTRO_OVERLAP_MAX)?;
        let resume_after_break = flag("resume_after_break")?;
        let keep_awake = flag("keep_awake")?;
        let break_check_minutes = number("break_check_minutes", 0.0, 120.0)?;
        let break_check_alert = flag("break_check_alert")?;
        {
            let mut c = self.config.lock().unwrap();
            if let Some(d) = device {
                c.device = d;
            }
            if let Some(d) = preview_device {
                c.preview_device = d;
            }
            if let Some(v) = delay {
                c.output_delay_ms = v;
            }
            if let Some(v) = silence_db {
                c.silence_db = v;
            }
            if let Some(v) = target {
                c.loudness_target = v;
            }
            if let Some(v) = crossfade {
                c.crossfade_seconds = v;
            }
            if let Some(v) = resume {
                c.resume_on_start = v;
            }
            if let Some(v) = trim {
                c.trim_silence = v;
            }
            if let Some(v) = normalize {
                c.normalize_loudness = v;
            }
            if let Some(v) = limiter {
                c.limiter = v;
            }
            if let Some(v) = &processor {
                c.processor = v.clone();
            }
            if let Some(v) = auto_mix {
                c.auto_mix = v;
            }
            if let Some(v) = auto_mix_db {
                c.auto_mix_db = v;
            }
            if let Some(v) = intro_overlap {
                c.intro_overlap = v;
            }
            if let Some(v) = resume_after_break {
                c.resume_after_break = v;
            }
            if let Some(v) = keep_awake {
                c.keep_awake = v;
            }
            if let Some(v) = break_check_minutes {
                c.break_check_minutes = v;
            }
            if let Some(v) = break_check_alert {
                c.break_check_alert = v;
            }
            c.save(&self.data_dir);
        }
        if let Some(on) = limiter {
            self.send(&mut self.lock(), Cmd::Limit(on));
        }
        if processor.is_some() {
            let preset = self.processor_preset();
            self.send(&mut self.lock(), Cmd::Process(preset));
        }
        self.log("settings changed");
        Ok(self.settings())
    }
}

/// Writes what comes through `ring` (stereo f32) to a 16-bit WAV at `rate` until `stop`: the frames.
fn write_wav(path: &std::path::Path, rate: u32, ring: &mut rtrb::Consumer<f32>, stop: &AtomicBool) -> Result<u64, String> {
    use std::io::{Seek, SeekFrom};
    let mut file = std::io::BufWriter::new(std::fs::File::create(path).map_err(|e| format!("{}: {e}", path.display()))?);
    let header = |data: u32| {
        let mut h = Vec::with_capacity(44);
        h.extend_from_slice(b"RIFF");
        h.extend_from_slice(&(36 + data).to_le_bytes());
        h.extend_from_slice(b"WAVEfmt ");
        h.extend_from_slice(&16u32.to_le_bytes());
        h.extend_from_slice(&1u16.to_le_bytes());
        h.extend_from_slice(&(CHANNELS as u16).to_le_bytes());
        h.extend_from_slice(&rate.to_le_bytes());
        h.extend_from_slice(&(rate * CHANNELS as u32 * 2).to_le_bytes());
        h.extend_from_slice(&((CHANNELS * 2) as u16).to_le_bytes());
        h.extend_from_slice(&16u16.to_le_bytes());
        h.extend_from_slice(b"data");
        h.extend_from_slice(&data.to_le_bytes());
        h
    };
    let io = |e: std::io::Error| e.to_string();
    file.write_all(&header(0)).map_err(io)?;
    let mut samples: u64 = 0;
    loop {
        let last = stop.load(Ordering::Acquire);
        while let Ok(sample) = ring.pop() {
            let v = (sample.clamp(-1.0, 1.0) * 32767.0).round() as i16;
            file.write_all(&v.to_le_bytes()).map_err(io)?;
            samples += 1;
        }
        if last {
            break;
        }
        std::thread::sleep(StdDuration::from_millis(20));
    }
    let data = (samples * 2).min(u32::MAX as u64 - 36) as u32;
    file.seek(SeekFrom::Start(0)).map_err(io)?;
    file.write_all(&header(data)).map_err(io)?;
    file.flush().map_err(io)?;
    Ok(samples / CHANNELS as u64)
}

fn url_encode(text: &str) -> String {
    text.bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => (b as char).to_string(),
            _ => format!("%{b:02X}"),
        })
        .collect()
}

/// Folders given to the queue: their audio files (subfolders too), in name order.
fn with_folders(files: &[String]) -> Vec<String> {
    let mut out = Vec::new();
    for file in files {
        let path = std::path::Path::new(file);
        if path.is_dir() {
            let mut found = Vec::new();
            library::walk(path, &mut found);
            found.sort_by_key(|p| p.to_string_lossy().to_lowercase());
            out.extend(found.into_iter().map(|p| p.to_string_lossy().to_string()));
        } else {
            out.push(file.clone());
        }
    }
    out
}

fn log_line(data_dir: &std::path::Path, message: &str) {
    let line = format!("{} {}\n", Local::now().format("%Y-%m-%d %H:%M:%S%.3f"), message);
    eprint!("{line}");
    if let Ok(mut file) = std::fs::OpenOptions::new().create(true).append(true).open(data_dir.join("engine.log")) {
        let _ = file.write_all(line.as_bytes());
    }
}

/// A local time to the nearest millisecond, e.g. 2026-11-11T09:30:00.000.
/// Near a target the music is fitted to it when two songs of up to this long could reach it.
const FIT_REACH_SECONDS: f64 = 900.0;
/// At most this many songs of a slot are weighed for the fit.
const FIT_CANDIDATES: usize = 150;

fn seconds_between(from: NaiveDateTime, to: NaiveDateTime) -> f64 {
    (to - from).num_milliseconds() as f64 / 1000.0
}

/// When the item after one that starts at `at` and plays `air` seconds starts: RadiQ's events cut it
/// (hard) or follow it (soft) and play their own length; one set for its start plays before it.
fn through_events(at: NaiveDateTime, air: f64, events: &[(NaiveDateTime, bool, f64)]) -> NaiveDateTime {
    let ms = |seconds: f64| Duration::milliseconds((seconds * 1000.0).round() as i64);
    let mut start = at;
    let mut end = start + ms(air);
    for &(when, hard, seconds) in events {
        if when < start {
            continue;
        }
        if when <= start + Duration::milliseconds(5) {
            start = when + ms(seconds);
            end = start + ms(air);
        } else if when < end {
            end = if hard { when + ms(seconds) } else { end + ms(seconds) };
        }
    }
    end
}

/// When an item due at `at` really starts: after RadiQ's events set for that moment.
fn start_after_events(at: NaiveDateTime, events: &[(NaiveDateTime, bool, f64)]) -> NaiveDateTime {
    let mut start = at;
    for &(when, _, seconds) in events {
        if when >= start && when <= start + Duration::milliseconds(5) {
            start = when + Duration::milliseconds((seconds * 1000.0).round() as i64);
        }
    }
    start
}

pub fn stamp(at: chrono::DateTime<Local>) -> String {
    (at + Duration::microseconds(500)).format("%Y-%m-%dT%H:%M:%S%.3f").to_string()
}

fn read_played(dir: &std::path::Path) -> VecDeque<Played> {
    let mut played = VecDeque::new();
    if let Ok(text) = std::fs::read_to_string(dir.join("playlog.jsonl")) {
        for line in text.lines() {
            if let Ok(play) = serde_json::from_str::<Played>(line) {
                played.push_back(play);
                if played.len() > PLAYED_KEPT {
                    played.pop_front();
                }
            }
        }
    }
    played
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_timeline_goes_through_events() {
        let t = |s: i64| chrono::NaiveDate::from_ymd_opt(2026, 11, 13).unwrap().and_hms_opt(10, 0, 0).unwrap() + Duration::seconds(s);
        // a 200 s song from 0: nothing in between
        assert_eq!(through_events(t(0), 200.0, &[]), t(200));
        // a hard event at 150 (60 s): the song is cut there, the next starts at 210
        assert_eq!(through_events(t(0), 200.0, &[(t(150), true, 60.0)]), t(210));
        // a soft one: it follows the song, the next starts at 260
        assert_eq!(through_events(t(0), 200.0, &[(t(150), false, 60.0)]), t(260));
        // one set for the song's start plays before it; one before the song or after it, nothing
        assert_eq!(through_events(t(0), 200.0, &[(t(0), true, 60.0)]), t(260));
        assert_eq!(through_events(t(10), 200.0, &[(t(5), true, 60.0), (t(210), true, 60.0)]), t(210));
    }

    #[test]
    fn wall_rate_follows_a_slewed_clock_and_resets_on_a_jump() {
        let mut w = WallRate::new();
        let (t0, w0) = (Instant::now(), Local::now());
        let at = |s: f64, fast: f64| (t0 + StdDuration::from_secs_f64(s), w0 + Duration::nanoseconds((s * (1.0 + fast) * 1e9) as i64));
        for n in 0..40 {
            let (t, wall) = at(n as f64 * 0.5, 0.0006);
            w.sample(t, wall);
        }
        assert!((w.rate - 1.0006).abs() < 1e-6, "{}", w.rate);
        // the time set an hour ahead: not a rate, measured again
        let (t, wall) = at(20.5, 0.0006);
        w.sample(t, wall + Duration::hours(1));
        assert_eq!(w.rate, 1.0);
        assert_eq!(w.samples.len(), 1);
    }
}

/// Keeps Windows from sleeping (standby, Modern Standby included) or turning the screen off on its idle timer, for as
/// long as the calling thread (the control thread) lives; `false` lets it again. Elsewhere nothing.
fn keep_awake(on: bool) {
    #[cfg(windows)]
    {
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn SetThreadExecutionState(flags: u32) -> u32;
        }
        const ES_CONTINUOUS: u32 = 0x8000_0000;
        const ES_SYSTEM_REQUIRED: u32 = 0x0000_0001;
        const ES_DISPLAY_REQUIRED: u32 = 0x0000_0002;
        let flags = if on { ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED } else { ES_CONTINUOUS };
        unsafe {
            SetThreadExecutionState(flags);
        }
    }
    #[cfg(not(windows))]
    let _ = on;
}
