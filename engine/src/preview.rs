//! The preview output: a second sound output (headphones), apart from the station's, for hearing
//! songs while recording a voice track (the end of the song before, then the start of the song
//! after) without anything going on air. Config `preview_device` (part of a name, "null" for none
//! with the timing kept, unset = off).
//!
//! Like the mixer, its callback never locks, waits or allocates: decks come in through a queue
//! and go back through another to be freed.

use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use cpal::traits::{DeviceTrait, StreamTrait};
use cpal::{FromSample, SizedSample};

use crate::audio::{DeckShared, CHANNELS};

/// Two players: the song before the voice track and the song after it.
pub const SLOTS: usize = 2;
pub const BEFORE: usize = 0;
pub const AFTER: usize = 1;

type Deck = Box<(Arc<DeckShared>, rtrb::Consumer<f32>)>;

enum Cmd {
    Play(usize, Deck),
    Stop(usize),
}

/// What the control side reads.
#[derive(Default)]
pub struct Shared {
    /// Frames each slot has played of its deck (0 when nothing plays in it).
    pub played: [AtomicU64; SLOTS],
    /// Each slot plays something.
    pub busy: [AtomicBool; SLOTS],
    /// The output is gone (the device was unplugged).
    pub lost: AtomicBool,
}

struct Player {
    cmds: rtrb::Consumer<Cmd>,
    trash: rtrb::Producer<Deck>,
    slots: [Option<Deck>; SLOTS],
    shared: Arc<Shared>,
}

impl Player {
    fn retire(&mut self, slot: usize) {
        if let Some(deck) = self.slots[slot].take() {
            deck.0.stop.store(true, Ordering::Release);
            deck.0.finished.store(true, Ordering::Release);
            // the queue holds as many as can be sent; if it is full the deck waits in the slot's place
            if let Err(rtrb::PushError::Full(deck)) = self.trash.push(deck) {
                self.slots[slot] = Some(deck);
                return;
            }
        }
        self.shared.busy[slot].store(false, Ordering::Release);
    }

    fn render(&mut self, out: &mut [f32], channels: usize) {
        while let Ok(cmd) = self.cmds.pop() {
            match cmd {
                Cmd::Play(slot, deck) => {
                    self.retire(slot);
                    if self.slots[slot].is_none() {
                        self.slots[slot] = Some(deck);
                        self.shared.played[slot].store(0, Ordering::Release);
                        self.shared.busy[slot].store(true, Ordering::Release);
                    }
                }
                Cmd::Stop(slot) => self.retire(slot),
            }
        }
        out.fill(0.0);
        let frames = out.len() / channels.max(1);
        for slot in 0..SLOTS {
            let Some(deck) = self.slots[slot].as_mut() else { continue };
            let (shared, ring) = (&deck.0, &mut deck.1);
            let end = shared.end_frames.load(Ordering::Acquire);
            let mut played = self.shared.played[slot].load(Ordering::Relaxed);
            let mut over = false;
            for frame in 0..frames {
                if played >= end || ring.slots() < CHANNELS {
                    // nothing more ready: over when the decoder is done, else it is late (silence)
                    over = played >= end || (shared.done.load(Ordering::Acquire) && ring.slots() < CHANNELS);
                    if over {
                        break;
                    }
                    continue;
                }
                let l = ring.pop().unwrap_or(0.0);
                let r = ring.pop().unwrap_or(0.0);
                let at = frame * channels;
                if channels == 1 {
                    out[at] += 0.5 * (l + r);
                } else {
                    out[at] += l;
                    out[at + 1] += r;
                }
                played += 1;
            }
            self.shared.played[slot].store(played, Ordering::Release);
            shared.consumed.store(played, Ordering::Release);
            if over {
                self.retire(slot);
            }
        }
        for s in out.iter_mut() {
            *s = s.clamp(-1.0, 1.0);
        }
    }
}

/// An open preview output.
pub struct Preview {
    pub name: String,
    pub rate: u32,
    pub shared: Arc<Shared>,
    cmds: rtrb::Producer<Cmd>,
    trash: rtrb::Consumer<Deck>,
    _stream: Option<cpal::Stream>,
    stop: Arc<AtomicBool>,
}

impl Drop for Preview {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Release);
    }
}

