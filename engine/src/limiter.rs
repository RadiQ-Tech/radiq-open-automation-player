//! A look-ahead peak limiter. Each deck's decoder thread runs one after the loudness gain, so quiet
//! files can be turned up past their peak and MP3s that decode above full scale are limited instead
//! of clipped. The mixer runs one more on the whole program (`primed`, `step`: what the sum of a
//! crossfade, jingles and the mic puts above the ceiling); it allocates nothing there.
//!
//! The gain each frame needs (ceiling / its peak, both channels together) is held at its lowest over
//! the next `LOOKAHEAD` frames, let back up slowly (`RELEASE_SECONDS`), then averaged over
//! `LOOKAHEAD` frames: the gain glides down before a peak and is at most what the peak needs when it
//! plays. The audio is held back `LOOKAHEAD - 1` frames inside the limiter and the tail is pushed out
//! by `finish`: what comes out is as many frames as went in, in step, so a deck's length and every
//! start time stay exact to the frame.

use std::collections::VecDeque;

/// The highest a sample may be: -1 dBFS.
pub const CEILING: f32 = 0.891_250_9;
/// How far ahead it looks, in seconds (5 ms).
const LOOKAHEAD_SECONDS: f64 = 0.005;
/// How long the gain takes to come most of the way back after a peak.
const RELEASE_SECONDS: f64 = 0.15;

pub struct Limiter {
    look: usize,
    release: f32,
    /// Frames held back, with the gain each needs.
    delay: VecDeque<[f32; 2]>,
    /// Indexes and needed gains in the window, rising (the front is the window's lowest).
    lowest: VecDeque<(u64, f32)>,
    /// The held gain after the release, the last `look` of them (for the average) and their sum.
    held: f32,
    recent: VecDeque<f32>,
    sum: f64,
    /// Frames fed in so far.
    fed: u64,
    /// The highest a sample may be (CEILING; full scale while `step` is told it is off).
    ceiling: f32,
    /// The most it turned down, for the log (linear, 1 = never).
    pub lowest_gain: f32,
    /// Samples the last clamp had to cut (it should never need to: the tests check it).
    pub clipped: u64,
}

impl Limiter {
    pub fn new(rate: u32) -> Self {
        let look = ((rate as f64 * LOOKAHEAD_SECONDS).round() as usize).max(1);
        let release = (1.0 - (-1.0 / (RELEASE_SECONDS * rate as f64)).exp()) as f32;
        Limiter {
            look,
            release,
            delay: VecDeque::with_capacity(look + 1),
            lowest: VecDeque::with_capacity(look + 1),
            held: 1.0,
            recent: VecDeque::from(vec![1.0; look]),
            sum: look as f64,
            fed: 0,
            ceiling: CEILING,
            lowest_gain: 1.0,
            clipped: 0,
        }
    }

    /// A limiter for a stream that doesn't end (the mixer's program): already holding `delay_frames`
    /// frames of silence, so each `step` puts out one frame from the first.
    pub fn primed(rate: u32) -> Self {
        let mut limiter = Limiter::new(rate);
        for _ in 0..limiter.delay_frames() {
            limiter.step([0.0, 0.0], true);
        }
        limiter.lowest_gain = 1.0;
        limiter
    }

    /// How many frames late what goes in comes out.
    pub fn delay_frames(&self) -> usize {
        self.look - 1
    }

    /// One frame in, one out (`delay_frames` late; silence until the first comes through). Off: only
    /// delayed, and kept within full scale.
    pub fn step(&mut self, frame: [f32; 2], on: bool) -> [f32; 2] {
        if on {
            self.ceiling = CEILING;
            self.feed(frame).unwrap_or([0.0, 0.0])
        } else {
            self.ceiling = 1.0;
            self.feed_need(Some(frame), 1.0).unwrap_or([0.0, 0.0])
        }
    }

    /// Takes stereo frames (interleaved) and appends to `out` those that are ready, limited.
    pub fn process(&mut self, data: &[f32], out: &mut Vec<f32>) {
        for frame in data.chunks_exact(2) {
            if let Some(f) = self.feed([frame[0], frame[1]]) {
                out.extend_from_slice(&f);
            }
        }
    }

    /// The frames still held back (at the end of the file).
    pub fn finish(&mut self, out: &mut Vec<f32>) {
        while !self.delay.is_empty() {
            if let Some(f) = self.feed_need(None, 1.0) {
                out.extend_from_slice(&f);
            }
        }
    }

    fn feed(&mut self, frame: [f32; 2]) -> Option<[f32; 2]> {
        let peak = frame[0].abs().max(frame[1].abs());
        let need = if peak > self.ceiling { self.ceiling / peak } else { 1.0 };
        self.feed_need(Some(frame), need)
    }

