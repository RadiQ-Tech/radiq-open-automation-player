//! Alerts sent directly, beside the webhook: e-mail (SMTP, sent by curl) and SMS (Africa's Talking,
//! or a gateway that takes the same request); and the stream listener, which plays the station's public
//! stream like a listener does (curl into Symphonia) and keeps when it was last heard loud.

use std::io::Write;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use symphonia::core::codecs::audio::AudioDecoderOptions;
use symphonia::core::errors::Error as SymError;
use symphonia::core::formats::probe::Hint;
use symphonia::core::formats::{FormatOptions, TrackType};
use symphonia::core::io::{MediaSourceStream, ReadOnlySource};
use symphonia::core::meta::MetadataOptions;

pub const MAX_RECIPIENTS: usize = 10;
const AFRICAS_TALKING: &str = "https://api.africastalking.com/version1/messaging";
const AFRICAS_TALKING_SANDBOX: &str = "https://api.sandbox.africastalking.com/version1/messaging";

fn default_smtp_port() -> u16 {
    587
}

fn default_security() -> String {
    "starttls".into()
}

/// E-mail through an SMTP server (e.g. smtp.gmail.com, port 587, with an app password).
#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Email {
    #[serde(default)]
    pub server: String,
    #[serde(default = "default_smtp_port")]
    pub port: u16,
    /// "starttls" (port 587), "ssl" (port 465) or "none" (a server on this PC or the station's network).
    #[serde(default = "default_security")]
    pub security: String,
    #[serde(default)]
    pub user: String,
    /// Kept in config.json; the API never gives it back (see `has_password`).
    #[serde(default)]
    pub password: String,
    /// The sender (the user when empty).
    #[serde(default)]
    pub from: String,
    #[serde(default)]
    pub to: Vec<String>,
}

/// SMS through Africa's Talking (the account's username and API key; "sandbox" for its sandbox).
#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Sms {
    #[serde(default)]
    pub username: String,
    /// Kept in config.json; the API never gives it back (see `has_api_key`).
    #[serde(default)]
    pub api_key: String,
    /// Phone numbers in the international form (+255...).
    #[serde(default)]
    pub to: Vec<String>,
    /// The sender name, when the account has one.
    #[serde(default)]
    pub sender_id: Option<String>,
    /// Another address taking the same request (Africa's Talking's, or its sandbox's, when empty).
    #[serde(default)]
    pub url: Option<String>,
}

fn clean_list(list: &[String]) -> Vec<String> {
    list.iter().map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect()
}

impl Email {
    pub fn is_set(&self) -> bool {
        !self.server.trim().is_empty() && !clean_list(&self.to).is_empty()
    }

    pub fn validate(&self) -> Result<(), String> {
        if self.server.trim().is_empty() && self.to.iter().all(|t| t.trim().is_empty()) {
            return Ok(()); // not used
        }
        let server = self.server.trim();
        if server.is_empty() || server.contains(['/', ' ', ':']) {
            return Err("email: the server is a name like smtp.gmail.com".into());
        }
        if self.port == 0 {
            return Err("email: the port is 1 to 65535".into());
        }
        if !["starttls", "ssl", "none"].contains(&self.security.as_str()) {
            return Err("email: security is starttls, ssl or none".into());
        }
        let to = clean_list(&self.to);
        if to.is_empty() || to.len() > MAX_RECIPIENTS {
            return Err(format!("email: 1 to {MAX_RECIPIENTS} addresses to send to"));
        }
        let from = self.sender();
        for address in to.iter().chain(std::iter::once(&from)) {
            if !looks_like_email(address) {
                return Err(format!("email: {address:?} is not an e-mail address"));
            }
        }
        Ok(())
    }

    fn sender(&self) -> String {
        let from = self.from.trim();
        if from.is_empty() { self.user.trim().to_string() } else { from.to_string() }
    }
}

fn looks_like_email(address: &str) -> bool {
    let Some((name, domain)) = address.split_once('@') else { return false };
    !name.is_empty() && domain.contains('.') && !address.contains([' ', '<', '>', '\r', '\n', ','])
}

impl Sms {
    pub fn is_set(&self) -> bool {
        !self.username.trim().is_empty() && !clean_list(&self.to).is_empty()
    }

