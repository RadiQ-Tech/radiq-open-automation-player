//! The audio side: the mixer that runs on the sound card's own thread, and the output it feeds.
//!
//! Nothing here waits, locks or allocates while audio plays. The control thread talks to the
//! mixer through lock-free queues: it sends commands (start this deck at frame N, fade that one
//! out) and gets notes back (this deck started at frame N, that one ended). Time is counted in
//! frames played, so a deck asked to start at frame N starts exactly there.

use std::sync::atomic::{AtomicBool, AtomicI64, AtomicU32, AtomicU64, Ordering};
use std::sync::{mpsc, Arc};
use std::time::{Duration, Instant};

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{FromSample, SizedSample};

/// The engine mixes in stereo; decks are converted to it.
pub const CHANNELS: usize = 2;
/// Buffers after the sound card came back in which the mixer checks it is on time (about 0.5 s).
const RESYNC_CHECKS: u32 = 50;
/// The most decks that can play or wait at once (a crossfade needs two, a hard event a third).
pub const MAX_VOICES: usize = 16;
/// A deck starts once this much is decoded (or its whole file is): started any sooner, a decoder still opening
/// (the engine starting, the library being measured) left a gap at the song's start. It may start a little
/// later than asked; its start frame (and the play log) says when it really did.
const START_READY_FRAMES: usize = 12_000;

/// What the control thread and a deck's decoder know about one playing file.
#[allow(dead_code)]
pub struct DeckShared {
    pub id: u64,
    pub path: String,
    pub title: String,
    /// Frames pushed into the deck's ring by its decoder (at the engine's rate).
    pub pushed: AtomicU64,
    /// The decoder reached the end of the file (or failed): `pushed` is final.
    pub done: AtomicBool,
    pub failed: AtomicBool,
    /// Asks the decoder to stop early.
    pub stop: AtomicBool,
    /// Frames the mixer has played from this deck.
    pub consumed: AtomicU64,
    /// The engine frame its first sample played at; u64::MAX until it starts.
    pub start_frame: AtomicU64,
    /// The mixer is done with it (played out, faded out or stopped).
    pub finished: AtomicBool,
    /// Length in engine frames, when the file says so (before it is fully decoded).
    pub length_hint: AtomicU64,
    /// Frames the mixer wanted from this deck but its decoder had not ready yet.
    pub underruns: AtomicU64,
    /// With silence trimming: the frame after the last audible one (set before `done`); u64::MAX if
    /// not trimmed. The mixer stops the deck there.
    pub end_frames: AtomicU64,
    /// The loudness correction it plays with, in hundredths of a dB (for the status).
    pub gain_millibels: AtomicI64,
    /// Where in the file (frames at the engine's rate) its first frame played comes from: the cue in
    /// plus the silence trimmed after it; u64::MAX until the decoder has found it.
    pub first_frame: AtomicU64,
}

impl DeckShared {
    pub fn new(id: u64, path: &str, title: &str) -> Self {
        DeckShared {
            id,
            path: path.to_string(),
            title: title.to_string(),
            pushed: AtomicU64::new(0),
            done: AtomicBool::new(false),
            failed: AtomicBool::new(false),
            stop: AtomicBool::new(false),
            consumed: AtomicU64::new(0),
            start_frame: AtomicU64::new(u64::MAX),
            finished: AtomicBool::new(false),
            length_hint: AtomicU64::new(0),
            underruns: AtomicU64::new(0),
            end_frames: AtomicU64::new(u64::MAX),
            gain_millibels: AtomicI64::new(0),
            first_frame: AtomicU64::new(u64::MAX),
        }
    }

    pub fn started_at(&self) -> Option<u64> {
        let frame = self.start_frame.load(Ordering::Acquire);
        (frame != u64::MAX).then_some(frame)
    }

    /// Where in the file its first frame played comes from (see `first_frame`).
    pub fn first_frame(&self) -> Option<u64> {
        let frame = self.first_frame.load(Ordering::Acquire);
        (frame != u64::MAX).then_some(frame)
    }

    /// The deck's length in frames (to its audible end when trimmed), once its decoder has finished.
    pub fn final_length(&self) -> Option<u64> {
        self.done
            .load(Ordering::Acquire)
            .then(|| self.pushed.load(Ordering::Acquire).min(self.end_frames.load(Ordering::Acquire)))
    }
}

