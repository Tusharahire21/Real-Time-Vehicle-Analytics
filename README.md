# Real-Time Vehicle Analytics Pipeline

A CPU-optimized **Real-Time Vehicle Analytics Pipeline** built for **Windows 11 (AMD Ryzen 5 / 8 GB RAM / Integrated Graphics)** using **MediaMTX**, **FFmpeg**, **YOLO11n + ByteTrack (`ultralytics`, CPU-only)**, **OpenCV HSV Color Classification**, **PostgreSQL**, **Flask**, and **React (Vite)**.

> [!IMPORTANT]
> **CPU-Only Implementation (Not NVIDIA DeepStream):** The runnable pipeline in this repository uses **YOLO11n + ByteTrack on CPU (`device="cpu"`)** with **MediaMTX** and **PostgreSQL**. It does **not** use NVIDIA DeepStream SDK, CUDA, or TensorRT. The original NVIDIA DeepStream assignment specification is kept separately for reference in [docs/deepstream-reference.md](docs/deepstream-reference.md).

---

## Architecture

The system is organized into five decoupled components:

```text
+-------------------+   RTSP (H.264/TCP)   +--------------------------------+
|  Traffic Video /  | -------------------> |       MediaMTX RTSP Broker     |
| FFmpeg Publisher  |                      | rtsp://127.0.0.1:8554/traffic  |
+-------------------+                      +--------------------------------+
                                                           |
                                                           | OpenCV FFMPEG (TCP)
                                                           v
+---------------------------------------------------------------------------+
|           CPU Analytics Pipeline (vehicle_analytics_pipeline.py)          |
|                                                                           |
|  1. YOLO11n + ByteTrack (ultralytics, device="cpu", imgsz=416)            |
|     - Detects COCO vehicle classes: 2=car, 3=motorcycle, 5=bus, 7=truck   |
|     - Maintains persistent track IDs across frames                        |
|  2. OpenCV HSV Color Classifier & Voter (cv_pipeline/color_classifier.py) |
|     - Extracts inner crop ROI and classifies dominant vehicle color       |
|     - Smooths vehicle type & color per track_id via majority voting       |
|  3. Virtual Line-Crossing Counter (cv_pipeline/direction_counter.py)      |
|     - 2D segment-intersection + cross-product for IN / OUT direction      |
|     - Per-track deduplication prevents double counting on line jitter     |
|  4. Async DB Writer (AsyncVehicleWriter -> database/db.py)                |
|     - Non-blocking background queue persists unique crossing events       |
+---------------------------------------------------------------------------+
                                                           |
                                                           v
+--------------------------------+       SQL        +-----------------------+
|          PostgreSQL            | <--------------- |    Flask REST API     |
|  Table: vehicles               |                  |  (backend/app.py)     |
|  (id, vehicle_id, vehicle_type,|                  |  Port: 5000           |
|   vehicle_color, direction,    |                  +-----------------------+
|   timestamp)                   |                             |
+--------------------------------+                             | REST (/api/*)
                                                               v
                                                    +-----------------------+
                                                    | React + Vite Dashboard|
                                                    | (frontend/)           |
                                                    | Port: 5173            |
                                                    +-----------------------+
```

---

## Features

- **RTSP & Local Video Ingestion:** Consumes RTSP streams over TCP (`OPENCV_FFMPEG_CAPTURE_OPTIONS="rtsp_transport;tcp"`) with automatic reconnect, or runs directly against local `.mp4` files via `--source`.
- **CPU Vehicle Detection & Tracking:** Uses Ultralytics **YOLO11n** (`yolo11n.pt`) with **ByteTrack** (`bytetrack.yaml`) locked to `device="cpu"` and `imgsz=416` for lightweight execution.
- **HSV Color Classification & Smoothing:** Estimates vehicle color (`White`, `Black`, `Grey`, `Red`, `Orange`, `Yellow`, `Green`, `Blue`, `Purple`, `Unknown`) from the inner bounding-box ROI and aggregates per-track votes over time.
- **Line-Crossing & Direction Counting:** Configurable normalized tripwire (`LINE_X1`, `LINE_Y1`, `LINE_X2`, `LINE_Y2`, `INVERT_DIRECTION`) with `IN` / `OUT` classification and track-level deduplication.
- **Deduplicated PostgreSQL Persistence:** Reads credentials from `.env` / environment variables (never hardcoded) and prevents duplicate inserts using a bounded in-memory cache plus PostgreSQL transaction advisory locks (`pg_advisory_xact_lock`) and a configurable time window (`DB_DEDUP_WINDOW_SEC`).
- **REST API & Live Dashboard:** Flask API exposes `/api/health`, `/api/analytics/summary`, and `/api/vehicles`; the React (Vite) frontend displays a **Live Traffic Feed** (MediaMTX WebRTC/WHEP on `:8889` with native HLS fallback on `:8888` and `LIVE` / `CONNECTING` / `DISCONNECTED` status indicators), KPI cards, vehicle type and color breakdowns, filters, and auto-refreshing recent events.

