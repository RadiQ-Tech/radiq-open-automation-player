"""Makes a RadiQ Player release and publishes it to RadiQ's downloads on AWS S3 (as RadiQ Desktop and RadiQ
OnAir are), not GitHub.

    python tools/deploy.py              build the package and save the release in the deployment folder
    python tools/deploy.py --upload     ...and upload it (a release already saved is uploaded as it is)

The release folder, beside the project (D:\\TheCoverage\\radiq_automation_player\\deployment):

    RadiQ_Player_<version>/
        RadiQ Player/                                   the package, ready to run
        RadiQ-Player-<version>-windows.zip              what is uploaded and downloaded (and what updates install)
        RadiQ-Player-<version>-windows-setup.exe        the installer, made from the same folder (Inno Setup)
        RadiQ-Player-<version>-macos.dmg, -linux.deb    with --from-ci: the macOS and Linux installers GitHub made
        update_metadata.json                            what installed players read (Help › Check for updates)
        RadiQ_Player_<version>_Technical_Description.pdf
        RadiQ_Player_<version>_User_Guide.pdf
        RadiQ_Player_<version>_Deployment_Guide.pdf
        published.json                                  after --upload: when, and the links (checked)

Uploading: bucket radiqdownloads, folder radiqplayer/, public read; the zips and the installers first and
update_metadata.json last, so no player is told about a zip that isn't there yet. Then both are downloaded again from
https://radiqdownloads.s3.amazonaws.com/radiqplayer/ and checked (the version, the SHA-512), and the
deployment guide is written again as published. AWS keys: as RadiQ Desktop's upload (its
deployments\\release_tools\\upload_release.py), D:\\TheCoverage\\abbas_accessKeys.csv (--keys), unless boto3 has
keys of its own (AWS_PROFILE / --profile, %USERPROFILE%\\.aws\\credentials, AWS_ACCESS_KEY_ID...). For a weak
connection: 15 retries, 8 MB parts two at a time, and a zip already uploaded (same SHA-256) isn't sent again.

Other options:
    --from-ci [RUN_ID]  add the Linux and macOS zips (and their .deb / .dmg) GitHub Actions built from the release's commit (gh; the
                        successful run of the build workflow, or that run), to the folder and the metadata;
                        a build of a later commit is taken when only tests and notes changed since
    --accept-changes    ...or when other files changed too (after checking they don't change the player)
    --installer         make the Windows installer for a release saved without one (a published one too: it is made
                        from the release's own folder, checked file by file against its zip, which stays as it is)
    --no-installer      save a release without the installer (when Inno Setup 6 isn't on this PC)
    --skip-build        use dist/ as it is (tools/make_package.py made it) instead of building
    --rebuild           make the release folder again even if it exists (not after it is published)
    --allow-dirty       build even with changes not committed (the commit is then marked "+changes")
    --force             upload even if S3 already has this version with another zip (never for stations)
    --deployment DIR, --dist DIR, --bucket, --prefix, --region, --profile, --endpoint URL, --base-url URL
                        (--endpoint and --base-url are for tests: a fake S3 server)

A version's notes come from RELEASES in window/help_windows.py; a version without notes isn't released.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "window"))

NAME = "RadiQ Player"
BUCKET = "radiqdownloads"
PREFIX = "radiqplayer"
PLATFORM = "windows" if sys.platform == "win32" else "macos" if sys.platform == "darwin" else "linux"
SYSTEMS = ("windows", "linux", "macos")
RUNS = {"windows": "Windows 10 or 11, 64-bit", "linux": "Linux, 64-bit (Ubuntu 22.04 or later)",
        "macos": "macOS 11 or later, Apple silicon (M1 or newer)"}


def fail(message):
    sys.exit(f"deploy: {message}")


def version():
    text = (ROOT / "engine" / "Cargo.toml").read_text(encoding="utf-8")
    return re.search(r'^version = "([^"]+)"', text, re.M).group(1)


def release_notes(ver):
    import help_windows
    for v, day, notes in help_windows.RELEASES:
        if v == ver:
            return day, list(notes)
    fail(f"no release notes for {ver}: add it to RELEASES in window/help_windows.py first")


def commit(allow_dirty):
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    head = git("rev-parse", "--short", "HEAD") or "unknown"
    if git("status", "--porcelain", "--untracked-files=no"):
        if not allow_dirty:
            fail("there are changes not committed: commit them first (or --allow-dirty)")
        head += "+changes"
    return head


def hashes(path):
    sha256, sha512 = hashlib.sha256(), hashlib.sha512()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            sha256.update(block)
            sha512.update(block)
    return {"size": path.stat().st_size, "sha256": sha256.hexdigest(), "sha512": sha512.hexdigest()}


def folder_size(folder):
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


# A station's data (settings, schedule, queue, play log, jingles, library, logs, recordings...): kept in the data
# folder, never in a package. A release is refused if any of it is inside.
DATA_FILES = {"config.json", "events.json", "queue.json", "state.json", "carts.json", "music.json", "songs.json",
              "plans.json", "cues.json", "library.json", "loudness.json", "window.json", "window_watchdog.json",
              "playlog.jsonl", "engine.log", "window.log", "engine.lock", "watchdog.lock", "window.alive"}
DATA_EXTENSIONS = (".jsonl", ".log", ".lock", ".alive", ".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac",
                   ".m3u", ".m3u8", ".pls", ".db", ".sqlite", ".csv", ".pem", ".ppk")


def station_data_in(archive):
    """The files in a package zip that look like a station's data, not the program."""
    import zipfile
    with zipfile.ZipFile(archive) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
    return [n for n in names if n.rsplit("/", 1)[-1].lower() in DATA_FILES
            or n.lower().endswith(DATA_EXTENSIONS) or "/voicetracks/" in n.lower()]


