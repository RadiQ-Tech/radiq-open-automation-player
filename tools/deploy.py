"""Makes a RadiQ Player release and publishes it to RadiQ's downloads on AWS S3 (as RadiQ Desktop and RadiQ
OnAir are), not GitHub.

    python tools/deploy.py              build the package and save the release in the deployment folder
    python tools/deploy.py --upload     ...and upload it (a release already saved is uploaded as it is)

The release folder, beside the project (D:\\TheCoverage\\radiq_automation_player\\deployment):

    RadiQ_Player_<version>/
        RadiQ Player/                                   the package, ready to run
        RadiQ-Player-<version>-windows.zip              what is uploaded and downloaded
        update_metadata.json                            what installed players read (Help › Check for updates)
        RadiQ_Player_<version>_Technical_Description.pdf
        RadiQ_Player_<version>_User_Guide.pdf
        RadiQ_Player_<version>_Deployment_Guide.pdf
        published.json                                  after --upload: when, and the links (checked)

Uploading: bucket radiqdownloads, folder radiqplayer/, public read; the zip first and update_metadata.json
last, so no player is told about a zip that isn't there yet. Then both are downloaded again from
https://radiqdownloads.s3.amazonaws.com/radiqplayer/ and checked (the version, the SHA-512), and the
deployment guide is written again as published. AWS keys: the usual places boto3 reads
(%USERPROFILE%\\.aws\\credentials, AWS_PROFILE / --profile, or AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY).

Other options:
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
RUNS_ON = {"windows": "Windows 10 or 11, 64-bit", "macos": "macOS 12 or later", "linux": "Linux, 64-bit"}[PLATFORM]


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


def names(ver):
    return {"folder": f"RadiQ_Player_{ver}", "zip": f"RadiQ-Player-{ver}-{PLATFORM}.zip",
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
    return {"version": ver, "date": day, "notes": notes, "commit": head, "prepared": date.today().isoformat(),
            "runs_on": RUNS_ON, "bucket": args.bucket, "prefix": args.prefix, "folder_name": n["folder"],
            "zip_name": n["zip"], "download_url": f"{base}/{n['zip']}", "metadata_url": f"{base}/update_metadata.json",
            "files": {"zip": hashes(release / n["zip"])}, "folder_size": folder_size(release / NAME),
            "published": published}


def metadata(info):
    zip_ = info["files"]["zip"]
    return {"version": info["version"], "release_date": info["date"], "release_notes": info["notes"],
            "download_url": info["download_url"], "downloads": {PLATFORM: info["download_url"]},
            "checksum": zip_["sha512"], "sha256": zip_["sha256"], "size": zip_["size"], "commit": info["commit"]}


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
    if release.exists():
        shutil.rmtree(release)
    release.mkdir(parents=True)
    shutil.copytree(package, release / NAME)
    shutil.copy2(archive, release / n["zip"])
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

    there = published_version(info["metadata_url"])
    if there and there.get("version") == ver and there.get("checksum") != meta["checksum"] and not args.force:
        fail(f"{ver} is already published with another zip: give this release a new version number")

    session = boto3.Session(profile_name=args.profile) if args.profile else boto3.Session()
    s3 = session.client("s3", region_name=args.region, endpoint_url=args.endpoint)

    def put(path, key, content_type, cache):
        extra = {"ContentType": content_type, "CacheControl": cache}
        print(f"Uploading {path.name} to s3://{args.bucket}/{key} ({path.stat().st_size / 1e6:.1f} MB)...", flush=True)
        # one PutObject (up to 5 GB; the package is ~100 MB), so S3's own error comes back as it is
        try:
            with open(path, "rb") as body:
                s3.put_object(Bucket=args.bucket, Key=key, Body=body, ACL="public-read", **extra)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "AccessControlListNotSupported":
                raise
            with open(path, "rb") as body:  # ACLs turned off: the bucket's policy makes it public
                s3.put_object(Bucket=args.bucket, Key=key, Body=body, **extra)

    try:
        put(release / info["zip_name"], f"{args.prefix}/{info['zip_name']}", "application/zip", "public, max-age=86400")
        put(meta_file, f"{args.prefix}/update_metadata.json", "application/json", "no-cache, max-age=0")
    except NoCredentialsError:
        fail("no AWS keys: put them in %USERPROFILE%\\.aws\\credentials ([default] aws_access_key_id = ... "
             "aws_secret_access_key = ...), or use --profile")
    except ClientError as e:
        fail(f"S3 refused it: {e}")

    print("Checking the links...", flush=True)
    got = published_version(info["metadata_url"])
    if not got or got.get("version") != ver or got.get("checksum") != meta["checksum"]:
        fail(f"{info['metadata_url']} doesn't give {ver} with this zip's checksum (got {got and got.get('version')})")
    sha512 = hashlib.sha512()
    with fetch(info["download_url"], timeout=300) as answer:
        for block in iter(lambda: answer.read(1 << 20), b""):
            sha512.update(block)
    if sha512.hexdigest() != meta["checksum"]:
        fail(f"{info['download_url']} downloads a file whose SHA-512 isn't the zip's")

    today = date.today().isoformat()
    (release / "published.json").write_text(json.dumps(
        {"date": today, "download_url": info["download_url"], "metadata_url": info["metadata_url"],
         "bucket": args.bucket, "prefix": args.prefix}, indent=2) + "\n", encoding="utf-8")
    write_docs(release, release_info(ver, release, args), only_deployment=True)
    print(f"\nPublished {ver} and checked:\n  {info['download_url']}\n  {info['metadata_url']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Make a RadiQ Player release and publish it to S3")
    parser.add_argument("--upload", action="store_true")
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
    if args.upload:
        upload(release, ver, args)


if __name__ == "__main__":
    main()
