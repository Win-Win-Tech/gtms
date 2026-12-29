"""Lightweight IoU tracker for Phase 2 overlay IDs.

This is not the Phase 3 counting tracker. IDs are only stable while a person
stays visible. A long disappearance can produce a new ID.
"""

from __future__ import annotations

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


@dataclass
class Track:
    track_id: int
    box: tuple[float, float, float, float]
    confidence: float
    missed: int = 0


@dataclass
class IouTracker:
    iou_threshold: float = 0.3
    max_missed: int = 8
    next_id: int = 1
    tracks: list[Track] = field(default_factory=list)

    def update(self, detections: list[dict]) -> list[dict]:
        unmatched_tracks = set(range(len(self.tracks)))
        unmatched_dets = set(range(len(detections)))
        pairs: list[tuple[float, int, int]] = []
        for ti, track in enumerate(self.tracks):
            for di, det in enumerate(detections):
                score = _iou(track.box, det["box"])
                if score >= self.iou_threshold:
                    pairs.append((score, ti, di))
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
            det["track_id"] = track.track_id

        for ti in unmatched_tracks:
            self.tracks[ti].missed += 1

        for di in unmatched_dets:
            det = detections[di]
            track = Track(track_id=self.next_id, box=det["box"], confidence=det["confidence"])
            self.next_id += 1
            self.tracks.append(track)
            det["track_id"] = track.track_id

        self.tracks = [track for track in self.tracks if track.missed <= self.max_missed]
        return detections
