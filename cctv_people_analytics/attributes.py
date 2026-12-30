"""Estimate age and gender for detected people from a readable CCTV face."""

from __future__ import annotations

import time
import urllib.request
from pathlib import Path

import cv2
import numpy as np

import config

REFRESH_SECONDS = 1.5
HOLD_SECONDS = 6.0
HISTORY = 5
MIN_FACE_PX = 16
MIN_AGE_FACE_PX = 16
MIN_FACE_SCORE = 0.30
MIN_SHORT_BOX_FACE_SCORE = 0.62
MAX_SHORT_BOX_FACE_STD = 48.0
MIN_GENDER_CONFIDENCE = 70
MAX_ALIGN_ERROR = 12.0
DETECT_SCORE = 0.28
DETECT_TARGET = 640
DETECT_TARGET_FALLBACK = 800
MIN_SKIN_FRACTION = 0.16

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
        pad_x = int(0.16 * box_w)
        pad_top = int(0.22 * box_h)
        pad_bottom = int(0.08 * box_h)
        x1, y1 = max(0, px1 - pad_x), max(0, py1 - pad_top)
        x2, y2 = min(width, px2 + pad_x), min(height, py2 + pad_bottom)
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return None
        return crop, x1, y1

    def _yunet(self, view: np.ndarray) -> np.ndarray | None:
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
        return faces

    def _search_view(self, crop: np.ndarray, target: int = DETECT_TARGET) -> tuple[np.ndarray, float]:
        height, width = crop.shape[:2]
        longest = max(height, width)
        scale = 1.0
        view = crop
        if longest < target:
            scale = min(6.0, target / max(longest, 1))
            view = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        return view, scale

    def _face_std(self, crop: np.ndarray, face: np.ndarray) -> float:
        height, width = crop.shape[:2]
        x1 = max(0, int(face[0]))
        y1 = max(0, int(face[1]))
        x2 = min(width, int(face[0] + face[2]))
        y2 = min(height, int(face[1] + face[3]))
        region = crop[y1:y2, x1:x2]
        if region.size == 0:
            return 999.0
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        return float(gray.std())

    def _skin_fraction(self, crop: np.ndarray, face: np.ndarray) -> float:
        height, width = crop.shape[:2]
        x1 = max(0, int(face[0]))
        y1 = max(0, int(face[1]))
        x2 = min(width, int(face[0] + face[2]))
        y2 = min(height, int(face[1] + face[3]))
        region = crop[y1:y2, x1:x2]
        if region.size == 0:
            return 0.0
        ycrcb = cv2.cvtColor(region, cv2.COLOR_BGR2YCrCb)
        luma, chroma_r, chroma_b = cv2.split(ycrcb)
        mask = (
            (chroma_r >= 133)
            & (chroma_r <= 180)
            & (chroma_b >= 77)
            & (chroma_b <= 135)
            & (luma > 35)
        )
        return float(mask.mean())

    def _collect_faces(self, crop: np.ndarray) -> list[tuple[np.ndarray, float, np.ndarray]]:
        searches = [crop]
        head_h = max(1, int(crop.shape[0] * 0.62))
        if head_h < crop.shape[0]:
            searches.append(crop[:head_h, :])
        found: list[tuple[np.ndarray, float, np.ndarray]] = []
        for target in (DETECT_TARGET, DETECT_TARGET_FALLBACK):
            for region in searches:
                view, scale = self._search_view(region, target)
                faces = self._yunet(view)
                if faces is None:
                    continue
                for face in faces:
                    native = face.copy()
                    native[:14] = native[:14] / scale
                    native_short = min(float(native[2]), float(native[3]))
                    if native_short < MIN_FACE_PX or float(native[-1]) < MIN_FACE_SCORE:
                        continue
                    if self._skin_fraction(region, native) < MIN_SKIN_FRACTION:
                        continue
                    if not self._geometry_ok(native) and not self._partial_face_ok(native):
                        continue
                    found.append((native, scale, region))
                if found:
                    break
            if found:
                break
        found.sort(
            key=lambda item: (float(item[0][-1]), min(float(item[0][2]), float(item[0][3]))),
            reverse=True,
        )
        return found

    def _detect_faces(self, crop: np.ndarray) -> list[tuple[np.ndarray, float]]:
        return [(face, scale) for face, scale, _region in self._collect_faces(crop)]

    def _geometry_ok(self, face: np.ndarray) -> bool:
        width = float(face[2])
        points = np.array(face[4:14], dtype=np.float32).reshape(5, 2)
        right_eye, left_eye, nose, right_mouth, left_mouth = points
        eye_dist = float(np.linalg.norm(left_eye - right_eye))
        if eye_dist < 2.5 or width < 1:
            return False
        if not (
            right_eye[1] < nose[1] + 0.08 * width
            and left_eye[1] < nose[1] + 0.08 * width
            and right_mouth[1] > nose[1] - 0.05 * width
            and left_mouth[1] > nose[1] - 0.05 * width
        ):
            return False
        if not (
            min(right_eye[0], left_eye[0]) - 0.28 * width
            <= nose[0]
            <= max(right_eye[0], left_eye[0]) + 0.28 * width
        ):
            return False
        ratio = eye_dist / width
        if ratio < 0.12 or ratio > 0.85:
            return False
        eye_y = (right_eye[1] + left_eye[1]) / 2
        pitch = (nose[1] - eye_y) / eye_dist
        return 0.05 <= pitch <= 1.8

    def _partial_face_ok(self, face: np.ndarray) -> bool:
        width = float(face[2])
        height = float(face[3])
        if width < MIN_FACE_PX or height < MIN_FACE_PX:
            return False
        points = np.array(face[4:14], dtype=np.float32).reshape(5, 2)
        eye_dist = float(np.linalg.norm(points[1] - points[0]))
        # Looking-down CCTV faces often collapse the eye landmarks.
        return eye_dist < max(3.0, 0.16 * width)

    def _align(self, crop: np.ndarray, face: np.ndarray, scale: float) -> np.ndarray | None:
        view = crop
        points = np.array(face[4:14], dtype=np.float32).reshape(5, 2)
        if scale != 1.0:
            view = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            points = points * scale
        matrix, _ = cv2.estimateAffinePartial2D(points, ALIGN_TEMPLATE, method=cv2.LMEDS)
        if matrix is not None:
            mapped = (matrix @ np.hstack([points, np.ones((5, 1), dtype=np.float32)]).T).T
            error = float(np.mean(np.linalg.norm(mapped - ALIGN_TEMPLATE, axis=1)))
            if error <= MAX_ALIGN_ERROR:
                return cv2.warpAffine(view, matrix, (128, 128), borderValue=(0, 0, 0))
        return self._box_crop(crop, face)

    def _box_crop(self, crop: np.ndarray, face: np.ndarray) -> np.ndarray | None:
        height, width = crop.shape[:2]
        x, y, face_w, face_h = [float(v) for v in face[:4]]
        margin_x = 0.28 * face_w
        margin_y = 0.32 * face_h
        x1 = max(0, int(x - margin_x))
        y1 = max(0, int(y - margin_y))
        x2 = min(width, int(x + face_w + margin_x))
        y2 = min(height, int(y + face_h + margin_y))
        region = crop[y1:y2, x1:x2]
        if region.size == 0 or min(region.shape[:2]) < 8:
            return None
        return cv2.resize(region, (128, 128), interpolation=cv2.INTER_CUBIC)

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

    def _face_in_person(
        self,
        face: np.ndarray,
        origin_x: int,
        origin_y: int,
        person_box: tuple[float, float, float, float],
    ) -> bool:
        px1, py1, px2, py2 = person_box
        box_h = max(1.0, py2 - py1)
        cx = origin_x + float(face[0]) + float(face[2]) / 2
        cy = origin_y + float(face[1]) + float(face[3]) / 2
        if not (px1 - 4 <= cx <= px2 + 4):
            return False
        if not (py1 <= cy <= py1 + 0.55 * box_h):
            return False
        fx1 = origin_x + float(face[0])
        fy1 = origin_y + float(face[1])
        fx2 = fx1 + float(face[2])
        fy2 = fy1 + float(face[3])
        overlap_x = max(0.0, min(fx2, px2) - max(fx1, px1))
        overlap_y = max(0.0, min(fy2, py2) - max(fy1, py1))
        if overlap_x < 0.6 * float(face[2]) or overlap_y < 0.6 * float(face[3]):
            return False
        return True

    def _estimate_person(self, frame: np.ndarray, person_box: tuple[float, float, float, float]) -> dict | None:
        cropped = self._person_crop(frame, person_box)
        if cropped is None:
            return None
        crop, origin_x, origin_y = cropped
        px1, py1, px2, py2 = person_box
        box_w = max(1.0, px2 - px1)
        box_h = max(1.0, py2 - py1)
        if box_h < 70:
            return None
        standing = box_h >= 1.20 * box_w
        for face, scale, region in self._collect_faces(crop):
            region_origin_y = origin_y
            if not self._face_in_person(face, origin_x, region_origin_y, person_box):
                continue
            # A clothes pile is short and wide, and YuNet can still mark fabric as a face.
            # Standing people keep the lower CCTV score. A short box needs a clearer face.
            if not standing:
                if float(face[-1]) < MIN_SHORT_BOX_FACE_SCORE:
                    continue
                if not self._geometry_ok(face):
                    continue
                if self._face_std(region, face) > MAX_SHORT_BOX_FACE_STD:
                    continue
            aligned = self._align(region, face, scale)
            if aligned is None:
                continue
            prediction = self._predict(aligned)
            if prediction is None:
                continue
            confidence = prediction.get("gender_confidence")
            if confidence is not None and int(confidence) < MIN_GENDER_CONFIDENCE:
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
        if ages:
            ordered = sorted(ages)
            age = int(ordered[len(ordered) // 2])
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
                    held["face_visible"] = True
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
