"""Virtual line-crossing detection and unique vehicle counting."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class LineConfig:
    """Normalized (0.0 - 1.0) virtual tripwire coordinates."""

    x1: float = 0.10
    y1: float = 0.60
    x2: float = 0.90
    y2: float = 0.60
    invert_direction: bool = False

    def to_pixels(self, width: int, height: int) -> tuple[tuple[float, float], tuple[float, float]]:
        """Convert normalized line coordinates to frame pixel coordinates."""
        p1 = (self.x1 * width, self.y1 * height)
        p2 = (self.x2 * width, self.y2 * height)
        return p1, p2


@dataclass(frozen=True)
class CrossingEvent:
    """Represents a unique vehicle crossing the counting line."""

    track_id: int
    vehicle_type: str
    vehicle_color: str
    direction: str


def _ccw(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: tuple[float, float], b: tuple[float, float], p: tuple[float, float]) -> bool:
    return (
        min(a[0], b[0]) - 1e-6 <= p[0] <= max(a[0], b[0]) + 1e-6
        and min(a[1], b[1]) - 1e-6 <= p[1] <= max(a[1], b[1]) + 1e-6
    )


def segments_intersect(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> bool:
    """Return True if closed 2D segments a1-a2 and b1-b2 intersect."""
    d1 = _ccw(b1, b2, a1)
    d2 = _ccw(b1, b2, a2)
    d3 = _ccw(a1, a2, b1)
    d4 = _ccw(a1, a2, b2)

    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and (
        (d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)
    ):
        return True

    if abs(d1) <= 1e-6 and _on_segment(b1, b2, a1):
        return True
    if abs(d2) <= 1e-6 and _on_segment(b1, b2, a2):
        return True
    if abs(d3) <= 1e-6 and _on_segment(a1, a2, b1):
        return True
    if abs(d4) <= 1e-6 and _on_segment(a1, a2, b2):
        return True
    return False


class LineCrossingCounter:
    """Tracks centroids and emits each unique vehicle once upon crossing a line."""

    def __init__(
        self,
        line_config: Optional[LineConfig] = None,
        min_hits: int = 2,
        max_history: int = 2000,
        stale_frames: int = 90,
    ) -> None:
        self.line_config = line_config or LineConfig()
        self.min_hits = max(1, int(min_hits))
        self.max_history = max(100, int(max_history))
        self.stale_frames = max(10, int(stale_frames))

        self._prev_centroids: dict[int, tuple[float, float]] = {}
        self._hits: dict[int, int] = {}
        self._last_seen_frame: dict[int, int] = {}
        self._counted_tracks: OrderedDict[int, str] = OrderedDict()
        self._frame_index = 0

        self.in_count = 0
        self.out_count = 0

    @property
    def total_count(self) -> int:
        return self.in_count + self.out_count

    def get_direction(self, track_id: int) -> Optional[str]:
        """Return counted direction ('IN' or 'OUT') for a track if already counted."""
        return self._counted_tracks.get(track_id)

    def update(
        self,
        detections: list[tuple[int, tuple[int, int, int, int], str, str]],
        frame_width: int,
        frame_height: int,
    ) -> list[CrossingEvent]:
        """Process one frame's tracked detections and return new CrossingEvents.

        Each item in ``detections`` is ``(track_id, (x1, y1, x2, y2), vehicle_type, color)``.
        """
        self._frame_index += 1
        p1, p2 = self.line_config.to_pixels(frame_width, frame_height)
        line_dx = p2[0] - p1[0]
        line_dy = p2[1] - p1[1]

        events: list[CrossingEvent] = []

        for track_id, box, vehicle_type, vehicle_color in detections:
            if track_id < 0:
                continue

            x1, y1, x2, y2 = box
            curr_centroid = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)

            self._hits[track_id] = self._hits.get(track_id, 0) + 1
            self._last_seen_frame[track_id] = self._frame_index
            prev_centroid = self._prev_centroids.get(track_id)

            if prev_centroid is None:
                self._prev_centroids[track_id] = curr_centroid
                continue

            if self._hits[track_id] < self.min_hits:
                # Hold the initial centroid until min_hits is reached so fast
                # crossings during warm-up frames are not skipped.
                continue

            self._prev_centroids[track_id] = curr_centroid

            if track_id in self._counted_tracks:
                continue

            if not segments_intersect(prev_centroid, curr_centroid, p1, p2):
                continue

            move_dx = curr_centroid[0] - prev_centroid[0]
            move_dy = curr_centroid[1] - prev_centroid[1]
            cross = line_dx * move_dy - line_dy * move_dx

            if abs(cross) <= 1e-6:
                continue

            is_inbound = cross > 0
            if self.line_config.invert_direction:
                is_inbound = not is_inbound

            direction = "IN" if is_inbound else "OUT"
            if direction == "IN":
                self.in_count += 1
            else:
                self.out_count += 1

            self._counted_tracks[track_id] = direction
            self._counted_tracks.move_to_end(track_id)
            while len(self._counted_tracks) > self.max_history:
                self._counted_tracks.popitem(last=False)

            events.append(
                CrossingEvent(
                    track_id=track_id,
                    vehicle_type=vehicle_type,
                    vehicle_color=vehicle_color,
                    direction=direction,
                )
            )

        self._prune_stale_tracks()
        return events

    def _prune_stale_tracks(self) -> None:
        cutoff = self._frame_index - self.stale_frames
        stale_ids = [
            tid for tid, last_frame in self._last_seen_frame.items() if last_frame < cutoff
        ]
        for tid in stale_ids:
            self._last_seen_frame.pop(tid, None)
            self._prev_centroids.pop(tid, None)
            self._hits.pop(tid, None)