    pub fn validate(&self) -> Result<(), String> {
        if self.username.trim().is_empty() && self.to.iter().all(|t| t.trim().is_empty()) {
            return Ok(());
        }
        if self.username.trim().is_empty() {
            return Err("sms: the account's username is needed".into());
        }
        let to = clean_list(&self.to);
        if to.is_empty() || to.len() > MAX_RECIPIENTS {
            return Err(format!("sms: 1 to {MAX_RECIPIENTS} phone numbers to send to"));
        }
        for number in &to {
            let digits = number.strip_prefix('+').unwrap_or("");
            if !(8..=15).contains(&digits.len()) || !digits.bytes().all(|b| b.is_ascii_digit()) {
                return Err(format!("sms: {number:?} is not a number like +255712345678"));
            }
        }
        if let Some(url) = self.url.as_deref().filter(|u| !u.trim().is_empty()) {
            if !(url.starts_with("http://") || url.starts_with("https://")) {
                return Err("sms: the address must start with http:// or https://".into());
            }
        }
        if self.sender_id.as_deref().is_some_and(|s| s.chars().count() > 11) {
            return Err("sms: the sender name is 11 letters at most".into());
        }
        Ok(())
    }

    fn address(&self) -> String {
        match self.url.as_deref().map(str::trim).filter(|u| !u.is_empty()) {
            Some(url) => url.to_string(),
            None if self.username.trim() == "sandbox" => AFRICAS_TALKING_SANDBOX.into(),
            None => AFRICAS_TALKING.into(),
        }
    }
}

fn curl() -> Command {
    let mut command = Command::new("curl");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000); // no console window
    }
    command
}

/// Runs curl, its stdin given; Ok with the HTTP/SMTP code it reports, or what went wrong.
fn run(mut command: Command, input: Option<&[u8]>) -> Result<String, String> {
    command.stdin(if input.is_some() { Stdio::piped() } else { Stdio::null() }).stdout(Stdio::piped()).stderr(Stdio::piped());
    let mut child = command.spawn().map_err(|e| format!("can't run curl: {e}"))?;
    if let (Some(data), Some(mut stdin)) = (input, child.stdin.take()) {
        let _ = stdin.write_all(data);
    }
    let out = child.wait_with_output().map_err(|e| format!("curl: {e}"))?;
    let code = String::from_utf8_lossy(&out.stdout).trim().to_string();
    if out.status.success() {
        Ok(code)
    } else {
        let error = String::from_utf8_lossy(&out.stderr).trim().trim_start_matches("curl: ").to_string();
        Err(if error.is_empty() { format!("failed ({code})") } else { error })
    }
}

fn header_text(text: &str) -> String {
    text.chars().map(|c| if c.is_control() { ' ' } else { c }).collect()
}

/// Sends `text` by e-mail; the subject is its first line.
pub fn send_email(email: &Email, subject: &str, text: &str) -> Result<(), String> {
    let to = clean_list(&email.to);
    let from = email.sender();
    let (scheme, port) = if email.security == "ssl" { ("smtps", email.port) } else { ("smtp", email.port) };
    let mut command = curl();
    command.args(["-s", "-S", "-m", "30", "--url", &format!("{scheme}://{}:{port}", email.server.trim()), "--mail-from", &from]);
    if email.security == "starttls" {
        command.arg("--ssl-reqd");
    }
    for address in &to {
        command.args(["--mail-rcpt", address]);
    }
    if !email.user.trim().is_empty() {
        command.args(["--user", &format!("{}:{}", email.user.trim(), email.password)]);
    }
    command.args(["-T", "-"]);
    let date = chrono::Local::now().to_rfc2822();
    let body = text.replace("\r\n", "\n").replace('\n', "\r\n");
    let message = format!(
        "From: RadiQ Player <{from}>\r\nTo: {}\r\nSubject: {}\r\nDate: {date}\r\nMIME-Version: 1.0\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{body}\r\n",
        to.join(", "),
        header_text(subject)
    );
    run(command, Some(message.as_bytes())).map(|_| ())
}

