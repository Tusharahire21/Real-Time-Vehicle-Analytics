"""Real-Time CPU Vehicle Analytics Pipeline (YOLO11n + ByteTrack + PostgreSQL).

Designed for Windows 11 on AMD Ryzen 5 (8 GB RAM, CPU-only execution).
Connects to an RTSP stream (or local video file), detects and tracks vehicles
using YOLO11n + ByteTrack, estimates color and line-crossing direction, and
persists each unique tracked vehicle once to PostgreSQL.
"""

from __future__ import annotations

import argparse
import logging
import os
import queue
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

# Force RTSP over TCP before importing/opening OpenCV VideoCapture.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")

import cv2
from ultralytics import YOLO

from cv_pipeline.color_classifier import TrackAttributeAggregator, classify_color
from cv_pipeline.direction_counter import LineConfig, LineCrossingCounter
from database.db import (
    DatabaseConfig,
    VehicleDatabase,
    VehicleEvent,
    load_env_file,
)

logger = logging.getLogger("vehicle_analytics")


@dataclass(frozen=True)
class PipelineConfig:
    """Runtime settings loaded from environment variables and CLI flags."""

    source: str
    model_path: str
    tracker_config: str
    imgsz: int
    conf_threshold: float
    target_fps: float
    vehicle_classes: list[int]
    rtsp_reconnect_delay: float
    line_config: LineConfig
    min_track_hits: int
    max_history: int
    display: bool
    enable_db: bool
    max_frames: Optional[int]

    @classmethod
    def from_env_and_args(cls, args: argparse.Namespace) -> "PipelineConfig":
        load_env_file(".env")

        source = args.source or os.getenv("RTSP_URL", "rtsp://127.0.0.1:8554/traffic")
        model_path = os.getenv("YOLO_MODEL_PATH", "yolo11n.pt").strip() or "yolo11n.pt"
        tracker_config = os.getenv("TRACKER_CONFIG", "bytetrack.yaml").strip() or "bytetrack.yaml"
        imgsz = int(os.getenv("YOLO_INPUT_SIZE", "416"))
        conf_threshold = float(os.getenv("YOLO_CONF_THRESHOLD", "0.35"))
        target_fps = float(os.getenv("TARGET_PROCESS_FPS", "12"))
        reconnect_delay = float(os.getenv("RTSP_RECONNECT_DELAY_SEC", "3.0"))

        classes_raw = os.getenv("VEHICLE_CLASS_IDS", "2,3,5,7")
        vehicle_classes = [int(c.strip()) for c in classes_raw.split(",") if c.strip()]

        invert_dir = os.getenv("INVERT_DIRECTION", "false").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        line_config = LineConfig(
            x1=float(os.getenv("LINE_X1", "0.10")),
            y1=float(os.getenv("LINE_Y1", "0.60")),
            x2=float(os.getenv("LINE_X2", "0.90")),
            y2=float(os.getenv("LINE_Y2", "0.60")),
            invert_direction=invert_dir,
        )
        min_track_hits = int(os.getenv("MIN_TRACK_HITS", "2"))
        max_history = int(os.getenv("MAX_COUNTED_TRACK_HISTORY", "2000"))

        return cls(
            source=source,
            model_path=model_path,
            tracker_config=tracker_config,
            imgsz=imgsz,
            conf_threshold=conf_threshold,
            target_fps=target_fps,
            vehicle_classes=vehicle_classes,
            rtsp_reconnect_delay=reconnect_delay,
            line_config=line_config,
            min_track_hits=min_track_hits,
            max_history=max_history,
            display=not args.no_display,
            enable_db=not args.no_db,
            max_frames=args.max_frames,
        )


