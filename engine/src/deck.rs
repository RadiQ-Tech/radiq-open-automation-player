//! Opening a file: a decoder thread reads it, converts it to stereo at the engine's rate and
//! keeps the deck's ring buffer filled ahead of the mixer.

use std::fs::File;
use std::path::Path;
use std::sync::atomic::Ordering;
use std::sync::mpsc;
use std::sync::Arc;
use std::time::Duration;

use rubato::audioadapter_buffers::direct::InterleavedSlice;
use rubato::{Async, FixedAsync, Indexing, Resampler, SincInterpolationParameters};
use symphonia::core::codecs::audio::AudioDecoderOptions;
use symphonia::core::errors::Error as SymError;
use symphonia::core::formats::probe::Hint;
use symphonia::core::formats::{FormatOptions, SeekMode, SeekTo, TrackType};
use symphonia::core::units::Time;
use symphonia::core::io::MediaSourceStream;
use symphonia::core::meta::MetadataOptions;

use crate::audio::{DeckShared, CHANNELS};

/// Seconds of audio decoded ahead of the mixer. A crossfade can't be longer than this (minus a margin):
/// the next deck is started when the current one's decoder reaches the end of the file.
pub const RING_SECONDS: u32 = 8;
const RESAMPLE_CHUNK: usize = 1024;

pub struct FileInfo {
    pub rate: u32,
    pub channels: usize,
    /// Length in the file's own frames, when the file says.
    pub frames: Option<u64>,
}

/// The title shown for a file: its name without folder and extension.
pub fn title_of(path: &str) -> String {
    Path::new(path).file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or_else(|| path.to_string())
}

/// How a file is played.
#[derive(Clone, Debug, Default)]
pub struct Open {
    /// Silence trimming: the silence at the start is dropped and the deck ends at its last sound
    /// louder than this (a level, 0-1).
    pub silence: Option<f32>,
    /// The loudness correction (linear; 0 is taken as 1).
    pub gain: f32,
    /// No sample above -1 dBFS (crate::limiter).
    pub limit: bool,
    /// Cue points (seconds in the file): it starts at `cue_in` and ends at `cue_out`.
    pub cue_in: f64,
    pub cue_out: Option<f64>,
    /// Jump to near the cue in instead of decoding up to it (quick to start far into a file; the
    /// headphones use it: on air, positions are counted from the file's start to the frame).
    pub seek: bool,
    /// Parts left out (seconds in the file, from and to, in order) and the level drawn by hand
    /// (points: seconds in the file, dB; in order).
    pub cuts: Vec<(f64, f64)>,
    pub envelope: Vec<(f64, f64)>,
}

impl Open {
    /// The seconds cut out between `from` and `to` (seconds in the file).
    pub fn cut_between(&self, from: f64, to: f64) -> f64 {
        self.cuts.iter().map(|(a, b)| (b.min(to) - a.max(from)).max(0.0)).sum()
    }
}

/// The drawn level at frame `p` (dB): straight lines between the points, flat before and after.
fn envelope_db(points: &[(u64, f32)], p: u64) -> f32 {
    let after = points.partition_point(|(at, _)| *at <= p);
    match (after.checked_sub(1).map(|i| points[i]), points.get(after).copied()) {
        (Some((a, da)), Some((b, db))) if b > a => da + (db - da) * (p - a) as f32 / (b - a) as f32,
        (Some((_, d)), _) | (None, Some((_, d))) => d,
        (None, None) => 0.0,
    }
}

/// Fade in after a cue in and out before a cue out (a cut in the middle of the music clicks).
const CUE_RAMP_SECONDS: f64 = 0.005;