fn form_encode(text: &str) -> String {
    let mut out = String::new();
    for b in text.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => out.push(b as char),
            b' ' => out.push('+'),
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

/// Sends `text` by SMS (cut at 300 letters: two messages at most).
pub fn send_sms(sms: &Sms, text: &str) -> Result<(), String> {
    let message: String = text.chars().take(300).collect();
    let mut form = format!("username={}&to={}&message={}", form_encode(sms.username.trim()), form_encode(&clean_list(&sms.to).join(",")), form_encode(&message));
    if let Some(sender) = sms.sender_id.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
        form.push_str(&format!("&from={}", form_encode(sender)));
    }
    let mut command = curl();
    command.args(["-s", "-S", "-m", "20", "-o", if cfg!(windows) { "NUL" } else { "/dev/null" }, "-w", "%{http_code}", "-X", "POST"]);
    command.args(["-H", "Accept: application/json", "-H", "Content-Type: application/x-www-form-urlencoded"]);
    command.args(["-H", &format!("apiKey: {}", sms.api_key.trim()), "--data-binary", "@-", &sms.address()]);
    let code = run(command, Some(form.as_bytes()))?;
    if code.starts_with('2') {
        Ok(())
    } else if code == "401" {
        Err("the gateway refused the username or API key (401)".into())
    } else {
        Err(format!("the gateway answered {code}"))
    }
}

// --- the stream listener ---

/// What the listener found; read by the engine each tick.
pub struct Listening {
    started: Instant,
    /// It is getting audio from the stream.
    pub connected: AtomicBool,
    /// When it last heard the stream above the threshold, and last got audio (ms after `started`; 0 = never).
    last_loud: AtomicU64,
    last_audio: AtomicU64,
    /// The level heard lately (dBFS, f64 bits).
    level: AtomicU64,
    pub error: Mutex<Option<String>>,
    stop: AtomicBool,
}

impl Listening {
    fn ms(&self) -> u64 {
        self.started.elapsed().as_millis() as u64 + 1
    }

    /// How long ago it last heard the stream loud (None: never).
    pub fn since_loud(&self) -> Option<Duration> {
        let at = self.last_loud.load(Ordering::Relaxed);
        (at > 0).then(|| Duration::from_millis(self.ms().saturating_sub(at)))
    }

    pub fn level_db(&self) -> f64 {
        let fresh = self.ms().saturating_sub(self.last_audio.load(Ordering::Relaxed)) < 3000;
        if fresh { f64::from_bits(self.level.load(Ordering::Relaxed)) } else { -100.0 }
    }

    pub fn stop(&self) {
        self.stop.store(true, Ordering::Release);
    }
}

