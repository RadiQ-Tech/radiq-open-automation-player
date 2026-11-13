//! Cue points set by hand, per file (`cues.json` in the data folder): where a file starts (cue in),
//! where the next one starts over it (mix), and where it ends (cue out), in seconds in the file; and
//! its level, turned up or down by hand (e.g. a voice track recorded too quietly).

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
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
}

impl Cue {
    pub fn is_empty(&self) -> bool {
        self.cue_in.is_none() && self.mix.is_none() && self.cue_out.is_none() && self.gain_db.is_none()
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
        Ok(())
    }
}

pub struct Cues {
    file: PathBuf,
    /// key -> (the path as given, its points)
    map: Mutex<HashMap<String, (String, Cue)>>,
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
        Cues { file, map: Mutex::new(map) }
    }

    pub fn get(&self, path: &str) -> Cue {
        self.map.lock().unwrap().get(&key(path)).map(|(_, cue)| *cue).unwrap_or_default()
    }

    /// Sets a file's points (all of them: an empty `Cue` clears them) and saves.
    pub fn set(&self, path: &str, cue: Cue) {
        let mut map = self.map.lock().unwrap();
        if cue.is_empty() {
            map.remove(&key(path));
        } else {
            map.insert(key(path), (path.to_string(), cue));
        }
        let mut saved: Vec<Saved> = map.values().map(|(file, cue)| Saved { file: file.clone(), cue: *cue }).collect();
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
        let cue = |i, m, o| Cue { cue_in: i, mix: m, cue_out: o, gain_db: None };
        assert!(cue(Some(1.0), Some(170.0), Some(180.0)).check(Some(200.0)).is_ok());
        assert!(cue(None, Some(170.0), None).check(None).is_ok());
        assert!(cue(Some(10.0), Some(5.0), None).check(None).is_err()); // mix before the cue in
        assert!(cue(None, Some(190.0), Some(180.0)).check(None).is_err()); // mix after the cue out
        assert!(cue(None, None, Some(250.0)).check(Some(200.0)).is_err()); // past the end
        assert!(cue(Some(-1.0), None, None).check(None).is_err());
        assert!(cue(None, None, None).is_empty());
        let louder = Cue { gain_db: Some(6.0), ..cue(None, None, None) };
        assert!(!louder.is_empty() && louder.check(None).is_ok());
        assert!(Cue { gain_db: Some(25.0), ..louder }.check(None).is_err());
    }
}