/// Starts decoding `path` for an engine running at `out_rate`. Returns the deck and the ring the
/// mixer reads, once the file has opened (or why it couldn't).
pub fn open(id: u64, path: &str, out_rate: u32, how: Open) -> Result<(Arc<DeckShared>, rtrb::Consumer<f32>), String> {
    let shared = Arc::new(DeckShared::new(id, path, &title_of(path)));
    let (producer, consumer) = rtrb::RingBuffer::<f32>::new((out_rate * RING_SECONDS) as usize * CHANNELS);
    let (opened_tx, opened_rx) = mpsc::channel::<Result<FileInfo, String>>();
    let deck = shared.clone();
    let file = path.to_string();
    let (cue_in, cue_out) = (how.cue_in, how.cue_out);
    let cut = |end: f64| how.cut_between(cue_in, end);
    let cut_whole = cue_out.map(cut);
    let cuts = how.cuts.clone();
    std::thread::Builder::new()
        .name(format!("radiq-deck-{id}"))
        .spawn(move || {
            decode(&file, out_rate, how, &deck, producer, opened_tx);
            deck.done.store(true, Ordering::Release);
        })
        .map_err(|e| e.to_string())?;
    match opened_rx.recv_timeout(Duration::from_secs(10)) {
        Ok(Ok(info)) => {
            if let Some(frames) = info.frames {
                let mut seconds = frames as f64 / info.rate.max(1) as f64;
                if let Some(out) = cue_out {
                    seconds = seconds.min(out);
                }
                let cut = cut_whole.unwrap_or_else(|| cuts.iter().map(|(a, b)| (b.min(seconds) - a.max(cue_in)).max(0.0)).sum());
                let hint = (seconds - cue_in - cut).max(0.0) * out_rate as f64;
                shared.length_hint.store(hint.round() as u64, Ordering::Release);
            }
            Ok((shared, consumer))
        }
        Ok(Err(error)) => Err(error),
        Err(_) => {
            shared.stop.store(true, Ordering::Release);
            Err(format!("{path}: took too long to open"))
        }
    }
}

/// Reads a file's rate, channels and length without playing it.
pub fn probe(path: &str) -> Result<FileInfo, String> {
    let format = open_format(path)?;
    let track = format.default_track(TrackType::Audio).ok_or("no audio in the file")?;
    let params = track.codec_params.as_ref().and_then(|p| p.audio()).ok_or("no audio in the file")?;
    Ok(FileInfo {
        rate: params.sample_rate.unwrap_or(44100),
        channels: params.channels.as_ref().map(|c| c.count()).unwrap_or(2),
        frames: track.num_frames,
    })
}

/// Whether a file plays through (the check before a break): decoded to its end. Its seconds, or why it can't play
/// ("the file is missing", "empty", "damaged: only 0:12 of 0:30 plays"...).
pub fn check(path: &str) -> Result<f64, String> {
    let meta = std::fs::metadata(path).map_err(|_| "the file is missing".to_string())?;
    if meta.len() == 0 {
        return Err("the file is empty".into());
    }
    let mut format = open_format(path).map_err(|e| format!("it can't be read ({})", e.trim_start_matches(&format!("{path}: "))))?;
    let (track_id, params, expected) = {
        let track = format.default_track(TrackType::Audio).ok_or("there is no sound in it")?;
        let params = track.codec_params.as_ref().and_then(|p| p.audio()).ok_or("there is no sound in it")?;
        (track.id, params.clone(), track.num_frames)
    };
    let mut decoder = symphonia::default::get_codecs()
        .make_audio_decoder(&params, &AudioDecoderOptions::default())
        .map_err(|e| format!("it can't be decoded ({e})"))?;
    let rate = params.sample_rate.unwrap_or(44100).max(1) as f64;
    let (mut frames, mut packets, mut errors) = (0u64, 0u64, 0u64);
    loop {
        let packet = match format.next_packet() {
            Ok(Some(packet)) => packet,
            // a read error ends it (a file cut short ends early: its length says so below)
            Ok(None) | Err(_) => break,
        };
        if packet.track_id != track_id {
            continue;
        }
        packets += 1;
        match decoder.decode(&packet) {
            Ok(buf) => frames += buf.frames() as u64,
            Err(_) => errors += 1,
        }
    }
    let seconds = frames as f64 / rate;
    let clock = |s: f64| format!("{}:{:02}", (s / 60.0) as u64, (s % 60.0) as u64);
    if frames == 0 {
        return Err("it is damaged: no sound decodes".into());
    }
    if errors > 3 && errors * 10 > packets {
        return Err(format!("it is damaged ({errors} bad parts)"));
    }
    if let Some(total) = expected.filter(|t| *t > 0) {
        let whole = total as f64 / rate;
        if seconds + 2.0 < whole * 0.95 {
            return Err(format!("it is damaged: only {} of {} plays", clock(seconds), clock(whole)));
        }
    }
    Ok(seconds)
}

/// A file's tags (empty when it has none).
#[derive(Default, Debug, Clone)]
pub struct Tags {
    pub title: Option<String>,
    pub artist: Option<String>,
    pub album: Option<String>,
}