def must_be_clean(archive):
    found = station_data_in(archive)
    if found:
        fail(f"{Path(archive).name} has data in it, not only the program: {', '.join(found[:8])}"
             f"{' ...' if len(found) > 8 else ''}. A package must be clean: build it again")


def zip_name(ver, system=PLATFORM):
    return f"RadiQ-Player-{ver}-{system}.zip"


def installer_name(ver, system="windows"):
    """make_installer.installer_name (Windows), make_unix_installer.installer_name (the .dmg, the .deb)."""
    return {"windows": f"RadiQ-Player-{ver}-windows-setup.exe", "macos": f"RadiQ-Player-{ver}-macos.dmg",
            "linux": f"RadiQ-Player-{ver}-linux.deb"}[system]


INSTALLER_TYPES = {"windows": "application/x-msdownload", "macos": "application/x-apple-diskimage",
                   "linux": "application/vnd.debian.binary-package"}


def names(ver):
    return {"folder": f"RadiQ_Player_{ver}", "zip": zip_name(ver), "installer": installer_name(ver),
            "technical": f"RadiQ_Player_{ver}_Technical_Description.pdf",
            "guide": f"RadiQ_Player_{ver}_User_Guide.pdf", "deployment": f"RadiQ_Player_{ver}_Deployment_Guide.pdf"}


def release_info(ver, release, args, head=None):
    n = names(ver)
    day, notes = release_notes(ver)
    base = args.base_url.rstrip("/")
    published = None
    if (release / "published.json").exists():
        published = json.loads((release / "published.json").read_text(encoding="utf-8")).get("date")
    if head is None:  # a saved release: its commit is in its metadata
        head = json.loads((release / "update_metadata.json").read_text(encoding="utf-8")).get("commit", "unknown")
    systems = {}
    for system in SYSTEMS:  # this PC's zip, and those GitHub built for the other systems (--from-ci)
        path = release / zip_name(ver, system)
        if path.exists():
            systems[system] = {"name": path.name, "url": f"{base}/{path.name}", "runs_on": RUNS[system], **hashes(path)}
    installers = {}  # Windows' setup made here, the .dmg and the .deb GitHub made (--from-ci)
    for system in SYSTEMS:
        name = installer_name(ver, system)
        if (release / name).exists():
            installers[system] = {"name": name, "url": f"{base}/{name}", **hashes(release / name)}
    installer = installers.get("windows")
    return {"version": ver, "date": day, "notes": notes, "commit": head, "prepared": date.today().isoformat(),
            "installer": installer, "installers": installers,
            "runs_on": "; ".join(v["runs_on"] for v in systems.values()), "systems": systems, "bucket": args.bucket, "prefix": args.prefix, "folder_name": n["folder"],
            "zip_name": n["zip"], "download_url": f"{base}/{n['zip']}", "metadata_url": f"{base}/update_metadata.json",
            "files": {"zip": hashes(release / n["zip"])}, "folder_size": folder_size(release / NAME),
            "published": published}


