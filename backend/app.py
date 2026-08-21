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
from groq import Groq

load_dotenv()

app = Flask(__name__)

ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")
CORS(
    app,
    origins=[ALLOWED_ORIGIN] if ALLOWED_ORIGIN != "*" else "*"
)

MAX_CLIP_SECONDS = int(os.environ.get("MAX_CLIP_SECONDS", 600))
DAILY_LIMIT_PER_VISITOR = os.environ.get(
    "DAILY_LIMIT_PER_VISITOR",
    "10 per day"
)

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)

GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
GROQ_MODEL = os.environ.get(
    "GROQ_MODEL",
    "openai/gpt-oss-120b"
)

groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None


# ---------------------------------------------------------------------------
# Storage: SQLite
# ---------------------------------------------------------------------------

UPLOAD_DIR = os.path.join(
    tempfile.gettempdir(),
    "meeting_summarizer_uploads"
)
os.makedirs(UPLOAD_DIR, exist_ok=True)

DB_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "meetings.db"
)

ALLOWED_EXTENSIONS = {
    "mp3",
    "mp4",
    "wav",
    "m4a",
    "webm",
    "ogg",
    "mpga",
    "mpeg",
}

# Keep requests reasonably small for the free deployment.
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024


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


def save_meeting(
    meeting_id,
    filename,
    transcript,
    notes
):
    conn = sqlite3.connect(DB_PATH)

    conn.execute(
        """
        INSERT INTO meetings (
            id,
            filename,
            created_at,
            transcript,
            summary,
            decisions,
            follow_up_email,
            action_items
        )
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
# Audio validation
# ---------------------------------------------------------------------------

def allowed_file(filename: str) -> bool:
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower()
        in ALLOWED_EXTENSIONS
    )


def get_audio_duration_seconds(path: str) -> float:
    """
    Uses ffprobe to check the clip length before transcription.
    """
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        path,
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"Couldn't read audio duration: {result.stderr}"
        )

    output = result.stdout.strip()

    if not output:
        raise RuntimeError(
            "Could not determine audio duration."
        )

    return float(output)


# ---------------------------------------------------------------------------
# Transcription: Groq hosted Whisper
# ---------------------------------------------------------------------------

def transcribe_audio(audio_path: str) -> str:
    """
    Transcribes the original uploaded audio directly using
    Groq's hosted Whisper model.

    This avoids loading Whisper/PyTorch on the Render instance.
    """
    if not groq_client:
        raise RuntimeError(
            "Missing GROQ_API_KEY in backend environment."
        )

    with open(audio_path, "rb") as audio_file:
        transcription = groq_client.audio.transcriptions.create(
            file=(
                os.path.basename(audio_path),
                audio_file.read(),
            ),
            model="whisper-large-v3-turbo",
            response_format="json",
            temperature=0.0,
        )

    text = getattr(transcription, "text", "")

    return text.strip()


# ---------------------------------------------------------------------------
# Summarization: Groq LLM
# ---------------------------------------------------------------------------

SUMMARY_SYSTEM_PROMPT = """
You are an assistant that turns raw meeting transcripts into
clear, structured notes.

Respond with ONLY valid JSON, with no markdown fences and
no additional commentary.

Use exactly this structure:

{
  "summary": "2-4 sentence plain-language summary of the meeting",
  "decisions": [
    "decision 1",
    "decision 2"
  ],
  "action_items": [
    {
      "task": "what needs to be done",
      "owner": "person or team if mentioned, otherwise Unassigned",
      "due": "deadline if mentioned, otherwise Not specified"
    }
  ],
  "follow_up_email": "A ready-to-send follow-up email, professional but friendly, recapping decisions and action items."
}

Do not invent facts.

If the transcript does not mention decisions or action items,
return empty arrays.
"""


def summarize_transcript(transcript: str) -> dict:
    if not groq_client:
        raise RuntimeError(
            "Missing GROQ_API_KEY in backend environment."
        )

    response = groq_client.chat.completions.create(
        model=GROQ_MODEL,
        temperature=0.3,
        messages=[
            {
                "role": "system",
                "content": SUMMARY_SYSTEM_PROMPT,
            },
            {
                "role": "user",
                "content": (
                    "Summarize this meeting transcript into "
                    "key decisions and action items:\n\n"
                    f"{transcript}"
                ),
            },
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
# Error handling
# ---------------------------------------------------------------------------

@app.errorhandler(413)
def request_too_large(_e):
    return jsonify(
        {
            "error": (
                "Audio file is too large. "
                "Please use a file under 25 MB."
            )
        }
    ), 413


@app.errorhandler(429)
def rate_limit_handler(_e):
    return jsonify(
        {
            "error": (
                "This demo limits each visitor to a few "
                "meetings per day to protect the shared "
                "free-tier quota. Please try again later."
            )
        }
    ), 429


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@app.route("/api/health", methods=["GET"])
def health():
    return jsonify(
        {
            "status": "ok",
            "asr_model": "whisper-large-v3-turbo",
            "groq_configured": bool(GROQ_API_KEY),
        }
    )


# ---------------------------------------------------------------------------
# Process meeting
# ---------------------------------------------------------------------------

@app.route("/api/process-meeting", methods=["POST"])
@limiter.limit(DAILY_LIMIT_PER_VISITOR)
def process_meeting():

    if "audio" not in request.files:
        return jsonify(
            {
                "error": (
                    "No audio file provided. "
                    "Attach it under the 'audio' field."
                )
            }
        ), 400

    file = request.files["audio"]

    if file.filename == "":
        return jsonify(
            {
                "error": "Empty filename."
            }
        ), 400

    if not allowed_file(file.filename):
        return jsonify(
            {
                "error": (
                    "Unsupported file type. "
                    f"Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
                )
            }
        ), 400

    if not GROQ_API_KEY:
        return jsonify(
            {
                "error": (
                    "Server is missing GROQ_API_KEY."
                )
            }
        ), 500

    job_id = uuid.uuid4().hex

    original_ext = file.filename.rsplit(
        ".",
        1
    )[1].lower()

    raw_path = os.path.join(
        UPLOAD_DIR,
        f"{job_id}_raw.{original_ext}"
    )

    try:
        # Save the original file.
        file.save(raw_path)

        # Check duration without converting audio.
        duration = get_audio_duration_seconds(raw_path)

        if duration > MAX_CLIP_SECONDS:
            return jsonify(
                {
                    "error": (
                        f"Clip is {duration / 60:.1f} min — "
                        f"this demo caps clips at "
                        f"{MAX_CLIP_SECONDS / 60:.0f} min."
                    )
                }
            ), 413

        # Directly send original audio to Groq Whisper.
        transcript = transcribe_audio(raw_path)

        if not transcript:
            return jsonify(
                {
                    "error": (
                        "Transcription came back empty. "
                        "Try a clearer recording."
                    )
                }
            ), 422

        # Generate structured meeting notes.
        notes = summarize_transcript(transcript)

        # Store result.
        save_meeting(
            job_id,
            file.filename,
            transcript,
            notes,
        )

        return jsonify(
            {
                "id": job_id,
                "transcript": transcript,
                "notes": notes,
            }
        )

    except RuntimeError as e:
        return jsonify(
            {
                "error": str(e)
            }
        ), 500

    except json.JSONDecodeError:
        return jsonify(
            {
                "error": (
                    "The model returned notes we "
                    "couldn't parse. Please try again."
                )
            }
        ), 502

    except Exception as e:
        return jsonify(
            {
                "error": f"Unexpected error: {str(e)}"
            }
        ), 500

    finally:
        if os.path.exists(raw_path):
            os.remove(raw_path)


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

@app.route("/api/meetings", methods=["GET"])
def list_meetings():
    """
    Returns past meetings, most recent first.
    """
    db = get_db()

    rows = db.execute(
        """
        SELECT
            id,
            filename,
            created_at,
            summary
        FROM meetings
        ORDER BY created_at DESC
        """
    ).fetchall()

    return jsonify(
        [dict(row) for row in rows]
    )


@app.route("/api/meetings/<meeting_id>", methods=["GET"])
def get_meeting(meeting_id):
    """
    Returns full meeting details.
    """
    db = get_db()

    row = db.execute(
        "SELECT * FROM meetings WHERE id = ?",
        (meeting_id,),
    ).fetchone()

    if row is None:
        return jsonify(
            {
                "error": "Meeting not found"
            }
        ), 404

    data = dict(row)

    return jsonify(
        {
            "id": data["id"],
            "filename": data["filename"],
            "created_at": data["created_at"],
            "transcript": data["transcript"],
            "notes": {
                "summary": data["summary"],
                "decisions": json.loads(
                    data["decisions"]
                ),
                "action_items": json.loads(
                    data["action_items"]
                ),
                "follow_up_email": data[
                    "follow_up_email"
                ],
            },
        }
    )


# ---------------------------------------------------------------------------
# Initialize database
# ---------------------------------------------------------------------------

init_db()


if __name__ == "__main__":
    app.run(
        debug=True,
        port=5000
    )