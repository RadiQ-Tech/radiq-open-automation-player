"""The macOS .dmg and the Linux .deb (tools/make_unix_installer.py), really installed and run (port 9327). GitHub's
build runs it after making them; it needs no sound card.

    python tools/unix_installer_test.py [INSTALLER]      default: the one in dist/ for this system

Linux (sudo apt, as on GitHub's runner; refused when radiq-player is installed already): apt installs it with what it
depends on; the files where they go (/opt/radiq-player, the command, the menu entry, the icon); exactly the zip's
program; every library found (the engine, the window, Qt's screen plugin); the command runs the window; the installed
engine runs (its version, the API) with its data in the user's folder, nothing written in /opt; removed: the program
gone, the station's data kept.
macOS: the image opens; RadiQ Player.app and the link to Applications; its signature holds; exactly the zip's
program; the app's engine runs from a copy (its version, the API) with its data in Application Support; detached.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import make_unix_installer as maker  # noqa: E402

PORT = 9327
SYSTEM = maker.SYSTEM
OPT = Path("/" + maker.OPT)


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)
    return bool(ok)


def run(*cmd, **kw):
    return subprocess.run(list(cmd), capture_output=True, text=True, **kw)


def zip_files(archive):
    """{path inside the program: (size, crc)} of the zip's files, without the top folder."""
    with zipfile.ZipFile(archive) as z:
        return {i.filename.split("/", 1)[1]: (i.file_size, i.CRC) for i in z.infolist()
                if not i.is_dir() and "/" in i.filename}


def tree_files(folder):
    import zlib
    found = {}
    for path in Path(folder).rglob("*"):
        if path.is_file() and not path.is_symlink():
            data = path.read_bytes()
            found[path.relative_to(folder).as_posix()] = (len(data), zlib.crc32(data))
    return found


