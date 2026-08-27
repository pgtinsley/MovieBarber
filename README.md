# MovieBarber

MovieBarber is a local Python web app that turns a remembered movie line into a shareable clip:

1. Describe a scene by typing or using the browser microphone.
2. Search YouTube and choose a result by title/thumbnail.
3. Download the selected source with `yt-dlp`.
4. Transcribe it locally with Whisper word timestamps.
5. Fuzzy-match the requested dialogue and suggest exact in/out points.
6. Adjust the cut, optionally replace the visible caption, and export an MP4.

## Quick start

You need Python 3.10+ and FFmpeg. On macOS:

```bash
brew install ffmpeg
./run.sh
```

Then open [http://127.0.0.1:5050](http://127.0.0.1:5050). `run.sh` creates a local `.venv` and installs the Python packages on its first run. The first analysis also downloads the configured Whisper model, so it will take longer than later runs.

If you prefer to set things up manually:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

Chrome and Edge currently provide the most consistent browser speech-recognition support. Keyboard input works everywhere.

## Configuration

Environment variables are optional:

| Variable | Default | Purpose |
| --- | --- | --- |
| `MOVIEBARBER_WHISPER_MODEL` | `small.en` | Faster model: `base.en`; more accurate: `medium.en` |
| `MOVIEBARBER_WHISPER_DEVICE` | `cpu` | Faster-Whisper device, such as `cpu` or `cuda` |
| `MOVIEBARBER_WHISPER_COMPUTE` | `int8` | Compute mode appropriate to the device |
| `MOVIEBARBER_LANGUAGE` | `en` | Spoken language code |
| `MOVIEBARBER_MAX_MINUTES` | `45` | Reject longer sources after download |
| `MOVIEBARBER_WORK_DIR` | `./work` | Download, transcript, and export location |
| `MOVIEBARBER_PORT` | `5050` | Local server port |
| `MOVIEBARBER_PASSWORD` | unset | Optional password protection for hosted instances |

For a faster first test:

```bash
MOVIEBARBER_WHISPER_MODEL=base.en ./run.sh
```

## How matching works

Whisper supplies a timestamp for every recognized word. MovieBarber compares rolling transcript windows with the requested quote, ranks them using sequence similarity and word overlap, and returns the top three non-overlapping matches. It adds a small amount of context before and after the speech. The in/out controls remain editable because transcription quality varies with music, accents, and source audio.

## Storage and rights

Downloaded sources, transcripts, and exports are stored under `work/` and are excluded from Git. They are not automatically deleted. Only download, edit, and share material when you have the necessary rights and when doing so complies with YouTube’s terms and applicable law.

## Container deployment

The included `Dockerfile` runs MovieBarber with one multi-threaded Gunicorn worker. Keeping one worker is important because job progress is currently held in process memory. A hosted instance should set `MOVIEBARBER_PASSWORD`, mount persistent storage at `/data` when available, and allow several gigabytes of memory for FFmpeg and Whisper.