/// Reads a file's tags and its length in seconds (when the file says), without decoding it.
pub fn read_tags(path: &str) -> Result<(Tags, Option<f64>), String> {
    use symphonia::core::meta::StandardTag;
    let mut format = open_format(path)?;
    let seconds = format.default_track(TrackType::Audio).and_then(|track| {
        let rate = track.codec_params.as_ref().and_then(|p| p.audio()).and_then(|a| a.sample_rate)?;
        track.num_frames.map(|frames| frames as f64 / rate.max(1) as f64)
    });
    let mut tags = Tags::default();
    let mut metadata = format.metadata();
    metadata.skip_to_latest();
    if let Some(revision) = metadata.current() {
        let all = revision.media.tags.iter().chain(revision.per_track.iter().flat_map(|t| t.metadata.tags.iter()));
        for tag in all {
            let clean = |text: &str| Some(text.trim().to_string()).filter(|t| !t.is_empty());
            match &tag.std {
                Some(StandardTag::TrackTitle(text)) if tags.title.is_none() => tags.title = clean(text),
                Some(StandardTag::Artist(text)) if tags.artist.is_none() => tags.artist = clean(text),
                Some(StandardTag::Album(text)) if tags.album.is_none() => tags.album = clean(text),
                _ => {}
            }
        }
    }
    Ok((tags, seconds))
}

fn open_format(path: &str) -> Result<Box<dyn symphonia::core::formats::FormatReader>, String> {
    let file = File::open(path).map_err(|e| format!("{path}: {e}"))?;
    let mss = MediaSourceStream::new(Box::new(file), Default::default());
    let mut hint = Hint::new();
    if let Some(ext) = Path::new(path).extension().and_then(|e| e.to_str()) {
        hint.with_extension(ext);
    }
    symphonia::default::get_probe()
        .probe(&hint, mss, FormatOptions::default(), MetadataOptions::default())
        .map_err(|e| format!("{path}: {e}"))
}

fn decode(
    path: &str,
    out_rate: u32,
    how: Open,
    deck: &DeckShared,
    mut ring: rtrb::Producer<f32>,
    opened: mpsc::Sender<Result<FileInfo, String>>,
) {
    let fail = |deck: &DeckShared, opened: &mpsc::Sender<Result<FileInfo, String>>, error: String| {
        deck.failed.store(true, Ordering::Release);
        let _ = opened.send(Err(error));
    };
    let mut format = match open_format(path) {
        Ok(format) => format,
        Err(error) => return fail(deck, &opened, error),
    };
    let (track_id, params, frames, time_base) = match format.default_track(TrackType::Audio) {
        Some(track) => match track.codec_params.as_ref().and_then(|p| p.audio()) {
            Some(params) => (track.id, params.clone(), track.num_frames, track.time_base),
            None => return fail(deck, &opened, format!("{path}: no audio in the file")),
        },
        None => return fail(deck, &opened, format!("{path}: no audio in the file")),
    };
    let mut decoder = match symphonia::default::get_codecs().make_audio_decoder(&params, &AudioDecoderOptions::default()) {
        Ok(decoder) => decoder,
        Err(error) => return fail(deck, &opened, format!("{path}: {error}")),
    };
    let in_rate = params.sample_rate.unwrap_or(out_rate);
    let channels = params.channels.as_ref().map(|c| c.count()).unwrap_or(2);
    let _ = opened.send(Ok(FileInfo { rate: in_rate, channels, frames }));

    let mut out = Pusher::new(in_rate, out_rate, how.silence);
    out.gain = if how.gain > 0.0 { how.gain } else { 1.0 };
    if how.limit {
        out.limiter = Some(crate::limiter::Limiter::new(out_rate));
    }
    let at = |seconds: f64| (seconds.max(0.0) * out_rate as f64).round() as u64;
    out.cue_in = at(how.cue_in);
    out.cue_out = how.cue_out.map(at).filter(|end| *end > at(how.cue_in));
    out.ramp = at(CUE_RAMP_SECONDS).max(1);
    let edits = |landed: f64| -> (Vec<(u64, u64)>, Vec<(u64, f32)>) {
        let cuts = how.cuts.iter().map(|(a, b)| (at(a - landed), at(b - landed))).filter(|(a, b)| b > a).collect();
        let envelope = how.envelope.iter().map(|(t, db)| (at(t - landed), *db as f32)).collect();
        (cuts, envelope)
    };
    (out.cuts, out.envelope) = edits(0.0);
    if how.seek && how.cue_in > 2.0 {
        // to a second before it (where the seek lands is then counted from), the rest decoded
        let to = Time::try_from_secs_f64(how.cue_in - 1.0).and_then(|time| format.seek(SeekMode::Accurate, SeekTo::Time { time, track_id: Some(track_id) }).ok());
        if let Some(to) = to {
            let landed = time_base.and_then(|tb| tb.calc_time(to.actual_ts)).map(|t| t.as_secs_f64()).unwrap_or(to.actual_ts.get() as f64 / in_rate.max(1) as f64);
            decoder.reset();
            out.cue_in = at(how.cue_in - landed);
            out.cue_out = how.cue_out.map(|o| at(o - landed)).filter(|end| *end > out.cue_in);
            (out.cuts, out.envelope) = edits(landed);
        }
    }
    let mut samples: Vec<f32> = Vec::new();
    loop {
        if deck.stop.load(Ordering::Acquire) {
            return;
        }
        let packet = match format.next_packet() {
            Ok(Some(packet)) => packet,
            Ok(None) => break,
            Err(SymError::IoError(_)) => break, // end of a file without a proper end marker
            Err(SymError::ResetRequired) => break,
            Err(_) => break,
        };
        if packet.track_id != track_id {
            continue;
        }
        match decoder.decode(&packet) {
            Ok(buf) => {
                let c = buf.num_planes().max(1);
                samples.resize(buf.samples_interleaved(), 0.0);
                buf.copy_to_slice_interleaved(&mut samples);
                to_stereo(&samples, c, &mut out.pending);
                if !out.flush(&mut ring, deck, false) {
                    return;
                }
                if out.reached_out {
                    break; // the cue out: the rest isn't played
                }
            }
            Err(SymError::DecodeError(_)) => continue, // a damaged frame: skip it
            Err(_) => break,
        }
    }
    if !out.flush(&mut ring, deck, true) || !out.finish(&mut ring, deck) {
        return;
    }
    if out.silence.is_some() {
        deck.end_frames.store(out.last_loud, Ordering::Release);
    }
}

