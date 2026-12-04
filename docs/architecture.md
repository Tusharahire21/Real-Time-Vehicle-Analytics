# CPU-Native Real-Time Vehicle Analytics Architecture

> [!NOTE]
> **Platform Note**: This architecture is designed specifically for **Windows 11 on AMD Ryzen 5 (7000 Series) with 8 GB RAM and AMD Radeon Integrated Graphics**, running **100% CPU-based inference via ONNX Runtime**. It does **not** use NVIDIA CUDA or NVIDIA DeepStream SDK. See [deepstream-reference.md](./deepstream-reference.md) for the separate documentation of the original NVIDIA DeepStream assignment specification.

---

## 1. System Overview

The application is a modular, real-time vehicle detection, tracking, color classification, and line-crossing analytics pipeline consisting of five decoupled layers:

1. **RTSP Video Streaming (`MediaMTX` + `FFmpeg`)**
2. **Computer Vision Processing Service (`Python`, `OpenCV`, `ONNX Runtime CPU`, `SORT`)**
3. **Persistence Layer (`PostgreSQL`)**
4. **Backend API & Real-Time Broadcaster (`Flask` + `Flask-SocketIO`)**
5. **Live Analytics Dashboard (`React.js` + `Vite`)**

---

## 2. End-to-End Data Flow

```text
+--------------------+   RTSP (H.264)   +-----------------------------------+
|  Traffic Video /   | ---------------> |         MediaMTX Server           |
|  FFmpeg Publisher  |                  |   rtsp://127.0.0.1:8554/traffic   |
+--------------------+                  +-----------------------------------+
                                                          |
                                                          | CAP_FFMPEG Pull
                                                          v
+---------------------------------------------------------------------------+
|                     Python CV Pipeline (cv_pipeline/)                     |
|                                                                           |
|  1. RTSP Reader Thread                                                    |
|     - Drops stale frames (bounded queue maxsize=2)                        |
|     - Exponential/fixed backoff reconnect on stream drop                  |
|                                                                           |
|  2. Vehicle Detector (ONNX Runtime CPUExecutionProvider + yolov8n.onnx)   |
|     - Input: 416x416 letterboxed RGB tensor                               |
|     - Classes filtered to COCO: car (2), motorcycle (3), bus (5), truck(7)|
|     - Confidence & NMS filtering                                          |
|                                                                           |
|  3. Multi-Object Tracker (SORT: NumPy Kalman Filter + SciPy Hungarian)    |
|     - Associates detections across frames via IoU + predicted motion      |
|     - Assigns persistent track_id                                         |
|                                                                           |
|  4. Vehicle Color Classifier (OpenCV HSV)                                 |
|     - Extracts inner 55% bounding box crop (reduces road/sky bleed)       |
|     - Classifies HSV pixels into: black, white, gray, red, blue,          |
|       green, yellow, other                                                |
|                                                                           |
|  5. Line-Crossing & Unique Counting Engine                                |
|     - Normalized virtual tripwire P1(x1,y1) -> P2(x2,y2)                  |
|     - Segment intersection + signed cross-product -> inbound / outbound   |
|     - Per-(track_id, direction) deduplication prevents double counting    |
+---------------------------------------------------------------------------+
         |                                                |
         | Crossing Event (Async Writer)                  | Annotated Frame + Stats
         v                                                v
+----------------------+                        +---------------------------+
|     PostgreSQL       | <--- SQL Queries ----- |   Flask + Socket.IO API   |
|  - vehicle_events    |                        |  - REST Analytics & Events|
|  - counting_lines    |                        |  - MJPEG Live Video Feed  |
+----------------------+                        |  - WebSocket Live Push    |
                                                +---------------------------+
                                                              |
                                                   REST + WS + MJPEG
                                                              v
                                                +---------------------------+
                                                |    React.js Dashboard     |
                                                |  - Total & In/Out Counts  |
                                                |  - Class & Color Charts   |
                                                |  - Live Video & Event Log |
                                                +---------------------------+
```

---

## 3. Component Design & 8 GB RAM Optimizations

### 3.1 RTSP Streaming (`streaming/`)
* **MediaMTX** acts as a lightweight RTSP broker (~30–50 MB RAM) with unused protocols disabled or kept minimal.
* **FFmpeg** loops a sample traffic video at native rate (`-re -stream_loop -1`) to `rtsp://127.0.0.1:8554/traffic` using H.264 baseline/main profile.

