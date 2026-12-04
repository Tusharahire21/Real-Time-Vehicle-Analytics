"""OpenCV HSV vehicle color classification and per-track attribute smoothing."""

from __future__ import annotations

from collections import Counter, OrderedDict
import cv2
import numpy as np


def _extract_inner_roi(crop: np.ndarray, inset_ratio: float = 0.20) -> np.ndarray:
    """Return the central region of a bounding box crop to reduce road/sky bleed."""
    h, w = crop.shape[:2]
    if h < 20 or w < 20:
        return crop

    dx = int(w * inset_ratio)
    dy = int(h * inset_ratio)
    inner = crop[dy : max(dy + 1, h - dy), dx : max(dx + 1, w - dx)]
    return inner if inner.size > 0 else crop


def classify_color(crop: np.ndarray) -> str:
    """Estimate dominant vehicle color from a BGR crop using HSV thresholds."""
    if crop is None or crop.size == 0:
        return "Unknown"

    roi = _extract_inner_roi(crop)
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)

    # Ignore extreme shadows and blown-out specular highlights.
    valid_mask = (v > 35) & (v < 245)
    if int(np.count_nonzero(valid_mask)) < 40:
        # Fallback to full crop if inner ROI had too few valid pixels.
        if roi is not crop:
            hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
            h, s, v = cv2.split(hsv)
            valid_mask = (v > 35) & (v < 245)
        if int(np.count_nonzero(valid_mask)) < 40:
            return "Unknown"

    hue = h[valid_mask]
    saturation = s[valid_mask]
    value = v[valid_mask]

    # Achromatic colors first (low saturation).
    if float(np.mean(saturation)) < 45.0:
        brightness = float(np.mean(value))
        if brightness > 185.0:
            return "White"
        if brightness < 75.0:
            return "Black"
        return "Grey"

    # Chromatic colors using median hue of sufficiently saturated pixels.
    saturated_hue = hue[saturation >= 45]
    dominant_hue = float(np.median(saturated_hue if saturated_hue.size > 0 else hue))

    if dominant_hue < 10 or dominant_hue > 170:
        return "Red"
    if dominant_hue < 22:
        return "Orange"
    if dominant_hue < 35:
        return "Yellow"
    if dominant_hue < 85:
        return "Green"
    if dominant_hue < 130:
        return "Blue"
    return "Purple"


class TrackAttributeAggregator:
    """Smooths per-track vehicle_type and vehicle_color predictions over frames."""

    def __init__(self, max_tracks: int = 2000) -> None:
        self.max_tracks = max(100, int(max_tracks))
        self._type_votes: OrderedDict[int, Counter[str]] = OrderedDict()
        self._color_votes: OrderedDict[int, Counter[str]] = OrderedDict()

    def update(self, track_id: int, vehicle_type: str, color: str) -> tuple[str, str]:
        """Record a frame observation and return the smoothed (type, color)."""
        if track_id < 0:
            return vehicle_type, color

        if track_id not in self._type_votes:
            self._type_votes[track_id] = Counter()
            self._color_votes[track_id] = Counter()
            while len(self._type_votes) > self.max_tracks:
                evicted_id, _ = self._type_votes.popitem(last=False)
                self._color_votes.pop(evicted_id, None)
        else:
            self._type_votes.move_to_end(track_id)
            self._color_votes.move_to_end(track_id)

        if vehicle_type:
            self._type_votes[track_id][vehicle_type] += 1
        if color and color != "Unknown":
            self._color_votes[track_id][color] += 1

        best_type = self._type_votes[track_id].most_common(1)[0][0]
        color_counter = self._color_votes[track_id]
        best_color = color_counter.most_common(1)[0][0] if color_counter else "Unknown"
        return best_type, best_color

    def remove(self, track_id: int) -> None:
        """Drop attribute history for an expired track."""
        self._type_votes.pop(track_id, None)
        self._color_votes.pop(track_id, None)
