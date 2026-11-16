//! Streaming: the station sent to an Icecast or Shoutcast server as MP3 or Ogg Vorbis, with the song
//! titles.
//!
//! The mixer copies the program (before the volume, so the PC's volume doesn't change the stream)
//! into a ring (`Cmd::Tap`); this thread encodes it (LAME, or libvorbis) and sends it. An Ogg stream
//! gets a new title by starting a new Ogg stream with it (a "chained" stream, as Icecast and
//! players expect). When the program stops
//! coming (the sound card is gone) it sends silence, so listeners stay connected. A lost connection
//! is tried again every 5 s.

use std::io::{BufRead, BufReader, Read, Write};
#[cfg(test)]
mod listener_pages {
    #[test]
    fn status_pages() {
        let html = "<h3>Mount Point /other</h3><td>Current Listeners:</td><td>9</td>\
                    <h3>Mount Point /stream</h3><table><tr><td>Bitrate:</td><td>128</td></tr>\
                    <tr><td>Current Listeners:</td><td class=\"streamdata\">3</td></tr>\
                    <tr><td>Peak Listeners:</td><td class=\"streamdata\">7</td></tr></table>";
        assert_eq!(super::parse_icecast_html(html, "/stream"), Some((3, Some(7))));
        assert_eq!(super::parse_icecast_html(html, "/other"), Some((9, None)));
        assert_eq!(super::parse_icecast_html(html, "/live"), None);
        let one = r#"{"icestats":{"source":{"listenurl":"http://x:8000/stream","listeners":4,"listener_peak":6}}}"#;
        assert_eq!(super::parse_icecast_json(one, "/stream"), Some((4, Some(6))));
        let many = r#"{"icestats":{"source":[{"listenurl":"http://x/a","listeners":1},{"listenurl":"http://x/live","listeners":"2"}]}}"#;
        assert_eq!(super::parse_icecast_json(many, "/live"), Some((2, None)));
        assert_eq!(super::parse_seven("<html><body>5,1,12,100,4,128,Song</body></html>"), Some((5, Some(12))));
    }
}
use std::net::{TcpStream, ToSocketAddrs};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

use crate::audio::CHANNELS;

fn default_port() -> u16 {
    8000
}
fn default_mount() -> String {
    "/live".into()
}
fn default_user() -> String {
    "source".into()
}
fn default_bitrate() -> u32 {
    128
}
fn default_kind() -> String {
    "icecast".into()
}
fn default_format() -> String {
    "mp3".into()
}
fn default_stream_id() -> u32 {
    1
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct StreamConfig {
    #[serde(default)]
    pub enabled: bool,
    /// "icecast" or "shoutcast" (the v1 protocol, which Shoutcast 2 servers accept too).
    #[serde(default = "default_kind")]
    pub kind: String,
    /// "mp3" or "ogg" (Ogg Vorbis; Icecast only).
    #[serde(default = "default_format")]
    pub format: String,
    /// Shoutcast 2 only: which of the server's streams (1 = the first, as v1 servers have).
    #[serde(default = "default_stream_id")]
    pub stream_id: u32,
    #[serde(default)]
    pub host: String,
    #[serde(default = "default_port")]
    pub port: u16,
    /// Icecast only.
    #[serde(default = "default_mount")]
    pub mount: String,
    /// Icecast only.
    #[serde(default = "default_user")]
    pub user: String,
    #[serde(default)]
    pub password: String,
    /// kbps: 64 to 320.
    #[serde(default = "default_bitrate")]
    pub bitrate: u32,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub genre: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub url: String,
    /// List the stream in the server's public directory.
    #[serde(default)]
    pub public: bool,
}

impl StreamConfig {
    /// Where it streams to, for the log and the status.
    pub fn server(&self) -> String {
        match self.kind.as_str() {
            "icecast" => format!("{}:{}{}", self.host, self.port, self.mount),
            _ if self.stream_id > 1 => format!("{}:{} #{}", self.host, self.port, self.stream_id),
            _ => format!("{}:{}", self.host, self.port),
        }
    }

    /// Shoutcast's source password: Shoutcast 2 takes "password:#2" for its second stream.
    fn source_password(&self) -> String {
        if self.stream_id > 1 { format!("{}:#{}", self.password, self.stream_id) } else { self.password.clone() }
    }

    fn content_type(&self) -> &'static str {
        if self.format == "ogg" { "audio/ogg" } else { "audio/mpeg" }
    }
}

