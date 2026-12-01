"""Builds the portable RadiQ Player package: one folder with the studio window and the engine, zipped.

    python tools/make_package.py [--skip-engine]

    dist/RadiQ Player/
        RadiQ Player.exe      the studio window (starts the engine if it isn't running)
        radiq-engine.exe      the engine (and its watchdog: radiq-engine --supervise)
        _internal/            the window's Python and Qt
        README.txt
    dist/RadiQ-Player-<version>-windows.zip

On Linux the same, without .exe (RadiQ-Player-<version>-linux.zip). On macOS the package is
"RadiQ Player.app" with the engine inside it (Contents/MacOS, the bundle signed again ad hoc), zipped as
RadiQ-Player-<version>-macos.zip. tools/make_unix_installer.py then makes the .dmg / .deb from the zip.

The engine is built with cargo (PATH as in CLAUDE.md), the window with PyInstaller. build/ holds
PyInstaller's work files.
"""
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"
PLATFORM = "windows" if WINDOWS else "macos" if MACOS else "linux"
ENGINE = "radiq-engine.exe" if WINDOWS else "radiq-engine"
NAME = "RadiQ Player"

README = """RadiQ Player {version}
=====================

The studio window: "{window}". It starts the engine when it isn't running.

The engine plays the audio, runs the timed events and logs every play, with or without the window.
RadiQ Desktop controls it like RadioBOSS: address 127.0.0.1, port 9310, and the password from
the engine's settings if one is set.

- Start with Windows: Settings > Options > General. The player then opens when you log in and starts
  the engine under its watchdog, which restarts it if it ever stops. If it was playing, it plays on.
- Settings: {data}{sep}config.json (sound output, password, crossfade, volume, output_delay_ms).
  Restart the engine after changing it.
- Logs: {data}{sep}engine.log and playlog.jsonl.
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
    window_version = re.search(r'^APP_VERSION = "([^"]+)"', (ROOT / "window" / "radiq_player_window.py").read_text(encoding="utf-8"), re.M)
    if not window_version or window_version.group(1) != ver:
        sys.exit(f"window/radiq_player_window.py APP_VERSION is {window_version and window_version.group(1)}, the engine is {ver}")
    resources = ROOT / "window" / "resources"
    subprocess.run([sys.executable, "-m", "PyInstaller", str(ROOT / "window" / "radiq_player_window.py"),
                    "--name", NAME, "--onedir", "--windowed", "--noconfirm",
                    "--icon", str(resources / "radiq.ico"), "--add-data", f"{resources}{os.pathsep}resources",
                    "--distpath", str(dist), "--workpath", str(build / "work"), "--specpath", str(build)],
                   check=True)
    folder = dist / NAME
    shutil.copy2(ROOT / "engine" / "target" / "release" / ENGINE, folder / ENGINE)
    data = {"windows": r"%APPDATA%\RadiQ Player", "macos": "~/Library/Application Support/RadiQ Player"}.get(PLATFORM, "~/.local/share/radiq-player")
    window = {"windows": f"{NAME}.exe", "macos": f"{NAME}.app"}.get(PLATFORM, NAME)
    readme = README.format(version=ver, window=window, data=data, sep="\\" if WINDOWS else "/")
    if not WINDOWS:
        readme = readme.replace("Start with Windows", "Start when I log in")
        keep = "- Keep this folder where it is (not under Program Files); move it before ticking Start when I log in.\n"
        if keep not in readme:
            sys.exit("make_package: README's line about where to keep the folder changed: update the macOS/Linux words")
        readme = readme.replace(keep, {
            "macos": "- Keep RadiQ Player in Applications (the .dmg: drag it there); put it there before ticking Start when I\n"
                     "  log in. A new version: drag it to Applications again, replacing this one.\n",
            "linux": "- The .deb installs it in /opt/radiq-player (the applications menu, and radiq-player in a terminal).\n"
                     "  From the zip: keep this folder where it is; move it before ticking Start when I log in.\n",
        }[PLATFORM])
        # there the engine itself starts at login (the window can't yet)
        readme = readme.replace("The player then opens when you log in and starts\n  the engine under",
                                "The engine then starts when you log in,\n  under")
    (folder / "README.txt").write_text(readme, encoding="utf-8")
    archive = dist / f"RadiQ-Player-{ver}-{PLATFORM}.zip"
    archive.unlink(missing_ok=True)
    if MACOS:
        # the window finds the engine next to its own executable, inside the bundle
        app = dist / f"{NAME}.app"
        engine = app / "Contents" / "MacOS" / ENGINE
        shutil.copy2(ROOT / "engine" / "target" / "release" / ENGINE, engine)
        # PyInstaller signed the bundle (ad hoc) before the engine was put in it: signed again with the engine, or
        # macOS calls the app damaged instead of just not from an identified developer
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
        shutil.copy2(folder / "README.txt", dist / "README.txt")
        # ditto keeps the bundle's links and permissions
        subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app), str(archive)], check=True)
    else:
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    z.write(path, Path(NAME) / path.relative_to(folder))
    size = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
    print(f"\n{folder} ({size / 1e6:.0f} MB)\n{archive} ({archive.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
