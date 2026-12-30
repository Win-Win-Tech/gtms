"""Estimate age and gender for detected people from a clear aligned face."""

from __future__ import annotations

import time
import urllib.request
from pathlib import Path

import cv2
import numpy as np

import config

REFRESH_SECONDS = 3.0
HOLD_SECONDS = 8.0
HISTORY = 7
MIN_FACE_PX = 56
MIN_AGE_FACE_PX = 64
MIN_FACE_SCORE = 0.62
MIN_GENDER_CONFIDENCE = 80
MIN_AGE_SAMPLES = 3
MAX_AGE_SPREAD = 7
MAX_ALIGN_ERROR = 8.0
DETECT_SCORE = 0.55

MODEL_DIR = config.RUNTIME_DIR / "models"
YUNET_PATH = MODEL_DIR / "face_detection_yunet_2026may.onnx"
AGE_MODEL_PATH = MODEL_DIR / "fastface_teacher_v2s_128.onnx"
YUNET_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_detection_yunet/face_detection_yunet_2026may.onnx"
)
AGE_MODEL_URL = (
    "https://huggingface.co/iFurySt/fastface/resolve/main/"
    "models/fastface-teacher-v2s-128/model_fp32.onnx"
)
YUNET_MIN_BYTES = 200_000
AGE_MODEL_MIN_BYTES = 70_000_000

# ArcFace alignment template, scaled from 112 to 128.
ALIGN_TEMPLATE = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float32,
) * (128.0 / 112.0)
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def _download(url: str, path: Path, min_bytes: int) -> None:
    if path.exists() and path.stat().st_size >= min_bytes:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".part")
    urllib.request.urlretrieve(url, partial)
    if not partial.exists() or partial.stat().st_size < min_bytes:
        if partial.exists():
            partial.unlink()
        raise RuntimeError(f"Downloaded model is incomplete: {path.name}")
    partial.replace(path)


