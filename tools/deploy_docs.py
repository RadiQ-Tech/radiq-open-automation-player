"""The three PDFs saved with every release (tools/deploy.py): the technical description, the user guide
and the deployment guide. ReportLab, in RadiQ's style (a dark band with the Q, tables, a footer).

    technical(path, info)   what the player is made of and how it works
    user_guide(path, info)  the User Guide (window/help_windows.GUIDE), as on the Help menu
    deployment(path, info)  what's in the release folder, the links, checksums, installing, publishing

`info` is the release (tools/deploy.py `release_info`): version, date, notes, commit, files, urls...
"""
import html
import re
import sys
from datetime import date
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (KeepTogether, ListFlowable, ListItem, PageBreak, Paragraph, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "window"))

NAVY = colors.HexColor("#0E1320")
BLUE = colors.HexColor("#00A6E0")
CYAN = colors.HexColor("#00C8F5")
SOFT = colors.HexColor("#5B6578")
LINE = colors.HexColor("#CBD3DF")
ROW = colors.HexColor("#F1F4F9")
LOGO = ROOT / "window" / "resources" / "radiq_q_white.png"

FONT, BOLD, ITALIC, SYMBOL = "Helvetica", "Helvetica-Bold", "Helvetica-Oblique", None


def fonts():
    """Segoe UI (Windows) for the text, Segoe UI Symbol for ▶ ↻; Helvetica elsewhere."""
    global FONT, BOLD, ITALIC, SYMBOL
    folder = Path(r"C:\Windows\Fonts")
    names = {"RQ": "segoeui.ttf", "RQ-Bold": "segoeuib.ttf", "RQ-Italic": "segoeuii.ttf", "RQ-BoldItalic": "segoeuiz.ttf"}
    if all((folder / f).exists() for f in names.values()):
        for name, file in names.items():
            pdfmetrics.registerFont(TTFont(name, str(folder / file)))
        pdfmetrics.registerFontFamily("RQ", normal="RQ", bold="RQ-Bold", italic="RQ-Italic", boldItalic="RQ-BoldItalic")
        FONT, BOLD, ITALIC = "RQ", "RQ-Bold", "RQ-Italic"
    if (folder / "seguisym.ttf").exists():
        pdfmetrics.registerFont(TTFont("RQ-Symbol", str(folder / "seguisym.ttf")))
        SYMBOL = "RQ-Symbol"


fonts()


def styles():
    s = {
        "body": ParagraphStyle("body", fontName=FONT, fontSize=9.5, leading=13.5, spaceAfter=5, alignment=TA_LEFT),
        "small": ParagraphStyle("small", fontName=FONT, fontSize=8.5, leading=11.5, textColor=SOFT),
        "cell": ParagraphStyle("cell", fontName=FONT, fontSize=8.5, leading=11.5),
        "cellhead": ParagraphStyle("cellhead", fontName=BOLD, fontSize=8.5, leading=11.5, textColor=colors.white),
        "h1": ParagraphStyle("h1", fontName=BOLD, fontSize=20, leading=25, textColor=NAVY, spaceAfter=2),
        "sub": ParagraphStyle("sub", fontName=FONT, fontSize=11, leading=15, textColor=SOFT, spaceAfter=10),
        "h2": ParagraphStyle("h2", fontName=BOLD, fontSize=13, leading=17, textColor=NAVY, spaceBefore=10, spaceAfter=5, keepWithNext=1),
        "h3": ParagraphStyle("h3", fontName=BOLD, fontSize=10.5, leading=14, textColor=BLUE, spaceBefore=6, spaceAfter=3, keepWithNext=1),
        "link": ParagraphStyle("link", fontName=BOLD, fontSize=10, leading=14, textColor=BLUE, spaceAfter=4),
        "note": ParagraphStyle("note", fontName=FONT, fontSize=9, leading=13, backColor=colors.HexColor("#FEF3C7"),
                               borderPadding=6, spaceBefore=4, spaceAfter=8),
    }
    return s


S = styles()


def symbols(text):
    """Characters the text font lacks, in the symbol font."""
    if not SYMBOL:
        return text.replace("▶", ">").replace("↻", "(again)")
    return re.sub("([▶↻])", rf'<font name="{SYMBOL}">\1</font>', text)


def esc(text):
    return symbols(html.escape(str(text), quote=False))