def metadata(info):
    zip_ = info["files"]["zip"]
    systems = info["systems"]
    return {"version": info["version"], "release_date": info["date"], "release_notes": info["notes"],
            "download_url": info["download_url"], "downloads": {k: v["url"] for k, v in systems.items()},
            "checksum": zip_["sha512"], "checksums": {k: v["sha512"] for k, v in systems.items()},
            "sha256": zip_["sha256"], "size": zip_["size"], "commit": info["commit"],
            # the installers, for new PCs (an installed Windows player updates from the zip above, in place; macOS and
            # Linux players open their installer's link)
            **({"installers": {k: v["url"] for k, v in info["installers"].items()},
                "installer_checksums": {k: v["sha512"] for k, v in info["installers"].items()}}
               if info.get("installers") else {})}


def folder_matches_zip(folder, archive):
    """The files that differ between the package folder and its zip (none: the same program)."""
    import zipfile
    differ = []
    with zipfile.ZipFile(archive) as z:
        inside = {n.split("/", 1)[1]: n for n in z.namelist() if not n.endswith("/") and "/" in n}
        here = {p.relative_to(folder).as_posix(): p for p in Path(folder).rglob("*") if p.is_file()}
        differ += sorted(set(inside) ^ set(here))
        for name in sorted(set(inside) & set(here)):
            with z.open(inside[name]) as f:
                if hashlib.sha256(f.read()).hexdigest() != hashlib.sha256(here[name].read_bytes()).hexdigest():
                    differ.append(name)
    return differ


def make_installer(release, ver):
    """The Windows installer, made from the release's own folder into it (Inno Setup 6, tools/installer.iss)."""
    import make_installer as maker
    n = names(ver)
    differ = folder_matches_zip(release / NAME, release / n["zip"])
    if differ:
        fail(f"{release / NAME} isn't what {n['zip']} holds ({', '.join(differ[:6])}): the installer must hold the "
             "released program")
    print("Making the Windows installer (Inno Setup)...", flush=True)
    try:
        made = maker.build(release / NAME, release)
    except maker.InstallerError as e:
        fail(f"{e} (or --no-installer)")
    if made.name != n["installer"]:
        fail(f"the installer is {made.name}, not {n['installer']}")
    return made


