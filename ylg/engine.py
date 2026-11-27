"""Model-independent, video-time state machine. It makes no legal decisions.

The bottom centre of a vehicle box is the zone anchor. Motion is measured
against the start of an episode, so cumulative slow drift cannot indefinitely
pass a per-frame jitter threshold. Missing observations never earn dwell time.
One bounded box outlier may be held for confirmation against the original
anchor; that uncertain interval also never earns dwell time.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Observation:
    track_id: int
    bbox: tuple[float, float, float, float]
    confidence: float = 1.0
    class_id: int = 3


@dataclass
class TrackState:
    track_id: int
    bbox: tuple[float, float, float, float]
    last_seen: float
    state: str = "OUTSIDE"
    anchor_bbox: tuple[float, float, float, float] | None = None
    started_at: float | None = None
    observed_seconds: float = 0.0
    had_gaps: bool = False
    event: dict | None = None
    last_stationary_at: float | None = None
    pending_motion_at: float | None = None
    ignored_motion_outliers: int = 0


def point_in_polygon(point: tuple[float, float], polygon: list[tuple[float, float]]) -> bool:
    """Even/odd ray casting, including boundary points."""
    x, y = point
    inside = False
    for i, (ax, ay) in enumerate(polygon):
        bx, by = polygon[(i + 1) % len(polygon)]
        cross = (x - ax) * (by - ay) - (y - ay) * (bx - ax)
        if abs(cross) <= 1e-10 and min(ax, bx) <= x <= max(ax, bx) and min(ay, by) <= y <= max(ay, by):
            return True
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
    return inside


def validate_polygon(polygon: Iterable[Iterable[float]]) -> list[tuple[float, float]]:
    points = [tuple(float(v) for v in p) for p in polygon]
    if len(points) < 3 or any(len(p) != 2 for p in points):
        raise ValueError("A polygon needs at least three [x, y] vertices.")
    if any(not math.isfinite(v) or v < 0 or v > 1 for p in points for v in p):
        raise ValueError("Polygon coordinates must be finite and normalized to 0..1.")
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))
    if abs(area) < 1e-6:
        raise ValueError("Polygon area must be greater than zero.")
    return points


class DwellEngine:
    """One pending review event per observed stationary episode and track ID."""

    def __init__(self, polygon, dwell_seconds=5.0, motion_threshold=0.025, lost_grace_seconds=1.0):
        self.polygon = validate_polygon(polygon)
        for name, value in {"dwell_seconds": dwell_seconds, "motion_threshold": motion_threshold,
                            "lost_grace_seconds": lost_grace_seconds}.items():
            if not math.isfinite(float(value)) or float(value) <= 0:
                raise ValueError(f"{name} must be positive and finite.")
        self.dwell_seconds = float(dwell_seconds)
        self.motion_threshold = float(motion_threshold)
        self.lost_grace_seconds = float(lost_grace_seconds)
        self.tracks: dict[int, TrackState] = {}
        self.events: list[dict] = []
        self.closed_observations: list[dict] = []
        self.last_timestamp: float | None = None

    def _inside(self, box, frame_size):
        width, height = frame_size
        return point_in_polygon(((box[0] + box[2]) / (2 * width), box[3] / height), self.polygon)

    @staticmethod
    def _motion(box, anchor, frame_size):
        # A frame-relative floor prevents tiny distant boxes amplifying one pixel.
        width = max(anchor[2] - anchor[0], frame_size[0] * 0.01)
        height = max(anchor[3] - anchor[1], frame_size[1] * 0.01)
        dx = ((box[0] + box[2]) - (anchor[0] + anchor[2])) / (2 * width)
        dy = ((box[1] + box[3]) - (anchor[1] + anchor[3])) / (2 * height)
        centre_motion = math.hypot(dx, dy)
        foot_motion = math.hypot(dx, (box[3] - anchor[3]) / height)
        width_change = abs((box[2] - box[0]) - (anchor[2] - anchor[0])) / width
        height_change = abs((box[3] - box[1]) - (anchor[3] - anchor[1])) / height
        # A car approaching the camera can keep the same box centre while its
        # ground anchor and apparent size move. Retain the original centre
        # criterion and add both signals against the fixed episode anchor.
        # Edge-derived signals are noisier: a single edge gets 2x and a
        # difference of two edges gets 4x the centre's jitter allowance.
        # At the default 0.025: centre 2.5%, footpoint 5%, dimensions 10%.
        # These are image-space demo tolerances, not calibrated physical speed.
        return max(centre_motion, foot_motion / 2, max(width_change, height_change) / 4)

    @staticmethod
    def _start(track, timestamp, box):
        track.state = "DWELLING"
        track.anchor_bbox = box
        track.started_at = timestamp
        track.observed_seconds = 0.0
        track.had_gaps = False
        track.event = None
        track.last_stationary_at = timestamp
        track.pending_motion_at = None
        track.ignored_motion_outliers = 0

    @staticmethod
    def _sync_event(track):
        if track.event is not None:
            track.event.update(
                end_seconds=round(track.last_stationary_at, 3),
                duration_seconds=round(track.last_stationary_at - track.started_at, 3),
                observed_stationary_seconds=round(track.observed_seconds, 3),
                has_observation_gaps=track.had_gaps,
                ignored_motion_outliers=track.ignored_motion_outliers,
            )

    def _close(self, track, reason, uncertain=False):
        if track.started_at is not None:
            self._sync_event(track)
            self.closed_observations.append({
                "track_id": track.track_id, "start_seconds": round(track.started_at, 3),
                "end_seconds": round(track.last_stationary_at, 3),
                "observed_stationary_seconds": round(track.observed_seconds, 3),
                "observation_status": "uncertain" if uncertain else "closed",
                "closed_reason": reason, "event_id": track.event["id"] if track.event else None,
            })
            if track.event is not None:
                track.event.update(observation_status="uncertain" if uncertain else "closed", closed_reason=reason)
        track.started_at = None
        track.anchor_bbox = None
        track.observed_seconds = 0.0
        track.event = None
        track.last_stationary_at = None
        track.pending_motion_at = None

    def _observe_motion(self, track, timestamp, box, motion):
        """Defer one modest box outlier, never a clear displacement or drift.

        The original stop anchor is retained. A second displaced observation
        confirms movement. One displaced observation followed by the original
        box within the existing loss grace is treated as uncertain box jitter.
        No part of that uncertain interval earns stationary duration.
        """
        if motion >= 4 * self.motion_threshold or track.pending_motion_at is not None:
            self._close(track, "motion_resumed")
            self._start(track, timestamp, box)
        else:
            track.pending_motion_at = timestamp
            track.state = "MOTION_PENDING"
            track.had_gaps = True

    def update(self, timestamp: float, observations: Iterable[Observation], frame_size: tuple[int, int]) -> list[dict]:
        """Return newly created events; event dicts are updated until their episode closes.

        Call once per sampled frame, including frames with no detections. Frame
        timestamps must increase strictly. A large timestamp jump ends continuity
        even if the same tracker ID is observed on both sides of the jump.
        """
        timestamp = float(timestamp)
        if not math.isfinite(timestamp) or timestamp < 0:
            raise ValueError("Video timestamp must be finite and non-negative.")
        if self.last_timestamp is not None and timestamp <= self.last_timestamp:
            raise ValueError("Video timestamps must be strictly increasing.")
        if len(frame_size) != 2 or any(v <= 0 for v in frame_size):
            raise ValueError("Frame dimensions must be positive.")
        obs = list(observations)
        ids = [o.track_id for o in obs]
        if len(set(ids)) != len(ids):
            raise ValueError("One observation per track ID is allowed in a frame.")
        for o in obs:
            if len(o.bbox) != 4 or any(not math.isfinite(v) for v in o.bbox):
                raise ValueError("Bounding boxes must have four finite coordinates.")
            if o.bbox[2] <= o.bbox[0] or o.bbox[3] <= o.bbox[1]:
                raise ValueError("Bounding boxes must have positive width and height.")
        self.last_timestamp = timestamp
        seen = {o.track_id for o in obs if o.track_id >= 0}
        for track_id, track in list(self.tracks.items()):
            if timestamp - track.last_seen > self.lost_grace_seconds + 1e-9:
                self._close(track, "observation_gap", uncertain=True)
                del self.tracks[track_id]
            elif track_id not in seen:
                track.state = "LOST"
                track.had_gaps = True
        created = []
        for o in obs:
            if o.track_id < 0:
                continue
            box = tuple(float(v) for v in o.bbox)
            track = self.tracks.get(o.track_id)
            if track is None:
                track = TrackState(o.track_id, box, timestamp)
                self.tracks[o.track_id] = track
            if not self._inside(box, frame_size):
                self._close(track, "left_zone")
                track.state = "OUTSIDE"
            elif track.started_at is None:
                self._start(track, timestamp, box)
            else:
                motion = self._motion(box, track.anchor_bbox, frame_size)
                if motion > self.motion_threshold:
                    self._observe_motion(track, timestamp, box, motion)
                elif track.pending_motion_at is not None:
                    if timestamp - track.pending_motion_at > self.lost_grace_seconds + 1e-9:
                        self._close(track, "motion_unconfirmed", uncertain=True)
                        self._start(track, timestamp, box)
                    else:
                        track.pending_motion_at = None
                        track.ignored_motion_outliers += 1
                        track.last_stationary_at = timestamp
                        track.state = "DWELLING"
                else:
                    # Neither an occlusion nor an uncertain motion interval
                    # counts as evidence of continuing stationarity.
                    if track.state != "LOST":
                        track.observed_seconds += timestamp - track.last_seen
                    track.last_stationary_at = timestamp
                    track.state = "DWELLING"
            track.bbox = box
            track.last_seen = timestamp
            if (track.state == "DWELLING" and track.started_at is not None and track.event is None
                    and track.observed_seconds + 1e-9 >= self.dwell_seconds):
                track.event = {
                    "id": f"event-{len(self.events) + 1:04d}", "track_id": o.track_id,
                    "start_seconds": round(track.started_at, 3), "end_seconds": round(timestamp, 3),
                    "duration_seconds": round(timestamp - track.started_at, 3),
                    "observed_stationary_seconds": round(track.observed_seconds, 3),
                    "detected_at_seconds": round(timestamp, 3),
                    "status": "pending", "observation_status": "active", "closed_reason": None,
                    "reason": "stationary_in_configured_zone", "has_observation_gaps": track.had_gaps,
                    "bbox": list(box), "class_id": int(o.class_id),
                    "detection_confidence": round(float(o.confidence), 4),
                }
                self.events.append(track.event)
                created.append(track.event)
            self._sync_event(track)
        return created

    def finish(self):
        """Close at last confirmed stationary video time, never wall-clock time."""
        for track in self.tracks.values():
            if track.state == "LOST":
                self._close(track, "observation_gap", uncertain=True)
            elif track.pending_motion_at is not None:
                self._close(track, "motion_unconfirmed", uncertain=True)
            else:
                self._close(track, "video_ended")
        return self.events