class AgeGenderEstimator:
    def __init__(self) -> None:
        self.session = None
        self.input_name = ""
        self.cache: dict[int, dict] = {}
        self.load_error = ""

    def load(self) -> None:
        import onnxruntime as ort

        _download(YUNET_URL, YUNET_PATH, YUNET_MIN_BYTES)
        _download(AGE_MODEL_URL, AGE_MODEL_PATH, AGE_MODEL_MIN_BYTES)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(AGE_MODEL_PATH),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self.input_name = self.session.get_inputs()[0].name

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

    def _detect_faces(self, crop: np.ndarray) -> list[tuple[np.ndarray, float]]:
        height, width = crop.shape[:2]
        longest = max(height, width)
        scale = 1.0
        view = crop
        if longest < 480:
            scale = min(3.0, 480.0 / max(longest, 1))
            view = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        view_h, view_w = view.shape[:2]
        detector = cv2.FaceDetectorYN.create(
            str(YUNET_PATH),
            "",
            (view_w, view_h),
            DETECT_SCORE,
            0.3,
            5000,
        )
        detector.setInputSize((view_w, view_h))
        _, faces = detector.detect(view)
        if faces is None:
            return []
        found = []
        for face in faces:
            native = face.copy()
            native[:14] = native[:14] / scale
            native_short = min(float(native[2]), float(native[3]))
            if native_short < MIN_FACE_PX or float(native[-1]) < MIN_FACE_SCORE:
                continue
            if not self._geometry_ok(native):
                continue
            found.append((native, scale))
        found.sort(key=lambda item: float(item[0][-1]), reverse=True)
        return found

    def _geometry_ok(self, face: np.ndarray) -> bool:
        width = float(face[2])
        points = np.array(face[4:14], dtype=np.float32).reshape(5, 2)
        right_eye, left_eye, nose, right_mouth, left_mouth = points
        eye_dist = float(np.linalg.norm(left_eye - right_eye))
        if eye_dist < 8 or width < 1:
            return False
        if not (
            right_eye[1] < nose[1]
            and left_eye[1] < nose[1]
            and right_mouth[1] > nose[1]
            and left_mouth[1] > nose[1]
        ):
            return False
        if not (min(right_eye[0], left_eye[0]) - 0.15 * width <= nose[0] <= max(right_eye[0], left_eye[0]) + 0.15 * width):
            return False
        ratio = eye_dist / width
        if ratio < 0.30 or ratio > 0.70:
            return False
        eye_y = (right_eye[1] + left_eye[1]) / 2
        pitch = (nose[1] - eye_y) / eye_dist
        return pitch >= 0.32

    def _align(self, crop: np.ndarray, face: np.ndarray, scale: float) -> np.ndarray | None:
        height, width = crop.shape[:2]
        longest = max(height, width)
        view = crop
        points = np.array(face[4:14], dtype=np.float32).reshape(5, 2)
        if scale != 1.0:
            view = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            points = points * scale
        elif longest < 480:
            scale = min(3.0, 480.0 / max(longest, 1))
            view = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            points = points * scale
        matrix, _ = cv2.estimateAffinePartial2D(points, ALIGN_TEMPLATE, method=cv2.LMEDS)
        if matrix is None:
            return None
        mapped = (matrix @ np.hstack([points, np.ones((5, 1), dtype=np.float32)]).T).T
        error = float(np.mean(np.linalg.norm(mapped - ALIGN_TEMPLATE, axis=1)))
        if error > MAX_ALIGN_ERROR:
            return None
        return cv2.warpAffine(view, matrix, (128, 128), borderValue=(0, 0, 0))

    def _predict(self, aligned: np.ndarray) -> dict | None:
        if self.session is None:
            return None
        rgb = cv2.cvtColor(aligned, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        blob = np.transpose((rgb - IMAGENET_MEAN) / IMAGENET_STD, (2, 0, 1))[None].astype(np.float32)
        outputs = self.session.run(None, {self.input_name: blob})
        by_name = {output.name: value for output, value in zip(self.session.get_outputs(), outputs)}
        logits = np.asarray(by_name["gender_logits"][0], dtype=np.float32)
        logits = logits - np.max(logits)
        probs = np.exp(logits)
        probs = probs / max(float(probs.sum()), 1e-8)
        gender = "female" if int(np.argmax(probs)) == 0 else "male"
        confidence = int(round(float(np.max(probs)) * 100))
        age = int(round(float(np.asarray(by_name["age"]).reshape(-1)[0])))
        age = max(1, min(100, age))
        return {
            "gender": gender,
            "age": age,
            "gender_confidence": confidence,
            "age_confidence": None,
        }

    def _estimate_person(self, frame: np.ndarray, person_box: tuple[float, float, float, float]) -> dict | None:
        cropped = self._person_crop(frame, person_box)
        if cropped is None:
            return None
        crop, origin_x, origin_y = cropped
        px1, py1, px2, py2 = person_box
        for face, scale in self._detect_faces(crop):
            cx = origin_x + float(face[0]) + float(face[2]) / 2
            cy = origin_y + float(face[1]) + float(face[3]) / 2
            if not (px1 - 8 <= cx <= px2 + 8 and py1 - 8 <= cy <= py2 + 8):
                continue
            aligned = self._align(crop, face, scale)
            if aligned is None:
                continue
            prediction = self._predict(aligned)
            if prediction is None:
                continue
            native_short = min(float(face[2]), float(face[3]))
            age_ready = native_short >= MIN_AGE_FACE_PX
            return {
                "gender": prediction["gender"],
                "age": prediction["age"] if age_ready else None,
                "gender_confidence": prediction["gender_confidence"],
                "age_confidence": None,
                "face_visible": True,
                "age_ready": age_ready,
                "native_short": native_short,
            }
        return None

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
        if self.session is None:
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
            if confidence is not None and int(confidence) < MIN_GENDER_CONFIDENCE:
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
