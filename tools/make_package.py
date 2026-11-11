"""Builds the portable RadiQ Player package: one folder with the studio window and the engine, zipped.

    python tools/make_package.py [--skip-engine]

    dist/RadiQ Player/
        RadiQ Player.exe      the studio window (starts the engine if it isn't running)
        radiq-engine.exe      the engine (and its watchdog: radiq-engine --supervise)
        _internal/            the window's Python and Qt
        README.txt
    dist/RadiQ-Player-<version>-windows.zip

The engine is built with cargo (PATH as in CLAUDE.md), the window with PyInstaller. build/ holds
PyInstaller's work files.
"""
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == "win32"
ENGINE = "radiq-engine.exe" if WINDOWS else "radiq-engine"
NAME = "RadiQ Player"

README = """RadiQ Player {version}
=====================

The studio window: "{window}". It starts the engine when it isn't running.

The engine plays the audio, runs the timed events and logs every play, with or without the window.
RadiQ Desktop controls it like RadioBOSS: address 127.0.0.1, port 9310, and the password from
the engine's settings if one is set.

- Start with Windows: tick it at the bottom of the window. The engine then starts when you log in,
  under its watchdog, which restarts it if it ever stops. If it was playing, it plays on.
- Settings: {data}\\config.json (sound output, password, crossfade, volume, output_delay_ms).
  Restart the engine after changing it.
- Logs: {data}\\engine.log and playlog.jsonl.
- Keep this folder where it is (not under Program Files); move it before ticking Start with Windows.
"""


def version():
    text = (ROOT / "engine" / "Cargo.toml").read_text(encoding="utf-8")
    return re.search(r'^version = "([^"]+)"', text, re.M).group(1)


def main():
    ver = version()
    if "--skip-engine" not in sys.argv:
        subprocess.run(["cargo", "build", "--release"], cwd=ROOT / "engine", check=True)
    build = ROOT / "build"
    dist = ROOT / "dist"
    subprocess.run([sys.executable, "-m", "PyInstaller", str(ROOT / "window" / "radiq_player_window.py"),
                    "--name", NAME, "--onedir", "--windowed", "--noconfirm",
                    "--distpath", str(dist), "--workpath", str(build / "work"), "--specpath", str(build)],
                   check=True)
    folder = dist / NAME
    shutil.copy2(ROOT / "engine" / "target" / "release" / ENGINE, folder / ENGINE)
    data = r"%APPDATA%\RadiQ Player" if WINDOWS else "~/.local/share/radiq-player"
    window = f"{NAME}.exe" if WINDOWS else NAME
    (folder / "README.txt").write_text(README.format(version=ver, window=window, data=data), encoding="utf-8")
    archive = dist / f"RadiQ-Player-{ver}-{'windows' if WINDOWS else sys.platform}.zip"
    archive.unlink(missing_ok=True)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                z.write(path, Path(NAME) / path.relative_to(folder))
    size = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
    print(f"\n{folder} ({size / 1e6:.0f} MB)\n{archive} ({archive.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
