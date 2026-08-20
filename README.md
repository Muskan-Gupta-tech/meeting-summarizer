# Recap — AI Meeting Summarizer (free-tier stack)

Transcribes meeting audio and generates action-oriented summaries — decisions,
action items (with owner/due date), and a ready-to-send follow-up email.

**Pipeline:** upload/record audio → FFmpeg normalizes it → **local Whisper**
transcribes it (runs on your own machine — no account, no API key, no usage
cap) → **Groq (Llama)** structures it into notes → notes are saved to
**SQLite** → React shows it, with a history tab for past meetings.

```
meeting-summarizer/
├── backend/
│   ├── app.py              # Flask API: transcribe, summarize, store, list history
│   ├── requirements.txt
│   ├── .env.example
│   └── meetings.db         # created automatically on first run (SQLite)
└── frontend/
    ├── src/
    │   ├── App.jsx          # Upload / Record / History UI + results panel
    │   ├── App.css
    │   └── main.jsx
    ├── index.html
    ├── package.json
    └── vite.config.js
```

## Why this stack is free

| Piece | Service | Free allowance |
|---|---|---|
| ASR (speech → text) | **OpenAI Whisper (local)** | Free, unlimited, runs on your own CPU — no account or key needed |
| Summarization (LLM) | **Groq** (Llama 3.3) | Free tier, no card required |
| Storage | **SQLite** | Local file, no service or cost at all |
| Frontend | **React (Vite)** | Free, runs locally |

## 1. Prerequisites