/// The engine clock shared with the control thread: which frame plays at which moment.
pub struct Clock {
    pub rate: u32,
    pub epoch: Instant,
    /// The frame at the start of the last buffer the mixer filled...
    anchor_frame: AtomicU64,
    /// ...and when (nanoseconds after `epoch`) that frame reaches the speakers.
    anchor_nanos: AtomicU64,
    pub underruns: AtomicU64,
    /// The output's peak level, left and right (0-1, as f32 bits): it falls back 20 dB a second.
    level: [AtomicU32; 2],
    /// Dead-air watch: the level (linear, f32 bits) above which the output isn't silent, and the
    /// last frame it was above it (before the master volume).
    silence_level: AtomicU32,
    last_loud: AtomicU64,
    /// The program limiter's gain (linear, f32 bits): the lowest lately, back up 20 dB a second.
    program_gain: AtomicU32,
    /// The on-air processor's bands (low, mid, high): how far each turns down lately (dB, f32 bits).
    band_reduction: [AtomicU32; 3],
    /// Frames the mixer has held while paused, in all: what is paused (the music, voice tracks) moves
    /// on the timeline by as much, so the control thread moves its own frames too.
    pub paused_frames: AtomicU64,
}

impl Clock {
    pub fn set_silence_db(&self, db: f64) {
        self.silence_level.store(10f32.powf(db as f32 / 20.0).to_bits(), Ordering::Relaxed);
    }

    /// The last frame the output wasn't silent.
    pub fn last_loud(&self) -> u64 {
        self.last_loud.load(Ordering::Relaxed)
    }

    /// The output's peak level (dBFS, left and right; -100 for silence).
    pub fn level_db(&self) -> [f64; 2] {
        self.level.each_ref().map(|l| {
            let v = f32::from_bits(l.load(Ordering::Relaxed)) as f64;
            if v > 1e-5 { (20.0 * v.log10() * 10.0).round() / 10.0 } else { -100.0 }
        })
    }

    /// How far the program limiter is turning the mix down (dB, 0 or below).
    pub fn limiting_db(&self) -> f64 {
        let gain = f32::from_bits(self.program_gain.load(Ordering::Relaxed)) as f64;
        let db = (20.0 * gain.max(1e-5).log10() * 10.0).round() / 10.0;
        if db < 0.0 { db } else { 0.0 }
    }

    /// How far the on-air processor turns each band (low, mid, high) down (dB, 0 or below).
    pub fn processor_db(&self) -> [f64; 3] {
        self.band_reduction.each_ref().map(|r| -((f32::from_bits(r.load(Ordering::Relaxed)) as f64 * 10.0).round() / 10.0) + 0.0)
    }

    pub fn new(rate: u32) -> Self {
        Clock {
            rate,
            epoch: Instant::now(),
            anchor_frame: AtomicU64::new(0),
            anchor_nanos: AtomicU64::new(0),
            underruns: AtomicU64::new(0),
            level: [AtomicU32::new(0), AtomicU32::new(0)],
            silence_level: AtomicU32::new(0.003f32.to_bits()),
            last_loud: AtomicU64::new(0),
            program_gain: AtomicU32::new(1.0f32.to_bits()),
            band_reduction: [AtomicU32::new(0), AtomicU32::new(0), AtomicU32::new(0)],
            paused_frames: AtomicU64::new(0),
        }
    }

    fn publish(&self, frame: u64, plays_at: Instant) {
        let nanos = plays_at.saturating_duration_since(self.epoch).as_nanos() as u64;
        self.anchor_nanos.store(nanos, Ordering::Release);
        self.anchor_frame.store(frame, Ordering::Release);
    }

    /// The last published (frame, nanoseconds) pair.
    fn anchor(&self) -> (u64, u64) {
        (self.anchor_frame.load(Ordering::Acquire), self.anchor_nanos.load(Ordering::Acquire))
    }

    /// The frame that reaches the speakers at `instant`.
    pub fn frame_at(&self, instant: Instant) -> u64 {
        self.frame_from(self.anchor(), instant)
    }

    /// The frame at `instant` on the timeline of `anchor`.
    fn frame_from(&self, anchor: (u64, u64), instant: Instant) -> u64 {
        let frame = anchor.0 as i128;
        let anchor = anchor.1 as i128;
        let nanos = instant.saturating_duration_since(self.epoch).as_nanos() as i128;
        let scaled = (nanos - anchor) * self.rate as i128;
        let frames = (scaled + scaled.signum() * 500_000_000) / 1_000_000_000; // to the nearest frame
        (frame + frames).max(0) as u64
    }

    /// The moment `frame` reaches (or reached) the speakers.
    pub fn instant_of(&self, frame: u64) -> Instant {
        let anchor_frame = self.anchor_frame.load(Ordering::Acquire) as i128;
        let anchor = self.anchor_nanos.load(Ordering::Acquire) as i128;
        let nanos = anchor + (frame as i128 - anchor_frame) * 1_000_000_000 / self.rate as i128;
        if nanos >= 0 {
            self.epoch + Duration::from_nanos(nanos as u64)
        } else {
            self.epoch.checked_sub(Duration::from_nanos((-nanos) as u64)).unwrap_or(self.epoch)
        }
    }

