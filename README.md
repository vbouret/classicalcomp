# Classical Music Version Comparator

A lightweight **FastAPI** web application (managed with **`uv`**) that connects to a **Subsonic** music server, lets you search and match different performances of the same classical work from a locally cached library, synchronizes them with **Memory-Restricted Multiscale DTW (`synctoolbox`)**, and compares their tempo, phrasing, dynamics, articulation, color, acoustics, and harmony.

## Features

### Subsonic Library Browser & Cache
- Connects to any Subsonic-compatible server (Subsonic, Navidrome, Airsonic, Gonic) using salted-MD5 token auth (`v=1.16.1`).
- Syncs and caches your track list locally to `data/subsonic_cache.json` for fast multi-token search across title, artist, album, and year.
- Automatically ranks **Matching Versions** for any selected track using fuzzy title similarity, token overlap, and duration proximity.
- Built-in **Preview (`▶` / `❚❚`)** stream proxy with HTTP Range seeking so Subsonic credentials stay on the server.
- **Recent Comparisons** picker to reopen or delete previous analyses without re-running them.

### Comparative Musical Analytics
- **Memory-safe chunked pipeline** (120s chunks with overlap padding) capable of comparing 20–30+ minute movements without excessive RAM spikes.
- **Aligned Tempo Ratio (%) & Cumulative Time Drift (s):** instantaneous speed ratio (`B` vs. `A`) and elapsed time gap (`B − A`).
- **Rubato / Tempo Volatility (%):** rolling 15s standard deviation of tempo ratio to distinguish steady vs. elastic phrasing.
- **Formal Structure & Ritardando Detector:** agglomerative chroma clustering into sections with per-section tempo, loudness, brightness, dominant keys, and cadence broadening.
- **Dynamics & Mastering:** per-track normalized RMS loudness delta (dB), dynamic range (`p95 − p5`), crest factor (dB), loudness distribution histogram, and silence/breath ratio (%).
- **Color, Articulation & Acoustics:** spectral centroid brightness delta (Hz), 4-band frequency balance (`<250 Hz`, `250–2000 Hz`, `2–6 kHz`, `>6 kHz`), onset sharpness / articulation delta, HPSS percussive-vs-harmonic ratio, tuning offset vs. `A=440 Hz` (cents), and lightweight stereo width & RT60 reverb decay estimate.
- **Sliding-Window Key Timeline:** Krumhansl-Schmuckler key estimation over 25s windows with majority smoothing, agreement %, and modulation counts.
- **Repeat / Alignment Jump Detection:** flags sustained slope plateaus or spikes (e.g., skipped or added exposition repeats).

### Interactive Listening & Export
- **Synced Dual Audio Player:** click any chart point, section row, key segment, or highlight to jump both recordings to the aligned timestamp, with **Solo A / Solo B / Both** controls.
- **Top Divergence Highlights (up to 15):** distinct, non-overlapping peaks across faster/slower tempo, louder/quieter dynamics, and brightness.
  - **Play A → B:** sequentially plays Recording A soloed followed by Recording B soloed (`5s` / `8s` / `12s` snippets).
  - **Overlay L/R:** synthesizes a tempo-matched 16-bit PCM WAV with Recording A on the left channel and time-stretched Recording B on the right channel.
- **LLM JSON Export:** **Copy** or **Export** a compact JSON summary (including a ready-to-use critique prompt, without bulky per-second arrays).

## Requirements

- **Python** `>= 3.12` (tested on `3.13`)
- **`uv`** package manager
- **System audio libraries:** `libsndfile` (and optionally `ffmpeg` for reliable `.m4a`/AAC fallback decoding)
  ```bash
  # Ubuntu / Debian
  sudo apt install ffmpeg libsndfile1

  # Fedora
  sudo dnf install ffmpeg libsndfile
  ```

## Setup & Running

1. Install dependencies:
   ```bash
   uv sync
   ```
2. *(Optional)* Configure Subsonic credentials via `.env` (or enter them directly in the web UI):
   ```bash
   cp .env.example .env
   ```
   ```env
   SUBSONIC_URL=http://your-subsonic-server:4747/
   SUBSONIC_USER=your_username
   SUBSONIC_PASSWORD=your_password
   ```
3. Start the dev server:
   ```bash
   uv run fastapi dev app/main.py
   ```
4. Open `http://127.0.0.1:8000`, click **Connect & Sync**, search for a work, select **Recording A** and a matching **Recording B**, and click **Compare Selected Versions**.

## Project Structure

```text
├── app/
│   ├── main.py              # FastAPI routes, Subsonic stream proxy, Overlay L/R & LLM export
│   ├── config.py            # Audio constants, Subsonic env config, paths & limits
│   ├── schemas.py           # Pydantic API & analysis result models
│   ├── subsonic.py          # Subsonic REST API client & local JSON library cache
│   ├── jobs.py              # Background ThreadPoolExecutor runner & JSON job store
│   ├── analysis/
│   │   ├── audio_io.py      # Decoding (librosa + ffmpeg fallback), stereo/reverb & TTL cleanup
│   │   ├── aligner.py       # Chunked chroma CQT extraction + synctoolbox MrMsDTW
│   │   ├── features.py      # Single-pass chunked tempo, loudness, bands, HPSS & highlights
│   │   ├── key_tracker.py   # Krumhansl-Schmuckler sliding-window key estimator
│   │   ├── structure.py     # Formal segmentation, ritardando & key stability metrics
│   │   └── guide.py         # Plain-English summary builder (used in LLM export)
│   └── static/
│       ├── index.html       # Subsonic browser, synced dual player & analytics dashboard
│       ├── app.js           # Search, preview, A→B sequence, Overlay L/R & Chart.js UI
│       └── styles.css
├── data/                    # Git-ignored runtime storage (cache, job audio & results)
├── tests/
│   ├── test_analysis.py     # Synthetic alignment, key & API smoke tests
│   ├── test_subsonic.py     # Mocked Subsonic sync, cache, search & stream URL tests
│   └── sonata/              # Sample comparison fixtures
├── .env.example
├── pyproject.toml
└── uv.lock
```

## API Overview

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Web UI |
| `GET` | `/api/subsonic/status` | Connection and local cache status |
| `POST` | `/api/subsonic/connect` | Configure credentials and ping server |
| `POST` | `/api/subsonic/sync` | Sync full track list to `data/subsonic_cache.json` |
| `GET` | `/api/subsonic/tracks?q=...` | Search cached library |
| `GET` | `/api/subsonic/tracks/{track_id}/matches` | Suggest alternate versions of a track |
| `GET` | `/api/subsonic/stream/{track_id}` | Proxied audio preview with HTTP Range support |
| `POST` | `/api/compare` | Queue comparison job (`track_id_a`, `track_id_b`) |
| `GET` | `/api/jobs` | List recent jobs |
| `GET` | `/api/jobs/{job_id}` | Job status, progress, and full analysis JSON |
| `GET` | `/api/jobs/{job_id}/export-llm` | Download compact LLM-ready JSON summary |
| `GET` | `/api/audio/{job_id}/overlay` | Tempo-matched stereo-split WAV (`A` left, `B` right) |
| `GET` | `/api/audio/{job_id}/{side}` | Stream downloaded `a` or `b` audio with HTTP Range support |
| `DELETE` | `/api/jobs/{job_id}` | Delete job audio and JSON results from disk |

## Testing

```bash
uv run pytest -v
```

## License

For personal/research use. Do not commit `.env`, `data/`, or copyrighted commercial audio files to public repositories.
