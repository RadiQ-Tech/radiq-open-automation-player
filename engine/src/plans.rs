//! Planned hours, for voice tracking ahead (`plans.json` in the data folder): the music the scheduler
//! picks for a coming hour, made before it is on air so links can be recorded between its songs.
//! When the hour comes, `Engine::fill` queues the plan's items in order instead of picking.

use std::collections::BTreeMap;
use std::path::Path;

use chrono::{NaiveDateTime, Timelike};
use serde::{Deserialize, Serialize};

use crate::player::VoiceTrack;

/// At most this many items in one hour's plan.
pub const MAX_ITEMS: usize = 300;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PlanItem {
    pub file: String,
    #[serde(default)]
    pub title: String,
    /// The music category it was picked from.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub category: Option<String>,
    /// A voice track (a link between the songs before and after it).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub voice: Option<VoiceTrack>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Plan {
    /// When it was made (local time).
    pub made: String,
    pub items: Vec<PlanItem>,
    /// How many of its items went to the queue (the hour is on air).
    #[serde(default)]
    pub taken: usize,
}

/// Plans by the hour they are for (its start, local time).
pub type Plans = BTreeMap<NaiveDateTime, Plan>;

pub fn load(dir: &Path) -> Plans {
    std::fs::read_to_string(dir.join("plans.json")).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default()
}

pub fn save(dir: &Path, plans: &Plans) {
    if let Ok(text) = serde_json::to_string_pretty(plans) {
        let _ = std::fs::write(dir.join("plans.json"), text);
    }
}

/// "2026-11-13T18:00" (or "2026-11-13T18", with seconds, or a space for the T): the start of an hour.
pub fn parse_hour(text: &str) -> Result<NaiveDateTime, String> {
    let text = text.trim().replace(' ', "T");
    let at = ["%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"]
        .iter()
        .find_map(|f| NaiveDateTime::parse_from_str(&text, f).ok())
        .or_else(|| NaiveDateTime::parse_from_str(&format!("{text}:00"), "%Y-%m-%dT%H:%M").ok())
        .ok_or_else(|| format!("\"{text}\" is not an hour (like 2026-11-13T18:00)"))?;
    if at.minute() != 0 || at.second() != 0 || at.nanosecond() != 0 {
        return Err(format!("{text}: a plan is for a whole hour (minutes 00)"));
    }
    Ok(at)
}

/// The hour as the API shows it.
pub fn hour_text(hour: NaiveDateTime) -> String {
    hour.format("%Y-%m-%dT%H:%M").to_string()
}

/// The items of a plan sent in to be saved, checked; their titles filled in by `title_of` when missing.
pub fn check_items(items: &mut [PlanItem], title_of: impl Fn(&str) -> String) -> Result<(), String> {
    if items.len() > MAX_ITEMS {
        return Err(format!("at most {MAX_ITEMS} items"));
    }
    for item in items.iter_mut() {
        if item.file.trim().is_empty() {
            return Err("an item has no file".into());
        }
        if let Some(v) = item.voice {
            if !(0.0..=30.0).contains(&v.overlap_before) || !(0.0..=30.0).contains(&v.overlap_after) {
                return Err("overlaps are 0 to 30 s".into());
            }
            item.category = Some("Voice track".into());
        }
        if item.title.trim().is_empty() {
            item.title = title_of(&item.file);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hours() {
        let h = parse_hour("2026-11-13T18:00").unwrap();
        assert_eq!(hour_text(h), "2026-11-13T18:00");
        assert_eq!(parse_hour("2026-11-13 18").unwrap(), h);
        assert_eq!(parse_hour("2026-11-13T18:00:00").unwrap(), h);
        assert!(parse_hour("2026-11-13T18:30").is_err());
        assert!(parse_hour("tomorrow").is_err());
        let mut plans = Plans::new();
        plans.insert(h, Plan { made: "x".into(), items: vec![PlanItem { file: "a.mp3".into(), title: String::new(), category: None, voice: None }], taken: 0 });
        let text = serde_json::to_string(&plans).unwrap();
        let back: Plans = serde_json::from_str(&text).unwrap();
        assert_eq!(back[&h].items[0].file, "a.mp3");
        let mut items = vec![PlanItem { file: "v.wav".into(), title: String::new(), category: None, voice: Some(VoiceTrack { overlap_before: 2.0, overlap_after: 0.0 }) }];
        check_items(&mut items, |_| "V".into()).unwrap();
        assert_eq!((items[0].title.as_str(), items[0].category.as_deref()), ("V", Some("Voice track")));
        items[0].voice = Some(VoiceTrack { overlap_before: 31.0, overlap_after: 0.0 });
        assert!(check_items(&mut items, |_| "V".into()).is_err());
    }
}
