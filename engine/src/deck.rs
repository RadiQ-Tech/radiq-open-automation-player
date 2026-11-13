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
use symphonia::core::formats::{FormatOptions, TrackType};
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

/// Starts decoding `path` for an engine running at `out_rate`. Returns the deck and the ring the
/// mixer reads, once the file has opened (or why it couldn't). With `silence` (a level, 0-1), the
/// silence at the start is dropped and the deck ends at its last sound louder than that. `gain`
/// (linear) is the loudness correction; with `limit` no sample goes above -1 dBFS (crate::limiter).
pub fn open(id: u64, path: &str, out_rate: u32, silence: Option<f32>, gain: f32, limit: bool) -> Result<(Arc<DeckShared>, rtrb::Consumer<f32>), String> {
    let shared = Arc::new(DeckShared::new(id, path, &title_of(path)));
    let (producer, consumer) = rtrb::RingBuffer::<f32>::new((out_rate * RING_SECONDS) as usize * CHANNELS);
    let (opened_tx, opened_rx) = mpsc::channel::<Result<FileInfo, String>>();
    let deck = shared.clone();
    let file = path.to_string();
    std::thread::Builder::new()
        .name(format!("radiq-deck-{id}"))
        .spawn(move || {
            decode(&file, out_rate, silence, gain, limit, &deck, producer, opened_tx);
            deck.done.store(true, Ordering::Release);
        })
        .map_err(|e| e.to_string())?;
    match opened_rx.recv_timeout(Duration::from_secs(10)) {
        Ok(Ok(info)) => {
            if let Some(frames) = info.frames {
                let hint = frames as f64 * out_rate as f64 / info.rate.max(1) as f64;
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
    silence: Option<f32>,
    gain: f32,
    limit: bool,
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
    let (track_id, params, frames) = match format.default_track(TrackType::Audio) {
        Some(track) => match track.codec_params.as_ref().and_then(|p| p.audio()) {
            Some(params) => (track.id, params.clone(), track.num_frames),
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

    let mut out = Pusher::new(in_rate, out_rate, silence);
    out.gain = gain;
    if limit {
        out.limiter = Some(crate::limiter::Limiter::new(out_rate));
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
pub fn measure(path: &str) -> Result<(Option<f64>, f64), String> {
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
    let mut meter = EbuR128::new(CHANNELS as u32, rate, Mode::I | Mode::SAMPLE_PEAK).map_err(|e| format!("{path}: {e:?}"))?;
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
                let _ = meter.add_frames_f32(&stereo);
            }
            Err(SymError::DecodeError(_)) => continue,
            Err(_) => break,
        }
    }
    let lufs = meter.loudness_global().ok().filter(|l| l.is_finite());
    let peak = (0..CHANNELS as u32).filter_map(|ch| meter.sample_peak(ch).ok()).fold(0.0, f64::max);
    Ok((lufs, peak))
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
        Pusher { pending: Vec::new(), resampler, out_buf, skip, frames_in: 0, frames_out: 0, ratio, silence, leading: silence.is_some(), pushed: 0, last_loud: 0, gain: 1.0, limiter: None, limited: Vec::new() }
    }

    /// Pushes stereo frames at the engine's rate, dropping the silence at the start and noting the
    /// last audible frame. False when the deck was stopped.
    /// The loudness gain and the limiter, then `trim`.
    fn emit(&mut self, ring: &mut rtrb::Producer<f32>, deck: &DeckShared, data: &[f32]) -> bool {
        let scaled: Vec<f32>;
        let data = if self.gain != 1.0 {
            let gain = self.gain;
            scaled = data.iter().map(|s| s * gain).collect();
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
        let Some(level) = self.silence else { return push(ring, deck, data) };
        let loud = |frame: &[f32]| frame[0].abs() > level || frame[1].abs() > level;
        let mut data = data;
        if self.leading {
            match data.chunks_exact(CHANNELS).position(|f| loud(f)) {
                Some(first) => {
                    self.leading = false;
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