impl Default for StreamConfig {
    fn default() -> Self {
        serde_json::from_str("{}").expect("defaults")
    }
}

impl StreamConfig {
    pub fn validate(&self) -> Result<(), String> {
        if !matches!(self.kind.as_str(), "icecast" | "shoutcast") {
            return Err("kind is icecast or shoutcast".into());
        }
        if !matches!(self.format.as_str(), "mp3" | "ogg") {
            return Err("format is mp3 or ogg".into());
        }
        if self.format == "ogg" && self.kind == "shoutcast" {
            return Err("Shoutcast takes MP3, not Ogg: use mp3, or an Icecast server".into());
        }
        if !(1..=999).contains(&self.stream_id) {
            return Err("stream_id is 1 to 999".into());
        }
        if bitrate(self.bitrate).is_none() {
            return Err("bitrate is 64, 96, 112, 128, 160, 192, 224, 256 or 320".into());
        }
        if self.enabled && self.host.trim().is_empty() {
            return Err("host is missing".into());
        }
        if self.kind == "icecast" && !self.mount.starts_with('/') {
            return Err("the mount starts with /".into());
        }
        Ok(())
    }
}

fn bitrate(kbps: u32) -> Option<mp3lame_encoder::Bitrate> {
    use mp3lame_encoder::Bitrate::*;
    Some(match kbps {
        64 => Kbps64,
        96 => Kbps96,
        112 => Kbps112,
        128 => Kbps128,
        160 => Kbps160,
        192 => Kbps192,
        224 => Kbps224,
        256 => Kbps256,
        320 => Kbps320,
        _ => return None,
    })
}

/// What the engine and the streaming thread share.
#[derive(Default)]
pub struct StreamShared {
    pub connected: AtomicBool,
    pub bytes: AtomicU64,
    pub error: Mutex<Option<String>>,
    /// When it connected (local time).
    pub since: Mutex<Option<String>>,
    /// The title to send to the server, when it changed.
    title: Mutex<Option<String>>,
    stop: AtomicBool,
    /// Listeners on the server now and its peak (read from its status page every 30 s while connected;
    /// None when it hasn't told).
    pub listeners: Mutex<Option<(u32, Option<u32>)>>,
    /// Which start the listener counter belongs to (a restart ends the old one).
    run: AtomicU64,
}

impl StreamShared {
    pub fn set_title(&self, title: &str) {
        *self.title.lock().unwrap() = Some(title.to_string());
    }

    fn fail(&self, error: String) {
        self.connected.store(false, Ordering::Release);
        *self.error.lock().unwrap() = Some(error);
    }
}

/// The streaming thread; dropping it (or `stop`) ends it.
pub struct Streamer {
    shared: Arc<StreamShared>,
    thread: Option<std::thread::JoinHandle<()>>,
    counter: Option<std::thread::JoinHandle<()>>,
}

impl Streamer {
    pub fn stop(mut self) {
        self.end();
    }

    fn end(&mut self) {
        self.shared.stop.store(true, Ordering::Release);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
        if let Some(thread) = self.counter.take() {
            let _ = thread.join();
        }
        self.shared.connected.store(false, Ordering::Release);
        *self.shared.listeners.lock().unwrap() = None;
    }
}

impl Drop for Streamer {
    fn drop(&mut self) {
        self.end();
    }
}

pub fn start(config: StreamConfig, rate: u32, ring: rtrb::Consumer<f32>, shared: Arc<StreamShared>, log: impl Fn(&str) + Send + 'static) -> Streamer {
    shared.stop.store(false, Ordering::Release);
    *shared.error.lock().unwrap() = None;
    *shared.listeners.lock().unwrap() = None;
    let this_run = shared.run.fetch_add(1, Ordering::AcqRel) + 1;
    let (counted, counting) = (shared.clone(), config.clone());
    let counter = std::thread::Builder::new().name("radiq-listeners".into()).spawn(move || count_listeners(&counting, &counted, this_run)).ok();
    let worker = shared.clone();
    let thread = std::thread::Builder::new().name("radiq-stream".into()).spawn(move || run(config, rate, ring, worker, log)).ok();
    Streamer { shared, thread, counter }
}

