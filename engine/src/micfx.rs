//! Mic processing, in the input's own thread (never in the mixer): an equalizer (a bass cut against
//! rumble and pops, a presence lift for clarity), a de-esser that turns down sharp "s" and "sh"
//! sounds, a noise gate that turns the room down between words, then a compressor that evens the
//! voice out. Both look at the input after the
//! mic's gain (so their thresholds are levels as heard), and the mixer still applies the gain and the
//! mic's fade; voice-track recordings get the same processing. Nothing here allocates or locks.

/// How far the gate turns the room down when nobody talks.
pub const GATE_RANGE_DB: f32 = -30.0;
/// The gate stays open this long after the voice drops under its threshold (between words).
const GATE_HOLD_SECONDS: f32 = 0.2;
/// It opens this fast...
const GATE_OPEN_SECONDS: f32 = 0.002;
/// ...and closes this slowly (from open to its range).
const GATE_CLOSE_SECONDS: f32 = 0.15;
const COMP_ATTACK_SECONDS: f32 = 0.005;
const COMP_RELEASE_SECONDS: f32 = 0.2;

/// The compressor's settings by name: (threshold dBFS, ratio). Its make-up gain is half what it takes
/// off a full-scale voice, so the voice comes out a little louder and much more even.
pub fn compressor(name: &str) -> Option<(f32, f32)> {
    match name {
        "light" => Some((-18.0, 2.0)),
        "medium" => Some((-22.0, 3.0)),
        "strong" => Some((-26.0, 5.0)),
        _ => None,
    }
}

pub const COMPRESSORS: [&str; 4] = ["off", "light", "medium", "strong"];

/// The de-esser's settings by name: (threshold dBFS of the sound above `DEESS_HZ`, ratio, the most it
/// turns that sound down in dB). Only the sound above `DEESS_HZ` is turned down, and only while it is
/// loud: the voice itself is left alone.
pub fn de_esser(name: &str) -> Option<(f32, f32, f32)> {
    match name {
        "light" => Some((-30.0, 3.0, 6.0)),
        "medium" => Some((-34.0, 4.0, 9.0)),
        "strong" => Some((-38.0, 6.0, 12.0)),
        _ => None,
    }
}

pub const DE_ESSERS: [&str; 4] = ["off", "light", "medium", "strong"];
const DEESS_HZ: f32 = 5000.0;
const DEESS_ATTACK_SECONDS: f32 = 0.001;
const DEESS_RELEASE_SECONDS: f32 = 0.06;

/// The bass cut's range (Hz) and the presence lift's (dB), and where the lift is centred.
pub const LOW_CUT_RANGE: (f64, f64) = (40.0, 300.0);
pub const PRESENCE_MAX_DB: f64 = 9.0;
const PRESENCE_HZ: f32 = 3000.0;
const PRESENCE_Q: f32 = 1.0;

/// A second-order filter (RBJ's cookbook), for two channels; transposed direct form II.
#[derive(Clone, Copy, Default)]
pub(crate) struct Biquad {
    b: [f32; 3],
    a: [f32; 2],
    z: [[f32; 2]; 2],
}

impl Biquad {
    fn set(&mut self, b: [f32; 3], a: [f32; 3]) {
        self.b = [b[0] / a[0], b[1] / a[0], b[2] / a[0]];
        self.a = [a[1] / a[0], a[2] / a[0]];
    }

    /// A 12 dB/octave high-pass at `hz` (Butterworth).
    pub(crate) fn high_pass(&mut self, hz: f32, rate: f32) {
        let w = 2.0 * std::f32::consts::PI * hz / rate;
        let (sin, cos) = w.sin_cos();
        let alpha = sin / (2.0 * std::f32::consts::FRAC_1_SQRT_2);
        self.set([(1.0 + cos) / 2.0, -(1.0 + cos), (1.0 + cos) / 2.0], [1.0 + alpha, -2.0 * cos, 1.0 - alpha]);
    }

    /// A 12 dB/octave low-pass at `hz` (Butterworth).
    pub(crate) fn low_pass(&mut self, hz: f32, rate: f32) {
        let w = 2.0 * std::f32::consts::PI * hz / rate;
        let (sin, cos) = w.sin_cos();
        let alpha = sin / (2.0 * std::f32::consts::FRAC_1_SQRT_2);
        self.set([(1.0 - cos) / 2.0, 1.0 - cos, (1.0 - cos) / 2.0], [1.0 + alpha, -2.0 * cos, 1.0 - alpha]);
    }

