//! The local web API: RadiQ Desktop and the studio window control the engine through it.
//! JSON in and out. See docs/API.md.


use std::sync::Arc;

use serde::Deserialize;
use serde_json::{json, Value};
use tiny_http::{Header, Method, Response, Server};

use crate::player::{ApiResult, Engine};
use crate::schedule::Event;

/// `debug` adds POST /api/debug/output-lost (see main.rs).
pub fn serve(engine: Arc<Engine>, listen: &str, debug: bool) -> Result<Vec<std::thread::JoinHandle<()>>, String> {
    let server = Arc::new(Server::http(listen).map_err(|e| format!("can't listen on {listen}: {e}"))?);
    let mut threads = Vec::new();
    for n in 0..4 {
        let server = server.clone();
        let engine = engine.clone();
        threads.push(
            std::thread::Builder::new()
                .name(format!("radiq-api-{n}"))
                .spawn(move || {
                    while let Ok(request) = server.recv() {
                        handle(&engine, request, debug);
                    }
                })
                .map_err(|e| e.to_string())?,
        );
    }
    Ok(threads)
}

fn handle(engine: &Arc<Engine>, mut request: tiny_http::Request, debug: bool) {
    let password = engine.config.lock().ok().and_then(|c| c.password.clone()).filter(|p| !p.is_empty());
    let given = request.headers().iter().find(|h| h.field.equiv("X-RadiQ-Key")).map(|h| h.value.as_str().to_string());
    let refused = password.is_some() && given != password;
    if request.headers().iter().any(|h| h.field.equiv("X-RadiQ-Client")) {
        let from = request.remote_addr().map(|a| a.ip().to_string()).unwrap_or_default();
        engine.radiq_seen(from, refused);
    }
    let result = if refused {
        Err((401, "wrong or missing X-RadiQ-Key".to_string()))
    } else {
        let mut body = String::new();
        let _ = request.as_reader().read_to_string(&mut body);
        let url = request.url().to_string();
        let (path, query) = url.split_once('?').unwrap_or((url.as_str(), ""));
        route(engine, request.method(), path.trim_end_matches('/'), query, &body, debug)
    };
    let (code, value) = match result {
        Ok(value) => (200, value),
        Err((code, message)) => (code, json!({"error": message})),
    };
    let header = Header::from_bytes("Content-Type", "application/json; charset=utf-8").expect("header");
    let response = Response::from_string(value.to_string()).with_status_code(code).with_header(header);
    let _ = request.respond(response);
}

fn query_value<'a>(query: &'a str, key: &str) -> Option<&'a str> {
    query.split('&').filter_map(|pair| pair.split_once('=')).find(|(k, _)| *k == key).map(|(_, v)| v)
}

fn parse<T: for<'de> Deserialize<'de>>(body: &str) -> Result<T, (u16, String)> {
    serde_json::from_str(body).map_err(|e| (400, format!("bad JSON: {e}")))
}

fn hour_of(query: &str) -> Result<chrono::NaiveDateTime, (u16, String)> {
    let text = query_value(query, "hour").map(url_decode).ok_or((400, "hour= is missing".to_string()))?;
    crate::plans::parse_hour(&text).map_err(|e| (400, e))
}

fn id_of(segment: &str) -> Result<u64, (u16, String)> {
    segment.parse().map_err(|_| (400, format!("\"{segment}\" is not an id")))
}

#[derive(Deserialize)]
struct AddFiles {
    files: Vec<String>,
    #[serde(default)]
    next: bool,
    #[serde(default)]
    after: Option<u64>,
    #[serde(default)]
    voice_track: Option<crate::player::VoiceTrack>,
}

#[derive(Deserialize)]
struct Toggle {
    value: bool,
}

#[derive(Deserialize)]
struct Folders {
    folders: Vec<String>,
}

#[derive(Deserialize)]
struct Number {
    value: f64,
}