    pub fn now_frame(&self) -> u64 {
        self.frame_at(Instant::now())
    }

    pub fn seconds(&self, frames: u64) -> f64 {
        frames as f64 / self.rate as f64
    }

    pub fn frames(&self, seconds: f64) -> u64 {
        (seconds.max(0.0) * self.rate as f64).round() as u64
    }
}

/// A deck as the mixer holds it.
pub struct Voice {
    pub shared: Arc<DeckShared>,
    pub ring: rtrb::Consumer<f32>,
    at: u64,
    gain: f32,
    ramp_step: f32,
    ramp_left: u32,
    stop_after_ramp: bool,
    pending_fade: Option<Fade>,
    started: bool,
    ended: bool,
    /// Frames to drop before playing on: what it would have played while the sound card was gone.
    skip: u64,
    /// Frames taken from its ring so far (played or skipped).
    taken: u64,
    /// A jingle button: plays even when paused, and dips the music while it plays.
    pub cart: bool,
    /// A voice track: dips the music while it plays (but pauses with it).
    pub talk: bool,
    /// A jingle's own dip (linear) while it plays; None: the usual (`Cmd::Duck`).
    pub duck: Option<f32>,
}

#[derive(Clone, Copy)]
struct Fade {
    at: u64,
    frames: u32,
    to: f32,
    stop: bool,
}

pub enum Cmd {
    /// Play a deck from engine frame `at` (now, if `at` has passed), fading in over `fade_in`.
    Start { voice: Box<Voice> },
    /// From frame `at`, ramp the deck's gain to `to` over `frames`; stop it there if `stop`.
    Fade { id: u64, at: u64, frames: u32, to: f32, stop: bool },
    Stop { id: u64 },
    Pause(bool),
    Master(f32),
    /// The music's level while a jingle button plays (1 = no dip).
    Duck(f32),
    /// The music's level while a script is read (a mention shown; 1 = no dip): held until set back to 1.
    ScriptDuck(f32),
    /// A playing jingle's own dip changed (linear; None: the usual).
    VoiceDuck { id: u64, duck: Option<f32> },
    /// The on-air processor's preset (an index in `processor::PRESETS`; 0 = off).
    Process(usize),
    /// A live input (mic/line; which one, 0 = mic 1) to play, or none.
    Live(usize, Option<Box<Live>>),
    /// Where to copy the program for streaming (before the volume): one ring per server.
    Taps(Box<Vec<rtrb::Producer<f32>>>),
    /// The program limiter on or off (it delays the program the same either way).
    Limit(bool),
    /// The break recorder's copy of the program (`aircheck`): given once, at the start (never replaced: nothing is
    /// freed on the audio thread).
    RecordTap(Box<rtrb::Producer<f32>>),
}

/// The most mic/line inputs at once.
pub const MAX_INPUTS: usize = 4;

/// The live input as the mixer sees it: what the input thread captured, and its settings.
pub struct Live {
    ring: rtrb::Consumer<f32>,
    shared: Arc<crate::input::LiveShared>,
}

impl Live {
    pub fn new(ring: rtrb::Consumer<f32>, shared: Arc<crate::input::LiveShared>) -> Box<Live> {
        Box::new(Live { ring, shared })
    }
}

/// How long the mic takes to open or close.
const MIC_FADE_SECONDS: f32 = 0.05;

#[allow(dead_code)]
pub enum Note {
    Started { id: u64, frame: u64 },
    Ended { id: u64, frame: u64 },
    /// A finished deck handed back, so its memory is freed off the audio thread.
    Release(Box<Voice>),
    /// A live input replaced: freed off the audio thread too.
    ReleaseLive(Box<Live>),
    /// A streaming tap replaced: the same.
    ReleaseTaps(Box<Vec<rtrb::Producer<f32>>>),
}

impl Voice {
    pub fn new(shared: Arc<DeckShared>, ring: rtrb::Consumer<f32>, at: u64, fade_in: u32) -> Box<Voice> {
        let mut voice = Box::new(Voice {
            shared,
            ring,
            at,
            gain: 1.0,
            ramp_step: 0.0,
            ramp_left: 0,
            stop_after_ramp: false,
            pending_fade: None,
            started: false,
            ended: false,
            skip: 0,
            taken: 0,
            cart: false,
            talk: false,
            duck: None,
        });
        if fade_in > 0 {
            voice.gain = 0.0;
            voice.ramp_to(1.0, fade_in);
        }
        voice
    }