    /// A peak of `db` at `hz`.
    fn peak(&mut self, hz: f32, q: f32, db: f32, rate: f32) {
        let a = 10f32.powf(db / 40.0);
        let w = 2.0 * std::f32::consts::PI * hz / rate;
        let (sin, cos) = w.sin_cos();
        let alpha = sin / (2.0 * q);
        self.set([1.0 + alpha * a, -2.0 * cos, 1.0 - alpha * a], [1.0 + alpha / a, -2.0 * cos, 1.0 - alpha / a]);
    }

    pub(crate) fn run(&mut self, ch: usize, x: f32) -> f32 {
        let z = &mut self.z[ch];
        let y = self.b[0] * x + z[0];
        z[0] = self.b[1] * x - self.a[0] * y + z[1];
        z[1] = self.b[2] * x - self.a[1] * y;
        y
    }
}

/// What the processor is told to do (read from the shared atomics once per block).
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Settings {
    /// The gate's threshold (linear), or None for no gate.
    pub gate: Option<f32>,
    /// The compressor's threshold (dBFS) and ratio, or None.
    pub compressor: Option<(f32, f32)>,
    /// The bass cut (Hz), or None.
    pub low_cut: Option<f32>,
    /// The presence lift (dB; 0 = none).
    pub presence_db: f32,
    /// The de-esser's threshold (dBFS), ratio and most reduction (dB), or None.
    pub de_esser: Option<(f32, f32, f32)>,
}

pub struct Processor {
    rate: f32,
    low_cut: Biquad,
    presence: Biquad,
    /// The settings the filters are set for (they are set again when these change).
    eq_for: (Option<f32>, f32),
    gate_range: f32,
    hold_frames: u32,
    hold: u32,
    open_step: f32,
    close_coef: f32,
    env_decay: f32,
    gate_env: f32,
    gate_gain: f32,
    attack: f32,
    release: f32,
    comp_env: f32,
    /// The most the compressor turned down since it was last read (dB, 0 or more).
    pub reduction_db: f32,
    /// The de-esser: a crossover at `DEESS_HZ` (Linkwitz-Riley, two Butterworth filters each, so
    /// the bands add up to the input, only shifted in phase), the high band's level and how fast that
    /// follows.
    split_low: [Biquad; 2],
    split_high: [Biquad; 2],
    ess_env: f32,
    ess_attack: f32,
    ess_release: f32,
    /// The most the de-esser turned the "s" sounds down since it was last read (dB, 0 or more).
    pub deess_db: f32,
}

fn to_lin(db: f32) -> f32 {
    10f32.powf(db / 20.0)
}

impl Processor {
    pub fn new(rate: u32) -> Self {
        let rate = rate.max(1) as f32;
        let range = to_lin(GATE_RANGE_DB);
        Processor {
            rate,
            low_cut: Biquad::default(),
            presence: Biquad::default(),
            eq_for: (None, 0.0),
            gate_range: range,
            hold_frames: (GATE_HOLD_SECONDS * rate) as u32,
            hold: 0,
            open_step: 1.0 / (GATE_OPEN_SECONDS * rate),
            close_coef: (range.ln() / (GATE_CLOSE_SECONDS * rate)).exp(),
            env_decay: (-1.0 / (0.01 * rate)).exp(),
            gate_env: 0.0,
            gate_gain: 1.0,
            attack: 1.0 - (-1.0 / (COMP_ATTACK_SECONDS * rate)).exp(),
            release: 1.0 - (-1.0 / (COMP_RELEASE_SECONDS * rate)).exp(),
            comp_env: 0.0,
            reduction_db: 0.0,
            split_low: {
                let mut low = Biquad::default();
                low.low_pass(DEESS_HZ.min(rate * 0.45), rate);
                [low; 2]
            },
            split_high: {
                let mut high = Biquad::default();
                high.high_pass(DEESS_HZ.min(rate * 0.45), rate);
                [high; 2]
            },
            ess_env: 0.0,
            ess_attack: 1.0 - (-1.0 / (DEESS_ATTACK_SECONDS * rate)).exp(),
            ess_release: 1.0 - (-1.0 / (DEESS_RELEASE_SECONDS * rate)).exp(),
            deess_db: 0.0,
        }
    }

