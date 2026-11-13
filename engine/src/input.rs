//! Mic/line input: a sound input (a microphone, or a mixing desk's line out) played live through the
//! mixer. The mic is closed at start; opening it fades it in and dips the music (talk-over).
//!
//! A thread holds the input stream. Its callback converts what it captures to stereo at the engine's
//! rate (linear interpolation: enough for a voice) and pushes it into a ring that the mixer reads
//! (`audio::Live`); nothing in the callback allocates or locks. On the way it goes through the mic
//! processing (`micfx`: a noise gate and a compressor). "test-tone" is a built-in input (a 1 kHz
//! tone at -20 dBFS) for tests on PCs without a mic.

use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::{mpsc, Arc};
use std::time::Duration;

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{FromSample, SizedSample};

use crate::audio::CHANNELS;

/// What the engine and the mixer share about the input.
pub struct LiveShared {
    /// The mic is open (the mixer fades it in and dips the music).
    pub open: AtomicBool,
    /// Its gain (linear, f32 bits).
    pub gain: AtomicU32,
    /// The music's level while it is open (linear, f32 bits).
    pub duck: AtomicU32,
    /// The input's peak level (0-1, f32 bits), falling 20 dB a second.
    pub level: AtomicU32,
    /// The input stream failed (the device was unplugged...).
    pub lost: AtomicBool,
    /// A voice track is being recorded: the input is also pushed into the recording ring.
    pub recording: AtomicBool,
    /// The noise gate's threshold (linear, f32 bits; 0 = no gate) and the compressor (an index in
    /// `micfx::COMPRESSORS`; 0 = off).
    pub gate: AtomicU32,
    pub compressor: AtomicU32,
    /// The equalizer: the bass cut (Hz, f32 bits; 0 = off) and the presence lift (dB, f32 bits).
    pub low_cut: AtomicU32,
    pub presence: AtomicU32,
    /// The de-esser (an index in `micfx::DE_ESSERS`; 0 = off).
    pub de_esser: AtomicU32,
    /// What the processing is doing: the compressor's and the de-esser's most recent reductions (dB,
    /// f32 bits) and whether the gate is open.
    pub reduction: AtomicU32,
    pub deessing: AtomicU32,
    pub gate_open: AtomicBool,
}

impl LiveShared {
    pub fn new(gain_db: f64, duck_db: f64) -> Arc<Self> {
        let shared = LiveShared {
            open: AtomicBool::new(false),
            gain: AtomicU32::new(0),
            duck: AtomicU32::new(0),
            level: AtomicU32::new(0),
            lost: AtomicBool::new(false),
            recording: AtomicBool::new(false),
            gate: AtomicU32::new(0),
            compressor: AtomicU32::new(0),
            low_cut: AtomicU32::new(0),
            presence: AtomicU32::new(0),
            de_esser: AtomicU32::new(0),
            reduction: AtomicU32::new(0),
            deessing: AtomicU32::new(0),
            gate_open: AtomicBool::new(true),
        };
        shared.set(gain_db, duck_db);
        Arc::new(shared)
    }

    pub fn set(&self, gain_db: f64, duck_db: f64) {
        self.gain.store(db(gain_db).to_bits(), Ordering::Relaxed);
        self.duck.store(db(duck_db).to_bits(), Ordering::Relaxed);
    }

    /// The mic processing (Config::input): the gate's threshold (dBFS after the gain; None = no
    /// gate), the compressor's name ("off", "light", "medium", "strong") and the equalizer.
    pub fn set_processing(&self, c: &crate::config::InputConfig) {
        self.gate.store(c.gate_db.map(db).unwrap_or(0.0).to_bits(), Ordering::Relaxed);
        let index = crate::micfx::COMPRESSORS.iter().position(|n| *n == c.compressor).unwrap_or(0);
        self.compressor.store(index as u32, Ordering::Relaxed);
        self.low_cut.store((c.low_cut_hz.unwrap_or(0.0) as f32).to_bits(), Ordering::Relaxed);
        self.presence.store((c.presence_db as f32).to_bits(), Ordering::Relaxed);
        let index = crate::micfx::DE_ESSERS.iter().position(|n| *n == c.de_esser).unwrap_or(0);
        self.de_esser.store(index as u32, Ordering::Relaxed);
    }

    /// The processing settings and the gain (linear), read once per block of input.
    fn processing(&self) -> (crate::micfx::Settings, f32) {
        let gate = f32::from_bits(self.gate.load(Ordering::Relaxed));
        let name = crate::micfx::COMPRESSORS.get(self.compressor.load(Ordering::Relaxed) as usize).copied().unwrap_or("off");
        let low_cut = f32::from_bits(self.low_cut.load(Ordering::Relaxed));
        let settings = crate::micfx::Settings {
            gate: (gate > 0.0).then_some(gate),
            compressor: crate::micfx::compressor(name),
            low_cut: (low_cut > 0.0).then_some(low_cut),
            presence_db: f32::from_bits(self.presence.load(Ordering::Relaxed)).max(0.0),
            de_esser: crate::micfx::DE_ESSERS.get(self.de_esser.load(Ordering::Relaxed) as usize).and_then(|n| crate::micfx::de_esser(n)),
        };
        (settings, f32::from_bits(self.gain.load(Ordering::Relaxed)))
    }

