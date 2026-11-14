//! Cue points set by hand, per file (`cues.json` in the data folder): where a file starts (cue in),
//! where the next one starts over it (mix), and where it ends (cue out), in seconds in the file; and
//! its level, turned up or down by hand (e.g. a voice track recorded too quietly); parts cut out (a
//! stumble in the middle of a voice track) and a level drawn by hand (fades), applied as it plays.
//!
//! A file without points of its own uses mAirList's: its `.mmd` file beside it (`song.mp3.mmd`, XML:
//! `<Marker Type="CueIn" Position="1.5"/>`, seconds; older ones `<CueData><CueIn>..`, 1/10,000,000 s).
//! RadioBOSS keeps its points in its own database: the window imports them (`Engine::import_cues`).

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::SystemTime;

use serde::{Deserialize, Serialize};

/// The most parts cut out of a file, and points of its drawn level.
pub const MAX_CUTS: usize = 50;
pub const MAX_ENVELOPE: usize = 200;
/// The drawn level's range (dB): from (almost) silent to a little louder.
pub const ENVELOPE_DB: (f64, f64) = (-60.0, 12.0);

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Cue {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cue_in: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mix: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cue_out: Option<f64>,
    /// Turned up or down (dB, -20 to +20), on top of the loudness correction.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gain_db: Option<f64>,
    /// Parts left out (seconds in the file, from and to), in order.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub cuts: Vec<[f64; 2]>,
    /// The level drawn by hand: points (seconds in the file, dB), in order; straight lines (in dB)
    /// between them, and before the first and after the last their level. Empty: none.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub envelope: Vec<[f64; 2]>,
    /// Cleared by hand: another player's points (mAirList's .mmd) aren't used either.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub plain: bool,
}

impl Cue {
    pub fn is_empty(&self) -> bool {
        !self.plain && !self.has_points()
    }

    /// Any point or change set (`plain` aside).
    pub fn has_points(&self) -> bool {
        self.cue_in.is_some() || self.mix.is_some() || self.cue_out.is_some() || self.gain_db.is_some() || !self.cuts.is_empty() || !self.envelope.is_empty()
    }

    /// Puts the cuts and the drawn points in order, cuts that touch made one.
    pub fn tidy(&mut self) {
        self.cuts.sort_by(|a, b| a[0].total_cmp(&b[0]));
        let mut merged: Vec<[f64; 2]> = Vec::new();
        for cut in self.cuts.drain(..) {
            match merged.last_mut() {
                Some(last) if cut[0] <= last[1] => last[1] = last[1].max(cut[1]),
                _ => merged.push(cut),
            }
        }
        self.cuts = merged;
        self.envelope.sort_by(|a, b| a[0].total_cmp(&b[0]));
    }

    /// The seconds cut out before `at` (seconds in the file).
    pub fn cut_before(&self, at: f64) -> f64 {
        self.cuts.iter().map(|c| (at.min(c[1]) - c[0]).max(0.0)).sum()
    }