/// Appends `samples` (interleaved, `c` channels) as stereo: a mono file plays on both sides, extra
/// channels are folded in. A sample no real file has (not a number, or above 4 = +12 dBFS: a
/// corrupt MP3 frame) is made silent rather than played as a full-scale click.
fn to_stereo(samples: &[f32], c: usize, out: &mut Vec<f32>) {
    let sane = |s: f32| if s.is_finite() && s.abs() <= 4.0 { s } else { 0.0 };
    for frame in samples.chunks_exact(c.max(1)) {
        let (l, r) = match c {
            1 => (sane(frame[0]), sane(frame[0])),
            2 => (sane(frame[0]), sane(frame[1])),
            _ => {
                let rest: f32 = frame[2..].iter().map(|&s| sane(s)).sum::<f32>() / (c - 2) as f32 * 0.5;
                (sane(frame[0]) + rest, sane(frame[1]) + rest)
            }
        };
        out.push(l);
        out.push(r);
    }
}

/// A file's integrated loudness (EBU R128, LUFS; None if silent) and its loudest sample (0-1), as it
/// plays (stereo). Decodes the whole file.
/// How far under its loudness a song's ending must fall to be taken as its fade-out (dB): the
/// automatic mix point is measured at each, and the setting picks one.
pub const FADE_DB: [f64; 5] = [9.0, 12.0, 15.0, 18.0, 24.0];
/// Levels (dBFS) at which a file's first audible moment is kept (silence trimming starts it at the
/// first sample above its threshold; the setting picks the nearest).
pub const AUDIBLE_DB: [f64; 12] = [-90.0, -80.0, -70.0, -60.0, -55.0, -50.0, -45.0, -40.0, -35.0, -30.0, -25.0, -20.0];

/// A file's measure: integrated loudness (None for silence), sample peak (0-1), and for each of
/// `FADE_DB` the last moment (seconds in the file) its momentary loudness was within that of the
/// integrated loudness: where its fade-out has begun; for each of `FADE_DB` the first moment it was
/// (where its intro or fade-in has risen to the song); for each of `AUDIBLE_DB` its first sample above.
pub struct Measure {
    pub lufs: Option<f64>,
    pub peak: f64,
    pub fades: Vec<Option<f64>>,
    pub rises: Vec<Option<f64>>,
    pub audible: Vec<Option<f64>>,
}

