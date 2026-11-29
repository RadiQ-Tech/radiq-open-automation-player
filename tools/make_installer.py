"""Builds RadiQ Player's Windows installer (Inno Setup 6, tools/installer.iss) from a package folder.

    python tools/make_installer.py [PACKAGE_FOLDER] [--out DIR]

    PACKAGE_FOLDER  default dist/RadiQ Player (tools/make_package.py makes it)
    --out DIR       default dist/  ->  RadiQ-Player-<version>-windows-setup.exe

The version is the package's own (its README.txt's first line), so an installer made later from a saved release's
folder holds exactly what that release's zip holds. A folder with a station's data in it is refused. ISCC.exe is
found in RADIQ_ISCC, on the PATH, or where Inno Setup 6 installs itself.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "RadiQ Player"
PROGRAM = ("RadiQ Player.exe", "radiq-engine.exe", "_internal", "README.txt")


class InstallerError(Exception):
    pass


def installer_name(ver):
    return f"RadiQ-Player-{ver}-windows-setup.exe"


def iscc():
    """Inno Setup's compiler, or None."""
    if os.environ.get("RADIQ_ISCC"):
        return os.environ["RADIQ_ISCC"]
    found = shutil.which("ISCC") or shutil.which("iscc")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            for sub in ("Inno Setup 6", r"Programs\Inno Setup 6"):
                exe = Path(base) / sub / "ISCC.exe"
                if exe.is_file():
                    return str(exe)
    return None


def package_version(package):
    readme = Path(package) / "README.txt"
    first = readme.read_text(encoding="utf-8").splitlines()[0].strip() if readme.exists() else ""
    if not first.startswith(NAME + " "):
        raise InstallerError(f"{package} isn't a RadiQ Player package (README.txt says {first!r})")
    return first[len(NAME) + 1:]


def station_data_in(package):
    """Files in the folder that look like a station's data (deploy.py's rules)."""
    sys.path.insert(0, str(ROOT / "tools"))
    import deploy
    found = []
    for path in Path(package).rglob("*"):
        if path.is_file():
            name = path.relative_to(package).as_posix()
            if (path.name.lower() in deploy.DATA_FILES or name.lower().endswith(deploy.DATA_EXTENSIONS)
                    or "voicetracks/" in name.lower()):
                found.append(name)
    return found


def build(package, out, compiler=None):
    """Makes out/RadiQ-Player-<version>-windows-setup.exe from the package folder; returns its path."""
    package, out = Path(package).resolve(), Path(out).resolve()
    missing = [n for n in PROGRAM if not (package / n).exists()]
    if missing:
        raise InstallerError(f"{package} has no {', '.join(missing)}")
    found = station_data_in(package)
    if found:
        raise InstallerError(f"{package} has a station's data in it: {', '.join(found[:8])}")
    ver = package_version(package)
    compiler = compiler or iscc()
    if not compiler:
        raise InstallerError("Inno Setup 6 isn't installed (https://jrsoftware.org/isdl.php), or set RADIQ_ISCC")
    out.mkdir(parents=True, exist_ok=True)
    target = out / installer_name(ver)
    target.unlink(missing_ok=True)
    command = [compiler, "/Q", f"/DAppVersion={ver}", f"/DSource={package}", f"/DOutputDir={out}",
               f"/DOutputName={target.stem}", f"/DIcon={ROOT / 'window' / 'resources' / 'radiq.ico'}",
               str(ROOT / "tools" / "installer.iss")]
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode or not target.is_file():
        raise InstallerError(f"Inno Setup failed ({done.returncode}): {(done.stderr or done.stdout).strip()[-1500:]}")
    return target


def main():
    args = [a for a in sys.argv[1:]]
    out = ROOT / "dist"
    if "--out" in args:
        i = args.index("--out")
        out = Path(args[i + 1])
        del args[i:i + 2]
    package = Path(args[0]) if args else ROOT / "dist" / NAME
    try:
        target = build(package, out)
    except InstallerError as e:
        sys.exit(f"make_installer: {e}")
    print(f"{target} ({target.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
