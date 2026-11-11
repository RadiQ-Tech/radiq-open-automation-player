//! RadiQ Player engine: plays the station's audio, runs its timed events and logs every play,
//! with a local web API for RadiQ Desktop and the studio window.
//!
//!   radiq-engine [--data-dir DIR] [--device NAME|null] [--listen ADDR] [--list-devices]

mod api;
mod audio;
mod config;
mod deck;
mod player;
mod schedule;

use std::path::PathBuf;
use std::sync::Arc;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let value = |flag: &str| args.iter().position(|a| a == flag).and_then(|i| args.get(i + 1)).cloned();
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
    let device = if wanted.eq_ignore_ascii_case("null") {
        None
    } else {
        match audio::find_device(Some(&wanted)).and_then(|(device, name)| audio::device_rate(&device).map(|rate| (device, name, rate))) {
            Ok(found) => Some(found),
            Err(error) => {
                eprintln!("sound output: {error}; running without sound");
                None
            }
        }
    };
    let (clock, output) = match device {
        Some((device, name, rate)) => {
            let clock = Arc::new(audio::Clock::new(rate));
            let mixer = audio::Mixer::new(cmd_rx, note_tx, clock.clone());
            match audio::start_device(device, name, mixer) {
                Ok(output) => (clock, output),
                Err(error) => {
                    eprintln!("sound output: {error}");
                    std::process::exit(2);
                }
            }
        }
        None => {
            let clock = Arc::new(audio::Clock::new(48000));
            let mixer = audio::Mixer::new(cmd_rx, note_tx, clock.clone());
            (clock, audio::start_null(mixer, 48000))
        }
    };

    let listen = config.listen.clone();
    let engine = player::Engine::new(clock, cmd_tx, note_rx, data_dir.clone(), config, output.name());
    engine.log(&format!("RadiQ Player engine {} - output: {} - data: {}", player::VERSION, output.name(), data_dir.display()));
    engine.start();
    let threads = match api::serve(engine.clone(), &listen) {
        Ok(threads) => threads,
        Err(error) => {
            engine.log(&error);
            std::process::exit(3);
        }
    };
    engine.log(&format!("API on http://{listen}/api/status"));
    for thread in threads {
        let _ = thread.join();
    }
    drop(output);
}
