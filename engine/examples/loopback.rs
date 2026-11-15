//! Records what a sound output plays (WASAPI loopback) and prints the wall-clock time of each sound
//! that starts after silence, to check the engine's play log against the card. Development tool.
//!
//!   cargo run --release --example loopback -- [seconds] [output name] [threshold] [mic]
//!
//! With "mic" it records the input (microphone) named like `output name` instead: the sound as it comes
//! out of the speakers, through the air.
//! With RADIQ_LOOPBACK_WAV=path it also writes what it recorded there (32-bit float WAV).
//! Prints one JSON line per onset: {"onset": "YYYY-MM-DDTHH:MM:SS.mmm", "level": peak}, then "done".

use std::sync::mpsc;
use std::time::Duration;

use chrono::Local;
use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};

/// Below this a sample is silence (about -46 dBFS), unless given.
const THRESHOLD: f32 = 0.005;
/// Silence this long before a sound makes it a new onset.
const QUIET_MS: u64 = 150;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let seconds: u64 = args.get(1).and_then(|s| s.parse().ok()).unwrap_or(10);
    let wanted = args.get(2).map(|s| s.to_lowercase());
    let threshold: f32 = args.get(3).and_then(|s| s.parse().ok()).unwrap_or(THRESHOLD);
    let mic = args.get(4).is_some_and(|a| a == "mic");
    let host = cpal::default_host();
    let named = |d: &cpal::Device| wanted.as_ref().is_none_or(|w| d.description().map(|n| n.name().to_lowercase().contains(w)).unwrap_or(false));
    let (device, config) = if mic {
        let device = host.input_devices().expect("inputs").find(named).expect("no such input");
        let config = device.default_input_config().expect("input config");
        (device, config)
    } else {
        let device = host.output_devices().expect("outputs").find(named).expect("no such output");
        let config = device.default_output_config().expect("output config");
        (device, config)
    };
    let rate = config.sample_rate() as u64;
    let channels = config.channels() as usize;
    eprintln!("recording {} ({} Hz, {} ch) for {} s", device.description().map(|d| d.name().to_string()).unwrap_or_default(), rate, channels, seconds);

    let (tx, rx) = mpsc::channel::<String>();
    let (wav_tx, wav_rx) = mpsc::channel::<Vec<f32>>();
    let wav_path = std::env::var("RADIQ_LOOPBACK_WAV").ok();
    let quiet_frames = rate * QUIET_MS / 1000;
    let mut silent_run: u64 = quiet_frames; // start as if after silence
    let mut pending: Option<(chrono::DateTime<Local>, f32, u64)> = None; // onset, peak, frames since
    let stream = device
        .build_input_stream(
            config.into(),
            move |data: &[f32], info: &cpal::InputCallbackInfo| {
                let stamp = info.timestamp();
                let ago = stamp.callback.duration_since(stamp.capture);
                let first = Local::now() - chrono::Duration::from_std(ago).unwrap_or_default();
                let _ = wav_tx.send(data.to_vec());
                for (i, frame) in data.chunks(channels).enumerate() {
                    let level = frame.iter().fold(0.0f32, |m, s| m.max(s.abs()));
                    if let Some((at, peak, since)) = pending.as_mut() {
                        *peak = peak.max(level);
                        *since += 1;
                        if *since >= rate / 20 {
                            // report 50 ms after the onset, with its peak
                            let _ = tx.send(format!("{{\"onset\": \"{}\", \"level\": {:.4}}}", at.format("%Y-%m-%dT%H:%M:%S%.3f"), peak));
                            pending = None;
                        }
                    }
                    if level < threshold {
                        silent_run += 1;
                        continue;
                    }
                    if silent_run >= quiet_frames && pending.is_none() {
                        let at = first + chrono::Duration::nanoseconds((i as u64 * 1_000_000_000 / rate) as i64);
                        pending = Some((at, level, 0));
                    }
                    silent_run = 0;
                }
            },
            |err| eprintln!("loopback: {err}"),
            None,
        )
        .expect("open loopback");
    stream.play().expect("start loopback");
    let end = std::time::Instant::now() + Duration::from_secs(seconds);
    while let Some(left) = end.checked_duration_since(std::time::Instant::now()) {
        if let Ok(line) = rx.recv_timeout(left.min(Duration::from_millis(100))) {
            println!("{line}");
        }
    }
    drop(stream);
    while let Ok(line) = rx.try_recv() {
        println!("{line}");
    }
    if let Some(path) = wav_path {
        let samples: Vec<f32> = wav_rx.try_iter().flatten().collect();
        let bytes = (samples.len() * 4) as u32;
        let mut out: Vec<u8> = Vec::new();
        out.extend_from_slice(b"RIFF");
        out.extend_from_slice(&(36 + bytes).to_le_bytes());
        out.extend_from_slice(b"WAVEfmt ");
        out.extend_from_slice(&16u32.to_le_bytes());
        out.extend_from_slice(&3u16.to_le_bytes()); // IEEE float
        out.extend_from_slice(&(channels as u16).to_le_bytes());
        out.extend_from_slice(&(rate as u32).to_le_bytes());
        out.extend_from_slice(&((rate as usize * channels * 4) as u32).to_le_bytes());
        out.extend_from_slice(&((channels * 4) as u16).to_le_bytes());
        out.extend_from_slice(&32u16.to_le_bytes());
        out.extend_from_slice(b"data");
        out.extend_from_slice(&bytes.to_le_bytes());
        for s in samples {
            out.extend_from_slice(&s.to_le_bytes());
        }
        std::fs::write(&path, out).expect("write wav");
        eprintln!("wrote {path}");
    }
    println!("done");
}
