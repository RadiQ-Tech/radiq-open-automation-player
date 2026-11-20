//! RadiQ Player engine: plays the station's audio, runs its timed events and logs every play,
//! with a local web API for RadiQ Desktop and the studio window.
//!
//!   radiq-engine [--data-dir DIR] [--device NAME|null] [--listen ADDR] [--list-devices] [--debug]
//!   radiq-engine --supervise [same options]    run it under the watchdog (restarted if it crashes)
//!   radiq-engine service install|uninstall|status    start the watchdog when the user logs in
//!
//! --debug adds test calls: POST /api/debug/output-lost {"value": seconds} (the output stops as if the
//! sound card was unplugged), /api/debug/hang (stops answering) and /api/debug/panic (crashes).

// No console window on Windows (it runs in the background); a terminal that starts it still gets
// its output (attach_console).
#![cfg_attr(windows, windows_subsystem = "windows")]

mod aircheck;
mod alerts;
mod api;
mod audio;
mod backup;
mod config;
mod cues;
mod deck;
mod library;
mod limiter;
mod loudness;
mod micfx;
mod music;
mod online;
mod input;
mod stream;
mod player;
mod schedule;
mod service;
mod plans;
mod preview;
mod processor;
mod songs;

use std::path::PathBuf;
use std::sync::{mpsc, Arc};
use std::time::{Duration, Instant};

#[cfg(windows)]
fn attach_console() {
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetStdHandle(which: u32) -> isize;
        fn AttachConsole(process: u32) -> i32;
    }
    const STD_ERROR_HANDLE: u32 = -12i32 as u32;
    const ATTACH_PARENT_PROCESS: u32 = u32::MAX;
    // started from a terminal without redirection: write to that terminal
    unsafe {
        if GetStdHandle(STD_ERROR_HANDLE) == 0 {
            AttachConsole(ATTACH_PARENT_PROCESS);
        }
    }
}