    fn ramp_to(&mut self, to: f32, frames: u32) {
        if frames == 0 {
            self.gain = to;
            self.ramp_left = 0;
        } else {
            self.ramp_step = (to - self.gain) / frames as f32;
            self.ramp_left = frames;
        }
    }
}

/// Mixes the decks. Owned by the audio thread.
pub struct Mixer {
    cmds: rtrb::Consumer<Cmd>,
    notes: rtrb::Producer<Note>,
    voices: Vec<Box<Voice>>,
    clock: u64,
    paused: bool,
    master: f32,
    shared: Arc<Clock>,
    resync: bool,
    /// After `resync`: the timeline to keep to, and for how many more buffers to check it (a new
    /// stream's first buffers say they play earlier than they do).
    keep_to: (u64, u64),
    keep_checks: u32,
    /// The music's level now, and while a jingle plays (it moves between them over DUCK_SECONDS).
    duck: f32,
    duck_to: f32,
    /// The music's level while a script is read (`Cmd::ScriptDuck`).
    script_duck: f32,
    /// The level meter's held peaks.
    held: [f32; 2],
    live: [Option<Box<Live>>; MAX_INPUTS],
    /// The mic fader's level now.
    live_gain: [f32; MAX_INPUTS],
    taps: Box<Vec<rtrb::Producer<f32>>>,
    record_tap: Option<Box<rtrb::Producer<f32>>>,
    /// The limiter on the whole program (the sum of decks, jingles and the mic), before the volume,
    /// the stream and the card. It delays everything by `delay`, counted in the output's latency.
    program: crate::limiter::Limiter,
    limit_on: bool,
    delay: Duration,
    /// Its gain for the status: the lowest lately.
    limiting: f32,
    /// The on-air processor (before the limiter) and how far its bands turned down lately (dB).
    processor: crate::processor::Processor,
    band_held: [f32; 3],
}

/// How long the music takes to dip, and to come back, around a jingle.
const DUCK_SECONDS: f32 = 0.25;

impl Mixer {
    pub fn new(cmds: rtrb::Consumer<Cmd>, notes: rtrb::Producer<Note>, shared: Arc<Clock>) -> Self {
        let program = crate::limiter::Limiter::primed(shared.rate);
        let shared_rate = shared.rate;
        let delay = Duration::from_nanos(program.delay_frames() as u64 * 1_000_000_000 / shared.rate as u64);
        Mixer { cmds, notes, voices: Vec::with_capacity(MAX_VOICES), clock: 0, paused: false, master: 1.0, shared, resync: false, keep_to: (0, 0), keep_checks: 0, duck: 1.0, duck_to: 1.0, script_duck: 1.0, held: [0.0; 2], live: Default::default(), live_gain: [0.0; MAX_INPUTS], taps: Box::new(Vec::new()), record_tap: None, program, limit_on: true, delay, limiting: 1.0, processor: crate::processor::Processor::new(shared_rate), band_held: [0.0; 3] }
    }

    fn apply(&mut self, cmd: Cmd) {
        match cmd {
            Cmd::Start { voice } => {
                if self.voices.len() < MAX_VOICES {
                    self.voices.push(voice);
                } else {
                    voice.shared.finished.store(true, Ordering::Release);
                    let _ = self.notes.push(Note::Release(voice));
                }
            }
            Cmd::Fade { id, at, frames, to, stop } => {
                if let Some(voice) = self.voices.iter_mut().find(|v| v.shared.id == id) {
                    voice.pending_fade = Some(Fade { at, frames, to, stop });
                }
            }
            Cmd::Stop { id } => {
                if let Some(voice) = self.voices.iter_mut().find(|v| v.shared.id == id) {
                    voice.ended = true;
                }
            }
            Cmd::Pause(paused) => self.paused = paused,
            Cmd::Master(gain) => self.master = gain.clamp(0.0, 2.0),
            Cmd::Duck(level) => self.duck_to = level.clamp(0.0, 1.0),
            Cmd::ScriptDuck(level) => self.script_duck = level.clamp(0.0, 1.0),
            Cmd::VoiceDuck { id, duck } => {
                if let Some(voice) = self.voices.iter_mut().find(|v| v.shared.id == id) {
                    voice.duck = duck.map(|d| d.clamp(0.0, 1.0));
                }
            }
            Cmd::Limit(on) => self.limit_on = on,
            Cmd::RecordTap(tap) => {
                if self.record_tap.is_none() {
                    self.record_tap = Some(tap);
                }
            }
            Cmd::Process(preset) => self.processor.set(preset),
            Cmd::Taps(taps) => {
                let old = std::mem::replace(&mut self.taps, taps);
                {
                    let _ = self.notes.push(Note::ReleaseTaps(old));
                }
            }
            Cmd::Live(index, live) => {
                if let Some(slot) = self.live.get_mut(index) {
                    if let Some(old) = std::mem::replace(slot, live) {
                        let _ = self.notes.push(Note::ReleaseLive(old));
                    }
                    self.live_gain[index] = 0.0;
                }
            }
        }
    }