def add_installer(release, ver, args):
    """--installer: an installer for a release saved (or published) without one; its zip and notes stay."""
    meta_file = release / "update_metadata.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    if (release / names(ver)["installer"]).exists():
        print(f"{names(ver)['installer']} is in the release already")
    else:
        make_installer(release, ver)
    info = release_info(ver, release, args)
    if meta.get("checksum") != info["files"]["zip"]["sha512"]:
        fail("update_metadata.json doesn't match this release's zip")
    meta_file.write_text(json.dumps(metadata(info), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_docs(release, info, only_deployment=True)
    print(f"Added {names(ver)['installer']} to {release}")


def from_ci(release, ver, args):
    """Adds the Linux and macOS zips GitHub Actions built from the release's own commit (the build workflow's
    artifacts RadiQ-Player-linux and RadiQ-Player-macos) to the release folder and its update_metadata.json."""
    meta_file = release / "update_metadata.json"
    commit_ = json.loads(meta_file.read_text(encoding="utf-8")).get("commit", "")
    if not re.fullmatch(r"[0-9a-f]{7,40}", commit_):
        fail(f"the release was built from {commit_!r}, not a commit GitHub has built")

    def run(*cmd):
        if cmd[0] == "gh" and os.environ.get("RADIQ_DEPLOY_FAKE_GH"):  # tools/deploy_test.py: a fake GitHub
            cmd = (sys.executable, os.environ["RADIQ_DEPLOY_FAKE_GH"], *cmd[1:])
        done = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if done.returncode:
            fail(f"{' '.join(cmd[:3])}: {(done.stderr or done.stdout).strip()[:400]}")
        return done.stdout.strip()

    full = run("git", "rev-parse", commit_)

    def same_app(sha):
        """The release's commit, or a later one that changes only tests and notes (a fix to a test that stopped
        GitHub's build before it packaged). Anything else needs --accept-changes."""
        if sha == full:
            return True
        if subprocess.run(["git", "merge-base", "--is-ancestor", full, sha], cwd=ROOT).returncode:
            return False
        changed = run("git", "diff", "--name-only", full, sha).splitlines()
        app = [f for f in changed if not f.startswith(("tools/", "docs/", ".github/")) and not f.endswith(".md")]
        if app and not args.accept_changes:
            fail(f"GitHub's build is of {sha[:7]}, which changes {', '.join(app)} since the release ({commit_}): "
                 "if those are only tests, --accept-changes; else make a new version")
        print(f"Using GitHub's build of {sha[:7]}: since {commit_} only {', '.join(changed)} changed", flush=True)
        return True

    run_id = args.from_ci
    if run_id == "auto":
        runs = json.loads(run("gh", "run", "list", "--workflow", "build.yml", "--branch", "main", "--limit", "30",
                              "--json", "databaseId,status,conclusion,headSha"))
        mine = [r for r in runs if r["headSha"] == full]
        done = [r for r in runs if r["status"] == "completed" and r["conclusion"] == "success"
                and (r["headSha"] == full or not subprocess.run(["git", "merge-base", "--is-ancestor", full, r["headSha"]],
                                                                 cwd=ROOT, capture_output=True).returncode)]
        if not done:
            states = ", ".join(f"{r['status']} {r['conclusion'] or ''}".strip() for r in mine) or "none"
            fail(f"no successful GitHub build of {commit_} (or after it) yet ({states}): wait for it, or push the commit")
        same_app(done[0]["headSha"])  # the newest
        run_id = str(done[0]["databaseId"])
    else:
        head = json.loads(run("gh", "run", "view", run_id, "--json", "headSha,conclusion"))
        if head["conclusion"] != "success" or not same_app(head["headSha"]):
            fail(f"run {run_id} is {head['conclusion']} for {head['headSha'][:7]}, not a successful build of {commit_}")
    import tempfile
    added = []
    with tempfile.TemporaryDirectory(prefix="radiq-ci-") as tmp:
        for system in SYSTEMS:
            if system == PLATFORM:
                continue
            print(f"Downloading the {system} build from GitHub (run {run_id})...", flush=True)
            run("gh", "run", "download", run_id, "--name", f"RadiQ-Player-{system}", "--dir", str(Path(tmp) / system))
            got = Path(tmp) / system / zip_name(ver, system)
            if not got.exists():
                found = [x.name for x in (Path(tmp) / system).iterdir()]
                fail(f"GitHub's {system} build has {found}, not {got.name}")
            must_be_clean(got)
            setup = Path(tmp) / system / installer_name(ver, system)  # the .dmg / .deb, when the build made one
            for new in [got] + ([setup] if setup.exists() else []):
                target = release / new.name
                if target.exists() and hashes(target)["sha512"] != hashes(new)["sha512"]:
                    fail(f"{target.name} is in the release already, a different file")
                shutil.copy2(new, target)
                added.append(new.name)
    info = release_info(ver, release, args)
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    if meta.get("checksum") != info["files"]["zip"]["sha512"]:
        fail("update_metadata.json doesn't match this release's zip")
    meta_file.write_text(json.dumps(metadata(info), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_docs(release, info)
    print(f"Added {', '.join(added)} to {release}")


def write_docs(release, info, only_deployment=False):
    import deploy_docs
    n = names(info["version"])
    if not only_deployment:
        deploy_docs.technical(release / n["technical"], info)
        deploy_docs.user_guide(release / n["guide"], info)
    deploy_docs.deployment(release / n["deployment"], info)


def save(ver, args):
    """Builds (unless --skip-build) and saves the release folder."""
    n = names(ver)
    release = args.deployment / n["folder"]
    if (release / "published.json").exists():
        fail(f"{ver} is published already ({release}): give the new release its own version number")
    head = commit(args.allow_dirty)
    if not args.skip_build:
        subprocess.run([sys.executable, str(ROOT / "tools" / "make_package.py")], cwd=ROOT, check=True)
    package, archive = args.dist / NAME, args.dist / n["zip"]
    if not package.is_dir() or not archive.is_file():
        fail(f"no package for {ver} in {args.dist} (run tools/make_package.py, or leave out --skip-build)")
    readme = (package / "README.txt").read_text(encoding="utf-8").splitlines()[0].strip() if (package / "README.txt").exists() else ""
    if readme != f"{NAME} {ver}":
        fail(f"{package} is not {ver} (its README says {readme!r}): build it again")
    must_be_clean(archive)
    if release.exists():
        shutil.rmtree(release)
    release.mkdir(parents=True)
    shutil.copytree(package, release / NAME)
    shutil.copy2(archive, release / n["zip"])
    if PLATFORM == "windows" and not args.no_installer:
        make_installer(release, ver)
    (release / "update_metadata.json").write_text("{}", encoding="utf-8")  # for release_info; written below
    info = release_info(ver, release, args, head)
    (release / "update_metadata.json").write_text(json.dumps(metadata(info), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_docs(release, info)
    print(f"\nSaved {release}")
    for path in sorted(release.iterdir()):
        print(f"  {path.name}{'/' if path.is_dir() else ''}")
    return release


def fetch(url, timeout=60):
    request = urllib.request.Request(url, headers={"User-Agent": f"RadiQ-Player-deploy", "Cache-Control": "no-cache"})
    return urllib.request.urlopen(request, timeout=timeout)


def published_version(url):
    """What S3 has now: its update_metadata.json, or None when there is none yet."""
    try:
        with fetch(f"{url}?check={os.getpid()}") as answer:
            return json.loads(answer.read())
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):  # S3 says 403 for a missing file when listing isn't public
            return None
        raise


def s3_client(args):
    """boto3's own keys if it has some (AWS_PROFILE, ~/.aws, ...), else the access key CSV RadiQ's releases
    use (D:\\TheCoverage\\abbas_accessKeys.csv, as RadiQ Desktop's upload_release.py). The keys are never printed."""
    import boto3
    from botocore.config import Config
    session = boto3.Session(profile_name=args.profile) if args.profile else boto3.Session()
    keys = {}
    if session.get_credentials() is None and args.keys.exists():
        import csv
        with open(args.keys, encoding="utf-8-sig", newline="") as f:
            row = next(csv.DictReader(f), None) or {}
        values = list(row.values())
        key_id = row.get("Access key ID") or (values[0] if values else "")
        secret = row.get("Secret access key") or (values[1] if len(values) > 1 else "")
        if not key_id or not secret:
            fail(f"{args.keys} has no access key ID and secret")
        keys = {"aws_access_key_id": key_id.strip(), "aws_secret_access_key": secret.strip()}
    config = Config(retries={"max_attempts": 15, "mode": "adaptive"}, connect_timeout=30, read_timeout=120)
    return session.client("s3", region_name=args.region, endpoint_url=args.endpoint, config=config, **keys)


def upload(release, ver, args):
    try:
        import boto3
        from botocore.exceptions import ClientError, NoCredentialsError
    except ImportError:
        fail("boto3 is needed to upload: python -m pip install boto3")
    info = release_info(ver, release, args)
    meta_file = release / "update_metadata.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    if meta.get("download_url") != info["download_url"]:
        fail(f"update_metadata.json points to {meta.get('download_url')}, not {info['download_url']}: --rebuild it")

    for system in info["systems"].values():  # checked again just before anything goes out
        must_be_clean(release / system["name"])
    there = published_version(info["metadata_url"])
    if there and there.get("version") == ver and there.get("checksum") != meta["checksum"] and not args.force:
        fail(f"{ver} is already published with another zip: give this release a new version number")

    from boto3.exceptions import S3UploadFailedError
    from boto3.s3.transfer import TransferConfig
    s3 = s3_client(args)
    # as RadiQ Desktop's release_tools/upload_release.py: a weak connection, so small parts, few at a time
    transfer = TransferConfig(multipart_threshold=8 << 20, multipart_chunksize=8 << 20, max_concurrency=2)

    def put(path, key, content_type, cache, sha256=None):
        if sha256:  # the same zip already there from an earlier, interrupted run: not sent again
            try:
                if s3.head_object(Bucket=args.bucket, Key=key).get("Metadata", {}).get("sha256") == sha256:
                    print(f"{path.name} is uploaded already", flush=True)
                    return
            except ClientError:
                pass
        extra = {"ContentType": content_type, "CacheControl": cache, **({"Metadata": {"sha256": sha256}} if sha256 else {})}
        print(f"Uploading {path.name} to s3://{args.bucket}/{key} ({path.stat().st_size / 1e6:.1f} MB)...", flush=True)
        try:
            s3.upload_file(str(path), args.bucket, key, ExtraArgs={**extra, "ACL": "public-read"}, Config=transfer)
        except S3UploadFailedError as e:
            if "AccessControlListNotSupported" not in str(e):
                raise
            # ACLs turned off: the bucket's policy makes it public
            s3.upload_file(str(path), args.bucket, key, ExtraArgs=extra, Config=transfer)

    try:
        for system in info["systems"].values():  # every system's zip before the metadata that points to them
            put(release / system["name"], f"{args.prefix}/{system['name']}", "application/zip", "public, max-age=86400",
                sha256=system["sha256"])
        for system, setup in info["installers"].items():  # before the metadata that points to them
            put(release / setup["name"], f"{args.prefix}/{setup['name']}", INSTALLER_TYPES[system],
                "public, max-age=86400", sha256=setup["sha256"])
        put(meta_file, f"{args.prefix}/update_metadata.json", "application/json", "no-cache, max-age=0")
    except NoCredentialsError:
        fail(f"no AWS keys: none set up for boto3 and no {args.keys}")
    except (ClientError, S3UploadFailedError) as e:
        fail(f"S3 refused it: {e}")

    print("Checking the links...", flush=True)
    got = published_version(info["metadata_url"])
    if not got or got.get("version") != ver or got.get("checksum") != meta["checksum"]:
        fail(f"{info['metadata_url']} doesn't give {ver} with this zip's checksum (got {got and got.get('version')})")
    for system in list(info["systems"].values()) + list(info["installers"].values()):
        sha512 = hashlib.sha512()
        with fetch(system["url"], timeout=600) as answer:
            for block in iter(lambda: answer.read(1 << 20), b""):
                sha512.update(block)
        if sha512.hexdigest() != system["sha512"]:
            fail(f"{system['url']} downloads a file whose SHA-512 isn't {system['name']}'s")
    if got.get("downloads") != meta.get("downloads"):
        fail(f"{info['metadata_url']} doesn't list every system's download")

    today = date.today().isoformat()
    (release / "published.json").write_text(json.dumps(
        {"date": today, "download_url": info["download_url"], "metadata_url": info["metadata_url"],
         "bucket": args.bucket, "prefix": args.prefix}, indent=2) + "\n", encoding="utf-8")
    write_docs(release, release_info(ver, release, args), only_deployment=True)
    links = "\n  ".join([v["url"] for v in info["systems"].values()]
                        + [v["url"] for v in info["installers"].values()] + [info["metadata_url"]])
    print(f"\nPublished {ver} and checked:\n  {links}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Make a RadiQ Player release and publish it to S3")
    parser.add_argument("--upload", action="store_true")
    parser.add_argument("--from-ci", nargs="?", const="auto", metavar="RUN_ID")
    parser.add_argument("--accept-changes", action="store_true")
    parser.add_argument("--installer", action="store_true")
    parser.add_argument("--no-installer", action="store_true")
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--allow-dirty", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--deployment", type=Path, default=ROOT.parent / "deployment")
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    parser.add_argument("--bucket", default=BUCKET)
    parser.add_argument("--prefix", default=PREFIX)
    parser.add_argument("--region", default=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1")
    parser.add_argument("--profile")
    parser.add_argument("--keys", type=Path, default=ROOT.parents[1] / "abbas_accessKeys.csv")
    parser.add_argument("--endpoint")
    parser.add_argument("--base-url")
    args = parser.parse_args(argv)
    args.prefix = args.prefix.strip("/")
    args.base_url = args.base_url or f"https://{args.bucket}.s3.amazonaws.com/{args.prefix}"

    ver = version()
    release_notes(ver)  # before building: a version without notes isn't released
    release = args.deployment / names(ver)["folder"]
    if args.rebuild or not (release / "update_metadata.json").exists():
        release = save(ver, args)
    else:
        print(f"{release} is saved already (--rebuild to make it again)")
    if args.installer:
        add_installer(release, ver, args)
    if args.from_ci:
        from_ci(release, ver, args)
    if args.upload:
        upload(release, ver, args)


if __name__ == "__main__":
    main()
