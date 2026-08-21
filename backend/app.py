import os
import subprocess
import tempfile
import uuid
import json
import sqlite3
from datetime import datetime, timezone

from flask import Flask, request, jsonify, g
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from dotenv import load_dotenv
#import whisper
from groq import Groq

load_dotenv()

app = Flask(__name__)
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")
CORS(app, origins=[ALLOWED_ORIGIN] if ALLOWED_ORIGIN != "*" else "*")
MAX_CLIP_SECONDS = int(os.environ.get("MAX_CLIP_SECONDS", 600))
DAILY_LIMIT_PER_VISITOR = os.environ.get("DAILY_LIMIT_PER_VISITOR", "10 per day")

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],  
    storage_uri="memory://",  
)
#WHISPER_MODEL_SIZE = os.environ.get("WHISPER_MODEL_SIZE", "base")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")

groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

# Loaded once at startup (not per-request) — loading the model is the slow
# part, so we pay that cost a single time and reuse it for every meeting.
#print(f"Loading Whisper model '{WHISPER_MODEL_SIZE}' (first run downloads it, ~1-2 min)...")
#whisper_model = whisper.load_model(WHISPER_MODEL_SIZE)
#print("Whisper model loaded.")

UPLOAD_DIR = os.path.join(tempfile.gettempdir(), "meeting_summarizer_uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "meetings.db")

ALLOWED_EXTENSIONS = {"mp3", "mp4", "wav", "m4a", "webm", "ogg", "mpga", "mpeg"}
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # 200 MB


# ---------------------------------------------------------------------------
# Storage: SQLite (free, no external DB service needed)
# ---------------------------------------------------------------------------
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meetings (
            id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            created_at TEXT NOT NULL,
            transcript TEXT NOT NULL,
            summary TEXT NOT NULL,
            decisions TEXT NOT NULL,
            follow_up_email TEXT NOT NULL,
            action_items TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def save_meeting(meeting_id, filename, transcript, notes):
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        INSERT INTO meetings (id, filename, created_at, transcript, summary, decisions, follow_up_email, action_items)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            meeting_id,
            filename,
            datetime.now(timezone.utc).isoformat(),
            transcript,
            notes.get("summary", ""),
            json.dumps(notes.get("decisions", [])),
            notes.get("follow_up_email", ""),
            json.dumps(notes.get("action_items", [])),
        ),
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Audio processing
# ---------------------------------------------------------------------------
def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def get_audio_duration_seconds(path: str) -> float:
    """Uses ffprobe (ships with FFmpeg) to check a clip's length before we
    spend time transcribing something too long."""
    command = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        path,
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"Couldn't read audio duration: {result.stderr}")
    return float(result.stdout.strip())


def convert_to_wav(input_path: str, output_path: str) -> None:
    """Normalize whatever the browser sent into 16kHz mono PCM WAV — a safe,
    consistent format for Whisper to transcribe."""
    command = [
        "ffmpeg", "-y",
        "-i", input_path,
        "-ar", "16000",
        "-ac", "1",
        "-c:a", "pcm_s16le",
        output_path,
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg conversion failed: {result.stderr}")


# ---------------------------------------------------------------------------
# Transcription: local OpenAI Whisper (no account, no key, no usage cap)
# ---------------------------------------------------------------------------
def transcribe_audio(wav_path: str) -> str:
    """Transcribe audio using Groq's hosted Whisper ASR API."""
    if not groq_client:
        raise RuntimeError("Missing GROQ_API_KEY in backend/.env")

    with open(wav_path, "rb") as audio_file:
        transcription = groq_client.audio.transcriptions.create(
            file=(os.path.basename(wav_path), audio_file.read()),
            model="whisper-large-v3-turbo",
            response_format="json",
            temperature=0.0,
        )

    return transcription.text.strip()


# ---------------------------------------------------------------------------
# Summarization: Groq (free tier, Llama models, OpenAI-compatible client)
# ---------------------------------------------------------------------------
SUMMARY_SYSTEM_PROMPT = """You are an assistant that turns raw meeting transcripts into
clear, structured notes. Respond with ONLY valid JSON, no markdown fences, no commentary,
matching this exact shape:

{
  "summary": "2-4 sentence plain-language summary of the meeting",
  "decisions": ["decision 1", "decision 2"],
  "action_items": [
    {"task": "what needs to be done", "owner": "person or team if mentioned, else 'Unassigned'", "due": "deadline if mentioned, else 'Not specified'"}
  ],
  "follow_up_email": "A ready-to-send follow-up email, professional but friendly, recapping decisions and action items."
}

If the transcript doesn't mention something, return an empty list rather than inventing content."""


def summarize_transcript(transcript: str) -> dict:
    if not groq_client:
        raise RuntimeError("Missing GROQ_API_KEY in backend/.env")

    response = groq_client.chat.completions.create(
        model=GROQ_MODEL,
        temperature=0.3,
        messages=[
            {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
            {"role": "user", "content": f"Summarize this meeting transcript into key decisions and action items:\n\n{transcript}"},
        ],
    )
    raw = response.choices[0].message.content.strip()

    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
        raw = raw.strip()

    return json.loads(raw)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.errorhandler(429)
def rate_limit_handler(_e):
    return jsonify({
        "error": "This demo limits each visitor to a few meetings per day to protect the "
                 "shared free-tier quota. Please try again tomorrow."
    }), 429


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "asr_model": "whisper-large-v3-turbo",
        "groq_configured": bool(GROQ_API_KEY),
    })