def p(text, style="body"):
    """A paragraph of plain text (escaped), with **bold** and `code` marked."""
    t = esc(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`(.+?)`", r'<font face="Courier" size="8.5">\1</font>', t)
    return Paragraph(t, S[style])


def table(rows, widths, head=True):
    """rows of plain text cells; the first row is the heading."""
    data = []
    for i, row in enumerate(rows):
        style = "cellhead" if head and i == 0 else "cell"
        data.append([c if not isinstance(c, str) else p(c, style) for c in row])
    t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1 if head else 0)
    commands = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
                ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    if head:
        commands.append(("BACKGROUND", (0, 0), (-1, 0), NAVY))
    for r in range(1 if head else 0, len(data)):
        if r % 2 == 0:
            commands.append(("BACKGROUND", (0, r), (-1, r), ROW))
    t.setStyle(TableStyle(commands))
    return t


def bullets(items, numbered=False):
    return ListFlowable([ListItem(p(i), leftIndent=12) for i in items], bulletType="1" if numbered else "bullet",
                        start="1" if numbered else "•", leftIndent=14, bulletFontName=FONT, bulletFontSize=9)


def build(path, title, subtitle, story, info):
    """The document with the band on every page and the footer."""
    heading = f"RadiQ Player {info['version']} · {title}"

    def page(canvas, doc):
        width, height = A4
        canvas.saveState()
        canvas.setFillColor(NAVY)
        canvas.rect(0, height - 18 * mm, width, 18 * mm, stroke=0, fill=1)
        canvas.setFillColor(CYAN)
        canvas.rect(0, height - 18.8 * mm, width, 0.8 * mm, stroke=0, fill=1)
        if LOGO.exists():
            canvas.drawImage(str(LOGO), 15 * mm, height - 15 * mm, 12 * mm, 12 * mm, mask="auto", preserveAspectRatio=True)
        canvas.setFillColor(colors.white)
        canvas.setFont(BOLD, 11)
        canvas.drawString(31 * mm, height - 9 * mm, heading)
        canvas.setFont(FONT, 8.5)
        canvas.setFillColor(colors.HexColor("#C9D1E0"))
        canvas.drawString(31 * mm, height - 13.5 * mm, "Empowering radio stations")
        canvas.setFillColor(SOFT)
        canvas.setFont(FONT, 8)
        canvas.drawString(15 * mm, 10 * mm, f"RadiQ · radiq.io · Prepared {long_date(info['prepared'])}")
        canvas.drawRightString(width - 15 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=26 * mm,
                            bottomMargin=18 * mm, title=heading, author="RadiQ", subject=subtitle)
    doc.build([p(f"RadiQ Player {info['version']}", "h1"), p(subtitle, "sub")] + story, onFirstPage=page, onLaterPages=page)


def long_date(iso):
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%B %Y')}"


def size(n):
    return f"{n / 1e6:.0f} MB" if n >= 1e6 else f"{n / 1e3:.0f} KB"


def release_table(info):
    rows = [["Release", f"RadiQ Player {info['version']}, {long_date(info['date'])} (commit {info['commit']})"],
            ["Runs on", info["runs_on"]],
            ["Updates", info["metadata_url"]],
            ["Works with", "RadiQ Bridge (as its RadiQ Player player) · any Icecast or Shoutcast server"]]
    return table(rows, [32, 148], head=False)


def notes(info):
    return bullets(info["notes"]) if info["notes"] else p("No notes for this version.")


# ---------------------------------------------------------------- technical description

def api_calls():
    """The engine's calls, from docs/API.md's table."""
    calls = []
    for line in (ROOT / "docs" / "API.md").read_text(encoding="utf-8").splitlines():
        m = re.match(r"\| `((?:GET|POST|PUT|DELETE)[^`]*)`", line)
        if m:
            calls.append(m.group(1))
    return calls