    /// Turns the sound above `DEESS_HZ` down while it is loud: the low band plus the high band,
    /// turned down by what is over the threshold.
    fn de_ess(&mut self, l: f32, r: f32, gain: f32, settings: &Settings) -> (f32, f32) {
        let Some((threshold, ratio, most)) = settings.de_esser else { return (l, r) };
        let [a, b] = &mut self.split_low;
        let (ll, lr) = (b.run(0, a.run(0, l)), b.run(1, a.run(1, r)));
        let [a, b] = &mut self.split_high;
        let (hl, hr) = (b.run(0, a.run(0, l)), b.run(1, a.run(1, r)));
        let level = hl.abs().max(hr.abs()) * gain;
        let coef = if level > self.ess_env { self.ess_attack } else { self.ess_release };
        self.ess_env += (level - self.ess_env) * coef;
        let over = 20.0 * self.ess_env.max(1e-6).log10() - threshold;
        let reduction = if over > 0.0 { (over * (1.0 - 1.0 / ratio)).min(most) } else { 0.0 };
        self.deess_db = self.deess_db.max(reduction);
        let g = to_lin(-reduction);
        (ll + hl * g, lr + hr * g)
    }

    /// The bass cut and the presence lift (no work when they are off).
    fn equalize(&mut self, mut l: f32, mut r: f32, settings: &Settings) -> (f32, f32) {
        let wanted = (settings.low_cut, settings.presence_db);
        if wanted != self.eq_for {
            // the filters' memory is kept: a change while talking doesn't click
            if let Some(hz) = settings.low_cut {
                self.low_cut.high_pass(hz, self.rate);
            }
            if settings.presence_db > 0.0 {
                self.presence.peak(PRESENCE_HZ, PRESENCE_Q, settings.presence_db, self.rate);
            }
            self.eq_for = wanted;
        }
        if settings.low_cut.is_some() {
            (l, r) = (self.low_cut.run(0, l), self.low_cut.run(1, r));
        }
        if settings.presence_db > 0.0 {
            (l, r) = (self.presence.run(0, l), self.presence.run(1, r));
        }
        (l, r)
    }

    /// Whether the gate lets the voice through now.
    pub fn gate_open(&self) -> bool {
        self.hold > 0
    }

