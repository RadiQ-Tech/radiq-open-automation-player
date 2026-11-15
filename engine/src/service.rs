//! Running the engine unattended: a watchdog that restarts it (`--supervise`), and starting that
//! watchdog when the user logs in (`service install`).
//!
//! The watchdog runs the engine as its child with the same arguments. It restarts it when it exits
//! (a crash) or stops answering its API for 30 s, waiting longer after each quick failure. An engine
//! that quits on purpose (exit code 0, POST /api/quit) ends the watchdog too. So does finding that
//! another engine already has the data folder or the API's address: one engine per folder and port.

use std::io::{Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::process::{Child, Command};
use std::time::{Duration, Instant};

use chrono::Local;

use crate::config::Config;

/// The engine exits with this when another engine already uses its data folder.
pub const EXIT_ALREADY_RUNNING: i32 = 5;
/// The engine exits with this when it can't open its API (e.g. another engine has the port).
pub const EXIT_NO_API: i32 = 3;
const CHECK_EVERY: Duration = Duration::from_secs(5);
/// No answer for this long: the engine is hung and is restarted.
const HUNG_AFTER: Duration = Duration::from_secs(30);
/// A new engine gets this long to open its sound card and API before it is checked.
const START_GRACE: Duration = Duration::from_secs(15);
/// An engine that ran this long was fine: the next restart waits only a second again.
const RAN_WELL: Duration = Duration::from_secs(60);
const MAX_WAIT: Duration = Duration::from_secs(30);
/// Name of the start-at-logon entry: a development build (crate::config::development_build) has its own,
/// so it never replaces the installed player's.
fn entry() -> &'static str {
    if crate::config::development_build() { "RadiQ Player Engine (development)" } else { "RadiQ Player Engine" }
}

/// "" or "-dev": in the macOS and Linux service names.
#[cfg(unix)]
fn dev_tag() -> &'static str {
    if crate::config::development_build() { "-dev" } else { "" }
}

fn log(data_dir: &Path, message: &str) {
    let line = format!("{} watchdog: {message}\n", Local::now().format("%Y-%m-%d %H:%M:%S%.3f"));
    eprint!("{line}");
    if let Ok(mut file) = std::fs::OpenOptions::new().create(true).append(true).open(data_dir.join("engine.log")) {
        let _ = file.write_all(line.as_bytes());
    }
}

/// Holds `name` in `data_dir` locked for as long as the file is kept; None if another process has it.
pub fn lock(data_dir: &Path, name: &str) -> Option<std::fs::File> {
    let file = std::fs::OpenOptions::new().create(true).truncate(false).write(true).open(data_dir.join(name)).ok()?;
    file.try_lock().ok()?;
    Some(file)
}

/// True when the API at `listen` answers (any HTTP reply counts, a wrong key too).
fn answers(listen: &str) -> bool {
    let Some(address) = listen.to_socket_addrs().ok().and_then(|mut a| a.next()) else { return false };
    let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_secs(3)) else { return false };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(5)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(3)));
    if stream.write_all(b"GET /api/status HTTP/1.0\r\nHost: localhost\r\n\r\n").is_err() {
        return false;
    }
    let mut start = [0u8; 12];
    stream.read_exact(&mut start).is_ok() && start.starts_with(b"HTTP/1.")
}