def technical(path, info):
    story = [release_table(info), Spacer(1, 6)]
    story += [p("1. What RadiQ Player is", "h2"),
              p("RadiQ Player is an automation player for radio stations. It plays the station's music and "
                "programs, puts ad breaks on air exactly on time and logs every play to the millisecond, which is "
                "RadiQ's proof of play. RadiQ Bridge drives it like the other players it supports (RadioBOSS, mAirList, "
                "ZaraRadio, Jazler, PlayIt Live): it adds each ad break as a timed event whose file is a .m3u playlist, "
                "and confirms each play from the player's play log."),
              p("It is two programs: the **engine**, which plays the audio and keeps the schedule with no window at all, "
                "and the **window**, the studio screen that controls it. The music never depends on the screen: if "
                "the window crashes or is closed, the engine plays on.")]
    story += [p("2. The pieces", "h2"), table([
        ["Piece", "Made with", "What it does"],
        ["Engine (radiq-engine.exe)", "Rust 1.99; cpal (sound), Symphonia (decoding), LAME / libvorbis (streams), "
         "tiny_http (API)", "Plays the audio, runs timed events, the music scheduler, mic inputs, jingles, voice "
         "tracks, streaming and the silence alarm; keeps the play log; answers a local web API (port 9310)."],
        ["Engine watchdog", "the engine itself (radiq-engine --supervise)", "Restarts the engine if it crashes or stops "
         "answering for 30 s; after a restart a station that was playing plays on where it was."],
        ["Window (RadiQ Player.exe)", "Python 3.12, PyQt6, packaged with PyInstaller 6.10", "The studio screen: on "
         "air, the queue, the log, timed events, the library and files, jingle buttons, music scheduling, voice "
         "tracking, options, the User Guide (English and Kiswahili). It only talks to the engine's API."],
        ["Window watchdog", "Python (no Qt), runs before the window", "One window per PC; opens the window again "
         "after a crash or a 45 s freeze if Options says so; a second start brings the open window forward."],
        ["RadiQ Bridge adapter", "Python (integration/radiq_desktop/RadiqPlayer)", "The player RadiQ Bridge uses "
         "to add, run and delete events and read the play log through the engine's API."],
    ], [38, 52, 90])]
    story += [p("3. How the sound goes", "h2"), bullets([
        "Each file has its own decoder thread that fills an 8-second ring. Silence at the start and end is trimmed "
        "there, cue in/out and cuts are applied, the loudness correction (to the station's LUFS target) and a "
        "per-file limiter run there too.",
        "The mixer (the sound card's thread) sums the decks: crossfades of up to 6 s, exact to the sample, mix "
        "points, voice tracks over songs, jingle buttons over everything, the mics with their own dip of the music. "
        "It never locks, waits or allocates; the control thread talks to it only through lock-free queues.",
        "The whole program then goes through the on-air processor (three bands, 200 Hz / 3 kHz, a compressor each) "
        "and the program limiter (held at -1 dBFS, 5 ms look-ahead).",
        "From there it goes to the streams (one copy per server, before the volume) and, after the volume, to the "
        "sound card. A second output (headphones) has its own small player for listening ahead.",
    ])]
    story += [p("4. Timing", "h2"),
              p("Time is counted in frames played. Anything that must happen at a moment (a hard event, the next song, "
                "a voice track) is sent to the mixer as \"at frame N\", worked out from the wall clock and the sound card's "
                "own delay, so a frame's time is when it reaches the card's output. The play log turns frames back "
                "into wall-clock times. The engine follows the PC's clock as Windows corrects it, so events stay on time. "
                "Measured: hard events start within 0 ms of their time on the test output; crossfade gaps are exact."),
              p("The music scheduler fills the queue from the hour's clock (categories, separations, rotation, tempo, "
                "mood) and, near RadiQ's next event or the top of the hour, picks what lands nearest it, with fillers "
                "for the last seconds.")]
    story += [p("5. Data on the PC", "h2"),
              p("Everything is kept in the data folder: `%APPDATA%\\RadiQ Player` on Windows "
                "(`~/Library/Application Support/RadiQ Player` on macOS, `~/.local/share/radiq-player` on Linux)."),
              table([["File", "What it holds"],
                     ["config.json", "the engine's settings: sound output, output_delay_ms, password, crossfade, loudness, "
                      "limiter, processor, mics, streams, silence alarm (passwords and keys never leave it through the API)"],
                     ["events.json, queue.json, state.json", "timed events, the queue, what was playing (to play on after a restart)"],
                     ["playlog.jsonl", "every play: file, title, start time to the ms, event"],
                     ["library.json, loudness.json, cues.json", "the music library, each file's measured loudness, cue and mix points"],
                     ["music.json, songs.json, plans.json", "music scheduling: categories and clocks, per-song rules, hours planned ahead"],
                     ["carts.json", "jingle groups and buttons"],
                     ["window.json", "the window's own settings (theme, language, updates, tray...)"],
                     ["engine.log, window.log", "what happened, for support"],
                     ["voicetracks\\", "recorded voice tracks (WAV)"]], [50, 130])]
    calls = api_calls()
    story += [p("6. The engine's API", "h2"),
              p("The engine listens on `http://127.0.0.1:9310` (this PC only unless `listen` is changed in config.json). "
                "Everything is JSON; errors are a 4xx status with `{\"error\": ...}`. When a password is set it is sent "
                f"in the `X-RadiQ-Key` header. {len(calls)} calls (the full list is in docs/API.md):"),
              Paragraph(", ".join(f'<font face="Courier" size="7.5">{html.escape(c)}</font>' for c in calls), S["small"])]
    story += [p("7. Network", "h2"), table([
        ["Where to", "Why"],
        ["127.0.0.1:9310 (in)", "the window, RadiQ Bridge and the engine's watchdog talk to the engine"],
        ["Icecast / Shoutcast servers (out)", "streaming, up to 4 servers at once (MP3 or Ogg Vorbis)"],
        ["SMTP server, Africa's Talking, a webhook (out)", "silence alarm alerts by e-mail, SMS and webhook (only if set up)"],
        ["The station's stream (out)", "listening to the station's own stream to raise an alarm when it goes silent (if set up)"],
        ["radiqdownloads.s3.amazonaws.com (out, HTTPS)", "once a day: is there a new version (Options › General › Updates)"],
    ], [62, 118])]
    story += [p("8. Building and testing", "h2"), bullets([
        "Engine: Rust 1.99 with the GNU toolchain (MinGW-w64), `cargo build --release`. Window: Python 3.12 + PyQt6.",
        "Package: `python tools/make_package.py` (the engine and the window in one folder, zipped). Release: "
        "`python tools/deploy.py` (this folder and its PDFs; `--upload` publishes it).",
        "Tests: `cargo test` and about 20 test programs in tools/ that run the real engine with no sound card "
        "(timing, crossfades, events, library, loudness, limiter, jingles, mics, voice tracks, streaming, alarms, "
        "music scheduling, the window hidden, the watchdogs, the RadiQ Bridge adapter).",
        "GitHub Actions builds and tests it on Windows, Linux and macOS.",
    ])]
    story += [p(f"9. What's new in {info['version']}", "h2"), notes(info)]
    build(path, "Technical description", "Technical description: what the player is made of and how it works", story, info)