---

## Project Structure

```text
Vehicle-Analytics/
├── backend/
│   ├── __init__.py
│   ├── app.py                       # Flask REST API server (127.0.0.1:5000)
│   └── routes/
│       ├── __init__.py
│       └── analytics.py             # /api/health, /api/analytics/summary, /api/vehicles
├── cv_pipeline/
│   ├── __init__.py
│   ├── color_classifier.py          # OpenCV HSV color classifier & track attribute voter
│   └── direction_counter.py         # Virtual line-crossing & IN/OUT direction counter
├── database/
│   ├── __init__.py
│   └── db.py                        # Env-configured psycopg2 persistence & deduplication
├── frontend/
│   ├── index.html
│   ├── package.json
│   ├── vite.config.js               # Proxies /api to http://127.0.0.1:5000
│   └── src/
│       ├── components/
│       │   └── LiveVideoPanel.jsx   # MediaMTX WebRTC (WHEP) / HLS live player
│       ├── App.jsx                  # React dashboard (live video, counts, colors, IN/OUT)
│       ├── App.css
│       ├── index.css
│       └── main.jsx
├── tests/
│   ├── test_pipeline_components.py  # Offline unit tests (env, color, line crossing)
│   ├── test_db_integration.py       # PostgreSQL schema, insert & dedup integration test
│   └── test_backend_api.py          # Flask REST API endpoint tests
├── mediamtx/
│   └── mediamtx.yml                 # MediaMTX RTSP broker configuration
├── videos/                          # Sample traffic videos (traffic.mp4, etc.)
├── backups/                         # Preserved working backup scripts
├── docs/
│   ├── architecture.md              # Design notes
│   └── deepstream-reference.md      # Separate NVIDIA DeepStream reference spec
├── vehicle_analytics_pipeline.py    # Main CPU YOLO11n + ByteTrack + PostgreSQL pipeline
├── vehicle_detection.py             # Standalone detection prototype
├── vehicle_detection_tcp.py         # Standalone RTSP-TCP detection prototype
├── vehicle_tracking.py              # Standalone ByteTrack prototype
├── vehicle_color_tracking.py        # Standalone color classification prototype
├── test_stream.py                   # RTSP stream connectivity check
├── test_db.py                       # Legacy PostgreSQL connection check
├── test_insert.py                   # Legacy PostgreSQL insert check
├── requirements.txt                 # Base dependency list
└── .env.example                     # Environment configuration template
```

---

## Dependencies & Prerequisites

1. **Python 3.10–3.12** (virtual environment `venv/`).
   - Active pipeline & backend packages: `ultralytics`, `opencv-python`, `numpy`, `psycopg2-binary`, `Flask`, `Flask-Cors`.
   - Note: `requirements.txt` also lists packages from an earlier ONNX/psycopg3/Socket.IO design; install the active runtime packages listed above if setting up from scratch.
2. **PostgreSQL** running locally (default `127.0.0.1:5432`) with database `vehicle_analytics` and table `vehicles`:
   ```sql
   CREATE TABLE IF NOT EXISTS vehicles (
       id SERIAL PRIMARY KEY,
       vehicle_id INTEGER NOT NULL,
       vehicle_type VARCHAR(50) NOT NULL,
       vehicle_color VARCHAR(50) NOT NULL,
       direction VARCHAR(10) NOT NULL,
       timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW()
   );
   ```
3. **MediaMTX** (`mediamtx.exe` for Windows, excluded from Git due to binary size) placed in `mediamtx/mediamtx.exe` alongside `mediamtx/mediamtx.yml`.
4. **FFmpeg** available in system `PATH`.
5. **YOLO11n Weights** (`yolo11n.pt`, excluded from Git). Download before running the pipeline:
   ```powershell
   .\venv\Scripts\python.exe -c "from ultralytics import YOLO; YOLO('yolo11n.pt')"
   ```
6. **Node.js 18+** for the React + Vite frontend.

---

## Setup

