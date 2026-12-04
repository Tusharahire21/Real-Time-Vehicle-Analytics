# Original Assignment Reference: NVIDIA DeepStream SDK Architecture

> [!WARNING]
> **Reference Only — Not Executed on Current Hardware**: This document preserves the original **NVIDIA DeepStream SDK** architecture specified in the Elansol Technologies Computer Vision Intern assignment. Because the target development machine uses an **AMD Ryzen 5 CPU + AMD Radeon Integrated Graphics** (without an NVIDIA GPU or CUDA/TensorRT support), the runnable application in this repository uses the separate CPU-native architecture documented in [architecture.md](./architecture.md). **The CPU pipeline is not DeepStream.**

---

## 1. Original NVIDIA DeepStream Pipeline Design

In an NVIDIA GPU or Jetson environment, the assignment specifies a hardware-accelerated GStreamer pipeline powered by **NVIDIA DeepStream SDK**:

```text
[RTSP Source (uridecodebin / rtspsrc)]
        |
        v  (NVMM GPU Memory)
[nvstreammux]  -- Batching & stream multiplexing
        |
        v
[nvinfer]      -- TensorRT-accelerated YOLO primary vehicle detector (PGIE)
        |
        v
[nvtracker]    -- Hardware/CUDA multi-object tracking (NvDCF or IOU/DeepSORT)
        |
        v
[nvinfer (SGIE) / Custom Pad Probe] -- Vehicle color / attribute classification
        |
        v
[nvdsanalytics] -- ROI & Line-Crossing (direction + unique track ID counting)
        |
        v
[nvdsosd]      -- On-Screen Display bounding boxes, labels, and line overlays
        |
        +---> [nvmsgconv -> nvmsgbroker] --> Kafka / AMQP / Redis / Backend Consumer --> PostgreSQL
        |
        +---> [nveglglessink / RTSP Sink (MediaMTX)] --> Live Annotated Video Output
```

---

## 2. DeepStream Component Breakdown

| Stage | DeepStream Plugin / Element | Role in NVIDIA Environment |
| :--- | :--- | :--- |
| **Video Ingestion** | `rtspsrc` / `nvurisrcbin` | Hardware-decoded (`NVDEC`) RTSP ingestion directly into `NVMM` GPU memory buffers |
| **Stream Multiplexer** | `nvstreammux` | Forms batched `NvBufSurface` frames (`batch-size=1..N`) with unified resolution |
| **Primary Inference (PGIE)** | `nvinfer` (TensorRT `.engine`) | Runs FP16/INT8 TensorRT YOLO engine for vehicle detection (`car`, `motorcycle`, `bus`, `truck`) |
| **Multi-Object Tracker** | `nvtracker` (`ll-lib-file=libnvds_nvtracker.so`) | Assigns persistent object IDs using NvDCF (visual + Kalman) or IOU tracker |
| **Color Classification** | Secondary `nvinfer` (SGIE) or C++/Python `GstPadProbe` | Extracts vehicle crop (`NvDsObjectMeta`) for color attribute classification |
| **Line Crossing Analytics** | `nvdsanalytics` (`config_nvdsanalytics.txt`) | Configures `line-crossing-*` vectors, directionality, and per-line cumulative/unique counts (`NvDsAnalyticsObjInfo`, `NvDsAnalyticsFrameMeta`) |
| **OSD & Re-streaming** | `nvdsosd` + `nvv4l2h264enc` + `rtspclientsink` | Draws bounding boxes/lines on GPU surfaces and publishes annotated RTSP back to MediaMTX |
| **Event Telemetry** | `nvmsgconv` + `nvmsgbroker` | Serializes `NvDsEventMsgMeta` payloads to JSON and publishes to a message broker for DB persistence |

---

## 3. Conceptual Mapping: DeepStream vs. AMD/Windows CPU Implementation

| Capability | Original DeepStream Stack (NVIDIA GPU) | Current Implementation (AMD Ryzen 5 CPU / Windows 11) |
| :--- | :--- | :--- |
| **Media Broker** | MediaMTX | MediaMTX |
| **Stream Decoding** | GStreamer + `NVDEC` (`NVMM` zero-copy) | OpenCV `VideoCapture(CAP_FFMPEG)` threaded CPU decode |
| **Vehicle Detection** | `nvinfer` + TensorRT `.engine` | `onnxruntime` (`CPUExecutionProvider`) + `yolov8n.onnx` |
| **Multi-Object Tracking** | `nvtracker` (NvDCF / IOU) | Modular Python **SORT** (NumPy Kalman Filter + SciPy Hungarian IoU) |
| **Color Classification** | Secondary `nvinfer` or `NvBufSurface` probe | OpenCV BGR-to-HSV inner-ROI color classifier |
| **Line-Crossing & Counting** | `nvdsanalytics` plugin | Python geometric segment-intersection + `track_id` state deduplication |
| **Event Persistence** | `nvmsgconv` / `nvmsgbroker` -> PostgreSQL | Direct async/pooled `psycopg` repository -> PostgreSQL |
| **API & Dashboard** | Backend API + Web UI | Flask REST + Flask-SocketIO WebSocket + React.js Dashboard |

---

## 4. Migration Notes (If Moving to NVIDIA Hardware Later)

Because the storage schema (`PostgreSQL`), REST/WebSocket contract (`Flask`), and dashboard (`React.js`) are decoupled from the CV inference engine, migrating the CV worker to DeepStream on an NVIDIA Linux/WSL2/Jetson host only requires replacing the `cv_pipeline` event producer with a DeepStream Python (`pyds`) GStreamer app publishing the exact same JSON event payload to PostgreSQL / Flask.
