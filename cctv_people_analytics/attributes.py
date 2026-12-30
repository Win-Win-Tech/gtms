"""Estimate age and gender for detected people from a frontal face."""

from __future__ import annotations

import time

import cv2
import numpy as np

REFRESH_SECONDS = 3.0
HOLD_SECONDS = 8.0
HISTORY = 7
MIN_FACE_PX = 36
MIN_AGE_FACE_PX = 40
MIN_AGE_SAMPLES = 3
MAX_AGE_SPREAD = 7
MAX_CROP_SIDE = 1280


class AgeGenderEstimator:
    def __init__(self) -> None:
        self.predictor = None
        self.cache: dict[int, dict] = {}
        self.load_error = ""

    def load(self) -> None:
        from age_and_gender import AgeAndGender

        self.predictor = AgeAndGender()

    def _person_crop(
        self,
        frame: np.ndarray,
        person_box: tuple[float, float, float, float],
    ) -> tuple[np.ndarray, int, int] | None:
        height, width = frame.shape[:2]
        px1, py1, px2, py2 = [int(v) for v in person_box]
        box_w = max(1, px2 - px1)
        box_h = max(1, py2 - py1)
        pad_x = int(0.12 * box_w)
        pad_y = int(0.08 * box_h)
        x1, y1 = max(0, px1 - pad_x), max(0, py1 - pad_y)
        x2, y2 = min(width, px2 + pad_x), min(height, py2 + pad_y)
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return None
        return crop, x1, y1

    def _frontal_faces(self, crop: np.ndarray) -> list[tuple[dict, float]]:
        if self.predictor is None or crop.size == 0:
            return []
        found: list[tuple[dict, float]] = []
        for scale in (1.0, 2.0, 3.0):
            view = crop if scale == 1.0 else cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            longest = max(view.shape[:2])
            effective = scale
            if longest > MAX_CROP_SIDE:
                shrink = MAX_CROP_SIDE / longest
                view = cv2.resize(view, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA)
                effective *= shrink
            rgb = cv2.cvtColor(view, cv2.COLOR_BGR2RGB)
            for hit in self.predictor.predict(rgb):
                left, top, right, bottom = [float(v) for v in hit["face"]]
                native_short = min(right - left, bottom - top) / max(effective, 0.1)
                if native_short < MIN_FACE_PX:
                    continue
                found.append((hit, native_short))
            if found:
                return found
        return found

    def _estimate_person(self, frame: np.ndarray, person_box: tuple[float, float, float, float]) -> dict | None:
        cropped = self._person_crop(frame, person_box)
        if cropped is None:
            return None
        crop, origin_x, origin_y = cropped
        px1, py1, px2, py2 = person_box
        best = None
        for hit, native_short in self._frontal_faces(crop):
            left, top, right, bottom = [float(v) for v in hit["face"]]
            box_short = min(right - left, bottom - top)
            scale = box_short / max(native_short, 0.1)
            cx = origin_x + ((left + right) / 2) / scale
            cy = origin_y + ((top + bottom) / 2) / scale
            if not (px1 - 8 <= cx <= px2 + 8 and py1 - 8 <= cy <= py2 + 8):
                continue
            gender_info = hit.get("gender") or {}
            age_info = hit.get("age") or {}
            gender = str(gender_info.get("value") or "unknown").strip().lower()
            if gender not in {"male", "female"}:
                gender = "unknown"
            age_value = age_info.get("value")
            age = int(age_value) if age_value is not None else None
            if age is not None:
                age = max(1, min(100, age))
            age_ready = age is not None and native_short >= MIN_AGE_FACE_PX
            estimate = {
                "gender": gender,
                "age": age if age_ready else None,
                "gender_confidence": gender_info.get("confidence"),
                "age_confidence": age_info.get("confidence"),
                "face_visible": True,
                "age_ready": age_ready,
                "native_short": native_short,
            }
            if best is None or native_short > best["native_short"]:
                best = estimate
        return best

    def _stable_estimate(self, history: list[dict]) -> dict:
        genders = [item["gender"] for item in history if item.get("gender") in {"male", "female"}]
        gender = max(set(genders), key=genders.count) if genders else "unknown"
        ages = [
            int(item["age"])
            for item in history
            if item.get("age") is not None and item.get("age_ready")
        ]
        age = None
        if len(ages) >= MIN_AGE_SAMPLES and max(ages) - min(ages) <= MAX_AGE_SPREAD:
            age = int(sorted(ages)[len(ages) // 2])
        latest = history[-1]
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
            estimate = self._estimate_person(frame, person["box"])
            if estimate is None:
                if cached and cached.get("face_visible") and now - cached["at"] < HOLD_SECONDS:
                    held = dict(cached["estimate"])
                    held["face_visible"] = False
                    person.update(held)
                else:
                    unknown = {"gender": "unknown", "age": None, "face_visible": False}
                    person.update(unknown)
                    self.cache[track_id] = {
                        "at": cached["at"] if cached else now,
                        "face_visible": False,
                        "estimate": unknown,
                        "history": list(cached.get("history") or []) if cached else [],
                    }
                continue
            confidence = estimate.get("gender_confidence")
            if confidence is not None and int(confidence) < 55:
                unknown = {"gender": "unknown", "age": None, "face_visible": True}
                person.update(unknown)
                self.cache[track_id] = {
                    "at": now,
                    "face_visible": True,
                    "estimate": unknown,
                    "history": list(cached.get("history") or []) if cached else [],
                }
                continue
            history = list(cached.get("history") or []) if cached else []
            history.append(estimate)
            history = history[-HISTORY:]
            stable = self._stable_estimate(history)
            self.cache[track_id] = {
                "at": now,
                "face_visible": True,
                "estimate": stable,
                "history": history,
            }
            person.update(stable)

        self.cache = {track_id: value for track_id, value in self.cache.items() if track_id in live_ids}
        return people