- Python 3.9+
- Node.js 18+
- [FFmpeg](https://ffmpeg.org/download.html) on your PATH
  - macOS: `brew install ffmpeg`
  - Ubuntu/Debian: `sudo apt install ffmpeg`
  - Windows: `winget install ffmpeg`

Verify: `ffmpeg -version`

## 2. Get your free API key

Whisper needs no signup at all — it downloads and runs locally the first
time you start the backend. The only key you need is for summarization:

### Groq
1. Sign up at https://console.groq.com (no card needed).
2. Go to **API Keys** → **Create API Key**.
3. Copy it — shown once.

## 3. Backend setup (Flask)

```bash
cd backend
python -m venv venv
source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env
# open .env and paste in your GROQ_API_KEY (from step 2)
# WHISPER_MODEL_SIZE=base is a good default; see "Choosing a Whisper model" below

python app.py
```

Runs at `http://localhost:5000`. The **first time** you run it, Whisper
downloads the model file (a one-time download, ~150MB for `base`) — this can
take a minute or two depending on your connection. Every run after that is
fast, since the model is cached locally.

The SQLite database (`meetings.db`) is created automatically on first launch.
Confirm both services are wired up:

```bash
curl http://localhost:5000/api/health
# {"status": "ok", "whisper_model": "base", "groq_configured": true}
```

### Choosing a Whisper model

Set `WHISPER_MODEL_SIZE` in `.env`. Bigger = more accurate but slower on a
CPU:

| Size | Good for |
|---|---|
| `tiny` | Fastest, lowest accuracy — quick tests |
| `base` | **Recommended default** — good balance on a laptop CPU |
| `small` | Better accuracy, noticeably slower without a GPU |
| `medium` / `large` | Best accuracy, needs a GPU to be practical |

### How the backend works

1. `POST /api/process-meeting` receives a file under the `audio` field.
2. `convert_to_wav()` shells out to FFmpeg to normalize the file to 16kHz
   mono PCM WAV.
3. `transcribe_audio()` runs the file through the local Whisper model
   (loaded once at startup, reused for every request) and returns the
   transcript text.
4. `summarize_transcript()` sends that transcript to Groq's Llama model with
   a system prompt that forces strict JSON: summary, decisions, action items
   (owner/due date when mentioned), and a follow-up email draft. This is the
   prompt in use:
   > "Summarize this meeting transcript into key decisions and action items."
5. `save_meeting()` writes the transcript + structured notes into SQLite.
6. `GET /api/meetings` lists past meetings; `GET /api/meetings/<id>` returns
   one in full — this is what powers the History tab.
7. Temp audio files are deleted in a `finally` block whether the request
   succeeds or fails.

## 4. Frontend setup (React + Vite)

In a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. Vite proxies `/api/*` to Flask on port 5000
(see `vite.config.js`), so there's no CORS setup needed in dev.

### How the frontend works

- **Upload** — drag a file onto the dropzone or click to browse.
- **Record live** — records from your mic with `MediaRecorder`, with a live
  waveform drawn from real `AnalyserNode` frequency data.
- **History** — fetches `/api/meetings`, lists everything stored in SQLite,
  and clicking one re-opens its transcript and notes.
- Hitting **Summarize meeting** posts the file to `/api/process-meeting`,
  shows a 3-stage progress readout (uploading → transcribing → summarizing),
  then renders results across five tabs: Summary, Decisions, Action items,
  Follow-up email (with a one-click copy button), and the raw Transcript.

## 5. Try it end to end

1. Start both servers (steps 3 and 4).
2. Open the app, switch to **Record live**, and talk through a fake meeting
   for 20–30 seconds — mention a decision and an action item with an owner.
3. **Stop recording** → **Summarize meeting**.
4. Check each result tab, then switch to **History** and confirm it's saved.

## 6. Common issues

| Problem | Fix |
|---|---|
| `FFmpeg conversion failed` | FFmpeg isn't installed or isn't on your PATH. |
| First request is very slow | That's the one-time Whisper model download — subsequent runs are fast. |
| Transcription is slow | Try a smaller `WHISPER_MODEL_SIZE` (`tiny`), or expect longer waits on CPU-only machines. |
| `Missing GROQ_API_KEY` | Check `backend/.env` has the key filled in. |
| Mic permission denied | Recording needs HTTPS or `localhost` — fine in local dev; a deployed version needs HTTPS. |
| "Couldn't parse" (502) error | The LLM occasionally wraps JSON in prose despite the system prompt; the backend already strips markdown fences — if it still fails, retry or lower `temperature`. |

## 7. Deploying publicly (optional)

You can deploy this so anyone can use it via a link (e.g. backend on Render,
frontend on Vercel). A couple of things to know first:

- **Local Whisper is CPU-bound.** Free hosting tiers have limited RAM/CPU, so
  transcription will be slower there than on your own laptop, and very long
  clips may time out. Keep `MAX_CLIP_SECONDS` conservative (60–120s) and use
  `WHISPER_MODEL_SIZE=tiny` or `base` for a public deploy.
- **SQLite on free hosts is not persistent.** Services like Render's free
  tier wipe the filesystem on restart/redeploy, so meeting history won't
  reliably survive — fine for a demo link, not for long-term storage.
- Set `ALLOWED_ORIGIN` in the backend's env vars to your deployed frontend's
  URL once you have it, so CORS is locked down instead of left open (`*`).

## 8. Deliverables checklist (per the assignment spec)

- [x] ASR API integration — local Whisper (`transcribe_audio` in `app.py`)
- [x] Backend to store & process data — Flask + SQLite (`meetings.db`, `/api/meetings`)
- [x] LLM for summary generation — Groq/Llama (`summarize_transcript` in `app.py`)
- [x] Optional frontend — React (upload, live record, history)
- [ ] GitHub repo + README — push this folder to a new repo; this file is the README
- [ ] Demo video — record a short walkthrough of section 5 above

## 9. Where to take it next

- Add speaker diarization (who said what) — e.g. via `pyannote.audio`.
- Swap SQLite for Postgres if you need multi-user access.
- Stream partial transcripts back over WebSockets instead of waiting for the
  whole pipeline to finish.
- Add simple auth so each user only sees their own meeting history.
