//! The on-air processor: the whole program split into three bands (Linkwitz-Riley crossovers at
//! 200 Hz and 3 kHz; the low band goes through the same all-pass as the other two, so the bands add
//! up flat), each with its own compressor and make-up gain. It evens out the sound across the bass,
//! the voice and the treble (a bass-heavy song doesn't push the voice down); the program limiter
//! comes after it. It runs in the mixer: no allocation, no locks.

use crate::micfx::Biquad;

pub const PRESETS: [&str; 4] = ["off", "gentle", "standard", "loud"];
const LOW_HZ: f32 = 200.0;
const HIGH_HZ: f32 = 3000.0;

/// One band's compressor: threshold (dBFS), ratio, attack and release (seconds), make-up (dB).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Band {
    pub threshold: f32,
    pub ratio: f32,
    pub attack: f32,
    pub release: f32,
    pub makeup: f32,
}

const fn band(threshold: f32, ratio: f32, attack_ms: f32, release_ms: f32, makeup: f32) -> Band {
    Band { threshold, ratio, attack: attack_ms / 1000.0, release: release_ms / 1000.0, makeup }
}

/// The bands (low, mid, high) of a preset (an index in `PRESETS`), or None for off.
pub fn preset(index: usize) -> Option<[Band; 3]> {
    match index {
        1 => Some([band(-22.0, 2.0, 30.0, 400.0, 2.0), band(-20.0, 2.0, 20.0, 300.0, 2.0), band(-24.0, 2.0, 10.0, 200.0, 2.0)]),
        2 => Some([band(-24.0, 3.0, 20.0, 300.0, 4.0), band(-22.0, 3.0, 15.0, 250.0, 4.0), band(-26.0, 3.0, 5.0, 150.0, 4.0)]),
        3 => Some([band(-28.0, 4.0, 10.0, 250.0, 7.0), band(-26.0, 4.0, 10.0, 200.0, 7.0), band(-30.0, 4.0, 3.0, 120.0, 7.0)]),
        _ => None,
    }
}

/// A 24 dB/octave Linkwitz-Riley filter: two Butterworth filters in a row.
#[derive(Clone, Copy, Default)]
struct Lr4([Biquad; 2]);

impl Lr4 {
    fn low(hz: f32, rate: f32) -> Self {
        let mut b = Biquad::default();
        b.low_pass(hz, rate);
        Lr4([b; 2])
    }

    fn high(hz: f32, rate: f32) -> Self {
        let mut b = Biquad::default();
        b.high_pass(hz, rate);
        Lr4([b; 2])
    }

    fn run(&mut self, ch: usize, x: f32) -> f32 {
        let [a, b] = &mut self.0;
        b.run(ch, a.run(ch, x))
    }
}

pub struct Processor {
    rate: f32,
    preset: usize,
    bands: [Band; 3],
    /// Each band's attack and release coefficients.
    coefs: [(f32, f32); 3],
    split_low: (Lr4, Lr4),
    split_high: (Lr4, Lr4),
    /// The low band's all-pass (the high crossover's two halves, added).
    low_pass_through: (Lr4, Lr4),
    /// Each band's level (dB), followed with its attack and release.
    env: [f32; 3],
    /// The most each band turned down since it was last read (dB, 0 or more).
    pub reduction_db: [f32; 3],
}

impl Processor {
    pub fn new(rate: u32) -> Self {
        let rate = rate.max(1) as f32;
        let high = HIGH_HZ.min(rate * 0.45);
        let mut p = Processor {
            rate,
            preset: 0,
            bands: [band(0.0, 1.0, 10.0, 100.0, 0.0); 3],
            coefs: [(1.0, 1.0); 3],
            split_low: (Lr4::low(LOW_HZ, rate), Lr4::high(LOW_HZ, rate)),
            split_high: (Lr4::low(high, rate), Lr4::high(high, rate)),
            low_pass_through: (Lr4::low(high, rate), Lr4::high(high, rate)),
            env: [-100.0; 3],
            reduction_db: [0.0; 3],
        };
        p.set(0);
        p
    }

    /// Chooses the preset (an index in `PRESETS`; 0 = off).
    pub fn set(&mut self, index: usize) {
        self.preset = if index < PRESETS.len() { index } else { 0 };
        if let Some(bands) = preset(self.preset) {
            self.set_bands(bands);
        }
    }

    /// Sets the bands by hand (the tests).
    pub fn set_bands(&mut self, bands: [Band; 3]) {
        self.bands = bands;
        let coef = |seconds: f32| 1.0 - (-1.0 / (seconds.max(1e-4) * self.rate)).exp();
        self.coefs = bands.map(|b| (coef(b.attack), coef(b.release)));
        if self.preset == 0 {
            self.preset = usize::MAX; // on, by hand
        }
    }