    /// After the sound card was gone: on its first buffer on the new output the mixer gets back on
    /// time (see `jump_to`).
    pub fn resync(&mut self) {
        self.resync = true;
    }

    /// The clock jumps to `frame` (what the wall clock says it is), what was playing goes on from
    /// where it would be by now, and fades that would have finished are done.
    fn jump_to(&mut self, frame: u64) {
        let gap = frame.saturating_sub(self.clock);
        for voice in self.voices.iter_mut() {
            if voice.started {
                voice.skip += gap;
            }
            if let Some(fade) = voice.pending_fade {
                if fade.at + fade.frames as u64 <= frame {
                    voice.pending_fade = None;
                    voice.gain = fade.to;
                    voice.ramp_left = 0;
                    if fade.stop {
                        voice.ended = true;
                    }
                }
            }
            if voice.ramp_left > 0 && voice.started {
                // a fade under way: finish it in the frames that are left of it
                let to = voice.gain + voice.ramp_step * voice.ramp_left as f32;
                let left = (voice.ramp_left as u64).saturating_sub(gap) as u32;
                voice.ramp_to(to, left);
                if left == 0 && voice.stop_after_ramp {
                    voice.ended = true;
                }
            }
        }
        self.clock = self.clock.max(frame);
    }

    /// Fills `out` (interleaved, `out_channels` per frame) and tells the clock that its first
    /// frame reaches the speakers at `plays_at`.
    pub fn render(&mut self, out: &mut [f32], out_channels: usize, plays_at: Instant) {
        // what is mixed now reaches the card the program limiter's delay later
        let plays_at = plays_at + self.delay;
        while let Ok(cmd) = self.cmds.pop() {
            self.apply(cmd);
        }
        if self.resync {
            self.resync = false;
            self.keep_to = self.shared.anchor();
            self.keep_checks = RESYNC_CHECKS;
        }
        if self.keep_checks > 0 {
            self.keep_checks -= 1;
            let frame = self.shared.frame_from(self.keep_to, plays_at);
            // behind the timeline by more than a millisecond: catch up (it never runs ahead)
            if frame > self.clock + self.shared.rate as u64 / 1000 || self.keep_checks + 1 == RESYNC_CHECKS {
                self.jump_to(frame);
            }
        }
        self.shared.publish(self.clock, plays_at);
        // decks catching up after the card was gone drop what they have ready of the missed audio
        for voice in self.voices.iter_mut().filter(|v| v.skip > 0) {
            let frames = (voice.skip as usize).min(voice.ring.slots() / CHANNELS);
            if frames > 0 {
                if let Ok(chunk) = voice.ring.read_chunk(frames * CHANNELS) {
                    chunk.commit_all();
                    voice.skip -= frames as u64;
                    voice.taken += frames as u64;
                    voice.shared.consumed.fetch_add(frames as u64, Ordering::Relaxed);
                }
            }
        }
        let frames = out.len() / out_channels.max(1);
        if self.paused {
            // paused: the timeline of what is paused stops too. What plays, a fade on its way and
            // what is due next all move later by this buffer, so a song goes on where it was paused
            // (its position, the next song's start and its crossfade unchanged); jingles play on.
            let held = frames as u64;
            for voice in self.voices.iter_mut().filter(|v| !v.cart && !v.ended) {
                if voice.started {
                    voice.shared.start_frame.fetch_add(held, Ordering::AcqRel);
                } else {
                    voice.at += held;
                }
                if let Some(fade) = voice.pending_fade.as_mut() {
                    fade.at += held;
                }
            }
            self.shared.paused_frames.fetch_add(held, Ordering::Release);
        }
        let duck_step = 1.0 / (DUCK_SECONDS * self.shared.rate as f32);
        let mut peak = [0.0f32; 2];
        // the live inputs: keep their rings short (an input's clock drifts from the card's), and read
        // their settings once per buffer; the music dips by the most of the open ones
        let (mut live_target, mut mic_duck) = ([0.0f32; MAX_INPUTS], 1.0f32);
        let live_step = 1.0 / (MIC_FADE_SECONDS * self.shared.rate as f32);
        for (i, live) in self.live.iter_mut().enumerate() {
            let Some(live) = live.as_mut() else { continue };
            let keep = (frames * 2).max(self.shared.rate as usize / 50) * CHANNELS;
            let ready = live.ring.slots();
            if ready > keep + frames * CHANNELS {
                let drop = (ready - keep) / CHANNELS * CHANNELS;
                if let Ok(chunk) = live.ring.read_chunk(drop) {
                    chunk.commit_all();
                }
            }
            if live.shared.open.load(Ordering::Relaxed) {
                live_target[i] = f32::from_bits(live.shared.gain.load(Ordering::Relaxed));
                mic_duck = mic_duck.min(f32::from_bits(live.shared.duck.load(Ordering::Relaxed)));
            }
        }
        let mut loudest = 0.0f32; // before the master volume
        let silence_level = f32::from_bits(self.shared.silence_level.load(Ordering::Relaxed));
        self.program.lowest_gain = 1.0;
        for f in 0..frames {
            let now = self.clock;
            let (mut left, mut right) = (0.0f32, 0.0f32);
            let (mut cart_left, mut cart_right) = (0.0f32, 0.0f32);
            let paused = self.paused;
            // the music dips by the most of the jingles (and voice tracks) playing
            let mut cart_duck = 1.0f32;
            for v in self.voices.iter() {
                if (v.cart || (v.talk && !paused)) && !v.ended && now >= v.at {
                    cart_duck = cart_duck.min(v.duck.unwrap_or(self.duck_to));
                }
            }
            let target = cart_duck.min(mic_duck).min(self.script_duck);
            if self.duck < target {
                self.duck = (self.duck + duck_step).min(target);
            } else if self.duck > target {
                self.duck = (self.duck - duck_step).max(target);
            }
            {
                for voice in self.voices.iter_mut() {
                    if voice.ended || now < voice.at || (self.paused && !voice.cart) {
                        continue;
                    }
                    if !voice.started {
                        let ready = voice.ring.slots() >= START_READY_FRAMES * CHANNELS || voice.shared.done.load(Ordering::Acquire);
                        if !ready && voice.skip == 0 {
                            voice.at = now + 1; // not ready: waits (nothing heard of it yet, so nothing lost)
                            continue;
                        }
                        voice.started = true;
                        voice.shared.start_frame.store(now, Ordering::Release);
                        let _ = self.notes.push(Note::Started { id: voice.shared.id, frame: now });
                    }
                    if let Some(fade) = voice.pending_fade {
                        if now >= fade.at {
                            voice.pending_fade = None;
                            voice.stop_after_ramp = fade.stop;
                            voice.ramp_to(fade.to, fade.frames);
                        }
                    }
                    if voice.taken >= voice.shared.end_frames.load(Ordering::Acquire) {
                        voice.ended = true; // its audible end (the rest is silence)
                    } else if voice.skip > 0 {
                        // still dropping missed audio: silent, and not an underrun
                        if voice.shared.done.load(Ordering::Acquire) && voice.ring.slots() < CHANNELS {
                            voice.ended = true;
                        }
                    } else if voice.ring.slots() >= CHANNELS {
                        let l = voice.ring.pop().unwrap_or(0.0);
                        let r = voice.ring.pop().unwrap_or(0.0);
                        if voice.ramp_left > 0 {
                            voice.gain += voice.ramp_step;
                            voice.ramp_left -= 1;
                        }
                        voice.taken += 1;
                        if voice.cart || voice.talk {
                            cart_left += l * voice.gain;
                            cart_right += r * voice.gain;
                        } else {
                            left += l * voice.gain;
                            right += r * voice.gain;
                        }
                        voice.shared.consumed.fetch_add(1, Ordering::Relaxed);
                    } else if voice.shared.done.load(Ordering::Acquire) && voice.ring.slots() < CHANNELS {
                        voice.ended = true; // played to the end
                    } else {
                        self.shared.underruns.fetch_add(1, Ordering::Relaxed);
                        voice.shared.underruns.fetch_add(1, Ordering::Relaxed);
                    }
                    if voice.stop_after_ramp && voice.ramp_left == 0 {
                        voice.ended = true;
                    }
                }
            }
            for (i, live) in self.live.iter_mut().enumerate() {
                let Some(live) = live.as_mut() else { continue };
                let gain = &mut self.live_gain[i];
                if *gain < live_target[i] {
                    *gain = (*gain + live_step).min(live_target[i]);
                } else if *gain > live_target[i] {
                    *gain = (*gain - live_step).max(live_target[i]);
                }
                if live.ring.slots() >= CHANNELS {
                    let l = live.ring.pop().unwrap_or(0.0);
                    let r = live.ring.pop().unwrap_or(0.0);
                    cart_left += l * *gain;
                    cart_right += r * *gain;
                }
            }
            loudest = loudest.max((left * self.duck + cart_left).abs()).max((right * self.duck + cart_right).abs());
            let mixed = self.processor.step([left * self.duck + cart_left, right * self.duck + cart_right]);
            let [program_left, program_right] = self.program.step(mixed, self.limit_on);
            for tap in self.taps.iter_mut().chain(self.record_tap.as_deref_mut()) {
                if tap.slots() >= CHANNELS {
                    let _ = tap.push(program_left);
                    let _ = tap.push(program_right);
                }
            }
            left = (program_left * self.master).clamp(-1.0, 1.0);
            right = (program_right * self.master).clamp(-1.0, 1.0);
            peak[0] = peak[0].max(left.abs());
            peak[1] = peak[1].max(right.abs());
            let frame = &mut out[f * out_channels..(f + 1) * out_channels];
            match out_channels {
                1 => frame[0] = 0.5 * (left + right),
                _ => {
                    frame[0] = left;
                    frame[1] = right;
                    for extra in frame.iter_mut().skip(2) {
                        *extra = 0.0;
                    }
                }
            }
            self.clock += 1;
        }
        if loudest > silence_level {
            self.shared.last_loud.store(self.clock, Ordering::Relaxed);
        }
        // the level meter: the peak, or the held one falling 20 dB a second
        let fall = 0.1f32.powf(frames as f32 / self.shared.rate as f32);
        self.limiting = self.program.lowest_gain.min(self.limiting / fall).min(1.0);
        self.shared.program_gain.store(self.limiting.to_bits(), Ordering::Relaxed);
        let back = 20.0 * frames as f32 / self.shared.rate as f32;
        for k in 0..3 {
            self.band_held[k] = self.processor.reduction_db[k].max(self.band_held[k] - back);
            self.processor.reduction_db[k] = 0.0;
            self.shared.band_reduction[k].store(self.band_held[k].to_bits(), Ordering::Relaxed);
        }
        for ch in 0..2 {
            self.held[ch] = peak[ch].max(self.held[ch] * fall);
            self.shared.level[ch].store(self.held[ch].to_bits(), Ordering::Relaxed);
        }
        // hand finished decks back to the control thread
        let mut i = 0;
        while i < self.voices.len() {
            if self.voices[i].ended {
                let voice = self.voices.swap_remove(i);
                voice.shared.stop.store(true, Ordering::Release);
                voice.shared.finished.store(true, Ordering::Release);
                let _ = self.notes.push(Note::Ended { id: voice.shared.id, frame: self.clock });
                let _ = self.notes.push(Note::Release(voice));
            } else {
                i += 1;
            }
        }
    }
}