# ---------------------------------------------------------------- user guide

def guide_flowables(body):
    """The guide's HTML (p, b, i, a, ul, ol, li) as ReportLab paragraphs and lists."""
    out = []
    body = re.sub(r'<a href="[^"]*">(.*?)</a>', r'<font color="#00A6E0">\1</font>', body, flags=re.S)
    for m in re.finditer(r"<(p|ul|ol)>(.*?)</\1>", body, flags=re.S):
        tag, inner = m.group(1), " ".join(m.group(2).split())
        if tag == "p":
            out.append(Paragraph(symbols(inner), S["body"]))
        else:
            items = re.findall(r"<li>(.*?)</li>", inner, flags=re.S)
            out.append(ListFlowable([ListItem(Paragraph(symbols(i.strip()), S["body"]), leftIndent=12) for i in items],
                                    bulletType="1" if tag == "ol" else "bullet", start="1" if tag == "ol" else "•",
                                    leftIndent=14, bulletFontName=FONT, bulletFontSize=9))
    return out


def user_guide(path, info):
    import help_windows
    story = [p("RadiQ Player plays your station: the music, programs and RadiQ's ad breaks, on time. This is the "
               "User Guide that is also in the player itself (Help › User Guide), where it is in English and "
               "Kiswahili."), Spacer(1, 4), p("Contents", "h3")]
    story.append(bullets([title for _, title, _ in help_windows.GUIDE], numbered=True))
    story.append(p(f"What's new in {info['version']}", "h3"))
    story.append(notes(info))
    for number, (_, title, body) in enumerate(help_windows.GUIDE, 1):
        story.append(PageBreak() if number == 1 else Spacer(1, 6))
        story.append(KeepTogether([p(f"{number}. {title}", "h2")] + guide_flowables(body)[:1]))
        story += guide_flowables(body)[1:]
    story += [p("Help and support", "h2"),
              p("Help › Report a problem saves a report (the settings without passwords and the logs) to send to RadiQ.")]
    contacts = getattr(help_windows, "CONTACTS", None)
    if contacts:
        story.append(table([[name, text] for name, text, *_ in contacts], [45, 135], head=False))
    build(path, "User guide", "User guide: playing the station with RadiQ Player", story, info)


