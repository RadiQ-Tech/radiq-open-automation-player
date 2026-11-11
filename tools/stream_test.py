"""Streaming against the engine (--device null, port 9383, a temp data folder) with fake Icecast and
Shoutcast servers on this PC (ports 9380-9382): the source login, MP3 at the bitrate, the program's
level whatever the PC's volume, song titles, a dropped connection taken up again, a wrong password,
and the Shoutcast v1 protocol.

    python tools/stream_test.py [--log]
"""
import base64
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9383
API = f"http://127.0.0.1:{PORT}/api"
ICE_PORT = 9380      # Shoutcast v1 uses 9381 (port + 1) for the source
ICE_PASSWORD = "hackme"


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class FakeServer:
    """Icecast (SOURCE and /admin/metadata on `port`) or Shoutcast v1 (the password on port + 1)."""

    def __init__(self, port, kind="icecast"):
        self.kind, self.port = kind, port
        self.sources, self.titles, self.data = [], [], bytearray()
        self.current = None
        self.listeners = [self.listen(port, self.serve_icecast)]
        if kind == "shoutcast":
            self.listeners.append(self.listen(port + 1, self.serve_shoutcast))

    def listen(self, port, handler):
        server = socket.socket()
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", port))
        server.listen(5)
        server.settimeout(0.2)
        state = {"server": server, "stop": False}

        def loop():
            while not state["stop"]:
                try:
                    conn, _ = server.accept()
                except OSError:
                    continue
                threading.Thread(target=handler, args=(conn,), daemon=True).start()
            server.close()
        threading.Thread(target=loop, daemon=True).start()
        return state

    @staticmethod
    def head(conn):
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(1)
            if not chunk:
                break
            data += chunk
        return data.decode("latin-1")

    def receive(self, conn):
        self.current = conn
        conn.settimeout(1.0)
        while True:
            try:
                chunk = conn.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                return
            if not chunk:
                return
            self.data += chunk

    def serve_icecast(self, conn):
        head = self.head(conn)
        if head.startswith("GET /admin"):
            self.titles.append(head.split("\r\n")[0])
            conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: text/xml\r\n\r\n<iceresponse><return>1</return></iceresponse>")
            conn.close()
            return
        self.sources.append(head)
        auth = base64.b64encode(f"source:{ICE_PASSWORD}".encode()).decode()
        if f"Authorization: Basic {auth}" not in head:
            conn.sendall(b"HTTP/1.0 401 Authentication Required\r\n\r\n")
            conn.close()
            return
        conn.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
        self.receive(conn)

    def serve_shoutcast(self, conn):
        password = b""
        while not password.endswith(b"\r\n"):
            password += conn.recv(1)
        if password.strip().decode() != ICE_PASSWORD:
            conn.sendall(b"invalid password\r\n")
            conn.close()
            return
        conn.sendall(b"OK2\r\nicy-caps:11\r\n\r\n")
        self.sources.append(self.head(conn))
        self.receive(conn)

    def drop(self):
        if self.current:
            try:
                self.current.shutdown(socket.SHUT_RDWR)
                self.current.close()
            except OSError:
                pass

    def close(self):
        for listener in self.listeners:
            listener["stop"] = True
        self.drop()


def mp3_frames(data):
    """(frames, kbps of the first) of an MPEG-1 layer III stream."""
    rates = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]
    count, i, kbps = 0, data.find(b"\xff"), None
    while 0 <= i < len(data) - 4:
        b1, b2 = data[i + 1], data[i + 2]
        if b1 & 0xFE == 0xFA and (b2 >> 4) not in (0, 15):
            br = rates[b2 >> 4] * 1000
            sr = [44100, 48000, 32000][(b2 >> 2) & 3]
            size = 144 * br // sr + ((b2 >> 1) & 1)
            kbps = kbps or br // 1000
            count += 1
            i += size
        else:
            i = data.find(b"\xff", i + 1)
    return count, kbps


