# Plixy Automation

A Windows app for producing short vertical videos. The owner reviews work in Telegram or delegates reviews to Instinct through a private web page. The team prepares a video for manual posting.

## Production workflow

- **Start with an idea.** Scout finds a topic or takes one from the owner. Writer researches the topic, drafts a script and gets feedback from a test viewer. Maker and Artist produce the video. The idea, script and video each wait for approval.
- **Start with a script.** Instinct sends a title, caption, script, sources and visual directions. A voice recording can follow later. Writer checks the claims without rewriting the narration. Unverified or disputed claims wait for review. Once the script is approved and the recording fits, Maker can begin.

After posting manually, the owner can record the post link. The app has no automatic publishing worker.

## Repository map

```text
.
├── crew/
│   ├── __main__.py          Starts the team and connects the workers
│   ├── rules.py             Card states and allowed transitions
│   ├── store.py             SQLite records, approvals and job queue
│   ├── runner.py            Worker loops and crash recovery
│   ├── workers/             Scout, Writer, Maker, Artist and practice jobs
│   ├── stage/               Browser renderer and drawing libraries
│   │   └── examples/        HTML scenes used by Artist at runtime
│   ├── blender/             Python scripts executed inside Blender
│   └── …                    Interfaces and media tools listed below
├── tests/
│   ├── conftest.py          Shared database, web and media fixtures
│   └── test_*.py            Workflow, component and rendering tests
├── TEAM.cmd                 Start the team
├── SIGN-IN.cmd              Sign in to the team's ChatGPT profile
├── INSTINCT-KEY.cmd         Rotate the web page key
├── pytest.ini               Test discovery and import settings
└── requirements.txt         Python dependencies
```

## Code review guide

Start with [the card rules](crew/rules.py), then follow a job through [the store](crew/store.py), [the runner](crew/runner.py) and [the workers](crew/workers/). The [decision tests](tests/test_decisions.py) show the approval flow. The [finished script tests](tests/test_ready.py) cover the shorter path.

| Area | Files under `crew/` |
| --- | --- |
| Local settings | `settings.py` |
| Telegram and owner pairing | `telegram.py`, `desk.py`, `chat.py`, `pairing.py` |
| Private web page and script intake | `door.py`, `ready.py`, `tunnel.py` |
| ChatGPT access and usage limits | `plus.py`, `codex.py`, `signin.py`, `oauth.mjs` |
| Research and writing | `sources.py`, `letters.py`, `workers/scout.py`, `workers/writer.py`, `workers/fit.py`, `workers/text.py` |
| Voice, recordings and music | `voice.py`, `sounds.py`, `listen.py`, `score.py` |
| Animation and editing | `workers/maker.py`, `workers/artist.py`, `screen.py`, `film.py`, `props.py`, `scenes.py`, `pictures.py`, `cut.py` |
| Scheduling, processes and health | `schedule.py`, `program.py`, `status.py` |

## Local setup

Use Windows with Python 3.12, Node.js, FFmpeg and Blender. Put Node.js, `ffmpeg` and `ffprobe` on PATH. Blender is detected under `C:\Program Files\Blender Foundation`.

```powershell
py -3.12 -m pip install -r requirements.txt
```

This project uses several machine-specific integrations.

- **Sign-in** uses the Microsoft Store Codex app and the npm installation of OpenClaw under `%APPDATA%\npm\node_modules\openclaw`. The [OAuth helper](crew/oauth.mjs) imports internal files from the local OpenClaw build (2026.3.2). Check those imports when upgrading.
- **Telegram** checks the expected bot username before pairing. Set it and the location of your external key file as described below.
- **Rendering** uses Chrome Headless Shell at `%LOCALAPPDATA%\ORCHESTRA\stage\chrome-headless-shell.exe`. Keep its supporting files beside it. Recorded voice matching uses a locally cached Faster Whisper `small` model.
- **Remote review** uses `cloudflared` on PATH to create a temporary address. Keep the page key private. Rotating it invalidates the previous key.

### Private settings

Create `.env.local.json` next to this README. Replace the example values with your Telegram bot username and the absolute path of a file outside the repository.

```json
{
  "telegram_bot": "example_bot",
  "key_file": "C:/private/video-keys.txt"
}
```

Keep the Telegram token and any ElevenLabs or Pixabay keys in that external file. The settings file is ignored by Git. You can run tests without either file.

## Running the team

1. Run `SIGN-IN.cmd` to set up the separate ChatGPT profile.
2. Run `TEAM.cmd`, follow the Telegram pairing prompt on first use and leave the window open. Send `/today` in Telegram to see the queue.
3. For web access, run `INSTINCT-KEY.cmd` after the first startup. The new key is displayed once.

Check the team and its ChatGPT allowance from PowerShell.

```powershell
py -3.12 -B -m crew status
py -3.12 -B -m crew.codex
```

### Runtime files

The app keeps its existing data under `%LOCALAPPDATA%\ORCHESTRA`. The `crew` folder holds the database, backups and video files. The sign-in profile lives in `phase2`, the Telegram pairing in `pilot\telegram` and the browser in `stage`. Keep those directory names when updating an existing installation.

## Tests

Run the workflow checks first, then the full suite. Tests use temporary records and simulated account responses. The full suite also renders real media and requires the local rendering tools.

```powershell
py -3.12 -B -m pytest -q tests/test_rules.py tests/test_decisions.py tests/test_ready.py
py -3.12 -B -m pytest -q
```
