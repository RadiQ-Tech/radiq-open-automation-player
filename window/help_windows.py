"""The Help menu's windows, like RadiQ's: the User Guide (a contents list, a search and the page), Contact
Support, Report a problem (RadiQ's Bug Tracer: the engine's log, to copy or save as a report for support)
and Release notes.
"""
import json
import time
import zipfile
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QUrl, Qt
from PyQt6.QtGui import QDesktopServices, QGuiApplication
from PyQt6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QPlainTextEdit, QPushButton, QSplitter, QTextBrowser, QVBoxLayout, QWidget)

import guide_sw
import theme

CONTACTS = [
    ("Technical support", "support@radiq.io", "mailto:support@radiq.io"),
    ("Sales and partnerships", "sales@radiq.io", "mailto:sales@radiq.io"),
    ("Website", "www.radiq.io", "https://radiq.io"),
]

# (id, title, HTML). Links between pages are "page:<id>". guide_sw.py has the same pages in Kiswahili.
GUIDE = [
    ("start", "Getting started", """
<p>RadiQ Player is an automation player for radio stations.</p>
<p>It is two programs: the <b>engine</b>, which plays the station, and this <b>window</b>, which
controls it. When you open the window it starts the engine; when you close it, the engine closes too, and the
next time you open it nothing plays until you press Play. If the window crashes, the music plays on (and after
a crash or a power cut the engine plays on where it was). (To keep the engine playing without the window, turn off <i>Close the
engine when I close the window</i> in <a href="page:options">Settings › Options › General</a>.)</p>
<p> To have the station play as soon as
the PC logs in, turn on <i>Start with Windows</i> in <a href="page:options">Settings › Options › General</a>:
the player opens by itself and starts the engine. <i>Resume playback</i> (on at first) plays on where it was
after a restart, a crash or a power cut, if it was playing. <i>Keep this PC awake while the player runs</i>
(on at first) stops Windows putting the PC to sleep or turning the screen off by itself while the engine runs:
a PC asleep plays nothing and misses its breaks.</p>
<p>The window has a watchdog too. With <i>Restart the player if it crashes or hangs</i> turned on (off at
first; <a href="page:options">Settings › Options › General</a>), a window that crashes, or freezes for 45
seconds, is opened again by itself (the music isn't touched; a line at the bottom says so). Closing it yourself
always closes it. Opening RadiQ
Player while it is already open brings the open window to the front.</p>
<p>In <a href="page:options">Settings › Options › General</a>: <i>Minimise to the system tray on close</i> (off at
first) hides the window in the system tray instead of closing it: click the tray icon to open it, or right-click
it › <i>Close the window</i> (also <i>File › Close the window</i>, Ctrl+Q) to close it for good. While it is
in the tray, the alert before a scheduled item shows there too.</p>
<ol>
<li>Add your music folders: <i>Library › Music folders…</i> The library is read in the background.</li>
<li>Put songs in the <a href="page:queue">queue</a>, or let <a href="page:music">music scheduling</a> fill it.</li>
<li>Press <b>Play</b>.</li>
</ol>"""),
    ("onair", "On air", """
<p>The top of the window shows the song on air, how far it has played, what comes next, the clock and the
next item on the schedule. The badge says PLAYING, PAUSED or STOPPED; it turns red with DEAD AIR when the
<a href="page:silence">silence alarm</a> goes off, and with ENGINE OFFLINE when the window can't reach the
engine.</p>
<p><b>Play</b>, <b>Pause</b>, <b>Stop</b> and <b>Next</b> (the buttons at the bottom left, icons only: point at one for its name) control the queue (Stop can ask first: Options ›
General › Ask first). Play is lit while playing, Pause (amber) while paused; a paused song goes on from where
it was. Beside them, <b>Repeat playlist</b> (each item played goes back to the end of the queue) and <b>Repeat
track</b> (the song on air plays again and again; Next goes on to the next song). Timed events and voice
tracks are never repeated, nor the songs music scheduling picks (it picks fresh ones itself). The crossfade box sets how much songs overlap (0 = gapless). Ads and
anything else a timed event plays are heard to their end: no crossfade or mix point, the next starts as one ends;
an ad after a song waits until the song has faded out. The volume is this
PC's output only, not the stream; click the speaker to mute it and again to unmute (the stream goes on).</p>
<p>Next to the level meter, <b>LIM</b> shows how much the limiter is turning the station down so nothing is
louder than -1 dBFS: amber is normal now and then; red (more than 6 dB) means the music is too loud: lower
the loudness target in <a href="page:options">Options › Sound › Files</a>.</p>
<p>The status bar shows the streams, the mic, the sound card, the engine and the version.</p>"""),
    ("queue", "Queue", """
<p>The queue is what plays next, top first, with the time each item is expected on air (<i>Starts</i>).
<i>File › Add files…</i> (Ctrl+O) adds to the end, <i>Play next…</i> (Ctrl+Shift+O) puts files first.
Playlists (.m3u, .m3u8, .pls) are opened into their songs. Select rows and press Delete to remove them.</p>
<p>The song on air is the first row, green, with ■ to stop. Click ▶ on any other row, or double-click it, to play it
now (the song on air fades out quickly). Drag songs or whole folders onto the queue from <b>Files</b>, the <b>Library</b> or
Windows Explorer: they go where you drop them (a line shows where); a folder brings all its songs, in name
order.</p>
<p><b>Files</b> (beside the Library) shows this PC's folders: choose one to see its songs, or type in the
search to find songs in it and all its subfolders. Double-click a song, use <i>Add to queue</i> or
<i>Play next</i>, or drag it. It opens at the folder you used last.</p>
<p>The <b>Log</b> tab (beside the Queue) shows what happened, newest first: the player and engine starting,
each song on air, the mic, events, problems (in red). <i>Show</i> picks one kind; type to find a line.
<i>Show › Played</i> is the play log: when each song started, its title and the event it played in.</p>
<p>The silence at the start and end of each file is trimmed, and every file plays at the same loudness, with a
limiter so nothing is louder than -1 dBFS (<a href="page:options">Options › Sound › Files</a>). There too, the
<b>On-air processor</b> (Gentle, Standard, Loud) evens out the whole station in three bands (bass, voice,
treble); leave it off if your stream or transmitter already has a processor.</p>
<p><b>Cue points…</b> shows the song's waveform: click it to set where the song starts (cue in), where the
next song starts over it (mix) and where it ends (cue out); the mouse wheel zooms. <b>Level</b> turns one
file up or down. With headphones set (<a href="page:options">Options › Sound › Output</a>), the
<i>Listen</i> buttons play the song around each point, and a right-click on the waveform plays from there. A
song in the music folders without a mix point of its own mixes where its fade-out begins, and one whose intro
starts quietly (a fade-in) starts up to 4 s sooner, so its full sound comes as the song before fades
(<a href="page:options">Options › Sound › Files</a>, <i>Quiet intros sooner by</i>).</p>"""),
    ("library", "Library", """
<p>The Library tab lists every audio file in the music folders and their subfolders, with the tags. Type
words in the search to find songs by artist, title, album or folder; then <i>Add to queue</i> or
<i>Play next</i>. <i>Library › Rescan</i> reads the folders again (unchanged files are skipped).</p>
<p>Moving from another player: <i>Library › Import cue points…</i> brings RadioBOSS's cue in, mix and cue out
points from its database. RadioBOSS on the same PC is found by itself; from another PC, copy its
<b>tracks.db</b> (in %APPDATA%\\djsoft.net there, with RadioBOSS closed) and choose it with <i>Browse…</i>:
songs now in other folders are found by their file name in the music folders. mAirList's need no import: its
.mmd file beside each song is read by itself. Points set in RadiQ Player come first.</p>
<p><b>Song rules…</b> sets the selected songs' <b>rotation</b> (rested: never picked; light, normal, heavy,
power: how often they come round), <b>tempo</b> (slow, medium, fast) and <b>mood</b> (picked from a
list such as Love, Worship or Party, or <i>Other mood…</i> to type your own) for <a href="page:music">music scheduling</a>.</p>"""),
    ("music", "Music scheduling", """
<p>With music scheduling on, the engine keeps the queue topped up by itself, so there is no dead air.</p>
<ul>
<li><b>Categories</b> are folders of songs (Bongo, Gospel, Jingles…). Their songs come from the music library,
so a category's folders must be in the music folders: when one isn't, OK offers to add it (else the category
stays empty, "0 songs ⚠ not in the music folders").</li>
<li>A <b>clock</b> is the order of categories in an hour. <i>New…</i> asks its name (pick a common one, such as
Morning or Drive time, or type your own) and when it runs: the <b>hours</b> (click them in a grid) and the
<b>days</b> (every day, weekdays, the weekend or your own); the week grid is filled in. <i>Edit…</i> changes them.
Then <i>Add</i> its categories in the order they play (after the selected one). A category can't go twice in a row
(the clock goes round, so it adds nothing); with another between them, it plays more often.</li>
<li>The <b>week</b> grid says which clock each hour uses.</li>
<li><b>Rules</b> keep the same song and the same artist apart (a category can have its own). The tempo
rules keep too many songs of one tempo from playing in a row, and can stop a slow song going straight to a
fast one; the mood rule does the same for moods. A clock can prefer some <b>moods</b> (a Night clock with
Love songs, for example): in its hours those come first. Tick them in the clock's <i>Moods</i> list (up to 8:
the common moods, then those your songs have), or <i>Other mood…</i> to type one.</li>
<li><b>Timing</b>: near the next timed event (an ad break or program, RadiQ's too), and if you ask at the top of the hour, the songs
are chosen so the music gets there on time (with short fillers if needed).</li>
<li><b>Start and stop the music on its own</b> (Rules, off at first): the music starts by itself when a clock's
hours begin on the week grid, and stops after them (the last song is chosen to end then); other hours play
nothing. Pressing Stop in a clock's hours keeps it stopped until the next clock's hours begin. Timed events
still play when the music is stopped.</li>
</ul>
<p>Timed events (RadiQ's ads and programs too) cut in as before and the music goes on after them.
Open it with <i>Tools › Music scheduling</i>. To prepare an hour before it is on air, see
<a href="page:plans">Voice tracking ahead</a>.</p>"""),
    ("jingles", "Jingle buttons", """
<p>The Jingles tab has groups of 24 buttons: the station's jingles, a program's own, and so on. Choose the
group at the top; the pencil beside it adds, renames, moves or deletes groups (▶ before a group's name: one
of its jingles is playing). F1 to F12 play the first twelve buttons of the group shown.</p>
<p>With <a href="page:online">RadiQ Online</a> linked, a group can be a program's: in <i>Add a group</i> (or
<i>Rename this group</i>) pick the program at the top from RadiQ Online's timetable (its name fills in, e.g. "The Trend
jingles"). When that program starts, its group is shown by itself; after it, the first group not for a program comes
back. A program's days count as well as its time: a Saturday 09:00 program's group is shown only on Saturdays,
and the list says each program's days (e.g. "Mon–Fri 09:00 – 11:00", "Sat 09:00 – 11:00"). A group made for a
program not on air now isn't left shown: you are told when it will be, and you can pick it from the list to add its
buttons. A group you choose by hand stays until the next program begins. The pencil's <i>Show each program's group
while it is on air</i> turns this off.</p>
<p>A jingle plays at once over the music. Click it again to stop it. <b>Volume</b> is the volume of the
group's jingles (each group has its own; on top of the loudness levelling: 0 dB plays them as loud as the music), and <b>Music dips</b>
how much quieter the music (the playlist) gets while one of the group plays (0 = not at all). Both change a jingle
playing at once.</p>
<p>Right-click a button to choose its file, rename it, give it a colour, or set its own <b>volume</b>, its own
<b>music dip</b> (e.g. a bed under the presenter can dip the music more), <b>loop</b> (it plays again and
again, without a gap, until you click it) or move it to another group. A button shows what is set on it:
↻ loop, its volume in dB, ↓ its music dip. <i>Playback › Stop all jingles</i> (or <b>Stop all</b>) stops
them all, in every group.</p>"""),
    ("events", "Schedule", """
<p>The <b>Schedule</b> plays things at set times, on chosen weekdays and dates. It holds two kinds of item (the
<b>Type</b> column says which):</p>
<ul><li><b>Break</b>, <b>Program</b> and <b>Mention</b> come from <a href="page:online">RadiQ Online</a> (or from RadiQ
Bridge, which takes them from RadiQ Online). Ads are booked there, so everything about ads works for these only: proof of
play, missed ads played late, the check before each break and break recordings. Change them in RadiQ Online: the next
sync brings it.</li>
<li><b>Local</b>: the station's own, added here: the news, station IDs, a show. It plays at its times like the others,
without any of what is about ads.</li></ul>
<p>Not linked to RadiQ Online yet, the Schedule tab says where ads come from, with <i>Link this player</i> and <i>Join
RadiQ Online</i>.</p>
<p>How an item starts:</p>
<ul><li><b>Hard</b>: exactly on time; what is playing fades out. With
<i>Options › Schedule › After a break, carry on the song it cut</i> ticked (off unless turned on), the song comes back right after the break, from 2 seconds before
where it was cut (the queue says "Carries on from 2:31"), unless less than 30 seconds of it was left.</li>
<li><b>Soft</b>: after the current song ends.</li></ul>
<p>Each RadiQ Online break is checked 10 minutes before it (<i>Options › Schedule › Before a break</i>): every file it will play
is there and plays to its end, and all its ads are downloaded. A problem shows as a red line across
the main window (the break, in how long, which ad and why), in time to put it right, and goes to the people on the
Silence alarm page too (e-mail, SMS). <b>Sync now</b> asks RadiQ Online again for an ad not downloaded.</p>
<p><b>Break recordings</b>: each RadiQ Online break is recorded as it went out, from 5 seconds before it to 5 seconds after (an MP3,
a few MB), with the ads in it and where each starts: proof for a client that their ad aired.
<i>Tools › Break recordings…</i> lists them by day (Listen, Open the folder); in <i>Ads today</i>, right-click an ad › <b>Listen to its
break</b>. The ads are named as in RadiQ Online; point at them to see where each starts in the recording. A break that
starts while another is on air is in the same recording, both named. They are kept 30 days, then deleted (<i>Options › Schedule › Break recordings</i>: on or off, how long, another
folder). A program's recording isn't a break and isn't recorded, nor are Local items.</p>
<p><b>Program recordings</b>: whole shows recorded as they air (the morning show from 6 to 9), one MP3 each with every song,
ad and jingle in it and the minute it played: for re-runs, podcasts, or a sponsor's proof. <i>Tools › Program recordings…</i>:
turn it on in <b>Shows and settings</b> and add the station's shows (name, time, days; one ending after midnight is recorded
to its end the next morning); when the player is linked to RadiQ Online, every program in its timetable can be recorded by
itself. When two overlap (the news inside the morning show), the longer one is recorded. <b>Record</b>: what the player
plays has the music, ads and jingles, but a presenter talking on the mixing desk's mic isn't in it; connect the desk's
program (record) output to the PC's line-in and choose that input. If it can't be opened, the player's own sound is
recorded and the window says why. Kept 14 days (you can change it), in <i>program recordings</i> in the data folder or a folder you choose (<b>Save in</b> › Choose…);
an hour at 128 kbps is about 60 MB. <b>Save as</b>: one file for the whole show (a 3-hour show is one MP3 of about 180 MB), or a file every 15, 30 or 60 minutes, named (part 1), (part 2)…, one after the other without a gap.</p>
<p>The <b>Schedule</b> tab lists what runs next first, the soonest at the top (today's, then the next days'); then
items that don't run any more (their last day gone), then those turned off, in grey.</p>
<p>The <b>Schedule</b> menu has everything about it: <i>Add to the schedule…</i> (Ctrl+E), <i>Show the schedule</i>,
and for the item chosen in the list <i>Edit</i>, <i>Enable</i>, <i>Disable</i>, <i>Move</i>,
<i>Run now</i> and <i>Delete</i>; <i>Reminder before scheduled items…</i> sets the reminder.</p>
<p><i>Add…</i> (a Local item): first <i>Choose files…</i> (the item takes the first file's name; change it if you
like). Then its times and days, in a grid: a row for every half hour of the day (<b>Every</b> changes
that to 5, 10, 15, 20 minutes or an hour, and is kept for next time) and a column for each day. Nothing is
ticked at first: click a box to tick or untick that day at that time; click a time (at the side) to tick
its whole row, or a day (at the top) to tick that day at the times already ticked. For a time between the
rows (e.g. 6:05 PM, or to the second), set it under <b>Another time</b> (12 AM is midnight, 12 PM is noon)
and click <i>Add</i>: it gets a row of its own to tick. Under the grid, a line sums up what is ticked.
Then, if you want, <b>From</b> (its first day) and <b>Until</b> (its last day): after its last day it
has expired, stays in the list greyed with "(expired)" and doesn't run. The list shows times with AM/PM.</p>
<p><i>Run now</i> plays an item at once. <i>Edit…</i> (or a double-click on it) changes an item: its
name, time, days, dates, files and how it starts.</p>
<p><b>Several times.</b> An item can run at more than one time, each on its own days (e.g. the news at
7:00 AM Monday to Friday and 9:00 AM Saturday and Sunday): tick them in the grid. The Schedule list shows a
row for each time.</p>
<p><b>Items at the same time</b> play one after another, as a block: the <b>Order</b> column shows each
one's place ("1 of 3"). Right-click one › <i>Move</i> › First, Up, Down or Last to change the order.</p>
<p><b>Right-click an item</b> for <i>Edit…</i>, <i>Enable</i>, <i>Disable</i> (it stays in the list,
greyed with "(off)", and doesn't run), <i>Move</i>, <i>Run now</i> and <i>Delete</i>.</p>
<p><b>Reminder.</b> A few seconds before an item starts, the countdown at the top (<i>Next on the schedule</i>)
turns blue and a quiet line across the window says what comes up, at what time and how ("Coming up: ...").
Nothing is wrong: it is only a reminder. How many seconds (10 at first; 0
turns it off): <i>Settings › Options › Schedule</i> (or <i>Schedule › Reminder before scheduled items…</i>). It makes no sound (that would go on air).</p>"""),
    ("mic", "Mic and voice tracks", """
<p><i>Tools › Mic / line input…</i> picks the input (a mic or a desk's line out), its gain and how much the
music dips under it. The <b>Mic</b> button (Ctrl+M) opens and closes it. The voice can be cleaned up there:
a <b>bass cut</b> against rumble and pops, <b>presence</b> for a clearer voice, a <b>de-esser</b> that
softens sharp "s" sounds, a <b>noise gate</b> that turns the room down between words and a <b>compressor</b> that evens the voice out.</p>
<p>Up to four inputs can be set up there (<b>Add…</b>): a guest's mic or a phone line, each with its own name,
gain and processing. Each gets its own button next to <b>Mic</b>; the music dips by the most of those open.
Voice tracks are recorded from the first.</p>
<p><b>No sound from the mic</b> (its meter stays empty, a recording is silent): Windows may have it muted, in
<i>Settings › System › Sound › Input</i> or with the laptop's mic key. Windows then gives silence, not an
error; the Voice tracks window says so when it records nothing.</p>
<p><i>Tools › Voice tracks…</i> (Ctrl+R) records a link from the input and puts it after a song: it starts
over the song's end and the next song starts as it finishes. <b>Listen</b> plays the selected recording on the
headphones, to hear it before it goes on air (press it again to stop). With <i>Hear the songs on the headphones</i> ticked
and the song it goes after selected in the queue, it plays between its songs as it will on air: the end of the song
before, your voice where it starts, then the song after where it starts. <b>Edit…</b> trims a recording and sets its
level; there you can also cut out a part in the middle (a stumble) and draw fades by hand on the waveform. With <i>Hear the songs on the headphones</i>, the end of the song before plays in your headphones
and recording starts at the right moment; <b>Song after ▶</b> starts the next song under your voice.
<b>Delete…</b> (or the Delete key) deletes a recording you don't need, with its file; not one that is in the
queue or on air (take it out of the queue first).</p>"""),
    ("plans", "Voice tracking ahead", """
<p><i>Tools › Voice tracking ahead…</i> prepares a coming hour: choose the day and the hour and press
<b>Make plan</b> (or plan several hours at once). The songs are picked now, as music scheduling would,
each with the time it is expected on air.</p>
<p>Select a song and record a link after it, the same way as in <a href="page:mic">Voice tracks</a>; the next
song is then selected, ready for the next link. <b>Another song</b> picks a different one, and songs can be
removed or moved.</p>
<p>When the hour comes (with music scheduling on) the station plays the plan with your links. If the music
reaches the hour late, what was planned to be over is passed.</p>"""),
    ("stream", "Streaming", """
<p><i>Tools › Streaming…</i> sends the station to up to four Icecast or Shoutcast servers at once, each at
its own bitrate, as MP3 (or Ogg Vorbis to Icecast) with the song titles. For a Shoutcast 2 server with
several streams, set the <b>Stream ID</b>. Each reconnects by itself; the status bar shows ● Streaming or
● Stream down.</p>"""),
    ("silence", "Silence alarm", """
<p><i>Tools › Silence alarm…</i> watches for dead air while playing (10 s under -50 dBFS by default). It can
skip the silent song, play a fallback file, playlist or folder when nothing is left, and call a webhook
(for example to send a Telegram message) when the silence starts and ends.</p>
<p>With <i>Start and stop the music on its own</i> (Music scheduling), nothing is on air once the clocks stop the music, so
the alarm goes off then too (only the alerts: nothing is skipped or played); untick <b>Also when the music clocks stop the
music</b> if something else is on air in those hours.</p>
<p><b>Listen to the stream</b>: put the station's public stream address there (<i>Use my stream</i> fills in the one
this player sends) and the player listens to it like a listener does. If listeners hear silence, or the stream is down, while it plays, the window shows
<b>STREAM SILENT</b> and the alerts are sent.</p>
<p>The <b>E-mail</b> tab sends the alerts by e-mail: choose the <b>Provider</b> (Gmail, Outlook, Microsoft 365, Yahoo)
and the server is filled in; for Gmail the password is an app password from Google Account › Security › App passwords. The <b>SMS</b> tab sends them by SMS: choose the <b>Service</b>
(Africa's Talking, Beem Africa, NextSMS, Twilio, Infobip, or <i>Other</i>: any service that sends with a web address,
with {to} and {message} in it) and fill in what it asks for (an account with credit). Once a studio phone is paired
(Settings › OnAir Phone), <i>OnAir Phone (the studio phone)</i> is listed too: the phone sends the alerts from its own SIM
through RadiQ Online, so no SMS account is needed, only the phone's airtime; only <b>Send to</b> is asked. Numbers go
with the country code: +255712345678. The line beside <b>Send a test alert</b> says who is told (it can be clicked once someone is); it saves and tries them all.</p>"""),
    ("options", "Options", """
<p><i>Settings › Options…</i> (Ctrl+,) has:</p>
<ul>
<li><b>General</b>: start with Windows, restart the player if it crashes, resume playback, the splash, closing the engine with the window, asking before closing, <i>Ask first</i> (a Yes/No question before Stop, clearing the queue or deleting a timed event; off at first), and
checking for a new version once a day (shown at the top right of the menu bar and at the bottom right; also <i>Help › Check for updates…</i>, and turned on or off with <i>Help › Check for updates automatically</i>).
On Windows, <b>Update to …</b> then <b>Download and install</b> downloads it inside the player and checks it against
the published file; <b>Install now</b> closes the player for about half a minute, puts the new version in place of
the old one and opens it again, playing on. The settings, the schedule and the music are not touched; if the install
fails, the old version stays. <b>Install later</b> keeps the download for the top-right button.</li>
<li><b>Appearance</b>: dark, light, or the same as Windows.</li>
<li><b>Schedule</b>: the reminder before a scheduled item, scripts shown on screen, the check before a break, break recordings.</li>
<li><b>Backup</b>: a copy of what exists only on this PC (settings, schedules, the play log, RadiQ Online's copy and
the proof of play waiting), made every day by itself and with <i>Back up now</i>. Choose a folder on another drive or
a USB disk. <i>Restore…</i> puts a backup back: the engine restarts from it, and a backup of how things were is made
first, so it can be undone.</li>
<li><b>RadiQ Online</b>: the direct link (see <a href="page:online">RadiQ Online</a>), and the station as RadiQ
Online has it (name, slogan, contacts, logo).</li>
<li><b>RadiQ Bridge</b> (straight there: <i>Settings › RadiQ Bridge…</i>, Ctrl+Shift+B): what to enter in RadiQ Bridge's player settings (choose RadiQ Player; the IP
address, with <i>Copy</i>, the port and the password), whether RadiQ Bridge is connected and when it was last
in touch (or refused: a wrong password). The password is optional on a PC of its own and applies at once;
<i>Allow other PCs on the network</i> lets RadiQ Bridge on another PC connect, at this PC's address shown
there (set a password then). A new port or that tick restarts the engine (a few seconds of silence).</li>
<li><b>Output</b>: the sound card, its extra delay, the crossfade, and the <b>headphones</b> output for
hearing songs while you prepare (it never goes on air). A new card or delay is used once the engine starts
again: after saving it asks to restart it now (a few seconds of silence; it plays on), or later with
<i>File › Restart the engine</i>.</li>
<li><b>Files</b>: silence trimming, loudness, the limiter, the on-air processor and the automatic mix points.</li>
</ul>"""),
    ("online", "RadiQ Online", """
<p>A station that runs RadiQ Player needs no RadiQ Bridge: the player links to the station's RadiQ Online account
itself. In <i>Settings › Options › RadiQ Online</i> (straight there: <i>Settings › RadiQ Online…</i>, Ctrl+Shift+L, or
click <b>RadiQ Online</b> at the bottom of the window) tick <b>Link this player to RadiQ Online</b>, enter the
station's <b>account id</b> and <b>API key</b> (the ones RadiQ Bridge uses), press <b>Test the connection</b>,
then <b>Save</b>.</p>
<p><b>No RadiQ Online account yet?</b> The player is free; RadiQ Online (the clients, bookings, invoices and proof
of play) is a subscription. <i>Settings › Join RadiQ Online…</i> (or <b>Join RadiQ Online…</b> on the Options page)
shows the plans with their prices for your country, and the free trial where there is one. Choose a plan, fill in the
station's details (name, location, your e-mail and mobile; in the notes its frequency or stream link) and press
<b>Send the request</b>. There is no sign-up here: RadiQ's team checks each station, usually by listening to it on air,
and contacts you. The window then shows where the request is (<b>Sent</b>, <b>In touch</b>, <b>Approved</b>), asked
again each time it is opened; once approved, RadiQ's team gives you the account id and API key for this page.</p>
<p>Taking over from RadiQ Bridge or the older RadiQ app on this PC? Press <b>Import from an earlier RadiQ…</b> on the
same page and pick its folder (where its Radiq.exe is, e.g. C:\\radiq_app). The player shows what it found (the
station, its RadiQ Online account, how many ad files), then takes its link (tested first: nothing is saved if it
doesn't connect) and copies the ad files it downloaded, so nothing is typed or downloaded again. The breaks,
programs and clients come from RadiQ Online at the first sync. The earlier RadiQ's folder is only read: close it
afterwards (or turn its RadiQ Online sync off), or both would air the same breaks.</p>
<p>The first time the player is linked to an account, a <b>Connected to RadiQ Online</b> window shows the station's
name and logo (not your station? check the account id) and follows the first sync line by line: the profile, the ads'
audio downloading, today's and tomorrow's breaks and the next one, the programs timetable. It says whether the player
is playing (breaks only air while it plays, with a <b>Play</b> button) and whether breaks start on the dot, and
leads on to <b>Ads today</b>, the <b>Schedule</b>, the <b>Programs timetable</b> or pairing the <b>OnAir Phone</b>. It
shows once per account.</p>
<ul>
<li>Every few minutes (<i>Sync every</i>) it syncs in the order RadiQ Bridge does: the station's profile, the
<b>clients</b>, the <b>ads</b> (each a client's) and the week of ad breaks (<b>events</b>), then the programs
timetable. It downloads the ad files and checks that each plays. <b>Ads today</b> names each ad's client.
<b>Delete ad files no longer used</b> (on unless turned off) deletes an ad's old file once RadiQ Online has given it a
new one, and the files of ads removed there: after a sync, a day after nothing (no ad, break, queued item or script)
uses them. Program and call recordings are never touched. A file that doesn't is left out of its break and named on the page.</li>
<li>Today's and tomorrow's breaks go into the <a href="page:events">Schedule</a> (made by RadiQ Online: change them
in RadiQ Online, the next sync brings it). A program plays from its recording on this PC at its own time. The player
asks every 5 minutes (or press <b>Sync now</b>): a break or program booked just before its time that comes up to 5
minutes late still plays, at once (the log says "it plays now"); later than that it is missed (Ads today).</li>
<li>Everything is kept on this PC: the breaks air when the internet is down, and the proof of play (each ad, when
it really started) waits here until RadiQ Online is back.</li>
<li><i>Tools › RadiQ Online ads…</i> lists every ad RadiQ Online has for the station, like RadiQ Bridge's Ads window:
its client, length, whether it is on this PC (<b>✓ Downloaded</b>; <b>Not booked</b>: an ad not booked this week isn't
downloaded until it is; <b>⚠ Not downloaded</b> with why), how often it is booked this week and when it plays next.
Search, the types, <b>Not ready</b>; the selected one's details, <b>Listen</b> on the headphones (never on air), <b>View
script</b> for a mention, and <b>Sync now</b>.</li>
<li>The bottom bar follows each sync as it goes (<b>⟳ Syncing RadiQ Online: downloading ads 3 of 7</b>), then says when
it last synced and how many new breaks it brought (<b>● RadiQ Online · synced 15:41 · 1 new</b>; the new ones in its
tip). Click it for the ads, Ads today, Sync now and its Options page.</li>
<li>The light at the bottom of the window: <b>● RadiQ Online</b> green linked, <b>⚠</b> amber a problem (the
breaks already here still air). Click it to open the page.</li>
<li>A <b>mention</b> (a script the presenter reads) opens full-size at its time, a tab each, with
<i>Options › Schedule › Scripts › Show scripts to read on air</i> ticked (off unless turned on). It is reported to
RadiQ Online as aired only when the presenter presses <b>Done reading</b> (closing it with ✕ doesn't count); one
nobody read shows <b>Missed</b> in Ads today. So for mentions, turn the scripts on. Also there, each off unless turned on: the music lowered while it is shown (how far;
60 dB: silent) and back up at Done reading, and mic 1 opened while it is shown. Jingle buttons and the mic aren't
lowered.</li>
<li>The <b>programs timetable</b> comes too (<i>Tools › Programs timetable</i>: the week with the days across and a row per time slot, each program with
its presenters, today's column marked and the one on air now in green): each ad's
proof of play names the program it aired in. Programs are made in RadiQ Online.</li>
<li>While linked, RadiQ Bridge's own events in this player are turned off, or every ad would air twice; turn off
RadiQ Bridge's link to this player.</li>
</ul>
<p><b>Ads today</b> (a tab in the right column) lists today's ads: each one played or mention read, with its break,
and whether RadiQ Online has its proof of play (<b>✓ Sent</b>, <b>Waiting</b> while the internet is down, or
<b>Refused</b>); an ad whose break went by more than 5 minutes ago without it shows <b>Missed</b> in red. The tab is greyed
until RadiQ Online is linked to this player: clicking it then says so, with <i>Link RadiQ Online…</i>.</p>
<p>A missed ad can still air today, by hand: choose it (Ctrl or Shift for several, or right-click › <i>Choose all
missed</i>) and press <b>Play next</b> (after what is on air) or <b>Play now</b> (what is playing fades out, as for a
break). It shows <b>To play late</b> until it airs, then <b>Played late</b>, and RadiQ Online gets it as played, with
its break's time and the time it really aired. A missed mention opens its script again; it counts once the presenter
presses Done reading.</p>
<p>While ads are missed, a line across the main window says so (how many, which breaks), with <b>Show them</b> (Ads
today, the missed ones chosen) and <b>Play them next</b> (all of them, after what is on air). ✕ hides it until more
are missed. It is off by default: turn it on in
<i>Options › RadiQ Online › Missed ads</i>; and it shows only when RadiQ Online is linked to this player. The missed ones are known right after a restart,
even without internet: the week's breaks are kept on this PC.</p>"""),
    ("phone", "OnAir Phone", """
<p>RadiQ OnAir is the studio phone app: listeners' SMS and calls go from the phone to RadiQ Online, and RadiQ Player
shows them (with <a href="page:online">RadiQ Online</a> linked). Open <i>Settings › OnAir Phone…</i>.</p>
<ul>
<li><b>Phones</b> (the first tab: pair before anything comes): <b>Pair a phone…</b> first opens the OnAir Phone terms
(what is collected, and the station's duties such as telling callers about recordings): the first time, and again when
they change, someone responsible for the station types their name and role, ticks that they accept them for the
station, and presses <b>Accept</b>. Then a QR code shows; scan it with RadiQ OnAir on the phone. <b>Terms and
privacy ›</b> opens them to read at any time. <b>Unpair</b> a lost or replaced phone.</li>
<li><b>Client SMS</b>: RadiQ Online can send each client an SMS from the phone a few minutes before their ad. Set
the minutes and the wording here; today's SMS and how each went are listed. The player tells RadiQ Online when each
break is really expected, so the SMS goes on time even when a break moves.</li>
<li>At the bottom of the window: the phone's light (green online, amber a problem such as a low battery, red
silent), <b>Messages</b> with how many are new, a bar while a listener's call rings (with their calls this week), and
each new SMS for a minute.</li>
</ul>
<p><b>Messages</b> (<i>Tools › Messages…</i>, Ctrl+Shift+M, or click a new SMS's line): a window to read listeners'
SMS and calls on air. Each is a card with the listener's initials, name or number, when it came and its programme;
the newest at the top, new ones outlined until clicked, <b>Mark all as read</b> or the window closed. Show All, SMS or
Calls, one programme (an SMS starting with a programme's code, e.g. "KBS salamu…", is that programme's; others the
one on air when it came), or search a name, number or words. A call RadiQ OnAir recorded has <b>Play next</b>: its recording goes next in the
queue, to play it on air. <b>A+</b> and <b>A−</b> make the text bigger or smaller
to read from the mic (kept). Keep it open beside the player or on a second screen: new messages come within a few
seconds.</p>"""),
    ("radiq", "With RadiQ Bridge", """
<p>RadiQ Bridge drives RadiQ Player like RadioBOSS, mAirList, ZaraRadio, Jazler and PlayIt Live: choose
RadiQ Player in RadiQ's <i>Settings › Options › Radio player</i>. RadiQ adds each ad break and program as a
<a href="page:events">Schedule</a> item and confirms the plays from RadiQ Player's play log.</p>"""),
    ("trouble", "When something is wrong", """
<ul>
<li><b>ENGINE OFFLINE</b>: the engine isn't running. Close and open the window; it starts the engine.</li>
<li><b>Output lost</b>: the sound card is gone. The engine waits for it and keeps the schedule on time.</li>
<li><b>DEAD AIR</b>: see the <a href="page:silence">silence alarm</a>.</li>
<li>To send RadiQ what happened: <i>Help › Report a problem…</i> saves the engine's log in one file.</li>
</ul>"""),
]