    fn feed_need(&mut self, frame: Option<[f32; 2]>, need: f32) -> Option<[f32; 2]> {
        let n = self.fed;
        self.fed += 1;
        if let Some(frame) = frame {
            self.delay.push_back(frame);
        }
        while self.lowest.back().is_some_and(|(_, g)| *g >= need) {
            self.lowest.pop_back();
        }
        self.lowest.push_back((n, need));
        // the window is frames n - look + 1 ..= n; it starts once `look` frames are in
        if n + 1 < self.look as u64 {
            return None;
        }
        let first = n + 1 - self.look as u64;
        while self.lowest.front().is_some_and(|(i, _)| *i < first) {
            self.lowest.pop_front();
        }
        let window_low = self.lowest.front().map(|(_, g)| *g).unwrap_or(1.0);
        // hold the lowest, let it back up slowly
        self.held = window_low.min(self.held + (1.0 - self.held) * self.release);
        if first == 0 {
            // before the file there is nothing to glide from: the first frames take the first held
            // gain (no higher than any of them needs)
            self.recent.iter_mut().for_each(|g| *g = self.held);
            self.sum = self.held as f64 * self.look as f64;
        }
        let old = self.recent.pop_front().unwrap_or(1.0);
        self.recent.push_back(self.held);
        self.sum += self.held as f64 - old as f64;
        let gain = ((self.sum / self.look as f64) as f32).min(1.0);
        // the frame `first` comes out with the average of the held gains of the frames up to it
        let [l, r] = self.delay.pop_front()?;
        self.lowest_gain = self.lowest_gain.min(gain);
        // the average can't be above the frame's need; the clamp only takes away rounding
        let ceiling = self.ceiling;
        Some([l * gain, r * gain].map(|s| {
            if s.abs() > ceiling * 1.0001 {
                self.clipped += 1;
            }
            s.clamp(-ceiling, ceiling)
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn run(input: &[f32], chunk: usize) -> (Vec<f32>, Limiter) {
        let mut limiter = Limiter::new(48_000);
        let mut out = Vec::new();
        for part in input.chunks(chunk * 2) {
            limiter.process(part, &mut out);
        }
        limiter.finish(&mut out);
        (out, limiter)
    }

    fn tone(frames: usize, level: f32) -> Vec<f32> {
        (0..frames).flat_map(|i| {
            let s = level * (i as f32 * 2.0 * std::f32::consts::PI * 440.0 / 48_000.0).sin();
            [s, s]
        }).collect()
    }

    #[test]
    fn as_many_frames_out_as_in_and_in_step() {
        for frames in [1, 2, 239, 240, 241, 1000, 48_000] {
            for chunk in [1, 7, 1152, 100_000] {
                let input = tone(frames, 0.5);
                let (out, _) = run(&input, chunk);
                assert_eq!(out.len(), input.len(), "{frames} frames in chunks of {chunk}");
                // under the ceiling nothing changes, and nothing is moved in time
                assert!(out.iter().zip(&input).all(|(a, b)| (a - b).abs() < 1e-6));
            }
        }
    }

    #[test]
    fn peaks_are_kept_under_the_ceiling_smoothly() {
        // a quiet tone with a loud burst (+6 dBFS) in it
        let mut input = tone(96_000, 0.25);
        for (i, s) in input.iter_mut().enumerate().skip(2 * 10_000).take(2 * 480) {
            *s = if (i / 2) % 2 == 0 { 2.0 } else { -2.0 };
        }
        let (out, limiter) = run(&input, 1152);
        assert_eq!(out.len(), input.len());
        assert_eq!(limiter.clipped, 0);
        assert!(out.iter().all(|s| s.abs() <= CEILING), "{}", out.iter().fold(0.0f32, |m, s| m.max(s.abs())));
        assert!((limiter.lowest_gain - CEILING / 2.0).abs() < 0.01, "{}", limiter.lowest_gain);
        // far from the burst the tone is untouched: before it, and back up 1.7 s after it
        assert!((out[2 * 1000] - input[2 * 1000]).abs() < 1e-6);
        assert!((out[2 * 90_001] - input[2 * 90_001]).abs() < 1e-4);
        // the gain glides down: no step bigger than the lookahead allows between neighbouring frames
        let gains: Vec<(usize, f32)> = (9_000..10_000).filter(|i| input[2 * i].abs() > 0.1).map(|i| (i, out[2 * i] / input[2 * i])).collect();
        let step = gains.windows(2).map(|w| (w[0].1 - w[1].1).abs() / (w[1].0 - w[0].0) as f32).fold(0.0f32, f32::max);
        assert!(step < 0.01, "{step} a frame");
    }

    #[test]
    fn the_program_limiter_is_a_fixed_delay() {
        let input = tone(10_000, 0.5);
        let mut limiter = Limiter::primed(48_000);
        let d = limiter.delay_frames();
        assert_eq!(d, 239);
        let out: Vec<[f32; 2]> = input.chunks_exact(2).map(|f| limiter.step([f[0], f[1]], true)).collect();
        assert!(out[..d].iter().all(|f| *f == [0.0, 0.0]));
        assert!(out[d..].iter().zip(input.chunks_exact(2)).all(|(a, b)| (a[0] - b[0]).abs() < 1e-6));
        // loud: limited when on, only kept within full scale when off
        let mut on = Limiter::primed(48_000);
        let mut off = Limiter::primed(48_000);
        let (mut most_on, mut most_off) = (0.0f32, 0.0f32);
        for f in tone(20_000, 1.6).chunks_exact(2) {
            most_on = most_on.max(on.step([f[0], f[1]], true)[0].abs());
            most_off = most_off.max(off.step([f[0], f[1]], false)[0].abs());
        }
        assert!(most_on <= CEILING && most_on > 0.88, "{most_on}");
        assert!((most_off - 1.0).abs() < 1e-6, "{most_off}");
        assert_eq!(on.clipped, 0);
    }

    #[test]
    fn a_file_that_starts_or_ends_on_a_peak() {
        for frames in [1, 5, 240, 2000] {
            let input: Vec<f32> = (0..frames * 2).map(|i| if (i / 2) % 2 == 0 { 1.5 } else { -1.5 }).collect();
            let (out, limiter) = run(&input, 64);
            assert_eq!(out.len(), input.len());
            assert_eq!(limiter.clipped, 0, "{frames} frames");
            assert!(out.iter().all(|s| (s.abs() - CEILING).abs() < 1e-4), "{frames} frames: held at the ceiling");
        }
    }
}