/// Holds the mixer inside a running output. When the output ends (stopped, failed to start, or its
/// thread exits) the mixer is sent back, so a new output can carry on with it.
struct Slot {
    mixer: Option<Mixer>,
    back: mpsc::Sender<Mixer>,
}

impl Drop for Slot {
    fn drop(&mut self) {
        if let Some(mixer) = self.mixer.take() {
            let _ = self.back.send(mixer);
        }
    }
}

/// Keeps the sound output running; dropping it stops the audio and sends its mixer back.
pub enum Output {
    Device { _stream: cpal::Stream, name: String, lost: Arc<AtomicBool> },
    Null { stop: Arc<AtomicBool>, thread: Option<std::thread::JoinHandle<()>> },
}

impl Output {
    pub fn name(&self) -> String {
        match self {
            Output::Device { name, .. } => name.clone(),
            Output::Null { .. } => "none (silent clock)".to_string(),
        }
    }

    /// The sound card stopped working (unplugged, its driver restarted, the default output changed).
    pub fn lost(&self) -> bool {
        match self {
            Output::Device { lost, .. } => lost.load(Ordering::Acquire),
            Output::Null { .. } => false,
        }
    }
}

impl Drop for Output {
    fn drop(&mut self) {
        if let Output::Null { stop, thread } = self {
            stop.store(true, Ordering::Release);
            if let Some(thread) = thread.take() {
                let _ = thread.join();
            }
        }
    }
}

