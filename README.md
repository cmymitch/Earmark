# Earmark

Record a lecture, take notes that are pinned to the moment you wrote them, and get a transcript written on your own computer by Whisper.

Earmark is an independent project inspired by audio note-taking apps such as Genio Notes. It isn't connected to Genio.

## Start it

You need Python 3.10 or newer.

- Windows: double-click `start.bat`
- macOS or Linux: `sh start.sh`

The first start installs what it needs, which takes a few minutes. After that, Earmark opens in its own window.

Then press **Download** on the yellow card. Earmark picks the Whisper model that suits your computer, and everything works offline from then on. If you record before downloading one, Earmark fetches it for you.

On Windows, the window uses Microsoft's WebView2 Runtime, which Windows 11 already has. Earmark tells you if it's missing. To use a web browser instead, run `start.bat --browser`.

## What it does

- Records your microphone, computer sound, or both, or imports an audio or video file
- Saves the recording every four seconds, so a crash loses almost nothing
- Pins notes to the recording, with Heading, Important, Review and Task labels
- Shows PDF slides beside your notes and remembers when each was on screen
- Plays the transcript in step with the audio, lets you correct it, and copies lines into your notes
- Searches all notes and transcripts, collects open tasks, and exports to Markdown

While recording, notes are placed three seconds back, because people start writing just after they hear something.

### Keys

| Key | Action |
| --- | --- |
| Enter | Add the note (Shift+Enter for a new line) |
| Alt+1 to Alt+4 | Add as Heading, Important, Review or Task |
| Space | Play or pause |
| Left, Right | Back or forward five seconds |

## Better transcripts

- Fill in **Key terms** for a session with names and acronyms Whisper might mishear.
- Open **Settings** to switch models. Each one is a single click, shows its progress and carries on if your connection drops.
- For a graphics card, faster-whisper needs CUDA 12 and cuDNN 9. If they are missing, Earmark uses the processor instead.

## Your data

Recordings, notes, slides and models stay in the `data` folder, which git ignores. Copy that folder to back up. Set `EARMARK_DATA` to keep it somewhere else.

Earmark has no login, so it only accepts connections from your own computer. Check your university's rules, or ask the lecturer, before recording.

## Develop

```
pip install -r requirements-dev.txt
python -m pytest
```

| File | Job |
| --- | --- |
| `earmark/app.py` | Web server and API |
| `earmark/store.py` | SQLite database and file layout |
| `earmark/jobs.py` | Background conversion and transcription |
| `earmark/desktop.py` | The window |
| `earmark/models.py` | Finding and downloading Whisper models |
| `earmark/whisper.py` | faster-whisper |
| `earmark/audio.py`, `slides.py`, `export.py` | Audio conversion, PDF pages, Markdown |
| `earmark/static/` | The interface: plain JavaScript, no build step |

The Atkinson Hyperlegible Next font is included under the SIL Open Font License (`earmark/static/fonts/OFL.txt`).

## Contributors

- [cmymitch](https://github.com/cmymitch)
- Claude, by Anthropic