1. **Create and activate a Python virtual environment, then install dependencies:**
   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   pip install ultralytics opencv-python numpy psycopg2-binary Flask Flask-Cors
   ```
2. **Download `yolo11n.pt` and place `mediamtx.exe` in `mediamtx/`:**
   - Download `yolo11n.pt` via Ultralytics (see command above).
   - Download the Windows MediaMTX release and place `mediamtx.exe` in `.\mediamtx\mediamtx.exe`.
3. **Configure environment variables:**
   ```powershell
   Copy-Item .env.example .env
   ```
   Edit `.env` (gitignored) and set your real `DB_PASSWORD` along with `YOLO_MODEL_PATH=yolo11n.pt` and any line-crossing or RTSP overrides. **Never commit `.env` or hardcode passwords.**
4. **Install frontend dependencies:**
   ```powershell
   cd frontend
   npm install
   ```

---

## Execution Steps

Open separate PowerShell terminals in the project root:

### Terminal 1 — Start MediaMTX RTSP Server
```powershell
.\mediamtx\mediamtx.exe .\mediamtx\mediamtx.yml
```
MediaMTX listens for RTSP on `:8554`, WebRTC (WHEP) on `:8889`, and HLS on `:8888`.

### Terminal 2 — Publish Video Stream via FFmpeg
```powershell
ffmpeg -re -stream_loop -1 -i .\videos\traffic.mp4 -c:v libx264 -preset veryfast -tune zerolatency -f rtsp -rtsp_transport tcp rtsp://127.0.0.1:8554/traffic
```

### Terminal 3 — Start CPU Vehicle Analytics Pipeline
```powershell
.\venv\Scripts\python.exe .\vehicle_analytics_pipeline.py
```
Optional CLI flags:
- `--source .\videos\traffic.mp4` — Run directly on a local video file without MediaMTX/FFmpeg.
- `--no-display` — Run headless without an OpenCV preview window.
- `--no-db` — Dry-run mode without PostgreSQL writes.
- `--max-frames 100` — Stop automatically after processing `N` frames.

### Terminal 4 — Start Flask Backend API
```powershell
.\venv\Scripts\python.exe .\backend\app.py
```
Available endpoints:
- `GET http://127.0.0.1:5000/api/health`
- `GET http://127.0.0.1:5000/api/analytics/summary`
- `GET http://127.0.0.1:5000/api/vehicles`

### Terminal 5 — Start React Dashboard
```powershell
cd frontend
npm run dev
```
Open **http://127.0.0.1:5173** in your browser. The **Live Traffic Feed** section connects to `http://127.0.0.1:8889/traffic/whep` (MediaMTX WebRTC) to play the live `rtsp://127.0.0.1:8554/traffic` stream and clearly indicates that bounding boxes/track IDs/colors are rendered in the Python pipeline's OpenCV window unless `VITE_ANNOTATED_STREAM_URL` is configured.

---

## Running Tests

```powershell
# 1. Offline CV & config unit tests (no DB or RTSP required)
.\venv\Scripts\python.exe tests\test_pipeline_components.py

# 2. PostgreSQL schema, insert & deduplication test (rolls back cleanly by default)
.\venv\Scripts\python.exe tests\test_db_integration.py

# 3. Flask backend REST API tests (requires configured PostgreSQL)
.\venv\Scripts\python.exe tests\test_backend_api.py
```

---

## Limitations

- **CPU-Only Throughput:** Inference runs on CPU (`device="cpu"`) at `imgsz=416` with default `TARGET_PROCESS_FPS=12`. High-resolution or multi-stream workloads are constrained by CPU performance and lack GPU/TensorRT/DeepStream acceleration.
- **Lighting-Sensitive Color Classification:** OpenCV HSV thresholding is heuristic and can misclassify colors under heavy shadows, night scenes, wet-road reflections, or strong sunlight glare.
- **Tracker Re-ID Across Occlusions:** ByteTrack relies on motion and bounding-box IoU; long occlusions can assign a new `track_id`, which will be counted as a new vehicle if it crosses the line again outside the deduplication window.
- **Polling Dashboard:** The current Flask backend (`backend/app.py`) and React UI (`frontend/src/App.jsx`) use periodic REST polling rather than WebSocket push or MJPEG video streaming (earlier architecture notes in `docs/architecture.md` and `requirements.txt` reflect an alternative ONNX/SORT/Socket.IO plan).
- **External Binaries Required:** `mediamtx.exe`, `ffmpeg`, PostgreSQL, and `yolo11n.pt` must be installed/downloaded locally because large binaries, model weights, and `.env` secrets are excluded from version control.