# the guide's languages: (name, window title, search hint, pages)
GUIDES = {
    "en": ("English", "RadiQ Player User Guide", "Search, e.g. jingle, stream, mic", GUIDE),
    "sw": ("Kiswahili", guide_sw.TITLE, guide_sw.SEARCH, guide_sw.GUIDE),
}


def page_html(title, body):
    return (f"<html><body style='font-family:\"{theme.FONT}\"; font-size:10.5pt; color:{theme.TEXT};'>"
            f"<h2 style='color:{theme.TEXT_STRONG}; font-weight:600;'>{title}</h2>{body}</body></html>")


class UserGuide(QDialog):
    """Help › User Guide: the language, the contents and a search on the left, the page on the right."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.window = parent
        settings = getattr(parent, "window_settings", None) or {}
        self.language = settings.get("guide_language") if settings.get("guide_language") in GUIDES else "en"
        self.page = "start"
        self.resize(900, 600)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        split = QSplitter()
        left = QVBoxLayout()
        side = QWidget()
        side.setLayout(left)
        left.setContentsMargins(0, 0, 0, 0)
        self.languages = QComboBox()
        for key, (name, *_rest) in GUIDES.items():
            self.languages.addItem(name, key)
        self.languages.setCurrentIndex(self.languages.findData(self.language))
        self.languages.currentIndexChanged.connect(lambda _: self.set_language(self.languages.currentData()))
        left.addWidget(self.languages)
        self.search = QLineEdit()
        self.search.addAction(theme.icon("search", theme.TEXT_DIM), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self.filter)
        self.contents = QListWidget()
        self.contents.setObjectName("bordered")
        self.contents.currentItemChanged.connect(lambda item, _: item and self.open(item.data(Qt.ItemDataRole.UserRole)))
        left.addWidget(self.search)
        left.addWidget(self.contents, 1)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self.link)
        self.view.setStyleSheet(f"QTextBrowser {{ background: {theme.PANEL}; border: 1px solid {theme.LINE};"
                                f" border-radius: 8px; padding: 12px 18px; }}")
        split.addWidget(side)
        split.addWidget(self.view)
        split.setSizes([240, 660])
        layout.addWidget(split, 1)
        self.set_language(self.language)

    @property
    def pages(self):
        return GUIDES[self.language][3]

    def set_language(self, language):
        """Shows the guide in `language` ("en", "sw"), at the same page, and remembers it."""
        self.language = language if language in GUIDES else "en"
        _name, title, hint, pages = GUIDES[self.language]
        self.languages.blockSignals(True)
        self.languages.setCurrentIndex(self.languages.findData(self.language))
        self.languages.blockSignals(False)
        self.setWindowTitle(title)
        self.search.setPlaceholderText(hint)
        self.contents.blockSignals(True)
        self.contents.clear()
        for page_id, page_title, _body in pages:
            item = QListWidgetItem(page_title)
            item.setData(Qt.ItemDataRole.UserRole, page_id)
            self.contents.addItem(item)
        self.contents.blockSignals(False)
        self.filter(self.search.text())
        self.open(self.page)
        window = self.window
        if window is not None and hasattr(window, "save_window_settings") and window.window_settings.get("guide_language") != self.language:
            window.save_window_settings({**window.window_settings, "guide_language": self.language})

    def open(self, page_id):
        for n, (pid, title, body) in enumerate(self.pages):
            if pid == page_id:
                self.page = pid
                self.view.setHtml(page_html(title, body))
                for row in range(self.contents.count()):
                    if self.contents.item(row).data(Qt.ItemDataRole.UserRole) == pid:
                        self.contents.blockSignals(True)
                        self.contents.setCurrentRow(row)
                        self.contents.blockSignals(False)

    def link(self, url):
        text = url.toString()
        if text.startswith("page:"):
            self.open(text[5:])
        else:
            QDesktopServices.openUrl(url)

    def filter(self, text):
        words = text.lower().split()
        for row in range(self.contents.count()):
            item = self.contents.item(row)
            page = next(p for p in self.pages if p[0] == item.data(Qt.ItemDataRole.UserRole))
            haystack = (page[1] + " " + page[2]).lower()
            item.setHidden(not all(word in haystack for word in words))


def link_label(text, url):
    label = QLabel(f"<a href='{url}' style='color:{theme.CYAN}; text-decoration:none;'>{text}</a>")
    label.setOpenExternalLinks(True)
    return label


class SupportDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Contact Support")
        self.setFixedSize(420, 260)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        heading = QLabel("Contact RadiQ")
        heading.setStyleSheet("font-size: 13pt; font-weight: 600;")
        layout.addWidget(heading)
        about = QLabel("We're here to help with RadiQ Player, RadiQ Bridge and RadiQ Online.")
        about.setObjectName("muted")
        about.setWordWrap(True)
        layout.addWidget(about)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        for label, text, url in CONTACTS:
            form.addRow(label, link_label(text, url))
        layout.addLayout(form)
        tip = QLabel("Reporting a problem? Help › Report a problem… saves the engine's log for us as well.")
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        layout.addStretch()
        row = QHBoxLayout()
        row.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)


def tail(path, lines=300):
    try:
        with open(path, "rb") as file:
            file.seek(0, 2)
            size = file.tell()
            file.seek(max(0, size - 200_000))
            text = file.read().decode("utf-8", "replace")
        return "\n".join(text.splitlines()[-lines:])
    except OSError:
        return ""


def without_secrets(config):
    config = json.loads(json.dumps(config))
    if config.get("password"):
        config["password"] = "(hidden)"
    stream = config.get("stream") or {}
    if stream.get("password"):
        stream["password"] = "(hidden)"
    alert = config.get("silence_alert") or {}
    if alert.get("webhook"):
        alert["webhook"] = "(hidden)"
    return config


class ProblemDialog(QDialog):
    """Help › Report a problem: the engine's latest log lines, to copy, or to save with the versions and the
    settings (passwords and webhooks left out) in one zip for support."""

    def __init__(self, window, data_dir, version):
        super().__init__(window)
        self.window = window
        self.data_dir = Path(data_dir)
        self.version = version
        self.setWindowTitle("Report a problem")
        self.resize(820, 560)
        layout = QVBoxLayout(self)
        intro = QLabel("What the engine wrote down most recently (newest at the bottom). Save a report and send "
                       "it to support@radiq.io with a few words about what happened and when.")
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        layout.addWidget(intro)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setStyleSheet(f"QPlainTextEdit {{ background: {theme.FIELD}; border: 1px solid {theme.BORDER};"
                                f" border-radius: 6px; font-family: Consolas, monospace; font-size: 9pt; }}")
        layout.addWidget(self.text, 1)
        row = QHBoxLayout()
        self.only_errors = QPushButton("Only problems")
        self.only_errors.setCheckable(True)
        self.only_errors.setAutoDefault(False)
        self.only_errors.toggled.connect(self.load)
        row.addWidget(self.only_errors)
        row.addStretch()
        for text, slot in (("Copy", self.copy), ("Open the log", self.open_log), ("Save a report…", self.save),
                           ("Close", self.close)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            button.setAutoDefault(False)
            if text == "Save a report…":
                button.setObjectName("primary")
            row.addWidget(button)
        layout.addLayout(row)
        self.load()

    WORDS = ("error", "fail", "lost", "panic", "stopped", "dead air", "can't", "couldn't", "underrun", "missing",
             "not found", "restart", "hang")

    def load(self):
        text = tail(self.data_dir / "engine.log")
        if self.only_errors.isChecked():
            text = "\n".join(line for line in text.splitlines() if any(w in line.lower() for w in self.WORDS))
        self.text.setPlainText(text or "(nothing written yet)")
        self.text.verticalScrollBar().setValue(self.text.verticalScrollBar().maximum())

    def copy(self):
        QGuiApplication.clipboard().setText(self.text.toPlainText())

    def open_log(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.data_dir / "engine.log")))

    def save(self):
        name = f"RadiQ Player report {datetime.now():%Y-%m-%d %H%M}.zip"
        path, _ = QFileDialog.getSaveFileName(self, "Save a report", str(Path.home() / "Desktop" / name), "Zip (*.zip)")
        if not path:
            return
        try:
            config = json.loads((self.data_dir / "config.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            config = {}
        about = {"window": self.version, "saved": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "status": self.window.status or None}
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as report:
            report.writestr("about.json", json.dumps(about, indent=2))
            report.writestr("config.json", json.dumps(without_secrets(config), indent=2))
            report.writestr("engine.log", tail(self.data_dir / "engine.log", 5000))
            for extra in ("playlog.jsonl",):
                lines = tail(self.data_dir / extra, 500)
                if lines:
                    report.writestr(extra, lines)
        self.window.footer.setText(f"Report saved: {path}")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))


RELEASES = [
    ("0.21.1", "2026-11-29", [
        "RadiQ Player now has a Windows installer: RadiQ-Player-0.21.1-windows-setup.exe. It installs for the Windows "
        "user without an administrator password, adds RadiQ Player to the Start menu and the desktop, and to Windows "
        "Settings › Apps, where it can be uninstalled. If the player is open, setup closes it first (it asks) and "
        "opens it again at the end. The station's settings, schedule, music library and play log are kept, also when "
        "it is uninstalled. The zip stays for a portable copy.",
        "Installed over an unzipped copy, Start with Windows now opens the installed player.",
        "After an update installs itself, Windows Settings › Apps shows the new version too.",
        "This release is for Windows; the macOS and Linux builds follow.",
    ]),
    ("0.21.0", "2026-11-28", [
        "Program recordings (Tools › Program recordings…): whole shows recorded as they air, from what the player "
        "plays or from the mixing desk's output on a line-in. Add the station's shows (name, time, days), or record "
        "RadiQ Online's programs timetable when linked. Save each show as one MP3 or a file every 15, 30 or 60 "
        "minutes, with a list of what played and when; each recording has its own Listen. The status bar shows "
        "● REC and the show's name while one records.",
        "Messages (Tools › Messages…, Ctrl+Shift+M, or Messages on the toolbar): listeners' SMS and calls from the "
        "studio phone as large cards to read on air, newest at the top, new ones outlined and counted. Show SMS or "
        "calls, one programme, or search; A+ and A− change the text size. A recorded call has Play next.",
        "OnAir Phone moved to Settings › OnAir Phone…. Pairing a phone needs the player linked to RadiQ Online first "
        "(the window says how), then the station accepts the OnAir Phone terms (name, role and a tick) before the "
        "first code. Terms and privacy › shows them at any time.",
        "Timed events are now the Schedule: RadiQ Online's items show as Break, Program or Mention, the station's own "
        "as Local. Ads come from RadiQ Online; the check before a break and break recordings are for its breaks.",
        "Join RadiQ Online (Settings › Join RadiQ Online…): the plans for your country and a request for the "
        "station's account, sent to RadiQ's team, which checks each station. The player stays free.",
        "This version uses RadiQ Online's demo server (api.demo.radiq.io). A player already linked keeps its address.",
        "Settings › RadiQ Online… is now Ctrl+Shift+L (Ctrl+Shift+O stays Play next…).",
        "This release is for Windows; the macOS and Linux builds follow.",
    ]),
    ("0.20.6", "2026-11-24", [
        "Music scheduling with Repeat playlist on: the songs the hour clocks pick are no longer put back in the queue. "
        "They kept the queue full, so no new song was picked and the same one or two came round again and again. "
        "Songs and folders you add yourself still repeat.",
        "The PC is kept awake while the player runs: Windows no longer puts it to sleep or turns the screen off by "
        "itself (a sleeping PC goes silent and misses its breaks). You can still lock it. Settings › Options › "
        "General › Starting › Keep this PC awake while the player runs (on).",
        "This release is for Windows; the macOS and Linux builds follow.",
    ]),
    ("0.20.5", "2026-11-23", [
        "Options › Output: after you change the sound card or its delay, the player asks to restart the engine so the "
        "change takes effect now (a few seconds of silence; it plays on). No leaves it for File › Restart the engine.",
        "Options saved before the list of sound cards had loaded no longer switches the station to Windows' default "
        "output: your card is kept.",
        "This release is for Windows; the macOS and Linux builds follow.",
    ]),
    ("0.20.4", "2026-11-23", [
        "RadiQ Online: a player left running past midnight took the day before's plays for the new day's, at the same "
        "break times. A break missed (the PC asleep, say) wasn't listed in Ads today, and a mention read on air wasn't "
        "reported, so RadiQ Online counted it missed. Each day now counts only its own plays.",
        "Keep a studio PC from sleeping: RadiQ Player can't play while Windows is asleep.",
        "This release is for Windows; the macOS and Linux builds follow.",
    ]),
    ("0.20.3", "2026-11-21", [
        "The update window shows the download's progress in words (how many MB of how many) under the bar.",
        "From 0.20.2 on, this version installs itself: Update to 0.20.3 at the top right, then Download and install.",
        "This release is for Windows; the macOS and Linux builds follow.",
    ]),
    ("0.20.2", "2026-11-21", [
        "Updates install themselves: a new version shows at the top right (Update to …); Download and install "
        "downloads it in the player, checks it, and Install now puts it in place in about half a minute and plays "
        "on. The settings, the schedule and the music are not touched; if it fails, the old version stays.",
        "This version is installed by hand once (replace the files as before); the versions after it install "
        "themselves.",
        "This release is for Windows; the macOS and Linux builds follow.",
    ]),
    ("0.20.1", "2026-11-21", [
        "Events: long names and the Plays column are shortened with … again (0.20.0 spilled them out of their rows).",
        "Events › Plays names RadiQ Online's ads as RadiQ Online does (DSTV Bampa to Bampa, not the file's name); "
        "point at it for each ad and its file.",
        "Tables fill their width again (OnAir Phone's Phones and Today's client SMS, Options › Backup), and OnAir "
        "Phone › Messages and calls shows a client's whole name and number on one line.",
        "Today's client SMS says in words how each went (On the phone, to send at its time; Waiting for the phone; "
        "Not sent and why).",
        "This release is for Windows; the macOS and Linux builds follow.",
    ]),
    ("0.20.0", "2026-11-20", [
        "Taking over from RadiQ Bridge or the older RadiQ app: Options › RadiQ Online › Import from an earlier RadiQ… "
        "takes its RadiQ Online link and the ad files it downloaded, so nothing is typed or downloaded again.",
        "RadiQ Online and RadiQ Bridge one step away: Settings › RadiQ Online… (Ctrl+Shift+O) and RadiQ Bridge… "
        "(Ctrl+Shift+B); the bottom bar shows RadiQ Online even before it is linked.",
        "Tools › RadiQ Online ads…: every ad, whether it is on this PC, its client, when it is booked and plays next, "
        "with Listen; the bottom bar follows each sync and says what it brought.",
        "A break booked in RadiQ Online a few minutes before its time now airs as soon as the sync brings it.",
        "The silence alarm can send its SMS from the studio phone paired in OnAir Phone (no SMS account needed).",
        "The Programs timetable is a week, as in RadiQ Bridge: the days across, each program with its presenters, "
        "today and the program on air marked.",
        "Break recordings name the ads as RadiQ Online does, and two breaks close together share one recording.",
        "The missed-ads line across the main window is off by default (Options › RadiQ Online › Missed ads).",
        "Smaller fixes: OnAir Phone's client SMS wording box and list, tables' text, multi-line cells.",
        "This release is for Windows; the macOS and Linux builds follow.",
    ]),
    ("0.19.0", "2026-11-20", [
        "RadiQ Online linked directly: a station on RadiQ Player needs no RadiQ Bridge. Options › RadiQ Online "
        "syncs the ads, the week of breaks, the programs timetable and the station's profile, downloads and checks "
        "the ad files, airs offline, and sends the proof of play for each ad.",
        "Ads today: today's ads played, waiting and missed, with their clients; missed ads can be played late by "
        "hand (Play next or Play now) and are reported with their break's time; a line across the main window "
        "says when ads were missed, even right after a restart without internet.",
        "The check before each break: 10 minutes before, every file is checked (there and playing to its end) and "
        "a RadiQ Online break's ads all downloaded; a problem shows as a red line and goes to the alarm's people.",
        "Break recordings: each break is recorded as it went out, with its ads and where each starts, as proof "
        "for clients (Tools › Break recordings…, or right-click an ad in Ads today); kept 30 days.",
        "Mentions: the script opens full-size to read on air, the music can go down while it is read, and it is "
        "reported only when Done reading is pressed.",
        "RadiQ OnAir: listeners' SMS and calls, pairing the studio phone, and the client SMS before their ads "
        "(Tools › OnAir Phone…).",
        "Jingle groups for programs (weekday and weekend programs told apart), shown while their program is on air.",
        "Ads are played whole (no crossfade over their end) and wait for a song's fade; a song a break cut can "
        "carry on after it (Options › Events, off by default).",
        "Backups (Options › Backup): every day and by hand, with Restore….",
        "The Events list shows what runs next first; streaming shows listeners and why a server isn't connected; "
        "more SMS services for alerts (Beem, NextSMS, Twilio, Infobip).",
        "This release is for Windows; the macOS and Linux builds follow.",
    ]),
    ("0.18.0", "2026-11-16", [
        "Music scheduling is easier: hour clocks get a name, hours and days in one window (common names such as "
        "Morning or Drive time fill their usual hours); hours, days and moods are picked from lists with a Done "
        "button; Save says whether it saved and what to do next, and Close asks before losing changes.",
        "Music categories: their songs are counted at once; a category whose folder isn't in the music folders "
        "says so and offers to add it (the other folders are kept); a category can't go twice in a row in a clock.",
        "Moods picked from a list of common moods (or your own), in hour clocks and in Song rules.",
        "Voice tracks: recordings shown by name and time, Delete for old ones, and a warning when the mic gives "
        "no sound (muted in Windows).",
        "Options › RadiQ connection: what to enter in RadiQ Desktop, and whether it is connected.",
        "The cue points window shows each song's loudness inside its waveform; Import cue points works "
        "without RadioBOSS and no longer closes the window.",
        "Events menu, the reminder before an event as a calm line, the window opens where it was left, and "
        "Start with Windows opens the whole player.",
        "Clearer boxes and grids in the timed event and voice tracking windows; 12-hour times.",
    ]),
    ("0.17.0", "2026-11-15", [
        "A new studio layout: a top bar with the clock and the next event, the song on air with its waveform, "
        "Queue and Log tabs, a Files tab, drag and drop; music scheduling in its own window.",
        "Timed events: several times each, on their own days, From/Until dates, Edit, a times-and-days grid; "
        "events at one time play as a block in the list's order; a red alert before an event starts.",
        "Pause holds the song where it is; Repeat track and Repeat playlist; mute this PC's output.",
        "Jingle groups (like cart sets), each with its own volume and music dip; buttons that loop.",
        "Mics: up to 4, each with a noise gate, compressor, equalizer and de-esser; an on-air processor "
        "(bass, voice, treble) and a limiter meter.",
        "Voice tracking: plan a coming hour ahead, hear the songs on headphones while recording, trim and "
        "draw fades by hand.",
        "Streaming to up to 4 servers at once, Ogg Vorbis too; alerts by e-mail and SMS, and listening to the "
        "station's own stream for silence.",
        "Music rules: moods, smooth tempo changes; quiet intros start sooner; cue points read from mAirList "
        "and RadioBOSS.",
        "The window has a watchdog (one window; reopened after a crash if Options says so), can open at logon "
        "and close to the tray; closing it closes the engine (Options).",
        "The User Guide in Kiswahili; Help › Check for updates now reads RadiQ's downloads.",
    ]),
    ("0.16.0", "2026-11-13", ["Song rules (Library): rotation (rested, light, heavy, power) and tempo; "
                              "a category's own no-repeat times; at most so many songs of one tempo in a row (Music tab)."]),
    ("0.15.0", "2026-11-13", ["A limiter on the whole program: a crossfade, jingles and the mic together never go above -1 dBFS."]),
    ("0.14.0", "2026-11-13", ["The queue shows when each song is expected to start.",
                              "Changing the queue near an event: the picked songs after it are picked again to be on time."]),
    ("0.13.0", "2026-11-13", ["Timing: the music reaches RadiQ's events (and, if asked, the top of the hour) on time, "
                              "with fillers for the last seconds (Music tab)."]),
    ("0.12.0", "2026-11-13", ["Cue and mix points: set where a song starts, where the next one starts over it, and where "
                              "it ends (Cue points… in the Queue and Library).",
                              "Songs in the music folders mix where their fade-out begins (Options › Files)."]),
    ("0.11.0", "2026-11-13", ["A limiter: nothing louder than -1 dBFS, so quiet songs can be turned up further and "
                              "loud MP3s don't distort (Options › Files).",
                              "Streaming keeps up when the PC is busy; events stay on time while it corrects its clock.",
                              "Builds for Windows, Linux and macOS."]),
    ("0.10.0", "2026-11-11", ["Streaming to Icecast and Shoutcast (MP3), with song titles; reconnects by itself.",
                              "A RadiQ look: splash, menus, icon bar, on-air panel, level meters, status bar.",
                              "Settings › Options (start-up, theme, sound card, trimming, loudness); Tools menu; "
                              "User Guide, Contact Support, Report a problem and Release notes in Help."]),
    ("0.9.0", "2026-11-11", ["Voice tracking: record a link and put it between two songs, to the frame."]),
    ("0.8.0", "2026-11-11", ["Mic / line input with talk-over: the music dips under the mic."]),
    ("0.7.0", "2026-11-11", ["Silence alarm: skip, fallback, webhook (Telegram, SMS services)."]),
    ("0.6.0", "2026-11-11", ["Jingle buttons: 24 in the window, F1-F12, the music dips under them."]),
    ("0.5.0", "2026-11-11", ["Music scheduling: categories, hour clocks, a week grid, song and artist separation."]),
    ("0.4.0", "2026-11-11", ["Loudness: every file played at the same level (EBU R128)."]),
    ("0.3.0", "2026-11-11", ["Music library with search; silence at the start and end of files trimmed."]),
    ("0.2.0", "2026-11-11", ["Watchdog, start with Windows, portable package."]),
    ("0.1.0", "2026-11-11", ["The engine: exact crossfades, timed events to the millisecond, play log, local API, "
                             "and the link for RadiQ Desktop."]),
]


class ReleaseNotes(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Release notes")
        self.resize(640, 520)
        layout = QVBoxLayout(self)
        view = QTextBrowser()
        view.setOpenExternalLinks(True)
        view.setStyleSheet(f"QTextBrowser {{ background: {theme.PANEL}; border: 1px solid {theme.LINE};"
                           f" border-radius: 8px; padding: 10px 16px; }}")
        body = "".join(
            f"<h3 style='margin-bottom:2px; color:{theme.TEXT_STRONG};'>RadiQ Player {version}"
            f" <span style='color:{theme.TEXT_DIM}; font-weight:400; font-size:9pt;'>{date}</span></h3>"
            "<ul style='margin-top:2px;'>" + "".join(f"<li>{item}</li>" for item in items) + "</ul>"
            for version, date, items in RELEASES)
        view.setHtml(page_html("What's new", body))
        layout.addWidget(view, 1)
        row = QHBoxLayout()
        row.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
