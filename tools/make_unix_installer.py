"""Builds RadiQ Player's macOS .dmg or Linux .deb from the package zip (tools/make_package.py makes it), on that system.

    python tools/make_unix_installer.py [ZIP] [--out DIR]

    ZIP         default dist/RadiQ-Player-<version>-<system>.zip
    --out DIR   default dist/  ->  RadiQ-Player-<version>-macos.dmg  or  RadiQ-Player-<version>-linux.deb

Both hold exactly what the zip holds (made from it, not from the folder), so they are the released program.

macOS: a disk image with RadiQ Player.app and a link to Applications (drag one onto the other); hdiutil.
Linux: a Debian package (Ubuntu, Debian, Mint...): the folder in /opt/radiq-player, radiq-player on the PATH,
the applications menu's entry and icon; Depends names the sound and screen libraries (Qt's xcb) and curl (the
alerts); dpkg-deb, xz (any dpkg reads it). Removing it leaves the station's data (~/.local/share/radiq-player).
"""
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "RadiQ Player"
PACKAGE = "radiq-player"          # the Debian package's name, the command, the menu entry and the icon
OPT = f"opt/{PACKAGE}"
SYSTEM = "macos" if sys.platform == "darwin" else "linux" if sys.platform.startswith("linux") else "windows"

# what the player needs that a desktop may not have (Ubuntu 24.04 renamed some to ...t64: either will do)
DEPENDS = ("libasound2t64 | libasound2, libxcb-cursor0, libxkbcommon-x11-0, libxcb-icccm4, libxcb-image0, "
           "libxcb-keysyms1, libxcb-randr0, libxcb-render-util0, libxcb-shape0, libxcb-xinerama0, libegl1, "
           "libfontconfig1, libdbus-1-3, curl")

DESKTOP = f"""[Desktop Entry]
Type=Application
Name={NAME}
GenericName=Radio automation
Comment=An automation player for radio stations
Exec={PACKAGE}
Icon={PACKAGE}
Terminal=false
Categories=AudioVideo;Audio;Player;
Keywords=radio;automation;playout;broadcast;
"""

LAUNCHER = f"""#!/bin/sh
# RadiQ Player's window (it starts the engine when it isn't running)
exec "/{OPT}/{NAME}" "$@"
"""


class InstallerError(Exception):
    pass


def installer_name(ver, system=SYSTEM):
    return {"windows": f"RadiQ-Player-{ver}-windows-setup.exe", "macos": f"RadiQ-Player-{ver}-macos.dmg",
            "linux": f"RadiQ-Player-{ver}-linux.deb"}[system]


def zip_version(archive, system):
    """The version in the zip's name: RadiQ-Player-<version>-<system>.zip."""
    name = Path(archive).name
    prefix, suffix = "RadiQ-Player-", f"-{system}.zip"
    if not (name.startswith(prefix) and name.endswith(suffix)):
        raise InstallerError(f"{name} isn't a RadiQ Player {system} package (RadiQ-Player-<version>-{system}.zip)")
    return name[len(prefix):-len(suffix)]


def station_data_in(archive):
    sys.path.insert(0, str(ROOT / "tools"))
    import deploy
    return deploy.station_data_in(archive)


def unix_mode(info):
    """The file's permissions as the zip keeps them (make_package's ZipFile.write stores them)."""
    return (info.external_attr >> 16) & 0o7777


