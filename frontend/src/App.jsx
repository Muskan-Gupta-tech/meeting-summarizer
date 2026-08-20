import { useState, useRef, useEffect, useCallback } from "react";
import axios from "axios";
const API_BASE = import.meta.env.VITE_API_URL || "";

const BAR_COUNT = 28;
const STAGES = [
  { key: "uploading", label: "Uploading audio" },
  { key: "transcribing", label: "Transcribing with Whisper" },
    { key: "summarizing", label: "Summarizing with Groq" },
];

function formatTime(seconds) {
  const m = Math.floor(seconds / 60).toString().padStart(2, "0");
  const s = Math.floor(seconds % 60).toString().padStart(2, "0");
  return `${m}:${s}`;
}

/** Live waveform driven by the mic's frequency data while recording. */
function useLiveWaveform(stream, isActive) {
  const [levels, setLevels] = useState(new Array(BAR_COUNT).fill(4));
  const rafRef = useRef(null);

  useEffect(() => {
    if (!isActive || !stream) return undefined;

    const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    const source = audioCtx.createMediaStreamSource(stream);
    const analyser = audioCtx.createAnalyser();
    analyser.fftSize = 128;
    source.connect(analyser);
    const data = new Uint8Array(analyser.frequencyBinCount);

    const tick = () => {
      analyser.getByteFrequencyData(data);
      const step = Math.floor(data.length / BAR_COUNT);
      const next = new Array(BAR_COUNT)
        .fill(0)
        .map((_, i) => Math.max(4, (data[i * step] / 255) * 48));
      setLevels(next);
      rafRef.current = requestAnimationFrame(tick);
    };
    tick();

    return () => {
      cancelAnimationFrame(rafRef.current);
      source.disconnect();
      audioCtx.close();
    };
  }, [stream, isActive]);

  return levels;
}