    /// Publishes what the processor did in the last block.
    fn processed(&self, fx: &mut crate::micfx::Processor) {
        self.reduction.store(fx.reduction_db.to_bits(), Ordering::Relaxed);
        fx.reduction_db = 0.0;
        self.deessing.store(fx.deess_db.to_bits(), Ordering::Relaxed);
        fx.deess_db = 0.0;
        self.gate_open.store(fx.gate_open(), Ordering::Relaxed);
    }

    /// How far the compressor is turning the voice down (dB, 0 or below).
    /// How much the de-esser turned the "s" sounds down in the last block (dB, 0 or less).
    pub fn deessing_db(&self) -> f64 {
        -((f32::from_bits(self.deessing.load(Ordering::Relaxed)) as f64 * 10.0).round() / 10.0) + 0.0
    }

    pub fn reduction_db(&self) -> f64 {
        -((f32::from_bits(self.reduction.load(Ordering::Relaxed)) as f64 * 10.0).round() / 10.0) + 0.0
    }

    pub fn level_db(&self) -> f64 {
        let v = f32::from_bits(self.level.load(Ordering::Relaxed)) as f64;
        if v > 1e-5 { (20.0 * v.log10() * 10.0).round() / 10.0 } else { -100.0 }
    }
}

fn db(value: f64) -> f32 {
    10f32.powf(value as f32 / 20.0)
}

/// The sound inputs on this PC (and the built-in test tone).
pub fn list_inputs() -> Vec<String> {
    let mut names = Vec::new();
    if let Ok(devices) = cpal::default_host().input_devices() {
        for device in devices {
            if let Ok(description) = device.description() {
                names.push(description.name().to_string());
            }
        }
    }
    names.push("test-tone".into());
    names
}

/// A running input: dropping it (or `stop`) ends its thread and stream.
pub struct Running {
    pub name: String,
    stop: mpsc::Sender<()>,
}

impl Running {
    pub fn stop(self) {
        let _ = self.stop.send(());
    }
}

/// Both rings the input feeds: the mixer's, and the recording's (only while recording).
pub struct Rings {
    pub live: rtrb::Producer<f32>,
    pub record: rtrb::Producer<f32>,
}

/// Starts the input named like `wanted` (any case; empty = the default input), feeding `rings`
/// (stereo at `rate`). Returns once the stream runs, or with why it can't.
pub fn start(wanted: &str, rate: u32, producer: Rings, shared: Arc<LiveShared>) -> Result<Running, String> {
    let (stop_tx, stop_rx) = mpsc::channel::<()>();
    let (ready_tx, ready_rx) = mpsc::channel::<Result<String, String>>();
    let wanted = wanted.to_string();
    std::thread::Builder::new()
        .name("radiq-input".into())
        .spawn(move || {
            if wanted.eq_ignore_ascii_case("test-tone") {
                test_tone(rate, producer, shared, ready_tx, stop_rx);
                return;
            }
            let (device, name) = match find_input(&wanted) {
                Ok(found) => found,
                Err(e) => {
                    let _ = ready_tx.send(Err(e));
                    return;
                }
            };
            let stream = match open_stream(&device, rate, producer, shared) {
                Ok(stream) => stream,
                Err(e) => {
                    let _ = ready_tx.send(Err(format!("{name}: {e}")));
                    return;
                }
            };
            let _ = ready_tx.send(Ok(name));
            let _ = stop_rx.recv(); // holds the stream until told to stop (or the engine drops it)
            drop(stream);
        })
        .map_err(|e| e.to_string())?;
    let name = ready_rx.recv_timeout(Duration::from_secs(10)).map_err(|_| "the input didn't start".to_string())??;
    Ok(Running { name, stop: stop_tx })
}

fn find_input(wanted: &str) -> Result<(cpal::Device, String), String> {
    let host = cpal::default_host();
    if !wanted.is_empty() {
        let lower = wanted.to_lowercase();
        for device in host.input_devices().map_err(|e| e.to_string())? {
            if let Ok(description) = device.description() {
                if description.name().to_lowercase().contains(&lower) {
                    return Ok((device, description.name().to_string()));
                }
            }
        }
        return Err(format!("no sound input named like \"{wanted}\""));
    }
    let device = host.default_input_device().ok_or("no default sound input")?;
    let name = device.description().map(|d| d.name().to_string()).unwrap_or_else(|_| "default input".into());
    Ok((device, name))
}

