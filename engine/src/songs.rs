//! Per-song rules for music scheduling, set by hand (`songs.json` in the data folder): how often a
//! song comes round (rotation) and its tempo.

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};

/// How often a song comes round, against the others of its category.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Rotation {
    /// Never picked by the music scheduler (it can still be queued by hand).
    Rested,
    /// About half as often as a normal song.
    Light,
    #[default]
    Normal,
    /// About twice as often.
    Heavy,
    /// About four times as often (still within the separation rules).
    Power,
}

impl Rotation {
    /// How much the time since it last played counts when songs are weighed.
    pub fn weight(self) -> f64 {
        match self {
            Rotation::Rested => 0.0,
            Rotation::Light => 0.5,
            Rotation::Normal => 1.0,
            Rotation::Heavy => 2.0,
            Rotation::Power => 4.0,
        }
    }

    fn is_normal(&self) -> bool {
        *self == Rotation::Normal
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Tempo {
    Slow,
    Medium,
    Fast,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Song {
    #[serde(default, skip_serializing_if = "Rotation::is_normal")]
    pub rotation: Rotation,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tempo: Option<Tempo>,
}

impl Song {
    fn is_default(&self) -> bool {
        *self == Song::default()
    }
}

#[derive(Serialize, Deserialize)]
struct Saved {
    file: String,
    #[serde(flatten)]
    song: Song,
}

pub struct Songs {
    file: PathBuf,
    /// key -> (the path as given, its rules)
    map: Mutex<HashMap<String, (String, Song)>>,
}

fn key(path: &str) -> String {
    crate::library::key(path)
}

impl Songs {
    pub fn load(data_dir: &Path) -> Songs {
        let file = data_dir.join("songs.json");
        let saved: Vec<Saved> = std::fs::read_to_string(&file).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
        let map = saved.into_iter().filter(|s| !s.song.is_default()).map(|s| (key(&s.file), (s.file, s.song))).collect();
        Songs { file, map: Mutex::new(map) }
    }

    pub fn get(&self, path: &str) -> Song {
        self.map.lock().unwrap().get(&key(path)).map(|(_, song)| *song).unwrap_or_default()
    }

    /// Changes `paths`' rotation and/or tempo (`Some(None)` clears the tempo) and saves.
    pub fn set(&self, paths: &[String], rotation: Option<Rotation>, tempo: Option<Option<Tempo>>) {
        let mut map = self.map.lock().unwrap();
        for path in paths {
            let mut song = map.get(&key(path)).map(|(_, s)| *s).unwrap_or_default();
            if let Some(r) = rotation {
                song.rotation = r;
            }
            if let Some(t) = tempo {
                song.tempo = t;
            }
            if song.is_default() {
                map.remove(&key(path));
            } else {
                map.insert(key(path), (path.clone(), song));
            }
        }
        let mut saved: Vec<Saved> = map.values().map(|(file, song)| Saved { file: file.clone(), song: *song }).collect();
        saved.sort_by(|a, b| a.file.cmp(&b.file));
        if let Ok(text) = serde_json::to_string_pretty(&saved) {
            let _ = std::fs::write(&self.file, text);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn kept_and_cleared() {
        let dir = std::env::temp_dir().join(format!("radiq_songs_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let songs = Songs::load(&dir);
        let files = vec!["D:\\Music\\A.mp3".to_string(), "D:\\Music\\B.mp3".to_string()];
        songs.set(&files, Some(Rotation::Heavy), Some(Some(Tempo::Slow)));
        songs.set(&files[1..], None, Some(None));
        let again = Songs::load(&dir);
        assert_eq!(again.get("d:\\music\\a.mp3"), Song { rotation: Rotation::Heavy, tempo: Some(Tempo::Slow) });
        assert_eq!(again.get("D:\\Music\\B.mp3"), Song { rotation: Rotation::Heavy, tempo: None });
        again.set(&files, Some(Rotation::Normal), Some(None));
        assert_eq!(Songs::load(&dir).get("D:\\Music\\A.mp3"), Song::default());
        let _ = std::fs::remove_dir_all(&dir);
    }
}
