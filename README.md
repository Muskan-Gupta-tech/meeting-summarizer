
# AI Meeting Summarizer

An AI-powered meeting summarization application that converts meeting audio into a text transcript and generates action-oriented meeting notes including a concise summary, key decisions, action items, and a professional follow-up email.

## 🚀 Live Demo
  
https://meeting-summarizer-kohl.vercel.app

**Backend API:**  
https://meeting-summarizer-8myp.onrender.com

> The backend is hosted on the Render Free tier and may take some time to wake after a period of inactivity.

## 🎥 Demo Video

**Demo Image:**
<img width="1722" height="886" alt="image" src="https://github.com/user-attachments/assets/9a48df7f-d69d-49f5-b674-d3d0c4bd5975" />
<img width="1635" height="546" alt="image" src="https://github.com/user-attachments/assets/238bb673-d2e8-4e04-bfc8-a2ede7186a7e" />
<img width="1324" height="483" alt="image" src="https://github.com/user-attachments/assets/233ba4bf-7da9-47ab-8d30-1d9c7a7f98d1" />
<img width="1330" height="362" alt="image" src="https://github.com/user-attachments/assets/f4a7c31b-75cc-4342-af5d-19eab53966b5" />
<img width="1320" height="446" alt="image" src="https://github.com/user-attachments/assets/c363591f-c336-4da4-9693-b5334de33c79" />





**Demo Video:**
https://drive.google.com/file/d/1y9YOs_r0HXZoOj0Tod21VtAgWHFniYPc/view?usp=sharing

---

## 📌 Assignment

### Objective

Transcribe meeting audio and generate action-oriented summaries.

### Scope of Work

**Input:**
- Meeting audio files
- Optional browser-based live recording

**Output:**
- Text transcript
- Meeting summary
- Key decisions
- Action items
- Follow-up email

---

## ✨ Features

- Upload meeting audio files
- Record meetings directly from the browser
- Speech-to-text transcription
- AI-generated meeting summary
- Key decision extraction
- Action item extraction
- Owner and due date extraction when mentioned
- Professional follow-up email generation
- Full transcript viewing
- Meeting history
- Responsive React interface
- API rate limiting
- Audio file validation
- Public cloud deployment

---

## 🧠 How It Works

```text
                    Meeting Audio
                          │
                          ▼
                 React + Vite Frontend
                         Vercel
                          │
                          │ HTTPS API Request
                          ▼
                  Flask Backend API
                       Render
                          │
              ┌───────────┴───────────┐
              │                       │
              ▼                       ▼
       Groq Speech-to-Text        Groq LLM
       Whisper Large V3 Turbo     GPT-OSS Model
              │                       │
              ▼                       │
         Transcript                   │
              │                       │
              └───────────┬───────────┘
                          ▼
              Summary + Decisions
              + Action Items
              + Follow-up Email
                          │
                          ▼
                       SQLite
                          │
                          ▼
                   React Results UI
