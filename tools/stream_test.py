"""Streaming against the engine (--device null, port 9383, a temp data folder) with fake Icecast and
Shoutcast servers on this PC (ports 9380-9382): the source login, MP3 at the bitrate, the program's
level whatever the PC's volume, song titles, a dropped connection taken up again, a wrong password,
the Shoutcast v1 protocol, two servers at once (Shoutcast and Icecast on 9382, each at its own
bitrate), Ogg Vorbis to Icecast (titles in the stream) and a Shoutcast 2 stream ID.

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
SECOND_PORT = 9382   # a second Icecast server, streamed to at the same time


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
        self.sid = None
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

    # the listeners its status pages tell (Icecast's HTML status.xsl, no status-json.xsl, like an older
    # server; Shoutcast 1's /7.html)
    LISTENERS, PEAK = 3, 7

    def serve_icecast(self, conn):
        head = self.head(conn)
        if head.startswith("GET /status.xsl"):
            page = ("<html><body><h3>Mount Point /other</h3><table><tr><td>Current Listeners:</td><td>9</td></tr></table>"
                    "<h3>Mount Point /radiq</h3><table><tr><td>Bitrate:</td><td>128</td></tr>"
                    f"<tr><td>Current Listeners:</td><td class=\"streamdata\">{self.LISTENERS}</td></tr>"
                    f"<tr><td>Peak Listeners:</td><td class=\"streamdata\">{self.PEAK}</td></tr></table></body></html>")
            conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n" + page.encode())
            conn.close()
            return
        if head.startswith("GET /7.html"):
            conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n<html><body>5,1,12,100,4,128,Song</body></html>")
            conn.close()
            return
        if head.startswith("GET /status-json.xsl") or head.startswith("GET /stats"):
            conn.sendall(b"HTTP/1.0 404 Not Found\r\n\r\n")
            conn.close()
            return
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
        password, _, sid = password.strip().decode().partition(":#")
        self.sid = int(sid) if sid else None
        if password != ICE_PASSWORD:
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


def mp3_stream(data):
    """(frames, kbps of the first, seconds) of an MP3 stream (MPEG-1, 2 or 2.5 layer III)."""
    rates1 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]
    rates2 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]
    srs = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}
    def header(i):
        """(kbps, frame size, frame seconds) of a frame header at i, or None."""
        if i < 0 or i + 4 > len(data) or data[i] != 0xFF:
            return None
        b1, b2 = data[i + 1], data[i + 2]
        version = (b1 >> 3) & 3
        if not (b1 & 0xE0 == 0xE0 and version != 1 and (b1 >> 1) & 3 == 1 and (b2 >> 4) not in (0, 15) and (b2 >> 2) & 3 != 3):
            return None
        mpeg1 = version == 3
        br = (rates1 if mpeg1 else rates2)[b2 >> 4] * 1000
        sr = srs[version][(b2 >> 2) & 3]
        return br // 1000, (144 if mpeg1 else 72) * br // sr + ((b2 >> 1) & 1), (1152 if mpeg1 else 576) / sr

    count, seconds, i, kbps = 0, 0.0, data.find(b"\xff"), None
    while 0 <= i < len(data) - 4:
        found = header(i)
        # data that starts mid-frame can look like a header: take one only when the next frame follows it
        # (or the data ends inside this one)
        if found and (i + found[1] + 4 > len(data) or header(i + found[1])):
            kbps = kbps or found[0]
            count += 1
            seconds += found[2]
            i += found[1]
        else:
            i = data.find(b"\xff", i + 1)
    return count, kbps, seconds


def ogg_pages(data):
    """[(serial, granule, header_type)] of the Ogg pages in data, and the Vorbis identification headers
    [(rate, nominal bitrate)]."""
    pages, ids, i = [], [], data.find(b"OggS")
    while 0 <= i and i + 27 <= len(data):
        kind = data[i + 5]
        granule = int.from_bytes(data[i + 6:i + 14], "little", signed=True)
        serial = int.from_bytes(data[i + 14:i + 18], "little")
        segments = data[i + 26]
        table = data[i + 27:i + 27 + segments]
        body = i + 27 + segments
        if body + sum(table) > len(data):
            break
        if data[body:body + 7] == b"vorbis":
            ids.append((int.from_bytes(data[body + 12:body + 16], "little"), int.from_bytes(data[body + 20:body + 24], "little")))
        pages.append((serial, granule, kind))
        i = data.find(b"OggS", body + sum(table))
    return pages, ids


def ogg_seconds(data, rate=48000):
    """The audio in an Ogg stream: the last granule of each logical stream, added up."""
    last = {}
    for serial, granule, _ in ogg_pages(data)[0]:
        if granule >= 0:
            last[serial] = granule
    return sum(last.values()) / rate


def mp3_frames(data):
    """(frames, kbps of the first) of an MP3 stream."""
    count, kbps, _ = mp3_stream(data)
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
        counted = None
        for _ in range(50):   # read 2 s after connecting
            counted = call("GET", "/streams")[1]["servers"][0]["state"]
            if counted.get("listeners") is not None:
                break
            time.sleep(0.1)
        in_status = call("GET", "/status")[1]["streams"][0]
        results.append(check("listeners read from Icecast's status page (its HTML, the mount's own block): 3, peak 7, in the status too",
                             (counted.get("listeners"), counted.get("peak_listeners")) == (3, 7)
                             and (in_status.get("listeners"), in_status.get("peak_listeners")) == (3, 7), counted))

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
        for _ in range(50):
            cast_listeners = call("GET", "/streams")[1]["servers"][0]["state"]
            if cast_listeners.get("listeners") is not None:
                break
            time.sleep(0.1)
        results.append(check("...listeners from Shoutcast 1's /7.html: 5, peak 12",
                             (cast_listeners.get("listeners"), cast_listeners.get("peak_listeners")) == (5, 12), cast_listeners))
        # two servers at once: the Shoutcast one and a second Icecast at 64 kbps
        second = FakeServer(SECOND_PORT)
        try:
            first = {**setup, "kind": "shoutcast", "password": None}
            other = {**setup, "port": SECOND_PORT, "mount": "/low", "bitrate": 64, "password": ICE_PASSWORD}
            code, answer = call("POST", "/streams", {"servers": [first, other] * 3})
            results.append(check("more than 4 servers are refused", code == 400, answer.get("error")))
            code, answer = call("POST", "/streams", {"servers": [first, {**other, "bitrate": 100}]})
            results.append(check("a wrong setup is refused, saying which server", code == 400 and "server 2" in answer.get("error", ""), answer.get("error")))
            code, answer = call("POST", "/streams", {"servers": [first, other]})
            servers = answer.get("servers", [])
            results.append(check("two servers are saved (the first keeps its password, none is shown)",
                                 code == 200 and len(servers) == 2 and all(s.get("password_set") and "password" not in s for s in servers), servers))
            deadline = time.time() + 10
            while time.time() < deadline:
                states = call("GET", "/status")[1].get("streams", [])
                if len(states) == 2 and all(s["connected"] for s in states):
                    break
                time.sleep(0.2)
            results.append(check("both are connected", len(states) == 2 and all(s["connected"] for s in states), states))
            cast.data.clear()
            second.data.clear()
            time.sleep(4.0)
            (_, k1, s1), (_, k2, s2) = mp3_stream(bytes(cast.data)), mp3_stream(bytes(second.data))
            results.append(check("each gets the program at its own bitrate (128 and 64 kbps), at real time", k1 == 128 and k2 == 64 and abs(s1 - s2) < 0.3 and s1 > 3.5,
                                 f"{s1:.2f} s at {k1} kbps, {s2:.2f} s at {k2} kbps"))
            titles = [urllib.parse.unquote(t) for t in second.titles]
            results.append(check("the server added later gets the title on air", any("mount=/low" in t and "song=music" in t for t in titles), titles))
            second.drop()
            time.sleep(1.0)
            states = call("GET", "/status")[1]["streams"]
            frames_before = len(cast.data)
            time.sleep(1.0)
            results.append(check("one server lost: the other goes on", states[0]["connected"] and not states[1]["connected"] and len(cast.data) > frames_before,
                                 [(s["server"], s["connected"], s["error"]) for s in states]))
        finally:
            second.close()
        call("POST", "/streams", {"servers": [{**setup, "enabled": False}]})
        time.sleep(0.5)
        state = call("GET", "/status")[1]["stream"]
        results.append(check("turned off: disconnected", state["enabled"] is False and state["connected"] is False
                             and len(call("GET", "/streams")[1]["servers"]) == 1, state))

        # Ogg Vorbis to Icecast: titles go in the stream (a new chained Ogg stream each)
        code, answer = call("POST", "/streams", {"servers": [{**setup, "kind": "shoutcast", "format": "ogg", "password": ICE_PASSWORD}]})
        results.append(check("Ogg to Shoutcast is refused", code == 400 and "Shoutcast" in answer.get("error", ""), answer.get("error")))
        vorbis = FakeServer(SECOND_PORT)
        try:
            code, answer = call("POST", "/streams", {"servers": [{**setup, "port": SECOND_PORT, "mount": "/radiq.ogg", "format": "ogg", "bitrate": 96, "password": ICE_PASSWORD}]})
            state = wait_connected()
            head = vorbis.sources[0] if vorbis.sources else ""
            results.append(check("Ogg: it connects with Content-Type audio/ogg", code == 200 and state["connected"] and "Content-Type: audio/ogg" in head
                                 and call("GET", "/status")[1]["streams"][0].get("format") == "ogg", head.split("\r\n")[:5]))
            time.sleep(1.0)
            t0, s0 = time.time(), ogg_seconds(bytes(vorbis.data))
            bytes0 = len(vorbis.data)
            time.sleep(5.0)
            t1, s1 = time.time(), ogg_seconds(bytes(vorbis.data))
            first = bytes(vorbis.data)
            pages, ids = ogg_pages(first)
            kbps = (len(first) - bytes0) * 8 / (t1 - t0) / 1000
            results.append(check("Ogg Vorbis at 48 kHz, 96 kbps, at real time", ids[:1] == [(48000, 96000)] and abs((s1 - s0) - (t1 - t0)) < 0.6 and 48 < kbps < 120,
                                 f"{ids[:1]}, {s1 - s0:.2f} s in {t1 - t0:.2f} s, {kbps:.0f} kbps"))
            results.append(check("...with the song's title in the stream, none sent to /admin", b"TITLE=music" in first and not vorbis.titles, vorbis.titles))
            (work / "stream.ogg").write_bytes(first)
            loud = measured(work / "stream.ogg")
            results.append(check("...and it plays: the program at its level", loud and source and abs(loud["lufs"] - source["lufs"]) < 1.0,
                                 f"stream {loud and loud['lufs']} LUFS, file {source['lufs']} LUFS"))
            tone(work / "second.wav", 30.0, rate=48000, freq=660)
            call("POST", "/queue", {"files": [str(work / "second.wav")], "next": True})
            call("POST", "/next")
            time.sleep(3.0)
            pages, ids = ogg_pages(bytes(vorbis.data))
            serials = list(dict.fromkeys(p[0] for p in pages))
            ended = [p[0] for p in pages if p[2] & 4]
            results.append(check("a new title: the Ogg stream ends and a new one starts with it", len(serials) >= 2 and serials[0] in ended
                                 and b"TITLE=second" in bytes(vorbis.data) and len(ids) == len(serials), (len(serials), ended[:2])))
        finally:
            vorbis.close()
        # Shoutcast 2: the second stream of a server
        cast.sources.clear()
        code, answer = call("POST", "/streams", {"servers": [{**setup, "kind": "shoutcast", "password": ICE_PASSWORD, "stream_id": 2}]})
        state = wait_connected()
        cast.titles.clear()
        call("POST", "/next")
        time.sleep(1.5)
        server = call("GET", "/status")[1]["streams"][0]["server"]
        results.append(check("Shoutcast 2 stream ID 2: \"password:#2\" and sid=2 for the titles", state["connected"] and cast.sid == 2 and server.endswith("#2")
                             and any("sid=2&" in t for t in cast.titles), (cast.sid, server, cast.titles)))
        code, answer = call("POST", "/streams", {"servers": [{**setup, "kind": "shoutcast", "stream_id": 0}]})
        results.append(check("stream ID 0 is refused", code == 400, answer.get("error")))
        call("POST", "/streams", {"servers": [{**setup, "enabled": False}]})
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
