//! Mic processing, in the input's own thread (never in the mixer): a noise gate that turns the room
//! down between words, then a compressor that evens the voice out. Both look at the input after the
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

/// What the processor is told to do (read from the shared atomics once per block).
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Settings {
    /// The gate's threshold (linear), or None for no gate.
    pub gate: Option<f32>,
    /// The compressor's threshold (dBFS) and ratio, or None.
    pub compressor: Option<(f32, f32)>,
}

pub struct Processor {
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
}

fn to_lin(db: f32) -> f32 {
    10f32.powf(db / 20.0)
}

impl Processor {
    pub fn new(rate: u32) -> Self {
        let rate = rate.max(1) as f32;
        let range = to_lin(GATE_RANGE_DB);
        Processor {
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
        }
    }

    /// Whether the gate lets the voice through now.
    pub fn gate_open(&self) -> bool {
        self.hold > 0
    }

    /// One frame (as captured, before the gain) in; out processed. `gain` is the mic's gain (linear),
    /// which the mixer applies afterwards.
    pub fn process(&mut self, l: f32, r: f32, gain: f32, settings: &Settings) -> (f32, f32) {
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
        let amp = to_lin(db);
        let frames = (seconds * RATE as f32) as usize;
        let mut most = 0.0f32;
        for i in 0..frames {
            let v = amp * (2.0 * std::f32::consts::PI * 1000.0 * i as f32 / RATE as f32).sin();
            let (out, _) = p.process(v, v, 1.0, settings);
            if i > frames * 3 / 4 {
                most = most.max(out.abs());
            }
        }
        20.0 * most.max(1e-9).log10()
    }

    #[test]
    fn the_gate_turns_the_room_down_and_lets_the_voice_through() {
        let settings = Settings { gate: Some(to_lin(-40.0)), compressor: None };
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
            let settings = Settings { gate: None, compressor: Some((threshold, ratio)) };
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
}
