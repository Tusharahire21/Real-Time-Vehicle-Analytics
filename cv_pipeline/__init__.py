"""CPU-only computer vision pipeline components for vehicle analytics."""

from cv_pipeline.color_classifier import TrackAttributeAggregator, classify_color
from cv_pipeline.direction_counter import (
    CrossingEvent,
    LineConfig,
    LineCrossingCounter,
)

__all__ = [
    "CrossingEvent",
    "LineConfig",
    "LineCrossingCounter",
    "TrackAttributeAggregator",
    "classify_color",
]