def build_deb(archive, out, ver):
    work = Path(tempfile.mkdtemp(prefix="radiq-deb-"))
    try:
        root = work / "root"
        program = root / OPT
        program.mkdir(parents=True)
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                parts = info.filename.split("/", 1)
                if len(parts) != 2 or parts[0] != NAME or ".." in Path(parts[1]).parts:
                    raise InstallerError(f"{info.filename} isn't inside the {NAME} folder")
                target = program / parts[1]
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                # a program (any x bit in the zip) 755, the rest 644
                os.chmod(target, 0o755 if unix_mode(info) & 0o111 else 0o644)
        for name in (NAME, "radiq-engine"):
            if not (program / name).is_file():
                raise InstallerError(f"the zip has no {NAME}/{name}")
            os.chmod(program / name, 0o755)
        (root / "usr/bin").mkdir(parents=True)
        (root / "usr/bin" / PACKAGE).write_text(LAUNCHER, encoding="utf-8")
        os.chmod(root / "usr/bin" / PACKAGE, 0o755)
        (root / "usr/share/applications").mkdir(parents=True)
        (root / "usr/share/applications" / f"{PACKAGE}.desktop").write_text(DESKTOP, encoding="utf-8")
        icon_dir = root / "usr/share/icons/hicolor/256x256/apps"
        icon_dir.mkdir(parents=True)
        from PIL import Image
        with Image.open(ROOT / "window" / "resources" / "radiq.ico") as ico:
            big = max(ico.info.get("sizes") or [ico.size])
            ico.size = big
            ico.load()
            ico.convert("RGBA").resize((256, 256), Image.LANCZOS).save(icon_dir / f"{PACKAGE}.png")
        for d in [root, *root.rglob("*")]:
            if d.is_dir():
                os.chmod(d, 0o755)
            elif d.is_file() and d.parent != root / "usr/bin" and not os.stat(d).st_mode & 0o111:
                os.chmod(d, 0o644)
        installed_kb = sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) // 1024 + 1
        (root / "DEBIAN").mkdir()
        os.chmod(root / "DEBIAN", 0o755)
        (root / "DEBIAN" / "control").write_text(
            f"Package: {PACKAGE}\n"
            f"Version: {ver}\n"
            "Section: sound\n"
            "Priority: optional\n"
            "Architecture: amd64\n"
            "Maintainer: RadiQ <support@radiq.io>\n"
            f"Installed-Size: {installed_kb}\n"
            f"Depends: {DEPENDS}\n"
            "Homepage: https://www.radiq.io/\n"
            "Description: An automation player for radio stations\n"
            " RadiQ Player plays a station's music, ads and programs on time, with music\n"
            " scheduling, jingles, voice tracks, the mic, streaming and a play log.\n"
            " The station's settings and data are kept in ~/.local/share/radiq-player.\n",
            encoding="utf-8")
        os.chmod(root / "DEBIAN" / "control", 0o644)
        target = out / installer_name(ver, "linux")
        target.unlink(missing_ok=True)
        done = subprocess.run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", str(root), str(target)],
                              capture_output=True, text=True)
        if done.returncode or not target.is_file():
            raise InstallerError(f"dpkg-deb failed: {(done.stderr or done.stdout).strip()[-1500:]}")
        return target
    finally:
        shutil.rmtree(work, ignore_errors=True)


def build_dmg(archive, out, ver):
    work = Path(tempfile.mkdtemp(prefix="radiq-dmg-"))
    try:
        stage = work / "stage"
        stage.mkdir()
        # ditto, as make_package zipped it: the bundle's links, permissions and signature kept
        subprocess.run(["ditto", "-x", "-k", str(archive), str(stage)], check=True)
        app = stage / f"{NAME}.app"
        found = sorted(p.name for p in stage.iterdir())
        if found != [f"{NAME}.app"] or not (app / "Contents" / "MacOS" / "radiq-engine").is_file():
            raise InstallerError(f"the zip holds {found}, not {NAME}.app with the engine inside")
        done = subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], capture_output=True, text=True)
        if done.returncode:
            raise InstallerError(f"{NAME}.app's signature doesn't hold: {done.stderr.strip()[-600:]}")
        os.symlink("/Applications", stage / "Applications")
        target = out / installer_name(ver, "macos")
        target.unlink(missing_ok=True)
        for attempt in range(4):  # hdiutil is sometimes "Resource busy" on GitHub's Macs
            done = subprocess.run(["hdiutil", "create", "-volname", f"{NAME} {ver}", "-srcfolder", str(stage),
                                   "-format", "UDZO", "-ov", str(target)], capture_output=True, text=True)
            if done.returncode == 0 and target.is_file():
                return target
            time.sleep(5)
        raise InstallerError(f"hdiutil failed: {(done.stderr or done.stdout).strip()[-1500:]}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def build(archive, out, system=SYSTEM):
    """Makes out/<the installer> from the package zip; returns its path."""
    if system not in ("macos", "linux"):
        raise InstallerError("on Windows the installer is tools/make_installer.py (Inno Setup)")
    archive, out = Path(archive).resolve(), Path(out).resolve()
    if not archive.is_file():
        raise InstallerError(f"no {archive} (tools/make_package.py makes it)")
    ver = zip_version(archive, system)
    found = station_data_in(archive)
    if found:
        raise InstallerError(f"{archive.name} has a station's data in it: {', '.join(found[:8])}")
    out.mkdir(parents=True, exist_ok=True)
    return build_dmg(archive, out, ver) if system == "macos" else build_deb(archive, out, ver)


def main():
    args = sys.argv[1:]
    out = ROOT / "dist"
    if "--out" in args:
        i = args.index("--out")
        out = Path(args[i + 1])
        del args[i:i + 2]
    if args:
        archive = Path(args[0])
    else:
        zips = sorted((ROOT / "dist").glob(f"RadiQ-Player-*-{SYSTEM}.zip"))
        if len(zips) != 1:
            sys.exit(f"make_unix_installer: {len(zips)} {SYSTEM} zips in dist/: name one")
        archive = zips[0]
    try:
        target = build(archive, out)
    except InstallerError as e:
        sys.exit(f"make_unix_installer: {e}")
    print(f"{target} ({target.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