class AsyncVehicleWriter:
    """Background daemon writer so DB inserts do not stall RTSP frame capture."""

    def __init__(self, db: VehicleDatabase, queue_size: int = 256) -> None:
        self._db = db
        self._queue: queue.Queue[Optional[VehicleEvent]] = queue.Queue(maxsize=queue_size)
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="pg-vehicle-writer", daemon=True
        )
        self.saved_count = 0
        self.skipped_duplicates = 0
        self.error_count = 0

    def start(self) -> None:
        self._thread.start()

    def enqueue(self, event: VehicleEvent) -> None:
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            logger.warning(
                "DB write queue is full; dropping oldest queued check or skipping event for track_id=%s",
                event.vehicle_id,
            )

    def stop(self, timeout: float = 10.0) -> None:
        self._stop_event.set()
        self._queue.put(None)
        self._thread.join(timeout=timeout)

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                try:
                    inserted, row_id = self._db.insert_vehicle_event(item)
                    if inserted:
                        self.saved_count += 1
                        logger.info(
                            "[DB SAVED] row_id=%s vehicle_id=%s type=%s color=%s direction=%s ts=%s",
                            row_id,
                            item.vehicle_id,
                            item.vehicle_type,
                            item.vehicle_color,
                            item.direction,
                            item.timestamp.isoformat() if item.timestamp else "now",
                        )
                    else:
                        self.skipped_duplicates += 1
                        logger.info(
                            "[DB DEDUP] Skipped duplicate vehicle_id=%s direction=%s (existing row_id=%s)",
                            item.vehicle_id,
                            item.direction,
                            row_id,
                        )
                except Exception as exc:
                    self.error_count += 1
                    logger.error(
                        "Failed to insert vehicle_id=%s into PostgreSQL: %s",
                        item.vehicle_id,
                        exc,
                    )
                    self._db.close()
            finally:
                self._queue.task_done()


def _is_rtsp_source(source: str) -> bool:
    return source.lower().startswith(("rtsp://", "rtsps://"))


def _open_capture(source: str) -> cv2.VideoCapture:
    if _is_rtsp_source(source):
        cap = cv2.VideoCapture(source, cv2.CAP_FFMPEG)
    else:
        cap = cv2.VideoCapture(source)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


def _draw_overlay(
    frame,
    counter: LineCrossingCounter,
    saved_count: int,
    line_config: LineConfig,
) -> None:
    h, w = frame.shape[:2]
    p1, p2 = line_config.to_pixels(w, h)
    pt1 = (int(p1[0]), int(p1[1]))
    pt2 = (int(p2[0]), int(p2[1]))

    cv2.line(frame, pt1, pt2, (0, 215, 255), 2)
    hud = (
        f"IN: {counter.in_count} | OUT: {counter.out_count} "
        f"| Total: {counter.total_count} | DB Saved: {saved_count}"
    )
    cv2.rectangle(frame, (8, 8), (min(w - 8, 560), 38), (20, 20, 20), -1)
    cv2.putText(
        frame,
        hud,
        (16, 30),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        (0, 255, 255),
        2,
    )


