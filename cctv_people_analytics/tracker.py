"""IoU tracker that keeps a person ID through short disappearances."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union else 0.0


def _iomin(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    smaller = min(area_a, area_b)
    return inter / smaller if smaller else 0.0


def dedupe_detections(detections: list[dict], iou_threshold: float = 0.4) -> list[dict]:
    ordered = sorted(detections, key=lambda item: float(item.get("confidence") or 0), reverse=True)
    kept: list[dict] = []
    for det in ordered:
        if any(
            _iou(det["box"], other["box"]) >= iou_threshold or _iomin(det["box"], other["box"]) >= 0.65
            for other in kept
        ):
            continue
        kept.append(det)
    return kept


@dataclass
class Track:
    track_id: int
    box: tuple[float, float, float, float]
    confidence: float
    missed: int = 0
    last_seen: float = 0.0


@dataclass
class IouTracker:
    iou_threshold: float = 0.2
    max_missed: int = 180
    max_missed_seconds: float = 90.0
    next_id: int = 1
    tracks: list[Track] = field(default_factory=list)

    def update(self, detections: list[dict]) -> list[dict]:
        now = time.monotonic()
        detections = dedupe_detections(detections)
        unmatched_tracks = set(range(len(self.tracks)))
        unmatched_dets = set(range(len(detections)))
        pairs: list[tuple[float, int, int]] = []
        for ti, track in enumerate(self.tracks):
            for di, det in enumerate(detections):
                score = _iou(track.box, det["box"])
                overlap = _iomin(track.box, det["box"])
                if score >= self.iou_threshold or overlap >= 0.55:
                    pairs.append((max(score, overlap), ti, di))
        pairs.sort(reverse=True)
        assigned: dict[int, int] = {}
        for _score, ti, di in pairs:
            if ti in unmatched_tracks and di in unmatched_dets:
                unmatched_tracks.remove(ti)
                unmatched_dets.remove(di)
                assigned[di] = ti

        for di, ti in assigned.items():
            det = detections[di]
            track = self.tracks[ti]
            track.box = det["box"]
            track.confidence = det["confidence"]
            track.missed = 0
            track.last_seen = now
            det["track_id"] = track.track_id

        for ti in unmatched_tracks:
            self.tracks[ti].missed += 1

        for di in unmatched_dets:
            det = detections[di]
            track = Track(
                track_id=self.next_id,
                box=det["box"],
                confidence=det["confidence"],
                last_seen=now,
            )
            self.next_id += 1
            self.tracks.append(track)
            det["track_id"] = track.track_id

        self.tracks = [
            track
            for track in self.tracks
            if track.missed <= self.max_missed and (now - track.last_seen) <= self.max_missed_seconds
        ]
        return detections
