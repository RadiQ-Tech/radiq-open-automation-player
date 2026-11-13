//! A look-ahead peak limiter, run in each deck's decoder thread after the loudness gain (never in
//! the mixer). It keeps every sample under the ceiling (-1 dBFS), so quiet files can be turned up
//! past their peak, and MP3s that decode above full scale are limited instead of clipped.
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
            lowest_gain: 1.0,
            clipped: 0,
        }
    }

    /// Takes stereo frames (interleaved) and appends to `out` those that are ready, limited.
    pub fn process(&mut self, data: &[f32], out: &mut Vec<f32>) {
        for frame in data.chunks_exact(2) {
            self.feed([frame[0], frame[1]], out);
        }
    }

    /// The frames still held back (at the end of the file).
    pub fn finish(&mut self, out: &mut Vec<f32>) {
        while !self.delay.is_empty() {
            self.feed_need(None, 1.0, out);
        }
    }

    fn feed(&mut self, frame: [f32; 2], out: &mut Vec<f32>) {
        let peak = frame[0].abs().max(frame[1].abs());
        let need = if peak > CEILING { CEILING / peak } else { 1.0 };
        self.feed_need(Some(frame), need, out);
    }

    fn feed_need(&mut self, frame: Option<[f32; 2]>, need: f32, out: &mut Vec<f32>) {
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
            return;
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
        if let Some([l, r]) = self.delay.pop_front() {
            self.lowest_gain = self.lowest_gain.min(gain);
            // the average can't be above the frame's need; the clamp only takes away rounding
            for s in [l * gain, r * gain] {
                if s.abs() > CEILING * 1.0001 {
                    self.clipped += 1;
                }
                out.push(s.clamp(-CEILING, CEILING));
            }
        }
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