def run_pipeline(config: PipelineConfig) -> dict[str, int]:
    """Run the CPU vehicle detection, tracking, color, direction, and DB pipeline."""
    model_file = Path(config.model_path)
    if not model_file.is_file():
        raise FileNotFoundError(
            f"YOLO model file not found: {model_file.resolve()}"
        )

    db: Optional[VehicleDatabase] = None
    writer: Optional[AsyncVehicleWriter] = None

    if config.enable_db:
        db_config = DatabaseConfig.from_env(".env")
        db = VehicleDatabase(db_config, max_session_history=config.max_history)
        columns = db.verify_schema()
        logger.info("Connected to PostgreSQL '%s' (vehicles columns: %s)", db_config.dbname, columns)
        writer = AsyncVehicleWriter(db)
        writer.start()

    logger.info("Loading YOLO model '%s' for CPU inference...", config.model_path)
    model = YOLO(config.model_path)

    aggregator = TrackAttributeAggregator(max_tracks=config.max_history)
    counter = LineCrossingCounter(
        line_config=config.line_config,
        min_hits=config.min_track_hits,
        max_history=config.max_history,
    )

    cap = _open_capture(config.source)
    if not cap.isOpened():
        if writer:
            writer.stop()
        if db:
            db.close()
        raise RuntimeError(f"Failed to open video source: {config.source}")

    is_rtsp = _is_rtsp_source(config.source)
    min_interval = (1.0 / config.target_fps) if config.target_fps > 0 else 0.0
    last_process_time = 0.0
    frames_processed = 0

    logger.info(
        "Pipeline started (source=%s, imgsz=%d, conf=%.2f, device=cpu, db=%s)",
        config.source,
        config.imgsz,
        config.conf_threshold,
        config.enable_db,
    )

    try:
        while True:
            if config.max_frames is not None and frames_processed >= config.max_frames:
                break

            ret, frame = cap.read()
            if not ret:
                if is_rtsp:
                    logger.warning(
                        "RTSP frame read failed; reconnecting in %.1fs...",
                        config.rtsp_reconnect_delay,
                    )
                    cap.release()
                    time.sleep(config.rtsp_reconnect_delay)
                    cap = _open_capture(config.source)
                    continue
                logger.info("Reached end of video stream.")
                break

            now = time.monotonic()
            if min_interval > 0 and (now - last_process_time) < min_interval:
                if is_rtsp:
                    continue
            last_process_time = now
            frames_processed += 1

            results = model.track(
                frame,
                persist=True,
                tracker=config.tracker_config,
                imgsz=config.imgsz,
                conf=config.conf_threshold,
                classes=config.vehicle_classes,
                device="cpu",
                verbose=False,
            )

            result = results[0]
            h, w = frame.shape[:2]
            tracked_items: list[tuple[int, tuple[int, int, int, int], str, str]] = []

            if result.boxes is not None and len(result.boxes) > 0:
                boxes = result.boxes.xyxy.cpu().numpy()
                classes = result.boxes.cls.cpu().numpy()
                if result.boxes.id is not None:
                    track_ids = result.boxes.id.cpu().numpy().astype(int)
                else:
                    track_ids = [-1] * len(boxes)

                for box, cls_id, track_id in zip(boxes, classes, track_ids):
                    x1, y1, x2, y2 = map(int, box)
                    x1 = max(0, x1)
                    y1 = max(0, y1)
                    x2 = min(w, x2)
                    y2 = min(h, y2)
                    if x2 <= x1 or y2 <= y1:
                        continue

                    crop = frame[y1:y2, x1:x2]
                    raw_color = classify_color(crop)
                    raw_type = str(model.names[int(cls_id)]).title()
                    vehicle_type, vehicle_color = aggregator.update(
                        int(track_id), raw_type, raw_color
                    )
                    tracked_items.append(
                        (int(track_id), (x1, y1, x2, y2), vehicle_type, vehicle_color)
                    )

            crossing_events = counter.update(tracked_items, frame_width=w, frame_height=h)
            event_time = datetime.now().astimezone()

            for event in crossing_events:
                logger.info(
                    "[CROSSING] ID=%d | %s | %s | %s",
                    event.track_id,
                    event.vehicle_type,
                    event.vehicle_color,
                    event.direction,
                )
                if writer is not None:
                    writer.enqueue(
                        VehicleEvent(
                            vehicle_id=event.track_id,
                            vehicle_type=event.vehicle_type,
                            vehicle_color=event.vehicle_color,
                            direction=event.direction,
                            timestamp=event_time,
                        )
                    )

            if config.display:
                for track_id, (x1, y1, x2, y2), vehicle_type, vehicle_color in tracked_items:
                    counted_dir = counter.get_direction(track_id)
                    box_color = (0, 255, 0) if counted_dir is None else (255, 180, 0)
                    dir_suffix = f" | {counted_dir}" if counted_dir else ""
                    label = f"{vehicle_type} | ID:{track_id} | {vehicle_color}{dir_suffix}"

                    cv2.rectangle(frame, (x1, y1), (x2, y2), box_color, 2)
                    cv2.putText(
                        frame,
                        label,
                        (x1, max(y1 - 8, 18)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.5,
                        box_color,
                        2,
                    )

                saved = writer.saved_count if writer else 0
                _draw_overlay(frame, counter, saved, config.line_config)
                cv2.imshow("Real-Time Vehicle Analytics (CPU)", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break

    except KeyboardInterrupt:
        logger.info("Interrupted by user.")
    finally:
        cap.release()
        if config.display:
            cv2.destroyAllWindows()
        if writer is not None:
            writer.stop()
        if db is not None:
            db.close()

    summary = {
        "frames_processed": frames_processed,
        "in_count": counter.in_count,
        "out_count": counter.out_count,
        "total_crossed": counter.total_count,
        "db_saved": writer.saved_count if writer else 0,
        "db_dedup_skipped": writer.skipped_duplicates if writer else 0,
        "db_errors": writer.error_count if writer else 0,
    }
    logger.info("Pipeline stopped. Summary: %s", summary)
    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Real-Time Vehicle Analytics Pipeline (CPU + ByteTrack + PostgreSQL)"
    )
    parser.add_argument(
        "--source",
        default=None,
        help="Video source (RTSP URL or local video path). Defaults to RTSP_URL in .env.",
    )
    parser.add_argument(
        "--no-display",
        action="store_true",
        help="Run headless without opening an OpenCV display window.",
    )
    parser.add_argument(
        "--no-db",
        action="store_true",
        help="Disable PostgreSQL persistence (dry-run mode).",
    )
    parser.add_argument(
        "--max-frames",
        type=int,
        default=None,
        help="Stop after processing N frames (useful for automated tests).",
    )
    return parser.parse_args()


def main() -> None:
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    args = parse_args()
    config = PipelineConfig.from_env_and_args(args)
    run_pipeline(config)


if __name__ == "__main__":
    main()