fn main() {
    #[cfg(windows)]
    attach_console();
    let args: Vec<String> = std::env::args().collect();
    let value = |flag: &str| args.iter().position(|a| a == flag).and_then(|i| args.get(i + 1)).cloned();
    if args.get(1).is_some_and(|a| a == "service") {
        match service::command(args.get(2).map(String::as_str).unwrap_or("status")) {
            Ok(message) => println!("{message}"),
            Err(error) => {
                eprintln!("{error}");
                std::process::exit(1);
            }
        }
        return;
    }
    if args.iter().any(|a| a == "--version") {
        println!("radiq-engine {}", player::VERSION);
        return;
    }
    if args.iter().any(|a| a == "--list-devices") {
        for name in audio::list_devices() {
            println!("{name}");
        }
        return;
    }
    let data_dir = value("--data-dir").map(PathBuf::from).unwrap_or_else(config::default_data_dir);
    if let Err(error) = std::fs::create_dir_all(&data_dir) {
        eprintln!("can't use {}: {error}", data_dir.display());
        std::process::exit(1);
    }
    if args.iter().any(|a| a == "--supervise") {
        let engine_args: Vec<String> = args.iter().skip(1).filter(|a| *a != "--supervise").cloned().collect();
        service::supervise(&data_dir, &engine_args);
    }
    // one engine per data folder
    let Some(_lock) = service::lock(&data_dir, "engine.lock") else {
        eprintln!("another RadiQ Player engine is already running for {}", data_dir.display());
        std::process::exit(service::EXIT_ALREADY_RUNNING);
    };
    // a panic anywhere ends the engine (the watchdog starts it again) instead of leaving it half alive
    let panic_log = data_dir.join("engine.log");
    std::panic::set_hook(Box::new(move |info| {
        let line = format!("{} the engine stopped on an error: {info}\n", chrono::Local::now().format("%Y-%m-%d %H:%M:%S%.3f"));
        eprint!("{line}");
        if let Ok(mut file) = std::fs::OpenOptions::new().create(true).append(true).open(&panic_log) {
            use std::io::Write;
            let _ = file.write_all(line.as_bytes());
        }
        std::process::exit(101);
    }));
    // a restore asked for (Options › Backup) is put in place before anything is read
    backup::apply_pending(&data_dir);
    let mut config = config::Config::load(&data_dir);
    if let Some(device) = value("--device") {
        config.device = Some(device);
    }
    if let Some(listen) = value("--listen") {
        config.listen = listen;
    }
    config.save(&data_dir);

    let (cmd_tx, cmd_rx) = rtrb::RingBuffer::<audio::Cmd>::new(256);
    let (note_tx, note_rx) = rtrb::RingBuffer::<audio::Note>::new(1024);
    let wanted = config.device.clone().unwrap_or_default();
    let silent = wanted.eq_ignore_ascii_case("null");
    let delay = Duration::from_secs_f64(config.output_delay_ms.clamp(0.0, 1000.0) / 1000.0);
    let found = if silent { Err("none".to_string()) } else { open_device_within(&wanted, None) };
    let rate = found.as_ref().map(|(_, _, rate)| *rate).unwrap_or(48000);
    let clock = Arc::new(audio::Clock::new(rate));
    let mixer = audio::Mixer::new(cmd_rx, note_tx, clock.clone());
    // a mixer comes back here when its output ends
    let (back_tx, back_rx) = mpsc::channel::<audio::Mixer>();
    let mut output: Option<audio::Output> = None;
    // the mixer while there is no sound card: nothing plays, so nothing is logged as played
    let mut waiting: Option<audio::Mixer> = None;
    let mut problem = String::new();
    if silent {
        output = Some(audio::start_null(mixer, rate, &back_tx));
    } else {
        match found {
            Ok((device, name, _)) => match audio::start_device(device, name, mixer, delay, &back_tx) {
                Ok(started) => output = Some(started),
                Err(error) => {
                    problem = error;
                    waiting = back_rx.recv_timeout(Duration::from_secs(2)).ok();
                }
            },
            Err(error) => {
                problem = error;
                waiting = Some(mixer);
            }
        }
        if output.is_none() {
            eprintln!("sound output: {problem}; waiting for it");
            if waiting.is_none() {
                eprintln!("sound output: the mixer was lost; the engine stops");
                std::process::exit(2);
            }
        }
    }
    let output_name = output.as_ref().map(|o| o.name()).unwrap_or_else(|| "none (waiting for the sound card)".into());

    let listen = config.listen.clone();
    let debug = args.iter().any(|a| a == "--debug");
    let engine = player::Engine::new(clock, cmd_tx, note_rx, data_dir.clone(), config, output_name);
    engine.log(&format!("RadiQ Player engine {} - output: {} - data: {}", player::VERSION, engine.output_name.lock().unwrap(), data_dir.display()));
    if output.is_none() {
        engine.output_gone(&problem);
    }
    engine.start();
    {
        let engine = engine.clone();
        let _ = std::thread::Builder::new().name("radiq-online".into()).spawn(move || online::run(engine));
    }
    {
        let engine = engine.clone();
        let _ = std::thread::Builder::new().name("radiq-break-check".into()).spawn(move || player::Engine::check_breaks(engine));
    }
    {
        let engine = engine.clone();
        let _ = std::thread::Builder::new().name("radiq-backup".into()).spawn(move || backup::run(engine));
    }
    if let Err(error) = api::serve(engine.clone(), &listen, debug) {
        engine.log(&error);
        std::process::exit(service::EXIT_NO_API);
    }
    engine.log(&format!("API on http://{listen}/api/status"));
    engine.resume_if_playing();
    engine.measure_upcoming();
    let _ = engine.scan_library();

    // Watches the sound output: when it is lost, waits for the sound card and goes on with the mixer.
    let mut next_try = Instant::now();
    let mut last_problem = String::new();
    let mut back_at: Option<Instant> = None; // a simulated loss (--debug) ends then
    loop {
        std::thread::sleep(Duration::from_millis(100));
        let simulated = engine.take_simulated_loss();
        if let Some(seconds) = simulated {
            back_at = Some(Instant::now() + Duration::from_secs_f64(seconds));
        }
        if let Some(current) = &output {
            if !current.lost() && simulated.is_none() {
                continue;
            }
            engine.output_gone(if simulated.is_some() { "simulated (--debug)" } else { "the sound card stopped" });
            drop(output.take());
            match back_rx.recv_timeout(Duration::from_secs(5)) {
                Ok(mixer) => waiting = Some(mixer),
                Err(_) => {
                    engine.log("the mixer didn't come back from the lost output; the engine stops");
                    std::process::exit(4);
                }
            }
            next_try = Instant::now() + Duration::from_millis(500);
        }
        let Some(mut mixer) = waiting.take() else { continue };
        if Instant::now() < next_try || back_at.is_some_and(|at| Instant::now() < at) {
            waiting = Some(mixer);
            continue;
        }
        next_try = Instant::now() + Duration::from_secs(1);
        back_at = None;
        engine.prepare_output(&mut mixer);
        let started = if silent {
            Ok(audio::start_null(mixer, rate, &back_tx))
        } else {
            match open_device_within(&wanted, Some(rate)) {
                Ok((device, name, _)) => audio::start_device(device, name, mixer, delay, &back_tx),
                Err(error) => {
                    waiting = Some(mixer);
                    Err(error)
                }
            }
        };
        match started {
            Ok(started) => {
                engine.output_back(&started.name());
                output = Some(started);
                last_problem.clear();
            }
            Err(error) => {
                if waiting.is_none() {
                    waiting = back_rx.recv_timeout(Duration::from_secs(5)).ok();
                    if waiting.is_none() {
                        engine.log("the mixer didn't come back from a failed output; the engine stops");
                        std::process::exit(4);
                    }
                }
                if error != last_problem {
                    engine.log(&format!("sound output: {error}; trying again every second"));
                    last_problem = error;
                }
            }
        }
    }
}