fn open_stream(device: &cpal::Device, rate: u32, producer: Rings, shared: Arc<LiveShared>) -> Result<cpal::Stream, String> {
    let supported = device.default_input_config().map_err(|e| e.to_string())?;
    let format = supported.sample_format();
    let config: cpal::StreamConfig = supported.into();
    let stream = match format {
        cpal::SampleFormat::F32 => build::<f32>(device, &config, rate, producer, shared)?,
        cpal::SampleFormat::I16 => build::<i16>(device, &config, rate, producer, shared)?,
        cpal::SampleFormat::I32 => build::<i32>(device, &config, rate, producer, shared)?,
        cpal::SampleFormat::U16 => build::<u16>(device, &config, rate, producer, shared)?,
        cpal::SampleFormat::F64 => build::<f64>(device, &config, rate, producer, shared)?,
        other => return Err(format!("unsupported sample format {other}")),
    };
    stream.play().map_err(|e| e.to_string())?;
    Ok(stream)
}

/// Converts captured frames (any channels, any rate) to stereo at the engine's rate.
struct Converter {
    step: f64,
    phase: f64,
    last: (f32, f32),
    held: f32,
    fall: f32,
    /// The mic processing (at the engine's rate).
    fx: crate::micfx::Processor,
}

impl Converter {
    fn new(in_rate: u32, out_rate: u32) -> Self {
        Converter { step: in_rate as f64 / out_rate as f64, phase: 0.0, last: (0.0, 0.0), held: 0.0, fall: 0.1f32.powf(1.0 / in_rate as f32), fx: crate::micfx::Processor::new(out_rate) }
    }

    /// One captured frame in; pushes the output frames that fall before it, processed (into the
    /// recording ring too when `recording`).
    fn push(&mut self, l: f32, r: f32, rings: &mut Rings, recording: bool, fx: &(crate::micfx::Settings, f32)) {
        while self.phase < 1.0 {
            let t = self.phase as f32;
            let (a, b) = self.last;
            let (x, y) = self.fx.process(a + (l - a) * t, b + (r - b) * t, fx.1, &fx.0);
            if rings.live.slots() >= CHANNELS {
                let _ = rings.live.push(x);
                let _ = rings.live.push(y);
            }
            if recording && rings.record.slots() >= CHANNELS {
                let _ = rings.record.push(x);
                let _ = rings.record.push(y);
            }
            self.phase += self.step;
        }
        self.phase -= 1.0;
        self.last = (l, r);
        self.held = (self.held * self.fall).max(l.abs()).max(r.abs());
    }
}

fn build<T>(device: &cpal::Device, config: &cpal::StreamConfig, rate: u32, mut producer: Rings, shared: Arc<LiveShared>) -> Result<cpal::Stream, String>
where
    T: SizedSample,
    f32: FromSample<T>,
{
    let channels = config.channels as usize;
    let mut converter = Converter::new(config.sample_rate as u32, rate);
    let level = shared.clone();
    device
        .build_input_stream(
            config.clone(),
            move |data: &[T], _: &cpal::InputCallbackInfo| {
                let recording = level.recording.load(Ordering::Relaxed);
                let fx = level.processing();
                for frame in data.chunks_exact(channels.max(1)) {
                    let l = frame[0].to_sample::<f32>();
                    let r = if channels > 1 { frame[1].to_sample::<f32>() } else { l };
                    converter.push(l, r, &mut producer, recording, &fx);
                }
                level.level.store(converter.held.to_bits(), Ordering::Relaxed);
                level.processed(&mut converter.fx);
            },
            move |err: cpal::Error| {
                use cpal::ErrorKind::*;
                if !matches!(err.kind(), Xrun | RealtimeDenied | DeviceChanged) {
                    shared.lost.store(true, Ordering::Release);
                }
                eprintln!("audio input: {err}");
            },
            None,
        )
        .map_err(|e| e.to_string())
}

/// The built-in test input: a 1 kHz tone at -20 dBFS, pushed in 10 ms blocks at real time.
fn test_tone(rate: u32, mut producer: Rings, shared: Arc<LiveShared>, ready: mpsc::Sender<Result<String, String>>, stop: mpsc::Receiver<()>) {
    let _ = ready.send(Ok("test-tone".into()));
    let amplitude = 0.1f32;
    let begun = std::time::Instant::now();
    let mut sent: u64 = 0;
    let mut processor = crate::micfx::Processor::new(rate);
    loop {
        match stop.recv_timeout(Duration::from_millis(10)) {
            Err(mpsc::RecvTimeoutError::Timeout) => {}
            _ => return,
        }
        let due = (begun.elapsed().as_secs_f64() * rate as f64) as u64;
        let fx = shared.processing();
        while sent < due {
            let raw = amplitude * (2.0 * std::f32::consts::PI * 1000.0 * (sent % rate as u64) as f32 / rate as f32).sin();
            let (v, _) = processor.process(raw, raw, fx.1, &fx.0);
            if producer.live.slots() >= CHANNELS {
                let _ = producer.live.push(v);
                let _ = producer.live.push(v);
            }
            if shared.recording.load(Ordering::Relaxed) && producer.record.slots() >= CHANNELS {
                let _ = producer.record.push(v);
                let _ = producer.record.push(v);
            }
            sent += 1;
        }
        shared.level.store(amplitude.to_bits(), Ordering::Relaxed);
        shared.processed(&mut processor);
    }
}