@app.route("/api/process-meeting", methods=["POST"])
@limiter.limit(DAILY_LIMIT_PER_VISITOR)
def process_meeting():
    if "audio" not in request.files:
        return jsonify({"error": "No audio file provided. Attach it under the 'audio' field."}), 400

    file = request.files["audio"]
    if file.filename == "":
        return jsonify({"error": "Empty filename."}), 400
    if not allowed_file(file.filename):
        return jsonify({"error": f"Unsupported file type. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"}), 400
    if not GROQ_API_KEY:
        return jsonify({"error": "Server is missing GROQ_API_KEY. Add it to backend/.env"}), 500

    job_id = uuid.uuid4().hex
    original_ext = file.filename.rsplit(".", 1)[1].lower()
    raw_path = os.path.join(UPLOAD_DIR, f"{job_id}_raw.{original_ext}")
    wav_path = os.path.join(UPLOAD_DIR, f"{job_id}.wav")

    try:
        file.save(raw_path)

        duration = get_audio_duration_seconds(raw_path)
        if duration > MAX_CLIP_SECONDS:
            return jsonify({
                "error": f"Clip is {duration/60:.1f} min — this demo caps clips at "
                         f"{MAX_CLIP_SECONDS/60:.0f} min to protect the shared free-tier quota."
            }), 413

        convert_to_wav(raw_path, wav_path)

        transcript = transcribe_audio(wav_path)
        if not transcript:
            return jsonify({"error": "Transcription came back empty. Try a clearer recording."}), 422

        notes = summarize_transcript(transcript)

        save_meeting(job_id, file.filename, transcript, notes)

        return jsonify({"id": job_id, "transcript": transcript, "notes": notes})

    except RuntimeError as e:
        return jsonify({"error": str(e)}), 500
    except json.JSONDecodeError:
        return jsonify({"error": "The model returned notes we couldn't parse. Please try again."}), 502
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": f"Unexpected error: {str(e)}"}), 500
    finally:
        for path in (raw_path, wav_path):
            if os.path.exists(path):
                os.remove(path)


@app.route("/api/meetings", methods=["GET"])
def list_meetings():
    """Returns past meetings (most recent first) — the stored history."""
    db = get_db()
    rows = db.execute(
        "SELECT id, filename, created_at, summary FROM meetings ORDER BY created_at DESC"
    ).fetchall()
    return jsonify([dict(row) for row in rows])


@app.route("/api/meetings/<meeting_id>", methods=["GET"])
def get_meeting(meeting_id):
    """Returns full detail (transcript + structured notes) for one past meeting."""
    db = get_db()
    row = db.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
    if row is None:
        return jsonify({"error": "Meeting not found"}), 404

    data = dict(row)
    return jsonify({
        "id": data["id"],
        "filename": data["filename"],
        "created_at": data["created_at"],
        "transcript": data["transcript"],
        "notes": {
            "summary": data["summary"],
            "decisions": json.loads(data["decisions"]),
            "action_items": json.loads(data["action_items"]),
            "follow_up_email": data["follow_up_email"],
        },
    })


# Always ensure the table exists — this runs whether launched via
# `python app.py` (dev) or `gunicorn app:app` (production), since gunicorn
# never hits the __main__ block below.
init_db()

if __name__ == "__main__":
    app.run(debug=True, port=5000)