    /// Checks the points against each other and the file's length (when known): in < mix <= out.
    pub fn check(&self, length: Option<f64>) -> Result<(), String> {
        for (name, value) in [("cue_in", self.cue_in), ("mix", self.mix), ("cue_out", self.cue_out)] {
            if let Some(v) = value {
                if !v.is_finite() || v < 0.0 {
                    return Err(format!("{name} is seconds from the start of the file (0 or more)"));
                }
                if length.is_some_and(|l| v > l + 0.05) {
                    return Err(format!("{name} ({v:.2} s) is past the end of the file ({:.2} s)", length.unwrap_or(0.0)));
                }
            }
        }
        if self.gain_db.is_some_and(|g| !(-20.0..=20.0).contains(&g)) {
            return Err("gain_db is -20 to 20".into());
        }
        if self.cuts.len() > MAX_CUTS {
            return Err(format!("at most {MAX_CUTS} cuts"));
        }
        for cut in &self.cuts {
            if !(cut[0].is_finite() && cut[1].is_finite() && cut[0] >= 0.0 && cut[1] > cut[0]) {
                return Err("a cut is [from, to] in seconds, from before to".into());
            }
            if length.is_some_and(|l| cut[1] > l + 0.05) {
                return Err(format!("a cut ({:.2} s) is past the end of the file ({:.2} s)", cut[1], length.unwrap_or(0.0)));
            }
        }
        if self.envelope.len() > MAX_ENVELOPE {
            return Err(format!("at most {MAX_ENVELOPE} level points"));
        }
        let (low, high) = ENVELOPE_DB;
        if self.envelope.iter().any(|p| !(p[0].is_finite() && p[0] >= 0.0 && (low..=high).contains(&p[1]))) {
            return Err(format!("a level point is [seconds, dB] with dB {low} to {high}"));
        }
        let start = self.cue_in.unwrap_or(0.0);
        if self.mix.is_some_and(|m| m <= start) {
            return Err("the mix point must be after the cue in".into());
        }
        if self.cue_out.is_some_and(|o| o <= start) {
            return Err("the cue out must be after the cue in".into());
        }
        if let (Some(m), Some(o)) = (self.mix, self.cue_out) {
            if m > o {
                return Err("the mix point must be before the cue out".into());
            }
        }
        if let Some(m) = self.mix {
            if self.cuts.iter().any(|c| m > c[0] && m < c[1]) {
                return Err("the mix point is in a part cut out".into());
            }
        }
        // something must be left to play
        let end = self.cue_out.or(length);
        if let Some(end) = end {
            let left = (end - start) - (self.cut_before(end) - self.cut_before(start));
            if left < 0.1 {
                return Err("the cuts leave nothing to play".into());
            }
        }
        Ok(())
    }
}

pub struct Cues {
    file: PathBuf,
    /// key -> (the path as given, its points)
    map: Mutex<HashMap<String, (String, Cue)>>,
    /// mAirList's points read from .mmd files: key -> (the .mmd's time, its points)
    others: Mutex<HashMap<String, (SystemTime, Option<Cue>)>>,
}

/// Where a file's points come from.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Source {
    None,
    Own,
    MAirList,
}

impl Source {
    pub fn name(self) -> Option<&'static str> {
        match self {
            Source::None => None,
            Source::Own => Some("own"),
            Source::MAirList => Some("mairlist"),
        }
    }
}

/// The value of attribute `name` in an XML tag's text (`Type="CueIn"`).
fn attribute<'a>(tag: &'a str, name: &str) -> Option<&'a str> {
    let mut rest = tag;
    while let Some(at) = rest.find(name) {
        let before_ok = at == 0 || rest[..at].ends_with(|c: char| c.is_whitespace());
        let after = rest[at + name.len()..].trim_start();
        if before_ok {
            if let Some(after) = after.strip_prefix('=') {
                let after = after.trim_start();
                let quote = after.chars().next().filter(|c| *c == '"' || *c == '\'')?;
                let value = &after[1..];
                return value.find(quote).map(|end| &value[..end]);
            }
        }
        rest = &rest[at + name.len()..];
    }
    None
}

fn seconds(text: &str) -> Option<f64> {
    text.trim().replace(',', ".").parse::<f64>().ok().filter(|v| v.is_finite())
}

/// mAirList's points from an .mmd file's text: cue in, the mix (`StartNext`, else `FadeOut`: mAirList
/// starts the next item there when it has no StartNext) and cue out. A point at 0 is none.
pub fn parse_mmd(text: &str) -> Option<Cue> {
    let mut points: HashMap<String, f64> = HashMap::new();
    // <Marker Type="CueIn" Position="1.5"/> (seconds)
    let mut rest = text;
    while let Some(at) = rest.find("<Marker") {
        rest = &rest[at + 7..];
        let tag = &rest[..rest.find('>').unwrap_or(rest.len())];
        if let (Some(kind), Some(position)) = (attribute(tag, "Type"), attribute(tag, "Position").and_then(seconds)) {
            points.entry(kind.to_ascii_lowercase()).or_insert(position);
        }
    }
    // older files: <CueData><CueIn>15000000</CueIn>..</CueData> (1/10,000,000 s; with a point, seconds)
    if let Some(start) = text.find("<CueData") {
        let end = text[start..].find("</CueData>").map_or(text.len(), |e| start + e);
        let data = &text[start..end];
        for name in ["CueIn", "CueOut", "FadeOut", "StartNext"] {
            let open = format!("<{name}>");
            if let Some(at) = data.find(&open) {
                let value = &data[at + open.len()..];
                let value = &value[..value.find('<').unwrap_or(value.len())];
                let whole = !value.contains(['.', ',']);
                if let Some(v) = seconds(value) {
                    points.entry(name.to_ascii_lowercase()).or_insert(if whole { v / 10_000_000.0 } else { v });
                }
            }
        }
    }
    let point = |name: &str| points.get(name).copied().filter(|v| *v > 0.0);
    let cue = Cue { cue_in: point("cuein"), mix: point("startnext").or(point("fadeout")), cue_out: point("cueout"), ..Cue::default() };
    if !cue.has_points() {
        return None;
    }
    // points that don't fit each other: the mix point is dropped first, then all
    if cue.check(None).is_ok() {
        return Some(cue);
    }
    let without_mix = Cue { mix: None, ..cue };
    (without_mix.has_points() && without_mix.check(None).is_ok()).then_some(without_mix)
}