pub fn list_devices() -> Vec<String> {
    let host = cpal::default_host();
    let mut names = Vec::new();
    if let Ok(devices) = host.output_devices() {
        for device in devices {
            if let Ok(description) = device.description() {
                names.push(description.name().to_string());
            }
        }
    }
    names
}

/// The sound card to use: one whose name contains `wanted` (any case), or the default.
pub fn find_device(wanted: Option<&str>) -> Result<(cpal::Device, String), String> {
    let host = cpal::default_host();
    if let Some(wanted) = wanted.filter(|w| !w.is_empty()) {
        let wanted = wanted.to_lowercase();
        for device in host.output_devices().map_err(|e| e.to_string())? {
            if let Ok(description) = device.description() {
                if description.name().to_lowercase().contains(&wanted) {
                    return Ok((device, description.name().to_string()));
                }
            }
        }
        return Err(format!("no sound output named like \"{wanted}\""));
    }
    let device = host.default_output_device().ok_or("no default sound output")?;
    let name = device.description().map(|d| d.name().to_string()).unwrap_or_else(|_| "default".into());
    Ok((device, name))
}

/// The sound card's rate, to build the mixer with before the stream starts.
pub fn device_rate(device: &cpal::Device) -> Result<u32, String> {
    let config = device.default_output_config().map_err(|e| e.to_string())?;
    Ok(config.sample_rate() as u32)
}