# ---------------------------------------------------------------- deployment guide

SYSTEM_LABEL = {"windows": "Windows", "linux": "Linux", "macos": "macOS"}


def systems(info):
    """Each system's zip in the release: {system: {name, url, size, sha256, sha512, runs_on}}."""
    return info.get("systems") or {"windows": {"name": info["zip_name"], "url": info["download_url"],
                                               "runs_on": info["runs_on"], **info["files"]["zip"]}}


def deployment(path, info):
    files = info["files"]
    story = [release_table(info), Spacer(1, 6)]
    story += [p(f"Download RadiQ Player {info['version']}", "h3")]
    setup = info.get("installer")
    if setup:
        story += [p(f"Windows installer (Windows 10 or 11, 64-bit), {size(setup['size'])}:"), p(setup["url"], "link")]
    setups = info.get("installers") or {}
    for system, z in systems(info).items():
        other = setups.get(system) if system != "windows" else None
        if other:
            kind = "disk image (.dmg)" if system == "macos" else "package (.deb)"
            story += [p(f"{SYSTEM_LABEL[system]} {kind} ({z['runs_on']}), {size(other['size'])}:"), p(other["url"], "link")]
        label = (f"{SYSTEM_LABEL[system]}, portable zip" if (system == "windows" and setup) or other
                 else SYSTEM_LABEL[system])
        story += [p(f"{label} ({z['runs_on']}), {size(z['size'])}:"), p(z["url"], "link")]
    if info.get("published"):
        story.append(p(f"Published and checked {long_date(info['published'])}: each link downloads this release, and the "
                       f"update file ({info['metadata_url']}) points to them with the matching SHA-512."))
    else:
        story.append(Paragraph("Not uploaded yet: the links work once the release is published (section 6). "
                               "Check each one before sending this guide.", S["note"]))
    story += [p("1. What's in this folder", "h2"), table([
        ["File", "What it is"],
        [info["folder_name"] + "\\", "The player, ready to run: RadiQ Player.exe (the window), radiq-engine.exe (the "
         "engine and its watchdog), _internal, README.txt. No station data inside."],
        [info["zip_name"], "The same folder zipped: what installed players download to update themselves, and a "
         "portable copy for a PC where nothing may be installed."],
        *([[setup["name"], "The Windows installer (Inno Setup), made from the same folder: what a new PC downloads. It "
            "installs for the Windows user (no admin rights) with a Start menu shortcut, a desktop shortcut and an "
            "uninstaller in Apps & features."]] if setup else []),
        *[[z["name"], f"The {SYSTEM_LABEL[k]} package, built by GitHub Actions from the same commit"
                      + (": RadiQ Player.app with the engine inside, and README.txt." if k == "macos"
                         else ": the RadiQ Player folder (RadiQ Player, radiq-engine, _internal, README.txt).")]
          for k, z in systems(info).items() if z["name"] != info["zip_name"]],
        *[[v["name"], "The macOS disk image, made by GitHub Actions from the macOS zip: RadiQ Player.app and a link to "
                      "Applications (drag one onto the other)." if k == "macos" else
           "The Linux package for Ubuntu, Debian and Mint, made by GitHub Actions from the Linux zip: it installs in "
           "/opt/radiq-player with an applications-menu entry and the libraries it needs."]
          for k, v in (info.get("installers") or {}).items() if k != "windows"],
        ["update_metadata.json", "Tells installed players that this version exists, where to download it and its "
         "SHA-512 (Help › Check for updates, and once a day by itself)."],
        [f"RadiQ_Player_{info['version']}_Technical_Description.pdf", "How the player is made and how it works."],
        [f"RadiQ_Player_{info['version']}_User_Guide.pdf", "The User Guide, for the station's presenters and engineers."],
        [f"RadiQ_Player_{info['version']}_Deployment_Guide.pdf", "This guide."],
    ], [70, 110]), Spacer(1, 4), table([
        ["Check", "Value"],
        *[[f"{z['name']} SHA-256", z["sha256"]] for z in systems(info).values()],
        *[[f"{v['name']} SHA-256", v["sha256"]] for v in (info.get("installers") or {}).values()],
        ["SHA-512", "each zip's, in update_metadata.json (checksums)"],
        ["Size (Windows)", f"{size(files['zip']['size'])} zipped, {size(info['folder_size'])} unzipped"],
        ["Engine / window", f"{info['version']} / {info['version']} (they must match)"],
    ], [50, 130])]
    story += [p(f"What's new in {info['version']}", "h3"), notes(info)]
    story += [p("2. Requirements", "h2"), table([
        ["Needed", "Details"],
        ["Windows", "Windows 10 or 11, 64-bit."],
        ["Memory and disk", "4 GB RAM or more; about 300 MB for the player, plus the station's music."],
        ["Folder", "The installer puts it in %LOCALAPPDATA%\\Programs\\RadiQ Player (no admin rights needed). The zip: "
         "a folder the station's Windows user can write to, e.g. C:\\RadiQ Player. Not Program Files: the player "
         "updates itself in its own folder."],
        ["Sound card", "The on-air output; optionally a second one for headphones (listening ahead, voice tracks)."],
        ["Internet", "Only for streaming, alerts, updates and RadiQ Online through RadiQ Bridge. The music, events and "
         "the play log work offline."],
        ["RadiQ Bridge", "Optional: to put RadiQ's ad breaks and programs on air (see section 4)."],
    ], [38, 142])]
    first = ([
        f"Download {setup['url']} (or copy {setup['name']} from this folder) and open it. If Windows says \"Windows "
        "protected your PC\": More info › Run anyway (the installer isn't signed yet).",
        "Next, Next, Install: it installs for this Windows user, without admin rights, in "
        "%LOCALAPPDATA%\\Programs\\RadiQ Player, with a Start menu shortcut and (ticked) one on the desktop. If RadiQ "
        "Player is open, setup closes it first (it asks). Finish opens the player.",
        "To remove it: Windows Settings › Apps › RadiQ Player › Uninstall. The station's settings, schedule, music "
        "library and play log stay in %APPDATA%\\RadiQ Player (a new install finds them again).",
        "Without installing (the portable zip): unzip " + info["zip_name"] + " to a folder such as C:\\RadiQ Player and "
        "open RadiQ Player.exe; keep the folder there. Installing later moves Start with Windows to the installed copy.",
    ] if setup else [
        f"Download {info['download_url']} (or copy the zip from this folder).",
        "Unzip it to a folder such as C:\\RadiQ Player (right-click › Extract All). Keep the folder there: move it "
        "before turning on Start with Windows.",
        "Open RadiQ Player.exe. If Windows says \"Windows protected your PC\": More info › Run anyway (once).",
    ])
    story += [p("3. Installing on a new PC", "h2"), bullets([
        *first,
        "Settings › Options: the sound output (and output delay), the music folders, Start with Windows (recommended "
        "on an on-air PC), and anything else the station uses (mics, streaming, silence alarm).",
        "Add music to the queue or set up Music scheduling, and press Play.",
    ], numbered=True)]
    others = {k: z for k, z in systems(info).items() if k != "windows"}
    if others:
        story += [p("3.1 macOS and Linux", "h3"),
                  Paragraph("The macOS and Linux packages pass the same automatic tests as Windows (with no sound card), "
                            "but have not yet been tried on a real Mac or Linux PC with a sound card and mic: try one "
                            "before putting it on air.", S["note"])]
        if "macos" in others:
            dmg = setups.get("macos")
            story.append(bullets([
                (f"macOS: download {dmg['url']}, open it, and drag RadiQ Player onto Applications in the window that "
                 "opens (a new version: the same, replacing the old one; the station's settings stay)." if dmg else
                 f"macOS: download {others['macos']['url']}, open it (it unzips), and drag RadiQ Player.app to Applications."),
                "The first time: right-click RadiQ Player.app › Open › Open (it isn't signed by Apple). On macOS 15: "
                "System Settings › Privacy & Security › Open Anyway.",
                "Allow the microphone when macOS asks (only needed for the mic and voice tracks). Data: "
                "~/Library/Application Support/RadiQ Player.",
            ]))
        if "linux" in others:
            deb = setups.get("linux")
            story.append(bullets([
                *([f"Linux (Ubuntu 22.04 or later, Debian, Mint): download {deb['url']}, then in a terminal in the "
                   f"download folder: `sudo apt install ./{deb['name']}` (it installs what the player needs too). Open "
                   "RadiQ Player from the applications menu, or run `radiq-player`.",
                   "A new version: the same command with the new file. To remove it: `sudo apt remove radiq-player` "
                   "(the station's settings stay).",
                   f"Without installing: unzip {others['linux']['url']} in your home folder and run "
                   "`RadiQ Player/RadiQ Player`; Ubuntu then needs Qt's screen libraries once: `sudo apt install "
                   "libxcb-cursor0 libxkbcommon-x11-0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 "
                   "libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 libegl1 libasound2`."] if deb else [
                  f"Linux: download {others['linux']['url']} and unzip it in your home folder "
                  "(`unzip RadiQ-Player-*-linux.zip`); run `RadiQ Player/RadiQ Player`.",
                  "Ubuntu needs Qt's screen libraries once: `sudo apt install libxcb-cursor0 libxkbcommon-x11-0 "
                  "libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 "
                  "libxcb-xinerama0 libegl1 libasound2`."]),
                "Sound goes through ALSA (PulseAudio / PipeWire's ALSA plugin). Data: ~/.local/share/radiq-player.",
            ]))
    story += [p("4. With RadiQ Bridge", "h2"),
              p("In RadiQ Bridge choose RadiQ Player as the station's player: address 127.0.0.1, port 9310, and the "
                "password if one is set in the player (config.json `password`). RadiQ then adds each ad break and "
                "program as a timed event and confirms the plays from the player's play log. The player must be "
                "running (the engine; the window may be closed) whenever RadiQ should put breaks on air.")]
    story += [p("5. Updating a PC that has RadiQ Player", "h2"), bullets([
        "A new version shows at the top right of the window (Update to …), or Help › Check for updates. Download and "
        "install downloads the zip inside the player and checks its SHA-512; Install now closes the player for about "
        "half a minute, puts the new version in place and opens it again, playing on. Choose a moment between "
        "programs. If it fails, the old version stays.",
        "Installed with the installer, Apps & features then shows the new version too. Running the newer installer "
        "over the old one also works (it closes the player first).",
        "The station's settings, schedule, music library and play log are kept: they are in %APPDATA%\\RadiQ Player, "
        "not in the player's folder.",
    ])]
    story += [p("6. Publishing a version (once per version)", "h2"), bullets([
        "Set the version in engine/Cargo.toml and APP_VERSION in window/radiq_player_window.py (the same), add the "
        "release to RELEASES in window/help_windows.py, commit. A published number is never reused.",
        "`python tools/deploy.py`: builds the package and saves the release in the deployment folder beside the "
        "project: the folder, the zip, the Windows installer (Inno Setup 6, tools/installer.iss), update_metadata.json "
        "and the three PDFs.",
        "Push the commit to GitHub: GitHub Actions builds the macOS and Linux packages (and tests them) in about 8 minutes.",
        f"`python tools/deploy.py --from-ci --upload`: adds those two zips (from the same commit's build), then uploads "
        f"to the {info['bucket']} S3 bucket, folder "
        f"{info['prefix']}/, public read: the zips and the installer first, update_metadata.json last (so no player is told about a zip "
        "that isn't there yet). It then downloads both again and checks the version and the SHA-512, and writes "
        "this guide again as published. It uses RadiQ's AWS access key (D:\\TheCoverage\\abbas_accessKeys.csv, as "
        "RadiQ Bridge's upload does); over a weak connection it retries, and a zip already uploaded isn't sent again.",
        "Without the tool: upload the same two files in that order in the S3 console, with public read access.",
        f"Check {info['metadata_url']} shows version {info['version']} and the zip link downloads.",
    ], numbered=True)]
    story += [p("7. Checks after deployment", "h2"), table([
        ["Check", "Expected"],
        ["The window's bottom right", f"Window {info['version']}; Help › About RadiQ Player shows the engine {info['version']}"],
        ["Help › Check for updates…", f"\"RadiQ Player {info['version']} is the latest version.\""],
        ["Play a song", "It plays on the station's output; the Log tab's Played lists it with its start time"],
        ["A timed event", "Starts on time (hard events to the second); it is in the play log"],
        ["RadiQ Bridge (if used)", "Its player light is green; a test ad break is confirmed as played"],
        ["Start with Windows (if on)", "After a restart of the PC the player opens and plays by itself"],
    ], [55, 125])]
    build(path, "Deployment guide", "Deployment guide: installing, updating and publishing RadiQ Player", story, info)