fn route(engine: &Arc<Engine>, method: &Method, path: &str, query: &str, body: &str, debug: bool) -> ApiResult {
    let parts: Vec<&str> = path.trim_start_matches('/').split('/').collect();
    match (method, parts.as_slice()) {
        (Method::Get, ["api", "status"]) => Ok(engine.status()),
        (Method::Post, ["api", "play"]) => engine.play(),
        (Method::Post, ["api", "quit"]) => {
            let stop = parse::<Value>(body).ok().and_then(|b| b.get("stop").and_then(|v| v.as_bool())).unwrap_or(false);
            engine.quit(stop)
        }
        (Method::Post, ["api", "pause"]) => engine.pause(),
        (Method::Post, ["api", "stop"]) => engine.stop(),
        (Method::Post, ["api", "next"]) => engine.next(),
        (Method::Get, ["api", "queue"]) => Ok(engine.queue()),
        (Method::Post, ["api", "queue"]) => {
            let add: AddFiles = parse(body)?;
            engine.queue_insert(&add.files, add.next, add.after, add.voice_track)
        }
        (Method::Post, ["api", "queue", "clear"]) => engine.queue_clear(),
        (Method::Delete, ["api", "queue", id]) => engine.queue_remove(id_of(id)?),
        (Method::Post, ["api", "queue", id, "play"]) => engine.queue_play(id_of(id)?),
        (Method::Get, ["api", "log"]) => {
            let after = query_value(query, "after").and_then(|v| v.parse().ok());
            let limit = query_value(query, "limit").and_then(|v| v.parse().ok()).unwrap_or(300);
            engine.log_lines(after, limit)
        }
        (Method::Post, ["api", "log"]) => engine.log_from_window(&parse::<Value>(body)?),
        (Method::Get, ["api", "events"]) => Ok(engine.events()),
        (Method::Get, ["api", "online"]) => Ok(engine.online_json()),
        (Method::Get, ["api", "backups"]) => Ok(engine.backups_json()),
        (Method::Post, ["api", "backups"]) => engine.set_backup(parse(body)?),
        (Method::Post, ["api", "backups", "make"]) => engine.make_backup(),
        (Method::Post, ["api", "backups", "restore"]) => engine.restore_backup(&parse::<Value>(body)?),
        (Method::Get, ["api", "online", "profile"]) => Ok(engine.online.profile_json()),
        (Method::Get, ["api", "scripts"]) => Ok(engine.scripts()),
        (Method::Post, ["api", "scripts", "dip"]) => engine.set_script_dip(&parse::<Value>(body)?),
        (Method::Post, ["api", "scripts", id, "read"]) => engine.script_read(id.parse().map_err(|_| (400, "the script's id is a number".to_string()))?),
        (Method::Post, ["api", "online"]) => engine.set_online(parse::<crate::online::OnlineConfig>(body)?),
        (Method::Post, ["api", "online", "sync"]) => engine.sync_online(),
        (Method::Post, ["api", "online", "import-ads"]) => engine.import_online_ads(&parse::<Value>(body)?),
        (Method::Get, ["api", "online", "programs"]) => Ok(engine.online.programs_json()),
        (Method::Get, ["api", "online", "ads"]) => Ok(engine.online.ads_json()),
        (Method::Get, ["api", "online", "today"]) => Ok(engine.online_today()),
        (Method::Post, ["api", "online", "missed", "play"]) => engine.play_missed(&parse::<Value>(body)?),
        (Method::Get, ["api", "recordings"]) => engine.recordings(query),
        (Method::Post, ["api", "recordings", "settings"]) => engine.set_recordings(&parse::<Value>(body)?),
        (Method::Get, ["api", "program-recordings"]) => engine.program_recordings(query),
        (Method::Post, ["api", "program-recordings", "settings"]) => engine.set_program_recordings(&parse::<Value>(body)?),
        (Method::Get, ["api", "online", "phone", "recordings", call]) => engine.online_recording(call),
        (m, ["api", "online", "phone", rest @ ..]) if !rest.is_empty() => {
            engine.online_phone(&m.to_string().to_uppercase(), &format!("phone/{}", rest.join("/")), query, body)
        }
        (Method::Post, ["api", "online", "test"]) => engine.test_online(&parse::<Value>(body).unwrap_or_default()),
        (Method::Post, ["api", "events"]) => engine.add_event(parse::<Event>(body)?),
        (Method::Post, ["api", "events", "order"]) => {
            let ids: Vec<u64> = serde_json::from_value(parse::<Value>(body)?.get("ids").cloned().unwrap_or_default())
                .map_err(|e| (400, format!("ids: {e}")))?;
            engine.order_events(&ids)
        }
        (Method::Put, ["api", "events", id]) => engine.update_event(id_of(id)?, parse::<Event>(body)?),
        (Method::Delete, ["api", "events", id]) => engine.delete_event(id_of(id)?),
        (Method::Post, ["api", "events", id, "run"]) => engine.run_event(id_of(id)?),
        (Method::Get, ["api", "played"]) => {
            let limit = query_value(query, "limit").and_then(|v| v.parse().ok()).unwrap_or(50);
            Ok(engine.played(limit))
        }
        (Method::Post, ["api", "volume"]) => engine.set_volume(parse::<Number>(body)?.value.round().max(0.0) as u32),
        (Method::Post, ["api", "mute"]) => engine.set_muted(parse::<Toggle>(body)?.value),
        (Method::Post, ["api", "repeat"]) => {
            let body = parse::<Value>(body)?;
            engine.set_repeat(body.get("value").and_then(|v| v.as_str()).unwrap_or(""))
        }
        (Method::Post, ["api", "crossfade"]) => engine.set_crossfade(parse::<Number>(body)?.value),
        (Method::Get, ["api", "settings"]) => Ok(engine.settings()),
        (Method::Post, ["api", "settings"]) => engine.set_settings(&parse::<Value>(body)?),
        (Method::Get, ["api", "connection"]) => Ok(engine.connection()),
        (Method::Post, ["api", "connection"]) => engine.set_connection(&parse::<Value>(body)?),
        (Method::Get, ["api", "devices"]) => Ok(json!(crate::audio::list_devices())),
        (Method::Get, ["api", "probe"]) => {
            let file = query_value(query, "file").map(url_decode).ok_or((400, "file= is missing".to_string()))?;
            let info = crate::deck::probe(&file).map_err(|e| (404, e))?;
            let seconds = info.frames.map(|f| f as f64 / info.rate.max(1) as f64);
            Ok(json!({"file": file, "sample_rate": info.rate, "channels": info.channels, "seconds": seconds}))
        }
        (Method::Post, ["api", "debug", "output-lost"]) if debug => {
            let seconds = parse::<Number>(body)?.value.clamp(0.0, 600.0);
            *engine.simulated_loss.lock().unwrap() = Some(seconds);
            Ok(json!({"output_lost_for": seconds}))
        }
        // the engine stops answering (its state stays locked), as if it hung
        (Method::Post, ["api", "debug", "hang"]) if debug => engine.hang(),
        (Method::Post, ["api", "debug", "panic"]) if debug => panic!("asked through POST /api/debug/panic"),
        (Method::Get, ["api", "library"]) => {
            let search = query_value(query, "search").map(url_decode).unwrap_or_default();
            let offset = query_value(query, "offset").and_then(|v| v.parse().ok()).unwrap_or(0);
            let limit = query_value(query, "limit").and_then(|v| v.parse().ok()).unwrap_or(200);
            let mut answer = engine.library.search(&search, offset, limit);
            answer["folders"] = engine.library_folders();
            let (target, limit) = engine.config.lock().map(|c| (c.loudness_target, c.limiter)).unwrap_or((-16.0, true));
            if let Some(tracks) = answer["tracks"].as_array_mut() {
                for track in tracks {
                    let path = track["path"].as_str().unwrap_or_default().to_string();
                    track["loudness"] = engine.loudness.to_json(&path, target, limit);
                    let song = engine.songs.get(&path);
                    track["rotation"] = json!(song.rotation);
                    track["tempo"] = json!(song.tempo);
                    track["mood"] = json!(song.mood);
                }
            }
            answer["loudness_pending"] = json!(engine.loudness.pending());
            Ok(answer)
        }
        (Method::Post, ["api", "library", "scan"]) => engine.scan_library(),
        (Method::Get, ["api", "stream"]) => Ok(engine.stream()),
        (Method::Post, ["api", "stream"]) => engine.set_stream(parse(body)?),
        (Method::Get, ["api", "streams"]) => Ok(engine.streams()),
        (Method::Post, ["api", "streams"]) => engine.set_streams(parse(body)?),
        (Method::Get, ["api", "voicetracks"]) => Ok(engine.voice_tracks()),
        (Method::Post, ["api", "voicetracks", "record"]) => engine.record_voice(&parse::<Value>(body).unwrap_or_default()),
        (Method::Post, ["api", "voicetracks", "next"]) => engine.preview_next(),
        (Method::Post, ["api", "voicetracks", "listen"]) => engine.listen_voice(&parse::<Value>(body)?),
        (Method::Post, ["api", "voicetracks", "delete"]) => engine.delete_voice_track(&parse::<Value>(body)?),
        (Method::Post, ["api", "preview"]) => engine.preview(&parse::<Value>(body)?),
        (Method::Post, ["api", "preview", "stop"]) => engine.preview_stop(),
        (Method::Post, ["api", "voicetracks", "stop"]) => engine.stop_recording(),
        (Method::Get, ["api", "input"]) => Ok(engine.input()),
        (Method::Post, ["api", "input"]) => engine.set_input(parse(body)?),
        (Method::Post, ["api", "input", "open"]) => {
            let toggle = parse::<Value>(body)?;
            let open = toggle["value"].as_bool().ok_or((400, "value is true or false".to_string()))?;
            engine.set_mic(toggle["mic"].as_u64().unwrap_or(1) as usize, open)
        }
        (Method::Get, ["api", "inputs"]) => Ok(engine.inputs()),
        (Method::Post, ["api", "inputs"]) => engine.set_inputs(parse(body)?),
        (Method::Get, ["api", "silence"]) => Ok(engine.silence()),
        (Method::Post, ["api", "silence"]) => engine.set_silence(parse(body)?),
        (Method::Post, ["api", "silence", "test"]) => Ok(engine.test_alerts()),
        (Method::Get, ["api", "carts"]) => Ok(engine.carts()),
        (Method::Post, ["api", "carts"]) => engine.set_carts(parse(body)?),
        (Method::Post, ["api", "carts", "stop"]) => engine.stop_cart(None),
        // a button of the first group, or of group N
        (Method::Post, ["api", "carts", button, "play"]) => engine.play_cart(1, id_of(button)? as u32),
        (Method::Post, ["api", "carts", button, "stop"]) => engine.stop_cart(Some((1, id_of(button)? as u32))),
        (Method::Post, ["api", "carts", group, button, "play"]) => engine.play_cart(id_of(group)? as u32, id_of(button)? as u32),
        (Method::Post, ["api", "carts", group, button, "stop"]) => engine.stop_cart(Some((id_of(group)? as u32, id_of(button)? as u32))),
        (Method::Get, ["api", "music"]) => Ok(engine.music()),
        (Method::Post, ["api", "music"]) => engine.set_music(parse(body)?),
        (Method::Post, ["api", "music", "count"]) => Ok(engine.count_songs(&parse::<Folders>(body)?.folders)),
        (Method::Post, ["api", "music", "enabled"]) => engine.set_music_enabled(parse::<Toggle>(body)?.value),
        (Method::Get, ["api", "loudness"]) => {
            let file = query_value(query, "file").map(url_decode).ok_or((400, "file= is missing".to_string()))?;
            engine.loudness.request(std::slice::from_ref(&file), true);
            let (target, limit) = engine.config.lock().map(|c| (c.loudness_target, c.limiter)).unwrap_or((-16.0, true));
            Ok(json!({"file": file, "loudness": engine.loudness.to_json(&file, target, limit), "pending": engine.loudness.pending()}))
        }
        (Method::Get, ["api", "cues"]) => {
            let file = query_value(query, "file").map(url_decode).ok_or((400, "file= is missing".to_string()))?;
            engine.cue_points(&file)
        }
        (Method::Post, ["api", "cues"]) => engine.set_cue_points(&parse::<Value>(body)?),
        (Method::Post, ["api", "cues", "import"]) => engine.import_cues(&parse::<Value>(body)?),
        (Method::Get, ["api", "waveform"]) => {
            let file = query_value(query, "file").map(url_decode).ok_or((400, "file= is missing".to_string()))?;
            let points = query_value(query, "points").and_then(|v| v.parse().ok()).unwrap_or(1000);
            let (seconds, peaks, rms) = crate::deck::waveform(&file, points).map_err(|e| (404, e))?;
            Ok(json!({"file": file, "seconds": (seconds * 1000.0).round() / 1000.0, "peaks": peaks, "rms": rms}))
        }
        (Method::Get, ["api", "songs"]) => {
            let file = query_value(query, "file").map(url_decode).ok_or((400, "file= is missing".to_string()))?;
            Ok(engine.song_rules(&file))
        }
        (Method::Post, ["api", "songs"]) => engine.set_song_rules(&parse::<Value>(body)?),
        (Method::Get, ["api", "moods"]) => Ok(engine.moods()),
        (Method::Get, ["api", "plans"]) => Ok(engine.plans()),
        (Method::Get, ["api", "plan"]) => engine.plan(hour_of(query)?),
        (Method::Post, ["api", "plan"]) => {
            let body: Value = parse(body)?;
            let hour = crate::plans::parse_hour(body["hour"].as_str().unwrap_or_default()).map_err(|e| (400, e))?;
            if let Some(index) = body.get("repick").filter(|v| !v.is_null()) {
                engine.repick_plan(hour, index.as_u64().ok_or((400, "repick is an item's index".to_string()))? as usize)
            } else if body["make"].as_bool().unwrap_or(false) {
                let replace = body["replace"].as_bool().unwrap_or(false);
                match body["hours"].as_u64() {
                    Some(count) => engine.make_plans(hour, count as u32, replace),
                    None => engine.make_plan(hour, replace),
                }
            } else {
                let items = serde_json::from_value(body["items"].clone()).map_err(|e| (400, format!("items: {e}")))?;
                engine.save_plan(hour, items)
            }
        }
        (Method::Delete, ["api", "plan"]) => engine.delete_plan(hour_of(query)?),
        (Method::Get, ["api", "library", "folders"]) => Ok(engine.library_folders()),
        (Method::Post, ["api", "library", "folders"]) => engine.set_library_folders(parse::<Folders>(body)?.folders),
        _ => Err((404, format!("no {} {}", method, path))),
    }
}

/// Decodes %XX and + in a query value.
fn url_decode(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'+' => out.push(b' '),
            b'%' if i + 2 < bytes.len() + 0 && i + 2 <= bytes.len() - 1 => {
                let hex = std::str::from_utf8(&bytes[i + 1..i + 3]).ok().and_then(|h| u8::from_str_radix(h, 16).ok());
                match hex {
                    Some(b) => {
                        out.push(b);
                        i += 2;
                    }
                    None => out.push(b'%'),
                }
            }
            b => out.push(b),
        }
        i += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

#[allow(dead_code)]
pub fn value_or_null(v: Option<Value>) -> Value {
    v.unwrap_or(Value::Null)
}