def wait_connected(seconds=8.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        state = call("GET", "/status")[1]["stream"]
        if state["connected"]:
            return state
        time.sleep(0.2)
    return call("GET", "/status")[1]["stream"]


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_stream_"))
    tone(work / "music.wav", 60.0, rate=48000, freq=440)
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"normalize_loudness": False, "crossfade_seconds": 0, "resume_on_start": False, "volume": 40}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ice = FakeServer(ICE_PORT)
    results = []
    try:
        for _ in range(50):
            try:
                call("GET", "/status")
                break
            except Exception:
                time.sleep(0.1)
        setup = {"enabled": True, "kind": "icecast", "host": "127.0.0.1", "port": ICE_PORT, "mount": "/radiq", "password": ICE_PASSWORD,
                 "bitrate": 128, "name": "RadiQ Test FM", "genre": "Bongo"}
        code, answer = call("POST", "/stream", {**setup, "bitrate": 100})
        results.append(check("an odd bitrate is refused", code == 400, answer.get("error")))
        code, answer = call("POST", "/stream", setup)
        results.append(check("the setup is saved; the password isn't shown", code == 200 and "password" not in answer and answer.get("password_set") is True))
        state = wait_connected()
        results.append(check("it connects to Icecast", state["connected"] is True, state))
        head = ice.sources[0] if ice.sources else ""
        results.append(check("...as a source on the mount, with the station's name", head.startswith("SOURCE /radiq HTTP/1.0") and "Content-Type: audio/mpeg" in head
                             and "Ice-Name: RadiQ Test FM" in head and "ice-samplerate=48000" in head, head.split("\r\n")[:1]))

        call("POST", "/queue", {"files": [str(work / "music.wav")]})
        call("POST", "/play")
        time.sleep(1.0)
        ice.data.clear()
        started = time.time()
        time.sleep(6.0)
        received, elapsed = bytes(ice.data), time.time() - started
        frames, kbps = mp3_frames(received)
        seconds = frames * 1152 / 48000
        results.append(check("MP3 at 128 kbps, at real time", kbps == 128 and abs(seconds - elapsed) < 0.6, f"{len(received)} bytes, {frames} frames = {seconds:.2f} s in {elapsed:.2f} s"))
        (work / "stream.mp3").write_bytes(received)
        # (MP3 itself takes ~0.5 dB off this pure test tone; the PC's volume 40 would take 8 dB)
        def measured(path):
            for _ in range(40):
                value = call("GET", f"/loudness?file={urllib.parse.quote(str(path))}")[1].get("loudness")
                if value:
                    return value
                time.sleep(0.25)
        loud, source = measured(work / "stream.mp3"), measured(work / "music.wav")
        results.append(check("the stream is the program at its level, not the PC's volume (40)", loud and source and abs(loud["lufs"] - source["lufs"]) < 0.7,
                             f"stream {loud and loud['lufs']} LUFS, file {source and source['lufs']} LUFS"))
        titles = [urllib.parse.unquote(t) for t in ice.titles]
        results.append(check("the song title is sent", any("mount=/radiq" in t and "song=music" in t for t in titles), titles))

        ice.drop()
        time.sleep(1.0)
        lost = call("GET", "/status")[1]["stream"]
        state = wait_connected(9.0)
        results.append(check("a dropped connection is taken up again (within 5 s)", lost["connected"] is False and state["connected"] is True and len(ice.sources) == 2,
                             f"{lost.get('error')} -> connected {state['connected']}"))

        code, answer = call("POST", "/stream", {**setup, "password": "wrong"})
        time.sleep(1.5)
        state = call("GET", "/status")[1]["stream"]
        results.append(check("a wrong password is reported", state["connected"] is False and "401" in (state.get("error") or ""), state.get("error")))

        ice.close()
        time.sleep(0.5)
        cast = FakeServer(ICE_PORT, "shoutcast")
        ice = cast
        call("POST", "/stream", {**setup, "kind": "shoutcast", "password": ICE_PASSWORD})
        state = wait_connected()
        time.sleep(2.0)
        head = cast.sources[0] if cast.sources else ""
        frames, kbps = mp3_frames(bytes(cast.data))
        results.append(check("Shoutcast v1: the password on port + 1, then MP3", state["connected"] is True and "icy-name:RadiQ Test FM" in head and frames > 20,
                             f"{frames} frames"))
        call("POST", "/stream", {**setup, "enabled": False})
        time.sleep(0.5)
        state = call("GET", "/status")[1]["stream"]
        results.append(check("turned off: disconnected", state["enabled"] is False and state["connected"] is False, state))
        results.append(check("no underruns", call("GET", "/status")[1].get("underruns") == 0))
    finally:
        engine.terminate()
        engine.wait(5)
        ice.close()
        if "--log" in sys.argv:
            print((data / "engine.log").read_text(encoding="utf-8"))
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