    /// One frame (as captured, before the gain) in; out processed. `gain` is the mic's gain (linear),
    /// which the mixer applies afterwards.
    pub fn process(&mut self, l: f32, r: f32, gain: f32, settings: &Settings) -> (f32, f32) {
        let (l, r) = self.equalize(l, r, settings);
        let (l, r) = self.de_ess(l, r, gain, settings);
        let peak = l.abs().max(r.abs()) * gain;
        let mut g = 1.0;
        match settings.gate {
            Some(threshold) => {
                self.gate_env = peak.max(self.gate_env * self.env_decay);
                if self.gate_env >= threshold {
                    self.hold = self.hold_frames.max(1);
                } else if self.hold > 0 {
                    self.hold -= 1;
                }
                if self.hold > 0 {
                    self.gate_gain = (self.gate_gain + self.open_step).min(1.0);
                } else {
                    self.gate_gain = (self.gate_gain * self.close_coef).max(self.gate_range);
                }
                g *= self.gate_gain;
            }
            None => {
                self.gate_gain = 1.0;
                self.hold = 1;
            }
        }
        if let Some((threshold, ratio)) = settings.compressor {
            let level = peak * g;
            let coef = if level > self.comp_env { self.attack } else { self.release };
            self.comp_env += (level - self.comp_env) * coef;
            let over = 20.0 * self.comp_env.max(1e-6).log10() - threshold;
            let reduction = if over > 0.0 { over * (1.0 - 1.0 / ratio) } else { 0.0 };
            self.reduction_db = self.reduction_db.max(reduction);
            let makeup = -threshold * (1.0 - 1.0 / ratio) / 2.0;
            g *= to_lin(makeup - reduction);
        }
        (l * g, r * g)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const RATE: u32 = 48_000;

    /// The level (dBFS) of a 1 kHz tone at `db` after `seconds` through the processor.
    fn through(p: &mut Processor, db: f32, seconds: f32, settings: &Settings) -> f32 {
        tone_through(p, 1000.0, db, seconds, settings)
    }

    fn tone_through(p: &mut Processor, hz: f32, db: f32, seconds: f32, settings: &Settings) -> f32 {
        let amp = to_lin(db);
        let frames = (seconds * RATE as f32) as usize;
        let mut most = 0.0f32;
        for i in 0..frames {
            let v = amp * (2.0 * std::f32::consts::PI * hz * i as f32 / RATE as f32).sin();
            let (out, _) = p.process(v, v, 1.0, settings);
            if i > frames * 3 / 4 {
                most = most.max(out.abs());
            }
        }
        20.0 * most.max(1e-9).log10()
    }

    #[test]
    fn the_gate_turns_the_room_down_and_lets_the_voice_through() {
        let settings = Settings { gate: Some(to_lin(-40.0)), ..Settings::default() };
        let mut p = Processor::new(RATE);
        // room noise at -50 dBFS: down by the range
        let room = through(&mut p, -50.0, 1.0, &settings);
        assert!((room - (-50.0 + GATE_RANGE_DB)).abs() < 0.5, "{room}");
        assert!(!p.gate_open());
        // a voice at -20 dBFS: through untouched, at once
        let voice = through(&mut p, -20.0, 0.05, &settings);
        assert!((voice + 20.0).abs() < 0.1, "{voice}");
        assert!(p.gate_open());
        // no gate: nothing changes
        let mut p = Processor::new(RATE);
        assert!((through(&mut p, -50.0, 0.5, &Settings::default()) + 50.0).abs() < 0.1);
    }

    #[test]
    fn the_compressor_evens_the_voice_out() {
        for name in ["light", "medium", "strong"] {
            let (threshold, ratio) = compressor(name).unwrap();
            let settings = Settings { compressor: Some((threshold, ratio)), ..Settings::default() };
            let makeup = -threshold * (1.0 - 1.0 / ratio) / 2.0;
            // under the threshold: only the make-up gain
            let mut p = Processor::new(RATE);
            let quiet = through(&mut p, threshold - 10.0, 1.0, &settings);
            assert!((quiet - (threshold - 10.0 + makeup)).abs() < 0.3, "{name}: {quiet}");
            // 12 dB over it: 12 / ratio over, plus the make-up
            let mut p = Processor::new(RATE);
            let loud = through(&mut p, threshold + 12.0, 1.0, &settings);
            assert!((loud - (threshold + 12.0 / ratio + makeup)).abs() < 0.6, "{name}: {loud}");
            assert!((p.reduction_db - 12.0 * (1.0 - 1.0 / ratio)).abs() < 0.6, "{name}: {}", p.reduction_db);
            // 22 dB apart in, much less apart out
            assert!(loud - quiet < 22.0 - 5.0, "{name}: {}", loud - quiet);
        }
        assert_eq!(compressor("off"), None);
    }

    #[test]
    fn the_equalizer_cuts_the_bass_and_lifts_the_presence() {
        let level = |hz: f32, settings: Settings| tone_through(&mut Processor::new(RATE), hz, -20.0, 0.5, &settings);
        let cut = Settings { low_cut: Some(150.0), ..Settings::default() };
        // rumble at 40 Hz: down by about 12 dB an octave (two below 150 Hz: ~23 dB)
        assert!(level(40.0, cut) < -20.0 - 18.0, "{}", level(40.0, cut));
        // at the cut: -3 dB; the voice (1 kHz) untouched
        assert!((level(150.0, cut) + 23.0).abs() < 0.5, "{}", level(150.0, cut));
        assert!((level(1000.0, cut) + 20.0).abs() < 0.2, "{}", level(1000.0, cut));
        let lift = Settings { presence_db: 6.0, ..Settings::default() };
        assert!((level(3000.0, lift) + 14.0).abs() < 0.3, "{}", level(3000.0, lift));
        assert!((level(200.0, lift) + 20.0).abs() < 0.3, "{}", level(200.0, lift));
        // off: nothing changes
        assert!((level(40.0, Settings::default()) + 20.0).abs() < 0.1);
    }

    #[test]
    fn the_de_esser_turns_down_the_s_sounds_only() {
        let level = |hz: f32, db: f32, settings: Settings| {
            let mut p = Processor::new(RATE);
            let out = tone_through(&mut p, hz, db, 0.5, &settings);
            (out, p.deess_db)
        };
        let mut last = 0.0;
        for name in ["light", "medium", "strong"] {
            let settings = Settings { de_esser: de_esser(name), ..Settings::default() };
            let (_, ratio, most) = de_esser(name).unwrap();
            // a loud "s" (7 kHz at -10 dBFS): turned down by its most
            let (s, reduced) = level(7000.0, -10.0, settings);
            assert!((reduced - most).abs() < 0.1, "{name}: {reduced}");
            // (near the crossover the low band still carries some of it)
            assert!(s < -10.0 - 0.6 * most && s > -10.0 - most - 1.0, "{name}: {s}");
            assert!(s < last, "{name}: {s} not below {last}");
            last = s;
            // the voice (1 kHz, as loud): left alone
            let (voice, none) = level(1000.0, -10.0, settings);
            assert!((voice + 10.0).abs() < 0.3 && none == 0.0, "{name}: {voice} {none}");
            // a quiet "s": left alone too
            let (quiet, _) = level(7000.0, -50.0, settings);
            assert!((quiet + 50.0).abs() < 0.3, "{name}: {quiet}");
            assert!(ratio > 1.0);
        }
        // off: nothing changes
        assert!((level(7000.0, -10.0, Settings::default()).0 + 10.0).abs() < 0.1);
        assert_eq!(de_esser("off"), None);
    }
}