/// A file's waveform for the cue points window: its length in seconds and the peak (0-1, both
/// channels) of each of `points` equal parts of it.
pub fn waveform(path: &str, points: usize) -> Result<(f64, Vec<f64>, Vec<f64>), String> {
    let mut format = open_format(path)?;
    let (track_id, params) = {
        let track = format.default_track(TrackType::Audio).ok_or_else(|| format!("{path}: no audio in the file"))?;
        let params = track.codec_params.as_ref().and_then(|p| p.audio()).ok_or_else(|| format!("{path}: no audio in the file"))?;
        (track.id, params.clone())
    };
    let mut decoder = symphonia::default::get_codecs()
        .make_audio_decoder(&params, &AudioDecoderOptions::default())
        .map_err(|e| format!("{path}: {e}"))?;
    let rate = params.sample_rate.unwrap_or(44100);
    // the peak of every 5 ms first (the length isn't always known before the end)
    let block = (rate as usize / 200).max(1);
    let mut blocks: Vec<f32> = Vec::new();
    // and each 5 ms's mean square (both channels), for the average level drawn inside the peaks
    let mut squares: Vec<f64> = Vec::new();
    let (mut in_block, mut peak, mut frames, mut sum) = (0usize, 0.0f32, 0u64, 0.0f64);
    let mut samples: Vec<f32> = Vec::new();
    let mut stereo: Vec<f32> = Vec::new();
    loop {
        let packet = match format.next_packet() {
            Ok(Some(packet)) => packet,
            _ => break,
        };
        if packet.track_id != track_id {
            continue;
        }
        match decoder.decode(&packet) {
            Ok(buf) => {
                let c = buf.num_planes().max(1);
                samples.resize(buf.samples_interleaved(), 0.0);
                buf.copy_to_slice_interleaved(&mut samples);
                stereo.clear();
                to_stereo(&samples, c, &mut stereo);
                for frame in stereo.chunks_exact(CHANNELS) {
                    let p = frame[0].abs().max(frame[1].abs());
                    // corrupt frames that decode far above full scale don't count (as in playing)
                    if p.is_finite() && p <= 4.0 {
                        peak = peak.max(p);
                        sum += (frame[0] as f64 * frame[0] as f64 + frame[1] as f64 * frame[1] as f64) / 2.0;
                    }
                    in_block += 1;
                    frames += 1;
                    if in_block == block {
                        blocks.push(peak);
                        squares.push(sum / in_block as f64);
                        in_block = 0;
                        peak = 0.0;
                        sum = 0.0;
                    }
                }
            }
            Err(SymError::DecodeError(_)) => continue,
            Err(_) => break,
        }
    }
    if in_block > 0 {
        blocks.push(peak);
        squares.push(sum / in_block as f64);
    }
    let points = points.clamp(10, 20_000);
    let peaks = (0..points)
        .map(|i| {
            let from = i * blocks.len() / points;
            let to = ((i + 1) * blocks.len() / points).max(from + 1).min(blocks.len());
            let p = blocks.get(from..to).map(|b| b.iter().copied().fold(0.0f32, f32::max)).unwrap_or(0.0);
            (p.min(1.0) as f64 * 1000.0).round() / 1000.0
        })
        .collect();
    let rms = (0..points)
        .map(|i| {
            let from = i * squares.len() / points;
            let to = ((i + 1) * squares.len() / points).max(from + 1).min(squares.len());
            let part = squares.get(from..to).unwrap_or(&[]);
            let mean = if part.is_empty() { 0.0 } else { part.iter().sum::<f64>() / part.len() as f64 };
            (mean.sqrt().min(1.0) * 1000.0).round() / 1000.0
        })
        .collect();
    Ok((frames as f64 / rate as f64, peaks, rms))
}