#[derive(Serialize, Deserialize)]
struct Saved {
    file: String,
    #[serde(flatten)]
    cue: Cue,
}

fn key(path: &str) -> String {
    crate::library::key(path)
}

impl Cues {
    pub fn load(data_dir: &Path) -> Cues {
        let file = data_dir.join("cues.json");
        let saved: Vec<Saved> = std::fs::read_to_string(&file).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
        let map = saved.into_iter().filter(|s| !s.cue.is_empty()).map(|s| (key(&s.file), (s.file, s.cue))).collect();
        Cues { file, map: Mutex::new(map), others: Mutex::new(HashMap::new()) }
    }

    /// The points `path` plays with: its own, else mAirList's.
    pub fn get(&self, path: &str) -> Cue {
        self.get_with_source(path).0
    }

    pub fn get_with_source(&self, path: &str) -> (Cue, Source) {
        if let Some(cue) = self.own(path) {
            let source = if cue.has_points() { Source::Own } else { Source::None };
            return (Cue { plain: false, ..cue }, source);
        }
        match self.mairlist(path) {
            Some(cue) => (cue, Source::MAirList),
            None => (Cue::default(), Source::None),
        }
    }

    /// The points set here (or cleared here), if any.
    pub fn own(&self, path: &str) -> Option<Cue> {
        self.map.lock().unwrap().get(&key(path)).map(|(_, cue)| cue.clone())
    }

    /// mAirList's points for `path` (its .mmd), read again when the .mmd changes.
    pub fn mairlist(&self, path: &str) -> Option<Cue> {
        let mmd = format!("{path}.mmd");
        let modified = std::fs::metadata(&mmd).and_then(|m| m.modified()).ok();
        let mut others = self.others.lock().unwrap();
        let Some(modified) = modified else {
            others.remove(&key(path));
            return None;
        };
        if let Some((when, cue)) = others.get(&key(path)) {
            if *when == modified {
                return cue.clone();
            }
        }
        let bytes = std::fs::read(&mmd).ok()?;
        // UTF-8, or UTF-16 with its byte order mark
        let text = if bytes.starts_with(&[0xFF, 0xFE]) {
            String::from_utf16_lossy(&bytes[2..].chunks_exact(2).map(|c| u16::from_le_bytes([c[0], c[1]])).collect::<Vec<_>>())
        } else {
            String::from_utf8_lossy(&bytes).into_owned()
        };
        let cue = parse_mmd(&text);
        others.insert(key(path), (modified, cue.clone()));
        cue
    }