def engine_runs(exe, home, data):
    """Runs the engine with HOME = home: (its --version, its status' version, the data folder made)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    env["HOME"] = str(home)
    version = run(str(exe), "--version", env=env, timeout=30).stdout.strip()
    engine = subprocess.Popen([str(exe), "--device", "null", "--listen", f"127.0.0.1:{PORT}"], env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    status = None
    try:
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/status", timeout=2) as r:
                    status = json.loads(r.read())
                break
            except OSError:
                time.sleep(0.5)
    finally:
        engine.terminate()
        try:
            engine.wait(10)
        except subprocess.TimeoutExpired:
            engine.kill()
    return version, (status or {}).get("version"), (data / "config.json").exists() or (data / "engine.log").exists()


def linux(installer, archive, ver, work):
    results = []
    if run("dpkg", "-s", maker.PACKAGE).returncode == 0:
        sys.exit("radiq-player is installed on this PC: this test installs and removes it, so it won't run here")
    sudo = [] if os.geteuid() == 0 else ["sudo"]
    env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
    done = run(*sudo, "apt-get", "install", "-y", str(installer.resolve()), env=env, timeout=600)
    status = run("dpkg-query", "-W", "-f=${Version} ${Status}", maker.PACKAGE).stdout
    results.append(check("apt installs it, with what it depends on", done.returncode == 0
                         and status == f"{ver} install ok installed", status or done.stderr[-600:]))
    home = work / "home"
    data = home / ".local" / "share" / "radiq-player"
    try:
        launcher = Path("/usr/bin") / maker.PACKAGE
        desktop = Path("/usr/share/applications") / f"{maker.PACKAGE}.desktop"
        icon = Path("/usr/share/icons/hicolor/256x256/apps") / f"{maker.PACKAGE}.png"
        programs = [OPT / maker.NAME, OPT / "radiq-engine", launcher]
        results.append(check("the files: the program in /opt/radiq-player, radiq-player on the PATH, the menu entry, "
                             "the icon; the programs runnable, owned by root",
                             all(p.is_file() and os.access(p, os.X_OK) for p in programs)
                             and desktop.is_file() and "Exec=radiq-player" in desktop.read_text()
                             and icon.is_file() and icon.read_bytes()[:4] == b"\x89PNG"
                             and shutil.which(maker.PACKAGE) == str(launcher)
                             and all(p.stat().st_uid == 0 for p in programs),
                             [str(p) for p in programs + [desktop, icon] if not p.exists()]))
        inside, installed = zip_files(archive), tree_files(OPT)
        differ = sorted(set(inside) ^ set(installed)) + sorted(k for k in set(inside) & set(installed) if inside[k] != installed[k])
        results.append(check("exactly the zip's program", not differ and len(inside) > 10, differ[:8]))
        plugin = next(OPT.rglob("platforms/libqxcb.so"), None)
        missing = {}
        for lib in [OPT / "radiq-engine", OPT / maker.NAME] + ([plugin] if plugin else []):
            out = run("ldd", str(lib)).stdout
            gone = [line.split()[0] for line in out.splitlines() if "not found" in line]
            if gone:
                missing[lib.name] = gone
        results.append(check("every library found: the engine, the window, Qt's screen plugin",
                             plugin is not None and not missing,
                             missing or (plugin and plugin.relative_to(OPT).as_posix()) or "no libqxcb.so"))
        home.mkdir()
        # the command starts the window (offscreen; it would start the engine too: not here, no watchdog)
        env = {**os.environ, "HOME": str(home), "QT_QPA_PLATFORM": "offscreen"}
        window = subprocess.Popen([maker.PACKAGE, "--no-splash", "--no-watchdog"], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        time.sleep(12)
        alive = window.poll() is None
        os.killpg(window.pid, signal.SIGKILL)
        said = window.communicate()[0].decode(errors="replace")[-600:]
        subprocess.run(["pkill", "-f", str(OPT / "radiq-engine")])
        time.sleep(1)
        shutil.rmtree(home, ignore_errors=True)
        home.mkdir()
        results.append(check("radiq-player opens the window (still running after 12 s)", alive, said))
        before = tree_files(OPT)
        version, api_version, made = engine_runs(OPT / "radiq-engine", home, data)
        results.append(check("the installed engine runs: its version, the API, its data in ~/.local/share/radiq-player, "
                             "nothing written in /opt",
                             ver in version and api_version == ver and made and tree_files(OPT) == before,
                             (version, api_version, made)))
    finally:
        done = run(*sudo, "apt-get", "remove", "-y", maker.PACKAGE, env=env, timeout=300)
    gone = run("dpkg", "-s", maker.PACKAGE).returncode != 0
    results.append(check("removed: the program, the command and the menu entry gone; the station's data kept",
                         done.returncode == 0 and gone and not OPT.exists()
                         and not (Path("/usr/bin") / maker.PACKAGE).exists()
                         and not (Path("/usr/share/applications") / f"{maker.PACKAGE}.desktop").exists()
                         and ((data / "config.json").exists() or (data / "engine.log").exists()),
                         done.stderr[-400:]))
    return results


def macos(installer, archive, ver, work):
    results = []
    mount = work / "mount"
    mount.mkdir()
    done = run("hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mount), str(installer), timeout=300)
    results.append(check("the disk image opens", done.returncode == 0, done.stderr[-400:]))
    if done.returncode:
        return results
    try:
        app = mount / f"{maker.NAME}.app"
        link = mount / "Applications"
        results.append(check("RadiQ Player.app and a link to Applications in it",
                             app.is_dir() and link.is_symlink() and os.readlink(link) == "/Applications",
                             sorted(p.name for p in mount.iterdir())))
        done = run("codesign", "--verify", "--deep", "--strict", str(app))
        results.append(check("its signature holds (not 'damaged')", done.returncode == 0, done.stderr[-400:]))
        unpacked = work / "zip"
        run("ditto", "-x", "-k", str(archive), str(unpacked))
        same = run("diff", "-r", str(unpacked / f"{maker.NAME}.app"), str(app))
        results.append(check("exactly the zip's program", same.returncode == 0, same.stdout[-400:]))
        copy = work / "Applications"
        copy.mkdir()
        run("ditto", str(app), str(copy / f"{maker.NAME}.app"))
    finally:
        run("hdiutil", "detach", str(mount), "-force", timeout=120)
    home = work / "home"
    home.mkdir()
    data = home / "Library" / "Application Support" / maker.NAME
    version, api_version, made = engine_runs(copy / f"{maker.NAME}.app" / "Contents" / "MacOS" / "radiq-engine", home, data)
    results.append(check("the app's engine runs (copied as to Applications): its version, the API, its data in "
                         "Application Support", ver in version and api_version == ver and made, (version, api_version, made)))
    return results


def main():
    if SYSTEM == "windows":
        sys.exit("On Windows the installer's test is tools/installer_test.py")
    args = sys.argv[1:]
    zips = sorted((ROOT / "dist").glob(f"RadiQ-Player-*-{SYSTEM}.zip"))
    if len(zips) != 1:
        sys.exit(f"{len(zips)} {SYSTEM} zips in dist/ (tools/make_package.py makes one)")
    archive = zips[0]
    ver = maker.zip_version(archive, SYSTEM)
    installer = Path(args[0]) if args else ROOT / "dist" / maker.installer_name(ver)
    if not installer.is_file():
        sys.exit(f"no {installer} (tools/make_unix_installer.py makes it)")
    work = Path(tempfile.mkdtemp(prefix="radiq-installer-test-"))
    try:
        results = (macos if SYSTEM == "macos" else linux)(installer, archive, ver, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