pub fn measure(path: &str) -> Result<Measure, String> {
    use ebur128::{EbuR128, Mode};
    let mut format = open_format(path)?;
    let (track_id, params) = {
        let track = format.default_track(TrackType::Audio).ok_or_else(|| format!("{path}: no audio in the file"))?;
        let params = track.codec_params.as_ref().and_then(|p| p.audio()).ok_or_else(|| format!("{path}: no audio in the file"))?;
        (track.id, params.clone())
    };
    let mut decoder = symphonia::default::get_codecs()
        .make_audio_decoder(&params, &AudioDecoderOptions::default())
        .map_err(|e| format!("{path}: {e}"))?;
    let rate = params.sample_rate.unwrap_or(44100);
    let mut meter = EbuR128::new(CHANNELS as u32, rate, Mode::I | Mode::M | Mode::SAMPLE_PEAK).map_err(|e| format!("{path}: {e:?}"))?;
    let mut samples: Vec<f32> = Vec::new();
    let mut stereo: Vec<f32> = Vec::new();
    // the momentary loudness (400 ms) every 100 ms: (the window's middle in seconds, LUFS)
    let step = (rate / 10).max(1) as usize;
    let mut fed: usize = 0;
    let mut momentary: Vec<(f64, f64)> = Vec::new();
    let levels: Vec<f32> = AUDIBLE_DB.iter().map(|db| 10f32.powf(*db as f32 / 20.0)).collect();
    let mut audible: Vec<Option<f64>> = vec![None; AUDIBLE_DB.len()];
    let mut frames: u64 = 0;
    loop {
        let packet = match format.next_packet() {
            Ok(Some(packet)) => packet,
            _ => break,
        };
        if packet.track_id != track_id {
            continue;
        }
        match decoder.decode(&packet) {
            Ok(buf) => {
                let c = buf.num_planes().max(1);
                samples.resize(buf.samples_interleaved(), 0.0);
                buf.copy_to_slice_interleaved(&mut samples);
                stereo.clear();
                to_stereo(&samples, c, &mut stereo);
                if audible[AUDIBLE_DB.len() - 1].is_none() {
                    for frame in stereo.chunks_exact(CHANNELS) {
                        let p = frame[0].abs().max(frame[1].abs());
                        if p.is_finite() {
                            for (i, level) in levels.iter().enumerate() {
                                if audible[i].is_none() && p > *level {
                                    audible[i] = Some(((frames as f64 / rate as f64) * 1000.0).round() / 1000.0);
                                }
                            }
                        }
                        frames += 1;
                    }
                }
                let mut rest = &stereo[..];
                while !rest.is_empty() {
                    let take = (step - fed % step).min(rest.len() / CHANNELS).max(1);
                    let _ = meter.add_frames_f32(&rest[..take * CHANNELS]);
                    rest = &rest[take * CHANNELS..];
                    fed += take;
                    if fed % step == 0 {
                        if let Ok(m) = meter.loudness_momentary() {
                            momentary.push((fed as f64 / rate as f64 - 0.2, m));
                        }
                    }
                }
            }
            Err(SymError::DecodeError(_)) => continue,
            Err(_) => break,
        }
    }
    let lufs = meter.loudness_global().ok().filter(|l| l.is_finite());
    let peak = (0..CHANNELS as u32).filter_map(|ch| meter.sample_peak(ch).ok()).fold(0.0, f64::max);
    let fades = FADE_DB
        .iter()
        .map(|db| {
            let floor = lufs? - db;
            momentary.iter().rev().find(|(_, m)| m.is_finite() && *m >= floor).map(|(t, _)| (t.max(0.0) * 100.0).round() / 100.0)
        })
        .collect();
    let rises = FADE_DB
        .iter()
        .map(|db| {
            let floor = lufs? - db;
            momentary.iter().find(|(_, m)| m.is_finite() && *m >= floor).map(|(t, _)| (t.max(0.0) * 100.0).round() / 100.0)
        })
        .collect();
    Ok(Measure { lufs, peak, fades, rises, audible })
}

/// Converts the decoded stereo to the engine's rate and pushes it into the ring, waiting for room.
struct Pusher {
    pending: Vec<f32>,
    resampler: Option<Async<f32>>,
    out_buf: Vec<f32>,
    /// Output frames still to drop: the resampler's delay at the start.
    skip: usize,
    frames_in: u64,
    frames_out: u64,
    ratio: f64,
    /// Silence trimming: the level below which it is silence...
    silence: Option<f32>,
    /// ...still at the start (silence is dropped)...
    leading: bool,
    /// ...frames pushed so far, and the count up to the last audible one.
    pushed: u64,
    last_loud: u64,
    /// Loudness correction (linear), applied to what is pushed...
    gain: f32,
    /// ...then the limiter, when it is on.
    limiter: Option<crate::limiter::Limiter>,
    limited: Vec<f32>,
    /// Cue points (frames in the file at the engine's rate), the ramp at them, where in the file
    /// `emit` is, and whether it has passed the cue out.
    cue_in: u64,
    cue_out: Option<u64>,
    ramp: u64,
    pos: u64,
    reached_out: bool,
    /// Frames that reached the silence trimming (from the cue in on).
    trimmed_in: u64,
    /// Parts left out (frames in the file, from and to) and the drawn level (frame, dB).
    cuts: Vec<(u64, u64)>,
    envelope: Vec<(u64, f32)>,
}