/// How often the listeners are read from the server's status page.
const LISTENERS_EVERY: Duration = Duration::from_secs(30);

/// Reads the server's listeners while connected (soon after connecting, then every 30 s).
fn count_listeners(config: &StreamConfig, shared: &StreamShared, this_run: u64) {
    let alive = || !shared.stop.load(Ordering::Acquire) && shared.run.load(Ordering::Acquire) == this_run;
    let mut next = Instant::now();
    let mut was_connected = false;
    while alive() {
        let connected = shared.connected.load(Ordering::Acquire);
        if connected && !was_connected {
            next = Instant::now() + Duration::from_secs(2); // the mount is listed a moment after connecting
        }
        was_connected = connected;
        if connected && Instant::now() >= next {
            next = Instant::now() + LISTENERS_EVERY;
            let counted = listeners(config).ok();
            if alive() {
                *shared.listeners.lock().unwrap() = counted;
            }
        } else if !connected {
            *shared.listeners.lock().unwrap() = None;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
}

/// A page of the server (its status pages): the body when it answers 200.
fn http_get(host: &str, port: u16, path: &str) -> Result<String, String> {
    let mut socket = open(host, port)?;
    let request = format!("GET {path} HTTP/1.0\r\nHost: {host}:{port}\r\nUser-Agent: Mozilla/5.0 (RadiQ Player)\r\nConnection: close\r\n\r\n");
    socket.write_all(request.as_bytes()).map_err(|e| e.to_string())?;
    let mut data = Vec::new();
    let _ = socket.take(2_000_000).read_to_end(&mut data);
    let text = String::from_utf8_lossy(&data).to_string();
    let (head, body) = text.split_once("\r\n\r\n").unwrap_or((text.as_str(), ""));
    let status = head.lines().next().unwrap_or("");
    if status.contains(" 200") {
        Ok(body.to_string())
    } else {
        Err(format!("{path}: {}", status.trim()))
    }
}

/// The listeners on the stream's mount (Icecast) or stream ID (Shoutcast) now, and the peak if told.
pub fn listeners(config: &StreamConfig) -> Result<(u32, Option<u32>), String> {
    let (host, port) = (config.host.trim(), config.port);
    if config.kind == "shoutcast" {
        let sid = config.stream_id.max(1);
        // Shoutcast 2: /stats as JSON; Shoutcast 1: /7.html "current,status,peak,max,unique,bitrate,title"
        if let Ok(body) = http_get(host, port, &format!("/stats?sid={sid}&json=1")) {
            if let Ok(value) = serde_json::from_str::<serde_json::Value>(&body) {
                if let Some(now) = value["currentlisteners"].as_u64() {
                    return Ok((now as u32, value["peaklisteners"].as_u64().map(|p| p as u32)));
                }
            }
        }
        let body = http_get(host, port, &format!("/7.html?sid={sid}"))?;
        return parse_seven(&body).ok_or_else(|| "no listeners in /7.html".into());
    }
    // Icecast 2.4: status-json.xsl; older or without it: the status page's HTML
    if let Ok(body) = http_get(host, port, "/status-json.xsl") {
        if let Some(found) = parse_icecast_json(&body, &config.mount) {
            return Ok(found);
        }
    }
    let body = http_get(host, port, "/status.xsl")?;
    parse_icecast_html(&body, &config.mount).ok_or_else(|| format!("{} isn't on the server's status page", config.mount))
}

fn parse_seven(body: &str) -> Option<(u32, Option<u32>)> {
    let text = body.split("<body>").nth(1).unwrap_or(body).split("</body>").next().unwrap_or("");
    let fields: Vec<&str> = text.trim().split(',').collect();
    Some((fields.first()?.trim().parse().ok()?, fields.get(2).and_then(|p| p.trim().parse().ok())))
}

fn parse_icecast_json(body: &str, mount: &str) -> Option<(u32, Option<u32>)> {
    let value: serde_json::Value = serde_json::from_str(body).ok()?;
    let sources = &value["icestats"]["source"];
    let list: Vec<&serde_json::Value> = match sources {
        serde_json::Value::Array(items) => items.iter().collect(),
        serde_json::Value::Object(_) => vec![sources],
        _ => Vec::new(),
    };
    let source = list.into_iter().find(|s| s["listenurl"].as_str().is_some_and(|u| u.ends_with(mount)))?;
    let number = |v: &serde_json::Value| v.as_u64().or_else(|| v.as_str().and_then(|s| s.parse().ok())).map(|n| n as u32);
    Some((number(&source["listeners"])?, number(&source["listener_peak"])))
}

/// Icecast's status.xsl: the mount's block ("Mount Point /stream" up to the next one) has "Current
/// Listeners:" and "Peak Listeners:" with their numbers.
fn parse_icecast_html(body: &str, mount: &str) -> Option<(u32, Option<u32>)> {
    let mut text = String::new();
    let mut in_tag = false;
    for c in body.chars() {
        match c {
            '<' => {
                in_tag = true;
                text.push(' ');
            }
            '>' => in_tag = false,
            _ if !in_tag => text.push(c),
            _ => {}
        }
    }
    let words: Vec<&str> = text.split_whitespace().collect();
    let start = words.windows(3).position(|w| w[0] == "Mount" && w[1] == "Point" && w[2] == mount)?;
    let block = &words[start + 3..];
    let end = block.windows(2).position(|w| w[0] == "Mount" && w[1] == "Point").unwrap_or(block.len());
    let block = &block[..end];
    let after = |label: &str| block.windows(3).find(|w| w[0] == label && w[1] == "Listeners:").and_then(|w| w[2].parse::<u32>().ok());
    Some((after("Current")?, after("Peak")))
}

fn run(config: StreamConfig, rate: u32, mut ring: rtrb::Consumer<f32>, shared: Arc<StreamShared>, log: impl Fn(&str)) {
    let mut last_error = String::new();
    while !shared.stop.load(Ordering::Acquire) {
        match connect(&config, rate) {
            Ok(socket) => {
                last_error.clear();
                *shared.error.lock().unwrap() = None;
                *shared.since.lock().unwrap() = Some(chrono::Local::now().format("%Y-%m-%dT%H:%M:%S").to_string());
                shared.connected.store(true, Ordering::Release);
                log(&format!("stream: connected to {} ({})", config.server(), config.format));
                if shared.title.lock().unwrap().is_none() {
                    *shared.title.lock().unwrap() = Some(config.name.clone()).filter(|n| !n.is_empty());
                }
                let error = send(&config, rate, socket, &mut ring, &shared);
                if shared.stop.load(Ordering::Acquire) {
                    break;
                }
                log(&format!("stream: {error}; trying again in 5 s"));
                shared.fail(error);
            }
            Err(error) => {
                if error != last_error {
                    log(&format!("stream: {error}; trying again every 5 s"));
                    last_error = error.clone();
                }
                shared.fail(error);
            }
        }
        // wait 5 s, throwing away the program meanwhile (it can't be sent)
        for _ in 0..50 {
            if shared.stop.load(Ordering::Acquire) {
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
            while ring.pop().is_ok() {}
        }
    }
}

fn base64(data: &[u8]) -> String {
    const ABC: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::new();
    for chunk in data.chunks(3) {
        let b = [chunk[0], *chunk.get(1).unwrap_or(&0), *chunk.get(2).unwrap_or(&0)];
        let n = (b[0] as u32) << 16 | (b[1] as u32) << 8 | b[2] as u32;
        for i in 0..4 {
            if i <= chunk.len() {
                out.push(ABC[(n >> (18 - 6 * i) & 63) as usize] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
}

fn url_encode(text: &str) -> String {
    text.bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => (b as char).to_string(),
            _ => format!("%{b:02X}"),
        })
        .collect()
}

fn open(host: &str, port: u16) -> Result<TcpStream, String> {
    let address = (host, port).to_socket_addrs().map_err(|e| format!("{host}: {e}"))?.next().ok_or(format!("{host}: no address"))?;
    let socket = TcpStream::connect_timeout(&address, Duration::from_secs(5)).map_err(|e| format!("can't reach {host}:{port}: {e}"))?;
    socket.set_read_timeout(Some(Duration::from_secs(5))).ok();
    socket.set_write_timeout(Some(Duration::from_secs(10))).ok();
    socket.set_nodelay(true).ok();
    Ok(socket)
}

/// Reads the server's answer up to the empty line.
fn read_answer(socket: &TcpStream) -> Result<String, String> {
    let mut reader = BufReader::new(socket);
    let mut answer = String::new();
    loop {
        let mut line = String::new();
        let n = reader.read_line(&mut line).map_err(|e| format!("no answer from the server: {e}"))?;
        if n == 0 || line.trim().is_empty() {
            break;
        }
        answer.push_str(&line);
        if answer.len() > 8192 {
            break;
        }
    }
    Ok(answer)
}

fn connect(config: &StreamConfig, rate: u32) -> Result<TcpStream, String> {
    let agent = format!("RadiQ Player/{}", env!("CARGO_PKG_VERSION"));
    if config.kind == "shoutcast" {
        // Shoutcast v1: the password on the port after the listeners' one, then the stream's headers
        let mut socket = open(&config.host, config.port + 1)?;
        socket.write_all(format!("{}\r\n", config.source_password()).as_bytes()).map_err(|e| e.to_string())?;
        let mut first = [0u8; 64];
        let n = socket.read(&mut first).map_err(|e| format!("no answer from the server: {e}"))?;
        let answer = String::from_utf8_lossy(&first[..n]).to_string();
        if !answer.starts_with("OK") {
            return Err(format!("the server refused: {}", answer.lines().next().unwrap_or("").trim()));
        }
        let headers = format!(
            "icy-name:{}\r\nicy-genre:{}\r\nicy-url:{}\r\nicy-pub:{}\r\nicy-br:{}\r\ncontent-type:{}\r\n\r\n",
            config.name, config.genre, config.url, config.public as u8, config.bitrate, config.content_type()
        );
        socket.write_all(headers.as_bytes()).map_err(|e| e.to_string())?;
        return Ok(socket);
    }
    let mut socket = open(&config.host, config.port)?;
    let auth = base64(format!("{}:{}", config.user, config.password).as_bytes());
    let request = format!(
        "SOURCE {} HTTP/1.0\r\nHost: {}:{}\r\nAuthorization: Basic {auth}\r\nUser-Agent: {agent}\r\nContent-Type: {}\r\n\
         Ice-Name: {}\r\nIce-Description: {}\r\nIce-Genre: {}\r\nIce-Url: {}\r\nIce-Public: {}\r\nIce-Bitrate: {}\r\n\
         Ice-Audio-Info: ice-bitrate={};ice-channels=2;ice-samplerate={rate}\r\n\r\n",
        config.mount, config.host, config.port, config.content_type(), config.name, config.description, config.genre, config.url, config.public as u8, config.bitrate, config.bitrate
    );
    socket.write_all(request.as_bytes()).map_err(|e| e.to_string())?;
    let answer = read_answer(&socket)?;
    let status = answer.lines().next().unwrap_or("").trim().to_string();
    if !status.contains(" 200") {
        return Err(format!("the server refused: {}", if status.is_empty() { "no answer".into() } else { status }));
    }
    Ok(socket)
}

/// Tells the server the title on air (a separate request, as Icecast and Shoutcast want it).
fn send_title(config: &StreamConfig, title: &str) -> Result<(), String> {
    let mut socket = open(&config.host, config.port)?;
    let request = if config.kind == "shoutcast" {
        let sid = if config.stream_id > 1 { format!("sid={}&", config.stream_id) } else { String::new() };
        format!("GET /admin.cgi?{sid}pass={}&mode=updinfo&song={} HTTP/1.0\r\nUser-Agent: Mozilla/5.0 (RadiQ Player)\r\n\r\n", url_encode(&config.password), url_encode(title))
    } else {
        let auth = base64(format!("{}:{}", config.user, config.password).as_bytes());
        format!(
            "GET /admin/metadata?mount={}&mode=updinfo&song={} HTTP/1.0\r\nHost: {}:{}\r\nAuthorization: Basic {auth}\r\nUser-Agent: RadiQ Player\r\n\r\n",
            url_encode(&config.mount), url_encode(title), config.host, config.port
        )
    };
    socket.write_all(request.as_bytes()).map_err(|e| e.to_string())?;
    let answer = read_answer(&socket)?;
    let status = answer.lines().next().unwrap_or("").to_string();
    if status.contains(" 200") { Ok(()) } else { Err(format!("title not taken: {}", status.trim())) }
}

/// Where libvorbis writes its pages; the streaming thread takes them from here.
#[derive(Clone, Default)]
struct Pages(std::rc::Rc<std::cell::RefCell<Vec<u8>>>);

impl Write for Pages {
    fn write(&mut self, data: &[u8]) -> std::io::Result<usize> {
        self.0.borrow_mut().extend_from_slice(data);
        Ok(data.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

enum Encoder {
    Mp3 { lame: mp3lame_encoder::Encoder, pcm: Vec<i16> },
    Ogg { vorbis: Option<vorbis_rs::VorbisEncoder<Pages>>, pages: Pages, rate: u32, kbps: u32, serial: i32, planar: [Vec<f32>; 2] },
}

impl Encoder {
    fn new(config: &StreamConfig, rate: u32, title: Option<&str>) -> Result<Encoder, String> {
        if config.format == "ogg" {
            let serial = (std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.subsec_nanos()).unwrap_or(1) & 0x7fff_ffff) as i32;
            let mut encoder = Encoder::Ogg { vorbis: None, pages: Pages::default(), rate, kbps: config.bitrate, serial, planar: [Vec::new(), Vec::new()] };
            encoder.chain(title)?;
            return Ok(encoder);
        }
        let lame = mp3lame_encoder::Builder::new().ok_or("LAME didn't start".to_string()).and_then(|mut b| {
            b.set_num_channels(2).map_err(|e| format!("{e:?}"))?;
            b.set_sample_rate(rate).map_err(|e| format!("{e:?}"))?;
            b.set_brate(bitrate(config.bitrate).unwrap_or(mp3lame_encoder::Bitrate::Kbps128)).map_err(|e| format!("{e:?}"))?;
            b.set_quality(mp3lame_encoder::Quality::Good).map_err(|e| format!("{e:?}"))?;
            b.build().map_err(|e| format!("{e:?}"))
        });
        Ok(Encoder::Mp3 { lame: lame.map_err(|e| format!("the MP3 encoder: {e}"))?, pcm: Vec::new() })
    }

    /// Ogg: ends the Ogg stream (if one is going) and starts the next with this title.
    fn chain(&mut self, title: Option<&str>) -> Result<(), String> {
        let Encoder::Ogg { vorbis, pages, rate, kbps, serial, .. } = self else { return Ok(()) };
        if let Some(old) = vorbis.take() {
            old.finish().map_err(|e| format!("the Ogg encoder: {e}"))?;
        }
        *serial = serial.wrapping_add(1) & 0x7fff_ffff;
        let mut builder = vorbis_rs::VorbisEncoderBuilder::new_with_serial(
            std::num::NonZeroU32::new(*rate).ok_or("no rate")?,
            std::num::NonZeroU8::new(2).expect("2"),
            pages.clone(),
            *serial,
        );
        builder.bitrate_management_strategy(vorbis_rs::VorbisBitrateManagementStrategy::Abr {
            average_bitrate: std::num::NonZeroU32::new(*kbps * 1000).expect("bitrate"),
        });
        builder.comment_tag("ENCODER", format!("RadiQ Player {}", env!("CARGO_PKG_VERSION"))).map_err(|e| format!("the Ogg encoder: {e}"))?;
        if let Some(title) = title.filter(|t| !t.is_empty()) {
            builder.comment_tag("TITLE", title.to_string()).map_err(|e| format!("the Ogg encoder: {e}"))?;
        }
        *vorbis = Some(builder.build().map_err(|e| format!("the Ogg encoder: {e}"))?);
        Ok(())
    }

    /// Encodes interleaved stereo; what is ready to send is added to `out`.
    fn encode(&mut self, samples: &[f32], out: &mut Vec<u8>) -> Result<(), String> {
        match self {
            Encoder::Mp3 { lame, pcm } => {
                pcm.clear();
                pcm.extend(samples.iter().map(|s| (s.clamp(-1.0, 1.0) * 32767.0) as i16));
                out.reserve(mp3lame_encoder::max_required_buffer_size(pcm.len() / CHANNELS));
                lame.encode_to_vec(mp3lame_encoder::InterleavedPcm(&pcm[..]), out).map(|_| ()).map_err(|e| format!("the MP3 encoder: {e:?}"))
            }
            Encoder::Ogg { vorbis, pages, planar, .. } => {
                let [left, right] = planar;
                left.clear();
                right.clear();
                for frame in samples.chunks_exact(CHANNELS) {
                    left.push(frame[0].clamp(-1.0, 1.0));
                    right.push(frame[1].clamp(-1.0, 1.0));
                }
                // blocks of at most 4096 frames (libvorbis slows down with big ones)
                if let Some(vorbis) = vorbis.as_mut() {
                    for (l, r) in left.chunks(4096).zip(right.chunks(4096)) {
                        vorbis.encode_audio_block([l, r]).map_err(|e| format!("the Ogg encoder: {e}"))?;
                    }
                }
                out.append(&mut *pages.0.borrow_mut());
                Ok(())
            }
        }
    }

    /// Ogg carries the title in the stream; MP3 servers are sent it apart.
    fn in_stream_titles(&self) -> bool {
        matches!(self, Encoder::Ogg { .. })
    }
}

/// Encodes and sends until the connection fails (the reason) or the stream is stopped.
fn send(config: &StreamConfig, rate: u32, mut socket: TcpStream, ring: &mut rtrb::Consumer<f32>, shared: &StreamShared) -> String {
    // an Ogg stream starts with the title on air in its first header
    let first_title = if config.format == "ogg" { shared.title.lock().unwrap().take() } else { None };
    let mut encoder = match Encoder::new(config, rate, first_title.as_deref()) {
        Ok(e) => e,
        Err(e) => return e,
    };
    // all that is waiting (up to 1 s), so a late wake-up (macOS stretches sleeps to save power) catches up
    let most = rate as usize * CHANNELS;
    let mut pcm: Vec<f32> = Vec::with_capacity(most);
    let mut mp3: Vec<u8> = Vec::with_capacity(mp3lame_encoder::max_required_buffer_size(most));
    let mut starved_since: Option<Instant> = None;
    let mut last_sound = Instant::now();
    while !shared.stop.load(Ordering::Acquire) {
        std::thread::sleep(Duration::from_millis(20));
        pcm.clear();
        while pcm.len() < most {
            match ring.pop() {
                Ok(s) => pcm.push(s),
                Err(_) => break,
            }
        }
        if pcm.len() >= CHANNELS {
            starved_since = None;
            last_sound = Instant::now();
        } else {
            // no program coming (the sound card is gone): silence, at real time
            let since = *starved_since.get_or_insert_with(Instant::now);
            if since.elapsed() >= Duration::from_millis(300) {
                let frames = (last_sound.elapsed().as_secs_f64() * rate as f64) as usize;
                pcm.resize(frames.min(rate as usize) * CHANNELS, 0.0);
                last_sound = Instant::now();
            }
        }
        pcm.truncate(pcm.len() / CHANNELS * CHANNELS);
        let title = shared.title.lock().unwrap().take();
        if let (Some(title), true) = (title.as_ref(), encoder.in_stream_titles()) {
            if let Err(e) = encoder.chain(Some(title)) {
                return e;
            }
        }
        mp3.clear();
        if !pcm.is_empty() {
            if let Err(e) = encoder.encode(&pcm, &mut mp3) {
                return e;
            }
        }
        {
            if !mp3.is_empty() {
                if let Err(e) = socket.write_all(&mp3) {
                    return format!("the connection was lost: {e}");
                }
                shared.bytes.fetch_add(mp3.len() as u64, Ordering::Relaxed);
            }
        }
        if let (Some(title), false) = (title, encoder.in_stream_titles()) {
            if let Err(e) = send_title(config, &title) {
                *shared.error.lock().unwrap() = Some(e);
            }
        }
    }
    let _ = socket.shutdown(std::net::Shutdown::Both);
    "stopped".into()
}

#[cfg(test)]
mod tests {
    #[test]
    fn base64() {
        assert_eq!(super::base64(b"source:hackme"), "c291cmNlOmhhY2ttZQ==");
        assert_eq!(super::base64(b"ab"), "YWI=");
        assert_eq!(super::base64(b"abc"), "YWJj");
    }
}

