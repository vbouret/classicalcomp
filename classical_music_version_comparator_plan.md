# Classical Music Version Comparator — `PLAN.md`

## 1. Overview
A lightweight Python web application powered by **FastAPI** and managed with **`uv`** that accepts two classical music audio files (`.mp3` or `.m4a`), synchronizes them using **Memory-Restricted Multiscale DTW (`synctoolbox`)**, and computes comparative musical analytics:
- **Aligned Local Tempo / Rubato Curve** (instantaneous speed ratio % of Recording B vs. A)
- **Relative Loudness Delta (dB)** (RMS energy normalized per track to remove mastering bias)
- **Spectral Brightness Delta** (spectral centroid comparison for orchestral color/balance)
- **Sliding-Window Key Timeline** (Krumhansl-Schmuckler key estimation over 25s windows, suited for heavily modulating works like Mahler)
- **Top Divergence Highlights** (timestamps of maximum tempo/dynamic difference for quick A/B listening)

## 2. Tech Stack & Environment (`uv`)
- **Package / Venv Manager:** `uv` (`--no-package` flat layout, Python `>=3.12`)
- **Backend:** FastAPI (`fastapi[standard]`) with `python-multipart` for file uploads and `uvicorn` (included with `[standard]`)
- **Audio / MIR Pipeline:** `librosa`, `synctoolbox` (`>=1.4.2`), `numpy`, `scipy`
- **System Dependencies:** `ffmpeg` (required for reliable `.m4a`/AAC decoding) and `libsndfile1` (used by `soundfile`)
- **Frontend (Keep It Simple):** Jinja2/static HTML + vanilla JS + Chart.js (or Plotly.js) served directly from FastAPI, with dual `<audio>` elements synchronized to the warping path.

### Quick Bootstrap Commands
```bash
# Ensure system audio codecs exist (Fedora/Ubuntu)
# Fedora: sudo dnf install ffmpeg libsndfile
# Ubuntu: sudo apt install ffmpeg libsndfile1

mkdir classical-compare && cd classical-compare
uv init --no-package --python 3.12
uv add "fastapi[standard]" python-multipart librosa synctoolbox numpy scipy
uv add --dev pytest httpx
```

## 3. Project Structure
```text
classical-compare/
├── pyproject.toml
├── uv.lock
├── PLAN.md
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI routes, static mount, upload handling
│   ├── config.py            # Audio constants (SR=22050, HOP=441, limits)
│   ├── schemas.py           # Pydantic models for job status & analysis JSON
│   ├── analysis/
│   │   ├── __init__.py
│   │   ├── audio_io.py      # Validation, ffmpeg/librosa loading, temp cleanup
│   │   ├── aligner.py       # Chroma CQT extraction + synctoolbox MrMsDTW
│   │   ├── features.py      # Tempo ratio, RMS dB delta, spectral centroid
│   │   └── key_tracker.py   # Krumhansl-Schmuckler sliding-window key estimator
│   ├── jobs.py              # Background task runner + in-memory/JSON job store
│   └── static/
│       ├── index.html       # Upload form, charts, synced dual audio player
│       ├── app.js           # Polling, Chart.js rendering, jump-to-measure sync
│       └── styles.css
├── data/                    # Git-ignored runtime storage (uploads + JSON results)
└── tests/
    └── test_analysis.py
```

## 4. API Endpoints
| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Serves the web UI (`index.html`). |
| `POST` | `/api/compare` | Accepts multipart form with `file_a` and `file_b` (`.mp3` / `.m4a`). Validates extension/size, saves to `data/{job_id}/`, kicks off background analysis, returns `{"job_id": "...", "status": "queued"}`. |
| `GET` | `/api/jobs/{job_id}` | Returns job state (`queued`, `processing`, `completed`, `failed`), progress step, and full JSON result once completed. |
| `GET` | `/api/audio/{job_id}/{side}` | Streams `file_a` or `file_b` (`side` in `a`, `b`) with HTTP range support so the browser can seek smoothly during A/B comparison. |
| `DELETE` | `/api/jobs/{job_id}` | Deletes uploaded audio and JSON results from disk. |

## 5. Implementation Phases

### Phase 1: Project Setup & Core Analysis Module
1. Initialize the `uv` project and install dependencies.
2. Implement `app/analysis/audio_io.py`:
   - Enforce `.mp3` and `.m4a` extension whitelist and a configurable size cap (e.g., 100 MB per file).
   - Load mono audio resampled to `22050 Hz` via `librosa.load` (falling back to `ffmpeg` subprocess -> temp WAV if an `.m4a` container throws a decoding error).
3. Implement `app/analysis/aligner.py` & `features.py`:
   - Extract `chroma_cqt` (`hop_length=441`, 50 Hz feature rate).
   - Align with `synctoolbox.dtw.mrmsdtw.sync_via_mrmsdtw` (`step_weights=[1.5, 1.5, 2.0]`).
   - Compute Savitzky-Golay smoothed tempo ratio (`1 / dt_b_per_sec_a`), normalized RMS dB delta, and spectral centroid delta mapped onto a 1-second grid of Recording A.
4. Implement `app/analysis/key_tracker.py`:
   - Add sliding-window Krumhansl-Schmuckler key estimation (`window_sec=25.0`, `hop_sec=5.0`) with light smoothing to avoid flickering on modulations.
   - *(Optional)* Add tuning offset check (`librosa.estimate_tuning`) for period-instrument vs. modern recordings (`A=415` vs `A=440`).

### Phase 2: FastAPI Backend & Async Job Flow
1. Build `app/jobs.py` to track analysis jobs in a thread-safe dict backed by `data/{job_id}/result.json`.
2. Wire `POST /api/compare` using FastAPI `BackgroundTasks` (offloading CPU-bound audio analysis to a thread/process pool so the API remains responsive).
3. Implement `GET /api/audio/{job_id}/{side}` using `FileResponse` (supports `Accept-Ranges` for browser audio seeking).
4. Add unit tests in `tests/test_analysis.py` using short synthetic sine/chord arrays to verify DTW warping, tempo-ratio sign, and key estimation without needing large copyrighted MP3s in git.

### Phase 3: Lightweight Web UI
1. Build a single-page upload UI supporting drag-and-drop for Recording A and Recording B (`.mp3` / `.m4a`), with optional text labels (e.g., *"Bernstein 1965"* vs *"Rattle 2025"*).
2. Poll `GET /api/jobs/{job_id}` every 1.5s and display the current pipeline stage (*Extracting chroma → Aligning with MrMsDTW → Computing features*).
3. Render synchronized interactive charts (Chart.js):
   - **Tempo Ratio (%)** over aligned time
   - **Loudness Delta (dB)** over aligned time
   - **Spectral Brightness Delta (Hz)** and **Key Timeline**
4. Wire **Click-to-Sync Playback**: clicking any point on a chart seeks `audioA.currentTime = time_a_sec` and `audioB.currentTime = time_b_sec` simultaneously, with a simple toggle to mute/solo A vs. B.

### Phase 4: Polish & Future Extensions
- **Repeat / Plateau Detection:** Flag segments where `dt_b_per_sec_a` collapses near `0` or spikes above `3.0` so skipped exposition repeats don't skew summary statistics.
- **LLM Narrative Summary (Optional):** Send the compact divergence summary JSON (top 5 tempo/dynamic moments + key timeline) to an LLM endpoint to generate a plain-language listening guide.
- **Auto-Cleanup:** Add a startup/periodic cleanup task to purge `data/` jobs older than 24 hours.

## 6. Running Locally
```bash
uv run fastapi dev app/main.py
# Open http://127.0.0.1:8000
```