impl Pusher {
    fn new(in_rate: u32, out_rate: u32, silence: Option<f32>) -> Self {
        let ratio = out_rate as f64 / in_rate.max(1) as f64;
        let resampler = if in_rate == out_rate {
            None
        } else {
            Async::<f32>::new_sinc(ratio, 1.0, &SincInterpolationParameters::default(), RESAMPLE_CHUNK, CHANNELS, FixedAsync::Input).ok()
        };
        let (out_buf, skip) = match &resampler {
            Some(r) => (vec![0.0; r.output_frames_max() * CHANNELS], r.output_delay()),
            None => (Vec::new(), 0),
        };
        Pusher { pending: Vec::new(), resampler, out_buf, skip, frames_in: 0, frames_out: 0, ratio, silence, leading: silence.is_some(), pushed: 0, last_loud: 0, gain: 1.0, limiter: None, limited: Vec::new(), cue_in: 0, cue_out: None, ramp: 1, pos: 0, reached_out: false, trimmed_in: 0, cuts: Vec::new(), envelope: Vec::new() }
    }

    /// Pushes stereo frames at the engine's rate (in step with the file): the cue points, the
    /// loudness gain and the limiter, then `trim`. False when the deck was stopped.
    fn emit(&mut self, ring: &mut rtrb::Producer<f32>, deck: &DeckShared, data: &[f32]) -> bool {
        let frames = (data.len() / CHANNELS) as u64;
        let from = self.pos;
        self.pos += frames;
        // only what lies between the cue points
        let lo = self.cue_in.saturating_sub(from).min(frames);
        let hi = self.cue_out.map_or(frames, |end| end.saturating_sub(from).min(frames));
        if self.cue_out.is_some_and(|end| self.pos >= end) {
            self.reached_out = true;
        }
        if hi <= lo {
            return true;
        }
        let data = &data[lo as usize * CHANNELS..hi as usize * CHANNELS];
        let (cue_in, cue_out, ramp) = (self.cue_in, self.cue_out, self.ramp);
        let ramped = |p: u64| {
            let mut g = 1.0f32;
            if cue_in > 0 && p < cue_in + ramp {
                g = (p - cue_in + 1) as f32 / ramp as f32;
            }
            if let Some(end) = cue_out {
                if p + ramp > end {
                    g = g.min((end - p) as f32 / ramp as f32);
                }
            }
            g
        };
        let first = from + lo;
        let touched = (cue_in > 0 && first < cue_in + ramp) || cue_out.is_some_and(|end| from + hi + ramp > end);
        // the parts cut out are left out (with a ramp each side), and the drawn level applied
        let (cuts, envelope) = (&self.cuts, &self.envelope);
        let edited = !envelope.is_empty() || cuts.iter().any(|(a, b)| *a < from + hi + ramp && *b + ramp > first);
        let edit = |p: u64| -> Option<f32> {
            let mut g = 1.0f32;
            for (a, b) in cuts {
                if p >= *a && p < *b {
                    return None;
                }
                if p < *a && *a - p <= ramp {
                    g = g.min((*a - p) as f32 / ramp as f32);
                }
                if p >= *b && p - *b < ramp {
                    g = g.min((p - *b + 1) as f32 / ramp as f32);
                }
            }
            if !envelope.is_empty() {
                g *= 10f32.powf(envelope_db(envelope, p) / 20.0);
            }
            Some(g)
        };
        let scaled: Vec<f32>;
        let data = if self.gain != 1.0 || touched || edited {
            let gain = self.gain;
            scaled = data
                .chunks_exact(CHANNELS)
                .enumerate()
                .filter_map(|(k, f)| {
                    let p = first + k as u64;
                    let e = if edited { edit(p)? } else { 1.0 };
                    let g = gain * e * if touched { ramped(p) } else { 1.0 };
                    Some([f[0] * g, f[1] * g])
                })
                .flatten()
                .collect();
            &scaled[..]
        } else {
            data
        };
        match self.limiter.as_mut() {
            Some(limiter) => {
                let mut limited = std::mem::take(&mut self.limited);
                limited.clear();
                limiter.process(data, &mut limited);
                let ok = self.trim(ring, deck, &limited);
                self.limited = limited;
                ok
            }
            None => self.trim(ring, deck, data),
        }
    }

    /// The end of the file: what the limiter still holds back.
    fn finish(&mut self, ring: &mut rtrb::Producer<f32>, deck: &DeckShared) -> bool {
        let Some(limiter) = self.limiter.as_mut() else { return true };
        let mut tail = Vec::new();
        limiter.finish(&mut tail);
        self.trim(ring, deck, &tail)
    }