impl Preview {
    /// Opens `wanted` ("null": a timer, no sound; else a device whose name contains it).
    pub fn open(wanted: &str, null_rate: u32) -> Result<Preview, String> {
        let (cmds, cmd_rx) = rtrb::RingBuffer::new(16);
        let (trash_tx, trash) = rtrb::RingBuffer::new(16);
        let shared = Arc::new(Shared::default());
        let mut player = Player { cmds: cmd_rx, trash: trash_tx, slots: [None, None], shared: shared.clone() };
        let stop = Arc::new(AtomicBool::new(false));
        if wanted.eq_ignore_ascii_case("null") {
            let rate = null_rate;
            let flag = stop.clone();
            std::thread::Builder::new()
                .name("radiq-preview-null".into())
                .spawn(move || {
                    let block = (rate / 100) as usize;
                    let mut buf = vec![0.0f32; block * CHANNELS];
                    let start = Instant::now();
                    let mut blocks = 0u32;
                    while !flag.load(Ordering::Acquire) {
                        let due = start + Duration::from_millis(10) * blocks;
                        if let Some(wait) = due.checked_duration_since(Instant::now()) {
                            std::thread::sleep(wait);
                        }
                        player.render(&mut buf, CHANNELS);
                        blocks += 1;
                    }
                })
                .map_err(|e| e.to_string())?;
            return Ok(Preview { name: "null".into(), rate, shared, cmds, trash, _stream: None, stop });
        }
        let (device, name) = crate::audio::find_device(Some(wanted))?;
        let supported = device.default_output_config().map_err(|e| e.to_string())?;
        let format = supported.sample_format();
        let config: cpal::StreamConfig = supported.into();
        let rate = config.sample_rate as u32;
        let lost = shared.clone();
        let stream = match format {
            cpal::SampleFormat::F32 => build::<f32>(&device, &config, player, lost)?,
            cpal::SampleFormat::I16 => build::<i16>(&device, &config, player, lost)?,
            cpal::SampleFormat::I32 => build::<i32>(&device, &config, player, lost)?,
            cpal::SampleFormat::U16 => build::<u16>(&device, &config, player, lost)?,
            cpal::SampleFormat::F64 => build::<f64>(&device, &config, player, lost)?,
            other => return Err(format!("unsupported sample format {other}")),
        };
        stream.play().map_err(|e| e.to_string())?;
        Ok(Preview { name, rate, shared, cmds, trash, _stream: Some(stream), stop })
    }

    /// Plays a deck (opened at `self.rate`) in `slot`, in place of what played there.
    pub fn play(&mut self, slot: usize, deck: Arc<DeckShared>, ring: rtrb::Consumer<f32>) -> Result<(), String> {
        self.free();
        self.cmds.push(Cmd::Play(slot, Box::new((deck, ring)))).map_err(|_| "the preview output is busy".to_string())
    }

    pub fn stop(&mut self, slot: usize) {
        self.free();
        let _ = self.cmds.push(Cmd::Stop(slot));
    }

    /// Frees the decks the output is done with.
    pub fn free(&mut self) {
        while self.trash.pop().is_ok() {}
    }

    pub fn seconds(&self, slot: usize) -> Option<f64> {
        self.shared.busy[slot].load(Ordering::Acquire).then(|| self.shared.played[slot].load(Ordering::Acquire) as f64 / self.rate as f64)
    }
}

fn build<T>(device: &cpal::Device, config: &cpal::StreamConfig, mut player: Player, shared: Arc<Shared>) -> Result<cpal::Stream, String>
where
    T: SizedSample + FromSample<f32>,
{
    let channels = config.channels as usize;
    let mut scratch: Vec<f32> = vec![0.0; 16384 * channels];
    device
        .build_output_stream(
            config.clone(),
            move |data: &mut [T], _: &cpal::OutputCallbackInfo| {
                if scratch.len() < data.len() {
                    scratch.resize(data.len(), 0.0);
                }
                let buf = &mut scratch[..data.len()];
                player.render(buf, channels);
                for (out, sample) in data.iter_mut().zip(buf.iter()) {
                    *out = T::from_sample(*sample);
                }
            },
            move |err: cpal::Error| {
                use cpal::ErrorKind::*;
                if !matches!(err.kind(), Xrun | RealtimeDenied | DeviceChanged) {
                    shared.lost.store(true, Ordering::Release);
                }
                eprintln!("preview output: {err}");
            },
            None,
        )
        .map_err(|e| e.to_string())
}