/// `delay`: the card's delay beyond what it reports (Config::output_delay_ms).
/// On an error the mixer is sent back through `back`.
pub fn start_device(device: cpal::Device, name: String, mixer: Mixer, delay: Duration, back: &mpsc::Sender<Mixer>) -> Result<Output, String> {
    let rate = mixer.shared.rate;
    let mixer = Slot { mixer: Some(mixer), back: back.clone() };
    let supported = device.default_output_config().map_err(|e| e.to_string())?;
    let format = supported.sample_format();
    let config: cpal::StreamConfig = supported.into();
    if config.sample_rate as u32 != rate {
        return Err(format!("{name} now runs at {} Hz, the engine at {rate} Hz", config.sample_rate));
    }
    let lost = Arc::new(AtomicBool::new(false));
    let stream = match format {
        cpal::SampleFormat::F32 => build::<f32>(&device, &config, mixer, delay, lost.clone())?,
        cpal::SampleFormat::I16 => build::<i16>(&device, &config, mixer, delay, lost.clone())?,
        cpal::SampleFormat::I32 => build::<i32>(&device, &config, mixer, delay, lost.clone())?,
        cpal::SampleFormat::U16 => build::<u16>(&device, &config, mixer, delay, lost.clone())?,
        cpal::SampleFormat::F64 => build::<f64>(&device, &config, mixer, delay, lost.clone())?,
        other => return Err(format!("unsupported sample format {other}")),
    };
    stream.play().map_err(|e| e.to_string())?;
    Ok(Output::Device { _stream: stream, name, lost })
}

fn build<T>(device: &cpal::Device, config: &cpal::StreamConfig, mut slot: Slot, delay: Duration, lost: Arc<AtomicBool>) -> Result<cpal::Stream, String>
where
    T: SizedSample + FromSample<f32>,
{
    let channels = config.channels as usize;
    let mut scratch: Vec<f32> = vec![0.0; 16384 * channels];
    let stream = device
        .build_output_stream(
            config.clone(),
            move |data: &mut [T], info: &cpal::OutputCallbackInfo| {
                let stamp = info.timestamp();
                let latency = stamp.playback.duration_since(stamp.callback);
                let plays_at = Instant::now() + latency + delay;
                if scratch.len() < data.len() {
                    scratch.resize(data.len(), 0.0); // only if the card asks for a bigger buffer than ever before
                }
                let buf = &mut scratch[..data.len()];
                if let Some(mixer) = slot.mixer.as_mut() {
                    mixer.render(buf, channels, plays_at);
                }
                for (out, sample) in data.iter_mut().zip(buf.iter()) {
                    *out = T::from_sample(*sample);
                }
            },
            move |err: cpal::Error| {
                use cpal::ErrorKind::*;
                // glitches and notices keep the stream; anything else means it has to be opened again
                if !matches!(err.kind(), Xrun | RealtimeDenied | DeviceChanged) {
                    lost.store(true, Ordering::Release);
                }
                eprintln!("audio output: {err}");
            },
            None,
        )
        .map_err(|e| e.to_string())?;
    Ok(stream)
}

/// No sound card: the mixer runs on a timer so the clock, schedule and play log work (tests, servers).
pub fn start_null(mixer: Mixer, rate: u32, back: &mpsc::Sender<Mixer>) -> Output {
    let mut slot = Slot { mixer: Some(mixer), back: back.clone() };
    let stop = Arc::new(AtomicBool::new(false));
    let stop_flag = stop.clone();
    let thread = std::thread::Builder::new()
        .name("radiq-null-output".into())
        .spawn(move || {
            let block = (rate / 100) as usize; // 10 ms
            let mut buf = vec![0.0f32; block * CHANNELS];
            let start = Instant::now();
            let mut blocks: u64 = 0;
            while !stop_flag.load(Ordering::Acquire) {
                let due = start + Duration::from_millis(10 * blocks);
                let now = Instant::now();
                if due > now {
                    std::thread::sleep(due - now);
                }
                if let Some(mixer) = slot.mixer.as_mut() {
                    mixer.render(&mut buf, CHANNELS, due);
                }
                blocks += 1;
            }
        })
        .expect("start the silent output");
    Output::Null { stop, thread: Some(thread) }
}