### 3.2 CV Processing Pipeline (`cv_pipeline/`)
* **Frame Acquisition (`rtsp_reader.py`)**: Uses a dedicated daemon thread reading via `cv2.VideoCapture(rtsp_url, cv2.CAP_FFMPEG)` with `CAP_PROP_BUFFERSIZE = 1`. Frames enter a `queue.Queue(maxsize=2)` using a **drop-oldest** strategy so inference always processes the newest frame and memory usage never spikes.
* **YOLO CPU Inference (`detector.py`)**:
  * Uses `onnxruntime.InferenceSession(..., providers=["CPUExecutionProvider"])` with `yolov8n.onnx`.
  * Avoiding PyTorch at runtime saves **~500 MB–1 GB+ of RAM** and avoids heavy runtime dependencies.
  * Default inference size is `416x416` with target FPS pacing (`TARGET_PROCESS_FPS=12`), leaving ample CPU headroom for Flask, PostgreSQL, and the browser.
  * Target vehicle classes:
    * `2`: `car`
    * `3`: `motorcycle`
    * `5`: `bus`
    * `7`: `truck`
* **SORT Tracking (`tracker.py`)**:
  * Pure `numpy` 7-state constant-velocity Kalman Filter `[x, y, s, r, dx, dy, ds]` + `scipy.optimize.linear_sum_assignment` for IoU cost matching.
  * Eliminates `filterpy`/`matplotlib` transitive bloat while keeping SORT deterministic and fast (<1 ms per frame).
* **OpenCV Color Classifier (`color_classifier.py`)**:
  * Crops the central 55% region of each tracked bounding box to minimize asphalt, shadows, and sky interference.
  * Converts BGR to HSV and evaluates achromatic thresholds (dark/black, bright/white, low-saturation/gray) followed by hue histograms (`red`, `yellow`, `green`, `blue`, `other`).
* **Line-Crossing & Unique Counting (`line_counter.py`)**:
  * Maintains `previous_centroids[track_id]` and `counted_tracks` (bounded FIFO/set up to `MAX_COUNTED_TRACK_HISTORY=2000`).
  * Checks 2D line segment intersection between `(prev_centroid, curr_centroid)` and `(P1, P2)`.
  * Determines crossing direction (`inbound` vs. `outbound`) using the sign of the 2D cross product `(P2 - P1) x (curr_centroid - prev_centroid)`.
  * Once `(track_id, direction)` is counted—or once `track_id` crosses—state is recorded so jitter around the line cannot trigger duplicate counts.

### 3.3 Persistence (`database/`)
* **PostgreSQL** stores crossing events in `vehicle_events` and tripwire geometry in `counting_lines`.
* Uses `psycopg_pool.ConnectionPool` (`min_size=1`, `max_size=5`) to keep DB memory minimal.
* Indexed on `crossed_at`, `vehicle_class`, `vehicle_color`, and `direction` for sub-10 ms dashboard summary queries.

### 3.4 Backend (`backend/`)
* **Flask + Flask-SocketIO (`threading` async mode + `simple-websocket`)**:
  * Avoids `eventlet`/`gevent` monkey-patching issues on Windows Python.
  * **REST Endpoints**:
    * `GET /api/health` — Pipeline, DB, and RTSP connectivity status.
    * `GET /api/analytics/summary` — Total unique vehicles, inbound/outbound counts, vehicle-class breakdown, color breakdown, and recent time-bucket counts.
    * `GET /api/events` — Paginated, filterable recent crossing events (`vehicle_class`, `vehicle_color`, `direction`, `limit`, `offset`).
    * `GET/PUT /api/config/line` — Read or update normalized counting line coordinates.
    * `GET /api/stream/annotated` — Throttled MJPEG stream (`MJPEG_STREAM_FPS=10`, JPEG quality `70`) with bounding boxes, `track_id`, class, color, and tripwire overlay.
  * **WebSocket Events**:
    * `vehicle_crossed` — Emitted immediately when a unique vehicle crosses the line.
    * `pipeline_metrics` — Periodic lightweight telemetry (FPS, active tracks, stream health).

### 3.5 Frontend (`frontend/`)
* **React.js (Vite)** lightweight single-page dashboard displaying:
  * **KPI Summary Cards**: Total Unique Vehicles, Inbound Count, Outbound Count, Live FPS / Active Tracks.
  * **Live Annotated Video Panel**: Renders `/api/stream/annotated` with stream status indicator.
  * **Vehicle-Class Distribution Chart**: Bar/doughnut breakdown (`car`, `motorcycle`, `bus`, `truck`).
  * **Vehicle Color Distribution Chart**: Color-coded distribution across classified colors.
  * **Recent Detection Events Table**: Auto-updating via WebSocket with filters for class, color, and direction.

---

## 4. Error Handling & Logging Strategy

* Centralized Python `logging` configuration writing structured logs to both console and rotating log file (`logs/pipeline.log`).
* Graceful degradation:
  * RTSP disconnection triggers non-blocking retry with backoff rather than crashing the pipeline.
  * Transient PostgreSQL write errors are logged and retried/isolated without dropping the frame loop.
  * Missing model file (`models/yolov8n.onnx`) raises a clear startup diagnostic before entering the processing loop.