    /// One frame of the program in, processed out (as it came when off).
    pub fn step(&mut self, frame: [f32; 2]) -> [f32; 2] {
        if self.preset == 0 {
            return frame;
        }
        let mut split = [[0.0f32; 2]; 3];
        for (ch, x) in frame.into_iter().enumerate() {
            let low = self.split_low.0.run(ch, x);
            let rest = self.split_low.1.run(ch, x);
            split[0][ch] = self.low_pass_through.0.run(ch, low) + self.low_pass_through.1.run(ch, low);
            split[1][ch] = self.split_high.0.run(ch, rest);
            split[2][ch] = self.split_high.1.run(ch, rest);
        }
        let mut out = [0.0f32; 2];
        for k in 0..3 {
            let [l, r] = split[k];
            let level = 20.0 * l.abs().max(r.abs()).max(1e-6).log10();
            let (attack, release) = self.coefs[k];
            let env = &mut self.env[k];
            *env += (level - *env) * if level > *env { attack } else { release };
            let b = self.bands[k];
            let over = *env - b.threshold;
            let reduction = if over > 0.0 { over * (1.0 - 1.0 / b.ratio) } else { 0.0 };
            self.reduction_db[k] = self.reduction_db[k].max(reduction);
            let g = 10f32.powf((b.makeup - reduction) / 20.0);
            out[0] += l * g;
            out[1] += r * g;
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const RATE: u32 = 48_000;

    /// The level (dBFS, as the peak of a sine: the RMS + 3 dB) of the last quarter of `seconds` of a
    /// tone at `hz` and `db` through `p`.
    fn tone(p: &mut Processor, hz: f32, db: f32, seconds: f32) -> f32 {
        let amp = 10f32.powf(db / 20.0);
        let frames = (seconds * RATE as f32) as usize;
        let (mut sum, mut n) = (0.0f64, 0);
        for i in 0..frames {
            let v = amp * (2.0 * std::f32::consts::PI * hz * i as f32 / RATE as f32).sin();
            let [out, _] = p.step([v, v]);
            if i > frames * 3 / 4 {
                sum += (out as f64).powi(2);
                n += 1;
            }
        }
        (10.0 * (2.0 * sum / n.max(1) as f64).max(1e-18).log10()) as f32
    }

    #[test]
    fn the_bands_add_up_flat() {
        // no compression and no make-up: what comes out is what went in, at any pitch
        let flat = band(0.0, 1.0, 10.0, 100.0, 0.0);
        for hz in [50.0, 150.0, 200.0, 400.0, 1000.0, 2500.0, 3000.0, 5000.0, 12000.0] {
            let mut p = Processor::new(RATE);
            p.set_bands([flat; 3]);
            let out = tone(&mut p, hz, -20.0, 0.5);
            assert!((out + 20.0).abs() < 0.2, "{hz} Hz: {out}");
        }
        // off: untouched
        let mut p = Processor::new(RATE);
        assert!((tone(&mut p, 1000.0, -20.0, 0.2) + 20.0).abs() < 0.01);
    }

    #[test]
    fn each_band_evens_out_its_own_sound() {
        for index in 1..PRESETS.len() {
            let bands = preset(index).unwrap();
            for (k, hz) in [60.0f32, 1000.0, 8000.0].into_iter().enumerate() {
                let b = bands[k];
                // quiet: only the make-up
                let mut p = Processor::new(RATE);
                p.set(index);
                let quiet = tone(&mut p, hz, b.threshold - 12.0, 1.0);
                assert!((quiet - (b.threshold - 12.0 + b.makeup)).abs() < 0.6, "{} band {k}: {quiet}", PRESETS[index]);
                assert!(p.reduction_db[k] < 0.1);
                // 12 dB over: 12 / ratio over, plus the make-up; only its band turns down
                let mut p = Processor::new(RATE);
                p.set(index);
                let loud = tone(&mut p, hz, b.threshold + 12.0, 1.5);
                // (the level is followed as it averages, a little under a sine's peak: up to 1.5 dB less is turned down)
                let wanted = 12.0 * (1.0 - 1.0 / b.ratio);
                assert!((loud - (b.threshold + 12.0 + b.makeup - wanted)).abs() < 1.6, "{} band {k}: {loud}", PRESETS[index]);
                assert!(p.reduction_db[k] > wanted - 1.6 && p.reduction_db[k] < wanted + 0.5, "{} band {k}: {:?}", PRESETS[index], p.reduction_db);
                assert!(p.reduction_db.iter().enumerate().all(|(j, r)| j == k || *r < 3.0), "{} band {k}: {:?}", PRESETS[index], p.reduction_db);
                // 24 dB apart in, less apart out
                assert!(loud - quiet < 24.0 - 0.6 * wanted, "{} band {k}: {}", PRESETS[index], loud - quiet);
            }
        }
    }
}

