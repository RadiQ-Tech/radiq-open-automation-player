"""The release tool (tools/deploy.py) with a small fake package and a fake S3 server on 9353 (nothing goes to
AWS): the release folder and its PDFs, update_metadata.json (read by the window's update check), the upload
order and public read, the links checked, published once, no keys, a bucket without ACLs, the same version
with another zip refused, the Windows installer (Inno Setup, when it is on this PC): made with the release, listed in
the metadata, uploaded before it, added to a release saved without one, refused from a folder that isn't the zip's.

    python tools/deploy_test.py
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "window"))
import deploy  # noqa: E402
import make_installer  # noqa: E402

PORT = 9353
BUCKET, PREFIX = "radiqdownloads", "radiqplayer"
BASE = f"http://127.0.0.1:{PORT}/{BUCKET}/{PREFIX}"
STORE, PUTS = {}, []
# the real Inno Setup on the fake package (a few seconds); without it, releases are saved with --no-installer
INSTALLER = deploy.PLATFORM == "windows" and make_installer.iscc() is not None
MODE = {"acl": "ok"}  # "ok", or "refused": a bucket with ACLs turned off


class FakeS3(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def answer(self, status, body=b"", kind="application/xml"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if status == 200 and self.command == "PUT":
            self.send_header("ETag", '"x"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_PUT(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        key = self.path.split("?")[0]
        if self.headers.get("x-amz-acl") and MODE["acl"] == "refused":
            return self.answer(400, b"<Error><Code>AccessControlListNotSupported</Code><Message>The bucket does not "
                                    b"allow ACLs</Message></Error>")
        STORE[key] = (body, self.headers.get("Content-Type"), self.headers.get("x-amz-meta-sha256"))
        PUTS.append({"key": key, "acl": self.headers.get("x-amz-acl"), "type": self.headers.get("Content-Type"),
                     "cache": self.headers.get("Cache-Control")})
        self.answer(200)

    def do_GET(self):
        key = self.path.split("?")[0]
        if key not in STORE:
            return self.answer(403, b"<Error><Code>AccessDenied</Code></Error>")
        body, kind, sha = STORE[key]
        self.send_response(200)
        self.send_header("Content-Type", kind or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        if sha:
            self.send_header("x-amz-meta-sha256", sha)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_HEAD = do_GET


FAKE_GH = r'''
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
if args[:2] == ["run", "list"]:
    state = os.environ["FAKE_GH_STATE"]
    print(json.dumps([{"databaseId": 77, "status": "completed" if state == "success" else "in_progress",
                       "conclusion": "success" if state == "success" else "", "headSha": os.environ["FAKE_GH_SHA"]}]))
elif args[:2] == ["run", "download"]:
    name, folder = args[args.index("--name") + 1], Path(args[args.index("--dir") + 1])
    system = name.rsplit("-", 1)[1]
    folder.mkdir(parents=True, exist_ok=True)
    import zipfile
    with zipfile.ZipFile(folder / f"RadiQ-Player-{os.environ['FAKE_GH_VERSION']}-{system}.zip", "w") as z:
        z.writestr("RadiQ Player/README.txt", "RadiQ Player " + os.environ["FAKE_GH_VERSION"])
        z.writestr("RadiQ Player/radiq-engine", system * 5000)
    setup = {"macos": "dmg", "linux": "deb"}[system]
    (folder / f"RadiQ-Player-{os.environ['FAKE_GH_VERSION']}-{system}.{setup}").write_bytes(setup.encode() * 7000)
else:
    sys.exit("fake gh: " + " ".join(args))
'''


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  ({detail})"), flush=True)
    return bool(ok)


def run(*args, keys="env", extra_env=None):
    """keys: "env" (AWS_ACCESS_KEY_ID...), "csv" (an access key CSV like RadiQ's) or None"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}
    env.update(AWS_CONFIG_FILE=str(TMP / "none"), AWS_SHARED_CREDENTIALS_FILE=str(TMP / "none"),
               AWS_EC2_METADATA_DISABLED="true", AWS_REQUEST_CHECKSUM_CALCULATION="when_required",
               PYTHONIOENCODING="utf-8")
    if keys == "env":
        env.update(AWS_ACCESS_KEY_ID="AKIATEST", AWS_SECRET_ACCESS_KEY="test-secret")
    csv_file = TMP / "accessKeys.csv"
    csv_file.write_text("﻿Access key ID,Secret access key\nAKIACSVTEST,csv-secret\n", encoding="utf-8")
    env.update(extra_env or {})
    common = ["--keys", str(csv_file if keys == "csv" else TMP / "no-keys.csv"), "--deployment", str(TMP / "deployment"), "--dist", str(TMP / "dist"), "--allow-dirty",
              "--endpoint", f"http://127.0.0.1:{PORT}", "--base-url", BASE] + ([] if INSTALLER else ["--no-installer"])
    done = subprocess.run([sys.executable, str(ROOT / "tools" / "deploy.py"), *args, *common], env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    return done.returncode, done.stdout + done.stderr


def fake_package(ver, filler=b"engine"):
    dist = TMP / "dist"
    folder = dist / deploy.NAME
    if dist.exists():
        import shutil
        shutil.rmtree(dist)
    (folder / "_internal").mkdir(parents=True)
    (folder / "README.txt").write_text(f"{deploy.NAME} {ver}\n=====\n", encoding="utf-8")
    (folder / "radiq-engine.exe").write_bytes(filler * 1000)
    (folder / "RadiQ Player.exe").write_bytes(b"window" * 1000)
    (folder / "_internal" / "python312.dll").write_bytes(b"python" * 1000)
    with zipfile.ZipFile(dist / deploy.names(ver)["zip"], "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                z.write(path, Path(deploy.NAME) / path.relative_to(folder))


def pdf_text(path):
    import pypdf
    return "\n".join(page.extract_text() for page in pypdf.PdfReader(str(path)).pages)


def main():
    global TMP
    TMP = Path(tempfile.mkdtemp(prefix="radiq-deploy-test-"))
    server = ThreadingHTTPServer(("127.0.0.1", PORT), FakeS3)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ver = deploy.version()
    n = deploy.names(ver)
    release = TMP / "deployment" / n["folder"]
    results = []

    fake_package(ver)
    code, out = run()
    files = sorted(p.name for p in release.iterdir()) if release.exists() else []
    setup_name = [n["installer"]] if INSTALLER else []
    expected = sorted([deploy.NAME, n["zip"], *setup_name, "update_metadata.json", n["technical"], n["guide"], n["deployment"]])
    results.append(check("saved: the package folder, the zip, update_metadata.json and the three PDFs",
                         code == 0 and files == expected, f"{code} {files} {out[-600:]}"))
    meta = json.loads((release / "update_metadata.json").read_text(encoding="utf-8")) if files else {}
    zip_hash = deploy.hashes(release / n["zip"]) if files else {}
    import help_windows
    notes = next((list(x[2]) for x in help_windows.RELEASES if x[0] == ver), None)
    results.append(check("update_metadata.json: version, notes, the S3 link and the zip's SHA-512, like RadiQ Desktop's",
                         meta.get("version") == ver and meta.get("release_notes") == notes
                         and meta.get("download_url") == f"{BASE}/{n['zip']}"
                         and meta.get("checksum") == zip_hash.get("sha512") and meta.get("downloads", {}).get(deploy.PLATFORM),
                         meta))
    if INSTALLER:
        setup_hash = deploy.hashes(release / n["installer"]) if files else {}
        results.append(check("the Windows installer: made from the release's folder, listed in the metadata with its SHA-512",
                             meta.get("installers", {}).get("windows") == f"{BASE}/{n['installer']}"
                             and meta.get("installer_checksums", {}).get("windows") == setup_hash.get("sha512")
                             and meta.get("download_url") == f"{BASE}/{n['zip']}", meta))
    else:
        print("(Inno Setup 6 isn't on this PC: the installer's checks are left out)")
    import updates
    info = updates.read_answer(meta) if meta else {}
    results.append(check("the window's update check reads it: the version, this system's zip, the notes",
                         info.get("version") == ver and info.get("download") == meta.get("download_url")
                         and notes and notes[0][:30] in info.get("notes", ""), info))
    results.append(check("the update check's default is RadiQ's S3 downloads, and the old GitHub address moves to it",
                         updates.DEFAULT_ADDRESS == f"https://{BUCKET}.s3.amazonaws.com/{PREFIX}/update_metadata.json"
                         and _migrated(), updates.DEFAULT_ADDRESS))

    tech = pdf_text(release / n["technical"]) if files else ""
    guide = pdf_text(release / n["guide"]) if files else ""
    dep = pdf_text(release / n["deployment"]) if files else ""
    results.append(check("technical description: the version, the pieces, timing, the data files, the API",
                         all(w in tech for w in (f"RadiQ Player {ver}", "The pieces", "Timing", "playlog.jsonl",
                                                 "/api/status", "127.0.0.1:9310")), tech[:300]))
    missing = [t for _, t, _ in help_windows.GUIDE if t not in guide]
    results.append(check("user guide: every page of the Help menu's User Guide", not missing and "support@radiq.io" in guide,
                         missing))
    results.append(check("deployment guide: the folder, the S3 link, the SHA-256, not uploaded yet",
                         n["zip"] in dep and f"{BASE}/{n['zip']}" in dep and zip_hash.get("sha256", "-")[:40] in dep.replace("\n", "")
                         and "Not uploaded yet" in dep, dep[:400]))

    code, out = run("--upload", keys=None)
    results.append(check("no AWS keys: it says so and uploads nothing",
                         code != 0 and "no AWS keys" in out and "no-keys.csv" in out and not PUTS, out[-300:]))

    code, out = run("--upload", keys="csv")
    order = [p["key"].rsplit("/", 1)[-1] for p in PUTS]
    results.append(check("with the access key CSV (as RadiQ Desktop): uploaded to radiqdownloads/radiqplayer/, the zip first, update_metadata.json last",
                         code == 0 and order == [n["zip"], *setup_name, "update_metadata.json"]
                         and all(p["key"].startswith(f"/{BUCKET}/{PREFIX}/") for p in PUTS), f"{order} {out[-500:]}"))
    results.append(check("public read, the right types, the metadata not cached",
                         all(p["acl"] == "public-read" for p in PUTS) and [p["type"] for p in PUTS] == ["application/zip", *(["application/x-msdownload"] if INSTALLER else []), "application/json"]
                         and "no-cache" in (PUTS[-1]["cache"] or ""), PUTS))
    published = json.loads((release / "published.json").read_text(encoding="utf-8")) if (release / "published.json").exists() else {}
    dep = pdf_text(release / n["deployment"])
    results.append(check("checked after the upload: published.json, the deployment guide says published and checked",
                         "Checking the links" in out and published.get("download_url") == f"{BASE}/{n['zip']}"
                         and "Published and checked" in dep and "Not uploaded yet" not in dep, f"{published} {out[-300:]}"))

    # an upload cut off after the zip: the zip isn't sent again
    (release / "published.json").unlink()
    STORE.pop(f"/{BUCKET}/{PREFIX}/update_metadata.json")
    PUTS.clear()
    code, out = run("--upload")
    results.append(check("an interrupted upload again: the zip already there (same SHA-256) isn't sent again",
                         code == 0 and "uploaded already" in out and [p["key"].rsplit("/", 1)[-1] for p in PUTS] == ["update_metadata.json"],
                         f"{PUTS} {out[-300:]}"))

    # the macOS and Linux builds from GitHub Actions (a fake gh), added to the published release
    fake_gh = TMP / "fake_gh.py"
    fake_gh.write_text(FAKE_GH, encoding="utf-8")
    meta_file = release / "update_metadata.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    meta_file.write_text(json.dumps({**meta, "commit": head}), encoding="utf-8")  # a commit GitHub could have built
    full = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    gh_env = {"RADIQ_DEPLOY_FAKE_GH": str(fake_gh), "FAKE_GH_VERSION": ver, "FAKE_GH_STATE": "in_progress",
              "FAKE_GH_SHA": full}
    PUTS.clear()
    code, out = run("--from-ci", "--upload", extra_env=gh_env)
    results.append(check("GitHub's build not finished: refused, nothing added or uploaded",
                         code != 0 and "no successful GitHub build" in out and not PUTS
                         and not (release / deploy.zip_name(ver, "linux")).exists(), out[-300:]))
    code, out = run("--from-ci", "--upload", extra_env={**gh_env, "FAKE_GH_STATE": "success"})
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    others = [deploy.zip_name(ver, s) for s in deploy.SYSTEMS if s != deploy.PLATFORM]
    setups = [deploy.installer_name(ver, s) for s in ("macos", "linux")]
    results.append(check("--from-ci: the Linux and macOS zips added, the metadata lists all three with their SHA-512",
                         code == 0 and all((release / z).exists() for z in others)
                         and sorted(meta.get("downloads", {})) == sorted(deploy.SYSTEMS)
                         and meta["checksums"]["linux"] == deploy.hashes(release / deploy.zip_name(ver, "linux"))["sha512"]
                         and meta["checksum"] == zip_hash.get("sha512"), f"{meta.get('downloads')} {out[-400:]}"))
    order = [p["key"].rsplit("/", 1)[-1] for p in PUTS]
    results.append(check("--from-ci: the .dmg and the .deb added too, in the metadata's installers with their SHA-512",
                         code == 0 and all((release / x).exists() for x in setups)
                         and meta.get("installers", {}).get("macos") == f"{BASE}/{setups[0]}"
                         and meta.get("installers", {}).get("linux") == f"{BASE}/{setups[1]}"
                         and meta["installer_checksums"]["linux"] == deploy.hashes(release / setups[1])["sha512"],
                         meta.get("installers")))
    results.append(check("uploaded: the two new zips and installers (this system's already there), the metadata last, "
                         "every link checked",
                         sorted(order[:-1]) == sorted(others + setups) and order[-1] == "update_metadata.json"
                         and all(z in out for z in others + setups) and "Published" in out, f"{order} {out[-300:]}"))
    dep = pdf_text(release / n["deployment"]).replace("\n", " ")
    linux_url = f"{BASE}/{deploy.zip_name(ver, 'linux')}"
    results.append(check("the deployment guide: each system's link and how to install on macOS and Linux",
                         all(f"{BASE}/{z}" in dep.replace(" ", "") for z in others + setups) and "macOS and Linux" in dep
                         and "sudo apt install ./" in dep and "onto Applications" in dep
                         and "Published and checked" in dep, dep[:300]))
    info = updates.read_answer(json.loads(STORE[f"/{BUCKET}/{PREFIX}/update_metadata.json"][0]))
    results.append(check("the window's update check gets this system's zip from it",
                         info["download"] == meta["downloads"][deploy.PLATFORM], info))

    code, out = run("--rebuild")
    results.append(check("a published version isn't made again (a number is never reused)",
                         code != 0 and "published already" in out, out[-300:]))

    # the same version with another zip: refused
    import shutil
    shutil.rmtree(release)
    fake_package(ver, filler=b"other!")
    PUTS.clear()
    code, out = run("--upload")
    results.append(check("the same version with another zip on S3 is refused, nothing uploaded",
                         code != 0 and "already published with another zip" in out and not PUTS, out[-300:]))

    # a bucket with ACLs turned off (its policy makes files public): uploaded without the ACL
    STORE.clear()
    MODE["acl"] = "refused"
    code, out = run("--upload")
    results.append(check("a bucket without ACLs: uploaded without one and checked",
                         code == 0 and [p["acl"] for p in PUTS] == [None] * (3 if INSTALLER else 2) and (release / "published.json").exists(),
                         f"{PUTS} {out[-400:]}"))
    # a package with a station's data in it is never released
    shutil.rmtree(TMP / "deployment")
    fake_package(ver)
    with zipfile.ZipFile(TMP / "dist" / n["zip"], "a") as z:
        z.writestr(f"{deploy.NAME}/_internal/events.json", "[]")
        z.writestr(f"{deploy.NAME}/playlog.jsonl", "")
    code, out = run()
    results.append(check("a package with data in it (events.json, playlog.jsonl) is refused, nothing saved",
                         code != 0 and "events.json" in out and "must be clean" in out
                         and not (TMP / "deployment" / n["folder"]).exists(), out[-300:]))
    if INSTALLER:
        # a release saved without the installer gets one afterwards; its zip and metadata's zip stay
        shutil.rmtree(TMP / "deployment", ignore_errors=True)
        fake_package(ver)
        code, out = run("--no-installer")
        before = json.loads((release / "update_metadata.json").read_text(encoding="utf-8")) if code == 0 else {}
        code, out = run("--installer")
        after = json.loads((release / "update_metadata.json").read_text(encoding="utf-8")) if code == 0 else {}
        results.append(check("--installer: added to a release saved without one, the zip's checksum as it was",
                             code == 0 and (release / n["installer"]).exists() and "installers" not in before
                             and after.get("checksum") == before.get("checksum") and after.get("installers"),
                             out[-300:]))
        (release / n["installer"]).unlink()
        (release / deploy.NAME / "radiq-engine.exe").write_bytes(b"changed")
        code, out = run("--installer")
        results.append(check("--installer refused from a folder that isn't what the zip holds",
                             code != 0 and "isn't what" in out and "radiq-engine.exe" in out
                             and not (release / n["installer"]).exists(), out[-300:]))
    results.append(clean_folders())
    server.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)


def clean_folders():
    """The player installed on a PC never sees development data: the engine from cargo's target folder and the
    window from the source code use "RadiQ Player (development)"; the same engine copied out (as in a package)
    and the packaged window use "RadiQ Player"."""
    import shutil
    import urllib.request
    exe = Path(os.environ.get("RADIQ_ENGINE_EXE") or ROOT / "engine" / "target" / "release" /
               ("radiq-engine.exe" if sys.platform == "win32" else "radiq-engine"))
    packaged = TMP / "pkg" / exe.name
    packaged.parent.mkdir()
    shutil.copy2(exe, packaged)
    made = {}
    for label, program in (("development", exe), ("installed", packaged)):
        home = TMP / f"home-{label}"
        home.mkdir()
        env = {**os.environ, "APPDATA": str(home), "HOME": str(home)}
        engine = subprocess.Popen([str(program), "--device", "null", "--listen", "127.0.0.1:9352"], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                urllib.request.urlopen("http://127.0.0.1:9352/api/status", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:9352/api/quit", data=b"{}", method="POST"), timeout=5)
        engine.wait(10)
        made[label] = sorted(str(p.relative_to(home)).replace("\\", "/") for p in home.rglob("config.json"))
    import window_watchdog
    saved = window_watchdog.DEVELOPMENT
    try:
        window_watchdog.DEVELOPMENT = True
        window_dev = window_watchdog.data_dir().name
        window_watchdog.DEVELOPMENT = False
        window_installed = window_watchdog.data_dir().name
    finally:
        window_watchdog.DEVELOPMENT = saved
    dev_ok = made["development"] and all("development" in m or "-dev" in m for m in made["development"])
    installed_ok = made["installed"] and not any("development" in m or "-dev" in m for m in made["installed"])
    return check("development copies keep their own data folder: the engine from target/, the window from source; "
                 "the installed player's is never touched",
                 dev_ok and installed_ok and window_dev in ("RadiQ Player (development)", "radiq-player-dev")
                 and window_installed in ("RadiQ Player", "radiq-player"), (made, window_dev, window_installed))


def _migrated():
    import options
    import updates
    path = TMP / "window.json"
    path.write_text(json.dumps({"update_address": updates.OLD_ADDRESS}), encoding="utf-8")
    moved = options.load_window_settings(path)["update_address"] == updates.DEFAULT_ADDRESS
    path.write_text(json.dumps({"update_address": "https://example.com/u.json"}), encoding="utf-8")
    kept = options.load_window_settings(path)["update_address"] == "https://example.com/u.json"
    return moved and kept


if __name__ == "__main__":
    main()