    /// Silence trimming, then into the ring.
    fn trim(&mut self, ring: &mut rtrb::Producer<f32>, deck: &DeckShared, data: &[f32]) -> bool {
        let came = self.trimmed_in;
        self.trimmed_in += (data.len() / CHANNELS) as u64;
        let Some(level) = self.silence else {
            if came == 0 && !data.is_empty() {
                deck.first_frame.store(self.cue_in, Ordering::Release);
            }
            return push(ring, deck, data);
        };
        let loud = |frame: &[f32]| frame[0].abs() > level || frame[1].abs() > level;
        let mut data = data;
        if self.leading {
            match data.chunks_exact(CHANNELS).position(|f| loud(f)) {
                Some(first) => {
                    self.leading = false;
                    deck.first_frame.store(self.cue_in + came + first as u64, Ordering::Release);
                    data = &data[first * CHANNELS..];
                }
                None => return true,
            }
        }
        if let Some(last) = data.chunks_exact(CHANNELS).rposition(|f| loud(f)) {
            self.last_loud = self.pushed + last as u64 + 1;
        }
        self.pushed += (data.len() / CHANNELS) as u64;
        push(ring, deck, data)
    }

    /// Pushes what's ready (all of it at the end of the file). False when the deck was stopped.
    fn flush(&mut self, ring: &mut rtrb::Producer<f32>, deck: &DeckShared, last: bool) -> bool {
        if self.resampler.is_none() {
            let data = std::mem::take(&mut self.pending);
            return self.emit(ring, deck, &data);
        }
        let mut resampler = self.resampler.take().expect("resampler");
        let ok = self.resample(&mut resampler, ring, deck, last);
        self.resampler = Some(resampler);
        ok
    }

    fn resample(&mut self, resampler: &mut Async<f32>, ring: &mut rtrb::Producer<f32>, deck: &DeckShared, last: bool) -> bool {
        loop {
            let need = resampler.input_frames_next();
            let have = self.pending.len() / CHANNELS;
            if have < need && !last {
                return true;
            }
            let expected = (self.frames_in as f64 * self.ratio).round() as u64;
            if last && have == 0 && self.frames_out >= expected {
                return true;
            }
            let used = have.min(need);
            let indexing = (used < need).then(|| Indexing { input_offset: 0, output_offset: 0, partial_len: Some(used), active_channels_mask: None });
            let mut input = self.pending[..used * CHANNELS].to_vec();
            if input.is_empty() {
                input.push(0.0);
                input.push(0.0);
            }
            let in_frames = (input.len() / CHANNELS).max(1);
            let out_frames_max = self.out_buf.len() / CHANNELS;
            let result = {
                let Ok(adapter_in) = InterleavedSlice::new(&input[..], CHANNELS, in_frames) else { return false };
                let Ok(mut adapter_out) = InterleavedSlice::new_mut(&mut self.out_buf[..], CHANNELS, out_frames_max) else { return false };
                resampler.process_into_buffer(&adapter_in, &mut adapter_out, indexing.as_ref())
            };
            let Ok((_read, written)) = result else { return false };
            self.pending.drain(..used * CHANNELS);
            self.frames_in += used as u64;
            let expected = (self.frames_in as f64 * self.ratio).round() as u64;
            let mut start = 0;
            if self.skip > 0 {
                start = self.skip.min(written);
                self.skip -= start;
            }
            let mut end = written;
            if last {
                // don't push the silence the flush adds past the file's real end
                let room = expected.saturating_sub(self.frames_out) as usize;
                end = end.min(start + room);
            }
            if end > start {
                let chunk = self.out_buf[start * CHANNELS..end * CHANNELS].to_vec();
                if !self.emit(ring, deck, &chunk) {
                    return false;
                }
                self.frames_out += (end - start) as u64;
            }
            if last && self.pending.is_empty() && self.frames_out >= expected {
                return true;
            }
            if last && written == 0 {
                return true;
            }
        }
    }
}

fn push(ring: &mut rtrb::Producer<f32>, deck: &DeckShared, data: &[f32]) -> bool {
    let mut i = 0;
    while i < data.len() {
        if deck.stop.load(Ordering::Acquire) {
            return false;
        }
        let room = ring.slots().min(data.len() - i);
        if room < CHANNELS {
            std::thread::sleep(Duration::from_millis(5));
            continue;
        }
        let room = room - room % CHANNELS;
        if let Ok(chunk) = ring.write_chunk_uninit(room) {
            let written = chunk.fill_from_iter(data[i..i + room].iter().copied());
            i += written;
            deck.pushed.fetch_add((written / CHANNELS) as u64, Ordering::Release);
        }
    }
    true
}
