"""RadiQ connection (Options › RadiQ connection) against the engine (--device null, port 9347, a temp data folder):
the port, other PCs allowed, the password (never given back), RadiQ Desktop's last contact (its adapter sends
X-RadiQ-Client) and a refused one, wrong values refused, a new port used after a restart; then the window's page
(hidden): the status, the password set from it (the window's own calls go on with it), a new port restarting the engine.

    python tools/connection_test.py [--log]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check  # noqa: E402

PORT = 9347
NEW_PORT = 9346
DATA_NAME = "RadiQ Player (development)"
KEEP = []


def call(method, path, body=None, port=PORT, key=None, radiq=False):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if key:
        headers["X-RadiQ-Key"] = key
    if radiq:
        headers["X-RadiQ-Client"] = "RadiQ Desktop"
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def start(data, listen=True):
    args = [str(EXE), "--device", "null", "--data-dir", str(data)] + (["--listen", f"127.0.0.1:{PORT}"] if listen else [])
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_up(port, key=None):
    for _ in range(100):
        try:
            call("GET", "/status", port=port, key=key)
            return True
        except Exception:
            time.sleep(0.1)
    return False


def engine_checks(data, results):
    code, c = call("GET", "/connection")
    results.append(check("at first: the port, this PC only, no password, RadiQ not in touch yet",
                         code == 200 and c["port"] == PORT and c["allow_network"] is False and c["password_set"] is False
                         and c["radiq"] is None and c["restart_needed"] is False, c))
    call("GET", "/status")   # the window's own calls don't count as RadiQ
    code, _ = call("GET", "/events", radiq=True)
    c = call("GET", "/connection")[1]
    results.append(check("RadiQ Desktop's request (X-RadiQ-Client) is its last contact: when, from this PC",
                         code == 200 and c["radiq"] and c["radiq"]["from"] == "127.0.0.1" and c["radiq"]["refused"] is False
                         and c["radiq"]["seconds_ago"] < 5, c["radiq"]))
    adapter = (ROOT / "integration" / "radiq_desktop" / "RadiqPlayer" / "radiq_player.py").read_text(encoding="utf-8")
    results.append(check("...the RadiQ Desktop adapter sends it", "'X-RadiQ-Client': 'RadiQ Desktop'" in adapter))

    code, c = call("POST", "/connection", {"password": "studio 1"})
    unanswered, _ = call("GET", "/status")
    with_key, _ = call("GET", "/status", key="studio 1")
    results.append(check("a password set applies at once (without it: 401; with it: answered); never given back",
                         code == 200 and c["password_set"] is True and unanswered == 401 and with_key == 200
                         and "studio 1" not in json.dumps(call("GET", "/connection", key="studio 1")[1]), (code, unanswered, with_key)))
    code, _ = call("GET", "/events", radiq=True)
    c = call("GET", "/connection", key="studio 1")[1]
    refused = code == 401 and c["radiq"]["refused"] is True
    call("GET", "/events", radiq=True, key="studio 1")
    c = call("GET", "/connection", key="studio 1")[1]
    results.append(check("RadiQ without the password: refused and shown so; with it: in touch again",
                         refused and c["radiq"]["refused"] is False, c["radiq"]))
    config = json.loads((data / "config.json").read_text(encoding="utf-8"))
    results.append(check("...kept in config.json", config.get("password") == "studio 1", config.get("password")))

    bad = [call("POST", "/connection", body, key="studio 1")[0] for body in
           ({"port": 80}, {"port": 70000}, {"port": "x"}, {"allow_network": "yes"}, {"password": " padded "}, {"password": 5})]
    results.append(check("wrong values refused (port 80 or 70000 or text, allow_network not true/false, a padded password)",
                         bad == [400] * 6, bad))

    code, c = call("POST", "/connection", {"allow_network": True}, key="studio 1")
    network = c["listen"] == f"0.0.0.0:{PORT}" and c["allow_network"] is True and c["restart_needed"] is True
    code, c = call("POST", "/connection", {"allow_network": False, "port": NEW_PORT}, key="studio 1")
    results.append(check("other PCs allowed: 0.0.0.0 (at the next start); a new port too, the old one in use until then",
                         network and c["listen"] == f"127.0.0.1:{NEW_PORT}" and c["listening_on"] == f"127.0.0.1:{PORT}"
                         and c["restart_needed"] is True and c["port"] == NEW_PORT, c))


def window_checks(appdata, data, results):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["APPDATA"] = str(appdata)
    (appdata / DATA_NAME).mkdir(parents=True)
    (appdata / DATA_NAME / "window.json").write_text(json.dumps({"show_splash": False}))
    sys.path.insert(0, str(ROOT / "window"))
    import radiq_player_window as w
    import theme
    theme.use("dark")
    from PyQt6.QtWidgets import QApplication, QMessageBox
    app = QApplication(sys.argv)
    w.StudioWindow.start_engine = lambda self: None   # never start a real engine
    # this PC's real start-at-logon entries are never touched: Options' Save applies Start with Windows
    w.window_at_logon = lambda name=None: False
    w.set_window_at_logon = lambda on, name=None: None
    w.StudioWindow.set_start_with_windows = lambda self, on: self.start_with_windows.setChecked(False)
    w.StudioWindow.show_start_with_windows = lambda self: self.start_with_windows.setChecked(False)
    told = []   # a message box would wait for a click (hidden): noted instead
    QMessageBox.warning = lambda parent, title, text, *a, **k: told.append(text)
    QMessageBox.information = lambda parent, title, text, *a, **k: told.append(text)
    window = w.StudioWindow(f"http://127.0.0.1:{NEW_PORT}", "studio 1",
                            w.options.load_window_settings(appdata / DATA_NAME / "window.json"))

    def wait(condition, seconds=6.0):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.03)
        return False

    dialog = w.options.OptionsDialog(window, "RadiQ connection")
    loaded = wait(lambda: dialog.connection is not None and "Not connected" in dialog.radiq_status.text())
    shown = (dialog.page_title.text() == "RadiQ connection" and dialog.radiq_port.value() == NEW_PORT
             and not dialog.radiq_network.isChecked() and "Set" in dialog.radiq_password.placeholderText()
             and dialog.radiq_address.text() == "127.0.0.1")
    results.append(check("the page: the port, this PC's address, a password set (hidden), RadiQ not connected yet",
                         loaded and shown, (dialog.radiq_status.text(), dialog.radiq_port.value(), dialog.radiq_address.text())))
    call("GET", "/events", port=NEW_PORT, radiq=True, key="studio 1")
    connected = wait(lambda: "Connected: RadiQ Desktop" in dialog.radiq_status.text(), 5.0)
    results.append(check("...RadiQ Desktop in touch: \"Connected\" with its last contact, kept up to date", connected,
                         dialog.radiq_status.text()))
    dialog.radiq_network.setChecked(True)
    addresses = dialog.this_pc_addresses()
    results.append(check("...other PCs ticked: this PC's network address shown for RadiQ on another PC",
                         all(a in dialog.radiq_address.text() for a in addresses) and "127.0.0.1" in dialog.radiq_address.text(),
                         dialog.radiq_address.text()))
    dialog.radiq_network.setChecked(False)

    # a new password typed and saved: the engine takes it, the window's calls go on with it
    dialog.radiq_password.setText("studio 2")
    dialog.password_edited("studio 2")
    dialog.apply(False)
    took = wait(lambda: window.api.key == "studio 2", 5.0)
    answered = []
    window.api.call("GET", "/status", done=lambda payload, error: answered.append(error is None))
    wait(lambda: bool(answered), 5.0)
    results.append(check("a new password from the page: the engine takes it, the window's own calls use it",
                         took and answered == [True] and call("GET", "/status", port=NEW_PORT, key="studio 2")[0] == 200,
                         (window.api.key, answered, told)))

    # a new port: asked first; No keeps the old one; Yes saves it and restarts the engine
    restarted = []
    window.restart_engine = lambda ask=True: restarted.append(ask)
    real_question = QMessageBox.question
    QMessageBox.question = lambda *a, **k: QMessageBox.StandardButton.No
    dialog.radiq_port.setValue(PORT)
    dialog.apply(False)
    wait(lambda: False, 0.5)
    kept = call("GET", "/connection", port=NEW_PORT, key="studio 2")[1]["port"] == NEW_PORT and dialog.radiq_port.value() == NEW_PORT
    QMessageBox.question = lambda *a, **k: QMessageBox.StandardButton.Yes
    dialog.radiq_port.setValue(PORT)
    dialog.apply(False)
    wait(lambda: bool(restarted), 5.0)
    QMessageBox.question = real_question
    saved = call("GET", "/connection", port=NEW_PORT, key="studio 2")[1]
    results.append(check("a new port from the page: No keeps the old one; Yes saves it and restarts the engine",
                         kept and saved["port"] == PORT and restarted == [False], (kept, saved["port"], restarted)))
    config = json.loads((data / "config.json").read_text(encoding="utf-8"))
    results.append(check("...the window's address after the restart comes from config.json",
                         w.configured_api(config) == f"http://127.0.0.1:{PORT}", w.configured_api(config)))
    # removed: no password again
    dialog.password_removed()
    dialog.apply(False)
    wait(lambda: window.api.key is None, 5.0)
    c = call("GET", "/connection", port=NEW_PORT)
    results.append(check("Remove: no password (anyone on this PC), the window without a key",
                         c[0] == 200 and c[1]["password_set"] is False and window.api.key is None, c))
    dialog.close()
    KEEP.append(dict(locals()))   # Qt objects kept until os._exit (freeing them could crash in Qt's teardown)


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_connection_"))
    data = work / "data"
    data.mkdir()
    engine = start(data)
    results = []
    try:
        wait_up(PORT)
        engine_checks(data, results)
        engine.kill()
        engine.wait()
        engine = start(data, listen=False)   # its own config.json now: the new port
        up = wait_up(NEW_PORT, key="studio 1")
        c = call("GET", "/connection", port=NEW_PORT, key="studio 1")[1] if up else {}
        results.append(check("restarted: it answers on the new port, the change in use",
                             up and c.get("listening_on") == f"127.0.0.1:{NEW_PORT}" and c.get("restart_needed") is False
                             and c.get("radiq") is None, c))
        window_checks(work / "appdata", data, results)
    finally:
        engine.kill()
        engine.wait()
        if "--log" in sys.argv:
            print((data / "engine.log").read_text(encoding="utf-8", errors="replace")[-3000:])
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    sys.stdout.flush()
    os._exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