/// Runs the engine and keeps it running. `args` are the engine's own (without --supervise).
pub fn supervise(data_dir: &Path, args: &[String]) -> ! {
    let Some(_lock) = lock(data_dir, "watchdog.lock") else {
        eprintln!("the RadiQ Player watchdog is already running for {}", data_dir.display());
        std::process::exit(0);
    };
    let exe = std::env::current_exe().unwrap_or_else(|_| PathBuf::from("radiq-engine"));
    let listen_arg = args.iter().position(|a| a == "--listen").and_then(|i| args.get(i + 1)).cloned();
    log(data_dir, &format!("started ({})", exe.display()));
    let mut wait = Duration::from_secs(1);
    loop {
        let started = Instant::now();
        let mut child = match Command::new(&exe).args(args).spawn() {
            Ok(child) => child,
            Err(error) => {
                log(data_dir, &format!("can't start the engine: {error}"));
                std::thread::sleep(MAX_WAIT);
                continue;
            }
        };
        let listen = listen_arg.clone().unwrap_or_else(|| Config::load(data_dir).listen);
        let why = watch(&mut child, &listen, started);
        let ran = started.elapsed();
        match why {
            Ended::Quit => {
                log(data_dir, "the engine quit; the watchdog stops");
                std::process::exit(0);
            }
            Ended::AlreadyRunning => {
                // another engine (started by hand) has the data folder: it is the one running, and
                // when it quits nothing should start again
                log(data_dir, "another engine already uses this data folder; the watchdog stops");
                std::process::exit(0);
            }
            Ended::Crashed(EXIT_NO_API) if answers(&listen) => {
                // the API's address is another engine's (another data folder): never take it over
                log(data_dir, &format!("another engine answers on {listen}; the watchdog stops"));
                std::process::exit(0);
            }
            Ended::Crashed(code) => log(data_dir, &format!("the engine stopped (exit code {code}) after {}", seconds(ran))),
            Ended::Hung => log(data_dir, &format!("the engine stopped answering for {} s; restarted it", HUNG_AFTER.as_secs())),
        }
        wait = if ran >= RAN_WELL { Duration::from_secs(1) } else { (wait * 2).min(MAX_WAIT) };
        log(data_dir, &format!("restarting it in {}", seconds(wait)));
        std::thread::sleep(wait);
    }
}

fn seconds(d: Duration) -> String {
    format!("{:.0} s", d.as_secs_f64())
}

enum Ended {
    Quit,
    AlreadyRunning,
    Crashed(i32),
    Hung,
}

fn watch(child: &mut Child, listen: &str, started: Instant) -> Ended {
    // an engine listening on every address is checked on this PC's own
    let listen = listen.replace("0.0.0.0", "127.0.0.1").replace("[::]", "[::1]");
    let mut last_answer = Instant::now();
    let mut last_check = Instant::now();
    loop {
        std::thread::sleep(Duration::from_millis(500));
        match child.try_wait() {
            Ok(Some(status)) => {
                return match status.code() {
                    Some(0) => Ended::Quit,
                    Some(EXIT_ALREADY_RUNNING) => Ended::AlreadyRunning,
                    code => Ended::Crashed(code.unwrap_or(-1)),
                };
            }
            Ok(None) => {}
            Err(_) => return Ended::Crashed(-1),
        }
        if started.elapsed() < START_GRACE {
            last_answer = Instant::now();
            continue;
        }
        if last_check.elapsed() < CHECK_EVERY {
            continue;
        }
        last_check = Instant::now();
        if answers(&listen) {
            last_answer = Instant::now();
        } else if last_answer.elapsed() >= HUNG_AFTER {
            let _ = child.kill();
            let _ = child.wait();
            return Ended::Hung;
        }
    }
}

// --- start when the user logs in ---

/// `radiq-engine service install|uninstall|status`: the watchdog starts at logon (no admin rights).
pub fn command(action: &str) -> Result<String, String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    match action {
        "install" => install(&exe).map(|_| format!("RadiQ Player's engine starts when you log in ({})", exe.display())),
        "uninstall" => uninstall().map(|_| "RadiQ Player's engine no longer starts when you log in".to_string()),
        "status" => Ok(if installed()? { "installed".into() } else { "not installed".into() }),
        other => Err(format!("unknown service action \"{other}\" (install, uninstall, status)")),
    }
}

#[cfg(windows)]
const RUN_KEY: &str = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run";