    /// Sets a file's points (all of them: an empty `Cue` clears them) and saves.
    pub fn set(&self, path: &str, mut cue: Cue) {
        // cleared by hand while mAirList has points for it: those aren't used either
        cue.plain = !cue.has_points() && self.mairlist(path).is_some();
        let mut map = self.map.lock().unwrap();
        if cue.is_empty() {
            map.remove(&key(path));
        } else {
            map.insert(key(path), (path.to_string(), cue));
        }
        let mut saved: Vec<Saved> = map.values().map(|(file, cue)| Saved { file: file.clone(), cue: cue.clone() }).collect();
        saved.sort_by(|a, b| a.file.cmp(&b.file));
        if let Ok(text) = serde_json::to_string_pretty(&saved) {
            let _ = std::fs::write(&self.file, text);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::Cue;

    #[test]
    fn checks() {
        let cue = |i, m, o| Cue { cue_in: i, mix: m, cue_out: o, ..Cue::default() };
        assert!(cue(Some(1.0), Some(170.0), Some(180.0)).check(Some(200.0)).is_ok());
        assert!(cue(None, Some(170.0), None).check(None).is_ok());
        assert!(cue(Some(10.0), Some(5.0), None).check(None).is_err()); // mix before the cue in
        assert!(cue(None, Some(190.0), Some(180.0)).check(None).is_err()); // mix after the cue out
        assert!(cue(None, None, Some(250.0)).check(Some(200.0)).is_err()); // past the end
        assert!(cue(Some(-1.0), None, None).check(None).is_err());
        assert!(cue(None, None, None).is_empty());
        let louder = Cue { gain_db: Some(6.0), ..cue(None, None, None) };
        assert!(!louder.is_empty() && louder.check(None).is_ok());
        assert!(Cue { gain_db: Some(25.0), ..louder.clone() }.check(None).is_err());
        // cuts: in order and merged; not backwards, past the end, over the mix or leaving nothing
        let mut cut = Cue { cuts: vec![[20.0, 25.0], [5.0, 8.0], [7.0, 10.0]], ..Cue::default() };
        cut.tidy();
        assert_eq!(cut.cuts, vec![[5.0, 10.0], [20.0, 25.0]]);
        assert!(cut.check(Some(60.0)).is_ok());
        assert_eq!(cut.cut_before(22.0), 7.0);
        assert!(Cue { cuts: vec![[8.0, 5.0]], ..Cue::default() }.check(None).is_err());
        assert!(Cue { cuts: vec![[50.0, 70.0]], ..Cue::default() }.check(Some(60.0)).is_err());
        assert!(Cue { mix: Some(22.0), ..cut.clone() }.check(Some(60.0)).is_err());
        assert!(Cue { cuts: vec![[0.0, 59.95]], ..Cue::default() }.check(Some(60.0)).is_err());
        // the drawn level: within -60 to +12 dB
        assert!(Cue { envelope: vec![[0.0, -60.0], [2.0, 0.0]], ..Cue::default() }.check(None).is_ok());
        assert!(Cue { envelope: vec![[0.0, 20.0]], ..Cue::default() }.check(None).is_err());
    }

    #[test]
    fn mairlist_points() {
        use super::parse_mmd;
        let modern = r#"<?xml version="1.0" encoding="UTF-8"?>
<PlaylistItem Class="File"><Duration>214.490</Duration><Markers>
<Marker Type="CueIn" Position="0.500"/>
<Marker Type="Ramp1" Position="1.790"/>
<Marker Type="Ramp2" Position="0"/>
<Marker Type="FadeOut" Position="205.000"/>
<Marker Type="StartNext" Position="201.300"/>
<Marker Type="CueOut" Position="211.539"/>
</Markers></PlaylistItem>"#;
        let cue = parse_mmd(modern).unwrap();
        assert_eq!((cue.cue_in, cue.mix, cue.cue_out), (Some(0.5), Some(201.3), Some(211.539)));
        // no StartNext: the fade-out; points at 0 are none; single quotes, attributes either way round
        let cue = parse_mmd("<Markers><Marker Position='0' Type='CueIn'/><Marker Position='180,5' Type='FadeOut'/></Markers>").unwrap();
        assert_eq!((cue.cue_in, cue.mix, cue.cue_out), (None, Some(180.5), None));
        // the older form, in 1/10,000,000 s
        let cue = parse_mmd("<CueData><CueIn>15000000</CueIn><StartNext>1800000000</StartNext></CueData>").unwrap();
        assert_eq!((cue.cue_in, cue.mix), (Some(1.5), Some(180.0)));
        // nothing, or points that don't fit: the mix point dropped first
        assert!(parse_mmd(r#"<Markers><Marker Type="Ramp1" Position="3"/></Markers>"#).is_none());
        let cue = parse_mmd(r#"<Markers><Marker Type="CueIn" Position="10"/><Marker Type="StartNext" Position="5"/></Markers>"#).unwrap();
        assert_eq!((cue.cue_in, cue.mix), (Some(10.0), None));
        assert!(parse_mmd("not xml").is_none());
    }
}
