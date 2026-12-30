"""Estimate age and gender for detected people from a visible face."""

from __future__ import annotations

import time
import urllib.request
from pathlib import Path

import cv2
import numpy as np

import config

YUNET_NAME = "face_detection_yunet_2026may.onnx"
YUNET_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_detection_yunet/face_detection_yunet_2026may.onnx"
)
FACE_SCORE = 0.6
CROP_SCORE = 0.55
REFRESH_SECONDS = 3.0
HOLD_SECONDS = 8.0
HISTORY = 7


def _model_path() -> Path:
    path = config.RUNTIME_DIR / "models" / YUNET_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.stat().st_size < 10000:
        urllib.request.urlretrieve(YUNET_URL, path)
    return path


def _normalize_gender(value: str) -> str:
    text = (value or "").strip().lower()
    if text in {"male", "m", "man"}:
        return "male"
    if text in {"female", "f", "woman"}:
        return "female"
    return "unknown"


class AgeGenderEstimator:
    def __init__(self) -> None:
        self.face_detector = None
        self.face_model = ""
        self.predictor = None
        self.detectors: dict[tuple[int, int, float], object] = {}
        self.cache: dict[int, dict] = {}
        self.load_error = ""

    def load(self) -> None:
        from age_and_gender import AgeAndGender

        self.face_model = str(_model_path())
        self.face_detector = cv2.FaceDetectorYN.create(self.face_model, "", (320, 320), FACE_SCORE, 0.3, 5000)
        self.predictor = AgeAndGender()

    def _detector_for(self, width: int, height: int, score: float):
        key = (int(width), int(height), round(float(score), 2))
        detector = self.detectors.get(key)
        if detector is None:
            detector = cv2.FaceDetectorYN.create(self.face_model, "", (width, height), score, 0.3, 5000)
            detector.setInputSize((width, height))
            if len(self.detectors) > 24:
                self.detectors.clear()
            self.detectors[key] = detector
        return detector

    def _faces(self, frame: np.ndarray) -> list[tuple[int, int, int, int, float]]:
        if self.face_detector is None:
            return []
        height, width = frame.shape[:2]
        self.face_detector.setInputSize((width, height))
        self.face_detector.setScoreThreshold(FACE_SCORE)
        _ok, faces = self.face_detector.detect(frame)
        found: list[tuple[int, int, int, int, float]] = []
        if faces is None:
            return found
        for face in faces:
            x, y, w, h = face[:4]
            score = float(face[-1])
            if score < FACE_SCORE:
                continue
            found.append((int(x), int(y), int(w), int(h), score))
        return found

    def _face_for_person(
        self,
        person_box: tuple[float, float, float, float],
        faces: list[tuple[int, int, int, int, float]],
    ) -> tuple[int, int, int, int] | None:
        px1, py1, px2, py2 = person_box
        box_w = max(1.0, px2 - px1)
        box_h = max(1.0, py2 - py1)
        best = None
        best_area = 0
        for x, y, w, h, _score in faces:
            cx, cy = x + w / 2, y + h / 2
            if not (px1 <= cx <= px2 and py1 <= cy <= py2):
                continue
            if cy > py1 + 0.48 * box_h:
                continue
            if abs(cx - (px1 + px2) / 2) > 0.38 * box_w:
                continue
            area = w * h
            if area > best_area:
                best = (x, y, w, h)
                best_area = area
        return best

    def _detect_crop_face(
        self,
        crop: np.ndarray,
        scale: float,
    ) -> tuple[np.ndarray, tuple[int, int, int, int], float] | None:
        if crop.size == 0:
            return None
        up = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        up_h, up_w = up.shape[:2]
        longest = max(up_h, up_w)
        if longest > 640:
            shrink = 640 / longest
            up = cv2.resize(up, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA)
            up_h, up_w = up.shape[:2]
        detector = self._detector_for(up_w, up_h, CROP_SCORE)
        _ok, faces = detector.detect(up)
        if faces is None or len(faces) == 0:
            return None
        accepted = []
        frame_area = float(up_h * up_w)
        for face in faces:
            x, y, w, h = [float(v) for v in face[:4]]
            score = float(face[-1])
            if w < 12 or h < 12 or score < CROP_SCORE:
                continue
            ratio = w / h
            if ratio < 0.62 or ratio > 1.55:
                continue
            if (w * h) / frame_area > 0.18:
                continue
            if (y + h / 2) > up_h * 0.72:
                continue
            accepted.append(face)
        if not accepted:
            return None
        best = max(accepted, key=lambda face: float(face[-1]))
        return up, tuple(int(v) for v in best[:4]), float(best[-1])

    def _face_in_person_crop(
        self,
        frame: np.ndarray,
        person_box: tuple[float, float, float, float],
    ) -> tuple[np.ndarray, tuple[int, int, int, int]] | None:
        if not self.face_model:
            return None
        height, width = frame.shape[:2]
        px1, py1, px2, py2 = [int(v) for v in person_box]
        box_w = max(1, px2 - px1)
        box_h = max(1, py2 - py1)
        regions = (
            (0.10, 0.06, 0.65, 3.0),
            (0.22, 0.14, 1.0, 3.0),
            (0.22, 0.14, 1.0, 4.0),
        )
        best = None
        best_score = 0.0
        for pad_x_ratio, pad_y_ratio, height_ratio, scale in regions:
            pad_x = int(pad_x_ratio * box_w)
            pad_y = int(pad_y_ratio * box_h)
            x1, y1 = max(0, px1 - pad_x), max(0, py1 - pad_y)
            x2 = min(width, px2 + pad_x)
            y2 = min(height, py1 + int(box_h * height_ratio) + pad_y)
            found = self._detect_crop_face(frame[y1:y2, x1:x2], scale)
            if found is None:
                continue
            face_frame, face, score = found
            if score > best_score:
                best = (face_frame, face)
                best_score = score
            if score >= 0.55:
                return face_frame, face
        return best

    def _estimate_face(self, frame: np.ndarray, face: tuple[int, int, int, int]) -> dict:
        height, width = frame.shape[:2]
        x, y, w, h = face
        pad = int(0.25 * max(w, h))
        x1, y1 = max(0, x - pad), max(0, y - pad)
        x2, y2 = min(width, x + w + pad), min(height, y + h + pad)
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0 or self.predictor is None:
            return {"gender": "unknown", "age": None, "face_visible": False}
        short_side = min(crop.shape[:2])
        if short_side < 160:
            scale = 160 / short_side
            crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        result = self.predictor.predict_face(rgb)
        gender = _normalize_gender(str((result.get("gender") or {}).get("value") or "unknown"))
        age_value = (result.get("age") or {}).get("value")
        age = int(age_value) if age_value is not None else None
        if age is not None:
            age = max(1, min(100, age))
        return {
            "gender": gender,
            "age": age,
            "gender_confidence": (result.get("gender") or {}).get("confidence"),
            "age_confidence": (result.get("age") or {}).get("confidence"),
            "face_visible": True,
        }

    def _stable_estimate(self, history: list[dict]) -> dict:
        genders = [item["gender"] for item in history if item.get("gender") in {"male", "female"}]
        ages = [int(item["age"]) for item in history if item.get("age") is not None]
        gender = max(set(genders), key=genders.count) if genders else "unknown"
        age = int(sorted(ages)[len(ages) // 2]) if ages else None
        latest = history[-1]
        previous_age = history[-2].get("age") if len(history) > 1 else None
        if age is not None and previous_age is not None:
            age = int(round(0.65 * int(previous_age) + 0.35 * age))
        return {
            "gender": gender,
            "age": age,
            "gender_confidence": latest.get("gender_confidence"),
            "age_confidence": latest.get("age_confidence"),
            "face_visible": True,
        }

    def annotate(self, frame: np.ndarray, people: list[dict]) -> list[dict]:
        if self.predictor is None:
            try:
                self.load()
                self.load_error = ""
            except Exception as exc:
                self.load_error = str(exc)
                for person in people:
                    person.update({"gender": "unknown", "age": None, "face_visible": False})
                return people

        faces = self._faces(frame)
        now = time.monotonic()
        live_ids = set()
        for person in people:
            track_id = int(person["track_id"])
            live_ids.add(track_id)
            cached = self.cache.get(track_id)
            cache_fresh = bool(cached and now - cached["at"] < REFRESH_SECONDS and cached.get("face_visible"))
            if cache_fresh:
                person.update(cached["estimate"])
                continue
            searched_recently = bool(cached and now - cached.get("searched_at", 0) < REFRESH_SECONDS)
            candidates: list[tuple[np.ndarray, tuple[int, int, int, int]]] = []
            if not searched_recently:
                cropped = self._face_in_person_crop(frame, person["box"])
                if cropped is not None:
                    candidates.append(cropped)
            full_face = self._face_for_person(person["box"], faces)
            if full_face is not None:
                candidates.append((frame, full_face))
            estimate = None
            for face_frame, face in candidates:
                current = self._estimate_face(face_frame, face)
                if estimate is None or int(current.get("gender_confidence") or 0) > int(estimate.get("gender_confidence") or 0):
                    estimate = current
            if estimate is None:
                if cached and cached.get("face_visible") and now - cached["at"] < HOLD_SECONDS:
                    held = dict(cached["estimate"])
                    held["face_visible"] = False
                    person.update(held)
                    cached["searched_at"] = cached.get("searched_at", now)
                else:
                    unknown = {"gender": "unknown", "age": None, "face_visible": False}
                    person.update(unknown)
                    self.cache[track_id] = {
                        "at": cached["at"] if cached else now,
                        "searched_at": now if not searched_recently else cached.get("searched_at", now),
                        "face_visible": False,
                        "estimate": unknown,
                        "history": list(cached.get("history") or []) if cached else [],
                    }
                continue
            confidence = estimate.get("gender_confidence")
            if confidence is not None and int(confidence) < 55:
                if cached and cached.get("estimate", {}).get("gender") in {"male", "female"}:
                    person.update(cached["estimate"])
                    cached["searched_at"] = now
                else:
                    person.update({"gender": "unknown", "age": None, "face_visible": True})
                    self.cache[track_id] = {
                        "at": now,
                        "searched_at": now,
                        "face_visible": False,
                        "estimate": {"gender": "unknown", "age": None, "face_visible": True},
                        "history": list(cached.get("history") or []) if cached else [],
                    }
                continue
            history = list(cached.get("history") or []) if cached else []
            history.append(estimate)
            history = history[-HISTORY:]
            stable = self._stable_estimate(history)
            self.cache[track_id] = {
                "at": now,
                "searched_at": now,
                "face_visible": True,
                "estimate": stable,
                "history": history,
            }
            person.update(stable)

        self.cache = {track_id: value for track_id, value in self.cache.items() if track_id in live_ids}
        return people