#[cfg(windows)]
fn reg(args: &[&str]) -> Result<String, String> {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let out = Command::new("reg").args(args).creation_flags(CREATE_NO_WINDOW).output().map_err(|e| e.to_string())?;
    if out.status.success() {
        Ok(String::from_utf8_lossy(&out.stdout).to_string())
    } else {
        Err(String::from_utf8_lossy(&out.stderr).trim().to_string())
    }
}

#[cfg(windows)]
fn install(exe: &Path) -> Result<(), String> {
    let value = format!("\"{}\" --supervise", exe.display());
    reg(&["add", RUN_KEY, "/v", entry(), "/t", "REG_SZ", "/d", &value, "/f"]).map(|_| ())
}

#[cfg(windows)]
fn uninstall() -> Result<(), String> {
    if installed()? {
        reg(&["delete", RUN_KEY, "/v", entry(), "/f"]).map(|_| ())
    } else {
        Ok(())
    }
}

#[cfg(windows)]
fn installed() -> Result<bool, String> {
    Ok(reg(&["query", RUN_KEY, "/v", entry()]).is_ok())
}

#[cfg(target_os = "macos")]
fn agent() -> PathBuf {
    let home = std::env::var("HOME").map(PathBuf::from).unwrap_or_default();
    home.join(format!("Library/LaunchAgents/com.radiq.player.engine{}.plist", dev_tag()))
}

#[cfg(target_os = "macos")]
fn install(exe: &Path) -> Result<(), String> {
    // launchd starts it at login and starts it again if it ends
    let plist = format!(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n\
         <plist version=\"1.0\"><dict>\n<key>Label</key><string>com.radiq.player.engine{}</string>\n\
         <key>ProgramArguments</key><array><string>{}</string><string>--supervise</string></array>\n\
         <key>RunAtLoad</key><true/>\n<key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>\n</dict></plist>\n",
        dev_tag(),
        exe.display()
    );
    let path = agent();
    std::fs::create_dir_all(path.parent().unwrap()).map_err(|e| e.to_string())?;
    std::fs::write(&path, plist).map_err(|e| e.to_string())?;
    let _ = Command::new("launchctl").args(["load", "-w"]).arg(&path).status();
    Ok(())
}

#[cfg(target_os = "macos")]
fn uninstall() -> Result<(), String> {
    let path = agent();
    if path.exists() {
        let _ = Command::new("launchctl").args(["unload", "-w"]).arg(&path).status();
        std::fs::remove_file(&path).map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[cfg(target_os = "macos")]
fn installed() -> Result<bool, String> {
    Ok(agent().exists())
}

#[cfg(all(unix, not(target_os = "macos")))]
fn unit() -> PathBuf {
    let home = std::env::var("HOME").map(PathBuf::from).unwrap_or_default();
    home.join(format!(".config/systemd/user/radiq-player-engine{}.service", dev_tag()))
}

#[cfg(all(unix, not(target_os = "macos")))]
fn install(exe: &Path) -> Result<(), String> {
    let text = format!(
        "[Unit]\nDescription=RadiQ Player engine\nAfter=sound.target\n\n[Service]\nExecStart=\"{}\" --supervise\nRestart=on-failure\n\n[Install]\nWantedBy=default.target\n",
        exe.display()
    );
    let path = unit();
    std::fs::create_dir_all(path.parent().unwrap()).map_err(|e| e.to_string())?;
    std::fs::write(&path, text).map_err(|e| e.to_string())?;
    let _ = Command::new("systemctl").args(["--user", "daemon-reload"]).status();
    let _ = Command::new("systemctl").args(["--user", "enable", &format!("radiq-player-engine{}.service", dev_tag())]).status();
    Ok(())
}

#[cfg(all(unix, not(target_os = "macos")))]
fn uninstall() -> Result<(), String> {
    let path = unit();
    if path.exists() {
        let _ = Command::new("systemctl").args(["--user", "disable", &format!("radiq-player-engine{}.service", dev_tag())]).status();
        std::fs::remove_file(&path).map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[cfg(all(unix, not(target_os = "macos")))]
fn installed() -> Result<bool, String> {
    Ok(unit().exists())
}