export default function App() {
  const [mode, setMode] = useState("upload"); // "upload" | "record" | "history"
  const [file, setFile] = useState(null);
  const [isDragging, setIsDragging] = useState(false);

  const [history, setHistory] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState("");

  const [isRecording, setIsRecording] = useState(false);
  const [recordSeconds, setRecordSeconds] = useState(0);
  const [stream, setStream] = useState(null);

  const [status, setStatus] = useState("idle"); // idle | uploading | transcribing | summarizing | done | error
  const [errorMsg, setErrorMsg] = useState("");
  const [result, setResult] = useState(null);
  const [activeTab, setActiveTab] = useState("summary");
  const [copiedEmail, setCopiedEmail] = useState(false);

  const mediaRecorderRef = useRef(null);
  const chunksRef = useRef([]);
  const timerRef = useRef(null);

  const levels = useLiveWaveform(stream, isRecording);

  const resetResults = () => {
    setStatus("idle");
    setErrorMsg("");
    setResult(null);
    setActiveTab("summary");
  };

  // ---------- File upload handlers ----------
  const handleFileSelect = (selected) => {
    if (!selected) return;
    setFile(selected);
    resetResults();
  };

  const onDrop = useCallback((e) => {
    e.preventDefault();
    setIsDragging(false);
    const dropped = e.dataTransfer.files?.[0];
    if (dropped) handleFileSelect(dropped);
  }, []);

  // ---------- Recording handlers ----------
  const startRecording = async () => {
    resetResults();
    setFile(null);
    const mic = await navigator.mediaDevices.getUserMedia({ audio: true });
    setStream(mic);
    chunksRef.current = [];

    const recorder = new MediaRecorder(mic);
    recorder.ondataavailable = (e) => chunksRef.current.push(e.data);
    recorder.onstop = () => {
      const blob = new Blob(chunksRef.current, { type: "audio/webm" });
      const recordedFile = new File([blob], `meeting-${Date.now()}.webm`, {
        type: "audio/webm",
      });
      setFile(recordedFile);
      mic.getTracks().forEach((t) => t.stop());
      setStream(null);
    };

    recorder.start();
    mediaRecorderRef.current = recorder;
    setIsRecording(true);
    setRecordSeconds(0);
    timerRef.current = setInterval(() => setRecordSeconds((s) => s + 1), 1000);
  };

  const stopRecording = () => {
    mediaRecorderRef.current?.stop();
    clearInterval(timerRef.current);
    setIsRecording(false);
  };

  useEffect(() => () => clearInterval(timerRef.current), []);

  // ---------- Submit to backend ----------
  const processMeeting = async () => {
    if (!file) return;
    setStatus("uploading");
    setErrorMsg("");

    const formData = new FormData();
    formData.append("audio", file);

    try {
      // fake a smooth stage transition for the two async steps happening server-side
      setTimeout(() => setStatus((s) => (s === "uploading" ? "transcribing" : s)), 700);
      setTimeout(() => setStatus((s) => (s === "transcribing" ? "summarizing" : s)), 2200);

      const { data } = await axios.post(`${API_BASE}/api/process-meeting`, formData, {
        headers: { "Content-Type": "multipart/form-data" },
      });

      setResult(data);
      setStatus("done");
    } catch (err) {
      const message =
        err.response?.data?.error || "Something went wrong talking to the server.";
      setErrorMsg(message);
      setStatus("error");
    }
  };

  const copyEmail = () => {
    if (!result?.notes?.follow_up_email) return;
    navigator.clipboard.writeText(result.notes.follow_up_email);
    setCopiedEmail(true);
    setTimeout(() => setCopiedEmail(false), 1800);
  };

  const isBusy = ["uploading", "transcribing", "summarizing"].includes(status);
  const currentStageIndex = STAGES.findIndex((s) => s.key === status);

  // ---------- History (stored meetings from SQLite) ----------
  const loadHistory = async () => {
    setHistoryLoading(true);
    setHistoryError("");
    try {
      const { data } = await axios.get(`${API_BASE}/api/meetings`);
      setHistory(data);
    } catch (err) {
      setHistoryError(err.response?.data?.error || "Couldn't load past meetings.");
    } finally {
      setHistoryLoading(false);
    }
  };

  useEffect(() => {
    if (mode === "history") loadHistory();
  }, [mode]);

  const openPastMeeting = async (id) => {
    try {
      const { data } = await axios.get(`${API_BASE}/api/meetings/${id}`);
      setResult(data);
      setStatus("done");
      setActiveTab("summary");
    } catch (err) {
      setHistoryError(err.response?.data?.error || "Couldn't open that meeting.");
    }
  };

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            <StaticBars levels={[10, 22, 14, 30, 8, 18]} />
          </span>
                    <div>
            <h1>Meeting Summarizer</h1>
            <p className="tagline">Upload or record a meeting to get a summary</p>
          </div>
        </div>
      </header>

      <main className="layout">
        {/* ---------------- LEFT: capture panel ---------------- */}
        <section className="panel capture-panel">
          <div className="mode-switch" role="tablist" aria-label="Input mode">
            <button
              role="tab"
              aria-selected={mode === "upload"}
              className={mode === "upload" ? "active" : ""}
              onClick={() => {
                setMode("upload");
                if (isRecording) stopRecording();
              }}
            >
              Upload file
            </button>
            <button
              role="tab"
              aria-selected={mode === "record"}
              className={mode === "record" ? "active" : ""}
              onClick={() => setMode("record")}
            >
              Record live
            </button>
            <button
              role="tab"
              aria-selected={mode === "history"}
              className={mode === "history" ? "active" : ""}
              onClick={() => {
                setMode("history");
                if (isRecording) stopRecording();
              }}
            >
              History
            </button>
          </div>

          {mode === "upload" && (
            <label
              className={`dropzone ${isDragging ? "dragging" : ""} ${file ? "has-file" : ""}`}
              onDragOver={(e) => {
                e.preventDefault();
                setIsDragging(true);
              }}
              onDragLeave={() => setIsDragging(false)}
              onDrop={onDrop}
            >
              <input
                type="file"
                accept="audio/*,video/mp4"
                hidden
                onChange={(e) => handleFileSelect(e.target.files?.[0])}
              />
              <StaticBars levels={[6, 14, 26, 10, 32, 12, 20, 8]} tall />
              {file ? (
                <>
                  <strong>{file.name}</strong>
                  <span className="hint">Click or drop to replace</span>
                </>
              ) : (
                <>
                  <strong>Drop your meeting audio here</strong>
                  <span className="hint">MP3, WAV, M4A, WEBM — up to 200MB</span>
                </>
              )}
            </label>
          )}

          {mode === "record" && (
            <div className="record-panel">
              <div className="waveform" aria-hidden="true">
                {levels.map((h, i) => (
                  <span key={i} style={{ height: `${h}px` }} />
                ))}
              </div>
              <div className="record-readout">
                <span className={`rec-dot ${isRecording ? "live" : ""}`} />
                <span className="timecode">{formatTime(recordSeconds)}</span>
              </div>
              {!isRecording ? (
                <button className="btn primary" onClick={startRecording}>
                  Start recording
                </button>
              ) : (
                <button className="btn danger" onClick={stopRecording}>
                  Stop recording
                </button>
              )}
              {file && !isRecording && (
                <p className="hint center">Captured “{file.name}” — ready to summarize.</p>
              )}
            </div>
          )}

          {mode === "history" && (
            <div className="history-panel">
              {historyLoading && <p className="hint">Loading past meetings…</p>}
              {historyError && <p className="error-banner">{historyError}</p>}
              {!historyLoading && !historyError && history.length === 0 && (
                <p className="hint center">No meetings summarized yet.</p>
              )}
              <ul className="history-list">
                {history.map((m) => (
                  <li key={m.id}>
                    <button onClick={() => openPastMeeting(m.id)}>
                      <strong>{m.filename}</strong>
                      <span className="hint">
                        {new Date(m.created_at).toLocaleString()}
                      </span>
                      <span className="history-summary">{m.summary}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {mode !== "history" && (
            <>
              <button
                className="btn primary full"
                disabled={!file || isBusy}
                onClick={processMeeting}
              >
                {isBusy ? "Working…" : "Summarize meeting"}
              </button>

              {isBusy && (
                <ol className="stage-list">
                  {STAGES.map((stage, i) => (
                    <li
                      key={stage.key}
                      className={
                        i < currentStageIndex
                          ? "done"
                          : i === currentStageIndex
                          ? "active"
                          : ""
                      }
                    >
                      {stage.label}
                    </li>
                  ))}
                </ol>
              )}

              {status === "error" && <p className="error-banner">{errorMsg}</p>}
            </>
          )}
        </section>

        {/* ---------------- RIGHT: results panel ---------------- */}
        <section className="panel results-panel">
          {!result ? (
            <div className="empty-state">
              <StaticBars levels={[8, 20, 12, 28, 16, 24, 10]} tall faint />
              <p>Your summary, decisions, and action items will show up here.</p>
            </div>
          ) : (
            <>
              <nav className="tabs">
                {[
                  ["summary", "Summary"],
                  ["decisions", "Decisions"],
                  ["actions", "Action items"],
                  ["email", "Follow-up email"],
                  ["transcript", "Transcript"],
                ].map(([key, label]) => (
                  <button
                    key={key}
                    className={activeTab === key ? "active" : ""}
                    onClick={() => setActiveTab(key)}
                  >
                    {label}
                  </button>
                ))}
              </nav>

              <div className="tab-content">
                {activeTab === "summary" && <p className="summary-text">{result.notes.summary}</p>}

                {activeTab === "decisions" && (
                  <ul className="clean-list">
                    {result.notes.decisions?.length ? (
                      result.notes.decisions.map((d, i) => <li key={i}>{d}</li>)
                    ) : (
                      <p className="hint">No firm decisions were mentioned.</p>
                    )}
                  </ul>
                )}

                {activeTab === "actions" && (
                  <div className="action-table">
                    {result.notes.action_items?.length ? (
                      result.notes.action_items.map((item, i) => (
                        <div className="action-row" key={i}>
                          <div className="action-task">{item.task}</div>
                          <div className="action-meta">
                            <span className="chip owner">{item.owner}</span>
                            <span className="chip due">{item.due}</span>
                          </div>
                        </div>
                      ))
                    ) : (
                      <p className="hint">No action items were mentioned.</p>
                    )}
                  </div>
                )}

                {activeTab === "email" && (
                  <div className="email-block">
                    <button className="btn ghost copy-btn" onClick={copyEmail}>
                      {copiedEmail ? "Copied ✓" : "Copy email"}
                    </button>
                    <pre className="email-text">{result.notes.follow_up_email}</pre>
                  </div>
                )}

                {activeTab === "transcript" && (
                  <pre className="transcript-text">{result.transcript}</pre>
                )}
              </div>
            </>
          )}
        </section>
      </main>
    </div>
  );
}

function StaticBars({ levels, tall = false, faint = false }) {
  return (
    <span className={`static-bars ${tall ? "tall" : ""} ${faint ? "faint" : ""}`}>
      {levels.map((h, i) => (
        <span key={i} style={{ height: `${h}px` }} />
      ))}
    </span>
  );
}