/// How long Windows may take to name the sound card before the engine goes on without it.
const DEVICE_ANSWER: Duration = Duration::from_secs(10);
/// A lookup still waiting for Windows (it is never started twice).
static LOOKING: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// `open_device` in a thread, given up after `DEVICE_ANSWER`: when Windows audio is stuck, asking for
/// the card can hang for good, and the engine (its API, the watchdog's checks) must start anyway.
fn open_device_within(wanted: &str, rate: Option<u32>) -> Result<(cpal::Device, String, u32), String> {
    use std::sync::atomic::Ordering;
    const STUCK: &str = "the sound card doesn't answer (Windows audio may be stuck: restart the Windows Audio service or the PC)";
    if LOOKING.swap(true, Ordering::SeqCst) {
        return Err(STUCK.into());
    }
    let (tx, rx) = mpsc::channel();
    let wanted = wanted.to_string();
    std::thread::spawn(move || {
        let found = open_device(&wanted, rate);
        LOOKING.store(false, Ordering::SeqCst);
        let _ = tx.send(found);
    });
    rx.recv_timeout(DEVICE_ANSWER).unwrap_or_else(|_| Err(STUCK.into()))
}

/// The sound card named like `wanted` (or the default), with its rate; with `rate`, only if it runs
/// at that rate (the engine's clock can't change its rate).
fn open_device(wanted: &str, rate: Option<u32>) -> Result<(cpal::Device, String, u32), String> {
    let (device, name) = audio::find_device(Some(wanted))?;
    let device_rate = audio::device_rate(&device)?;
    if let Some(rate) = rate.filter(|r| *r != device_rate) {
        return Err(format!("{name} runs at {device_rate} Hz, the engine at {rate} Hz: restart the engine to use it"));
    }
    Ok((device, name, device_rate))
}