/// Starts listening to `url` (http/https) in a thread, reconnecting (after 1 s, then every 5 s), until stopped.
pub fn listen(url: String, threshold_db: f64, log: impl Fn(&str) + Send + 'static) -> Arc<Listening> {
    let shared = Arc::new(Listening {
        started: Instant::now(),
        connected: AtomicBool::new(false),
        last_loud: AtomicU64::new(0),
        last_audio: AtomicU64::new(0),
        level: AtomicU64::new((-100.0f64).to_bits()),
        error: Mutex::new(None),
        stop: AtomicBool::new(false),
    });
    let worker = shared.clone();
    let _ = std::thread::Builder::new().name("radiq-listen".into()).spawn(move || {
        let mut was_error = None::<String>;
        let mut failed = 0;
        while !worker.stop.load(Ordering::Acquire) {
            let heard_before = worker.last_audio.load(Ordering::Relaxed);
            let result = listen_once(&url, threshold_db, &worker);
            // it played: try again at once (a server restarting); then every 5 s
            failed = if worker.last_audio.load(Ordering::Relaxed) != heard_before { 0 } else { failed + 1 };
            worker.connected.store(false, Ordering::Release);
            if worker.stop.load(Ordering::Acquire) {
                break;
            }
            let error = result.err().unwrap_or_else(|| "the stream ended".into());
            if was_error.as_ref() != Some(&error) {
                log(&format!("listening to the stream: {error}"));
                was_error = Some(error.clone());
            }
            *worker.error.lock().unwrap() = Some(error);
            for _ in 0..if failed == 0 { 10 } else { 50 } {
                if worker.stop.load(Ordering::Acquire) {
                    break;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
        }
    });
    shared
}

/// Kills curl when dropped (the stream is endless).
struct Download(std::process::Child);

impl Drop for Download {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn listen_once(url: &str, threshold_db: f64, shared: &Listening) -> Result<(), String> {
    let mut command = curl();
    // no data for 10 s ends it (a stream that stalls); ICY answers (Shoutcast v1) are taken as HTTP/0.9
    command.args(["-s", "-S", "-N", "-L", "--connect-timeout", "10", "--speed-time", "10", "--speed-limit", "1", "--http0.9", "-f", url]);
    command.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
    let mut child = command.spawn().map_err(|e| format!("can't run curl: {e}"))?;
    let stdout = child.stdout.take().ok_or("no output from curl")?;
    let stderr = child.stderr.take();
    let download = Download(child);
    let mss = MediaSourceStream::new(Box::new(ReadOnlySource::new(stdout)), Default::default());
    let probed = symphonia::default::get_probe().probe(&Hint::new(), mss, FormatOptions::default(), MetadataOptions::default());
    let mut format = match probed {
        Ok(format) => format,
        Err(e) => {
            drop(download);
            let mut why = String::new();
            if let Some(mut err) = stderr {
                let _ = std::io::Read::read_to_string(&mut err, &mut why);
            }
            let why = why.trim().trim_start_matches("curl: ").to_string();
            return Err(if why.is_empty() { format!("not audio ({e})") } else { why });
        }
    };
    let (track_id, params) = {
        let track = format.default_track(TrackType::Audio).ok_or("no audio in the stream")?;
        let params = track.codec_params.as_ref().and_then(|p| p.audio()).ok_or("no audio in the stream")?;
        (track.id, params.clone())
    };
    let mut decoder = symphonia::default::get_codecs()
        .make_audio_decoder(&params, &AudioDecoderOptions::default())
        .map_err(|e| format!("can't decode the stream: {e}"))?;
    let threshold = 10f32.powf(threshold_db as f32 / 20.0);
    let mut samples: Vec<f32> = Vec::new();
    let mut peak = 0.0f32;
    let mut peak_since = Instant::now();
    while !shared.stop.load(Ordering::Acquire) {
        let packet = match format.next_packet() {
            Ok(Some(packet)) => packet,
            Ok(None) => return Err("the stream ended".into()),
            Err(SymError::IoError(e)) => return Err(format!("the stream ended ({e})")),
            Err(e) => return Err(format!("the stream can't be read: {e}")),
        };
        if packet.track_id != track_id {
            continue;
        }
        let buf = match decoder.decode(&packet) {
            Ok(buf) => buf,
            Err(SymError::DecodeError(_)) => continue,
            Err(e) => return Err(format!("can't decode the stream: {e}")),
        };
        samples.resize(buf.samples_interleaved(), 0.0);
        buf.copy_to_slice_interleaved(&mut samples);
        let loudest = samples.iter().map(|s| s.abs()).filter(|p| p.is_finite() && *p <= 4.0).fold(0.0f32, f32::max);
        let now = shared.ms();
        if !shared.connected.swap(true, Ordering::AcqRel) {
            *shared.error.lock().unwrap() = None;
        }
        shared.last_audio.store(now, Ordering::Relaxed);
        if loudest > threshold {
            shared.last_loud.store(now, Ordering::Relaxed);
        }
        peak = peak.max(loudest);
        if peak_since.elapsed() >= Duration::from_millis(500) {
            let db = (20.0 * peak.max(1e-5).log10() as f64 * 10.0).round() / 10.0;
            shared.level.store(db.max(-100.0).to_bits(), Ordering::Relaxed);
            peak = 0.0;
            peak_since = Instant::now();
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn checks() {
        assert!(Email::default().validate().is_ok());
        let mut e = Email { server: "smtp.gmail.com".into(), port: 587, security: "starttls".into(), user: "a@b.co".into(), to: vec!["x@y.tz".into()], ..Default::default() };
        assert!(e.validate().is_ok() && e.is_set());
        e.security = "tls".into();
        assert!(e.validate().is_err());
        e.security = "ssl".into();
        e.to = vec!["nobody".into()];
        assert!(e.validate().is_err());
        e.to = vec!["x@y.tz".into()];
        e.user = "user".into();
        assert!(e.validate().is_err(), "no sender address");
        e.from = "radio@y.tz".into();
        assert!(e.validate().is_ok());
        e.server = "smtp://x".into();
        assert!(e.validate().is_err());

        assert!(Sms::default().validate().is_ok());
        let mut s = Sms { username: "sandbox".into(), to: vec!["+255712345678".into(), " ".into()], ..Default::default() };
        assert!(s.validate().is_ok() && s.address() == AFRICAS_TALKING_SANDBOX);
        s.to = vec!["0712345678".into()];
        assert!(s.validate().is_err());
        s.to = vec!["+255712345678".into()];
        s.username = "radiq".into();
        assert_eq!(s.address(), AFRICAS_TALKING);
        s.sender_id = Some("A name too long".into());
        assert!(s.validate().is_err());
        assert_eq!(form_encode("a b&c=+"), "a+b%26c%3D%2B");
    }
}
